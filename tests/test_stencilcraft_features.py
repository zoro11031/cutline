"""StencilCraft documents opened whole in Design: placed images, live text, nested groups,
outline-only tools, grid and snap, merging on Import, and a .2mf of an edited design.

The fixture tests/fixtures/stencilcraft/oracle/features.stencilcraft was written by
StencilCraft itself (README.txt there gives every step). Expected values are read off
its JSON: the image's place and size, the text, font and size, the compound square with
its hole, the groups, the grid.
"""

import base64
import dataclasses
import io
import json
import math
import pathlib
import tempfile
import unittest
from unittest import mock

from cutline import editor_model, importer, presets, stencilcraft, twomf

FEATURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "stencilcraft" / "oracle" / "features.stencilcraft"
FRAME = FEATURES.parent.parent / "stencil-frame.stencilcraft"
VINYL = presets.Preset("Glossy vinyl", "Settings you saved.", "measured",
                       dict(force=9, speed=5, passes=1, depth=1, blade_diameter_mm=0.9, lift_head=True),
                       "Clean cut checked.")


def fonts_available(*families):
    try:
        from cutline import design_text
        installed = {name.casefold() for name in design_text.installed_families()}
    except ValueError:
        return False
    return all(family.casefold() in installed for family in families)


class Scratch(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)

    def written(self, project, name="out.stencilcraft"):
        target = self.folder / name
        stencilcraft.save(target, project)
        return json.loads(target.read_text()), target

    def variant(self, change, name="variant.stencilcraft"):
        doc = json.loads(FEATURES.read_text())
        change(doc)
        target = self.folder / name
        target.write_text(json.dumps(doc))
        return target


class TestImages(Scratch):
    def test_a_placed_image_opens_in_its_place_and_goes_back_unchanged(self):
        project, notes = stencilcraft.to_project(FEATURES)
        (image,) = [s for s in project.shapes if s.kind == "Sticker"]
        # "x_mm": 55, "y_mm": 85, "width_mm": 30, "height_mm": 15, 80 x 40 px; never cut.
        self.assertEqual((image.x, image.y, image.width, image.height), (55.0, 85.0, 30.0, 15.0))
        self.assertEqual(image.sticker.image().size, (80, 40))
        self.assertEqual((image.action, image.contours), ("None", ()))
        self.assertIn("placed (printed, never cut)", notes)
        doc, _ = self.written(project)
        source = json.loads(FEATURES.read_text())["images"][0]
        (written,) = doc["images"]
        self.assertEqual({k: v for k, v in written.items() if k != "id"}, {k: v for k, v in source.items() if k != "id"})

    def test_an_image_cutline_cannot_read_is_kept_not_shown(self):
        from PIL import Image
        wide = io.BytesIO()
        Image.new("RGBA", (3300, 2)).save(wide, "PNG")      # wider than the 3,200 px a placed image may be
        encoded = base64.b64encode(wide.getvalue()).decode("ascii")
        target = self.variant(lambda doc: doc["images"][0].update(png_base64=encoded, width_px=3300, height_px=2))
        project, notes = stencilcraft.to_project(target)
        self.assertEqual([s for s in project.shapes if s.kind == "Sticker"], [])
        self.assertIn("is not shown", notes)
        doc, _ = self.written(project)
        self.assertEqual(doc["images"][0]["png_base64"], encoded)
        target = self.variant(lambda doc: doc["images"][0].update(png_base64="bm90IGFuIGltYWdl"), "junk.stencilcraft")
        project, notes = stencilcraft.to_project(target)
        self.assertIn("is not shown", notes)


