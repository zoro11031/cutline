"""Studio's corner and end cap styles, and Print Lines: how a line looks and prints, never how it cuts."""

from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest

from cutline import design_tiles, editor_model as model, geometry, regmarks, sticker_print, vector_regions

LINE = model.Shape("Line", 60, 60, 40, 0, line_width_mm=4, print_line=True, stroke="#d02020")
SQUARE = model.Shape("Rectangle", 60, 60, 40, 30, line_width_mm=4, print_line=True)


def ink(placed, x, y):
    """The printed coverage at a point of the page, 0 to 255."""
    pixels, left, top, scale = placed
    at = math.floor((x - left) * scale), math.floor((y - top) * scale)
    return pixels.getpixel(at)[3] if 0 <= at[0] < pixels.width and 0 <= at[1] < pixels.height else 0


def area(shape):
    size = lambda ring: abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, (*ring[1:], ring[0])))) / 2  # noqa: E731
    return sum(size(rings[0]) - sum(map(size, rings[1:])) for rings in sticker_print.line_area(shape))


class TestLineLook(unittest.TestCase):
    def test_ends_reach_past_an_open_line_by_half_its_width(self):
        for cap, past, corner in (("flat", 0, 0), ("square", 255, 255), ("round", 255, 0)):
            with self.subTest(cap=cap):
                placed = sticker_print.stamp_line(replace(LINE, line_cap=cap))
                self.assertEqual(ink(placed, 80, 61), 255)
                self.assertEqual(ink(placed, 80, 62.2), 0)
                self.assertEqual(ink(placed, 101.5, 60), past)
                self.assertEqual(ink(placed, 101.8, 61.8), corner)
                self.assertEqual(placed[0].getpixel((placed[0].width // 2, placed[0].height // 2))[:3], (0xd0, 0x20, 0x20))

    def test_every_corner_of_a_closed_line_is_joined(self):
        for style, tip in (("corner", 255), ("round", 0)):
            for cap in model.LINE_CAPS:
                with self.subTest(style=style, cap=cap):
                    placed = sticker_print.stamp_line(replace(SQUARE, line_corner=style, line_cap=cap))
                    for x, y in ((58.2, 58.2), (101.8, 58.2), (101.8, 91.8), (58.2, 91.8)):
                        self.assertEqual(ink(placed, x, y), tip)
                    self.assertEqual(ink(placed, 80, 75), 0, "the inside stays empty")
                    self.assertEqual(ink(placed, 60, 75), 255)
        self.assertAlmostEqual(area(SQUARE), 44 * 34 - 36 * 26, places=6)

    def test_a_thin_line_keeps_the_hole_that_a_whole_loop_buffer_loses(self):
        thin = model.Shape("Ellipse", 40, 40, 61.5608963867203, 26.08975085405217, rotation=33, line_width_mm=.35)
        self.assertEqual([len(rings) for rings in sticker_print.line_area(thin)], [2])
        self.assertAlmostEqual(area(thin), .35 * thin.paths()[0].length_mm(), delta=.1)

    def test_dashes_and_sketch_fills_print_as_they_are_cut(self):
        dashed = replace(LINE, line_style="dashed-5", line_width_mm=1)
        self.assertEqual(len(sticker_print.line_area(dashed)), 4)
        self.assertAlmostEqual(area(dashed), 20, places=6)
        hatched = replace(SQUARE, line_width_mm=0.2, sketch=(5, 0, False, False))
        self.assertAlmostEqual(area(hatched), 0.2 * sum(path.length_mm() for path in model.sketch_lines(hatched)), places=6)
        self.assertGreater(area(hatched), 0)

    def test_the_look_of_a_line_never_changes_the_cut(self):
        for shape in (LINE, SQUARE, replace(LINE, line_style="dashed")):
            plain = replace(shape, line_width_mm=0, print_line=False)
            for corner in model.LINE_CORNERS:
                for cap in model.LINE_CAPS:
                    styled = replace(shape, line_corner=corner, line_cap=cap)
                    self.assertEqual(model.Project(200, 200, (styled,)).artwork().paths,
                                     model.Project(200, 200, (plain,)).artwork().paths)

    def test_a_hairline_prints_only_once_it_has_a_width(self):
        hairline = replace(SQUARE, line_width_mm=0, print_line=False)
        self.assertFalse(sticker_print.prints(hairline))
        self.assertFalse(sticker_print.prints(replace(hairline, print_line=True)))
        printed, untouched = model.set_print_line((hairline, hairline), (0,), True)
        self.assertTrue(sticker_print.prints(printed))
        self.assertIs(untouched, hairline)
        self.assertEqual(model.set_print_line((SQUARE,), (0,), True)[0].line_width_mm, 4)
        self.assertFalse(sticker_print.prints(model.set_print_line((SQUARE,), (0,), False)[0]))
        self.assertFalse(sticker_print.prints(replace(SQUARE, visible=False)))

    def test_a_filled_shape_prints_its_shadow_then_its_fill_then_its_line(self):
        shape = replace(SQUARE, fill="#00ff00", shadow=(3, 3, "#000000", 50))
        self.assertEqual([name for name, _ in sticker_print.placed_images(shape, "Box")],
                         ["The shadow of Box", "Box", "The line of Box"])
        self.assertEqual([name for name, _ in sticker_print.placed_images(replace(shape, fill=""), "Box")],
                         ["The line of Box"])

    def test_project_files_keep_the_look_and_older_designs_are_unchanged(self):
        project = model.Project(200, 200, (replace(LINE, line_cap="round", line_corner="round"),))
        document = json.loads(json.dumps(model.project_document(project)))
        self.assertEqual(document["version"], 23)
        self.assertEqual(model.project_from_document(document), project)
        plain = model.project_document(model.Project(200, 200, (model.Shape("Line"),)))
        self.assertEqual(plain["version"], 2)
        self.assertFalse({"line_corner", "line_cap", "print_line"} & plain["objects"][0].keys())
        for change in ({"version": 20}, {"objects": [{**document["objects"][0], "line_cap": "pointed"}]},
                       {"objects": [{**document["objects"][0], "print_line": 1}]}):
            with self.assertRaises(ValueError):
                model.project_from_document({**document, **change})

    def test_path_edits_keep_the_look(self):
        shapes, _ = model.offset_copies((replace(SQUARE, line_corner="round"),), (0,), 2)
        self.assertEqual(model.line_look(shapes[1]), model.line_look(shapes[0]))

    def test_a_printed_line_reaches_the_print_and_cut_file_and_is_kept_off_the_marks(self):
        project = model.Project(279.4, 215.9, (replace(SQUARE, x=100, y=80),))
        cutter = "Silhouette Cameo 4"
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "line.zip"
            self.assertEqual(sticker_print.export(target, project, cutter=cutter), target)
            marks = regmarks.marks(project.width, project.height)
            zone = marks.corner_zones()[-1]
            # The cut clears the mark's corner; only the width of the printed line reaches into it.
            near = replace(project, shapes=(replace(SQUARE, x=zone.x2 + 2, y=zone.y2 + 2, line_width_mm=0.2),))
            sticker_print.export(target, near, cutter=cutter)
            near = replace(near, shapes=(replace(near.shapes[0], line_width_mm=5),))
            with self.assertRaisesRegex(ValueError, "The line of Rectangle away from the registration marks"):
                sticker_print.export(target, near, cutter=cutter)

    def test_tiled_sheets_print_only_where_the_line_is(self):
        loop = replace(SQUARE, x=0, y=0, width=700, height=700)
        parts = design_tiles._printed_parts(loop)
        self.assertTrue(design_tiles._reaches(parts, geometry.Rect(-1.5, 100, 1, 1)))
        self.assertFalse(design_tiles._reaches(parts, geometry.Rect(300, 300, 50, 50)), "inside the outline is blank")
        (rings, color), = design_tiles._fills(loop, 5, 5)
        self.assertEqual((len(rings), color), (2, "#000000"))

    def test_a_line_without_length_covers_nothing(self):
        self.assertEqual(vector_regions.stroke([(((1, 1), (1, 1)), False)], 1), ())


if __name__ == "__main__":
    unittest.main()
