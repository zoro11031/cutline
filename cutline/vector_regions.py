"""Filled path operations in millimeters, using the GEOS C API."""

from array import array
from contextlib import ExitStack
from ctypes import CDLL, POINTER, byref, c_byte, c_double, c_int, c_uint, c_void_p, c_size_t
from functools import lru_cache
import math
import os
import sys


@lru_cache(maxsize=1)
def _library():
    try:
        candidates = (["libgeos_c.dll"] if sys.platform == "win32"
                      else ["libgeos_c.so.1", "libgeos_c.so"])
        user_brew = os.path.expanduser("~/.linuxbrew/lib/libgeos_c.so.1")
        if os.path.exists(user_brew):
            candidates.append(user_brew)
        if os.path.exists("/home/linuxbrew/.linuxbrew/lib/libgeos_c.so.1"):
            candidates.append("/home/linuxbrew/.linuxbrew/lib/libgeos_c.so.1")
        lib = None
        for candidate in candidates:
            try:
                lib = CDLL(candidate)
                break
            except OSError:
                continue
        if lib is None:
            raise OSError("libgeos_c not found")
        pointer = c_void_p
        signatures = {
            "GEOS_init": (pointer,), "GEOS_finish": (None, pointer),
            "GEOSGeom_destroy": (None, pointer, pointer), "GEOSGeom_clone": (pointer, pointer, pointer),
            "GEOSCoordSeq_create": (pointer, pointer, c_uint, c_uint),
            "GEOSCoordSeq_setXY": (c_int, pointer, pointer, c_uint, c_double, c_double),
            "GEOSCoordSeq_getXY": (c_int, pointer, pointer, c_uint, POINTER(c_double), POINTER(c_double)),
            "GEOSCoordSeq_getSize": (c_int, pointer, pointer, POINTER(c_uint)),
            "GEOSGeom_getCoordSeq": (pointer, pointer, pointer),
            "GEOSGeom_createPoint": (pointer, pointer, pointer),
            "GEOSGeom_createLineString": (pointer, pointer, pointer),
            "GEOSGeom_createLinearRing": (pointer, pointer, pointer),
            "GEOSGeom_createPolygon": (pointer, pointer, pointer, POINTER(pointer), c_uint),
            "GEOSGeom_createCollection": (pointer, pointer, c_int, POINTER(pointer), c_uint),
            "GEOSGeomTypeId": (c_int, pointer, pointer),
            "GEOSisEmpty": (c_byte, pointer, pointer),
            "GEOSGetExteriorRing": (pointer, pointer, pointer),
            "GEOSGetNumInteriorRings": (c_int, pointer, pointer),
            "GEOSGetInteriorRingN": (pointer, pointer, pointer, c_int),
            "GEOSUnaryUnion": (pointer, pointer, pointer),
            "GEOSPolygonize": (pointer, pointer, POINTER(pointer), c_uint),
            "GEOSPointOnSurface": (pointer, pointer, pointer),
            "GEOSGetNumGeometries": (c_int, pointer, pointer),
            "GEOSGetGeometryN": (pointer, pointer, pointer, c_int),
            "GEOSGeomGetX": (c_int, pointer, pointer, POINTER(c_double)),
            "GEOSGeomGetY": (c_int, pointer, pointer, POINTER(c_double)),
            "GEOSDifference": (pointer, pointer, pointer, pointer),
            "GEOSIntersection": (pointer, pointer, pointer, pointer),
            "GEOSUnion": (pointer, pointer, pointer, pointer),
            "GEOSBufferWithStyle": (pointer, pointer, pointer, c_double, c_int, c_int, c_int, c_double),
            "GEOSIntersects": (c_byte, pointer, pointer, pointer),
        }
        for name, (result, *arguments) in signatures.items():
            function = getattr(lib, f"{name}_r")
            function.restype, function.argtypes = result, arguments
        # GEOS 3.10 added the buffer copies; the per-point calls cover older builds.
        lib.has_buffers = hasattr(lib, "GEOSCoordSeq_copyFromBuffer_r") and hasattr(lib, "GEOSCoordSeq_copyToBuffer_r")
        if lib.has_buffers:
            lib.GEOSCoordSeq_copyFromBuffer_r.restype = pointer
            lib.GEOSCoordSeq_copyFromBuffer_r.argtypes = [pointer, POINTER(c_double), c_size_t, c_int, c_int]
            lib.GEOSCoordSeq_copyToBuffer_r.restype = c_int
            lib.GEOSCoordSeq_copyToBuffer_r.argtypes = [pointer, pointer, POINTER(c_double), c_int, c_int]
    except (OSError, AttributeError) as error:
        raise ValueError("Install GEOS 3.10 or newer to use filled path tools.") from error
    return lib


