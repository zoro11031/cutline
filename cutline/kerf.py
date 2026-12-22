"""Kerf compensation as StencilCraft defines it, for cut geometry.

A blade or beam removes a strip of material `width` wide centered on the line it
follows. To cut a part at its drawn size, StencilCraft moves each closed contour
of a shape by half the width: outward when the contour is solid, inward when it
is a hole (a contour inside an odd number of the shape's other contours). Open
contours stay as drawn, a hole too small to survive the move stays on its drawn
line, and corners that open up are joined miter (limited to `limit` times the
distance, beveled past it), round, or bevel. Source: StencilCraft's
crates/kerf (commit 274cccb8572be54529b23f58beaa56059e720b23); see
docs/file-formats.md.

The offset itself is Cutline's Offset machinery (GEOS buffers, in
vector_regions), applied to one contour at a time so each moves to its own side.
This is applied to geometry before a job is built, never inside the job.
"""

from __future__ import annotations

import array
import ctypes
import dataclasses
import math

from . import _native, template, vector_regions

JOINS = ("miter", "round", "bevel")
DEFAULT_JOIN = "miter"
DEFAULT_LIMIT = 4.0
MAX_WIDTH_MM = 10.0       # a kerf wider than 1 cm is not a kerf
# Round joins are drawn to within 5 µm, finer than the cutter's 50 µm step, so they
# follow StencilCraft's exact arcs.
ROUND_TOLERANCE_MM = 0.005


def check(width_mm, join=DEFAULT_JOIN, limit=DEFAULT_LIMIT):
    """The settings, or ValueError saying which one is unusable."""
    # The range first: math.isfinite overflows on an integer too large for a float.
    if isinstance(width_mm, bool) or not isinstance(width_mm, (int, float)) or not 0 <= width_mm <= MAX_WIDTH_MM             or not math.isfinite(width_mm):
        raise ValueError(f"A kerf width must be from 0 to {MAX_WIDTH_MM:g} mm.")
    if join not in JOINS:
        raise ValueError("The kerf join must be miter, round or bevel.")
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not 1 <= limit <= 100             or not math.isfinite(limit):
        raise ValueError("The kerf corner limit must be a number from 1 to 100.")
    return float(width_mm), join, float(limit)


@dataclasses.dataclass(frozen=True)
class Setting:
    """The kerf one tool holder cuts with: the width, how corners that open up are
    joined, and where the width came from, for the job's notes."""
    width_mm: float = 0.0
    join: str = DEFAULT_JOIN
    limit: float = DEFAULT_LIMIT
    source: str = ""
    # Said by the job when this holder cuts artwork and no kerf is applied: why not.
    note: str = ""

    def describe(self):
        return (f"kerf {self.width_mm:g} mm ({self.join} joins"
                + (f", corner limit {self.limit:g}" if self.join == "miter" else "") + ")"
                + (f", {self.source}" if self.source else ""))


def _inside(point, ring):
    """Even-odd ray cast, as StencilCraft decides whether a vertex lies in a contour."""
    x, y = point
    inside = False
    for i, (ax, ay) in enumerate(ring):
        bx, by = ring[(i + 1) % len(ring)]
        if (ay > y) != (by > y):
            if x < ax + (y - ay) / (by - ay) * (bx - ax):
                inside = not inside
    return inside


def _box(ring):
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def _reach(ring):
    """Where _inside can say yes for this ring: its box, padded. _inside never says yes
    outside a ring's box (a ray from beyond it crosses the ring an even number of times,
    or not at all) except by the rounding of its crossing, which the pad covers a
    million times over."""
    box = _box(ring)
    pad = 1e-9 * (1 + max(map(abs, box)))
    return box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad


def _could_hold(reach, box):
    """Whether every point of a ring with this box could be _inside a ring with this reach.
    It skips only ray casts that would answer no, so the answer is the same without
    testing every contour's every vertex against every other contour."""
    return reach[0] <= box[0] and box[2] <= reach[2] and reach[1] <= box[1] and box[3] <= reach[3]


_bound_lib: object | None = None


