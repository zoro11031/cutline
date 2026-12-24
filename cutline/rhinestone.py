"""Rhinestone templates: holes for stones along a shape's edge or filling it.

Each hole is a cut circle a little wider than its stone, so a stone brushed over
the template drops in. The holes of one source shape are one compound path for
each stone, so they move, save, and send like any other object, and Release
Compound Path separates them. An object's name says which stone its holes are for.

No two holes are closer than the spacing, counting the stones already in the
design, because the strip of template between two holes that touch falls out.
"""

from __future__ import annotations

import bisect
import dataclasses
import math

from . import config
from . import editor_model as model
from . import geometry, vector_regions

# Stone size: (stone diameter, hole diameter) in mm. The stone is the upper end of
# the usual range for the size. The SS6, SS10, SS16 and SS20 holes are published
# template sizes (docs/how-it-works.md); the rest add 0.5 mm, about what those do.
SIZES = {
    "SS6": (2.1, 2.6), "SS8": (2.5, 3.0), "SS10": (2.9, 3.3), "SS12": (3.2, 3.7), "SS16": (4.0, 4.5),
    "SS20": (4.8, 5.3), "SS30": (6.5, 7.0), "SS34": (7.3, 7.8), "SS40": (8.7, 9.2), "SS48": (11.3, 11.8),
}
DEFAULT_SIZE = "SS10"
PLACES = {"edge": "Edge", "linear": "Linear Fill", "radial": "Radial Fill"}
HOLE_MM = (1.0, 20.0)
SPACING_MM = (0.3, 50.0)
DEFAULT_SPACING_MM = 0.5
MAX_STONES = 3000
MAX_PATTERN = 12
MAX_NAME = 40

# A hole is this regular polygon: within 0.013 mm of a true circle at SS48. Design's own
# circles have a multiple of four points, so an odd number tells a hole from artwork.
CIRCLE_POINTS = 49
# After the stone in the name of an object of holes. Neither ends with the other, so
# any name the user gives a stone can be read back.
_NAME = " rhinestones"
_SINGLE = " single stones"
# An outline that turns more sharply than this gets a stone on the corner.
CORNER_DEGREES = 30
_CLOSE = 1e-6

TOO_MANY = f"This needs more than {MAX_STONES} stones. Increase the stone size or spacing."


def saved_stones():
    """The user's own stones, as {name: (stone diameter, hole diameter)}."""
    raw = config.load_settings().get("rhinestones")
    found = {}
    for item in raw if isinstance(raw, list) else ():
        try:
            name, stone, hole = check_stone(item["name"], item["stone_mm"], item["hole_mm"])
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            continue
        found[name] = (stone, hole)
    return dict(sorted(found.items(), key=lambda item: item[0].casefold()))


def check_stone(name, stone_mm, hole_mm):
    """One of the user's own stones as it is saved, or ValueError saying what to change."""
    name = " ".join(name.split())
    if not name or len(name) > MAX_NAME or not name.isprintable():
        raise ValueError(f"Enter a stone name of 1 to {MAX_NAME} characters.")
    if name.casefold() in (size.casefold() for size in SIZES):
        raise ValueError(f"{name} is a standard size. Enter another name.")
    for label, value in (("stone diameter", stone_mm), ("hole diameter", hole_mm)):
        _check_range(label, value, HOLE_MM)
    if hole_mm < stone_mm:
        raise ValueError("The hole is smaller than the stone. Enter a wider hole.")
    return name, float(stone_mm), float(hole_mm)


def save_stone(name, stone_mm, hole_mm):
    """Add a stone to the user's own, or change the one of that name. Returns its name."""
    name, stone_mm, hole_mm = check_stone(name, stone_mm, hole_mm)
    with config._SETTINGS_LOCK:
        stones = {key: value for key, value in saved_stones().items() if key.casefold() != name.casefold()}
        _write_stones({**stones, name: (stone_mm, hole_mm)})
    return name


