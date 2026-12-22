"""Tests for StencilCraft fill-strategy hatching and fill_pattern angle round-trip."""

import json
import math
import pathlib
import tempfile
import unittest

from cutline import editor_model, pattern_fill, stencilcraft

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "stencilcraft"

PNG_1X1 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
    "z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class TestStencilCraftFill(unittest.TestCase):
    def test_sweep_fill_fixture_hatches_horizontal_segments(self):
        doc = stencilcraft.read(FIXTURES / "sweep-fill.stencilcraft")
        op = doc.operations[0]
        settings = stencilcraft.operation_fill_settings(op)
        self.assertEqual(
            settings,
            pattern_fill.FillSettings(
                line_interval_mm=2.0,
                angle_deg=0.0,
                cross_hatch=False,
                bidirectional=True,
                overscan_mm=1.0,
            ),
        )
        segments = stencilcraft.hatch_operation(doc, op)
        # 30x30 square with 2.0 mm spacing -> 15 horizontal scanlines, 1.0 mm overscan on each side.
        self.assertEqual(len(segments), 15)
        for p0, p1 in segments:
            self.assertAlmostEqual(p0[1], p1[1], places=9)
            self.assertAlmostEqual(min(p0[0], p1[0]), 9.0, places=9)
            self.assertAlmostEqual(max(p0[0], p1[0]), 41.0, places=9)

    def test_sweep_crosshatch_fixture_hatches_two_perpendicular_angles(self):
        doc = stencilcraft.read(FIXTURES / "sweep-crosshatch.stencilcraft")
        op = doc.operations[0]
        settings = stencilcraft.operation_fill_settings(op)
        self.assertEqual(
            settings,
            pattern_fill.FillSettings(
                line_interval_mm=3.0,
                angle_deg=45.0,
                cross_hatch=True,
                bidirectional=True,
                overscan_mm=0.5,
            ),
        )
        segments = stencilcraft.hatch_operation(doc, op)
        expected_per_pass = math.floor((30.0 * math.sqrt(2.0)) / 3.0)
        self.assertEqual(len(segments), 2 * expected_per_pass)
        pos_diag = sum(1 for p0, p1 in segments if math.isclose(p1[0] - p0[0], p1[1] - p0[1], abs_tol=1e-6))
        neg_diag = sum(1 for p0, p1 in segments if math.isclose(p1[0] - p0[0], -(p1[1] - p0[1]), abs_tol=1e-6))
        self.assertEqual(pos_diag, expected_per_pass)
        self.assertEqual(neg_diag, expected_per_pass)

    def test_non_fill_operations_return_none_and_empty(self):
        doc = stencilcraft.read(FIXTURES / "starter.stencilcraft")
        outline_op = doc.operations[0]
        self.assertIsNone(stencilcraft.operation_fill_settings(outline_op))
        self.assertEqual(stencilcraft.hatch_operation(doc, outline_op), [])

        raster_op = stencilcraft.SCOperation(
            raw={},
            id=99,
            name="raster",
            kind="engrave",
            visible=True,
            members=list(outline_op.members),
            settings={"strategy": "raster", "raster": {"line_interval_mm": 1.0}},
            changed=["strategy", "raster"],
        )
        self.assertIsNone(stencilcraft.operation_fill_settings(raster_op))
        self.assertEqual(stencilcraft.hatch_operation(doc, raster_op), [])

    def test_fill_pattern_angle_deg_round_trip(self):
        base = json.loads((FIXTURES / "starter.stencilcraft").read_text())
        for angle in (0.0, 37.5):
            with self.subTest(angle=angle):
                raw = json.loads(json.dumps(base))
                raw["shapes"][0].setdefault("production", {})["fill_pattern"] = {
                    "png_base64": PNG_1X1,
                    "tile_mm": 10.0,
                    "angle_deg": angle,
                }
                with tempfile.TemporaryDirectory() as tmp:
                    src = pathlib.Path(tmp) / "src.stencilcraft"
                    dst = pathlib.Path(tmp) / "dst.stencilcraft"
                    src.write_text(json.dumps(raw))
                    project, _notes = editor_model.open_design(src)
                    editor_model.save_design(dst, project)
                    written = json.loads(dst.read_text())
                self.assertEqual(
                    written["shapes"][0]["production"]["fill_pattern"]["angle_deg"],
                    angle,
                )


if __name__ == "__main__":
    unittest.main()
