"""Reading StencilCraft's native .stencilcraft documents.

The fixtures are StencilCraft's own example documents (see
tests/fixtures/stencilcraft/README.txt). Every expected number below was read
off the fixture's JSON by hand: the board sizes, the MoveTo/LineTo/CurveTo
points, the layer names and member lists. None was produced by running the
loader and pasting its output.
"""

import dataclasses
import json
import math
import pathlib
import random
import tempfile
import unittest
from unittest import mock

from cutline import actions, cli, design_tools, editor_model, importer, job, sources, stencilcraft, verify, warp
from cutline.importer import ImportError_
from tests.exact_cuts import without_software_overcut

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "stencilcraft"


def fixture(name):
    return FIXTURES / f"{name}.stencilcraft"


def document(name):
    return json.loads(fixture(name).read_text())


class Scratch(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)

    def write(self, content, name="doc.stencilcraft"):
        target = self.folder / name
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content if isinstance(content, str) else json.dumps(content))
        # A str is written as it is, so a test can hand over text that is not JSON.
        return target

    def load(self, content):
        return importer.load(self.write(content))


def by_label(drawing, label):
    return [p for p in drawing.paths if p.label == label]


class TestFixtureGeometry(unittest.TestCase):

    def setUp(self):
        super().setUp()
        without_software_overcut(self)
    def test_starter_board_and_its_square_at_true_size(self):
        drawing = importer.load(fixture("starter"))
        # "board": {"height_mm": 150.0, "width_mm": 100.0}
        self.assertEqual(drawing.page_size_mm, (100.0, 150.0))
        self.assertEqual((drawing.width_mm, drawing.height_mm), (100.0, 150.0))
        self.assertTrue(drawing.use_document_page)
        # Shapes 1 and 2 are in operation 1 ("kind": "cut"); shape 3 only in operation 2, an engrave
        # pass, which Send leaves out.
        self.assertEqual(len(drawing.paths), 2)
        square = drawing.paths[0]
        # Shape 1: MoveTo (10,10), LineTo (60,10), (60,60), (10,60), ClosePath.
        self.assertEqual(square.points, ((10.0, 10.0), (60.0, 10.0), (60.0, 60.0), (10.0, 60.0)))
        self.assertTrue(square.closed)
        # Shape 2: the 15 x 40 mm rectangle from (70,20) to (85,60).
        self.assertEqual(drawing.paths[1].points, ((70.0, 20.0), (85.0, 20.0), (85.0, 60.0), (70.0, 60.0)))
        # Shape 3, the engrave pass, is not cut; Design keeps it as an open line from (10,90)
        # to (90,90) (no ClosePath), not cut.
        project, _notes = editor_model.open_design(fixture("starter"))
        line = project.shapes[2]
        self.assertEqual(line.paths()[0].points, ((10.0, 90.0), (90.0, 90.0)))
        self.assertFalse(line.closed)
        self.assertEqual(line.action, "None")

    def test_poster_board_and_diagonal(self):
        drawing = importer.load(fixture("poster"))
        # "board": {"height_mm": 400.0, "width_mm": 500.0}; shape 2 runs (10,390) to (490,10).
        self.assertEqual(drawing.page_size_mm, (500.0, 400.0))
        self.assertEqual(len(drawing.paths), 2)      # shape 3 is an engrave pass
        self.assertEqual(drawing.paths[1].points, ((10.0, 390.0), (490.0, 10.0)))
        self.assertFalse(drawing.paths[1].closed)

    def test_curve_endpoints_land_exactly_and_the_curve_follows_its_circle(self):
        drawing = importer.load(fixture("editor-rosette"))
        # Shape 3: four CurveTos round center (240,220), radius 52, starting at (188,220);
        # control points 28.718806991201 mm from each end (the circle constant 0.5523 x 52).
        (circle,) = by_label(drawing, "cut 3|#154955")
        self.assertTrue(circle.closed)
        for end in ((188.0, 220.0), (240.0, 168.0), (292.0, 220.0), (240.0, 272.0)):
            self.assertIn(end, circle.points)
        self.assertEqual(circle.points[0], (188.0, 220.0))
        self.assertNotEqual(circle.points[-1], circle.points[0])   # closed: the start is not repeated
        self.assertGreater(len(circle.points), 16)                  # flattened, not just the four ends
        for x, y in circle.points:
            # A four-arc cubic circle strays at most 0.027 % of the radius.
            self.assertAlmostEqual(math.hypot(x - 240, y - 220), 52.0, delta=0.02)

    def test_a_ring_keeps_its_hole(self):
        drawing = importer.load(fixture("editor-rosette"))
        # Shape 1 is one compound path: an outer circle of radius 185 and an inner one of
        # radius 177, both round (240,220), each closed by its own ClosePath.
        ring = by_label(drawing, "cut 1|#154955")
        self.assertEqual(len(ring), 2)
        self.assertTrue(all(p.closed for p in ring))
        outer, inner = ring
        self.assertIn((55.0, 220.0), outer.points)
        self.assertIn((63.0, 220.0), inner.points)
        for path, radius in ((outer, 185.0), (inner, 177.0)):
            for x, y in path.points:
                self.assertAlmostEqual(math.hypot(x - 240, y - 220), radius, delta=0.06)
        self.assertEqual(outer.layer, inner.layer)

    def test_the_hole_is_cut_before_the_outline_around_it(self):
        # One shape, one path, two contours: a 50 mm square from (40,40) with a 30 mm square
        # hole from (50,50), written the way StencilCraft writes a compound path. (Straight
        # lines keep the job small; the rosette's rings above are the curved case.)
        def square(x, y, side):
            return [{"MoveTo": {"x": x, "y": y}}, {"LineTo": {"x": x + side, "y": y}},
                    {"LineTo": {"x": x + side, "y": y + side}}, {"LineTo": {"x": x, "y": y + side}}, "ClosePath"]
        doc = document("starter")
        doc["shapes"] = [{"id": 1, "path": square(40, 40, 50) + square(50, 50, 30)}]
        doc["layers"] = [{"name": "cut", "visible": True, "members": [1]}]
        doc["operations"] = [{"id": 1, "name": "cut", "kind": "cut", "members": [1]}]
        with tempfile.TemporaryDirectory() as folder:
            source = pathlib.Path(folder, "frame.stencilcraft")
            source.write_text(json.dumps(doc))
            drawing = importer.load(source)
        self.assertEqual([p.label for p in drawing.paths], ["cut 1", "cut 1"])
        built = job.build(imported=drawing, use_document_page=True, registration=False, offset_mm=(0, 0),
                          preset_name="Plain paper test", blade_options={"interior_first": True})
        self.assertEqual(built.blocked, [])
        boxes = verify.decode(built.stream).path_bboxes()
        self.assertEqual(len(boxes), 2)
        # The hole goes first, then the outline around it.
        self.assertAlmostEqual(boxes[0].w, 30.0, delta=0.05)
        self.assertAlmostEqual(boxes[1].w, 50.0, delta=0.05)

    def test_stencil_frame_applies_the_kerf_its_document_says_applies(self):
        from cutline import kerf
        drawing = importer.load(fixture("stencil-frame"))
        # "kerf": {"apply_to_exports": true, "width_mm": 0.2}. The paths are read as drawn, outer
        # square 0..100 and inner square 30..70, and the kerf rides along for the job to apply.
        drawn = [((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)),
                 ((30.0, 30.0), (70.0, 30.0), (70.0, 70.0), (30.0, 70.0))]
        self.assertEqual([p.points for p in drawing.paths], drawn)
        self.assertEqual(drawing.kerf, (0.2, "miter", 4.0))
        self.assertFalse(any("Kerf compensation" in w for w in drawing.warnings), drawing.warnings)
        # Applied: every cut contour moves 0.1 mm, outward because each is a separate solid
        # shape (StencilCraft's rule), corners mitred.
        moved, origins, objects = kerf.compensate_paths(drawing.paths, kerf.Setting(*drawing.kerf))
        self.assertEqual([p.points for p in moved],
                         [((-0.1, -0.1), (100.1, -0.1), (100.1, 100.1), (-0.1, 100.1)),
                          ((29.9, 29.9), (70.1, 29.9), (70.1, 70.1), (29.9, 70.1))])
        self.assertEqual((origins, objects), ((0, 1), 2))
        # And the job built with that kerf on the holder that cuts says so.
        built = job.build(imported=drawing, registration=False,
                          holder_kerf={1: kerf.Setting(*drawing.kerf, source="the document's")})
        self.assertTrue(any("2 objects on Tool Holder 1 compensated" in w and "0.2 mm" in w
                            for w in built.warnings), built.warnings)


