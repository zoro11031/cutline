"""Warp presets: what the canvas previews is what gets cut."""

import math
import unittest

from cutline import editor_model as model
from cutline import geometry, warp

AMOUNTS = (-100, -40, 40, 100)


def warped(shapes, style, amount, selection=None):
    shapes = tuple(shapes)
    selection = range(len(shapes)) if selection is None else selection
    out, _made = warp.warp_selection(shapes, selection, style, amount)
    return out


def top_at(shape, x):
    """The highest point of the outline within 0.5 mm of x."""
    return min(y for path in shape.paths() for px, y in path.points if abs(px - x) < 0.5)


class TestWarp(unittest.TestCase):
    def test_no_style_folds_the_box_over_itself(self):
        # A small square anywhere in the box must keep its winding, or a
        # letter there would come out with crossed cut lines.
        for w, h in ((100, 10), (30, 30), (10, 100)):
            for style, (_label, function) in warp._PRESETS.items():
                for amount in AMOUNTS:
                    a = amount / 100
                    areas = []
                    for i in range(20):
                        for j in range(20):
                            u, v, d = -1 + i / 10, -1 + j / 10, 0.1
                            corners = ((u, v), (u + d, v), (u + d, v + d), (u, v + d))
                            areas.append(geometry.signed_polygon_area(
                                [function(p, q, w, h, a) for p, q in corners]))
                    with self.subTest(style=style, amount=amount, box=(w, h)):
                        self.assertGreater(min(areas) * math.copysign(1, areas[0]), 0)
                        self.assertGreater(areas[0] * geometry.signed_polygon_area(
                            ((0, 0), (1, 0), (1, 1), (0, 1))), 0, "mirrored")

    def test_long_edges_follow_the_curve_within_tolerance(self):
        box = model.Shape("Rectangle", 20, 50, 160, 20)
        for style, (_label, function) in warp._PRESETS.items():
            for amount in AMOUNTS:
                (result,) = warped((box,), style, amount)
                outline = result.paths()[0].points
                exact = [function(-1 + 2 * i / 500, -1, 160, 20, amount / 100) for i in range(501)]
                bottom = [function(1 - 2 * i / 500, 1, 160, 20, amount / 100) for i in range(501)]
                sides = [function(s, -1 + 2 * i / 500, 160, 20, amount / 100) for s in (-1, 1) for i in range(501)]
                x0, y0, x1, y1 = geometry.points_bounds(exact + bottom + sides)
                dx, dy = 100 - (x0 + x1) / 2, 60 - (y0 + y1) / 2
                worst = max(geometry.point_to_polyline_distance((x + dx, y + dy), outline, closed=True)
                            for x, y in exact + bottom)
                with self.subTest(style=style, amount=amount):
                    self.assertLess(worst, 2 * warp.TOLERANCE_MM)

    def test_a_positive_amount_lifts_the_middle_and_a_negative_one_drops_it(self):
        box = model.Shape("Rectangle", 20, 50, 100, 20)
        for style in ("arc", "arch", "dome", "bulge"):
            for amount, lifted in ((60, True), (-60, False)):
                (result,) = warped((box,), style, amount)
                bounds = model.bounds((result,))
                middle, corner = top_at(result, 70), result.paths()[0].points[0][1]
                with self.subTest(style=style, amount=amount):
                    self.assertEqual(middle < corner, lifted)
                    self.assertAlmostEqual(bounds.x + bounds.w / 2, 70, places=6)
                    self.assertAlmostEqual(bounds.y + bounds.h / 2, 60, places=6)

    def test_a_selection_warps_as_one_piece(self):
        left = model.Shape("Rectangle", 0, 0, 20, 10, group=1, action="Score", stroke="#112233")
        right = model.Shape("Rectangle", 80, 0, 20, 10, group=1, shadow=model.SHADOW_DEFAULT, fill="#445566")
        other = model.Shape("Ellipse", 0, 50, 10, 10)
        out, made = warp.warp_selection((left, other, right), (0, 2), "arch", 50)
        self.assertEqual(made, (0, 2))
        self.assertIs(out[1], other)
        a, b = model.bounds((out[0],)), model.bounds((out[2],))
        self.assertAlmostEqual(a.y, b.y, places=6)
        self.assertLess(out[0].paths()[0].points[1][1], out[0].paths()[0].points[0][1], "the left end climbs")
        self.assertEqual((out[0].action, out[0].stroke, out[0].group), ("Score", "#112233", 1))
        self.assertEqual((out[2].shadow, out[2].fill), (model.SHADOW_DEFAULT, "#445566"))

    def test_turned_objects_warp_along_their_own_baseline(self):
        level = model.Shape("Rectangle", 50, 50, 60, 10)
        turned = model.replace(level, rotation=90)
        (flat,), (upright,) = warped((level,), "arch", 50), warped((turned,), "arch", 50)
        a, b = model.bounds((flat,)), model.bounds((upright,))
        self.assertAlmostEqual(a.w, b.h, places=6)
        self.assertAlmostEqual(a.h, b.w, places=6)

    def test_holes_and_open_lines_survive_and_the_result_saves(self):
        ring = model.compound_shape((((0, 0), (40, 0), (40, 20), (0, 20)), ((10, 5), (30, 5), (30, 15), (10, 15))))
        line = model.Shape("Line", 0, 30, 40, 0)
        out = warped((ring, line), "wave", 80)
        self.assertEqual(len(out[0].paths()), 2)
        self.assertFalse(out[1].paths()[0].closed)
        project = model.Project(215.9, 279.4, out)
        again = model.project_from_document(model.project_document(project))
        self.assertEqual([len(s.paths()) for s in again.shapes], [2, 1])

    def test_what_cannot_be_warped_is_refused(self):
        box, line = model.Shape("Rectangle"), model.Shape("Line", 0, 0, 40, 0)
        for shapes, style, amount, words in (
                ((box,), "arch", 0, "other than 0"), ((box,), "arch", 101, "-100 to 100"),
                ((box,), "arch", math.nan, "-100 to 100"), ((box,), "twirl", 50, "warp style"),
                ((), "arch", 50, "Select"), ((line,), "bulge", 50, "straight line")):
            with self.subTest(style=style, amount=amount), self.assertRaisesRegex(ValueError, words):
                warped(shapes, style, amount)


if __name__ == "__main__":
    unittest.main()
