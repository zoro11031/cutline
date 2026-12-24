"""Point editing, as Silhouette Studio's Point Editing mode does it.

A shape is edited as nodes on the page: points, each with an optional pair
of Bezier handles and a smooth flag. The operations are those of Studio's
Point Editing toolbar (user manual chapter 04): move and add points, Delete
Point, Break Path, rejoin two ends, Corner, Smooth, Make Flat, Make Curve.
Results go back into the document as a Path, whose `paths()` flattens the
curves for everything downstream.
"""

from __future__ import annotations

import array
import bisect
import ctypes
import dataclasses
import itertools
import math
from dataclasses import replace

from . import _native
from . import editor_model as model

KAPPA = 0.5522847498  # handle length for a quarter circle, as a fraction of the radius
EDITABLE_KINDS = ("Path", "Compound", "Line", "Rectangle", "Rounded rectangle", "Ellipse")

_bound_lib = None


def _native_path_edit():
    global _bound_lib
    lib = _native.require()
    if lib is _bound_lib:
        return lib
    try:
        c_dptr = ctypes.POINTER(ctypes.c_double)
        c_u8ptr = ctypes.POINTER(ctypes.c_uint8)
        c_szptr = ctypes.POINTER(ctypes.c_size_t)
        c_i32ptr = ctypes.POINTER(ctypes.c_int32)

        lib.cutline_path_edit_cubic_point.argtypes = [
            ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
            ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
            ctypes.c_double, c_dptr,
        ]
        lib.cutline_path_edit_cubic_point.restype = ctypes.c_int32

        lib.cutline_path_edit_split_cubic.argtypes = [
            ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
            ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
            ctypes.c_double, c_dptr,
        ]
        lib.cutline_path_edit_split_cubic.restype = ctypes.c_int32

        lib.cutline_path_edit_nearest_segment.argtypes = [
            c_dptr, c_dptr, ctypes.c_int32, ctypes.c_size_t, ctypes.c_int32,
            ctypes.c_double, ctypes.c_double, c_dptr, c_szptr, c_dptr,
        ]
        lib.cutline_path_edit_nearest_segment.restype = ctypes.c_int32

        lib.cutline_path_edit_nearest_node.argtypes = [
            c_dptr, c_dptr, ctypes.c_int32, c_u8ptr, ctypes.c_size_t,
            ctypes.c_double, ctypes.c_double, c_dptr, c_i32ptr, c_szptr, c_i32ptr,
        ]
        lib.cutline_path_edit_nearest_node.restype = ctypes.c_int32

        lib.cutline_path_edit_smooth_handles.argtypes = [
            c_dptr, ctypes.c_size_t, ctypes.c_int32, c_dptr,
        ]
        lib.cutline_path_edit_smooth_handles.restype = ctypes.c_int32

        lib.cutline_path_edit_regular_polygon.argtypes = [
            ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
            ctypes.c_int32, c_dptr, ctypes.c_size_t,
        ]
        lib.cutline_path_edit_regular_polygon.restype = ctypes.c_int32
    except AttributeError:
        raise _native.NativeMissing(_native.MISSING_MESSAGE) from None
    _bound_lib = lib
    return lib


def _double_ptr(buf: array.array):
    return (ctypes.c_double * len(buf)).from_buffer(buf)


def _pack_points(points) -> array.array:
    flat = array.array("d")
    for p in points:
        if len(p) != 2:
            raise ValueError("Each point must be a 2D (x, y) pair.")
        flat.append(p[0])
        flat.append(p[1])
    return flat


def _pack_handles(nodes):
    if not nodes.handles:
        return None
    if len(nodes.handles) != len(nodes.points):
        raise ValueError("Handle count must match point count.")
    flat = array.array("d")
    for p, entry in zip(nodes.points, nodes.handles):
        if entry:
            h_in, h_out = entry[0], entry[1]
            if len(h_in) != 2 or len(h_out) != 2:
                raise ValueError("Each handle must be a 2D (x, y) pair.")
            flat.extend((h_in[0], h_in[1], h_out[0], h_out[1]))
        else:
            flat.extend((p[0], p[1], p[0], p[1]))
    return flat


