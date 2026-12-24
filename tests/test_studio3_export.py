"""A Design project exported as a .studio3 document: geometry kept, styles mapped, gaps refused by name."""

import base64
import io
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cutline import cli, editor_model as em, importer, studio3_document, studio3_export as export, studio3_paths
from cutline.sticker_assets import Sticker


def project(*shapes, **changes):
    return em.Project(279.4, 215.9, shapes, **changes)


def box(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def read_back(data):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "x.studio3")
        path.write_bytes(data)
        return importer.load(path).paths


class TestWhatStudioCuts(unittest.TestCase):
    """Studio cuts an outline only when Send would."""

    def cuts(self, design):
        with mock.patch.object(studio3_document, "write_document", wraps=studio3_document.write_document) as write:
            _, notes = export.document(design)
        return [(style.line_rgba, style.cut) for style in write.call_args.kwargs["styles"]], notes

    def test_an_outline_a_sketch_fill_leaves_out_is_not_cut(self):
        for sketch in ((2.0, 45, False, False), ("stipple", 20, 0.8, False)):
            with self.subTest(sketch=sketch):
                alone, _ = self.cuts(project(em.Shape("Rectangle", 20, 20, 30, 30, sketch=sketch)))
                self.assertEqual([cut for _, cut in alone], [False])
        kept, _ = self.cuts(project(em.Shape("Rectangle", 20, 20, 30, 30, sketch=(2.0, 45, False, True))))
        self.assertEqual([cut for _, cut in kept], [True])

    def test_an_object_with_no_layer_follows_the_first_one(self):
        design = project(em.Shape("Rectangle", 20, 20, 30, 30), layers=(em.Layer("Base", cut=False), em.Layer("Top")))
        self.assertEqual(design.artwork(em.ALL_ACTIONS).paths, ())
        self.assertEqual([cut for _, cut in self.cuts(design)[0]], [False])

    def test_a_rhinestone_template_exports_with_only_its_holes_cut(self):
        from cutline import rhinestone
        shapes, _ = rhinestone.add_stones((em.Shape("Rectangle", 20, 20, 30, 30),), (0,), rhinestone.Settings())
        (source, source_cut), (holes, holes_cut) = self.cuts(project(*shapes))[0]
        self.assertEqual((source_cut, holes_cut), (False, True))
        self.assertNotEqual(source, holes, "Studio keeps one cut setting per line color")

    def test_a_package_leaves_out_a_studio3_that_older_releases_would_cut_whole(self):
        from cutline import presets, twomf
        material = presets.get(presets.STARTING_NAME, "Silhouette Cameo 4")
        square = em.Shape("Rectangle", 20, 20, 30, 30)
        for shape, packed in ((square, True), (em.replace(square, action="None"), False),
                              (em.replace(square, sketch=(2.0, 45, False, False)), False)):
            with self.subTest(shape=shape):
                studio3, *_ = twomf.from_send(project(square, em.replace(shape, x=80)), None, "simple", {}, material,
                                              "Silhouette Cameo 4")
                self.assertEqual(studio3 is not None, packed)


class TestGeometry(unittest.TestCase):
    def test_adding_a_suffix_never_overwrites_another_document(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, "drawing.studio3")
            target.write_bytes(b"original")
            with self.assertRaisesRegex(export.ExportError, "already exists"):
                export.save(target.with_suffix(""), b"changed")
            self.assertEqual(target.read_bytes(), b"original")

    def test_paths_keep_their_curves_through_rotation_and_flips(self):
        shape = em.Shape("Path", 100, 30, 50, 40, rotation=25, flip_x=True, points=((0, 0), (1, 0), (1, 1)),
                         handles=(((0, 0), (0.3, -0.2), True), (), ((1.2, 0.8), (0.8, 1.2), True)))
        outline, = export.outlines(shape)
        place = export._placer(shape)
        first = outline.vertices[0]
        tip = (first.point[0] + first.outgoing[0], first.point[1] + first.outgoing[1])
        self.assertAlmostEqual(math.dist(tip, place((0.3, -0.2))), 0, places=9)
        self.assertIsNone(outline.vertices[1].incoming)
        data, _ = export.document(project(shape))
        got, = read_back(data)
        for a, b in zip(box(got.points), box(shape.paths()[0].points)):
            self.assertAlmostEqual(a, b, delta=0.01)

    def test_an_ellipse_is_four_curves_on_its_outline(self):
        shape = em.Shape("Ellipse", 20, 20, 40, 30, rotation=30)
        outline, = export.outlines(shape)
        self.assertEqual(len(outline.vertices), 4)
        self.assertTrue(all(v.incoming and v.outgoing for v in outline.vertices))
        got, = read_back(export.document(project(shape))[0])
        for a, b in zip(box(got.points), box(shape.paths()[0].points)):
            self.assertAlmostEqual(a, b, delta=0.01)

    def test_other_objects_go_as_their_cut_outlines(self):
        shapes = (em.Shape("Rounded rectangle", 30, 30, 40, 40, radius=5),
                  em.Shape("Rectangle", 120, 30, 30, 20, rotation=45))
        page, written = studio3_document.read_document(export.document(project(*shapes))[0])
        self.assertEqual(len(written), 2)
        for outline, shape in zip(written, shapes):
            self.assertEqual(len(outline[0].vertices), len(shape.paths()[0].points))


