"""Native tracing against golden fixtures in tests/fixtures/golden/trace/."""

import base64
import io
import json
import unittest

from cutline import editor_model as model, sticker_assets, sticker_trace
from tests import golden

GROUP = "trace/trace"


def _make_shape(image):
    data = io.BytesIO()
    image.save(data, "PNG")
    sticker = sticker_assets.Sticker(base64.b64encode(data.getvalue()).decode("ascii"), "test.png")
    return model.Shape("Sticker", 10.0, 15.0, 80.0, 60.0, sticker=sticker)


class TestNativeTrace(unittest.TestCase):
    def test_outline_on_square_ring_and_diagonals(self):
        from PIL import Image, ImageDraw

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
            golden.check(self, GROUP, f"outline/holes={keep_holes}", sticker_trace._outline(mask, keep_holes))
        self.assertEqual(sticker_trace._outline(Image.new("L", (16, 16), 0), True), ())

    def test_trace_across_all_sources_and_hole_modes(self):
        from PIL import Image, ImageDraw

        transparent = Image.new("RGBA", (120, 90), (0, 0, 0, 0))
        draw = ImageDraw.Draw(transparent)
        draw.rounded_rectangle((10, 10, 75, 78), radius=8, fill=(165, 38, 100, 255))
        draw.ellipse((28, 28, 56, 56), fill=(0, 0, 0, 0))
        draw.rectangle((86, 30, 110, 62), fill=(230, 220, 180, 220))
        transparent_shape = _make_shape(transparent)

        opaque = Image.new("RGBA", (40, 40), (238, 238, 238, 255))
        ImageDraw.Draw(opaque).rectangle((10, 10, 29, 29), fill=(17, 17, 17, 255))
        opaque_shape = _make_shape(opaque)

        for name, shape, sources in (
            ("transparent", transparent_shape, ("Automatic", "Transparency", "Dark artwork", "Light artwork")),
            ("opaque", opaque_shape, ("Automatic", "Dark artwork", "Light artwork")),
        ):
            for source in sources:
                for keep_holes in (True, False):
                    traced = sticker_trace.trace(shape, source=source, threshold=128,
                                                 keep_holes=keep_holes, bleed_mm=0)
                    golden.check(self, GROUP, f"trace/{name}/{source}/holes={keep_holes}", traced.contours)

        with self.assertRaisesRegex(ValueError, "No artwork matches"):
            sticker_trace.trace(opaque_shape, source="Dark artwork", threshold=253, keep_holes=False, bleed_mm=0)

    def test_trace_rejects_unknown_source_and_non_integer_threshold(self):
        shape = _make_shape(_deterministic_artwork().resize((40, 30)))
        for source, threshold in (("Sepia", 128), ("Automatic", 128.5)):
            with self.subTest(source=source, threshold=threshold):
                with self.assertRaisesRegex(ValueError, "Invalid sticker settings"):
                    sticker_trace.trace(shape, source=source, threshold=threshold, keep_holes=True, bleed_mm=0)
        with self.assertRaisesRegex(ValueError, "whole number"):
            sticker_trace.trace_mask(shape, threshold=128.5)

    def test_trace_panel_shapes_standard_and_area(self):
        from PIL import Image, ImageDraw

        im = Image.new("RGBA", (160, 100), (255, 255, 255, 255))
        draw = ImageDraw.Draw(im)
        draw.rectangle((16, 16, 72, 80), fill=(10, 10, 10, 255))
        draw.rectangle((32, 32, 56, 64), fill=(255, 255, 255, 255))
        draw.ellipse((96, 20, 144, 76), fill=(40, 40, 40, 255))
        shape = _make_shape(im)

        for area in (None, (0.5, 0.0, 1.0, 1.0)):
            for style in sticker_trace.TRACE_STYLES:
                image, traced = sticker_trace.trace_shapes(shape, area=area, threshold=128, style=style)
                key = f"panel/area={area}/{style}"
                golden.check(self, GROUP, key, [[p.points for p in s.paths()] for s in traced])
                if style == "Trace and Detach":
                    golden.check(self, GROUP, key + "/image", golden.sha(image.sticker.image().tobytes()))

    def test_trace_panel_high_pass_and_smoothing(self):
        from PIL import Image, ImageDraw

        im = Image.new("RGBA", (120, 120), (255, 255, 255, 255))
        draw = ImageDraw.Draw(im)
        draw.rectangle((24, 24, 96, 96), fill=(0, 0, 0, 255))
        draw.rectangle((46, 46, 74, 74), fill=(255, 255, 255, 255))
        shape = _make_shape(im)

        for high_pass, smoothing in ((True, 0.0), (False, 1.5), (True, 1.0)):
            key = f"mask/high_pass={high_pass}/smoothing={smoothing}"
            mask = sticker_trace.trace_mask(shape, threshold=128, high_pass=high_pass, smoothing=smoothing)
            golden.check(self, GROUP, key, golden.sha(mask.tobytes()))
            _, traced = sticker_trace.trace_shapes(shape, threshold=128, high_pass=high_pass,
                                                   smoothing=smoothing, style="Trace")
            golden.check(self, GROUP, key + "/paths", [[p.points for p in s.paths()] for s in traced])


def _frozen_working_copy(sticker):
    """The tracing copy as the code before the cache built it: a fresh decode, thumbnailed."""
    from PIL import Image

    image = sticker.image().copy()
    image.thumbnail((1000, 1000), Image.Resampling.LANCZOS)
    return image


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

    def test_trace_output_for_every_source_and_hole_mode(self):
        shape = model.Shape("Sticker", 10.0, 15.0, 80.0, 60.0, sticker=self.sticker)
        for source in sticker_assets.SOURCES:
            for keep_holes in (True, False):
                for threshold in (64, 128, 200):
                    traced = sticker_trace.trace(shape, source=source, threshold=threshold,
                                                 keep_holes=keep_holes, bleed_mm=0.0)
                    # The rings are large: the golden holds their JSON digest.
                    digest = golden.sha(json.dumps(traced.contours).encode())
                    golden.check(self, GROUP, f"artwork/{source}/{threshold}/holes={keep_holes}", digest)

    def test_preview_bytes_across_settings(self):
        from PIL import Image

        for threshold, high_pass, smoothing in ((128, False, 0.0), (90, True, 0.0), (160, False, 2.5)):
            png = sticker_trace.preview_png(self.sticker, None, threshold, high_pass, smoothing)
            # Hash decoded RGBA pixels and size so zlib version differences do not fail the test.
            img = Image.open(io.BytesIO(png))
            self.assertEqual(img.format, "PNG")
            self.assertEqual(img.mode, "RGBA")
            pixel_sha = golden.sha(f"{img.size[0]}x{img.size[1]}:".encode() + img.tobytes())
            golden.check(self, GROUP, f"preview/{threshold}/{high_pass}/{smoothing}", pixel_sha)


if __name__ == "__main__":
    unittest.main()