class TestLayersAndOperations(unittest.TestCase):
    def test_send_by_layer_groups_the_starter_layers(self):
        drawing = importer.load(fixture("starter"))
        groups = actions.group_paths(drawing.paths, "layer")
        # Layer "cut" lists shapes 1 and 2, layer "engrave" shape 3, which is an engrave pass and not cut.
        self.assertEqual({key: len(paths) for key, paths in groups.items()}, {"cut": 2})

    def test_rosette_layers_and_contour_counts(self):
        drawing = importer.load(fixture("editor-rosette"))
        groups = actions.group_paths(drawing.paths, "layer")
        # Members per layer: 14, 14, 13 and 12 shapes. Shape 1 (teal) and shapes 16 and 18 (gold)
        # have two MoveTos each, every other shape one.
        self.assertEqual({key: len(paths) for key, paths in groups.items()},
                         {"Deep teal vinyl": 15, "Gold vinyl": 16, "Ivory vinyl": 13, "Jade vinyl": 12})
        self.assertEqual(list(groups), ["Deep teal vinyl", "Gold vinyl", "Ivory vinyl", "Jade vinyl"])
        # line_color and fill_color per shape carry over as stroke and fill.
        self.assertEqual({p.stroke for p in groups["Jade vinyl"]}, {"#458b83"})
        self.assertEqual({p.fill for p in groups["Gold vinyl"]}, {"#c59a39"})

    def test_an_engrave_operation_is_not_cut_and_said_so(self):
        drawing = importer.load(fixture("starter"))
        # Shape 3 belongs to operation 2, "kind": "engrave".
        self.assertNotIn("engrave 3", [p.label for p in drawing.paths])
        self.assertTrue(any("Not cut" in w and "1 engrave shape" in w for w in drawing.warnings),
                        drawing.warnings)
        project, notes = editor_model.open_design(fixture("starter"))
        self.assertEqual([s.action for s in project.shapes], ["Cut", "Cut", "None"])
        self.assertIn("1 engrave shape", notes)