class _RegionContext:
    def __init__(self, stack):
        self.stack = stack
        self.lib = _library()
        self.handle = self.lib.GEOS_init_r()
        if not self.handle:
            raise ValueError("Could not initialize the geometry engine.")
        stack.callback(self.lib.GEOS_finish_r, self.handle)

    def call(self, name, *args):
        return getattr(self.lib, f"{name}_r")(self.handle, *args)

    def own(self, create, destroy, *args, stack=None):
        result = self.call(create, *args)
        if not result:
            raise ValueError("The geometry operation could not be completed.")
        (stack if stack is not None else self.stack).callback(self.call, destroy, result)
        return result

    def geom(self, name, *args, stack=None):
        return self.own(name, "GEOSGeom_destroy", *args, stack=stack)

    def sequence(self, points):
        """A new coordinate sequence holding *points*. The caller passes it to a
        constructor that takes ownership."""
        points = [(float(x), float(y)) for x, y in points]
        lib, n = self.lib, len(points)
        if lib.has_buffers:
            flat = array("d", (v for point in points for v in point))
            buffer = (c_double * len(flat)).from_buffer(flat) if flat else (c_double * 1)()
            seq = self.call("GEOSCoordSeq_copyFromBuffer", buffer, n, 0, 0)
        else:
            seq = self.call("GEOSCoordSeq_create", n, 2)
            for i, (x, y) in enumerate(points):
                if not self.call("GEOSCoordSeq_setXY", seq, i, x, y):
                    seq = None
                    break
        if not seq:
            raise ValueError("The geometry operation could not be completed.")
        return seq

    def raw(self, name, *args):
        """A geometry for a constructor that takes ownership of it."""
        result = self.call(name, *args)
        if not result:
            raise ValueError("The geometry operation could not be completed.")
        return result

    def ring_raw(self, points):
        return self.raw("GEOSGeom_createLinearRing", self.sequence(points))

    def line_raw(self, points):
        return self.raw("GEOSGeom_createLineString", self.sequence(points))

    def polygon_raw(self, rings):
        """A polygon from closed point rings, shell first then holes."""
        shell, *holes = rings
        hole_ptrs = (c_void_p * max(len(holes), 1))(*[self.ring_raw(hole) for hole in holes])
        return self.raw("GEOSGeom_createPolygon", self.ring_raw(shell), hole_ptrs, len(holes))

    def collection_raw(self, kind, parts):
        """A collection of geometry type id *kind* that owns *parts*."""
        return self.raw("GEOSGeom_createCollection", kind, (c_void_p * max(len(parts), 1))(*parts), len(parts))

    def adopt(self, geometry, stack=None):
        """Register a raw geometry for destruction."""
        (stack if stack is not None else self.stack).callback(self.call, "GEOSGeom_destroy", geometry)
        return geometry

    def read(self, kind, coordinates):
        if kind == "LineString":
            return self.adopt(self.line_raw(coordinates))
        if kind == "Polygon":
            return self.adopt(self.polygon_raw(coordinates))
        return self.adopt(self.collection_raw(5, [self.line_raw(line) for line in coordinates]))

    def points(self, seq):
        """The (x, y) points of a borrowed coordinate sequence."""
        size = c_uint()
        if not self.call("GEOSCoordSeq_getSize", seq, byref(size)):
            raise ValueError("The geometry operation could not be completed.")
        n = size.value
        if n == 0:
            return []
        if self.lib.has_buffers:
            buffer = (c_double * (2 * n))()
            if not self.call("GEOSCoordSeq_copyToBuffer", seq, buffer, 0, 0):
                raise ValueError("The geometry operation could not be completed.")
            return list(zip(buffer[0::2], buffer[1::2]))
        out, x, y = [], c_double(), c_double()
        for i in range(n):
            self.call("GEOSCoordSeq_getXY", seq, i, byref(x), byref(y))
            out.append((x.value, y.value))
        return out

    def write(self, shape):
        """The geometry as GeoJSON-shaped data: a dict with "type" and
        "coordinates" (or "geometries" for a collection)."""
        kind = self.call("GEOSGeomTypeId", shape)
        if kind == 3:
            if self.call("GEOSisEmpty", shape):
                return {"type": "Polygon", "coordinates": []}
            rings = [self.call("GEOSGetExteriorRing", shape)]
            rings += [self.call("GEOSGetInteriorRingN", shape, i)
                      for i in range(self.call("GEOSGetNumInteriorRings", shape))]
            return {"type": "Polygon",
                    "coordinates": [self.points(self.call("GEOSGeom_getCoordSeq", ring)) for ring in rings]}
        if kind in (4, 5, 6, 7):
            parts = [self.write(self.call("GEOSGetGeometryN", shape, i))
                     for i in range(self.call("GEOSGetNumGeometries", shape))]
            if kind == 7:
                return {"type": "GeometryCollection", "geometries": parts}
            name = {4: "MultiPoint", 5: "MultiLineString", 6: "MultiPolygon"}[kind]
            return {"type": name, "coordinates": [part["coordinates"] for part in parts]}
        if kind in (1, 2):
            empty = self.call("GEOSisEmpty", shape)
            return {"type": "LineString" if kind == 1 else "LinearRing",
                    "coordinates": [] if empty else self.points(self.call("GEOSGeom_getCoordSeq", shape))}
        empty = self.call("GEOSisEmpty", shape)
        return {"type": "Point", "coordinates": [] if empty else list(self.points(self.call("GEOSGeom_getCoordSeq", shape))[0])}

    def filled_faces(self, rings, *, cuts=(), nonzero=False, geometries=False):
        """The faces the closed *rings* fill, as GeoJSON-shaped data (or, with
        *geometries*, as owned clones for a constructor to take), after noding them
        with any extra *cuts* lines. Intersections are noded before
        polygonizing so nested, touching and crossed contours each count by
        the same fill rule as the canvas."""
        lines = self.read("MultiLineString", [*rings, *cuts])
        noded = self.geom("GEOSUnaryUnion", lines)
        faces = self.geom("GEOSPolygonize", (c_void_p * 1)(noded), 1)
        bounds = [(min(x for x, _ in ring), min(y for _, y in ring),
                   max(x for x, _ in ring), max(y for _, y in ring)) for ring in rings]
        filled = []
        for i in range(self.call("GEOSGetNumGeometries", faces)):
            face = self.call("GEOSGetGeometryN", faces, i)
            with ExitStack() as stack:
                point = self.geom("GEOSPointOnSurface", face, stack=stack)
                x, y = c_double(), c_double()
                self.call("GEOSGeomGetX", point, byref(x))
                self.call("GEOSGeomGetY", point, byref(y))
            winding = sum(_winding(ring, x.value, y.value) for ring, (l, t, r, b) in zip(rings, bounds)
                          if l <= x.value <= r and t <= y.value <= b)
            if (winding != 0 if nonzero else winding % 2):
                filled.append(self.call("GEOSGeom_clone", face) if geometries else self.write(face))
        return filled

    def region(self, paths, *, nonzero=False):
        rings = [_closed(points) for points in paths]
        polygons = self.filled_faces(rings, nonzero=nonzero, geometries=True)
        # Polygonizer faces can touch along edges. Union them as a collection
        # of polygons so no invalid intermediate MultiPolygon is required.
        collection = self.adopt(self.collection_raw(7, polygons))
        return self.geom("GEOSUnaryUnion", collection)


