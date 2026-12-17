"""Parity tests comparing native Rust SVG path flattening with the Python parser."""

from __future__ import annotations

import math
import random
import re
import unittest
from pathlib import Path

from cutline import _native, importer

FIXTURES = Path(__file__).parent / "fixtures"

CORPUS = [
    "M0 0 L10 0 L10 10 L0 10 Z",
    "m1 1 l2 0 l0 2 l-2 0 z",
    "M0 0 H10 V10 h-10 v-10",
    "M0 0 10 0 10 10 0 10 z",
    "m0 0 10 0 0 10 -10 0 z",
    "M0 0 C0 10 10 10 10 0 S20 -10 20 0 c5 5 10 5 10 0 s5 -5 10 0",
    "M0 0 S10 10 20 0",
    "M0 0 Q5 10 10 0 T20 0 t10 0 q1 1 2 2 t3 3",
    "M0 0 T10 10",
    "M0 0 A10 10 0 0 1 20 0 a10 10 0 1 0 20 0",
    "M0 0 A10 10 0 1 1 20 0",
    "M0 0 A10 5 30 0 0 20 20 a5 10 -45 1 1 -10 10",
    "M0 0 A1 1 0 0 1 20 0",
    "M0 0 A0 5 0 0 1 20 0 A5 0 0 0 1 30 0",
    "M0 0 A5 5 0 0 1 0 0",
    "M0 0 a10 10 0 0120 0a10 10 0 1020 0",
    "M0 0 a10,10,0,0,1,20,0",
    "M0 0 A-10 -5 0 0 1 20 0",
    "M.5.5.5.5",
    "M-1-2-3-4",
    "M1e-3 2E+2 L3.e1 4.",
    "M+1 +2 l+.5 -.5",
    "M0 0L1 1L2 0",
    "M0,0,L1,1,,2,0",
    "  \n\tM 0 0 \r\n L 1 1  ",
    "M0 0 L0 0 L0 0",
    "M5 5 Z",
    "M0 0 L1 1 Z M5 5 L6 6 L7 5 z",
    "M0 0 L1 1 L0 0 Z",
    "M0 0 L1 1 M3 3 L4 4",
    "M0 0 L1 1 Z L5 5",
    "M0 0 Z Z L1 1",
    "L1 1 L2 2",
    "M0 0 C0 0 0 0 0 0",
    "M0 0 C1 1 1 1 1 1",
    "M0 0 Q0 0 0 0",
    "M0 0 C0 100000 100000 100000 100000 0",
    "M0 0 C0 0.001 0.001 0.001 0.001 0",
    "M10 10 c0 0 0 0 0 0 l5 5",
    "",
    "   ",
    "M0 0",
    "M0 0 L1e999 1",
]

MALFORMED = [
    "M 0 0 L 1",
    "1 2 3",
    "M0 0 L a b",
    "M0 0 A5 5 0 2 1 10 10",
    "M0 0 A5 5 0 0",
    "M0 0 Z 5 5",
    "M0 0 X 1 1",
    "M0 0 L1 1 L",
    "M0 0 C 1 1 2 2",
]


def _fixture_paths():
    out = []
    for path in sorted(FIXTURES.rglob("*.svg")):
        text = path.read_text(encoding="utf-8", errors="replace")
        out.extend(re.findall(r'\sd="([^"]*)"', text))
    return out


