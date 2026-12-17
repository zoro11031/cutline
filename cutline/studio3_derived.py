"""Sections Silhouette Studio 5.0.414 derives from a document's geometry, recomputed from shapes.

Sample numbers below refer to tests/fixtures/studio3/studio5/.

Input: shapes = [shape, ...]; shape = [subpath, ...];
subpath = (closed, [(x, y, handle_in | None, handle_out | None), ...]) in page mm, y down,
handles relative to their point. page = (width_mm, height_mm).
Studio reads the f32 values stored in the file, so every input is first rounded to f32.
"""
import array
import ctypes
import heapq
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


def _q(shapes):
    out = []
    for shape in shapes:
        subs = []
        for closed, verts in shape:
            vs = []
            for x, y, hi, ho in verts:
                hi = None if hi is None else (f32(hi[0]), f32(hi[1]))
                ho = None if ho is None else (f32(ho[0]), f32(ho[1]))
                vs.append((f32(x), f32(y), hi, ho))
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
        k = min(range(len(vs)), key=lambda k: (_cost(p, vs[k], w), -cu(vs[k][1]), -cu(vs[k][0]) if cw else cu(vs[k][0])))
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


def _inside(pt, poly, eps=1e-3):
    """Point in polygon; a point on the boundary counts as inside (16: the circle touches its rect)."""
    x, y = pt
    c = False
    for i in range(len(poly)):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % len(poly)]
        L2 = (x2 - x1) ** 2 + (y2 - y1) ** 2
        t = 0 if L2 == 0 else max(0, min(1, ((x - x1) * (x2 - x1) + (y - y1) * (y2 - y1)) / L2))
        if math.hypot(x - x1 - t * (x2 - x1), y - y1 - t * (y2 - y1)) < eps:
            return True
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            c = not c
    return c


def _bbox(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _encloses(outer, inner):
    return all(_inside(pt, outer) for pt in inner)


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
    subs = [sp for shape in _q(shapes) for sp in shape
            if len({(cu(v[0]), cu(v[1])) for v in sp[1]}) > 1]
    outl = [_outline(c, vs) for c, vs in subs]
    area = [_area(o) if c else 0.0 for o, (c, _) in zip(outl, subs)]
    boxes = [_bbox(o) for o in outl]

    # A subpath wholly inside another lies inside its box, give or take
    # _inside's boundary tolerance, so the box test rules most pairs out first.
    n = len(subs)
    pairs = _box_pairs(boxes, [c for c, _ in subs], area)
    waits = [set() for _ in range(n)]
    loose = [set() for _ in range(n)]
    for i, j, flag in pairs:
        if flag & 1 and _encloses(outl[i], outl[j]):
            waits[i].add(j)
    for i, j, flag in pairs:
        if flag & 2 and j not in waits[i]:
            loose[i].add(j)
    return _walk(subs, waits, loose)


def _box_pairs(boxes, closed, area):
    """[(i, j, flag)]: closed subpath i, a smaller j, and j's box inside i's (flag bit 0: with a margin of
    1e-3; bit 1: with none), in order of i then j."""
    n = len(boxes)
    lib = _native_order_lib()
    if lib is not None and n:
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

    def box_in(i, j, margin):
        a, b = boxes[i], boxes[j]
        return (a[0] - margin <= b[0] and a[1] - margin <= b[1]
                and b[2] <= a[2] + margin and b[3] <= a[3] + margin)

    return [(i, j, 1 | (2 if box_in(i, j, 0.0) else 0))
            for i in range(n) if closed[i] for j in range(n)
            if j != i and area[j] < area[i] and box_in(i, j, 1e-3)]


_order_lib = []
_ORDER_STATUS = {1: "a required pointer was null", 2: "the subpath tables are inconsistent",
                 3: "a coordinate is not finite", 4: "an internal error occurred",
                 5: "the input is too large"}


def _native_order_lib():
    """The native library with the cut-order functions typed, or None."""
    if not _order_lib:
        lib = _native.load()
        try:
            fn = lib.cutline_core_studio3_box_pairs
            fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                           ctypes.c_void_p, ctypes.c_size_t]
            fn.restype = ctypes.c_int64
            fn = lib.cutline_core_studio3_walk
            fn.argtypes = [ctypes.c_size_t] + [ctypes.c_void_p] * 10
            fn.restype = ctypes.c_int32
            lib.cutline_core_studio3_hypot.argtypes = [ctypes.c_double, ctypes.c_double]
            lib.cutline_core_studio3_hypot.restype = ctypes.c_double
        except AttributeError:   # no library, or one built before these functions
            lib = None
        _order_lib.append(lib)
    return _order_lib[0]


