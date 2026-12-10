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

    def test_save_as_stencilcraft_names_what_is_not_written(self):
        self.design.replace_document(editor_model.Project(
            200, 200, (editor_model.Shape("Rectangle", 10, 10, 20, 20, line_style="dashed"),),
            registration=editor_model.Registration(10.0, 10.0, 1.0, regmarks.THREE)))
        target = self.folder / "noted.stencilcraft"
        with mock.patch.object(self.design, "show_message") as message:
            self.design.write_design(target, None)
        said = message.call_args.args[0]
        self.assertIn("registration marks are not written", said)
        self.assertIn("line style of 1 object is not written", said)
        self.assertEqual(self.design.project_path, target)

    def test_a_design_a_project_cannot_hold_is_not_saved_as_one(self):
        self.open(FEATURES)
        target = self.folder / "big.scc-template"
        with mock.patch.object(editor_model, "MAX_EXTRA_CHARS", 64), \
                mock.patch.object(self.design, "show_message") as message:
            self.design.write_design(target, None)
        self.assertIn("cannot be saved as a Cutline project", message.call_args.args[0])
        self.assertFalse(target.exists())
        self.assertIsNone(self.design.project_path)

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

    def test_a_hostile_document_is_refused_politely_or_opens_with_a_note(self):
        # A coordinate of 400 digits once escaped as OverflowError, and overrides that are not
        # pairs as TypeError: both past the window's handler, so no message and a traceback.
        doc = json.loads(FRAME.read_text())
        doc["shapes"][0]["path"][0] = {"MoveTo": {"x": 10 ** 400, "y": 0}}
        huge = self.folder / "huge.stencilcraft"
        huge.write_text(json.dumps(doc))
        before = self.design.project
        with mock.patch.object(self.design, "show_message") as message:
            self.design.import_art_path(huge)
            self.design.open_recent(huge)       # File > Open's handler catches the same errors
        self.assertEqual(self.design.project, before)
        self.assertEqual(message.call_count, 2)
        for call in message.call_args_list:
            self.assertIn("cannot be read: shape 1, element 1: a point is not a usable position", call.args[0])
            self.assertEqual(call.kwargs.get("level"), "warning")
        doc = json.loads(FRAME.read_text())
        doc["cutline"] = {"version": 1, "layers": {doc["layers"][0]["name"]: {"overrides": [[{}, 1]]}}}
        bad = self.folder / "overrides.stencilcraft"
        bad.write_text(json.dumps(doc))
        with mock.patch.object(self.design, "show_message") as message:
            self.design.import_art_path(bad)
        self.assertIn("were not valid and not used", message.call_args.args[0])
        self.assertGreater(len(self.design.project.shapes), len(before.shapes))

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

    def test_import_notes_fill_a_three_line_notice_and_the_status_bar_stays_one_line(self):
        from gi.repository import Gtk, Pango
        from cutline.gtk_controls import lines_height
        design = self.design
        vertical = Gtk.Orientation.VERTICAL
        one_line = design.status.measure(vertical, 120)[1]
        _project, notes = editor_model.open_design(PRINT_CUT)
        lines = [line for line in notes.splitlines() if line.strip()]
        self.assertGreaterEqual(len(lines), 4)
        self.open(PRINT_CUT)
        # The status bar only counts the notes, on one line, cut short rather than wrapped.
        self.assertEqual(design.status.get_text(), f"{len(lines)} import notes")
        self.assertEqual(design.status.get_ellipsize(), Pango.EllipsizeMode.END)
        self.assertFalse(design.status.get_wrap())
        self.assertEqual(design.status.measure(vertical, 120)[1], one_line)
        # The notice has every note, shows about three lines of them and scrolls for the rest.
        self.assertEqual(design.notice_label.get_text(), notes)
        self.assertTrue(design.notice_bar.get_visible())
        label = design.notice_label
        self.assertEqual(design.notice_text.get_max_content_height(), lines_height(label, 3))
        self.assertEqual(design.notice_text.get_policy()[1], Gtk.PolicyType.AUTOMATIC)
        shown = design.notice_text.measure(vertical, 600)[1]
        self.assertGreater(shown, lines_height(label, 2))
        self.assertLessEqual(shown, lines_height(label, 3))
        self.assertGreater(label.measure(vertical, 600)[1], shown, "the rest scrolls inside the notice")
        # Dismiss puts back the document's own line, not the stale count.
        design.dismiss_notice_button.emit("clicked")
        self.assertFalse(design.notice_bar.get_visible())
        dismissed = design.status.get_text()
        design.refresh_status()
        self.assertEqual(dismissed, design.status.get_text())
        self.assertNotIn("note", dismissed)
        # A long one-line message stays one line in the status bar, and goes on Dismiss too.
        message = "A message far longer than the status bar has room for. " * 20
        design.show_message(message)
        self.assertEqual(design.status.measure(vertical, 120)[1], one_line)
        design.dismiss_notice_button.emit("clicked")
        self.assertFalse(design.notice_bar.get_visible())
        self.assertEqual(design.status.get_text(), dismissed)

    def test_kerf_and_mark_shape_are_in_the_page_tab_with_the_shared_names_and_help(self):
        from gi.repository import Gtk
        from cutline import desktop_help, kerf, gtk_regmarks
        names, help_ = desktop_help.PAGE_CONTROL_NAMES, desktop_help.PAGE_HELP
        self.open(PRINT_CUT)
        design = self.design
        design.open_page_setup()
        self.assertEqual(design.dock_tabs.current_key(), "page")
        column = design.page_options
        panel, shape = design.kerf_panel, design.mark_shape
        # Kerf is its own collapsible section of the Page tab, after Registration Marks and
        # outside Advanced Options; the mark shape is with the rest of the mark geometry.
        self.assertIs(panel.section, column.sections["Kerf"])
        sections = list(column.sections)
        self.assertEqual(sections.index("Kerf"), sections.index("Registration Marks") + 1)
        for field in (panel.width, panel.join, panel.limit, panel.apply):
            self.assertTrue(field.is_ancestor(panel.section))
            self.assertFalse(field.is_ancestor(design.page_advanced))
        design.page_advanced.set_expanded(True)     # GTK parents an expander's child only while it is open
        for field in (shape.square, shape.anchor):
            self.assertTrue(field.is_ancestor(design.page_advanced))
        self.assertTrue(shape.warning.is_ancestor(column.sections["Registration Marks"]))
        # Names and help come from desktop_help, as in the Qt window.
        for key, field in (("mark_square_mm", shape.square), ("mark_anchor", shape.anchor),
                           ("kerf_width_mm", panel.width), ("kerf_join", panel.join), ("kerf_limit", panel.limit)):
            self.assertEqual(field.get_parent().get_first_child().get_label(), names[key])
            self.assertEqual(field.get_tooltip_text(), help_[key])
        self.assertEqual((panel.apply.get_label(), panel.apply.get_tooltip_text()),
                         (names["kerf_apply"], help_["kerf_apply"]))
        self.assertEqual(gtk_regmarks.ANCHOR_LABELS, tuple(desktop_help.ANCHOR_LABELS[a] for a in regmarks.ANCHORS))
        self.assertEqual([shape.anchor.get_model().get_string(i) for i in range(len(regmarks.ANCHORS))],
                         list(gtk_regmarks.ANCHOR_LABELS))
        self.assertEqual(tuple(panel.join.get_model().get_string(i) for i in range(len(kerf.JOINS))),
                         tuple(desktop_help.KERF_JOIN_LABELS[j] for j in kerf.JOINS))
        # The untested-marks warning: the warning icon, then caption-size text.
        self.assertTrue(shape.warning_row.get_visible())
        icon = shape.warning_row.get_first_child()
        self.assertIsInstance(icon, Gtk.DrawingArea)
        self.assertTrue(icon.has_css_class("warning"))
        self.assertTrue(shape.warning.has_css_class("caption"))

    def test_the_stencilcraft_additions_in_the_inventory_are_all_there(self):
        from gi.repository import Gtk
        from cutline import design_tools
        from tests import menu_inventory
        design = self.design
        column = design.page_options
        design.page_advanced.set_expanded(True)     # its rows are in the tree only while it is open
        self.assertEqual([s for s in menu_inventory.PAGE_TAB_SECTIONS if s not in column.sections], [])
        names, pending = set(), [column]
        while pending:
            widget = pending.pop()
            if isinstance(widget, (Gtk.Label, Gtk.CheckButton)) and widget.get_label():
                names.add(widget.get_label())
            child = widget.get_first_child()
            while child is not None:
                pending.append(child)
                child = child.get_next_sibling()
        self.assertEqual(menu_inventory.missing(names, menu_inventory.PAGE_TAB_CONTROLS), [])
        for suffix in menu_inventory.DESIGN_SUFFIXES:
            self.assertIn(suffix, design_tools.ARTWORK_SUFFIXES)       # Open, Import and drops


if __name__ == "__main__":
    unittest.main()
