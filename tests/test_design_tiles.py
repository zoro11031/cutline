"""Splitting a design across sheets: where the cuts and the print land, and the files saved."""

from dataclasses import replace
import json
import math
from pathlib import Path
import shutil
import tempfile
import unittest
import zipfile

from cutline import bundle, design_tiles, editor_model, job, regmarks, stencilcraft, sticker_print
from cutline.editor_model import Layer, Project, Registration, Shape

CAMEO = "Silhouette Cameo 4"
LETTER = design_tiles.Options(215.9, 279.4)
POPPLER = shutil.which("pdftoppm") and shutil.which("pdfinfo")


def poster(**changes):
    return Project(500, 400, (Shape("Rectangle", 20, 20, 440, 350, **changes),))


def cut_length(paths):
    return sum(path.length_mm() for path in paths)


def in_design(plan, sheet):
    """A sheet's paths moved back to where the design has them."""
    dx, dy = plan.offset(sheet)
    return [replace(path, points=tuple((x - dx, y - dy) for x, y in path.points)) for path in sheet.paths]


class TestPlan(unittest.TestCase):
    def test_every_cut_line_is_on_some_sheet_once_when_nothing_overlaps(self):
        project = Project(500, 400, (Shape("Ellipse", 20, 20, 440, 350), Shape("Rectangle", 150, 150, 30, 30)))
        plan = design_tiles.plan(project, replace(LETTER, overlap=0))
        self.assertGreater(len(plan.sheets), 1)
        self.assertAlmostEqual(cut_length(path for sheet in plan.sheets for path in sheet.paths),
                               cut_length(project.artwork().paths), places=6)
        ellipse = lambda x, y: math.hypot((x - 240) / 220, (y - 195) / 175)  # noqa: E731
        for sheet in plan.sheets:
            for path in in_design(plan, sheet):
                for x, y in path.points:
                    if path.shape == 0:
                        self.assertAlmostEqual(ellipse(x, y), 1, delta=0.001)

    def test_cuts_stay_clear_of_the_marks_the_cutter_reads(self):
        for registration in (None, Registration(10, 20, 1, regmarks.THREE), Registration(14, 9, 1, regmarks.THREE, (6, 8, 12, 14)),
                             Registration(10, 5, 1, regmarks.FOUR), Registration(0, 6, 1.5, regmarks.THREE, None, 6, regmarks.OUTER)):
            with self.subTest(registration=registration):
                plan = design_tiles.plan(replace(poster(), registration=registration), LETTER)
                self.assertEqual(plan.marks, (registration or plan.registration).on_page(215.9, 279.4))
                used = plan.content
                self.assertGreaterEqual(min(used.x, used.y, 215.9 - used.x2, 279.4 - used.y2), 5)
                self.assertFalse([zone for zone in (*plan.marks.corner_zones(), *plan.marks.bboxes()) if used.overlaps(zone)])
                for sheet in plan.sheets:
                    for path in sheet.paths:
                        for x, y in path.points:
                            self.assertTrue(used.x - 1e-6 <= x <= used.x2 + 1e-6 and used.y - 1e-6 <= y <= used.y2 + 1e-6)

    def test_the_overlap_is_on_both_sheets(self):
        line = Project(900, 200, (Shape("Line", 10, 100, 400, 0),))
        apart = design_tiles.plan(line, replace(LETTER, overlap=0))
        over = design_tiles.plan(line, replace(LETTER, overlap=12))
        self.assertAlmostEqual(cut_length(path for sheet in apart.sheets for path in sheet.paths), 400)
        self.assertAlmostEqual(cut_length(path for sheet in over.sheets for path in sheet.paths),
                               400 + 12 * (len(over.sheets) - 1))

    def test_sheets_with_nothing_on_them_are_left_out(self):
        corners = Project(700, 700, (Shape("Rectangle", 10, 10, 20, 20), Shape("Rectangle", 660, 660, 20, 20)))
        plan = design_tiles.plan(corners, LETTER)
        self.assertEqual([sheet.number for sheet in plan.sheets], [1, 2])
        self.assertGreater(plan.rows * plan.cols, 2)
        self.assertIn("empty left out", plan.summary())

    def test_a_sheet_inside_a_filled_shape_prints_and_one_inside_its_hole_does_not(self):
        ring = editor_model.compound_shape((((0, 0), (900, 0), (900, 900), (0, 900)),
                                            ((300, 300), (600, 300), (600, 600), (300, 600))))
        plan = design_tiles.plan(Project(1000, 1000, (replace(ring, fill="#336699"),)),
                                 design_tiles.Options(130, 150, overlap=0))
        places = {(sheet.row, sheet.col): sheet for sheet in plan.sheets}
        printed_only = [sheet for sheet in plan.sheets if not sheet.paths]
        self.assertTrue(printed_only)
        self.assertTrue(all(sheet.printed for sheet in plan.sheets))
        hole = [(row, col) for row in range(plan.rows) for col in range(plan.cols) if (row, col) not in places]
        self.assertTrue(hole)
        for row, col in hole:
            left, top = col * plan.content.w, row * plan.content.h
            self.assertTrue(left >= 300 and left + plan.content.w <= 600 and top >= 300 and top + plan.content.h <= 600)

    def test_artwork_on_a_hidden_layer_does_not_print(self):
        # The first shape names no layer, so it is on the first one.
        project = Project(500, 400, (Shape("Rectangle", 20, 20, 440, 350, fill="#cc2200"),
                                     Shape("Ellipse", 40, 40, 300, 300, fill="#0022cc", layer="Shown")),
                          layers=(Layer("First"), Layer("Shown")))
        self.assertEqual({number for sheet in design_tiles.plan(project, LETTER).sheets for number in sheet.printed}, {0, 1})
        hidden = replace(project, layers=(Layer("First", visible=False), Layer("Shown")))
        self.assertEqual({number for sheet in design_tiles.plan(hidden, LETTER).sheets for number in sheet.printed}, {1})
        self.assertEqual(sticker_print.export_readiness(hidden)[0], (hidden.shapes[1],))
        self.assertFalse(design_tiles.prints_anything(replace(hidden, shapes=hidden.shapes[:1])))

    def test_what_cannot_be_tiled_says_why(self):
        for project, options, reason in (
                (Project(500, 400), LETTER, "Set a shape to Cut"),
                (poster(), replace(LETTER, width=20), "sheet size"),
                (poster(), replace(LETTER, width=float("nan")), "sheet size"),
                (poster(), replace(LETTER, overlap=60), "overlap"),
                (poster(), replace(LETTER, registration=False, margin=100), "edge margin"),
                (replace(poster(), registration=Registration(80, 20, 1, regmarks.THREE)), replace(LETTER, width=170), "larger sheet"),
                (Project(1000, 1000, (Shape("Rectangle", 0, 0, 1000, 1000),)),
                 design_tiles.Options(80, 80, registration=False), "100 or fewer")):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                design_tiles.plan(project, options)

    def test_fewest_sheets_turns_the_sheet(self):
        wide = Project(300, 200, (Shape("Rectangle", 10, 10, 240, 150),))
        self.assertGreater(len(design_tiles.plan(wide, LETTER).sheets), 1)
        turned = design_tiles.fewest_sheets(wide, LETTER)
        self.assertEqual((turned.width, turned.height), (279.4, 215.9))
        self.assertEqual(len(design_tiles.plan(wide, turned).sheets), 1)


