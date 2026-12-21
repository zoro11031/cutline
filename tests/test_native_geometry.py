"""Golden tests for the native geometry kernels in cutline_core.

The expected values in tests/fixtures/golden/geometry/kernels.json were made by
the native core before the Python copies were removed. The Python path agreed
with them: exactly for the integer and boolean results and the bounds, and to
1e-9 for the polyline distances (checked with places=9 below).
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from cutline import editor_model, geometry

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "golden" / "geometry" / "kernels.json"

DATA = json.loads(GOLDEN.read_text())
INPUTS = {name: tuple(tuple(p) for p in pts) for name, pts in DATA["inputs"].items()
          if name != "queries"}
QUERIES = tuple(tuple(q) for q in DATA["inputs"]["queries"])
CASES = DATA["cases"]


class TestGeometryGolden(unittest.TestCase):
    def test_polyline_length(self):
        for case in CASES["polyline_length"]:
            with self.subTest(points=case["points"], closed=case["closed"]):
                self.assertEqual(
                    geometry.polyline_length(INPUTS[case["points"]], closed=case["closed"]),
                    case["expected"])

    def test_signed_and_unsigned_polygon_area(self):
        for case in CASES["signed_polygon_area"]:
            with self.subTest(points=case["points"]):
                self.assertEqual(geometry.signed_polygon_area(INPUTS[case["points"]]), case["expected"])
        for case in CASES["polygon_area"]:
            with self.subTest(points=case["points"]):
                self.assertEqual(geometry.polygon_area(INPUTS[case["points"]]), case["expected"])

    def test_point_in_polygon_single_and_batch(self):
        for case in CASES["point_in_polygon"]:
            with self.subTest(point=case["point"]):
                self.assertEqual(
                    geometry.point_in_polygon(tuple(case["point"]), INPUTS[case["polygon"]]),
                    case["expected"])
        batch = CASES["points_in_polygon"][0]
        self.assertEqual(geometry.points_in_polygon(QUERIES, INPUTS[batch["polygon"]]),
                         tuple(batch["expected"]))

    def test_point_to_segment_distance(self):
        for case in CASES["point_to_segment_distance"]:
            with self.subTest(point=case["point"]):
                self.assertEqual(
                    geometry.point_to_segment_distance(
                        tuple(case["point"]), tuple(case["a"]), tuple(case["b"])),
                    case["expected"])

    def test_point_to_polyline_distance(self):
        # The fixture holds the native values. The Python path differed from
        # them in the last bits for these 96-point polylines, so places=9.
        for case in CASES["point_to_polyline_distance"]:
            with self.subTest(point=case["point"], closed=case["closed"]):
                self.assertAlmostEqual(
                    geometry.point_to_polyline_distance(
                        tuple(case["point"]), INPUTS[case["points"]], closed=case["closed"]),
                    case["expected"], places=9)

    def test_simplify_polyline_matches_golden_and_editor_model(self):
        for case in CASES["simplify_polyline"]:
            pts = INPUTS[case["points"]]
            with self.subTest(points=case["points"], tolerance=case["tolerance"], closed=case["closed"]):
                out = geometry.simplify_polyline(pts, case["tolerance"], closed=case["closed"])
                self.assertEqual([list(p) for p in out], case["expected"])
                # editor_model has its own copy of the simplifier; the two must agree.
                model = editor_model.simplified_points(pts, case["tolerance"], closed=case["closed"])
                self.assertEqual(len(out), len(model))
                for a, b in zip(out, model):
                    self.assertAlmostEqual(a[0], b[0], delta=1e-9)
                    self.assertAlmostEqual(a[1], b[1], delta=1e-9)

    def test_bounds_and_batch_bounds(self):
        case = CASES["points_bounds"][0]
        self.assertEqual(geometry.points_bounds(INPUTS[case["points"]]), tuple(case["expected"]))
        rect = CASES["rect_around"][0]
        bounds = geometry.Rect.around(INPUTS[rect["points"]])
        self.assertEqual([bounds.x, bounds.y, bounds.w, bounds.h], rect["expected"])
        batch = CASES["batch_bounds"][0]
        got = geometry.batch_bounds(INPUTS[batch["polylines"]])
        self.assertEqual([[r.x, r.y, r.w, r.h] for r in got], batch["expected"])


class TestNativeDirectCalls(unittest.TestCase):
    """The C entry points, called without the Python wrappers."""

    def test_small_rectangle_through_the_c_abi(self):
        lib = geometry._native_geometry()
        pts = INPUTS["rect5"]
        flat = geometry._pack_points(pts, len(pts))
        ptr = geometry._double_ptr(flat)

        # Perimeter of the 10 x 4 rectangle is 28; its area is 40 (positive, counter-clockwise).
        self.assertEqual(float(lib.cutline_geom_polyline_length(ptr, len(pts), 1)), 28.0)
        self.assertEqual(float(lib.cutline_geom_signed_area(ptr, len(pts))), 40.0)
        self.assertTrue(lib.cutline_geom_point_in_polygon(3.0, 2.0, ptr, len(pts)))
        self.assertFalse(lib.cutline_geom_point_in_polygon(12.0, 2.0, ptr, len(pts)))


class TestGeometryEdgeCases(unittest.TestCase):
    def test_empty_and_degenerate_inputs(self):
        self.assertEqual(geometry.polyline_length([]), 0.0)
        self.assertEqual(geometry.polyline_length([(1.0, 2.0)], closed=True), 0.0)
        self.assertEqual(geometry.signed_polygon_area([(0.0, 0.0), (1.0, 1.0)]), 0.0)
        self.assertFalse(geometry.point_in_polygon((0.0, 0.0), [(0.0, 0.0), (1.0, 1.0)]))
        self.assertEqual(geometry.points_in_polygon([], [(0, 0), (1, 0), (0, 1)]), ())
        self.assertEqual(geometry.points_in_polygon([(0, 0)], [(0, 0)]), (False,))
        self.assertAlmostEqual(
            geometry.point_to_polyline_distance((0.0, 0.0), [(3.0, 4.0)]), 5.0, delta=1e-12)
        self.assertEqual(geometry.simplify_polyline([(1, 2), (3, 4)], 0.5), ((1.0, 2.0), (3.0, 4.0)))
        self.assertEqual(geometry.batch_bounds([]), ())

        with self.assertRaises(ValueError):
            geometry.point_to_polyline_distance((0.0, 0.0), [])
        with self.assertRaises(ValueError):
            geometry.points_bounds([])
        with self.assertRaises(ValueError):
            geometry.batch_bounds([[(0.0, 0.0)], []])

    def test_malformed_points_raise(self):
        with self.assertRaisesRegex(ValueError, "2D"):
            geometry.polyline_length([(0.0, 0.0, 1.0), (1.0, 1.0)])
        with self.assertRaisesRegex(ValueError, "2D"):
            geometry.points_bounds([(0.0, 0.0), (1.0,)])


if __name__ == "__main__":
    unittest.main()