@dataclasses.dataclass(frozen=True)
class Nodes:
    points: tuple
    handles: tuple      # per point: () or (in handle, out handle, smooth), page coordinates
    closed: bool
    starts: tuple = ()  # a compound path: the index of each contour's first point; () for a single outline

    def contour(self, i):
        """(first, end) of the points in the same contour as point i."""
        if not self.starts:
            return 0, len(self.points)
        k = bisect.bisect_right(self.starts, i)
        return self.starts[k - 1], self.starts[k] if k < len(self.starts) else len(self.points)

    def neighbor(self, i, step):
        """The point before (-1) or after (1) point i on its contour, or None past an open end."""
        first, end = self.contour(i)
        if not self.closed and not first <= i + step < end:
            return None
        return first + (i - first + step) % (end - first)

    def split(self):
        """Each contour as nodes of its own."""
        if not self.starts:
            return (self,)
        return tuple(_with(self, self.points[a:b], self.handles[a:b], starts=())
                     for a, b in (self.contour(start) for start in self.starts))

    def handle(self, i):
        """(in, out, smooth) for point i, a plain corner giving its own position twice."""
        entry = self.handles[i] if self.handles else ()
        return entry if entry else (self.points[i], self.points[i], False)

    def segments(self):
        count = len(self.points)
        return range(count if self.closed else count - 1)

    def curve(self, i):
        """The cubic from point i to the next: (a, c1, c2, b)."""
        j = self.neighbor(i, 1)
        return self.points[i], self.handle(i)[1], self.handle(j)[0], self.points[j]


def _with(nodes, points=None, handles=None, closed=None, starts=None):
    points = nodes.points if points is None else tuple(points)
    handles = nodes.handles if handles is None else tuple(handles)
    if handles and all(not h or (h[0] == p and h[1] == p and not h[2]) for h, p in zip(handles, points)):
        handles = ()
    return Nodes(points, handles, nodes.closed if closed is None else closed,
                 nodes.starts if starts is None else tuple(starts))


def _full(nodes):
    return [nodes.handle(i) for i in range(len(nodes.points))]


# ---- shapes to nodes and back ---------------------------------------------

def editable(shape):
    return shape.kind in EDITABLE_KINDS and shape.visible


def nodes(shape) -> Nodes:
    """The shape's points and handles on the page, its rotation and flips applied."""
    if not editable(shape):
        raise ValueError("Release or convert this object to a path before editing its points.")
    x, y, w, h = shape.x, shape.y, shape.width, shape.height
    starts = ()
    if shape.kind in ("Path", "Compound"):
        contours = shape.contours if shape.kind == "Compound" else (shape.points,)
        if shape.kind == "Compound":
            starts = tuple(itertools.accumulate(map(len, contours[:-1]), initial=0))
        points = [(x + px * w, y + py * h) for ring in contours for px, py in ring]
        handles = [((x + e[0][0] * w, y + e[0][1] * h), (x + e[1][0] * w, y + e[1][1] * h), e[2]) if e else ()
                   for e in shape.handles] if shape.handles else []
        closed = shape.closed
    elif shape.kind == "Line":
        points, handles, closed = [(x, y), (x + w, y + h)], [], False
    elif shape.kind == "Rectangle":
        points, handles, closed = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)], [], True
    elif shape.kind == "Ellipse":
        rx, ry, cx, cy = w / 2, h / 2, x + w / 2, y + h / 2
        points = [(cx + rx, cy), (cx, cy + ry), (cx - rx, cy), (cx, cy - ry)]
        kx, ky = rx * KAPPA, ry * KAPPA
        handles = [((cx + rx, cy - ky), (cx + rx, cy + ky), True), ((cx + kx, cy + ry), (cx - kx, cy + ry), True),
                   ((cx - rx, cy + ky), (cx - rx, cy - ky), True), ((cx - kx, cy - ry), (cx + kx, cy - ry), True)]
        closed = True
    else:  # rounded rectangle: eight points, the corners curved
        r = max(0.0, min(shape.radius, w / 2, h / 2))
        k = r * KAPPA
        points = [(x + r, y), (x + w - r, y), (x + w, y + r), (x + w, y + h - r),
                  (x + w - r, y + h), (x + r, y + h), (x, y + h - r), (x, y + r)]
        handles = [((x + r - k, y), (x + r, y), False), ((x + w - r, y), (x + w - r + k, y), False),
                   ((x + w, y + r - k), (x + w, y + r), False), ((x + w, y + h - r), (x + w, y + h - r + k), False),
                   ((x + w - r + k, y + h), (x + w - r, y + h), False), ((x + r, y + h), (x + r - k, y + h), False),
                   ((x, y + h - r + k), (x, y + h - r), False), ((x, y + r), (x, y + r - k), False)]
        closed = True
    flat = list(points) + [p for entry in handles if entry for p in entry[:2]]
    moved = list(shape._cut_path(flat, False).points)
    placed, rest = moved[:len(points)], iter(moved[len(points):])
    out = []
    for entry in handles:
        if entry:
            out.append((next(rest), next(rest), entry[2]))
        else:
            out.append(())
    return _with(Nodes(tuple(placed), tuple(out), closed, starts))


