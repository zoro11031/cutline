"""Parity tests comparing native Rust PixScan kernels against pure Python."""

import os
import unittest
from unittest import mock

from cutline import _native, pixscan
from tests.test_pixscan import ITEM, item_box, photograph

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover - Pillow is optional for non-sticker tests
    Image = None


def _with_native_disabled(fn, *args, **kwargs):
    with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
        return fn(*args, **kwargs)


@unittest.skipIf(Image is None, "Install Pillow to straighten PixScan photos")
class TestPixscanFallback(unittest.TestCase):
    def test_disable_native_env_uses_python_fallback(self):
        photo = photograph(pixscan.MATS[1], pixels_per_mm=4.0)
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            self.assertIsNone(pixscan._native_pixscan_lib())
            scan = pixscan.scan(photo, pixels_per_mm=4.0)
        self.assertEqual(scan.mat.key, 1)
        for found, wanted in zip(item_box(scan), ITEM):
            self.assertAlmostEqual(found, wanted, delta=0.5)


class TestNativePixscanParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not _native.available():
            raise unittest.SkipTest("native cutline_core library not built")
        if Image is None:
            raise unittest.SkipTest("Install Pillow to straighten PixScan photos")

    def test_dark_mask_and_segments_parity(self):
        photo = photograph(pixscan.MATS[2], pixels_per_mm=4.0)
        factor = min(1.0, pixscan.DETECT_EDGE_PX / max(photo.size))
        small = (
            photo.resize(
                (max(1, round(photo.width * factor)), max(1, round(photo.height * factor))),
                Image.Resampling.LANCZOS,
            )
            if factor < 1
            else photo
        )
        gray = small.convert("L")

        native_mask = pixscan._dark_mask(gray)
        python_mask = _with_native_disabled(pixscan._dark_mask, gray)
        self.assertEqual(native_mask.size, python_mask.size)
        self.assertEqual(native_mask.tobytes(), python_mask.tobytes())

        native_segs = pixscan._segments(native_mask)
        detected_segs = pixscan._detect_segments(gray)
        python_segs = _with_native_disabled(pixscan._segments, python_mask)
        self.assertEqual(len(native_segs), len(python_segs))
        self.assertEqual(len(detected_segs), len(python_segs))
        for n_seg, d_seg, p_seg in zip(native_segs, detected_segs, python_segs):
            for coord_n, coord_d, coord_p in zip(
                n_seg.a + n_seg.b + (n_seg.width,),
                d_seg.a + d_seg.b + (d_seg.width,),
                p_seg.a + p_seg.b + (p_seg.width,),
            ):
                self.assertAlmostEqual(coord_n, coord_p, places=9)
                self.assertAlmostEqual(coord_d, coord_p, places=9)

    def test_warp_perspective_parity_bicubic_and_bilinear(self):
        photo = photograph(pixscan.MATS[3], pixels_per_mm=4.0)
        size = (640, 480)
        coeffs = (1.15, 0.04, 18.5, -0.03, 1.12, 24.25, 0.00015, -0.0001)

        for mode_code, pil_mode in (
            (pixscan._RESAMPLE_BICUBIC, Image.Resampling.BICUBIC),
            (pixscan._RESAMPLE_BILINEAR, Image.Resampling.BILINEAR),
        ):
            with self.subTest(resample=mode_code):
                native_img = pixscan._native_warp_perspective(photo, size, coeffs, mode_code)
                self.assertIsNotNone(native_img)
                pil_img = photo.transform(
                    size,
                    Image.Transform.PERSPECTIVE,
                    coeffs,
                    pil_mode,
                    fillcolor=(255, 255, 255),
                )
                self.assertEqual(native_img.size, pil_img.size)
                max_diff = max(
                    abs(a - b) for a, b in zip(native_img.tobytes(), pil_img.tobytes())
                )
                self.assertLessEqual(max_diff, 1)

    def test_scan_parity_across_all_mats_and_rotations(self):
        cases = [(key, 0) for key in pixscan.MATS] + [(3, 90), (3, 180)]
        for key, rotate in cases:
            with self.subTest(mat=key, rotate=rotate):
                photo = photograph(pixscan.MATS[key], rotate=rotate, pixels_per_mm=4.0)
                native_scan = pixscan.scan(photo, pixels_per_mm=4.0)
                python_scan = _with_native_disabled(pixscan.scan, photo, pixels_per_mm=4.0)

                self.assertEqual(native_scan.mat.key, python_scan.mat.key)
                self.assertEqual(native_scan.lines, python_scan.lines)
                self.assertEqual(native_scan.points, python_scan.points)
                self.assertAlmostEqual(native_scan.residual_mm, python_scan.residual_mm, places=6)
                self.assertAlmostEqual(native_scan.worst_mm, python_scan.worst_mm, places=6)
                self.assertEqual(native_scan.image.size, python_scan.image.size)

                max_diff = max(
                    abs(a - b)
                    for a, b in zip(native_scan.image.tobytes(), python_scan.image.tobytes())
                )
                self.assertLessEqual(max_diff, 1)

    def test_blank_photo_refused_in_native_mode(self):
        blank = Image.new("RGB", (900, 700), (240, 240, 235))
        ImageDraw.Draw(blank).rectangle([200, 200, 500, 400], fill=(30, 30, 30))
        with self.assertRaisesRegex(pixscan.PixScanError, "No PixScan markers"):
            pixscan.scan(blank)


if __name__ == "__main__":
    unittest.main()
