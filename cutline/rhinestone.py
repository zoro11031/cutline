"""Rhinestone templates: holes for stones along a shape's edge or filling it.

Each hole is a cut circle a little wider than its stone, so a stone brushed over
the template drops in. The holes of one source shape are one compound path, so
they move, save, and send like any other object, and Release Compound Path
separates them.

No two holes are closer than the spacing, counting the stones already in the
design, because the strip of template between two holes that touch falls out.
"""

from __future__ import annotations

import bisect
import dataclasses
import math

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

# A hole is this regular polygon: within 0.013 mm of a true circle at SS48. Design's own
# circles have a multiple of four points, so an odd number tells a hole from artwork.
CIRCLE_POINTS = 49
# An outline that turns more sharply than this gets a stone on the corner.
CORNER_DEGREES = 30
_CLOSE = 1e-6

TOO_MANY = f"This needs more than {MAX_STONES} stones. Increase the stone size or spacing."


@dataclasses.dataclass(frozen=True)
class Settings:
    size: str = DEFAULT_SIZE
    hole_mm: float = SIZES[DEFAULT_SIZE][1]
    spacing_mm: float = DEFAULT_SPACING_MM
    place: str = "edge"

    @property
    def pitch(self):
        """The least distance between the centers of two holes."""
        return self.hole_mm + self.spacing_mm

    def check(self):
        if self.size not in SIZES or self.place not in PLACES:
            raise ValueError("Choose a stone size and where to place the stones.")
        for name, value, (low, high) in (("hole diameter", self.hole_mm, HOLE_MM),
                                         ("spacing", self.spacing_mm, SPACING_MM)):
            if not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f"Enter a {name} from {low:g} to {high:g} mm.")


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


def _along(points, closed, pitch):
    """Centers along an outline: one on each sharp corner and each open end, and the
    rest evenly spaced between them, at least `pitch` apart."""
    points = [p for i, p in enumerate(points) if not i or math.dist(p, points[i - 1]) > _CLOSE]
    if closed and len(points) > 1 and math.dist(points[0], points[-1]) <= _CLOSE:
        points.pop()
    if len(points) < 2:
        return points
    ring = points + points[:1] if closed else points
    at = [0.0]
    for a, b in zip(ring, ring[1:]):
        at.append(at[-1] + math.dist(a, b))
    length = at[-1]
    if length / pitch > MAX_STONES:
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
        return [((left + right) / 2, (top + bottom) / 2)]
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
    centers = [point(stop) for stop in (fixed[:-1] if closed else fixed)]
    for start, end in zip(fixed, fixed[1:]):
        most = int((end - start) / pitch + _CLOSE)
        for parts in range(most, 1, -1):
            run = [point(start + (end - start) * i / parts) for i in range(parts + 1)]
            # On a curve the straight distance is shorter than the distance along it.
            # Past a quarter fewer, it is the outline doubling back: the overlap check
            # leaves out just those stones.
            if parts <= most * 0.75 or all(math.dist(a, b) >= pitch - _CLOSE for a, b in zip(run, run[1:])):
                centers.extend(run[1:-1])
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


def _linear(rings, settings):
    """Straight rows, every other one shifted by half a stone, kept inside the outline."""
    room = _inset(rings, settings.hole_mm / 2)
    if not room:
        return []
    left, top, right, bottom = geometry.points_bounds([p for ring in room for p in ring])
    pitch, step = settings.pitch, settings.pitch * math.sqrt(3) / 2
    rows = int((bottom - top) / step) + 3
    best = []
    # Centered on a stone or between two, each way: whichever holds the most.
    for shift_x in (0, 0.5):
        for shift_y in (0, 0.5):
            x0, y0 = (left + right) / 2 + shift_x * pitch, (top + bottom) / 2 - (rows // 2 + shift_y) * step
            kept = []
            for row, spans in enumerate(_spans(room, y0, step, rows + 1)):
                line = [(x, y0 + row * step) for x in _on_line(spans, x0 + row % 2 / 2 * pitch, pitch)]
                kept.extend(reversed(line) if row % 2 else line)
                if len(kept) > 2 * MAX_STONES:
                    raise ValueError(TOO_MANY)
            if len(kept) > len(best):
                best = kept
    return best


def _radial(rings, settings):
    """Rows that follow the outline, each inside the last, then stones in the gaps left."""
    centers, depth = [], settings.hole_mm / 2
    room = widest = _inset(rings, depth)
    while room:
        for ring in room:
            centers.extend(_along(ring, True, settings.pitch))
        if len(centers) > 2 * MAX_STONES:
            raise ValueError(TOO_MANY)
        depth += settings.pitch
        room = _inset(rings, depth)
    if not widest:
        return []
    # Where rows meet, gaps wide enough for a stone are left. Trying points all over
    # the shape fills them: the overlap check keeps only the ones that fit.
    left, top, _right, bottom = geometry.points_bounds([p for ring in widest for p in ring])
    step = settings.pitch / 4
    for row, spans in enumerate(_spans(widest, top, step, int((bottom - top) / step) + 1)):
        centers.extend((x, top + row * step) for x in _on_line(spans, left, step))
    return centers


def _circle(x, y, diameter):
    return tuple((x + diameter / 2 * math.cos(math.tau * i / CIRCLE_POINTS),
                  y + diameter / 2 * math.sin(math.tau * i / CIRCLE_POINTS)) for i in range(CIRCLE_POINTS))


def holes(shape):
    """The stone holes of an object, as (x, y, diameter), or () for any other object."""
    if shape.kind not in ("Compound", "Path") or not shape.closed or shape.handles:
        return ()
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
    placed = _Placed(settings.spacing_mm, max([settings.hole_mm, *(hole[2] for hole in there)]), there)
    out, added, total = list(shapes), [], 0
    for i in sources:
        shape = shapes[i]
        rings = tuple(path.points for path in shape.paths())
        if settings.place == "edge":
            centers = [center for path in shape.paths() for center in _along(path.points, path.closed, settings.pitch)]
        else:
            centers = (_linear if settings.place == "linear" else _radial)(rings, settings)
        circles = [_circle(x, y, settings.hole_mm) for x, y in centers if placed.add(x, y, settings.hole_mm)]
        total += len(circles)
        if total > MAX_STONES:
            raise ValueError(TOO_MANY)
        if not circles:
            continue
        added.append(dataclasses.replace(
            model.compound_shape(circles), stroke=shape.stroke, holder=shape.holder, layer=shape.layer,
            name=f"{settings.size} rhinestones"))
        out[i] = dataclasses.replace(shape, action="None")
    if not added:
        raise ValueError("No stone fits. Choose a smaller stone or a larger shape.")
    result = tuple(out) + tuple(added), tuple(range(len(out), len(out) + len(added)))
    _last = (shapes, selection, settings, result)
    return result


def count(shapes):
    """How many stones the visible objects need: {(size name or "", hole diameter): stones}."""
    found = {}
    for shape in shapes:
        if not shape.visible or shape.action == "None":
            continue
        size = shape.name.split(" ")[0]
        size = size if size in SIZES else ""
        for _x, _y, diameter in holes(shape):
            key = (size, round(diameter, 1))
            found[key] = found.get(key, 0) + 1
    return dict(sorted(found.items(), key=lambda item: (item[0][1], item[0][0])))


def _stones(number):
    return f"{number} stone" if number == 1 else f"{number} stones"


def summary(shapes, selection, settings):
    """What the Rhinestones panel says under its settings: the stones Add Stones would
    place, or why it cannot, then the stones already in the design."""
    lines = []
    if not selection:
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