@unittest.skipUnless(fonts_available("DejaVu Sans", "DejaVu Serif"), "DejaVu Sans and Serif are needed")
class TestText(Scratch):
    def test_live_text_opens_as_editable_text(self):
        project, notes = stencilcraft.to_project(FEATURES)
        texts = {s.text.value: s for s in project.shapes if s.kind == "Text"}
        self.assertEqual(sorted(texts), ["Ab", "Cut me"])
        # "size": 36 pt is 12.7 mm; DejaVu Serif "Bold" at 48 pt, centered.
        self.assertEqual((texts["Cut me"].text.family, texts["Cut me"].text.size_mm, texts["Cut me"].text.bold),
                         ("DejaVu Sans", 36 * 25.4 / 72, False))
        self.assertEqual((texts["Ab"].text.bold, texts["Ab"].text.align), (True, "center"))
        self.assertIn("2 text objects came in as editable text", notes)

    def test_unchanged_text_goes_back_exactly_and_edited_text_as_live_text(self):
        from cutline import design_text
        project, _notes = stencilcraft.to_project(FEATURES)
        doc, _ = self.written(project)
        source = json.loads(FEATURES.read_text())
        self.assertEqual([s.get("text") for s in doc["shapes"]], [s.get("text") for s in source["shapes"]])
        index = next(i for i, s in enumerate(project.shapes) if s.text and s.text.value == "Cut me")
        shapes, _ = design_text.edit(project, dataclasses.replace(project.shapes[index].text, value="Cut you"), index)
        doc, _ = self.written(dataclasses.replace(project, shapes=shapes), "edited.stencilcraft")
        (edited,) = [s["text"] for s in doc["shapes"] if s.get("text", {}).get("text") == "Cut you"]
        # Left-aligned and typed over the same start: the anchor stays at "x": 15, "y": 120.
        self.assertAlmostEqual(edited["x"], 15.0, delta=0.01)
        self.assertAlmostEqual(edited["y"], 120.0, delta=0.01)
        self.assertEqual((edited["font"], edited["size"]), ({"family": "DejaVu Sans", "style": "Book"}, 36.0))

    def test_text_cutline_cannot_reproduce_stays_an_outline_and_says_why(self):
        def missing_font(doc):
            next(s for s in doc["shapes"] if s.get("text", {}).get("text") == "Ab")["text"]["font"]["family"] = \
                "No Such Font Family"
        project, notes = stencilcraft.to_project(self.variant(missing_font))
        self.assertEqual([s.text.value for s in project.shapes if s.kind == "Text"], ["Cut me"])
        self.assertIn("No Such Font Family", notes)

        def turned(doc):
            next(s for s in doc["shapes"] if s.get("text", {}).get("text") == "Ab")["text"]["transform"] = \
                [0, 1, -1, 0, 0, 0]
        project, notes = stencilcraft.to_project(self.variant(turned, "turned.stencilcraft"))
        self.assertIn("a turn or scale since layout", notes)


