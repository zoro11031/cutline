"""Sections Silhouette Studio 5.0.414 derives from a document's geometry, recomputed from shapes.

Sample numbers below refer to tests/fixtures/studio3/studio5/.

Input: shapes = [shape, ...]; shape = [subpath, ...];
subpath = (closed, [(x, y, handle_in | None, handle_out | None), ...]) in page mm, y down,
handles relative to their point. page = (width_mm, height_mm).
Studio reads the f32 values stored in the file, so every input is first rounded to f32.
"""
import array
import itertools
import ctypes
import math
import struct
import zlib

from . import _native
from .geometry import cubic_point

KEY = 0xA9            # XOR key of sections 0x38 / 0x40
UNITS = 20            # cutter units per mm
MARGIN = 30           # \30,30 lower-left; Z = page - 30 units


def f32(v):
    return struct.unpack('<f', struct.pack('<f', v))[0]


def cu(v):
    """mm -> cutter units: f32 multiply, then round half up (02: 283.92499*20 -> 5678.5 -> 5679)."""
    return math.floor(f32(f32(v) * UNITS) + 0.5)


def f32s(values):
    """f32 of each value, in one pass. A finite value that overflows f32 raises OverflowError as f32 does."""
    out = array.array('f', values).tolist()
    if INF in out or -INF in out:
        return [f32(v) for v in values]
    return out


INF = float('inf')


def cus(values):
    """cu of each value, in one pass."""
    return [math.floor(v + 0.5) for v in f32s([v * UNITS for v in f32s(values)])]


class Quantized(list):
    """Shapes already rounded to f32 by _q; _q returns them as they are."""


def _q(shapes):
    if type(shapes) is Quantized:
        return shapes
    # Pass 1 lists every coordinate of every subpath (anchors first, then handle tips); one batch rounds them.
    flat, plan = [], []
    for shape in shapes:
        for closed, verts in shape:
            n = len(verts)
            flat += [v[0] for v in verts]
            flat += [v[1] for v in verts]
            tips = [i for i, v in enumerate(verts) if v[2] is not None or v[3] is not None]
            for i in tips:
                for h in verts[i][2:]:
                    if h is not None:
                        flat.append(h[0])
                        flat.append(h[1])
            plan.append((n, tips))
    q = f32s(flat)
    out, at, k = Quantized(), 0, 0
    for shape in shapes:
        subs = []
        for closed, verts in shape:
            n, tips = plan[k]
            k += 1
            xs, ys = q[at:at + n], q[at + n:at + 2 * n]
            at += 2 * n
            if tips:
                his, hos = [None] * n, [None] * n
                for i in tips:
                    hi, ho = verts[i][2], verts[i][3]
                    if hi is not None:
                        his[i] = (q[at], q[at + 1])
                        at += 2
                    if ho is not None:
                        hos[i] = (q[at], q[at + 1])
                        at += 2
                vs = list(zip(xs, ys, his, hos))
            else:
                vs = list(zip(xs, ys, [None] * n, [None] * n))
            subs.append((bool(closed), vs))
        out.append(subs)
    return out


def _segments(closed, vs, start=0):
    """[(a, b), ...] walking from vs[start]; a closed subpath ends back at its start."""
    n = len(vs)
    order = [vs[(start + i) % n] for i in range(n)]
    if closed:
        order.append(order[0])
    return list(zip(order, order[1:]))


def _ctrl(a, b):
    ho, hi = a[3], b[2]
    c1 = (a[0] + ho[0], a[1] + ho[1]) if ho is not None else (a[0], a[1])
    c2 = (b[0] + hi[0], b[1] + hi[1]) if hi is not None else (b[0], b[1])
    return c1, c2


def _is_curve(a, b):
    return a[3] is not None or b[2] is not None


def _rev(vs):
    """An open subpath walked from its other end: vertices reversed, handles swapped."""
    return [(x, y, ho, hi) for x, y, hi, ho in reversed(vs)]


def _area(vs):
    n = len(vs)
    return abs(sum(vs[i][0] * vs[(i + 1) % n][1] - vs[(i + 1) % n][0] * vs[i][1] for i in range(n))) / 2