def _closed(points):
    points = tuple(points)
    if len(set(points)) < 3 or not all(math.isfinite(v) for point in points for v in point):
        raise ValueError("Choose closed contours with at least three distinct points.")
    return points if points[0] == points[-1] else (*points, points[0])


def _winding(ring, x, y):
    winding = 0
    for (ax, ay), (bx, by) in zip(ring, ring[1:]):
        if ay <= y < by or by <= y < ay:
            crossing = ax + (y - ay) * (bx - ax) / (by - ay)
            if x < crossing:
                winding += 1 if ay < by else -1
    return winding


def _contours(data):
    return tuple(ring for polygon in _polygons(data) for ring in polygon)


def outlines(paths, *, nonzero=True):
    """Resolve filled outlines. Fonts use nonzero winding and compound paths use odd-even fill."""
    with ExitStack() as stack:
        context = _RegionContext(stack)
        return _contours(context.write(context.region(paths, nonzero=nonzero)))


def modify(operation, shapes, *, distance=0, join="corner"):
    with ExitStack() as stack:
        context = _RegionContext(stack)
        regions = [context.region(contours) for contours in shapes]
        if operation == "Weld":
            # The inputs already encode holes. Union them rather than toggling
            # areas covered by more than one object.
            collection = context.adopt(context.collection_raw(
                7, [context.call("GEOSGeom_clone", region) for region in regions]))
            result = context.geom("GEOSUnaryUnion", collection)
        elif operation == "Offset":
            # GEOS join styles: 1 round, 2 miter. Studio's Offset offers Corner and Round.
            result = context.geom("GEOSBufferWithStyle", regions[0], distance, 8, 1, 1 if join == "round" else 2, 5.0)
        else:
            function = {"Subtract": "GEOSDifference", "Intersect": "GEOSIntersection"}[operation]
            result = regions[0]
            for region in regions[1:]:
                result = context.geom(function, result, region)
        return _contours(context.write(result))


