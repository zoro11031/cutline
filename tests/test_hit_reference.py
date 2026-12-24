"""nearest_segment, hit, bounds and snap_move against the unaccelerated originals."""
import math
import random
import unittest

from cutline import editor_model as em, geometry, path_edit, toolpath


def old_nearest_segment(nodes, position):
    best = None
    for i in nodes.segments():
        curve = nodes.curve(i)
        steps = 64
        for step in range(steps + 1):
            t = step / steps
            d = math.dist(geometry.cubic_point(*curve, t), position)
            if best is None or d < best[0]:
                best = (d, i, t)
    d, i, t = best
    lo, hi = max(0.0, t - 1 / 64), min(1.0, t + 1 / 64)
    curve = nodes.curve(i)
    for _ in range(24):
        m1, m2 = lo + (hi - lo) / 3, hi - (hi - lo) / 3
        if math.dist(geometry.cubic_point(*curve, m1), position) < math.dist(geometry.cubic_point(*curve, m2), position):
            hi = m2
        else:
            lo = m1
    t = (lo + hi) / 2
    return math.dist(geometry.cubic_point(*curve, t), position), i, t


def old_bounds(shapes):
    xs, ys = zip(*(p for s in shapes for path in em._selection_paths(s) for p in path.points))
    return geometry.Rect(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def old_hit(shape, point, tolerance):
    paths = em._selection_paths(shape)
    closed_edges = [e for path in paths if path.closed for e in toolpath._edges(path.points, True)]
    if toolpath._inside(point, closed_edges):
        return True
    open_edges = [e for path in paths if not path.closed for e in toolpath._edges(path.points, False)]
    for a, b in (*closed_edges, *open_edges):
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / (dx*dx + dy*dy) if a != b else 0
        t = max(0, min(1, t))
        if math.dist(point, (a[0] + t*dx, a[1] + t*dy)) <= tolerance:
            return True
    return False


def old_outline(shape):
    """The points of a Path shape's cut path."""
    def place(p):
        return shape.x + p[0] * shape.width, shape.y + p[1] * shape.height

    anchors = [place(p) for p in shape.points]
    out = anchors[:1] if shape.handles else anchors
    for i in range(len(anchors) - (not shape.closed) if shape.handles else 0):
        j = (i + 1) % len(anchors)
        a, b, first, second = anchors[i], anchors[j], shape.handles[i], shape.handles[j]
        c1, c2 = place(first[1]) if first else a, place(second[0]) if second else b
        if c1 == a and c2 == b:
            out.append(b)
            continue
        steps = max(8, min(64, round((math.dist(a, c1) + math.dist(c1, c2) + math.dist(c2, b)) / 0.4)))
        out.extend(geometry.cubic_point(a, c1, c2, b, step / steps) for step in range(1, steps + 1))
    if shape.handles and shape.closed and len(out) > 1 and out[-1] == out[0]:
        out.pop()
    orient = shape.orienter()
    turned = shape.rotation or shape.flip_x or shape.flip_y
    return tuple(orient(*p) if turned else p for p in out)


def old_touched(shape, left, top, right, bottom):
    def meets(a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        enter, leave = 0.0, 1.0
        for step, room in ((-dx, a[0] - left), (dx, right - a[0]), (-dy, a[1] - top), (dy, bottom - a[1])):
            if step == 0:
                if room < 0:
                    return False
            elif step < 0:
                enter = max(enter, room / step)
            else:
                leave = min(leave, room / step)
            if enter > leave:
                return False
        return True

    return any(any(left <= x <= right and top <= y <= bottom for x, y in path.points)
               or any(meets(a, b) for a, b in toolpath._edges(path.points, path.closed))
               for path in em._selection_paths(shape))


def old_snap_move(shapes, indices, dx, dy, width, height, tolerance, guides=(), hidden=frozenset()):
    selection = old_bounds(shapes[i] for i in indices)
    others = [old_bounds((s,)) for i, s in enumerate(shapes)
              if s.visible and s.layer.strip() not in hidden and i not in indices]
    targets = ([0, width / 2, width], [0, height / 2, height])
    for orient, pos in guides:
        if orient == "v":
            targets[0].append(pos)
        elif orient == "h":
            targets[1].append(pos)
    for box in others:
        targets[0].extend((box.x, box.x + box.w / 2, box.x2))
        targets[1].extend((box.y, box.y + box.h / 2, box.y2))
    moves = []
    for axis, size, delta, candidates in zip(("x", "y"), ("w", "h"), (dx, dy), targets):
        start, length = getattr(selection, axis) + delta, getattr(selection, size)
        shift = min((guide - (start + length * anchor) for guide in candidates for anchor in (0, 0.5, 1)), key=abs)
        moves.append(delta + shift if abs(shift) <= tolerance else delta)
    return tuple(moves)


def random_nodes(rng, count, closed):
    pts = tuple((rng.uniform(0, 200), rng.uniform(0, 200)) for _ in range(count))
    handles = tuple(() if rng.random() < 0.4 else
                    ((p[0] - 5, p[1] + 3), (p[0] + rng.uniform(-9, 9), p[1] + rng.uniform(-9, 9)), rng.random() < 0.5)
                    for p in pts)
    return path_edit.Nodes(pts, handles, closed)


def random_shapes(rng, count):
    kinds = ("Rectangle", "Ellipse", "Rounded rectangle", "Line", "Path")
    shapes = []
    for _ in range(count):
        kind = rng.choice(kinds)
        extra = {}
        if kind == "Path":
            extra = {"points": tuple((rng.random(), rng.random()) for _ in range(rng.randint(3, 6)))}
        shapes.append(em.Shape(kind, rng.uniform(0, 250), rng.uniform(0, 250), rng.uniform(2, 40), rng.uniform(2, 40),
                               rotation=rng.choice((0, 0, 30, 90)), flip_x=rng.random() < 0.2,
                               visible=rng.random() < 0.9, layer=rng.choice(("", "a", "b")), **extra))
    return shapes


class TestReference(unittest.TestCase):
    def test_nearest_segment(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        rng = random.Random(1)
        for n, closed in ((2, False), (3, True), (12, True), (60, False), (60, True)):
            nodes = random_nodes(rng, n, closed)
            for _ in range(40):
                q = (rng.uniform(-20, 220), rng.uniform(-20, 220))
                self.assertEqual(path_edit.nearest_segment(nodes, q), old_nearest_segment(nodes, q))
            # a point on the outline, and one that ties between coincident segments
            on = geometry.cubic_point(*nodes.curve(0), 0.5)
            self.assertEqual(path_edit.nearest_segment(nodes, on), old_nearest_segment(nodes, on))
        same = path_edit.Nodes(((0, 0), (10, 0), (0, 0), (10, 0)), (), True)
        for q in ((5, 3), (5, -3), (5, 0)):
            self.assertEqual(path_edit.nearest_segment(same, q), old_nearest_segment(same, q))

    def test_curves_and_turns(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 4581401; the fork already behaved this way."""
        rng = random.Random(3)
        for _ in range(120):
            count = rng.choice((1, 2, 5, 20, 40))
            points = tuple((rng.random(), rng.choice((0.0, 1.0, rng.random()))) for _ in range(count))
            handles = tuple(() if rng.random() < 0.3 else
                            ((x - rng.random() / 3, y), (x + rng.random() / 3, y + 0.2), True) for x, y in points)
            shape = em.Shape("Path", rng.uniform(0, 90), rng.uniform(0, 90), rng.uniform(1, 60), rng.uniform(1, 60),
                             rotation=rng.choice((0, 30, 90)), flip_y=rng.random() < 0.3, closed=rng.random() < 0.6,
                             points=points, handles=handles if rng.random() < 0.7 else ())
            box = em.bounds((shape,))  # measured before the paths are built
            expected = old_outline(shape)
            self.assertEqual(shape.path().points, expected)
            self.assertEqual(box, old_bounds((shape,)))
            moved = em.move((shape,), {0}, 3.7, -1.3)[0]  # reuses the packed input
            self.assertEqual(moved.path().points, old_outline(moved))
            for _ in range(20):
                point = rng.choice(expected + ((rng.uniform(0, 150), rng.uniform(0, 150)),))
                self.assertEqual(em.hit(shape, point, 0.0), old_hit(shape, point, 0.0))
                area = (point[0], point[1] - 2, point[0] + 3, point[1])
                self.assertEqual(em.touched(shape, *area), old_touched(shape, *area))

    def test_hit_bounds_snap(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        rng = random.Random(2)
        shapes = random_shapes(rng, 150)
        for _ in range(300):
            point = (rng.uniform(-10, 300), rng.uniform(-10, 300))
            tol = rng.choice((0.0, 1.0, 3.0))
            for shape in shapes[:40]:
                self.assertEqual(em.hit(shape, point, tol), old_hit(shape, point, tol))
        for _ in range(60):
            chosen = rng.sample(range(len(shapes)), rng.randint(1, 20))
            self.assertEqual(em.bounds([shapes[i] for i in chosen]), old_bounds([shapes[i] for i in chosen]))
        for _ in range(30):
            chosen = frozenset(rng.sample(range(len(shapes)), rng.randint(1, 20)))
            args = (rng.uniform(-30, 30), rng.uniform(-30, 30), 297, 210, 4, (("v", 100), ("h", 50)), frozenset({"a"}))
            self.assertEqual(em.snap_move(shapes, chosen, *args), old_snap_move(shapes, chosen, *args))


if __name__ == "__main__":
    unittest.main()
