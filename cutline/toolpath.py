"""Cut order, pass direction and seam overlap in sheet millimeters."""

from __future__ import annotations

import array
import collections
import ctypes
import dataclasses
import math
import threading
from itertools import chain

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


def _orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _touches(a, b, p):
    return (abs(_orient(a, b, p)) <= 1e-9
            and all(min(x, y) - 1e-9 <= z <= max(x, y) + 1e-9
                    for x, y, z in zip(a, b, p)))


def _intersects(a, b, c, d):
    return ((_orient(a, b, c) * _orient(a, b, d) < 0
             and _orient(c, d, a) * _orient(c, d, b) < 0)
            or _touches(a, b, c) or _touches(a, b, d)
            or _touches(c, d, a) or _touches(c, d, b))


def _inside(point, edges):
    x, y = point
    return sum((a[1] > y) != (b[1] > y)
               and x < a[0] + (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1])
               for a, b in edges) % 2 == 1


def _plain(points):
    """True when every coordinate is a 2-D float or int that _EdgeIndex's bounds cover.

    Outside 1e-100..1e100 a product in _orient can underflow or overflow, and an
    int beyond 2**53 rounds on its way to a float; those contours meet their
    borders the slow way.
    """
    for point in points:
        if len(point) != 2:
            return False
        for z in point:
            if type(z) is int:
                if abs(z) > 2 ** 53:
                    return False
            elif type(z) is not float or not (z == 0 or 1e-100 <= abs(z) <= 1e100):
                return False
    return True


class _EdgeIndex:
    """Border edges, filed so a path edge meets only those _intersects could accept.

    _touches accepts only points within 1e-9 of an edge's bounds, and a true
    crossing shares a point, so those pairs share a cell of a uniform grid of
    edge bounds padded by ``pad``. Rounding adds one non-local case: when four
    points lie nearly on one line, _orient can give wrong signs and
    _intersects reports a crossing between edges far apart. A wrong sign needs
    the point within 7e-16 times its distance from the pivot of the line
    (Shewchuk's orient2d bound), so for edges more than ``pad`` apart the two
    lines must agree in direction within 4e-8 radians and in distance from the
    origin within 2e-7 times the largest coordinate. Edges are also filed by
    their line, in buckets over ten times wider than that, and offered too.
    A path inside a border's bounds has no larger coordinate than the border.
    """

    TURNS = 2_000_000           # buckets of doubled direction angle, 3.1e-6 rad wide

    def __init__(self, borders):
        """borders: (j, edges) pairs whose edges hold _plain coordinates."""
        xs = [c[0] for _, edges in borders for c, _ in edges]
        ys = [c[1] for _, edges in borders for c, _ in edges]
        x, y, x2, y2 = min(xs), min(ys), max(xs), max(ys)
        scale = max(abs(x), abs(y), abs(x2), abs(y2))
        self.pad = 1.000001e-9 + 1e-7 * scale
        self.offset_width = 1e-5 * scale
        self.origin = (x - 2 * self.pad, y - 2 * self.pad)
        width, height = x2 - x + 4 * self.pad, y2 - y + 4 * self.pad
        count = len(xs)
        self.size = max(math.sqrt(width * height / count), width / count, height / count)
        self.counts = (int(width / self.size) + 1, int(height / self.size) + 1)
        self.cells = [[] for _ in range(self.counts[0] * self.counts[1])]
        self.lines = {}
        for j, edges in borders:
            for c, d in edges:
                entry = (j, c, d)
                for cell in self._box(c, d):
                    self.cells[cell].append(entry)
                key = self._line(c, d)
                if key is not None:
                    self.lines.setdefault(key, []).append(entry)

    def _box(self, a, b):
        (ox, oy), (nx, ny), size, pad = self.origin, self.counts, self.size, self.pad
        x0 = min(max(math.floor((min(a[0], b[0]) - pad - ox) / size), 0), nx - 1)
        x1 = min(max(math.floor((max(a[0], b[0]) + pad - ox) / size), 0), nx - 1)
        y0 = min(max(math.floor((min(a[1], b[1]) - pad - oy) / size), 0), ny - 1)
        y1 = min(max(math.floor((max(a[1], b[1]) + pad - oy) / size), 0), ny - 1)
        return [cx + cy * nx for cy in range(y0, y1 + 1) for cx in range(x0, x1 + 1)]

    def _line(self, a, b):
        """Bucket a line by its doubled direction angle and its distance from the origin."""
        u, v = b[0] - a[0], b[1] - a[1]
        if u == 0 and v == 0:
            return None         # _orient is zero for every point, so nothing crosses
        turn = math.floor((math.atan2(2 * u * v, u * u - v * v) / math.pi + 1) * self.TURNS / 2)
        offset = abs(u * a[1] - v * a[0]) / math.hypot(u, v)
        return (turn % self.TURNS,
                math.floor(offset / self.offset_width) if self.offset_width else 0)

    def near(self, a, b):
        """Yield (j, c, d) for each border edge c-d that might meet a-b, some more than once."""
        cells = self.cells
        for cell in self._box(a, b):
            yield from cells[cell]
        key = self._line(a, b)
        if key is not None:
            turn, offset = key
            for t in ((turn - 1) % self.TURNS, turn, (turn + 1) % self.TURNS):
                for o in (offset - 1, offset, offset + 1):
                    yield from self.lines.get((t, o), ())


_last_depths = (None, None)

_NATIVE_ORDER_MODES = {"design": 0, "nearest": 1, "rollers": 2}
_NATIVE_FLAG_INTERIOR_FIRST = 1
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

_py_edges = _edges
_py_intersects = _intersects