def _native_kerf() -> ctypes.CDLL:
    """Return the native library with the kerf signatures set."""
    global _bound_lib
    lib = _native.require()
    if lib is _bound_lib:
        return lib
    try:
        c_dptr = ctypes.POINTER(ctypes.c_double)
        c_u8ptr = ctypes.POINTER(ctypes.c_uint8)
        c_u32ptr = ctypes.POINTER(ctypes.c_uint32)
        c_i32ptr = ctypes.POINTER(ctypes.c_int32)
        c_szptr = ctypes.POINTER(ctypes.c_size_t)

        lib.cutline_kerf_distinct.argtypes = [
            c_dptr, ctypes.c_size_t, c_u32ptr, ctypes.c_size_t, c_szptr,
        ]
        lib.cutline_kerf_distinct.restype = ctypes.c_int32

        lib.cutline_kerf_depths.argtypes = [
            c_dptr, ctypes.c_size_t, c_u32ptr, c_u8ptr, ctypes.c_size_t, c_i32ptr,
        ]
        lib.cutline_kerf_depths.restype = ctypes.c_int32

        lib.cutline_kerf_align_contour.argtypes = [
            c_dptr, ctypes.c_size_t, c_dptr, ctypes.c_size_t, c_u8ptr, c_szptr,
        ]
        lib.cutline_kerf_align_contour.restype = ctypes.c_int32
    except AttributeError:
        raise _native.NativeMissing(_native.MISSING_MESSAGE) from None
    _bound_lib = lib
    return lib


def _pack_points(points, expected_count: int) -> array.array:
    flat = array.array("d")
    for p in points:
        try:
            x, y = p
        except (TypeError, ValueError):
            raise ValueError("each point must be a 2D (x, y) pair") from None
        flat.append(x)
        flat.append(y)
    if len(flat) != 2 * expected_count:
        raise ValueError("each point must be a 2D (x, y) pair")
    return flat


def _double_ptr(buf: array.array):
    return (ctypes.c_double * len(buf)).from_buffer(buf)


def _distinct(points):
    pts = points if isinstance(points, (list, tuple)) else tuple(points)
    n = len(pts)
    if n == 0:
        return []
    lib = _native_kerf()
    flat = _pack_points(pts, n)
    out_idx = (ctypes.c_uint32 * n)()
    out_len = ctypes.c_size_t(0)
    status = int(lib.cutline_kerf_distinct(
        _double_ptr(flat), n, out_idx, n, ctypes.byref(out_len)))
    if status != 0:
        _native.raise_status("Kerf distinct", status, _native.NEGATIVE_STATUS_MESSAGES)
    return [tuple(pts[i]) for i in out_idx[:out_len.value]]


def compensate(contours, width_mm, join=DEFAULT_JOIN, limit=DEFAULT_LIMIT):
    """One shape's contours, each (points, closed), with the kerf applied.

    Returns a list of (points, closed). A zero width returns the contours as
    they are. Raises ValueError for unusable settings."""
    return [(points, closed) for _origin, points, closed in _compensate(contours, width_mm, join, limit)]


def _compensate(contours, width_mm, join, limit):
    """compensate(), each result with the index of the contour it came from: a contour
    can come back as several pieces."""
    width_mm, join, limit = check(width_mm, join, limit)
    delta = width_mm / 2
    if delta == 0:
        return [(i, tuple(points), closed) for i, (points, closed) in enumerate(contours)]
    rings = [(_distinct(points), closed) for points, closed in contours]
    depths = _depths(rings)
    out = []
    for i, (points, closed) in enumerate(rings):
        if depths[i] is None:
            out.append((i, tuple(contours[i][0]), closed))
            continue
        signed = -delta if depths[i] % 2 else delta
        pieces = vector_regions.offset_contour(points, signed, join, limit,
                                               template._arc_segments(delta, math.pi / 2, ROUND_TOLERANCE_MM),
                                               bevel_past_limit=True)
        if not pieces:
            out.append((i, tuple(contours[i][0]), True))    # a hole narrower than the kerf: cut as drawn
        out.extend((i, _like(piece, points), True) for piece in pieces)
    return out


