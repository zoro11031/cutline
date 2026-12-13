"""Cut Edge on a layer: its Cut objects send as the outline of their union, holes kept, as Studio does."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from cutline import editor_model as em


def square(x, y, size=30, **kw):
    return em.Shape("Rectangle", x, y, size, size, radius=0, layer="Layer 1", **kw)


def project(*shapes, **layer):
    return em.Project(216, 279, shapes, layers=(em.Layer("Layer 1", **layer),))


def closed(paths):
    return sorted((p for p in paths if p.closed), key=lambda p: min(p.points))


def area(points):
    return abs(sum(ax * by - bx * ay for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]))) / 2


class TestCutEdge(unittest.TestCase):
    def test_overlapping_squares_send_one_outline(self):
        p = project(square(60, 20), square(75, 35), cut_edge=True)
        paths = em.artwork(p.shapes, 216, 279, layers=p.layers).paths
        self.assertEqual(len(paths), 1)
        self.assertEqual(len(paths[0].points), 8)
        self.assertAlmostEqual(area(list(paths[0].points)), 2 * 900 - 225)

    def test_off_by_default_each_object_keeps_its_outline(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 1aa9c0c; the fork already behaved this way."""
        p = project(square(60, 20), square(75, 35))
        self.assertEqual(len(em.artwork(p.shapes, 216, 279, layers=p.layers).paths), 2)

    def test_a_hole_stays_a_cut(self):
        ring = replace(em.compound_shape((((20, 20), (50, 20), (50, 50), (20, 50)),
                                          ((30, 30), (30, 40), (40, 40), (40, 30)))), layer="Layer 1")
        p = project(ring, cut_edge=True)
        areas = sorted(area(list(path.points)) for path in em.artwork(p.shapes, 216, 279, layers=p.layers).paths)
        self.assertEqual([round(a) for a in areas], [100, 900])

    def test_score_dashed_and_open_lines_are_left_alone(self):
        line = em.Shape("Line", 0, 100, 50, 0, closed=False, layer="Layer 1")
        scored = square(60, 20, action="Score")
        dashed = square(75, 35, line_style="dashed")
        p = project(line, scored, dashed, square(100, 100), cut_edge=True)
        paths = em.artwork(p.shapes, 216, 279, layers=p.layers, action=em.ALL_ACTIONS).paths
        self.assertEqual(sum(not path.closed for path in paths), 1 + 24)
        self.assertEqual(len(closed(paths)), 2)

    def test_objects_of_different_colors_are_not_merged(self):
        p = project(square(60, 20, stroke="#ff0000"), square(75, 35, stroke="#0000ff"), cut_edge=True)
        self.assertEqual(len(em.artwork(p.shapes, 216, 279, layers=p.layers).paths), 2)

    def test_saved_only_when_on_and_read_back(self):
        for value in (False, True):
            with self.subTest(cut_edge=value), tempfile.TemporaryDirectory() as folder:
                path = Path(folder, "d.scc-template")
                em.save_project(path, project(square(10, 10), holder=2, cut_edge=value))
                saved = json.loads(path.read_text())["layers"][0]
                self.assertEqual("cut_edge" in saved, value)
                self.assertEqual(em.load_project(path).layers[0].cut_edge, value)

    def test_a_non_boolean_setting_is_refused(self):
        self.assertIsNotNone(em.layer_problem(em.Layer("A", cut_edge="yes")))
        self.assertIsNotNone(em.layer_problem(em.Layer("A", pause_after=1)))
        self.assertIsNone(em.layer_problem(em.Layer("A", cut_edge=True, pause_after=True)))


if __name__ == "__main__":
    unittest.main()
