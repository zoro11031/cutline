"""Parity tests between the Rust native toolpath kernel and pure-Python fallback."""

import math
import os
import random
import unittest
from unittest import mock

from cutline import _native, graphtec, template, toolpath


def _clear_caches():
    with toolpath._SCHEDULES_LOCK:
        toolpath._SCHEDULES.clear()
    toolpath._last_depths = (None, None)


def _run_native_and_python(fn):
    _clear_caches()
    with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "0"}):
        native_result = fn()
    _clear_caches()
    with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
        python_result = fn()
    return native_result, python_result


def _rect(x, y, w, h, closed=True):
    return template.CutPath(
        ((x, y), (x + w, y), (x + w, y + h), (x, y + h)),
        closed=closed,
    )


def _polygon(rng, cx, cy, radius, count, jitter=0.0):
    turn = rng.uniform(0.0, 2.0 * math.pi)
    return tuple(
        (
            cx + radius * (1.0 + rng.uniform(-jitter, jitter)) * math.cos(turn + 2.0 * math.pi * k / count),
            cy + radius * (1.0 + rng.uniform(-jitter, jitter)) * math.sin(turn + 2.0 * math.pi * k / count),
        )
        for k in range(count)
    )


class TestNativeToolpathParity(unittest.TestCase):
    def setUp(self):
        if not _native.available():
            self.skipTest("native cutline_core library is not built")

    def assert_schedule_parity(self, paths, settings_list, starts=((0.0, 0.0),)):
        for settings in settings_list:
            for start in starts:
                with self.subTest(
                    order=settings.path_order,
                    interior=settings.interior_first,
                    delicate=settings.delicate_media,
                    start=start,
                ):
                    native_res, py_res = _run_native_and_python(
                        lambda s=settings, st=start: toolpath.schedule(paths, s, start=st)
                    )
                    self.assertEqual(native_res, py_res)

    def test_disable_native_env_switches_to_python_fallback(self):
        contours = [
            (0, _rect(0.0, 0.0, 40.0, 40.0).points, True),
            (1, _rect(10.0, 10.0, 20.0, 20.0).points, True),
        ]
        settings = graphtec.CutSettings(path_order="nearest", interior_first=True)
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "0"}):
            self.assertIsNotNone(toolpath._native_order_paths(contours, settings, (0.0, 0.0)))
            self.assertEqual(toolpath._native_interior_depths(contours), {0: 0, 1: 1})
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            self.assertIsNone(toolpath._native_order_paths(contours, settings, (0.0, 0.0)))
            self.assertIsNone(toolpath._native_interior_depths(contours))
            _clear_caches()
            self.assertEqual(toolpath._interior_depths(contours), {0: 0, 1: 1})

    def test_all_ordering_modes_and_tie_breakers_match(self):
        paths = [
            template.CutPath(((10.0, 0.0), (15.0, 0.0)), closed=False),
            template.CutPath(((0.0, 10.0), (0.0, 15.0)), closed=False),
            template.CutPath(((-10.0, 0.0), (-10.0, 5.0), (-5.0, 5.0)), closed=True),
            template.CutPath(((0.0, -10.0), (5.0, -10.0)), closed=False),
            template.CutPath(((10.0, 0.0), (12.0, 2.0)), closed=False),
            template.CutPath(((0.0, 10.0), (2.0, 12.0), (0.0, 14.0)), closed=True),
        ]
        settings_list = [
            graphtec.CutSettings(path_order=order, interior_first=interior, delicate_media=delicate)
            for order in ("design", "nearest", "rollers")
            for interior in (False, True)
            for delicate in (False, True)
        ]
        self.assert_schedule_parity(paths, settings_list, starts=((0.0, 0.0), (10.0, 0.0), (-5.0, 12.0)))

    def test_nested_holes_concave_and_touching_boundaries_match(self):
        outer = _rect(0.0, 0.0, 120.0, 120.0)
        mid_a = _rect(10.0, 10.0, 45.0, 45.0)
        hole_a1 = _rect(15.0, 15.0, 12.0, 12.0)
        hole_a2 = _rect(32.0, 15.0, 12.0, 12.0)
        deep_a1 = _rect(18.0, 18.0, 6.0, 6.0)
        mid_b = template.CutPath(
            ((65.0, 10.0), (110.0, 10.0), (110.0, 110.0), (95.0, 110.0),
             (95.0, 40.0), (80.0, 40.0), (80.0, 110.0), (65.0, 110.0)),
            closed=True,
        )
        inside_b = template.CutPath(((70.0, 20.0), (105.0, 20.0)), closed=False)
        crossing_b = template.CutPath(((72.0, 80.0), (103.0, 80.0)), closed=False)
        touching_outer = template.CutPath(((0.0, 60.0), (20.0, 60.0), (20.0, 80.0)), closed=True)
        single_open = template.CutPath(((21.0, 21.0),), closed=False)
        single_closed = template.CutPath(((38.0, 21.0),), closed=True)
        paths = [
            outer, mid_a, hole_a1, hole_a2, deep_a1,
            mid_b, inside_b, crossing_b, touching_outer, single_open, single_closed,
        ]
        contours = [(i, p.points, p.closed) for i, p in enumerate(paths)]
        native_depths, py_depths = _run_native_and_python(lambda: toolpath._interior_depths(contours))
        self.assertEqual(native_depths, py_depths)
        self.assertEqual(native_depths[4], 3)  # deep_a1 inside hole_a1 inside mid_a inside outer
        self.assertEqual(native_depths[6], 2)  # inside_b inside mid_b inside outer
        self.assertEqual(native_depths[7], 1)  # crossing_b crosses mid_b, inside outer
        self.assertEqual(native_depths[8], 0)  # touching_outer shares edge with outer

        settings_list = [
            graphtec.CutSettings(path_order=order, interior_first=True, delicate_media=delicate)
            for order in ("design", "nearest", "rollers")
            for delicate in (False, True)
        ]
        self.assert_schedule_parity(paths, settings_list, starts=((0.0, 0.0), (60.0, 60.0)))

    def test_extreme_scale_non_plain_contours_match(self):
        for scale in (1e-120, 1e120):
            with self.subTest(scale=scale):
                outer = _rect(0.0, 0.0, 40.0 * scale, 40.0 * scale)
                inner = _rect(10.0 * scale, 10.0 * scale, 20.0 * scale, 20.0 * scale)
                contours = [(0, outer.points, True), (1, inner.points, True)]
                native_depths, py_depths = _run_native_and_python(
                    lambda c=contours: toolpath._interior_depths(c)
                )
                self.assertEqual(native_depths, py_depths)

    def test_large_integer_coordinates_fall_back_cleanly(self):
        big = 1 << 40
        outer = template.CutPath(((0, 0), (big, 0), (big, big), (0, big)), closed=True)
        inner = template.CutPath(((10, 10), (20, 10), (20, 20), (10, 20)), closed=True)
        contours = [(0, outer.points, True), (1, inner.points, True)]
        self.assertIsNone(toolpath._native_interior_depths(contours))
        native_res, py_res = _run_native_and_python(
            lambda: toolpath.schedule([outer, inner], graphtec.CutSettings(interior_first=True))
        )
        self.assertEqual(native_res, py_res)
        self.assertEqual([i for i, _ in native_res], [1, 0])

    def test_large_200_path_sheet_parity(self):
        rng = random.Random(20261215)
        paths = []
        # 50 outer cards, each with 2 nested cutouts and 1 open score line -> 200 paths.
        for row in range(5):
            for col in range(10):
                ox = 10.0 + col * 26.0
                oy = 10.0 + row * 38.0
                paths.append(_rect(ox, oy, 24.0, 34.0, closed=True))
                paths.append(template.CutPath(_polygon(rng, ox + 12.0, oy + 12.0, 6.5, 12, 0.1), closed=True))
                paths.append(template.CutPath(_polygon(rng, ox + 12.0, oy + 12.0, 2.5, 8, 0.05), closed=True))
                paths.append(template.CutPath(((ox + 4.0, oy + 26.0), (ox + 20.0, oy + 26.0)), closed=False))
        rng.shuffle(paths)
        self.assertEqual(len(paths), 200)

        contours = [(i, p.points, p.closed) for i, p in enumerate(paths)]
        native_depths, py_depths = _run_native_and_python(lambda: toolpath._interior_depths(contours))
        self.assertEqual(native_depths, py_depths)
        self.assertEqual(max(native_depths.values()), 2)

        settings_list = [
            graphtec.CutSettings(path_order="design", interior_first=True),
            graphtec.CutSettings(path_order="nearest", interior_first=False),
            graphtec.CutSettings(path_order="nearest", interior_first=True),
            graphtec.CutSettings(path_order="rollers", interior_first=True),
            graphtec.CutSettings(path_order="nearest", delicate_media=True),
        ]
        self.assert_schedule_parity(paths, settings_list, starts=((0.0, 0.0), (140.0, 95.0)))


if __name__ == "__main__":
    unittest.main()
