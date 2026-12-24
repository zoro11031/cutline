"""Interlock Shapes in Design and Nest Job in Send: nothing overlaps, leaves the area or changes the design."""

import dataclasses
import math
import random
import unittest

from cutline import editor_model as em, importer, job, nest_job, template, transforms

FRAME = em.Shape("Compound", 0, 0, 80, 80, contours=(((0, 0), (1, 0), (1, 1), (0, 1)),
                                                     ((.1, .1), (.9, .1), (.9, .9), (.1, .9))))
L_SHAPE = ((0, 0), (.2, 0), (.2, .8), (1, .8), (1, 1), (0, 1))
U_SHAPE = ((0, 0), (1, 0), (1, 1), (.6, 1), (.5, .3), (.4, 1), (0, 1))


def edges(points, closed=True):
    return list(zip(points, (*points[1:], points[0]))) if closed else list(zip(points, points[1:]))


def _from_segment(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    size = dx * dx + dy * dy
    t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / size)) if size else 0
    return math.dist(p, (a[0] + t * dx, a[1] + t * dy))


def gap(first, second):
    """The distance between two lists of edges, 0 where they cross."""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    best = math.inf
    for a, b in first:
        for c, d in second:
            if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
                return 0
            best = min(best, _from_segment(a, c, d), _from_segment(b, c, d),
                       _from_segment(c, a, b), _from_segment(d, a, b))
    return best


def covers(rings, point):
    """Even-odd: whether the material of one object covers a point."""
    inside = False
    for a, b in (edge for ring in rings for edge in edges(ring)):
        if (a[1] > point[1]) != (b[1] > point[1]) and \
                point[0] < a[0] + (b[0] - a[0]) * (point[1] - a[1]) / (b[1] - a[1]):
            inside = not inside
    return inside


def random_shape(rng):
    box = dict(x=rng.uniform(0, 300), y=rng.uniform(0, 300), width=rng.uniform(6, 50), height=rng.uniform(6, 50),
               rotation=rng.choice((0, 0, 17.3, 200)))
    kind = rng.choice(("box", "star", "L", "frame"))
    if kind == "box":
        return em.Shape("Rectangle", radius=0, **box)
    if kind == "L":
        return em.Shape("Path", points=L_SHAPE, **box)
    if kind == "star":
        return em.Shape("Path", points=tuple(
            (.5 + r * math.cos(math.tau * i / 10), .5 + r * math.sin(math.tau * i / 10))
            for i in range(10) for r in (rng.uniform(.15, .5),)), **box)
    return dataclasses.replace(FRAME, **{**box, "width": box["width"] + 30, "height": box["height"] + 30})


