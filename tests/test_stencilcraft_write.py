"""Writing StencilCraft documents, and opening them in Design and in a .2mf.

The oracle for all of this is StencilCraft itself: its nightly command-line
tool (stencilcraft-nightly-cli, SHA-256 61e9e31c…a6c2, run 2026-12-09) loaded
every document these tests write, and its SVG export of them is committed in
tests/fixtures/stencilcraft/oracle/ (README.txt there gives each command). The
tests cannot run that binary, so they compare against what it produced. Other
expected values are worked out from the fixtures' own JSON.
"""

import dataclasses
import json
import math
import pathlib
import tempfile
import unittest
import zipfile
from unittest import mock

from cutline import actions, cli, editor_model, importer, job, presets, stencilcraft, twomf
from cutline.importer import ImportError_, parse_path_d
from tests.exact_cuts import without_software_overcut

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "stencilcraft"
ORACLE = FIXTURES / "oracle"
S, L = editor_model.Shape, editor_model.Layer
KAPPA = 0.5522847498307936      # 4(sqrt 2 - 1)/3: a quarter circle as one cubic
VINYL = presets.Preset("Glossy vinyl", "Settings you saved.", "measured",
                       dict(force=9, speed=5, passes=1, depth=1, blade_diameter_mm=0.9, lift_head=True),
                       "Clean cut checked.")


def native_project():
    """A design using every kind of object Design has, layers with settings, a group,
    guides and a kerf. oracle/native.svg is StencilCraft's export of this, written."""
    handles = ((), ((0.3, -0.4), (0.7, -0.4), False), ())
    shapes = (
        S("Rectangle", 10, 10, 40, 30, stroke="#ff0000", fill="#00ff00", layer="Vinyl", name="box"),
        S("Rounded rectangle", 60, 10, 40, 30, radius=6, rotation=30, layer="Vinyl", holder=2, group=1),
        S("Ellipse", 110, 10, 50, 30, flip_x=True, rotation=-20, layer="Vinyl", line_width_mm=0.8),
        S("Line", 10, 60, 60, 20, action="Score", layer="Folds"),
        S("Path", 80, 60, 50, 30, points=((0, 1), (0.5, 0), (1, 1)), closed=True, handles=handles, layer="Vinyl",
          gradient=("#0000ff", 30), fill="#ffff00", rotation=15),
        dataclasses.replace(editor_model.compound_shape((((10, 100), (60, 100), (60, 150), (10, 150)),
                                                         ((20, 110), (50, 110), (50, 140), (20, 140)))),
                            layer="Vinyl", group=1),
        S("Rectangle", 120, 110, 20, 20, visible=False, locked=True, layer="Hidden", action="None"),
    )
    layers = (L("Vinyl", material="Glossy vinyl", overrides=(("passes", 2),)), L("Folds", holder=2),
              L("Hidden", visible=False, locked=True))
    return editor_model.Project(200, 180, shapes, guides=(("h", 20.0), ("v", 75.0)), layers=layers,
                                kerf=editor_model.Kerf(0.3, False, "round", 4.0))


def contours(path_elements):
    """Path elements flattened the way the reader flattens them."""
    return stencilcraft._contours(stencilcraft._elements(path_elements, "test"), 0.025)


def svg_contours(svg):
    import re
    return [sub for d in re.findall(r'<path d="([^"]+)"', svg) for sub in parse_path_d(d)]


def gap(a, b):
    """Largest distance from a vertex of either polyline to the nearest vertex of the other."""
    return max(max(min(math.dist(p, q) for q in b) for p in a), max(min(math.dist(p, q) for q in a) for p in b))


class Scratch(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)


