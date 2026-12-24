"""Nesting by outline (rust/cutline_core/src/nest_outline.rs), for Design and for Send.

A unit is what moves as one: a list of parts. A part is one object's rings, and only a part's
own rings can leave a hole in it, so a score line drawn inside a card does not open the card up.
"""

from __future__ import annotations

import array
import ctypes
from dataclasses import dataclass
import math

from . import _native

CLOSED, HOLES = 1, 2
# An open path whose ends are this close is an outline left unclosed.
CLOSE_MM = 0.1

_STATUS = {
    1: "a required pointer was null",
    2: "the outlines do not match the coordinates",
    3: "a coordinate, the area or the padding is not finite",
    4: "too many rotations; the most is 3600",
    5: "the native library hit an internal error",
}
_bound_lib: object | None = None


def _native_nest() -> ctypes.CDLL:
    lib = _native.require()
    global _bound_lib
    if lib is not _bound_lib:
        doubles, bytes_, numbers = (ctypes.POINTER(kind) for kind in (ctypes.c_double, ctypes.c_uint8, ctypes.c_uint32))
        rings = [doubles, ctypes.c_size_t, numbers, bytes_, numbers, ctypes.c_size_t]
        lib.cutline_nest_outlines.argtypes = [
            *rings, numbers, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_size_t,
            *[ctypes.c_double] * 5,
            ctypes.c_uint32, ctypes.c_uint8, bytes_, doubles, doubles]
        lib.cutline_nest_outlines.restype = ctypes.c_int32
        lib.cutline_nest_touching.argtypes = [*rings, ctypes.c_size_t, numbers]
        lib.cutline_nest_touching.restype = ctypes.c_int32
        _bound_lib = lib
    return lib


@dataclass(frozen=True)
class Part:
    rings: tuple        # of (points, closed)
    holes: bool = False  # what its inner rings enclose is waste that other shapes may use


def _hull(points):
    points = sorted(set(points))
    if len(points) < 3:
        return points
    half = []
    for ordered in (points, points[::-1]):
        line = []
        for p in ordered:
            while len(line) > 1 and ((line[-1][0] - line[-2][0]) * (p[1] - line[-2][1])
                                     - (line[-1][1] - line[-2][1]) * (p[0] - line[-2][0])) <= 0:
                line.pop()
            line.append(p)
        half += line[:-1]
    return half


def around(paths, reach):
    """Rings that together hold everything within `reach` of the lines of `paths`."""
    turns = [math.tau * i / 16 for i in range(16)]
    wide = reach / math.cos(math.pi / 16)
    circle = [(wide * math.cos(turn), wide * math.sin(turn)) for turn in turns]
    return tuple((tuple(_hull([(x + dx, y + dy) for x, y in {a, b} for dx, dy in circle])), True)
                 for path in paths if path.points
                 for a, b in zip(path.points, (*path.points[1:], path.points[0] if path.closed else path.points[-1])))


def bounds(parts):
    points = [point for item in parts for ring, _closed in item.rings for point in ring]
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return min(xs), min(ys), max(xs), max(ys)


def turned(points, angle, center):
    if not angle:
        return points
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    cx, cy = center
    return [(cx + c * (x - cx) - s * (y - cy), cy + s * (x - cx) + c * (y - cy)) for x, y in points]


def move(parts, place):
    """How a `place` from pack() moves the unit `parts` belong to: (angle, center, (dx, dy))."""
    angle, x, y = place
    x0, y0, x1, y1 = bounds(parts)
    center = (x0 + x1) / 2, (y0 + y1) / 2
    points = turned([point for item in parts for ring, _closed in item.rings for point in ring], angle, center)
    return angle, center, (x - min(px for px, _ in points), y - min(py for _, py in points))


def part(paths, holes=False, *, spread=False):
    """The Part one object's paths (points, closed) cover, or None if they have no points.

    Several open paths are the dashes of an outline or the lines of a fill, whose gaps are not
    free, so all the ground they span counts. `spread` says the same of closed ones, such as dots."""
    rings, loose = [], []
    for path in paths:
        if not path.points:
            continue
        if spread:
            loose.append(path.points)
        elif path.closed or (len(path.points) > 3 and math.dist(path.points[0], path.points[-1]) <= CLOSE_MM):
            rings.append((path.points, True))
        else:
            loose.append(path.points)
    if len(loose) == 1 and not spread:
        rings.append((loose[0], False))
    elif loose:
        rings.append((_hull([point for points in loose for point in points]), True))
    return Part(tuple(rings), holes and not loose) if rings else None


def _packed(parts):
    coords, offsets, flags, owner = array.array("d"), [0], [], []
    for number, item in enumerate(parts):
        for points, closed in item.rings:
            for x, y in points:
                coords.append(x)
                coords.append(y)
            offsets.append(len(coords) // 2)
            flags.append((CLOSED if closed else 0) | (HOLES if item.holes else 0))
            owner.append(number)
    return ((ctypes.c_double * len(coords)).from_buffer(coords), len(coords), (ctypes.c_uint32 * len(offsets))(*offsets),
            (ctypes.c_uint8 * len(flags))(*flags), (ctypes.c_uint32 * len(owner))(*owner), len(owner))


def pack(units, area, *, padding=1.0, rotations=4, border=None, fixed=(), boxes=False):
    """Where each unit goes in `area` (x, y, w, h), as (angle, x, y): turned about the middle of
    its bounds, then moved so its bounds start at (x, y). None for a unit that does not fit.

    `border` is a Part whose material the units must also stay inside. Units stay `padding`
    apart, `padding` from the `fixed` Parts, and half of it from the edges; with
    `boxes` it is their bounding boxes that do."""
    parts = [*([border] if border else []), *fixed, *(item for unit in units for item in unit)]
    owner = [*([0] * (len(parts) - sum(map(len, units)))), *(number for number, unit in enumerate(units) for _ in unit)]
    count = len(units)
    placed, angles, at = (ctypes.c_uint8 * count)(), (ctypes.c_double * count)(), (ctypes.c_double * (2 * count))()
    status = _native_nest().cutline_nest_outlines(
        *_packed(parts), (ctypes.c_uint32 * len(owner))(*owner), len(parts), count, 1 if border else 0, len(fixed),
        *map(float, area), float(padding), max(1, int(rotations)), int(boxes), placed, angles, at)
    if status:
        _native.raise_status("Nesting", status, _STATUS)
    return [(angles[u], at[2 * u], at[2 * u + 1]) if placed[u] else None for u in range(count)]


def touching(parts):
    """For each part, the first of the parts it touches or shares ground with, directly or through others."""
    if not parts:
        return []
    out = (ctypes.c_uint32 * len(parts))()
    status = _native_nest().cutline_nest_touching(*_packed(parts), len(parts), out)
    if status:
        _native.raise_status("Nesting", status, _STATUS)
    return list(out)
