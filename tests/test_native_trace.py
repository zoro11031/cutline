"""Parity tests comparing native Rust tracing against the pure-Python fallback."""

import base64
import io
import os
import unittest
from unittest import mock

from cutline import _native, editor_model as model, sticker_assets, sticker_trace


def _make_shape(image):
    data = io.BytesIO()
    image.save(data, "PNG")
    sticker = sticker_assets.Sticker(base64.b64encode(data.getvalue()).decode("ascii"), "test.png")
    return model.Shape("Sticker", 10.0, 15.0, 80.0, 60.0, sticker=sticker)


def _with_native_disabled(fn, *args, **kwargs):
    with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
        return fn(*args, **kwargs)


@unittest.skipUnless(_native.available(), "native cutline_core library not built")
class TestNativeTraceParity(unittest.TestCase):
    def test_disable_env_falls_back_to_python(self):
        self.assertIsNotNone(sticker_trace._native_trace_lib())
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            self.assertIsNone(sticker_trace._native_trace_lib())

    def test_outline_parity_on_square_ring_and_diagonals(self):
        from PIL import Image, ImageDraw

        # 1. Square + ring with hole + diagonal contact pixels.
        mask = Image.new("L", (64, 48), 0)
        draw = ImageDraw.Draw(mask)
        draw.rectangle((4, 4, 24, 24), fill=255)
        draw.rectangle((10, 10, 18, 18), fill=0)
        draw.rectangle((34, 6, 56, 28), fill=255)
        # Diagonal checkerboard contact (cases 5 and 10).
        mask.putpixel((10, 34), 255)
        mask.putpixel((11, 35), 255)
        mask.putpixel((14, 35), 255)
        mask.putpixel((15, 34), 255)

        for keep_holes in (True, False):
            native_rings = sticker_trace._outline(mask, keep_holes)
            python_rings = _with_native_disabled(sticker_trace._outline, mask, keep_holes)
            self.assertEqual(native_rings, python_rings)

        # Empty mask.
        empty = Image.new("L", (16, 16), 0)
        self.assertEqual(sticker_trace._outline(empty, True), ())
        self.assertEqual(_with_native_disabled(sticker_trace._outline, empty, True), ())

    def test_trace_parity_across_all_sources_and_hole_modes(self):
        from PIL import Image, ImageDraw

        # Transparent artwork with hole and separate island.
        transparent = Image.new("RGBA", (120, 90), (0, 0, 0, 0))
        draw = ImageDraw.Draw(transparent)
        draw.rounded_rectangle((10, 10, 75, 78), radius=8, fill=(165, 38, 100, 255))
        draw.ellipse((28, 28, 56, 56), fill=(0, 0, 0, 0))
        draw.rectangle((86, 30, 110, 62), fill=(230, 220, 180, 220))
        transparent_shape = _make_shape(transparent)

        for source in ("Automatic", "Transparency", "Dark artwork", "Light artwork"):
            for keep_holes in (True, False):
                native = sticker_trace.trace(
                    transparent_shape, source=source, threshold=128, keep_holes=keep_holes, bleed_mm=0
                )
                python = _with_native_disabled(
                    sticker_trace.trace,
                    transparent_shape,
                    source=source,
                    threshold=128,
                    keep_holes=keep_holes,
                    bleed_mm=0,
                )
                self.assertEqual(native.contours, python.contours, f"source={source}, keep_holes={keep_holes}")

        # Opaque image with dark square on light background.
        opaque = Image.new("RGBA", (40, 40), (238, 238, 238, 255))
        ImageDraw.Draw(opaque).rectangle((10, 10, 29, 29), fill=(17, 17, 17, 255))
        opaque_shape = _make_shape(opaque)

        for source in ("Automatic", "Dark artwork", "Light artwork"):
            for keep_holes in (True, False):
                native = sticker_trace.trace(
                    opaque_shape, source=source, threshold=128, keep_holes=keep_holes, bleed_mm=0
                )
                python = _with_native_disabled(
                    sticker_trace.trace,
                    opaque_shape,
                    source=source,
                    threshold=128,
                    keep_holes=keep_holes,
                    bleed_mm=0,
                )
                self.assertEqual(native.contours, python.contours, f"opaque source={source}, keep_holes={keep_holes}")

        # Empty match raises ValueError in both paths.
        with self.assertRaisesRegex(ValueError, "No artwork matches"):
            sticker_trace.trace(opaque_shape, source="Dark artwork", threshold=253, keep_holes=False, bleed_mm=0)

    def test_trace_panel_mask_and_shapes_parity_standard_and_area(self):
        from PIL import Image, ImageDraw

        im = Image.new("RGBA", (160, 100), (255, 255, 255, 255))
        draw = ImageDraw.Draw(im)
        draw.rectangle((16, 16, 72, 80), fill=(10, 10, 10, 255))
        draw.rectangle((32, 32, 56, 64), fill=(255, 255, 255, 255))
        draw.ellipse((96, 20, 144, 76), fill=(40, 40, 40, 255))
        shape = _make_shape(im)

        for area in (None, (0.5, 0.0, 1.0, 1.0)):
            for style in sticker_trace.TRACE_STYLES:
                native_img, native_traced = sticker_trace.trace_shapes(shape, area=area, threshold=128, style=style)
                py_img, py_traced = _with_native_disabled(
                    sticker_trace.trace_shapes, shape, area=area, threshold=128, style=style
                )
                self.assertEqual(
                    [tuple(p.points for p in s.paths()) for s in native_traced],
                    [tuple(p.points for p in s.paths()) for s in py_traced],
                    f"area={area}, style={style}",
                )
                if style == "Trace and Detach":
                    self.assertEqual(
                        native_img.sticker.image().tobytes(),
                        py_img.sticker.image().tobytes(),
                    )

    def test_trace_panel_high_pass_and_smoothing_parity(self):
        from PIL import Image, ImageDraw

        im = Image.new("RGBA", (120, 120), (255, 255, 255, 255))
        draw = ImageDraw.Draw(im)
        draw.rectangle((24, 24, 96, 96), fill=(0, 0, 0, 255))
        draw.rectangle((46, 46, 74, 74), fill=(255, 255, 255, 255))
        shape = _make_shape(im)

        for high_pass, smoothing in ((True, 0.0), (False, 1.5), (True, 1.0)):
            native_mask = sticker_trace.trace_mask(shape, threshold=128, high_pass=high_pass, smoothing=smoothing)
            py_mask = _with_native_disabled(
                sticker_trace.trace_mask, shape, threshold=128, high_pass=high_pass, smoothing=smoothing
            )
            native_bytes = native_mask.tobytes()
            py_bytes = py_mask.tobytes()
            diffs = sum(a != b for a, b in zip(native_bytes, py_bytes, strict=True))
            diff_ratio = diffs / len(native_bytes)
            self.assertLess(
                diff_ratio,
                0.01,
                f"high_pass={high_pass}, smoothing={smoothing}: {diffs}/{len(native_bytes)} pixels differ",
            )

            _, native_traced = sticker_trace.trace_shapes(
                shape, threshold=128, high_pass=high_pass, smoothing=smoothing, style="Trace"
            )
            _, py_traced = _with_native_disabled(
                sticker_trace.trace_shapes,
                shape,
                threshold=128,
                high_pass=high_pass,
                smoothing=smoothing,
                style="Trace",
            )
            self.assertEqual(len(native_traced), len(py_traced))
            self.assertEqual(
                len(native_traced[0].paths()),
                len(py_traced[0].paths()),
                f"ring count mismatch for high_pass={high_pass}, smoothing={smoothing}",
            )


