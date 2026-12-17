"""Parity tests: native line coverage against the pure-Python `_py_coverage`.

The native path must return the same floats, bit for bit, as the reference loop."""

import math
import os
import unittest
from unittest import mock

from cutline import _native, studio3_derived as D
from tests.test_studio3_derived import FIXTURES, geometry

SAMPLES = ("02-square", "05-two")


def _with_native_disabled(fn, *args, **kwargs):
    with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
        return fn(*args, **kwargs)


def _many_curves_shape():
    """A 24-point wavy closed outline with curve handles, plus an open subpath with a straight run."""
    closed = []
    n = 24
    for i in range(n):
        t = 2 * math.pi * i / n
        r = 40.0 if i % 2 == 0 else 24.0
        x, y = 50 + r * math.cos(t), 50 + r * math.sin(t)
        tx, ty = -math.sin(t), math.cos(t)
        k = 0.4 * r / n * 4
        if i % 5 == 4:
            closed.append((x, y, None, None))      # a corner
        else:
            closed.append((x, y, (-k * tx, -k * ty), (k * tx, k * ty)))
    open_run = [(10.0, 90.0, None, (6.0, -2.0)), (30.0, 85.0, (-2.0, 1.0), (4.0, 3.0)),
                (55.0, 96.0, (-3.0, -2.0), None)]
    return [[(True, closed), (False, open_run)]]


def _document_shapes():
    out = []
    for name in SAMPLES:
        d = (FIXTURES / (name + ".studio3")).read_bytes()
        page, shapes = geometry(d)
        out.append((name, shapes, page))
    out.append(("many-curves", _many_curves_shape(), (100.0, 100.0)))
    return out


@unittest.skipUnless(_native.available(), "native cutline_core library not built")
class TestNativeCoverageParity(unittest.TestCase):
    def assertParity(self, W, H, lines, width):
        native = D._native_coverage(W, H, lines, width)
        self.assertIsNotNone(native, "native coverage unavailable")
        self.assertEqual(native, D._py_coverage(W, H, lines, width))

    def test_disable_env_falls_back_to_python(self):
        self.assertIsNotNone(D._native_raster_lib())
        lines = [[(1.0, 1.0), (5.0, 3.0)]]
        self.assertEqual(_with_native_disabled(D._native_coverage, 8, 8, lines, 1.5), None)
        self.assertEqual(_with_native_disabled(D._coverage, 8, 8, lines, 1.5),
                         D._py_coverage(8, 8, lines, 1.5))

    def test_horizontal_line(self):
        for width in (0.75, 1.5):
            self.assertParity(20, 12, [[(2.3, 5.7), (17.9, 5.7)]], width)

    def test_vertical_line(self):
        for width in (0.75, 1.5):
            self.assertParity(12, 20, [[(4.25, 1.0), (4.25, 18.5)]], width)

    def test_diagonals(self):
        for width in (0.75, 1.5):
            self.assertParity(24, 24, [[(0.5, 0.5), (22.5, 19.25)]], width)
            self.assertParity(24, 24, [[(1.0, 23.0), (20.5, 2.5)]], width)

    def test_zero_length_segment(self):
        for width in (0.75, 1.5):
            self.assertParity(16, 16, [[(7.5, 7.5), (7.5, 7.5)]], width)

    def test_lines_partly_outside_canvas(self):
        for width in (0.75, 1.5):
            self.assertParity(10, 10, [[(-6.0, 4.0), (14.0, 5.5)],
                                       [(-3.0, -3.0), (4.0, 13.0)],
                                       [(9.5, -4.0), (30.0, 40.0)]], width)

    def test_multiple_polylines_with_shared_pixels(self):
        lines = [[(1.0, 1.0), (6.0, 1.0), (6.0, 6.0)], [(1.5, 1.0), (1.5, 6.0)], [(3.0, 3.0)]]
        for width in (0.75, 1.5):
            self.assertParity(8, 8, lines, width)

    def test_nonfinite_input_falls_back_and_raises_like_python(self):
        lines = [[(float("nan"), 1.0), (3.0, 3.0)]]
        self.assertIsNone(D._native_coverage(8, 8, lines, 1.5))
        with self.assertRaises(ValueError):
            D._coverage(8, 8, lines, 1.5)

    def test_thumbnail_and_preview_bytes_match_python(self):
        for label, shapes, page in _document_shapes():
            with self.subTest(label):
                want_rgba = D._py_thumbnail_rgba(shapes, 512, 512)
                self.assertEqual(D._native_thumbnail_rgba(shapes, 512, 512), want_rgba)
                self.assertEqual(D.thumbnail_png(shapes), D._png(512, 512, want_rgba))
                want_rgb565 = D._py_preview(shapes, D.PREVIEW_W, D.PREVIEW_H)
                self.assertEqual(D._native_preview(shapes, D.PREVIEW_W, D.PREVIEW_H), want_rgb565)
                self.assertEqual(D.preview_rgb565(shapes, page), want_rgb565)

    def test_thumbnail_and_preview_disabled_native_is_python(self):
        _, shapes, page = _document_shapes()[0]
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            self.assertIsNone(D._native_thumbnail_rgba(shapes, 64, 64))
            self.assertIsNone(D._native_preview(shapes, D.PREVIEW_W, D.PREVIEW_H))
            png = D.thumbnail_png(shapes, 64)
        self.assertEqual(png, D._png(64, 64, D._py_thumbnail_rgba(shapes, 64, 64)))
        self.assertEqual(D.preview_rgb565(shapes, page), D._py_preview(shapes, D.PREVIEW_W, D.PREVIEW_H))

if __name__ == "__main__":
    unittest.main()