# Two weights on page-y (the feed axis), measured separately (cutline#5):
# - PICK_WEIGHT chooses WHICH subpath is cut next, and a picked subpath's start once something has been pre-cut
#   (below). Ladder probes re-saved by Studio put its crossover between 2.0 and 2.05 on the main geometry; probe 35
#   (19's cluster turned 180 deg, entered as in 19) needs >= 2.03; the fixtures allow 2.03..2.09, and the
#   ladder re-saves that are not fixtures put the crossover below 2.05, so 2.04.
# - START_WEIGHT chooses WHERE a closed subpath starts: sample 15's 120-gon starts where only 1.711..1.826 put it.
# An OPEN path's starting end is chosen with PICK_WEIGHT: probes 42 and 43 (one line, both vertex orders) start
#   at the end only a weight above 1.9 prefers (the ends tie at 1.9); fixture 13 caps it near 2.4.
PICK_WEIGHT = 2.04
START_WEIGHT = 1.79


def _cost(p, v, w):
    """Pen travel cost from p to vertex v, both in page mm as stored (f32), NOT rounded to cutter
    units (17, 18: rounding turns exact ties into false preferences): Euclidean with page-y (the
    feed axis) weighted by w. Plain Euclidean or max-norm each fail several samples."""
    dx, dy = v[0] - p[0], v[1] - p[1]
    return math.hypot(dx, w * dy)


def _start(sub, p, w=START_WEIGHT):
    """(cost, (closed, verts, start)). Closed: the cheapest vertex by weight w; on an exact tie the larger y,
    then the larger x if the subpath winds clockwise (y down; positive signed anchor area), else the smaller x
    (13, 16 and probes 36-41; 40 and 41 separate winding from triangle vs square).
    Open: the cheaper end by PICK_WEIGHT (42, 43), reversed when that is the last vertex (11, 13, 15)."""
    closed, vs = sub
    if closed:
        # shortcut: winding from the anchors only (handles ignored; zero area counts as counterclockwise);
        # a tie on a curve-only or self-intersecting subpath is unsampled
        cw = sum(vs[i][0] * vs[(i + 1) % len(vs)][1] - vs[(i + 1) % len(vs)][0] * vs[i][1] for i in range(len(vs))) > 0
        costs = [_cost(p, v, w) for v in vs]
        best = min(costs)
        tied = [i for i, c in enumerate(costs) if c == best]
        k = tied[0] if len(tied) == 1 else min(
            tied, key=lambda k: (-cu(vs[k][1]), -cu(vs[k][0]) if cw else cu(vs[k][0])))
        return _cost(p, vs[k], PICK_WEIGHT), (True, vs, k)
    if _cost(p, vs[-1], PICK_WEIGHT) < _cost(p, vs[0], PICK_WEIGHT):   # open ends: the pick weight (42, 43)
        return _cost(p, vs[-1], PICK_WEIGHT), (False, _rev(vs), 0)
    return _cost(p, vs[0], PICK_WEIGHT), (False, vs, 0)


def _outline(closed, vs, steps=16):
    pts = [(vs[0][0], vs[0][1])]
    walk = vs + ([vs[0]] if closed else [])
    for a, b in zip(walk, walk[1:]):
        if _is_curve(a, b):
            c1, c2 = _ctrl(a, b)
            pts += [cubic_point((a[0], a[1]), c1, c2, (b[0], b[1]), i / steps) for i in range(1, steps + 1)]
        else:
            pts.append((b[0], b[1]))
    return pts