def to_shape(nodes, original) -> model.Shape:
    """Nodes as a Path, or a Compound when they have contours, keeping the original's
    style, action, group and holder."""
    if nodes.starts:
        if any(len(set(nodes.points[slice(*nodes.contour(start))])) < 3 for start in nodes.starts):
            raise ValueError("Each contour of a compound path needs at least three points.")
    elif len(set(nodes.points)) < (3 if nodes.closed else 2):
        raise ValueError("A path needs at least two points, or three when closed.")
    every = list(nodes.points) + [p for entry in nodes.handles if entry for p in entry[:2]]
    xs, ys = [p[0] for p in every], [p[1] for p in every]
    x, y = min(xs), min(ys)
    w, h = max(xs) - x, max(ys) - y
    if not all(model._number(v) for v in (x, y, w, h)):
        raise ValueError("The points are outside the design workspace's editable range.")
    if nodes.starts and min(w, h) < 0.1:
        raise ValueError("A compound path cannot be smaller than 0.1 mm.")
    norm = lambda p: ((p[0] - x) / (w or 1), (p[1] - y) / (h or 1))  # noqa: E731
    handles = tuple((norm(e[0]), norm(e[1]), e[2]) if e else () for e in nodes.handles)
    points = tuple(norm(p) for p in nodes.points)
    contours = tuple(points[slice(*nodes.contour(start))] for start in nodes.starts)
    return replace(original, kind="Compound" if contours else "Path", x=x, y=y, width=w, height=h, rotation=0,
                   flip_x=False, flip_y=False, points=() if contours else points, handles=handles,
                   closed=nodes.closed, radius=model.Shape.radius, contours=contours, text=None, sticker=None)


def from_clicks(points, *, closed, smooth=True) -> Nodes:
    """Points placed by the Curve tool, joined by smooth curves through each."""
    points = tuple(points)
    count = len(points)
    if not smooth or count < 3:
        return Nodes(points, (), closed)
    lib = _native_path_edit()
    pts_buf = _pack_points(points)
    out_buf = array.array("d", [0.0]) * (4 * count)
    ok = lib.cutline_path_edit_smooth_handles(
        _double_ptr(pts_buf), count, 1 if closed else 0, _double_ptr(out_buf),
    )
    if ok != 1:
        raise ValueError("The points must contain finite coordinates.")
    handles = tuple(
        ((out_buf[4 * i], out_buf[4 * i + 1]), (out_buf[4 * i + 2], out_buf[4 * i + 3]), True)
        for i in range(count)
    )
    return Nodes(points, handles, closed)


# ---- the Point Editing toolbar ---------------------------------------------

