"""Settings and offset configuration safety."""

import argparse
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cutline import cli, config, job, materials, presets, verify


class TestConfig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config_dir = Path(self.tmp.name)
        self.patch = mock.patch.object(config, 'CONFIG_DIR', self.config_dir)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_a_damaged_settings_file_is_set_aside_before_a_save_replaces_it(self):
        damaged = '{"cut_offset_mm": [1.5, -0.5], "tested_presets": ['
        config.settings_path().write_text(damaged)
        self.assertEqual(config.load_settings(), {})
        config.remember_save_folder(self.config_dir)
        kept = config.settings_path().with_name("settings.json.bad")
        self.assertEqual(kept.read_text(), damaged)
        self.assertIn("last_save_folder", json.loads(config.settings_path().read_text()))

    def test_settings_nested_too_deeply_are_set_aside(self):
        config.settings_path().write_text("[" * 200000)
        self.assertEqual(config.load_settings(), {})
        self.assertTrue(config.settings_path().with_name("settings.json.bad").is_file())

    def test_numbers_no_float_can_hold_read_as_the_defaults(self):
        huge = "1" + "0" * 400
        config.settings_path().write_text(
            f'{{"cut_offset_mm": [{huge}, 0], "start_offset_mm": [{huge}, 0], "scan_offset_mm": [{huge}, 0], '
            f'"min_start_y_mm": {huge}, "blade_kerf_mm": {{"a": {huge}}}, "kerf_limit": {huge}}}')
        self.assertEqual(config.cut_offset(), (0.0, 0.0))
        self.assertEqual(config.start_offset(), (0.0, 0.0))
        self.assertEqual(config.scan_offset(), (0.0, 0.0))
        self.assertEqual(config.min_start_y(), 0.0)
        self.assertEqual(config.blade_kerf(), {})
        self.assertEqual(config.kerf_corners()[1], 4.0)
        for value, width in (("NaN", 300), ("Infinity", 560), ("-Infinity", 220), (huge, 560), ("400", 400)):
            with self.subTest(value=value):
                config.settings_path().write_text(
                    f'{{"design_ui": {{"sidebar_width": {value}, "properties_ratio": {value}}}}}')
                self.assertEqual(config.load_design_ui()["sidebar_width"], width)

    def test_settings_that_are_not_an_object_are_set_aside(self):
        config.settings_path().write_text("[1, 2]")
        self.assertEqual(config.load_settings(), {})
        self.assertTrue(config.settings_path().with_name("settings.json.bad").is_file())

    def test_recent_designs_are_newest_first_unique_and_still_on_disk(self):
        files = [self.config_dir / f'design{n}.scc-template' for n in range(12)]
        for path in files:
            path.write_text('{}')
            config.remember_design(path)
        config.remember_design(files[3])
        recent = config.recent_designs()
        self.assertEqual(len(recent), config.RECENT_LIMIT)
        self.assertEqual(recent[0], files[3].resolve())
        self.assertEqual(recent[1], files[11].resolve())
        self.assertEqual(len(set(recent)), len(recent))
        files[11].unlink()
        self.assertNotIn(files[11].resolve(), config.recent_designs())
        config.clear_recent_designs()
        self.assertEqual(config.recent_designs(), [])

    def test_saves_start_in_downloads_then_the_last_folder_saved_to(self):
        home = self.config_dir / 'home'
        (home / '.config').mkdir(parents=True)
        with mock.patch.object(Path, 'home', return_value=home), mock.patch.dict('os.environ', {'XDG_CONFIG_HOME': ''}):
            self.assertEqual(config.save_folder(), home, 'no Downloads folder: home')
            (home / 'Downloads').mkdir()
            self.assertEqual(config.save_folder(), home / 'Downloads')
            # The desktop's own name for Downloads wins.
            (home / 'Téléchargements').mkdir()
            (home / '.config' / 'user-dirs.dirs').write_text('XDG_DOWNLOAD_DIR="$HOME/Téléchargements"\n')
            self.assertEqual(config.save_folder(), home / 'Téléchargements')
            sheets = home / 'sheets'
            sheets.mkdir()
            config.remember_save_folder(sheets / 'calibration-sheet.pdf')
            self.assertEqual(config.save_folder(), sheets.resolve())
            sheets.rmdir()
            self.assertEqual(config.save_folder(), home / 'Téléchargements', 'a deleted folder falls back')

    def test_theme_starts_dark_and_a_saved_choice_wins(self):
        self.assertEqual(config.theme(), 'Dark', 'a new install starts Dark, as the Craft apps do')
        for name in ('Light', 'System', 'Dark'):
            config.save_theme(name)
            self.assertEqual(config.theme(), name)
            self.assertEqual(json.loads(config.settings_path().read_text())['theme'], name)

    def test_theme_ignores_nonsense_and_refuses_an_unknown_name(self):
        config.save_settings({'theme': 'Neon', 'colorblind_mode': True})
        self.assertEqual(config.theme(), 'Dark')
        with self.assertRaises(ValueError):
            config.save_theme('Neon')
        config.save_theme('Light')
        self.assertEqual(config.load_settings(), {'theme': 'Light', 'colorblind_mode': True}, 'other settings kept')

    def test_text_size_starts_default_and_a_saved_choice_wins(self):
        self.assertEqual(config.TEXT_SIZES, {'Small': 0.83, 'Default': 1.0, 'Large': 1.17, 'Larger': 1.33},
                         "the Craft apps' four steps, in their order")
        self.assertEqual(list(config.TEXT_SIZES), ['Small', 'Default', 'Large', 'Larger'])
        self.assertEqual(config.text_size(), 'Default', 'nothing saved: the theme as it is')
        self.assertEqual(config.text_scale(config.text_size()), 1.0)
        for name in ('Larger', 'Small', 'Large', 'Default'):
            config.save_text_size(name)
            self.assertEqual(config.text_size(), name)
            self.assertEqual(json.loads(config.settings_path().read_text())['text_size'], name)
            self.assertEqual(config.text_scale(name), config.TEXT_SIZES[name])

    def test_text_size_ignores_nonsense_and_refuses_an_unknown_name(self):
        for saved in ('Huge', 'larger', 1.33, None, ['Larger'], {'Larger': 1}):
            config.save_settings({'text_size': saved, 'theme': 'Light'})
            self.assertEqual(config.text_size(), 'Default', saved)
        self.assertEqual(config.text_scale('Huge'), 1.0, 'an unknown size scales nothing')
        with self.assertRaises(ValueError):
            config.save_text_size('Huge')
        config.save_text_size('Large')
        self.assertEqual(config.load_settings(), {'text_size': 'Large', 'theme': 'Light'}, 'other settings kept')

    def test_load_settings_missing_file(self):
        self.assertEqual(config.load_settings(), {})

    def test_load_settings_corrupted_json(self):
        (self.config_dir / 'settings.json').write_text('{invalid json')
        self.assertEqual(config.load_settings(), {})

    def test_load_settings_non_dict_roots(self):
        for payload in ('null', '[]', '[1, 2]', '"a string"', '123', 'true', 'false'):
            with self.subTest(payload=payload):
                (self.config_dir / 'settings.json').write_text(payload)
                self.assertEqual(config.load_settings(), {})

    def test_load_settings_valid_dict(self):
        (self.config_dir / 'settings.json').write_text('{"colorblind_mode": true}')
        self.assertEqual(config.load_settings(), {"colorblind_mode": True})

    def test_cut_offset_defaults_on_missing_or_malformed(self):
        self.assertEqual(config.cut_offset(), (0.0, 0.0))
        for malformed in ({}, [], [1.0], {"x": 1.0, "y": 2.0}, "0.5, 0.5", 42, None):
            with self.subTest(malformed=malformed):
                (self.config_dir / 'settings.json').write_text(json.dumps({"cut_offset_mm": malformed}))
                self.assertEqual(config.cut_offset(), (0.0, 0.0))

    def test_scan_offset_starts_at_zero_keeps_a_saved_one_and_refuses_nonsense(self):
        from cutline import graphtec
        self.assertEqual(config.scan_offset(), (0.0, 0.0))
        config.save_scan_offset(12.5, -3)
        self.assertEqual(config.scan_offset(), (12.5, -3.0))
        self.assertEqual(config.load_settings()["scan_offset_mm"], [12.5, -3.0])
        for bad in ((float("nan"), 0), (graphtec.SCAN_OFFSET_MM.high + 1, 0), (0, graphtec.SCAN_OFFSET_MM.low - 1),
                    ("far", 0)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                config.save_scan_offset(*bad)
        self.assertEqual(config.scan_offset(), (12.5, -3.0), "a refused save changes nothing")
        # A value nobody could have saved here reads as no offset: the scan starts where it always did.
        for stored in ([500, 0], "right", [1], [float("inf"), 0], [True, 0], None):
            with self.subTest(stored=stored):
                (self.config_dir / 'settings.json').write_text(json.dumps({"scan_offset_mm": stored}))
                self.assertEqual(config.scan_offset(), (0.0, 0.0))

    def test_cut_start_offset_and_minimum_start_height_start_at_zero_keep_saved_ones_and_refuse_nonsense(self):
        from cutline import graphtec
        self.assertEqual((config.start_offset(), config.min_start_y()), ((0.0, 0.0), 0.0))
        config.save_start_offset(12.5, -3)
        config.save_min_start_y(40)
        self.assertEqual((config.start_offset(), config.min_start_y()), ((12.5, -3.0), 40.0))
        self.assertEqual(config.load_settings()["start_offset_mm"], [12.5, -3.0])
        self.assertEqual(config.load_settings()["min_start_y_mm"], 40.0)
        for bad in ((float("nan"), 0), (graphtec.START_OFFSET_MM.high + 1, 0), (0, graphtec.START_OFFSET_MM.low - 1),
                    ("far", 0)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                config.save_start_offset(*bad)
        for bad in (float("inf"), -0.5, graphtec.MIN_START_Y_MM.high + 1, "low", True):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                config.save_min_start_y(bad)
        self.assertEqual((config.start_offset(), config.min_start_y()), ((12.5, -3.0), 40.0),
                         "a refused save changes nothing")
        # A value nobody could have saved here reads as none: the cuts start where they always did.
        for stored in ([500, 0], "right", [1], [float("inf"), 0], [True, 0], None):
            with self.subTest(stored=stored):
                (self.config_dir / 'settings.json').write_text(json.dumps({"start_offset_mm": stored}))
                self.assertEqual(config.start_offset(), (0.0, 0.0))
        for stored in (500, -1, "low", [40], True, None):
            with self.subTest(stored=stored):
                (self.config_dir / 'settings.json').write_text(json.dumps({"min_start_y_mm": stored}))
                self.assertEqual(config.min_start_y(), 0.0)

    def test_cut_offset_rejects_non_finite(self):
        for bad in (float('nan'), float('inf'), float('-inf'), 'nan', 'inf', '-inf'):
            with self.subTest(bad=bad):
                (self.config_dir / 'settings.json').write_text(json.dumps({"cut_offset_mm": [bad, 1.0]}))
                self.assertEqual(config.cut_offset(), (0.0, 0.0))

    def test_cut_offset_valid_floats(self):
        (self.config_dir / 'settings.json').write_text('{"cut_offset_mm": [0.125, -0.25]}')
        self.assertEqual(config.cut_offset(), (0.125, -0.25))

    def test_save_cut_offset_rounds_and_persists(self):
        config.save_cut_offset(0.12345, -0.6789)
        self.assertEqual(config.cut_offset(), (0.123, -0.679))
        loaded = json.loads((self.config_dir / 'settings.json').read_text())
        self.assertEqual(loaded["cut_offset_mm"], [0.123, -0.679])

    def test_save_cut_offset_refuses_non_finite_or_invalid(self):
        for bad in (float('nan'), float('inf'), float('-inf'), 'abc', None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    config.save_cut_offset(bad, 0.0)
                with self.assertRaises(ValueError):
                    config.save_cut_offset(0.0, bad)

class TestBladePresets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.object(config, "CONFIG_DIR", Path(tmp.name))
        patch.start()
        self.addCleanup(patch.stop)

    def test_black_core_defaults_keep_requested_force_and_send_model_limit(self):
        for name in ("310 gsm black-core", "330 gsm black-core"):
            with self.subTest(preset=name):
                preset = presets.get(name).cut_settings()
                self.assertEqual((preset.force, preset.speed, preset.depth, preset.passes),
                                 (35, 25, 7, 4))
                for cutter, force in (("Silhouette Cameo 4", 33),
                                      ("Silhouette Cameo 5 Alpha", 35)):
                    cut = job.build(preset_name=name, cutter=cutter)
                    self.assertFalse(cut.blocked)
                    decoded = verify.decode(cut.stream)
                    self.assertEqual((decoded.force, decoded.speed, decoded.depth,
                                      len(decoded.paths)), (force, 25, 7, len(cut.paths) * 4))
                self.assertEqual(presets.get(name).cut_settings().force, 35)

    def test_cli_overrides_reach_selected_holder_in_checked_stream(self):
        parser = argparse.ArgumentParser()
        cli.common_layout_args(parser)
        cli.common_cut_args(parser)
        args = parser.parse_args("--holder 2 --depth -1 --speed 8 --force 19 --passes 2 "
                                 "--blade-diameter-mm 0.65 --no-lift-head --sharpen-corners "
                                 "--corner-start-mm 0.4 --corner-end-mm 0.7 --acceleration -1".split())
        checked = cli.build_from_args(args)
        self.assertFalse(checked.blocked)
        commands = verify.decode(checked.stream).commands
        for expected in ("J2", "FX19,2", "!8,2", "FC13,1,2", "FE1,2", "FF4,7,2", "TJ0", "TJ3"):
            self.assertIn(expected, commands)
        self.assertIsNone(verify.decode(checked.stream).depth)
        self.assertEqual(len(verify.decode(checked.stream).paths), 2 * len(checked.paths))

    def test_edits_reload_and_preserve_other_settings_and_custom_filename(self):
        name = "330 gsm black-core"
        original = presets.get(name)
        folder = presets.user_dir()
        folder.mkdir()
        override = folder / "workshop-name.json"
        override.write_text(json.dumps({"name": name, "settings": original.settings}))
        saved = presets.save_blade_settings(name, force=31, speed=22, depth=6, passes=5)
        self.assertEqual(saved, override)
        read_back = presets.get(name).cut_settings()
        self.assertEqual((read_back.force, read_back.speed, read_back.depth, read_back.passes),
                         (31, 22, 6, 5))
        self.assertEqual(read_back.blade_diameter_mm, original.settings["blade_diameter_mm"])
        self.assertEqual(read_back.acceleration, original.settings["acceleration"])
        self.assertEqual(set(folder.iterdir()), {override})

    def test_depth_off_works_for_live_edits_and_saved_presets(self):
        name = "310 gsm black-core"
        self.assertEqual(verify.decode(job.build(preset_name=name).stream).depth, 7)
        self.assertIsNone(verify.decode(job.build(preset_name=name, depth=None).stream).depth)
        presets.save_blade_settings(name, force=35, speed=25, depth=None, passes=4)
        self.assertIsNone(verify.decode(job.build(preset_name=name).stream).depth)

    def test_legacy_zero_light_sliders_load_as_the_minimum_not_as_inherited(self):
        folder = presets.user_dir()
        folder.mkdir()
        settings = dict(force=20, speed=4, depth=6, passes=2, light_passes=1,
                        light_force=0, light_speed=0, light_depth=0)
        (folder / "old.json").write_text(json.dumps(dict(name="Old coating", settings=settings)))
        stages = presets.get("Old coating").cut_settings().stages()
        self.assertEqual([(s.force, s.speed, s.depth) for s in stages], [(1, 1, 0), (20, 4, 6)])
        saved = job.build(preset_name="Old coating")
        self.assertEqual(saved.blocked, [])
        states = verify._observed_motion_settings(verify.decode(saved.stream).commands)
        self.assertEqual([state[1:4] for state in states], [(1, 1, 0)] * 8 + [(20, 4, 6)] * 8)

    def test_a_preset_saved_with_pass_layers_opens_as_stages(self):
        folder = presets.user_dir()
        folder.mkdir()
        settings = dict(force=20, speed=4, depth=6, passes=3, pass_layers=[dict(force=8, speed=5, depth=2, passes=2)])
        (folder / "fork.json").write_text(json.dumps(dict(name="Fork coating", settings=settings)))
        stages = presets.get("Fork coating").cut_settings().stages()
        self.assertEqual([(s.force, s.speed, s.depth, s.passes) for s in stages], [(8, 5, 2, 2), (20, 4, 6, 1)])

    def test_cli_pass_stages_reach_the_checked_plan_without_main(self):
        parser = argparse.ArgumentParser()
        cli.common_layout_args(parser)
        cli.common_cut_args(parser)
        args = parser.parse_args("--pass-stage 8,6,2 --pass-stage 16,4,4,2 --pass-stage 28,3,6".split())
        checked = cli.build_from_args(args)
        self.assertEqual(checked.blocked, [])
        self.assertEqual([(g.settings.force, g.settings.passes) for g in checked.action_groups],
                         [(8, 1), (16, 2), (28, 1)])


    def test_restore_defaults_backs_up_shipped_overrides_and_keeps_custom_presets(self):
        name = "Coverstock"
        built_in = presets.get(name)
        override = presets.save_blade_settings(name, force=23, speed=8, passes=2, depth=3)
        personal = presets.save_blade_settings(name, force=24, speed=9, passes=3, depth=4,
                                              new_name="My test")
        count, backup = presets.restore_default_materials()
        self.assertEqual(count, 1)
        self.assertEqual(presets.get(name), built_in)
        self.assertEqual(presets.get("My test").settings["force"], 24)
        self.assertTrue(personal.exists())
        self.assertEqual(json.loads((backup / override.name).read_text())["settings"]["force"], 23)
        self.assertEqual(presets.restore_default_materials(), (0, None))

    def test_measured_material_can_use_a_retired_name_and_survives_factory_reset(self):
        name = "330 gsm black-core"
        self.assertNotIn(name, presets.all_presets())
        tested = presets.get(presets.STARTING_NAME).cut_settings()
        path = presets.save_tested_settings(name, tested, "Silhouette Cameo 4")
        self.assertEqual(presets.restore_default_materials(), (0, None))
        self.assertTrue(path.is_file())
        self.assertEqual(presets.get(name).cut_settings(), tested)
        with self.assertRaisesRegex(ValueError, "already exists"):
            presets.save_tested_settings(name.upper(), tested, "Silhouette Cameo 4")

    def test_removal_action_and_delete_preset(self):
        name = presets.STARTING_NAME
        self.assertFalse(presets.removal_action(name))
        self.assertFalse(presets.delete_preset(name))

        custom = presets.save_blade_settings(name, force=20, speed=10, passes=1, depth=2,
                                             new_name="Deletable Custom")
        self.assertTrue(presets.removal_action("Deletable Custom"))
        self.assertEqual(presets.removal_action("Deletable Custom"), "delete")
        self.assertTrue(presets.delete_preset("Deletable Custom"))
        self.assertFalse(custom.exists())
        self.assertFalse(presets.removal_action("Deletable Custom"))

        override = presets.save_blade_settings(name, force=29, speed=12, passes=2, depth=4)
        self.assertTrue(presets.removal_action(name))
        self.assertEqual(presets.removal_action(name), "restore")
        self.assertTrue(presets.delete_preset(name))
        self.assertFalse(override.exists())
        self.assertFalse(presets.removal_action(name))

    def test_factory_and_same_named_personal_preset_are_updated_and_removed_independently(self):
        factory = presets.Preset("Sample", "", "silhouette", {"force": 12}, factory_id="sample")
        with mock.patch.object(presets, "factory_presets", return_value={factory.name: factory}):
            personal = presets.save(presets.Preset("Sample", "", "derived", {"force": 15}))
            alias = "Sample · Personal"
            override = presets.save_blade_settings("Sample", force=22, speed=2, passes=1, depth=2)
            self.assertEqual(presets.removal_action("Sample"), "restore")
            self.assertEqual(presets.removal_action(alias), "delete")
            self.assertEqual(presets.save_blade_settings(alias, force=24, speed=2, passes=1, depth=2), personal)
            self.assertEqual(presets.get(alias).cut_settings().force, 24)
            self.assertTrue(presets.delete_preset("Sample"))
            self.assertFalse(override.exists())
            self.assertTrue(personal.exists())
            self.assertEqual(presets.get("Sample").cut_settings().force, 12)
            self.assertTrue(presets.delete_preset(alias))
            self.assertFalse(personal.exists())
            self.assertEqual(presets.get("Sample").cut_settings().force, 12)



class TestCutterDivisions(unittest.TestCase):
    def test_known_prefers_matching_material_division_and_all_lists_vendor_rows(self):
        common = materials.Material("Coverstock", "cameo", 28, 3, 1, 0.4, 18, "blade")
        portrait = materials.Material("Coverstock", "portrait", 25, 2, 1, 0.4, 18, "blade")
        cameo4 = materials.Material("Coverstock", "cameo4", 30, 4, 1, 0.4, 18, "blade")
        rows = (portrait, common, cameo4)
        self.assertEqual(materials.cutter_divisions(rows, "Silhouette Cameo 4", False),
                         {"Coverstock": cameo4})
        self.assertEqual(materials.cutter_divisions(rows, "Silhouette Portrait 4", False),
                         {"Coverstock": portrait})
        self.assertEqual(materials.cutter_divisions(rows, "Silhouette Cameo 3", False),
                         {"Coverstock": common})
        choices = materials.cutter_divisions(rows, "Silhouette Cameo 4", True)
        self.assertEqual(len(choices), 3)
        self.assertEqual(set(choices.values()), set(rows))


if __name__ == '__main__':
    unittest.main()


class TestOldFoldersMoveForward(unittest.TestCase):
    """Settings saved under the old name are moved once, never overwritten."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.old, self.new = self.root / "cut-proxies", self.root / "cutline"

    def test_the_old_folder_moves_when_the_new_one_does_not_exist(self):
        self.old.mkdir()
        (self.old / "settings.json").write_text("{}")
        self.assertEqual(config._moved_forward(self.new, self.old), self.new)
        self.assertEqual((self.new / "settings.json").read_text(), "{}")
        self.assertFalse(self.old.exists())

    def test_an_existing_new_folder_is_kept_and_the_old_one_left_alone(self):
        self.old.mkdir()
        (self.old / "settings.json").write_text("old")
        self.new.mkdir()
        (self.new / "settings.json").write_text("new")
        self.assertEqual(config._moved_forward(self.new, self.old), self.new)
        self.assertEqual((self.new / "settings.json").read_text(), "new")
        self.assertEqual((self.old / "settings.json").read_text(), "old")

    def test_nothing_to_move_gives_the_new_folder(self):
        self.assertEqual(config._moved_forward(self.new, self.old), self.new)
        self.assertFalse(self.new.exists())



class TestEarlierEngineName(unittest.TestCase):
    def test_a_saved_proxypress_engine_reads_back_as_the_centered_grid(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(config, "CONFIG_DIR", Path(tmp)):
            config.save_settings({"engine": "proxypress", "sheet": "A4"})
            self.assertEqual(config.load_settings(), {"engine": "centered", "sheet": "A4"})
            config.save_settings({"engine": "scm"})
            self.assertEqual(config.load_settings(), {"engine": "scm"})


class TestEarlierNamesSettle(unittest.TestCase):
    def test_the_first_earlier_folder_found_moves_forward(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.old = Path(folder.name), Path(folder.name) / "cut-proxies"
        self.old.mkdir()
        newer = self.root / "kerf"
        newer.mkdir()
        (newer / "settings.json").write_text("kerf")
        target = self.root / "cutline"
        self.assertEqual(config._settled(target, newer, self.old), target)
        self.assertEqual((target / "settings.json").read_text(), "kerf")
        self.assertFalse(newer.exists())
        self.assertTrue(self.old.exists(), "the older folder is left alone once one has moved")


class TestDesignUiPersistence(unittest.TestCase):
    def test_design_ui_round_trips_and_clamps_bounds(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(config, "CONFIG_DIR", Path(folder)):
            defaults = config.load_design_ui()
            self.assertEqual(defaults["sidebar_width"], 300)
            self.assertEqual(defaults["units"], "mm")
            self.assertTrue(defaults["rulers"])
            self.assertTrue(defaults["guides"])

            config.save_design_ui({
                "sidebar_width": 9999,
                "properties_ratio": 0.99,
                "sidebar_collapsed": True,
                "active_panel": "offset",
                "units": "in",
                "rulers": False,
                "guides": False,
            })
            loaded = config.load_design_ui()
            self.assertEqual(loaded["sidebar_width"], 560)
            self.assertEqual(loaded["properties_ratio"], 0.85)
            self.assertTrue(loaded["sidebar_collapsed"])
            self.assertEqual(loaded["active_panel"], "offset")
            self.assertEqual(loaded["units"], "in")
            self.assertFalse(loaded["rulers"])
            self.assertFalse(loaded["guides"])


class TestTestedPresetsPersistence(unittest.TestCase):
    def test_tested_presets_round_trip_and_respect_measured_origin(self):
        from cutline import presets
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(config, "CONFIG_DIR", Path(folder)):
            self.assertEqual(config.tested_presets(), set())
            guide_preset = presets.get(presets.STARTING_NAME)
            measured_preset = presets.Preset("Measured Stock", "Tested", "measured", {"force": 20})
            self.assertFalse(config.is_preset_tested(guide_preset))
            self.assertTrue(config.is_preset_tested(measured_preset))

            config.set_presets_tested([presets.STARTING_NAME, "Custom Cardstock", "  "], True)
            self.assertEqual(config.tested_presets(), {presets.STARTING_NAME, "Custom Cardstock"})
            self.assertTrue(config.is_preset_tested(guide_preset))
            self.assertEqual(
                config.load_settings()["tested_presets"],
                sorted([presets.STARTING_NAME, "Custom Cardstock"]),
            )

            config.set_preset_tested(presets.STARTING_NAME, False)
            self.assertFalse(config.is_preset_tested(guide_preset))
            self.assertEqual(config.tested_presets(), {"Custom Cardstock"})

            config.set_preset_tested("Custom Cardstock", False)
            self.assertEqual(config.tested_presets(), set())
            self.assertNotIn("tested_presets", config.load_settings())

    def test_display_note_hides_untested_note_once_marked_tested(self):
        from cutline import presets
        derived = presets.Preset("310 GSM Green Blade", "Settings you saved.", "derived",
                                 {"force": 25}, note=presets.SAVED_NOTE)
        measured = presets.Preset("Measured Stock", "Tested on Cameo 4.", "measured",
                                  {"force": 25}, note="Clean cut checked on 2026-12-21 with Cameo 4.")
        self.assertEqual(presets.display_note(derived, tested=False), presets.SAVED_NOTE)
        self.assertEqual(presets.display_note(derived, tested=True), "")
        self.assertEqual(presets.display_note(measured, tested=True), measured.note)
        self.assertEqual(presets.display_note(None, tested=False), "")


class TestKnownWirelessCuttersPersistence(unittest.TestCase):
    def test_known_wireless_cutters_round_trip_and_deduplicate_case_insensitively(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(config, "CONFIG_DIR", Path(folder)):
            self.assertEqual(config.known_wireless_cutters(), set())
            self.assertIsNone(config.remember_wireless_cutter("", "AA:BB:CC:00:11:22"))
            self.assertIsNone(config.remember_wireless_cutter("bluetooth", "  "))

            saved = config.remember_wireless_cutter("bluetooth", "AA:BB:CC:00:11:22")
            self.assertIsNotNone(saved)
            self.assertEqual(config.known_wireless_cutters(), {("bluetooth", "AA:BB:CC:00:11:22")})
            # Same endpoint with different case does not duplicate or rewrite.
            self.assertIsNone(config.remember_wireless_cutter("bluetooth", "aa:bb:cc:00:11:22"))
            self.assertEqual(len(config.known_wireless_cutters()), 1)

            config.remember_wireless_cutter("ble", "C0:00:00:00:00:01")
            self.assertEqual(
                config.known_wireless_cutters(),
                {("bluetooth", "AA:BB:CC:00:11:22"), ("ble", "C0:00:00:00:00:01")},
            )


class TestFavoritePresetsPersistence(unittest.TestCase):
    def test_favorite_presets_round_trip_and_ordered_choices(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(config, "CONFIG_DIR", Path(folder)):
            self.assertEqual(config.favorite_presets(), set())

            config.set_preset_favorite("  ", True)
            self.assertEqual(config.favorite_presets(), set())

            config.set_preset_favorite("Vinyl, Glossy", True)
            config.set_preset_favorite("Cardstock, Textured", True)
            self.assertEqual(config.favorite_presets(), {"Cardstock, Textured", "Vinyl, Glossy"})
            self.assertEqual(
                config.load_settings()["favorite_presets"],
                ["Cardstock, Textured", "Vinyl, Glossy"],
            )

            names = ["Zebra Film", "Alpha Paper", presets.STARTING_NAME, "Vinyl, Glossy", "Cardstock, Textured"]
            ordered = config.ordered_preset_choices(names)
            self.assertEqual(
                ordered,
                [
                    (presets.STARTING_NAME, presets.STARTING_NAME),
                    ("Cardstock, Textured", "★ Cardstock, Textured"),
                    ("Vinyl, Glossy", "★ Vinyl, Glossy"),
                    ("Alpha Paper", "Alpha Paper"),
                    ("Zebra Film", "Zebra Film"),
                ],
            )

            config.set_preset_favorite("Vinyl, Glossy", False)
            self.assertEqual(config.favorite_presets(), {"Cardstock, Textured"})

            config.set_preset_favorite("Cardstock, Textured", False)
            self.assertEqual(config.favorite_presets(), set())
            self.assertNotIn("favorite_presets", config.load_settings())


class TestCutEstimate(unittest.TestCase):
    def test_cut_estimate_reads_built_job_without_altering_stream(self):
        self.assertIsNone(config.estimate_cut_job(None))
        self.assertEqual(config.format_cut_estimate(None), "")

        built = job.build()
        stream_before = built.stream
        estimate = config.estimate_cut_job(built)
        self.assertIsNotNone(estimate)
        path_count, total_m, seconds = estimate
        self.assertEqual(path_count, len(built.paths))
        self.assertGreater(total_m, 0.5)
        self.assertGreater(seconds, 0)
        self.assertEqual(built.stream, stream_before)

        short = config.format_cut_estimate(built)
        with_paths = config.format_cut_estimate(built, include_paths=True)
        self.assertIn(" m · ~", short)
        self.assertTrue(with_paths.startswith(f"{len(built.paths)} paths · "))
        self.assertIn(short, with_paths)

        faster = job.build(speed=30, passes=1)
        slower = job.build(speed=2, passes=3)
        self.assertLess(config.estimate_cut_job(faster)[2], config.estimate_cut_job(slower)[2])
