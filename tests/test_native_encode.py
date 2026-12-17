"""Parity and liveness tests for the native Rust GP-GL encoder and perforation splitter."""

from __future__ import annotations

import math
import os
import unittest
from unittest import mock

from cutline import _native, editor_model as em, graphtec, job, perforation, verify
from cutline.template import CutPath


def _build_both(**kwargs):
    with mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("CUTLINE_DISABLE_NATIVE", None)
        native_job = job.build(**kwargs)
    with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
        python_job = job.build(**kwargs)
    return native_job, python_job


def _perforate_both(path: CutPath, lengths):
    with mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("CUTLINE_DISABLE_NATIVE", None)
        native_out = perforation.perforate(path, lengths)
    with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
        python_out = perforation.perforate(path, lengths)
    return native_out, python_out


class NativeEncodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CUTLINE_DISABLE_NATIVE", None)
            if not _native.available():
                raise unittest.SkipTest("native cutline_core library is not built")

    def test_gpgl_stream_parity_across_job_variants(self):
        variants = [
            {},
            {"registration": False},
            {"registration": False, "start_offset_mm": (3, 5), "offset_mm": (0.35, -0.45)},
            {"scan_offset_mm": (3, -2)},
            {"auto_search": False},
            {"cutter": "Silhouette Cameo 5 Alpha", "pattern": "four"},
            {"cutter": "Silhouette Cameo 2"},
            {"cutter": "Silhouette Cameo 4", "end_position": "start", "passes": 2},
            {"offset_mm": (0.35, -0.45)},
        ]
        for kwargs in variants:
            with self.subTest(kwargs=kwargs):
                native_job, python_job = _build_both(**kwargs)
                self.assertEqual(native_job.stream, python_job.stream)
                self.assertEqual(native_job.rows, python_job.rows)

    def test_shifted_staged_passes_reach_minimum_height_in_both_modes(self):
        native_job, python_job = _build_both(
            registration=False, start_offset_mm=(3, 5), min_start_y_mm=30, offset_mm=(1, 2),
            passes=2, depth=6, blade_options={"light_passes": 1, "light_depth": 2},
        )
        self.assertFalse(native_job.blocked)
        self.assertEqual(native_job.stream, python_job.stream)
        self.assertEqual(native_job.rows, python_job.rows)
        decoded = verify.decode(native_job.stream)
        states = verify._observed_motion_settings(decoded.commands)
        count = native_job.grid.count
        self.assertEqual([state[3] for state in states], [2] * count + [6] * count)
        for stage in (decoded.paths[:count], decoded.paths[count:]):
            self.assertEqual(min(y for path in stage for _, y in path), 30.0)

    def test_gpgl_rounding_ties_origin_and_calibration_parity(self):
        dev = graphtec.device_by_name("Silhouette Cameo 4")
        settings = graphtec.CutSettings(force=20, speed=5, passes=1, software_overcut=False)
        cut_job = graphtec.CutJob(
            dev,
            settings,
            origin_mm=(10.0, 10.0),
            offset_mm=(0.125, -0.075),
            reg_width_mm=259.4,
            reg_length_mm=195.9,
            registration=True,
        )
        # Include exact half-unit ties (0.025, 0.075, 0.125, -0.025, -0.075 mm) and negative coords.
        paths = [
            CutPath(
                (
                    (10.0, 10.0),
                    (10.025, 10.075),
                    (10.125, 10.175),
                    (9.975, 9.925),
                    (5.0, -2.375),
                ),
                closed=False,
            ),
            CutPath(
                (
                    (20.0, 20.0),
                    (50.333, 20.0),
                    (50.333, 45.667),
                    (20.0, 45.667),
                ),
                closed=True,
            ),
        ]
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CUTLINE_DISABLE_NATIVE", None)
            native_bytes = cut_job._path_stream(paths)
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            python_bytes = cut_job._path_stream(paths)
        expected_bytes = graphtec.frame(cut_job._path_commands(paths))
        self.assertEqual(native_bytes, python_bytes)
        self.assertEqual(native_bytes, expected_bytes)

    def test_plan_matrix_stream_parity(self):
        dev = graphtec.device_by_name("Silhouette Cameo 4")
        s1 = graphtec.CutSettings(force=15, speed=5, passes=1)
        s2 = graphtec.CutSettings(force=25, speed=4, passes=2)
        p1 = [CutPath(((15.0, 15.0), (45.0, 15.0), (45.0, 45.0), (15.0, 45.0)), closed=True)]
        p2 = [CutPath(((55.0, 15.0), (85.0, 15.0), (85.0, 45.0), (55.0, 45.0)), closed=True)]
        cut_job = graphtec.CutJob(
            dev,
            s1,
            origin_mm=(10.0, 10.0),
            offset_mm=(0.2, -0.1),
            reg_width_mm=259.4,
            reg_length_mm=195.9,
            registration=True,
        )
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CUTLINE_DISABLE_NATIVE", None)
            native_steps = cut_job.plan_matrix([(s1, p1), (s2, p2)], pause_after=(0,))
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            python_steps = cut_job.plan_matrix([(s1, p1), (s2, p2)], pause_after=(0,))
        self.assertEqual(native_steps, python_steps)

    def test_perforation_parity_across_patterns_and_shapes(self):
        shapes = [
            CutPath(((0.0, 0.0), (30.0, 0.0), (30.0, 30.0), (0.0, 30.0)), True,
                    label="sq30", layer=("L1",)),
            CutPath(((0.0, 0.0), (31.0, 0.0), (31.0, 31.0), (0.0, 31.0)), True,
                    label="sq31", layer=("L1",)),
            CutPath(((0.0, 0.0), (19.0, 0.0)), False, label="line"),
            CutPath(((1.25, 2.5), (17.8, 11.4), (29.3, 4.1), (42.7, 19.9)), False,
                    label="diag"),
            CutPath(((0.0, 0.0), (5.0 + perforation.MIN_DASH_MM / 2, 0.0)), False),
            CutPath((), False),
            CutPath(((3.0, 4.0),), False),
            CutPath(((3.0, 4.0),), True),
            *em.Shape("Ellipse", 60, 10, 30, 20, line_style="dash-dot").paths(),
        ]
        for style, pat in perforation.PATTERNS.items():
            for idx, path in enumerate(shapes):
                with self.subTest(style=style, shape=idx):
                    native_out, python_out = _perforate_both(path, pat)
                    self.assertEqual(native_out, python_out)

    def test_perforation_invalid_patterns_raise_in_both_modes(self):
        sq = CutPath(((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)), True)
        for bad in ((), (2.5,), (2.5, 0, 1), (0, 2.5), (-1, 1), (math.nan, 1)):
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CUTLINE_DISABLE_NATIVE", None)
                with self.assertRaises(ValueError):
                    perforation.perforate(sq, bad)
            with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
                with self.assertRaises(ValueError):
                    perforation.perforate(sq, bad)

    def test_all_26_liveness_probes_pass_in_native_and_python_modes(self):
        native_job, python_job = _build_both()
        self.assertFalse(native_job.blocked)
        self.assertFalse(python_job.blocked)
        self.assertEqual(native_job.liveness_failures, [])
        self.assertEqual(python_job.liveness_failures, [])
        self.assertEqual(len(verify.applicable_probes(native_job.rows)), 26)
        self.assertEqual(len(verify.applicable_probes(python_job.rows)), 26)
        self.assertEqual(native_job.rows, python_job.rows)
        self.assertEqual(native_job.stream, python_job.stream)


class FallbackEncodeTests(unittest.TestCase):
    def test_python_fallback_works_when_native_disabled(self):
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            self.assertFalse(_native.available())
            built = job.build()
            self.assertFalse(built.blocked)
            self.assertEqual(built.liveness_failures, [])
            sq = CutPath(((0.0, 0.0), (30.0, 0.0), (30.0, 30.0), (0.0, 30.0)), True)
            dashes = perforation.perforate(sq, (2.5, 2.5))
            self.assertEqual(len(dashes), 24)


if __name__ == "__main__":
    unittest.main()