if __name__ == "__main__":
    unittest.main()


def _frozen_working_copy(sticker):
    """The tracing copy as the code before the cache built it: a fresh decode, thumbnailed."""
    from PIL import Image

    image = sticker.image().copy()
    image.thumbnail((1000, 1000), Image.Resampling.LANCZOS)
    return image


def _frozen_trace_rings(sticker, source, threshold, keep_holes):
    """The trace body as it was before the working copy was cached."""
    from PIL import ImageOps

    Image = sticker_assets.pillow()
    image = _frozen_working_copy(sticker)
    rings = sticker_trace._native_trace_rgba(image, source, threshold, keep_holes)
    if rings is None:
        alpha = image.getchannel("A")
        if source == "Transparency" or (source == "Automatic" and alpha.getextrema()[0] < 255):
            coverage = alpha
        else:
            background = 0 if source == "Light artwork" else 255
            gray = Image.composite(ImageOps.grayscale(image), Image.new("L", image.size, background), alpha)
            coverage = gray if source == "Light artwork" else ImageOps.invert(gray)
        mask = coverage.point([0 if value < threshold else 255 for value in range(256)])
        rings = sticker_trace._outline(mask, keep_holes)
    return rings


def _frozen_preview_png(sticker, threshold, high_pass, smoothing):
    """The Trace preview as it was before the working copy was cached."""
    from PIL import ImageChops, ImageFilter, ImageOps

    Image = sticker_assets.pillow()
    image = _frozen_working_copy(sticker)
    native = sticker_trace._native_trace_panel_mask(image, threshold, high_pass, smoothing, None)
    if native is None:
        alpha = image.getchannel("A")
        gray = Image.composite(ImageOps.grayscale(image), Image.new("L", image.size, 255), alpha)
        if smoothing > 0:
            gray = gray.filter(ImageFilter.GaussianBlur(smoothing))
        if high_pass:
            coverage = ImageOps.autocontrast(ImageChops.difference(gray, gray.filter(ImageFilter.GaussianBlur(4))))
        else:
            coverage = ImageOps.invert(gray)
        native = coverage.point([0 if value < 256 - threshold else 255 for value in range(256)])
    overlay = Image.new("RGBA", native.size, (250, 214, 0, 150))
    overlay.putalpha(native.point(lambda value: 150 if value else 0))
    data = io.BytesIO()
    overlay.save(data, "PNG")
    return data.getvalue()