def _bbox(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def cut_order(shapes):
    """[(closed, verts, start)] in Studio's cut order. Shapes do not matter, only subpaths.
    A closed subpath waits until every subpath wholly inside it (of any shape) is cut (15, 16). From
    the pen at (0, 0) Studio repeatedly picks the cheapest-to-reach subpath that is not waiting
    (document order on a tie); then, before cutting it, it cuts nearest-first any subpath that lies
    inside its bounding box without being wholly inside it (probes 27 and 28 rule out a vertex-inside or
    centroid-inside rule), and if it cut any, it chooses the picked one's start again from the pen with
    the pick weight (probes 29-35). The pen rests where the last cut ended.
    An island inside a hole waits like any other content: its container's hole is cut after it (39).
    Exact on 42 of 43 samples (20 documents Studio saved, 23 probes it re-saved). The exception is 19,
    where Studio keeps the start the octagon had when picked: ten probes, including its own cluster
    entered the same way (35), choose again, and the cause was not found (cutline#5).
    """
    # 18: a zero-length subpath (both points equal) is not cut at all. shortcut: judged on the
    # rounded cutter units; whether a zero-length subpath on the page is also dropped, or only one
    # off the page as in 18, is unsampled.
    every = [sp for shape in _q(shapes) for sp in shape]
    flat = [c for _, vs in every for v in vs for c in (v[0], v[1])]
    units = cus(flat)
    subs, at = [], 0
    for sp in every:
        n = 2 * len(sp[1])
        if len(set(zip(units[at:at + n:2], units[at + 1:at + n:2]))) > 1:
            subs.append(sp)
        at += n
    outl = [_outline(c, vs) for c, vs in subs]
    area = [_area(o) if c else 0.0 for o, (c, _) in zip(outl, subs)]
    boxes = [_bbox(o) for o in outl]

    # A subpath wholly inside another lies inside its box, give or take
    # the boundary tolerance of the inside test (1e-3), so the box test rules most pairs out first.
    n = len(subs)
    pairs = _box_pairs(boxes, [c for c, _ in subs], area)
    waits = [set() for _ in range(n)]
    loose = [set() for _ in range(n)]
    candidates = [(i, j) for i, j, flag in pairs if flag & 1]
    for (i, j), inside in zip(candidates, _encloses(outl, candidates)):
        if inside:
            waits[i].add(j)
    for i, j, flag in pairs:
        if flag & 2 and j not in waits[i]:
            loose[i].add(j)
    return _native_walk(subs, waits, loose)


def _box_pairs(boxes, closed, area):
    """[(i, j, flag)]: closed subpath i, a smaller j, and j's box inside i's (flag bit 0: with a margin of
    1e-3; bit 1: with none), in order of i then j."""
    n = len(boxes)
    if not n:
        return []
    lib = _native_order_lib()
    flat = array.array('d', (v for b in boxes for v in b))
    flags = array.array('B', (1 if c else 0 for c in closed))
    areas = array.array('d', area)
    cap = 4 * n + 64
    for _ in range(2):   # the second call has room for every pair the first counted
        out = array.array('I', bytes(12 * cap))
        count = lib.cutline_core_studio3_box_pairs(flat.buffer_info()[0], flags.buffer_info()[0],
                                                   areas.buffer_info()[0], n, out.buffer_info()[0], cap)
        if count <= cap:
            break
        cap = count
    if count < 0:
        _native.raise_status("cut order (box pairs)", -count, _ORDER_STATUS)
    return [(out[3 * k], out[3 * k + 1], out[3 * k + 2]) for k in range(count)]


_SIZE_T_CODE = "Q" if ctypes.sizeof(ctypes.c_size_t) == 8 else ("I" if array.array("I").itemsize == 4 else "L")


def _encloses(outlines, pairs):
    """[bool] per (outer, inner) index pair: whether every point of the inner outline is inside the outer
    one, a point within 1e-3 of the outer's boundary counting as inside (16: the circle touches its rect)."""
    if not pairs:
        return []
    lib = _native_order_lib()
    pstart = array.array(_SIZE_T_CODE, [0])
    for o in outlines:
        pstart.append(pstart[-1] + len(o))
    xs = array.array('d', (p[0] for o in outlines for p in o))
    ys = array.array('d', (p[1] for o in outlines for p in o))
    outer = array.array('I', (i for i, _ in pairs))
    inner = array.array('I', (j for _, j in pairs))
    out = array.array('B', bytes(len(pairs)))

    def at(a):
        return a.buffer_info()[0] if len(a) else None

    status = lib.cutline_core_studio3_encloses(len(outlines), at(pstart), at(xs), at(ys), len(pairs),
                                               at(outer), at(inner), at(out))
    if status:
        _native.raise_status("cut order (enclosure)", status, _ORDER_STATUS)
    return [bool(v) for v in out]


_order_lib = []
_ORDER_STATUS = {1: "a required pointer was null", 2: "the subpath tables are inconsistent",
                 3: "a coordinate is not finite", 4: "an internal error occurred",
                 5: "the input is too large"}


def _native_order_lib():
    """The native library with the cut-order functions typed."""
    if not _order_lib:
        lib = _native.require()
        fn = lib.cutline_core_studio3_box_pairs
        fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                       ctypes.c_void_p, ctypes.c_size_t]
        fn.restype = ctypes.c_int64
        fn = lib.cutline_core_studio3_walk
        fn.argtypes = [ctypes.c_size_t] + [ctypes.c_void_p] * 10
        fn.restype = ctypes.c_int32
        fn = lib.cutline_core_studio3_encloses
        fn.argtypes = [ctypes.c_size_t] + [ctypes.c_void_p] * 3 + [ctypes.c_size_t] + [ctypes.c_void_p] * 3
        fn.restype = ctypes.c_int32
        lib.cutline_core_studio3_hypot.argtypes = [ctypes.c_double, ctypes.c_double]
        lib.cutline_core_studio3_hypot.restype = ctypes.c_double
        _order_lib.append(lib)
    return _order_lib[0]


