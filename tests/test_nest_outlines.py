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
                    self.assertTrue(all(out[i] == shapes[i] for i in left))
                    fitted, boxed = fitted + interlock * len(placed), boxed + (not interlock) * len(placed)
        self.assertGreater(fitted, boxed)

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
