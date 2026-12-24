"""Stipple fills: where the dots go, what a design sends for them, and how they are saved."""

from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cutline import editor_model as em, job, stipple, verify

CIRCLE = em.Shape("Ellipse", 20, 20, 60, 60, sketch=("stipple", 20, 0.8, True))


def box(x, y, size):
    return (x, y), (x + size, y), (x + size, y + size), (x, y + size)


def centers(paths):
    return [(sum(x for x, _ in path.points) / len(path.points), sum(y for _, y in path.points) / len(path.points))
            for path in paths]


class TestStippleDots(unittest.TestCase):
    def test_the_density_sets_how_many_dots_fill_a_shape(self):
        for density in (5, 20, 80):
            with self.subTest(density=density):
                dots = em.sketch_lines(replace(CIRCLE, sketch=("stipple", density, 0.4, True)))
                self.assertAlmostEqual(len(dots) / (density * math.pi * 9), 1, delta=0.08)

    def test_the_dots_are_the_size_asked_for_and_never_touch(self):
        gap = stipple.spacing_mm(20)
        for size in (0.2, 0.8, gap - 0.01):
            with self.subTest(size=size):
                dots = em.sketch_lines(replace(CIRCLE, sketch=("stipple", 20, size, True)))
                self.assertTrue(all(path.closed for path in dots))
                xs = [x for x, _ in dots[0].points]
                self.assertAlmostEqual(max(xs) - min(xs), size, delta=0.05)
                middles = centers(dots)
                nearest = min(math.dist(a, b) for i, a in enumerate(middles) for b in middles[:i])
                self.assertGreaterEqual(nearest, size)

    def test_no_dot_crosses_the_outline_or_a_hole(self):
        shape = replace(em.compound_shape((box(10, 10, 50), box(25, 25, 20))), sketch=("stipple", 40, 1, False))
        dots = em.sketch_lines(shape)
        self.assertGreater(len(dots), 500)
        for path in dots:
            for x, y in path.points:
                self.assertTrue(10 <= x <= 60 and 10 <= y <= 60 and not (25 < x < 45 and 25 < y < 45), (x, y))

    def test_the_same_shape_gets_the_same_dots_wherever_it_is(self):
        moved, = em.move((CIRCLE,), (0,), 12, 5)
        for (x, y), (moved_x, moved_y) in zip(centers(em.sketch_lines(CIRCLE)), centers(em.sketch_lines(moved)),
                                              strict=True):
            self.assertAlmostEqual(moved_x - x, 12)
            self.assertAlmostEqual(moved_y - y, 5)

    def test_a_shape_with_room_for_one_dot_gets_it_and_a_smaller_one_none(self):
        self.assertEqual(len(em.sketch_lines(replace(CIRCLE, width=1.5, height=1.5))), 1)
        self.assertEqual(em.sketch_lines(replace(CIRCLE, width=0.5, height=0.5)), ())

    def test_only_places_near_the_shape_are_looked_at(self):
        sliver = ((0, 0), (1.5, 0), (1000, 998.5), (1000, 1000), (998.5, 1000), (0, 1.5))
        with patch.object(stipple, "_inside", wraps=stipple._inside) as inside:
            found = stipple.dots((sliver,), 100, 0.4)
        looked_at = inside.call_args.args[1]
        self.assertGreater(len(found), 1000)
        self.assertLess(len(looked_at), 5 * len(found))

    def test_no_place_inside_the_shape_is_skipped(self):
        ring = tuple((50 + r * math.cos(math.tau * i / 40), 50 + r * math.sin(math.tau * i / 40))
                     for i in range(40) for r in ((45, 12)[i % 2],))
        near = stipple.dots((ring, box(45, 45, 10)), 60, 0.6)
        with patch.object(stipple, "_reached", lambda _contours, levels, _scatter: [((0, 100),)] * len(levels)):
            self.assertEqual(stipple.dots((ring, box(45, 45, 10)), 60, 0.6), near)


class TestStippleJob(unittest.TestCase):
    def test_a_stippled_design_builds_a_job_that_passes_its_checks(self):
        drawing = em.Project(215.9, 279.4, (CIRCLE,)).artwork()
        built = job.build(imported=drawing, use_document_page=True, registration=False, preset_name="Plain paper test")
        self.assertEqual(built.blocked, [])
        self.assertEqual(len(verify.decode(built.stream).path_bboxes()), len(drawing.paths))
        self.assertGreater(len(drawing.paths), 500)
        self.assertEqual([path.kerf for path in drawing.paths].count(True), 1, "a kerf moves only the outline")


class TestStippleFiles(unittest.TestCase):
    def test_a_stipple_fill_is_saved_and_opened(self):
        project = em.Project(216, 279, (CIRCLE,))
        self.assertEqual(em.project_document(project)["version"], 16)
        with TemporaryDirectory() as folder:
            path = Path(folder, "stipple.scc-template")
            em.save_project(path, project)
            self.assertEqual(em.load_project(path), project)

    def test_a_bad_stipple_fill_is_refused_on_open(self):
        document = json.loads(json.dumps(em.project_document(em.Project(216, 279, (CIRCLE,)))))
        em.project_from_document(document)
        with self.assertRaises(ValueError):
            em.project_from_document(dict(document, version=15))
        for bad in (["stipple", 0, 0.8, True], ["stipple", 20, 50, True], ["stipple", 400, 5, True],
                    ["stipple", 20, 0.8, 1], {"bad": 1}, ["dots", 20, 0.8, True], ["stipple", "20", 0.8, True]):
            document["objects"][0]["sketch"] = bad
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                em.project_from_document(document)


if __name__ == "__main__":
    unittest.main()