class TestWriting(Scratch):
    def written(self, project):
        target = self.folder / "out.stencilcraft"
        stencilcraft.save(target, project)
        return json.loads(target.read_text()), target

    def test_the_document_is_version_2_with_the_board_and_reads_back(self):
        doc, target = self.written(native_project())
        self.assertEqual(doc["stencilcraft"], {"name": "stencilcraft", "version": 2})
        self.assertEqual(doc["board"], {"width_mm": 200.0, "height_mm": 180.0})
        self.assertEqual(len(stencilcraft.read(target).shapes), 7)

    def test_stencilcraft_draws_what_cutline_wrote(self):
        """oracle/native.svg is StencilCraft's own SVG export of this design as Cutline writes it.
        Every path StencilCraft drew matches one written here, to the 9 decimals it prints."""
        doc, _ = self.written(native_project())
        theirs = svg_contours((ORACLE / "native.svg").read_text())
        # StencilCraft's SVG lists paths operation by operation, in member order.
        by_id = {shape["id"]: shape for shape in doc["shapes"]}
        ours = [c for op in doc["operations"] for m in op["members"] if not by_id[m].get("hidden")
                for c in contours(by_id[m]["path"])]
        self.assertEqual(len(theirs), len(ours))
        for (points, closed), (mine, my_closed) in zip(theirs, ours):
            self.assertEqual(closed, my_closed)
            self.assertLess(gap(points, mine), 1e-6)

    def test_a_rounded_rectangle_keeps_true_arcs(self):
        doc, _ = self.written(editor_model.Project(100, 100, (S("Rounded rectangle", 10, 20, 40, 30, radius=5),)))
        path = doc["shapes"][0]["path"]
        # Clockwise from the top edge: (15,20) to (45,20), then a quarter circle of radius 5 to (50,25)
        # whose handles lie KAPPA * 5 along the tangents.
        self.assertEqual(path[0], {"MoveTo": {"x": 15.0, "y": 20.0}})
        self.assertEqual(path[1], {"LineTo": {"x": 45.0, "y": 20.0}})
        corner = path[2]["CurveTo"]
        self.assertAlmostEqual(corner[0]["x"], 45 + 5 * KAPPA, places=9)
        self.assertEqual((corner[0]["y"], corner[1]["x"]), (20.0, 50.0))
        self.assertAlmostEqual(corner[1]["y"], 25 - 5 * KAPPA, places=9)
        self.assertEqual(corner[2], {"x": 50.0, "y": 25.0})
        self.assertEqual(sum(1 for e in path if isinstance(e, dict) and "CurveTo" in e), 4)
        self.assertEqual(path[-1], "ClosePath")

    def test_an_ellipse_is_four_arcs_through_its_extremes(self):
        doc, _ = self.written(editor_model.Project(100, 100, (S("Ellipse", 10, 20, 60, 40),)))
        path = doc["shapes"][0]["path"]
        ends = [path[0]["MoveTo"]] + [e["CurveTo"][2] for e in path[1:5]]
        # Center (40,40), radii 30 and 20.
        self.assertEqual([(p["x"], p["y"]) for p in ends], [(70, 40), (40, 60), (10, 40), (40, 20), (70, 40)])
        for x, y in contours(path)[0][0]:
            # The four-cubic circle is within 0.03 % of the radius.
            self.assertAlmostEqual(math.hypot((x - 40) / 30, (y - 40) / 20), 1.0, delta=0.0003)

    def test_a_path_keeps_its_handles_and_a_rotation_moves_them_exactly(self):
        handles = ((), ((0.25, -0.5), (0.75, -0.5), False), ())
        shape = S("Path", 0, 0, 40, 20, points=((0, 1), (0.5, 0), (1, 1)), closed=False, handles=handles)
        doc, _ = self.written(editor_model.Project(100, 100, (shape,)))
        # Anchors (0,20), (20,0), (40,20); anchor 2's handles at (10,-10) and (30,-10).
        self.assertEqual(doc["shapes"][0]["path"], [
            {"MoveTo": {"x": 0.0, "y": 20.0}},
            {"CurveTo": [{"x": 0.0, "y": 20.0}, {"x": 10.0, "y": -10.0}, {"x": 20.0, "y": 0.0}]},
            {"CurveTo": [{"x": 30.0, "y": -10.0}, {"x": 40.0, "y": 20.0}, {"x": 40.0, "y": 20.0}]}])
        turned = dataclasses.replace(shape, rotation=90)
        doc, _ = self.written(editor_model.Project(100, 100, (turned,)))
        # A quarter turn about the center (20,10): (x, y) -> (30 - y, x - 10).
        self.assertEqual(doc["shapes"][0]["path"][0], {"MoveTo": {"x": 10.0, "y": -10.0}})
        self.assertEqual(doc["shapes"][0]["path"][1]["CurveTo"][1], {"x": 40.0, "y": 0.0})

    def test_layers_operations_and_settings(self):
        doc, _ = self.written(native_project())
        self.assertEqual([(l["name"], l["visible"], l.get("locked", False), l["members"]) for l in doc["layers"]],
                         [("Vinyl", True, False, [1, 2, 3, 5, 6]), ("Folds", True, False, [4]),
                          ("Hidden", False, True, [7])])
        self.assertEqual([(op["name"], op["kind"], op["members"], op.get("settings")) for op in doc["operations"]],
                         [("Vinyl", "cut", [1, 2, 3, 5, 6], {"passes": 2}), ("Folds score", "score", [4], None)])
        shapes = doc["shapes"]
        self.assertEqual(shapes[0]["production"], {"line_color": "#ff0000", "fill_color": "#00ff00"})
        self.assertEqual(shapes[1]["production"], {"send": "tool2"})
        self.assertEqual(shapes[2]["production"], {"stroke_width_mm": 0.8})
        # Cutline's gradient angle runs top to bottom at 90°, StencilCraft's bottom to top.
        self.assertEqual(shapes[4]["production"]["fill_gradient"], {"from": "#ffff00", "to": "#0000ff",
                                                                    "angle_deg": -30.0})
        self.assertEqual((shapes[6].get("hidden"), shapes[6].get("locked")), (True, True))
        self.assertEqual(doc["groups"], [{"id": 1, "children": [{"shape": 2}, {"shape": 6}]}])
        self.assertEqual(doc["guides"], [{"axis": "horizontal", "position_mm": 20.0},
                                         {"axis": "vertical", "position_mm": 75.0}])
        self.assertEqual(doc["kerf"], {"width_mm": 0.3, "apply_to_exports": False})
        self.assertEqual(doc["cutline"], {"version": 1, "names": {"1": "box"},
                                          "layers": {"Vinyl": {"material": "Glossy vinyl", "overrides": [["passes", 2]]},
                                                     "Folds": {"holder": 2}},
                                          "kerf": {"join": "round", "limit": 4.0}})

    def test_reading_it_back_restores_the_design(self):
        _, target = self.written(native_project())
        project, _notes = stencilcraft.to_project(target)
        original = native_project()
        self.assertEqual(project.layers, original.layers)
        self.assertEqual(project.kerf, original.kerf)
        self.assertEqual(project.guides, original.guides)
        self.assertEqual([(s.name, s.layer, s.action, s.holder, s.visible, s.locked, s.stroke, s.fill)
                          for s in project.shapes],
                         [(s.name, s.layer, s.action, s.holder, s.visible, s.locked, s.stroke, s.fill)
                          for s in original.shapes])
        self.assertEqual([s.group for s in project.shapes], [None, 1, None, None, None, 1, None])

    def test_a_failed_save_leaves_the_old_file(self):
        target = self.folder / "keep.stencilcraft"
        target.write_text("old")
        with mock.patch.object(stencilcraft, "read", side_effect=ImportError_("unreadable")):
            with self.assertRaises(ImportError_):
                stencilcraft.save(target, native_project())
        self.assertEqual(target.read_text(), "old")
        with mock.patch.object(stencilcraft.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                stencilcraft.save(target, native_project())
        self.assertEqual(target.read_text(), "old")
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["keep.stencilcraft"])


