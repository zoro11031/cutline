"""The Qt window's StencilCraft paths: Design opening a .stencilcraft, Save As .stencilcraft,
Import and drop, the kerf control, and Save Design and Material as .2mf after opening one in Send.

Expected values come from the fixtures' own JSON (see tests/test_stencilcraft_features.py)."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from cutline import editor_model, presets, regmarks, stencilcraft, twomf

try:
    from PySide6.QtWidgets import QApplication, QFileDialog
    from cutline import qt_gui
    import tests.test_qt_frontend as qt_base
except ImportError:
    qt_gui = None

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "stencilcraft"
FEATURES = FIXTURES / "oracle" / "features.stencilcraft"
FRAME = FIXTURES / "stencil-frame.stencilcraft"
PRINT_CUT = FIXTURES / "oracle" / "print-cut.stencilcraft"
VINYL = presets.Preset("Glossy vinyl", "Settings you saved.", "measured",
                       dict(force=9, speed=5, passes=1, depth=1, blade_diameter_mm=0.9, lift_head=True))


@unittest.skipIf(qt_gui is None, "Install PySide6 to run Qt frontend tests")
class TestQtStencilCraft(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        qt_base.TestQtFrontend.setUp(self)      # the Send window, offline, with its own settings folder
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.window.open_design()
        self.design = self.window.design

    def open(self, path):
        with mock.patch.object(self.design, "may_replace", return_value=True):
            self.design.open_path(path)

    def test_open_a_stencilcraft_document_in_design(self):
        self.open(FEATURES)
        project = self.design.project
        self.assertEqual([layer.name for layer in project.layers], ["cut", "engrave"])
        self.assertIn("Sticker", [s.kind for s in project.shapes])
        self.assertIn("Compound", [s.kind for s in project.shapes])
        self.assertIsNone(self.design.path)          # an import: Save asks where
        # The document's grid: 12.5 mm, 4 divisions, shown; snap to grid on, smart snapping off.
        self.assertEqual((self.design.spacing.value(), self.design.grid_divisions.value()), (12.5, 4))
        self.assertTrue(self.design.show_grid.isChecked())
        self.assertEqual((self.design.snap.isChecked(), self.design.smart_snap.isChecked()), (True, False))

    def test_save_as_stencilcraft(self):
        self.open(FEATURES)
        self.design.spacing.setValue(7.5)
        target = self.folder / "saved.stencilcraft"
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            self.assertTrue(self.design.save(as_new=True))
        doc = json.loads(target.read_text())
        source = json.loads(FEATURES.read_text())
        self.assertEqual([s["path"] for s in doc["shapes"]], [s["path"] for s in source["shapes"]])
        self.assertEqual(doc["grid"]["spacing_mm"], 7.5)
        self.assertEqual(self.design.path, target)

    def test_import_and_drop_bring_the_whole_design(self):
        own = editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 5, 5, 10, 10, layer="Mine"),),
                                   layers=(editor_model.Layer("Mine"),), kerf=editor_model.Kerf(0.3, True))
        self.design.replace_document(own)
        with mock.patch.object(self.design, "message") as message:
            self.design.import_art_path(FRAME)
        project = self.design.project
        self.assertEqual([layer.name for layer in project.layers], ["Mine", "cut"])
        self.assertEqual(project.kerf, own.kerf)
        self.assertIn("keeps its own kerf 0.3 mm", message.call_args.args[0])
        self.design.open_dropped([FEATURES])
        kinds = [s.kind for s in self.design.project.shapes]
        self.assertIn("Sticker", kinds)
        self.assertEqual([layer.name for layer in self.design.project.layers], ["Mine", "cut", "engrave"])
        self.design.undo()
        self.assertNotIn("Sticker", [s.kind for s in self.design.project.shapes])

    def test_the_kerf_control(self):
        self.open(FRAME)
        panel = self.design.kerf_panel
        # stencil-frame: "kerf": {"width_mm": 0.2, "apply_to_exports": true}
        self.assertEqual((panel.width.value(), panel.join.currentData(), panel.apply.isChecked()), (0.2, "miter", True))
        panel.width.setValue(0.35)
        panel.join.setCurrentIndex(panel.join.findData("round"))
        self.assertEqual(self.design.project.kerf, editor_model.Kerf(0.35, True, "round", 4.0))
        self.design.undo()
        self.assertEqual(self.design.project.kerf, editor_model.Kerf(0.35, True, "miter", 4.0))
        self.design.set_unit("in", persist=False)
        self.assertAlmostEqual(panel.width.value(), 0.35 / 25.4, places=4)
        target = self.folder / "kerf.stencilcraft"
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            self.design.save(as_new=True)
        self.assertEqual(json.loads(target.read_text())["kerf"], {"width_mm": 0.35, "apply_to_exports": True})
        # What Send will cut says so.
        warnings = self.design.project.artwork().warnings
        self.assertTrue(any("Kerf compensation applied" in w and "0.35 mm" in w for w in warnings))

    def test_save_design_and_material_after_opening_a_stencilcraft_in_send(self):
        source = self.folder / "layered.stencilcraft"
        stencilcraft.save(source, editor_model.Project(200, 100, (
            editor_model.Shape("Rectangle", 10, 10, 40, 30, layer="Vinyl"),), layers=(
            editor_model.Layer("Vinyl", material=VINYL.name),)))
        with mock.patch.object(presets, "user_dir", return_value=self.folder / "presets"):
            presets.save(VINYL)
            self.window.load_artwork(source)
            target = self.folder / "design.2mf"
            with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                self.window.save_package()
            package = twomf.read(target)
        self.assertEqual(package.stencilcraft, source.read_bytes())
        self.assertIn(VINYL.name, [m.name for m in package.materials])


    def test_print_and_cut_marks_open_in_page_setup_with_the_warning(self):
        self.open(PRINT_CUT)
        project, design, shape = self.design.project, self.design, self.design.mark_shape
        self.assertEqual((project.width, project.height), (124.0, 174.0))
        self.assertEqual(project.registration, stencilcraft.print_cut_registration())
        self.assertTrue(design.register.isChecked())
        self.assertEqual((design.inset.value(), design.length.value(), design.thickness.value()), (0.0, 6.0, 1.5))
        self.assertEqual((shape.square.value(), shape.anchor.currentData()), (6.0, regmarks.OUTER))
        self.assertIn("never been cut-tested", shape.warning.text())
        self.assertTrue(design.marks_form.isRowVisible(shape.warning))
        # Page Setup and Send read the same limits.
        self.assertEqual((design.inset.minimum(), design.thickness.maximum(), shape.square.minimum(),
                          shape.square.maximum()),
                         (regmarks.INSET.low, regmarks.THICKNESS.high, regmarks.SQUARE.low, regmarks.SQUARE.high))
        controls = self.window.controls
        self.assertEqual((controls["mark_inset_mm"].minimum(), controls["mark_left_inset_mm"].minimum(),
                          controls["mark_thickness_mm"].maximum()),
                         (regmarks.INSET.low, regmarks.INSET.low, regmarks.THICKNESS.high))

    def test_square_and_l_placement_are_page_setup_settings(self):
        self.open(PRINT_CUT)
        shape = self.design.mark_shape
        shape.square.setValue(5.5)      # not the 5 mm default, which a dropped setting would also give
        self.assertEqual(self.design.project.registration.square_mm, 5.5)
        shape.anchor.setCurrentIndex(shape.anchor.findData(regmarks.CENTRE))
        self.assertEqual(self.design.project.registration.anchor, regmarks.CENTRE)
        self.design.undo()
        self.assertEqual(self.design.project.registration.anchor, regmarks.OUTER)
        # Back inside what Cutline has cut before: the warning goes.
        shape.anchor.setCurrentIndex(shape.anchor.findData(regmarks.CENTRE))
        shape.square.setValue(5)
        self.design.inset.setValue(10)
        self.design.thickness.setValue(1)
        self.assertEqual(shape.warning.text(), "")
        self.assertFalse(self.design.marks_form.isRowVisible(shape.warning))

    def test_l_marks_are_drawn_at_their_printed_length(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QGraphicsLineItem
        self.open(PRINT_CUT)
        self.design.canvas.redraw()
        arms = [item for item in self.design.canvas.scene().items()
                if isinstance(item, QGraphicsLineItem) and abs(item.pen().widthF() - 1.5) < 1e-9]
        self.assertEqual(len(arms), 4)
        # Butt ends, as printed: a square cap would add half the 1.5 mm line at each end.
        self.assertEqual({item.pen().capStyle() for item in arms}, {Qt.PenCapStyle.FlatCap})
        right = max(max(item.line().x1(), item.line().x2()) for item in arms)
        self.assertEqual(right, 124.0)

    def test_send_registers_against_the_marks_and_warns(self):
        self.open(PRINT_CUT)
        self.window.review_design(self.design.project, "Cut")
        self.window.rebuild()
        job = self.window.job
        self.assertEqual(job.marks, stencilcraft.print_cut_marks(100.0, 150.0))
        self.assertEqual(job.blocked, [])
        self.assertTrue(any("never been cut-tested" in w for w in job.warnings))


if __name__ == "__main__":
    unittest.main()
