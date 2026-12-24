"""cut_order against a verbatim copy of the implementation it replaced (on a few Studio fixtures and a
small synthetic design), and against golden orders for all fixtures and a larger synthetic design."""
import json
import math
import pathlib
import random
import unittest

from cutline import studio3_derived as D
from cutline.geometry import cubic_point
from cutline.studio3_derived import cu, f32

from tests.test_studio3_derived import FIXTURES, SAMPLES, geometry


GOLDEN = json.loads((FIXTURES.parents[1] / "golden" / "studio3" / "cut_order.json").read_text())


PICK_WEIGHT, START_WEIGHT = 2.04, 1.79


def _q(shapes):
    pair = lambda h: None if h is None else (f32(h[0]), f32(h[1]))
    return [[(bool(closed), [(f32(x), f32(y), pair(hi), pair(ho)) for x, y, hi, ho in vs]) for closed, vs in shape]
            for shape in shapes]


def _rev(vs):
    """An open subpath walked from its other end: vertices reversed, handles swapped."""
    return [(x, y, ho, hi) for x, y, hi, ho in reversed(vs)]


def _area(vs):
    n = len(vs)
    return abs(sum(vs[i][0] * vs[(i + 1) % n][1] - vs[(i + 1) % n][0] * vs[i][1] for i in range(n))) / 2


def _outline(closed, vs, steps=16):
    pts = [(vs[0][0], vs[0][1])]
    walk = vs + ([vs[0]] if closed else [])
    for a, b in zip(walk, walk[1:]):
        if a[3] is not None or b[2] is not None:
            (ox, oy), (ix, iy) = a[3] or (0, 0), b[2] or (0, 0)
            pts += [cubic_point(a[:2], (a[0] + ox, a[1] + oy), (b[0] + ix, b[1] + iy), b[:2], i / steps)
                    for i in range(1, steps + 1)]
        else:
            pts.append((b[0], b[1]))
    return pts