class TestGroupsToolsAndView(Scratch):
    def test_nested_named_groups_go_back_as_they_were(self):
        project, _notes = stencilcraft.to_project(FEATURES)
        doc, _ = self.written(project)
        # "Inner" holds shapes 1 and 2; "Outer" holds the compound square (shape 7, written as 6
        # since the image is not a shape) and Inner.
        groups = {g["name"]: g for g in doc["groups"]}
        self.assertEqual(groups["Inner"]["children"], [{"shape": 1}, {"shape": 2}])
        self.assertEqual(groups["Outer"]["children"], [{"shape": 6}, {"group": groups["Inner"]["id"]}])

    def test_a_group_number_given_to_other_objects_does_not_take_the_old_name(self):
        project, _notes = stencilcraft.to_project(FEATURES)
        # Ungroup "Outer" (Cutline group 1) and give its number to a new rectangle.
        shapes = tuple(dataclasses.replace(s, group=None) if s.group == 1 else s for s in project.shapes)
        shapes += (editor_model.Shape("Rectangle", 150, 150, 10, 10, group=1),)
        doc, _ = self.written(dataclasses.replace(project, shapes=shapes))
        (group,) = doc["groups"]
        self.assertNotIn("name", group)
        self.assertEqual(group["children"], [{"shape": len(doc["shapes"])}])

    def test_outline_only_cuts_the_outline_with_its_holder_and_not_the_hole(self):
        drawing = importer.load(FEATURES)
        (outline,) = [p for p in drawing.paths if p.label == "cut 7|#112233"]
        # The 30 mm square from (20,60); its 14 mm hole from (28,68) is not cut.
        self.assertEqual(outline.points, ((20.0, 60.0), (50.0, 60.0), (50.0, 90.0), (20.0, 90.0)))
        self.assertEqual(outline.layer[-1], "Tool Holder 2 settings")
        project, _notes = stencilcraft.to_project(FEATURES)
        parts = [s for s in project.shapes if s.stroke == "#112233"]
        self.assertEqual([(s.action, s.holder) for s in parts], [("Cut", 2), ("None", None)])
        self.assertEqual(len({s.group for s in parts}), 1)
        doc, _ = self.written(project)
        source = next(s for s in json.loads(FEATURES.read_text())["shapes"] if s["id"] == 7)
        written = next(s for s in doc["shapes"] if s.get("production", {}).get("line_color") == "#112233")
        self.assertEqual((written["path"], written["production"]), (source["path"], source["production"]))

    def test_grid_and_snap_settings_reach_design_and_go_back(self):
        project, _notes = stencilcraft.to_project(FEATURES)
        # "grid": 12.5 mm, 4 subdivisions, visible; "snap": grid on, objects off.
        self.assertEqual(stencilcraft.view_settings(project),
                         {"spacing": 12.5, "divisions": 4, "style": "square", "shown": True, "snap": True, "smart": False})
        changed = stencilcraft.with_view(project, spacing=5, divisions=2, style="isometric", shown=False,
                                         snap=False, smart=True)
        doc, _ = self.written(changed)
        self.assertEqual(doc["grid"], {"spacing_mm": 5.0, "subdivisions": 2, "visible": False, "isometric": True})
        # Snap settings Design has no control for (points, guides, tolerance) stay as they were.
        self.assertEqual(doc["snap"], {"grid": False, "guides": True, "objects": True, "points": True,
                                       "spacing": True, "tolerance_mm": 2.0})


def cut_paths(paths):
    """Paths as a cutter follows them, in the order it cuts them, comparable across routes:
    points to a micrometer's thousandth, and whether each is closed."""
    return [(tuple((round(x, 6), round(y, 6)) for x, y in p.points), p.closed) for p in paths]


def M(x, y):
    return {"MoveTo": {"x": x, "y": y}}


def L(x, y):
    return {"LineTo": {"x": x, "y": y}}


def C(first, second, end):
    return {"CurveTo": [{"x": x, "y": y} for x, y in (first, second, end)]}