class TestStyles(unittest.TestCase):
    def test_colors_width_fill_and_cut_map_to_studio_styles(self):
        shapes = (em.Shape("Rectangle", 20, 20, 30, 30, stroke="#ff0000", line_width_mm=0.5),
                  em.Shape("Rectangle", 80, 20, 30, 30, stroke="#0000ff", fill="#00ff00", action="None"))
        with mock.patch.object(studio3_document, "write_document", wraps=studio3_document.write_document) as write:
            export.document(project(*shapes))
        written = [write.call_args.kwargs["styles"]]
        red, blue = written[0]
        self.assertEqual((red.line_rgba, red.line_width_mm, red.fill_rgba, red.cut), ((1, 0, 0, 1), 0.5, None, True))
        self.assertEqual((blue.line_rgba, blue.fill_rgba, blue.cut), ((0, 0, 1, 1), (0, 1, 0, 1), False))

    def styles(self, *shapes, **changes):
        with mock.patch.object(studio3_document, "write_document", wraps=studio3_document.write_document) as write:
            _, notes = export.document(project(*shapes, **changes))
        return write.call_args.kwargs["styles"], notes

    def test_score_lines_keep_a_color_of_their_own(self):
        styles, notes = self.styles(em.Shape("Rectangle", 20, 20, 30, 30),
                                    em.Shape("Rectangle", 80, 20, 30, 30, stroke="#123456", action="Score"))
        self.assertEqual((export._rgba("#123456", None), False), (styles[1].line_rgba, styles[1].cut))
        self.assertTrue(any("#123456" in note and "scoring action" in note for note in notes))

    def test_a_shared_color_is_replaced_by_one_nothing_uses(self):
        shapes = [em.Shape("Rectangle", 20, 20, 30, 30, stroke=color)
                  for color in ("", "#00ff00", export.SCORE_COLORS[0])]
        shapes += [em.Shape("Rectangle", 80, 20, 30, 30, stroke=color, action="Score")
                   for color in ("", "#00ff00", export.SCORE_COLORS[1], "")]
        styles, notes = self.styles(*shapes)
        colors = [style.line_rgba for style in styles]
        self.assertEqual(colors[5], export._rgba(export.SCORE_COLORS[1], None), "its own color is kept")
        self.assertEqual(colors[3], colors[6], "lines of one color stay one row in Studio's Send")
        self.assertEqual(len(set(colors)), 6)
        self.assertEqual([style.cut for style in styles], [True] * 3 + [False] * 4)
        self.assertEqual(sum("Score lines" in note for note in notes), 1)

    def test_every_listed_color_taken_still_finds_one(self):
        taken = [em.Shape("Rectangle", 20, 20, 30, 30, stroke=color) for color in ("", *export.SCORE_COLORS)]
        colors = export.score_colors([em.Shape("Rectangle", 80, 20, 30, 30, action="Score")], taken)
        self.assertNotIn(colors["#000000"], {shape.stroke or "#000000" for shape in taken})

    def test_a_score_line_on_a_no_cut_layer_is_only_drawn(self):
        styles, notes = self.styles(em.Shape("Rectangle", 20, 20, 30, 30, action="Score", layer="Print"),
                                    layers=(em.Layer("Print", cut=False),))
        self.assertEqual((styles[0].line_rgba, styles[0].cut), ((0, 0, 0, 1), False))
        self.assertFalse(any("Score" in note for note in notes))

    def test_score_lines_stay_out_of_the_cut_data(self):
        cut = em.Shape("Rectangle", 20, 20, 30, 30)
        score = em.Shape("Rectangle", 80, 20, 30, 30, action="Score")
        both, alone = (studio3_document._sections(bytearray(export.document(project(*shapes))[0]))
                       for shapes in ((cut, score), (cut,)))
        self.assertEqual(both[4:7], alone[4:7])   # content box and the two cut-command streams

    def test_hidden_objects_stay_out_and_a_no_cut_layer_keeps_its_objects_uncut(self):
        shapes = (em.Shape("Rectangle", 20, 20, 30, 30, visible=False),
                  em.Shape("Rectangle", 80, 20, 30, 30, layer="Print", stroke="#0000ff"),
                  em.Shape("Rectangle", 140, 20, 30, 30, layer="Gone"))
        layers = (em.Layer("Print", cut=False), em.Layer("Gone", visible=False))
        page, written = studio3_document.read_document(export.document(project(*shapes, layers=layers))[0])
        self.assertEqual(len(written), 1)

    def test_notes_say_what_is_left_out(self):
        reg = em.Registration(10, 20, 1, "four")
        _, notes = export.document(project(em.Shape("Rectangle", 20, 20, 30, 30, layer="Die"),
                                           registration=reg, layers=(em.Layer("Die"),)))
        self.assertTrue(any("Registration marks are not saved" in note for note in notes))
        self.assertTrue(any("Layers" in note for note in notes))


