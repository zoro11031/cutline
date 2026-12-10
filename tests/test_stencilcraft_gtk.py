"""The GTK window's StencilCraft paths: Design opening a .stencilcraft, Save As .stencilcraft,
Import and drop, the kerf control, and Save Design and Material as .2mf after opening one in Send.
Needs a display (run under xvfb-run with GSK_RENDERER=cairo); without one each test skips.

Expected values come from the fixtures' own JSON (see tests/test_stencilcraft_features.py)."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from cutline import editor_model, presets, regmarks, stencilcraft, twomf

try:
    from cutline import gui
    import tests.test_gui as gtk_base
except ImportError:
    gui = None

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "stencilcraft"
FEATURES = FIXTURES / "oracle" / "features.stencilcraft"
FRAME = FIXTURES / "stencil-frame.stencilcraft"
PRINT_CUT = FIXTURES / "oracle" / "print-cut.stencilcraft"
VINYL = presets.Preset("Glossy vinyl", "Settings you saved.", "measured",
                       dict(force=9, speed=5, passes=1, depth=1, blade_diameter_mm=0.9, lift_head=True))


@unittest.skipUnless(gui is not None, "GTK and PyGObject are required")
class TestGtkStencilCraft(unittest.TestCase):
    def setUp(self):
        gtk_base.TestDesignWorkspace.setUp(self)     # its own settings folder
        self.win = gtk_base.TestDesignWorkspace.make_window(self)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.win.on_edit_template(blank=True)
        self.design = self.win.design

    def open(self, path):
        with mock.patch.object(self.design, "confirm_discard", lambda continuation: continuation()):
            self.design.open_path(path)

    def test_open_a_stencilcraft_document_in_design(self):
        self.open(FEATURES)
        project = self.design.project
        self.assertEqual([layer.name for layer in project.layers], ["cut", "engrave"])
        self.assertIn("Sticker", [s.kind for s in project.shapes])
        self.assertIsNone(self.design.project_path)
        # The document's grid: 12.5 mm, 4 divisions, shown; snap to grid on, smart snapping off.
        self.assertEqual((self.design.grid_spacing.get_value(), self.design.grid_divisions.get_value()), (12.5, 4))
        self.assertTrue(self.design.show_grid.get_active())
        self.assertEqual((self.design.snap.get_active(), self.design.smart_snap.get_active()), (True, False))

    def test_save_as_stencilcraft(self):
        self.open(FEATURES)
        self.design.grid_spacing.set_value(7.5)
        target = self.folder / "saved.stencilcraft"
        self.design.write_design(target, None)
        doc = json.loads(target.read_text())
        source = json.loads(FEATURES.read_text())
        self.assertEqual([s["path"] for s in doc["shapes"]], [s["path"] for s in source["shapes"]])
        self.assertEqual(doc["grid"]["spacing_mm"], 7.5)
        self.assertEqual(self.design.project_path, target)

    def test_import_and_drop_bring_the_whole_design(self):
        own = editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 5, 5, 10, 10, layer="Mine"),),
                                   layers=(editor_model.Layer("Mine"),), kerf=editor_model.Kerf(0.3, True))
        self.design.replace_document(own)
        with mock.patch.object(self.design, "show_message") as message:
            self.design.import_art_path(FRAME)
        project = self.design.project
        self.assertEqual([layer.name for layer in project.layers], ["Mine", "cut"])
        self.assertEqual(project.kerf, own.kerf)
        self.assertIn("keeps its own kerf 0.3 mm", message.call_args.args[0])
        self.design.open_dropped([FEATURES])
        self.assertIn("Sticker", [s.kind for s in self.design.project.shapes])
        self.assertEqual([layer.name for layer in self.design.project.layers], ["Mine", "cut", "engrave"])
        self.design.change_history(self.design.history.undo)
        self.assertNotIn("Sticker", [s.kind for s in self.design.project.shapes])

    def test_the_kerf_control(self):
        self.open(FRAME)
        panel = self.design.kerf_panel
        # stencil-frame: "kerf": {"width_mm": 0.2, "apply_to_exports": true}
        self.assertEqual((panel.width.get_value(), panel.join.get_selected(), panel.apply.get_active()), (0.2, 0, True))
        panel.width.set_value(0.35)
        panel.join.set_selected(1)        # Round
        self.assertEqual(self.design.project.kerf, editor_model.Kerf(0.35, True, "round", 4.0))
        self.design.change_history(self.design.history.undo)
        self.assertEqual(self.design.project.kerf, editor_model.Kerf(0.35, True, "miter", 4.0))
        self.design.set_unit("in", persist=False)
        self.assertAlmostEqual(panel.width.get_value(), 0.35 / 25.4, places=4)
        target = self.folder / "kerf.stencilcraft"
        self.design.write_design(target, None)
        self.assertEqual(json.loads(target.read_text())["kerf"], {"width_mm": 0.35, "apply_to_exports": True})
        warnings = self.design.project.artwork().warnings
        self.assertTrue(any("Kerf compensation applied" in w and "0.35 mm" in w for w in warnings))

    def test_save_design_and_material_after_opening_a_stencilcraft_in_send(self):
        source = self.folder / "layered.stencilcraft"
        stencilcraft.save(source, editor_model.Project(200, 100, (
            editor_model.Shape("Rectangle", 10, 10, 40, 30, layer="Vinyl"),), layers=(
            editor_model.Layer("Vinyl", material=VINYL.name),)))
        target = self.folder / "design.2mf"
        with mock.patch.object(presets, "user_dir", return_value=self.folder / "presets"), \
                mock.patch.object(gui, "save_file", lambda parent, title, name, chosen: chosen(str(target))):
            presets.save(VINYL)
            self.win.open_any_path(source)
            self.win.on_save_package()
            package = twomf.read(target)
        self.assertEqual(package.stencilcraft, source.read_bytes())
        self.assertIn(VINYL.name, [m.name for m in package.materials])


    def test_print_and_cut_marks_open_in_page_setup_with_the_warning(self):
        self.open(PRINT_CUT)
        project, design, shape = self.design.project, self.design, self.design.mark_shape
        self.assertEqual((project.width, project.height), (124.0, 174.0))
        self.assertEqual(project.registration, stencilcraft.print_cut_registration())
        self.assertTrue(design.register.get_active())
        self.assertEqual((design.mark_inset.get_value(), design.mark_length.get_value(),
                          design.mark_thickness.get_value()), (0.0, 6.0, 1.5))
        self.assertEqual((shape.square.get_value(), regmarks.ANCHORS[shape.anchor.get_selected()]),
                         (6.0, regmarks.OUTER))
        self.assertIn("never been cut-tested", shape.warning.get_label())
        self.assertTrue(shape.warning.get_visible())
        # Page Setup and Send read the same limits.
        limits = lambda spin: (spin.get_adjustment().get_lower(), spin.get_adjustment().get_upper())
        self.assertEqual(limits(design.mark_inset), (regmarks.INSET.low, regmarks.INSET.high))
        self.assertEqual(limits(design.mark_thickness), (regmarks.THICKNESS.low, regmarks.THICKNESS.high))
        self.assertEqual(limits(shape.square), (regmarks.SQUARE.low, regmarks.SQUARE.high))
        self.assertEqual(limits(self.win.r_inset), (regmarks.INSET.low, regmarks.INSET.high))
        self.assertEqual(limits(self.win.r_side_insets[0]), (regmarks.INSET.low, regmarks.INSET.high))
        self.assertEqual(limits(self.win.r_thickness), (regmarks.THICKNESS.low, regmarks.THICKNESS.high))

    def test_square_and_l_placement_are_page_setup_settings(self):
        self.open(PRINT_CUT)
        shape = self.design.mark_shape
        shape.square.set_value(5.5)     # not the 5 mm default, which a dropped setting would also give
        self.assertEqual(self.design.project.registration.square_mm, 5.5)
        shape.anchor.set_selected(regmarks.ANCHORS.index(regmarks.CENTRE))
        self.assertEqual(self.design.project.registration.anchor, regmarks.CENTRE)
        self.design.change_history(self.design.history.undo)
        self.assertEqual(self.design.project.registration.anchor, regmarks.OUTER)
        shape.anchor.set_selected(regmarks.ANCHORS.index(regmarks.CENTRE))
        shape.square.set_value(5)
        self.design.mark_inset.set_value(10)
        self.design.mark_thickness.set_value(1)
        self.assertEqual(shape.warning.get_label(), "")
        self.assertFalse(shape.warning.get_visible())

    def test_send_registers_against_the_marks_and_warns(self):
        self.open(PRINT_CUT)
        self.win.review_design(self.design.project, "Cut")
        self.win.rebuild()
        job = self.win.job
        self.assertEqual(job.marks, stencilcraft.print_cut_marks(100.0, 150.0))
        self.assertEqual(job.blocked, [])
        self.assertTrue(any("never been cut-tested" in w for w in job.warnings))


if __name__ == "__main__":
    unittest.main()