def offset_contour(points, distance, join="miter", mitre_limit=4.0, quadrant_segments=8, *,
                   bevel_past_limit=False):
    """One closed contour, taken as a solid, moved by `distance` (positive grows):
    every ring of the result, holes included. Joins are "miter", "round" or
    "bevel". GEOS cuts a miter longer than `mitre_limit` times the distance off at
    that length; with `bevel_past_limit` such a corner is beveled instead, as
    StencilCraft's offsetter does."""
    style = {"round": 1, "miter": 2, "bevel": 3}[join]
    with ExitStack() as stack:
        context = _RegionContext(stack)
        solid = context.region([points])
        result = context.geom("GEOSBufferWithStyle", solid, distance,
                              max(1, int(quadrant_segments)), 1, style, float(mitre_limit))
        spikes = _long_mitres(points, distance, mitre_limit) if join == "miter" and bevel_past_limit else []
        if spikes and distance > 0:
            # Growing: the clipped miter is a spike of extra area, so it is cut off.
            for quad in spikes:
                result = context.geom("GEOSDifference", result, context.read("Polygon", [[*map(list, quad), list(quad[0])]]))
        elif spikes:
            # Shrinking (a hole): the clipped miter is a notch of missing area, so the bevel
            # puts it back, taken from the bevel-joined offset so nothing else is added.
            bevel = context.geom("GEOSBufferWithStyle", solid, distance, max(1, int(quadrant_segments)), 1, 3,
                                 float(mitre_limit))
            for quad in spikes:
                patch = context.geom("GEOSIntersection", bevel,
                                     context.read("Polygon", [[*map(list, quad), list(quad[0])]]))
                result = context.geom("GEOSUnion", result, patch)
            # The two offsets put a chord's ends a rounding error apart: one vertex, not two.
            rings = (tuple(p for k, p in enumerate(ring) if math.dist(p, ring[k - 1]) > 1e-9)
                     for ring in _contours(context.write(result)))
            return tuple(ring for ring in rings if len(ring) >= 3)
        return _contours(context.write(result))