def _native_walk(subs, waits, loose):
    """cut_order's walk in the native library: [(closed, verts, start)]."""
    n = len(subs)
    if not n:
        return []
    lib = _native_order_lib()
    closed = array.array('B', (1 if c else 0 for c, _ in subs))
    vstart = array.array(_SIZE_T_CODE, itertools.accumulate((len(vs) for _, vs in subs), initial=0))
    xs = array.array('d', (v[0] for _, vs in subs for v in vs))
    ys = array.array('d', (v[1] for _, vs in subs for v in vs))

    def csr(sets):
        off, flat = array.array(_SIZE_T_CODE, [0]), array.array('I')
        for s in sets:
            flat.extend(sorted(s))
            off.append(len(flat))
        return off, flat

    woff, wlist = csr(waits)
    loff, llist = csr(loose)
    out_index, out_start = array.array('I', bytes(4 * n)), array.array('i', bytes(4 * n))

    def at(a):
        return a.buffer_info()[0] if len(a) else None

    status = lib.cutline_core_studio3_walk(n, at(closed), at(vstart), at(xs), at(ys), at(woff), at(wlist),
                                           at(loff), at(llist), at(out_index), at(out_start))
    if status:
        _native.raise_status("cut order", status, _ORDER_STATUS)
    return [_walk_item(subs[i], k) for i, k in zip(out_index, out_start)]


def _walk_item(sub, k):
    closed, vs = sub
    return (True, vs, k) if closed else (False, _rev(vs) if k < 0 else vs, 0)


E_MAX_PAIRS = 21   # 15: the 120-gon's E is split 21+21+21+21+21+15


def _paths(shapes):
    """Per subpath: a curved segment is one absolute BZ (flag 0 when it opens the subpath, else 1);
    straight segments are relative E (at most 21 pairs each, consecutive ones merged), opened by an
    absolute M when the subpath starts with a line (15 confirms M, E, BZ1 and BZ1 after an E)."""
    # Pass 1 walks every subpath and lists the values that become cutter units; pass 2 converts them in one batch.
    plans, raw = [], []
    for closed, vs, k in cut_order(shapes):
        n = len(vs)
        walk = [vs[(k + i) % n] for i in range(n)] + ([vs[k]] if closed else [])
        base = len(raw)
        for a in walk:
            raw.append(a[0])
            raw.append(a[1])
        segs = []
        for j in range(len(walk) - 1):
            a, b = walk[j], walk[j + 1]
            if a[3] is not None or b[2] is not None:
                c1, c2 = _ctrl(a, b)
                segs.append((len(raw), j))
                raw += (c1[0], c1[1], c2[0], c2[1])
            else:
                segs.append((-1, j))
        plans.append((base, segs))
    q = cus(raw)
    cmds = []
    for base, segs in plans:
        for at, j in segs:
            ax, ay = q[base + 2 * j], q[base + 2 * j + 1]
            bx, by = q[base + 2 * j + 2], q[base + 2 * j + 3]
            if at >= 0:
                cmds.append('BZ%d,%d,%d,%d,%d,%d,%d,%d,%d,0' % (1 if j else 0, ay, ax, q[at + 1], q[at], q[at + 3], q[at + 2], by, bx))
                continue
            if j == 0:
                cmds.append('M%d,%d' % (ay, ax))
            d = '%d,%d' % (by - ay, bx - ax)
            if j and cmds[-1].startswith('E') and cmds[-1].count(',') + 1 < 2 * E_MAX_PAIRS:
                cmds[-1] += ',' + d
            else:
                cmds.append('E' + d)
    return cmds