def move_point(nodes, i, position):
    dx, dy = position[0] - nodes.points[i][0], position[1] - nodes.points[i][1]
    points = list(nodes.points)
    points[i] = position
    handles = _full(nodes)
    a, b, smooth = handles[i]
    handles[i] = ((a[0] + dx, a[1] + dy), (b[0] + dx, b[1] + dy), smooth)
    return _with(nodes, points, handles)


def step_point(current, count, direction):
    """Cycle in outline order, starting at the corresponding end."""
    if current is None or not 0 <= current < count:
        return 0 if direction > 0 else count - 1
    return (current + direction) % count


def nudge_point(shape, outline, index, dx, dy):
    x, y = outline.points[index]
    return to_shape(move_point(outline, index, (x + dx, y + dy)), shape)


def move_handle(nodes, i, side, position):
    """Drag the in (0) or out (1) handle of point i; a smooth point keeps the
    other handle opposite, at its own length."""
    handles = _full(nodes)
    entry = list(handles[i])
    entry[side] = position
    if entry[2]:
        p = nodes.points[i]
        other = entry[1 - side]
        length = math.dist(p, other)
        dx, dy = position[0] - p[0], position[1] - p[1]
        norm = math.hypot(dx, dy)
        if norm and length:
            entry[1 - side] = (p[0] - dx / norm * length, p[1] - dy / norm * length)
    handles[i] = tuple(entry)
    return _with(nodes, handles=handles)


def _point_on(curve, t):
    a, c1, c2, b = curve
    lib = _native_path_edit()
    out = (ctypes.c_double * 2)()
    ok = lib.cutline_path_edit_cubic_point(
        a[0], a[1], c1[0], c1[1], c2[0], c2[1], b[0], b[1], t, out,
    )
    if ok != 1:
        raise ValueError("Curve point inputs must be finite.")
    return (out[0], out[1])


def nearest_segment(nodes, position):
    """(distance, segment, t) of the outline point closest to `position`."""
    if nodes.starts:
        found = zip(nodes.starts, (nearest_segment(part, position) for part in nodes.split()))
        return min(((distance, start + i, t) for start, (distance, i, t) in found), key=lambda item: item[0])
    count = len(nodes.points)
    lib = _native_path_edit()
    pts_buf = _pack_points(nodes.points)
    handles_buf = _pack_handles(nodes)
    has_handles = 1 if handles_buf is not None else 0
    handles_ptr = _double_ptr(handles_buf) if handles_buf is not None else None
    out_dist = ctypes.c_double()
    out_seg = ctypes.c_size_t()
    out_t = ctypes.c_double()
    ok = lib.cutline_path_edit_nearest_segment(
        _double_ptr(pts_buf), handles_ptr, has_handles, count, 1 if nodes.closed else 0,
        position[0], position[1], ctypes.byref(out_dist), ctypes.byref(out_seg), ctypes.byref(out_t),
    )
    if ok != 1:
        raise ValueError("The path has no editable segments or contains non-finite coordinates.")
    return out_dist.value, out_seg.value, out_t.value


def insert_point(nodes, position, tolerance):
    """Add a point on the outline where `position` is closest; returns (nodes, index)."""
    distance, i, t = nearest_segment(nodes, position)
    if distance > tolerance or t <= 1e-6 or t >= 1 - 1e-6:
        raise ValueError("Click on the outline, between two points, to add a point.")
    a, c1, c2, b = nodes.curve(i)
    j = nodes.neighbor(i, 1)
    lib = _native_path_edit()
    split = (ctypes.c_double * 12)()
    ok = lib.cutline_path_edit_split_cubic(
        a[0], a[1], c1[0], c1[1], c2[0], c2[1], b[0], b[1], t, split,
    )
    if ok != 1:
        raise ValueError("The segment contains non-finite coordinates.")
    ab = (split[0], split[1])
    cd = (split[4], split[5])
    abc = (split[6], split[7])
    bcd = (split[8], split[9])
    new = (split[10], split[11])
    handles = _full(nodes)
    straight = c1 == a and c2 == b
    if straight:
        entry = (new, new, False)
    else:
        handles[i] = (handles[i][0], ab, handles[i][2])
        handles[j] = (cd, handles[j][1], handles[j][2])
        entry = (abc, bcd, True)
    points = list(nodes.points)
    points.insert(i + 1, new)
    handles.insert(i + 1, entry)
    return _with(nodes, points, handles, starts=(s + (s > i) for s in nodes.starts)), i + 1


