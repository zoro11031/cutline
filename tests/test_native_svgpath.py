"""Tests for native SVG path flattening and DXF bulge expansion."""

from __future__ import annotations

import ctypes
import json
import math
import unittest
from pathlib import Path

from cutline import importer

GOLDEN = Path(__file__).parent / "fixtures" / "golden" / "svgpath"


def _pts(rows):
    return [tuple(p) for p in rows]


def _expand_bulges(pts, bulges, closed, tolerance):
    """The points of a polyline with bulges, or None when they cannot be flattened."""
    lib = importer._native_svgpath()
    ptr, n = ctypes.POINTER(ctypes.c_double)(), ctypes.c_size_t()
    status = lib.cutline_svgpath_expand_bulges(
        (ctypes.c_double * (2 * len(pts)))(*(c for p in pts for c in p)), len(pts),
        (ctypes.c_double * len(bulges))(*bulges), len(bulges), closed, tolerance,
        ctypes.byref(ptr), ctypes.byref(n))
    if status != 1:
        return None
    vals = iter(importer._take_buffer(lib, ptr, n.value))
    return list(zip(vals, vals))


class TestParsePathD(unittest.TestCase):
    def test_golden_cases(self):
        # The golden file holds the output of the Python parser that the native
        # code replaced: corpus paths, fixture paths, a seeded random sample,
        # malformed input with the exact messages, and non-ASCII input. Floats
        # are compared exactly.
        cases = json.loads((GOLDEN / "parse.json").read_text())
        self.assertTrue(any("error" in c for c in cases))
        for case in cases:
            with self.subTest(d=case["d"][:60], tol=case["tol"]):
                if "error" in case:
                    with self.assertRaises(importer.ImportError_) as raised:
                        importer.parse_path_d(case["d"], case["tol"])
                    self.assertEqual(str(raised.exception), case["error"])
                    continue
                want = [(_pts(pts), closed) for pts, closed in case["subpaths"]]
                self.assertEqual(importer.parse_path_d(case["d"], case["tol"]), want)

    def test_unicode_whitespace_and_digits_read_as_ascii(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        self.assertEqual(importer.parse_path_d("M٠ ١ L 5 5", 0.1),
                         importer.parse_path_d("M0 1 L 5 5", 0.1))

    def test_non_finite_values_raise_import_error(self):
        for d in ("M0 0 C0 0 1e999 5 10 10", "M0 0 A1e308 1e308 0 1 1 1e308 0"):
            with self.subTest(d=d):
                with self.assertRaises(importer.ImportError_):
                    importer.parse_path_d(d, 0.1)
        with self.assertRaises(importer.ImportError_):
            importer.parse_path_d("M0 0 C1 1 2 2 3 3", float("nan"))

    def test_closed_path_is_one_closed_subpath(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        subs = importer.parse_path_d("M0 0 L10 0 L10 10 Z", 0.1)
        self.assertEqual(len(subs), 1)
        self.assertTrue(subs[0][1])
        self.assertTrue(all(math.isfinite(c) for p in subs[0][0] for c in p))


class TestBulgeExpansion(unittest.TestCase):
    def test_golden_cases(self):
        cases = json.loads((GOLDEN / "bulges.json").read_text())
        for i, case in enumerate(cases):
            with self.subTest(case=i):
                got = _expand_bulges(
                    _pts(case["pts"]), case["bulges"], case["closed"], case["tol"])
                self.assertEqual(got, _pts(case["out"]))

    def test_zero_tolerance_is_refused(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 4581401; the fork already behaved this way."""
        self.assertIsNone(_expand_bulges([(0.0, 0.0), (10.0, 0.0)], [1.0], False, 0.0))


if __name__ == "__main__":
    unittest.main()
