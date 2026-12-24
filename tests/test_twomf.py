"""The .2mf package: a Studio3 design carried with the materials it cuts with."""

import dataclasses
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from cutline import actions, cli, editor_model, graphtec, importer, job, preset_files, presets, sources, twomf

STUDIO3 = Path(__file__).parent / "fixtures" / "studio3" / "letter-catan-v2.studio3"
VINYL = presets.Preset("Glossy vinyl", "Settings you saved.", "measured",
                       dict(force=9, speed=5, passes=1, depth=1, blade_diameter_mm=0.9, lift_head=True),
                       "Clean cut checked.")


class TestTwoMF(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder))
        patcher = mock.patch.object(presets, "user_dir", return_value=self.folder / "presets")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.package = self.folder / "deck.2mf"

    def write(self, *materials, selected="Glossy vinyl"):
        twomf.write(self.package, STUDIO3.read_bytes(), materials or (VINYL,), selected)
        return self.package

    def test_round_trip_keeps_design_and_material(self):
        package = twomf.read(self.write())
        self.assertEqual(package.studio3, STUDIO3.read_bytes())
        self.assertEqual(package.materials, (VINYL,))
        self.assertEqual(package.selected, "Glossy vinyl")

    def test_damaged_lzma_packages_are_refused(self):
        package = twomf.read(self.write())
        with zipfile.ZipFile(self.package) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        with zipfile.ZipFile(self.package, "w", zipfile.ZIP_LZMA) as archive:
            for name, data in members.items():
                archive.writestr(name, data)
            at = archive.getinfo(twomf.DESIGN).header_offset
        self.assertEqual(twomf.read(self.package), package)
        data = bytearray(self.package.read_bytes())
        start = at + 30 + len(twomf.DESIGN) + 9     # past the header, the name and LZMA's own properties
        data[start:start + 64] = b"\xff" * 64
        self.package.write_bytes(data)
        with self.assertRaisesRegex(twomf.TwoMFError, "Could not read the .2mf package"):
            twomf.read(self.package)

    def test_a_deeply_nested_presets_file_is_refused(self):
        path = self.folder / "presets.json"
        path.write_text("[" * 200_000)
        with self.assertRaisesRegex(preset_files.PresetFileError, "nested too deeply"):
            preset_files.read(path)

    def test_plain_presets_and_packages_keep_the_older_file_shape(self):
        plain = dataclasses.replace(VINYL, settings=dict(VINYL.settings, pass_stages=()))
        saved = presets.save(plain)
        self.assertNotIn("pass_stages", json.loads(saved.read_text())["settings"])
        packaged = twomf.read(self.write(plain)).materials[0]
        self.assertNotIn("pass_stages", packaged.settings)
        self.assertEqual(packaged.cut_settings(), plain.cut_settings())

    def test_pass_stages_survive_packaging_and_install_as_a_material(self):
        stages = (graphtec.PassStage(6, 5, 1), graphtec.PassStage(14, 3, 3, 2), graphtec.PassStage(12, 2, 2))
        settings = VINYL.cut_settings().with_stages(stages)
        staged = dataclasses.replace(VINYL, settings=dataclasses.asdict(settings))
        name = twomf.install(twomf.read(self.write(staged)))
        self.assertEqual(presets.get(name).cut_settings().stages(), stages)
        self.assertEqual([group.settings.force for group in job.build(preset_name=name).action_groups],
                         [6, 14, 12])

    def test_unusable_pass_stages_are_rejected_before_install(self):
        stage = dict(force=12, speed=5, depth=2)
        valid = twomf.material(dict(name="Good", settings=dict(passes=2, depth=6, pass_stages=[stage])), "preset")
        self.assertEqual(valid.cut_settings().stages()[0], graphtec.PassStage(12, 5, 2))
        for invalid in (None, {}, [12], [dict(stage, passes=0)], [dict(stage, depth=11)],
                        [dict(stage, force=True)], [dict(stage, speed=31)], [dict(stage, extra=1)],
                        [stage, stage]):
            with self.subTest(stages=invalid), self.assertRaises(twomf.TwoMFError):
                twomf.material(dict(name="Bad", settings=dict(passes=2, depth=6, pass_stages=invalid)), "preset")

    def test_open_imports_the_same_paths_as_the_studio3(self):
        self.assertEqual(importer.load(self.write()).paths, importer.load(STUDIO3).paths)
        self.assertEqual(sources.open_target("deck.2MF"), "cut")
        self.assertIn("*.2mf", sources.OPEN_PATTERNS)

    def test_install_adds_a_new_material_and_selects_it(self):
        name = twomf.install(twomf.read(self.write()), source="deck")
        self.assertEqual(name, "Glossy vinyl")
        self.assertEqual(presets.get(name).cut_settings(), VINYL.cut_settings())

    def test_install_reuses_a_matching_material_and_never_overwrites_one(self):
        presets.save(VINYL)
        self.assertEqual(twomf.install(twomf.read(self.write()), source="deck"), "Glossy vinyl")
        self.assertEqual(len(list((self.folder / "presets").glob("*.json"))), 1)
        harder = dataclasses.replace(VINYL, settings={**VINYL.settings, "force": 20})
        name = twomf.install(twomf.read(self.write(harder)), source="deck")
        self.assertEqual(name, "Glossy vinyl (deck)")
        self.assertEqual(presets.get("Glossy vinyl").settings["force"], 9)
        self.assertEqual(presets.get(name).settings["force"], 20)

    def test_reopening_a_conflicting_package_reuses_its_earlier_copy(self):
        presets.save(VINYL)
        harder = dataclasses.replace(VINYL, settings={**VINYL.settings, "force": 20})
        names = {twomf.install(twomf.read(self.write(harder)), source="deck") for _ in range(3)}
        self.assertEqual(names, {"Glossy vinyl (deck)"})
        self.assertEqual(len(list((self.folder / "presets").glob("*.json"))), 2)

    def test_a_personal_copy_of_a_factory_name_is_reused(self):
        personal = presets.Preset("Cardstock", "Settings you saved.", "derived",
                                  dict(force=27, speed=3, passes=2, depth=4))
        presets.save(personal)
        self.assertIn("Cardstock · Personal", presets.all_presets())
        name = twomf.install(twomf.read(self.write(personal, selected="Cardstock")), source="deck")
        self.assertEqual(name, "Cardstock · Personal")
        self.assertEqual(len(list((self.folder / "presets").glob("*.json"))), 1)

    def test_install_drops_factory_links(self):
        linked = dataclasses.replace(VINYL, factory_id="leaf-1", factory_group="group-1", factory_holder=1)
        name = twomf.install(twomf.read(self.write(linked)), source="deck")
        saved = presets.get(name)
        self.assertEqual((saved.factory_id, saved.factory_group, saved.factory_holder), ("", "", None))

    def test_failed_save_keeps_existing_package(self):
        original = self.write().read_bytes()
        with mock.patch.object(twomf, "MAX_BYTES", 512), self.assertRaises(twomf.TwoMFError):
            self.write()
        self.assertEqual(self.package.read_bytes(), original)

    def test_write_refuses_a_bad_design_or_an_unknown_selection(self):
        with self.assertRaises(twomf.TwoMFError):
            twomf.write(self.package, b"not a studio3", (VINYL,), VINYL.name)
        with self.assertRaises(twomf.TwoMFError):
            self.write(selected="Cardstock")

    def test_read_refuses_damaged_packages(self):
        def damaged(change):
            self.write()
            with zipfile.ZipFile(self.package) as archive:
                members = {name: archive.read(name) for name in archive.namelist()}
            change(members)
            with zipfile.ZipFile(self.package, "w") as archive:
                for name, data in members.items():
                    archive.writestr(name, data)
            return self.package

        def manifest(**fields):
            return lambda members: members.update({twomf.MANIFEST: json.dumps(
                {**json.loads(members[twomf.MANIFEST]), **fields}).encode()})

        cases = {
            "not a zip": lambda members: None,
            "invalid selection type": manifest(selected=[]),
            "boolean version": manifest(version=True),
            "empty design path": manifest(design=""),
            "other format": manifest(format="something-else"),
            "newer version": manifest(version=3),
            "project version, no project": manifest(version=2, design=None),
            "no materials": manifest(materials=[]),
            "missing material": manifest(materials=["materials/99.json"]),
            "unknown selection": manifest(selected="Cardstock"),
            "no design": lambda members: members.pop(twomf.DESIGN),
            "bad settings": lambda members: members.update({"materials/01.json": json.dumps(
                {"name": "Glossy vinyl", "settings": {"force": 9, "warp": 1}}).encode()}),
            "repeated material": manifest(materials=["materials/01.json"] * 2),
            "too many materials": manifest(materials=[f"m{n}.json" for n in range(twomf.MAX_MATERIALS + 1)]),
            "nested manifest": lambda members: members.update({twomf.MANIFEST: b"[" * 100000 + b"]" * 100000}),
        }
        for field, value in (("note", ["x"]), ("description", 3), ("force", "9"), ("force", True),
                             ("depth", 1.5), ("blade_diameter_mm", float("nan")), ("lift_head", 1),
                             ("path_order", 2), ("light_depth", 11), ("light_depth", 1.5)):
            where = "top" if field in ("note", "description") else "settings"
            def change(members, field=field, value=value, where=where):
                raw = dataclasses.asdict(VINYL)
                (raw if where == "top" else raw["settings"])[field] = value
                members["materials/01.json"] = json.dumps(raw).encode()
            cases[f"{field}={value!r}"] = change
        for label, change in cases.items():
            with self.subTest(label):
                path = damaged(change)
                if label == "not a zip":
                    path.write_bytes(b"plain text")
                with self.assertRaises(twomf.TwoMFError):
                    twomf.read(path)
                with self.assertRaises(importer.ImportError_):
                    importer.load(path)

    def test_damaged_zip_members_are_refused_not_raised(self):
        def patched(offset, value):
            self.write()
            data = bytearray(self.package.read_bytes())
            central = data.index(b"PK\x01\x02")  # the manifest's entry, written first
            data[central + offset:central + offset + 2] = value.to_bytes(2, "little")
            self.package.write_bytes(data)
            return self.package

        def corrupt():
            self.write()
            data = bytearray(self.package.read_bytes())
            start = 30 + len(twomf.MANIFEST)
            data[start:start + 8] = b"\xff" * 8
            self.package.write_bytes(data)
            return self.package

        for label, make in (("encrypted", lambda: patched(8, 1)), ("compression 99", lambda: patched(10, 99)),
                            ("corrupt deflate", corrupt)):
            with self.subTest(label):
                with self.assertRaises(twomf.TwoMFError):
                    twomf.read(make())

    def test_cli_cut_uses_the_package_material_unless_a_preset_is_given(self):
        presets.save(VINYL)
        package = str(self.write())
        cut = ["cut", "--from", package, "--dry-run", "--no-registration", "-y"]
        with mock.patch.object(twomf, "install_all", wraps=twomf.install_all) as install, \
                mock.patch.object(cli, "_cut", wraps=cli._cut) as run:
            cli.main(cut)
            install.assert_called_once()
            self.assertEqual(run.call_args.args[0].preset, "Glossy vinyl")
            install.reset_mock()
            cli.main([*cut, "--preset", "Cardstock"])
            install.assert_not_called()
            self.assertEqual(run.call_args.args[0].preset, "Cardstock")

    def test_cli_pack_writes_a_package_with_the_named_materials(self):
        presets.save(VINYL)
        out = self.folder / "cli.2mf"
        self.assertEqual(cli.main(["pack", str(STUDIO3), str(out), "--material", "Glossy vinyl",
                                   "--material", presets.STARTING_NAME]), 0)
        package = twomf.read(out)
        self.assertEqual([preset.name for preset in package.materials], ["Glossy vinyl", presets.STARTING_NAME])
        self.assertEqual(package.selected, "Glossy vinyl")
        with self.assertRaises(SystemExit):
            cli.main(["pack", str(STUDIO3), str(self.folder / "x.zip"), "--material", "Glossy vinyl"])
        with self.assertRaises(SystemExit):
            cli.main(["pack", str(STUDIO3), str(out), "--material", "No such material"])