def delete_point(nodes, i):
    minimum = 3 if nodes.closed else 2
    first, end = nodes.contour(i)
    if len(nodes.starts) > 1 and end - first <= minimum:
        raise ValueError("Each contour needs at least three points. To delete this one, use Release Compound Path first.")
    if end - first <= minimum:
        raise ValueError("A path needs at least two points, or three when closed. Delete the object instead.")
    points, handles = list(nodes.points), _full(nodes)
    del points[i], handles[i]
    return _with(nodes, points, handles, starts=(s - (s > i) for s in nodes.starts))


def break_path(nodes, i):
    """Studio's Break Path: a closed path opens at point i; an open path splits
    in two there. Returns a tuple of node sets."""
    if len(nodes.starts) > 1:
        raise ValueError("The contours of a compound path stay closed. Use Release Compound Path before Break Path.")
    points, handles = list(nodes.points), _full(nodes)
    p, (a, b, _smooth) = points[i], handles[i]
    if nodes.closed:
        order = list(range(i, len(points))) + list(range(0, i))
        new_points = [points[k] for k in order] + [p]
        new_handles = [handles[k] for k in order] + [(a, p, False)]
        new_handles[0] = (p, b, False)
        return (_with(nodes, new_points, new_handles, closed=False, starts=()),)
    if i in (0, len(points) - 1):
        raise ValueError("This is already an end of the path. Choose a point between the ends.")
    first = _with(nodes, points[:i + 1], handles[:i] + [(a, p, False)], closed=False)
    second = _with(nodes, points[i:], [(p, b, False)] + handles[i + 1:], closed=False)
    return first, second


def join_ends(nodes, tolerance):
    """An open path whose two ends meet closes, as dragging one end onto the other does in Studio."""
    if nodes.closed or len(nodes.points) < 3 or math.dist(nodes.points[0], nodes.points[-1]) > tolerance:
        return None
    handles = _full(nodes)
    first, last = handles[0], handles[-1]
    handles[0] = (last[0], first[1], False)
    return _with(nodes, nodes.points[:-1], handles[:-1], closed=True)


def make_curve(nodes, i):
    """Studio's Make Curve: the segment after point i gets handles a third of the way along."""
    if i not in nodes.segments():
        raise ValueError("Choose a point that starts a segment.")
    a, c1, c2, b = nodes.curve(i)
    if c1 != a or c2 != b:
        return nodes  # already a curve: Make Curve leaves its shape alone
    j = nodes.neighbor(i, 1)
    handles = _full(nodes)
    third = ((b[0] - a[0]) / 3, (b[1] - a[1]) / 3)
    handles[i] = (handles[i][0], (a[0] + third[0], a[1] + third[1]), handles[i][2])
    handles[j] = ((b[0] - third[0], b[1] - third[1]), handles[j][1], handles[j][2])
    return _with(nodes, handles=handles)


def make_flat(nodes, i):
    """Studio's Make Flat: the segment after point i becomes a straight line."""
    if i not in nodes.segments():
        raise ValueError("Choose a point that starts a segment.")
    j = nodes.neighbor(i, 1)
    handles = _full(nodes)
    handles[i] = (handles[i][0], nodes.points[i], False)
    handles[j] = (nodes.points[j], handles[j][1], False)
    return _with(nodes, handles=handles)


