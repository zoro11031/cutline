"""Nest Job: pack the objects of a whole job onto the sheet without changing the design.

As with Matrix Copy, the layout exists only in the job. The artwork that Send holds stays as
drawn, so Edit in Design opens the original. Nest in Design moves the objects themselves.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

from . import nesting

ROTATIONS = {1: "None", 2: "180°", 4: "90°", 8: "45°"}
MAX_PADDING_MM = 50.0
MAX_MARGIN_MM = 100.0

REGISTRATION_ERROR = "Nest Job cuts without registration marks. Turn off Scan for printed marks or remove the layout."
REGISTRATION_NOTE = "A nested job is cut without registration marks. Scan for printed marks will be turned off."
DESIGN_NOTE = "Only this job is nested. The design stays as drawn."
CONTROL_NAMES = {"rotations": "Rotations", "padding": "Padding", "margin": "Edge margin",
                 "interlock": "Interlock shapes"}
HELP = {
    "rotations": "The angles objects may be turned by. None keeps the grain of the material.",
    "padding": "The space left between objects.",
    "margin": "How far the objects stay from the edge of the sheet.",
    "interlock": "Fits small shapes into the gaps and holes of larger ones.",
}


@dataclass(frozen=True)
class Options:
    rotations: int = 4
    padding: float = 1.0
    margin: float = 5.0
    interlock: bool = True

    def problem(self):
        if self.rotations not in ROTATIONS:
            return "Choose one of the listed rotations."
        if not (math.isfinite(self.padding) and 0 <= self.padding <= MAX_PADDING_MM):
            return f"Set the padding from 0 to {MAX_PADDING_MM:g} mm."
        if not (math.isfinite(self.margin) and 0 <= self.margin <= MAX_MARGIN_MM):
            return f"Set the edge margin from 0 to {MAX_MARGIN_MM:g} mm."
        return None


@dataclass(frozen=True)
class Layout:
    """`units` are the path numbers that move as one; `places` the angle, the point turned about
    and the move of each, or None for one that does not fit."""
    units: tuple
    places: tuple

    @property
    def left_out(self):
        return sum(place is None for place in self.places)

    def describe(self):
        count = len(self.units)
        return f"{count} {'object' if count == 1 else 'objects'} nested"


def _units(paths):
    """Path numbers grouped by what must move as one: an object, a group, and whatever touches
    or lies inside something else, since a file does not say why it was drawn there."""
    objects = {}
    for number, path in enumerate(paths):
        if path.points:
            objects.setdefault(("path", number) if path.shape is None else ("shape", path.shape), []).append(number)
    members = list(objects.values())
    parts = [nesting.part([paths[i] for i in numbers],
                          holes=all(paths[i].closed and paths[i].kerf for i in numbers)) for numbers in members]
    root = nesting.touching(parts)

    def find(i):
        while root[i] != i:
            i = root[i]
        return i

    groups = {}
    for i, numbers in enumerate(members):
        group = paths[numbers[0]].group
        if group is not None:
            a, b = find(i), find(groups.setdefault(group, i))
            root[max(a, b)] = min(a, b)
    units = {}
    for i, numbers in enumerate(members):
        together, ground = units.setdefault(find(i), ([], []))
        together.extend(numbers)
        ground.append(parts[i])
    return [(tuple(sorted(numbers)), ground) for numbers, ground in units.values()]


_last = (None, None, None)   # the job is rebuilt on every settings change, mostly with the same layout


def arrange(artwork, options, sheet_mm):
    """The Layout for `artwork` on a sheet (width, height), or ValueError saying what to change."""
    global _last
    if problem := options.problem():
        raise ValueError(problem)
    asked = (options, tuple(sheet_mm))
    paths, settings, layout = _last
    if paths is artwork.paths and settings == asked:
        return layout
    units = _units(artwork.paths)
    if not units:
        raise ValueError("This file has no cut lines to nest.")
    width, height = (side - 2 * options.margin for side in sheet_mm)
    if width <= 0 or height <= 0:
        raise ValueError("The edge margin leaves no room on the sheet. Reduce the margin.")
    # Padding is kept between objects only: the margin is the whole space at the edges.
    half = options.padding / 2
    area = (options.margin - half, options.margin - half, width + options.padding, height + options.padding)
    ground = [parts for _numbers, parts in units]
    results = [nesting.pack(ground, area, padding=options.padding, rotations=options.rotations, boxes=boxes)
               for boxes in ((False, True) if options.interlock else (True,))]
    layouts = []
    for places in results:
        moves, end = [], 0.0
        for (numbers, _parts), place in zip(units, places):
            if place is None:
                moves.append(None)
                continue
            points = [point for i in numbers for point in artwork.paths[i].points]
            x0, y0, x1, y1 = _box(points)
            angle, x, y = place
            center = ((x0 + x1) / 2, (y0 + y1) / 2)
            turned = _box(_turn(points, angle, center))
            moves.append((angle, center, (x - turned[0], y - turned[1])))
            end = max(end, y + turned[3] - turned[1])
        layouts.append((sum(move is None for move in moves), round(end, 3), len(layouts), moves))
    layout = Layout(tuple(numbers for numbers, _parts in units), tuple(min(layouts)[3]))
    _last = (artwork.paths, asked, layout)
    return layout


def _box(points):
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return min(xs), min(ys), max(xs), max(ys)


def _turn(points, angle, center):
    if not angle:
        return points
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    cx, cy = center
    return [(cx + c * (x - cx) - s * (y - cy), cy + s * (x - cx) + c * (y - cy)) for x, y in points]


def apply(artwork, layout):
    """`artwork` with its objects where `layout` puts them. Paths keep their order and numbers."""
    paths = list(artwork.paths)
    for numbers, place in zip(layout.units, layout.places):
        if place is None:
            continue
        angle, center, (dx, dy) = place
        for i in numbers:
            paths[i] = replace(paths[i], points=tuple(
                (x + dx, y + dy) for x, y in _turn(paths[i].points, angle, center)))
    return replace(artwork, paths=tuple(paths))


def _too_many(layout):
    count, left = len(layout.units), layout.left_out
    if count == 1:
        return "The artwork does not fit on the sheet. Choose a larger sheet or reduce the edge margin."
    return (f"{left} of {count} objects {'does' if left == 1 else 'do'} not fit. Choose a larger sheet, or reduce "
            "the padding or edge margin.")


def nested(artwork, options, sheet_mm):
    """(the nested artwork, its Layout) for the job. Raises ValueError unless every object fits."""
    layout = arrange(artwork, options, sheet_mm)
    if layout.left_out:
        raise ValueError(_too_many(layout))
    return apply(artwork, layout), layout


def in_job(artwork, options, sheet_mm):
    """`artwork` as the job cuts it: nested when `options` are set."""
    return artwork if options is None else nested(artwork, options, sheet_mm)[0]


def preview(artwork, options, sheet_mm):
    """(the nested artwork, summary, usable) for the Nest Job window. Only the objects that fit are drawn."""
    layout = arrange(artwork, options, sheet_mm)
    moved = apply(artwork, layout)
    if not layout.left_out:
        length = max(y for path in moved.paths for _x, y in path.points)
        return moved, f"{layout.describe()}, down to {length:.0f} mm from the top of the sheet", True
    fits = {i for numbers, place in zip(layout.units, layout.places) if place for i in numbers}
    return (replace(moved, paths=tuple(path for i, path in enumerate(moved.paths) if i in fits)),
            _too_many(layout), False)


def registration_errors(layout):
    """Why a job that scans marks cannot be cut with this Layout (None without Nest Job)."""
    return [REGISTRATION_ERROR] if layout is not None else []


def button_label(options):
    """Send's button: that a layout is set, so moved objects are never a surprise."""
    return "Nest Job…" if options is None else "Nest Job: On…"