def _native_walk(subs, waits, loose):
    """cut_order's walk in the native library: [(closed, verts, start)], or None when it is not there."""
    lib = _native_order_lib()
    n = len(subs)
    if lib is None or not n:
        return None
    closed = array.array('B', (1 if c else 0 for c, _ in subs))
    vstart = array.array('Q', [0])
    for _, vs in subs:
        vstart.append(vstart[-1] + len(vs))
    xs = array.array('d', (v[0] for _, vs in subs for v in vs))
    ys = array.array('d', (v[1] for _, vs in subs for v in vs))

    def csr(sets):
        off, flat = array.array('Q', [0]), array.array('I')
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


def _walk(subs, waits, loose):
    """The pen's walk over the subpaths (see cut_order), as [(closed, verts, start)]."""
    native = _native_walk(subs, waits, loose)
    if native is not None:
        return native
    n = len(subs)
    anchors = [([v[0] for v in vs], [v[1] for v in vs]) for _, vs in subs]
    box = [(min(xs), min(ys), max(xs), max(ys)) for xs, ys in anchors]
    cw = [closed and sum(xs[i] * ys[(i + 1) % len(xs)] - xs[(i + 1) % len(xs)] * ys[i] for i in range(len(xs))) > 0
          for (closed, _), (xs, ys) in zip(subs, anchors)]
    hypot = math.hypot

    def reach(i, p, w):
        """(cost, start) of subpath i from the pen p: what _start returned, with the start as a vertex
        index (closed) or as -1 for an open subpath walked from its last vertex."""
        px, py = p
        xs, ys = anchors[i]
        if subs[i][0]:
            costs = [hypot(x - px, w * (y - py)) for x, y in zip(xs, ys)]
            m = min(costs)
            ties = [k for k, c in enumerate(costs) if c == m]
            if len(ties) == 1:
                k = ties[0]
            else:   # the tie rule needs cutter units; only tied vertices pay for them
                vs = subs[i][1]
                k = min(ties, key=lambda k: (-cu(vs[k][1]), -cu(vs[k][0]) if cw[i] else cu(vs[k][0])))
            return hypot(xs[k] - px, PICK_WEIGHT * (ys[k] - py)), k
        last = hypot(xs[-1] - px, PICK_WEIGHT * (ys[-1] - py))
        first = hypot(xs[0] - px, PICK_WEIGHT * (ys[0] - py))
        return (last, -1) if last < first else (first, 0)

    def nearest(cands, p):
        """(cost, index, start) of the cheapest candidate, the lowest index on a tie. Candidates are tried
        by a lower bound on their cost (the distance to their box at the smaller weight, shaved to stay
        below float rounding), and the search stops when the bound passes the best cost."""
        px, py = p
        bounds = []
        for i in cands:
            x0, y0, x1, y1 = box[i]
            dx = x0 - px if px < x0 else (px - x1 if px > x1 else 0.0)
            dy = y0 - py if py < y0 else (py - y1 if py > y1 else 0.0)
            bounds.append((hypot(dx, START_WEIGHT * dy) * (1 - 1e-9), i))
        heapq.heapify(bounds)
        best = None
        while bounds and (best is None or bounds[0][0] <= best[0]):
            _, i = heapq.heappop(bounds)
            cost, k = reach(i, p, START_WEIGHT)
            if best is None or (cost, i) < best[:2]:
                best = (cost, i, k)
        return best

    blocked = [len(w) for w in waits]
    unblocks = [[] for _ in range(n)]
    for i, w in enumerate(waits):
        for j in w:
            unblocks[j].append(i)
    ready = {i for i in range(n) if not blocked[i]}
    done, out = [False] * n, []

    def cut(i, k):
        done[i] = True
        ready.discard(i)
        for j in unblocks[i]:
            blocked[j] -= 1
            if not blocked[j]:
                ready.add(j)
        out.append(i)
        starts[i] = k
        xs, ys = anchors[i]
        c = k if subs[i][0] else (0 if k < 0 else -1)
        return xs[c], ys[c]

    starts = {}
    p = (0, 0)
    while len(out) < n:
        _, i, k = nearest(ready, p)
        # anything only partly inside it (inside its box, not wholly inside it) is cut first, nearest
        # first; then its start is chosen again from where the pen is (probes 29-35; 19 is the exception).
        while True:
            pend = [j for j in loose[i] if not done[j] and not blocked[j]]
            if not pend:
                break
            _, j, kj = nearest(pend, p)
            p = cut(j, kj)
            k = reach(i, p, PICK_WEIGHT)[1]
        p = cut(i, k)
    return [_walk_item(subs[i], starts[i]) for i in out]


