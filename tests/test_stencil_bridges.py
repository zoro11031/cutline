"""Tests for cutline.stencil_bridges."""

from __future__ import annotations

import math
import unittest

from cutline.stencil_bridges import PUNCH_SIZES_MM, bridge_contour, punch_points


def _polyline_length(pts: list[tuple[float, float]]) -> float:
    return sum(
        math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
        for i in range(len(pts) - 1)
    )


def _arc_distance(
    contour: list[tuple[float, float]],
    a: tuple[float, float],
    b: tuple[float, float],
    closed: bool,
) -> float:
    """Return shortest forward arc length from `a` to `b` along `contour`."""
    edges = []
    total = 0.0
    n = len(contour)
    for i in range(n if closed else n - 1):
        p0 = contour[i]
        p1 = contour[(i + 1) % n]
        seg_len = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        if seg_len > 0.0:
            edges.append((p0, p1, total, total + seg_len))
            total += seg_len

    def locate(pt: tuple[float, float]) -> float:
        for p0, p1, s0, s1 in edges:
            dx = p1[0] - p0[0]
            dy = p1[1] - p0[1]
            seg_len = s1 - s0
            t = ((pt[0] - p0[0]) * dx + (pt[1] - p0[1]) * dy) / (seg_len * seg_len)
            if -1e-9 <= t <= 1.0 + 1e-9:
                px = p0[0] + t * dx
                py = p0[1] + t * dy
                if math.hypot(pt[0] - px, pt[1] - py) < 1e-7:
                    return s0 + max(0.0, min(1.0, t)) * seg_len
        raise AssertionError(f"point {pt} does not lie on contour")

    sa = locate(a)
    sb = locate(b)
    if closed and sb < sa:
        return (total - sa) + sb
    return sb - sa


