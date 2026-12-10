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
        # "size": 36 pt is 12.7 mm; DejaVu Serif "Bold" at 48 pt, centred.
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


class TestMerging(Scratch):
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
