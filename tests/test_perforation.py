"""Dashed line styles cut as perforations, with Studio's dash lengths."""

import math
import unittest

from cutline import editor_model as em, perforation
from cutline.template import CutPath


def square(size=30.0, x=0.0, y=0.0):
    return CutPath(((x, y), (x + size, y), (x + size, y + size), (x, y + size)), True,
                   label="a|#00aa00", layer=("Layer 1",))


def lengths(paths):
    return [round(p.length_mm(), 6) for p in paths]


class TestPatterns(unittest.TestCase):
    def test_every_non_solid_style_has_a_pattern_and_solid_has_none(self):
        self.assertEqual(set(em.LINE_STYLES) - {"solid"}, set(perforation.PATTERNS))
        self.assertIsNone(perforation.pattern("solid"))

    def test_studio_lengths(self):
        # Studio 5.0.556.1 USB capture on a Cameo 4, 2026-12-10: 20 units per mm.
        self.assertEqual(perforation.PATTERNS["dotted"], (1.0, 1.0))
        self.assertEqual(perforation.PATTERNS["dashed"], (2.5, 2.5))
        self.assertEqual(perforation.PATTERNS["dashed-5"], (5.0, 5.0))
        self.assertEqual(perforation.PATTERNS["dashed-3-1"], (3.0, 1.0))
        self.assertEqual(perforation.PATTERNS["dash-dot"], (5.0, 1.5, 1.5, 1.5))


class TestCutting(unittest.TestCase):
    def test_a_square_becomes_open_dashes_starting_with_a_cut_at_its_start(self):
        dashes = perforation.perforate(square(), (2.5, 2.5))
        self.assertEqual(len(dashes), 24)
        self.assertTrue(all(not d.closed for d in dashes))
        self.assertEqual(set(lengths(dashes)), {2.5})
        self.assertEqual(dashes[0].points, ((0.0, 0.0), (2.5, 0.0)))
        self.assertEqual(dashes[1].points[0], (5.0, 0.0))

    def test_the_cut_length_and_gaps_add_up_to_the_outline(self):
        path = square(31.0)
        dashes = perforation.perforate(path, (2.5, 2.5))
        cut = sum(lengths(dashes))
        self.assertLess(cut, path.length_mm())
        self.assertGreater(cut, path.length_mm() / 2 - 2.5)

    def test_a_dash_turns_a_corner_with_its_vertex(self):
        dashes = perforation.perforate(square(31.0), (2.5, 2.5))
        turning = [d for d in dashes if (31.0, 0.0) in d.points]
        self.assertEqual(len(turning), 1)
        self.assertEqual(len(turning[0].points), 3)
        self.assertAlmostEqual(turning[0].length_mm(), 2.5)

    def test_dash_dot_repeats_its_four_lengths(self):
        line = CutPath(((0.0, 0.0), (19.0, 0.0)), False)
        dashes = perforation.perforate(line, (5.0, 1.5, 1.5, 1.5))
        self.assertEqual(lengths(dashes), [5.0, 1.5, 5.0, 1.5])
        self.assertEqual(dashes[1].points[0], (6.5, 0.0))
        self.assertEqual(dashes[2].points[0], (9.5, 0.0))

    def test_a_tail_shorter_than_the_minimum_is_dropped(self):
        line = CutPath(((0.0, 0.0), (5.0 + perforation.MIN_DASH_MM / 2, 0.0)), False)
        self.assertEqual(lengths(perforation.perforate(line, (2.5, 2.5))), [2.5])

    def test_label_fill_and_layer_carry_to_each_dash(self):
        for dash in perforation.perforate(square(), (1.0, 1.0)):
            self.assertEqual((dash.label, dash.layer), ("a|#00aa00", ("Layer 1",)))

    def test_bad_patterns_are_refused(self):
        for bad in ((), (2.5,), (2.5, 0, 1), (0, 2.5), (-1, 1), (math.nan, 1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                perforation.perforate(square(), bad)


class TestDesign(unittest.TestCase):
    def test_a_dashed_object_sends_dashes_and_a_solid_one_its_outline(self):
        solid = em.Shape("Rectangle", 10, 10, 30, 30, radius=0)
        dashed = em.Shape("Rectangle", 60, 10, 30, 30, radius=0, line_style="dashed")
        paths = em.artwork((solid, dashed), 216, 279).paths
        closed = [p for p in paths if p.closed]
        self.assertEqual(len(closed), 1)
        self.assertEqual(len(paths) - 1, 24)
        self.assertTrue(all(p.layer == closed[0].layer for p in paths))

    def test_canvas_pieces_match_the_cut(self):
        dashed = em.Shape("Ellipse", 60, 10, 30, 20, line_style="dash-dot")
        self.assertEqual(em.drawn_paths(dashed), tuple(perforation.perforate_all(dashed.paths(), "dash-dot")))
        solid = em.Shape("Ellipse", 60, 10, 30, 20)
        self.assertEqual(em.drawn_paths(solid), solid.paths())


if __name__ == "__main__":
    unittest.main()