E_MAX_PAIRS = 21   # 15: the 120-gon's E is split 21+21+21+21+21+15


def _paths(shapes):
    """Per subpath: a curved segment is one absolute BZ (flag 0 when it opens the subpath, else 1);
    straight segments are relative E (at most 21 pairs each, consecutive ones merged), opened by an
    absolute M when the subpath starts with a line (15 confirms M, E, BZ1 and BZ1 after an E)."""
    cmds = []
    for closed, vs, k in cut_order(shapes):
        n = len(vs)
        walk = [vs[(k + i) % n] for i in range(n)] + ([vs[k]] if closed else [])
        for j, (a, b) in enumerate(zip(walk, walk[1:])):
            if _is_curve(a, b):
                c1, c2 = _ctrl(a, b)
                nums = [cu(a[1]), cu(a[0]), cu(c1[1]), cu(c1[0]), cu(c2[1]), cu(c2[0]), cu(b[1]), cu(b[0])]
                cmds.append('BZ%d,%s,0' % (1 if j else 0, ','.join(map(str, nums))))
                continue
            if j == 0:
                cmds.append('M%d,%d' % (cu(a[1]), cu(a[0])))
            d = '%d,%d' % (cu(b[1]) - cu(a[1]), cu(b[0]) - cu(a[0]))
            if j and cmds[-1].startswith('E') and cmds[-1].count(',') + 1 < 2 * E_MAX_PAIRS:
                cmds[-1] += ',' + d
            else:
                cmds.append('E' + d)
    return cmds


def _z(page):
    w, h = page
    return cu(h) - MARGIN, cu(w) - MARGIN


def _enc(cmds):
    return bytes(c ^ KEY for c in b''.join(c.encode('ascii') + b'\x03' for c in cmds))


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


def bounds(shapes):
    """Tight bounds of the drawn outline (curve extrema, not handle tips), f32 inputs, or None."""
    xs, ys = [], []
    for shape in _q(shapes):
        for closed, vs in shape:
            for a, b in _segments(closed, vs):
                xs += [a[0], b[0]]; ys += [a[1], b[1]]
                if _is_curve(a, b):
                    c1, c2 = _ctrl(a, b)
                    p0, p3 = (a[0], a[1]), (b[0], b[1])
                    for i in (0, 1):
                        for t in _extrema_ts(p0, c1, c2, p3, i):
                            if 0 < t < 1:
                                x, y = cubic_point(p0, c1, c2, p3, t)
                                xs.append(x); ys.append(y)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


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
    lib = _native.load()
    if lib is None:
        return None
    lib_id = id(lib)
    if lib_id not in _configured_libs:
        try:
            fns = [getattr(lib, name) for name in _RASTER_FUNCTIONS]
        except AttributeError:
            return None
        for fn in fns:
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


