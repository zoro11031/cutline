"""The .2mf package: a Studio3 design carried with the materials it cuts with."""

import dataclasses
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from cutline import cli, importer, presets, sources, twomf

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

    def test_install_drops_factory_links(self):
        linked = dataclasses.replace(VINYL, factory_id="leaf-1", factory_group="group-1", factory_holder=1)
        name = twomf.install(twomf.read(self.write(linked)), source="deck")
        saved = presets.get(name)
        self.assertEqual((saved.factory_id, saved.factory_group, saved.factory_holder), ("", "", None))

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
            "other format": manifest(format="something-else"),
            "newer version": manifest(version=2),
            "no materials": manifest(materials=[]),
            "missing material": manifest(materials=["materials/99.json"]),
            "unknown selection": manifest(selected="Cardstock"),
            "no design": lambda members: members.pop(twomf.DESIGN),
            "bad settings": lambda members: members.update({"materials/01.json": json.dumps(
                {"name": "Glossy vinyl", "settings": {"force": 9, "warp": 1}}).encode()}),
        }
        for label, change in cases.items():
            with self.subTest(label):
                path = damaged(change)
                if label == "not a zip":
                    path.write_bytes(b"plain text")
                with self.assertRaises(twomf.TwoMFError):
                    twomf.read(path)
                with self.assertRaises(importer.ImportError_):
                    importer.load(path)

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