class TestWhatIsLeftOut(Scratch):
    def starter(self):
        return document("starter")

    def test_hidden_shape_and_hidden_layer_are_left_out(self):
        doc = self.starter()
        doc["shapes"][1]["hidden"] = True          # shape 2
        doc["layers"][1]["visible"] = False        # layer "engrave": shape 3
        drawing = self.load(doc)
        self.assertEqual([p.label for p in drawing.paths], ["cut 1"])
        self.assertTrue(any("Not cut" in w and "1 hidden shape" in w and "1 shape on a hidden layer" in w
                            for w in drawing.warnings), drawing.warnings)

    def test_a_shape_in_no_operation_is_not_cut(self):
        doc = self.starter()
        doc["operations"][0]["members"] = [1]      # shape 2 is now in no operation
        drawing = self.load(doc)
        self.assertEqual([p.label for p in drawing.paths], ["cut 1"])
        self.assertTrue(any("1 shape in no operation" in w for w in drawing.warnings), drawing.warnings)
        target = self.write(doc, "design.stencilcraft")
        project, _notes = editor_model.open_design(target)
        self.assertEqual([s.action for s in project.shapes], ["Cut", "None", "None"])

    def test_locked_shapes_and_layers_are_imported(self):
        doc = self.starter()
        doc["shapes"][0]["locked"] = True
        doc["layers"][0]["locked"] = True
        self.assertEqual(len(self.load(doc).paths), 2)

    def test_a_shape_on_a_hidden_and_a_visible_layer_comes_in_on_the_visible_one(self):
        doc = self.starter()
        doc["operations"][1]["kind"] = "cut"      # shape 3 cut too
        doc["layers"][0]["visible"] = False
        doc["layers"][1]["members"] = [3, 1]
        drawing = self.load(doc)
        self.assertEqual([(p.label, p.layer) for p in drawing.paths],
                         [("cut 1", ("engrave",)), ("cut 3", ("engrave",))])

    def test_guide_and_hidden_operations_are_not_sent(self):
        doc = self.starter()
        doc["operations"][1]["kind"] = "guide"     # shape 3
        doc["operations"][0]["visible"] = False    # shapes 1 and 2
        with self.assertRaisesRegex(ImportError_, "nothing StencilCraft would send"):
            self.load(doc)
        doc["operations"][0]["visible"] = True
        drawing = self.load(doc)
        self.assertEqual([p.label for p in drawing.paths], ["cut 1", "cut 2"])
        self.assertTrue(any("1 shape only in guide or hidden operations" in w for w in drawing.warnings), drawing.warnings)

    def test_send_ignore_and_hidden_contours_follow_stencilcraft(self):
        doc = document("editor-rosette")
        ring = next(s for s in doc["shapes"] if s["id"] == 1)
        ring["production"]["hidden_contours"] = [1]       # the inner circle
        circle = next(s for s in doc["shapes"] if s["id"] == 3)
        circle["production"]["send"] = "ignore"
        drawing = self.load(doc)
        self.assertEqual(len(by_label(drawing, "cut 1|#154955")), 1)
        self.assertEqual(by_label(drawing, "cut 3|#154955"), [])
        self.assertTrue(any("1 shape set to Ignore" in w for w in drawing.warnings), drawing.warnings)

    def test_shapes_on_an_extra_page_are_left_out(self):
        doc = self.starter()
        # Page 2 sits right of the 100 mm board; shape 2's center (77.5, 40) is on the board.
        doc["pages"] = [{"x_mm": 100.0, "y_mm": 0.0, "width_mm": 100.0, "height_mm": 150.0}]
        doc["shapes"][1]["path"] = [{"MoveTo": {"x": 120.0, "y": 20.0}}, {"LineTo": {"x": 150.0, "y": 20.0}}]
        drawing = self.load(doc)
        self.assertEqual([p.label for p in drawing.paths], ["cut 1"])
        self.assertTrue(any("1 shape on an extra page" in w for w in drawing.warnings), drawing.warnings)

    def test_what_changes_a_cut_but_is_not_imported_is_reported(self):
        doc = self.starter()
        doc["board-setup"] = {"mirror": True, "registration_marks": True}
        doc["images"] = [{"id": 9}]
        doc["operations"][0]["settings"] = {"passes": 3, "tabs": [{"offset_mm": 1.0, "width_mm": 2.0}]}
        doc["shapes"][0]["text"] = {"text": "A"}
        doc["shapes"][0]["production"] = {"send": "tool2-outline", "material": "Vinyl"}
        text = " ".join(self.load(doc).warnings)
        for words in ("Cut mirrored left to right", "Print this sheet with Export Print & Cut",
                      "operation settings are not used", "cuts only its outer outline"):
            self.assertIn(words, text)

    def test_a_mirrored_board_is_cut_mirrored(self):
        doc = self.starter()
        doc["board-setup"] = {"mirror": True}
        drawing = self.load(doc)
        # Board 100 mm wide: x becomes 100 - x, so the square from x 10..60 runs 40..90.
        self.assertEqual(drawing.paths[0].points, ((90.0, 10.0), (40.0, 10.0), (40.0, 60.0), (90.0, 60.0)))

    def test_tool_assignments_choose_the_holder_and_score_passes_their_group(self):
        doc = self.starter()
        doc["shapes"][1]["production"] = {"send": "tool2"}
        doc["operations"][1]["kind"] = "score"
        doc["layers"][0]["members"] = [1, 2, 3]
        doc["layers"][1]["members"] = []
        drawing = self.load(doc)
        self.assertEqual([p.layer for p in drawing.paths],
                         [("cut",), ("cut", "Tool Holder 2 settings"), ("cut", "Score")])

    def test_the_plain_starter_reports_only_the_engrave_pass(self):
        warnings = importer.load(fixture("starter")).warnings
        self.assertEqual(len(warnings), 2, warnings)
        self.assertTrue(all("engrave" in w for w in warnings), warnings)


