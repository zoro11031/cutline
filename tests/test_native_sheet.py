"""Parity and fallback tests for native Rust sheet mark detection."""

from __future__ import annotations

import ctypes
import os
import random
import struct
import unittest
from unittest import mock

from cutline import _native, regmarks, sheet
from cutline.geometry import MM_PER_INCH, Rect

try:
    from PIL import Image, ImageDraw
    HAVE_PIL = True
except ImportError:  # pragma: no cover
    HAVE_PIL = False

DPI = 200
PX = DPI / MM_PER_INCH


def _with_native_disabled(fn, *args, **kwargs):
    with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
        return fn(*args, **kwargs)


def _blank(mode: str = "L", w_mm: float = 80.0, h_mm: float = 80.0):
    bg = 255 if mode == "L" else (255, 255, 255) if mode == "RGB" else (255, 255, 255, 255)
    return Image.new(mode, (int(w_mm * PX), int(h_mm * PX)), bg)


def _fill_rect(img, rect: Rect, color=0):
    ImageDraw.Draw(img).rectangle(
        [rect.x * PX, rect.y * PX, rect.x2 * PX, rect.y2 * PX], fill=color
    )


def _draw_ell(img, ell: regmarks.Ell):
    draw = ImageDraw.Draw(img)
    cx = ell.corner_x * PX
    cy = ell.corner_y * PX
    arm = ell.length * PX
    half = (ell.thickness / 2.0) * PX
    # Horizontal arm and vertical arm centered on corner lines.
    hx0 = cx - half if ell.dx > 0 else cx - arm + half
    hx1 = cx + arm - half if ell.dx > 0 else cx + half
    vy0 = cy - half if ell.dy > 0 else cy - arm + half
    vy1 = cy + arm - half if ell.dy > 0 else cy + half
    draw.rectangle([hx0, cy - half, hx1, cy + half], fill=0)
    draw.rectangle([cx - half, vy0, cx + half, vy1], fill=0)