def _z(page):
    w, h = page
    return cu(h) - MARGIN, cu(w) - MARGIN


_XOR = bytes(c ^ KEY for c in range(256))


def _enc(cmds):
    return b''.join(c.encode('ascii') + b'\x03' for c in cmds).translate(_XOR)


# The mat's id string as the page block stores it -> the number in TG<n> (0x40) and in 0x30[96] (= n + 1).
# 14, 16: 12x24 -> TG2, 3; every 12x12 sample, whatever its page size -> TG1, 2. Other mats are unsampled.
MAT_CODE = {'12x12': 1, '12x24': 2}


def _mat(mat):
    if mat not in MAT_CODE:
        raise ValueError('no sample for the %r mat; known: %s' % (mat, ', '.join(MAT_CODE)))
    return MAT_CODE[mat]


def cut_streams(shapes, page, mat='12x12'):
    tg = 'TG%d' % _mat(mat)
    zh, zw = _z(page)
    head = ['FN0', 'TB50,0', '\\%d,%d' % (MARGIN, MARGIN), 'Z%d,%d' % (zh, zw)]
    tail = ['\\0,0', 'M0,0']
    end = ['FN0', 'TB50,0']
    paths = _paths(shapes)
    if paths:
        s38 = head + ['FC0', 'FC0', 'FE0,0', 'FF0,0,0', 'FF0,0,0'] + paths + ['L0'] + tail + end
        s40 = [tg] + head + ['J1'] + paths + tail + ['J0'] + end
    else:
        s38 = head + tail + end
        s40 = [tg] + head + tail + end
    return _enc(s38), _enc(s40)


def _extrema_ts(p0, c1, c2, p3, i):
    # roots of the derivative of one coordinate of a cubic Bezier
    a = -p0[i] + 3 * c1[i] - 3 * c2[i] + p3[i]
    b = 2 * (p0[i] - 2 * c1[i] + c2[i])
    c = c1[i] - p0[i]
    if abs(a) < 1e-12:
        return [] if abs(b) < 1e-12 else [-c / b]
    disc = b * b - 4 * a * c
    if disc < 0:
        return []
    r = math.sqrt(disc)
    return [(-b + r) / (2 * a), (-b - r) / (2 * a)]


def _collect(shape, xs, ys):
    for closed, vs in shape:
        if not closed and len(vs) < 2:
            continue
        xs += [v[0] for v in vs]
        ys += [v[1] for v in vs]
        n = len(vs)
        for j in range(n if closed else n - 1):
            a, b = vs[j], vs[(j + 1) % n]
            if a[3] is not None or b[2] is not None:
                c1, c2 = _ctrl(a, b)
                p0, p3 = (a[0], a[1]), (b[0], b[1])
                for i in (0, 1):
                    for t in _extrema_ts(p0, c1, c2, p3, i):
                        if 0 < t < 1:
                            x, y = cubic_point(p0, c1, c2, p3, t)
                            xs.append(x); ys.append(y)


def bounds(shapes):
    """Tight bounds of the drawn outline (curve extrema, not handle tips), f32 inputs, or None."""
    xs, ys = [], []
    for shape in _q(shapes):
        _collect(shape, xs, ys)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def bounds_each(shapes):
    """bounds([shape]) for every shape, with the f32 rounding done once."""
    out = []
    for shape in _q(shapes):
        xs, ys = [], []
        _collect(shape, xs, ys)
        out.append((min(xs), min(ys), max(xs), max(ys)) if xs else None)
    return out


def bbox_array(shapes, page, mat='12x12', stream_length=None):
    """Section 0x30: 98 u32. [0] len(0x38), [1..4] floor(xmin, ymin, xmax, ymax in units),
    [5] Z height, [6] Z width, [7] 1, [8] Z height, [21] 1 if any shape, [96] mat code + 1; rest 0."""
    a = [0] * 98
    a[0] = len(cut_streams(shapes, page, mat)[0]) if stream_length is None else stream_length
    b = bounds(shapes)
    if b:
        a[1:5] = [math.floor(f32(f32(v) * UNITS)) for v in b]
        a[21] = 1
    zh, zw = _z(page)
    a[5], a[6], a[7], a[8] = zh, zw, 1, zh
    a[96] = _mat(mat) + 1
    return struct.pack('<98I', *a)


