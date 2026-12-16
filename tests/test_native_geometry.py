"""Parity and fallback tests for native Rust geometry kernels."""

from __future__ import annotations

import ctypes
import math
import os
import random
import unittest
from unittest import mock

from cutline import _native, editor_model, geometry


def _circle_points(cx: float, cy: float, r: float, n: int, *, cw: bool = True):
    step = (2.0 * math.pi) / n
    indices = range(n) if cw else range(n - 1, -1, -1)
    return tuple(
        (cx + r * math.cos(i * step), cy + r * math.sin(i * step))
        for i in indices
    )


def _star_points(cx: float, cy: float, r_outer: float, r_inner: float, spikes: int):
    pts = []
    total = spikes * 2
    for i in range(total):
        r = r_outer if i % 2 == 0 else r_inner
        angle = 2.0 * math.pi * i / total
        pts.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return tuple(pts)


def _zigzag_points(n: int, seed: int = 42):
    rng = random.Random(seed)
    pts = []
    for i in range(n):
        x = i * 1.35 + rng.uniform(-0.2, 0.2)
        y = math.sin(i * 0.25) * 18.0 + rng.uniform(-0.5, 0.5)
        pts.append((x, y))
    return tuple(pts)


class TestNativeGeometryParity(unittest.TestCase):
    """Verify native Rust and pure-Python geometry match within 1e-9."""

    @classmethod
    def setUpClass(cls):
        if _native.load() is None:
            raise unittest.SkipTest("native cutline_core library is not built")

    def test_polyline_length_parity_open_and_closed(self):
        cases = (
            (_circle_points(50.0, 60.0, 25.0, 64), False),
            (_circle_points(50.0, 60.0, 25.0, 64), True),
            (_zigzag_points(200, seed=7), False),
            (_zigzag_points(200, seed=7), True),
        )
        for pts, closed in cases:
            native_val = geometry.polyline_length(pts, closed=closed)
            with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
                py_val = geometry.polyline_length(pts, closed=closed)
            self.assertAlmostEqual(native_val, py_val, delta=1e-9)
            self.assertGreater(native_val, 0.0)

    def test_signed_and_unsigned_polygon_area_parity(self):
        cw = _circle_points(100.0, 120.0, 30.0, 128, cw=True)
        ccw = _circle_points(100.0, 120.0, 30.0, 128, cw=False)
        star = _star_points(40.0, 50.0, 35.0, 12.0, 24)

        for pts in (cw, ccw, star):
            native_signed = geometry.signed_polygon_area(pts)
            native_abs = geometry.polygon_area(pts)
            with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
                py_signed = geometry.signed_polygon_area(pts)
                py_abs = geometry.polygon_area(pts)
            self.assertAlmostEqual(native_signed, py_signed, delta=1e-9)
            self.assertAlmostEqual(native_abs, py_abs, delta=1e-9)
            self.assertAlmostEqual(native_abs, abs(native_signed), delta=1e-12)

        self.assertGreater(geometry.signed_polygon_area(cw), 0.0)
        self.assertLess(geometry.signed_polygon_area(ccw), 0.0)

    def test_point_in_polygon_and_batch_parity(self):
        star = _star_points(50.0, 50.0, 40.0, 14.0, 20)
        rng = random.Random(99)
        queries = [(50.0, 50.0), (50.0, 95.0), (50.0, 5.0)]
        queries.extend(
            (rng.uniform(0.0, 100.0), rng.uniform(0.0, 100.0))
            for _ in range(80)
        )

        native_single = tuple(geometry.point_in_polygon(q, star) for q in queries)
        native_batch = geometry.points_in_polygon(queries, star)
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            py_single = tuple(geometry.point_in_polygon(q, star) for q in queries)
            py_batch = geometry.points_in_polygon(queries, star)

        self.assertEqual(native_single, py_single)
        self.assertEqual(native_batch, py_batch)
        self.assertEqual(native_single, native_batch)
        self.assertTrue(native_single[0])
        self.assertFalse(native_single[1])

    def test_point_to_segment_and_polyline_distance_parity(self):
        lib = geometry._native_geometry()
        self.assertIsNotNone(lib)
        seg_cases = (
            ((5.0, 3.0), (0.0, 0.0), (10.0, 0.0)),
            ((-3.0, 4.0), (0.0, 0.0), (10.0, 0.0)),
            ((13.0, -4.0), (0.0, 0.0), (10.0, 0.0)),
            ((3.0, 4.0), (0.0, 0.0), (0.0, 0.0)),
        )
        for p, a, b in seg_cases:
            c_dist = float(lib.cutline_geom_point_to_segment_distance(
                p[0], p[1], a[0], a[1], b[0], b[1]))
            py_dist = geometry.point_to_segment_distance(p, a, b)
            self.assertAlmostEqual(c_dist, py_dist, delta=1e-9)

        poly = _zigzag_points(96, seed=11)
        probes = ((0.0, 0.0), (45.0, 25.0), (120.0, -30.0), poly[30])
        for pt in probes:
            for closed in (False, True):
                native_d = geometry.point_to_polyline_distance(pt, poly, closed=closed)
                with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
                    py_d = geometry.point_to_polyline_distance(pt, poly, closed=closed)
                self.assertAlmostEqual(native_d, py_d, delta=1e-9)
        self.assertAlmostEqual(geometry.point_to_polyline_distance(poly[30], poly), 0.0, delta=1e-12)

    def test_simplify_polyline_parity_and_matches_editor_model(self):
        zigzag = _zigzag_points(180, seed=17)
        circle = _circle_points(80.0, 80.0, 35.0, 128)
        for pts, closed, tol in (
            (zigzag, False, 0.0),
            (zigzag, False, 0.25),
            (zigzag, False, 2.5),
            (zigzag, True, 0.5),
            (circle, True, 0.1),
            (circle, False, 0.1),
        ):
            native_out = geometry.simplify_polyline(pts, tol, closed=closed)
            with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
                py_out = geometry.simplify_polyline(pts, tol, closed=closed)
            model_out = editor_model.simplified_points(pts, tol, closed=closed)

            self.assertEqual(len(native_out), len(py_out))
            self.assertEqual(len(native_out), len(model_out))
            for a, b in zip(native_out, py_out):
                self.assertAlmostEqual(a[0], b[0], delta=1e-9)
                self.assertAlmostEqual(a[1], b[1], delta=1e-9)
            for a, b in zip(native_out, model_out):
                self.assertAlmostEqual(a[0], b[0], delta=1e-9)
                self.assertAlmostEqual(a[1], b[1], delta=1e-9)

    def test_bounds_and_batch_bounds_parity(self):
        pts = _zigzag_points(120, seed=5)
        native_bounds = geometry.points_bounds(pts)
        native_rect = geometry.Rect.around(pts)
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            py_bounds = geometry.points_bounds(pts)
            py_rect = geometry.Rect.around(pts)

        for a, b in zip(native_bounds, py_bounds):
            self.assertAlmostEqual(a, b, delta=1e-9)
        self.assertAlmostEqual(native_rect.x, py_rect.x, delta=1e-9)
        self.assertAlmostEqual(native_rect.y, py_rect.y, delta=1e-9)
        self.assertAlmostEqual(native_rect.w, py_rect.w, delta=1e-9)
        self.assertAlmostEqual(native_rect.h, py_rect.h, delta=1e-9)

        polys = [
            _circle_points(10.0 * i, -5.0 * i, 12.0 + i, 16)
            for i in range(1, 9)
        ]
        native_batch = geometry.batch_bounds(polys)
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            py_batch = geometry.batch_bounds(polys)

        self.assertEqual(len(native_batch), len(py_batch))
        for nr, pr in zip(native_batch, py_batch):
            self.assertAlmostEqual(nr.x, pr.x, delta=1e-9)
            self.assertAlmostEqual(nr.y, pr.y, delta=1e-9)
            self.assertAlmostEqual(nr.w, pr.w, delta=1e-9)
            self.assertAlmostEqual(nr.h, pr.h, delta=1e-9)

    def test_small_c_abi_direct_parity(self):
        lib = geometry._native_geometry()
        self.assertIsNotNone(lib)
        pts = ((0.0, 0.0), (5.0, 0.0), (10.0, 0.0), (10.0, 4.0), (0.0, 4.0))
        flat = geometry._pack_points(pts, len(pts))
        ptr = geometry._double_ptr(flat)

        c_len = float(lib.cutline_geom_polyline_length(ptr, len(pts), 1))
        self.assertAlmostEqual(c_len, geometry._py_polyline_length(pts, closed=True), delta=1e-9)

        c_area = float(lib.cutline_geom_signed_area(ptr, len(pts)))
        self.assertAlmostEqual(c_area, geometry._py_signed_polygon_area(pts), delta=1e-9)

        c_in = int(lib.cutline_geom_point_in_polygon(3.0, 2.0, ptr, len(pts)))
        self.assertEqual(bool(c_in), geometry._py_point_in_polygon((3.0, 2.0), pts))

        out_idx = (ctypes.c_uint32 * len(pts))()
        kept = int(lib.cutline_geom_simplify_polyline(ptr, len(pts), 0.0, 0, out_idx, len(pts)))
        self.assertEqual(tuple(pts[i] for i in out_idx[:kept]),
                         geometry._py_simplify_polyline(pts, 0.0, closed=False))


class TestGeometryFallbackAndEdgeCases(unittest.TestCase):
    """Verify pure-Python fallback and degenerate-input handling."""

    def test_disable_native_env_uses_pure_python_fallback(self):
        pts = _circle_points(20.0, 30.0, 15.0, 64)
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            self.assertIsNone(_native.load())
            self.assertIsNone(geometry._native_geometry())
            self.assertGreater(geometry.polyline_length(pts, closed=True), 0.0)
            self.assertTrue(geometry.point_in_polygon((20.0, 30.0), pts))
            self.assertLess(len(geometry.simplify_polyline(pts, 0.5, closed=True)), len(pts))
            self.assertEqual(len(geometry.batch_bounds([pts, pts])), 2)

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


if __name__ == "__main__":
    unittest.main()