class TestFiles(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    def test_print_and_cut_file_sends_each_sheet_with_its_own_cuts(self):
        plan = design_tiles.plan(poster(), LETTER)
        path = design_tiles.export_print_and_cut(self.folder / "tiles.zip", plan, cutter=CAMEO)
        matched = bundle.load(path)
        self.assertEqual(len(matched.rows), len(plan.sheets))
        self.assertEqual(matched.marks(), plan.marks)
        for row, sheet in zip(matched.rows, plan.sheets):
            art = matched.artwork(row)
            self.assertAlmostEqual(cut_length(art.paths), cut_length(sheet.paths), places=2)
            built = job.build(cutter=CAMEO, imported=art, offset_mm=(0, 0), **matched.layout)
            self.assertFalse(built.blocked)
            self.assertFalse(built.liveness_failures)
        self.assertIn("(row 1, column 2)", matched.describe(matched.rows[1]))

    def test_a_sheet_that_only_prints_is_listed_and_refuses_to_cut(self):
        big = Project(900, 900, (Shape("Rectangle", 0, 0, 900, 900, fill="#336699"),))
        plan = design_tiles.plan(big, design_tiles.Options(304.8, 457.2))
        inner = next(sheet for sheet in plan.sheets if not sheet.paths)
        matched = bundle.load(design_tiles.export_print_and_cut(self.folder / "tiles.zip", plan, cutter=CAMEO))
        self.assertEqual(matched.rows[inner.number - 1]["frontPage"], inner.number)
        with self.assertRaisesRegex(bundle.BundleError, "nothing to cut"):
            matched.artwork(matched.rows[inner.number - 1])
        self.assertEqual(matched.first_cut, 0)

    def test_only_a_tiled_file_may_hold_several_design_sheets(self):
        plan = design_tiles.plan(poster(), LETTER)
        path = design_tiles.export_print_and_cut(self.folder / "tiles.zip", plan, cutter=CAMEO)
        with zipfile.ZipFile(path) as source:
            files = {name: source.read(name) for name in source.namelist()}
        data = json.loads(files["registration.json"])

        def written(change):
            changed = json.loads(json.dumps(data))
            change(changed)
            with zipfile.ZipFile(self.folder / "changed.zip", "w") as target:
                for name, content in files.items():
                    target.writestr(name, json.dumps(changed) if name == "registration.json" else content)
            return self.folder / "changed.zip"

        self.assertEqual(len(bundle.load(written(lambda _data: None)).rows), len(plan.sheets))
        for change in (lambda d: d.pop("tiles"), lambda d: d["sheets"][1].pop("tile"),
                       lambda d: d["sheets"][1].update(tile=[0, 1]), lambda d: [row.update(cards=0) for row in d["sheets"]]):
            with self.assertRaises(bundle.BundleError):
                bundle.load(written(change))

    @unittest.skipUnless(POPPLER, "requires Poppler")
    def test_every_page_prints_its_marks_and_its_part_of_the_artwork(self):
        # Two halves of different colors: each page must show the color the design has there.
        project = Project(500, 300, (Shape("Rectangle", 0, 0, 200, 280, fill="#cc2200", action="None"),
                                     Shape("Rectangle", 200, 0, 200, 280, fill="#0022cc", action="None"),
                                     Shape("Rectangle", 0, 0, 400, 280)))
        plan = design_tiles.plan(project, LETTER)
        matched = bundle.load(design_tiles.export_print_and_cut(self.folder / "tiles.zip", plan, cutter=CAMEO))
        self.assertGreater(len(plan.sheets), 2)
        for row, sheet in zip(matched.rows, plan.sheets):
            report, image = matched.measure(row, matched.marks(), 150)
            self.assertFalse(report.problems(215.9, 279.4), report.diagnosis())
            dx, dy = plan.offset(sheet)
            for across in (0.1, 0.5, 0.9):
                x, y = sheet.window.x + sheet.window.w * across, sheet.window.y + sheet.window.h / 2
                if abs(x - 200) < 1:
                    continue
                pixel = image.getpixel((round((x + dx) * 150 / 25.4), round((y + dy) * 150 / 25.4)))
                expected = (204, 34, 0) if x < 200 else (0, 34, 204)
                self.assertTrue(all(abs(a - b) < 12 for a, b in zip(pixel, expected)), (sheet.title(), x, pixel))
            # The margin outside the design's part is blank, so nothing prints near the marks.
            self.assertEqual(image.getpixel((image.width // 2, round((plan.content.y - 1) * 150 / 25.4))), (255, 255, 255))

    def test_a_failed_export_keeps_the_previous_file(self):
        target = self.folder / "tiles.zip"
        target.write_bytes(b"previous export")
        plan = design_tiles.plan(poster(), design_tiles.Options(600, 700))   # wider than a Cameo 4 cuts
        with self.assertRaisesRegex(ValueError, "sheet 1"):
            design_tiles.export_print_and_cut(target, plan, cutter=CAMEO)
        self.assertEqual(target.read_bytes(), b"previous export")

    def test_cut_files_open_as_designs_with_their_layers(self):
        layers = (Layer("Outline", material="Vinyl", overrides=(("force", 12),)), Layer("Folds"))
        project = Project(500, 400, (Shape("Rectangle", 20, 20, 440, 350, layer="Outline", holder=2),
                                     Shape("Ellipse", 30, 30, 20, 20, layer="Outline", fill="#ff0000"),
                                     Shape("Line", 20, 200, 440, 0, layer="Folds", action="Score")), layers=layers)
        plan = design_tiles.plan(project, replace(LETTER, registration=False, overlap=0))
        folder = design_tiles.export_cut_files(self.folder, "banner", plan, cutter=CAMEO)
        files = sorted(folder.iterdir())
        self.assertEqual(len(files), len(plan.sheets))
        opened = [editor_model.load_project(path) for path in files]
        self.assertEqual({(sheet.width, sheet.height) for sheet in opened}, {(215.9, 279.4)})
        self.assertAlmostEqual(cut_length(path for sheet in opened for path in sheet.artwork(editor_model.ALL_ACTIONS).paths),
                               cut_length(project.artwork(editor_model.ALL_ACTIONS).paths), places=3)
        self.assertEqual(opened[0].layers[0].overrides, (("force", 12),))
        self.assertIn("Ellipse", [shape.kind for shape in opened[0].shapes])
        self.assertEqual({(shape.action, shape.layer, shape.holder) for sheet in opened for shape in sheet.shapes},
                         {("Cut", "Outline", 2), ("Cut", "Outline", None), ("Score", "Folds", None)})
        self.assertFalse(any(sticker_print.prints(shape) for sheet in opened for shape in sheet.shapes))
        # A second export goes beside the first.
        again = design_tiles.export_cut_files(self.folder, "banner", plan, cutter=CAMEO)
        self.assertNotEqual(again, folder)
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), sorted((folder.name, again.name)))

    def test_kiss_cut_lines_stay_kiss_cut_on_every_sheet(self):
        design = json.loads((Path(__file__).parent / "fixtures" / "stencilcraft" / "stencil-frame.stencilcraft").read_text())
        design["operations"][0].update(kind="kiss-cut", settings={"force": 7})
        with tempfile.TemporaryDirectory() as scratch:
            source = Path(scratch) / "kiss.stencilcraft"
            source.write_text(json.dumps(design))
            project, _notes = stencilcraft.to_project(source)
        small = replace(LETTER, width=80, height=80, registration=False)
        plan = design_tiles.plan(project, small)
        self.assertGreater(len(plan.sheets), 1)
        for sheet in plan.sheets:
            saved, _notes = stencilcraft.document(design_tiles.sheet_project(plan, sheet))
            self.assertEqual([(op["kind"], op["settings"]) for op in saved["operations"]], [("kiss-cut", {"force": 7})])
        self.assertFalse(any("kiss cut" in note for note in plan.notes), plan.notes)
        marked = design_tiles.plan(project, LETTER)
        self.assertTrue(any("kiss cut" in note for note in marked.notes), "a Print & Cut file cannot hold it")

    def test_sketch_fill_lines_are_split_once_and_kept_on_whole_objects(self):
        project = Project(500, 400, (Shape("Rectangle", 20, 20, 440, 350, sketch=(10, 45, False, False)),
                                     Shape("Ellipse", 40, 40, 50, 50, sketch=(5, 0, True, True))))
        plan = design_tiles.plan(project, replace(LETTER, registration=False, overlap=0))
        sheets = [design_tiles.sheet_project(plan, sheet) for sheet in plan.sheets]
        self.assertAlmostEqual(cut_length(path for sheet in sheets for path in sheet.artwork().paths),
                               cut_length(project.artwork().paths), places=3)
        self.assertIn((5, 0, True, True), [shape.sketch for shape in sheets[0].shapes])

    def test_a_cut_edge_layer_keeps_its_welded_outline_across_sheets(self):
        project = Project(500, 400, (Shape("Rectangle", 20, 20, 300, 200, layer="Edge", holder=1),
                                     Shape("Rectangle", 200, 100, 250, 250, layer="Edge", holder=1)),
                          layers=(Layer("Edge", cut_edge=True),))
        plan = design_tiles.plan(project, replace(LETTER, registration=False, overlap=0))
        sheets = [design_tiles.sheet_project(plan, sheet) for sheet in plan.sheets]
        self.assertAlmostEqual(cut_length(path for sheet in sheets for path in sheet.artwork().paths),
                               cut_length(project.artwork().paths), places=3)
        self.assertTrue(all(shape.holder == 1 and shape.layer == "Edge" for sheet in sheets for shape in sheet.shapes))

    def test_a_welded_edge_keeps_the_cut_its_objects_share(self):
        kiss = Shape("Rectangle", 20, 20, 300, 200, layer="Edge", extra='{"id":1,"kind":"kiss-cut"}')
        operations = json.dumps({"operations": [{"id": 1, "kind": "kiss-cut", "members": [1, 2], "settings": {"force": 7}},
                                                {"id": 2, "kind": "kiss-cut", "members": [3], "settings": {"force": 9}}]})
        for other, kind, noted in (('{"id":2,"kind":"kiss-cut"}', "kiss-cut", False), ("", "cut", True),
                                   ('{"id":3,"kind":"kiss-cut"}', "cut", True)):
            project = Project(500, 400, (kiss, Shape("Rectangle", 200, 100, 250, 250, layer="Edge", extra=other)),
                              layers=(Layer("Edge", cut_edge=True),), extra=operations)
            plan = design_tiles.plan(project, replace(LETTER, registration=False))
            with self.subTest(other):
                self.assertEqual(any("joins different StencilCraft cuts" in note for note in plan.notes), noted)
                for sheet in plan.sheets:
                    saved, _notes = stencilcraft.document(design_tiles.sheet_project(plan, sheet))
                    self.assertEqual([op["kind"] for op in saved["operations"]], [kind])
                    if kind == "kiss-cut":
                        self.assertEqual(saved["operations"][0]["settings"], {"force": 7})


class TestWindowedPrint(unittest.TestCase):
    def test_a_part_of_a_fill_matches_the_whole(self):
        from PIL import Image, ImageChops
        import base64
        import io
        tile = Image.new("RGB", (8, 8), "#ffcc00")
        tile.paste("#003366", (0, 0, 4, 4))
        encoded = io.BytesIO()
        tile.save(encoded, "PNG")
        pattern = (base64.b64encode(encoded.getvalue()).decode(), 7.0)
        window = design_tiles.Rect(31.3, 22.7, 20, 15)
        for changes in (dict(fill="#cc2200"), dict(fill="#cc2200", gradient=("#0022cc", 30)), dict(pattern=pattern)):
            with self.subTest(changes=tuple(changes)):
                shape = Shape("Ellipse", 10, 10, 60, 40, rotation=20, **changes)
                whole = design_tiles._cropped(sticker_print.stamp_fill(shape), window)
                part = design_tiles._cropped(sticker_print.stamp_fill(shape, window), window)
                self.assertEqual(whole[1:], part[1:])
                difference = ImageChops.difference(whole[0], part[0]).getextrema()
                self.assertLessEqual(max(high for _low, high in difference), 2)

    def test_a_part_of_a_placed_image_matches_the_whole_with_its_bleed(self):
        from PIL import Image, ImageChops, ImageDraw
        from cutline import sticker_trace
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, "art.png")
            image = Image.new("RGBA", (160, 120))
            draw = ImageDraw.Draw(image)
            draw.ellipse((10, 10, 150, 110), fill="#a52664")
            draw.rectangle((60, 20, 100, 100), fill="#134ea2")
            image.save(source)
            shape = sticker_trace.place(source, 215.9, 279.4)
        shape = replace(shape, x=20, y=20, width=80, height=60, rotation=10)
        shape = sticker_trace.trace(shape, source="Automatic", threshold=128, keep_holes=True, bleed_mm=1.5)
        window = design_tiles.Rect(15, 30, 40, 25)   # crosses the outline, its bleed and both colors
        whole = design_tiles._cropped(sticker_print.stamp(shape), window)
        part = design_tiles._cropped(sticker_print.stamp(shape, window), window)
        self.assertTrue(all(math.isclose(a, b) for a, b in zip(whole[1:], part[1:])))
        difference = ImageChops.difference(whole[0].getchannel("A"), part[0].getchannel("A"))
        # Single pixels on a slanted edge can round the other way; a narrower bleed would be a whole strip.
        self.assertLess(sum(difference.histogram()[1:]), 0.0002 * difference.width * difference.height)
        colors = ImageChops.difference(whole[0].convert("RGB"), part[0].convert("RGB")).convert("L")
        self.assertLess(sum(colors.histogram()[9:]), 0.002 * colors.width * colors.height)


if __name__ == "__main__":
    unittest.main()