LINE_JOINS = {"corner": 2, "round": 1}               # GEOS join and cap styles
LINE_ENDS = {"flat": 2, "square": 3, "round": 1}
MITER_LIMIT = 10.0   # a corner reaches at most this many half line widths; the canvases use the same limit


def _stroke_pieces(points, closed, half, cap):
    """A path as short lines that each hold at most one corner, overlapping within its segments, so
    that their flat-ended buffers join into its stroke. Square ends are added to its length."""
    def along(a, b, part):
        return a[0] + (b[0] - a[0]) * part, a[1] + (b[1] - a[1]) * part

    if closed:
        ring = [points[-1], *points, points[0]]
        return [(along(a, b, .4), b, along(b, c, .6)) for a, b, c in zip(ring, ring[1:], ring[2:])]
    ends = [points[0], points[-1]]
    if cap == "square":
        ends = [along(p, q, -half / math.dist(p, q)) for p, q in ((points[0], points[1]), (points[-1], points[-2]))]
    line = [ends[0], *points[1:-1], ends[1]]
    last = len(line) - 1
    return [(along(line[i - 1], line[i], .4 if i > 1 else 0), line[i], along(line[i], line[i + 1], .6 if i + 1 < last else 1))
            for i in range(1, last)] or [tuple(line)]


def stroke(paths, width, corner="corner", cap="flat"):
    """The area a line of this width covers along (points, closed) paths: polygons that do not
    overlap, each its outer ring and then its holes."""
    half = width / 2
    with ExitStack() as stack:
        context = _RegionContext(stack)

        def buffered(points, end):
            return context.raw("GEOSBufferWithStyle", context.read("LineString", points), half, 8, end,
                               LINE_JOINS[corner], MITER_LIMIT)

        # GEOS can lose the hole when it buffers a whole loop, or a line that crosses itself.
        parts = []
        for points, closed in paths:
            points = [p for i, p in enumerate(points) if not i or p != points[i - 1]]
            if closed and len(points) > 2 and points[0] == points[-1]:
                points.pop()
            if len(points) < 2:
                continue
            parts += [buffered(piece, LINE_ENDS["flat"]) for piece in _stroke_pieces(points, closed, half, cap)]
            if cap == "round" and not closed:
                parts += [buffered((end, end), LINE_ENDS["round"]) for end in (points[0], points[-1])]
        if not parts:
            return ()
        joined = context.geom("GEOSUnaryUnion", context.adopt(context.collection_raw(7, parts)))
        return tuple(_polygons(context.write(joined)))


