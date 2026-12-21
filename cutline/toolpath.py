"""Cut order, pass direction and seam overlap in sheet millimeters."""

from __future__ import annotations

import array
import collections
import ctypes
import dataclasses
import math
import threading

from . import _native
from .template import CutPath

PATH_ORDERS = {
    "design": "No Sort",
    "nearest": "Maximize Speed",
    "rollers": "Minimize Roller Movement",
}
PASS_ORDERS = {"sheet": "Repeat the sheet", "path": "Finish each path"}

WEED_LINES = {"none": "None", "horizontal": "Horizontal",
              "vertical": "Vertical", "grid": "Horizontal and vertical"}
_WEED_LABELS = frozenset(("Weed border", "Weed line"))


def is_weed_path(path):
    return path.label in _WEED_LABELS


def _gaps(intervals):
    """Return midpoints of gaps between disjoint projected contour bounds."""
    intervals = sorted(intervals)
    end = intervals[0][1]
    for lower, upper in intervals[1:]:
        if lower > end:
            yield (lower + end) / 2
        end = max(end, upper)


def weed_paths(paths, padding, lines):
    """Put a padded border and divider lines around the supplied contours."""
    if not math.isfinite(padding) or padding < 0 or lines not in WEED_LINES:
        raise ValueError("Choose a valid Weed Lines mode and a finite, nonnegative padding.")
    if not padding:
        if lines != "none":
            raise ValueError("Set positive Weed Border padding to add Weed Lines.")
        return ()
    bounds = []
    for path in paths:
        if path.points:
            x, y = zip(*path.points)
            bounds.append((min(x), min(y), max(x), max(y)))
    if not bounds:
        raise ValueError("Weed Border requires cut geometry.")
    left = min(b[0] for b in bounds) - padding
    top = min(b[1] for b in bounds) - padding
    right = max(b[2] for b in bounds) + padding
    bottom = max(b[3] for b in bounds) + padding
    extras = []
    if lines in ("horizontal", "grid"):
        extras.extend(CutPath(((left, y), (right, y)), False, "Weed line")
                      for y in _gaps((b[1], b[3]) for b in bounds))
    if lines in ("vertical", "grid"):
        extras.extend(CutPath(((x, top), (x, bottom)), False, "Weed line")
                      for x in _gaps((b[0], b[2]) for b in bounds))
    extras.append(CutPath(((left, top), (right, top), (right, bottom), (left, bottom)), True,
                          "Weed border"))
    return tuple(extras)



def _lead(points, distance):
    """Return points along a contour up to distance, limited to one lap."""
    lead = [points[0]]
    for a, b in zip(points, points[1:]):
        length = math.dist(a, b)
        if length == 0:
            continue
        if distance < length:
            fraction = distance / length
            lead.append(tuple(x + (y - x) * fraction for x, y in zip(a, b)))
            break
        lead.append(b)
        distance -= length
        if distance == 0:
            break
    return tuple(lead)


SOFTWARE_OVERCUT_MM = 0.1   # Studio's 2 plotter units; see CutSettings.software_overcut


def _extend(vertices, distance):
    """The run with a straight lead-in before its first edge and a lead-out past its last edge."""
    def step(a, b):
        length = math.dist(a, b)
        return ((b[0] - a[0]) / length * distance, (b[1] - a[1]) / length * distance) if length else None
    first = next((d for a, b in zip(vertices, vertices[1:]) if (d := step(a, b))), None)
    last = next((d for a, b in zip(vertices[-2::-1], vertices[::-1]) if (d := step(a, b))), None)
    if first is None or last is None:
        return vertices
    start, end = vertices[0], vertices[-1]
    return ((start[0] - first[0], start[1] - first[1]), *vertices, (end[0] + last[0], end[1] + last[1]))


def _edges(points, closed):
    next_vertices = points[1:] + (points[:1] if closed else ())
    return tuple(zip(points, next_vertices))


def _inside(point, edges):
    x, y = point
    return sum((a[1] > y) != (b[1] > y)
               and x < a[0] + (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1])
               for a, b in edges) % 2 == 1