def delete_stone(name):
    with config._SETTINGS_LOCK:
        _write_stones({key: value for key, value in saved_stones().items() if key != name})


def _write_stones(stones):
    data = config.load_settings()
    data["rhinestones"] = [{"name": name, "stone_mm": stone, "hole_mm": hole}
                           for name, (stone, hole) in stones.items()]
    config.save_settings(data)


def sizes():
    """Every stone to choose from: the standard sizes, then the user's own."""
    return {**SIZES, **saved_stones()}


def size_labels():
    return {name: f"{name} ({stone:g} mm)" for name, (stone, _hole) in sizes().items()}


def _check_range(name, value, limits):
    low, high = limits
    if isinstance(value, bool) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"Enter a {name} from {low:g} to {high:g} mm.")


@dataclasses.dataclass(frozen=True)
class Settings:
    size: str = DEFAULT_SIZE
    hole_mm: float = SIZES[DEFAULT_SIZE][1]
    spacing_mm: float = DEFAULT_SPACING_MM
    place: str = "edge"
    # Stones to repeat in order, as (size, hole diameter), in place of the one above.
    pattern: tuple = ()

    @property
    def stones(self):
        return self.pattern or ((self.size, self.hole_mm),)

    @property
    def pitch(self):
        """The least distance between the centers of two of the widest holes."""
        return max(hole for _size, hole in self.stones) + self.spacing_mm

    def apart(self, i, j):
        """The least distance between the centers of stones i and j of the pattern."""
        stones = self.stones
        return (stones[i % len(stones)][1] + stones[j % len(stones)][1]) / 2 + self.spacing_mm

    def check(self):
        if self.place not in PLACES:
            raise ValueError("Choose where to place the stones.")
        if len(self.pattern) > MAX_PATTERN:
            raise ValueError(f"A pattern can have up to {MAX_PATTERN} stones.")
        for _size, hole in self.stones:
            _check_range("hole diameter", hole, HOLE_MM)
        _check_range("spacing", self.spacing_mm, SPACING_MM)


class _Placed:
    """The holes so far, as (x, y, diameter), found by where they are."""

    def __init__(self, spacing, widest, holes=()):
        self.spacing = spacing
        self.cell = widest + spacing
        self.cells = {}
        for hole in holes:
            self._put(hole)

    def _key(self, x, y):
        return math.floor(x / self.cell), math.floor(y / self.cell)

    def _put(self, hole):
        self.cells.setdefault(self._key(*hole[:2]), []).append(hole)

    def add(self, x, y, diameter):
        """Place a hole unless it is too close to another. Returns whether it was placed."""
        column, row = self._key(x, y)
        for i in range(column - 1, column + 2):
            for j in range(row - 1, row + 2):
                for ox, oy, other in self.cells.get((i, j), ()):
                    if math.hypot(x - ox, y - oy) < (diameter + other) / 2 + self.spacing - _CLOSE:
                        return False
        self._put((x, y, diameter))
        return True


def _corners(points, closed):
    """The indices where the outline turns sharply."""
    count = len(points)
    found = []
    for i in range(count) if closed else range(1, count - 1):
        a, b, c = points[i - 1], points[i], points[(i + 1) % count]
        turn = math.atan2(c[1] - b[1], c[0] - b[0]) - math.atan2(b[1] - a[1], b[0] - a[0])
        if abs(math.remainder(turn, math.tau)) > math.radians(CORNER_DEGREES):
            found.append(i)
    return found