ROOT_BBOX_OFFSET = 0x2CA   # from the 01 marker of the root object block (tag 25 ae 01 00)


def root_bbox(shapes):
    """15 f32 at ROOT_BBOX_OFFSET: 3x3 row-major matrix mapping the unit square onto the content
    box [w,0,xmin, 0,h,ymin, 0,0,1], then center (cx, cy) and half-axes (w/2, 0), (0, h/2).
    No shapes: identity and (0.5, 0.5, 0.5, 0, 0, 0.5), as in the blank samples."""
    b = bounds(shapes)
    if not b:
        return struct.pack('<15f', 1, 0, 0, 0, 1, 0, 0, 0, 1, .5, .5, .5, 0, 0, .5)
    x0, y0, x1, y1 = b
    # Studio keeps f32 half-size, center = min + half (rounded to f32), and rebuilds the corner as
    # center - half: bit-exact on all samples; (min+max)/2 for the center is 1 ulp off on 18 and 19.
    hw, hh = f32((x1 - x0) / 2), f32((y1 - y0) / 2)
    cx, cy = f32(x0 + hw), f32(y0 + hh)
    return struct.pack('<15f', x1 - x0, 0, cx - hw, 0, y1 - y0, cy - hh, 0, 0, 1, cx, cy, hw, 0, 0, hh)


def _polylines(shapes, steps=48):
    out = []
    for shape in _q(shapes):
        for closed, vs in shape:
            pts = [(vs[0][0], vs[0][1])]
            for a, b in _segments(closed, vs):
                if _is_curve(a, b):
                    c1, c2 = _ctrl(a, b)
                    pts += [cubic_point((a[0], a[1]), c1, c2, (b[0], b[1]), i / steps) for i in range(1, steps + 1)]
                else:
                    pts.append((b[0], b[1]))
            out.append(pts)
    return out


_configured_libs = set()


def _native_raster_lib():
    lib = _native.require()
    lib_id = id(lib)
    if lib_id not in _configured_libs:
        for name in _RASTER_FUNCTIONS:
            fn = getattr(lib, name)
            fn.argtypes = [
                ctypes.c_void_p,
                ctypes.c_size_t,
                ctypes.c_void_p,
                ctypes.c_size_t,
                ctypes.c_size_t,
                ctypes.c_size_t,
                ctypes.c_double,
                ctypes.c_void_p,
                ctypes.c_size_t,
            ]
            fn.restype = ctypes.c_int32
        _configured_libs.add(lib_id)
    return lib


_RASTER_FUNCTIONS = (
    "cutline_core_line_coverage",
    "cutline_core_thumbnail_rgba",
    "cutline_core_preview_rgb565",
)


def _flatten(lines):
    coords = array.array('d', itertools.chain.from_iterable(itertools.chain.from_iterable(lines)))
    counts = array.array('Q', map(len, lines))
    return coords, counts


def _native_fill(name, W, H, lines, width, nbytes):
    """Call one of the byte-output raster entry points and return its bytes."""
    lib = _native_raster_lib()
    coords, counts = _flatten(lines)
    out = array.array('B', bytes(nbytes))
    rc = getattr(lib, name)(
        coords.buffer_info()[0] if len(coords) else None,
        len(coords),
        counts.buffer_info()[0] if len(counts) else None,
        len(counts),
        W,
        H,
        width,
        out.buffer_info()[0] if nbytes else None,
        nbytes,
    )
    if rc != 0:
        _native.raise_status("Drawing the preview", rc, _native.NEGATIVE_STATUS_MESSAGES)
    return out.tobytes()


def _coverage(W, H, lines, width):
    """Per-pixel coverage (0..1) of polylines drawn with a box-filtered line of this width."""
    lib = _native_raster_lib()
    coords, counts = _flatten(lines)
    out = array.array('d', [0.0]) * (W * H)
    rc = lib.cutline_core_line_coverage(
        coords.buffer_info()[0] if len(coords) else None,
        len(coords),
        counts.buffer_info()[0] if len(counts) else None,
        len(counts),
        W,
        H,
        width,
        out.buffer_info()[0] if W * H else None,
        W * H,
    )
    if rc != 0:
        _native.raise_status("Drawing the preview", rc, _native.NEGATIVE_STATUS_MESSAGES)
    return out.tolist()


