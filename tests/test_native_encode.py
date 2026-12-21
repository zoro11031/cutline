"""Golden tests for the native Rust GP-GL encoder and perforation splitter.

The expected values in tests/fixtures/golden/encode/ were generated with
`python3 -m tests.golden_encode_cases` while the Python encoder and splitter
still existed and agreed with the native code byte for byte. Streams are
compared exactly; large ones by SHA-256 and length. Dash points are compared
exactly (JSON round-trips doubles).
"""

from __future__ import annotations

import hashlib
import json
import math
import unittest

from cutline import graphtec, job, perforation, verify
from cutline.template import CutPath

from tests import golden_encode_cases as cases


def _load(name):
    return json.loads((cases.GOLDEN / name).read_text())


class NativeEncodeTests(unittest.TestCase):
    def test_streams_match_golden_bytes(self):
        golden = _load("streams.json")
        actual = cases.stream_cases()
        self.assertEqual(sorted(actual), sorted(golden))
        for name, data in actual.items():
            with self.subTest(case=name):
                want = golden[name]
                self.assertEqual(len(data), want["length"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), want["sha256"])
                if "hex" in want:
                    self.assertEqual(data, bytes.fromhex(want["hex"]))

    def test_perforation_matches_golden_dashes(self):
        golden = _load("perforation.json")
        actual = cases.perforation_cases()
        self.assertEqual(sorted(actual), sorted(golden))
        for name, dashes in actual.items():
            with self.subTest(case=name):
                self.assertEqual(dashes, golden[name])

    def test_perforation_keeps_path_attributes(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        path = CutPath(((0.0, 0.0), (30.0, 0.0)), False, label="line", layer=("L1",))
        dashes = perforation.perforate(path, (2.5, 2.5))
        self.assertEqual(len(dashes), 6)
        self.assertTrue(all(d.label == "line" and d.layer == ("L1",) and not d.closed for d in dashes))

    def test_perforation_invalid_patterns_raise(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        sq = CutPath(((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)), True)
        for bad in ((), (2.5,), (2.5, 0, 1), (0, 2.5), (-1, 1), (math.nan, 1)):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "pairs of positive cut and gap lengths"):
                    perforation.perforate(sq, bad)

    def test_perforation_refuses_non_finite_points_and_endless_paths(self):
        for bad in (math.nan, math.inf):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "Perforating a path failed: a point is not finite"):
                    perforation.perforate(CutPath(((0.0, 0.0), (bad, 0.0)), False), (1.0, 1.0))
        with self.assertRaisesRegex(ValueError, "too many dashes"):
            perforation.perforate(CutPath(((0.0, 0.0), (1e17, 0.0)), False), (1.0, 1.0))

    def test_encoder_raises_for_non_finite_coordinates(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        dev = graphtec.device_by_name("Silhouette Cameo 4")
        settings = graphtec.CutSettings(software_overcut=False)
        # Path ordering refuses a non-finite coordinate before the encoder runs;
        # either refusal keeps it out of the stream.
        refused = "a coordinate is not finite|cannot convert float (NaN|infinity) to integer"
        for bad, exc, message in (
            (math.nan, (ValueError, OverflowError), refused),
            (math.inf, (ValueError, OverflowError), refused),
            (-math.inf, (ValueError, OverflowError), refused),
        ):
            for where in ("point", "origin"):
                with self.subTest(bad=bad, where=where):
                    cut_job = graphtec.CutJob(dev, settings, origin_mm=(10.0, 10.0),
                                              reg_width_mm=259.4, reg_length_mm=195.9)
                    point = (bad, 12.0) if where == "point" else (12.0, 12.0)
                    if where == "origin":
                        cut_job.origin_mm = (bad, 10.0)
                    with self.assertRaisesRegex(exc, message):
                        cut_job._path_stream([CutPath(((10.0, 10.0), point), closed=False)])

    def test_shifted_staged_passes_reach_minimum_height(self):
        """PASSES ON BASE: the fork's own check, rewritten for a single encoder; the merge must keep what the base did."""
        built = job.build(
            registration=False, start_offset_mm=(3, 5), min_start_y_mm=30, offset_mm=(1, 2),
            passes=2, depth=6, blade_options={"light_passes": 1, "light_depth": 2},
        )
        self.assertFalse(built.blocked)
        decoded = verify.decode(built.stream)
        states = verify._observed_motion_settings(decoded.commands)
        count = built.grid.count
        self.assertEqual([state[3] for state in states], [2] * count + [6] * count)
        for stage in (decoded.paths[:count], decoded.paths[count:]):
            self.assertEqual(min(y for path in stage for _, y in path), 30.0)

    def test_all_26_liveness_probes_pass(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        built = job.build()
        self.assertFalse(built.blocked)
        self.assertEqual(built.liveness_failures, [])
        self.assertEqual(len(verify.applicable_probes(built.rows)), 26)


if __name__ == "__main__":
    unittest.main()
