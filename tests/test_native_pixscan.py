"""Native PixScan kernels against golden fixtures in tests/fixtures/golden/pixscan/."""

import unittest

from cutline import pixscan
from tests import golden
from tests.test_pixscan import ITEM, item_box, photograph

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover - Pillow is optional for non-sticker tests
    Image = None

GROUP = "pixscan/pixscan"


def _segment_values(segments):
    return [[*seg.a, *seg.b, seg.width] for seg in segments]


@unittest.skipIf(Image is None, "Install Pillow to straighten PixScan photos")
class TestNativePixscan(unittest.TestCase):
    def test_dark_mask_and_segments(self):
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

        mask = pixscan._dark_mask(gray)
        self.assertEqual(mask.size, gray.size)
        golden.check(self, GROUP, "dark_mask", golden.sha(mask.tobytes()))

        # Segment coordinates are floats from one native routine: exact.
        segments = _segment_values(pixscan._segments(mask))
        golden.check(self, GROUP, "segments", segments)
        self.assertEqual(_segment_values(pixscan._detect_segments(gray)), segments)

    def test_warp_perspective_bicubic_and_bilinear(self):
        photo = photograph(pixscan.MATS[3], pixels_per_mm=4.0)
        size = (640, 480)
        coeffs = (1.15, 0.04, 18.5, -0.03, 1.12, 24.25, 0.00015, -0.0001)

        for mode_code, pil_mode, name in (
            (pixscan._RESAMPLE_BICUBIC, Image.Resampling.BICUBIC, "bicubic"),
            (pixscan._RESAMPLE_BILINEAR, Image.Resampling.BILINEAR, "bilinear"),
        ):
            with self.subTest(resample=name):
                warped = pixscan._native_warp_perspective(photo, size, coeffs, mode_code)
                self.assertEqual(warped.size, size)
                golden.check(self, GROUP, f"warp/{name}", golden.sha(warped.tobytes()))
                # Pillow is an independent reference; it differs by rounding only.
                reference = photo.transform(size, Image.Transform.PERSPECTIVE, coeffs, pil_mode,
                                            fillcolor=(255, 255, 255))
                max_diff = max(abs(a - b) for a, b in zip(warped.tobytes(), reference.tobytes()))
                self.assertLessEqual(max_diff, 1)

    def test_warp_perspective_rejects_bad_arguments(self):
        photo = Image.new("RGB", (8, 8), (10, 20, 30))
        with self.assertRaisesRegex(ValueError, "wrong number of matrix entries"):
            pixscan._warp_perspective(photo, (4, 4), (1, 0, 0, 0, 1, 0, 0))
        with self.assertRaisesRegex(ValueError, "size must be positive"):
            pixscan._warp_perspective(photo, (0, 4), (1, 0, 0, 0, 1, 0, 0, 0))
        with self.assertRaisesRegex(ValueError, "size must be positive"):
            pixscan._warp_perspective(Image.new("RGB", (0, 8)), (4, 4), (1, 0, 0, 0, 1, 0, 0, 0))

    def test_empty_images_are_refused(self):
        with self.assertRaisesRegex(ValueError, "size must be positive"):
            pixscan._detect_segments(Image.new("L", (0, 5)))
        with self.assertRaisesRegex(ValueError, "size must be positive"):
            pixscan._segments(Image.new("L", (5, 0)))

    def test_scan_across_all_mats_and_rotations(self):
        cases = [(key, 0) for key in pixscan.MATS] + [(3, 90), (3, 180)]
        for key, rotate in cases:
            with self.subTest(mat=key, rotate=rotate):
                photo = photograph(pixscan.MATS[key], rotate=rotate, pixels_per_mm=4.0)
                scan = pixscan.scan(photo, pixels_per_mm=4.0)
                name = f"scan/{key}/{rotate}"
                golden.check(self, GROUP, name, {
                    "mat": scan.mat.key,
                    "lines": scan.lines,
                    "points": scan.points,
                    "size": scan.image.size,
                    "image": golden.sha(scan.image.tobytes()),
                })
                golden.check(self, GROUP, name + "/residual", [scan.residual_mm, scan.worst_mm], places=6)

    def test_scan_finds_the_item_box(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        photo = photograph(pixscan.MATS[1], pixels_per_mm=4.0)
        scan = pixscan.scan(photo, pixels_per_mm=4.0)
        self.assertEqual(scan.mat.key, 1)
        for found, wanted in zip(item_box(scan), ITEM):
            self.assertAlmostEqual(found, wanted, delta=0.5)

    def test_blank_photo_refused(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        blank = Image.new("RGB", (900, 700), (240, 240, 235))
        ImageDraw.Draw(blank).rectangle([200, 200, 500, 400], fill=(30, 30, 30))
        with self.assertRaisesRegex(pixscan.PixScanError, "No PixScan markers"):
            pixscan.scan(blank)


if __name__ == "__main__":
    unittest.main()