class TestRoundTrip(Scratch):
    def test_stencilcraft_documents_come_back_unchanged(self):
        """Opened in Design and saved, every shape's path, layer and operation kind is the
        fixture's own. StencilCraft loaded each written file without a warning and exported
        the same SVG paths as from the original (oracle check, 2026-12-09)."""
        for name in ("starter", "poster", "stencil-frame", "editor-rosette"):
            with self.subTest(name):
                source = json.loads((FIXTURES / f"{name}.stencilcraft").read_text())
                project, _notes = editor_model.open_design(FIXTURES / f"{name}.stencilcraft")
                target = self.folder / f"{name}.stencilcraft"
                editor_model.save_design(target, project)
                written = json.loads(target.read_text())
                self.assertEqual(written["board"], source["board"])
                self.assertEqual(written["kerf"], source["kerf"])
                self.assertEqual([s["path"] for s in written["shapes"]], [s["path"] for s in source["shapes"]])
                ids = {s["id"]: n for n, s in enumerate(source["shapes"], 1)}
                self.assertEqual([(l["name"], l["members"]) for l in written["layers"]],
                                 [(l["name"], [ids[m] for m in l["members"]]) for l in source["layers"]])
                kinds = {ids[m]: op["kind"] for op in source["operations"] for m in op.get("members", [])}
                self.assertEqual({m: op["kind"] for op in written["operations"] for m in op["members"]}, kinds)

    def test_a_moved_shape_is_written_where_it_is_now(self):
        project, _notes = editor_model.open_design(FIXTURES / "starter.stencilcraft")
        moved = editor_model.move(project.shapes, (0,), 5, 0)
        target = self.folder / "moved.stencilcraft"
        editor_model.save_design(target, dataclasses.replace(project, shapes=moved))
        path = json.loads(target.read_text())["shapes"][0]["path"]
        # The starter's square ran 10..60; moved 5 mm right it runs 15..65.
        self.assertEqual([tuple(e[k].values()) for e in path[:4] for k in e],
                         [(15.0, 10.0), (65.0, 10.0), (65.0, 60.0), (15.0, 60.0)])

    def test_a_design_keeps_its_kerf_and_stencilcraft_data_in_its_project_file(self):
        project, _notes = editor_model.open_design(FIXTURES / "stencil-frame.stencilcraft")
        target = self.folder / "frame.scc-template"
        editor_model.save_project(target, project)
        document = json.loads(target.read_text())
        self.assertEqual(document["version"], 13)
        self.assertEqual(document["kerf"], {"width_mm": 0.2, "apply": True, "join": "miter", "limit": 4.0})
        self.assertEqual(editor_model.load_project(target), project)
        document["version"] = 12
        with self.assertRaises(ValueError):
            editor_model.project_from_document(document)
        document.update(version=13, kerf={"width_mm": 50, "apply": True, "join": "miter", "limit": 4})
        with self.assertRaisesRegex(ValueError, "kerf width"):
            editor_model.project_from_document(document)

    def test_the_cli_exports_a_design_and_sets_its_kerf(self):
        design = self.folder / "native.scc-template"
        editor_model.save_project(design, native_project())
        target = self.folder / "native.stencilcraft"
        with mock.patch.object(cli, "say"), mock.patch.object(cli, "warn"):
            self.assertEqual(cli.main(["export", str(design), str(target), "--kerf", "0.25", "--kerf-apply"]), 0)
        doc = json.loads(target.read_text())
        self.assertEqual(doc["kerf"], {"width_mm": 0.25, "apply_to_exports": True})
        with mock.patch.object(cli, "say"), mock.patch.object(cli, "warn"), self.assertRaises(SystemExit):
            cli.main(["export", str(design), str(target), "--kerf", "11"])