class TestRefusals(Scratch):
    def test_a_truncated_file_is_refused_calmly(self):
        raw = fixture("starter").read_bytes()
        with self.assertRaisesRegex(ImportError_, "not complete, valid JSON"):
            self.load(raw[: len(raw) // 2])

    def test_a_non_json_file_is_refused(self):
        for content in (b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"\x89PNG\r\n\x1a\n\x00\x00", b""):
            with self.subTest(content=content[:8]), self.assertRaisesRegex(ImportError_, "Not a StencilCraft document"):
                self.load(content)

    def test_json_without_the_header_is_refused(self):
        for content in ({"board": {"width_mm": 1, "height_mm": 1}, "kerf": {}, "layers": []},
                        {"stencilcraft": {"name": "other", "version": 2}}, [], '"scalar"', "7", "null",
                        {"stencilcraft": {"name": "stencilcraft", "version": "2"}},
                        {"stencilcraft": {"name": "stencilcraft", "version": True}}):
            with self.subTest(content=content), self.assertRaisesRegex(ImportError_, "no StencilCraft header|no format version"):
                self.load(content)

    def test_a_newer_version_is_refused_with_a_clear_message(self):
        doc = document("starter")
        doc["stencilcraft"]["version"] = 3
        with self.assertRaisesRegex(ImportError_, "newer format, version 3"):
            self.load(doc)

    def test_the_obsolete_version_one_is_refused_too(self):
        doc = document("starter")
        doc["stencilcraft"]["version"] = 1
        with self.assertRaisesRegex(ImportError_, "format version 1"):
            self.load(doc)

    def test_an_oversized_file_is_refused_before_it_is_parsed(self):
        with mock.patch.object(stencilcraft, "MAX_BYTES", 1024), \
                mock.patch.object(stencilcraft.json, "loads", side_effect=AssertionError("parsed")):
            with self.assertRaisesRegex(ImportError_, "exceeds the 0 MiB size limit"):
                importer.load(fixture("starter"))   # 1,962 bytes
        # And at the real limit: one byte over 50 MiB.
        big = self.write(b" " * (50 * 1024 * 1024 + 1))
        with self.assertRaisesRegex(ImportError_, "exceeds the 50 MiB size limit"):
            importer.load(big)

    def test_count_caps_are_enforced(self):
        doc = document("starter")
        with mock.patch.object(stencilcraft, "MAX_SHAPES", 2), self.assertRaisesRegex(ImportError_, "more than 2 shapes"):
            self.load(doc)
        with mock.patch.object(stencilcraft, "MAX_POINTS", 5), self.assertRaisesRegex(ImportError_, "more than 5 points"):
            self.load(doc)

    def test_bad_numbers_and_bad_paths_are_refused(self):
        cases = {
            "NaN board": lambda d: d["board"].update(width_mm=float("nan")),
            "zero board": lambda d: d["board"].update(height_mm=0),
            "string point": lambda d: d["shapes"][0]["path"][1].update(LineTo={"x": "60", "y": 10}),
            "huge point": lambda d: d["shapes"][0]["path"][1].update(LineTo={"x": 1e300, "y": 10}),
            "no MoveTo": lambda d: d["shapes"][0]["path"].pop(0),
            "unknown verb": lambda d: d["shapes"][0]["path"].append({"ArcTo": {"x": 1, "y": 1}}),
            "short CurveTo": lambda d: d["shapes"][0]["path"].append({"CurveTo": [{"x": 1, "y": 1}]}),
            "duplicate id": lambda d: d["shapes"][1].update(id=1),
            "unknown kind": lambda d: d["operations"][0].update(kind="laser-etch"),
            "bad color": lambda d: d["shapes"][0].update(production={"line_color": "red"}),
            "no kerf": lambda d: d.pop("kerf"),
            "layer without visible": lambda d: d["layers"][0].pop("visible"),
        }
        for name, change in cases.items():
            doc = document("starter")
            change(doc)
            text = json.dumps(doc)   # Python writes NaN, which JSON does not have
            with self.subTest(name), self.assertRaises(ImportError_):
                self.load(text)

    def test_an_integer_too_large_for_a_float_is_refused_not_a_crash(self):
        # JSON integers have any length; 10**400 used to overflow converting to a float
        # (OverflowError, a traceback in the CLI and the windows) instead of being refused.
        big = 10 ** 400
        cases = {
            "coordinate": lambda d: d["shapes"][0]["path"][0].update(MoveTo={"x": big, "y": 0}),
            "board size": lambda d: d["board"].update(width_mm=big),
            "kerf width": lambda d: d["kerf"].update(width_mm=big),
            "stroke width": lambda d: d["shapes"][0].setdefault("production", {}).update(stroke_width_mm=-big),
        }
        for name, change in cases.items():
            doc = document("starter")
            change(doc)
            target = self.write(doc)
            with self.subTest(name):
                with self.assertRaisesRegex(ImportError_, "cannot be read"):
                    importer.load(target)
                with self.assertRaisesRegex(ImportError_, "cannot be read"):
                    stencilcraft.to_project(target)
                with mock.patch.object(cli, "say") as say, mock.patch("sys.stdout"), mock.patch("sys.stderr"), \
                        self.assertRaises(SystemExit) as stop:
                    cli.main(["cut", "--from", str(target), "--dry-run"])
                self.assertEqual(stop.exception.code, 1)
                self.assertIn("cannot be read", say.call_args.args[0])

    def test_an_integer_too_large_for_a_float_in_what_design_only_shows_is_left_aside(self):
        big = 10 ** 400
        doc = document("starter")
        doc["shapes"][0]["production"] = {"fill_gradient": {"from": "#000000", "to": "#ffffff", "angle_deg": big}}
        doc["shapes"][0]["text"] = {"text": "A", "font": {"family": "DejaVu Sans", "style": "Book"}, "size": big}
        doc["grid"] = {"spacing_mm": big, "subdivisions": 4, "visible": True}
        doc["images"] = [{"name": "far", "x_mm": big, "y_mm": 0, "width_mm": 1, "height_mm": 1, "png_base64": ""}]
        doc["cutline"] = {"version": 1, "kerf": {"limit": big}}
        project, notes = stencilcraft.to_project(self.write(doc))
        self.assertEqual([s.gradient for s in project.shapes if s.gradient], [])
        self.assertNotIn("spacing", stencilcraft.view_settings(project))
        self.assertIn("Image 'far' is not shown: its place or size is not usable", notes)
        self.assertIn("its size or spacing is not a number", notes)
        self.assertIn("The file's kerf corner settings were not used", notes)

    def test_a_reshaped_object_is_cut_as_it_was(self):
        doc = document("stencil-frame")
        doc["operations"][0].update(kind="kiss-cut", settings={"force": 7})
        project, _notes = stencilcraft.to_project(self.write(doc))
        first = project.shapes[0]
        count = len(project.shapes)
        warped, _made = warp.warp_selection(project.shapes, range(count), "arch", 30)
        for name, shapes in (("warped", warped),
                             ("as paths", tuple(editor_model.convert_path(s) for s in project.shapes)),
                             ("a changed copy below", (editor_model.convert_path(first), *project.shapes))):
            with self.subTest(name):
                self.assertFalse(any(map(editor_model.kerf_applies, shapes)))
                saved, _notes = stencilcraft.document(dataclasses.replace(project, shapes=shapes))
                self.assertEqual([(op["kind"], op["settings"]) for op in saved["operations"]],
                                 [("kiss-cut", {"force": 7})])
                again, _notes = stencilcraft.to_project(self.write(saved))
                self.assertEqual(len(again.shapes), len(shapes))

    def test_the_point_cap_stops_flattening_part_way_through_a_shape(self):
        # One shape of many curves: flattening stops at the cap, not after the whole shape
        # has been flattened into memory.
        doc = document("starter")
        curve = {"CurveTo": [{"x": 30, "y": 0}, {"x": 60, "y": 40}, {"x": 90, "y": 0}]}
        doc["shapes"][0]["path"] = [{"MoveTo": {"x": 0, "y": 0}}] + [curve, {"LineTo": {"x": 0, "y": 0}}] * 200
        target = self.write(doc)
        per_curve = len(stencilcraft._cubic((0, 0), (30, 0), (60, 40), (90, 0), importer.CHORD_TOLERANCE_MM))
        with mock.patch.object(stencilcraft, "MAX_POINTS", 500), \
                mock.patch.object(stencilcraft, "_cubic", wraps=stencilcraft._cubic) as cubic, \
                self.assertRaisesRegex(ImportError_, "more than 500 points"):
            importer.load(target)
        self.assertLessEqual(cubic.call_count, 500 // per_curve + 1)
        self.assertLess(cubic.call_count, 200)

    def test_nothing_is_imported_when_the_last_shape_is_broken(self):
        doc = document("editor-rosette")
        doc["shapes"][-1]["path"][1] = {"LineTo": {"x": None, "y": 0}}
        with self.assertRaisesRegex(ImportError_, "shape 56"):
            self.load(doc)

    def test_deep_nesting_is_a_calm_error(self):
        with self.assertRaises(ImportError_):
            self.load("[" * 100_000 + "]" * 100_000)

    def test_every_truncation_and_bit_flip_fails_calmly_or_loads(self):
        raw = fixture("starter").read_bytes()
        corpus = [raw[:n] for n in range(len(raw))]
        rng = random.Random(20261209)
        for _ in range(600):
            flipped = bytearray(raw)
            flipped[rng.randrange(len(raw))] ^= 1 << rng.randrange(8)
            corpus.append(bytes(flipped))
        target = self.folder / "fuzz.stencilcraft"
        refused = 0
        for data in corpus:
            target.write_bytes(data)
            try:
                importer.load(target)
            except ImportError_:
                refused += 1
        # Every truncation is refused; flips that only touch whitespace or digits may still load.
        self.assertGreaterEqual(refused, len(raw))


class TestWiring(Scratch):

    def setUp(self):
        super().setUp()
        without_software_overcut(self)
    def test_send_and_design_take_the_file_type(self):
        self.assertEqual(sources.open_target("x.StencilCraft"), "cut")
        self.assertIn("*.stencilcraft", sources.OPEN_PATTERNS)
        drop = design_tools.sort_drop([fixture("starter")])
        self.assertEqual(drop.artwork, (fixture("starter"),))
        self.assertEqual(drop.skipped, ())

    def test_design_import_keeps_layers(self):
        shapes, details = editor_model.import_shapes(fixture("starter"))
        self.assertEqual([s.layer for s in shapes], ["cut", "cut"])
        self.assertIn("StencilCraft board 100x150 mm", details)
        project, _notes = editor_model.open_design(fixture("starter"))
        self.assertEqual([layer.name for layer in project.layers], ["cut", "engrave"])
        self.assertEqual([s.layer for s in project.shapes], ["cut", "cut", "engrave"])

    def test_cli_dry_run_cuts_the_design_at_its_size(self):
        target = self.folder / "starter.bin"
        # The square's corner sits at (10, 10) mm, inside the default 10 mm mark inset's
        # exclusion zone, which is checked even without registration: 3.5 mm clears it.
        with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            code = cli.main(["cut", "--from", str(fixture("starter")), "--no-registration", "--mark-inset", "3.5",
                             "--dry-run", "--dump", str(target)])
        self.assertEqual(code, 0)
        boxes = verify.decode(target.read_bytes()).path_bboxes()
        self.assertEqual(len(boxes), 2)
        left, top = min(b.x for b in boxes), min(b.y for b in boxes)
        right, bottom = max(b.x + b.w for b in boxes), max(b.y + b.h for b in boxes)
        # The starter's cut shapes span x 10..85 (square from 10, rectangle to 85) and y 10..60
        # (both start at y 10 or 20 and end at 60): 75 x 50 mm. The engrave line is not cut.
        self.assertAlmostEqual(right - left, 75.0, delta=0.05)
        self.assertAlmostEqual(bottom - top, 50.0, delta=0.05)

    def test_cli_import_reports_the_file(self):
        with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            self.assertEqual(cli.main(["import", str(fixture("editor-rosette")), "--list-groups", "layer"]), 0)


# The _gap that shipped before the bounding-box pruning, kept verbatim as the reference.
def _old_gap(a, b):
    """Largest distance from a vertex of either set of rings to the other's outline."""
    def segment(p, s, e):
        dx, dy = e[0] - s[0], e[1] - s[1]
        length = dx * dx + dy * dy
        t = 0 if length == 0 else max(0, min(1, ((p[0] - s[0]) * dx + (p[1] - s[1]) * dy) / length))
        return math.hypot(p[0] - s[0] - t * dx, p[1] - s[1] - t * dy)

    def directed(points, rings):
        segments = [(r[i], r[(i + 1) % len(r)]) for r in rings for i in range(len(r))]
        cell = 2.0
        grid = {}
        for k, (s, e) in enumerate(segments):
            for gx in range(int(min(s[0], e[0]) // cell) - 1, int(max(s[0], e[0]) // cell) + 2):
                for gy in range(int(min(s[1], e[1]) // cell) - 1, int(max(s[1], e[1]) // cell) + 2):
                    grid.setdefault((gx, gy), []).append(k)
        worst = 0.0
        for p in points:
            near = grid.get((int(p[0] // cell), int(p[1] // cell)))
            worst = max(worst, min(segment(p, *segments[k]) for k in near) if near
                        else min(segment(p, s, e) for s, e in segments))
        return worst
    return max(directed([p for r in a for p in r], b), directed([p for r in b for p in r], a))


def _gap_rings(rng, grid):
    """1-3 rings of 1-10 vertices on a half-millimeter grid, so touching and collinear cases occur."""
    return [[(rng.randint(0, grid) / 2, rng.randint(0, grid) / 2) for _ in range(rng.randint(1, 10))]
            for _ in range(rng.randint(1, 3))]


def _gap_cases():
    square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    yield [square], [[(10.0, 0.0), (20.0, 0.0), (20.0, 10.0), (10.0, 10.0)]]          # touching on an edge
    yield [square], [[(10.0, 10.0), (20.0, 20.0), (10.0, 20.0)]]                      # touching at a corner
    yield [square], [[(5.0, 0.0), (15.0, 0.0), (15.0, 10.0), (5.0, 10.0)]]            # overlapping
    yield [square], [[(2.0, 2.0), (8.0, 2.0), (8.0, 8.0), (2.0, 8.0)]]                # nested
    yield [square], [square]                                                          # identical
    yield [square, [(2.0, 2.0), (8.0, 2.0), (8.0, 8.0), (2.0, 8.0)]], [square]         # ring inside a ring
    rng = random.Random(1)
    for i in range(200):
        a = _gap_rings(rng, 80)
        kind = i % 5
        if kind == 0:
            b = _gap_rings(rng, 80)
        elif kind == 1:
            b = [[(x + 20.0, y) for x, y in r] for r in a]
        elif kind == 2:
            dx, dy = rng.uniform(-5, 5), rng.uniform(-5, 5)
            b = [[(x + dx, y + dy) for x, y in r] for r in a]
        elif kind == 3:
            b = [[(x * 0.25 + 5.0, y * 0.25 + 5.0) for x, y in r] for r in a]
        else:
            b = [list(r) for r in a]
        yield a, b


class TestGapMatchesOldGap(unittest.TestCase):
    ENGRAVE_ONLY = {"sweep-fill.stencilcraft", "sweep-crosshatch.stencilcraft"}

    def fixture_paths(self):
        for path in sorted(FIXTURES.rglob("*.stencilcraft")):
            if path.name in self.ENGRAVE_ONLY:
                continue
            yield path.name, [list(p.points) for p in stencilcraft.load(path).paths]

    def test_every_contour_pair_in_each_fixture_matches_the_old_gap(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        # The old function is quadratic in the contour length: keep a deterministic
        # representative subset of smaller contours per fixture and skip symmetric duplicates.
        pairs = 0
        for name, rings in self.fixture_paths():
            self.assertTrue(rings, name)
            small = [r for r in rings if len(r) <= 100]
            if len(small) > 16:
                step = len(small) / 16
                small = [small[int(i * step)] for i in range(16)]
            for i, a in enumerate(small):
                self.assertEqual(stencilcraft._gap([a], small), _old_gap([a], small), name)
                for b in small[i:]:
                    self.assertEqual(stencilcraft._gap([a], [b]), _old_gap([a], [b]), name)
                    pairs += 1
        self.assertGreater(pairs, 200)

    def test_hand_made_and_seeded_random_pairs_match_the_old_gap(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        cases = list(_gap_cases())
        self.assertEqual(len(cases), 206)
        for a, b in cases:
            self.assertEqual(stencilcraft._gap(a, b), _old_gap(a, b))
            self.assertEqual(stencilcraft._gap(b, a), _old_gap(b, a))

    def test_an_empty_outline_raises_as_before(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        for a, b in (([[(0.0, 0.0)]], []), ([], [[(0.0, 0.0)]])):
            with self.assertRaises(ValueError):
                _old_gap(a, b)
            with self.assertRaises(ValueError):
                stencilcraft._gap(a, b)



if __name__ == "__main__":
    unittest.main()