@unittest.skipUnless(_native.available(), "native cutline_core library not built")
class TestNativeSvgPathParity(unittest.TestCase):
    def assert_parity(self, d, tolerance):
        want = importer._py_parse_path_d(d, tolerance)
        got = importer._native_parse_path_d(d, tolerance)
        self.assertIsNotNone(got, d)
        self.assertEqual(got, want, d)

    def test_corpus(self):
        for d in CORPUS:
            for tolerance in (0.01, importer.CHORD_TOLERANCE_MM, 0.5):
                if "e999" in d:
                    continue
                with self.subTest(d=d, tolerance=tolerance):
                    self.assert_parity(d, tolerance)

    def test_fixture_paths(self):
        paths = _fixture_paths()
        self.assertTrue(paths)
        for d in paths:
            try:
                want = importer._py_parse_path_d(d, importer.CHORD_TOLERANCE_MM)
            except importer.ImportError_:
                continue
            got = importer._native_parse_path_d(d, importer.CHORD_TOLERANCE_MM)
            self.assertEqual(got, want, d[:80])

    def test_random_paths(self):
        rng = random.Random(20261217)

        def num():
            return "%.*f" % (rng.randint(0, 5), rng.uniform(-60, 60))

        arity = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}
        for _ in range(300):
            parts = []
            for _ in range(rng.randint(1, 10)):
                cmd = rng.choice("MmLlHhVvCcSsQqTtAaZz")
                parts.append(cmd)
                if cmd.upper() == "A":
                    parts.append(" ".join([num(), num(), num(), rng.choice("01") + rng.choice("01"),
                                           num(), num()]))
                else:
                    parts.append(" ".join(num() for _ in range(arity[cmd.upper()])))
            d = " ".join(parts)
            try:
                want = importer._py_parse_path_d(d, 0.05)
            except importer.ImportError_:
                self.assertIsNone(importer._native_parse_path_d(d, 0.05), d)
                continue
            self.assertEqual(importer._native_parse_path_d(d, 0.05), want, d)

    def test_malformed_input_raises_the_python_error(self):
        for d in MALFORMED:
            with self.subTest(d=d):
                self.assertIsNone(importer._native_parse_path_d(d, 0.1))
                with self.assertRaises(importer.ImportError_) as want:
                    importer._py_parse_path_d(d, 0.1)
                with self.assertRaises(importer.ImportError_) as got:
                    importer.parse_path_d(d, 0.1)
                self.assertEqual(str(got.exception), str(want.exception))

    def test_non_ascii_input_uses_python(self):
        d = "M0 0 L10 10"
        self.assertIsNone(importer._native_parse_path_d(d, 0.1))
        self.assertEqual(importer.parse_path_d(d, 0.1), importer._py_parse_path_d(d, 0.1))

    def test_infinite_values_match_python(self):
        for d in ("M0 0 L1e999 1", "M0 0 C0 0 1e999 5 10 10"):
            try:
                want = importer._py_parse_path_d(d, 0.1)
            except (importer.ImportError_, ValueError, OverflowError) as exc:
                with self.assertRaises(type(exc)):
                    importer.parse_path_d(d, 0.1)
                continue
            self.assertEqual(importer.parse_path_d(d, 0.1), want)


@unittest.skipUnless(_native.available(), "native cutline_core library not built")
class TestNativeBulgeParity(unittest.TestCase):
    def test_bulge_expansion(self):
        rng = random.Random(7)
        for _ in range(200):
            n = rng.randint(2, 8)
            pts = [(rng.uniform(-50, 50), rng.uniform(-50, 50)) for _ in range(n)]
            if rng.random() < 0.2:
                pts[-1] = pts[0]
            bulges = [rng.choice([0.0, 1.0, -1.0, 1e-6, 1000.0, rng.uniform(-3, 3)])
                      for _ in range(rng.randint(0, n + 1))]
            closed = rng.random() < 0.5
            for tolerance in (0.01, 0.1):
                want = importer._py_expand_bulges(pts, bulges, closed, tolerance)
                got = importer._native_expand_bulges(pts, bulges, closed, tolerance)
                self.assertEqual(got, want)

    def test_zero_tolerance_raises_like_python(self):
        pts = [(0.0, 0.0), (10.0, 0.0)]
        self.assertIsNone(importer._native_expand_bulges(pts, [1.0], False, 0.0))
        with self.assertRaises(ZeroDivisionError):
            importer._expand_bulges(pts, [1.0], False, 0.0)


class TestFallbackWithoutNative(unittest.TestCase):
    def test_entry_points_work_when_native_is_unavailable(self):
        from unittest import mock

        with mock.patch.object(importer, "_native_svgpath", return_value=None):
            subs = importer.parse_path_d("M0 0 L10 0 L10 10 Z", 0.1)
        self.assertEqual(len(subs), 1)
        self.assertTrue(subs[0][1])
        self.assertTrue(all(math.isfinite(c) for p in subs[0][0] for c in p))


if __name__ == "__main__":
    unittest.main()