def _long_mitres(points, distance, limit):
    """For each corner the offset opens whose miter would be longer than `limit`
    times the distance: the region past its bevel chord, as a quadrilateral that
    reaches beyond the clipped miter GEOS draws there. Shrinking, the polygon also
    reaches back to the corner itself, so it covers the chord whole: the caller
    takes from it only what the bevel-joined offset holds."""
    ring = [tuple(p) for p in points]
    n = len(ring)
    area = sum(ring[i][0] * ring[(i + 1) % n][1] - ring[(i + 1) % n][0] * ring[i][1] for i in range(n))
    side = (1 if area > 0 else -1) * (1 if distance > 0 else -1)
    d = abs(distance)

    def unit(vx, vy):
        length = math.hypot(vx, vy)
        return (vx / length, vy / length) if length > 1e-12 else None

    quads = []
    for i in range(n):
        p, v, q = ring[i - 1], ring[i], ring[(i + 1) % n]
        e1, e2 = unit(v[0] - p[0], v[1] - p[1]), unit(q[0] - v[0], q[1] - v[1])
        if e1 is None or e2 is None:
            continue
        n1, n2 = (side * e1[1], -side * e1[0]), (side * e2[1], -side * e2[0])
        if n2[0] * e1[0] + n2[1] * e1[1] <= 1e-12:      # this corner closes up: no join
            continue
        cosine = n1[0] * n2[0] + n1[1] * n2[1]
        if cosine <= -1 + 1e-12 or math.sqrt(2 / (1 + cosine)) <= limit:
            continue
        bisector = unit(n1[0] + n2[0], n1[1] + n2[1])
        a = (v[0] + n1[0] * d, v[1] + n1[1] * d)
        b = (v[0] + n2[0] * d, v[1] + n2[1] * d)
        reach = (limit + 1) * d
        t1 = (reach - d * (n1[0] * bisector[0] + n1[1] * bisector[1])) / max(e1[0] * bisector[0] + e1[1] * bisector[1], 1e-9)
        t2 = (reach - d * (n2[0] * bisector[0] + n2[1] * bisector[1])) / max(-(e2[0] * bisector[0] + e2[1] * bisector[1]), 1e-9)
        # Never past the miter's own tip: then the cut is the whole triangle beyond the chord.
        tip = d * (n2[0] * e1[0] + n2[1] * e1[1]) / (1 + cosine)
        t1, t2 = min(t1, tip, 1e4), min(t2, tip, 1e4)
        # Pushed a hair outward, so no edge of the cut runs along the offset outline itself.
        eps = 1e-6
        far1 = (a[0] + e1[0] * t1 + n1[0] * eps, a[1] + e1[1] * t1 + n1[1] * eps)
        far2 = (b[0] - e2[0] * t2 + n2[0] * eps, b[1] - e2[1] * t2 + n2[1] * eps)
        if math.dist(far1, far2) < 1e-9:
            far1 = far2 = (far1[0] + bisector[0] * eps, far1[1] + bisector[1] * eps)
        corner = [(a[0] + n1[0] * eps, a[1] + n1[1] * eps), far1, far2, (b[0] + n2[0] * eps, b[1] + n2[1] * eps)]
        if distance < 0:
            corner.insert(0, v)
        quads.append(tuple(dict.fromkeys(corner)))
    return quads


def slice_contours(paths, p1, p2):
    """Slice a closed shape (given as path contour rings) with a cut line (p1 to p2).
    Returns a tuple of contour tuples for each resulting piece, or empty tuple if not sliced."""
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    length = math.hypot(dx, dy)
    if length < 0.1:
        raise ValueError("The knife cut line must have a length of at least 0.1 mm.")
    all_points = [pt for ring in paths for pt in ring]
    if not all_points:
        return ()
    xs = [pt[0] for pt in all_points]
    ys = [pt[1] for pt in all_points]
    diag = 2.0 * max(max(xs) - min(xs), max(ys) - min(ys), 10.0)
    ux, uy = dx / length, dy / length
    start = (p1[0] - diag * ux, p1[1] - diag * uy)
    end = (p2[0] + diag * ux, p2[1] + diag * uy)

    with ExitStack() as stack:
        context = _RegionContext(stack)
        rings = [_closed(points) for points in paths]
        pieces = [polygon for face in context.filled_faces(rings, cuts=[[start, end]])
                  if face["type"] == "Polygon" for polygon in _polygons(face) if polygon]
        return tuple(pieces) if len(pieces) >= 2 else ()


def _polygons(data):
    kind = data["type"]
    if kind == "GeometryCollection":
        return tuple(polygon for part in data["geometries"] for polygon in _polygons(part))
    if kind == "MultiPolygon":
        return tuple(tuple(tuple(map(tuple, ring[:-1])) for ring in polygon if ring) for polygon in data["coordinates"])
    if kind == "Polygon":
        return (tuple(tuple(map(tuple, ring[:-1])) for ring in data["coordinates"] if ring),)
    return ()