def _deterministic_artwork():
    """A 1400 x 1100 RGBA image: opaque and translucent shapes, a hole, and a soft alpha ramp."""
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (1400, 1100), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((80, 60, 620, 520), fill=(20, 20, 20, 255))
    draw.rectangle((700, 120, 1300, 700), fill=(240, 60, 40, 255))
    draw.rectangle((880, 260, 1120, 500), fill=(0, 0, 0, 0))
    draw.polygon([(100, 700), (500, 1000), (120, 1040)], fill=(10, 200, 30, 180))
    draw.rectangle((700, 760, 1340, 1060), fill=(255, 255, 255, 255))
    for x in range(560, 680):
        for y in range(780, 880):
            red, green, blue, _ = image.getpixel((x, y))
            image.putpixel((x, y), (red, green, blue, (x * 3 + y) % 256))
    return image


class TestWorkingImageReuse(unittest.TestCase):
    def setUp(self):
        self.sticker = _make_shape(_deterministic_artwork()).sticker

    def test_working_copy_matches_the_uncached_copy(self):
        for _ in range(2):
            working = self.sticker.working_image()
            frozen = _frozen_working_copy(self.sticker)
            self.assertEqual(working.size, frozen.size)
            self.assertEqual(working.tobytes(), frozen.tobytes())

    def test_trace_output_is_unchanged_for_every_source_and_hole_mode(self):
        shape = model.Shape("Sticker", 10.0, 15.0, 80.0, 60.0, sticker=self.sticker)
        for source in sticker_assets.SOURCES:
            for keep_holes in (True, False):
                for threshold in (64, 128, 200):
                    expected = _frozen_trace_rings(self.sticker, source, threshold, keep_holes)
                    traced = sticker_trace.trace(shape, source=source, threshold=threshold,
                                                 keep_holes=keep_holes, bleed_mm=0.0)
                    self.assertEqual(traced.contours, expected, (source, threshold, keep_holes))

    def test_preview_bytes_are_unchanged_across_settings(self):
        for threshold, high_pass, smoothing in ((128, False, 0.0), (90, True, 0.0), (160, False, 2.5)):
            expected = _frozen_preview_png(self.sticker, threshold, high_pass, smoothing)
            self.assertEqual(sticker_trace.preview_png(self.sticker, None, threshold, high_pass, smoothing),
                             expected)