def sticker(width=60, height=30, **changes):
    from PIL import Image
    image = Image.new("RGBA", (width, height), (200, 30, 30, 255))
    image.paste((30, 30, 200, 255), (0, 0, width // 2, height))   # left half blue, so a flip shows
    data = io.BytesIO()
    image.save(data, "PNG")
    return Sticker(base64.b64encode(data.getvalue()).decode("ascii"), "art.png", **changes)


class TestImages(unittest.TestCase):
    def written(self, *shapes, **changes):
        data, notes = export.document(project(*shapes, **changes))
        drawing = importer.load_studio3("written.studio3", data=data)
        return data, notes, drawing

    def test_an_image_opens_again_where_it_was(self):
        art = em.Shape("Sticker", 40, 50, 60, 30, rotation=30, flip_x=True, sticker=sticker(), action="None")
        data, notes, drawing = self.written(art, em.Shape("Rectangle", 150, 40, 30, 30))
        self.assertEqual(len(drawing.paths), 1, "the image's frame is not a cut line")
        self.assertFalse([note for note in notes if "image" in note])
        shapes, _ = em.editable_import(drawing)
        back = next(shape for shape in shapes if shape.kind == "Sticker")
        self.assertEqual(back.sticker.image().tobytes(), art.sticker.image().tobytes())
        for a, b in zip(back.frame().points, art.frame().points):
            self.assertAlmostEqual(math.dist(a, b), 0, delta=1e-4)

    def test_image_effects_are_applied(self):
        art = em.Shape("Sticker", 40, 50, 60, 30, sticker=sticker(brightness=-50), action="None")
        _, _, drawing = self.written(art)
        self.assertEqual(drawing.images[0].data, art.sticker.png_bytes())
        self.assertNotEqual(drawing.images[0].data, sticker().png_bytes())

    def test_an_image_with_a_cut_outline_goes_trimmed_under_its_outline(self):
        ring = ((.25, .25), (.75, .25), (.75, .75), (.25, .75))
        art = em.Shape("Sticker", 40, 50, 60, 30, contours=(ring,), sticker=sticker(bleed_mm=1.0))
        data, _, drawing = self.written(art)
        self.assertEqual(box(drawing.paths[0].points), (55, 57.5, 85, 72.5))
        a, _b, tx, _c, d, ty = drawing.images[0].matrix
        for got, want in zip((tx - a, ty - d, tx + a, ty + d), (54, 56.5, 86, 73.5)):
            self.assertAlmostEqual(got, want, delta=0.3)   # the outline, its bleed and up to two pixels
        styles = self.styles_of(art)
        self.assertEqual(styles[1].cut, True)

    def styles_of(self, *shapes):
        with mock.patch.object(studio3_document, "write_document", wraps=studio3_document.write_document) as write:
            export.document(project(*shapes))
        return write.call_args.kwargs["styles"]

    def test_an_image_that_is_not_cut_brings_no_outline(self):
        ring = ((.25, .25), (.75, .25), (.75, .75), (.25, .75))
        art = em.Shape("Sticker", 40, 50, 60, 30, contours=(ring,), sticker=sticker(), action="None")
        _, _, drawing = self.written(art, em.Shape("Rectangle", 150, 40, 30, 30))
        self.assertEqual((len(drawing.paths), len(drawing.images)), (1, 1))

    def test_an_image_may_run_off_the_page(self):
        _, _, drawing = self.written(em.Shape("Sticker", -5, -5, 60, 30, sticker=sticker(), action="None"))
        self.assertAlmostEqual(drawing.images[0].matrix[2], 25, places=4)

    def test_copies_of_an_image_share_its_file(self):
        art = [em.Shape("Sticker", x, 50, 60, 30, sticker=sticker(), action="None") for x in (20, 100)]
        data, _, drawing = self.written(*art)
        self.assertEqual(data.count(sticker().png_bytes()), 1)
        self.assertEqual(len(drawing.images), 2)

    def test_stacking_order_is_kept(self):
        order = []
        with mock.patch.object(studio3_document, "write_document", wraps=studio3_document.write_document) as write:
            export.document(project(em.Shape("Rectangle", 20, 20, 30, 30),
                                    em.Shape("Sticker", 40, 50, 60, 30, sticker=sticker(), action="None"),
                                    em.Shape("Rectangle", 80, 20, 30, 30)))
        order = [isinstance(shape, studio3_paths.PlacedImage) for shape in write.call_args.args[0]]
        self.assertEqual(order, [False, True, False])

    def test_a_package_leaves_images_out_of_its_studio3(self):
        art = em.Shape("Sticker", 40, 50, 60, 30, sticker=sticker(), action="None")
        data, _ = export.document(project(art, em.Shape("Rectangle", 150, 40, 30, 30)), images=False)
        self.assertEqual(studio3_paths.load_images(data), ())


class TestRegistrationMarks(unittest.TestCase):
    """Studio's Print & Cut marks, written where Studio 5.0.556.1 saves them (2026-12-10)."""

    def test_the_marks_are_written_and_read_back_with_each_side_s_inset(self):
        from cutline import studio3_paths
        reg = em.Registration(10, 18, 0.75, "three", insets_mm=(12.0, 9.5, 10.0, 11.0))
        data, notes = export.document(project(em.Shape("Rectangle", 40, 40, 30, 30), registration=reg))
        self.assertFalse([note for note in notes if "Registration" in note])
        read = studio3_paths.load_registration(data)
        self.assertEqual((read.insets_mm, read.length_mm, read.thickness_mm, read.inverted),
                         ((12.0, 9.5, 10.0, 11.0), 18.0, 0.75, False))
        drawing = importer.load_studio3("written.studio3", data=data)
        self.assertEqual(em.document_registration(drawing)[0].insets_mm, (12.0, 9.5, 10.0, 11.0))

    def test_the_mat_copy_adds_the_mat_s_margin_to_the_right_and_bottom_insets(self):
        import struct
        reg = em.Registration(10, 20, 0.5, "three")
        letter = project(em.Shape("Rectangle", 40, 40, 30, 30), registration=reg)
        data, _ = export.document(letter)
        copies = studio3_document._page_copies(bytearray(data))
        insets = [struct.unpack_from("<4f", data, n - 0x31 + studio3_document.REG_FROM_SIZE["insets"])
                  for n in copies]
        mat_w, mat_h = studio3_document.MATS[export.mat_name(letter)]
        self.assertEqual(insets[0], insets[1])
        self.assertEqual([round(v, 3) for v in insets[2]],
                         [10.0, 10.0, round(10 + mat_w - letter.width, 3), round(10 + mat_h - letter.height, 3)])

    def test_without_marks_they_stay_off(self):
        from cutline import studio3_paths
        data, _ = export.document(project(em.Shape("Rectangle", 40, 40, 30, 30)))
        self.assertIsNone(studio3_paths.load_registration(data))

    def test_marks_studio_cannot_hold_are_left_off_with_a_note(self):
        from cutline import studio3_paths
        for reg in (em.Registration(10, 20, 0.5, "four"), em.Registration(10, 20, 0.5, "three", square_mm=6.0)):
            with self.subTest(reg=reg):
                data, notes = export.document(project(em.Shape("Rectangle", 40, 40, 30, 30), registration=reg))
                self.assertIsNone(studio3_paths.load_registration(data))
                self.assertTrue(any("Registration marks are not saved" in note for note in notes))


class TestMats(unittest.TestCase):
    def test_mats_map_to_studio_names(self):
        letter = project()
        self.assertEqual(export.mat_name(letter), "12x12")
        self.assertEqual(export.mat_name(em.Project(215.9, 355.6, ())), "12x24")
        self.assertEqual(export.mat_name(em.Project(215.9, 279.4, (), mat="cameo-12x24")), "12x24")


class TestCli(unittest.TestCase):
    def test_export_studio3_writes_a_file_that_opens(self):
        with tempfile.TemporaryDirectory() as folder:
            design, out = Path(folder, "d.scc-template"), Path(folder, "d.studio3")
            design.write_text(json.dumps(em.project_document(project(em.Shape("Ellipse", 20, 20, 40, 30)))))
            self.assertEqual(cli.main(["export-studio3", str(design), str(out)]), 0)
            self.assertEqual(len(importer.load(out).paths), 1)


if __name__ == "__main__":
    unittest.main()