if __name__ == "__main__":
    unittest.main()


LAYERED = editor_model.Project(279.4, 215.9, (
    editor_model.Shape("Rectangle", 20, 20, 30, 30, layer="Kiss"),
    editor_model.Shape("Ellipse", 80, 20, 30, 30, layer="Die")),
    layers=(editor_model.Layer("Die", material="Glossy vinyl", overrides=(("force", 7),)), editor_model.Layer("Kiss")))


class TestLayeredPackage(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder))
        patcher = mock.patch.object(presets, "user_dir", return_value=self.folder / "presets")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.package = self.folder / "layers.2mf"

    def manifest(self):
        with zipfile.ZipFile(self.package) as archive:
            return json.loads(archive.read(twomf.MANIFEST)), set(archive.namelist())

    def test_a_design_travels_as_its_project_with_its_layers(self):
        twomf.write(self.package, None, [VINYL], VINYL.name, LAYERED)
        manifest, names = self.manifest()
        self.assertEqual(manifest["version"], 2, "no Studio3 document: older releases must refuse it by version")
        self.assertNotIn(twomf.DESIGN, names)
        package = twomf.read(self.package)
        self.assertEqual((package.studio3, package.project), (None, LAYERED))

    def test_beside_a_studio3_design_the_package_stays_readable_by_older_releases(self):
        twomf.write(self.package, STUDIO3.read_bytes(), [VINYL], VINYL.name, LAYERED)
        manifest, names = self.manifest()
        self.assertEqual((manifest["version"], manifest["design"]), (1, twomf.DESIGN))
        self.assertEqual(twomf.read(self.package).project, LAYERED)

    def test_a_layer_material_missing_from_the_package_is_refused(self):
        lost = dataclasses.replace(LAYERED, layers=(dataclasses.replace(LAYERED.layers[0], material="Lost"),))
        with self.assertRaisesRegex(twomf.TwoMFError, "lacks the material 'Lost'"):
            twomf.write(self.package, None, [VINYL], VINYL.name, lost)
        twomf.write(self.package, None, [VINYL], VINYL.name, LAYERED)
        with zipfile.ZipFile(self.package) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        members[twomf.PROJECT] = json.dumps(editor_model.project_document(lost)).encode()
        with zipfile.ZipFile(self.package, "w") as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        with self.assertRaisesRegex(twomf.TwoMFError, "lacks the material 'Lost'"):
            twomf.read(self.package)

    def test_layers_follow_a_material_renamed_as_it_is_installed(self):
        presets.save(dataclasses.replace(VINYL, settings={**VINYL.settings, "force": 20}))
        twomf.write(self.package, None, [VINYL], VINYL.name, LAYERED)
        package = twomf.read(self.package)
        names = twomf.install_all(package, source="deck")
        self.assertEqual(names, {"Glossy vinyl": "Glossy vinyl (deck)"})
        project = twomf.project_for(package, names)
        self.assertEqual(project.layers[0].material, "Glossy vinyl (deck)")
        self.assertEqual(presets.get("Glossy vinyl").settings["force"], 20, "the material already saved is kept")
        drawing = importer.load(self.package)
        self.assertEqual(list(actions.group_paths(drawing.paths, "layer")), ["Kiss", "Die"])

    def test_cli_packs_a_cutline_design_and_cuts_it_by_its_layers(self):
        presets.save(VINYL)
        design = self.folder / "layers.scc-template"
        editor_model.save_project(design, LAYERED)
        with mock.patch.object(cli, "say"):
            self.assertEqual(cli.main(["pack", str(design), str(self.package)]), 0)
        package = twomf.read(self.package)
        self.assertEqual(([m.name for m in package.materials], package.project), (["Glossy vinyl"], LAYERED))
        with mock.patch.object(job, "build", wraps=job.build) as build, mock.patch.object(cli, "say"):
            self.assertEqual(cli.main(["cut", "--from", str(self.package), "--dry-run"]), 0)
        self.assertEqual(build.call_args.kwargs["send_mode"], "layer")
        self.assertEqual(build.call_args.kwargs["assignments"], (
            actions.Assignment("Die", "Glossy vinyl", None, (("force", 7),)),
            actions.Assignment("Kiss", actions.CURRENT_SETTINGS, None)))