# Status -1 covers a non-finite coordinate or width; the Python rasterizer then
# raises its own error for that input.
_RASTER_INVALID = -1

_RASTER_FUNCTIONS = (
    "cutline_core_line_coverage",
    "cutline_core_thumbnail_rgba",
    "cutline_core_preview_rgb565",
)


def _native_fill(name, W, H, lines, width, nbytes):
    """Call one of the byte-output raster entry points. Returns bytes, or None."""
    lib = _native_raster_lib()
    if lib is None:
        return None
    coords = array.array('d')
    counts = array.array('Q')
    for pts in lines:
        counts.append(len(pts))
        for x, y in pts:
            coords.append(x)
            coords.append(y)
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
    if rc == _RASTER_INVALID:
        return None
    if rc != 0:
        _native.raise_status("Drawing the preview", rc, _native.NEGATIVE_STATUS_MESSAGES)
    return out.tobytes()


def _native_coverage(W, H, lines, width):
    lib = _native_raster_lib()
    if lib is None:
        return None
    coords = array.array('d')
    counts = array.array('Q')
    for pts in lines:
        counts.append(len(pts))
        for x, y in pts:
            coords.append(x)
            coords.append(y)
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
    if rc == _RASTER_INVALID:
        return None
    if rc != 0:
        _native.raise_status("Drawing the preview", rc, _native.NEGATIVE_STATUS_MESSAGES)
    return out.tolist()


def _coverage(W, H, lines, width):
    """Per-pixel coverage (0..1) of polylines drawn with a box-filtered line of this width.

    Uses the Rust core when it is loaded, otherwise `_py_coverage`."""
    cov = _native_coverage(W, H, lines, width)
    if cov is not None:
        return cov
    return _py_coverage(W, H, lines, width)


def _py_coverage(W, H, lines, width):
    """Pure-Python reference for `_coverage`."""
    cov = [0.0] * (W * H)
    r = width / 2 + 1
    for pts in lines:
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            dx, dy = bx - ax, by - ay
            L2 = dx * dx + dy * dy
            steep = abs(dy) > abs(dx)
            lo, hi = (min(ay, by), max(ay, by)) if steep else (min(ax, bx), max(ax, bx))
            cells = []
            for major in range(int(lo - r), int(hi + r) + 1):
                c = major + .5
                if steep:
                    m = ax if dy == 0 else ax + dx * (min(max(c, lo), hi) - ay) / dy
                    cells += [(int(m) + k, major) for k in range(-int(r) - 1, int(r) + 2)]
                else:
                    m = ay if dx == 0 else ay + dy * (min(max(c, lo), hi) - ax) / dx
                    cells += [(major, int(m) + k) for k in range(-int(r) - 1, int(r) + 2)]
            for px, py in cells:
                if 0 <= px < W and 0 <= py < H:
                    cx, cy = px + .5, py + .5
                    t = 0 if L2 == 0 else max(0, min(1, ((cx - ax) * dx + (cy - ay) * dy) / L2))
                    d = math.hypot(cx - ax - t * dx, cy - ay - t * dy)
                    c = max(0.0, min(1.0, width / 2 + .5 - d))
                    if c > cov[py * W + px]:
                        cov[py * W + px] = c
    return cov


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


