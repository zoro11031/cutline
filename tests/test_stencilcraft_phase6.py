"""Reading and round-tripping StencilCraft phase 6 operation settings."""

import json
import pathlib
import tempfile
import unittest

from cutline import editor_model, stencilcraft
from cutline.importer import ImportError_

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "stencilcraft"


def fixture(name):
    return FIXTURES / f"{name}.stencilcraft"


class TestPhase6Examples(unittest.TestCase):
    def test_cuttable_examples_read_and_load(self):
        for name, min_paths in (
            ("botanical-stencil", 1),
            ("editor-herbs-label", 1),
            ("operations-mixed", 3),
        ):
            with self.subTest(name):
                doc = stencilcraft.read(fixture(name))
                self.assertGreater(len(doc.shapes), 0)
                drawing = stencilcraft.load(fixture(name))
                self.assertGreaterEqual(len(drawing.paths), min_paths)

    def test_engrave_only_phase6_examples_read_and_refuse_load(self):
        for name in ("sweep-fill", "sweep-crosshatch"):
            with self.subTest(name):
                doc = stencilcraft.read(fixture(name))
                self.assertEqual(len(doc.operations), 1)
                self.assertIn("strategy", doc.operations[0].changed)
                self.assertIn("fill", doc.operations[0].changed)
                with self.assertRaisesRegex(ImportError_, "nothing StencilCraft would send to a cutter"):
                    stencilcraft.load(fixture(name))

    def test_image_only_document_reads_and_refuses_load(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline fc10a0a; the fork already behaved this way."""
        raw = json.loads(fixture("starter").read_text())
        raw["shapes"] = []
        raw["images"] = [{"id": 1, "x_mm": 10.0, "y_mm": 10.0, "width_mm": 20.0, "height_mm": 20.0}]
        raw["layers"][0]["members"] = []
        raw["operations"] = [{"id": 1, "name": "Cut", "kind": "cut", "visible": True, "members": []}]
        data = json.dumps(raw).encode()
        doc = stencilcraft.read("image-only.stencilcraft", data=data)
        self.assertEqual(len(doc.images), 1)
        with self.assertRaisesRegex(ImportError_, "nothing StencilCraft would send to a cutter"):
            stencilcraft.load("image-only.stencilcraft", data=data)


class TestOperationSettingsDetection(unittest.TestCase):
    def test_strategy_fill_and_raster_detected_and_warned(self):
        base = json.loads(fixture("starter").read_text())
        for key, settings in (
            ("fill", {"strategy": "fill", "fill": {"line_interval_mm": 2.0, "angle_deg": 0.0}}),
            ("raster", {"strategy": "raster", "raster": {"line_interval_mm": 1.0, "mode": "grayscale"}}),
        ):
            with self.subTest(key):
                raw = json.loads(json.dumps(base))
                raw["operations"][0]["settings"] = settings
                data = json.dumps(raw).encode()
                doc = stencilcraft.read("settings.stencilcraft", data=data)
                self.assertIn("strategy", doc.operations[0].changed)
                self.assertIn(key, doc.operations[0].changed)
                drawing = stencilcraft.load("settings.stencilcraft", data=data)
                text = " ".join(drawing.warnings)
                self.assertIn("operation settings are not used", text)
                self.assertIn("fill and raster settings are not used", text)

    def test_explicit_none_strategy_fill_raster_are_not_changed(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline fc10a0a; the fork already behaved this way."""
        raw = json.loads(fixture("starter").read_text())
        raw["operations"][0]["settings"] = {"strategy": None, "fill": None, "raster": None}
        data = json.dumps(raw).encode()
        doc = stencilcraft.read("defaults.stencilcraft", data=data)
        self.assertEqual(doc.operations[0].changed, [])
        drawing = stencilcraft.load("defaults.stencilcraft", data=data)
        text = " ".join(drawing.warnings)
        self.assertNotIn("operation settings are not used", text)
        self.assertNotIn("fill and raster settings are not used", text)


class TestPhase6RoundTrip(unittest.TestCase):
    def test_strategy_fill_and_raster_settings_survive_round_trip(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline fc10a0a; the fork already behaved this way."""
        raw = json.loads(fixture("starter").read_text())
        fill_settings = {
            "power": 40.0,
            "speed_mm_per_min": 1200.0,
            "passes": 1,
            "strategy": "fill",
            "fill": {
                "line_interval_mm": 2.0,
                "angle_deg": 45.0,
                "bidirectional": True,
                "overscan_mm": 0.5,
                "cross_hatch": True,
                "flatten_tolerance_mm": 0.01,
            },
        }
        raster_settings = {
            "power": 60.0,
            "speed_mm_per_min": 2000.0,
            "passes": 1,
            "strategy": "raster",
            "raster": {
                "line_interval_mm": 2.0,
                "mode": "grayscale",
                "threshold": 128,
                "min_power_pct": 0.0,
                "max_power_pct": 100.0,
                "invert": False,
                "scan_angle_deg": 0.0,
                "bidirectional": True,
                "overscan_mm": 1.0,
                "dither": "bayer",
            },
        }
        raw["operations"][0]["settings"] = fill_settings
        raw["operations"][1]["settings"] = raster_settings

        with tempfile.TemporaryDirectory() as tmp:
            src = pathlib.Path(tmp) / "src.stencilcraft"
            dst = pathlib.Path(tmp) / "dst.stencilcraft"
            src.write_text(json.dumps(raw))
            project, _notes = editor_model.open_design(src)
            editor_model.save_design(dst, project)
            written = json.loads(dst.read_text())

        by_kind = {op["kind"]: op for op in written["operations"]}
        self.assertEqual(by_kind["cut"]["settings"], fill_settings)
        self.assertEqual(by_kind["engrave"]["settings"], raster_settings)

    def test_image_targeted_raster_op_survives_round_trip(self):
        # 1x1 white PNG
        png_b64 = (
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
            "z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
        raster_settings = {
            "power": 60.0,
            "speed_mm_per_min": 2000.0,
            "passes": 1,
            "strategy": "raster",
            "raster": {"line_interval_mm": 2.0, "mode": "grayscale"},
        }
        doc = {
            "stencilcraft": {"name": "stencilcraft", "version": 2},
            "board": {"width_mm": 100.0, "height_mm": 150.0},
            "kerf": {"apply_to_exports": False, "width_mm": 0.0},
            "layers": [{"name": "base", "visible": True, "members": []}],
            "operations": [
                {
                    "id": 2,
                    "name": "gradient",
                    "kind": "engrave",
                    "members": [1],
                    "settings": raster_settings,
                }
            ],
            "shapes": [],
            "next-shape-id": 3,
            "images": [
                {
                    "id": 1,
                    "name": "gradient",
                    "x_mm": 10.0,
                    "y_mm": 10.0,
                    "width_mm": 16.0,
                    "height_mm": 16.0,
                    "width_px": 1,
                    "height_px": 1,
                    "png_base64": png_b64,
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            src = pathlib.Path(tmp) / "src.stencilcraft"
            dst = pathlib.Path(tmp) / "dst.stencilcraft"
            src.write_text(json.dumps(doc))
            project, _notes = editor_model.open_design(src)
            editor_model.save_design(dst, project)
            written = json.loads(dst.read_text())

        self.assertEqual(len(written["images"]), 1)
        self.assertEqual(len(written["operations"]), 1)
        op = written["operations"][0]
        self.assertEqual(op["kind"], "engrave")
        self.assertEqual(op["members"], [written["images"][0]["id"]])
        self.assertEqual(op["settings"], raster_settings)

    def test_empty_member_raster_op_survives_round_trip(self):
        raster_settings = {
            "power": 50.0,
            "speed_mm_per_min": 1500.0,
            "passes": 1,
            "strategy": "raster",
            "raster": {"line_interval_mm": 1.0, "mode": "grayscale"},
        }
        doc = {
            "stencilcraft": {"name": "stencilcraft", "version": 2},
            "board": {"width_mm": 100.0, "height_mm": 150.0},
            "kerf": {"apply_to_exports": False, "width_mm": 0.0},
            "layers": [{"name": "base", "visible": True, "members": []}],
            "operations": [
                {
                    "id": 1,
                    "name": "no image",
                    "kind": "engrave",
                    "members": [],
                    "settings": raster_settings,
                }
            ],
            "shapes": [],
            "next-shape-id": 1,
            "images": [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            src = pathlib.Path(tmp) / "src.stencilcraft"
            dst = pathlib.Path(tmp) / "dst.stencilcraft"
            src.write_text(json.dumps(doc))
            project, _notes = editor_model.open_design(src)
            editor_model.save_design(dst, project)
            written = json.loads(dst.read_text())

        self.assertEqual(len(written["operations"]), 1)
        self.assertEqual(written["operations"][0]["members"], [])
        self.assertEqual(written["operations"][0]["settings"], raster_settings)
        self.assertEqual(written.get("images", []), [])