class InterlockTests(unittest.TestCase):
    def check(self, shapes, placed, inside, padding):
        """`placed` shapes keep `padding` apart and half of it from the border, by their real outlines."""
        rings = [[path.points for path in shapes[i].paths()] for i in placed]
        lines = [[edge for ring in item for edge in edges(ring)] for item in rings]
        border = edges(inside)
        for a, item in enumerate(rings):
            self.assertTrue(covers([inside], item[0][0]))
            self.assertGreaterEqual(gap(lines[a], border), padding / 2 - 1e-4)
            for b in range(a):
                self.assertGreaterEqual(gap(lines[a], lines[b]), padding - 1e-4)
                self.assertFalse(covers(rings[b], item[0][0]) or covers(item, rings[b][0][0]))

    def test_random_layouts_never_overlap_or_leave_the_area(self):
        fitted = boxed = 0
        for seed in range(40):
            rng = random.Random(seed)
            shapes = tuple(random_shape(rng) for _ in range(rng.randint(2, 12)))
            padding, turns = rng.choice((0.3, 1, 4)), rng.choice((1, 2, 4, 8))
            w, h = rng.uniform(70, 160), rng.uniform(70, 160)
            border = em.Shape("Path", 5, 5, w, h, points=rng.choice((((0, 0), (1, 0), (1, 1), (0, 1)), U_SHAPE)))
            for interlock in (True, False):
                with self.subTest(seed=seed, interlock=interlock):
                    out, placed, left = transforms.nest_selection(
                        (*shapes, border), range(len(shapes) + 1), "selected", None, padding=padding,
                        rotations=turns, interlock=interlock)
                    self.check(out, placed, border.paths()[0].points, padding)
                    self.assertEqual(sorted((*placed, *left)), list(range(len(shapes))))
                    self.check_aside(out, placed, left, (5 + w, 5 + h))
                    fitted, boxed = fitted + interlock * len(placed), boxed + (not interlock) * len(placed)
        self.assertGreater(fitted, boxed)

    def check_aside(self, shapes, placed, left, page):
        """What did not fit is clear of the page and of everything on it."""
        boxes = [em.bounds((shape,)) for shape in shapes]
        for i in left if placed else ():
            a = boxes[i]
            self.assertTrue(a.x >= page[0] or a.y >= page[1] or a.x + a.w <= 0 or a.y + a.h <= 0)
            for j, b in enumerate(boxes):
                self.assertTrue(i == j or a.x >= b.x + b.w or b.x >= a.x + a.w or a.y >= b.y + b.h
                                or b.y >= a.y + a.h)

    def test_nothing_is_nested_over_unselected_shapes_that_are_cut(self):
        blocked = 0
        for seed in range(40):
            rng = random.Random(1000 + seed)
            still = [dataclasses.replace(random_shape(rng), x=rng.uniform(-30, 130), y=rng.uniform(-30, 130))
                     for _ in range(rng.randint(1, 4))]
            shapes = (*still, *(random_shape(rng) for _ in range(rng.randint(3, 14))))
            chosen, padding = range(len(still), len(shapes)), rng.choice((0.3, 1, 4))
            for interlock in (True, False):
                with self.subTest(seed=seed, interlock=interlock):
                    out, placed, left = transforms.nest_selection(
                        shapes, chosen, "cut", (0, 0, 140, 140), padding=padding, rotations=4, interlock=interlock,
                        page=(150, 150))
                    self.assertEqual(out[:len(still)], shapes[:len(still)])
                    self.assertEqual(sorted((*placed, *left)), list(chosen))
                    self.check(out, placed, ((0, 0), (140, 0), (140, 140), (0, 140)), padding)
                    self.check_aside(out, placed, left, (150, 150))
                    for i in placed:
                        rings = [path.points for path in out[i].paths()]
                        lines = [edge for ring in rings for edge in edges(ring)]
                        for other in still:
                            fixed = [path.points for path in other.paths()]
                            self.assertGreaterEqual(gap(lines, [e for ring in fixed for e in edges(ring)]),
                                                    padding - 1e-4)
                            self.assertFalse(covers(fixed, rings[0][0]) or covers(rings, fixed[0][0]))
                    blocked += len(left)
        self.assertGreater(blocked, 0)

    def test_the_strokes_and_dots_of_an_edge_stay_clear_too(self):
        def marks(shape):
            return [e for path in em.sketch_lines(shape) for e in edges(path.points, path.closed)]

        for edge in (("sketch", 2, 4), ("dots", 5.0, 4.0), ("stipple", 8.0, 3.0)):
            still = em.Shape("Rectangle", 40, 40, 30, 30, edge=edge)
            boxes = tuple(em.Shape("Rectangle", 200, 0, 14 + i, 18, rotation=20 * i, edge=edge) for i in range(3))
            for interlock in (True, False):
                with self.subTest(edge=edge, interlock=interlock):
                    out, placed, left = transforms.nest_selection(
                        (still, *boxes), range(1, 4), "cut", (0, 0, 120, 120), padding=0.5, interlock=interlock,
                        page=(120, 120))
                    self.assertEqual(left, ())
                    drawn = [marks(shape) for shape in out]
                    for i, first in enumerate(drawn):
                        inside = all(0 <= value <= 120 for line in first for point in line for value in point)
                        self.assertTrue(i == 0 or inside)
                        for second in drawn[:i]:
                            self.assertGreaterEqual(gap(first, second), 0.5 - 1e-4)

    def test_only_shapes_that_will_be_cut_are_kept_clear_of(self):
        piece, page = em.Shape("Rectangle", 200, 0, 40, 40), dict(page=(50, 50))
        cover = em.Shape("Rectangle", 5, 5, 40, 40)

        def left(other, **options):
            return transforms.nest_selection((other, piece), (1,), "cut", (0, 0, 50, 50), **page, **options)[2]

        self.assertEqual(left(cover), (1,))
        self.assertEqual(left(dataclasses.replace(cover, action="Score")), (1,))
        self.assertEqual(left(dataclasses.replace(cover, action="None")), ())
        self.assertEqual(left(dataclasses.replace(cover, visible=False)), ())
        self.assertEqual(left(dataclasses.replace(cover, layer="Off"), layers=(em.Layer("Off", cut=False),)), ())
        # A page-sized outline runs round everything that is nested.
        self.assertEqual(left(em.Shape("Rectangle", 0, 0, 50, 50, radius=0)), ())

    def test_shapes_that_do_not_fit_stay_when_nothing_fits_or_has_room(self):
        big = tuple(em.Shape("Rectangle", 30 * i, 0, 90, 90) for i in range(3))
        out, placed, left = transforms.nest_selection(big, range(3), "cut", (0, 0, 50, 50), page=(50, 50))
        self.assertEqual((out, placed, left), (big, (), (0, 1, 2)))
        many = (em.Shape("Rectangle", 0, 0, 40, 40), *(em.Shape("Rectangle", 0, 0, 900, 900) for _ in range(9)))
        with self.assertRaisesRegex(ValueError, "no room beside the page"):
            transforms.nest_selection(many, range(10), "cut", (0, 0, 50, 50), page=(50, 50))

    def nest(self, *shapes, **options):
        return transforms.nest(shapes, range(len(shapes)), (0, 0, 82, 82), interlock=True, **options)

    def test_a_small_shape_goes_into_a_hole_only_where_the_hole_is_cut_out(self):
        small = em.Shape("Rectangle", 200, 0, 40, 40)
        out, placed, _left = self.nest(FRAME, small)
        self.assertEqual(placed, (0, 1))
        box = em.bounds((out[1],))
        self.assertTrue(8 < box.x and box.x + box.w < 74 and 8 < box.y and box.y + box.h < 74)
        for solid in (dataclasses.replace(FRAME, action="Score"), dataclasses.replace(FRAME, line_style="dashed")):
            self.assertEqual(self.nest(solid, small)[2], (1,))
        # A group is not hollow because one of its objects is drawn inside another.
        card = (em.Shape("Rectangle", 0, 0, 80, 80, group=1), em.Shape("Rectangle", 8, 8, 64, 64, group=1))
        self.assertEqual(self.nest(*card, small)[2], (2,))

    def test_interlock_never_fits_fewer_than_boxes(self):
        tiles = tuple(em.Shape("Rectangle", 30 * i, 0, 10, 10, radius=0) for i in range(64))
        for interlock in (False, True):
            self.assertEqual(transforms.nest(tiles, range(64), (0, 0, 80, 80), padding=0, rotations=1,
                                             interlock=interlock)[2], ())

    def test_a_shape_that_is_too_large_and_an_area_that_is_too_small_leave_shapes_alone(self):
        self.assertEqual(self.nest(em.Shape("Ellipse", 0, 0, 90, 90))[2], (0,))
        self.assertEqual(transforms.nest((FRAME,), (0,), (0, 0, 1, 1), padding=5, interlock=True)[2], (0,))