def smooth(nodes, i):
    """Studio's Smooth: the handles line up through the point."""
    p = nodes.points[i]
    a, b, _ = nodes.handle(i)
    if a == p and b == p:
        before, after = (p if j is None else nodes.points[j] for j in (nodes.neighbor(i, -1), nodes.neighbor(i, 1)))
        dx, dy = (after[0] - before[0]) / 6, (after[1] - before[1]) / 6
        if not dx and not dy:
            raise ValueError("This point has no neighbors to smooth between.")
        a, b = (p[0] - dx, p[1] - dy), (p[0] + dx, p[1] + dy)
    else:
        dx, dy = b[0] - a[0], b[1] - a[1]
        norm = math.hypot(dx, dy) or 1
        la, lb = math.dist(p, a), math.dist(p, b)
        a = (p[0] - dx / norm * la, p[1] - dy / norm * la)
        b = (p[0] + dx / norm * lb, p[1] + dy / norm * lb)
    handles = _full(nodes)
    handles[i] = (a, b, True)
    return _with(nodes, handles=handles)


def corner(nodes, i):
    """Studio's Corner: the handles move independently."""
    handles = _full(nodes)
    handles[i] = (handles[i][0], handles[i][1], False)
    return _with(nodes, handles=handles)


_POINT_OPERATIONS = {
    "Delete Point": delete_point,
    "Break Path": break_path,
    "Corner": corner,
    "Smooth": smooth,
    "Make Flat": make_flat,
    "Make Curve": make_curve,
}
POINT_ACTIONS = (*_POINT_OPERATIONS, "Simplify")


def after_delete(outline, index):
    """The point to select once point `index` is deleted: the one before it on its contour."""
    return max(outline.contour(index)[0], index - 1)


def edit_point(shape, outline, index, action):
    """Apply a toolbar command and return the replacement shapes and active point."""
    result = _POINT_OPERATIONS[action](outline, index)
    if action == "Break Path":
        return tuple(to_shape(part, shape) for part in result), 0
    selected = after_delete(outline, index) if action == "Delete Point" else index
    return (to_shape(result, shape),), selected


def adjacent_points(outline, index):
    if index is None:
        return ()
    return tuple(i for i in (outline.neighbor(index, -1), index, outline.neighbor(index, 1)) if i is not None)


def nearest_node(nodes, position, *, handle_indices=None):
    """(distance, kind, index, side): kind is "point" or "handle"."""
    count = len(nodes.points)
    if count == 0:
        return (math.inf, None, None, None)
    lib = _native_path_edit()
    pts_buf = _pack_points(nodes.points)
    handles_buf = _pack_handles(nodes)
    has_handles = 1 if handles_buf is not None else 0
    handles_ptr = _double_ptr(handles_buf) if handles_buf is not None else None
    flags_ptr = None
    if has_handles:
        flags = (ctypes.c_uint8 * count)(
            *(1 if (entry and (handle_indices is None or i in handle_indices)) else 0
              for i, entry in enumerate(nodes.handles))
        )
        flags_ptr = flags
    out_dist = ctypes.c_double()
    out_kind = ctypes.c_int32()
    out_index = ctypes.c_size_t()
    out_side = ctypes.c_int32()
    ok = lib.cutline_path_edit_nearest_node(
        _double_ptr(pts_buf), handles_ptr, has_handles, flags_ptr, count,
        position[0], position[1],
        ctypes.byref(out_dist), ctypes.byref(out_kind),
        ctypes.byref(out_index), ctypes.byref(out_side),
    )
    if ok != 1:
        raise ValueError("Node coordinates must be finite.")
    if out_kind.value < 0:
        return (math.inf, None, None, None)
    if out_kind.value == 0:
        return (out_dist.value, "point", out_index.value, None)
    return (out_dist.value, "handle", out_index.value, out_side.value)


# ---- shapes the drawing tools make ----------------------------------------------

def arc(start, end) -> Nodes:
    """Studio's Arc tool: a quarter ellipse from `start` to `end`, leaving
    `start` horizontally and arriving at `end` vertically."""
    (sx, sy), (ex, ey) = start, end
    out = (sx + KAPPA * (ex - sx), sy)
    into = (ex, ey - KAPPA * (ey - sy))
    return Nodes((start, end), ((start, out, False), (into, end, False)), False)