def _runs(length, settings):
    """Ways to fill a run that starts and ends with the pattern's first stone, closest
    first: the distance of each stone from the start, both ends included, and the most
    there could be."""
    count = len(settings.stones)
    steps = [settings.apart(i, i + 1) for i in range(count)]
    cycle = sum(steps)
    whole = int(length / cycle + _CLOSE)
    # Whole repeats, unless they would have to spread out by more than a quarter:
    # then the pattern stops part way, as at the corner of a short side.
    if whole and (count == 1 or length <= 1.25 * whole * cycle):
        most = whole * count
        choices = range(most, 0, -count)
    else:
        most, reach = 1, steps[0]
        while reach + settings.apart(most, 0) <= length + _CLOSE:
            most += 1
            reach += steps[(most - 1) % count]
        choices = range(most, 0, -1)
    for parts in choices:
        at = [0.0]
        for i in range(parts - 1):
            at.append(at[-1] + steps[i % count])
        at.append(at[-1] + settings.apart(parts - 1, 0))
        yield [distance * length / at[-1] for distance in at], most


def _along(points, closed, settings):
    """Stones along an outline, as (x, y, place in the pattern): one on each sharp corner
    and each open end, and the rest evenly spaced between them."""
    points = [p for i, p in enumerate(points) if not i or math.dist(p, points[i - 1]) > _CLOSE]
    if closed and len(points) > 1 and math.dist(points[0], points[-1]) <= _CLOSE:
        points.pop()
    if len(points) < 2:
        return [(*p, 0) for p in points]
    ring = points + points[:1] if closed else points
    at = [0.0]
    for a, b in zip(ring, ring[1:]):
        at.append(at[-1] + math.dist(a, b))
    length = at[-1]
    pitch = settings.apart(0, 0)
    if length / (min(hole for _size, hole in settings.stones) + settings.spacing_mm) > MAX_STONES:
        raise ValueError(TOO_MANY)

    def point(distance):
        if closed:
            distance %= length
        i = min(max(bisect.bisect_right(at, distance) - 1, 0), len(ring) - 2)
        t = (distance - at[i]) / (at[i + 1] - at[i])
        (ax, ay), (bx, by) = ring[i], ring[i + 1]
        return ax + (bx - ax) * t, ay + (by - ay) * t

    left, top, right, bottom = geometry.points_bounds(points)
    if closed and max(right - left, bottom - top) < pitch:
        # Room for one stone only: in the middle of the outline, not on one side.
        return [((left + right) / 2, (top + bottom) / 2, 0)]
    stops = [at[i] for i in _corners(points, closed)]
    if not closed:
        stops = [0.0, *stops, length]
    fixed = []
    for stop in stops:
        if all(math.dist(point(stop), point(other)) >= pitch for other in fixed):
            fixed.append(stop)
    if not closed and fixed[-1] != length and len(fixed) > 1:
        fixed[-1] = length      # the end matters more than a corner beside it
    if closed:
        fixed = fixed or [0.0]
        fixed.append(fixed[0] + length)
    centers = [(*point(stop), 0) for stop in (fixed[:-1] if closed else fixed)]
    for start, end in zip(fixed, fixed[1:]):
        for run, most in _runs(end - start, settings):
            parts = len(run) - 1
            placed = [point(start + distance) for distance in run]
            # On a curve the straight distance is shorter than the distance along it.
            # Past a quarter fewer, it is the outline doubling back: the overlap check
            # leaves out just those stones.
            if parts <= most * 0.75 or all(
                    math.dist(placed[i], placed[i + 1]) >= settings.apart(i, i + 1 if i + 1 < parts else 0) - _CLOSE
                    for i in range(parts)):
                centers.extend((*placed[i], i % len(settings.stones)) for i in range(1, parts))
                break
    return centers


def _spans(rings, top, step, rows):
    """Where each of `rows` level lines, `step` apart from `top` down, is inside the
    rings: a list of (left, right) per line."""
    crossings = [[] for _ in range(rows)]
    for ring in rings:
        for (ax, ay), (bx, by) in zip(ring, (*ring[1:], ring[0])):
            if ay > by:
                ax, ay, bx, by = bx, by, ax, ay
            # Half open, so a line through a corner crosses the outline once there.
            for row in range(max(math.ceil((ay - top) / step), 0), min(math.ceil((by - top) / step), rows)):
                crossings[row].append(ax + (bx - ax) * (top + row * step - ay) / (by - ay))
    return [list(zip(line[::2], line[1::2])) for line in map(sorted, crossings)]