class TestNativeSheetParity(unittest.TestCase):
    """Verify native Rust and pure-Python mark detection produce identical results."""

    @classmethod
    def setUpClass(cls):
        if not HAVE_PIL:
            raise unittest.SkipTest("Pillow is not installed")
        if not _native.available():
            raise unittest.SkipTest("native cutline_core library is not available")

    def test_disable_env_falls_back_to_python(self):
        self.assertIsNotNone(sheet._native_sheet())
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            self.assertIsNone(sheet._native_sheet())

    def test_ink_blobs_parity_grayscale_rgb_and_rgba(self):
        rng = random.Random(2026)
        for mode in ("L", "RGB", "RGBA"):
            with self.subTest(mode=mode):
                img = _blank(mode, 60.0, 60.0)
                if mode == "L":
                    _fill_rect(img, Rect(10.0, 10.0, 5.0, 5.0), 12)
                    _fill_rect(img, Rect(10.0, 16.2, 5.0, 18.0), 100)
                    # Near-threshold noise: 127 is dark (< 128), 128 is background.
                    img.putpixel((int(30 * PX), int(30 * PX)), 127)
                    img.putpixel((int(32 * PX), int(32 * PX)), 128)
                else:
                    # Mix RGB values around luma 127/128 and vary alpha on RGBA.
                    dark = (40, 60, 80) if mode == "RGB" else (40, 60, 80, 0)
                    mid = (127, 127, 127) if mode == "RGB" else (127, 127, 127, 90)
                    light = (128, 128, 128) if mode == "RGB" else (128, 128, 128, 255)
                    _fill_rect(img, Rect(10.0, 10.0, 5.0, 5.0), dark)
                    _fill_rect(img, Rect(20.0, 20.0, 4.0, 4.0), mid)
                    _fill_rect(img, Rect(30.0, 30.0, 4.0, 4.0), light)

                # Random specks to exercise 8-connected merging.
                for _ in range(40):
                    px = rng.randrange(img.width)
                    py = rng.randrange(img.height)
                    val = 50 if mode == "L" else (50, 50, 50) if mode == "RGB" else (50, 50, 50, 128)
                    img.putpixel((px, py), val)

                for window in (Rect(0, 0, 60, 60), Rect(-5, -5, 25, 25), Rect(12, 12, 55, 55)):
                    native_blobs = sheet.ink_blobs(img, window, DPI)
                    py_blobs = _with_native_disabled(sheet.ink_blobs, img, window, DPI)
                    self.assertEqual(native_blobs, py_blobs)

                # Custom threshold and empty/off-image windows.
                self.assertEqual(
                    sheet.ink_blobs(img, Rect(0, 0, 60, 60), DPI, threshold=64),
                    _with_native_disabled(sheet.ink_blobs, img, Rect(0, 0, 60, 60), DPI, threshold=64),
                )
                self.assertEqual(sheet.ink_blobs(img, Rect(500, 500, 10, 10), DPI), [])

    def test_direct_c_abi_subwindow_rgba_scan(self):
        lib = sheet._native_sheet()
        self.assertIsNotNone(lib)
        img = _blank("RGBA", 40.0, 40.0)
        _fill_rect(img, Rect(12.0, 14.0, 5.0, 5.0), (10, 20, 30, 0))
        _fill_rect(img, Rect(2.0, 2.0, 3.0, 3.0), (0, 0, 0, 255))

        raw_img = img.tobytes()
        left, top = int(10.0 * PX), int(10.0 * PX)
        right, bottom = int(round(25.0 * PX)), int(round(25.0 * PX))

        out_ptr = ctypes.c_void_p()
        out_len = ctypes.c_size_t()
        rc = lib.cutline_sheet_ink_blobs(
            raw_img, len(raw_img), img.width, img.height, 4,
            left, top, right, bottom, left, top,
            DPI, sheet.INK_THRESHOLD,
            ctypes.byref(out_ptr), ctypes.byref(out_len),
        )
        self.assertEqual(rc, 0)
        try:
            packed = ctypes.string_at(out_ptr.value, out_len.value)
        finally:
            lib.cutline_core_free_buffer(out_ptr, out_len.value)
        c_blobs = [Rect(x, y, w, h) for x, y, w, h in struct.iter_unpack("<4d", packed)]
        py_blobs = _with_native_disabled(sheet.ink_blobs, img, Rect(10.0, 10.0, 15.0, 15.0), DPI)
        self.assertEqual(c_blobs, py_blobs)

    def test_mark_ink_matches_parity_square_and_all_ell_orientations(self):
        # Filled square vs hollow box vs partial box.
        img = _blank("L", 80.0, 80.0)
        sq = Rect(10.0, 10.0, 5.0, 5.0)
        _fill_rect(img, sq, 0)
        self.assertTrue(sheet.mark_ink_matches(img, sq, DPI))
        self.assertEqual(
            sheet.mark_ink_matches(img, sq, DPI),
            _with_native_disabled(sheet.mark_ink_matches, img, sq, DPI),
        )

        # Partially filled square below 0.8 threshold.
        partial = Rect(25.0, 10.0, 5.0, 5.0)
        _fill_rect(img, Rect(25.0, 10.0, 3.0, 5.0), 0)
        self.assertFalse(sheet.mark_ink_matches(img, partial, DPI))
        self.assertEqual(
            sheet.mark_ink_matches(img, partial, DPI),
            _with_native_disabled(sheet.mark_ink_matches, img, partial, DPI),
        )

        # All four L-mark orientations.
        ells = [
            regmarks.Ell(20.0, 20.0, 1, 1, 8.0, 1.0),
            regmarks.Ell(60.0, 20.0, -1, 1, 8.0, 1.0),
            regmarks.Ell(20.0, 60.0, 1, -1, 8.0, 1.0),
            regmarks.Ell(60.0, 60.0, -1, -1, 8.0, 1.0),
        ]
        for idx, ell in enumerate(ells):
            ell_img = _blank("L", 80.0, 80.0)
            _draw_ell(ell_img, ell)
            blobs = sheet.ink_blobs(ell_img, Rect(0, 0, 80, 80), DPI)
            self.assertEqual(len(blobs), 1)
            box = blobs[0]
            for test_ell in ells:
                with self.subTest(drawn=idx, tested=(test_ell.dx, test_ell.dy)):
                    native_res = sheet.mark_ink_matches(ell_img, box, DPI, test_ell)
                    py_res = _with_native_disabled(
                        sheet.mark_ink_matches, ell_img, box, DPI, test_ell
                    )
                    self.assertEqual(native_res, py_res)
            self.assertTrue(sheet.mark_ink_matches(ell_img, box, DPI, ell))

        # Tiny box where inner region collapses returns False in both.
        tiny = Rect(10.0, 10.0, 0.5, 0.5)
        self.assertFalse(sheet.mark_ink_matches(img, tiny, DPI, ells[0]))
        self.assertEqual(
            sheet.mark_ink_matches(img, tiny, DPI, ells[0]),
            _with_native_disabled(sheet.mark_ink_matches, img, tiny, DPI, ells[0]),
        )

        # Out-of-bounds box zero-padding parity.
        oob = Rect(-1.0, -1.0, 5.0, 5.0)
        self.assertEqual(
            sheet.mark_ink_matches(img, oob, DPI),
            _with_native_disabled(sheet.mark_ink_matches, img, oob, DPI),
        )

    def test_measure_parity_on_three_and_four_mark_sheets(self):
        for pattern in (regmarks.THREE, regmarks.FOUR):
            mk = regmarks.marks(90.0, 90.0, inset_mm=10.0, length_mm=8.0, pattern=pattern)
            img = _blank("L", 90.0, 90.0)
            if mk.square is not None:
                _fill_rect(img, mk.square.grown(mk.thickness_mm / 2.0), 0)
            for ell in mk.ells:
                _draw_ell(img, ell)
            # Add nearby card art that must not merge with marks.
            _fill_rect(img, Rect(20.0, 20.0, 40.0, 40.0), 0)

            with mock.patch.object(sheet, "page_size_mm", return_value=(90.0, 90.0, 1)):
                native_rep = sheet.measure("fixture.pdf", mk, dpi=DPI, image=img)
                py_rep = _with_native_disabled(
                    sheet.measure, "fixture.pdf", mk, dpi=DPI, image=img
                )

            self.assertEqual(len(native_rep.marks), len(py_rep.marks))
            self.assertEqual(len(native_rep.found), len(py_rep.marks))
            for nm, pm in zip(native_rep.marks, py_rep.marks):
                self.assertEqual(nm.name, pm.name)
                self.assertEqual(nm.expected, pm.expected)
                self.assertEqual(nm.measured, pm.measured)
                self.assertEqual(nm.ink_box, pm.ink_box)
                self.assertEqual(nm.shape_matches, pm.shape_matches)


@unittest.skipUnless(HAVE_PIL, "Pillow is not installed")
class TestSheetPythonFallback(unittest.TestCase):
    """Verify sheet mark detection works with native acceleration disabled."""

    def test_measure_with_native_disabled(self):
        mk = regmarks.marks(60.0, 60.0, inset_mm=10.0, length_mm=8.0)
        img = _blank("L", 60.0, 60.0)
        _fill_rect(img, mk.square, 0)
        for ell in mk.ells:
            _draw_ell(img, ell)

        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}), \
             mock.patch.object(sheet, "page_size_mm", return_value=(60.0, 60.0, 1)):
            self.assertIsNone(sheet._native_sheet())
            report = sheet.measure("fixture.pdf", mk, dpi=DPI, image=img)
        self.assertEqual(len(report.found), 3)
        self.assertLess(report.worst_error_mm, 0.2)


if __name__ == "__main__":
    unittest.main()