class TestDesignCutsWhatTheFileCuts(Scratch):
    """Design's Send and the file route (cutline cut --from, Send's Open) cut the same paths."""

    def frame(self, path, kerf_mm=0.0):
        """The stencil frame's first shape, alone in its cut pass, drawn as `path`."""
        doc = json.loads(FRAME.read_text())
        doc["shapes"] = doc["shapes"][:1]
        ident = doc["shapes"][0]["id"]
        for op in doc["operations"]:
            op["members"] = [ident] if op["kind"] == "cut" else []
        doc["shapes"][0]["path"] = path
        doc["kerf"] = {"width_mm": kerf_mm, "apply_to_exports": kerf_mm > 0}
        target = self.folder / "frame.stencilcraft"
        target.write_text(json.dumps(doc))
        return target, ident

    def routes(self, target, ident):
        """Shape `ident` as the cutter follows it, opened in Send and sent from Design. Both are
        read as drawn; the job applies the kerf the document asks for (job.build, with
        kerf.compensate_paths), so each route is compensated here the same way."""
        from cutline import kerf

        def as_cut(drawing, paths):
            if drawing.kerf is None:
                return paths
            return kerf.compensate_paths(paths, kerf.Setting(*drawing.kerf))[0]

        loaded = importer.load(target)
        sent = as_cut(loaded, [p for p in loaded.paths if p.label.split("|")[0].split(" ")[-1] == str(ident)])
        project, _notes = stencilcraft.to_project(target)
        parts = [s for s in project.shapes if s.extra and json.loads(s.extra).get("id") == ident]
        designed = editor_model.artwork(parts, project.width, project.height, layers=project.layers, kerf=project.kerf)
        return cut_paths(sent), cut_paths(as_cut(designed, designed.paths))

    def test_a_contour_drawn_on_after_a_close_is_not_dropped(self):
        # A square; a triangle drawn on after its ClosePath with no MoveTo, so from the square's
        # start (SVG's rule); and a second square.
        target, ident = self.frame([M(0, 0), L(10, 0), L(10, 10), L(0, 10), "ClosePath", L(30, 0), L(30, 10),
                                    "ClosePath", M(50, 50), L(60, 50), L(60, 60), L(50, 60), "ClosePath"])
        sent, designed = self.routes(target, ident)
        self.assertEqual(len(sent), 3)
        self.assertIn((((0.0, 0.0), (30.0, 0.0), (30.0, 10.0)), True), designed)
        self.assertIn((((50.0, 50.0), (60.0, 50.0), (60.0, 60.0), (50.0, 60.0)), True), designed)
        self.assertEqual(designed, sent)

    def test_a_hole_in_a_shape_with_an_open_line_shrinks_in_design_too(self):
        # A 60 mm square with a 30 mm square hole and an open line, kerf 1 mm applied.
        path = [M(20, 20), L(80, 20), L(80, 80), L(20, 80), "ClosePath",
                M(35, 35), L(65, 35), L(65, 65), L(35, 65), "ClosePath", M(10, 90), L(20, 90)]
        target, ident = self.frame(path, kerf_mm=1.0)
        sent, designed = self.routes(target, ident)
        # Half the kerf: the outline out to 19.5..80.5, the hole in to 35.5..64.5, the line as drawn.
        hole = {point for points, _closed in designed for point in points if 30 < point[0] < 70 and 30 < point[1] < 70}
        self.assertEqual(hole, {(35.5, 35.5), (64.5, 35.5), (64.5, 64.5), (35.5, 64.5)})
        self.assertIn((((10.0, 90.0), (20.0, 90.0)), False), designed)
        self.assertEqual(designed, sent)
        # Saved back to StencilCraft unchanged, the shape is the document's own path.
        doc, _ = self.written(stencilcraft.to_project(target)[0])
        self.assertEqual(doc["shapes"][0]["path"], path)

    def test_outline_only_with_an_open_line_leaves_the_hole_uncut_in_design_too(self):
        # The features document's shape 7 (tool 2, outline only: a 30 mm square and its 14 mm
        # hole) with an open line added.
        target = self.variant(lambda d: next(s for s in d["shapes"] if s["id"] == 7)["path"].extend(
            [M(100, 100), L(120, 100)]))
        sent, designed = self.routes(target, 7)
        self.assertEqual(designed, [(((20.0, 60.0), (50.0, 60.0), (50.0, 90.0), (20.0, 90.0)), True),
                                    (((100.0, 100.0), (120.0, 100.0)), False)])
        self.assertEqual(designed, sent)
        notes = stencilcraft.to_project(target)[1]
        self.assertIn("1 shape set to cut only their outer outline in StencilCraft came in as the outline", notes)

    def test_a_curve_whose_anchors_share_an_x_or_a_y_is_cut_as_a_curve(self):
        """A lens, an arch and an upright arch, each with its anchors on one horizontal or
        vertical line: Design cuts the curve, as the file route does, not the line between
        the anchors."""
        for name, path, axis, bulge in (
                ("lens", [M(10, 90), C((20, 100), (30, 100), (40, 90)), C((30, 80), (20, 80), (10, 90)), "ClosePath"],
                 1, (82.5, 97.5)),
                ("arch", [M(10, 90), C((20, 95), (30, 95), (40, 90))], 1, (90.0, 93.75)),
                ("upright arch", [M(90, 10), C((95, 20), (95, 30), (90, 40))], 0, (90.0, 93.75))):
            for kerf_mm in (0.0, 1.0):
                with self.subTest(name, kerf_mm=kerf_mm):
                    target, ident = self.frame(path, kerf_mm)
                    sent, designed = self.routes(target, ident)
                    self.assertEqual(designed, sent)
                    across = [point[axis] for points, _closed in designed for point in points]
                    if not kerf_mm:
                        self.assertAlmostEqual(min(across), bulge[0], places=6)
                        self.assertAlmostEqual(max(across), bulge[1], places=6)
        # An arch with one anchor 1 mm off the line still comes in as an editable curve.
        target, ident = self.frame([M(10, 90), C((20, 95), (30, 95), (40, 91))])
        (arch,) = [s for s in stencilcraft.to_project(target)[0].shapes if s.extra and json.loads(s.extra)["id"] == ident]
        self.assertTrue(arch.handles)

    def test_an_open_contour_between_closed_ones_is_cut_later_in_design(self):
        """Design cuts the same paths as the file route, but not in the same order when an
        open contour is drawn between closed ones: Design keeps a shape's closed contours as
        one object, so a hole stays a hole under the kerf, and cuts the open contour after
        them; the file route cuts them as drawn. docs/stencilcraft-format.md says so."""
        line = (((10.0, 90.0), (20.0, 90.0)), False)
        target, ident = self.frame([M(20, 20), L(80, 20), L(80, 80), L(20, 80), "ClosePath", M(10, 90), L(20, 90),
                                    M(35, 35), L(65, 35), L(65, 65), L(35, 65), "ClosePath"], kerf_mm=1.0)
        sent, designed = self.routes(target, ident)
        self.assertEqual(sorted(designed), sorted(sent))
        self.assertEqual((sent.index(line), designed.index(line)), (1, 2))

    def test_a_shape_of_open_contours_only_is_not_said_to_mix_open_and_closed(self):
        target, _ident = self.frame([M(10, 10), L(20, 10), M(10, 20), L(20, 20)])
        notes = stencilcraft.to_project(target)[1]
        self.assertIn("1 shape with several contours, some of them open, became grouped paths.", notes)
        self.assertNotIn("closed", notes)


