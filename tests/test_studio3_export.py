"""A Design project exported as a .studio3 document: geometry kept, styles mapped, gaps refused by name."""

import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cutline import cli, editor_model as em, importer, studio3_document, studio3_export as export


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
        shapes = [em.Shape("Rectangle", 20, 20, 30, 30, stroke=color) for color in ("", "#00ff00", export.SCORE_COLORS[0])]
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