_NATIVE_ORDER_MODES = {"design": 0, "nearest": 1, "rollers": 2}
_NATIVE_FLAG_INTERIOR_FIRST = 1
# The native core takes integer coordinates only up to this magnitude, where
# products of coordinate differences are exact in a double.
_NATIVE_INT_LIMIT = 1 << 25
_NATIVE_STATUS = {
    1: "a required pointer was null",
    2: "the path order is not known",
    3: "the path offsets do not match the coordinates",
    4: "a coordinate is not finite",
    5: "the native library hit an internal error",
}
_UINT32_CODE = "I" if array.array("I").itemsize == 4 else "L"
_NATIVE_LOCK = threading.Lock()
_native_bound_lib = None
_native_order_fn = None
_native_depths_fn = None


def _native_functions():
    global _native_bound_lib, _native_order_fn, _native_depths_fn
    lib = _native.require()
    with _NATIVE_LOCK:
        if lib is not _native_bound_lib:
            try:
                order_fn = lib.cutline_core_order_paths
                order_fn.argtypes = [
                    ctypes.POINTER(ctypes.c_double),
                    ctypes.c_size_t,
                    ctypes.POINTER(ctypes.c_uint32),
                    ctypes.POINTER(ctypes.c_uint8),
                    ctypes.c_size_t,
                    ctypes.c_uint32,
                    ctypes.c_uint32,
                    ctypes.c_double,
                    ctypes.c_double,
                    ctypes.POINTER(ctypes.c_uint32),
                ]
                order_fn.restype = ctypes.c_int

                depths_fn = lib.cutline_core_interior_depths
                depths_fn.argtypes = [
                    ctypes.POINTER(ctypes.c_double),
                    ctypes.c_size_t,
                    ctypes.POINTER(ctypes.c_uint32),
                    ctypes.POINTER(ctypes.c_uint8),
                    ctypes.c_size_t,
                    ctypes.POINTER(ctypes.c_uint32),
                ]
                depths_fn.restype = ctypes.c_int
            except AttributeError:
                raise _native.NativeMissing(_native.MISSING_MESSAGE) from None
            _native_bound_lib = lib
            _native_order_fn = order_fn
            _native_depths_fn = depths_fn
        return _native_order_fn, _native_depths_fn


def _native_coord(value):
    """Return a coordinate for the native core, or raise for one it cannot take exactly."""
    if isinstance(value, int):
        if not -_NATIVE_INT_LIMIT <= value <= _NATIVE_INT_LIMIT:
            raise ValueError(
                f"integer coordinate {value} is beyond the {_NATIVE_INT_LIMIT} limit; use floats")
        return value
    return float(value)


def _pack_native_contours(contours):
    coords = array.array("d")
    offsets = array.array(_UINT32_CODE, (0,))
    closed = bytearray(len(contours))
    total = 0
    for idx, (_, points, is_closed) in enumerate(contours):
        if not points:
            raise ValueError("each path needs at least one point")
        for point in points:
            if len(point) != 2:
                raise ValueError("each point must be a 2D (x, y) pair")
            x, y = point
            coords.append(_native_coord(x))
            coords.append(_native_coord(y))
        total += len(points)
        if total > 0xFFFFFFFF:
            raise ValueError("the paths have too many points to order")
        offsets.append(total)
        closed[idx] = 1 if is_closed else 0
    return coords, offsets, closed


def _interior_depths(contours):
    """Count the strict parents of each contour, keyed by its index.

    A path that touches or crosses a border is not counted as inside it. The
    native core runs the tests.
    """
    _, depths_fn = _native_functions()
    count = len(contours)
    if count == 0:
        return {}
    coords, offsets, closed = _pack_native_contours(contours)
    c_coords = (ctypes.c_double * len(coords)).from_buffer(coords)
    c_offsets = (ctypes.c_uint32 * len(offsets)).from_buffer(offsets)
    c_closed = (ctypes.c_uint8 * count).from_buffer(closed)
    out = array.array(_UINT32_CODE, (0,)) * count
    c_out = (ctypes.c_uint32 * count).from_buffer(out)
    status = depths_fn(c_coords, len(coords), c_offsets, c_closed, count, c_out)
    if status != 0:
        _native.raise_status("Finding nested paths", status, _NATIVE_STATUS)
    return {contours[i][0]: int(out[i]) for i in range(count)}