def _native_functions():
    global _native_bound_lib, _native_order_fn, _native_depths_fn
    lib = _native.load()
    if lib is None:
        return None, None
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
                order_fn = None
                depths_fn = None
            _native_bound_lib = lib
            _native_order_fn = order_fn
            _native_depths_fn = depths_fn
        return _native_order_fn, _native_depths_fn


def _native_coord_ok(value):
    t = type(value)
    if t is float:
        return math.isfinite(value)
    if t is int:
        return -_NATIVE_INT_LIMIT <= value <= _NATIVE_INT_LIMIT
    return False


def _pack_native_contours(contours):
    coords = array.array("d")
    offsets = array.array(_UINT32_CODE, (0,))
    closed = bytearray(len(contours))
    total = 0
    for idx, (_, points, is_closed) in enumerate(contours):
        if not points:
            return None
        for point in points:
            if len(point) != 2:
                return None
            x, y = point
            if not (_native_coord_ok(x) and _native_coord_ok(y)):
                return None
            coords.append(x)
            coords.append(y)
        total += len(points)
        if total > 0xFFFFFFFF:
            return None
        offsets.append(total)
        closed[idx] = 1 if is_closed else 0
    return coords, offsets, closed


def _native_interior_depths(contours):
    _, depths_fn = _native_functions()
    if depths_fn is None:
        return None
    count = len(contours)
    if count == 0:
        return {}
    packed = _pack_native_contours(contours)
    if packed is None:
        return None
    coords, offsets, closed = packed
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
    order_fn, _ = _native_functions()
    if order_fn is None:
        return None
    mode = _NATIVE_ORDER_MODES.get(settings.path_order)
    if mode is None or len(start) != 2:
        return None
    sx, sy = start
    if not (_native_coord_ok(sx) and _native_coord_ok(sy)):
        return None
    count = len(contours)
    if count == 0:
        return list(contours)
    packed = _pack_native_contours(contours)
    if packed is None:
        return None
    coords, offsets, closed = packed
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


def _interior_depths(contours):
    """Count strict parents. A path touching or crossing a border is separate.

    The answer is that of testing every edge against every border edge with
    _intersects; _EdgeIndex only skips pairs that test cannot accept. A job
    is scheduled again for each verification probe, so the last answer is
    kept for contours of equal float coordinates in tuples, which cannot
    change under it.
    """
    global _last_depths
    key = tuple(contours)
    floats = all(type(contour) is tuple and type(contour[1]) is tuple
                 and set(map(type, contour[1])) <= {tuple}
                 and set(map(type, chain.from_iterable(contour[1]))) <= {float}
                 for contour in contours)
    last = _last_depths         # read once: another thread's build may replace it
    if floats and last[0] == key:
        return dict(last[1])
    if _intersects is _py_intersects and _edges is _py_edges:
        native_depths = _native_interior_depths(contours)
        if native_depths is not None:
            if floats:
                _last_depths = (key, dict(native_depths))
            return native_depths
    prepared = []
    for i, points, closed in contours:
        xs, ys = zip(*points)
        prepared.append((i, points, closed, (min(xs), min(ys), max(xs), max(ys)),
                         _edges(points, closed), _plain(points)))
    nesting = {}
    for i, points, _closed, (x, y, x2, y2), _edges_i, _plain_i in prepared:
        nesting[i] = [(j, border, plain)
                      for j, _, closed, (a, b, c, d), border, plain in prepared
                      if closed and j != i and a < x <= x2 < c and b < y <= y2 < d
                      and _inside(points[0], border)]
    indexed = {j for i, _, _, _, _, plain in prepared if plain
               for j, _, border_plain in nesting[i] if border_plain}
    index = (_EdgeIndex([(j, edges) for j, _, _, _, edges, _ in prepared if j in indexed])
             if indexed else None)
    depths = {}
    for i, _points, _closed, _bounds, edges, plain in prepared:
        met = {j for j, border, border_plain in nesting[i]
               if not (plain and border_plain)
               and any(_intersects(*left, *right) for left in edges for right in border)}
        waiting = {j for j, _, border_plain in nesting[i] if plain and border_plain}
        for a, b in edges if waiting else ():
            tested = set()      # near offers an edge once for each cell it shares with a-b
            for entry in index.near(a, b):
                j, c, d = entry
                if j not in waiting or id(entry) in tested:
                    continue
                tested.add(id(entry))
                if _intersects(a, b, c, d):
                    waiting.discard(j)
                    met.add(j)
                    if not waiting:
                        break
            if not waiting:
                break
        depths[i] = len(nesting[i]) - len(met)
    if floats:
        _last_depths = (key, dict(depths))
    return depths


_py_interior_depths = _interior_depths


def _ordered(contours, settings, start):
    if (contours
            and _interior_depths is _py_interior_depths
            and _intersects is _py_intersects
            and _edges is _py_edges):
        native_ordered = _native_order_paths(contours, settings, start)
        if native_ordered is not None:
            return native_ordered
    depths = (_interior_depths(contours)
              if settings.interior_first or settings.delicate_media else {})
    if settings.path_order == "rollers":
        return sorted(contours, key=lambda c: (-depths.get(c[0], 0), c[1][0][1], c[1][0][0]))
    if settings.path_order == "design":
        return sorted(contours, key=lambda c: -depths.get(c[0], 0)) if depths else contours

    ordered = []
    while contours:
        index = min(range(len(contours)),
                    key=lambda i: (-depths.get(contours[i][0], 0),
                                   math.dist(start, contours[i][1][0])))
        contour = contours.pop(index)
        ordered.append(contour)
        start = contour[1][0] if contour[2] else contour[1][-1]
    return ordered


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
    contours = _ordered(artwork, settings, start)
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