def _lines(data):
    kind = data["type"]
    if kind == "GeometryCollection":
        return tuple(line for part in data["geometries"] for line in _lines(part))
    if kind == "MultiLineString":
        return tuple(tuple(map(tuple, line)) for line in data["coordinates"] if len(line) >= 2)
    if kind == "LineString":
        return (tuple(map(tuple, data["coordinates"])),) if len(data["coordinates"]) >= 2 else ()
    return ()


def clip_lines(paths, lines):
    """The pieces of open `lines` inside closed contours, by the odd-even rule."""
    if not lines:
        return ()
    with ExitStack() as stack:
        context = _RegionContext(stack)
        inside = context.geom("GEOSIntersection", context.read("MultiLineString", lines), context.region(paths))
        return _lines(context.write(inside))


def erase(shapes, stroke, radius):
    """Studio's Eraser: remove a round brush dragged along `stroke` from each shape.

    `shapes` is a sequence of (closed, contours). Returns one entry per shape:
    None where the brush missed it, otherwise the polygons left (each a tuple
    of rings) for a closed shape, or the line pieces left for an open one."""
    if not math.isfinite(radius) or radius <= 0:
        raise ValueError("Set an eraser size above zero.")
    stroke = [tuple(point) for point in stroke]
    if len(stroke) == 1:
        stroke.append((stroke[0][0] + 1e-6, stroke[0][1]))
    with ExitStack() as stack:
        context = _RegionContext(stack)
        brush = context.geom("GEOSBufferWithStyle", context.read("LineString", [list(p) for p in stroke]),
                             radius, 8, 1, 1, 5.0)
        out = []
        for closed, contours in shapes:
            geometry = (context.region(contours) if closed
                        else context.read("MultiLineString", [[list(p) for p in line] for line in contours]))
            if context.call("GEOSIntersects", geometry, brush) != 1:
                out.append(None)
                continue
            left = context.write(context.geom("GEOSDifference", geometry, brush))
            out.append(_polygons(left) if closed else _lines(left))
        return out


def divide(shapes):
    """Studio's Divide: every area the outlines cut each other into, as its own piece."""
    with ExitStack() as stack:
        context = _RegionContext(stack)
        regions = [context.region(contours) for contours in shapes]
        rings = [list(map(list, _closed(points))) for contours in shapes for points in contours]
        noded = context.geom("GEOSUnaryUnion", context.read("MultiLineString", rings))
        faces = context.geom("GEOSPolygonize", (c_void_p * 1)(noded), 1)
        pieces = []
        for i in range(context.call("GEOSGetNumGeometries", faces)):
            face = context.call("GEOSGetGeometryN", faces, i)
            with ExitStack() as inner:
                point = context.geom("GEOSPointOnSurface", face, stack=inner)
                owners = [k for k, region in enumerate(regions) if context.call("GEOSIntersects", region, point) == 1]
            if owners:
                pieces.append((owners[-1], _polygons(context.write(face))))
        return pieces


def subtract_all(shapes):
    """Studio's Subtract All: each shape loses whatever lies in front of it.
    `shapes` are back to front; returns the polygons left of each."""
    with ExitStack() as stack:
        context = _RegionContext(stack)
        regions = [context.region(contours) for contours in shapes]
        out = []
        for i, region in enumerate(regions):
            result = region
            for front in regions[i + 1:]:
                result = context.geom("GEOSDifference", result, front)
            out.append(_polygons(context.write(result)))
        return out


def crop(shapes):
    """Studio's Crop: keep only the areas that at least two shapes share, once."""
    with ExitStack() as stack:
        context = _RegionContext(stack)
        regions = [context.region(contours) for contours in shapes]
        shared = [context.raw("GEOSIntersection", first, second)
                  for i, first in enumerate(regions) for second in regions[i + 1:]]
        collection = context.adopt(context.collection_raw(7, shared))
        union = context.geom("GEOSUnaryUnion", collection)
        return _polygons(context.write(union))
