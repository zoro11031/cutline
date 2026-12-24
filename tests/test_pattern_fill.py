"""Tests for cutline.pattern_fill."""

from __future__ import annotations

import json
import math
import pathlib
import unittest

from cutline.pattern_fill import FillSettings, hatch_contours, wavy_edge


def _square(x0: float, y0: float, size: float) -> list[tuple[float, float]]:
    return [
        (x0, y0),
        (x0 + size, y0),
        (x0 + size, y0 + size),
        (x0, y0 + size),
    ]


class TestPatternFill(unittest.TestCase):
    def test_matches_golden_output(self) -> None:
        cases = pathlib.Path(__file__).parent / "fixtures" / "golden" / "hatch" / "cases.json"
        for case in json.loads(cases.read_text()):
            with self.subTest(case["name"]):
                settings = FillSettings(*case["settings"])
                if "error" in case:
                    with self.assertRaises((ValueError, OverflowError)) as caught:
                        hatch_contours(case["contours"], settings)
                    self.assertEqual([type(caught.exception).__name__, str(caught.exception)],
                                     case["error"])
                    continue
                got = hatch_contours(case["contours"], settings)
                # repr also tells -0.0 from 0.0.
                self.assertEqual(repr([[list(p) for p in s] for s in got]), repr(case["segments"]))

    def test_horizontal_hatch_on_square(self) -> None:
        sq = _square(0.0, 0.0, 10.0)
        segs = hatch_contours([sq], FillSettings(line_interval_mm=1.0))
        self.assertEqual(len(segs), 10)
        for p0, p1 in segs:
            self.assertAlmostEqual(p0[0], 0.0, places=6)
            self.assertAlmostEqual(p1[0], 10.0, places=6)
            self.assertAlmostEqual(p0[1], p1[1], places=6)
            self.assertGreater(p0[1], 0.0)
            self.assertLess(p0[1], 10.0)

    def test_hole_exclusion_splits_segments(self) -> None:
        outer = _square(0.0, 0.0, 10.0)
        hole = _square(3.0, 3.0, 4.0)
        segs = hatch_contours([outer, hole], FillSettings(line_interval_mm=1.0))
        # Rows at y=3.5, 4.5, 5.5, 6.5 (4 rows) each split into 2 segments:
        # 6 unsplit rows + 4 * 2 split rows = 14 segments.
        self.assertEqual(len(segs), 14)
        for p0, p1 in segs:
            mid_x = 0.5 * (p0[0] + p1[0])
            mid_y = 0.5 * (p0[1] + p1[1])
            in_hole = (3.0 < mid_x < 7.0) and (3.0 < mid_y < 7.0)
            self.assertFalse(in_hole)

    def test_angled_45_deg_hatch(self) -> None:
        sq = _square(0.0, 0.0, 10.0)
        segs = hatch_contours([sq], FillSettings(line_interval_mm=2.0, angle_deg=45.0))
        self.assertGreater(len(segs), 0)
        for p0, p1 in segs:
            dx = p1[0] - p0[0]
            dy = p1[1] - p0[1]
            self.assertAlmostEqual(dx, dy, places=6)
            mid_x = 0.5 * (p0[0] + p1[0])
            mid_y = 0.5 * (p0[1] + p1[1])
            self.assertTrue(0.0 <= mid_x <= 10.0 and 0.0 <= mid_y <= 10.0)

    def test_cross_hatch_produces_two_perpendicular_sets(self) -> None:
        sq = _square(0.0, 0.0, 10.0)
        segs = hatch_contours(
            [sq],
            FillSettings(line_interval_mm=1.0, angle_deg=0.0, cross_hatch=True),
        )
        self.assertEqual(len(segs), 20)
        horizontal = [s for s in segs if abs(s[0][1] - s[1][1]) < 1e-6]
        vertical = [s for s in segs if abs(s[0][0] - s[1][0]) < 1e-6]
        self.assertEqual(len(horizontal), 10)
        self.assertEqual(len(vertical), 10)

    def test_bidirectional_alternates_segment_direction(self) -> None:
        sq = _square(0.0, 0.0, 10.0)
        segs = hatch_contours(
            [sq],
            FillSettings(line_interval_mm=1.0, bidirectional=True),
        )
        self.assertEqual(len(segs), 10)
        for idx, (p0, p1) in enumerate(segs):
            if idx % 2 == 0:
                self.assertLess(p0[0], p1[0])
            else:
                self.assertGreater(p0[0], p1[0])

    def test_overscan_extends_endpoints(self) -> None:
        sq = _square(0.0, 0.0, 10.0)
        segs = hatch_contours(
            [sq],
            FillSettings(line_interval_mm=2.0, overscan_mm=1.5),
        )
        self.assertEqual(len(segs), 5)
        for p0, p1 in segs:
            self.assertAlmostEqual(p0[0], -1.5, places=6)
            self.assertAlmostEqual(p1[0], 11.5, places=6)

    def test_wavy_edge_amplitude_and_closure(self) -> None:
        # Open horizontal line: y stays within [-amplitude, +amplitude]
        line = [(0.0, 0.0), (20.0, 0.0)]
        wavy_open = wavy_edge(line, amplitude_mm=1.2, wavelength_mm=4.0, closed=False)
        self.assertGreater(len(wavy_open), 10)
        ys = [p[1] for p in wavy_open]
        self.assertGreater(max(ys), 1.1)
        self.assertLess(min(ys), -1.1)
        self.assertLessEqual(max(abs(y) for y in ys), 1.2 + 1e-9)

        # Closed circle: radius stays within [R - amp, R + amp] and ends meet cleanly
        r = 10.0
        n = 128
        circle = [
            (r * math.cos(math.tau * i / n), r * math.sin(math.tau * i / n))
            for i in range(n)
        ]
        wavy_closed = wavy_edge(circle, amplitude_mm=0.5, wavelength_mm=3.0, closed=True)
        radii = [math.hypot(x, y) for x, y in wavy_closed]
        self.assertGreater(min(radii), 9.45)
        self.assertLess(max(radii), 10.55)
        # First point is at s=0 (zero displacement), closing segment step is small
        gap = math.hypot(
            wavy_closed[0][0] - wavy_closed[-1][0],
            wavy_closed[0][1] - wavy_closed[-1][1],
        )
        self.assertLess(gap, 0.5)

    def test_value_error_guards(self) -> None:
        sq = _square(0.0, 0.0, 10.0)
        for bad_interval in (0.0, -1.0, math.nan, math.inf, -math.inf):
            with self.assertRaises(ValueError):
                hatch_contours([sq], FillSettings(line_interval_mm=bad_interval))

        for bad_overscan in (-0.1, math.nan, math.inf):
            with self.assertRaises(ValueError):
                hatch_contours([sq], FillSettings(line_interval_mm=1.0, overscan_mm=bad_overscan))

        for bad_angle in (math.nan, math.inf):
            with self.assertRaises(ValueError):
                hatch_contours([sq], FillSettings(line_interval_mm=1.0, angle_deg=bad_angle))

        line = [(0.0, 0.0), (10.0, 0.0)]
        for bad_wave in (0.0, -2.0, math.nan, math.inf):
            with self.assertRaises(ValueError):
                wavy_edge(line, amplitude_mm=1.0, wavelength_mm=bad_wave)

        for bad_amp in (-0.5, math.nan, math.inf):
            with self.assertRaises(ValueError):
                wavy_edge(line, amplitude_mm=bad_amp, wavelength_mm=2.0)


if __name__ == "__main__":
    unittest.main()