class TestPackage(Scratch):
    def setUp(self):
        without_software_overcut(self)
        super().setUp()
        patcher = mock.patch.object(presets, "user_dir", return_value=self.folder / "presets")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.package = self.folder / "design.2mf"

    def layered(self):
        """A StencilCraft document written by Cutline, its Vinyl layer cutting with Glossy vinyl
        and its Folds layer with tool holder 2."""
        target = self.folder / "layered.stencilcraft"
        stencilcraft.save(target, native_project())     # its rounded rectangle has tool holder 2 of its own
        return target

    def test_a_package_holds_the_document_byte_for_byte_as_version_3(self):
        source = FIXTURES / "editor-rosette.stencilcraft"
        twomf.write(self.package, source.read_bytes(), (VINYL,), "Glossy vinyl")
        with zipfile.ZipFile(self.package) as archive:
            self.assertEqual(sorted(archive.namelist()), ["design.stencilcraft", "manifest.json", "materials/01.json"])
            manifest = json.loads(archive.read("manifest.json"))
        self.assertEqual((manifest["version"], manifest["stencilcraft"]), (3, "design.stencilcraft"))
        self.assertNotIn("design", manifest)
        self.assertEqual(twomf.read(self.package).stencilcraft, source.read_bytes())

    def test_opening_a_package_gives_what_opening_the_document_gives(self):
        source = FIXTURES / "editor-rosette.stencilcraft"
        twomf.write(self.package, source.read_bytes(), (VINYL,), "Glossy vinyl")
        packed, direct = importer.load(self.package), importer.load(source)
        self.assertEqual(packed.paths, direct.paths)
        self.assertEqual(packed.warnings, direct.warnings)
        # Its layers have no settings of their own, so it sends as one job, as the document would.
        self.assertIsNone(twomf.read(self.package).project)

    def test_a_layered_design_sends_by_layer_with_its_layer_material(self):
        presets.save(VINYL)
        source = self.layered()
        with mock.patch.object(cli, "say"):
            self.assertEqual(cli.main(["pack", str(source), str(self.package)]), 0)
        package = twomf.read(self.package)
        self.assertEqual([m.name for m in package.materials], ["Glossy vinyl"])
        self.assertEqual(package.stencilcraft, source.read_bytes())
        with mock.patch.object(job, "build", wraps=job.build) as build, mock.patch.object(cli, "say"), \
                mock.patch.object(cli, "warn"):
            self.assertEqual(cli.main(["cut", "--from", str(self.package), "--dry-run", "--no-registration",
                                       "--mark-inset", "3.5"]), 0)
        self.assertEqual(build.call_args.kwargs["send_mode"], "layer")
        assignments = {a.key: (a.preset, a.holder, a.overrides) for a in build.call_args.kwargs["assignments"]}
        self.assertEqual(assignments["Vinyl"], ("Glossy vinyl", None, (("passes", 2),)))
        self.assertEqual(assignments["Folds"][1], 2)
        # The rounded rectangle's own holder: Send's Tool Holder 2 settings, cut with holder 2.
        self.assertEqual(assignments["Vinyl / Tool Holder 2 settings"][0], actions.HOLDER_SETTINGS[2])
        plan = job.build(**build.call_args.kwargs)
        holders = {group.key: group.settings.holder for group in plan.action_groups}
        self.assertEqual(holders["Vinyl / Tool Holder 2 settings"], 2)

    def test_packages_made_before_still_open(self):
        studio3 = pathlib.Path(__file__).parent / "fixtures" / "studio3" / "letter-catan-v2.studio3"
        twomf.write(self.package, studio3.read_bytes(), (VINYL,), "Glossy vinyl")
        self.assertEqual(twomf.read(self.package).studio3, studio3.read_bytes())
        project = editor_model.Project(100, 100, (S("Rectangle", 10, 10, 20, 20),))
        twomf.write(self.package, None, (VINYL,), "Glossy vinyl", project)
        with zipfile.ZipFile(self.package) as archive:
            self.assertEqual(json.loads(archive.read("manifest.json"))["version"], 2)
        self.assertEqual(twomf.read(self.package).project, project)

    def manifest_package(self, manifest, members):
        with zipfile.ZipFile(self.package, "w") as archive:
            archive.writestr("manifest.json", json.dumps(manifest))
            archive.writestr("materials/01.json", json.dumps(dataclasses.asdict(VINYL)))
            for name, data in members.items():
                archive.writestr(name, data)
        return self.package

    def test_malformed_packages_are_refused(self):
        doc = (FIXTURES / "starter.stencilcraft").read_bytes()
        base = {"format": "cutline-2mf", "version": 3, "materials": ["materials/01.json"], "selected": "Glossy vinyl"}
        studio3 = (pathlib.Path(__file__).parent / "fixtures" / "studio3" / "letter-catan-v2.studio3").read_bytes()
        cases = {
            "both designs": (dict(base, stencilcraft="design.stencilcraft", design="design.studio3"),
                             {"design.stencilcraft": doc, "design.studio3": studio3}),
            "neither": (base, {}),
            "another name": (dict(base, stencilcraft="Design.stencilcraft"), {"Design.stencilcraft": doc}),
            "a path": (dict(base, stencilcraft="../design.stencilcraft"), {"../design.stencilcraft": doc}),
            "member missing": (dict(base, stencilcraft="design.stencilcraft"), {}),
            "in an older version": (dict(base, version=2, stencilcraft="design.stencilcraft", project="p.json"),
                                    {"design.stencilcraft": doc}),
            "newer version": (dict(base, version=4, stencilcraft="design.stencilcraft"), {"design.stencilcraft": doc}),
            "not a document": (dict(base, stencilcraft="design.stencilcraft"), {"design.stencilcraft": b"{nope"}),
        }
        for name, (manifest, members) in cases.items():
            with self.subTest(name), self.assertRaises(twomf.TwoMFError):
                twomf.read(self.manifest_package(manifest, members))
        with self.assertRaisesRegex(twomf.TwoMFError, "version 4; this Cutline reads versions 1, 2, 3"):
            twomf.read(self.manifest_package(*cases["newer version"]))

    def test_a_package_whose_layer_overrides_are_not_pairs_opens_without_them(self):
        # Cutline's own member is untrusted in a package too: "overrides": 5 once raised
        # TypeError out of twomf.read, a traceback from cut --from.
        doc = json.loads((FIXTURES / "starter.stencilcraft").read_text())
        name = doc["layers"][0]["name"]
        manifest = {"format": "cutline-2mf", "version": 3, "materials": ["materials/01.json"],
                    "selected": "Glossy vinyl", "stencilcraft": "design.stencilcraft"}
        for overrides in (5, [[{}, 1]]):
            doc["cutline"] = {"version": 1, "layers": {name: {"overrides": overrides}}}
            package = self.manifest_package(manifest, {"design.stencilcraft": json.dumps(doc)})
            with self.subTest(overrides=overrides):
                self.assertIsNone(twomf.read(package).project)     # no layer keeps settings of its own
                with mock.patch.object(cli, "say"), mock.patch.object(cli, "warn"):
                    self.assertEqual(cli.main(["cut", "--from", str(package), "--dry-run", "--no-registration",
                                               "--mark-inset", "3.5"]), 0)

    def test_an_oversized_document_is_refused_before_it_is_read(self):
        doc = (FIXTURES / "starter.stencilcraft").read_bytes()
        manifest = {"format": "cutline-2mf", "version": 3, "materials": ["materials/01.json"],
                    "selected": "Glossy vinyl", "stencilcraft": "design.stencilcraft"}
        with zipfile.ZipFile(self.package, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest))
            archive.writestr("materials/01.json", json.dumps(dataclasses.asdict(VINYL)))
            # Compressed, this is a few kilobytes; unpacked it is over the 1 KiB cap below.
            archive.writestr("design.stencilcraft", doc[:-2] + b" " * 4096 + doc[-2:])
        with mock.patch.object(stencilcraft, "MAX_BYTES", 1024), \
                mock.patch.object(stencilcraft, "read", side_effect=AssertionError("parsed")):
            with self.assertRaisesRegex(twomf.TwoMFError, "larger than"):
                twomf.read(self.package)

    def test_cut_dry_run_from_a_packed_document(self):
        source = FIXTURES / "starter.stencilcraft"
        twomf.write(self.package, source.read_bytes(), (VINYL,), "Glossy vinyl")
        target = self.folder / "starter.bin"
        with mock.patch.object(cli, "say"), mock.patch.object(cli, "warn"):
            self.assertEqual(cli.main(["cut", "--from", str(self.package), "--no-registration", "--mark-inset", "3.5",
                                       "--dry-run", "--dump", str(target)]), 0)
        from cutline import verify
        boxes = verify.decode(target.read_bytes()).path_bboxes()
        # The starter's two cut shapes: x 10..85, y 10..60.
        self.assertEqual(len(boxes), 2)
        self.assertAlmostEqual(max(b.x + b.w for b in boxes) - min(b.x for b in boxes), 75.0, delta=0.05)
        self.assertAlmostEqual(max(b.y + b.h for b in boxes) - min(b.y for b in boxes), 50.0, delta=0.05)