class StencilBridgesTest(unittest.TestCase):
    def test_punch_sizes_mm(self) -> None:
        self.assertEqual(PUNCH_SIZES_MM, (1.0, 3.0, 5.0))

    def test_punch_points_closed_square(self) -> None:
        square = [(0.0, 0.0), (35.0, 0.0), (35.0, 35.0), (0.0, 35.0)]
        pts = punch_points(square, spacing_mm=3.5, diameter_mm=1.0, closed=True)
        self.assertEqual(len(pts), 40)
        for i in range(len(pts)):
            a = pts[i]
            b = pts[(i + 1) % len(pts)]
            self.assertAlmostEqual(math.hypot(b[0] - a[0], b[1] - a[1]), 3.5, places=6)

    def test_punch_points_closed_stretches_evenly(self) -> None:
        square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
        # Perimeter = 40mm; 40 / 6.0 = 6.666... -> rounds to 7 points, step = 40/7
        pts = punch_points(square, spacing_mm=6.0, diameter_mm=3.0, closed=True)
        self.assertEqual(len(pts), 7)
        expected_step = 40.0 / 7.0
        for i in range(len(pts)):
            gap = _arc_distance(square, pts[i], pts[(i + 1) % len(pts)], closed=True)
            self.assertAlmostEqual(gap, expected_step, places=6)

    def test_punch_points_open_polyline(self) -> None:
        line = [(0.0, 0.0), (10.0, 0.0), (10.0, 5.0)]
        pts = punch_points(line, spacing_mm=5.0, diameter_mm=5.0, closed=False)
        self.assertEqual(len(pts), 4)
        self.assertAlmostEqual(pts[0][0], 0.0)
        self.assertAlmostEqual(pts[1][0], 5.0)
        self.assertAlmostEqual(pts[2][0], 10.0)
        self.assertAlmostEqual(pts[2][1], 0.0)
        self.assertAlmostEqual(pts[3][0], 10.0)
        self.assertAlmostEqual(pts[3][1], 5.0)

    def test_punch_points_validation(self) -> None:
        square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
        for bad_spacing in (0.0, -1.0, math.nan, math.inf, 1e-9):
            with self.assertRaises(ValueError):
                punch_points(square, spacing_mm=bad_spacing, diameter_mm=1.0, closed=True)
        for bad_diameter in (0.0, -2.0, math.nan, -math.inf):
            with self.assertRaises(ValueError):
                punch_points(square, spacing_mm=5.0, diameter_mm=bad_diameter, closed=True)
        with self.assertRaises(ValueError):
            punch_points([(0.0, 0.0), (math.nan, 0.0)], spacing_mm=1.0, diameter_mm=1.0)
        with self.assertRaises(ValueError):
            punch_points([(0.0, 0.0)], spacing_mm=1.0, diameter_mm=1.0)
        with self.assertRaises(ValueError):
            punch_points([(1.0, 1.0), (1.0, 1.0)], spacing_mm=1.0, diameter_mm=1.0)

    def test_bridge_contour_closed_rectangle(self) -> None:
        rect = [(0.0, 0.0), (40.0, 0.0), (40.0, 20.0), (0.0, 20.0)]
        perimeter = 120.0
        width = 2.0
        count = 2
        segs = bridge_contour(rect, bridge_width_mm=width, count=count, closed=True)
        self.assertEqual(len(segs), count)
        for seg in segs:
            self.assertGreaterEqual(len(seg), 2)
        total_cut = sum(_polyline_length(seg) for seg in segs)
        self.assertAlmostEqual(total_cut, perimeter - count * width, places=6)
        for i in range(count):
            gap = _arc_distance(rect, segs[i][-1], segs[(i + 1) % count][0], closed=True)
            self.assertAlmostEqual(gap, width, places=6)

    def test_bridge_contour_closed_four_bridges(self) -> None:
        square = [(0.0, 0.0), (25.0, 0.0), (25.0, 25.0), (0.0, 25.0)]
        perimeter = 100.0
        width = 1.5
        count = 4
        segs = bridge_contour(square, bridge_width_mm=width, count=count, closed=True)
        self.assertEqual(len(segs), count)
        total_cut = sum(_polyline_length(seg) for seg in segs)
        self.assertAlmostEqual(total_cut, perimeter - count * width, places=6)
        for i in range(count):
            gap = _arc_distance(square, segs[i][-1], segs[(i + 1) % count][0], closed=True)
            self.assertAlmostEqual(gap, width, places=6)

    def test_bridge_contour_open(self) -> None:
        line = [(0.0, 0.0), (30.0, 0.0), (30.0, 10.0)]
        length = 40.0
        width = 2.5
        count = 2
        segs = bridge_contour(line, bridge_width_mm=width, count=count, closed=False)
        self.assertEqual(len(segs), count + 1)
        total_cut = sum(_polyline_length(seg) for seg in segs)
        self.assertAlmostEqual(total_cut, length - count * width, places=6)
        for i in range(count):
            gap = _arc_distance(line, segs[i][-1], segs[i + 1][0], closed=False)
            self.assertAlmostEqual(gap, width, places=6)

    def test_bridge_contour_validation(self) -> None:
        square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
        for bad_width in (0.0, -1.0, math.nan, math.inf):
            with self.assertRaises(ValueError):
                bridge_contour(square, bridge_width_mm=bad_width, count=2)
        for bad_count in (0, -2, True):
            with self.assertRaises(ValueError):
                bridge_contour(square, bridge_width_mm=1.0, count=bad_count)  # type: ignore[arg-type]
        # Bridges cover entire perimeter (2 * 20.0 == 40.0, and 3 * 15.0 > 40.0)
        with self.assertRaises(ValueError):
            bridge_contour(square, bridge_width_mm=20.0, count=2)
        with self.assertRaises(ValueError):
            bridge_contour(square, bridge_width_mm=15.0, count=3)
        with self.assertRaises(ValueError):
            bridge_contour([(0.0, 0.0), (math.inf, 0.0)], bridge_width_mm=1.0, count=1)


if __name__ == "__main__":
    unittest.main()