def _on_line(spans, start, step):
    """The points `start` plus a multiple of `step` within the spans."""
    for left, right in spans:
        for i in range(math.ceil((left - start) / step - _CLOSE), math.floor((right - start) / step + _CLOSE) + 1):
            yield start + i * step


def _inset(rings, distance):
    return vector_regions.modify("Offset", (rings,), distance=-distance, join="round")


def _rooms(rings, settings):
    """Where the center of each size of hole can be: {hole diameter: rings}, widest first."""
    found = {hole: _inset(rings, hole / 2) for hole in sorted({hole for _size, hole in settings.stones}, reverse=True)}
    return {hole: room for hole, room in found.items() if room}


def _linear(rings, settings):
    """Straight rows, every other one shifted, kept inside the outline."""
    rooms = _rooms(rings, settings)
    if not rooms:
        return []
    left, top, right, bottom = geometry.points_bounds([p for room in rooms.values() for ring in room for p in ring])
    count, pitch = len(settings.stones), settings.pitch
    offsets = [0.0]
    for i in range(count):
        offsets.append(offsets[-1] + settings.apart(i, i + 1))
    cycle = offsets.pop()
    if len({hole for _size, hole in settings.stones}) == 1:
        step, stagger, middle = pitch * math.sqrt(3) / 2, pitch / 2, pitch
    else:       # rows of mixed sizes do not interlock
        step, stagger, middle = pitch, cycle / 2, cycle
    rows = int((bottom - top) / step) + 3
    best = []
    # Centered on a stone or between two, each way: whichever holds the most.
    for shift_x in (0, 0.5):
        for shift_y in (0, 0.5):
            x0, y0 = (left + right) / 2 + shift_x * middle, (top + bottom) / 2 - (rows // 2 + shift_y) * step
            spans = {hole: _spans(room, y0, step, rows + 1) for hole, room in rooms.items()}
            kept = []
            for row in range(rows + 1):
                start = x0 + row % 2 * stagger
                line = sorted((x, y0 + row * step, i) for i, (_size, hole) in enumerate(settings.stones) if hole in spans
                              for x in _on_line(spans[hole][row], start + offsets[i], cycle))
                kept.extend(reversed(line) if row % 2 else line)
                if len(kept) > 2 * MAX_STONES:
                    raise ValueError(TOO_MANY)
            if len(kept) > len(best):
                best = kept
    return best


def _radial(rings, settings):
    """Rows that follow the outline, each inside the last, then stones in the gaps left."""
    rooms = _rooms(rings, settings)
    centers, depth = [], max(hole for _size, hole in settings.stones) / 2
    while room := _inset(rings, depth):
        for ring in room:
            centers.extend(_along(ring, True, settings))
        if len(centers) > 2 * MAX_STONES:
            raise ValueError(TOO_MANY)
        depth += settings.pitch
    # Where rows meet, gaps wide enough for a stone are left. Trying points all over
    # the shape fills them: the overlap check keeps only the ones that fit.
    holes_of = [hole for _size, hole in settings.stones]
    for hole, room in rooms.items():
        left, top, _right, bottom = geometry.points_bounds([p for ring in room for p in ring])
        step = (hole + settings.spacing_mm) / 4
        for row, spans in enumerate(_spans(room, top, step, int((bottom - top) / step) + 1)):
            centers.extend((x, top + row * step, holes_of.index(hole)) for x in _on_line(spans, left, step))
        if len(centers) > 100 * MAX_STONES:
            raise ValueError(TOO_MANY)
    return centers


def _circle(x, y, diameter):
    return tuple((x + diameter / 2 * math.cos(math.tau * i / CIRCLE_POINTS),
                  y + diameter / 2 * math.sin(math.tau * i / CIRCLE_POINTS)) for i in range(CIRCLE_POINTS))


def holes(shape):
    """The stone holes of an object, as (x, y, diameter), or () for any other object."""
    if shape.kind not in ("Compound", "Path") or not shape.closed or shape.handles:
        return ()
    # Cached on the shape, which never changes: every click and count asks again.
    if "_stone_holes" not in shape.__dict__:
        object.__setattr__(shape, "_stone_holes", _find_holes(shape))
    return shape.__dict__["_stone_holes"]


def _find_holes(shape):
    if any(len(ring) != CIRCLE_POINTS for ring in (shape.contours or (shape.points,))):
        return ()
    found = []
    for path in shape.paths():
        x, y = (sum(axis) / CIRCLE_POINTS for axis in zip(*path.points))
        radii = [math.dist((x, y), point) for point in path.points]
        if max(radii) - min(radii) > 0.02 * max(radii):
            return ()
        found.append((x, y, 2 * sum(radii) / CIRCLE_POINTS))
    return tuple(found)


_last = None


def add_stones(shapes, selection, settings):
    """Stones on every selected shape, as (shapes, the new objects). The shapes they
    follow stay in the design with their action set to None, so the template is
    cut with the holes alone."""
    global _last
    selection = tuple(selection)
    # The canvas preview, the count and Apply ask for the same stones in turn.
    if _last and _last[0] is shapes and _last[1:3] == (selection, settings):
        return _last[3]
    settings.check()
    sources = [i for i in selection if not holes(shapes[i])]
    if not sources:
        raise ValueError("Select a shape or text to place stones on.")
    if any(shapes[i].sticker for i in sources):
        raise ValueError("Trace the placed image, then select the traced shape.")
    if settings.place != "edge":
        sources = [i for i in sources if all(path.closed for path in shapes[i].paths())]
        if not sources:
            raise ValueError("A fill needs a closed shape. Choose Edge for an open line.")
    there = [hole for shape in shapes if shape.visible for hole in holes(shape)]
    placed = _Placed(settings.spacing_mm, max([settings.pitch - settings.spacing_mm, *(hole[2] for hole in there)]),
                     there)
    out, added, total = list(shapes), [], 0
    group = model._next_group(shapes)
    for i in sources:
        shape = shapes[i]
        rings = tuple(path.points for path in shape.paths())
        if settings.place == "edge":
            centers = [center for path in shape.paths() for center in _along(path.points, path.closed, settings)]
        else:
            centers = (_linear if settings.place == "linear" else _radial)(rings, settings)
        circles = {}
        for x, y, which in centers:
            stone = settings.stones[which]
            if placed.add(x, y, stone[1]):
                circles.setdefault(stone, []).append(_circle(x, y, stone[1]))
                total += 1
        if total > MAX_STONES:
            raise ValueError(TOO_MANY)
        if not circles:
            continue
        # The sizes of a pattern move together.
        together = group if len(circles) > 1 else None
        group += len(circles) > 1
        added.extend(dataclasses.replace(
            model.compound_shape(found), stroke=shape.stroke, holder=shape.holder, layer=shape.layer,
            group=together, name=size + _NAME) for (size, _hole), found in circles.items())
        out[i] = dataclasses.replace(shape, action="None")
    if not added:
        raise ValueError("No stone fits. Choose a smaller stone or a larger shape.")
    result = tuple(out) + tuple(added), tuple(range(len(out), len(out) + len(added)))
    _last = (shapes, selection, settings, result)
    return result


def click(project, point, settings, layer=None):
    """A click with Place Single Stones on: take out the stone there, or put one there,
    with the other single stones of its size on `layer`, or on any layer for None.
    Returns the shapes and, for each object that was there, its new index or None."""
    shapes = tuple(project.shapes)
    same = tuple(range(len(shapes)))
    x, y = point
    for i in reversed(same):
        shape = shapes[i]
        if not model.shown(project, shape):
            continue
        hit = [n for n, (hx, hy, d) in enumerate(holes(shape)) if math.hypot(x - hx, y - hy) <= d / 2]
        if not hit:
            continue
        if model.has_locked(shapes, (i,), project.layers):
            raise ValueError(model.LOCKED_MESSAGE)
        left = [path for n, path in enumerate(shape.paths()) if n != hit[-1]]
        if left:
            return (*shapes[:i], model.styled_contours(left, shape, compound=True), *shapes[i + 1:]), same
        return shapes[:i] + shapes[i + 1:], tuple(None if n == i else n - (n > i) for n in same)
    settings = dataclasses.replace(settings, pattern=())
    settings.check()
    there = [hole for shape in shapes if shape.visible for hole in holes(shape)]
    if any(math.hypot(x - hx, y - hy) < (settings.hole_mm + d) / 2 + settings.spacing_mm - _CLOSE for hx, hy, d in there):
        raise ValueError("Too close to another stone. Click farther away or reduce the spacing.")
    if len(there) >= MAX_STONES:
        raise ValueError(f"The design has {MAX_STONES} stones, the most it can hold.")
    circle = _circle(x, y, settings.hole_mm)
    # Single stones of one size share an object, apart from the ones on a shape.
    name = settings.size + _SINGLE
    for i in reversed(same):
        shape = shapes[i]
        if (shape.name == name and shape.kind == "Compound" and shape.action == "Cut" and shape.group is None
                and (layer is None or model.layer_of(project, shape) == layer)
                and model.shown(project, shape) and not model.has_locked(shapes, (i,), project.layers)
                and holes(shape) and abs(holes(shape)[0][2] - settings.hole_mm) < 0.01):
            paths = (*shape.paths(), dataclasses.replace(shape.paths()[0], points=circle))
            return (*shapes[:i], model.styled_contours(paths, shape, compound=True), *shapes[i + 1:]), same
    return (*shapes, dataclasses.replace(model.compound_shape((circle,)), name=name)), same


def count(shapes):
    """How many stones the visible objects need: {(stone name or "", hole diameter): stones}."""
    found = {}
    for shape in shapes:
        if not shape.visible or shape.action == "None":
            continue
        size = next((shape.name.removesuffix(end) for end in (_NAME, _SINGLE) if shape.name.endswith(end)), "")
        for _x, _y, diameter in holes(shape):
            key = (size, round(diameter, 1))
            found[key] = found.get(key, 0) + 1
    return dict(sorted(found.items(), key=lambda item: (item[0][1], item[0][0])))


def _stones(number):
    return f"{number} stone" if number == 1 else f"{number} stones"


def pattern_text(pattern):
    """The pattern as the panel shows it, or what to do to make one."""
    return "Pattern: " + ", ".join(size for size, _hole in pattern) if pattern else "Pattern: one stone"


def summary(shapes, selection, settings, placing=False):
    """What the Rhinestones panel says under its settings: the stones Add Stones would
    place, or why it cannot, then the stones already in the design."""
    lines = []
    if placing:
        lines.append(f"Click the page to add {settings.size}. Click a stone to remove it.")
    elif not selection:
        lines.append("Select a shape or text to place stones on.")
    elif not all(holes(shapes[i]) for i in selection):
        try:
            out, made = add_stones(shapes, selection, settings)
            lines.append(f"Adds {_stones(sum(len(out[i].contours) for i in made))}.")
        except ValueError as error:
            lines.append(str(error))
    counted = count(shapes)
    if counted:
        lines.append("In this design: " + ", ".join(
            f"{number} {size} ({hole:g} mm holes)" if size else f"{number} in {hole:g} mm holes"
            for (size, hole), number in counted.items()))
    return "\n".join(lines)
