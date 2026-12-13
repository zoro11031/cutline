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

    def test_import_notes_keep_the_status_bar_one_line_and_the_notice_three(self):
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        design = self.design
        footer = design.status.parentWidget()
        before = footer.height()
        _project, notes = editor_model.open_design(PRINT_CUT)
        lines = [line for line in notes.splitlines() if line.strip()]
        self.assertGreaterEqual(len(lines), 2)
        self.open(PRINT_CUT)
        self.app.processEvents()
        self.assertEqual(design.status.text(), f"{len(lines)} import notes")
        self.assertEqual(footer.height(), before, "the status bar does not grow")
        self.assertEqual(design.notice_label.text(), notes, "the notice keeps every note")
        spacing = design.notice_label.fontMetrics().lineSpacing()
        self.assertLessEqual(design.notice_text.height(), 3 * spacing + 2)
        self.assertGreater(design.notice_text.verticalScrollBar().maximum(), 0, "the rest scrolls")
        design.message("One line.")
        self.assertEqual(design.status.text(), "One line.")

    def test_import_notes_fill_a_three_line_notice_and_the_status_bar_stays_one_line(self):
        self.shown()
        design = self.design
        footer = design.status.parentWidget()
        footer_height = footer.height()
        _project, notes = editor_model.open_design(PRINT_CUT)
        lines = [line for line in notes.splitlines() if line.strip()]
        self.assertGreaterEqual(len(lines), 3)
        self.open(PRINT_CUT)
        self.app.processEvents()
        # The status bar only counts the notes, on one line; the bar does not grow.
        self.assertEqual(design.status.text(), f"{len(lines)} import notes")
        self.assertEqual(footer.height(), footer_height)
        self.assertLessEqual(design.status.height(), design.status.fontMetrics().height() + 2)
        # The notice has every note, shows about three lines of them and scrolls for the rest.
        self.assertEqual(design.notice_label.text(), notes)
        spacing = design.notice_label.fontMetrics().lineSpacing()
        self.assertTrue(design.notice_bar.isVisible())
        self.assertGreater(design.notice_text.height(), 2 * spacing)
        self.assertLessEqual(design.notice_text.height(), 3 * spacing + 2)
        self.assertTrue(design.notice_text.scrolls())
        bar = design.notice_text.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(bar.maximum())     # the last note can be scrolled to
        self.assertEqual(bar.value(), bar.maximum())
        # A long one-line message is cut short in the status bar, never wrapped.
        design.message("A message far longer than the status bar has room for. " * 20)
        self.app.processEvents()
        self.assertEqual(footer.height(), footer_height)
        self.assertTrue(design.status.shown_text().endswith("…"))
        self.assertEqual(bar.value(), 0, "a new message shows from its start")
        design.dismiss_notice_button.click()
        self.assertFalse(design.notice_bar.isVisible())
        dismissed = design.status.text()
        design.refresh_status()
        self.assertEqual(dismissed, design.status.text(), "Dismiss puts back the document's own line")
        self.assertNotIn("note", dismissed)
        # The count goes with Dismiss too.
        design.message(notes, kind="import")
        self.assertEqual(design.status.text(), f"{len(lines)} import notes")
        design.dismiss_notice_button.click()
        self.assertEqual(design.status.text(), dismissed)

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

    def test_save_as_stencilcraft_names_what_is_not_written(self):
        self.design.replace_document(editor_model.Project(
            200, 200, (editor_model.Shape("Rectangle", 10, 10, 20, 20, line_style="dashed"),),
            registration=editor_model.Registration(10.0, 10.0, 1.0, regmarks.THREE)))
        target = self.folder / "noted.stencilcraft"
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")), \
                mock.patch.object(self.design, "message") as message:
            self.assertTrue(self.design.save(as_new=True))
        said = message.call_args.args[0]
        self.assertIn("registration marks set in Page Setup are not saved", said)
        self.assertIn("1 dashed or dotted line saved as solid lines", said)

    def test_a_design_a_project_cannot_hold_is_not_saved_as_one(self):
        self.open(FEATURES)
        target = self.folder / "big.scc-template"
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")), \
                mock.patch.object(editor_model, "MAX_EXTRA_CHARS", 64), \
                mock.patch.object(self.design, "message") as message:
            self.assertFalse(self.design.save(as_new=True))
        self.assertIn("cannot be saved as a Cutline project", message.call_args.args[0])
        self.assertFalse(target.exists())
        self.assertIsNone(self.design.path)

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

    def test_a_hostile_document_is_refused_politely_or_opens_with_a_note(self):
        # A coordinate of 400 digits once escaped as OverflowError, and overrides that are not
        # pairs as TypeError: both past the window's handler, so no message and a traceback.
        doc = json.loads(FRAME.read_text())
        doc["shapes"][0]["path"][0] = {"MoveTo": {"x": 10 ** 400, "y": 0}}
        huge = self.folder / "huge.stencilcraft"
        huge.write_text(json.dumps(doc))
        before = self.design.project
        with mock.patch.object(self.design, "message") as message:
            self.design.import_art_path(huge)
            self.open(huge)
        self.assertEqual(self.design.project, before)
        self.assertEqual(message.call_count, 2)
        for call in message.call_args_list:
            self.assertIn("cannot be read: shape 1, element 1: a point is not a usable position", call.args[0])
            self.assertEqual(call.kwargs.get("level"), "warning")
        doc = json.loads(FRAME.read_text())
        doc["cutline"] = {"version": 1, "layers": {doc["layers"][0]["name"]: {"overrides": [[{}, 1]]}}}
        bad = self.folder / "overrides.stencilcraft"
        bad.write_text(json.dumps(doc))
        with mock.patch.object(self.design, "message") as message:
            self.design.import_art_path(bad)
        self.assertIn("are not valid and were not used", message.call_args.args[0])
        self.assertGreater(len(self.design.project.shapes), len(before.shapes))

    def test_the_kerf_control(self):
        """Kerf is a cut setting: each blade has its own, a tool holder can override it, and a
        document whose kerf applies to output sets the override of both holders."""
        from cutline import config, desktop_help
        window = self.window
        self.assertFalse(hasattr(self.design, "kerf_panel"), "Page Setup no longer has a Kerf section")
        self.assertEqual(window.kerf_field.specialValueText(), desktop_help.KERF_FROM_BLADE_TEXT)
        self.assertEqual(window.kerf_field.text(), "Blade's kerf")
        self.assertEqual(window.job_options()["holder_kerf"], {})

        # stencil-frame: "kerf": {"width_mm": 0.2, "apply_to_exports": true}
        with mock.patch.object(window, "message") as message:
            window.load_artwork(FRAME)
        said = [call.args[0] for call in message.call_args_list if "kerf" in call.args[0].lower()]
        self.assertEqual(len(said), 1, said)
        self.assertIn("0.2 mm", said[0])
        self.assertIn("both tool holders", said[0])
        self.assertEqual(window.kerf_state.override, {1: 0.2, 2: 0.2})
        self.assertEqual(window.kerf_field.value(), 0.2)
        self.assertIn(FRAME.name, window.kerf_note.text())
        self.assertEqual(window.job_options()["holder_kerf"][1].width_mm, 0.2)
        self.assertTrue(any("compensated for kerf" in w and "Tool Holder 1" in w and "0.2 mm" in w
                            for w in window.job.warnings), window.job.warnings)

        # A typed override is this holder's alone, and the job follows it.
        window.kerf_field.setValue(0.35)
        self.assertEqual(window.kerf_state.override, {1: 0.35, 2: 0.2})
        self.assertEqual(window.kerf_note.text(), "Set for this tool holder.")
        self.assertTrue(any("0.35 mm" in w for w in window.job.warnings))
        window.blade["holder"].holders.button(2).click()
        self.assertEqual(window.kerf_field.value(), 0.2)
        self.assertIn(FRAME.name, window.kerf_note.text())
        kerfs = window.job_options()["holder_kerf"]
        self.assertEqual((kerfs[1].width_mm, kerfs[2].width_mm), (0.35, 0.2), "each holder keeps its own")
        window.blade["holder"].holders.button(1).click()
        self.assertEqual(window.kerf_field.value(), 0.35)

        # Other artwork: the document's override goes with the document, the typed one stays.
        window.load_artwork(FIXTURES / "starter.stencilcraft")
        self.assertEqual(window.kerf_state.override, {1: 0.35, 2: None})

        # Blade's kerf: the lowest value. With no blade known, no kerf is applied.
        window.kerf_field.setValue(window.kerf_field.minimum())
        self.assertEqual(window.kerf_state.override[1], None)
        self.assertEqual(window.kerf_note.text(), "", "no blade has a kerf: nothing to say")
        self.assertFalse(window.kerf_note.isVisibleTo(window))
        self.assertEqual(window.job_options()["holder_kerf"], {})
        # Each blade's kerf is kept in the settings file, and the blade the cutter reports brings its own.
        window.blade_kerf_fields["autoblade"].setValue(0.15)
        self.assertEqual(config.blade_kerf(), {"autoblade": 0.15})
        # Blades have a kerf now and this holder's blade is not known: none is applied, and the job says so.
        self.assertEqual([setting.width_mm for setting in window.job_options()["holder_kerf"].values()], [0.0, 0.0])
        self.assertTrue(any("Tool Holder 1: its blade is not known" in w for w in window.job.warnings), window.job.warnings)
        with mock.patch.object(window, "rebuild", wraps=window.rebuild) as rebuild:
            window.apply_tool_detection((2, 0))
        self.assertTrue(rebuild.called, "a blade with a kerf rebuilds the job")
        self.assertEqual(window.kerf_note.text(), "AutoBlade: 0.15 mm.")
        self.assertEqual(window.job_options()["holder_kerf"][1].width_mm, 0.15)
        self.assertIn("the AutoBlade's", window.job_options()["holder_kerf"][1].source)
        # 0 is no compensation, whatever the blade says.
        window.kerf_field.setValue(0)
        self.assertNotIn(1, window.job_options()["holder_kerf"])
        self.assertEqual(window.kerf_note.text(), "No kerf compensation for this tool holder.")
        # The corner join and limit go with the kerf.
        window.kerf_field.setValue(0.4)
        window.kerf_join.setCurrentIndex(window.kerf_join.findData("round"))
        self.assertEqual(window.job_options()["holder_kerf"][1].join, "round")
        self.assertFalse(window.kerf_corner_form.isRowVisible(window.kerf_limit))
        # A sent job owns its settings: the kerf cannot change under it.
        fields = (window.kerf_field, window.kerf_join, window.kerf_limit, *window.blade_kerf_fields.values())
        self.assertTrue(all(field.isEnabled() for field in fields))
        window.active_job = object()
        window.update_enabled_fields()
        self.assertFalse(any(field.isEnabled() for field in fields))
        window.active_job = None

    def test_a_design_sent_from_design_brings_its_kerf_to_send_once(self):
        self.open(FRAME)
        self.assertEqual(self.design.project.kerf, editor_model.Kerf(0.2, True, "miter", 4.0))
        drawn = self.design.project.artwork()
        self.assertEqual(drawn.kerf, (0.2, "miter", 4.0))
        self.assertFalse(any("Kerf" in w for w in drawn.warnings), "the design's artwork is as drawn")
        self.window.send_from_design()
        self.assertEqual(self.window.kerf_state.override, {1: 0.2, 2: 0.2})
        # Changed by hand, then the same design sent again: the hand's value stays.
        self.window.kerf_field.setValue(0.5)
        self.window.send_from_design()
        self.assertEqual(self.window.kerf_state.override, {1: 0.5, 2: 0.2})
        # The document keeps its own kerf for StencilCraft, whatever Send cuts with.
        target = self.folder / "kerf.stencilcraft"
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            self.design.save(as_new=True)
        self.assertEqual(json.loads(target.read_text())["kerf"], {"width_mm": 0.2, "apply_to_exports": True})

    def test_a_document_whose_kerf_does_not_apply_sets_nothing(self):
        doc = json.loads(FRAME.read_text())
        for name, kerf in (("off", {"width_mm": 0.2, "apply_to_exports": False}),
                           ("wide", {"width_mm": 15.0, "apply_to_exports": True})):
            doc["kerf"] = kerf
            path = self.folder / f"{name}.stencilcraft"
            path.write_text(json.dumps(doc))
            self.window.load_artwork(path)
            self.assertEqual(self.window.kerf_state.override, {1: None, 2: None}, name)
            self.assertIn("The file's kerf", self.window.source_label.text(), name)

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
        self.assertIn("have not been tested on a cutter", shape.warning.text())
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
        shape.anchor.setCurrentIndex(shape.anchor.findData(regmarks.CENTER))
        self.assertEqual(self.design.project.registration.anchor, regmarks.CENTER)
        self.design.undo()
        self.assertEqual(self.design.project.registration.anchor, regmarks.OUTER)
        # Back inside what Cutline has cut before: the warning goes.
        shape.anchor.setCurrentIndex(shape.anchor.findData(regmarks.CENTER))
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
        self.assertTrue(any("have not been tested on a cutter" in w for w in job.warnings))

    def shown(self):
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()

    def test_mark_shape_is_in_the_page_tab_and_kerf_in_cut_settings_with_the_shared_names_and_help(self):
        from cutline import desktop_help, kerf, qt_controls
        names, help_ = desktop_help.PAGE_CONTROL_NAMES, desktop_help.PAGE_HELP
        self.shown()
        self.open(PRINT_CUT)
        design, window = self.design, self.window
        design.open_page_setup()
        self.app.processEvents()
        self.assertEqual(design.dock.bottom.current_key(), "page")
        page = design.dock.panels["page"]
        shape = design.mark_shape
        # Kerf is a cut setting now: the Page tab has no Kerf section.
        self.assertNotIn("Kerf", page.sections)
        for field in (shape.square, shape.anchor, shape.warning):
            self.assertTrue(page.sections["Registration marks"].isAncestorOf(field))
            self.assertTrue(field.isVisibleTo(design))
        # Names and help come from desktop_help, as in the GTK window.
        for key, field, form in (("mark_square_mm", shape.square, design.marks_form),
                                 ("mark_anchor", shape.anchor, design.marks_form)):
            self.assertEqual(form.labelForField(field).text(), names[key])
            self.assertEqual(field.toolTip(), help_[key])
        self.assertEqual([shape.anchor.itemText(i) for i in range(shape.anchor.count())],
                         [desktop_help.ANCHOR_LABELS[a] for a in regmarks.ANCHORS])
        # Send: Kerf (mm) is in Cut Settings right under Blade; the corner join and limit are
        # with each blade's kerf in More Cut Options.
        kerf_names, kerf_help = desktop_help.KERF_NAMES, desktop_help.KERF_HELP
        settings = window.cut_form
        self.assertEqual(settings.getWidgetPosition(window.kerf_field)[0],
                         settings.getWidgetPosition(window.tool_picker)[0] + 1)
        for key, field, form in (("kerf", window.kerf_field, settings),
                                 ("kerf_join", window.kerf_join, window.kerf_corner_form),
                                 ("kerf_limit", window.kerf_limit, window.kerf_corner_form)):
            self.assertEqual(form.labelForField(field).text(), kerf_names[key])
            self.assertEqual(field.toolTip(), kerf_help[key])
        self.assertEqual([window.kerf_join.itemData(i) for i in range(window.kerf_join.count())], list(kerf.JOINS))
        # The untested-marks warning carries the warning icon and a caption-size text.
        self.assertIsInstance(shape.warning, qt_controls.WarningNote)
        self.assertEqual(shape.warning.property("role"), "warningNote")
        self.assertGreaterEqual(shape.warning.contentsMargins().left(), qt_controls.WarningNote.ICON)

    def test_the_stencilcraft_additions_in_the_inventory_are_all_there(self):
        from PySide6.QtWidgets import QAbstractButton, QLabel
        from cutline import design_tools, qt_design
        from tests import menu_inventory
        page = self.design.dock.panels["page"]
        names = {label.text() for label in page.findChildren(QLabel)}
        names |= {widget.accessibleName() for widget in page.findChildren(QAbstractButton)}
        self.assertEqual(menu_inventory.missing(names, menu_inventory.PAGE_TAB_CONTROLS), [])
        # Send's kerf controls, and one kerf field for every blade the picker can name.
        from cutline import tooling
        window = self.window
        labels = {form.labelForField(field).text() for field, form in (
            (window.kerf_field, window.cut_form), (window.kerf_join, window.kerf_corner_form),
            (window.kerf_limit, window.kerf_corner_form))}
        self.assertEqual(menu_inventory.missing(labels, menu_inventory.SEND_KERF_CONTROLS), [])
        self.assertEqual(window.kerf_corner_form.parentWidget().title(), menu_inventory.SEND_KERF_GROUP)
        self.assertEqual({key: window.kerf_corner_form.labelForField(field).text()
                          for key, field in window.blade_kerf_fields.items()},
                         {key: f"{name} (mm)" for key, name in tooling.BLADE_TYPES.items()})
        for suffix in menu_inventory.DESIGN_SUFFIXES:
            self.assertIn(f"*{suffix}", qt_design.DESIGN_FILTER)       # Open and Import
            self.assertIn(f"*{suffix}", qt_gui.ARTWORK_FILTER)        # Send's Open
            self.assertIn(suffix, design_tools.ARTWORK_SUFFIXES)       # drops


if __name__ == "__main__":
    unittest.main()