class TestSendAndCutter(unittest.TestCase):
    """A package carries Send's groups as they were and the cutter its materials were saved for."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder))
        patcher = mock.patch.object(presets, "user_dir", return_value=self.folder / "presets")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.package = self.folder / "deck.2mf"

    def test_the_edited_material_wins_over_a_saved_copy_of_the_same_name(self):
        presets.save(VINYL)
        edited = dataclasses.replace(VINYL, settings={**VINYL.settings, "force": 12})
        twomf.write(self.package, STUDIO3.read_bytes(), [edited, presets.get(VINYL.name)], VINYL.name)
        self.assertEqual(twomf.read(self.package).materials[0].settings["force"], 12)

    def test_send_groups_and_cutter_travel_and_come_back_under_installed_names(self):
        send = ("line", (("#ff0000", VINYL.name, 2, True, 1), ("#0000ff", actions.CURRENT_SETTINGS, None, False, 2)))
        twomf.write(self.package, STUDIO3.read_bytes(), [VINYL], VINYL.name,
                    cutter="Silhouette Cameo 5", send=send)
        package = twomf.read(self.package)
        self.assertEqual((package.cutter, package.send), ("Silhouette Cameo 5", send))
        mode, rows = twomf.send_rows(package, {VINYL.name: "Glossy vinyl (deck)"})
        self.assertEqual(rows["#ff0000"], (True, "Glossy vinyl (deck)", 2, 1))
        self.assertEqual(twomf.cutter_note(package, "Silhouette Cameo 5"), "")
        self.assertIn("saved for the Cameo 5", twomf.cutter_note(package, "Silhouette Cameo 4"))

    def test_cli_respects_saved_groups_before_layer_defaults(self):
        send = ("layer", (("Die", VINYL.name, None, True, 1),
                          ("Kiss", actions.CURRENT_SETTINGS, None, False, 2)))
        twomf.write(self.package, None, [VINYL], VINYL.name, LAYERED, send=send)
        with mock.patch.object(job, "build", wraps=job.build) as build, mock.patch.object(cli, "say"):
            self.assertEqual(cli.main(["cut", "--from", str(self.package), "--dry-run"]), 0)
        self.assertEqual(build.call_args.kwargs["assignments"], (
            actions.Assignment("Die", VINYL.name, None, (("force", 7),)),))
        self.assertTrue(build.call_args.kwargs["use_document_page"])

    def test_from_send_gives_a_designs_layers_sends_settings(self):
        rows = {"Die": (False, "Cardstock", 2, 2), "Kiss": (True, actions.CURRENT_SETTINGS, None, 1)}
        studio3, materials, project, send = twomf.from_send(LAYERED, None, "layer", rows, VINYL,
                                                            presets.DEFAULT_CUTTER)
        self.assertIsNone(send)
        self.assertEqual([layer.name for layer in project.layers][:2], ["Kiss", "Die"], "Send's order")
        die = next(layer for layer in project.layers if layer.name == "Die")
        self.assertEqual((die.cut, die.material, die.holder), (False, "Cardstock", 2))
        self.assertEqual([m.name for m in materials][:2], [VINYL.name, "Cardstock"])
        self.assertIsNone(studio3, "one black line both cut and not cut: Studio cannot hold it, so the project alone")
        rows["Die"] = (True, "Cardstock", 2, 2)
        studio3, *_ = twomf.from_send(LAYERED, None, "layer", rows, VINYL, presets.DEFAULT_CUTTER)
        self.assertTrue(studio3.startswith(b"silhouette05;"), "a Studio3 beside the project when one can be written")

    def test_a_design_with_score_lines_has_no_studio3_that_older_releases_would_cut(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 4581401; the fork already behaved this way."""
        import dataclasses
        score = dataclasses.replace(LAYERED, shapes=(dataclasses.replace(LAYERED.shapes[0], action="Score"),
                                                     *LAYERED.shapes[1:]))
        rows = {"Die": (True, "Cardstock", 2, 2), "Kiss": (True, actions.CURRENT_SETTINGS, None, 1)}
        studio3, _materials, project, _send = twomf.from_send(score, None, "layer", rows, VINYL, presets.DEFAULT_CUTTER)
        self.assertIsNone(studio3)
        self.assertIsNotNone(project)

    def test_from_send_keeps_color_groups_for_a_studio3(self):
        rows = {"#ff0000": (True, "Cardstock", None, 1)}
        _studio3, materials, project, send = twomf.from_send(None, STUDIO3.read_bytes(), "line", rows, VINYL,
                                                             presets.DEFAULT_CUTTER)
        self.assertEqual(send, ("line", (("#ff0000", "Cardstock", None, True, 1),)))
        self.assertIn("Cardstock", [m.name for m in materials])