def _native_order_paths(contours, settings, start):
    """Return the contours in cutting order, as the native core orders them."""
    order_fn, _ = _native_functions()
    mode = _NATIVE_ORDER_MODES.get(settings.path_order)
    if mode is None:
        raise ValueError("Unknown path or pass order.")
    if len(start) != 2:
        raise ValueError("both points must have the same number of dimensions")
    sx, sy = start
    count = len(contours)
    if count == 0:
        return list(contours)
    coords, offsets, closed = _pack_native_contours(contours)
    c_coords = (ctypes.c_double * len(coords)).from_buffer(coords)
    c_offsets = (ctypes.c_uint32 * len(offsets)).from_buffer(offsets)
    c_closed = (ctypes.c_uint8 * count).from_buffer(closed)
    out = array.array(_UINT32_CODE, (0,)) * count
    c_out = (ctypes.c_uint32 * count).from_buffer(out)
    flags = (_NATIVE_FLAG_INTERIOR_FIRST
             if settings.interior_first or settings.delicate_media else 0)
    status = order_fn(c_coords, len(coords), c_offsets, c_closed, count, mode, flags,
                      float(sx), float(sy), c_out)
    if status != 0:
        _native.raise_status("Ordering the cut paths", status, _NATIVE_STATUS)
    return [contours[i] for i in out]


def _alternate_winding(contours):
    """Keep authored starts and alternate drag direction on closed contours."""
    clockwise = None
    for i, points, closed in contours:
        area = (sum(a[0] * b[1] - b[0] * a[1] for a, b in _edges(points, True))
                if closed else 0)
        if area:
            if clockwise is not None and (area > 0) != clockwise:
                points = points[:1] + points[1:][::-1]
            clockwise = not (area > 0) if clockwise is None else not clockwise
        yield i, points, closed


_SCHEDULES: collections.OrderedDict = collections.OrderedDict()
_SCHEDULES_LOCK = threading.Lock()


def schedule(paths, settings, start=(0.0, 0.0)):
    """Return (source index, pen-down vertices) in the order the cutter uses.

    Building a job schedules the same paths many times (once for the stream,
    then once for each verification and liveness probe), so recent results
    are kept, keyed on the paths, every setting, and the start.
    """
    try:
        key = (tuple(paths), dataclasses.astuple(settings), tuple(start))
        hash(key)
    except TypeError:
        return _schedule(paths, settings, start)
    with _SCHEDULES_LOCK:
        if key in _SCHEDULES:
            _SCHEDULES.move_to_end(key)
            return _SCHEDULES[key]
    result = _schedule(paths, settings, start)
    with _SCHEDULES_LOCK:
        _SCHEDULES[key] = result
        while len(_SCHEDULES) > 16:
            _SCHEDULES.popitem(last=False)
    return result


def _schedule(paths, settings, start):
    """Return (source index, pen-down vertices) in the order the cutter uses.

    The nearest-start strategy is based on inkscape-silhouette's
    StrategyMinTraveling.py. It keeps each contour's authored entry and winding.
    Pass grouping and seam overlap follow sendto_silhouette.py's
    multipassOvercut. Each overlap follows the source contour.
    """
    artwork = []
    weeding = []
    for i, path in enumerate(paths):
        if path.points:
            contour = (i, tuple(path.points), path.closed)
            (weeding if is_weed_path(path) else artwork).append(contour)
    contours = _native_order_paths(artwork, settings, start)
    if settings.delicate_media:
        contours = list(_alternate_winding(contours))
    contours.extend(weeding)

    def motion(points, closed, first_pass, pass_count):
        path = points + (points[0],) if closed else points
        runs = tuple(tuple(reversed(path)) if settings.alternate_direction and n % 2 else path
                     for n in range(first_pass, first_pass + pass_count))
        vertices = runs[0]
        for run in runs[1:]:
            vertices += run[1:]
        if closed and settings.overcut_mm:
            prefix = _lead(tuple(reversed(runs[0])), settings.overcut_mm)
            suffix = _lead(runs[-1], settings.overcut_mm)
            vertices = tuple(reversed(prefix[1:])) + vertices + suffix[1:]
        if closed and settings.software_overcut:
            vertices = _extend(vertices, SOFTWARE_OVERCUT_MM)
        return vertices

    if settings.pass_order == "path":
        traversals = []
        for i, points, closed in contours:
            repeats = settings.passes if closed or settings.alternate_direction else 1
            for start_pass in range(0, settings.passes, repeats):
                traversals.append((i, motion(points, closed, start_pass, repeats)))
        return tuple(traversals)
    return tuple((i, motion(points, closed, pass_index, 1))
                 for pass_index in range(settings.passes) for i, points, closed in contours)