class TestMerging(Scratch):
    def test_document_settings_not_merged_are_not_said_to_be_the_design_s_own(self):
        # features.stencilcraft has grid and snap settings; the stencil frame has neither.
        frame, _notes = stencilcraft.to_project(FRAME)
        _merged, _added, notes = editor_model.import_design(frame, FEATURES)
        self.assertIn("Features.stencilcraft's own document settings (grid, snap) were not merged; this design "
                      "keeps its own, or none where it has none.", notes)

    def test_import_adds_the_whole_design_on_its_own_layers(self):
        own = editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 5, 5, 10, 10, layer="Mine", group=1),),
                                   layers=(editor_model.Layer("Mine"),), kerf=editor_model.Kerf(0.3, True))
        merged, added, notes = editor_model.import_design(own, FEATURES)
        self.assertEqual([layer.name for layer in merged.layers], ["Mine", "cut", "engrave"])
        self.assertEqual(len(added), len(merged.shapes) - 1)
        self.assertIn("Sticker", {merged.shapes[i].kind for i in added})
        self.assertIn("Compound", {merged.shapes[i].kind for i in added})
        self.assertEqual(merged.kerf, own.kerf)
        # The imported groups are renumbered past this design's group 1.
        self.assertTrue(all(merged.shapes[i].group in (None, 2, 3, 4) for i in added))
        self.assertIn(2, {merged.shapes[i].group for i in added})

    def test_a_kerf_comes_with_the_import_only_when_the_design_has_none(self):
        bare = editor_model.Project(279.4, 215.9, ())
        merged, _added, notes = editor_model.import_design(bare, FRAME)
        self.assertEqual(merged.kerf, editor_model.Kerf(0.2, True))
        self.assertIn("takes stencil-frame.stencilcraft's kerf 0.2 mm", notes)
        own = dataclasses.replace(bare, kerf=editor_model.Kerf(0.5, False, "round"))
        merged, _added, notes = editor_model.import_design(own, FRAME)
        self.assertEqual(merged.kerf, own.kerf)
        self.assertIn("keeps its own kerf 0.5 mm", notes)
        self.assertIsNone(editor_model.import_design(bare, pathlib.Path("art.svg")))

    def test_imported_groups_keep_their_names_and_nesting_next_to_the_design_s_own(self):
        own = editor_model.Project(279.4, 215.9, tuple(
            editor_model.Shape("Rectangle", 5 + 20 * n, 5, 10, 10, group=n + 1) for n in range(3)))
        merged, _added, _notes = editor_model.import_design(own, FEATURES)
        doc, _ = self.written(merged)
        # The design's three groups stay unnamed; "Outer" holds the compound square (shape 7) and
        # "Inner", which holds shapes 1 and 2, as in the fixture.
        named = {g.get("name"): g for g in doc["groups"]}
        self.assertEqual(set(named), {None, "Inner", "Outer"})
        self.assertEqual(sum(1 for g in doc["groups"] if "name" not in g), 3)
        by_id = {s["id"]: s for s in doc["shapes"]}
        source = {s["id"]: s["path"] for s in json.loads(FEATURES.read_text())["shapes"]}
        self.assertEqual([by_id[c["shape"]]["path"] for c in named["Inner"]["children"]], [source[1], source[2]])
        self.assertEqual(named["Outer"]["children"][1], {"group": named["Inner"]["id"]})
        self.assertEqual(by_id[named["Outer"]["children"][0]["shape"]]["path"], source[7])

    def test_import_into_a_stencilcraft_design_keeps_both_documents_data(self):
        """Into a design opened from StencilCraft: the import's unreadable image, operations and
        groups are kept too, and its shape ids do not stand for the open design's."""
        junk = self.variant(lambda doc: doc["images"][0].update(png_base64="bm90IGFuIGltYWdl"), "junk.stencilcraft")
        frame, _notes = stencilcraft.to_project(FRAME)
        merged, _added, notes = editor_model.import_design(frame, junk)
        self.assertIn("kept for saving back", notes)
        doc, _ = self.written(merged)
        self.assertEqual([image["png_base64"] for image in doc["images"]], ["bm90IGFuIGltYWdl"])
        source = [s["path"] for s in json.loads(FRAME.read_text())["shapes"]] + \
            [s["path"] for s in json.loads(junk.read_text())["shapes"]]
        self.assertEqual([s["path"] for s in doc["shapes"]], source)

    def test_a_grouped_document_imported_into_one_with_its_own_groups_keeps_both_sets(self):
        """The features document imported into itself: its groups' ids move past the open
        design's, so both "Outer" groups hold their own "Inner" and both keep their names."""
        project, _notes = stencilcraft.to_project(FEATURES)
        merged, _added, _notes = editor_model.import_design(project, FEATURES)
        doc, _ = self.written(merged)
        ids = [g["id"] for g in doc["groups"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(sorted(g.get("name", "") for g in doc["groups"]), ["Inner", "Inner", "Outer", "Outer"])
        by_id = {g["id"]: g for g in doc["groups"]}
        paths = {s["id"]: s["path"] for s in doc["shapes"]}
        source = {s["id"]: s["path"] for s in json.loads(FEATURES.read_text())["shapes"]}
        outers = [g for g in doc["groups"] if g.get("name") == "Outer"]
        self.assertEqual(len({outer["children"][1]["group"] for outer in outers}), 2)
        for outer in outers:
            inner = by_id[outer["children"][1]["group"]]
            self.assertEqual(inner.get("name"), "Inner")
            self.assertEqual([paths[c["shape"]] for c in inner["children"]], [source[1], source[2]])
        self.assertEqual({g["name"] for g in doc["groups"]}, {"Inner", "Outer"})


class TestEditedDesignInAPackage(Scratch):
    def test_a_stencilcraft_design_edited_in_design_packs_as_its_project(self):
        project, _notes = stencilcraft.to_project(FEATURES)
        edited = dataclasses.replace(project, shapes=editor_model.move(project.shapes, (1,), 5, 0))
        target = self.folder / "edited.2mf"
        twomf.write(target, None, (VINYL,), "Glossy vinyl", edited)
        package = twomf.read(target)
        self.assertIsNone(package.stencilcraft)
        self.assertEqual(package.project, edited)      # kerf, layers, kept StencilCraft data and all
        doc, _ = self.written(package.project)
        self.assertEqual(len(doc["images"]), 1)


if __name__ == "__main__":
    unittest.main()