def _fit(shapes, W, H, rotate, margin=0.0):
    """Scale and offsets of Studio's content fit: the box (0,0)-(xmax,ymax) of the page,
    scaled to the canvas and centered on the short axis; the preview is rotated (page x up)."""
    b = bounds(shapes)
    x1, y1 = b[2] or 1.0, b[3] or 1.0   # content on the page's left or top edge: any scale fits a 0 axis
    if rotate:     # preview: canvas x <- page y, canvas y <- -page x
        s = min((W - margin) / y1, (H - margin) / x1)
        ox, oy = (W - s * y1) / 2, (H + s * x1) / 2
        return lambda x, y: (ox + s * y, oy - s * x)
    s = min((W - margin) / x1, (H - margin) / y1)
    ox, oy = (W - s * x1) / 2, (H - s * y1) / 2
    return lambda x, y: (ox + s * x, oy + s * y)


PREVIEW_W, PREVIEW_H = 124, 172


def preview_rgb565(shapes, page, polylines=None):
    """Section 0x28. Partial: geometry mapping solved (rotated content fit); pixel values are an
    approximation: Studio's two bytes per pixel are (gray5<<3 | gray5>>2, k<<5 | gray5) with a
    3-bit k whose rule is not solved. Core line pixels are written as Studio's most common c6 f8."""
    W, H = PREVIEW_W, PREVIEW_H
    if not shapes or bounds(shapes) is None:
        return b'\xff' * (W * H * 2)
    return _native_preview(shapes, W, H, polylines)


def _preview_lines(shapes, W, H, polylines=None):
    # fitted offline by grid search over samples 02-08 (the script is not kept): scale to (W-1, H-1), a quarter pixel left
    m = _fit(shapes, W, H, True, margin=1.0)
    return [[(x - .25, y) for x, y in (m(*p) for p in pts)] for pts in (_polylines(shapes) if polylines is None else polylines)]


def _native_preview(shapes, W, H, polylines=None):
    """Rust RGB565 bytes for a non-empty document: a 0.75 px line, ink where coverage >= 0.35."""
    return _native_fill("cutline_core_preview_rgb565", W, H,
                        _preview_lines(shapes, W, H, polylines), 0.75, W * H * 2)


def _png(W, H, rgba):
    raw = b''.join(b'\x00' + rgba[y * W * 4:(y + 1) * W * 4] for y in range(H))

    def chunk(t, c):
        return struct.pack('>I', len(c)) + t + c + struct.pack('>I', zlib.crc32(t + c))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', W, H, 8, 6, 0, 0, 0))
            + chunk(b'pHYs', struct.pack('>IIB', 2835, 2835, 1))
            + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def _thumbnail_lines(shapes, W, H, polylines=None):
    # measured on 02's edges (1.5 px profiles at 38.914 and 509.896): scale = (512 - 3.64) / extent,
    # centered, then 0.28 px up-left; an offline grid search agrees (margin 4, shift -0.25)
    m = _fit(shapes, W, H, False, margin=3.64)
    return [[(x - .28, y - .28) for x, y in (m(*p) for p in pts)] for pts in (_polylines(shapes) if polylines is None else polylines)]


def _native_thumbnail_rgba(shapes, W, H, polylines=None):
    """Rust RGBA for a non-empty document. Studio's ink pixels: alpha = 255 * (1 - coverage), gray = about 254 - alpha."""
    return _native_fill("cutline_core_thumbnail_rgba", W, H,
                        _thumbnail_lines(shapes, W, H, polylines), 1.5, W * H * 4)


def thumbnail_png(shapes, size=512, polylines=None):
    """512x512 RGBA, content-fitted (not pixel-exact). Background opaque white; outline pixels as
    Studio writes them: a 1.5 px box-filtered stroke where alpha = 255*(1-coverage) and gray = 254-alpha."""
    W = H = size
    if not shapes or bounds(shapes) is None:
        rgba = b'\xff' * (W * H * 4)
    else:
        rgba = _native_thumbnail_rgba(shapes, W, H, polylines)
    return _png(W, H, rgba)