class TestWhatSavingKeeps(Scratch):
    """Saving as .stencilcraft either writes a thing or names it in the notes, and a design
    opened and saved again keeps what Design does not show."""

    def variant(self, change, name):
        doc = json.loads((ORACLE / "features.stencilcraft").read_text())
        change(doc)
        target = self.folder / name
        target.write_text(json.dumps(doc))
        return target

    def test_a_traced_sticker_is_written_as_its_image_and_its_cut_outline(self):
        project, _notes = stencilcraft.to_project(ORACLE / "features.stencilcraft")
        image = next(s for s in project.shapes if s.kind == "Sticker")
        # A traced sticker: the image with a cut outline round it (as sticker_trace makes one),
        # its contours in the object's own 0..1 frame.
        ring = ((55.0, 85.0), (85.0, 85.0), (85.0, 100.0), (55.0, 100.0))
        traced = dataclasses.replace(image, contours=(((0, 0), (1, 0), (1, 1), (0, 1)),), action="Cut", extra="")
        target = self.folder / "traced.stencilcraft"
        notes = stencilcraft.save(target, editor_model.Project(200, 200, (traced,)))
        doc = json.loads(target.read_text())
        self.assertEqual(notes, [])
        (written,) = doc["images"]
        self.assertEqual((written["x_mm"], written["y_mm"], written["width_mm"], written["height_mm"]),
                         (55.0, 85.0, 30.0, 15.0))
        self.assertEqual(written["png_base64"], image.sticker.png)
        (outline,) = doc["shapes"]
        self.assertEqual(contours(outline["path"]), [(ring, True)])
        self.assertEqual([op["members"] for op in doc["operations"] if op["kind"] == "cut"], [[outline["id"]]])

    def test_guide_and_hidden_operations_go_back_as_they_were(self):
        """features.stencilcraft's operation 2 (engrave, holding shape 3) made a Guide, then
        hidden: the shape opens as None, and the operation is written back with it."""
        for label, change, expected in (
                ("guide", lambda doc: doc["operations"][1].update(kind="guide"), ("guide", True)),
                ("hidden", lambda doc: doc["operations"][1].update(visible=False), ("engrave", False))):
            with self.subTest(label):
                project, _notes = editor_model.open_design(self.variant(change, f"{label}.stencilcraft"))
                target = self.folder / f"{label}-saved.stencilcraft"
                editor_model.save_design(target, project)
                doc = json.loads(target.read_text())
                (kept,) = [op for op in doc["operations"] if op["kind"] == "guide" or op.get("visible") is False]
                self.assertEqual(kept["name"], "engrave")
                self.assertEqual((kept["kind"], kept.get("visible", True)), expected)
                # Shape 3 is the third shape written.
                self.assertEqual(kept["members"], [3])
                self.assertEqual(doc["shapes"][2]["path"], json.loads(
                    (ORACLE / "features.stencilcraft").read_text())["shapes"][2]["path"])

    def test_a_layer_with_cut_off_keeps_its_objects_actions(self):
        project = editor_model.Project(200, 200, (S("Rectangle", 10, 10, 20, 20, layer="A"),
                                                  S("Line", 40, 40, 20, 0, action="Score", layer="A")),
                                       layers=(L("A", cut=False),))
        target = self.folder / "cut-off.stencilcraft"
        stencilcraft.save(target, project)
        # StencilCraft does not send the layer: its operations are hidden.
        self.assertEqual([op.get("visible") for op in json.loads(target.read_text())["operations"]], [False, False])
        back, _notes = stencilcraft.to_project(target)
        self.assertEqual([s.action for s in back.shapes], ["Cut", "Score"])
        self.assertEqual(back.layers, project.layers)
        # Cut switched back on, they cut, and the hidden operations are not written twice.
        on = dataclasses.replace(back, layers=(L("A"),))
        stencilcraft.save(target, on)
        doc = json.loads(target.read_text())
        self.assertEqual([(op["kind"], op.get("visible", True), op["members"]) for op in doc["operations"]],
                         [("cut", True, [1]), ("score", True, [2])])

    def test_a_shape_at_none_stays_none_through_saves_with_its_layer_s_cut_off(self):
        """Only what Cutline hid for a layer's Cut being off is given its action back: a shape
        in a hidden cut operation of the document's own opens at None and stays None, however
        often it is saved and opened with its layer's Cut off, while the layer's Cut objects
        keep theirs."""
        # The features document's "engrave" operation (shape 3, on layer "engrave") made a
        # hidden cut; the layer also holds the two texts, which are in the visible cut operation.
        target = self.variant(lambda doc: doc["operations"][1].update(kind="cut", visible=False), "hidden.stencilcraft")
        project, _notes = stencilcraft.to_project(target)
        actions = [s.action for s in project.shapes]
        index = next(i for i, s in enumerate(project.shapes) if s.extra and json.loads(s.extra).get("id") == 3)
        self.assertEqual(actions[index], "None")
        self.assertIn("Cut", [s.action for s in project.shapes if s.layer == "engrave"])
        for cycle in range(3):
            off = dataclasses.replace(project, layers=tuple(dataclasses.replace(layer, cut=layer.name != "engrave")
                                                            for layer in project.layers))
            stencilcraft.save(target, off)
            project, _notes = stencilcraft.to_project(target)
            with self.subTest(cycle=cycle):
                self.assertEqual([s.action for s in project.shapes], actions)
                self.assertEqual([layer.cut for layer in project.layers], [True, False])

    def test_a_kerf_wider_than_cutline_takes_is_kept_not_used(self):
        """A 15 mm kerf: Design does not use it, says so, and writes it back to StencilCraft;
        its project file opens again."""
        source = self.variant(lambda doc: doc["kerf"].update(width_mm=15.0, apply_to_exports=True), "wide.stencilcraft")
        project, notes = editor_model.open_design(source)
        self.assertIsNone(project.kerf)
        self.assertIn("kerf of 15 mm is not used", notes)
        target = self.folder / "wide.scc-template"
        editor_model.save_design(target, project)
        self.assertEqual(editor_model.load_project(target), project)
        written = self.folder / "wide-saved.stencilcraft"
        editor_model.save_design(written, project)
        self.assertEqual(json.loads(written.read_text())["kerf"], {"width_mm": 15.0, "apply_to_exports": True})
        # A kerf set in Design is the one written.
        editor_model.save_design(written, dataclasses.replace(project, kerf=editor_model.Kerf(0.2, False)))
        self.assertEqual(json.loads(written.read_text())["kerf"], {"width_mm": 0.2, "apply_to_exports": False})


if __name__ == "__main__":
    unittest.main()