def preview_rgb565(shapes, page):
    """Section 0x28. Partial: geometry mapping solved (rotated content fit); pixel values are an
    approximation: Studio's two bytes per pixel are (gray5<<3 | gray5>>2, k<<5 | gray5) with a
    3-bit k whose rule is not solved. Core line pixels are written as Studio's most common c6 f8."""
    W, H = PREVIEW_W, PREVIEW_H
    if not shapes or bounds(shapes) is None:
        return b'\xff' * (W * H * 2)
    rgb565 = _native_preview(shapes, W, H)
    if rgb565 is None:
        rgb565 = _py_preview(shapes, W, H)
    return rgb565


def _preview_lines(shapes, W, H):
    # fitted offline by grid search over samples 02-08 (the script is not kept): scale to (W-1, H-1), a quarter pixel left
    m = _fit(shapes, W, H, True, margin=1.0)
    return [[(x - .25, y) for x, y in (m(*p) for p in pts)] for pts in _polylines(shapes)]


def _py_preview(shapes, W, H):
    """Pure-Python RGB565 bytes for a non-empty document. A 0.75 px line, ink where coverage >= 0.35."""
    cov = _py_coverage(W, H, _preview_lines(shapes, W, H), 0.75)
    out = bytearray()
    for c in cov:
        out += b'\xc6\xf8' if c >= .35 else b'\xff\xff'
    return bytes(out)


def _native_preview(shapes, W, H):
    """Rust RGB565 bytes for a non-empty document, or None if the native core is unavailable."""
    return _native_fill("cutline_core_preview_rgb565", W, H,
                        _preview_lines(shapes, W, H), 0.75, W * H * 2)


def _png(W, H, rgba):
    raw = b''.join(b'\x00' + rgba[y * W * 4:(y + 1) * W * 4] for y in range(H))

    def chunk(t, c):
        return struct.pack('>I', len(c)) + t + c + struct.pack('>I', zlib.crc32(t + c))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', W, H, 8, 6, 0, 0, 0))
            + chunk(b'pHYs', struct.pack('>IIB', 2835, 2835, 1))
            + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def _thumbnail_lines(shapes, W, H):
    # measured on 02's edges (1.5 px profiles at 38.914 and 509.896): scale = (512 - 3.64) / extent,
    # centered, then 0.28 px up-left; an offline grid search agrees (margin 4, shift -0.25)
    m = _fit(shapes, W, H, False, margin=3.64)
    return [[(x - .28, y - .28) for x, y in (m(*p) for p in pts)] for pts in _polylines(shapes)]


def _py_thumbnail_rgba(shapes, W, H):
    """Pure-Python RGBA for a non-empty document. Used when the Rust core is not loaded."""
    rgba = bytearray(b'\xff' * (W * H * 4))
    cov = _py_coverage(W, H, _thumbnail_lines(shapes, W, H), 1.5)
    for i, c in enumerate(cov):
        a = int(round(255 * (1 - c)))
        if a < 255:
            # Studio's ink pixels: alpha = 255 * (1 - coverage), gray = about 254 - alpha
            rgba[i * 4:i * 4 + 4] = bytes((254 - a,) * 3 + (a,))
    return bytes(rgba)


def _native_thumbnail_rgba(shapes, W, H):
    """Rust RGBA for a non-empty document, or None if the native core is unavailable."""
    return _native_fill("cutline_core_thumbnail_rgba", W, H,
                        _thumbnail_lines(shapes, W, H), 1.5, W * H * 4)


def thumbnail_png(shapes, size=512):
    """512x512 RGBA, content-fitted (not pixel-exact). Background opaque white; outline pixels as
    Studio writes them: a 1.5 px box-filtered stroke where alpha = 255*(1-coverage) and gray = 254-alpha."""
    W = H = size
    if not shapes or bounds(shapes) is None:
        rgba = b'\xff' * (W * H * 4)
    else:
        rgba = _native_thumbnail_rgba(shapes, W, H)
        if rgba is None:
            rgba = _py_thumbnail_rgba(shapes, W, H)
    return _png(W, H, rgba)
