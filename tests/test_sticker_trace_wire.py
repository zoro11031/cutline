"""Tests for wired trace filters (despeckle, low-pass) and color-mask tracing."""

import base64
import io
import unittest

from PIL import Image, ImageDraw

from cutline import editor_model as model, sticker_assets, sticker_trace


def _make_shape(image: Image.Image) -> model.Shape:
    data = io.BytesIO()
    image.save(data, "PNG")
    sticker = sticker_assets.Sticker(base64.b64encode(data.getvalue()).decode("ascii"), "test.png")
    return model.Shape("Sticker", 10.0, 15.0, 80.0, 60.0, sticker=sticker)


class TraceMaskFilterWiringTests(unittest.TestCase):
    def test_defaults_are_byte_identical_to_zero_filter_args(self):
        im = Image.new("RGBA", (40, 40), (255, 255, 255, 255))
        ImageDraw.Draw(im).rectangle((10, 10, 28, 28), fill=(15, 15, 15, 255))
        im.putpixel((3, 3), (15, 15, 15, 255))
        shape = _make_shape(im)

        default_mask = sticker_trace.trace_mask(shape, threshold=128)
        zero_mask = sticker_trace.trace_mask(
            shape, threshold=128, despeckle_min_area=0, low_pass_radius=0
        )
        self.assertEqual(default_mask.tobytes(), zero_mask.tobytes())

        _, default_shapes = sticker_trace.trace_shapes(shape, threshold=128, style="Trace Outer Edge")
        _, zero_shapes = sticker_trace.trace_shapes(
            shape, threshold=128, style="Trace Outer Edge", despeckle_min_area=0, low_pass_radius=0
        )
        self.assertEqual(
            [[p.points for p in s.paths()] for s in default_shapes],
            [[p.points for p in s.paths()] for s in zero_shapes],
        )

    def test_despeckle_removes_isolated_specks_and_keeps_main_shape(self):
        im = Image.new("RGBA", (32, 32), (255, 255, 255, 255))
        ImageDraw.Draw(im).rectangle((12, 12, 23, 23), fill=(0, 0, 0, 255))
        # 2-pixel isolated speck.
        im.putpixel((3, 3), (0, 0, 0, 255))
        im.putpixel((4, 3), (0, 0, 0, 255))
        shape = _make_shape(im)

        raw_mask = sticker_trace.trace_mask(shape, threshold=128)
        self.assertEqual(raw_mask.getpixel((3, 3)), 255)
        self.assertEqual(raw_mask.getpixel((17, 17)), 255)

        clean_mask = sticker_trace.trace_mask(shape, threshold=128, despeckle_min_area=4)
        self.assertEqual(clean_mask.getpixel((3, 3)), 0)
        self.assertEqual(clean_mask.getpixel((4, 3)), 0)
        self.assertEqual(clean_mask.getpixel((17, 17)), 255)

        _, raw_shapes = sticker_trace.trace_shapes(shape, threshold=128, style="Trace Outer Edge")
        _, clean_shapes = sticker_trace.trace_shapes(
            shape, threshold=128, style="Trace Outer Edge", despeckle_min_area=4
        )
        self.assertEqual(len(raw_shapes), 2)
        self.assertEqual(len(clean_shapes), 1)

    def test_low_pass_radius_smooths_lone_noise_and_keeps_solid_block(self):
        im = Image.new("RGBA", (32, 32), (255, 255, 255, 255))
        ImageDraw.Draw(im).rectangle((14, 14, 24, 24), fill=(0, 0, 0, 255))
        im.putpixel((4, 4), (0, 0, 0, 255))
        shape = _make_shape(im)

        unsmoothed = sticker_trace.trace_mask(shape, threshold=128, low_pass_radius=0)
        self.assertEqual(unsmoothed.getpixel((4, 4)), 255)
        self.assertEqual(unsmoothed.getpixel((19, 19)), 255)

        smoothed = sticker_trace.trace_mask(shape, threshold=128, low_pass_radius=1)
        self.assertEqual(smoothed.getpixel((4, 4)), 0)
        self.assertEqual(smoothed.getpixel((19, 19)), 255)

    def test_rejects_invalid_filter_parameters(self):
        im = Image.new("RGBA", (16, 16), (255, 255, 255, 255))
        shape = _make_shape(im)
        for kwargs in (
            {"despeckle_min_area": -1},
            {"despeckle_min_area": True},
            {"low_pass_radius": -1},
            {"low_pass_radius": True},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    sticker_trace.trace_mask(shape, **kwargs)


class ColorMaskTracingTests(unittest.TestCase):
    def test_trace_color_mask_isolates_color_with_optional_despeckle_and_area(self):
        im = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        draw = ImageDraw.Draw(im)
        draw.rectangle((4, 4, 12, 12), fill=(210, 20, 20, 255))
        draw.rectangle((18, 18, 28, 28), fill=(20, 20, 210, 255))
        # Isolated red speck.
        im.putpixel((25, 4), (210, 20, 20, 255))
        shape = _make_shape(im)

        raw_red = sticker_trace.trace_color_mask(shape, (210, 20, 20), tolerance=10)
        self.assertEqual(raw_red.getpixel((8, 8)), 255)
        self.assertEqual(raw_red.getpixel((25, 4)), 255)
        self.assertEqual(raw_red.getpixel((22, 22)), 0)
        self.assertEqual(raw_red.getpixel((0, 0)), 0)

        clean_red = sticker_trace.trace_color_mask(
            shape, (210, 20, 20), tolerance=10, despeckle_min_area=4
        )
        self.assertEqual(clean_red.getpixel((8, 8)), 255)
        self.assertEqual(clean_red.getpixel((25, 4)), 0)

        area_red = sticker_trace.trace_color_mask(
            shape, (210, 20, 20), tolerance=10, area=(0.5, 0.0, 1.0, 1.0)
        )
        self.assertEqual(area_red.getpixel((8, 8)), 0)
        self.assertEqual(area_red.getpixel((25, 4)), 255)

    def test_palette_masks_returns_per_color_masks_with_despeckle(self):
        im = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        draw = ImageDraw.Draw(im)
        draw.rectangle((2, 2, 12, 12), fill=(200, 20, 20, 255))
        draw.rectangle((18, 18, 28, 28), fill=(20, 200, 20, 255))
        im.putpixel((28, 2), (200, 20, 20, 255))
        shape = _make_shape(im)

        masks = sticker_trace.palette_masks(shape, max_colors=4, tolerance=10, despeckle_min_area=4)
        self.assertEqual(len(masks), 2)
        for color, mask in masks:
            if color[0] > color[1]:
                self.assertEqual(mask.getpixel((6, 6)), 255)
                self.assertEqual(mask.getpixel((28, 2)), 0)
                self.assertEqual(mask.getpixel((22, 22)), 0)
            else:
                self.assertEqual(mask.getpixel((22, 22)), 255)
                self.assertEqual(mask.getpixel((6, 6)), 0)


if __name__ == "__main__":
    unittest.main()
