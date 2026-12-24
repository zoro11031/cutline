from dataclasses import replace
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from unittest import mock

from cutline import bundle, editor_model, job, regmarks, sheet, sticker_print, sticker_trace


def make_image(path):
    from PIL import Image, ImageDraw

    image = Image.new('RGBA', (140, 100))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((10, 12, 101, 88), radius=10, fill='#a52664')
    draw.ellipse((36, 30, 70, 65), fill=(0, 0, 0, 0))
    draw.rectangle((115, 46, 135, 62), fill='#134ea2')
    image.save(path)


def trace_fixture(path, keep_holes=True, bleed=1.5):
    shape = sticker_trace.place(path, 215.9, 279.4)
    shape = replace(shape, x=50, y=72, width=70, height=50)
    return sticker_trace.trace(shape, source='Automatic', threshold=128, keep_holes=keep_holes, bleed_mm=bleed)


class TestStickerPrint(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.image = self.folder / 'art.png'
        make_image(self.image)

    def test_trace_separates_components_and_optionally_keeps_holes(self):
        complete = trace_fixture(self.image)
        outlines = trace_fixture(self.image, keep_holes=False)
        self.assertEqual(len(complete.paths()), 3)
        self.assertEqual(len(outlines.paths()), 2)
        self.assertEqual(complete.frame().points, outlines.frame().points)
        path = self.folder / 'portable.scc-template'
        project = editor_model.Project(215.9, 279.4, (complete,))
        editor_model.save_project(path, project)
        self.image.unlink()
        self.assertEqual(editor_model.load_project(path), project)
        self.assertEqual(editor_model.load_project(path).shapes[0].sticker.image().size, (140, 100))

    def test_trace_opaque_light_and_dark_sources_and_reports_no_match(self):
        from PIL import Image, ImageDraw

        im = Image.new('RGB', (24, 24), '#eeeeee')
        ImageDraw.Draw(im).rectangle((8, 8, 15, 15), fill='#111111')
        im.save(self.image)
        source = sticker_trace.place(self.image, 215.9, 279.4)
        dark = sticker_trace.trace(source, source='Dark artwork', threshold=128, keep_holes=True, bleed_mm=0)
        light = sticker_trace.trace(source, source='Light artwork', threshold=128, keep_holes=True, bleed_mm=0)
        self.assertEqual(len(dark.paths()), 1)
        self.assertEqual(len(light.paths()), 2)
        with self.assertRaisesRegex(ValueError, 'No artwork matches'):
            sticker_trace.trace(source, source='Dark artwork', threshold=253, keep_holes=False, bleed_mm=0)

    def test_separate_insets_travel_in_the_print_and_cut_file(self):
        project = editor_model.Project(215.9, 279.4, (trace_fixture(self.image),),
                                       editor_model.Registration(10, 20, 1, regmarks.THREE, (6, 8, 12, 14)))
        archive = sticker_print.export(self.folder / 'insets.zip', project, cutter='Silhouette Cameo 4')
        matched = bundle.load(archive)
        self.assertEqual(matched.layout['mark_insets_mm'], (6, 8, 12, 14))
        plan = job.build(cutter='Silhouette Cameo 4', imported=matched.artwork(matched.row()), **matched.layout)
        self.assertEqual(plan.marks.origin_mm, (6, 8))
        self.assertEqual(matched.marks(), plan.marks, "Check PDF Marks measures the marks the job cuts from")
        plain = sticker_print.export(self.folder / 'plain.zip', replace(project, registration=None),
                                     cutter='Silhouette Cameo 4')
        self.assertIsNone(bundle.load(plain).layout['mark_insets_mm'])
        with zipfile.ZipFile(archive) as source:
            manifest = json.loads(source.read('registration.json'))
        self.assertEqual(manifest['version'], 2, "a release that reads only one inset refuses the file")

    @unittest.skipUnless(shutil.which('pdftoppm') and shutil.which('pdfinfo'), 'requires Poppler')
    def test_pdf_size_registration_bleed_and_cut_paths_round_trip(self):
        sticker = trace_fixture(self.image)
        project = editor_model.Project(215.9, 279.4, (sticker,))
        archive = sticker_print.export(self.folder / 'stickers.zip', project, cutter='Silhouette Cameo 4')
        matched = bundle.load(archive)
        row = matched.row()
        self.assertEqual(matched.mat_size, (215.9, 279.4))
        pdf = matched.save_print_pdf(self.folder / 'print.pdf')
        description = subprocess.check_output(['pdfinfo', str(pdf)], text=True)
        self.assertRegex(description, r'Page size:\s+612 x 792 pts')
        report, image = matched.measure(row, matched.marks(), 300)
        self.assertFalse(report.problems(215.9, 279.4), report.diagnosis())
        self.assertEqual(image.size, (2550, 3300))

        def rgb(x, y):
            return image.getpixel((round(x * 300 / 25.4), round(y * 300 / 25.4)))

        # The left trim edge is x=55. Printed bleed extends outside it.
        self.assertLess(rgb(54.4, 96)[1], 75)
        self.assertEqual(rgb(52.5, 96), (255, 255, 255))
        self.assertEqual(rgb(77, 95), (255, 255, 255))  # hole stays clear
        art = matched.artwork(row)
        for expected, actual in zip(project.artwork().paths, art.paths, strict=True):
            self.assertTrue(actual.closed)
            for a, b in zip(expected.points, actual.points, strict=True):
                for first, second in zip(a, b):
                    self.assertAlmostEqual(first, second, delta=0.0001)
        plan = job.build(imported=art, offset_mm=(0, 0), **matched.layout)
        self.assertFalse(plan.blocked)
        self.assertFalse(plan.liveness_failures)

    def test_export_refuses_to_overwrite_archive_if_print_covers_a_mark(self):
        active = trace_fixture(self.image)
        print_only = replace(active, x=7, y=7, width=28, height=22, contours=(), action='None')
        project = editor_model.Project(215.9, 279.4, (active, print_only))
        target = self.folder / 'keep.zip'
        target.write_bytes(b'previous export')
        with self.assertRaisesRegex(ValueError, 'registration marks'):
            sticker_print.export(target, project, cutter='Silhouette Cameo 4')
        self.assertEqual(target.read_bytes(), b'previous export')
        sane = replace(project, shapes=(active, replace(print_only, x=100, y=170)))
        self.assertIsInstance(sticker_print.export(target, sane, cutter='Silhouette Cameo 4'), Path)
        matched = bundle.load(target)
        self.assertEqual(len(matched.artwork(matched.row()).paths), 3)

    @unittest.skipUnless(shutil.which('pdftoppm') and shutil.which('pdfinfo'), 'requires Poppler')
    def test_scm_preview_rotates_a_sideways_pdf_to_the_registered_page(self):
        shape = trace_fixture(self.image)
        project = editor_model.Project(215.9, 279.4, (shape,))
        archive = sticker_print.export(self.folder / 'page.zip', project, cutter='Silhouette Cameo 4')
        matched = bundle.load(archive)
        marks = matched.marks()
        _, portrait = matched.measure(matched.row(), marks, 150)
        sideways = self.folder / 'sideways.pdf'
        portrait.rotate(90, expand=True).save(sideways, 'PDF', resolution=150)
        original, _ = sheet.measure_preview(sideways, marks, dpi=150)
        self.assertTrue(original.problems(215.9, 279.4))
        turned, preview = sheet.measure_preview(sideways, marks, dpi=150, orient_scm=True)
        self.assertEqual(turned.preview_rotation, 270)
        self.assertEqual(preview.size, portrait.size)
        self.assertFalse(turned.problems(215.9, 279.4), turned.diagnosis())

    def test_print_area_checks_actual_ink_and_rejects_off_sheet(self):
        marks = regmarks.marks(215.9, 279.4)
        shape = trace_fixture(self.image, bleed=0)
        safe = sticker_print.stamp(replace(shape, x=-2, y=50))
        self.assertIsNone(sticker_print.check_print_area('art.png', safe, marks))
        outside = sticker_print.stamp(replace(shape, x=-8, y=50))
        with self.assertRaisesRegex(ValueError, 'off the page'):
            sticker_print.check_print_area('art.png', outside, marks)


class TestPlaceImageFormats(unittest.TestCase):
    def test_studio_raster_formats_place_and_animations_are_refused(self):
        from PIL import Image
        from cutline import design_tools, sticker_assets

        with tempfile.TemporaryDirectory() as folder:
            for suffix in (".bmp", ".tif", ".gif"):
                with self.subTest(suffix=suffix):
                    path = Path(folder, f"art{suffix}")
                    Image.new("RGB", (60, 40), "#a52664").save(path)
                    sticker, (width, height) = sticker_assets.load(path)
                    self.assertAlmostEqual(width / height, 1.5)
                    self.assertEqual(sticker.image().size, (60, 40))
                    self.assertIn(suffix, design_tools.IMAGE_SUFFIXES)
                    self.assertEqual(design_tools.sort_drop([path]).images, (path,))
            animated = Path(folder, "spin.gif")
            frames = [Image.new("RGB", (20, 20), color) for color in ("red", "blue")]
            frames[0].save(animated, save_all=True, append_images=frames[1:])
            with self.assertRaisesRegex(ValueError, "still"):
                sticker_assets.load(animated)
        self.assertIn("*.TIFF", sticker_assets.file_patterns())

    def test_exif_orientation_turns_the_placed_image(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        from PIL import Image
        from cutline import sticker_assets

        with tempfile.TemporaryDirectory() as folder:
            for orientation, size in ((1, (60, 40)), (6, (40, 60))):
                with self.subTest(orientation=orientation):
                    path = Path(folder, f"turn{orientation}.jpg")
                    exif = Image.Exif()
                    exif[0x0112] = orientation
                    Image.new("RGB", (60, 40), "#a52664").save(path, exif=exif.tobytes())
                    sticker, _ = sticker_assets.load(path)
                    self.assertEqual(sticker.image().size, size)


class TestImageEffects(unittest.TestCase):
    def sticker(self):
        from PIL import Image
        from cutline import sticker_assets
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "art.png")
            Image.new("RGBA", (20, 10), (100, 50, 200, 128)).save(path)
            return sticker_assets.load(path)[0]

    def test_effects_change_what_is_shown_not_what_is_traced(self):
        sticker = self.sticker()
        bright = replace(sticker, brightness=50)
        bright.validate()
        self.assertEqual(bright.image().getpixel((0, 0)), (100, 50, 200, 128), "tracing reads the original")
        r, g, b, a = bright.shown_image().getpixel((0, 0))
        self.assertGreater(r, 100)
        self.assertEqual(a, 128, "transparency is kept")
        gray = replace(sticker, saturation=-100).shown_image().getpixel((0, 0))
        self.assertEqual(gray[0], gray[1])
        turned = replace(sticker, hue=180).shown_image().getpixel((0, 0))
        self.assertNotEqual(turned[:3], (100, 50, 200))
        self.assertEqual(sticker.shown_image().getpixel((0, 0)), (100, 50, 200, 128))
        for bad in ({"brightness": 101}, {"hue": 181}, {"contrast": 1.5}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                replace(sticker, **bad).validate()

    def test_effects_are_printed_and_shown(self):
        sticker = self.sticker()
        plain = editor_model.Shape("Sticker", 10, 10, 20, 10, sticker=sticker)
        bright = replace(plain, sticker=replace(sticker, brightness=60))
        printed = [sticker_print.stamp(shape)[0] for shape in (plain, bright)]
        center = tuple(size // 2 for size in printed[0].size)
        self.assertGreater(printed[1].getpixel(center)[0], printed[0].getpixel(center)[0])
        self.assertNotEqual(bright.sticker.png_bytes(), plain.sticker.png_bytes(), "the canvas shows the effect")

    def test_effects_save_as_version_8_and_older_files_stay_older(self):
        sticker = self.sticker()
        plain = editor_model.Shape("Sticker", 10, 10, 20, 10, sticker=sticker)
        project = editor_model.Project(100, 100, (plain,))
        document = editor_model.project_document(project)
        self.assertEqual(document["version"], 4)
        self.assertNotIn("brightness", document["objects"][0]["sticker"])
        adjusted = editor_model.Project(100, 100, (replace(plain, sticker=replace(sticker, contrast=20, hue=-30)),))
        self.assertEqual(editor_model.project_document(adjusted)["version"], 8)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "d.scc-template")
            editor_model.save_project(path, adjusted)
            self.assertEqual(editor_model.load_project(path).shapes[0].sticker.effects, (0, 20, 0, -30))


class TestFilledShapesPrint(unittest.TestCase):
    """Studio prints a shape's fill: Print & Cut works for ordinary shapes too."""

    def test_a_fill_stamps_its_color_and_leaves_holes_empty(self):
        ring = editor_model.compound_shape((((20, 20), (60, 20), (60, 60), (20, 60)),
                                            ((30, 30), (50, 30), (50, 50), (30, 50))))
        shape = replace(ring, fill="#d0202e")
        self.assertTrue(sticker_print.prints(shape))
        self.assertFalse(sticker_print.prints(replace(shape, fill="")))
        self.assertFalse(sticker_print.prints(editor_model.Shape("Line", 10, 10, 20, 0, fill="#000000")))
        pixels, x, y, scale = sticker_print.stamp_fill(shape)
        inside = (round((25 - x) * scale), round((40 - y) * scale))
        hole = (round((40 - x) * scale), round((40 - y) * scale))
        self.assertEqual(pixels.getpixel(inside), (0xd0, 0x20, 0x2e, 255))
        self.assertEqual(pixels.getpixel(hole)[3], 0)

    def test_readiness_names_what_is_missing(self):
        page = (215.9, 279.4)
        empty = editor_model.Project(*page, (editor_model.Shape("Rectangle", 50, 50, 30, 30),))
        self.assertIn("fill a shape", sticker_print.export_readiness(empty)[2])
        unfilled_cut = editor_model.Project(*page, (editor_model.Shape("Rectangle", 50, 50, 30, 30, fill="#2a6",
                                                                        action="None"),))
        self.assertIn("to Cut", sticker_print.export_readiness(unfilled_cut)[2])
        ready = editor_model.Project(*page, (editor_model.Shape("Rectangle", 50, 50, 30, 30, fill="#22aa66"),))
        printed, trace, requirement = sticker_print.export_readiness(ready)
        self.assertEqual((len(printed), trace, requirement), (1, None, ""))

    def test_a_design_without_images_exports_its_fills(self):
        shapes = (editor_model.Shape("Rectangle", 50, 60, 40, 30, fill="#22aa66"),
                  editor_model.Shape("Ellipse", 110, 60, 30, 30, fill="#d0202e"))
        project = editor_model.Project(215.9, 279.4, shapes)
        written = []

        def capture(path, pages):
            for _marks, images in pages:
                written.extend(images)
            Path(path).write_bytes(b"%PDF-1.4 stub")

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(sticker_print.sticker_pdf, "write_pages", side_effect=capture), \
                mock.patch.object(sticker_print.bundle, "load"):
            sticker_print.export(Path(folder, "fills.zip"), project, cutter="Silhouette Cameo 4")
        self.assertEqual(len(written), 2, "both fills print, in stacking order")
        first = written[0][0]
        self.assertEqual(first.getpixel((first.width // 2, first.height // 2))[:3], (0x22, 0xaa, 0x66))


    @unittest.skipUnless(shutil.which("pdftoppm"), "requires Poppler")
    def test_a_real_export_of_fills_loads_and_prints_where_the_shape_is(self):
        from PIL import Image
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape("Rectangle", 60, 80, 40, 30, fill="#22aa66"),))
        with tempfile.TemporaryDirectory() as folder:
            archive = sticker_print.export(Path(folder, "fills.zip"), project, cutter="Silhouette Cameo 4")
            matched = bundle.load(archive)
            self.assertEqual(len(matched.artwork(matched.row()).paths), 1)
            with zipfile.ZipFile(archive) as zipped:
                Path(folder, "print.pdf").write_bytes(zipped.read("print.pdf"))
            subprocess.run(["pdftoppm", "-r", "50", "-png", "-singlefile", str(Path(folder, "print.pdf")),
                            str(Path(folder, "page"))], check=True)
            page = Image.open(Path(folder, "page.png")).convert("RGB")
            dots = 50 / 25.4
            for got, wanted in zip(page.getpixel((round(80 * dots), round(95 * dots))), (0x22, 0xaa, 0x66)):
                self.assertAlmostEqual(got, wanted, delta=2)
            self.assertEqual(page.getpixel((round(30 * dots), round(150 * dots))), (255, 255, 255))


class TestShadow(unittest.TestCase):
    def test_a_shadow_prints_offset_under_its_object_in_its_color(self):
        shape = editor_model.Shape("Rectangle", 50, 60, 40, 30, fill="#22aa66", shadow=(2.0, 3.0, "#000000", 50))
        written = []

        def capture(path, pages):
            for _marks, images in pages:
                written.extend(images)
            Path(path).write_bytes(b"%PDF-1.4 stub")

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(sticker_print.sticker_pdf, "write_pages", side_effect=capture), \
                mock.patch.object(sticker_print.bundle, "load"):
            sticker_print.export(Path(folder, "s.zip"), editor_model.Project(215.9, 279.4, (shape,)),
                                 cutter="Silhouette Cameo 4")
        (shade, sx, sy, _), (fill, fx, fy, _) = written
        self.assertAlmostEqual(sx - fx, 2.0)
        self.assertAlmostEqual(sy - fy, 3.0)
        center = (shade.width // 2, shade.height // 2)
        self.assertEqual(shade.getpixel(center), (0, 0, 0, 128))

    def test_shadows_save_as_version_9_and_are_checked_on_load(self):
        shape = editor_model.Shape("Rectangle", 50, 60, 40, 30, shadow=editor_model.SHADOW_DEFAULT)
        project = editor_model.Project(215.9, 279.4, (shape,))
        self.assertEqual(editor_model.project_document(project)["version"], 9)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "s.scc-template")
            editor_model.save_project(path, project)
            self.assertEqual(editor_model.load_project(path).shapes[0].shadow, editor_model.SHADOW_DEFAULT)
        self.assertFalse(editor_model.valid_shadow((60, 0, "#000000", 50)))
        self.assertFalse(editor_model.valid_shadow((1, 1, "black", 50)))
        self.assertFalse(editor_model.valid_shadow((1, 1, "#000000", 0)))


class TestGradientAndPatternFills(unittest.TestCase):
    def tile(self):
        from PIL import Image
        import base64, io
        image = Image.new("RGBA", (10, 10), (200, 30, 40, 255))
        data = io.BytesIO()
        image.save(data, "PNG")
        return base64.b64encode(data.getvalue()).decode("ascii")

    def test_a_gradient_prints_from_the_fill_to_its_end_color(self):
        shape = editor_model.Shape("Rectangle", 10, 10, 40, 20, fill="#000000", gradient=("#ffffff", 0))
        pixels, *_ = sticker_print.stamp_fill(shape)
        row = pixels.height // 2
        left, middle, right = (pixels.getpixel((x, row))[0] for x in (4, pixels.width // 2, pixels.width - 5))
        self.assertLess(left, 10)
        self.assertAlmostEqual(middle, 127, delta=4)
        self.assertGreater(right, 245)

    def test_a_pattern_prints_its_image_and_saves_as_version_10(self):
        shape = editor_model.Shape("Rectangle", 10, 10, 40, 20, pattern=(self.tile(), 5.0))
        self.assertTrue(sticker_print.prints(shape), "a pattern prints without a fill color")
        pixels, *_ = sticker_print.stamp_fill(shape)
        self.assertEqual(pixels.getpixel((pixels.width // 2, pixels.height // 2)), (200, 30, 40, 255))
        project = editor_model.Project(100, 100, (shape, editor_model.Shape("Ellipse", fill="#000000",
                                                                            gradient=("#ff0000", 30))))
        self.assertEqual(editor_model.project_document(project)["version"], 10)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "f.scc-template")
            editor_model.save_project(path, project)
            loaded = editor_model.load_project(path)
        self.assertEqual(loaded.shapes[0].pattern, shape.pattern)
        self.assertEqual(loaded.shapes[1].gradient, ("#ff0000", 30))
        self.assertFalse(editor_model.valid_pattern(("not an image", 5)))
        self.assertFalse(editor_model.valid_gradient(("#ff0000", 400)))