def path(x, y, w, h, **fields):
    return template.CutPath(((x, y), (x + w, y), (x + w, y + h), (x, y + h)), True, **fields)


def drawing(*paths):
    return importer.Imported(paths, 1000, 1000, "part.svg", "mm")


class NestJobTests(unittest.TestCase):
    def build(self, artwork, nest=nest_job.Options(), **options):
        return job.build(**{"imported": artwork, "nest": nest, "registration": False, "portrait": True,
                            "sheet": "Letter", **options})

    def corners(self, paths):
        return [(round(min(x for x, _ in p.points), 3), round(min(y for _, y in p.points), 3)) for p in paths]

    def test_a_scattered_design_is_packed_and_stays_as_drawn(self):
        project = em.Project(1000, 1000, (FRAME, em.Shape("Rectangle", 700, 800, 40, 40)))
        artwork = project.artwork(em.ALL_ACTIONS)
        before = artwork.paths
        built = self.build(artwork, nest_job.Options(margin=65, padding=1), portrait=True)
        self.assertEqual(built.blocked, [])
        self.assertTrue(built.ok)
        self.assertEqual(built.nest.left_out, 0)
        self.assertIs(artwork.paths, before)
        (left, top), hole, small = self.corners(built.paths)
        self.assertEqual((left, top), (65, 65), "the margin is the whole space at the edge")
        self.assertTrue(hole[0] < small[0] < left + 72 and hole[1] < small[1] < top + 72)

    def test_what_was_drawn_together_moves_together(self):
        card, score = path(100, 100, 60, 90, shape=0), path(110, 110, 40, 5, shape=1, kerf=False)
        grouped = [path(500, 500, 10, 10, shape=2, group=7), path(530, 500, 10, 10, shape=3, group=7)]
        built = self.build(drawing(card, score, *grouped))
        at = self.corners(built.paths)
        self.assertEqual(len(built.nest.units), 2)
        spread = [round(math.dist(built.paths[a].points[0], built.paths[b].points[0]), 3) for a, b in ((0, 1), (2, 3))]
        self.assertEqual(spread, [round(math.dist((0, 0), (10, 10)), 3), 30])
        self.assertTrue(all(x >= 5 and y >= 5 for x, y in at))
        # So are the dots of a fill or an edge that has no outline cut round it.
        for look in (dict(edge=("dots", 12.0, 2.0)), dict(sketch=("stipple", 5, 1.0, False))):
            big = em.Shape("Rectangle", 0, 0, 80, 80, **look)
            dotted = em.Project(1000, 1000, (big, em.Shape("Rectangle", 700, 800, 12, 12))).artwork(em.ALL_ACTIONS)
            layout = nest_job.arrange(dotted, nest_job.Options(margin=0, padding=0), (83, 83))
            self.assertEqual((len(layout.units), layout.left_out), (2, 1), look)
        # The dashes of an outline are one object, and nothing goes between them.
        dashed = dataclasses.replace(FRAME, line_style="dashed")
        artwork = em.Project(1000, 1000, (dashed, em.Shape("Rectangle", 700, 800, 40, 40))).artwork(em.ALL_ACTIONS)
        layout = nest_job.arrange(artwork, nest_job.Options(margin=0, padding=0), (81, 81))
        self.assertEqual((len(layout.units), layout.left_out), (2, 1))

    def test_a_job_that_does_not_fit_is_refused(self):
        many = drawing(*(path(200 * i, 0, 100, 100) for i in range(9)))
        with self.assertRaisesRegex(ValueError, "of 9 objects do not fit"):
            self.build(many)
        shown, text, usable = nest_job.preview(many, nest_job.Options(), (215.9, 279.4))
        self.assertFalse(usable)
        self.assertEqual(len(shown.paths), 4)
        for artwork, options in ((None, nest_job.Options()), (drawing(), nest_job.Options()),
                                 (many, nest_job.Options(margin=200)), (many, nest_job.Options(margin=100)),
                                 (many, nest_job.Options(padding=float("nan"))), (many, nest_job.Options(rotations=3))):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.build(artwork, options, portrait=False)

    def test_copies_repeat_the_nested_layout(self):
        from cutline import matrix_copy
        parts = drawing(path(300, 300, 20, 20, shape=0), path(600, 10, 20, 20, shape=1))
        built = self.build(parts, copies=matrix_copy.Options(1, 2))
        self.assertEqual(built.blocked, [])
        self.assertEqual(len(built.paths), 4)
        self.assertEqual(self.corners(built.paths)[0], (5, 5))


if __name__ == "__main__":
    unittest.main()
