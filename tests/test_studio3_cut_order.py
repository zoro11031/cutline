"""cut_order against a verbatim copy of the implementation it replaced, on the Studio fixtures
and on a deterministic synthetic design."""
import math
import pathlib
import random
import unittest

from cutline import studio3_derived as D
from cutline.studio3_derived import (PICK_WEIGHT, START_WEIGHT, _area, _bbox, _outline, _q, _rev, _encloses, cu)

from tests.test_studio3_derived import FIXTURES, SAMPLES, geometry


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


class CutOrderMatchesReference(unittest.TestCase):
    """Run with the native library, and again with the Python search alone."""
    native = True

    def setUp(self):
        if self.native:
            if D._native_order_lib() is None:
                self.skipTest("the native library is not built")
        else:
            saved = D._order_lib[:]
            D._order_lib[:] = [None]
            self.addCleanup(D._order_lib.__setitem__, slice(None), saved)

    def test_fixtures(self):
        self.assertTrue(SAMPLES)
        for name in SAMPLES:
            with self.subTest(name):
                _, shapes = geometry((FIXTURES / (name + ".studio3")).read_bytes())
                self.assertEqual(D.cut_order(shapes), reference_cut_order(shapes))

    def test_synthetic_design(self):
        shapes = synthetic_shapes(100)
        order = D.cut_order(shapes)
        self.assertGreater(len(order), 100)
        self.assertEqual(order, reference_cut_order(shapes))


class CutOrderMatchesReferenceInPython(CutOrderMatchesReference):
    native = False


class NativeHypot(unittest.TestCase):
    def test_equals_math_hypot_bit_for_bit(self):
        lib = D._native_order_lib()
        if lib is None:
            self.skipTest("the native library is not built")
        rng = random.Random(7)
        pairs = [(rng.uniform(-400, 400), rng.uniform(-400, 400) * w)
                 for w in (1.0, D.START_WEIGHT, D.PICK_WEIGHT) for _ in range(20000)]
        pairs += [(D.f32(rng.uniform(0, 300)) - D.f32(rng.uniform(0, 300)), 0.0) for _ in range(2000)]
        pairs += [(3.0, 4.0), (0.0, 0.0), (5e-324 * 1e300, 1e-5), (1.0, 1.0), (D.f32(0.1), -D.f32(0.1))]
        for a, b in pairs:
            self.assertEqual(lib.cutline_core_studio3_hypot(a, b), math.hypot(a, b), (a, b))


if __name__ == "__main__":
    unittest.main()