def _depths(rings):
    """For each (points, closed) ring, how many of the others' closed contours hold it:
    odd is a hole. None for a ring that is open or has fewer than three points."""
    n_rings = len(rings)
    if n_rings == 0:
        return []
    lib = _native_kerf()
    counts = (ctypes.c_uint32 * n_rings)()
    closed_arr = (ctypes.c_uint8 * n_rings)()
    total_pts = 0
    for i, (points, closed) in enumerate(rings):
        m = len(points)
        counts[i] = m
        closed_arr[i] = 1 if closed else 0
        total_pts += m
    flat = array.array("d")
    for points, _closed in rings:
        for p in points:
            try:
                x, y = p
            except (TypeError, ValueError):
                raise ValueError("each point must be a 2D (x, y) pair") from None
            flat.append(x)
            flat.append(y)
    if len(flat) != 2 * total_pts:
        raise ValueError("each point must be a 2D (x, y) pair")
    out_depths = (ctypes.c_int32 * n_rings)()
    pts_ptr = _double_ptr(flat) if total_pts else None
    status = int(lib.cutline_kerf_depths(
        pts_ptr, total_pts, counts, closed_arr, n_rings, out_depths))
    if status != 0:
        _native.raise_status("Kerf depths", status, _native.NEGATIVE_STATUS_MESSAGES)
    return [None if d < 0 else int(d) for d in out_depths]


def compensate_paths(paths, setting, context=()):
    """Cut paths (template.CutPath) with one holder's kerf applied.

    Paths sharing a `shape` number are compensated together, as one object's contours,
    so its holes shrink while its outline grows. Paths with no number (a DXF's, a Studio
    file's, a PDF's) say nothing of which contours belong together, so they are taken
    together: a contour inside an odd number of the others is a hole, as a washer drawn
    as two circles is cut. One whose `kerf` is False stays as drawn. Returns (paths, origins,
    objects): origins[i] is the index of the path that result i came from, since a
    contour can come back as several, and objects is how many objects moved.

    `context` is paths that are not cut here but still belong to these objects, such as
    an outline left out of the job: a hole stays a hole without its outline, and moves
    inward as it would have. None of them is returned."""
    paths = tuple(paths)
    width_mm, join, limit = check(setting.width_mm, setting.join, setting.limit)
    if not width_mm:
        return paths, tuple(range(len(paths))), 0
    count, paths = len(paths), paths + tuple(context)
    objects = {}
    for index, path in enumerate(paths):
        if path.kerf:
            objects.setdefault(("free",) if path.shape is None else ("shape", path.shape), []).append(index)
    results, moved = {}, 0
    for key, indices in objects.items():
        if indices[0] >= count:         # nothing of this object is cut here
            continue
        contours = [(paths[i].points, paths[i].closed) for i in indices]
        pieces = _compensate(contours, width_mm, join, limit)
        for origin, points, closed in pieces:
            results.setdefault(indices[origin], []).append((points, closed))
        changed = [k for k, i in enumerate(indices)
                   if i < count and results[i] != [(tuple(paths[i].points), paths[i].closed)]]
        if key != ("free",):
            moved += bool(changed)
        elif changed:
            # The unnumbered paths are as many objects as they have outlines (contours no other holds).
            depths = _depths([(_distinct(points), closed) for points, closed in contours])
            moved += max(1, sum(1 for k in changed if depths[k] == 0))
    out, origins = [], []
    for index, path in enumerate(paths[:count]):
        for points, closed in results.get(index, ((path.points, path.closed),)):
            same = tuple(points) == tuple(path.points) and closed == path.closed
            out.append(path if same else dataclasses.replace(path, points=tuple(points), closed=closed))
            origins.append(index)
    return tuple(out), tuple(origins), moved


def _area(points):
    return sum(points[i][0] * points[(i + 1) % len(points)][1] - points[(i + 1) % len(points)][0] * points[i][1]
               for i in range(len(points))) / 2


def _like(piece, source):
    """A moved contour running the way its source ran, from the point nearest the
    source's start, as StencilCraft's are: the blade keeps its direction and entry."""
    piece = list(piece)
    src = source if isinstance(source, (list, tuple)) else tuple(source)
    n_piece = len(piece)
    n_src = len(src)
    lib = _native_kerf()
    p_flat = _pack_points(piece, n_piece)
    s_flat = _pack_points(src, n_src)
    out_rev = ctypes.c_uint8(0)
    out_start = ctypes.c_size_t(0)
    status = int(lib.cutline_kerf_align_contour(
        _double_ptr(p_flat) if n_piece else None, n_piece,
        _double_ptr(s_flat) if n_src else None, n_src,
        ctypes.byref(out_rev), ctypes.byref(out_start)))
    if status != 0:
        _native.raise_status("Kerf contour alignment", status, _native.NEGATIVE_STATUS_MESSAGES)
    if out_rev.value:
        piece.reverse()
    start = int(out_start.value)
    return tuple(piece[start:] + piece[:start])