def regular_polygon(left, top, width, height, sides) -> Nodes:
    """Studio's Regular Polygon: `sides` corners on the ellipse in the box, the first at the top."""
    sides = max(3, min(int(sides), 64))
    lib = _native_path_edit()
    out = (ctypes.c_double * 128)()
    count = lib.cutline_path_edit_regular_polygon(left, top, width, height, sides, out, 64)
    if count <= 0:
        raise ValueError("Polygon bounds must be finite.")
    points = tuple((out[2 * k], out[2 * k + 1]) for k in range(count))
    return Nodes(points, (), True)


def stretch_selection(shapes, indices, anchor, axis, factor):
    """Studio's side handles: stretch along one axis (0 = x, 1 = y) from `anchor`.

    A shape square to the page keeps its kind; one at another angle becomes a
    path, since a stretched rotated rectangle is no longer a rectangle."""
    if not indices or factor == 1:
        return shapes
    if not math.isfinite(factor) or factor <= 0:
        raise ValueError("Drag away from the opposite side to stretch.")
    result = list(shapes)
    for index in indices:
        shape = shapes[index]
        quarter = round(shape.rotation % 180, 6)
        if quarter in (0, 90):
            frame_axis = axis if quarter == 0 else 1 - axis
            size = "width" if frame_axis == 0 else "height"
            center = (shape.x + shape.width / 2, shape.y + shape.height / 2)
            moved = anchor[axis] + (center[axis] - anchor[axis]) * factor
            new_size = getattr(shape, size) * factor
            changes = {size: new_size}
            other_center = list(center)
            other_center[axis] = moved
            changes["x"] = other_center[0] - (new_size if size == "width" else shape.width) / 2
            changes["y"] = other_center[1] - (new_size if size == "height" else shape.height) / 2
            stretched = replace(shape, **changes)
        elif editable(shape):
            n = nodes(shape)
            scale = lambda p: tuple(anchor[k] + (p[k] - anchor[k]) * factor if k == axis else p[k]  # noqa: E731
                                    for k in (0, 1))
            n = replace(n, points=tuple(scale(p) for p in n.points),
                        handles=tuple((scale(e[0]), scale(e[1]), e[2]) if e else () for e in n.handles))
            stretched = to_shape(n, shape)
        else:
            raise ValueError("Rotate this object square to the page before stretching it, or scale it from a corner.")
        if not all(model._number(v) for v in (stretched.x, stretched.y, stretched.width, stretched.height)):
            raise ValueError("This stretch would place a shape outside the editable range.")
        if stretched.kind != "Line" and min(abs(stretched.width), abs(stretched.height)) < 0.1 and stretched.kind != "Path":
            raise ValueError("The shape is too small to stretch further.")
        result[index] = stretched
    return tuple(result)


def draw_regular_polygon(start, end, sides, *, shift=False, alt=False):
    dx, dy = end[0] - start[0], end[1] - start[1]
    if shift:
        side = max(abs(dx), abs(dy))
        dx, dy = math.copysign(side, dx or 1), math.copysign(side, dy or 1)
    width, height = abs(dx), abs(dy)
    if min(width, height) < 0.1:
        return None
    if alt:
        left, top = start[0] - width, start[1] - height
        width, height = width * 2, height * 2
    else:
        left, top = min(start[0], start[0] + dx), min(start[1], start[1] + dy)
    return to_shape(regular_polygon(left, top, width, height, sides), model.Shape("Path"))


def smooth_freehand(points, scale, *, final=False):
    closed = final and len(points) > 3 and math.dist(points[0], points[-1]) <= 8 / scale
    if closed:
        points = points[:-1]
    simple = model.simplified_points(tuple(points), max(0.3, 2 / scale), closed=closed)
    return to_shape(from_clicks(simple, closed=closed and len(simple) >= 3), model.Shape("Path"))