def _bbox(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def cut_order(shapes):
    """D.cut_order as (closed, vertices in the direction cut, start), the form the reference returns."""
    subs = [sp for shape in _q(shapes) for sp in shape]
    return [(True, subs[i][1], k) if subs[i][0] else (False, _rev(subs[i][1]) if k < 0 else subs[i][1], 0)
            for i, k in D.cut_order(shapes)]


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


def _encloses(outer, inner):
    return all(_inside(pt, outer) for pt in inner)


def _cost(p, v, w):
    dx, dy = v[0] - p[0], v[1] - p[1]
    return math.hypot(dx, w * dy)


def _start(sub, p, w=START_WEIGHT):
    closed, vs = sub
    if closed:
        cw = sum(vs[i][0] * vs[(i + 1) % len(vs)][1] - vs[(i + 1) % len(vs)][0] * vs[i][1] for i in range(len(vs))) > 0
        k = min(range(len(vs)), key=lambda k: (_cost(p, vs[k], w), -cu(vs[k][1]), -cu(vs[k][0]) if cw else cu(vs[k][0])))
        return _cost(p, vs[k], PICK_WEIGHT), (True, vs, k)
    if _cost(p, vs[-1], PICK_WEIGHT) < _cost(p, vs[0], PICK_WEIGHT):
        return _cost(p, vs[-1], PICK_WEIGHT), (False, _rev(vs), 0)
    return _cost(p, vs[0], PICK_WEIGHT), (False, vs, 0)


def reference_cut_order(shapes):
    """The quadratic search that cut_order used before it was rewritten."""
    subs = [sp for shape in _q(shapes) for sp in shape
            if len({(cu(v[0]), cu(v[1])) for v in sp[1]}) > 1]
    outl = [_outline(c, vs) for c, vs in subs]
    area = [_area(o) if c else 0.0 for o, (c, _) in zip(outl, subs)]
    boxes = [_bbox(o) for o in outl]

    def box_in(i, j, margin=0.0):
        a, b = boxes[i], boxes[j]
        return (a[0] - margin <= b[0] and a[1] - margin <= b[1]
                and b[2] <= a[2] + margin and b[3] <= a[3] + margin)

    waits = [{j for j in range(len(subs)) if j != i and subs[i][0] and area[j] < area[i]
              and box_in(i, j, 1e-3) and _encloses(outl[i], outl[j])} for i in range(len(subs))]
    loose = [{j for j in range(len(subs)) if j != i and subs[i][0] and area[j] < area[i] and j not in waits[i]
              and box_in(i, j)} for i in range(len(subs))]
    done, out = set(), []

    def cut(item, i):
        done.add(i)
        out.append(item)
        closed, vs, k = item
        v = vs[k] if closed else vs[-1]
        return v[0], v[1]

    p = (0, 0)
    while len(done) < len(subs):
        ready = [i for i in range(len(subs)) if i not in done and waits[i] <= done]
        _, item, i = min((_start(subs[i], p) + (i,) for i in ready), key=lambda t: (t[0], t[2]))
        while True:
            pend = [j for j in loose[i] if j not in done and waits[j] <= done]
            if not pend:
                break
            _, it2, j = min((_start(subs[j], p) + (j,) for j in pend), key=lambda t: (t[0], t[2]))
            p = cut(it2, j)
            item = _start(subs[i], p, PICK_WEIGHT)[1]
        p = cut(item, i)
    return out


KAPPA = 0.5522847498


def _poly(pts):
    return (True, [(x, y, None, None) for x, y in pts])


def _circle(cx, cy, r):
    k = r * KAPPA
    return (True, [(cx + r, cy, (0, -k), (0, k)), (cx, cy + r, (k, 0), (-k, 0)),
                   (cx - r, cy, (0, k), (0, -k)), (cx, cy - r, (-k, 0), (k, 0))])


def _rect(x, y, w, h, closed=True):
    return _poly([(x, y), (x + w, y), (x + w, y + h), (x, y + h)])


def _ngon(cx, cy, r, n, rot):
    return _poly([(cx + r * math.cos(rot + 2 * math.pi * i / n), cy + r * math.sin(rot + 2 * math.pi * i / n))
                  for i in range(n)])


def synthetic_shapes(count, seed=1):
    """Curves, exact ties, nested shapes, shapes with holes, open paths and overlaps, in a fixed order."""
    rng = random.Random(seed)
    shapes = []
    side = max(1, int(math.sqrt(count) / 3))
    for i in range(side * side):                       # a grid of identical squares: exact ties
        shapes.append([_rect(20 + 20 * (i % side), 20 + 20 * (i // side), 10, 10)])
    while len(shapes) < count:
        kind = rng.choice(('rect', 'circle', 'ngon', 'open', 'curve', 'nest', 'hole', 'dup', 'snap'))
        x, y, s = rng.uniform(15, 280), rng.uniform(15, 280), rng.uniform(3, 18)
        if kind == 'rect':
            shapes.append([_rect(x, y, s, rng.uniform(3, 18))])
        elif kind == 'circle':
            shapes.append([_circle(x, y, s / 2)])
        elif kind == 'ngon':
            shapes.append([_ngon(x, y, s / 2, rng.randint(3, 40), rng.uniform(0, 6))])
        elif kind == 'open':
            shapes.append([(False, [(x + rng.uniform(-s, s), y + rng.uniform(-s, s), None, None)
                                    for _ in range(rng.randint(2, 5))])])
        elif kind == 'curve':
            shapes.append([(False, [(x, y, None, (s, 0)), (x + s, y + s, (-s, 0), None)])])
        elif kind == 'nest':
            shapes.append([_rect(x, y, s * 2, s * 2)])
            shapes.append([_circle(x + s, y + s, s / 3)])
        elif kind == 'hole':
            shapes.append([_rect(x, y, s * 2, s * 2), _rect(x + s / 2, y + s / 2, s, s)])
        elif kind == 'dup' and shapes:
            shapes.append(list(rng.choice(shapes)))
        else:
            gx, gy = 5 * round(x / 5), 5 * round(y / 5)   # on a coarse grid: ties between shapes
            shapes.append([_rect(gx, gy, 5, 5)])
    return shapes[:count]


def encode(order):
    """[closed, start, vertex count, first x, first y] per cut subpath, as the golden file stores it."""
    return [[int(c), k, len(vs), vs[0][0], vs[0][1]] for c, vs, k in order]


REFERENCE_SAMPLES = ("02", "05", "15", "16", "19", "39")   # numbers of the fixtures the old search runs on


class CutOrderMatchesReference(unittest.TestCase):
    """The old search is the oracle for the order; it is quadratic, so only a few documents run it."""

    def test_fixtures(self):
        names = [n for n in SAMPLES if n[:2] in REFERENCE_SAMPLES]
        self.assertTrue(names)
        for name in names:
            with self.subTest(name):
                _, shapes = geometry((FIXTURES / (name + ".studio3")).read_bytes())
                self.assertEqual(cut_order(shapes), reference_cut_order(shapes))

    def test_synthetic_design(self):
        shapes = synthetic_shapes(100)
        order = cut_order(shapes)
        self.assertGreater(len(order), 100)
        self.assertEqual(order, reference_cut_order(shapes))


class CutOrderMatchesGolden(unittest.TestCase):
    """Orders recorded from the implementation above, which the native code reproduced exactly."""

    def test_fixtures(self):
        for name in SAMPLES:
            with self.subTest(name):
                _, shapes = geometry((FIXTURES / (name + ".studio3")).read_bytes())
                self.assertEqual(encode(cut_order(shapes)), GOLDEN["fixture:" + name])

    def test_synthetic_designs(self):
        for n, seed in ((100, 1), (300, 2)):
            with self.subTest(n=n):
                self.assertEqual(encode(cut_order(synthetic_shapes(n, seed))), GOLDEN[f"synthetic:{n}:{seed}"])


class Enclosure(unittest.TestCase):
    def test_crossing_and_touching_polygons_match_the_reference(self):
        rng = random.Random(5)
        outlines = [[(rng.uniform(0, 30), rng.uniform(0, 30)) for _ in range(rng.randint(3, 9))] for _ in range(14)]
        outlines += [[(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)],
                     [(0.0, 5.0), (10.0005, 5.0), (5.0, 9.9995)],     # on and within eps of the boundary
                     [(2.0, 2.0), (4.0, 2.0), (4.0, 4.0)]]
        shapes = [[_poly(points)] for points in outlines]
        self.assertEqual(cut_order(shapes), reference_cut_order(shapes))

    def test_non_finite_point_raises_value_error(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 4581401; the fork already behaved this way."""
        with self.assertRaises(ValueError):
            D.cut_order([[_poly([(float("nan"), 0.0), (0.5, 0.5)])]])


class NativeHypot(unittest.TestCase):
    def test_equals_math_hypot_bit_for_bit(self):
        lib = D.native_lib()
        rng = random.Random(7)
        pairs = [(rng.uniform(-400, 400), rng.uniform(-400, 400) * w)
                 for w in (1.0, START_WEIGHT, PICK_WEIGHT) for _ in range(20000)]
        pairs += [(D.f32(rng.uniform(0, 300)) - D.f32(rng.uniform(0, 300)), 0.0) for _ in range(2000)]
        pairs += [(3.0, 4.0), (0.0, 0.0), (5e-324 * 1e300, 1e-5), (1.0, 1.0), (D.f32(0.1), -D.f32(0.1))]
        for a, b in pairs:
            self.assertEqual(lib.cutline_core_studio3_hypot(a, b), math.hypot(a, b), (a, b))


if __name__ == "__main__":
    unittest.main()
