"""GUI handlers and a display-backed Design button smoke test."""
from dataclasses import replace
import math
import os
import tempfile
import time
from pathlib import Path
import unittest
import types
from unittest import mock
from cutline import desktop_help, config, corner_test, cutters, editor_model, graphtec, importer, job, linux_usb, presets, sketch, starting_guide
from cutline.design_tools import GTK_TOOL_NAMES
from tests.test_vector_editing import compound_project
from tests.test_sticker_print import make_image

def gui_canvas_overlay():
    from cutline import editor_canvas
    return editor_canvas._trace_overlay



def cairo_pdf(path):
    """A one-page PDF with a 30 × 20 mm rectangle at (10, 10) mm, drawn exactly."""
    import cairo
    mm = 72 / 25.4
    surface = cairo.PDFSurface(str(path), 100 * mm, 80 * mm)
    context = cairo.Context(surface)
    context.scale(mm, mm)
    context.rectangle(10, 10, 30, 20)
    context.set_line_width(0.3)
    context.stroke()
    surface.finish()
    return path


TWO_LINE_DXF = "\n".join((
    "0", "SECTION", "2", "ENTITIES",
    "0", "LINE", "8", "0", "10", "10", "20", "10", "11", "40", "21", "10",
    "0", "LINE", "8", "0", "10", "10", "20", "20", "11", "10", "21", "50",
    "0", "ENDSEC", "0", "EOF", ""))
"""Two loose LINE entities, one horizontal and one vertical: what a CAD drawing is made of."""
DROP_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="80mm" viewBox="0 0 100 80"><rect x="10" y="10" width="30" height="20" fill="none" stroke="red"/></svg>'

try:
    from cutline import gui
except ImportError:
    gui = None


_APP_SERIAL = 0


@unittest.skipUnless(gui is not None, 'GTK and PyGObject are required')
class TestDesignWorkspace(unittest.TestCase):
    def setUp(self):
        from cutline import config
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = mock.patch.object(config, 'CONFIG_DIR', Path(folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_window(self):
        from gi.repository import Gdk

        if not gui.Gtk.init_check() or Gdk.Display.get_default() is None:
            self.skipTest('a display is required to create GTK widgets')
        gui.Adw.init()
        # A unique id per window: the discrimination suite runs a test class again
        # in-process, and a repeated application id fails to register.
        global _APP_SERIAL
        _APP_SERIAL += 1
        app = gui.Adw.Application(application_id=f'org.printing.DesignSmokeTest.{self._testMethodName}{_APP_SERIAL}',
                                  flags=gui.Gio.ApplicationFlags.NON_UNIQUE)
        self.assertTrue(app.register(None))
        win = gui.Window(app)
        self.addCleanup(win.destroy)
        device = graphtec.device_by_name("Silhouette Cameo 4")
        patcher = mock.patch.object(gui.transport, "usb_endpoints", return_value=[(device, "", (1, 2))])
        patcher.start()
        self.addCleanup(patcher.stop)
        # The tier stays offline even with a cutter on the bus: automatic tool
        # detection opens a link, so nothing may reach real hardware.
        offline = mock.patch.object(gui.transport, "open_transport",
                                    side_effect=gui.transport.NotFound("offline test"))
        offline.start()
        self.addCleanup(offline.stop)
        # Nor may a background refresh reach the radio (an LE scan, an inquiry).
        radio = mock.patch.object(cutters, "wireless_choices", return_value={})
        radio.start()
        self.addCleanup(radio.stop)
        with mock.patch.object(win, "on_refresh_status"):
            win.refresh_usb()
        return win

    def run_threads_inline(self, win):
        """Run a window's worker threads, and what they report, before the call that started them returns."""
        def thread(target, daemon=None, **_kwargs):
            return types.SimpleNamespace(start=target)
        for patcher in (mock.patch.object(gui.threading, 'Thread', thread),
                        mock.patch.object(win, '_idle', lambda callback, *args: callback(*args))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_palette(self, commands):
        """Every command's callback, with no dialog shown and no cutter link."""
        dialogs = [mock.patch.object(gui.Gtk.FileDialog, name) for name in ('open', 'save', 'select_folder', 'open_multiple')]
        dialogs += [mock.patch.object(gui.Adw.Dialog, 'present'), mock.patch.object(gui.Gtk.Window, 'present'),
                    mock.patch.object(cutters, 'discover_desktop', return_value=[]),
                    mock.patch.object(cutters, 'open_link', side_effect=gui.transport.NotFound('offline test'))]
        for patcher in dialogs:
            patcher.start()
            self.addCleanup(patcher.stop)
        for command in commands:
            with self.subTest(command=command.label):
                command.callback()

    def test_every_send_palette_command_runs(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 4581401; the fork already behaved this way."""
        win = self.make_window()
        self.run_threads_inline(win)
        self.run_palette([command for command in win.palette_commands() if command.category != 'Material'])

    def test_the_palette_measures_a_print_file_only_when_its_button_would(self):
        """PASSES ON BASE: the merge of upstream 0.10.0 conflicted with this command, and no test held it."""
        win = self.make_window()
        with mock.patch.object(win, 'measure_sheet') as measure, mock.patch.object(win, 'toast') as toast:
            check = next(command for command in win.palette_commands() if command.label == 'Check PDF Marks')
            self.assertFalse(win.measure_button.get_sensitive(), 'no print file is open')
            check.callback()
            measure.assert_not_called()
            toast.assert_called_once()

    def test_open_and_edit_in_design_wrap_where_send_is_narrow(self):
        """PASSES ON BASE: the merge of upstream 0.10.0 conflicted with this row, and no test held it."""
        win = self.make_window()
        buttons = (win.open_artwork_button, win.draw_in_design_btn)
        row = buttons[0].get_parent()
        self.assertIs(row, buttons[1].get_parent())
        width = lambda widget: widget.measure(gui.Gtk.Orientation.HORIZONTAL, -1)[0]  # noqa: E731
        self.assertLessEqual(width(row), max(map(width, buttons)), 'the row is no wider than its wider button')

    def test_every_design_palette_command_runs(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 4581401; the fork already behaved this way."""
        win = self.make_window()
        win.on_edit_template(blank=True)
        self.run_palette(win.design.palette_commands())

    def test_manual_bluetooth_scan_runs_without_a_button(self):
        win = self.make_window()
        self.run_threads_inline(win)
        for found in ([('AA:BB', 'CAMEO 4')], gui.transport.TransportError('radio off')):
            with self.subTest(found=found), mock.patch.object(win, '_connection_mode', return_value='bluetooth'), \
                    mock.patch.object(cutters, 'discover_desktop', side_effect=[found]):
                win._scan_bluetooth(None)
                self.assertFalse(win._manual_scanning)
        self.assertEqual(win._bluetooth_devices, [('AA:BB', 'CAMEO 4')])

    def test_library_category_choice_keeps_the_list_it_was_made_in(self):
        """GTK crashes when a drop-down's list is replaced inside its own notify::selected."""
        from cutline import library
        from cutline.editor_model import Shape
        from cutline.gtk_library import LibraryDialog
        win = self.make_window()
        win.on_edit_template(blank=True)
        for name, category in (('Star', 'Shapes'), ('Card', 'Cards')):
            library.save_to_library(name, (Shape('Rectangle', 1, 1, 10, 10),), category=category)
        dialog = LibraryDialog(win.design)
        self.assertEqual(dialog.category_names[1:], ['Cards', 'Shapes'])
        with mock.patch.object(dialog.category, 'set_model') as replaced:
            dialog.category.set_selected(1)
        replaced.assert_not_called()
        self.assertEqual([entry.name for entry in dialog.shown], ['Card'])

    def test_layer_material_choice_keeps_the_list_it_was_made_in(self):
        """A layer whose material is not saved here has an extra row, so its list differs from a fresh one."""
        from cutline.editor_model import Layer, Project, Shape
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        design.replace_document(Project(200, 200, (Shape('Rectangle', 20, 20, 20, 20),),
                                        layers=(Layer('Layer 1', material='Not saved here'),)))
        design.current_layer = 'Layer 1'
        design.load_layer_options()
        chosen = design.layer_materials[1]
        with mock.patch.object(design.layer_material, 'set_model') as replaced:
            design.layer_material.set_selected(1)
        replaced.assert_not_called()
        self.assertEqual(design.project.layers[0].material, chosen)

    def test_tool_holder_choice_keeps_the_list_it_was_made_in(self):
        from cutline.editor_model import Layer, Project, Shape
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        design.cutter = graphtec.device_by_name('Silhouette Portrait 3')
        design.replace_document(Project(200, 200, (Shape('Rectangle', 20, 20, 20, 20),),
                                        layers=(Layer('Layer 1', holder=2),)))
        design.current_layer = 'Layer 1'
        design.load_layer_options()
        with mock.patch.object(design.layer_holder, 'set_model') as replaced:
            design.layer_holder.set_selected(1)
        replaced.assert_not_called()
        self.assertEqual(design.project.layers[0].holder, 1)

    def test_edit_during_a_drag_ends_the_drag(self):
        from cutline.editor import Drag
        from cutline.editor_model import Shape
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        gesture = mock.Mock()
        gesture.get_current_event_state.return_value = gui.Gdk.ModifierType(0)
        for mode in ('move', 'scale'):
            with self.subTest(mode=mode):
                design.commit((Shape('Rectangle', 20, 20, 20, 20), Shape('Rectangle', 60, 20, 20, 20)), (0, 1))
                design.drag = Drag(mode, 30, 30, 2, (0, 1), scale_anchor=(20, 20))
                design.drag_update(gesture, 10, 10)
                self.assertIsNotNone(design.draft)
                design.delete_shape(None)
                design.drag_update(gesture, 20, 20)
                design.drag_end(gesture, 20, 20)
                design.cancel_drag()
                self.assertEqual(design.project.shapes, ())

    def test_damaged_design_opened_from_send_is_reported(self):
        win = self.make_window()
        win.on_edit_template(blank=True)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'bad.scc-template'
            path.write_text('{not json')
            with mock.patch.object(win, 'on_edit_template'), mock.patch.object(win.design, 'show_message') as message:
                win.show_workspace(False)
                win.open_any_path(path)
        self.assertIn('bad.scc-template', message.call_args.args[0])

    def test_unsaved_design_name_makes_a_file_name(self):
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        for name, expected in (('.', 'design'), ('/', '-'), ('A/B', 'A-B'), ('C:A\\B', 'C-A-B'), ('Card 2.5 in', 'Card 2.5 in'),
                               ('art.svg', 'art'), (None, 'design')):
            with self.subTest(name=name), mock.patch.object(design, 'file_dialog') as dialog:
                design.source_name = name
                design.save_as(None)
                self.assertEqual(dialog.call_args.kwargs['save_name'], f'{expected}.scc-template')

    def test_leaving_an_inline_rename_keeps_the_object_name(self):
        from cutline.editor_model import Shape
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        design.commit((Shape('Rectangle', 20, 20, 20, 20, name='Foo', holder=2),), (0,))

        def labels(widget):
            if isinstance(widget, gui.Gtk.EditableLabel):
                yield widget
            child = widget.get_first_child()
            while child is not None:
                yield from labels(child)
                child = child.get_next_sibling()

        for text, expected in ((None, 'Foo'), ('Bar', 'Bar')):
            label = next(labels(design.objects))
            label.start_editing()
            if text:
                label.set_text(text)
            label.stop_editing(True)
            self.assertEqual(design.project.shapes[0].name, expected)

    def test_trace_area_is_dropped_when_another_image_is_selected(self):
        from cutline.editor_model import Shape
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        with tempfile.TemporaryDirectory() as folder:
            from PIL import Image

            from cutline import sticker_trace
            path = Path(folder) / 'a.png'
            Image.new('RGBA', (40, 30), (200, 0, 0, 255)).save(path)
            image = sticker_trace.place(path, 200, 200)
            design.commit((image, image, Shape('Rectangle', 1, 1, 5, 5)), (0,))
            design.trace_area = area = object()
            design.select_shape()
            self.assertIs(design.trace_area, area, 'the same image keeps its area')
            design.set_selection((1,))
            self.assertIsNone(design.trace_area)

    def test_error_text_with_markup_characters_is_shown(self):
        win = self.make_window()

        def labels(widget):
            if isinstance(widget, gui.Gtk.Label):
                yield widget.get_text()
            child = widget.get_first_child()
            while child is not None:
                yield from labels(child)
                child = child.get_next_sibling()

        text = 'Could not read <3f> & more'
        for row in (win.sheet_result, win.scan_result, win.connection_status, win.machine_status):
            row.set_subtitle(text)
            self.assertIn(text, list(labels(row)))
        win.banner.set_title(text)
        self.assertIn(text, list(labels(win.banner)))

    def test_cleared_artwork_leaves_no_design_to_save(self):
        from cutline.editor_model import Project, Shape
        win = self.make_window()
        win.on_edit_template(blank=True)
        win.design.replace_document(Project(200, 200, (Shape('Rectangle', 20, 20, 20, 20),)))
        win.send_from_design()
        self.assertTrue(win.can_save_package())
        win.on_clear_artwork()
        self.assertFalse(win.can_save_package())

    def test_canceled_pattern_choice_restores_the_fill_kind(self):
        from cutline.editor_model import Shape
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        design.commit((Shape('Rectangle', 20, 20, 20, 20),), (0,))
        with mock.patch.object(gui.Gtk.FileDialog, 'open'):
            design.fill_kind.set_selected(design.fill_kinds.index('pattern'))
        self.assertEqual(design.fill_kind.get_selected(), 0)

    def test_cut_edge_on_a_path_it_cannot_weld_leaves_the_editor_working(self):
        from cutline.template import CutPath
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        line = editor_model.editable_import(importer.Imported(
            (CutPath(((10, 10), (40, 10)), closed=True, label='line'),), 100, 100, 'test', 'note', []))[0]
        design.commit(tuple(line), (0,))
        design.change_layers(lambda project: replace(
            editor_model.with_layers(project),
            layers=tuple(replace(layer, cut_edge=True) for layer in editor_model.layer_list(project))))
        self.assertTrue(design.undo_button.get_sensitive())
        self.assertIn('closed contours', design.status.get_text())

    def test_skip_slots_ignores_digits_int_cannot_read(self):
        win = self.make_window()
        win.r_skip.set_text('1, \u00b2, 3')
        self.assertEqual(win._skip_indices(), (1, 3))

    def test_settings_that_cannot_be_saved_are_reported(self):
        from cutline import config
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        with mock.patch.object(config, 'save_settings', side_effect=OSError('read-only')), \
                mock.patch.object(win, 'toast') as toast, mock.patch.object(design, 'show_message') as message:
            for action in (win.on_save_calibration, win.clear_software_offset, win.on_toggle_preset_favorite,
                           win.on_toggle_preset_tested):
                toast.reset_mock()
                action()
                toast.assert_called_once()
                self.assertIn('read-only', toast.call_args.args[0])
            design.remember_design(Path('x.scc-template'))   # the design itself is open or saved: nothing to report
            message.assert_not_called()
            design.clear_recent()
            self.assertIn('read-only', message.call_args.args[0])

    def test_scan_start_offset_is_kept_for_the_cutter_and_moves_the_next_jobs_scan(self):
        from cutline import config
        win = self.make_window()
        right, down = win.r_scan_right, win.r_scan_down
        self.assertEqual((right.get_value(), down.get_value()), (0, 0))
        limits = right.get_adjustment()
        self.assertEqual((limits.get_lower(), limits.get_upper()), tuple(graphtec.SCAN_OFFSET_MM))
        self.assertIn(b"TB123,3918,5188,118,118\x03", win.job.stream)
        right.set_value(12.5)
        self.assertEqual(config.scan_offset(), (12.5, 0.0))
        self.assertIn(b"TB123,3918,5188,118,368\x03", win.job.stream)
        self.assertIn("Mark scan starts 12.5 mm right from default (Scan start offset).", win.job.warnings)
        self.assertTrue(right.get_visible() and down.get_visible())
        win.r_auto.set_active(False)
        self.assertFalse(right.get_visible() or down.get_visible())
        win.r_auto.set_active(True)
        self.assertTrue(right.get_visible() and down.get_visible())
        win.r_register.set_active(False)
        self.assertFalse(right.get_visible() or down.get_visible())
        win.r_register.set_active(True)
        with mock.patch.object(config, "save_scan_offset", side_effect=OSError("disk full")), \
                mock.patch.object(win, "toast") as toast:
            down.set_value(4)
        toast.assert_called_once_with("Scan start offset was not saved: disk full")
        self.assertEqual((right.get_value(), down.get_value()), (12.5, 0))
        self.assertIn(b"TB123,3918,5188,118,368\x03", win.job.stream)
        win.lock_job_controls(True)
        self.assertFalse(right.get_sensitive() or down.get_sensitive())
        win.lock_job_controls(False)
        self.assertTrue(right.get_sensitive() and down.get_sensitive())

    def test_cut_start_offset_and_minimum_start_height_are_kept_and_move_the_next_job_without_a_scan(self):
        from cutline import config, verify
        win = self.make_window()
        rows = win.start_shift_rows
        right, down, min_y = (rows[key] for key in ("right", "down", "min_y"))
        self.assertEqual([row.get_value() for row in rows.values()], [0, 0, 0])
        self.assertEqual((right.get_adjustment().get_lower(), right.get_adjustment().get_upper()),
                         tuple(graphtec.START_OFFSET_MM))
        self.assertEqual((min_y.get_adjustment().get_lower(), min_y.get_adjustment().get_upper()),
                         tuple(graphtec.MIN_START_Y_MM))
        # Shown while scanning is on too: test cuts and calibration distance lines still use them.
        self.assertTrue(all(row.get_visible() for row in rows.values()))
        registered = win.job.stream
        win.r_register.set_active(False)
        self.assertTrue(all(row.get_visible() for row in rows.values()))

        def top_left():
            points = [point for path in verify.decode(win.job.stream).paths for point in path]
            return round(min(x for x, _ in points), 2), round(min(y for _, y in points), 2)

        left, top = top_left()
        right.set_value(3)
        down.set_value(5)
        self.assertEqual(config.start_offset(), (3.0, 5.0))
        self.assertEqual(win.job.blocked, [])
        self.assertEqual(top_left(), (round(left + 3, 2), round(top + 5, 2)))
        self.assertIn("The cuts start 3 mm right and 5 mm down of their usual place (Cut start offset).",
                      win.job.warnings)
        self.assertLess(top + 5, 30)
        min_y.set_value(30)
        self.assertEqual(config.min_start_y(), 30.0)
        self.assertEqual(top_left(), (round(left + 3, 2), 30.0))
        self.assertEqual(win.job.blocked, [])
        with mock.patch.object(config, "save_min_start_y", side_effect=OSError("disk full")), \
                mock.patch.object(win, "toast") as toast:
            min_y.set_value(10)
        toast.assert_called_once_with("Cut start offset was not saved: disk full")
        self.assertEqual([row.get_value() for row in rows.values()], [3, 5, 30])
        self.assertEqual(top_left(), (round(left + 3, 2), 30.0))
        win.lock_job_controls(True)
        self.assertFalse(any(row.get_sensitive() for row in rows.values()))
        win.lock_job_controls(False)
        self.assertTrue(all(row.get_sensitive() for row in rows.values()))
        win.r_register.set_active(True)
        self.assertTrue(all(row.get_visible() for row in rows.values()))
        self.assertEqual([row.get_value() for row in rows.values()], [3, 5, 30])
        self.assertEqual(win.job.stream, registered)

    def test_a_destroyed_window_leaves_another_windows_timers_and_layer_options_alone(self):
        """The application says "window-removed" to every window it has. Each acts on its own
        removal only, and stops listening once it has (review r1: neither was tested)."""
        from gi.repository import GLib

        started = []
        add = GLib.timeout_add_seconds

        def recording(*args, **kwargs):
            started.append(add(*args, **kwargs))
            return started[-1]

        with mock.patch.object(gui.GLib, 'timeout_add_seconds', recording):
            win = self.make_window()
            win.on_edit_template()
            kept = list(started)
            other = gui.Window(win.get_application())
            self.addCleanup(other.destroy)
        context = GLib.MainContext.default()
        toplevels = gui.Gtk.Window.get_toplevels()

        def listed(window):
            return any(toplevels.get_item(i) == window for i in range(toplevels.get_n_items()))

        self.assertTrue(kept and len(started) > len(kept))
        other.destroy()
        self.assertEqual([source for source in kept if context.find_source_by_id(source) is None], [],
                         'destroying one window stopped another window\'s timer')
        self.assertTrue(listed(win.design.layer_details))
        self.assertEqual([source for source in started[len(kept):] if context.find_source_by_id(source) is not None], [])
        application = win.get_application()
        self.assertFalse(application.handler_is_connected(other._removed), 'the application still calls a destroyed window')
        self.assertTrue(application.handler_is_connected(win._removed))

    def test_a_destroyed_window_takes_its_design_timers_and_saves_the_dock_split(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 4581401; the fork already behaved this way."""
        from gi.repository import GLib

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.show_message("Cut file opened")
        with mock.patch.object(design.dock, "get_height", return_value=500), \
             mock.patch.object(design.dock, "get_visible", return_value=True):
            design._on_dock_split()
        timers = [design._notice_timer_id, design._split_save_id]
        context = GLib.MainContext.default()
        self.assertEqual([source for source in timers if context.find_source_by_id(source) is None], [])
        with mock.patch.object(design, "_persist_ui") as persist:
            win.destroy()
        self.assertEqual([source for source in timers if context.find_source_by_id(source) is not None], [],
                         'a timer of a destroyed window is still running')
        persist.assert_called_once()

    def test_a_destroyed_window_is_freed(self):
        """GTK 4's destroy frees nothing while Python still refers to the window, and every signal
        handler does. Each test here builds a window, so each one kept 29 MB for the rest of the
        run, and CI's runner killed the job for memory (cutline#77)."""
        import gc
        import weakref
        from gi.repository import GLib

        win = self.make_window()
        win.on_edit_template()
        self.assertIsNotNone(win.design.objects.get_row_at_index(0))
        win.design.refresh_objects()   # drops the list's rows and builds them again: the old ones must go too
        dialog = win.open_staged_passes()
        dialog.cancel_button.emit("clicked")
        alive = {'window': weakref.ref(win), 'workspace': weakref.ref(win.design),
                 'canvas': weakref.ref(win.design.canvas), 'preview': weakref.ref(win.preview),
                 'staged passes': weakref.ref(dialog)}
        del dialog
        del win
        # Destroys the window, and stops the mocks: the offline one raises a single exception
        # object, whose traceback keeps every frame it passed through, the window's among them.
        self.doCleanups()
        context = GLib.MainContext.default()
        for _ in range(200):
            if not context.pending():
                break
            context.iteration(False)
        gc.collect()
        self.assertEqual([name for name, ref in alive.items() if ref() is not None], [])

    def test_the_teardown_never_asks_an_unshown_dialogs_child_for_its_parent(self):
        """Until an Adw.Dialog is presented, the container its child sits in is kept by one floating
        reference. PyGObject takes that reference for the wrapper it makes, so the teardown's walk up
        from a held widget, asking each for its parent, freed the container under the dialog: three
        criticals a window, from the dialog's dispose reading freed memory (cutline#77)."""
        import weakref
        from gi.repository import Gdk
        from cutline import gtk_release

        if not gui.Gtk.init_check() or Gdk.Display.get_default() is None:
            self.skipTest('a display is required to create GTK widgets')
        gui.Adw.init()
        asked = []

        class Child(gui.Gtk.Box):
            def get_parent(self):
                asked.append(self)
                return super().get_parent()

        dialog, child, inner = gui.Adw.Dialog(), Child(), gui.Gtk.Label()
        child.append(inner)
        dialog.set_child(child)
        contents = gtk_release._dialog_contents([inner, dialog])
        self.assertEqual(len(contents), 1)
        self.assertIs(contents[0], child)
        self.assertIs(gtk_release._top(inner, contents), child)
        self.assertIs(gtk_release._top(child, contents), child)
        window = gui.Gtk.Window()
        self.addCleanup(window.destroy)
        roots = gtk_release._roots(window, [inner, child, dialog], contents)
        self.assertEqual(len(roots), 3)   # the window, the dialog's child, the dialog: nothing above the child
        self.assertIs(roots[0], window)
        self.assertIs(roots[1], child)
        self.assertIs(roots[2], dialog)
        self.assertEqual(gtk_release._sweep([weakref.ref(child)], weakref.WeakSet(), contents), 0)
        self.assertEqual(asked, [])

    def test_a_stand_in_for_idle_add_leaves_no_source_id_to_remove(self):
        """The window kept whatever GLib.idle_add returned as the id of a source to withdraw when it
        is destroyed. Under a test's stand-in that was a MagicMock, which int() reads as 1, so destroy
        removed GLib source 1, not the window's, and no later window in the process was laid out."""
        win = self.make_window()
        before = set(win._queued)
        ran = []
        with mock.patch.object(gui.GLib, "idle_add", side_effect=lambda fn, *a: fn(*a)):   # runs it at once
            win._idle(ran.append, 'at once')
        with mock.patch.object(gui.GLib, "idle_add"):                                      # runs nothing
            win._idle(ran.append, 'never')
        # A real id, for a callback that has already run: it is finished, so there is nothing to withdraw.
        with mock.patch.object(gui.GLib, "idle_add", side_effect=lambda fn, *a: (fn(*a), 7)[1]):
            win._idle(ran.append, 'at once, with an id')
        self.assertEqual(ran, ['at once', 'at once, with an id'])
        self.assertEqual(win._queued, before)

    def test_a_forced_dispose_is_never_used_on_a_libadwaita_class_or_one_built_on_it(self):
        """A forced dispose is followed by the real one, and libadwaita's widgets are not all built for
        two. A class defined in Python on one of them has a type name of its own, which does not say
        what it is built on."""
        from gi.repository import Gdk
        from cutline import gtk_release

        if not gui.Gtk.init_check() or Gdk.Display.get_default() is None:
            self.skipTest('a display is required to create GTK widgets')
        gui.Adw.init()

        class OnLibadwaita(gui.Adw.Bin):
            pass

        class OnGtk(gui.Gtk.Box):
            pass

        self.assertTrue(gtk_release._forced(gui.Gtk.Box()))
        self.assertTrue(gtk_release._forced(OnGtk()))
        self.assertFalse(gtk_release._forced(gui.Adw.Bin()))
        self.assertFalse(gtk_release._forced(OnLibadwaita()))
        self.assertFalse(gtk_release._forced(gui.Gtk.ListView()))

    def test_a_destroyed_window_withdraws_what_it_had_queued(self):
        """A queued callback holds its window. destroy() withdraws the ones that have not run, and
        one asked for afterwards is not queued at all."""
        from gi.repository import GLib

        win = self.make_window()
        ran = []
        source_id = win._idle(ran.append, 'queued')
        self.assertIn(source_id, win._queued)
        context = GLib.MainContext.default()
        self.assertIsNotNone(context.find_source_by_id(source_id))
        win.destroy()
        self.assertIsNone(context.find_source_by_id(source_id))
        self.assertEqual(win._idle(ran.append, 'after'), 0)
        for _ in range(200):
            if not context.pending():
                break
            context.iteration(False)
        self.assertEqual(ran, [])

    def test_a_helper_objects_widgets_go_with_the_window(self):
        """The Library is a plain object the workspace keeps, with widgets of its own. Left out of the
        teardown, its widgets outlived the window, and its search box, which waits before it reports,
        fired into a workspace whose widgets were gone."""
        import gc
        import weakref
        from gi.repository import GLib

        win = self.make_window()
        win.on_edit_template()
        win.design.menu_actions.activate_action('library', None)
        library = win.design.library_dialog
        library.search.set_text('tag')   # starts the wait before "search-changed"
        alive = {'library': weakref.ref(library), 'dialog': weakref.ref(library.dialog),
                 'search': weakref.ref(library.search), 'entries': weakref.ref(library.entries)}
        with mock.patch.object(type(library), 'refresh') as refresh:
            del win, library
            self.doCleanups()
            context = GLib.MainContext.default()
            deadline = GLib.get_monotonic_time() + 400_000   # GTK's search delay is 150 ms
            while GLib.get_monotonic_time() < deadline:
                context.iteration(False)
            gc.collect()
            self.assertEqual(refresh.call_count, 0)
        self.assertEqual([name for name, ref in alive.items() if ref() is not None], [])

    def test_linux_usb_permission_error_offers_inline_setup_and_flatpak_dialog(self):
        from cutline import linux_usb

        win = self.make_window()
        self.assertFalse(win._usb_access_needed)
        self.assertFalse(win.usb_access_button.get_visible())

        class Immediate:
            def __init__(self, target=None, daemon=False, **_kwargs):
                self._target = target

            def start(self):
                self._target()

        with mock.patch.object(linux_usb, "is_linux", return_value=True), \
                mock.patch.object(linux_usb, "can_install_via_pkexec", return_value=True), \
                mock.patch.object(gui.threading, "Thread", Immediate), \
                mock.patch.object(gui.GLib, "idle_add", side_effect=lambda fn, *a: fn(*a)), \
                mock.patch.object(gui.cutters, "open_link",
                                  side_effect=gui.transport.UsbPermissionError("Linux denied USB access")):
            win.on_refresh_status()

        self.assertTrue(win._usb_access_needed)
        self.assertTrue(win.usb_access_button.get_visible())
        self.assertEqual(win.connection_status.get_subtitle(), linux_usb.BLOCKED_STATUS_TEXT)
        self.assertEqual(win.usb_access_button.get_label(), "Grant USB Access…")

        with mock.patch.object(linux_usb, "is_linux", return_value=True), \
                mock.patch.object(linux_usb, "can_install_via_pkexec", return_value=True), \
                mock.patch.object(gui.threading, "Thread", Immediate), \
                mock.patch.object(gui.GLib, "idle_add", side_effect=lambda fn, *a: fn(*a)), \
                mock.patch.object(linux_usb, "install_udev_rules",
                                  return_value=linux_usb.InstallResult("installed", "USB access granted.")) as install_fn, \
                mock.patch.object(win, "on_refresh_status") as recheck:
            win.setup_usb_access()

        install_fn.assert_called_once_with(method="pkexec")
        self.assertFalse(win._usb_access_needed)
        self.assertFalse(win.usb_access_button.get_visible())
        recheck.assert_called_once()

        with mock.patch.object(linux_usb, "is_linux", return_value=True), \
                mock.patch.object(linux_usb, "can_install_via_pkexec", return_value=False):
            dialog = win.build_usb_setup_dialog()
            self.assertIn("70-cutline.rules", dialog.command_text)

    def test_multiple_usb_cutters_require_an_endpoint_choice(self):
        win = self.make_window()
        device = graphtec.device_by_name("Silhouette Cameo 4")
        with mock.patch.object(win, "on_refresh_status"), mock.patch.object(gui.transport, "usb_endpoints",
                               return_value=[(device, "", (1, 2)), (device, "", (1, 3))]):
            win.refresh_usb()
            self.assertIsNone(win._connection()[1])
            self.assertFalse(win.cut_button.get_sensitive())
            win.r_bluetooth.set_selected(2)
            self.assertEqual(win._connection()[1], (1, 3))
            self.assertTrue(win.cut_button.get_sensitive())

    def test_scan_for_cutters_is_offered_while_no_cutter_is_found(self):
        # As in Silhouette Studio: with no cutter, the status row offers a
        # scan, shows it running, and says what to try when it finds nothing.
        win = self.make_window()
        device = graphtec.device_by_name("Silhouette Cameo 4")
        classic = ("bluetooth", "01:23:45:AB:CD:EF")
        with mock.patch.object(win, "on_refresh_status"), \
             mock.patch.object(gui.transport, "usb_endpoints", return_value=[]):
            win._wireless_choices = {}
            win.refresh_usb()
            self.assertTrue(win.scan_cutters_button.get_visible())
            self.assertTrue(win.scan_cutters_button.get_sensitive())
            self.assertFalse(win.refresh_cutters_button.get_visible())
            self.assertEqual(win.connection_status.get_subtitle(), cutters.NO_CUTTER_TEXT)
            with mock.patch.object(gui.threading, "Thread") as thread:
                win.scan_cutters_button.emit("clicked")
            self.assertEqual(thread.return_value.start.call_count, 1)
            self.assertFalse(win.scan_cutters_button.get_sensitive())
            self.assertEqual(win.connection_status.get_subtitle(), cutters.SCANNING_TEXT)
            win._wireless_done({})
            self.assertTrue(win.scan_cutters_button.get_visible())
            self.assertTrue(win.scan_cutters_button.get_sensitive())
            self.assertEqual(win.connection_status.get_subtitle(), cutters.NO_CUTTER_TEXT)
            win._wireless_done({classic: "CAMEO 4-1234 · Bluetooth Classic · 01:23:45:AB:CD:EF"})
            self.assertFalse(win.scan_cutters_button.get_visible())
            self.assertTrue(win.refresh_cutters_button.get_visible())
            self.assertIsNone(win._connection()[1])
        with mock.patch.object(win, "on_refresh_status"):
            win._wireless_done({})
            win.refresh_usb()
        self.assertFalse(win.scan_cutters_button.get_visible())  # the USB cutter is back
        self.assertEqual(win._connection()[1], (1, 2))
        self.assertIsNotNone(device)

    def test_only_scan_and_refresh_cutters_search_for_unpaired_cutters(self):
        win = self.make_window()
        with mock.patch.object(gui.threading, "Thread") as thread, \
             mock.patch.object(gui.GLib, "idle_add"), \
             mock.patch.object(cutters, "wireless_choices", return_value={}) as choices:
            win.refresh_wireless()                           # the 30 s timer
            thread.call_args.kwargs["target"]()
            self.assertEqual(choices.call_args, mock.call(search=False))
            win.refresh_wireless(search=True)                # asked for while the refresh runs
            self.assertEqual(thread.call_count, 1)
            win._wireless_done({})
            self.assertEqual(thread.call_count, 2)           # queued, not dropped
            thread.call_args.kwargs["target"]()
            self.assertEqual(choices.call_args, mock.call(search=True))
            win._wireless_done({})
            win.refresh_cutters_button.emit("clicked")       # Refresh Cutters
            thread.call_args.kwargs["target"]()
            self.assertEqual(choices.call_args, mock.call(search=True))

    def test_choosing_a_cutter_reads_its_status_and_pairs_an_unpaired_one(self):
        # As in Studio: selecting a cutter reads it, and pairs one the search found.
        win = self.make_window()
        classic = ("bluetooth", "AA:BB:CC:00:11:22")
        listing = {classic: "CAMEO 4-1234 · Bluetooth Classic · AA:BB:CC:00:11:22"}
        for unpaired in (True, False):
            with self.subTest(unpaired=unpaired), \
                 mock.patch.object(gui.transport, "usb_endpoints", return_value=[]), \
                 mock.patch.object(cutters, "unpaired", side_effect=lambda e, u=unpaired: u and e == classic), \
                 mock.patch.object(win, "detect_tools") as detect, \
                 mock.patch.object(gui.threading, "Thread") as thread:
                win._wireless_done({})
                detect.reset_mock()
                thread.reset_mock()
                win._wireless_done(listing)
                self.assertIsNone(win._connection()[1])
                win.r_bluetooth.set_selected(1)
                self.assertIsNone(win._connection()[1])
                self.assertEqual(win.connection_status.get_subtitle(),
                                 "Pairing with cutter…" if unpaired else "Connecting…")
                self.assertEqual(detect.call_count, 0)
                self.assertEqual(thread.call_count, 1)   # the status read, which pairs first
                win._checking_status = False

    def test_the_refresh_timer_reads_a_verified_cutter_again_only_on_a_held_link(self):
        # LE has no held link: each read is a new session, and the window is busy, refusing to cut, while it lasts.
        for endpoint, label, again in (
                (("ble", "C0:00:00:00:00:01"), "CAMEO 5 ALPHA · Bluetooth LE · C0:00:00:00:00:01", False),
                (("bluetooth", "AA:BB:CC:00:11:22"), "CAMEO 4-1234 · Bluetooth Classic · AA:BB:CC:00:11:22", True)):
            # Its own window: the first cutter stays preferred in a shared one. Made before the
            # patches below, so make_window's USB cutter is not the one this test's list holds.
            win = self.make_window()
            cutter = mock.MagicMock()
            cutter.status_and_tools.return_value = ("ready", None)
            cutter.firmware_version.return_value = "1.20"
            cutter.device = graphtec.device_by_name("Silhouette Cameo 4")
            link = mock.MagicMock()
            link.__enter__.return_value = cutter
            with self.subTest(mode=endpoint[0]), \
                 mock.patch.object(gui.transport, "usb_endpoints", return_value=[]), \
                 mock.patch.object(cutters, "unpaired", return_value=False), \
                 mock.patch.object(cutters, "open_link", return_value=link), \
                 mock.patch.object(gui.GLib, "idle_add", side_effect=lambda f, *a: f(*a)), \
                 mock.patch.object(gui.threading, "Thread") as thread:
                win._wireless_done({})
                win._wireless_done({endpoint: label})
                win.r_bluetooth.set_selected(1)
                thread.call_args.kwargs["target"]()              # the first read, which it answers
                self.assertEqual(win._connection(), endpoint)
                self.assertEqual(win.verified_wireless, endpoint)
                thread.reset_mock()
                win._wireless_done({endpoint: label})            # the 30 s timer
                self.assertEqual(thread.call_count, 1 if again else 0)
                win._checking_status = False
                thread.reset_mock()                              # found again under another name: not a new choice
                win._wireless_done({endpoint: "Unknown Silhouette cutter" + label[label.index(" · "):]})
                self.assertEqual(thread.call_count, 1 if again else 0)
                win._checking_status = False
                win.verified_wireless = None                     # one that has not answered is read
                thread.reset_mock()
                win._wireless_done({endpoint: label})
                self.assertEqual(thread.call_count, 1)
                win._checking_status = False

    def test_a_listed_cutter_that_does_not_answer_is_not_shown_as_available(self):
        # A discovered cutter may stop responding before it is selected.
        win = self.make_window()
        classic = ("bluetooth", "AA:BB:CC:00:11:22")
        listing = {classic: "CAMEO 4-1234 · Bluetooth Classic · AA:BB:CC:00:11:22"}
        for answers in (True, False):
            cutter = mock.MagicMock()
            cutter.status_and_tools.return_value = ("unloaded", None)
            cutter.firmware_version.return_value = "1.20"
            cutter.device = graphtec.device_by_name("Silhouette Cameo 4")
            link = mock.MagicMock()
            link.__enter__.return_value = cutter
            if not answers:
                link.__enter__.side_effect = gui.transport.NotFound("No cutter detected at AA:BB:CC:00:11:22.")

            with self.subTest(answers=answers), \
                 mock.patch.object(gui.transport, "usb_endpoints", return_value=[]), \
                 mock.patch.object(cutters, "open_link", return_value=link), \
                 mock.patch.object(gui.GLib, "idle_add", side_effect=lambda f, *a: f(*a)), \
                 mock.patch.object(gui.threading, "Thread") as thread:
                win._wireless_done({})
                win._wireless_done(listing)
                win.r_bluetooth.set_selected(1)
                thread.call_args.kwargs["target"]()
                self.assertEqual(win._connection(), classic if answers else ("auto", None))
                self.assertEqual(classic in win._usb_devices, answers)
                text = win.connection_status.get_subtitle()
                self.assertNotEqual(text, listing[classic])
                if answers:
                    self.assertEqual(text, "Silhouette Cameo 4 · unloaded · 1.20")
                    link.__enter__.side_effect = gui.transport.NotFound("cutter powered off")
                    win._wireless_done({})
                    thread.call_args.kwargs["target"]()
                    self.assertIsNone(win._connection()[1])
                    self.assertFalse(win.cut_button.get_sensitive())
                    self.assertNotIn(classic, win._usb_devices)
                else:
                    self.assertEqual(text, cutters.NOT_DETECTED_TEXT)

    def test_refresh_keeps_an_explicit_cutter_and_does_not_switch_on_disconnect(self):
        win = self.make_window()
        device = graphtec.device_by_name("Silhouette Cameo 4")
        first, other = (1, 2), (1, 3)
        with mock.patch.object(gui.transport, "usb_endpoints") as detect:
            detect.return_value = [(device, "", first), (device, "", other)]
            win.refresh_usb()
            win.r_bluetooth.set_selected(1)
            win.connection_status.set_subtitle("Ready")
            detect.return_value = [(device, "", (1, 4)), (device, "", first), (device, "", other)]
            win.refresh_usb()
            self.assertEqual(win._connection()[1], first)
            self.assertEqual(win.connection_status.get_subtitle(), "Ready")
            detect.return_value = [(device, "", other)]
            win.refresh_usb()
            self.assertIsNone(win._connection()[1])
            self.assertFalse(win.cut_button.get_sensitive())

    def test_a_blank_design_from_send_opens_beside_the_edited_one(self):
        win = self.make_window()
        original = win.job
        win.on_edit_template(blank=True)
        design = win.design
        self.assertEqual(design.project.shapes, ())
        self.assertEqual((design.project.width, design.project.height),
                         (original.grid.sheet_w_mm, original.grid.sheet_h_mm))
        self.assertEqual(design.project.mat, original.mat)
        self.assertEqual(design.project.registration, editor_model.Registration.from_marks(original.marks))
        self.assertIs(win.job, original)
        design.add_shape(None)
        design.open_send()
        project = design.project
        self.assertTrue(win.send_open)
        win.on_edit_template()
        self.assertEqual(design.project, project)
        with mock.patch.object(gui.Adw.AlertDialog, 'present') as asked:
            win.on_edit_template(blank=True)
            asked.assert_not_called()
        self.assertEqual(design.project.shapes, ())
        self.assertEqual([document.history.current for document in design.designs], [project, design.project])
        design.add_shape(None)
        win.on_edit_template(replace_design=True)
        self.assertTrue(design.project.shapes)
        self.assertEqual(next(iter(design.designs)).history.current, project)

    def test_send_does_not_reuse_deleted_design_paths(self):
        window = self.make_window()
        window.on_edit_template(blank=True)
        design = window.design
        design.commit((editor_model.Shape("Rectangle", 30, 30),), (0,))
        design.open_send()
        self.assertEqual(len(window.job.paths), 1)
        previous = window.reviewed_design
        window.on_edit_template()
        design.commit((), ())
        design.open_send()
        self.assertFalse(window.send_open)
        self.assertIn("No cut paths in this design", design.status.get_text())
        self.assertTrue(design.notice_bar.get_visible())
        self.assertIs(window.reviewed_design, previous)
        design.change_history(design.history.undo)
        self.assertFalse(design.notice_bar.get_visible())
        design.open_send()
        self.assertEqual(len(window.job.paths), 1)
        self.assertIs(window.reviewed_design, previous)

    def test_workspace_switch_leaves_an_empty_design_open_without_reviewing_it(self):
        win = self.make_window()
        original_job = win.job
        win.on_edit_template()
        self.assertIsNotNone(win.design)
        design = win.design
        self.assertFalse(win.send_open)
        design.commit((), ())
        self.assertFalse(design.review.get_visible())
        self.assertTrue(design.dock_top.page(design.SEND).get_sensitive())
        design.open_send()
        self.assertEqual(win.stack.get_visible_child_name(), 'cut')
        self.assertIsNone(win.reviewed_design)
        self.assertEqual(win.job.paths, original_job.paths)
        win.on_edit_template()
        self.assertFalse(win.send_open)
        self.assertFalse(design.project.shapes)

    @staticmethod
    def settle(seconds=0.5):
        """Run the main loop for a while, so what was shown or resized is laid out."""
        import time
        context = gui.GLib.MainContext.default()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            while context.pending():
                context.iteration(False)
            time.sleep(0.01)

    def test_send_is_a_tab_of_the_dock_beside_properties_and_layers(self):
        win = self.make_window()
        design = win.design
        top = design.dock_top
        self.assertEqual([top.tab_text(key) for key in top.keys], ['Properties', 'Layers', 'Send'])
        self.assertIs(top.page(design.SEND), win.send_view)
        self.assertEqual(top.current_key(), design.SEND, 'Cutline opens on Send')
        self.assertTrue(win.preview.get_visible(), 'the preview lies over the canvas while Send is on view')
        self.assertIs(win.preview.get_parent(), design.canvas_area)
        self.assertFalse(design.dock_tabs.get_visible(), 'the panel tabs edit the design: Send has the whole dock')
        # One window: Design fills it, under one header and one menu bar, with no Design | Send switch.
        self.assertIs(win.toasts.get_child(), design.view)
        self.assertEqual([w for w in self.descendants(win) if isinstance(w, gui.Gtk.PopoverMenuBar)], [design.menu_bar])
        self.assertEqual(len([w for w in self.descendants(win) if isinstance(w, gui.Adw.HeaderBar)]), 1)
        self.assertEqual([w for w in self.descendants(win) if isinstance(w, gui.Gtk.ToggleButton)
                          and w.get_label() in ('Design', 'Send')], [])
        win.open_send_workspace()
        self.assertEqual(top.current_key(), design.SEND, 'choosing the current tab keeps it current')
        # A click on another tab shows the design: the preview goes, the panel tabs come back.
        top.select('layers')
        self.assertFalse(win.send_open)
        self.assertFalse(win.preview.get_visible())
        self.assertTrue(design.dock_tabs.get_visible())
        top.select('properties')
        self.assertFalse(win.preview.get_visible())
        # And a click on Send hands the design over, as the Send switch did.
        with mock.patch.object(win, 'send_from_design', wraps=win.send_from_design) as handoff:
            top.select(design.SEND)
        handoff.assert_called_once_with()
        self.assertTrue(win.send_open)
        self.assertTrue(win.preview.get_visible())
        # A panel's command is for the design: it leaves Send for its tab.
        design.open_panel('transform')
        self.assertFalse(win.send_open)
        self.assertEqual(design.dock_tabs.current_key(), 'transform')
        self.assertFalse(win.preview.get_visible())

    def test_a_refused_tab_change_puts_the_tab_back(self):
        win = self.make_window()
        design = win.design
        top = design.dock_top
        # A cut is running: the design stays covered, and the toast says why.
        win._sending = True
        with mock.patch.object(win, 'toast') as toast:
            top.select('properties')
        self.assertEqual(top.current_key(), design.SEND)
        self.assertTrue(win.preview.get_visible())
        self.assertFalse(design.dock_tabs.get_visible())
        toast.assert_called_once_with('Wait for the current job to finish before opening Design.')
        win._sending = False
        top.select('properties')
        self.assertEqual(top.current_key(), 'properties')
        # A design with nothing to cut, after one was sent: Send stays closed, on the tab it was chosen from.
        design.commit((editor_model.Shape('Rectangle', 30, 30),), (0,))
        top.select(design.SEND)
        self.assertTrue(win.send_open)
        top.select('layers')
        design.commit((), ())
        top.select(design.SEND)
        self.assertEqual(top.current_key(), 'layers')
        self.assertFalse(win.preview.get_visible())
        self.assertTrue(design.dock_tabs.get_visible())
        self.assertIn('No cut paths in this design', design.status.get_text())

    def test_an_edit_made_under_send_shows_the_design(self):
        win = self.make_window()
        design = win.design
        win.on_edit_template()
        design.commit((editor_model.Shape('Rectangle', 30, 30),), (0,))
        win.open_send_workspace()
        self.assertTrue(win.send_open)
        design.change_history(design.history.undo)   # the toolbar's Undo, there while Send is on view
        self.assertFalse(win.send_open, 'the change is shown, not made out of sight')
        self.assertFalse(win.preview.get_visible())
        win.open_send_workspace()
        self.assertTrue(win.send_open)
        # Choosing a tool is for the design too.
        design.tool.set_selected(GTK_TOOL_NAMES.index('Rectangle'))
        self.assertFalse(win.send_open)
        # What Send itself changes leaves Send on view: a setting, or the untouched design it draws again.
        win.open_send_workspace()
        win.r_force.set_value(win.r_force.get_value() + 1)
        self.assertTrue(win.send_open)

    def test_the_untouched_design_follows_sends_layout(self):
        from cutline import geometry
        win = self.make_window()
        design = win.design
        self.assertEqual(len(design.project.shapes), len(win.job.grid.cards))
        self.assertEqual((design.project.width, design.project.height),
                         (win.job.grid.sheet_w_mm, win.job.grid.sheet_h_mm))
        sheets = sorted(geometry.SHEETS)
        first = win.r_sheet.get_selected()
        other = 'A4' if sheets[first] != 'A4' else 'Letter'
        win.r_sheet.set_selected(sheets.index(other))
        self.assertEqual(win.job.grid.sheet_name, other)
        self.assertTrue(win.send_open, 'drawing the design again leaves Send on view')
        self.assertEqual((design.project.width, design.project.height),
                         (win.job.grid.sheet_w_mm, win.job.grid.sheet_h_mm), "Design shows Send's sheet")
        self.assertEqual(len(design.project.shapes), len(win.job.grid.cards))
        self.assertFalse(design.history.past, 'nothing to undo: the design is still as Cutline drew it')
        # A design someone has worked on is theirs: Send's layout no longer redraws it.
        win.on_edit_template()
        design.commit(design.project.shapes[:1], (0,))
        edited = design.project
        win.show_send()   # as the Cutter menu's commands do: nothing is handed over
        win.r_sheet.set_selected(first)
        self.assertNotEqual(win.job.grid.sheet_name, other)
        self.assertEqual(design.project, edited)

    def test_a_blank_page_started_from_send_is_not_drawn_over(self):
        from cutline import geometry
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        self.assertEqual(design.project.shapes, ())
        win.show_send()
        sheets = sorted(geometry.SHEETS)
        other = 'A4' if sheets[win.r_sheet.get_selected()] != 'A4' else 'Letter'
        win.r_sheet.set_selected(sheets.index(other))
        self.assertEqual(win.job.grid.sheet_name, other)
        self.assertEqual(design.project.shapes, (), 'a page someone started is theirs, though nothing is on it yet')

    def test_a_send_setting_that_redraws_the_design_keeps_the_view(self):
        from cutline import geometry
        win = self.make_window()
        win.set_default_size(1270, 790)
        win.present()
        self.settle()
        design = win.design
        canvas = design.canvas
        win.preview.zoom_by(2.0)
        self.settle(0.2)
        view = canvas.viewport(canvas.get_width(), canvas.get_height())
        shapes = design.project.shapes
        win.r_radius.set_value(win.r_radius.get_value() + 1)
        self.settle(0.6)
        self.assertNotEqual(design.project.shapes, shapes, "the untouched design is drawn again from Send's job")
        self.assertEqual(canvas.viewport(canvas.get_width(), canvas.get_height()), view,
                         'on the same page, so the zoom and position stay')
        # A new sheet needs a refit even when the mat has not changed.
        win.r_sheet.set_selected(sorted(geometry.SHEETS).index('A4'))
        self.settle()
        width, height = win.preview.get_width(), win.preview.get_height()
        sheet = win.preview.page_size()
        self.assertEqual(sheet, (297, 210))
        x, y, scale = win.preview.camera(width, height, *sheet)
        self.assertTrue(0 <= x < x + sheet[0] * scale <= width)
        self.assertTrue(0 <= y < y + sheet[1] * scale <= height)

    def test_test_cuts_leave_the_dock_under_user_control(self):
        win = self.make_window()
        design = win.design
        for material in (False, True):
            with self.subTest(material=material), mock.patch.object(gui.threading, "Thread"):
                if material:
                    win.open_material_guide()
                design.set_sidebar_visible(False)
                if material:
                    win._guide_pass_response(None, "cut", win.guide_proposal())
                else:
                    samples = mock.Mock(device=win.job.device)
                    win._test_cut_response(None, "cut", samples, win._connection())
                self.assertTrue(win._sending)
                self.assertFalse(design.dock.get_visible())
                design.set_sidebar_visible(True)
                self.assertTrue(design.dock.get_visible())
                design.set_sidebar_visible(False)
                self.assertFalse(design.dock.get_visible())
            win.release_job()

    def test_the_dock_stays_open_while_a_cut_runs(self):
        win = self.make_window()
        win.present()
        self.settle()
        design = win.design
        design.toggle_panels()
        self.assertFalse(design.dock.get_visible(), 'with no cut running, the panels hide')
        with mock.patch.object(gui.threading, "Thread"):
            win._cut_response(None, "cut", win.job, win._connection())
        self.assertTrue(design.dock.get_visible(), 'a cut brings back the dock: its Pause and Cancel are there')
        design.toggle_panels()  # restore the tools hidden before the cut
        self.assertTrue(design.tool.get_visible())
        design.toggle_panels()  # refusing to hide the dock must not hide just the tools
        self.assertTrue(design.tool.get_visible() and design.commands.get_visible())
        design.set_sidebar_visible(False)
        self.assertTrue(design.dock.get_visible())
        self.assertTrue(win.pause_cut.is_visible() and win.cancel_cut.is_visible())
        with mock.patch.object(win, "pdf_bundle", True), mock.patch.object(win, "exported_design", (win.pdf_path,)):
            next(c for c in win.palette_commands() if c.category == "Workspace").callback()
            self.assertTrue(win.send_open)
            for key in ("properties", "offset"):
                design.panel_rail_buttons[key].emit("clicked")
                self.assertTrue(win.send_open)
                self.assertTrue(design.dock.get_visible())
        win.release_job()
        design.set_sidebar_visible(False)
        self.assertFalse(design.dock.get_visible())

    def test_a_short_send_tab_keeps_the_verdict_and_the_note_and_gives_the_rest_to_the_settings(self):
        win = self.make_window()
        win.set_default_size(1270, 790)
        win.present()
        self.settle()
        self.assertGreaterEqual(win.send_view.get_height(), win.SHORT_SEND_TAB)
        self.assertTrue(all(line.get_visible() for line in win.summary_lines), 'a tall tab shows the whole summary')
        self.assertEqual(win.summary_hidden, '')
        # A short window: the summary is pinned under the settings.
        short = self.make_window()
        short.set_default_size(830, 590)
        # GTK_A11Y=none has no AT context to query: observe what goes to GTK.
        card = short.summary_card
        with mock.patch.object(card, "update_property", wraps=card.update_property) as describe:
            short.present()
            self.settle()
        self.assertLess(short.send_view.get_height(), short.SHORT_SEND_TAB)
        self.assertEqual(short.summary_icon.state, 'ok')
        self.assertTrue(short.summary_title.get_visible(), 'the verdict stays in sight')
        # What the user has to do before cutting stays on view: here, which card to cover for the scan.
        self.assertIn('with a sticky note during the scan', short.summary_note.get_label())
        self.assertTrue(short.summary_note.get_visible())
        self.assertFalse(short.summary_layout.get_visible())
        self.assertFalse(short.summary_material.get_visible())
        self.assertGreaterEqual(short.stack.get_height(), 120, 'the settings have room to scroll in')
        # The lines left out are the tooltip's and the card's description.
        self.assertEqual(short.summary_hidden,
                         f'{short.summary_layout.get_label()}\n{short.summary_material.get_label()}')
        describe.assert_called_with([gui.Gtk.AccessibleProperty.DESCRIPTION], [short.summary_hidden])
        tooltip = mock.Mock()
        self.assertTrue(short.summary_tooltip(short.summary_card, 0, 0, False, tooltip))
        tooltip.set_text.assert_called_once_with(short.summary_hidden)
        # A note that arrives later shows; one that goes takes its line with it.
        short.summary_note.set_label('')
        self.assertFalse(short.summary_note.get_visible())
        short.summary_note.set_label('The sheet is wider than this cutter can cut.')
        self.assertTrue(short.summary_note.get_visible())
        # A problem keeps every line: they say what to change.
        with mock.patch.object(card, "update_property", wraps=card.update_property) as describe:
            short.summary_icon.set_state('problem')
        describe.assert_called_with([gui.Gtk.AccessibleProperty.DESCRIPTION], [""])
        self.assertTrue(all(line.get_visible() for line in short.summary_lines))
        self.assertEqual(short.summary_hidden, '')
        self.assertFalse(short.summary_tooltip(short.summary_card, 0, 0, False, tooltip))

    def test_send_has_the_docks_width_and_height_and_moves_nothing(self):
        win = self.make_window()
        win.set_default_size(1270, 790)
        win.present()
        self.settle()
        design = win.design
        self.assertTrue(win.send_open)
        # Step tabs in task order.
        self.assertEqual([section.heading.get_label() for section in win.stack.sections.values()],
                         ['Layout', 'Printed Sheet', 'Cut Job'])
        self.assertEqual(design.dock.get_width(), 300, "the dock's own width at this window size")
        self.assertGreater(win.send_view.get_height(), design.dock.get_height() - 40, 'Send has the dock\'s whole height')
        sideways = win.send_view.get_hadjustment()
        self.assertLessEqual(sideways.get_upper(), sideways.get_page_size(), 'its settings fit the dock')

        def places():
            self.settle(0.3)
            found = {}
            for name, widget in (('header', design.menu_bar.get_ancestor(gui.Adw.HeaderBar)),
                                 ('commands', design.commands), ('tools', design.tool), ('canvas', design.canvas),
                                 ('dock', design.dock), ('status', design.status), ('zoom', design.zoom_readout)):
                placed, box = widget.compute_bounds(win)
                self.assertTrue(placed, name)
                found[name] = (box.get_x(), box.get_y(), box.get_width(), box.get_height())
            return found

        sending = places()
        placed, box = win.preview.compute_bounds(win)
        self.assertEqual((box.get_x(), box.get_y(), box.get_width(), box.get_height()), sending['canvas'],
                         'the preview covers the canvas, edge to edge')
        width, height = design.canvas.get_width(), design.canvas.get_height()
        page = design.canvas.viewport(width, height)
        self.assertEqual(win.preview.camera(width, height, *win.preview.page_size()), page,
                         "the sheet lies exactly on the design's page")
        win.on_edit_template()
        self.assertEqual(places(), sending, 'nothing moves or resizes between Send and Design')
        self.assertEqual(design.canvas.viewport(width, height), page)
        win.open_send_workspace()
        self.assertEqual(places(), sending)

    def test_the_preview_and_the_canvas_share_one_view(self):
        import cairo
        win = self.make_window()
        win.set_default_size(1270, 790)
        win.present()
        self.settle()
        design, preview = win.design, win.preview
        canvas = design.canvas

        def same_view():
            width, height = canvas.get_width(), canvas.get_height()
            return ((preview.get_width(), preview.get_height()) == (width, height)
                    and preview.camera(width, height, *preview.page_size()) == canvas.viewport(width, height))

        self.assertTrue(same_view())
        # The window's zoom zooms the canvas: the preview over it follows.
        design.menu_actions.activate_action('zoom-in', None)
        design.menu_actions.activate_action('zoom-in', None)
        self.assertTrue(same_view())
        # Zooming and panning the preview itself moves the canvas under it, so Design opens where Send was left.
        zoom = canvas.zoom
        preview.zoom_by(1.25)
        self.assertAlmostEqual(canvas.zoom, zoom * 1.25)
        self.assertEqual(design.zoom_readout.get_label(), f'{preview.actual_percent()}%')
        pan = canvas.pan
        preview.begin_pan(None, 400, 300)
        preview.pan_preview(None, 40, 25)
        self.assertEqual(canvas.pan, (pan[0] + 40, pan[1] + 25))
        self.assertTrue(same_view())
        corner = canvas.viewport(canvas.get_width(), canvas.get_height())
        win.on_edit_template()
        self.assertEqual(canvas.viewport(canvas.get_width(), canvas.get_height()), corner)
        # A resize keeps them together too.
        win.open_send_workspace()
        win.set_default_size(1100, 700)
        self.settle()
        self.assertTrue(same_view())
        # The rulers Design shows are drawn over the preview, and its key keeps clear of them.
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 100, 100)
        self.assertEqual(win.paint_preview_rulers(cairo.Context(surface), 100, 100), canvas.RULER_BAND)
        design.show_rulers.set_active(False)
        self.assertEqual(win.paint_preview_rulers(cairo.Context(surface), 100, 100), 0)

    def test_a_send_sheet_larger_than_the_designs_page_is_all_in_reach(self):
        """Send's job need not be the design: a design someone worked on keeps its page while Send
        cuts a larger sheet. The one view the two share pans without bounds, so the sheet's far
        corner is a drag away; Fit Preview fits all of it; and going between the tabs moves nothing."""
        from cutline import geometry
        win = self.make_window()
        win.set_default_size(1270, 790)
        win.present()
        self.settle()
        design, preview, canvas = win.design, win.preview, win.design.canvas
        win.on_edit_template()
        design.commit(design.project.shapes[:1], (0,))   # the design is its author's now
        win.show_send()
        self.settle()
        width, height = canvas.get_width(), canvas.get_height()
        page = canvas.viewport(width, height)
        win.r_sheet.set_selected(sorted(geometry.SHEETS).index('A3'))
        self.settle()
        sheet = preview.page_size()
        self.assertEqual(win.job.grid.sheet_name, 'A3')
        self.assertGreater(sheet[0], design.project.width, "Send's sheet is larger than the design's page")
        self.assertEqual(canvas.viewport(width, height), page, "the design's page stays where it was")

        def corners():
            x, y, scale = preview.camera(width, height, *sheet)
            return (x, y), (x + sheet[0] * scale, y + sheet[1] * scale)

        def on_view(point):
            return 0 <= point[0] <= width and 0 <= point[1] <= height

        # Zoomed in, the far corner is off the view; dragged to, it is on it.
        preview.zoom_by(2.0)
        _, far = corners()
        self.assertFalse(on_view(far))
        preview.begin_pan(None, 10, 10)
        preview.pan_preview(None, width - 20 - far[0], height - 20 - far[1])
        self.assertTrue(on_view(corners()[1]), corners())
        # Fit Preview shows all of it.
        win.fit_preview()
        self.settle()
        self.assertTrue(all(on_view(point) for point in corners()), (corners(), width, height))
        # And the tabs still move nothing: the page is where it was, under the design and under Send.
        at = canvas.viewport(width, height)
        win.on_edit_template()
        self.settle()
        self.assertEqual(canvas.viewport(width, height), at)
        win.show_send()
        self.settle()
        self.assertEqual(preview.camera(width, height, *sheet), at)

    def test_file_open_says_why_it_waits_for_a_running_cut(self):
        win = self.make_window()
        design = win.design
        win._sending = True
        win.update_send_actions()
        # File › Open… is Design's Open… too, so it stays enabled: over Send it says why nothing opens.
        self.assertTrue(design.menu_actions.lookup_action('open').get_enabled())
        self.assertFalse(win.open_artwork_button.get_sensitive())
        with mock.patch.object(gui.Gtk, 'FileDialog') as chooser, mock.patch.object(win, 'toast') as toast:
            design.view.activate_action('design.open', None)
        chooser.assert_not_called()
        toast.assert_called_once_with('The cutter is running this job. Wait for it to finish before opening a file.')

    @staticmethod
    def shortcuts(controller):
        return {controller.get_item(i).get_trigger().to_string(): controller.get_item(i).get_action().to_string()
                for i in range(controller.get_n_items())}

    def test_troubleshooting_opens_the_controls_its_advice_names(self):
        from cutline import desktop_help
        win = self.make_window()
        self.assertIsNotNone(win.design.menu_actions.lookup_action('troubleshoot-cut'))
        dialog = win.troubleshoot_cut(desktop_help.REGISTRATION_PROBLEM)
        self.assertEqual(dialog.get_response_label('follow'), desktop_help.OPEN_SHEET)
        dialog.force_close()
        win.follow_troubleshooting(desktop_help.DIAL_IN)
        self.assertTrue(win.tuning)
        win.follow_troubleshooting(desktop_help.OPEN_SHEET)
        self.assertFalse(win.tuning)
        self.assertEqual(win.stack.get_visible_child_name(), 'sheet')
        win.follow_troubleshooting(desktop_help.CUT_SETTINGS)
        self.assertEqual(win.stack.get_visible_child_name(), 'cut')

    def test_send_keeps_its_keyboard_shortcuts_in_the_one_window(self):
        win = self.make_window()
        design = win.design
        keys = {trigger: action.removeprefix('action(').removesuffix(')')
                for trigger, action in self.shortcuts(design.shortcuts).items()}
        self.assertEqual(design.shortcuts.get_widget(), design.view, 'the window\'s keys: Design fills it')
        for trigger, page in (('<Control>1', 'layout'), ('<Control>2', 'sheet'), ('<Control>3', 'cut')):
            self.assertTrue(design.view.activate_action(keys[trigger], None), trigger)
            self.assertEqual(win.stack.get_visible_child_name(), page, trigger)
        entries = {label: accel for label, accel, _action in self.menu_entries(design.menu_bar.get_menu_model())}
        self.assertEqual([entries[label] for label in ('Layout', 'Printed Sheet', 'Cut Job')],
                         ['<Control>1', '<Control>2', '<Control>3'])
        # One Open…: with Send on view it takes designs, cut files, and print files alike.
        self.assertEqual(keys['<Control>o'], 'design.open')
        self.assertNotIn('<Shift><Control>o', [key for key, action in keys.items() if action.startswith('workspace.')])
        with mock.patch.object(gui.Gtk.FileDialog, 'open') as opened, mock.patch.object(design, 'file_dialog') as picker:
            design.view.activate_action('design.open', None)
        opened.assert_called_once()
        picker.assert_not_called()
        # The zoom keys are the canvas's, and the preview over it goes along.
        zoom = design.canvas.zoom
        design.view.activate_action(keys['<Control>equal|<Control>plus'], None)
        self.assertAlmostEqual(design.canvas.zoom, zoom * 1.25)
        self.assertEqual(win.preview.actual_percent(), int(design.zoom_readout.get_label().rstrip('%')))
        design.view.activate_action(keys['<Control>minus'], None)
        self.assertAlmostEqual(design.canvas.zoom, zoom)
        # Silhouette Studio's Show Design key (Ctrl+F1 is its Design Page Settings, Page Setup in Design).
        design.view.activate_action(keys['<Control><Alt>d'], None)
        self.assertFalse(win.send_open)
        # With the design on view, Open… opens a design.
        with mock.patch.object(gui.Gtk.FileDialog, 'open') as opened, mock.patch.object(design, 'file_dialog') as picker:
            design.view.activate_action('design.open', None)
        picker.assert_called_once()
        opened.assert_not_called()
        design.view.activate_action(keys['<Control>F2|<Control>l'], None)
        self.assertTrue(win.send_open)
        self.assertIn('preferences', keys['<Control>k'])
        self.assertIn('setup-guide', keys['F1'])
        # Nothing that moves the cutter is one keystroke away: these are all the keys Send adds.
        self.assertEqual(sorted(action for action in keys.values() if action.startswith('workspace.')),
                         ['workspace.cut', 'workspace.layout', 'workspace.sheet'])

    def test_send_palette_selects_a_material_from_layout(self):
        win = self.make_window()
        win.present()
        presets.save_blade_settings(presets.STARTING_NAME, new_name='Palette stock', force=16,
                                    speed=5, depth=None, passes=2)
        win.refresh_preset_choices()
        win._load_materials()
        win.stack.set_visible_child_name('layout')
        self.assertNotEqual(win.job.preset.name, 'Palette stock')
        key = self.shortcuts(win.design.shortcuts)['<Control><Alt>k']
        win.design.view.activate_action(key.removeprefix('action(').removesuffix(')'), None)
        _dialog, search, _results = win.command_palette_parts
        search.set_text('Material: Palette stock')
        search.emit('search-changed')
        search.emit('activate')
        self.assertEqual(win.stack.get_visible_child_name(), 'cut')
        self.assertEqual(win._text(win.r_preset), 'Palette stock')
        self.assertEqual(win.job.preset.name, 'Palette stock')
        self.assertEqual(win.job.settings.force, 16)

    def test_one_cutter_menu_in_the_one_menu_bar_and_no_settings_menu(self):
        win = self.make_window()

        def titles(bar):
            model = bar.get_menu_model()
            return [model.get_item_attribute_value(i, 'label').get_string() for i in range(model.get_n_items())]

        bars = [w for w in self.descendants(win) if isinstance(w, gui.Gtk.PopoverMenuBar)]
        self.assertEqual(bars, [win.design.menu_bar], "Design's menu bar is the window's")
        self.assertIs(win.menu_bar, win.design.menu_bar)
        design_titles = titles(win.design.menu_bar)
        self.assertEqual(design_titles, ['_File', '_Edit', '_Object', 'T_ype', '_Select', 'Effec_t', '_Cutter', '_View',
                                         '_Window', '_Help'])
        model = win.design.menu_bar.get_menu_model()
        self.assertIs(model.get_item_link(design_titles.index('_Cutter'), 'submenu'), win.cutter_menu_model)
        labels = [win.cutter_menu_model.get_item_attribute_value(i, 'label').get_string()
                  for i in range(win.cutter_menu_model.get_n_items())]
        self.assertIn('Calibrate Cutter…', labels)
        self.assertNotIn('cutter', ''.join(self.shortcuts(win.design.shortcuts).values()))
        # Each Cutter command puts Send on view, where what it does shows: one that has no part of
        # Send of its own to open, and the material test, which has.
        win.on_edit_template()
        with mock.patch.object(gui.threading, 'Thread'):
            self.assertTrue(win.design.view.activate_action('workspace.cutter-scan', None))
        self.assertTrue(win.send_open)
        win.on_edit_template()
        self.assertTrue(win.design.view.activate_action('workspace.cutter-dial-in', None))
        self.assertTrue(win.send_open)
        self.assertTrue(win.tuning)

    @staticmethod
    def menu_entries(model):
        """(label, accel, action) for every command in a menu model, submenus and sections included."""
        found = []

        def walk(menu):
            for i in range(menu.get_n_items()):
                for kind in ('submenu', 'section'):
                    link = menu.get_item_link(i, kind)
                    if link is not None:
                        walk(link)
                label = menu.get_item_attribute_value(i, 'label', None)
                if label is not None and menu.get_item_link(i, 'submenu') is None:
                    accel = menu.get_item_attribute_value(i, 'accel', None)
                    action = menu.get_item_attribute_value(i, 'action', None)
                    found.append((label.get_string(), accel.get_string() if accel else None,
                                  action.get_string() if action else None))

        walk(model)
        return found

    def test_both_menu_bars_keep_the_craft_apps_order_and_no_menu_is_empty(self):
        from tests import menu_inventory
        win = self.make_window()
        win.on_edit_template()
        send_bar = next(w for w in self.descendants(win) if isinstance(w, gui.Gtk.PopoverMenuBar))
        for bar in (send_bar, win.design.menu_bar):
            model = bar.get_menu_model()
            titles = [model.get_item_attribute_value(i, 'label').get_string() for i in range(model.get_n_items())]
            self.assertTrue(menu_inventory.in_craft_order(titles), titles)
            empty = [title for i, title in enumerate(titles) if not self.menu_entries(model.get_item_link(i, 'submenu'))]
            self.assertEqual(empty, [])

    def test_every_command_from_before_the_craft_menus_is_still_in_a_menu(self):
        """PASSES ON BASE: the list is the old menus' commands, so the old menus have them all.
        It fails when the new menus leave one out."""
        from tests import menu_inventory
        win = self.make_window()
        send_bar = next(w for w in self.descendants(win) if isinstance(w, gui.Gtk.PopoverMenuBar))
        send = [label for label, _accel, _action in self.menu_entries(send_bar.get_menu_model())]
        self.assertEqual(menu_inventory.missing(send, menu_inventory.SEND), [])
        win.on_edit_template()
        entries = self.menu_entries(win.design.menu_bar.get_menu_model())
        self.assertEqual(menu_inventory.missing([label for label, _accel, _action in entries], menu_inventory.DESIGN), [])
        # And each still runs: every entry names an action the menu bar can reach.
        for label, _accel, action in entries:
            with self.subTest(label=label):
                group, _dot, name = action.partition('.')
                owner = win.design.menu_actions if group == 'design' else win.workspace_actions
                self.assertIsNotNone(owner.lookup_action(name))

    def test_design_keys_follow_silhouette_then_illustrator_and_none_is_shared(self):
        win = self.make_window()
        win.on_edit_template()
        entries = self.menu_entries(win.design.menu_bar.get_menu_model())
        accels = {label: accel for label, accel, _action in entries}
        # menu.md's keys: Silhouette Studio's where it has one, else Illustrator's.
        expected = {
            'Import…': '<Control><Shift>o', 'Library…': None, 'Page Setup…': '<Control>F1',
            'Redo': '<Control><Shift>z', 'Paste in Front': '<Control>f', 'Preferences…': '<Control>k',
            'Select All': '<Control>a', 'Deselect': '<Control><Shift>a', 'Weld': '<Control><Shift>w',
            'Simplify': '<Control>j', 'Paper Grid': '<Control>apostrophe', 'Snap to Grid': '<Control><Shift>apostrophe',
            'Guides': '<Control>semicolon', 'Print Border': '<Control><Shift>p', 'Cut Border': '<Control><Shift>l',
            'Page Focus': None, 'Grid Settings…': '<Control>F4', 'Send': '<Control>F2', 'Setup Guide': 'F1',
        }
        for label, accel in expected.items():
            with self.subTest(label=label):
                self.assertEqual(accels[label], accel)
        keys = self.shortcuts(win.design.shortcuts)
        self.assertIn('<Control>l', next(trigger for trigger, action in keys.items() if action.endswith('design.send)')))
        # One key, one command, over every key of every command as Qt's twin compares them:
        # second keys (Ctrl+Y, Ctrl+L, Ctrl+plus) and keys only the canvas handles included.
        design = win.design
        self.assertEqual(design.command_keys['design.redo'], ('<Control><Shift>z', '<Control>y'))
        pairs = [(name, key) for name, keys_ in design.command_keys.items() for key in keys_]
        pairs += [(action.removeprefix('action(').removesuffix(')'), key)
                  for trigger, action in keys.items() for key in trigger.split('|')]
        self.assertEqual({accel for _label, accel, _action in entries if accel} - {key for _name, key in pairs}, set(),
                         'every key a menu shows is counted')
        owners = {}
        for name, key in pairs:
            ok, keyval, mods = gui.Gtk.accelerator_parse(key)
            self.assertTrue(ok and keyval, f'{key} parses')
            owners.setdefault((keyval, int(mods)), set()).add(name)
        self.assertEqual({key: names for key, names in owners.items() if len(names) > 1}, {}, 'one key, one command')

    def test_preferences_round_trip_with_the_menus(self):
        self.addCleanup(gui.apply_theme, 'System')
        win = self.make_window()
        self.assertIn('preferences', self.shortcuts(win.design.shortcuts)['<Control>k'])
        win.on_edit_template()
        design = win.design
        design.menu_actions.activate_action('preferences', None)
        rows = win.preference_rows
        units = [key for key, _label in gui.UNIT_CHOICES]
        self.assertEqual(config.THEMES[rows['theme'].get_selected()], 'Dark', 'nothing saved: Dark')
        self.assertEqual(units[rows['units'].get_selected()], design.unit)
        was = win.colorblind_toggle.get_active()
        self.assertEqual(rows['colorblind'].get_active(), was)
        from cutline import desktop_help
        self.assertEqual(win.colorblind_toggle.get_tooltip_text(), desktop_help.COLORBLIND_HELP, 'the shared help text')
        self.assertEqual(rows['colorblind'].get_subtitle(), desktop_help.COLORBLIND_HELP)
        manager = gui.Adw.StyleManager.get_default()
        rows['theme'].set_selected(config.THEMES.index('Light'))
        self.assertEqual(config.theme(), 'Light')
        self.assertEqual(manager.get_color_scheme(), gui.Adw.ColorScheme.FORCE_LIGHT)
        rows['theme'].set_selected(config.THEMES.index('Dark'))
        self.assertEqual(config.theme(), 'Dark')
        self.assertEqual(manager.get_color_scheme(), gui.Adw.ColorScheme.FORCE_DARK)
        self.assertIn('#378ef0', gui._THEME_PROVIDER[win.get_display()].to_string())
        other = 'in' if design.unit == 'mm' else 'mm'
        rows['units'].set_selected(units.index(other))
        self.assertEqual(design.unit, other)
        self.assertEqual(config.load_design_ui()['units'], other)
        rows['colorblind'].set_active(not was)
        self.assertEqual(win.colorblind_toggle.get_active(), not was)
        self.assertEqual(config.load_settings()['colorblind_mode'], not was)
        win.preferences.force_close()
        # The menus change them back; the dialog reads what they set.
        back = 'mm' if other == 'in' else 'in'
        design.menu_actions.activate_action('units-' + back, None)
        win.colorblind_toggle.set_active(was)
        design.menu_actions.activate_action('preferences', None)
        rows = win.preference_rows
        self.assertEqual((config.THEMES[rows['theme'].get_selected()], units[rows['units'].get_selected()],
                          rows['colorblind'].get_active()), ('Dark', back, was))
        win.preferences.force_close()

    @staticmethod
    def type_sizes():
        """Body, caption and title text in a window as the theme styles them, in Pango's units
        (CSS pixels): Adwaita sizes captions and titles in percent of the window's text."""
        from gi.repository import Pango
        box = gui.Gtk.Box()
        labels = {name: gui.Gtk.Label(label='Aa', css_classes=classes)
                  for name, classes in (('body', []), ('caption', ['caption']), ('title', ['title-2']))}
        for label in labels.values():
            box.append(label)
        window = gui.Gtk.Window(child=box)   # a fresh window: its style is the provider's as it is now
        try:
            return {name: label.get_pango_context().get_font_description().get_size() / Pango.SCALE
                    for name, label in labels.items()}
        finally:
            window.destroy()

    def test_text_size_in_preferences_scales_the_theme_type_and_is_saved(self):
        from cutline import desktop_help
        self.addCleanup(gui.apply_theme, 'System')
        win = self.make_window()
        win.set_theme('Dark')
        win.open_preferences()
        row = win.preference_rows['text_size']
        model = row.get_model()
        sizes = [model.get_string(i) for i in range(model.get_n_items())]
        self.assertEqual(sizes, ['Small', 'Default', 'Large', 'Larger'])
        self.assertEqual(sizes[row.get_selected()], 'Default', 'nothing saved: Default')
        self.assertEqual((row.get_title(), row.get_subtitle()),
                         (desktop_help.TEXT_SIZE_NAME, desktop_help.TEXT_SIZE_HELP), 'the shared name and help')
        self.assertIs(win.preference_rows['theme'].get_next_sibling(), row, 'the row under Theme')
        today = self.type_sizes()
        self.assertAlmostEqual(today['body'], 9.0 * 96 / 72, places=2, msg="Default: the themes' 9 pt, as it was")
        for name, factor in (('Larger', 1.33), ('Small', 0.83), ('Large', 1.17)):
            row.set_selected(sizes.index(name))
            self.assertEqual(config.load_settings()['text_size'], name, 'saved as it changes')
            for kind, size in self.type_sizes().items():
                self.assertAlmostEqual(size, today[kind] * factor, delta=0.05, msg=(name, kind))
        win.set_theme('Light')
        self.assertAlmostEqual(self.type_sizes()['body'], today['body'] * 1.17, delta=0.05,
                               msg='a theme change keeps the size')
        # System: the desktop's own size is the base. The test display's desktop font is
        # set to 13 pt to tell it from the themes' 9 pt.
        settings = gui.Gtk.Settings.get_default()
        was = settings.props.gtk_font_name
        self.addCleanup(settings.set_property, 'gtk-font-name', was)
        settings.props.gtk_font_name = 'Sans 13'
        win.set_theme('System')
        row.set_selected(sizes.index('Default'))
        desktop = self.type_sizes()
        self.assertAlmostEqual(desktop['body'], 13 * 96 / 72, places=2, msg="System at Default: the desktop's size")
        row.set_selected(sizes.index('Larger'))
        for kind, size in self.type_sizes().items():
            self.assertAlmostEqual(size, desktop[kind] * 1.33, delta=0.05, msg=('System', kind))
        win.preferences.force_close()

    def test_a_restart_applies_the_saved_text_size_and_nonsense_reads_as_default(self):
        self.addCleanup(gui.apply_theme, 'System')
        self.make_window()
        starting = types.SimpleNamespace(props=types.SimpleNamespace(active_window=None))

        def restart():
            with mock.patch.object(gui, 'Window') as window:
                gui.Application.do_activate(starting)   # the start-up's own path, with no window yet
            window.return_value.present.assert_called_once()

        config.save_theme('Dark')
        config.save_text_size('Larger')
        restart()
        self.assertAlmostEqual(self.type_sizes()['body'], 9.0 * 1.33 * 96 / 72, places=2)
        config.save_settings({'theme': 'Dark', 'text_size': 'Huge'})
        restart()
        self.assertAlmostEqual(self.type_sizes()['body'], 9.0 * 96 / 72, places=2, msg='an unknown size: Default')
        win = self.make_window()
        win.open_preferences()
        rows = win.preference_rows
        self.assertEqual(rows['text_size'].get_model().get_string(rows['text_size'].get_selected()), 'Default')
        win.preferences.force_close()

    def test_the_theme_recolours_the_mat(self):
        import cairo
        from cutline.editor_canvas import DesignCanvas
        self.addCleanup(gui.apply_theme, 'System')
        self.make_window()

        def mat_pixel():
            surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 60, 60)
            cr = cairo.Context(surface)
            cr.translate(20, 20)
            DesignCanvas.draw_mat(cr, 20, 20, 1, show_grid=False)
            surface.flush()
            data, stride = surface.get_data(), surface.get_stride()
            blue, green, red = data[10 * stride + 10 * 4:10 * stride + 10 * 4 + 3]   # in the mat's rim
            return f'#{red:02x}{green:02x}{blue:02x}'

        gui.apply_theme('Dark')
        self.assertTrue(gui.Adw.StyleManager.get_default().get_dark())
        self.assertEqual(mat_pixel(), '#e0e0e0')
        gui.apply_theme('Light')
        self.assertFalse(gui.Adw.StyleManager.get_default().get_dark())
        self.assertEqual(mat_pixel(), '#f3f5f8')
        self.assertNotIn('378ef0', gui._THEME_PROVIDER[gui.Gdk.Display.get_default()].to_string())

    def test_dark_check_buttons_show_their_box_ticked_or_not(self):
        self.check_buttons_show_their_box('Dark')

    def test_light_check_buttons_show_their_box_ticked_or_not(self):
        self.check_buttons_show_their_box('Light')

    def check_buttons_show_their_box(self, theme):
        """A ticked box is filled with the accent and an unticked one has an edge,
        both at 3:1 or more against the theme's panel, and the tick reads on the fill."""
        from cutline import appearance
        if not gui.Gtk.init_check() or gui.Gdk.Display.get_default() is None:
            self.skipTest('a display is required to create GTK widgets')
        gui.Adw.init()
        self.addCleanup(gui.apply_theme, 'System')
        gui.apply_theme(theme)
        window = gui.Gtk.Window(default_width=200, default_height=170)
        self.addCleanup(window.destroy)
        column = gui.Gtk.Box(orientation=gui.Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_top=12)
        ticked = gui.Gtk.CheckButton(label='Ticked', active=True)
        unticked = gui.Gtk.CheckButton(label='Unticked')
        radio_on = gui.Gtk.CheckButton(label='On', active=True)
        radio_off = gui.Gtk.CheckButton(label='Off', group=radio_on)
        buttons = (('ticked', ticked), ('unticked', unticked), ('radio on', radio_on), ('radio off', radio_off))
        for _name, button in buttons:
            column.append(button)
        window.set_child(column)
        window.present()
        context = gui.GLib.MainContext.default()
        for _ in range(200):
            context.iteration(False)
        snapshot = gui.Gtk.Snapshot()
        gui.Gtk.WidgetPaintable.new(window).snapshot(snapshot, 200, 170)
        texture = window.get_renderer().render_texture(snapshot.to_node(), None)
        import io
        from PIL import Image
        image = Image.open(io.BytesIO(texture.save_to_png_bytes().get_data())).convert('RGB')
        width, height = image.size

        def colour(x, y):
            return '#%02x%02x%02x' % image.getpixel((x, y))

        panel = colour(min(width, window.get_width()) - 12, 6)   # top right, clear of every control
        self.assertEqual(panel, appearance.THEME_COLORS[theme]['panel'])
        for name, button in buttons:
            indicator = button.get_first_child()   # the check or radio node, before the label
            placed, box = indicator.compute_bounds(window)
            self.assertTrue(placed)
            spots = [colour(x, y) for x in range(int(box.get_x()), int(box.get_x() + box.get_width()))
                     for y in range(int(box.get_y()), int(box.get_y() + box.get_height()))]
            with self.subTest(button=name):
                self.assertGreaterEqual(max(appearance.contrast(spot, panel) for spot in spots), 3.0)
        placed, box = ticked.get_first_child().compute_bounds(window)
        fill = colour(int(box.get_x() + 3), int(box.get_y() + 3))
        spots = [colour(x, y) for x in range(int(box.get_x()), int(box.get_x() + box.get_width()))
                 for y in range(int(box.get_y()), int(box.get_y() + box.get_height()))]
        self.assertGreaterEqual(max(appearance.contrast(spot, fill) for spot in spots), 4.5, 'the tick reads')

    def test_add_shape_works_with_the_default_select_tool(self):
        from cutline import editor_model

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(215.9, 279.4))
        design.refresh_objects()
        self.assertEqual(design.active_tool, 'Select')
        self.assertTrue(design.add_button.get_sensitive())
        design.add_button.emit('clicked')
        self.assertEqual([s.kind for s in design.project.shapes], ['Rectangle'])
        design.tool.set_selected(design.tools.index('Ellipse'))
        design.add_button.emit('clicked')
        self.assertEqual([s.kind for s in design.project.shapes], ['Rectangle', 'Ellipse'])

    def test_design_zoom_has_keyboard_shortcuts(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        keys = self.shortcuts(design.shortcuts)
        start = design.canvas.zoom
        design.view.activate_action(keys['<Control>equal|<Control>plus'].removeprefix('action(').removesuffix(')'))
        self.assertGreater(design.canvas.zoom, start)
        design.view.activate_action(keys['<Control>minus'].removeprefix('action(').removesuffix(')'))
        design.view.activate_action(keys['<Control>0'].removeprefix('action(').removesuffix(')'))
        self.assertEqual(design.canvas.zoom, 1.0)

    def test_file_menu_changes_pages_only_after_opening_the_print_file(self):
        win = self.make_window()
        win.open_send_workspace()
        action = win.design.menu_actions.lookup_action('open')   # File › Open…, Send's while Send is on view
        with mock.patch.object(gui.Gtk, 'FileDialog') as chooser, \
             mock.patch.object(win, 'measure_sheet') as measure:
            action.activate(None)
            dialog = chooser.return_value
            dialog.open_finish.side_effect = gui.GLib.Error('Dismissed')
            dialog.open.call_args.args[2](dialog, mock.Mock())
            self.assertEqual(win.stack.get_visible_child_name(), 'cut')
            self.assertIsNone(win.pdf_path)
            action.activate(None)
            dialog.open_finish.side_effect = None
            dialog.open_finish.return_value = gui.Gio.File.new_for_path('/tmp/print.pdf')
            dialog.open.call_args.args[2](dialog, mock.Mock())
        self.assertEqual(win.stack.get_visible_child_name(), 'sheet')
        self.assertEqual(win.pdf_path, Path('/tmp/print.pdf'))
        measure.assert_called_once()

    def select_material(self, win, name):
        model = win.r_preset.get_model()
        win.r_preset.set_selected([model.get_string(i) for i in range(model.get_n_items())].index(name))

    def test_choosing_a_material_applies_it_and_saving_updates_that_material(self):
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(config, "CONFIG_DIR", Path(folder)), \
             mock.patch.object(presets, "factory_presets", return_value={}):
            win = self.make_window()
            self.assertEqual(list(win.stack.sections), ['layout', 'sheet', 'cut'])
            presets.save_blade_settings(presets.STARTING_NAME, new_name="Sample", force=16,
                                        speed=5, depth=None, passes=2)
            win.refresh_preset_choices()
            win._load_materials()
            self.assertEqual(win.job.settings.force, 25)
            self.assertIn("Card Maker guide", win.material_note.get_label())
            self.select_material(win, "Sample")
            self.assertEqual(win.job.settings.force, 16)
            self.assertTrue(win.save_preset_btn.get_sensitive())
            win.r_force.set_value(18)
            win.on_save_blade_preset()
            self.assertEqual(presets.get("Sample").cut_settings().force, 18)
            win.on_save_blade_preset(new_name="Copy of Sample")
            self.assertEqual(win._text(win.r_preset), "Copy of Sample")
            self.assertEqual(win.job.preset.name, "Copy of Sample")

    def test_delete_acts_on_the_chosen_material_and_only_custom_ones(self):
        win = self.make_window()
        win._load_materials()
        self.assertFalse(win.delete_preset_btn.get_sensitive(), "built-in presets cannot be deleted")

        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(presets, "user_dir", return_value=Path(folder)):
            custom = presets.save_blade_settings(
                presets.STARTING_NAME, force=18, speed=10, depth=2, passes=1,
                new_name="Custom GTK Test")
            win.refresh_preset_choices()
            win._load_materials()
            self.select_material(win, "Custom GTK Test")
            self.assertEqual(win.job.settings.force, 18)
            self.assertTrue(win.delete_preset_btn.get_sensitive())
            self.assertIn("Custom GTK Test", win.delete_preset_btn.get_label())

            with mock.patch("gi.repository.Adw.AlertDialog.present",
                            lambda dialog, parent: dialog.emit("response", "delete")):
                win.on_delete_selected_preset()
            self.assertFalse(custom.exists())
            self.assertEqual(win._text(win.r_preset), presets.STARTING_NAME)
            self.assertFalse(win.delete_preset_btn.get_sensitive())

    def test_a_layered_2mf_opens_in_design_and_edit_in_design_keeps_its_layers(self):
        from cutline import twomf
        win = self.make_window()
        material = presets.Preset('GTK design vinyl', 'Settings you saved.', 'derived',
                                  dict(force=11, speed=4, passes=1, depth=2, blade_diameter_mm=0.9))
        project = editor_model.Project(279.4, 215.9, (
            editor_model.Shape('Rectangle', 20, 20, 30, 30, layer='Kiss', stroke='#ff0000'),
            editor_model.Shape('Ellipse', 80, 20, 30, 30, layer='Die', stroke='#0000ff')), layers=(
            editor_model.Layer('Die', material=material.name), editor_model.Layer('Kiss')))
        self.assertFalse(win.package_action.get_enabled(), 'the card layout has no design to pack')
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(presets, 'user_dir', return_value=Path(folder, 'presets')):
            package = Path(folder, 'layers.2mf')
            twomf.write(package, None, [material], material.name, project, cutter='Silhouette Cameo 5')
            with mock.patch.object(win, 'toast') as toast:
                win.open_any_path(package)
            self.assertTrue(win.package_action.get_enabled())
            self.assertTrue(any('saved for the Cameo 5' in call.args[0] for call in toast.call_args_list))
            win.edit_in_design()
            self.assertEqual(win.design.project.layers, project.layers, 'Edit in Design opens the packaged design')
            win.design.open_path(package)
            self.assertEqual(win.design.project.layers, project.layers, "Design's Open takes a .2mf")

    def test_color_groups_travel_in_a_2mf_and_come_back(self):
        from cutline import actions
        win = self.make_window()
        project = editor_model.Project(279.4, 215.9, (
            editor_model.Shape('Rectangle', 20, 20, 30, 30, stroke='#ff0000'),
            editor_model.Shape('Rectangle', 80, 20, 30, 30, stroke='#0000ff')))
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(presets, 'user_dir', return_value=Path(folder, 'presets')):
            win.on_edit_template()
            win.review_design(project, 'Cut')
            win.r_send_mode.set_selected(list(actions.SEND_MODES).index('line'))
            win._refresh_send_groups()
            rows = {key: preset for key, _row, _on, preset, *_ in win._send_rows}
            red = next(key for key in rows if 'ff0000' in key)
            names = [rows[red].get_model().get_string(i) for i in range(rows[red].get_model().get_n_items())]
            rows[red].set_selected(names.index('Cardstock'))
            saved = Path(folder, 'colors.2mf')
            with mock.patch.object(gui, 'save_file', lambda parent, title, name, chosen: chosen(str(saved))):
                win.on_save_package()
            win.forget_sent_design()
            win.open_any_path(saved)
            self.assertEqual(win._active_send_mode(), 'line')
            rows = {key: preset for key, _row, _on, preset, *_ in win._send_rows}
            self.assertEqual(win._text(rows[red]), 'Cardstock')

    def test_a_layered_2mf_sends_by_its_layers_and_a_design_saves_as_one(self):
        from cutline import actions, editor_model, twomf
        win = self.make_window()
        material = presets.Preset('GTK layer vinyl', 'Settings you saved.', 'measured',
                                  dict(force=11, speed=4, passes=1, depth=2, blade_diameter_mm=0.9, lift_head=True))
        project = editor_model.Project(279.4, 215.9, (
            editor_model.Shape('Rectangle', 20, 20, 30, 30, layer='Kiss'),
            editor_model.Shape('Ellipse', 80, 20, 30, 30, layer='Die')), layers=(
            editor_model.Layer('Die', material=material.name, overrides=(('force', 7),)), editor_model.Layer('Kiss')))
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(presets, 'user_dir', return_value=Path(folder, 'presets')):
            package = Path(folder, 'layers.2mf')
            twomf.write(package, None, [material], material.name, project)
            win.open_any_path(package)
            self.assertEqual(win._active_send_mode(), 'layer')
            self.assertEqual(win._group_assignments(), (
                actions.Assignment('Die', material.name, None, (('force', 7),)),
                actions.Assignment('Kiss', actions.CURRENT_SETTINGS, None)))
            # Collapsed, Cut Job counts the layers: each cuts with its own material.
            with mock.patch.object(gui.send_sections, 'cut_summary', return_value=('', False)) as summary:
                win.refresh_section_summaries()
            self.assertEqual(summary.call_args.kwargs['groups'], 2)
            saved_rows = ("layer", (("Die", material.name, None, True, 1),
                                    ("Kiss", actions.CURRENT_SETTINGS, None, False, 2)))
            twomf.write(package, None, [material], material.name, project, send=saved_rows)
            win.open_any_path(package)
            self.assertEqual(win._group_assignments(), (
                actions.Assignment("Die", material.name, None, (("force", 7),)),))


            win.on_edit_template()
            win.review_design(project, 'Cut')
            saved_as = Path(folder, 'design.2mf')
            with mock.patch.object(gui, 'save_file', lambda parent, title, name, chosen: chosen(str(saved_as))):
                win.on_save_package()
            saved = twomf.read(saved_as)
            self.assertEqual(saved.project, project)
            self.assertTrue(saved.studio3.startswith(b'silhouette05;'), 'a Studio3 beside it for older releases')
            self.assertEqual(saved.cutter, win._text(win.r_cutter))
            self.assertIn(material.name, [m.name for m in saved.materials])

    def test_package_marks_apply_immediately_and_do_not_follow_a_plain_cut_file(self):
        from cutline import regmarks, twomf

        win = self.make_window()
        marks = editor_model.Registration.from_marks(win.job.marks)
        material = win.job.preset
        project = editor_model.Project(279.4, 215.9, (editor_model.Shape('Rectangle', 40, 40, 30, 30),),
                                       registration=replace(marks, square_mm=6, anchor=regmarks.OUTER))
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder, 'marks.2mf')
            twomf.write(package, None, [material], material.name, project)
            # A later preset refresh can repair the preview after an incorrect first build.
            win.r_register.set_active(False)
            with mock.patch.object(job, "build", wraps=job.build) as build:
                win.open_any_path(package)
            first = next(call.kwargs for call in build.call_args_list if call.kwargs.get("imported") is not None)
            self.assertTrue(first["registration"])
            self.assertEqual((first["mark_square_mm"], first["mark_anchor"]), (6, regmarks.OUTER))
            self.assertEqual((win.job.marks.square_mm, win.job.marks.anchor), (6, regmarks.OUTER))
            svg = Path(folder, 'plain.svg')
            svg.write_text(DROP_SVG)
            win.open_any_path(svg)
            self.assertEqual((win.job.marks.square_mm, win.job.marks.anchor), (regmarks.SQUARE_MM, regmarks.CENTER))

    def test_a_2mf_opens_with_its_material_and_saves_the_settings_as_set(self):
        from cutline import twomf
        win = self.make_window()
        studio3 = Path(__file__).parent / 'fixtures' / 'studio3' / 'letter-catan-v2.studio3'
        material = presets.Preset('GTK 2mf vinyl', 'Settings you saved.', 'measured',
                                  dict(force=11, speed=4, passes=1, depth=2, blade_diameter_mm=0.9, lift_head=True))
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(presets, 'user_dir', return_value=Path(folder, 'presets')), \
             mock.patch.object(gui, 'save_file', lambda parent, title, name, chosen: chosen(str(Path(folder, name)))):
            package = Path(folder, 'deck.2mf')
            twomf.write(package, studio3.read_bytes(), [material], material.name)
            win.open_any_path(package)
            self.assertEqual(win.import_row.get_title(), 'Cut file: deck.2mf')
            self.assertEqual(win._text(win.r_preset), material.name)
            self.assertEqual(win.job.settings.force, 11)
            win.r_force.set_value(14)
            Path(folder, 'deck.2mf').unlink()
            win.on_save_package()
            saved = twomf.read(package)
            self.assertEqual(saved.studio3, studio3.read_bytes())
            self.assertEqual(saved.selected, material.name)
            self.assertEqual(saved.materials[0].settings['force'], 14)
            # A name typed without .2mf gets it added, not swapped for its last dot,
            # and an existing file under the added name is not replaced unasked.
            typed = lambda parent, title, name, chosen: chosen(str(Path(folder, 'box 1.5mm')))
            with mock.patch.object(gui, 'save_file', typed):
                win.on_save_package()
                self.assertTrue(Path(folder, 'box 1.5mm.2mf').is_file())
                before = Path(folder, 'box 1.5mm.2mf').stat().st_mtime_ns
                with mock.patch.object(win, 'toast') as toast:
                    win.on_save_package()
                self.assertIn('already exists', toast.call_args.args[0])
                self.assertEqual(Path(folder, 'box 1.5mm.2mf').stat().st_mtime_ns, before)
            win.on_clear_artwork()
            with mock.patch.object(win, 'toast') as toast:
                win.on_save_package()
            self.assertIn('Open a Studio3', toast.call_args.args[0])

    def test_presets_chosen_after_a_send_has_started_are_not_imported(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 4581401; the fork already behaved this way."""
        win = self.make_window()
        with mock.patch.object(gui.Gtk, "FileDialog") as dialog, \
             mock.patch.object(gui.preset_files, "import_file") as import_file:
            win.on_import_presets()
            done = dialog.return_value.open.call_args.args[2]
            dialog.return_value.open_finish.return_value.get_path.return_value = "/tmp/presets.json"
            win._sending = True
            done(dialog.return_value, mock.Mock())
            import_file.assert_not_called()
            win._sending = False
            import_file.side_effect = ValueError("not a preset file")
            done(dialog.return_value, mock.Mock())
            import_file.assert_called_once()

    def test_kerf_corners_that_cannot_be_saved_are_reported(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 4581401; the fork already behaved this way."""
        win = self.make_window()
        with mock.patch.object(config, "save_kerf_corners", side_effect=OSError("disk full")), \
             mock.patch.object(win, "toast") as toast:
            win.on_kerf_corners()
        toast.assert_called_once_with("Kerf corner settings were not saved: disk full")

    def test_a_running_job_locks_the_material_and_its_library(self):
        win = self.make_window()
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(presets, "user_dir", return_value=Path(folder)):
            custom = presets.save_blade_settings(presets.STARTING_NAME, force=18, speed=10, depth=2,
                                                 passes=1, new_name="Locked GTK Test")
            win.refresh_preset_choices()
            win._load_materials()
            self.select_material(win, "Locked GTK Test")
            self.assertTrue(all(b.get_sensitive() for b in win.material_buttons()),
                            "idle: every material action is available")

            win._sending = True
            win.lock_job_controls(True)
            self.assertFalse(win.r_preset.get_sensitive())
            self.assertFalse(any(b.get_sensitive() for b in win.material_buttons()))
            with mock.patch("gi.repository.Adw.AlertDialog.present",
                            lambda dialog, parent: dialog.emit("response", "delete")), \
                 mock.patch.object(presets, "save_blade_settings") as save:
                win.on_delete_selected_preset()
                win.on_save_blade_preset()
                win.on_restore_default_materials()
            save.assert_not_called()
            self.assertTrue(custom.exists(), "a running job's material is not deleted")

            win._sending = False
            win.lock_job_controls(False)
            self.assertTrue(all(b.get_sensitive() for b in win.material_buttons()), "unlocked again")

    def test_send_editors_update_the_job_from_the_same_controls(self):
        win = self.make_window()
        win.open_send_workspace()
        self.assertEqual(win.stack.get_visible_child_name(), 'cut')
        self.assertEqual(win._text(win.r_preset), presets.STARTING_NAME)
        win.r_passes.set_value(3)
        win.send_sliders['force'].set_value(22)
        self.assertEqual(win.r_passes.get_value(), 3)
        self.assertEqual(win.r_force.get_value(), 22)
        self.assertEqual(win.job.settings.passes, 3)
        self.assertEqual(win.job.settings.force, 22)
        win.r_track.set_active(False)
        self.assertFalse(win.job.settings.track_enhancing)
        cut_job = win.stack.get_child_by_name("cut")
        win.send_advanced.set_expanded(True)  # a collapsed expander detaches its child
        for widget in (win.r_preset, win.save_preset_btn, win.delete_preset_btn, win.r_force):
            self.assertTrue(widget.is_ancestor(cut_job), "material choice and saving live on Cut Job")

    def test_layout_preset_tracks_and_restores_defaults(self):
        win = self.make_window()
        self.assertEqual(win._text(win.r_layout_preset), "Letter · Standard (8 cards)")
        original = win.job.paths
        win.r_sheet.set_selected(0)
        self.assertEqual(win._text(win.r_layout_preset), "Custom")
        win.r_layout_preset.set_selected(win.default_layout_index)
        self.assertEqual(win._text(win.r_layout_preset), "Letter · Standard (8 cards)")
        self.assertEqual(win.job.paths, original)

    def test_published_template_is_selected_in_layout_and_can_be_cleared(self):
        from cutline import layout_presets

        win = self.make_window()
        position = tuple(layout_presets.available()).index('scm-a4-standard-borderless') + 1
        win.r_layout_preset.set_selected(position)
        self.assertEqual(len(win.job.paths), 9)
        self.assertEqual(win.job.marks.inset_mm, 3.5)
        self.assertFalse(win.r_card.get_sensitive())
        self.assertIn('SCM A4', win.import_row.get_title())
        win.use_generated.emit('clicked')
        self.assertIsNone(win.imported)
        self.assertEqual(win.r_layout_preset.get_selected(), 0)
        self.assertTrue(win.r_card.get_sensitive())

    def test_a_page_too_long_to_save_is_reported_when_it_opens_in_design(self):
        win = self.make_window()
        for height, reported in ((900, False), (1200, True)):
            shape = editor_model.Shape("Rectangle", 60, 60)
            win.job = job.build(imported=editor_model.Project(300, height, (shape,)).artwork(),
                                use_document_page=True, registration=False)
            from cutline.editor import DesignWorkspace
            with mock.patch.object(DesignWorkspace, "show_message") as shown:
                win.on_edit_template(replace_design=True)
            self.assertEqual(any("cannot be saved" in str(call) for call in shown.call_args_list), reported)

    def test_generated_cards_open_in_design_as_named_cards(self):
        win = self.make_window()
        win.on_edit_template()
        self.assertEqual([shape.name for shape in win.design.project.shapes][:2], ['Card 1', 'Card 2'])

    def test_setup_guide_shows_each_step_and_follows_send(self):
        win = self.make_window()
        with mock.patch.object(gui.Adw.Dialog, 'present'):
            win.show_setup_guide()
        guide = win.setup_guide
        self.assertEqual(guide.rows['cutter'][0].get_subtitle(), 'Cameo 4 · USB 1:2')
        row, mark, act = guide.rows['material']
        self.assertIn('not tested on this stock', row.get_subtitle())
        self.assertTrue(act.has_css_class('suggested-action'), 'the next step is the highlighted button')
        self.assertFalse(guide.send_button.has_css_class('suggested-action'))
        with mock.patch.object(win, 'open_material_guide') as dial_in:
            guide.rows['material'][2].emit('clicked')
        dial_in.assert_called_once()
        win.r_register.set_active(False)
        win.update_send_actions()
        self.assertEqual(guide.rows['sheet'][0].get_subtitle(), 'Registration marks are off')
        self.assertFalse(guide.rows['sheet'][2].get_visible())

    def test_send_steps_switch_pages_and_show_live_summaries(self):
        from cutline import sheet as sheet_mod
        win = self.make_window()
        stack = win.stack
        self.assertEqual(stack.get_visible_child_name(), 'cut')
        self.assertTrue(stack.is_expanded('cut'))
        self.assertRegex(stack.sections['layout'].summary.get_label(), r'^Letter · (Landscape|Portrait) · \d+ cards$')
        self.assertEqual(stack.sections['sheet'].summary.get_label(), 'No print file')
        # Switching to Layout shows Layout and hides Cut Job.
        stack.set_visible_child_name('layout')
        self.assertTrue(stack.is_expanded('layout'))
        self.assertFalse(stack.is_expanded('cut'))
        # A failed check flags the Printed Sheet step tab in warning style.
        win.pdf_path = Path('cards.pdf')
        win.pdf_check_state = sheet_mod.RegistrationDecision.FAILED
        win.update_send_actions()
        summary = stack.sections['sheet'].summary
        self.assertEqual(summary.get_label(), 'cards.pdf · Marks not found')
        self.assertTrue(summary.has_css_class('warning'))
        # Switching to Sheet activates it cleanly.
        stack.set_visible_child_name('sheet')
        self.assertTrue(stack.is_expanded('sheet'))
        self.assertFalse(stack.is_expanded('layout'))
        win.pdf_path, win.pdf_check_state = None, sheet_mod.RegistrationDecision.NONE

    def test_send_to_cutter_stays_visible_from_any_step(self):
        win = self.make_window()
        self.assertIsInstance(win.stack, gui.SectionStack)
        self.assertEqual([section.heading.get_label() for section in win.stack.sections.values()],
                         ['Layout', 'Printed Sheet', 'Cut Job'])
        for name in ('layout', 'sheet', 'cut'):
            win.stack.set_visible_child_name(name)
            win.update_send_actions()
            self.assertTrue(win.cut_button.get_visible(), name)
            self.assertFalse(win.review_send.get_visible(), name)
        self.assertTrue(win.measure_button.is_ancestor(win.stack), 'the PDF check is on the same page')
        win.open_material_guide()
        self.assertFalse(win.stack.step_bar.get_visible())
        win.close_material_guide()
        self.assertTrue(win.stack.step_bar.get_visible())

    def test_cutter_model_shows_only_when_it_adds_something(self):
        win = self.make_window()
        auto = list(gui.cutters.MODELS).index(gui.cutters.AUTO)
        win.r_send_cutter.set_selected(auto)
        win.r_bluetooth.set_selected(0)
        win.update_send_actions()
        self.assertTrue(win.r_send_cutter.get_visible(), 'no cutter chosen: prepare for a model')
        if win.r_bluetooth.get_model().get_n_items() > 1:
            win.r_bluetooth.set_selected(1)
            win.r_send_cutter.set_selected(auto)
            win.update_send_actions()
            self.assertFalse(win.r_send_cutter.get_visible())
        win.r_send_cutter.set_selected(auto + 1 if auto == 0 else 0)
        win.update_send_actions()
        self.assertTrue(win.r_send_cutter.get_visible(), 'a forced model stays in view')

    def test_design_menus_offer_every_shared_command(self):
        from cutline.design_tools import SHARED_DESIGN_COMMANDS, menu_label
        win = self.make_window()
        win.on_edit_template()
        labels = set()

        def walk(model):
            for i in range(model.get_n_items()):
                for kind in ('submenu', 'section'):
                    link = model.get_item_link(i, kind)
                    if link is not None:
                        walk(link)
                label = model.get_item_attribute_value(i, 'label')
                if label is not None and model.get_item_link(i, 'submenu') is None:
                    labels.add(menu_label(label.get_string()))

        walk(win.design.menu_bar.get_menu_model())
        self.assertEqual(SHARED_DESIGN_COMMANDS - labels, set(), 'Qt has these and GTK does not')

    def test_a_pixscan_photo_is_placed_at_true_size_and_not_cut(self):
        from tests.test_pixscan import photograph
        from cutline import pixscan
        from PIL import Image

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(279.4, 215.9, ()))
        with tempfile.TemporaryDirectory() as folder:
            good, blank = Path(folder, 'mat.png'), Path(folder, 'blank.png')
            photograph(pixscan.MATS[2]).save(good)
            Image.new('RGB', (400, 300), 'white').save(blank)

            def choose(path):
                # As file_dialog does: a ValueError becomes a warning.
                def dialog(_title, opened, **_):
                    try:
                        opened(path)
                    except ValueError as error:
                        design.show_message(str(error), level='warning')
                return mock.patch.object(design, 'file_dialog', side_effect=dialog)

            with choose(blank):
                design.menu_actions.activate_action('import-pixscan', None)
            self.assertEqual(design.project.shapes, ())
            self.assertIn('No PixScan markers', design.notice_label.get_text())
            with choose(good):
                design.menu_actions.activate_action('import-pixscan', None)
        photo, = design.project.shapes
        self.assertEqual((photo.kind, photo.width, photo.height, photo.action), ('Sticker', 275, 215, 'None'))
        self.assertEqual(design.selected_indices(), (0,))
        self.assertIn('not known yet', design.notice_label.get_text())

    def test_a_busy_cutter_never_traps_the_window(self):
        win = self.make_window()
        win._sending = True
        shown = []
        with mock.patch.object(gui.Adw.AlertDialog, 'present', lambda dialog, _parent: shown.append(dialog)), \
                mock.patch.object(win, 'cut_control') as control, \
                mock.patch.object(win, 'close') as close:
            self.assertTrue(win.confirm_window_close())
            self.assertEqual(len(shown), 1)
            shown[0].emit('response', 'keep')
            close.assert_not_called()
            shown[0].emit('response', 'quit')
            control.cancel.assert_called_once()
            close.assert_called_once()
        win._sending = False

    def test_what_to_cut_names_the_source_and_open_routes_by_type(self):
        win = self.make_window()
        self.assertEqual(win.import_row.get_title(), 'Card layout')
        self.assertFalse(win.use_generated.get_sensitive())
        self.assertFalse(win.use_generated.get_visible(), 'already the card layout')
        # Before a PDF is open, the Printed Sheet section is one note and one button.
        for widget in (win.close_print, win.r_sheet_page, win.remeasure_row, win.sheet_result_group):
            self.assertFalse(widget.get_visible())
        with tempfile.TemporaryDirectory() as folder:
            svg = Path(folder, 'deck.svg')
            svg.write_text(DROP_SVG)
            win.open_any_path(svg)
            self.assertEqual(win.import_row.get_title(), 'Cut file: deck.svg')
            self.assertTrue(win.use_generated.get_sensitive())
            self.assertTrue(win.use_generated.get_visible())
            project = Path(folder, 'tag.scc-template')
            editor_model.save_project(project, editor_model.Project(
                200, 150, (editor_model.Shape('Ellipse', 10, 10, 20, 20),)))
            win.open_any_path(project)
            self.assertFalse(win.send_open)
            self.assertEqual([s.kind for s in win.design.project.shapes], ['Ellipse'])
            win.design.open_send()
            self.assertEqual(win.import_row.get_title(), 'Design: tag.scc-template')
            with mock.patch.object(win, 'measure_sheet'):
                win.open_any_path(Path(folder, 'print.pdf'))
            self.assertEqual(win.pdf_path, Path(folder, 'print.pdf'))
            with mock.patch.object(win, 'toast') as toast:
                win.open_any_path(Path(folder, 'notes.txt'))
            self.assertIn("Cannot open notes.txt", toast.call_args.args[0])
        win.use_generated.emit('clicked')
        self.assertEqual(win.import_row.get_title(), 'Card layout')
        win.edit_in_design()
        self.assertFalse(win.send_open)
        self.assertTrue(win.design.project.shapes, "Send's cut paths, as a design")

    def test_a_drawing_of_several_objects_imports_as_one_group(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        own = editor_model.group_selection((editor_model.Shape('Rectangle', 120, 20, 30, 30),
                                            editor_model.Shape('Rectangle', 160, 20, 30, 30)), (0, 1))
        design.history = editor_model.History(editor_model.Project(279.4, 215.9, own))
        with tempfile.TemporaryDirectory() as folder:
            dxf, svg = Path(folder, 'lines.dxf'), Path(folder, 'one.svg')
            dxf.write_text(TWO_LINE_DXF)
            svg.write_text(DROP_SVG)
            design.import_art_path(dxf)
            self.assertEqual(sorted(design.selected_indices()), [2, 3], 'the import is selected')
            design.import_art_path(svg)
        shapes = design.project.shapes
        self.assertEqual(len(shapes), 5)
        self.assertEqual([shape.group for shape in shapes[:2]], [1, 1], "the design's own group is untouched")
        self.assertEqual([shape.group for shape in shapes[2:4]], [2, 2], "the DXF's two lines arrive as one group")
        self.assertIsNone(shapes[4].group, 'a drawing of one object needs no group')

    def test_center_on_page_is_in_the_align_menu_and_centers_what_is_selected(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 10, 10, 20, 10), editor_model.Shape('Rectangle', 50, 30, 10, 10),
                  editor_model.Shape('Ellipse', 150, 150, 10, 10))
        design.history = editor_model.History(editor_model.Project(200, 100, shapes))
        labels = [label for label, _accel, _action in self.menu_entries(design.menu_bar.get_menu_model())]
        self.assertIn('Center on Page', labels)
        design.set_selection(())
        self.assertFalse(design.menu_actions.lookup_action('center-on-page').get_enabled(), 'nothing to center')
        design.set_selection((0,))
        self.assertTrue(design.menu_actions.lookup_action('center-on-page').get_enabled(), 'one object is enough')
        design.menu_actions.activate_action('center-on-page', None)
        box = editor_model.bounds(design.project.shapes[:1])
        self.assertAlmostEqual(box.x + box.w / 2, 100, msg='one object alone can be centered')
        self.assertAlmostEqual(box.y + box.h / 2, 50)
        self.assertEqual(design.project.shapes[1:], shapes[1:], 'nothing else moves')
        design.menu_actions.activate_action('undo', None)
        self.assertEqual(design.project.shapes, shapes, 'one undo step')
        design.set_selection((0, 1))
        design.menu_actions.activate_action('center-on-page', None)
        box = editor_model.bounds(design.project.shapes[:2])
        self.assertAlmostEqual(box.x + box.w / 2, 100, msg='several are centered as one block')
        self.assertAlmostEqual(box.y + box.h / 2, 50)
        self.assertEqual(design.project.shapes[1].x - design.project.shapes[0].x, 40)

    def test_one_object_aligns_to_the_page_and_align_to_shows_page(self):
        """VectorCraft: a lone object always aligns to the artboard, so one is enough to align."""
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 10, 10, 20, 10), editor_model.Shape('Rectangle', 50, 30, 10, 10))
        design.history = editor_model.History(editor_model.Project(200, 100, shapes))
        design.set_selection(())
        self.assertFalse(design.alignment_buttons['Align Left'].get_sensitive())
        self.assertEqual(design.alignment_buttons['Align Left'].get_tooltip_text(), 'Align Left\nSelect an object to align.')
        design.set_selection((0,))
        self.assertTrue(design.alignment_buttons['Align Left'].get_sensitive(), 'one object is enough')
        self.assertTrue(design.ribbon_align_buttons['Align Left'].get_sensitive())
        self.assertTrue(design.align_button.get_visible() and design.selection_tools.get_visible())
        self.assertFalse(design.alignment_buttons['Space Horizontally'].get_sensitive())
        self.assertEqual(design.alignment_buttons['Space Horizontally'].get_tooltip_text(),
                         'Space Horizontally\nSelect three objects to space.')
        self.assertEqual(editor_model.ALIGN_TO[design.align_to_choice.get_selected()], 'Page')
        self.assertTrue(design.menu_actions.get_action_state('align-to-page').get_boolean())
        self.assertEqual(design.align_to, 'Selection', 'what is shown is not what was chosen')
        depth = len(design.history.past)
        design.menu_actions.activate_action(f"align-{editor_model.ALIGNMENTS.index('Align Left')}", None)
        self.assertEqual(design.project.shapes[0].x, 0, 'it meets the page edge')
        self.assertEqual(design.project.shapes[1:], shapes[1:])
        self.assertEqual(len(design.history.past), depth + 1, 'one undo step')
        design.menu_actions.activate_action('undo', None)
        self.assertEqual(design.project.shapes, shapes)

    def test_align_to_page_meets_the_page_from_the_menu_and_the_choice(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 10, 10, 20, 10), editor_model.Shape('Rectangle', 50, 30, 10, 10))
        design.history = editor_model.History(editor_model.Project(200, 100, shapes))
        labels = [label for label, _accel, _action in self.menu_entries(design.menu_bar.get_menu_model())]
        self.assertIn('Align to Selection', labels)
        self.assertIn('Align to Page', labels)
        design.set_selection((0, 1))
        left, right = (f'align-{editor_model.ALIGNMENTS.index(name)}' for name in ('Align Left', 'Align Right'))
        self.assertEqual(editor_model.ALIGN_TO[design.align_to_choice.get_selected()], 'Selection')
        self.assertFalse(design.alignment_buttons['Space Horizontally'].get_sensitive())
        design.menu_actions.activate_action(left, None)
        self.assertEqual([s.x for s in design.project.shapes], [10, 10], 'they meet the selection edge')
        design.menu_actions.activate_action('undo', None)

        design.menu_actions.activate_action('align-to-page', None)
        self.assertEqual(design.align_to, 'Page')
        self.assertEqual(editor_model.ALIGN_TO[design.align_to_choice.get_selected()], 'Page')
        self.assertTrue(design.menu_actions.get_action_state('align-to-page').get_boolean())
        self.assertFalse(design.menu_actions.get_action_state('align-to-selection').get_boolean())
        self.assertTrue(design.alignment_buttons['Space Horizontally'].get_sensitive(), 'two space on the page')
        design.menu_actions.activate_action(left, None)
        self.assertEqual([s.x for s in design.project.shapes], [0, 0], 'each meets the page edge')
        design.menu_actions.activate_action('undo', None)
        self.assertEqual(design.project.shapes, shapes)

        design.align_to_choice.set_selected(editor_model.ALIGN_TO.index('Selection'))
        self.assertEqual(design.align_to, 'Selection')
        self.assertFalse(design.alignment_buttons['Space Horizontally'].get_sensitive())
        self.assertTrue(design.menu_actions.get_action_state('align-to-selection').get_boolean())
        design.align_to_choice.set_selected(editor_model.ALIGN_TO.index('Page'))
        self.assertEqual(design.align_to, 'Page')
        design.menu_actions.activate_action(right, None)
        self.assertEqual([s.x + s.width for s in design.project.shapes], [200, 200])

        # With one object the choice shows Page; choosing Selection there is still remembered.
        design.set_selection((0,))
        design.menu_actions.activate_action('align-to-selection', None)
        self.assertEqual(design.align_to, 'Selection')
        self.assertEqual(editor_model.ALIGN_TO[design.align_to_choice.get_selected()], 'Page')

    def test_the_selection_box_picks_up_what_it_touches(self):
        """VectorCraft's rule, and its default: a dragged box selects the objects it holds and the ones
        whose outline it only crosses. It used to need each object whole."""
        from gi.repository import Gdk
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 100, 100, 30, 30), editor_model.Shape('Line', 150, 115, 30, 0),
                  editor_model.Shape('Rectangle', 230, 100, 30, 30))
        design.history = editor_model.History(editor_model.Project(279.4, 215.9, shapes))
        gesture = mock.Mock()
        gesture.get_current_event_state.return_value = Gdk.ModifierType(0)

        def box(start, end, selected=()):
            design.refresh_objects(selected)
            dx, dy = end[0] - start[0], end[1] - start[1]
            with mock.patch.object(design.canvas, 'viewport', return_value=(0, 0, 1)):
                design.drag_begin(gesture, *start)
                self.assertEqual(design.drag.mode, 'marquee')
                design.drag_update(gesture, dx, dy)
                design.drag_end(gesture, dx, dy)
            return design.selected_indices()

        self.assertEqual(box((90, 90), (165, 140)), (0, 1), 'the rectangle it holds and the line it crosses')
        self.assertEqual(box((90, 90), (105, 105)), (0,), 'a corner is all the box reaches')
        self.assertEqual(box((90, 90), (190, 140)), (0, 1), 'both whole, as before')
        self.assertEqual(box((140, 135), (225, 160), selected=(0,)), (), 'a box that touches nothing selects nothing')

        # A locked object and one on a locked layer are passed over, or one crossed edge of a locked
        # background would make the whole selection immovable.
        design.history = editor_model.History(editor_model.Project(279.4, 215.9, (
            editor_model.Shape('Rectangle', 100, 100, 30, 30),
            editor_model.Shape('Rectangle', 140, 100, 30, 30, locked=True),
            editor_model.Shape('Rectangle', 180, 100, 30, 30, layer='Back')),
            layers=(editor_model.Layer('Art'), editor_model.Layer('Back', locked=True))))
        self.assertEqual(box((90, 90), (220, 140)), (0,))

    def test_the_toolbar_and_compact_align_menus_offer_center_on_page_and_align_to(self):
        """Reviews of PR 74 (L1) and of b2e5722 (M1): one object could reach Center on Page, and anything
        could reach Align To, only through Object > Align and the Transform panel."""
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 10, 10, 20, 10), editor_model.Shape('Rectangle', 50, 30, 10, 10))
        design.history = editor_model.History(editor_model.Project(200, 100, shapes))

        def actions(menu):
            found = []
            for i in range(menu.get_n_items()):
                section = menu.get_item_link(i, 'section')
                found += actions(section) if section is not None else [
                    menu.get_item_attribute_value(i, 'action').get_string()]
            return found

        def shown():
            return [choice for choice, (item, _handler) in design.ribbon_align_to.items() if item.get_active()]

        design.set_selection(())
        self.assertFalse(design.ribbon_center_on_page.get_sensitive())
        design.set_selection((0,))
        compact = design.compact_selection
        align = next(compact.get_item_link(i, 'submenu') for i in range(compact.get_n_items())
                     if compact.get_item_attribute_value(i, 'label').get_string() == 'Align')
        self.assertEqual(actions(align)[len(editor_model.ALIGNMENTS):],
                         ['design.center-on-page', 'design.align-to-selection', 'design.align-to-page'])
        self.assertEqual(shown(), ['Page'], 'one object alone aligns to the page')
        self.assertTrue(design.ribbon_center_on_page.get_sensitive())
        design.ribbon_center_on_page.emit('clicked')
        self.assertEqual((design.project.shapes[0].x, design.project.shapes[0].y), (90, 45))
        self.assertEqual(design.project.shapes[1], shapes[1])

        design.set_selection((0, 1))
        self.assertEqual(shown(), ['Selection'])
        design.ribbon_align_to['Page'][0].set_active(True)
        self.assertEqual(design.align_to, 'Page')
        self.assertEqual(editor_model.ALIGN_TO[design.align_to_choice.get_selected()], 'Page')
        self.assertTrue(design.menu_actions.get_action_state('align-to-page').get_boolean())
        design.menu_actions.activate_action('align-to-selection', None)
        self.assertEqual((design.align_to, shown()), ('Selection', ['Selection']))

    def test_a_turned_object_turns_about_the_point_x_and_y_show(self):
        """One control (review of b2e5722, M2): the cell picked on the Reference point grid is the point X
        and Y show AND the point rotation turns about, for a turned object too. Its box turns with it
        (VectorCraft), so Top left is the object's own corner, not a corner of the upright box round it."""
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        turned = replace(editor_model.Shape('Rectangle', 20, 30, 40, 20), rotation=45)
        design.history = editor_model.History(editor_model.Project(200, 100, (turned,)))
        design.set_selection((0,))
        design.origin_cells[(0.0, 0.0)].emit('clicked')
        corner = editor_model.reference_point(design.project.shapes, (0,), editor_model.REFERENCE_POINTS.index('Top left'))
        upright = editor_model.bounds(design.project.shapes)
        self.assertGreater(abs(corner[0] - upright.x), 5, 'the two readings differ for this object')
        for shown, center, expected in zip((design.fields['x'].get_value(), design.fields['y'].get_value()),
                                           design.rotation_center, corner):
            self.assertAlmostEqual(shown, expected, delta=0.01)
            self.assertAlmostEqual(center, expected)

    def test_reference_point_sets_what_x_and_y_show_and_what_a_typed_size_keeps(self):
        """VectorCraft's reference point locator, which is the Reference point grid: X and Y are the chosen
        point of the box, the centre at first; choosing another moves nothing and still sets the rotation
        centre; a typed width leaves the point where it is."""
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 30, 40, 20, 10), editor_model.Shape('Rectangle', 80, 60, 10, 20))
        design.history = editor_model.History(editor_model.Project(200, 100, shapes))
        names = editor_model.REFERENCE_POINTS
        active = [point for point, cell in design.origin_cells.items() if cell.has_css_class('active')]
        self.assertEqual(active, [(0.5, 0.5)], 'the centre cell is chosen at first')
        self.assertEqual(design.reference, names.index('Center'))
        fields = design.fields
        design.set_selection((0,))
        self.assertEqual((fields['x'].get_value(), fields['y'].get_value()), (40, 45), 'the middle of the box')

        design.origin_cells[(0.0, 0.0)].emit('clicked')
        self.assertEqual(design.reference, names.index('Top left'))
        self.assertEqual((fields['x'].get_value(), fields['y'].get_value()), (30, 40))
        self.assertEqual(design.project.shapes, shapes, 'choosing a point moves nothing')
        self.assertEqual(design.rotation_center, (30, 40), 'the cell still sets what rotation turns about')

        design.rotation_center = None
        design.set_reference(names.index('Center'))
        self.assertTrue(design.origin_cells[(0.5, 0.5)].has_css_class('active'))
        self.assertFalse(design.origin_cells[(0.0, 0.0)].has_css_class('active'))
        self.assertIsNone(design.rotation_center, 'set_reference leaves the rotation centre alone')
        depth = len(design.history.past)
        fields['x'].set_value(0)
        self.assertEqual(design.project.shapes[0].x, -10, 'its middle is at X 0')
        self.assertEqual(len(design.history.past), depth + 1, 'one undo step')
        design.menu_actions.activate_action('undo', None)
        fields['width'].set_value(40)
        self.assertEqual((design.project.shapes[0].x, design.project.shapes[0].width), (20, 40))
        self.assertEqual(len(design.history.past), depth + 1, 'one undo step')
        design.menu_actions.activate_action('undo', None)
        design.set_reference(names.index('Right'))
        self.assertTrue(design.origin_cells[(1.0, 0.5)].has_css_class('active'))
        fields['width'].set_value(40)
        self.assertEqual((design.project.shapes[0].x, design.project.shapes[0].width), (10, 40), 'the right edge stays')
        design.menu_actions.activate_action('undo', None)

        design.set_reference(names.index('Center'))
        design.set_selection((0, 1))
        self.assertEqual((fields['x'].get_value(), fields['y'].get_value()), (60, 60), 'the middle of the box round both')
        fields['x'].set_value(100)
        self.assertEqual([s.x for s in design.project.shapes], [70, 120])

    def test_editing_the_center_in_inches_moves_the_shape_once(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.commit((editor_model.Shape('Rectangle', 25.4, 20, 50.8, 10),), (0,))
        design.set_reference(editor_model.REFERENCE_POINTS.index('Center'))
        design.set_unit('in')
        self.assertAlmostEqual(design.fields['x'].get_value(), 2)
        design.fields['x'].set_value(3)
        self.assertAlmostEqual(design.project.shapes[0].x, 50.8)
        design.menu_actions.activate_action('undo', None)
        self.assertAlmostEqual(design.project.shapes[0].x, 25.4)

    def test_a_refused_field_edit_is_refused_once(self):
        """The refresh puts the shown value back inside the field's own handler, and GTK runs the handler
        again with it once that returns: that is not a second edit to refuse."""
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 30, 40, 20, 10, locked=True),)
        design.history = editor_model.History(editor_model.Project(200, 100, shapes))
        design.set_selection((0,))
        shown = design.fields['x'].get_value()
        with mock.patch.object(design, 'show_message', wraps=design.show_message) as message:
            design.fields['x'].set_value(shown + 12)
        self.assertEqual(design.project.shapes, shapes)
        self.assertEqual(design.fields['x'].get_value(), shown, 'the field shows where it still is')
        self.assertEqual(message.call_count, 1, message.call_args_list)

    def test_a_pdf_imports_into_design_at_true_size(self):
        try:
            import cairo  # noqa: F401
            from cutline import importer
            importer._poppler_document(Path('missing.pdf'))
        except ImportError:
            self.skipTest('pycairo is needed')
        except ValueError as error:
            if 'Install' in str(error):
                self.skipTest(str(error))
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, ()))
        with tempfile.TemporaryDirectory() as folder:
            design.import_art_path(cairo_pdf(Path(folder, 'art.pdf')))
        shape, = design.project.shapes
        box = editor_model.bounds((shape,))
        self.assertAlmostEqual(box.x, 10, delta=0.01)
        self.assertAlmostEqual(box.w, 30, delta=0.01)

    def test_image_effects_panel_adjusts_a_placed_image(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, (
            editor_model.Shape('Rectangle', 10, 10, 20, 20),)))
        design.refresh_objects((0,))
        self.assertFalse(design.effect_fields['brightness'].get_sensitive())
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder, 'sticker.png')
            make_image(image)
            design.place_image_path(image)
        design.effect_fields['saturation'].set_value(-100)
        self.assertEqual(design.project.shapes[1].sticker.effects, (0, 0, -100, 0))
        design.refresh_objects((0,))
        self.assertEqual(design.effect_fields['saturation'].get_value(), 0)
        self.assertEqual(design.project.shapes[1].sticker.effects, (0, 0, -100, 0))
        design.refresh_objects((1,))
        self.assertTrue(design.effects_reset.get_sensitive())
        design.effects_reset.emit('clicked')
        self.assertEqual(design.project.shapes[1].sticker.effects, (0, 0, 0, 0))

    def test_shadow_is_set_shown_and_cleared_from_line_and_fill(self):
        import cairo
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, (
            editor_model.Shape('Rectangle', 10, 10, 20, 20, fill='#22aa66'),)))
        design.refresh_objects((0,))
        self.assertFalse(design.shadow_check.get_active())
        self.assertFalse(design.shadow_color_row.get_visible(), 'settings hide while Shadow is off')
        design.shadow_check.set_active(True)
        self.assertEqual(design.project.shapes[0].shadow, editor_model.SHADOW_DEFAULT)
        self.assertTrue(design.shadow_color_row.get_visible())
        design.shadow_y.set_value(4)
        self.assertEqual(design.project.shapes[0].shadow, (1.5, 4.0, '#000000', 50))
        with mock.patch.object(design.canvas, 'draw_shadow', wraps=design.canvas.draw_shadow) as shadow:
            design.canvas.draw(design.canvas, cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 300)),
                               400, 300)
        shadow.assert_called_once()
        design.shadow_check.set_active(False)
        self.assertEqual(design.project.shapes[0].shadow, ())
        self.assertFalse(design.shadow_x.get_parent().get_visible())

    def test_a_sketch_fill_is_set_drawn_and_cleared(self):
        import cairo
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, (
            editor_model.Shape('Rectangle', 10, 10, 20, 20), editor_model.Shape('Line', 60, 10, 20, 20))))
        design.refresh_objects((1,))
        self.assertFalse(design.sketch_check.get_sensitive(), 'a line has no inside')
        design.refresh_objects((0,))
        self.assertFalse(design.sketch_pattern_row.get_visible(), 'settings hide while it is off')
        design.sketch_check.set_active(True)
        self.assertEqual(design.project.shapes[0].sketch, (2.0, 45, False, True))
        self.assertTrue(design.sketch_pattern_row.get_visible())
        design.sketch_spacing.set_value(4)
        design.sketch_angle.set_value(0)
        design.sketch_pattern.set_selected(1)
        design.sketch_outline.set_active(False)
        self.assertEqual(design.project.shapes[0].sketch, (4, 0, True, False))
        self.assertEqual(len(design.project.artwork().paths), 11)
        with mock.patch.object(editor_model, 'sketch_lines', wraps=editor_model.sketch_lines) as lines:
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 300)
            design.canvas.draw(design.canvas, cairo.Context(surface), 400, 300)
        lines.assert_called_once()
        design.change_history(design.history.undo)
        self.assertEqual(design.project.shapes[0].sketch, (4, 0, True, True))
        design.refresh_objects((0,))
        design.sketch_pattern.set_selected(list(sketch.PATTERNS).index('stipple'))
        self.assertEqual(design.project.shapes[0].sketch, ('stipple', 20, 0.8, True))
        self.assertTrue(design.stipple_density.get_parent().get_visible())
        self.assertFalse(design.sketch_spacing.get_parent().get_visible())
        design.stipple_size.set_value(1.2)
        self.assertEqual(design.project.shapes[0].sketch, ('stipple', 20, 1.2, True))
        design.sketch_pattern.set_selected(list(sketch.PATTERNS).index('spiral'))
        self.assertEqual(design.project.shapes[0].sketch, ('spiral', 2, 0, True))
        self.assertTrue(design.sketch_spacing.get_parent().get_visible())
        self.assertFalse(design.sketch_angle.get_parent().get_visible(), 'a spiral has no angle')
        design.canvas.draw(design.canvas, cairo.Context(surface), 400, 300)
        design.refresh_objects((0,))
        design.sketch_check.set_active(False)
        self.assertEqual(design.project.shapes[0].sketch, ())
        self.assertFalse(design.sketch_outline.get_visible())

        self.assertFalse(design.edge_pattern_row.get_visible())
        design.edge_check.set_active(True)
        self.assertEqual(design.project.shapes[0].edge, ('sketch', 2, 0.4))
        design.edge_strokes.set_value(3)
        self.assertEqual(design.project.shapes[0].edge, ('sketch', 3, 0.4))
        self.assertFalse(design.edge_size.get_parent().get_visible())
        design.edge_pattern.set_selected(1)
        self.assertEqual(design.project.shapes[0].edge, ('dots', 2, 0.8))
        self.assertTrue(design.edge_size.get_parent().get_visible())
        design.canvas.draw(design.canvas, cairo.Context(surface), 400, 300)
        design.edge_check.set_active(False)
        self.assertEqual(design.project.shapes[0].edge, ())

    def test_gradient_and_pattern_fills_from_line_and_fill(self):
        import cairo
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, (
            editor_model.Shape('Rectangle', 10, 10, 40, 20, fill='#000000'),)))
        design.refresh_objects((0,))
        self.assertFalse(design.gradient_row.get_visible())
        design.fill_kind.set_selected(1)
        self.assertEqual(design.project.shapes[0].gradient, ('#ffffff', 0))
        self.assertTrue(design.gradient_row.get_visible())
        design.gradient_angle.set_value(45)
        self.assertEqual(design.project.shapes[0].gradient, ('#ffffff', 45))
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder, 'tile.png')
            make_image(image)
            with mock.patch.object(design, 'file_dialog', side_effect=lambda _t, chosen, **_: chosen(image)):
                design.fill_kind.set_selected(2)
        shape = design.project.shapes[0]
        self.assertEqual((shape.gradient, shape.pattern[1]), ((), 20))
        design.pattern_width.set_value(10)
        self.assertEqual(design.project.shapes[0].pattern[1], 10)
        design.canvas.draw(design.canvas, cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 300)), 400, 300)
        design.fill_kind.set_selected(0)
        self.assertEqual((design.project.shapes[0].gradient, design.project.shapes[0].pattern), ((), ()))

    def test_the_glossary_is_in_the_help_menu_with_sections_and_search(self):
        win = self.make_window()
        labels = [button.get_label() for button in self.descendants(win) if isinstance(button, gui.Gtk.Button)]
        self.assertNotIn('What do these settings do?', labels, 'the glossary is only in the Help menu')
        glossary = win.show_glossary()
        self.assertIs(win.show_glossary(), glossary, 'one window, kept')
        self.assertEqual([titles[0] for titles in glossary.titles.values() if len(titles) == 1], ['Send', 'Design'])
        glossary.select('Send', 'More Cut Options', 'Blade')
        blade = ('Send', 'More Cut Options', 'Blade')
        self.assertEqual([titles for titles, _ in glossary.shown()], [blade])
        glossary.show_matches('corner join')
        self.assertEqual([(titles, [term for term, _ in terms]) for titles, terms in glossary.shown()],
                         [(blade, ['Kerf corner join'])])
        glossary.show_matches('no such term')
        self.assertEqual((glossary.model.get_n_items(), glossary.shown()), (0, ()))
        glossary.dialog.force_close()

    def test_design_keeps_the_help_menu(self):
        win = self.make_window()
        win.on_edit_template()
        model = win.design.menu_bar.get_menu_model()
        titles = [model.get_item_attribute_value(i, 'label').get_string() for i in range(model.get_n_items())]
        self.assertEqual(titles[-1], '_Help')
        help_menu = model.get_item_link(model.get_n_items() - 1, 'submenu')
        labels = [help_menu.get_item_attribute_value(i, 'label').get_string() for i in range(help_menu.get_n_items())]
        # Send's Save Cutter Commands… joins it: one menu bar, so one Help menu.
        expected = ['Setup Guide', 'Glossary', 'Troubleshoot a Cut…', 'Save Debug Log…', 'Save Cutter Commands…']
        if linux_usb.is_linux():
            expected.append('USB Access…')
        self.assertEqual(labels, expected)
        edit_idx = titles.index('_Edit')
        edit_menu = model.get_item_link(edit_idx, 'submenu')
        edit_labels = [edit_menu.get_item_attribute_value(i, 'label').get_string() for i in range(edit_menu.get_n_items())]
        self.assertIn('Command Palette…', edit_labels)
        with mock.patch.object(win, 'show_setup_guide') as guide:
            win.design.menu_actions.activate_action('setup-guide', None)
        guide.assert_called_once()
        with mock.patch.object(win, 'show_glossary') as glossary:
            win.design.menu_actions.activate_action('glossary', None)
        glossary.assert_called_once()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'gtk-debug.txt'
            saved = win.save_debug_log(out)
            self.assertEqual(saved, out)
            self.assertIn('Frontend: gtk', out.read_text(encoding='utf-8'))

    def test_a_section_heading_folds_its_section_and_the_next_window_keeps_it(self):
        from cutline import gtk_controls
        Gtk = gui.Gtk
        states = getattr(gtk_controls, 'SECTION_STATE', {})
        states.clear()
        self.addCleanup(states.clear)

        def heading(field):
            found = field.get_ancestor(Gtk.Expander)
            self.assertIsNotNone(found, 'the heading does not fold')
            self.assertTrue(found.get_focusable())
            return found

        def height(widget):
            return widget.measure(Gtk.Orientation.VERTICAL, 300)[1]

        def wheel_guarded(field):
            return any(isinstance(item, Gtk.EventControllerScroll)
                       and item.get_propagation_phase() == Gtk.PropagationPhase.CAPTURE
                       for item in field.observe_controllers())

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        rounded = editor_model.Shape('Rounded rectangle', 20, 20, 40, 30, radius=3)
        design.commit((rounded, replace(rounded, kind='Rectangle', radius=0)), (1,))
        column = design.panel_scrolls['line'].get_child()
        action, line = heading(design.action), heading(design.line_style)
        tall = height(column)
        self.assertFalse(design.prop_radius.get_parent().get_visible())
        action.activate()   # what Enter and Space do
        self.assertFalse(design.action.is_ancestor(design.dock))
        self.assertTrue(design.line_style.is_ancestor(design.dock))
        self.assertLess(height(column), tall)
        design.set_selection((0,))
        self.assertFalse(design.prop_radius.is_ancestor(design.dock), 'a new selection unfolded the section')
        action.activate()
        self.assertTrue(design.prop_radius.is_ancestor(design.dock))
        self.assertTrue(design.prop_radius.get_parent().get_visible())
        design.set_selection((1,))
        self.assertFalse(design.prop_radius.get_parent().get_visible())
        self.assertEqual(height(column), tall)

        cut = heading(line.get_parent())
        line.activate()
        cut.activate()
        self.assertFalse(line.is_ancestor(design.dock))
        design.set_selection(())
        self.assertFalse(design.panel_sections['line'].get_visible())
        design.set_selection((0,))
        self.assertTrue(design.panel_sections['line'].get_visible())
        self.assertFalse(line.is_ancestor(design.dock))
        later = self.make_window()
        later.on_edit_template()
        self.assertFalse(later.design.line_width.is_ancestor(later.design.dock), 'a new window lost the fold')
        self.assertTrue(wheel_guarded(later.design.line_width), 'the wheel changes a value in a section built folded')
        design.open_panel('line')
        self.assertTrue(line.is_ancestor(design.dock), 'a panel opened by name stayed folded')
        # A panel whose controls are all under one heading would open from its menu empty.
        for key, scroll in design.panel_scrolls.items():
            column, children = scroll.get_child(), []
            if isinstance(column, Gtk.Viewport):
                column = column.get_child()
            child = column.get_first_child()
            while child is not None:
                children.append(child)
                child = child.get_next_sibling()
            sections = [child for child in children if isinstance(child, gtk_controls.Section)]
            self.assertFalse(len(sections) == 1 and len(children) == 1, f'{key} folds away whole')

    def test_advanced_transform_matches_studio_and_qt(self):
        from cutline import transforms
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 30, 40, 20, 10),)
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        design.refresh_objects(())
        controls = design.advanced_transform
        self.assertFalse(any(button.get_sensitive() for button in controls['buttons'].values()))
        # Every row fits the 260 px panel less its 12 px margins.
        for label, button in controls['buttons'].items():
            minimum = button.get_parent().measure(gui.Gtk.Orientation.HORIZONTAL, -1)[0]
            self.assertLessEqual(minimum, 236, label)
        design.refresh_objects((0,))
        self.assertTrue(all(button.get_sensitive() for button in controls['buttons'].values()))

        controls['buttons']['+90°'].emit('clicked')
        self.assertEqual(design.project.shapes, transforms.rotate_by(shapes, (0,), 90))
        design.change_history(design.history.undo)
        controls['scale'].set_value(200)
        controls['buttons']['Scale'].emit('clicked')
        self.assertEqual(design.project.shapes, transforms.scale_by(shapes, (0,), 200))
        design.change_history(design.history.undo)
        controls['shear_h'].set_value(15)
        controls['buttons']['Shear'].emit('clicked')
        self.assertEqual(design.project.shapes, transforms.shear(shapes, (0,), 15, 0))
        design.change_history(design.history.undo)
        controls['move_x'].set_value(5)
        controls['move_y'].set_value(-3)
        controls['buttons']['Move By'].emit('clicked')
        self.assertEqual((design.project.shapes[0].x, design.project.shapes[0].y), (35, 37))
        self.assertEqual(design.selected_indices(), (0,))

        design.change_history(design.history.undo)
        design.center_check.set_active(True)
        self.assertEqual(design.rotation_center, (40, 45))
        design.rotation_center = (30, 40)
        controls['buttons']['+90°'].emit('clicked')
        self.assertEqual(design.project.shapes, transforms.rotate_by(shapes, (0,), 90, (30, 40)))
        design.refresh_objects(())
        self.assertIsNone(design.rotation_center)
        self.assertFalse(design.center_check.get_active())

        locked = (editor_model.Shape('Rectangle', 30, 40, 20, 10, locked=True),)
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, locked))
        design.refresh_objects((0,))
        controls['buttons']['Shear'].emit('clicked')
        self.assertEqual(design.project.shapes, locked)
        self.assertIn('lock', design.notice_label.get_text().lower())

    def test_replicate_offers_studio_presets_direction_fill_page_and_path(self):
        from cutline import transforms
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 30, 40, 20, 10),
                  editor_model.Shape('Line', 10, 150, 150, 0))
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        design.refresh_objects((0,))
        self.assertFalse(design.path_button.get_sensitive(), 'Place on Path needs the path selected too')
        labels = [design.replicate_preset.get_model().get_string(i)
                  for i in range(design.replicate_preset.get_model().get_n_items())]
        self.assertEqual(labels[:2], ['Duplicate left', 'Duplicate right'])
        self.assertEqual(labels[-1], 'Fill Page')

        design.replicate_gap.set_value(3)
        design.replicate_preset.set_selected(labels.index('Row of 3'))
        design.preset_button.emit('clicked')
        self.assertEqual(design.project.shapes, transforms.replicate_line(shapes, (0,), 3, 0, 3)[0])
        design.change_history(design.history.undo)
        design.refresh_objects((0,))
        design.replicate_preset.set_selected(labels.index('Fill Page'))
        design.preset_button.emit('clicked')
        area = transforms.cut_area(design.project, design.cutter)
        self.assertEqual(len(design.project.shapes),
                         len(transforms.fill_page(shapes, (0,), area, 3)[0]))
        design.change_history(design.history.undo)
        design.refresh_objects((0,))
        design.direction_button.emit('clicked')
        self.assertEqual(len(design.project.shapes), len(shapes) + 3)
        design.change_history(design.history.undo)
        design.refresh_objects((0, 1))
        self.assertTrue(design.path_button.get_sensitive())
        design.path_button.emit('clicked')
        self.assertEqual(design.project.shapes,
                         transforms.along_path(shapes, (0, 1), 1, 6, rotate=True)[0])

    def test_grid_has_divisions_isometric_style_color_and_crosshairs(self):
        import cairo
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.show_grid.set_active(True)
        design.grid_divisions.set_value(4)
        design.grid_style.set_selected(1)
        canvas = design.canvas
        drawn = []
        with mock.patch('cutline.editor_canvas.grid_lines', wraps=__import__('cutline.design_tools', fromlist=['x']).grid_lines) as lines:
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 700, 450)
            with mock.patch.object(canvas, 'get_width', return_value=700), \
                 mock.patch.object(canvas, 'get_height', return_value=450):
                canvas.draw(canvas, cairo.Context(surface), 700, 450)
            drawn = lines.call_args
        self.assertEqual(drawn.args[4], 'isometric')
        self.assertEqual(drawn.args[2] / design.grid_spacing.get_value() % 1, 0)
        self.assertFalse(design.crosshairs.get_active())
        with mock.patch.object(canvas, 'queue_draw') as redraw:
            canvas.track_pointer(None, 10, 10)
            design.show_rulers.set_active(False)
            redraw.reset_mock()
            canvas.track_pointer(None, 12, 12)
            redraw.assert_not_called()
            design.crosshairs.set_active(True)
            redraw.reset_mock()
            canvas.track_pointer(None, 14, 14)
            redraw.assert_called()

    def test_guides_are_dragged_from_the_rulers_moved_and_dropped_back(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(279.4, 215.9, ()))
        design.show_rulers.set_active(True)
        canvas = design.canvas
        with mock.patch.object(canvas, 'get_width', return_value=900), \
             mock.patch.object(canvas, 'get_height', return_value=600):
            left, top, scale = canvas.viewport(900, 600)
            page_x, page_y = left + 100 * scale, top + 80 * scale
            band = canvas.RULER_BAND
            design.drag_begin(None, page_x, band / 2)
            design.drag_update(None, 0, page_y - band / 2)
            self.assertEqual(design.guide_preview[0], 'h')
            design.drag_end(None, 0, page_y - band / 2)
            self.assertEqual(len(design.project.guides), 1)
            self.assertAlmostEqual(design.project.guides[0][1], 80, delta=0.01)
            self.assertIsNone(design.guide_preview)
            self.assertTrue(design.show_guides.get_active())
            design.drag_begin(None, page_x, page_y)
            design.drag_end(None, 0, band / 2 - page_y)
            self.assertEqual(design.project.guides, ())
            design.change_history(design.history.undo)
            self.assertEqual(len(design.project.guides), 1, 'each guide change is one undo step')

    def test_trace_panel_traces_an_area_with_a_preview(self):
        import cairo
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, (
            editor_model.Shape('Rectangle', 150, 10, 10, 10),)))
        design.refresh_objects((0,))
        self.assertFalse(any(widget.get_sensitive() for widget in design.trace_controls))
        # Until an image is selected each panel is one line.
        for hint, body in ((design.trace_hint, design.trace_body), (design.effects_hint, design.effects_body)):
            self.assertTrue(hint.get_visible())
            self.assertFalse(body.get_visible())
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder, 'sticker.png')
            make_image(image)
            design.place_image_path(image)
        self.assertTrue(all(widget.get_sensitive() for widget in design.trace_controls))
        for hint, body in ((design.trace_hint, design.trace_body), (design.effects_hint, design.effects_body)):
            self.assertFalse(hint.get_visible())
            self.assertTrue(body.get_visible())
        design.open_panel('trace')
        for widget in design.trace_controls:
            self.assertLessEqual(widget.get_parent().measure(gui.Gtk.Orientation.HORIZONTAL, -1)[0], 236,
                                 'every trace row fits the 260 px panel')
        sticker = design.project.shapes[1]

        canvas = design.canvas
        with mock.patch.object(canvas, 'viewport', return_value=(0, 0, 1)):
            design.trace_area_button.emit('clicked')
            self.assertTrue(design.tracing_area)
            design.drag_begin(None, sticker.x, sticker.y)
            design.drag_end(None, sticker.width / 2, sticker.height)
        self.assertFalse(design.tracing_area)
        for got, wanted in zip(design.trace_area, (0.0, 0.0, 0.5, 1.0)):
            self.assertAlmostEqual(got, wanted)

        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 300)
        with mock.patch('cutline.editor_canvas._trace_overlay', wraps=gui_canvas_overlay()) as overlay:
            canvas.draw(canvas, cairo.Context(surface), 400, 300)
        overlay.assert_called_once()
        self.assertEqual(overlay.call_args.args[1], design.trace_area)

        before = len(design.project.shapes)
        design.trace_styles['Trace'].emit('clicked')
        self.assertGreater(len(design.project.shapes), before)
        self.assertIsNone(design.trace_area)

    def test_export_studio3_writes_the_design_and_refuses_objects_off_the_page_by_name(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 4581401; the fork already behaved this way."""
        from cutline import importer
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(279.4, 215.9, (
            editor_model.Shape('Ellipse', 20, 20, 40, 30),)))
        actions = design.menu_actions
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, 'design.studio3')
            with mock.patch.object(design, 'file_dialog', side_effect=lambda _title, write, **_: write(target)):
                actions.activate_action('export-studio3', None)
            self.assertEqual(len(importer.load(target).paths), 1)
        design.history = editor_model.History(editor_model.Project(279.4, 215.9, (
            editor_model.Shape('Ellipse', -20, 20, 40, 30),)))
        with mock.patch.object(design, 'file_dialog') as dialog, \
                mock.patch.object(design, 'show_message') as message:
            actions.activate_action('export-studio3', None)
        dialog.assert_not_called()
        self.assertIn('above or left of the page', message.call_args.args[0])

    def tile_poster(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(500, 400, (
            editor_model.Shape('Rectangle', 20, 20, 440, 350, fill='#cfe3f5'),
            editor_model.Shape('Ellipse', 60, 60, 200, 150))))
        dialog = design.open_tiles()
        self.addCleanup(dialog.destroy)
        return win, design, dialog

    @staticmethod
    def run_until(done):
        """Turn the main loop until done(), for at most 20 seconds."""
        context, end = gui.GLib.MainContext.default(), time.monotonic() + 20
        while not done() and time.monotonic() < end:
            context.iteration(False)
            time.sleep(0.002)

    def test_tile_design_previews_and_opens_every_sheet_in_send(self):
        import cairo
        win, design, dialog = self.tile_poster()
        self.assertTrue(dialog.registration.get_active(), 'a design that prints starts with marks')
        count = len(dialog.plan.sheets)
        self.assertEqual(dialog.show_names.get_n_items(), count + 1)

        def drawn():
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 300)
            dialog.preview.draw(dialog.preview, cairo.Context(surface), 400, 300)
            return bytes(surface.get_data())

        whole = drawn()
        dialog.show_sheet.set_selected(2)
        self.assertNotEqual(drawn(), whole)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, 'poster.zip')
            with mock.patch.object(design, 'file_dialog', side_effect=lambda _title, write, **_: write(target)):
                dialog.export_button.emit('clicked')
            self.run_until(lambda: not design.exporting_stickers)
            self.assertIn(f'{count} sheets', design.status.get_text())
            self.assertEqual(len(win.pdf_bundle.rows), count)
            first = win.imported.paths
            win.r_sheet_page.set_value(2)
            self.assertEqual(win.imported.paths, win.pdf_bundle.artwork(win.pdf_bundle.rows[1]).paths)
            self.assertNotEqual(win.imported.paths, first)
            self.assertIn('row 1, column 2', win.sheet_row.get_subtitle())
            win.on_edit_template()
            win.send_from_design()
            self.assertEqual(len(win.pdf_bundle.rows), count, 'going back to Send keeps the tiled file')
            self.assertEqual(win.r_sheet_page.get_value(), 2)

    def test_tile_design_settings_plan_again_and_save_cut_files(self):
        _win, design, dialog = self.tile_poster()
        before = len(dialog.plan.sheets)
        dialog.size_box.set_selected(dialog.size_names.index('Cameo Pro 24 × 24 in'))
        self.assertEqual((dialog.options.width, dialog.options.height), (609.6, 609.6))
        self.assertLess(len(dialog.plan.sheets), before)
        dialog.registration.set_active(False)
        self.assertIsNone(dialog.plan.marks)
        self.assertTrue(dialog.margin.get_sensitive())
        dialog.width_box.set_value(60)
        dialog.height_box.set_value(60)
        dialog.overlap.set_value(50)   # all of the room on the sheet
        self.assertIsNone(dialog.plan)
        self.assertFalse(dialog.export_button.get_sensitive())
        dialog.size_box.set_selected(0)
        count = len(dialog.plan.sheets)
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(design, 'folder_dialog', side_effect=lambda _title, write, **_: write(Path(folder))):
                dialog.export_button.emit('clicked')
            self.run_until(lambda: 'Saving' not in design.status.get_text())
            self.assertEqual(len(list(Path(folder).glob('*/*.scc-template'))), count)

    def test_matrix_copy_repeats_the_job_and_gives_it_back(self):
        from cutline import matrix_copy
        win = self.make_window()
        self.assertFalse(win.matrix_copy_action.get_enabled(), 'the card layout has nothing to copy')
        self.assertIsNone(win.open_matrix_copy())
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape('Rectangle', 20, 20, 30, 40),))
        win.set_artwork(project.artwork('Cut'), 'part.svg')
        self.assertTrue(win.matrix_copy_action.get_enabled())
        self.assertTrue(win.r_register.get_active())
        win.r_skip.set_text('0')

        dialog = win.open_matrix_copy()
        self.assertTrue(dialog.marks_note.get_visible())
        self.assertFalse(dialog.remove_button.get_visible())
        dialog.columns.set_value(9)
        self.assertFalse(dialog.apply_button.get_sensitive(), 'nine columns run off the sheet')
        dialog.columns.set_value(3)
        dialog.apply_button.emit('clicked')
        self.assertEqual(win.job.blocked, [])
        self.assertEqual(len(win.job.paths), 6)
        self.assertEqual(len(win.imported.paths), 1, 'Edit in Design still opens one')
        self.assertFalse(win.r_register.get_active())
        self.assertIn('3 × 2', win.matrix_copy_button.get_label())

        win.r_register.set_active(True)
        self.assertIn(matrix_copy.REGISTRATION_ERROR, win.job.blocked)
        win.r_register.set_active(False)

        dialog = win.open_matrix_copy()
        dialog.fill.set_active(True)
        self.assertFalse(dialog.columns.get_sensitive())
        dialog.apply_button.emit('clicked')
        self.assertGreater(len(win.job.paths), 6)
        win.open_matrix_copy().remove_button.emit('clicked')
        self.assertEqual(len(win.job.paths), 1)
        self.assertTrue(win.r_register.get_active(), 'the scan it turned off is back on')

        dialog = win.open_matrix_copy()
        dialog.fill.set_active(False)
        dialog.columns.set_value(1)
        dialog.rows.set_value(1)
        dialog.apply_button.emit('clicked')
        self.assertTrue(win.r_register.get_active(), "one copy leaves the scan on")
        self.assertIsNone(win.matrix_copy)

        win.open_matrix_copy().apply_button.emit('clicked')
        self.assertGreater(len(win.job.paths), 1)
        win.set_artwork(project.artwork('Cut'), 'next.svg')
        self.assertIsNone(win.matrix_copy, 'another file is not copied unasked')
        self.assertTrue(win.r_register.get_active())

    def test_nest_job_packs_the_job_and_gives_it_back(self):
        from cutline import nest_job
        win = self.make_window()
        self.assertIsNone(win.open_nest_job())
        project = editor_model.Project(900, 900, tuple(
            editor_model.Shape('Rectangle', 200 * i, 150 * i, 30, 40) for i in range(5)))
        artwork = project.artwork('Cut')
        win.set_artwork(artwork, 'part.svg')
        win.r_sheet.set_selected(sorted(gui.geometry.SHEETS).index('Letter'))
        self.assertTrue(win.r_register.get_active())
        self.assertTrue(win.nest_job_action.get_enabled())
        self.assertIn('workspace.nest-job', [action for _label, _accel, action in
                                             self.menu_entries(win.design.menu_bar.get_menu_model())])
        dialog = win.open_nest_job()
        self.assertTrue(dialog.marks_note.get_visible())
        self.assertFalse(dialog.remove_button.get_visible())
        dialog.margin.set_value(100)
        self.assertFalse(dialog.apply_button.get_sensitive(), 'five do not fit in 16 mm')
        dialog.margin.set_value(6)
        dialog.apply_button.emit('clicked')
        self.assertEqual(win.job.blocked, [])
        self.assertLess(max(y for p in win.job.paths for _, y in p.points), 100)
        self.assertIs(win.imported, artwork, 'Edit in Design still opens the original')
        self.assertFalse(win.r_register.get_active())
        win.r_register.set_active(True)
        self.assertIn(nest_job.REGISTRATION_ERROR, win.job.blocked)
        win.r_register.set_active(False)

        dialog = win.open_matrix_copy()
        dialog.columns.set_value(1)
        dialog.apply_button.emit('clicked')
        self.assertEqual(len(win.job.paths), 10)
        win.open_matrix_copy().remove_button.emit('clicked')
        self.assertEqual(len(win.job.paths), 5)
        win.open_nest_job().remove_button.emit('clicked')
        self.assertIsNone(win.job_nest)
        self.assertTrue(win.r_register.get_active(), 'the scan it turned off is back on')
        win.open_nest_job().apply_button.emit('clicked')
        win.set_artwork(artwork, 'next.svg')
        self.assertIsNone(win.job_nest, 'another file is not nested unasked')
        self.assertTrue(win.r_register.get_active())

    def test_one_copy_a_sheet_gets_the_mark_scan_back(self):
        from cutline import matrix_copy
        win = self.make_window()
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape('Rectangle', 20, 20, 30, 40),))
        win.set_artwork(project.artwork('Cut'), 'part.svg')
        one_a_sheet = matrix_copy.Options(columns=1, rows=1, total=5)
        win.set_matrix_copy(matrix_copy.Options())
        self.assertFalse(win.r_register.get_active())
        win.set_matrix_copy(one_a_sheet)
        self.assertTrue(win.r_register.get_active(), 'each printed sheet is cut where its marks are')
        win.open_nest_job().apply_button.emit('clicked')
        self.assertFalse(win.r_register.get_active())
        win.open_nest_job().remove_button.emit('clicked')
        self.assertIsNotNone(win.matrix_copy)
        self.assertTrue(win.r_register.get_active())

    def test_a_package_without_marks_stays_without_them_after_matrix_copy(self):
        from cutline import twomf
        win = self.make_window()
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape('Rectangle', 20, 20, 30, 40),))
        win.set_artwork(project.artwork('Cut'), 'part.svg')
        win.open_matrix_copy().apply_button.emit('clicked')
        self.assertFalse(win.r_register.get_active())
        material = win.job.preset
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder, 'unmarked.2mf')
            twomf.write(package, None, [material], material.name, project)
            win.open_any_path(package)
        self.assertFalse(win.r_register.get_active(), 'nothing is printed to scan for')
        self.assertFalse(win.job.registration)

    def test_copies_on_several_sheets_wait_for_each_one_to_be_loaded(self):
        from contextlib import nullcontext
        from cutline import cutters, matrix_copy, transport
        win = self.make_window()
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape('Rectangle', 20, 20, 30, 40),))
        win.set_artwork(project.artwork('Cut'), 'part.svg')
        dialog = win.open_matrix_copy()
        self.assertFalse(dialog.show_sheet.get_visible())
        dialog.several.set_active(True)
        dialog.total.set_value(10)   # 2 x 2 on a sheet
        self.assertEqual(dialog.show_sheet.get_model().get_n_items(), 3)
        self.assertEqual(len(dialog.preview.scene.paths), 4)
        dialog.show_sheet.set_selected(2)
        self.assertEqual(len(dialog.preview.scene.paths), 2)
        dialog.apply_button.emit('clicked')
        self.assertTrue(win.copy_sheet.get_visible())
        self.assertEqual((win.copy_sheet.get_selected(), len(win.job.paths)), (0, 4), 'starts at the first')
        win.copy_sheet.set_selected(2)
        self.assertEqual(len(win.job.paths), 2)
        win.copy_sheet.set_selected(0)
        sent, errors = [], []

        def cut(_link, steps, **_options):
            if errors:
                raise errors.pop()
            sent.append(steps)

        def answer():
            win._cut_response(None, 'cut', win.job, win._connection())
            self.run_until(lambda: not win._sending)
            self.run_until(lambda: not gui.GLib.MainContext.default().pending())

        with mock.patch.object(cutters, 'open_link', return_value=nullcontext(None)), \
             mock.patch.object(cutters, 'usb_refusal', return_value=''), \
             mock.patch.object(win, 'wireless_ready', return_value=True), \
             mock.patch.object(transport, 'run_when_ready', side_effect=cut), \
             mock.patch.object(win, 'on_cut') as ask:
            answer()
            self.assertEqual((len(sent), win.job.copies.sheet, ask.call_count), (1, 2, 1), 'asked, and nothing sent yet')
            errors.append(transport.CutCanceled('Cut canceled.'))
            answer()
            self.assertEqual((len(sent), win.job.copies.sheet, ask.call_count), (1, 2, 1), 'still to be cut')
            answer()
            answer()
            self.assertEqual((len(sent), win.job.copies.sheet, ask.call_count), (3, 1, 2), 'the last asks for nothing')
            win.set_matrix_copy(matrix_copy.Options(2, 2))
            win.rebuild()
            self.assertFalse(win.copy_sheet.get_visible())
            answer()
            self.assertEqual((len(sent), ask.call_count), (4, 2))

    def test_open_recent_and_save_selection(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 10, 10, 20, 20), editor_model.Shape('Ellipse', 50, 10, 20, 20))
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        design.saved = design.project
        design.refresh_objects(())
        actions = design.menu_actions
        self.assertFalse(actions.lookup_action('save-selection').get_enabled())
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, 'part.scc-template')
            design.refresh_objects((1,))
            with mock.patch.object(design, 'file_dialog', side_effect=lambda _title, write, **_: write(target)):
                actions.activate_action('save-selection', None)
            self.assertEqual([s.kind for s in editor_model.load_project(target).shapes], ['Ellipse'])
            self.assertIsNone(design.project_path, 'the open design keeps its own name')
            recent = design.recent_menu.get_item_link(0, 'section')
            self.assertEqual(recent.get_item_attribute_value(0, 'label').get_string(), 'part.scc-template')
            actions.activate_action('open-recent', gui.GLib.Variant.new_string(str(target.resolve())))
            self.assertEqual([s.kind for s in design.project.shapes], ['Ellipse'])
            self.assertTrue(actions.lookup_action('clear-recent').get_enabled())
            actions.activate_action('clear-recent', None)
            self.assertEqual(design.recent_menu.get_item_link(0, 'section').get_n_items(), 0)
            self.assertFalse(actions.lookup_action('clear-recent').get_enabled())

    def test_reveal_cutting_mat_lets_the_mat_show_through_the_paper(self):
        import cairo
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.show_mat.set_active(True)
        canvas = design.canvas
        alphas = []
        real = cairo.Context.set_source_rgba

        class Recorder(cairo.Context):
            def set_source_rgba(self, r, g, b, a=1.0):
                if (r, g, b) == (1, 1, 1):
                    alphas.append(a)
                return real(self, r, g, b, a)

        design.reveal_mat.set_value(60)
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 300)
        canvas.draw(canvas, Recorder(surface), 400, 300)
        self.assertIn(0.4, [round(a, 6) for a in alphas])

    def test_orientation_turns_objects_with_the_page_only_when_ticked(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape('Rectangle', 10, 20, 30, 40),))
        design.history = editor_model.History(project)
        design.refresh_objects(())
        design.orientation.set_selected(1)
        self.assertEqual(design.project, replace(project, width=279.4, height=215.9))
        design.orientation.set_selected(0)
        design.rotate_objects.set_active(True)
        design.orientation.set_selected(1)
        self.assertEqual(design.project, editor_model.rotate_page(project, True))
        design.orientation.set_selected(0)
        self.assertEqual(design.project, project)

    def test_ticking_after_the_orientation_change_turns_objects_and_page_setup_remembers_until_reopened(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape('Rectangle', 10, 20, 30, 40),))
        landscape = replace(project, width=279.4, height=215.9)
        design.history = editor_model.History(project)
        design.refresh_objects(())
        design.open_page_setup()
        design.orientation.set_selected(1)
        self.assertEqual(design.project, landscape)
        design.rotate_objects.set_active(True)
        self.assertEqual(design.project, editor_model.rotate_page(project, True))
        design.rotate_objects.set_active(False)
        self.assertEqual(design.project, landscape)
        design.open_page_setup()  # raised again while open: it still remembers the portrait it opened with
        design.rotate_objects.set_active(True)
        self.assertEqual(design.project, editor_model.rotate_page(project, True))
        design.rotate_objects.set_active(False)
        design.open_panel('transform')  # another tab: Page Setup is off view
        self.assertNotIn('page', design.shown_panels())
        design.open_page_setup()  # opened again: the page as it is now is the one to turn from
        design.rotate_objects.set_active(True)
        self.assertEqual(design.project, landscape)

    def test_a_refused_tick_leaves_the_box_unticked(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape('Rectangle', 900, -990, 30, 40),))
        design.history = editor_model.History(project)
        design.refresh_objects(())
        design.open_page_setup()
        design.orientation.set_selected(1)
        design.rotate_objects.set_active(True)
        self.assertEqual(design.project, replace(project, width=279.4, height=215.9))
        self.assertFalse(design.rotate_objects.get_active())

    def test_a_refused_untick_leaves_the_box_ticked(self):
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape('Rectangle', 10, 20, 30, 40),))
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(project)
        design.refresh_objects(())
        design.open_page_setup()
        design.orientation.set_selected(1)
        design.rotate_objects.set_active(True)
        moved = design.project.shapes[0]
        design.history.commit(replace(design.project, shapes=(replace(moved, y=1000),)))
        design.rotate_objects.set_active(False)
        self.assertEqual(design.project.shapes[0].rotation, 90)
        self.assertTrue(design.rotate_objects.get_active())

    def test_a_refused_turn_keeps_showing_the_page_orientation(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape('Rectangle', 900, -990, 30, 40),))
        design.history = editor_model.History(project)
        design.refresh_objects(())
        design.rotate_objects.set_active(True)
        design.orientation.set_selected(1)
        self.assertEqual(design.project, project)
        self.assertEqual(design.orientation.get_selected(), 0)

    def test_library_saves_searches_inserts_and_recycles(self):
        from cutline import library
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 10, 10, 20, 20), editor_model.Shape('Ellipse', 50, 10, 20, 20))
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        design.refresh_objects((1,))
        design.menu_actions.activate_action('library', None)
        dialog = design.library_dialog
        self.assertIn('Library is empty', dialog.empty.get_text())
        dialog.save_button.emit('clicked')
        dialog.name_entry.set_text('Round tag')
        dialog.tags_entry.set_text('gift, circle')
        dialog.name_alert.emit('response::save', 'save')
        self.assertEqual(len(dialog.shown), 1)
        self.assertEqual(dialog.shown[0].tags, ('gift', 'circle'))
        dialog.search.set_text('circle')
        dialog.refresh()
        self.assertEqual(len(dialog.shown), 1, 'tags are searched')
        dialog.search.set_text('square')
        dialog.refresh()
        self.assertIn('No designs match', dialog.empty.get_text())
        dialog.search.set_text('round')
        dialog.refresh()
        dialog.entries.select_row(dialog.entries.get_row_at_index(0))
        dialog.insert_button.emit('clicked')
        self.assertEqual([s.kind for s in design.project.shapes], ['Rectangle', 'Ellipse', 'Ellipse'])
        dialog.entries.select_row(dialog.entries.get_row_at_index(0))
        dialog.delete_button.emit('clicked')
        self.assertEqual(dialog.shown, [])
        dialog.recycled.set_active(True)
        self.assertEqual(len(dialog.shown), 1)
        dialog.entries.select_row(dialog.entries.get_row_at_index(0))
        dialog.restore_button.emit('clicked')
        self.assertEqual([e.name for e in library.list_entries()], ['Round tag'])

    def test_basic_shapes_menu_places_each_shape(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        before = len(design.project.shapes)
        design.menu_actions.activate_action('shape-heart', None)
        self.assertEqual(len(design.project.shapes), before + 1)
        self.assertEqual(design.project.shapes[-1].name, 'Heart')
        self.assertEqual(design.selected_indices(), (before,))

    def test_nesting_panel_packs_the_selection(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = tuple(editor_model.Shape('Rectangle', 300 + 5 * i, 300, 30, 20) for i in range(3))
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        design.refresh_objects(())
        self.assertFalse(design.nest_button.get_sensitive())
        design.refresh_objects((0, 1, 2))
        design.nest_button.emit('clicked')
        for shape in design.project.shapes:
            box = editor_model.bounds((shape,))
            self.assertTrue(0 <= box.x and box.x + box.w <= 215.9, box)
        self.assertIn('Nested 3 object(s)', design.notice_label.get_text())

    def test_text_dialog_sets_studio_text_style(self):
        from cutline import design_text
        try:
            families = design_text.installed_families()
        except ValueError:
            families = ()
        if 'DejaVu Sans' not in families:
            self.skipTest('test font DejaVu Sans is not installed')
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        text = design_text.shape(editor_model.TextSpec('Hi there', 'DejaVu Sans', 10), 10, 10, None)
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, (text,)))
        design.refresh_objects((0,))
        design.text_dialog()
        parts = design.text_dialog_parts
        parts['bold'].set_active(True)
        parts['italic'].set_active(True)
        parts['underline'].set_active(True)
        parts['align'].set_selected(1)
        parts['char_spacing'].set_value(150)
        parts['line_spacing'].set_value(120)
        parts['wrap'].set_value(30)
        parts['apply'].emit('clicked')
        spec = design.project.shapes[0].text
        self.assertEqual((spec.bold, spec.italic, spec.underline, spec.align), (True, True, True, 'center'))
        self.assertEqual((spec.char_spacing, spec.line_spacing, spec.wrap_mm), (150, 120, 30))
        self.assertEqual(spec.value, 'Hi there')

    def test_letters_selected_in_the_text_dialog_are_styled_on_their_own(self):
        from cutline import design_text, text_runs
        if 'DejaVu Sans' not in design_text.installed_families():
            self.skipTest('test font DejaVu Sans is not installed')
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        text = design_text.shape(editor_model.TextSpec('Hi you', 'DejaVu Sans', 10), 10, 10, None)
        design.commit((text,), (0,))

        def bold():
            spec = design.project.shapes[0].text
            return ''.join(c for c, style in zip(spec.value, text_runs.letters(spec)) if style[2])

        design.text_dialog()
        parts = design.text_dialog_parts
        buffer = parts['value'].get_buffer()

        def select(start, end):
            buffer.select_range(buffer.get_iter_at_offset(start), buffer.get_iter_at_offset(end))

        select(3, 6)
        parts['bold'].set_active(True)
        select(0, 2)
        self.assertFalse(parts['bold'].get_active(), 'the controls show the selected letters')
        buffer.place_cursor(buffer.get_end_iter())
        buffer.insert_at_cursor('r')
        parts['char_spacing'].set_value(120)
        parts['apply'].emit('clicked')
        self.assertEqual((bold(), design.project.shapes[0].text.char_spacing), ('your', 120))
        self.assertEqual(design.project.shapes[0].text.size_mm, 10)
        design.text_italic.set_active(True)
        self.assertEqual(bold(), 'your', "a change to the whole text keeps the letters' styles")

    def test_locked_text_refuses_the_text_panel_and_the_path_commands(self):
        from cutline import design_text

        family = design_text.installed_families()[0]
        text = replace(design_text.shape(editor_model.TextSpec("Hi", family, 10), 30, 30), locked=True)
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.commit((text,), (0,))
        before = design.project
        design.text_bold.set_active(True)
        self.assertEqual(design.project, before)
        self.assertEqual(design.notice_label.get_text(), editor_model.LOCKED_MESSAGE)
        self.assertFalse(design.text_bold.get_active(), "the panel shows the text as it is")
        with mock.patch.object(design_text, "release_path") as release:
            design.release_text_path()
        release.assert_not_called()

    def test_send_preview_draws_the_mark_arms_with_flat_ends_as_printed(self):
        import cairo

        win = self.make_window()
        preview = win.preview
        job_ = preview.job
        self.assertTrue(job_.registration)
        image = cairo.ImageSurface(cairo.FORMAT_RGB24, 3200, 2400)
        cr = cairo.Context(image)
        preview.draw_sheet(cr, 3200, 2400)   # leaves the sheet's millimetres as the user space
        image.flush()
        data, stride = image.get_data(), image.get_stride()

        def dark(x_mm, y_mm):
            x, y = (round(value) for value in cr.user_to_device(x_mm, y_mm))
            blue, green, red = data[y * stride + x * 4:y * stride + x * 4 + 3]
            return max(red, green, blue) < 90

        marks = job_.marks
        step = marks.thickness_mm * 0.3   # inside a round cap (half a line), past a flat end
        for ell in marks.ells:
            for x1, y1, x2, y2 in ell.arms():
                # The arm's free end: the one away from the corner, where the other arm does not cross.
                if math.hypot(x1 - ell.corner_x, y1 - ell.corner_y) > math.hypot(x2 - ell.corner_x, y2 - ell.corner_y):
                    x1, y1, x2, y2 = x2, y2, x1, y1
                length = math.hypot(x2 - x1, y2 - y1)
                ux, uy = (x2 - x1) / length, (y2 - y1) / length
                with self.subTest(arm=(x1, y1, x2, y2)):
                    self.assertTrue(dark(x2 - ux * step, y2 - uy * step), 'the arm is drawn up to its end')
                    self.assertFalse(dark(x2 + ux * step, y2 + uy * step), 'and stops there: no cap past it')

    def test_text_can_be_set_on_a_path_and_released(self):
        from cutline import design_text
        try:
            families = design_text.installed_families()
        except ValueError:
            families = ()
        if 'DejaVu Sans' not in families:
            self.skipTest('test font DejaVu Sans is not installed')
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        text = design_text.shape(editor_model.TextSpec('Hi', 'DejaVu Sans', 10), 10, 10, None)
        guide = editor_model.Shape('Line', 10, 50, 100, 0)
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, (guide, text)))
        actions = design.menu_actions
        design.refresh_objects((1,))
        self.assertFalse(actions.lookup_action('text-to-path').get_enabled())
        design.refresh_objects((0, 1))
        self.assertTrue(actions.lookup_action('text-to-path').get_enabled())
        actions.activate_action('text-to-path', None)
        design.text_path_dialog.emit('response::apply', 'apply')
        self.assertTrue(design.project.shapes[1].text.path)
        self.assertEqual(design.project.shapes[0].action, 'None')
        self.assertTrue(actions.lookup_action('release-path').get_enabled())
        actions.activate_action('release-path', None)
        self.assertEqual(design.project.shapes[1].text.path, ())

    def test_select_stretches_from_a_side_and_drags_the_corner_radius(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        card = editor_model.Shape('Rounded rectangle', 20, 20, 60, 80, radius=3)
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, (card,)))
        design.refresh_objects((0,))
        from gi.repository import Gdk
        gesture = mock.Mock()
        gesture.get_current_event_state.return_value = Gdk.ModifierType(0)
        # Select has every handle, as in Studio and Qt.
        self.assertEqual(design.active_tool, 'Select')
        with mock.patch.object(design.canvas, 'viewport', return_value=(0, 0, 1)):
            # The right side's handle: width doubles, height stays.
            design.drag_begin(gesture, 80, 60)
            self.assertEqual(design.drag.mode, 'stretch')
            design.drag_end(gesture, 60, 0)
            self.assertAlmostEqual(design.project.shapes[0].width, 120, places=3)
            self.assertAlmostEqual(design.project.shapes[0].height, 80, places=3)
            design.change_history(design.history.undo)
            design.refresh_objects((0,))
            # The red radius point sits 3 mm in from the top-left corner.
            design.drag_begin(gesture, 23, 20)
            self.assertEqual(design.drag.mode, 'radius')
            design.drag_end(gesture, 5, 0)
            self.assertEqual(design.project.shapes[0].radius, 8)

    def test_the_text_box_handle_sets_where_lines_wrap(self):
        from cutline import design_text, text_box
        if 'DejaVu Sans' not in design_text.installed_families():
            self.skipTest('test font DejaVu Sans is not installed')
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        text = design_text.shape(editor_model.TextSpec('one two three', 'DejaVu Sans', 10), 60, 60)
        design.commit((text,), (0,))
        from gi.repository import Gdk
        gesture = mock.Mock()
        gesture.get_current_event_state.return_value = Gdk.ModifierType(0)
        with mock.patch.object(design.canvas, 'viewport', return_value=(0, 0, 1)):
            x, y = text_box.wrap_handle(design.project.shapes, (0,), 1).point
            design.drag_begin(gesture, x, y)
            self.assertEqual(design.drag.mode, 'wrap')
            design.drag_end(gesture, -40, 0)
        wrapped = design.project.shapes[0]
        self.assertAlmostEqual(wrapped.text.wrap_mm, text.width - 40, delta=2)
        self.assertGreater(wrapped.height, text.height * 1.5)
        self.assertAlmostEqual(design.text_wrap.get_value(), wrapped.text.wrap_mm)

    def test_offset_panel_offers_internal_offset_and_round_corners(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 30, 40, 20, 10), editor_model.Shape('Line', 0, 0, 10, 0))
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        design.refresh_objects((0, 1))
        design.offset_selection()
        self.assertIn('offset', design.shown_panels())
        design.offset_internal_button.emit('clicked')
        self.assertEqual(len(design.project.shapes), 3)
        self.assertEqual(editor_model.bounds(design.project.shapes[2:]), editor_model.geometry.Rect(31, 41, 18, 8))
        self.assertEqual(design.selected_indices(), (2,))

        design.refresh_objects((0,))
        design.offset_selection()
        _amount, corners = design.offset_fields
        corners.set_selected(1)
        design.offset_apply_button.emit('clicked')
        rounded = design.project.shapes[3]
        self.assertEqual(editor_model.bounds((rounded,)), editor_model.geometry.Rect(29, 39, 22, 12))
        self.assertGreater(sum(len(path.points) for path in rounded.paths()), 8, 'round corners add points')

        design.refresh_objects((1,))
        design.offset_selection()
        design.offset_apply_button.emit('clicked')
        self.assertEqual(len(design.project.shapes), 4)
        self.assertIn('closed shape', design.notice_label.get_text())

    def test_offset_replicate_and_nest_preview_the_result_until_applied(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 30, 40, 20, 10), editor_model.Shape('Ellipse', 80, 40, 20, 20))
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        design.refresh_objects((0,))
        self.assertEqual(design.preview(), (), 'no operation tab open, no preview')

        design.offset_selection()
        amount, corners = design.offset_fields
        first = design.preview()
        self.assertEqual(editor_model.bounds(first), editor_model.geometry.Rect(29, 39, 22, 12))
        amount.set_value(3)
        self.assertEqual(editor_model.bounds(design.preview()), editor_model.geometry.Rect(27, 37, 26, 16))
        self.assertEqual(design.project.shapes, shapes, 'a preview never enters the design')
        design.offset_preview.set_active(False)
        self.assertEqual(design.preview(), ())
        design.offset_preview.set_active(True)
        design.offset_apply_button.emit('clicked')
        self.assertEqual(len(design.project.shapes), 3)
        self.assertEqual(design.preview(), (), 'no preview right after Apply')
        amount.set_value(1)
        self.assertTrue(design.preview(), 'a change shows it again')
        design.open_panel('grid')
        self.assertEqual(design.preview(), (), 'the panel left view')

        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        design.refresh_objects((0,))
        design.open_panel('replicate')
        design.replicate_method.set_selected(design.replicate_methods.index('grid'))
        self.assertEqual(len(design.preview()), 3, 'a 2 × 2 grid adds three copies')
        design.columns.set_value(3)
        self.assertEqual(len(design.preview()), 5)
        design.replicate_button.emit('clicked')
        self.assertEqual(len(design.project.shapes), 2 + 5)
        self.assertEqual(design.preview(), (), 'no preview right after Apply')
        design.rows.set_value(1)
        self.assertEqual(len(design.preview()), 2 * len(design.selected_indices()), 'a change shows it again')
        design.open_panel('transform')   # another tab: Replicate is off view

        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        design.refresh_objects((0, 1))
        design.open_panel('nesting')
        moved = design.preview()
        self.assertTrue(moved)
        design.nest_button.emit('clicked')
        self.assertTrue(all(shape in design.project.shapes for shape in moved), 'Nest placed what it previewed')
        design.open_panel('transform')   # another tab: Nest is off view

    def test_warp_applies_what_it_previewed_as_one_undo_step(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 30, 40, 60, 10), editor_model.Shape('Ellipse', 100, 40, 20, 20))
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        design.refresh_objects((0, 1))
        design.open_panel('warp')
        first = design.preview()
        self.assertEqual(len(first), 2)
        design.warp_style.set_selected(5)
        design.warp_amount.set_value(-80)
        moved = design.preview()
        self.assertNotEqual(moved, first)
        self.assertEqual(design.project.shapes, shapes, 'a preview never enters the design')
        design.warp_button.emit('clicked')
        self.assertEqual(design.project.shapes, moved)
        self.assertEqual(design.preview(), (), 'no preview right after Apply')
        design.history.undo()
        self.assertEqual(design.project.shapes, shapes)

    def test_rhinestones_apply_what_they_previewed_as_one_undo_step(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 30, 40, 60, 40),)
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        design.refresh_objects(())
        design.open_panel('rhinestone')
        self.assertFalse(design.stone_button.get_sensitive())
        design.refresh_objects((0,))
        self.assertTrue(design.stone_button.get_sensitive())
        first = design.preview()
        self.assertTrue(first)
        design.stone_size.set_selected(4)
        self.assertEqual(design.stone_hole.get_value(), 4.5, 'the hole follows the stone size')
        design.stone_place.set_selected(1)
        shown = design.preview()
        self.assertNotEqual(shown, first)
        self.assertEqual(design.project.shapes, shapes, 'a preview never enters the design')
        design.stone_button.emit('clicked')
        self.assertEqual(design.project.shapes, shown)
        self.assertEqual(design.preview(), (), 'no preview right after Add Stones')
        self.assertIn(f'{len(shown[1].contours)} SS16', design.stone_summary.get_label())
        design.history.undo()
        self.assertEqual(design.project.shapes, shapes)

    def test_single_stones_are_placed_and_removed_by_clicking(self):
        from gi.repository import Gdk

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 30, 40, 60, 40),)
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        design.refresh_objects((0,))
        design.open_panel('rhinestone')
        design.stone_single.set_active(True)
        self.assertFalse(design.stone_button.get_sensitive())
        self.assertEqual(design.preview(), ())
        gesture = mock.Mock()
        gesture.get_current_event_state.return_value = Gdk.ModifierType(0)
        with mock.patch.object(design.canvas, 'viewport', return_value=(0, 0, 2)):
            def click(x, y, presses=1):
                design.pick_polygon_point(gesture, presses, 2*x, 2*y)
                design.drag_begin(gesture, 2*x, 2*y)
                self.assertIsNone(design.drag)

            click(60, 60)
            click(100, 60)
            self.assertEqual(design.selected_indices(), (0,))
            self.assertEqual(design.project.shapes[0], shapes[0])
            self.assertEqual(len(design.project.shapes[1].contours), 2)
            click(103, 60)
            self.assertEqual(len(design.project.shapes[1].contours), 2, 'too close')
            click(100, 60, presses=2)
            self.assertEqual(len(design.project.shapes[1].contours), 2, 'a double-click counts once')
            click(100, 60)
            self.assertEqual(len(design.project.shapes[1].contours), 1)
            self.assertTrue(design.canvas_key(None, Gdk.KEY_Escape, 0, 0))
        self.assertFalse(design.stone_single.get_active())
        self.assertTrue(design.stone_button.get_sensitive())
        for leave in (lambda: design.open_panel('offset'),
                      lambda: design.tool.set_selected(design.tools.index('Rectangle'))):
            design.open_panel('rhinestone')
            design.stone_single.set_active(True)
            leave()
            self.assertFalse(design.stone_single.get_active())

    def test_own_stones_and_patterns_in_the_rhinestones_panel(self):
        from cutline import rhinestone

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 30, 40, 60, 40),)
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        design.refresh_objects((0,))
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(gui.config, 'CONFIG_DIR', Path(folder)):
            design.open_panel('rhinestone')
            self.assertFalse(design.stone_delete.get_sensitive(), 'standard sizes stay')
            design.stone_new.emit('clicked')
            dialog = design.stone_dialog
            self.assertFalse(dialog.get_response_enabled('save'))
            dialog.name.set_text('Pearl')
            dialog.stone.set_value(4)
            self.assertEqual(dialog.hole.get_value(), 4.5)
            self.assertTrue(dialog.get_response_enabled('save'))
            dialog.emit('response::save', 'save')
            self.assertEqual(rhinestone.saved_stones(), {'Pearl': (4.0, 4.5)})
            design.stone_pattern_add.emit('clicked')
            design.stone_size.set_selected(0)
            design.stone_pattern_add.emit('clicked')
            self.assertIn('Pearl, SS6', design.stone_pattern_label.get_label())
            shown = design.preview()
            design.stone_button.emit('clicked')
            self.assertEqual(design.project.shapes, shown)
            self.assertEqual([shape.name for shape in shown[1:]], ['Pearl rhinestones', 'SS6 rhinestones'])
            design.stone_pattern_clear.emit('clicked')
            self.assertEqual(design.stone_pattern, ())
            design.stone_size.set_selected(design.stone_names.index('Pearl'))
            design.stone_delete.emit('clicked')
            self.assertEqual(rhinestone.saved_stones(), {})
            self.assertEqual(design.stone_hole.get_value(), 3.3)

    def test_emboss_applies_what_it_previewed_and_mirroring_is_undoable(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 30, 40, 60, 40),)
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        design.refresh_objects(())
        design.open_panel('emboss')
        self.assertFalse(design.emboss_button.get_sensitive())
        design.refresh_objects((0,))
        self.assertTrue(design.preview())
        design.emboss_score.set_active(True)
        design.emboss_passes.set_value(2)
        design.emboss_pattern.set_selected(4)
        self.assertFalse(design.emboss_angle.get_parent().get_visible())
        self.assertTrue(design.emboss_passes.get_parent().get_visible())
        shown = design.preview()
        self.assertEqual(design.project.shapes, shapes, 'a preview never enters the design')
        design.emboss_button.emit('clicked')
        self.assertEqual(design.project.shapes, shown)
        self.assertEqual([shape.holder for shape in shown], [1, 2, 2])
        design.change_history(design.history.undo)
        self.assertEqual(design.project.shapes, shapes)
        design.emboss_mirror.set_active(True)
        self.assertTrue(design.project.mirrored)
        design.change_history(design.history.undo)
        self.assertFalse(design.project.mirrored)
        self.assertFalse(design.emboss_mirror.get_active())
        # The panel is up to date when its tab is chosen by hand, and after Send had the dock.
        design.refresh_objects((0,))
        self.assertTrue(design.emboss_button.get_sensitive())
        design.dock_tabs.select('page')
        design.refresh_objects(())
        design.dock_tabs.select('emboss')
        self.assertFalse(design.emboss_button.get_sensitive())
        design.show_send()
        design.refresh_objects((0,))
        design.show_send(False)
        self.assertTrue(design.emboss_button.get_sensitive())

    def test_undo_and_redo_follow_shift_whatever_caps_lock_does(self):
        from gi.repository import Gdk
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        before = design.project.shapes
        design.commit(before + (editor_model.Shape('Rectangle', 20, 20, 30, 30),), (len(before),))
        after = design.project.shapes
        ctrl, shift = Gdk.ModifierType.CONTROL_MASK, Gdk.ModifierType.SHIFT_MASK
        for undo_key in (Gdk.KEY_z, Gdk.KEY_Z):     # Caps Lock gives Z with no Shift
            with self.subTest(key=undo_key):
                self.assertTrue(design.canvas_key(None, undo_key, 0, ctrl))
                self.assertEqual(design.project.shapes, before)
                self.assertTrue(design.canvas_key(None, undo_key, 0, ctrl | shift))
                self.assertEqual(design.project.shapes, after)

    def test_path_operations_join_the_toolbar_for_two_or_more_shapes(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 30, 40, 20, 10), editor_model.Shape('Rectangle', 40, 40, 20, 10))
        design.history = editor_model.History(editor_model.Project(215.9, 279.4, shapes))
        for selection, shown in (((), False), ((0,), False), ((0, 1), True)):
            with self.subTest(selection=selection):
                design.refresh_objects(selection)
                self.assertEqual(design.path_tools.get_visible(), shown)
        design.path_buttons['Weld'].emit('clicked')
        self.assertEqual(len(design.project.shapes), 1)

    @staticmethod
    def descendants(widget):
        yield widget
        child = widget.get_first_child()
        while child is not None:
            yield from TestDesignWorkspace.descendants(child)
            child = child.get_next_sibling()

    def test_files_dropped_on_the_canvas_are_imported_placed_skipped_or_refused(self):
        from gi.repository import Gdk, Gio, Gtk

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(215.9, 279.4))
        design.saved = design.project
        design.refresh_objects()
        targets = [c for c in design.canvas.observe_controllers() if isinstance(c, Gtk.DropTarget)]
        self.assertEqual([target.get_gtypes() for target in targets], [[Gdk.FileList.__gtype__]])
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch('cutline.editor.GLib.idle_add', side_effect=lambda callback: callback()):
            svg, image, note = Path(folder, 'art.svg'), Path(folder, 'sticker.png'), Path(folder, 'notes.txt')
            svg.write_text(DROP_SVG)
            make_image(image)
            note.write_text('not artwork')
            files = Gdk.FileList.new_from_list([Gio.File.new_for_path(str(path)) for path in (svg, image, note)])
            self.assertTrue(design.files_dropped(targets[0], files, 0, 0))
            kinds = [shape.kind for shape in design.project.shapes]
            self.assertEqual(len(kinds), 2)
            self.assertEqual(kinds[-1], 'Sticker')
            self.assertIn('notes.txt', design.notice_label.get_text())

            project = Path(folder, 'saved.scc-template')
            editor_model.save_project(project, editor_model.Project(200, 150, (editor_model.Shape('Ellipse', 10, 10, 20, 20),)))
            before = design.project
            design.open_dropped([project, svg])
            self.assertIs(design.project, before)
            self.assertIn('on its own', design.notice_label.get_text())
            design.saved = design.project
            design.open_dropped([project])
        self.assertEqual((design.project.width, design.project.height), (200, 150))
        self.assertEqual([shape.kind for shape in design.project.shapes], ['Ellipse'])

    def test_file_menu_places_an_image(self):
        """File ▸ Place Image… (Illustrator's Place; Image ▸ Place Image… before the Craft menus) is the only
        button-style way to place an image since the unused button went (#22)."""
        from cutline import editor_model

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(215.9, 279.4))
        design.refresh_objects()

        def entries(menu):
            for i in range(menu.get_n_items()):
                label = menu.get_item_attribute_value(i, 'label', None)
                yield (label.get_string() if label else None), menu, i

        # The entry a person clicks, found in the menu bar's own model, then the action it names.
        image_menu = next(m.get_item_link(i, 'submenu') for label, m, i in entries(design.menu_bar.get_menu_model())
                          if label == '_File')
        action = next(m.get_item_attribute_value(i, 'action', None).get_string() for label, m, i in entries(image_menu)
                      if label == 'Place Image…')
        self.assertTrue(action.startswith('design.'))
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / 'sticker.png'
            make_image(image)
            with mock.patch.object(design, 'file_dialog', side_effect=lambda _title, opened, **_: opened(image)) as dialog:
                # By its full name from the menu bar, as a click resolves it: through the group the editor inserts.
                self.assertTrue(design.menu_bar.activate_action(action, None))
        dialog.assert_called_once()
        shape, = design.project.shapes
        self.assertEqual((shape.kind, shape.sticker.name), ('Sticker', 'sticker.png'))

    def test_a_design_layers_settings_fill_sends_rows_and_reach_the_cut(self):
        from cutline import actions, editor_model

        win = self.make_window()
        win.on_edit_template()
        shapes = (editor_model.Shape('Rectangle', 20, 20, 30, 30, layer='Kiss'),
                  editor_model.Shape('Ellipse', 80, 20, 30, 30, layer='Die'))
        layers = (editor_model.Layer('Die', material='Cardstock', holder=2, overrides=(('force', 7),)),
                  editor_model.Layer('Kiss', material='Lost material'))
        win.review_design(editor_model.Project(279.4, 215.9, shapes, layers=layers), 'Cut')
        win._refresh_send_groups()
        self.assertEqual(win._active_send_mode(), 'layer')
        self.assertEqual(win._group_assignments(), (
            actions.Assignment('Die', 'Cardstock', 2, (('force', 7),)),),
            'a layer whose material is not saved here is not sent with other settings')
        rows = {key: (row, preset) for key, row, _enabled, preset, *_ in win._send_rows}
        self.assertEqual(rows['Die'][0].get_subtitle(), '1 path · Layer sets force 7')
        self.assertEqual(rows['Kiss'][0].get_subtitle(), '1 path · Material "Lost material" is not saved. Choose a material.')
        with mock.patch.object(gui.send_sections, 'cut_summary', return_value=('', False)) as summary:
            win.refresh_section_summaries()
        self.assertEqual(summary.call_args.kwargs['missing'], 1, 'the collapsed summary says a group is waiting')
        # Choosing a saved material clears the note and the warning; the group is then the user's to send.
        rows['Kiss'][1].set_selected(2)
        self.assertEqual(rows['Kiss'][0].get_subtitle(), '1 path')
        with mock.patch.object(gui.send_sections, 'cut_summary', return_value=('', False)) as summary:
            win.refresh_section_summaries()
        self.assertEqual(summary.call_args.kwargs['missing'], 0)

    def test_a_hidden_or_locked_layer_takes_no_objects_and_locks_reorder_and_group(self):
        from cutline import editor_model

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        layers = (editor_model.Layer('Kiss', visible=False), editor_model.Layer('Die', locked=True))
        design.history = editor_model.History(editor_model.Project(279.4, 215.9, (
            editor_model.Shape('Rectangle', 20, 20, 30, 30, layer='Die'),
            editor_model.Shape('Rectangle', 80, 20, 30, 30)), layers=layers))
        design.refresh_objects()
        design.current_layer = 'Kiss'
        with mock.patch.object(design, 'show_message') as message:
            design.add_shape(None)
        self.assertEqual(design.project.shapes[-1].layer, '', 'a new object does not vanish onto a hidden layer')
        self.assertIn('Kiss is hidden', message.call_args.args[0])
        design.set_selection((1,))
        design.current_layer = 'Die'
        with mock.patch.object(design, 'show_message') as message:
            design.move_selection_to_layer()
        self.assertEqual(design.project.shapes[1].layer, '', 'nothing moves onto a locked layer')
        self.assertIn('Die is locked', message.call_args.args[0])
        before = design.project.shapes
        design.set_selection((0,))
        self.assertEqual(tuple(design.selected_indices()), (0,))
        design.reorder(1)
        design.group_selected()
        self.assertEqual(design.project.shapes, before, "a locked layer's objects keep their order and grouping")

    def test_properties_layer_picker_moves_the_selection_and_refuses_a_locked_layer(self):
        from cutline import editor_model

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        layers = (editor_model.Layer('Kiss'), editor_model.Layer('Open'), editor_model.Layer('Die', locked=True))
        design.history = editor_model.History(editor_model.Project(279.4, 215.9, (
            editor_model.Shape('Rectangle', 20, 20, 30, 30, layer='Kiss'),
            editor_model.Shape('Rectangle', 80, 20, 30, 30)), layers=layers))
        design.refresh_objects()
        design.set_selection((1,))
        self.assertEqual(design.object_layers[design.object_layer.get_selected()], 'Kiss',
                         'an object naming no layer is on the first')
        self.assertNotIn('', design.object_layers, "every object is on a layer: there is no 'No layer'")
        design.set_selection((0,))
        self.assertEqual(design.object_layers[design.object_layer.get_selected()], 'Kiss')
        design.object_layer.set_selected(design.object_layers.index('Open'))
        self.assertEqual(design.project.shapes[0].layer, 'Open')
        design.set_selection((0,))
        with mock.patch.object(design, 'show_message') as message:
            design.object_layer.set_selected(design.object_layers.index('Die'))
        self.assertEqual(design.project.shapes[0].layer, 'Open', 'nothing goes onto a locked layer')
        self.assertIn('Die is locked', message.call_args.args[0])

    def test_layers_panel_nests_objects_and_drags_them_between_layers(self):
        from cutline import editor_model

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(
            215.9, 279.4, (editor_model.Shape('Rectangle', 20, 20, 30, 30), editor_model.Shape('Ellipse', 80, 20, 30, 30))))
        design.refresh_objects()

        def list_rows():
            found, index = [], 0
            while (row := design.objects.get_row_at_index(index)) is not None:
                found.append(row)
                index += 1
            return found

        def rows():
            return [row._object_entry[:2] for row in list_rows()]

        self.assertEqual(rows(), [('layer', 'Layer 1'), ('shape', 0), ('shape', 1)],
                         'every object sits in a layer, and Layer 1 is there from the start')
        design.new_layer_button.emit('clicked')
        self.assertEqual(design.current_layer, 'Layer 2', 'a new layer goes on top and becomes the current one')
        self.assertEqual([key for kind, key in rows() if kind == 'layer'], ['Layer 2', 'Layer 1'])
        design.set_selection((1,))
        self.assertTrue(design.drop_on_layer('Layer 2', 1))   # the ellipse dropped on Layer 2's row
        ellipse = next(i for i, shape in enumerate(design.project.shapes) if shape.kind == 'Ellipse')
        self.assertEqual(design.project.shapes[ellipse].layer, 'Layer 2')
        self.assertEqual(rows()[:2], [('layer', 'Layer 2'), ('shape', ellipse)])
        rectangle_row = next(row for row in list_rows() if row._object_entry[0] == 'shape'
                             and design.project.shapes[row._object_entry[1]].kind == 'Rectangle')
        self.assertTrue(design.drop_objects(rectangle_row.get_child(), ellipse, 1))   # dragged among Layer 1's objects
        self.assertEqual({shape.layer for shape in design.project.shapes}, {'Layer 1'})
        self.assertTrue(design.drop_on_layer('Layer 2', 'Layer 1'))   # Layer 1 dragged onto Layer 2's place
        self.assertEqual([layer.name for layer in design.project.layers], ['Layer 1', 'Layer 2'])
        self.assertFalse(design.layer_details.get_visible())
        design.open_layer_options('Layer 2')   # what a double-click on the row does
        self.assertTrue(design.layer_details.get_visible())
        self.assertEqual(design.layer_details.get_title(), 'Layer Options: Layer 2')
        design.layer_details.set_visible(False)

    def test_layer_options_eye_and_delete_work_on_the_layer_not_its_objects(self):
        from cutline import editor_model

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(
            215.9, 279.4, (editor_model.Shape('Rectangle', 20, 20, 30, 30),)))
        design.refresh_objects()
        design.open_layer_options('Layer 1')
        design.layer_material.set_selected(design.layer_materials.index('Cardstock'))
        use, value = design.layer_overrides['force']
        use.set_active(True)
        value.set_value(7)
        layer, = design.project.layers
        self.assertEqual((layer.material, layer.overrides), ('Cardstock', (('force', 7),)))
        layer_row = design.objects.get_row_at_index(0).get_child()
        summary = layer_row.get_last_child().get_prev_sibling().get_label()
        self.assertEqual(summary, 'Cardstock · force 7')
        design.layer_cut_edge.set_active(True)
        design.layer_pause.set_active(True)
        layer, = design.project.layers
        self.assertEqual((layer.cut_edge, layer.pause_after), (True, True))
        design.layer_cut_edge.set_active(False)
        design.layer_pause.set_active(False)

        design.add_shape(None)
        self.assertEqual(design.project.shapes[-1].layer, 'Layer 1', 'a new object goes on the current layer')
        design.set_object_visibility(0, False)
        eye = design.objects.get_row_at_index(0).get_child().get_first_child().get_next_sibling()
        eye.set_active(False)
        self.assertEqual([shape.visible for shape in design.project.shapes], [False, True],
                         "hiding the layer leaves each object's own eye as it was")
        self.assertEqual(design.project.artwork().paths, (), 'a hidden layer sends nothing')
        self.assertIn('Layer hidden', design.objects.get_row_at_index(2).get_child().get_tooltip_text())
        eye = design.objects.get_row_at_index(0).get_child().get_first_child().get_next_sibling()
        eye.set_active(True)
        self.assertEqual([shape.visible for shape in design.project.shapes], [False, True])
        design.layer_lock.set_active(True)
        self.assertFalse(design.project.shapes[1].locked)
        self.assertTrue(design.refuse_locked((1,)), 'a locked layer refuses edits to its objects')
        design.layer_lock.set_active(False)
        design.layer_name.set_text('Kiss')
        design.layer_name.emit('activate')
        self.assertEqual({shape.layer for shape in design.project.shapes}, {'Kiss'})
        design.delete_layer()
        self.assertEqual(len(design.project.shapes), 2, 'the last layer stays')
        design.change_layers(design.new_layer)
        design.set_current_layer('Kiss')
        design.delete_layer()
        self.assertEqual(design.project.shapes, (), 'deleting a layer deletes its objects, as Illustrator does')
        design.change_history(design.history.undo)
        self.assertEqual(len(design.project.shapes), 2, 'Undo brings them back')
        design.layer_details.set_visible(False)

    def test_deleting_a_layer_keeps_the_objects_selected_on_another(self):
        from cutline import editor_model

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(279.4, 215.9, tuple(
            editor_model.Shape('Rectangle', 20 + 30 * i, 20, 20, 20, layer=name)
            for i, name in enumerate(('A', 'A', 'B', 'B'))), layers=(editor_model.Layer('A'), editor_model.Layer('B'))))
        design.refresh_objects()
        design.set_selection((2, 3))
        design.set_current_layer('A')
        design.delete_layer()
        self.assertEqual([shape.layer for shape in design.project.shapes], ['B', 'B'])
        self.assertEqual(tuple(design.selected_indices()), (0, 1))

    def test_layers_are_color_coded_and_their_objects_indent_under_them(self):
        from cutline import editor_model

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(
            215.9, 279.4, (editor_model.Shape('Rectangle', 20, 20, 30, 30),)))
        design.refresh_objects()

        def parts(index):   # color stripe, eye, lock, disclosure slot, icon, ...
            child, found = design.objects.get_row_at_index(index).get_child().get_first_child(), []
            while child is not None:
                found.append(child)
                child = child.get_next_sibling()
            return found
        layer, shape = parts(0), parts(1)
        self.assertEqual([type(part).__name__ for part in layer[:4]], [type(part).__name__ for part in shape[:4]],
                         'stripe, eye, lock and disclosure slot keep their columns')
        self.assertEqual((layer[3].get_margin_start(), shape[3].get_margin_start()), (0, 16),
                         'an object indents under its layer')

        design.open_layer_options('Layer 1')
        self.assertEqual(design.layer_colors[design.layer_color.get_selected()], '#4f80ff', 'Layer 1 is light blue')
        design.layer_color.set_selected(design.layer_colors.index('#ff6600'))
        self.assertEqual(design.project.layers[0].color, '#ff6600')
        self.assertEqual(editor_model.selection_color(design.project, (0,)), '#ff6600')
        design.layer_details.set_visible(False)

    def test_a_click_passes_through_objects_on_a_hidden_layer(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        under = editor_model.Shape('Rectangle', 20, 20, 60, 80, layer='Bottom')
        over = editor_model.Shape('Rectangle', 20, 20, 60, 80, layer='Top')
        from gi.repository import Gdk
        gesture = mock.Mock()
        gesture.get_current_event_state.return_value = Gdk.ModifierType(0)
        picked = {}
        for hidden in (False, True):
            design.history = editor_model.History(editor_model.Project(
                215.9, 279.4, (under, over), layers=(editor_model.Layer('Top', visible=not hidden), editor_model.Layer('Bottom'))))
            design.refresh_objects(())
            with mock.patch.object(design.canvas, 'viewport', return_value=(0, 0, 1)):
                design.drag_begin(gesture, 50, 60)  # inside both, clear of the rulers' guide band
            picked[hidden] = design.selected_indices()
            design.cancel_drag()
        self.assertEqual(picked, {False: (1,), True: (0,)}, 'the top object is picked only while its layer shows')

    def test_a_layer_material_not_saved_here_is_shown_not_replaced(self):
        from cutline import editor_model

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(
            215.9, 279.4, (editor_model.Shape('Rectangle', 20, 20, 30, 30, layer='Die'),),
            layers=(editor_model.Layer('Die', material='Lost material'),)))
        design.refresh_objects()
        design.open_layer_options('Die')
        shown = design.layer_material_names.get_string(design.layer_material.get_selected())
        self.assertEqual(shown, 'Lost material (not saved here)')
        self.assertEqual(design.project.layers[0].material, 'Lost material', 'showing it must not change it')
        design.layer_details.set_visible(False)

    def test_opening_multilayer_css_svg_in_design_carries_layers_and_name_to_send(self):
        sticker_svg = """<svg xmlns="http://www.w3.org/2000/svg"
            xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
            width="210mm" height="297mm" viewBox="0 0 210 297">
          <defs><style>.kiss{fill:none;stroke:#0000ff;}.die{fill:none;stroke:#ff0000;}</style></defs>
          <g inkscape:groupmode="layer" inkscape:label="Kiss Cut">
            <path class="kiss" d="M72.7,50a12.7,12.7 0 11-25.4,0 12.7,12.7 0 1125.4,0z"/>
          </g>
          <g inkscape:groupmode="layer" inkscape:label="Die Cut">
            <rect class="die" x="38" y="32" width="45" height="36" rx="4"/>
          </g>
        </svg>"""
        win = self.make_window()
        win.present()
        win.on_edit_template(blank=True)
        design = win.design
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'stickers.svg')
            path.write_text(sticker_svg)
            design.open_path(path)
        self.assertEqual([s.layer for s in design.project.shapes], ['Kiss Cut', 'Die Cut'])
        self.assertEqual([s.stroke for s in design.project.shapes], ['#0000ff', '#ff0000'])
        win.send_from_design()
        self.assertEqual(win.import_row.get_title(), 'Design: stickers.svg')
        self.assertEqual([row[0] for row in win._send_rows], ['Kiss Cut', 'Die Cut'])
        self.assertEqual(win.job.blocked, [])

    def test_sticker_workspace_traces_exports_and_loads_paired_geometry(self):
        from cutline import editor_model

        win = self.make_window()
        win.present()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(215.9, 279.4))
        design.refresh_objects()
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / 'sticker.png'
            make_image(image)
            with mock.patch.object(design, 'file_dialog', side_effect=lambda _title, opened, **_: opened(image)):
                design.place_sticker()
            self.assertTrue(design.trace_button.get_sensitive())
            self.assertTrue(design.trace_next.get_visible())
            self.assertFalse(design.review.get_sensitive())
            self.assertFalse(design.project.artwork().paths)
            design.trace_button.emit('clicked')
            dialog = win.get_visible_dialog()
            self.assertIsNotNone(dialog)

            def children(widget):
                yield widget
                current = widget.get_first_child()
                while current is not None:
                    yield from children(current)
                    current = current.get_next_sibling()

            trace = next(widget for widget in children(dialog) if isinstance(widget, gui.Gtk.Button) and
                         widget.get_label() == 'Trace')
            trace.emit('clicked')
            self.assertEqual(len(design.project.artwork().paths), 3)
            self.assertIn('Export Print', design.review.get_label())
            self.assertTrue(design.review.get_sensitive())
            self.assertFalse(design.trace_next.get_visible())
            target = Path(folder) / 'stickers.zip'
            with mock.patch.object(design, 'file_dialog', side_effect=lambda _title, opened, **_: opened(target)), \
                 mock.patch.object(gui.threading, 'Thread', side_effect=lambda target, **_: mock.Mock(start=target)):
                design.review.emit('clicked')
                context = gui.GLib.MainContext.default()
                while context.pending():
                    context.iteration(False)
                # The export opens in Printed Sheet by itself.
                self.assertEqual(win.pdf_path, target)
                self.assertIn('opened it in Send', design.status.get_text())
                design.open_send()
                self.assertEqual(win.pdf_path, target, 'Send keeps the exported Print & Cut file')
                win.on_edit_template()
                self.assertFalse(win.send_open, "the design's own export does not lock it")
                design.open_send()
                with mock.patch.object(gui.Gtk, 'FileDialog') as chooser:
                    win.on_pick_pdf()
                    handle = chooser.return_value
                    handle.open_finish.return_value = gui.Gio.File.new_for_path(str(target))
                    handle.open.call_args.args[2](handle, mock.Mock())
            self.assertEqual(win.stack.get_visible_child_name(), 'sheet')
            self.assertEqual(len(win.job.paths), 3)
            self.assertFalse(win.job.blocked)

    def test_wheel_is_captured_on_settings_and_scrolls_the_pane(self):
        import time
        win = self.make_window()
        win.set_default_size(940, 620)
        win.present()
        win.open_send_workspace()
        pane = win.stack.get_visible_child()
        scroll = pane.get_vadjustment()
        context = gui.GLib.MainContext.default()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if not context.iteration(False):
                if scroll.get_upper() > scroll.get_page_size():
                    break
                time.sleep(0.01)
        self.assertGreater(scroll.get_upper(), scroll.get_page_size())
        for widget, value in ((win.r_force, win.r_force.get_value), (win.send_sliders['force'], win.r_force.get_value),
                              (win.r_preset, win.r_preset.get_selected)):
            with self.subTest(widget=type(widget).__name__):
                controller = next(ctrl for ctrl in widget.observe_controllers()
                                  if isinstance(ctrl, gui.Gtk.EventControllerScroll) and
                                  ctrl.get_propagation_phase() == gui.Gtk.PropagationPhase.CAPTURE)
                scroll.set_value(0)
                before = value()
                self.assertTrue(controller.emit('scroll', 0.0, 40.0))
                self.assertEqual(value(), before)
                self.assertGreater(scroll.get_value(), 0)

    def test_compound_and_text_reopen_and_review_as_verified_contours(self):
        from cutline import editor_model
        from dataclasses import replace

        win = self.make_window()
        win.present()
        win.on_edit_template()
        design = win.design
        project = compound_project()
        design.commit(project.shapes, (0,))
        design.view.activate_action('design.text', None)
        dialog = win.get_visible_dialog()
        self.assertIsNotNone(dialog)
        text = dialog.get_child().get_content().get_first_child().get_child()
        text.get_buffer().set_text('O')

        def children(widget):
            yield widget
            child = widget.get_first_child()
            while child is not None:
                yield from children(child)
                child = child.get_next_sibling()

        add = next(widget for widget in children(dialog) if isinstance(widget, gui.Gtk.Button) and
                   widget.get_label() == 'Add')
        add.emit('clicked')
        self.assertTrue(design.edit_text_ribbon_button.get_visible())
        self.assertEqual(design.project.shapes[1].text.value, 'O')
        design.commit((design.project.shapes[0], replace(design.project.shapes[1], x=110, y=40)), (1,))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'compounds.scc-template'
            design.write_design(path, None)
            reopened = editor_model.load_project(path)
            with mock.patch.object(design, 'file_dialog', side_effect=lambda _title, opened, **_: opened(path)):
                design.open_project(None)
        self.assertEqual(design.project, reopened)
        design.open_send()
        self.assertFalse(win.job.blocked)
        self.assertCountEqual(win.job.paths, reopened.artwork().paths)
        self.assertEqual(len(win.job.paths), 4)

    def test_manual_depth_is_readable(self):
        win = self.make_window()
        win.send_sliders["depth"].set_value(-1)
        self.assertEqual(win.r_depth.get_text(), "Manual")
        self.assertGreaterEqual(win.r_depth.get_width_chars(), len(win.r_depth.get_text()))
        self.assertIsNone(win.job.settings.depth)

    def test_workspace_menus_open_send_settings_and_run_design_commands(self):
        import cairo

        win = self.make_window()
        win.workspace_actions.lookup_action("advanced-settings").activate(None)
        self.assertEqual(win.stack.get_visible_child_name(), "cut")
        self.assertTrue(win.send_advanced.get_expanded())
        image = cairo.ImageSurface(cairo.FORMAT_RGB24, 480, 320)
        # Over the canvas the sheet lies on Design's cutting mat, whose rim carries the feed arrow.
        self.assertTrue(win.design.show_mat.get_active())
        with mock.patch.object(gui, "draw_feed_arrow", wraps=gui.draw_feed_arrow) as draw:
            win.preview._draw(win.preview, cairo.Context(image), 480, 320)
        draw.assert_not_called()
        # With the mat hidden, the sheet has an arrow of its own, across its width.
        win.design.show_mat.set_active(False)
        with mock.patch.object(gui, "draw_feed_arrow", wraps=gui.draw_feed_arrow) as draw:
            win.preview._draw(win.preview, cairo.Context(image), 480, 320)
        self.assertEqual(draw.call_args.args[1], win.job.grid.sheet_w_mm)
        win.on_edit_template()
        design = win.design
        self.assertIsNotNone(design.menu_actions.lookup_action("save"))
        design.menu_actions.lookup_action("select-all").activate(None)
        self.assertEqual(len(design.selected_indices()), len(design.project.shapes))

    def test_connection_method_defaults_to_automatic_inside_advanced_options(self):
        win = self.make_window()
        self.assertEqual(win._connection_mode(), "auto")
        self.assertFalse(win.send_advanced.get_expanded())
        self.assertTrue(win.r_connection.is_ancestor(win.send_advanced.get_child()))
        self.assertFalse(win.connection_status.is_ancestor(win.send_advanced.get_child()))
        win.send_advanced.set_expanded(True)
        self.assertFalse(win.r_bluetooth_id.get_visible())
        self.assertFalse(win.r_bluetooth_channel.get_visible())
        win.r_connection.set_selected(1)
        self.assertEqual(win._connection_mode(), "ble")
        self.assertTrue(win.r_bluetooth_id.get_visible())
        self.assertFalse(win.r_bluetooth_channel.get_visible())
        win.r_connection.set_selected(2)
        self.assertEqual(win._connection_mode(), "bluetooth")
        self.assertTrue(win.r_bluetooth_channel.get_visible())
        win.send_advanced.set_expanded(False)
        self.assertEqual(win._connection_mode(), "bluetooth")

    def test_invalid_bundle_row_can_be_left_without_switching_to_a_generated_cut(self):
        from cutline.editor_model import Project, Shape

        win = self.make_window()
        self.assertFalse(win.use_generated.get_sensitive())
        rows = [dict(sheet=n, frontPage=n, svg=f"sheet-{n}.svg") for n in (1, 2)]
        drawing = Project(279.4, 215.9, (Shape("Rectangle", 40, 40),)).artwork("Cut")
        matched = mock.Mock(rows=rows, first_cut=0, layout={"sheet": "Letter", "portrait": False})
        matched.mat_placement.return_value = "Load the print face-up."
        matched.artwork.side_effect = [drawing, gui.bundle.BundleError("Unreadable SVG"), drawing]
        with mock.patch.object(gui.bundle, "load", return_value=matched), \
             mock.patch.object(gui.Gtk, "FileDialog") as chooser, \
             mock.patch.object(win, "measure_sheet", wraps=win.measure_sheet) as measure, \
             mock.patch.object(gui.threading, "Thread"):
            win.on_pick_pdf()
            dialog = chooser.return_value
            dialog.open_finish.return_value = gui.Gio.File.new_for_path("/tmp/project.zip")
            dialog.open.call_args.args[2](dialog, mock.Mock())
            self.assertEqual(win.stack.get_visible_child_name(), 'sheet')
            self.assertTrue(win.use_generated.get_sensitive())
            win.r_sheet_page.set_value(2)
            self.assertIs(win.pdf_bundle, matched)
            self.assertIsNone(win.imported)
            self.assertIsNone(win.job)
            self.assertEqual(win.sheet_result.get_subtitle(), "Unreadable SVG")
            win.open_send_workspace()
            self.assertEqual(win.stack.get_visible_child_name(), "cut")
            self.assertFalse(win.cut_button.get_visible())
            self.assertFalse(win.cut_button.get_sensitive())
            self.assertTrue(win.review_send.get_visible())
            win.review_send.emit("clicked")
            win.r_sheet_page.set_value(1)
            self.assertIs(win.imported, drawing)
            self.assertTrue(win._sheet_token)
            self.assertGreaterEqual(measure.call_count, 2)
            win.close_print.emit("clicked")
            self.assertIsNone(win.pdf_path)
            self.assertIsNone(win.pdf_bundle)
            self.assertTrue(win.r_sheet.get_sensitive())

    def test_material_selection_resolves_the_active_holder_variant(self):
        variants = {f"Sample · Holder {slot}": presets.Preset(
            f"Sample · Holder {slot}", "", "silhouette", {"force": force},
            factory_id=str(slot), factory_group="sample", factory_holder=slot)
            for slot, force in ((1, 12), (2, 21))}
        win = self.make_window()
        with mock.patch.object(presets, "factory_presets", return_value=variants):
            win.refresh_preset_choices()
            win.send_holder_buttons[2].set_active(True)
            names = win.r_preset.get_model()
            win.r_preset.set_selected(next(i for i in range(names.get_n_items())
                                               if names.get_string(i) == "Sample · Holder 1"))
            self.assertEqual(win._text(win.r_preset), "Sample · Holder 2")
            self.assertEqual(win.job.settings.force, 21)
            self.assertEqual(win.job.settings.holder, 2)

    def test_advanced_controls_and_tool_profiles_are_independent(self):
        from cutline.editor_model import Shape

        win = self.make_window()
        win.open_send_workspace()
        self.assertFalse(win.send_advanced.get_expanded())
        self.assertTrue(win.corner_button.get_visible())
        win.send_sliders['force'].set_value(28)
        win.send_holder_buttons[2].set_active(True)
        self.assertFalse(win.r_depth.get_sensitive())
        win.send_sliders['force'].set_value(12)
        win.send_holder_buttons[1].set_active(True)
        self.assertEqual(win.send_sliders['force'].get_value(), 28)
        self.assertEqual(win.job.settings.holder, 1)
        win.send_advanced.set_expanded(True)
        win.r_end_position.set_selected(list(graphtec.END_POSITIONS).index('start'))
        win.send_advanced.set_expanded(False)
        self.assertEqual(win.job.end_position, 'start')

        win.on_edit_template()
        design = win.design
        design.commit((Shape('Rectangle', 30, 40), Shape('Line', 95, 40)), (0,))
        design.menu_actions.lookup_action('holder-1').activate(None)
        design.set_selection((1,))
        design.menu_actions.lookup_action('holder-2').activate(None)
        design.menu_actions.lookup_action('grid-options').activate(None)
        self.assertIn('grid', design.shown_panels())
        design.menu_actions.lookup_action('print-border').activate(None)
        self.assertTrue(design.print_border.get_active())
        design.open_send()
        self.assertFalse(win.job.blocked)
        self.assertEqual([(group.settings.holder, group.settings.force) for group in win.job.action_groups],
                         [(1, 28), (2, 12)])

    def test_material_guide_requires_a_selected_cutter_to_send(self):
        win = self.make_window()
        win.open_material_guide()
        self.assertTrue(win.guide_send.get_sensitive())

        win.r_bluetooth.set_selected(0)
        self.assertFalse(win.guide_send.get_sensitive())
        self.assertIn("Select a cutter", win.guide_status.get_subtitle())

        with mock.patch.object(win, "on_refresh_status"):
            win.r_bluetooth.set_selected(1)
        self.assertTrue(win.guide_send.get_sensitive())
        self.assertNotIn("Select a cutter", win.guide_status.get_subtitle())

    def test_material_guide_shape_and_size_controls_move_to_fresh_stock(self):
        from cutline import testcut

        win = self.make_window()
        win.open_material_guide()
        self.assertTrue(win.guide_registration.get_sensitive())
        small = len(win.preview.test_grid)
        win.guide_shape.set_selected(tuple(testcut.TEST_SHAPES).index("rounded-square"))
        win.guide_size.set_selected(tuple(starting_guide.SAMPLE_SIZES).index(50.0))
        self.assertLess(len(win.preview.test_grid), small)
        self.assertEqual(win.preview.trial.sheet.shape, "rounded-square")
        self.assertEqual(win.preview.trial.sheet.size_mm, 50.0)
        chosen, box = max(win.preview.test_grid.items())
        self.assertTrue(win.on_preview_spot_clicked(box.x + 2, box.y + 2))
        self.assertEqual(win.guide.spot, chosen)
        self.assertEqual(win.preview.trial.sheet.cells[0].rect, box)
        win.guide.record(win.preview.trial)
        win.update_guide()
        self.assertFalse(win.guide_registration.get_sensitive())
        win.guide_shape.set_selected(tuple(testcut.TEST_SHAPES).index("triangle"))
        self.assertNotEqual(win.guide.spot, chosen)
        self.assertEqual(win.guide.spot_rect(chosen), box)
        self.assertEqual(win.preview.trial.sheet.shape, "triangle")

    def test_resumed_material_guide_checks_spots_against_the_current_cutter(self):
        win = self.make_window()
        names = [d.name for d in graphtec.DEVICES]
        with mock.patch.object(config, "start_offset", return_value=(55, 0)):
            win.r_cutter.set_selected(names.index("Silhouette Cameo 4 Plus"))
            win.open_material_guide()
            self.assertEqual(win.guide.spot_rect(12).x, 235)
            win.close_material_guide()
            win.r_cutter.set_selected(names.index("Silhouette Cameo 4"))
            win.open_material_guide()
            win.guide_spot_selector.set_value(12)
            self.assertEqual(win.guide.spot_rect(12).x, 15)
            self.assertEqual(win.preview.trial.sheet.cells[0].rect, win.guide.spot_rect(12))

    def test_material_guide_shows_fresh_spots_and_restores_the_cut_preview(self):
        win = self.make_window()
        # The preview's zoom is the canvas's: the footer's readout and Fit are its zoom strip.
        readout = win.design.zoom_readout
        win.design.fit(None)
        fitted = win.preview.actual_percent()
        self.assertEqual(readout.get_text(), f'{fitted}%')
        win.preview.zoom_by(1.25)
        zoomed = readout.get_text()
        self.assertAlmostEqual(int(zoomed[:-1]), fitted * 1.25, delta=1)
        win.r_speed.set_value(18)
        self.assertEqual(readout.get_text(), zoomed)
        win.design.fit(None)
        self.assertEqual(readout.get_text(), f'{fitted}%')

        win.open_material_guide()
        first = win.preview.trial.sheet.extent()
        self.assertEqual(win.preview_title.get_text(), 'Material test sheet')
        self.assertFalse(win.cut_button.get_visible())
        self.assertTrue(win.guide_send.get_visible())
        self.assertIn('Spot 1 · Cut Settings A', win.send_status.get_label())
        self.assertFalse(win.scan_button.get_visible())
        self.assertFalse(win.corner_button.get_visible())
        self.assertTrue(win.cut_settings.get_visible())
        self.assertFalse(win.send_cutter_group.get_visible())
        self.assertFalse(win.send_advanced.get_visible())

        win.guide_next.emit('clicked')
        self.assertFalse(win.preview.trial.sheet.extent().overlaps(first))
        self.assertEqual(int(win.guide_spot_selector.get_value()), 2)

        win.guide_spot_selector.set_value(1)
        self.assertEqual(win.guide.spot, 1)

        spot2_rect = win.guide.spot_rect(2)
        self.assertTrue(win.preview.on_spot_clicked(spot2_rect.x + 2, spot2_rect.y + 2))
        self.assertEqual(win.guide.spot, 2)
        self.assertEqual(int(win.guide_spot_selector.get_value()), 2)

        self.assertFalse(win.material_guide.get_visible(), 'no way back into a test already open')
        win.back_to_send.emit('clicked')
        self.assertTrue(win.material_guide.get_visible())
        self.assertEqual(win.material_guide.get_label(), 'Resume Material Test')
        win.material_guide.emit('clicked')
        self.assertTrue(win.tuning)

        # Changing cut settings while active does not silently advance spots
        win.r_force.set_value(28)
        self.assertEqual(win.guide.spot, 2)

        win.back_to_send.emit('clicked')
        self.assertIsNone(win.preview.trial)
        self.assertTrue(win.cut_button.get_visible())
        self.assertTrue(win.scan_button.get_visible())
        self.assertTrue(win.corner_button.get_visible())
        self.assertTrue(win.send_cutter_group.get_visible())
        self.assertEqual(win.job.settings.force, 28)

    def test_design_page_setup_preserves_custom_page_mat_and_marks_in_send(self):
        from cutline.editor_model import Shape

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.commit((Shape('Rectangle', x=35, y=43, width=20, height=30),), (0,))
        design.page.set_selected(design.page_sizes.index('Custom'))
        design.page_width.set_value(150)
        design.page_height.set_value(180)
        design.mat.set_selected(list(graphtec.MAT_OPTIONS).index('cameo-12x12'))
        design.mark_inset.set_value(14)
        design.mark_length.set_value(9)
        self.assertEqual(design.mat_size, (304.8, 304.8))
        self.assertEqual(design.cut_border.x, 14)
        design.open_send()
        self.assertEqual(win.stack.get_visible_child_name(), 'cut')
        self.assertEqual((win.job.grid.sheet_w_mm, win.job.grid.sheet_h_mm), (150, 180))
        self.assertEqual(win.job.mat, 'cameo-12x12')
        self.assertEqual((win.job.marks.inset_mm, win.job.marks.length_mm), (14, 9))
        self.assertEqual(win.job.blocked, [])

    def test_design_separate_insets_reach_the_cut_job(self):
        from cutline.editor_model import Shape

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.commit((Shape('Rectangle', x=60, y=60, width=20, height=30),), (0,))
        design.register.set_active(True)
        self.assertFalse(design.side_insets[0].get_parent().get_visible())
        design.separate_insets.set_active(True)
        self.assertFalse(design.mark_inset.get_parent().get_visible())
        self.assertTrue(design.side_insets[0].get_parent().get_visible())
        design.side_insets[0].set_value(6)
        design.side_insets[1].set_value(8)
        self.assertEqual(design.project.registration.insets_mm, (6, 8, 10, 10))
        design.open_send()
        self.assertTrue(win.r_separate.get_active())
        self.assertFalse(win.r_inset.get_visible())
        self.assertEqual(win.job.marks.origin_mm, (6, 8))
        self.assertEqual(win.job.blocked, [])
        win.on_edit_template()
        design.register.set_active(False)
        design.open_send()
        self.assertFalse(win.r_separate.get_active(), "a design without marks clears Send's separate insets")

    def test_design_icon_palette_tracks_canvas_shortcuts_and_object_keys(self):
        from gi.repository import Gdk

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        palette = design.tool
        for button, name in ((design.save_button, 'Save'), (design.undo_button, 'Undo'),
                             (design.redo_button, 'Redo'),
                             (design.trace_button, 'Trace and Bleed…')):
            self.assertTrue(button.get_tooltip_text().startswith(name))
            self.assertIsInstance(button.get_child(), gui.Gtk.DrawingArea)
        self.assertIsInstance(design.add_button.get_child(), gui.Gtk.DrawingArea)
        self.assertIn('Add the shape', design.add_button.get_tooltip_text())
        self.assertEqual(palette.get_orientation(), gui.Gtk.Orientation.VERTICAL)
        no_modifiers = Gdk.ModifierType(0)
        rounded = palette.button_for('Rounded rectangle')
        self.assertTrue(design.canvas_key(None, Gdk.KEY_u, 0, no_modifiers))
        self.assertIn('(U)', rounded.get_tooltip_text())
        self.assertTrue(rounded.get_active())
        self.assertEqual(GTK_TOOL_NAMES[palette.get_selected()], 'Rounded rectangle')
        design.add_button.emit('clicked')
        self.assertEqual(design.project.shapes[-1].kind, 'Rounded rectangle')

        select = palette.slots['Select']
        select.emit('clicked')
        self.assertTrue(select.get_active())
        self.assertFalse(rounded.get_active())
        self.assertEqual(GTK_TOOL_NAMES[palette.get_selected()], 'Select')
        start = design.project.shapes[-1].x
        self.assertTrue(design.canvas_key(None, Gdk.KEY_Right, 0, no_modifiers))
        self.assertEqual(design.project.shapes[-1].x, start + 1)
        count = len(design.project.shapes)
        self.assertTrue(design.canvas_key(None, Gdk.KEY_Delete, 0, no_modifiers))
        self.assertEqual(len(design.project.shapes), count - 1)

    def test_design_vector_page_picker_cancels_and_imports_one_undo_step(self):
        win = self.make_window()
        win.present()
        win.on_edit_template(blank=True)
        design = win.design
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'pages.svg'
            source.write_text('<svg xmlns="http://www.w3.org/2000/svg" '
                              'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
                              'xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd" '
                              'width="279.4mm" height="215.9mm" viewBox="0 0 279.4 215.9">'
                              '<sodipodi:namedview><inkscape:page x="0" y="0" width="279.4" height="215.9"/>'
                              '<inkscape:page x="310" y="0" width="215.9" height="279.4"/></sodipodi:namedview>'
                              '<rect x="70" y="30" width="63" height="88"/>'
                              '<rect x="360" y="45" width="63" height="88"/></svg>')
            before = design.project
            with mock.patch.object(design, 'file_dialog', side_effect=lambda _, opened, **kw: opened(source)):
                design.view.activate_action('design.import-artwork', None)
                picker = win.get_visible_dialog()
                self.assertEqual(picker.get_extra_child().get_adjustment().get_upper(), 2)
                picker.close()
                self.assertEqual(design.project, before)
                design.view.activate_action('design.import-artwork', None)
                picker = win.get_visible_dialog()
                picker.get_extra_child().set_value(2)
                picker.emit('response', 'open')
                picker.force_close()
                self.assertEqual(len(design.project.shapes), 1)
                self.assertAlmostEqual(design.project.shapes[0].x, 50)
                self.assertEqual(len(design.history.past), 1)
                design.view.activate_action('design.open', None)
                picker = win.get_visible_dialog()
                picker.get_extra_child().set_value(2)
                picker.emit('response', 'open')
                picker.force_close()
                self.assertAlmostEqual(design.project.width, 215.9)
                self.assertAlmostEqual(design.project.shapes[0].x, 50)
                self.assertFalse(design.history.past)
                opened = design.project
                source.write_text('<malformed')
                design.view.activate_action('design.import-artwork', None)
                self.assertEqual(design.project, opened)
                self.assertTrue(design.notice_bar.get_visible())

    def test_workspace_context_geometry_and_object_order_are_undoable(self):
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 20, 20, 25, 15),
                  editor_model.Shape('Ellipse', 70, 35, 20, 10))
        design.commit(shapes, (0,))
        design.set_reference(editor_model.REFERENCE_POINTS.index('Top left'))   # X is then the object's own x
        entry, _ = design.context_fields['x']
        entry.set_text('28')
        entry.emit('activate')
        self.assertEqual(design.project.shapes[0].x, 28)
        self.assertEqual(design.fields['x'].get_value(), 28)
        # Row 0 of the panel is Layer 1, the layer the objects sit in, as in Illustrator.
        design.objects.get_row_at_index(1).get_child().get_first_child().get_next_sibling().set_active(False)   # past the color stripe
        self.assertFalse(design.project.shapes[0].visible)
        self.assertEqual(len(design.project.artwork().paths), 1)
        row = design.objects.get_row_at_index(2).get_child()
        self.assertTrue(design.drop_objects(row, 0, 10))
        self.assertEqual([shape.kind for shape in design.project.shapes], ['Ellipse', 'Rectangle'])
        design.change_history(design.history.undo)
        self.assertEqual([shape.kind for shape in design.project.shapes], ['Rectangle', 'Ellipse'])

    def test_numeric_transform_moves_and_scales_selection_as_one_box(self):
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 20, 20, 60, 40),
                  editor_model.Shape('Ellipse', 100, 30, 40, 40))
        design.commit(shapes, (0, 1))
        design.set_reference(editor_model.REFERENCE_POINTS.index('Top left'))   # the box's top left moves and stays
        fields = design.fields
        self.assertEqual([fields[k].get_value() for k in ('x', 'y', 'width', 'height')], [20, 20, 120, 50])
        fields['x'].set_value(30)
        fields['width'].set_value(240)
        self.assertEqual([s.x for s in design.project.shapes], [30, 190])
        self.assertEqual([s.height for s in design.project.shapes], [80, 80])
        design.change_history(design.history.undo)
        self.assertEqual([s.x for s in design.project.shapes], [30, 110])
        design.change_history(design.history.undo)
        self.assertEqual(design.project.shapes, shapes)
        self.assertEqual(design.selected_indices(), (0, 1))

    def test_design_ribbon_contextual_hints_and_save_badge(self):
        from gi.repository import Gdk

        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        self.assertIn('Draw a shape', design.tool_hint.get_label())
        self.assertFalse(design.selection_tools.get_visible())
        self.assertFalse(design.save_state.get_visible())
        self.assertTrue(design.import_button.get_visible())

        design.tool.set_selected(design.tools.index('Polygon'))
        self.assertTrue(design.close_polygon.get_visible())
        design.tool.set_selected(0)
        self.assertFalse(design.close_polygon.get_visible())

        design.commit((editor_model.Shape('Rectangle', 20, 20, 40, 30),
                       editor_model.Shape('Ellipse', 80, 20, 30, 30)), (0, 1))
        self.assertTrue(design.selection_tools.get_visible())
        self.assertTrue(design.group_ribbon_button.get_visible())
        self.assertTrue(design.align_button.get_visible())
        self.assertEqual(design.save_state.get_label(), 'Unsaved')
        self.assertEqual(design.shown_panels(), ['line', 'align', 'page'], 'Properties follows the selection')
        self.assertEqual(design.dock_top.tab_text('properties'), 'Properties')
        self.assertIn('2 selected', design.tool_hint.get_label())
        self.assertTrue(design.canvas_key(None, Gdk.KEY_Escape, 0, Gdk.ModifierType(0)))
        self.assertFalse(design.selection_tools.get_visible())

    def test_transform_flyout_scales_and_remembers_tool(self):
        from gi.repository import Gdk

        win = self.make_window()
        win.present()
        win.on_edit_template()
        design = win.design
        shape = editor_model.Shape('Rounded rectangle', 50, 60, 20, 30, radius=3)
        design.commit((shape,), (0,))
        palette = design.tool
        design.option_snap.set_active(True)
        self.assertTrue(design.snap.get_active())
        design.snap.set_active(False)
        self.assertFalse(design.option_snap.get_active())
        palette.menu_buttons['Transform tools'].popup()
        self.assertTrue(palette.menus['Transform tools'].get_visible())
        # Basic shapes sit under the shape tools.
        shape_buttons = {}
        child = palette.menus['Shape tools'].get_child().get_first_child()
        while child is not None:
            if isinstance(child, gui.Gtk.Button) and isinstance(child.get_child(), gui.Gtk.Label):
                shape_buttons[child.get_child().get_label()] = child
            child = child.get_next_sibling()
        before = len(design.project.shapes)
        shape_buttons['Heart'].emit('clicked')
        self.assertEqual(len(design.project.shapes), before + 1)
        design.change_history(design.history.undo)
        design.set_selection((0,))
        palette.choices['Scale'].emit('clicked')
        self.assertEqual(design.active_tool, 'Scale')
        self.assertTrue(design.context_transform.get_visible())
        palette.slots['Select'].emit('clicked')
        palette.slots['Transform tools'].emit('clicked')
        self.assertEqual(design.active_tool, 'Scale')
        self.assertFalse(palette.menus['Transform tools'].get_visible())

        gesture = mock.Mock()
        gesture.get_current_event_state.return_value = Gdk.ModifierType(0)
        depth = len(design.history.past)
        with mock.patch.object(design.canvas, 'viewport', return_value=(0, 0, 2)):
            design.drag_begin(gesture, 140, 180)
            design.drag_update(gesture, 40, 60)
            self.assertEqual(design.history.current.shapes, (shape,))
            self.assertEqual(design.project.shapes[0].width, 40)
            design.drag_end(gesture, 40, 60)
        scaled = design.project.shapes[0]
        self.assertEqual((scaled.x, scaled.y, scaled.width, scaled.height, scaled.radius), (50, 60, 40, 60, 6))
        self.assertEqual(len(design.history.past), depth + 1)
        design.undo_button.emit('clicked')
        self.assertEqual(design.project.shapes, (shape,))
        palette.choices['Rotate'].emit('clicked')
        gesture.get_current_event_state.return_value = Gdk.ModifierType.SHIFT_MASK
        with mock.patch.object(design.canvas, 'viewport', return_value=(0, 0, 2)):
            design.drag_begin(gesture, 132, 134)
            design.drag_end(gesture, 4, 28)
        self.assertEqual(design.project.shapes[0].rotation, 90)
        design.undo_button.emit('clicked')
        self.assertEqual(design.project.shapes, (shape,))
        design.menu_actions.lookup_action('panels-toggle').activate(None)
        self.assertFalse(design.dock.get_visible())
        self.assertFalse(palette.get_visible())
        design.menu_actions.lookup_action('panels-toggle').activate(None)
        self.assertTrue(design.dock.get_visible())
        self.assertEqual(design.active_tool, 'Rotate')

    def test_transform_tool_previews_and_commits_snapped_rotation(self):
        from gi.repository import Gdk
        from cutline.design_tools import rotation_handle

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        shapes = (editor_model.Shape('Rectangle', 50, 60, 20, 20),
                  editor_model.Shape('Rectangle', 90, 80, 20, 20))
        design.commit(shapes, (0, 1))
        # T is the Type tool's, as in Illustrator; Transform has no key of its own.
        self.assertTrue(design.canvas_key(None, Gdk.KEY_t, 0, Gdk.ModifierType(0)))
        self.assertEqual(design.active_tool, 'Type')
        from cutline.design_tools import GTK_TOOL_NAMES
        design.tool.set_selected(GTK_TOOL_NAMES.index('Transform'))
        self.assertEqual(design.active_tool, 'Transform')
        self.assertTrue(design.alignment_buttons['Align Left'].get_sensitive())
        self.assertFalse(design.alignment_buttons['Space Horizontally'].get_sensitive())
        handle = rotation_handle(shapes, (0, 1), 2)
        x, y = handle.positions()[1]
        end = editor_model.rotate_point((x, y), handle.center, 42)
        delta = (2 * (end[0] - x), 2 * (end[1] - y))
        gesture = mock.Mock()
        gesture.get_current_event_state.return_value = Gdk.ModifierType.SHIFT_MASK
        depth = len(design.history.past)
        with mock.patch.object(design.canvas, 'viewport', return_value=(0, 0, 2)):
            design.drag_begin(gesture, 2*x, 2*y)
            design.drag_update(gesture, *delta)
            self.assertEqual([shape.rotation for shape in design.project.shapes], [45, 45])
            self.assertEqual(design.history.current.shapes, shapes)
            self.assertTrue(design.canvas_key(None, Gdk.KEY_Escape, 0, Gdk.ModifierType(0)))
            self.assertEqual(design.project.shapes, shapes)
            self.assertEqual(design.selected_indices(), (0, 1))
            design.drag_begin(gesture, 2*x, 2*y)
            design.drag_update(gesture, *delta)
            design.drag_end(gesture, 0, 0)
            self.assertEqual(design.project.shapes, shapes)
            self.assertEqual(len(design.history.past), depth)
            design.drag_begin(gesture, 2*x, 2*y)
            design.drag_end(gesture, *delta)
        self.assertEqual([shape.rotation for shape in design.project.shapes], [45, 45])
        self.assertEqual(len(design.history.past), depth + 1)
        design.undo_button.emit('clicked')
        self.assertEqual(design.project.shapes, shapes)
        design.transform_buttons['right'].emit('clicked')
        self.assertEqual([shape.rotation for shape in design.project.shapes], [90, 90])
        design.undo_button.emit('clicked')
        design.alignment_buttons['Align Left'].emit('clicked')
        self.assertEqual([shape.x for shape in design.project.shapes], [50, 50])

    def test_vector_tools_commit_shared_geometry(self):
        from cutline import path_edit
        from gi.repository import Gdk

        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        gesture = mock.Mock()
        gesture.get_current_event_state.return_value = Gdk.ModifierType(0)
        points = ((40, 40), (60, 58), (80, 40))
        with mock.patch.object(design.canvas, 'viewport', return_value=(0, 0, 2)):
            for completion in ("enter", "double-click", "close"):
                closed = completion == "close"
                design.tool.set_selected(design.tools.index('Curve'))
                for x, y in points:
                    design.pick_polygon_point(gesture, 1, 2*x, 2*y)
                if closed:
                    design.pick_polygon_point(gesture, 1, 80, 80)
                elif completion == "double-click":
                    design.pick_polygon_point(gesture, 2, 160, 80)
                else:
                    design.canvas_key(None, Gdk.KEY_Return, 0, 0)
                expected = path_edit.to_shape(path_edit.from_clicks(points, closed=closed), editor_model.Shape("Path"))
                self.assertEqual(design.project.shapes[-1], expected)
                self.assertEqual(design.selected_indices(), (0,))
                design.change_history(design.history.undo)
                self.assertEqual(design.project.shapes, ())
            design.pick_polygon_point(gesture, 1, 80, 80)
            design.canvas_key(None, Gdk.KEY_Return, 0, 0)
            self.assertEqual(design.project.shapes, ())
            design.canvas_key(None, Gdk.KEY_Escape, 0, 0)
            self.assertEqual(design.polygon, [])

            design.snap.set_active(True)
            design.grid_spacing.set_value(5)
            design.tool.set_selected(design.tools.index('Arc'))
            design.drag_begin(gesture, 81, 81)
            design.drag_end(gesture, 39, 0)
            self.assertEqual(design.project.shapes, ())
            design.drag_begin(gesture, 81, 81)
            design.drag_end(gesture, 39, 39)
            arc = path_edit.to_shape(path_edit.arc((40, 40), (60, 60)), editor_model.Shape("Path"))
            self.assertEqual(design.project.shapes, (arc,))

            design.tool.set_selected(design.tools.index('Regular Polygon'))
            self.assertTrue(design.sides_option.get_visible())
            design.sides.set_value(7)
            gesture.get_current_event_state.return_value = Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.ALT_MASK
            design.drag_begin(gesture, 81, 81)
            design.drag_end(gesture, 39, 19)
            expected = path_edit.draw_regular_polygon((40, 40), (60, 50), 7, shift=True, alt=True)
            self.assertEqual(design.project.shapes[-1], expected)

            design.tool.set_selected(design.tools.index('Smooth Freehand'))
            design.drag_begin(gesture, 80, 80)
            for dx, dy in ((40, 0), (40, 40), (0, 40)):
                design.drag_update(gesture, dx, dy)
            design.drag_end(gesture, 0, 0)
            self.assertEqual(design.project.shapes[-1], path_edit.smooth_freehand(
                ((40, 40), (60, 40), (60, 60), (40, 60), (40, 40)), 2, final=True))
            self.assertTrue(design.project.shapes[-1].closed)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'geometry.scc-template'
            editor_model.save_project(path, design.project)
            self.assertEqual(editor_model.load_project(path), design.project)

    def test_canvas_clipboard_persists_across_documents(self):
        from gi.repository import Gdk

        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        source = (editor_model.Shape('Rectangle', 20, 30, group=1),
                  editor_model.Shape('Ellipse', 70, 30, group=1))
        design.commit(source, (0, 1))
        ctrl = Gdk.ModifierType.CONTROL_MASK
        self.assertTrue(design.canvas_key(None, Gdk.KEY_x, 0, ctrl))
        self.assertEqual(design.project.shapes, ())
        design.change_history(design.history.undo)
        self.assertEqual(design.project.shapes, source)
        design.replace_document(editor_model.Project(215.9, 279.4, source))
        # Paste in Front is Silhouette Studio's Ctrl+F.
        self.assertTrue(design.canvas_key(None, Gdk.KEY_f, 0, ctrl))
        self.assertEqual([s.x for s in design.project.shapes[2:]], [20, 70])
        self.assertEqual({s.group for s in design.project.shapes[2:]}, {2})
        design.menu_actions.lookup_action('paste').activate(None)
        self.assertEqual([s.x for s in design.project.shapes[-2:]], [112, 162])
        design.change_history(design.history.undo)
        self.assertEqual(len(design.project.shapes), 4)
        design.change_history(design.history.redo)
        self.assertEqual(len(design.project.shapes), 6)
        self.assertNotIn('<Control>v', self.shortcuts(design.shortcuts))

    def test_undo_and_redo_keys_follow_shift_with_or_without_caps_lock(self):
        from gi.repository import Gdk

        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        one = (editor_model.Shape('Rectangle', 20, 20, 40, 30),)
        two = one + (editor_model.Shape('Ellipse', 80, 20, 40, 30),)
        design.commit(one, (0,))
        design.commit(two, (1,))
        ctrl, shift = Gdk.ModifierType.CONTROL_MASK, Gdk.ModifierType.SHIFT_MASK
        # Caps Lock turns the keyval's case round: Ctrl+Z arrives as Z, Ctrl+Shift+Z as z, Ctrl+Y as Y.
        for caps_lock, lock in ((False, Gdk.ModifierType(0)), (True, Gdk.ModifierType.LOCK_MASK)):
            undo_key, redo_key, y_key = ((Gdk.KEY_Z, Gdk.KEY_z, Gdk.KEY_Y) if caps_lock
                                         else (Gdk.KEY_z, Gdk.KEY_Z, Gdk.KEY_y))
            with self.subTest(caps_lock=caps_lock):
                self.assertTrue(design.canvas_key(None, undo_key, 0, ctrl | lock))
                self.assertEqual(design.project.shapes, one, 'Ctrl+Z undoes')
                self.assertTrue(design.canvas_key(None, redo_key, 0, ctrl | shift | lock))
                self.assertEqual(design.project.shapes, two, 'Ctrl+Shift+Z redoes')
                design.change_history(design.history.undo)
                self.assertTrue(design.canvas_key(None, y_key, 0, ctrl | lock))
                self.assertEqual(design.project.shapes, two, 'Ctrl+Y redoes')

    def test_a_refusal_is_shown_in_full_in_the_notice_not_cut_short_in_the_status_bar(self):
        from cutline import design_text, path_edit

        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        design.commit((editor_model.Shape('Rectangle', 20, 20, 40, 30),), (0,))
        refusal = ' '.join(['A refusal far longer than the one-line status bar has room for.'] * 4)
        # Every handler that refuses with the model's message, as Qt's Design does with message().
        handlers = {
            'rotate page': (editor_model, 'rotate_page', lambda: design.rotate_page(True)),
            'transform': (editor_model, 'transform_selection', lambda: design.transform_objects('flip-horizontal')),
            'align': (editor_model, 'align', lambda: design.align_objects('left')),
            'convert': (editor_model, 'convert_path', design.convert_selection),
            'modify': (editor_model, 'modify_selection', lambda: design.modify_shapes('Weld')),
            'text': (design_text, 'font_choices', design.text_dialog),
            'colours': (editor_model, 'stroke_color', design.apply_colors),
            'orientation': (editor_model.PageTurn, 'apply', design.turn_page),
            'duplicate': (editor_model, 'duplicate', lambda: design.duplicate_shape(None)),
            'replicate': (editor_model, 'replicate', lambda: design.replicate_selection(None)),
            'draw': (path_edit, 'to_shape', design.finish_polygon),
        }
        for name, (owner, attribute, refuse) in handlers.items():
            with self.subTest(name), mock.patch.object(owner, attribute, side_effect=ValueError(refusal)):
                design.clear_notice()
                design.set_selection((0,))
                design.color_edits.add(next(iter(design.colors)))
                design.polygon[:] = [(10, 10), (60, 10), (60, 60)]
                before = design.project
                refuse()
                self.assertEqual(design.project, before, 'refused: nothing changes')
                self.assertTrue(design.notice_bar.get_visible(), 'the notice shows the refusal')
                self.assertEqual(design.notice_label.get_text(), refusal)
        # The review's case, unmocked: weld with one object selected; and a line with too few points.
        design.polygon.clear()
        design.clear_notice()
        design.set_selection((0,))
        design.modify_shapes('Weld')
        self.assertTrue(design.notice_bar.get_visible())
        self.assertIn('weld', design.notice_label.get_text())
        for closed, wanted in ((True, 'three points'), (False, 'two points')):
            with self.subTest(closed=closed):
                design.clear_notice()
                design.finish_polygon(closed=closed)
                self.assertTrue(design.notice_bar.get_visible())
                self.assertIn(wanted, design.notice_label.get_text())

    def test_point_actions_follow_the_selected_node_and_join_open_ends(self):
        from cutline import path_edit

        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        shape = editor_model.Shape('Rectangle', 20, 25, 30, 20, action='Score')
        design.commit((shape,), (0,))
        design.tool.set_selected(design.tools.index('Point Edit'))
        self.assertTrue(design.point_menu.get_visible())
        break_path = design.menu_actions.lookup_action('point-action-1')
        self.assertFalse(break_path.get_enabled())
        design.begin_point_edit(20, 25, 4)
        design.drag_end(None, 0, 0)
        self.assertTrue(break_path.get_enabled())
        break_path.activate(None)
        opened = design.project.shapes[0]
        self.assertFalse(path_edit.nodes(opened).closed)
        self.assertEqual(opened.action, 'Score')
        design.change_history(design.history.undo)
        self.assertEqual(design.project.shapes, (shape,))

        outline = path_edit.Nodes(((20, 25), (50, 25), (50, 45), (20, 45)), (), False)
        path = path_edit.to_shape(outline, shape)
        design.commit((path,), (0,))
        depth = len(design.history.past)
        design.begin_point_edit(20, 45, 4)
        design.drag_end(None, 0, -78)
        self.assertTrue(path_edit.nodes(design.project.shapes[0]).closed)
        self.assertEqual(len(design.history.past), depth + 1)
        design.change_history(design.history.undo)
        self.assertEqual(design.project.shapes, (path,))

    def test_measure_tool_keeps_measurement_out_of_history_until_scaling(self):
        from gi.repository import Gdk

        win = self.make_window()
        win.present()
        win.on_edit_template(blank=True)
        design = win.design
        shape = editor_model.Shape('Rectangle', 20, 25, 30, 20)
        design.commit((shape,), (0,))
        depth = len(design.history.past)
        # Measure has no key: Illustrator's has none and M is now the Rectangle's.
        self.assertTrue(design.canvas_key(None, Gdk.KEY_m, 0, Gdk.ModifierType(0)))
        self.assertEqual(design.active_tool, 'Rectangle')
        from cutline.design_tools import GTK_TOOL_NAMES
        design.tool.set_selected(GTK_TOOL_NAMES.index('Measure'))
        self.assertTrue(design.measure_options.get_visible())
        self.assertFalse(design.scale_to_button.get_sensitive())
        with mock.patch.object(design.canvas, 'viewport', return_value=(0, 0, 2)):
            design.drag_begin(None, 40, 50)
            design.drag_end(None, 20, 0)
        self.assertIn('10.00 mm', design.measure_label.get_text())
        self.assertEqual(len(design.history.past), depth)
        self.assertTrue(design.scale_to_button.get_sensitive())
        design.scale_to_button.emit('clicked')
        dialog = win.get_visible_dialog()
        dialog.get_extra_child().get_first_child().set_value(20)
        dialog.emit('response', 'scale')
        dialog.force_close()
        scaled = design.project.shapes[0]
        self.assertEqual((scaled.x, scaled.y, scaled.width, scaled.height), (20, 25, 60, 40))
        self.assertEqual(len(design.history.past), depth + 1)
        design.change_history(design.history.undo)
        self.assertEqual(design.project.shapes, (shape,))

    def test_a_hole_takes_new_points_and_curves_without_releasing_the_compound_path(self):
        from gi.repository import Gdk

        win = self.make_window()
        win.present()
        win.on_edit_template(blank=True)
        design = win.design
        shape = editor_model.compound_shape((((40, 40), (100, 40), (100, 100), (40, 100)),
                                             ((55, 55), (85, 55), (85, 85), (55, 85))))
        design.commit((shape,), (0,))
        design.tool.set_selected(design.tools.index('Point Edit'))
        design.begin_point_edit(70, 55, 4)
        design.drag_end(None, 0, -32)
        self.assertEqual([len(ring) for ring in design.project.shapes[0].contours], [4, 5])
        self.assertEqual(design.active_node(design.project.shapes[0]), 5)
        design.point_action('Smooth')
        curved, = design.project.shapes
        self.assertEqual((curved.kind, len(curved.contours)), ('Compound', 2))
        self.assertAlmostEqual(min(y for _, y in curved.paths()[1].points), 47, delta=0.2)
        design.point_action('Break Path')
        self.assertEqual(design.project.shapes, (curved,))
        design.point_action('Corner')
        design.canvas_key(None, Gdk.KEY_Delete, 0, Gdk.ModifierType(0))
        self.assertEqual([len(ring) for ring in design.project.shapes[0].contours], [4, 4])
        self.assertEqual(design.active_node(design.project.shapes[0]), 4)

    def test_line_corners_ends_and_print_line_follow_the_selection(self):
        import cairo
        from cutline import sticker_print

        win = self.make_window()
        win.present()
        win.on_edit_template(blank=True)
        design = win.design
        shapes = (editor_model.Shape('Line', 40, 60, 40, 0),
                  editor_model.Shape('Rectangle', 40, 90, 60, 40, line_width_mm=2))
        design.commit(shapes, (0,))
        self.assertFalse(design.print_line.get_active())
        design.line_cap.set_selected(2)
        design.line_corner.set_selected(1)
        design.print_line.set_active(True)
        line = design.project.shapes[0]
        self.assertEqual((line.line_cap, line.line_corner, line.print_line, line.line_width_mm),
                         ('round', 'round', True, editor_model.PRINTED_LINE_MM))
        self.assertEqual(design.project.shapes[1], shapes[1])
        self.assertAlmostEqual(design.line_width.get_value(), editor_model.PRINTED_LINE_MM)
        design.set_selection((0, 1))
        self.assertEqual((design.line_cap.get_selected_item().get_string(), design.print_line.get_active()),
                         ('Mixed', False))
        self.assertEqual(design.action.get_selected_item().get_string(), 'Cut')
        design.line_cap.set_selected(2)   # what the last object had, which a stale picker would ignore
        self.assertEqual({shape.line_cap for shape in design.project.shapes}, {'round'})
        self.assertEqual([item.get_string() for item in design.line_cap.get_model()], list(editor_model.LINE_CAPS.values()))
        design.commit(shapes, (0,))
        design.line_cap.set_selected(2)
        design.line_corner.set_selected(1)
        design.print_line.set_active(True)
        # The canvas covers what the sheet prints.
        for cap in editor_model.LINE_CAPS:
            shape = replace(line, line_cap=cap, line_width_mm=4)
            surface = cairo.ImageSurface(cairo.FORMAT_A8, 1200, 1200)
            cr = cairo.Context(surface)
            cr.scale(10, 10)
            design.canvas.draw_shape(cr, shape, None, 10)
            surface.flush()
            drawn = sum(bytes(surface.get_data())) / 255 / 100
            pixels, _, _, scale = sticker_print.stamp_line(shape)
            printed = sum(k * n for k, n in enumerate(pixels.getchannel('A').histogram())) / 255 / scale ** 2
            self.assertAlmostEqual(drawn, printed, delta=0.02 * printed)

    def test_pointer_point_edit_moves_a_handle_and_inserts_one_undoable_node(self):
        from cutline import path_edit

        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        shape = editor_model.Shape('Ellipse', 20, 25, 30, 20)
        design.commit((shape,), (0,))
        design.tool.set_selected(design.tools.index('Point Edit'))
        before = path_edit.nodes(shape)
        scale = 4
        design.begin_point_edit(*before.points[0], scale)
        design.drag_end(None, 0, 0)
        self.assertEqual(design.active_node(shape), 0)

        handle = before.handles[0][0]
        step = (8, -4)
        design.begin_point_edit(*handle, scale)
        self.assertEqual(design.drag.node[1], 'handle')
        design.drag_end(None, *step)
        edited = path_edit.nodes(design.project.shapes[0])
        expected = path_edit.move_handle(before, 0, 0, (round(handle[0] + 2, 4), round(handle[1] - 1, 4)))
        self.assertEqual(edited.points, before.points)
        self.assertAlmostEqual(edited.handles[0][0][0], expected.handles[0][0][0])
        self.assertAlmostEqual(edited.handles[0][1][1], expected.handles[0][1][1])
        design.change_history(design.history.undo)
        self.assertEqual(design.project.shapes, (shape,))

        rectangle = editor_model.Shape('Rectangle', 20, 25, 30, 20)
        design.commit((rectangle,), (0,))
        depth = len(design.history.past)
        design.begin_point_edit(35, 25, scale)
        self.assertEqual(len(path_edit.nodes(design.draft.shapes[0]).points), 5)
        design.cancel_drag()
        self.assertEqual(design.project.shapes, (rectangle,))
        self.assertEqual(len(design.history.past), depth)
        design.begin_point_edit(35, 25, scale)
        design.drag_end(None, 0, 0)
        self.assertEqual(len(path_edit.nodes(design.project.shapes[0]).points), 5)
        self.assertEqual(len(design.history.past), depth + 1)
        design.change_history(design.history.undo)
        self.assertEqual(design.project.shapes, (rectangle,))

    def test_keyboard_point_edit_moves_a_curve_node_without_flattening(self):
        from gi.repository import Gdk
        from cutline import path_edit

        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        shape = editor_model.Shape('Ellipse', 20, 25, 30, 20)
        design.commit((shape,), (0,))
        design.tool.set_selected(design.tools.index('Point Edit'))

        def key(value):
            self.assertTrue(design.canvas_key(None, value, 0, Gdk.ModifierType(0)))

        before = path_edit.nodes(shape)
        key(Gdk.KEY_Right)
        self.assertEqual(design.project.shapes, (shape,))
        key(Gdk.KEY_bracketleft)
        self.assertEqual(design.active_node(shape), len(before.points) - 1)
        key(Gdk.KEY_bracketright)
        key(Gdk.KEY_Right)
        after = path_edit.nodes(design.project.shapes[0])
        self.assertEqual(after.points[0], (before.points[0][0] + 1, before.points[0][1]))
        self.assertEqual(after.points[1:], before.points[1:])
        self.assertTrue(after.handles[0][2])
        key(Gdk.KEY_Delete)
        self.assertEqual(len(path_edit.nodes(design.project.shapes[0]).points), 3)
        design.change_history(design.history.undo)
        design.change_history(design.history.undo)
        self.assertEqual(design.project.shapes, (shape,))

    def test_design_drawing_points_selection_and_replicate_enter_history(self):
        from cutline.editor_model import Shape
        from gi.repository import Gdk

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.commit((), ())
        gesture = mock.Mock()
        gesture.get_current_event_state.return_value = Gdk.ModifierType(0)
        canvas = design.canvas
        with mock.patch.object(canvas, 'viewport', return_value=(0, 0, 2)):
            design.tool.set_selected(design.tools.index('Rectangle'))
            design.drag_begin(gesture, 120, 100)
            design.drag_end(gesture, 20, 30)
            self.assertEqual(design.project.shapes, (Shape('Rectangle', 60, 50, 10, 15),))
            design.tool.set_selected(design.tools.index('Polygon'))
            for x, y in ((180, 100), (220, 100), (220, 160)):
                design.pick_polygon_point(gesture, 1, x, y)
            design.finish_polygon()
            self.assertEqual(design.project.shapes[1].path().points, ((90, 50), (110, 50), (110, 80)))
            design.tool.set_selected(design.tools.index('Point Edit'))
            design.drag_begin(gesture, 180, 100)
            design.drag_end(gesture, 0, 20)
            self.assertEqual(design.project.shapes[1].path().points[0], (90, 60))
            design.tool.set_selected(0)
            design.drag_begin(gesture, 80, 60)
            design.drag_end(gesture, 160, 120)
        self.assertEqual(design.selected_indices(), (0, 1))
        design.group_button.emit('clicked')
        self.assertIsNotNone(design.project.shapes[0].group)
        self.assertEqual(design.project.shapes[0].group, design.project.shapes[1].group)
        design.rows.set_value(1)
        design.replicate_button.emit('clicked')
        self.assertEqual(len(design.project.shapes), 4)
        design.undo_button.emit('clicked')
        self.assertEqual(len(design.project.shapes), 2)

    def test_switch_preserves_design_and_send_requires_review_of_new_edits(self):
        from dataclasses import replace

        win = self.make_window()
        # One column: with nothing to review first, Send to Cutter shows at once.
        self.assertFalse(win.review_send.get_visible())
        self.assertTrue(win.cut_button.get_visible())
        win.on_edit_template()
        design = win.design
        design.commit((replace(design.project.shapes[0], x=40),), (0,))
        design.open_send()
        self.assertTrue(win.cut_button.get_sensitive())
        win.on_edit_template()
        design.commit((replace(design.project.shapes[0], x=45),), (0,))
        win.show_send()
        self.assertEqual(win.stack.get_visible_child_name(), 'cut')
        self.assertEqual(win.review_send.get_label(), 'Review Design')
        self.assertFalse(win.cut_button.get_sensitive())
        self.assertFalse(win.scan_button.get_sensitive())
        win.review_send.emit('clicked')
        self.assertIs(win.design, design)
        self.assertEqual(design.project.shapes[0].x, 45)
        self.assertTrue(design.dirty)
        design.open_send()
        self.assertTrue(win.cut_button.get_sensitive())

    def test_switching_to_send_sends_the_edited_design_like_studio(self):
        win = self.make_window()
        generated = len(win.job.paths)
        win.on_edit_template()
        design = win.design
        design.open_send()
        self.assertEqual(len(win.job.paths), generated, "a design only looked at leaves Send alone")
        win.on_edit_template()
        cut = editor_model.Shape("Rectangle", 30, 40)
        score = editor_model.Shape("Line", 80, 40, action="Score")
        design.commit((cut, score), (0, 1))
        design.open_send()
        self.assertTrue(win.send_open)
        self.assertEqual(win.stack.get_visible_child_name(), 'cut')
        self.assertEqual(len(win.job.paths), 2)
        groups = [key for key, *_ in win._send_rows]
        self.assertEqual(sorted(groups), ["Cut", "Score"], "mixed actions get their own groups")
        self.assertNotIn("design", win.send_status.get_label().lower())

    def test_newly_opened_send_artwork_is_not_replaced_by_an_older_design(self):
        win = self.make_window()
        win.on_edit_template()
        win.design.commit((editor_model.Shape("Rectangle", 30, 40),), (0,))
        win.design.open_send()
        self.assertEqual(len(win.job.paths), 1)
        win.on_clear_artwork()
        generated = len(win.job.paths)
        self.assertGreater(generated, 1)
        win.on_edit_template()
        win.design.open_send()
        self.assertEqual(len(win.job.paths), generated)

    def test_an_unusable_design_stays_in_design_with_the_reason(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        with mock.patch.object(editor_model, "send_handoff",
                               return_value=("invalid", "Draw or resize the paths before sending.")):
            design.open_send()
        self.assertFalse(win.send_open)
        self.assertIn("resize the paths", design.status.get_text())

    def test_send_refuses_a_design_edit_it_has_not_used(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.commit((editor_model.Shape("Rectangle", 30, 40),), (0,))
        design.open_send()
        self.assertNotIn("has not used", win.send_status.get_label())
        design.commit((editor_model.Shape("Ellipse", 30, 40),), (0,))  # edited without switching
        win.update_send_actions()
        self.assertIn("unsent edits", win.send_status.get_label())

    def test_save_updates_the_open_project_without_opening_the_picker(self):
        from cutline.editor_model import load_project

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder) / 'cards.scc-template'
            design.write_design(dest, None)
            design.commit((), ())
            self.assertTrue(design.dirty)
            with mock.patch.object(design, 'file_dialog') as picker:
                design.save(None)
            self.assertEqual(picker.call_count, 0)
            self.assertFalse(design.dirty)
            self.assertEqual(load_project(dest), design.project)
            self.assertEqual(design.document_title.get_text(), dest.name)

    def test_zoom_keeps_the_point_under_the_pointer_and_fit_resets_the_view(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        canvas = design.canvas
        with mock.patch.object(canvas, 'get_width', return_value=700), \
             mock.patch.object(canvas, 'get_height', return_value=450):
            anchor = (204, 135)
            x, y, scale = canvas.viewport(700, 450)
            location = (anchor[0] - x) / scale, (anchor[1] - y) / scale
            canvas.zoom_by(1.25, anchor)
            x, y, scale = canvas.viewport(700, 450)
            self.assertAlmostEqual(x + location[0] * scale, anchor[0])
            self.assertAlmostEqual(y + location[1] * scale, anchor[1])
            # 100% is actual size: millimeters at 96 px per inch.
            self.assertEqual(design.zoom_readout.get_label(), f'{round(scale * 25.4 / 96 * 100)}%')
            design.fit(None)
            _, _, fitted = canvas.viewport(700, 450)
            self.assertEqual(design.zoom_readout.get_label(), f'{round(fitted * 25.4 / 96 * 100)}%')
        self.assertEqual((canvas.pan, canvas.zoom), ((0, 0), 1))

    def test_the_zoom_slider_follows_the_zoom_and_center_puts_the_page_in_the_middle(self):
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        canvas, slider = design.canvas, design.zoom_slider
        center = design.zoom_readout.get_parent().center_button
        with mock.patch.object(canvas, 'get_width', return_value=700), \
             mock.patch.object(canvas, 'get_height', return_value=450):
            canvas.zoom_by(1.25)
            self.assertAlmostEqual(slider.get_value(), math.log10(1.25))
            slider.set_value(math.log10(2.5))
            self.assertAlmostEqual(canvas.zoom, 2.5)
            for past, limit in ((-9, 0.25), (9, 8)):
                slider.set_value(past)
                self.assertAlmostEqual(canvas.zoom, limit)
                scale = canvas.viewport(700, 450)[2]
                self.assertEqual(design.zoom_readout.get_label(), f'{round(scale * 25.4 / 96 * 100)}%')
                canvas.pan = (37, -12)
                center.emit('clicked')
                self.assertAlmostEqual(canvas.zoom, limit)
                x, y, scale = canvas.viewport(700, 450)
                self.assertAlmostEqual(x + design.project.width * scale / 2, (700 + canvas.RULER_BAND) / 2)
                self.assertAlmostEqual(y + design.project.height * scale / 2, (450 + canvas.RULER_BAND) / 2)

    def test_sheet_measurement_survives_blade_edits_but_not_registration_changes(self):
        win = self.make_window()
        win.pdf_path = Path('sample.pdf')
        report = win.sheet_report = object()
        token = win._sheet_token = object()
        win.checked_marks = win.job.marks
        win.r_force.set_value(win.r_force.get_value() - 1)
        self.assertIs(win.sheet_report, report)
        self.assertIs(win._sheet_token, token)
        win.r_inset.set_value(win.r_inset.get_value() + 1)
        self.assertIsNone(win.sheet_report)
        self.assertIsNone(win._sheet_token)

    def tool_path_pixels(self, preview):
        """How many pixels of the preview carry the cut color, the tool marker's, and the lifted marker's.
        The sheet is drawn as the preview's own, not on the design's page: that page's border is the
        accent blue, which the first pass's color is counted near."""
        import cairo
        out = cairo.ImageSurface(cairo.FORMAT_RGB24, 640, 440)
        backdrop, preview.backdrop = preview.backdrop, None
        try:
            preview._draw(preview, cairo.Context(out), 640, 440)
        finally:
            preview.backdrop = backdrop
        data = bytes(out.get_data())
        cut = head = lifted = 0
        for blue, green, red in zip(data[0::4], data[1::4], data[2::4]):
            cut += red < 60 and 90 < green < 140 and blue > 150           # #0072b2, pass 1
            head += red > 190 and green < 100 and 70 < blue < 150         # #d6336c
            lifted += 90 < red < 135 and 50 < green < 95 and blue > 200   # #7048e8
        return cut, head, lifted

    def lifted_marker_rows(self, preview):
        """Lifted-marker pixels in the marker's top three rows and its bottom three, and its height: (apex, base, rows)."""
        import cairo
        out = cairo.ImageSurface(cairo.FORMAT_RGB24, 640, 440)
        preview._draw(preview, cairo.Context(out), 640, 440)
        data, stride = bytes(out.get_data()), out.get_stride()
        rows = {}
        for offset in range(0, len(data), 4):
            blue, green, red = data[offset:offset + 3]
            if 90 < red < 135 and 50 < green < 95 and blue > 200:       # #7048e8
                rows[offset // stride] = rows.get(offset // stride, 0) + 1
        # The topmost run of rows: the marker on the sheet, or the key's own when the sheet has none.
        # A small icon's thin strokes can miss the color on a row or two, so a short gap does not end the run.
        top = bottom = min(rows)
        while any(bottom + gap in rows for gap in (1, 2, 3)):
            bottom = next(bottom + gap for gap in (1, 2, 3) if bottom + gap in rows)
        return (sum(rows.get(top + n, 0) for n in range(3)), sum(rows.get(bottom - n, 0) for n in range(3)),
                bottom - top + 1)

    def blocked_legend_pixels(self, preview):
        """How many pixels of the preview carry the color a blocked job is drawn in (#d93326)."""
        import cairo
        out = cairo.ImageSurface(cairo.FORMAT_RGB24, 640, 440)
        preview._draw(preview, cairo.Context(out), 640, 440)
        data = bytes(out.get_data())
        return sum(red > 200 and green < 70 and blue < 60
                   for blue, green, red in zip(data[0::4], data[1::4], data[2::4]))

    def test_tool_path_view_plays_the_checked_stream_at_the_chosen_speed(self):
        import math
        from cutline import toolpath_preview
        win = self.make_window()
        preview, bar = win.preview, win.toolpath_bar
        self.assertFalse(bar.get_visible())
        self.assertIsNone(preview.toolpath, "nothing is decoded until the view is asked for")
        self.assertEqual(self.tool_path_pixels(preview), (0, 0, 0))
        win.toolpath_toggle.set_active(True)
        path, playback = preview.toolpath, preview.playback
        self.assertTrue(bar.get_visible())
        self.assertEqual(path.cuts, len(win.job.paths))
        self.assertEqual(path, toolpath_preview.from_job(win.job))
        # The whole cut, stopped: every stroke is drawn and the scrubber is at the end.
        self.assertEqual(len(preview.toolpath_frame()), len(preview.toolpath_strokes))
        self.assertEqual((bar.position.get_value(), bar.play_button.get_label()), (bar.STEPS, "Play"))
        self.assertEqual(bar.status.get_label(), path.describe(path.total_mm))
        bar.color.set_selected(bar.colors.index("pass"))
        whole_cut, key_head, key_lifted = self.tool_path_pixels(preview)
        self.assertGreater(whole_cut, 500)
        # The cut is done, so the sheet has no tool marker: these are the two icons in the key,
        # drawn as the markers are and not as a line's swatch (three rows high).
        self.assertGreater(key_head, 10)
        self.assertGreater(key_lifted, 10)
        self.assertGreaterEqual(self.lifted_marker_rows(preview)[2], 7)

        bar.play_button.emit("clicked")
        self.assertEqual((playback.position_mm, playback.playing), (0.0, True))
        self.assertIsNotNone(bar.timer)
        first_timer = bar.timer
        self.addCleanup(lambda: bar.timer and gui.GLib.source_remove(bar.timer))
        self.assertEqual((bar.play_button.get_label(), bar.position.get_value()), ("Pause", 0))
        self.assertEqual(preview.toolpath_frame(), [])
        bar.step(2.0)                    # the test is the clock: the main loop is not running
        self.assertEqual(playback.position_mm, 2 * toolpath_preview.PLAYBACK_MM_PER_S)
        bar.speed.set_selected(bar.speeds.index(4.0))
        bar.step(1.0)
        self.assertEqual(playback.position_mm, 6 * toolpath_preview.PLAYBACK_MM_PER_S)
        self.assertEqual(bar.status.get_label(), path.describe(600.0))
        self.assertEqual(bar.position.get_value(), round(600 / path.total_mm * bar.STEPS))
        part_cut, part_head, part_lifted = self.tool_path_pixels(preview)
        self.assertGreater(part_cut, 100)
        self.assertLess(part_cut, whole_cut * 0.6, "the cuts not reached yet are not in the cut color")
        self.assertTrue(path.tool(600.0)[1])
        self.assertGreater(part_head, key_head + 10, "the tool marker is on the sheet")
        self.assertAlmostEqual(part_lifted, key_lifted, delta=4, msg="the blade is down: the marker is the cutting one")
        # The picture is of the place playback has reached: the last stroke stops where the tool is.
        index, points = preview.toolpath_frame()[-1]
        self.assertLess(math.dist(points[-1], path.locate(600.0)[1]), 1e-9)
        self.assertLess(len(points), len(preview.toolpath_strokes[index].points))

        bar.play_button.emit("clicked")
        self.assertEqual((playback.playing, bar.play_button.get_label()), (False, "Play"))
        bar.step(5.0)
        self.assertEqual(playback.position_mm, 600.0, "paused")
        # The timer's own callback stops it once playback has.
        self.assertEqual(bar.tick(), gui.GLib.SOURCE_REMOVE)
        self.assertIsNone(bar.timer)
        gui.GLib.source_remove(first_timer)     # called by hand here: the main loop never ran it to remove it
        bar.position.set_value(bar.STEPS // 2)
        self.assertAlmostEqual(playback.position_mm, path.total_mm / 2)
        self.assertEqual(bar.status.get_label(), path.describe(path.total_mm / 2))
        bar.play_button.emit("clicked")
        self.assertEqual(bar.tick(), gui.GLib.SOURCE_CONTINUE)
        bar.step(1e6)
        self.assertEqual((playback.position_mm, playback.playing), (path.total_mm, False))
        self.assertEqual((bar.play_button.get_label(), bar.position.get_value()), ("Play", bar.STEPS))
        # Moving the scrubber while the cut plays takes over: playback would pull it back.
        bar.play_button.emit("clicked")
        bar.step(1.0)
        self.assertTrue(playback.playing)
        bar.position.set_value(100)
        self.assertEqual((playback.playing, bar.play_button.get_label()), (False, "Play"))
        self.assertAlmostEqual(playback.position_mm, path.total_mm / 10)
        bar.step(5.0)
        self.assertAlmostEqual(playback.position_mm, path.total_mm / 10)
        # On the way to the first cut the tool is up: the marker changes color and shape.
        bar.position.set_value(1)
        self.assertFalse(path.tool(playback.position_mm)[1])
        _cut, down, lifted = self.tool_path_pixels(preview)
        self.assertAlmostEqual(down, key_head, delta=4, msg="no cutting marker while the tool travels")
        self.assertGreater(lifted, key_lifted + 10, "the lifted marker is on the sheet")
        # A triangle pointing up: a point at the top and a wide base. A crosshair is as narrow at both.
        apex, base, _rows = self.lifted_marker_rows(preview)
        self.assertGreater(base, 3 * apex)

        win.toolpath_toggle.set_active(False)
        self.assertFalse(bar.get_visible())
        self.assertIsNone(preview.toolpath)
        self.assertEqual(self.tool_path_pixels(preview), (0, 0, 0))
        self.assertEqual(preview.legend_hits, [], "no key drawn: nothing of it left to click")

    def test_tool_path_colors_travel_and_legend_follow_the_bar(self):
        win = self.make_window()
        win.r_passes.set_value(2)
        win.toolpath_toggle.set_active(True)
        preview, bar = win.preview, win.toolpath_bar
        self.assertEqual(preview.toolpath.max_passes, 2)
        markers = ["Tool, blade down", "Tool, lifted"]
        self.assertEqual([label for _color, label, _style, _key in preview.toolpath_legend()],
                         ["Cuts, first to last (16)", "Travel, tool up", *markers])
        self.assertTrue(any(not preview.toolpath_strokes[index].cut for index, _points in preview.toolpath_frame()))
        bar.color.set_selected(bar.colors.index("pass"))
        bar.travel.set_active(False)
        self.assertEqual((preview.toolpath_color, preview.toolpath_travel), ("pass", False))
        # Travel stays in the key, unticked, so it can be switched back on there.
        self.assertEqual([label for _color, label, _style, _key in preview.toolpath_legend()],
                         ["Pass 1", "Pass 2", "Travel, tool up", *markers])
        self.assertEqual(preview.toolpath_hidden, {"travel"})
        drawn = preview.toolpath_frame()
        self.assertEqual(len(drawn), 16)
        self.assertTrue(all(preview.toolpath_strokes[index].cut for index, _points in drawn))
        self.assertEqual(len({preview.toolpath_strokes[index].color for index, _points in drawn}), 2)

        def click(key):       # a click on the row's box in the key, as drawn
            self.tool_path_pixels(preview)
            left, top, right, bottom = next(hit[:4] for hit in preview.legend_hits if hit[4] == key)
            preview.on_preview_clicked(None, 1, (left + right) / 2, (top + bottom) / 2)
        click("pass2")
        self.assertEqual(preview.toolpath_hidden, {"travel", "pass2"})
        shown = preview.toolpath_frame()
        self.assertEqual(len(shown), 8)
        self.assertEqual({preview.toolpath_strokes[index].key for index, _points in shown}, {"pass1"})
        click("travel")
        self.assertTrue(bar.travel.get_active(), "the bar's Travel box follows the key")
        self.assertEqual(preview.toolpath_hidden, {"pass2"})
        click("pass2")
        self.assertEqual(preview.toolpath_hidden, set())
        self.assertEqual(len(preview.toolpath_frame()), len(preview.toolpath_strokes))
        click(None)           # a tool marker's row names a shape: nothing to switch
        self.assertEqual(preview.toolpath_hidden, set())
        # A drag that starts on the key does not move the sheet; one that starts on the sheet does.
        # The view is the canvas's under the preview: the drag pans the canvas.
        canvas = win.design.canvas
        start = canvas.pan
        left, top, right, bottom = next(hit[:4] for hit in preview.legend_hits if hit[4] == "pass2")
        preview.begin_pan(None, (left + right) / 2, (top + bottom) / 2)
        preview.pan_preview(None, 30, 12)
        self.assertEqual(canvas.pan, start)
        preview.begin_pan(None, 300, 40)
        preview.pan_preview(None, 30, 12)
        self.assertEqual(canvas.pan, (start[0] + 30, start[1] + 12))
        win.design.fit(None)
        # Another color mode has other paths, all shown; travel keeps its setting.
        click("pass1")
        bar.travel.set_active(False)
        bar.color.set_selected(bar.colors.index("settings"))
        self.assertEqual(preview.toolpath_hidden, {"travel"})
        bar.color.set_selected(bar.colors.index("pass"))
        # So does another job: its passes are not this one's.
        click("pass2")
        win.r_passes.set_value(3)
        self.assertEqual(preview.toolpath_hidden, {"travel"})
        win.r_passes.set_value(2)
        # The cut colors say nothing of the checks, so a blocked job says so in the legend.
        from cutline import toolpath_preview
        self.assertFalse(win.job.blocked)
        self.assertEqual(self.blocked_legend_pixels(preview), 0)
        preview.set_job(replace(win.job, collisions=["card 1 overlaps the top-left mark"]))
        self.assertEqual([label for _color, label, _style, _key in preview.toolpath_legend()],
                         [toolpath_preview.BLOCKED_LABEL, "Pass 1", "Pass 2", "Travel, tool up", *markers])
        self.assertGreater(self.blocked_legend_pixels(preview), 30, "the legend's row is drawn")

    def test_tool_path_follows_the_job_and_yields_to_the_material_test(self):
        win = self.make_window()
        win.toolpath_toggle.set_active(True)
        preview, bar = win.preview, win.toolpath_bar
        first = preview.toolpath
        bar.position.set_value(250)
        place = preview.playback.position_mm
        # A rebuild that sends the same bytes keeps the place.
        win.rebuild()
        self.assertIs(preview.toolpath, first)
        self.assertEqual(preview.playback.position_mm, place)
        # A changed job is read again and shown whole.
        bar.play_button.emit("clicked")
        self.addCleanup(lambda: bar.timer and gui.GLib.source_remove(bar.timer))
        win.r_passes.set_value(3)
        self.assertEqual(preview.toolpath.cuts, 3 * first.cuts)
        self.assertEqual((preview.playback.position_mm, preview.playback.playing), (preview.toolpath.total_mm, False))
        self.assertEqual(bar.status.get_label(), preview.toolpath.describe(preview.toolpath.total_mm))
        # The material test sheet takes the preview, and gives it back.
        bar.play_button.emit("clicked")
        win.open_material_guide()
        self.assertTrue(win.tuning)
        self.assertFalse(win.toolpath_toggle.get_visible())
        self.assertFalse(bar.get_visible())
        self.assertFalse(preview.playback.playing)
        self.assertEqual(preview.toolpath_legend(), ())
        self.assertEqual(self.tool_path_pixels(preview)[1], 0)
        win.close_material_guide()
        self.assertTrue(win.toolpath_toggle.get_visible())
        self.assertTrue(bar.get_visible())
        self.assertNotEqual(preview.toolpath_legend(), ())

    def test_preview_separates_cut_paths_from_print_and_restores_default_without_a_pdf(self):
        import cairo
        import io

        win = self.make_window()
        preview = win.preview
        png = io.BytesIO()
        print_image = cairo.ImageSurface(cairo.FORMAT_RGB24, 50, 50)
        context = cairo.Context(print_image)
        context.set_source_rgb(0.02, 0.62, 0.91)
        context.paint()
        print_image.write_to_png(png)
        preview.set_pdf(png.getvalue(), 279.4, 215.9)
        self.assertTrue(win.preview_mode.get_visible())

        def render(mode):
            win.preview_mode.set_selected(gui.PREVIEW_MODES.index(mode))
            out = cairo.ImageSurface(cairo.FORMAT_RGB24, 320, 220)
            preview._draw(preview, cairo.Context(out), 320, 220)
            return bytes(out.get_data())

        cut = render('Cut paths')
        printed = render('Print PDF')
        overlay = render('Overlay')
        self.assertNotEqual(cut, printed)
        self.assertNotEqual(overlay, printed)
        preview.set_pdf()
        self.assertFalse(win.preview_mode.get_visible())
        self.assertEqual(render('Overlay'), cut)

    def test_send_confirmation_is_invalidated_if_the_cutter_changes(self):
        win = self.make_window()
        checked = win.job
        old_connection = win._connection()
        win.r_connection.set_selected(1)
        self.assertFalse(win.cut_button.get_sensitive())
        self.assertIn('Select a Bluetooth cutter', win.send_status.get_label())
        win.r_bluetooth_id.set_text('AB:00:00:00:00:01')
        self.assertFalse(win.cut_button.get_sensitive())
        win.verified_wireless = win._connection()
        win.update_send_actions()
        self.assertTrue(win.cut_button.get_sensitive())
        with mock.patch.object(win, 'toast') as warning, \
             mock.patch.object(gui.transport, 'open_transport') as open_transport:
            win._cut_response(None, 'cut', checked, old_connection)
            self.assertEqual(open_transport.call_count, 0)
            self.assertIn('connection changed', warning.call_args.args[0])

    def test_staged_passes_edit_order_counts_and_default_off_advanced_depth(self):
        win = self.make_window()
        win.present()
        win.r_passes.set_value(2)
        win.r_depth.set_value(6)
        self.assertTrue(win.r_staged_passes.get_visible())
        self.assertFalse(win.r_staged_passes_panel.get_visible())
        win.staged_passes_button.emit("clicked")
        dialog = win.get_visible_dialog()
        # Default-off advanced depth toggle hides per-stage depths and warning.
        self.assertTrue(dialog.allow_different_depths.get_sensitive())
        self.assertFalse(dialog.allow_different_depths.get_active())
        self.assertFalse(dialog.depth_header.get_visible())
        self.assertFalse(dialog.rows[0]["depth"].get_visible())
        self.assertFalse(dialog.depth_warning.get_visible())

        first = dialog.rows[0]
        self.assertFalse(first["remove"].get_sensitive())
        first["force"].set_value(9)
        first["speed"].set_value(4)
        dialog.add_button.emit("clicked")
        second = dialog.rows[1]
        self.assertEqual([second[k].get_value() for k in ("force", "speed", "passes")], [9, 4, 1])
        self.assertFalse(second["depth"].get_visible())
        second["force"].set_value(15)
        second["speed"].set_value(6)
        second["passes"].set_value(50)
        self.assertEqual(second["passes"].get_value(), 48)
        self.assertFalse(dialog.add_button.get_sensitive())
        second["passes"].set_value(3)
        self.assertTrue(dialog.add_button.get_sensitive())
        dialog.add_button.emit("clicked")
        last = dialog.rows[2]
        last["force"].set_value(23)
        last["speed"].set_value(9)
        last["up"].emit("clicked")
        first["down"].emit("clicked")
        # With toggle off, all stages share the final stage depth (6).
        dialog.apply_button.emit("clicked")

        def cuts():
            return [(s.force, s.speed, s.depth, s.passes) for s in (g.settings for g in win.job.action_groups)]

        self.assertEqual(cuts(), [(23, 9, 6, 1), (9, 4, 6, 2), (15, 6, 6, 3)])
        self.assertEqual(win.r_passes.get_value(), 6)
        self.assertFalse(win.r_staged_passes.get_visible())
        self.assertTrue(win.r_staged_passes_panel.get_visible())
        self.assertEqual(len(win.stage_row_buttons), 3)
        for hidden in ("force", "speed", "passes"):
            self.assertFalse(win.send_rows[hidden].get_visible())
        self.assertTrue(win.send_rows["depth"].get_visible())

        # Underlying model fields still update the final stage and enforce total pass minimum.
        win.r_passes.set_value(1)
        self.assertEqual(win.r_passes.get_value(), 4, "total cannot drop below earlier stages + 1")
        win.r_force.set_value(27)
        self.assertEqual(cuts()[-1], (27, 6, 6, 1))

        # Enabling the advanced toggle reveals depth controls and warning, and auto-checks on reopen.
        dialog = win.open_staged_passes(focus=1)
        self.assertFalse(dialog.allow_different_depths.get_active())
        dialog.allow_different_depths.set_active(True)
        self.assertTrue(dialog.depth_header.get_visible())
        self.assertTrue(dialog.rows[0]["depth"].get_visible())
        self.assertTrue(dialog.depth_warning.get_visible())
        dialog.rows[0]["depth"].set_value(2)
        dialog.rows[1]["depth"].set_value(4)
        dialog.rows[2]["depth"].set_value(6)
        dialog.apply_button.emit("clicked")
        self.assertEqual(cuts(), [(23, 9, 2, 1), (9, 4, 4, 2), (27, 6, 6, 1)])
        self.assertFalse(win.send_rows["depth"].get_visible(), "varying per-stage depth hides single depth control")

        # Preset save and reload round-trips stages, and reopening auto-checks the toggle.
        win.on_save_blade_preset(new_name="Three staged")
        loaded = presets.get("Three staged").cut_settings()
        self.assertEqual(loaded.stages(), (
            graphtec.PassStage(23, 9, 2, 1),
            graphtec.PassStage(9, 4, 4, 2),
            graphtec.PassStage(27, 6, 6, 1),
        ))
        dialog = win.open_staged_passes()
        self.assertTrue(dialog.allow_different_depths.get_active())
        self.assertTrue(dialog.depth_warning.get_visible())
        # Unchecking resets earlier stage depths to the final stage depth and removes a stage cleanly.
        dialog.allow_different_depths.set_active(False)
        self.assertFalse(dialog.depth_warning.get_visible())
        dialog.rows[0]["remove"].emit("clicked")
        dialog.apply_button.emit("clicked")
        self.assertEqual(cuts(), [(9, 4, 6, 2), (27, 6, 6, 1)])
        self.assertTrue(win.send_rows["depth"].get_visible(), "shared depth restores single depth control")

        # Manual depth disables the advanced depth toggle.
        win.r_depth.set_value(-1)
        dialog = win.open_staged_passes()
        self.assertFalse(dialog.allow_different_depths.get_sensitive())
        self.assertFalse(dialog.allow_different_depths.get_active())
        self.assertFalse(dialog.depth_warning.get_visible())
        dialog.cancel_button.emit("clicked")

    def test_staged_passes_collapses_excess_stages_at_four_or_more(self):
        win = self.make_window()
        win.present()
        stage = graphtec.PassStage

        three = tuple(stage(10 + i * 3, 6, 6, 1) for i in range(3))
        win._apply_staged_passes(three)
        self.assertEqual(len(win.stage_row_buttons), 3)
        self.assertIsNone(win.stage_toggle_button)

        four = tuple(stage(10 + i * 3, 6, 6, 1) for i in range(4))
        win._apply_staged_passes(four)
        self.assertEqual(len(win.stage_row_buttons), 3)
        self.assertIsNotNone(win.stage_toggle_button)
        win.stage_toggle_button.emit("clicked")
        self.assertEqual(len(win.stage_row_buttons), 4)
        self.assertIsNotNone(win.stage_toggle_button)
        win.stage_toggle_button.emit("clicked")
        self.assertEqual(len(win.stage_row_buttons), 3)

        seven = tuple(stage(8 + i * 3, 6, 6, 1) for i in range(7))
        win._apply_staged_passes(seven)
        self.assertEqual(len(win.stage_row_buttons), 3)
        win.stage_toggle_button.emit("clicked")
        self.assertEqual(len(win.stage_row_buttons), 7)

        win._apply_staged_passes(three)
        self.assertIsNone(win.stage_toggle_button)
        self.assertFalse(win._stages_expanded)

    def test_staged_passes_keep_first_automatic_depth_when_editing_final_stage(self):
        win = self.make_window()
        win.present()
        win.r_depth.set_value(-1)
        dialog = win.open_staged_passes()
        dialog.add_button.emit("clicked")
        dialog.apply_button.emit("clicked")
        win.r_depth.set_value(2)
        win.on_save_blade_preset(new_name="From manual")
        win.r_depth.set_value(8)
        self.assertEqual([g.settings.depth for g in win.job.action_groups], [2, 8])
        win.r_preset.set_selected(win._preset_names.index(config.DEFAULT_PRESET))
        win.r_preset.set_selected(win._preset_names.index("From manual"))
        win.r_depth.set_value(6)
        self.assertEqual([g.settings.depth for g in win.job.action_groups], [2, 6])

    def test_dragging_depth_gives_unset_stages_the_depth_it_ends_on(self):
        win = self.make_window()
        win.present()
        stage = gui.graphtec.PassStage
        manual = (stage(8, 12, None, 1), stage(25, 12, None, 1))

        def drag(slider, *values):
            slider.set_state_flags(gui.Gtk.StateFlags.ACTIVE, False)     # as GTK does while the button is down
            for value in values:      # a pointer lands between whole numbers
                slider.emit("change-value", gui.Gtk.ScrollType.JUMP, value + 0.4)
                self.assertEqual([s.depth for s in win._effective_stages()][-1], value)
                if not win.tuning:
                    self.assertEqual(win.job.action_groups[-1].settings.depth, value)
                self.assertTrue(win.tuning or win.send_rows["depth"].get_visible())
            slider.unset_state_flags(gui.Gtk.StateFlags.ACTIVE)

        def start():
            win.r_depth.set_value(-1)
            win._apply_staged_passes(manual)

        start()
        slider = win.send_sliders["depth"]
        drag(slider, 0, 1, 5)
        self.assertEqual([g.settings.depth for g in win.job.action_groups], [5, 5])
        start()
        for value in (2.6, 4.5):
            drag_to = round(value + 0.01)
            slider.emit("change-value", gui.Gtk.ScrollType.JUMP, value)
            self.assertEqual(win.r_depth.get_value(), drag_to)
        # While the slider is held, the job has the depth shown in every stage.
        start()
        slider.set_state_flags(gui.Gtk.StateFlags.ACTIVE, False)
        slider.emit("change-value", gui.Gtk.ScrollType.JUMP, 3)
        self.assertEqual([g.settings.depth for g in win.job.action_groups], [3, 3])
        # A tool that sets no depth, reported during the drag, still sends the depth to Manual.
        win.apply_tool_detection((3, 0))
        slider.emit("change-value", gui.Gtk.ScrollType.JUMP, 4)
        slider.unset_state_flags(gui.Gtk.StateFlags.ACTIVE)
        self.assertEqual(win.r_depth.get_value(), -1)
        self.assertEqual([g.settings.depth for g in win.job.action_groups], [None, None])
        win.apply_tool_detection(())
        start()
        drag(slider, 5)
        # Its row goes once the stages differ, but only after the slider is let go.
        drag(win.send_sliders["depth"], 7)
        self.assertFalse(win.send_rows["depth"].get_visible())
        self.assertEqual([g.settings.depth for g in win.job.action_groups], [5, 7])
        start()
        win.open_material_guide()
        self.addCleanup(win.close_material_guide)
        adjustment = win.guide_fields["A"]["depth"].get_adjustment()
        drag(next(s for _field, s in win.depth_controls if s.get_adjustment() == adjustment), 0, 1, 5)
        self.assertEqual([s.depth for s in win._effective_stages()], [5, 5])

    def test_leaving_a_value_box_that_shows_a_word_keeps_its_value(self):
        # GTK reads the box again when the focus leaves it.
        win = self.make_window()
        for row, special in ((win.r_depth, -1), (win.r_acceleration, -1), (win.r_kerf, gui.KERF_FROM_BLADE)):
            row.set_value(special)
            word = row.get_text()
            self.assertFalse(any(c.isdigit() for c in word), word)
            row.update()
            self.assertEqual((row.get_value(), row.get_text()), (special, word))
            row.set_text("1")
            row.update()
            self.assertEqual(row.get_value(), 1)
            row.set_text("999")
            row.update()
            self.assertEqual(row.get_value(), row.get_adjustment().get_upper(), "a number too high is still the highest")

    def test_stage_rows_keep_their_buttons_when_a_value_changes(self):
        # Removing the button under a click, as a typed depth did, left GTK in an endless loop.
        win = self.make_window()
        stage = gui.graphtec.PassStage
        win.r_depth.set_value(3)
        win._apply_staged_passes((stage(8, 12, 3, 1), stage(25, 12, 3, 1)))
        before = list(win.stage_row_buttons)
        win.r_depth.set_value(7)
        self.assertEqual(win.stage_row_buttons, before)
        self.assertIn("Depth 7", before[-1].labels[1].get_label())
        self.assertIn("Depth 3", before[0].labels[1].get_label())

    def test_stepping_depth_gives_unset_stages_the_depth_it_is_left_at(self):
        win = self.make_window()
        win.present()
        stage = gui.graphtec.PassStage
        depths = lambda: [g.settings.depth for g in win.job.action_groups]
        for control in (win.r_depth, win.send_sliders["depth"]):
            with self.subTest(control=type(control).__name__):
                win.r_preset.grab_focus()
                win.r_depth.set_value(-1)
                win._apply_staged_passes((stage(8, 12, None, 1), stage(25, 12, None, 1)))
                control.grab_focus()
                for value in (0, 1, 2):
                    win.r_depth.set_value(value)
                    self.assertEqual(depths(), [value, value])
                    self.assertTrue(win.send_rows["depth"].get_visible())
                win.r_preset.grab_focus()
                win.r_depth.set_value(4)
                self.assertEqual(depths(), [2, 4], "left once, a later change is the last stage's")
                self.assertFalse(win.send_rows["depth"].get_visible())

    def test_the_material_test_compares_two_settings_and_hides_pass_counts(self):
        win = self.make_window()
        win.r_force.set_value(10)
        win.open_material_guide()
        for field in ("force", "speed", "passes", "depth"):
            self.assertFalse(win.send_rows[field].get_visible())
        self.assertFalse(win.r_staged_passes.get_visible())
        a, b = win.guide_headers["A"], win.guide_headers["B"]
        self.assertTrue(a.get_expanded())
        self.assertEqual(win.guide_fields["B"]["force"].get_value(), 10, "both start from Cut Settings")
        b.set_expanded(True)
        self.assertTrue(a.get_expanded() and b.get_expanded(), "each opens on its own")
        win.guide_fields["B"]["force"].set_value(28)
        self.assertEqual(win.r_force.get_value(), 10, "editing B leaves the chosen A alone")
        self.assertEqual(win.guide_pass_name, "A")
        win.guide_slot_choice.set_selected(1)
        self.assertEqual(win.guide_pass_name, "B")
        self.assertEqual(win.r_force.get_value(), 28)
        win.guide_slot_choice.set_selected(0)
        self.assertEqual(win.r_force.get_value(), 10)
        win.back_to_send.emit('clicked')
        self.assertTrue(win.send_rows["passes"].get_visible())
        self.assertTrue(win.r_staged_passes.get_visible())

        # Older materials expand to two stages. A uses the final stage, B the first.
        win._load_blade_settings(graphtec.CutSettings(force=25, speed=12, depth=7, passes=3,
                                                     light_passes=2, light_force=8, light_depth=2))
        win.open_material_guide()
        self.assertFalse(win.r_staged_passes_panel.get_visible())
        self.assertEqual(win.guide_slot_values("A"), dict(force=25, speed=12, depth=7))
        self.assertEqual(win.guide_slot_values("B"), dict(force=8, speed=12, depth=2))
        self.assertEqual(win.guide_proposal().settings.stages(), (graphtec.PassStage(25, 12, 7),))
        win.back_to_send.emit("clicked")
        self.assertEqual([g.settings.passes for g in win.job.action_groups], [2, 1])

    def test_the_app_reopens_on_the_material_used_last(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(config, "CONFIG_DIR", Path(folder)):
            win = self.make_window()
            model = win.r_preset.get_model()
            names = [model.get_string(i) for i in range(model.get_n_items())]
            other = next(name for name in names if name != config.DEFAULT_PRESET)
            win.r_preset.set_selected(names.index(other))
            self.assertEqual(config.load_settings()["last_preset"], other)
            self.assertEqual(win._text(self.make_window().r_preset), other)
            config.save_settings(dict(config.load_settings(), last_preset="A material since deleted"))
            self.assertEqual(win._text(self.make_window().r_preset), config.DEFAULT_PRESET)

    def test_starting_guide_applies_settings_and_keeps_its_own_pass_count(self):
        win = self.make_window()
        win.open_material_guide()
        win.guide_apply.emit('clicked')
        self.assertEqual((win.r_force.get_value(), win.r_speed.get_value(), win.r_depth.get_value(),
                          win.r_passes.get_value()), (25, 25, 7, 1))
        trial = win.guide_proposal()
        fake = mock.MagicMock()
        fake.__enter__.return_value = fake
        fake.can_read = True
        fake.status.return_value = 'ready'

        def synchronous_thread(*, target, daemon):
            return types.SimpleNamespace(start=target)

        with mock.patch.object(gui.threading, 'Thread', side_effect=synchronous_thread), \
             mock.patch.object(gui.GLib, 'idle_add', side_effect=lambda callback, *args: callback(*args)), \
             mock.patch.object(gui.transport, 'open_transport', return_value=fake), \
             mock.patch.object(gui.Adw, 'AlertDialog') as dialog:
            win.guide_send.emit('clicked')
            _, response, proposal = dialog.return_value.connect.call_args.args
            response(None, 'cut', proposal)
            self.assertTrue(win.guide_send.get_sensitive())
            win.guide_send.emit('clicked')
            self.assertEqual(fake.run.call_args_list, [mock.call(trial.sheet.steps, wait_done=True)] * 2)
            self.assertIn('2 completed passes', win.guide_status.get_title())
            self.assertTrue(win.guide_use.get_sensitive())
            with mock.patch.object(win, 'offer_tested_preset') as prompt:
                win.guide_use.emit('clicked')
            prompt.assert_called_once()
            self.assertEqual(win.r_passes.get_value(), 2)

            # Settings differ on an already-cut spot: updates status and repeats with new settings.
            win.guide_spot_selector.set_value(1)
            self.assertEqual(win.guide.spot, 1)
            win.r_force.set_value(win.r_force.get_value() + 5)
            self.assertIn('changed settings', win.guide_status.get_subtitle())
            self.assertEqual(win.guide_send.get_label(), 'Cut One Pass…')
            sent = len(fake.run.call_args_list)
            win.guide_send.emit('clicked')
            self.assertEqual(len(fake.run.call_args_list), sent, 'a changed setting asks before cutting')
            self.assertEqual(dialog.call_args.kwargs['heading'], 'Cut With Changed Settings?')
            _, response, proposal = dialog.return_value.connect.call_args.args
            response(None, 'cut', proposal)
            self.assertEqual(len(fake.run.call_args_list), sent + 1)
            self.assertEqual(win.guide.spot, 1)
            self.assertEqual(win.guide.completed, 3)
        self.assertEqual(dialog.call_count, 2)

        win.guide_next.emit('clicked')
        self.assertEqual(win.guide.spot, 2)
        self.assertIn('Spot 1 · 3 passes', win.guide_history.get_subtitle())
        self.assertEqual(win.preview.test_spots[0].passes, 3)

    def test_footer_actions_carry_their_roles_and_the_status_wraps_in_gtk(self):
        win = self.make_window()
        self.assertTrue(win.cut_button.has_css_class("suggested-action"))
        self.assertFalse(win.cut_button.has_css_class("destructive-action"))
        self.assertTrue(win.cancel_cut.has_css_class("destructive-action"))
        self.assertTrue(win.review_send.has_css_class("suggested-action"))
        self.assertFalse(win.scan_button.has_css_class("destructive-action"))
        self.assertFalse(win.corner_button.has_css_class("destructive-action"))

        # A refusal has to be readable at compact widths, so it wraps.
        self.assertTrue(win.send_status.get_wrap())
        self.assertFalse(win.send_status.get_ellipsize() == gui.Pango.EllipsizeMode.END)

    def test_the_material_test_survives_settings_edits_and_page_switches_in_gtk(self):
        win = self.make_window()
        win.open_material_guide()
        self.assertTrue(win.tuning)
        win.guide_next.emit("clicked")
        spot = win.guide.spot
        self.assertEqual(spot, 2)

        win.open_cut_settings()
        self.assertTrue(win.tuning, "editing cut settings closed the material test")
        self.assertEqual(win.stack.get_visible_child_name(), "cut")
        self.assertTrue(win.cut_settings.get_visible())
        self.assertFalse(win.cut_button.get_visible())

        win.r_force.set_value(win.r_force.get_value() + 3)
        self.assertEqual(win.guide.spot, spot)
        self.assertTrue(win.tuning)

        win.stack.set_visible_child_name("sheet")
        win.stack.set_visible_child_name("cut")
        self.assertTrue(win.tuning)
        self.assertEqual(win.guide.spot, spot)

        self.assertFalse(win.preset_actions.get_visible(), "the guide saves its own presets")
        win.open_cut_settings()
        self.assertTrue(win.tuning)
        win.open_send_workspace()
        self.assertTrue(win.tuning)

        win.back_to_send.emit("clicked")
        self.assertFalse(win.tuning)
        self.assertTrue(win.cut_button.get_visible())
        self.assertEqual(win.material_guide.get_label(), "Resume Material Test")

    def test_every_test_spot_can_be_reached_from_the_keyboard_in_gtk(self):
        win = self.make_window()
        win.open_material_guide()
        selector = win.guide_spot_selector
        self.assertTrue(selector.get_sensitive())

        selector.set_value(4)
        self.assertEqual(win.guide.spot, 4)
        self.assertEqual(win.guide_status.get_title(), "Spot 4 · Untouched stock")

        selector.set_value(1)
        self.assertEqual(win.guide.spot, 1)
        win.guide_next.emit("clicked")
        self.assertEqual(int(selector.get_value()), win.guide.spot)
        self.assertEqual(selector.get_adjustment().get_upper(),
                         max(win.guide.max_spots, win.guide.spot))

        # A spot the sheet does not have: the selector clamps, the model refuses.
        beyond = win.guide.max_spots + 1
        selector.set_value(beyond)
        self.assertEqual(int(selector.get_value()), win.guide.max_spots)
        self.assertEqual(win.guide.spot, win.guide.max_spots)
        with self.assertRaisesRegex(ValueError, "spots"):
            win.guide.select_spot(beyond)

        # The selector is not editable while the cutter is working.
        win._sending = True
        win.update_guide()
        self.assertFalse(selector.get_sensitive())
        win._sending = False

    def test_a_matched_zip_explains_itself_before_an_edit_is_attempted_in_gtk(self):
        win = self.make_window()
        self.assertFalse(win.bundle_banner.get_revealed())
        win.pdf_bundle = mock.MagicMock()
        win.update_send_actions()
        self.assertTrue(win.bundle_banner.get_revealed())
        self.assertIn("locked to the printed sheet", win.bundle_banner.get_title())
        self.assertEqual(win.bundle_banner.get_button_label(), "Open Printed Sheet")
        win.pdf_bundle = None
        win.update_send_actions()
        self.assertFalse(win.bundle_banner.get_revealed())

    def test_workspace_toggle_and_matched_zip_restrictions(self):
        win = self.make_window()
        win.stack.set_visible_child_name("sheet")
        self.assertEqual(win.stack.get_visible_child_name(), "sheet")
        win.on_edit_template()
        self.assertIsNotNone(win.design)
        win.show_send()
        self.assertEqual(win.stack.get_visible_child_name(), "sheet")

        # Matched ZIP locked dialog
        win.pdf_bundle = mock.MagicMock()
        with mock.patch.object(gui.Adw, "AlertDialog") as dialog_cls:
            win.on_edit_template()
            dialog = dialog_cls.return_value
            self.assertEqual(dialog_cls.call_args.kwargs["heading"], "Matched Cut Paths Locked")
            _, response_handler = dialog.connect.call_args.args
            response_handler(None, "sheet")
            self.assertEqual(win.stack.get_visible_child_name(), "sheet")

    def test_guide_marked_sheet_export_uses_the_preview_placement(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(config, 'CONFIG_DIR', Path(folder)):
            win = self.make_window()
            win.open_material_guide()
            self.assertIn("Registration off", win.send_status.get_label())
            win.guide_registration.set_active(True)
            self.assertIn("Registration scan before each pass", win.send_status.get_label())
            path = Path(folder) / 'marked-test.svg'
            with mock.patch.object(gui.Gtk, 'FileDialog') as chooser:
                win.guide_marked_sheet.emit('clicked')
                dialog = chooser.return_value
                dialog.save_finish.return_value = gui.Gio.File.new_for_path(str(path))
                dialog.save.call_args.args[2](dialog, mock.Mock())
            self.assertTrue(win.preview.test_placement.registered)
            self.assertFalse(win.guide_registration.get_sensitive())
            self.assertIn('registration-marks-DO-NOT-CUT', path.read_text())
            self.assertTrue(win.preview.trial.sheet.registration)

    def test_corner_cut_confirms_and_sends_only_the_sample(self):
        win = self.make_window()
        plan = win.job
        sample = corner_test.build(plan, bleed_mm=win.r_bleed.get_value())
        fake = mock.MagicMock()
        fake.__enter__.return_value = fake
        fake.can_read = True
        fake.status.return_value = 'ready'
        with mock.patch.object(gui.Adw, 'AlertDialog') as dialog:
            win.corner_button.emit('clicked')
        self.assertIn(sample.describe(), dialog.call_args.kwargs['body'])
        _, callback, *arguments = dialog.return_value.connect.call_args.args
        with mock.patch.object(gui.threading, 'Thread', side_effect=lambda *, target, daemon:
                               types.SimpleNamespace(start=target)), \
             mock.patch.object(gui.GLib, 'idle_add', side_effect=lambda callback, *args: callback(*args)), \
             mock.patch.object(gui.transport, 'open_transport', return_value=fake):
            callback(dialog.return_value, 'cut', *arguments)
        fake.run.assert_called_once_with(sample.job.steps, wait_done=True)
        self.assertEqual(win.job.stream, plan.stream)

    def test_save_preset_button_reloads_edited_blade_settings(self):
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(config, "CONFIG_DIR", Path(folder)):
            win = self.make_window()
            self.assertEqual(win.r_force.get_value(), 25)
            win.r_force.set_value(32)
            win.r_speed.set_value(21)
            win.r_depth.set_value(-1)
            win.r_passes.set_value(5)
            win.r_diameter.set_value(0.65)
            win.r_corners.set_active(True)
            win.r_corner_start.set_value(0.4)
            win.r_corner_end.set_value(0.7)
            win.r_lift.set_active(False)
            win.save_preset_btn.emit("clicked")
            model = win.r_preset.get_model()
            names = [model.get_string(i) for i in range(model.get_n_items())]
            other = next(i for i, name in enumerate(names) if name != config.DEFAULT_PRESET)
            win.r_preset.set_selected(other)
            win.r_preset.set_selected(names.index(config.DEFAULT_PRESET))
            self.assertEqual((win.r_force.get_value(), win.r_speed.get_value(),
                              win.r_depth.get_value(), win.r_passes.get_value()),
                             (32, 21, -1, 5))
            self.assertIsNone(win.job.settings.depth)
            self.assertEqual(win.job.settings.passes, 5)
            for cmd in (b"FC13,1,1", b"FE1,1", b"FF4,7,1"):
                self.assertIn(cmd, win.job.stream.split(b"\x03"))

    def test_save_as_new_selects_a_distinct_preset(self):
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(config, "CONFIG_DIR", Path(folder)):
            win = self.make_window()
            win.r_force.set_value(18)
            win.r_depth.set_value(-1)
            win.on_save_blade_preset(new_name=" Green holder ")
            self.assertEqual(win._text(win.r_preset), "Green holder")
            self.assertEqual(win.job.preset.name, "Green holder")
            self.assertEqual(presets.get("Green holder").cut_settings().force, 18)
            self.assertIsNone(presets.get("Green holder").cut_settings().depth)
            self.assertEqual(presets.get(config.DEFAULT_PRESET).cut_settings().force, 25)
            win.r_force.set_value(19)
            win.on_save_blade_preset(new_name="GREEN HOLDER")
            self.assertEqual(presets.get("Green holder").cut_settings().force, 18)

    def test_registration_failure_opens_named_mark_diagnostics(self):
        win = self.make_window()
        report = mock.Mock()
        report.problems.return_value = ["top-right L: no ink found in the search window"]
        matched = mock.Mock()
        matched.near_marks.return_value = ("bottom-left L",)
        matched.mat_placement.return_value = "Align with the top-left of the mat grid."
        from cutline.transport import RegistrationFailed
        with mock.patch.object(gui.Adw, 'AlertDialog') as dialog:
            win.show_registration_failure(str(RegistrationFailed()), win.job, matched,
                                          {"sheet": 2, "frontPage": 3}, report, "auto", 14.51)
        self.assertTrue(win.scan_result.get_visible())
        self.assertEqual(win.scan_result.get_title(), "Sheet 2 registration failed")
        body = dialog.call_args.kwargs["body"]
        self.assertIn("did not report which mark", body)
        self.assertIn("PDF check: top-right L", body)
        self.assertIn("Check for nearby artwork at bottom-left L", body)
        self.assertIn("PDF front page 3", win.scan_result.get_subtitle())
        self.assertIn("14.5 s", win.scan_result.get_subtitle())
        self.assertIn("TB123,", win.scan_result.get_subtitle())
        callback = dialog.return_value.connect.call_args.args[1]
        callback()
        self.assertEqual(win.stack.get_visible_child_name(), "sheet")

    def verify_bundle_export(self, source, direct_cut):
        win = self.make_window()
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(gui.Gtk, 'FileDialog') as chooser, \
             mock.patch.object(win, 'measure_sheet') as measure:
            win.on_pick_pdf()
            dialog = chooser.return_value
            dialog.open_finish.return_value = gui.Gio.File.new_for_path(str(source))
            dialog.open.call_args.args[2](dialog, mock.Mock())
            measure.assert_called_once()
            self.assertEqual(win.pdf_path, source)
            if direct_cut:
                self.assertEqual(len(win.imported.paths), 8)
                self.assertFalse(win.job.blocked)
            else:
                self.assertIsNone(win.job)
                self.assertFalse(win.cut_button.get_sensitive())
            win.on_save_bundle_file()
            output = Path(folder) / 'local.studio3'
            dialog.save_finish.return_value = gui.Gio.File.new_for_path(str(output))
            dialog.save.call_args.args[2](dialog, mock.Mock())
            self.assertEqual(output.read_bytes()[:13], b'silhouette05;')

    @unittest.skipUnless(os.environ.get('CUTLINE_CARD_BUNDLE_DIR'), 'generate a card print bundle first')
    def test_selecting_a_real_zip_opens_its_paths_and_exports_its_cut_file(self):
        self.verify_bundle_export(Path(os.environ['CUTLINE_CARD_BUNDLE_DIR']) / 'letter-landscape-8.zip', True)

    @unittest.skipUnless(os.environ.get('CUTLINE_LEGACY_BUNDLE'), 'supply a legacy print-and-cut ZIP first')
    def test_legacy_zip_exports_the_paired_cut_file(self):
        self.verify_bundle_export(Path(os.environ['CUTLINE_LEGACY_BUNDLE']), False)

    def test_standalone_pdf_registration_check_gates_hardware_actions_in_gtk(self):
        from cutline import sheet
        win = self.make_window()
        win.pdf_path = Path("test_sheet.pdf")
        win.r_register.set_active(True)
        win.rebuild()
        self.assertTrue(win.job.registration)

        # Pending check
        win.pdf_check_state = sheet.RegistrationDecision.CHECKING
        win.stack.set_visible_child_name("cut")
        win.update_send_actions()
        self.assertFalse(win.cut_button.get_visible())
        self.assertTrue(win.review_send.get_visible())
        self.assertFalse(win.measure_button.get_sensitive())
        self.assertEqual(win.measure_button.get_label(), "Checking PDF Marks…")
        self.assertEqual(win.send_review_destination(), ("sheet", "Review Printed Sheet"))
        self.assertFalse(win.cut_button.get_sensitive())
        self.assertFalse(win.corner_button.get_sensitive())
        self.assertFalse(win.scan_button.get_sensitive())
        self.assertIn("pending", win.send_status.get_label())

        # Failed check
        win.pdf_check_state = sheet.RegistrationDecision.FAILED
        win.update_send_actions()
        self.assertEqual(win.send_review_destination(), ("sheet", "Review Printed Sheet"))
        self.assertFalse(win.cut_button.get_sensitive())
        self.assertFalse(win.corner_button.get_sensitive())
        self.assertFalse(win.scan_button.get_sensitive())
        self.assertEqual(win.send_status.get_label(),
                         "Registration check failed. Open Printed Sheet to see the missing marks.")
        self.assertTrue(win.send_warning_icon.get_visible())
        self.assertTrue(win.send_status.has_css_class("warning"))

        toasts = []
        with mock.patch.object(win, "toast", side_effect=toasts.append):
            win.on_cut()
            win._cut_response(None, "cut", win.job)
        self.assertEqual(toasts, [
            "Registration check failed. Open Printed Sheet to see the missing marks.",
            "Registration check failed. Open Printed Sheet to see the missing marks.",
        ])

        # Error check
        win.pdf_check_state = sheet.RegistrationDecision.ERROR
        win.update_send_actions()
        self.assertEqual(win.send_review_destination(), ("sheet", "Review Printed Sheet"))
        self.assertFalse(win.cut_button.get_sensitive())
        self.assertFalse(win.corner_button.get_sensitive())
        self.assertFalse(win.scan_button.get_sensitive())
        self.assertEqual(win.send_status.get_label(),
                         "Could not measure registration marks on the print file. Open Printed Sheet to review.")
        self.assertTrue(win.send_warning_icon.get_visible())

        # Passed check
        win.pdf_check_state = sheet.RegistrationDecision.PASSED
        win.update_send_actions()
        self.assertEqual(win.send_review_destination(), ("cut", "Review Cut Job"))
        self.assertTrue(win.cut_button.get_visible())
        self.assertFalse(win.review_send.get_visible())
        self.assertTrue(win.measure_button.get_sensitive())
        self.assertEqual(win.measure_button.get_label(), "Check PDF Marks")
        self.assertTrue(win.cut_button.get_sensitive())
        self.assertTrue(win.corner_button.get_sensitive())
        self.assertTrue(win.scan_button.get_sensitive())

        # Registration off: blank stock cut is allowed even if PDF check was failed
        win.pdf_check_state = sheet.RegistrationDecision.FAILED
        win.r_register.set_active(False)
        win.rebuild()
        self.assertFalse(win.job.registration)
        win.update_send_actions()
        self.assertEqual(win.send_review_destination(), ("cut", "Review Cut Job"))
        self.assertTrue(win.cut_button.get_sensitive())
        self.assertTrue(win.corner_button.get_sensitive())
        self.assertFalse(win.scan_button.get_sensitive())

        # No PDF open: device scan allowed when registration is on
        win.r_register.set_active(True)
        win.clear_printed_sheet()
        win.rebuild()
        self.assertIsNone(win.pdf_path)
        self.assertTrue(win.job.registration)
        win.update_send_actions()
        self.assertEqual(win.send_review_destination(), ("cut", "Review Cut Job"))
        self.assertTrue(win.cut_button.get_sensitive())
        self.assertTrue(win.corner_button.get_sensitive())
        self.assertTrue(win.scan_button.get_sensitive())

    def test_a_send_locks_the_settings_and_every_ending_unlocks_them(self):
        from cutline import transport

        win = self.make_window()
        win.r_force.set_value(25)
        win.rebuild()
        checked = win.job
        self.assertTrue(win.r_force.get_sensitive())
        win.imported = mock.Mock()
        win.update_send_actions()
        self.assertTrue(win.use_generated.get_sensitive())
        self.assertFalse(win.r_sheet_page.get_sensitive())

        win.active_job = checked
        win.cut_control = transport.CutControl(lambda: None)
        win._sending = True
        win.lock_job_controls(True)
        win.update_send_actions()
        self.assertFalse(win.use_generated.get_sensitive())
        self.assertFalse(win.reset_layout_action.get_enabled())
        self.assertFalse(win.open_print_button.get_sensitive())
        self.assertFalse(win.send_holder_buttons[2].get_sensitive())
        win.on_clear_artwork()
        self.assertIsNotNone(win.imported)
        for widget in (win.r_force, win.r_speed, win.r_passes, win.r_cutter, win.r_preset, win.r_sheet):
            self.assertFalse(widget.get_sensitive())

        # An edit attempt cannot reach the submitted job while it is locked.
        win.r_force.set_value(10)
        win.on_changed()
        self.assertIs(win.active_job, checked)
        self.assertEqual(win.active_job.settings.force, 25)

        win.imported = None
        win.release_job()
        self.assertIsNone(win.active_job)
        self.assertFalse(win._sending)
        for widget in (win.r_force, win.r_speed, win.r_passes, win.r_cutter, win.r_preset, win.r_sheet):
            self.assertTrue(widget.get_sensitive())
        self.assertTrue(win.open_print_button.get_sensitive())
        self.assertTrue(win.send_holder_buttons[2].get_sensitive())
        self.assertFalse(win.r_sheet_page.get_sensitive())

    def test_a_matched_bundle_stays_locked_after_a_send_unlocks_the_rest(self):
        win = self.make_window()
        win.lock_bundle_layout(True)
        locked = win.bundle_locked_controls()
        win.lock_job_controls(True)
        win.lock_job_controls(False)
        for widget in locked:
            self.assertFalse(widget.get_sensitive())
        self.assertTrue(win.r_force.get_sensitive())
        win.lock_bundle_layout(False)
        self.assertTrue(win.r_pattern.get_sensitive())

    def test_a_plain_design_after_a_print_and_cut_file_does_not_use_its_marks(self):
        from cutline.editor_model import Project, Shape

        win = self.make_window()
        exported = Project(279.4, 215.9, (Shape("Rectangle", 40, 40),))
        matched = mock.Mock(rows=[dict(sheet=1, frontPage=1, svg="sheet-1.svg")], first_cut=0,
                            layout={"sheet": "Letter", "portrait": False})
        matched.mat_placement.return_value = "Load the print face-up."
        matched.artwork.return_value = exported.artwork("Cut")
        win.on_edit_template()
        with mock.patch.object(gui.bundle, "load", return_value=matched), \
             mock.patch.object(win, "measure_sheet"):
            self.assertTrue(win.open_exported_bundle(Path("project.zip"), exported))
        win.on_edit_template()
        win.design.replace_document(Project(150, 150, (Shape("Rectangle", 40, 40),)))
        win.send_from_design()
        self.assertIsNone(win.pdf_bundle)
        self.assertFalse(win.job.registration)
        self.assertEqual((win.job.grid.sheet_w_mm, win.job.grid.sheet_h_mm), (150, 150))

    def test_the_job_matches_the_window_after_a_change_made_during_a_cut(self):
        from cutline.editor_model import Shape

        win = self.make_window()
        win.on_edit_template()
        win.active_job, win._sending = win.job, True
        win.lock_job_controls(True)
        material = [c for c in win.palette_commands() if c.category == "Material"][7]
        self.assertNotIn(win._text(win.r_preset), material.label)
        material.callback()
        win.design.commit((*win.design.project.shapes, Shape("Rectangle", 40, 40)), ())
        running = win.active_job
        win.send_from_design()
        self.assertIs(win.active_job, running)
        self.assertIsNone(win.imported, "the running job keeps its artwork")
        win.release_job()
        self.assertEqual(win.job.settings.force, int(win.r_force.get_value()))
        win.send_from_design()
        self.assertIsNotNone(win.imported)
        self.assertEqual(len(win.job.paths), len(win.imported.paths))
        self.assertEqual(win.job.preset.name, win._text(win.r_preset))

    def test_a_job_without_steps_is_refused_without_claiming_the_window(self):
        win = self.make_window()
        win.r_register.set_active(False)
        win.rebuild()
        self.assertFalse(win.job.registration)
        with mock.patch.object(win, "toast") as toast:
            gui.Window._cut_response(win, None, "cut", win.job, win._connection(), True)
        self.assertIn("does not use registration", toast.call_args.args[0])
        self.assertIsNone(win.active_job)
        self.assertFalse(win._sending)
        self.assertTrue(win.r_force.get_sensitive())
        win.rebuild()
        self.assertIsNotNone(win.job)

    def test_a_passed_check_survives_blade_edits_and_a_change_during_one_invalidates_it(self):
        win = self.make_window()
        win.pdf_path = Path('sample.pdf')
        win.r_register.set_active(True)
        win.rebuild()
        win.checked_marks = win.job.marks
        win.sheet_report = object()
        win._sheet_token = object()
        win.pdf_check_state = gui.sheet_mod.RegistrationDecision.PASSED

        win.r_force.set_value(win.r_force.get_value() - 1)
        win.r_speed.set_value(win.r_speed.get_value() - 1)
        self.assertEqual(win.pdf_check_state, gui.sheet_mod.RegistrationDecision.PASSED)

        win.checked_marks = None
        with mock.patch.object(gui.threading, "Thread") as thread:
            win.measure_sheet()
        thread.return_value.start.assert_called_once()
        self.assertEqual(win.pdf_check_state, gui.sheet_mod.RegistrationDecision.CHECKING)
        self.assertEqual(win.checked_marks, win.job.marks)
        win.r_inset.set_value(win.r_inset.get_value() + 1)
        self.assertEqual(win.pdf_check_state, gui.sheet_mod.RegistrationDecision.NONE)
        self.assertIsNone(win.checked_marks)
        self.assertIsNone(win._sheet_token)

    def test_the_holder_tabs_name_the_detected_tool_and_depth_follows_it_in_gtk(self):
        win = self.make_window()
        buttons = win.send_holder_buttons
        win.r_depth.set_value(7)

        win.apply_tool_detection((2, 0))
        self.assertEqual(buttons[1].get_label(), "Tool Holder 1\nAutoBlade")
        self.assertEqual(buttons[2].get_label(), "Tool Holder 2\nEmpty")
        self.assertEqual(int(win.r_depth.get_value()), 7)

        with mock.patch.object(win, "toast") as toast:
            win.apply_tool_detection((4, 0))
        self.assertEqual(buttons[1].get_label(), "Tool Holder 1\nKraft blade")
        self.assertEqual(int(win.r_depth.get_value()), -1)
        self.assertIn("Kraft blade", toast.call_args.args[0])

        # The same reply again does not fight an operator who sets depth back.
        win.r_depth.set_value(5)
        with mock.patch.object(win, "toast") as toast:
            win.apply_tool_detection((4, 0))
        toast.assert_not_called()
        self.assertEqual(int(win.r_depth.get_value()), 5)

        win.forget_tool_detection()
        self.assertEqual(buttons[1].get_label(), "Tool Holder 1")
        self.assertEqual(buttons[2].get_label(), "Tool Holder 2")

    def test_a_pdf_check_stops_authorizing_cuts_when_orientation_mode_changes(self):
        win = self.make_window()
        win.pdf_path = Path("print.pdf")
        win.r_register.set_active(True)
        win.rebuild()
        win.checked_marks = win.job.marks
        win._sheet_token = object()
        win.pdf_check_state = gui.sheet_mod.RegistrationDecision.PASSED
        win.update_send_actions()
        self.assertTrue(win.cut_button.get_sensitive())
        with mock.patch.object(gui.layout_presets, "is_published", return_value=True):
            win.on_changed()
        self.assertIsNone(win._sheet_token)
        self.assertFalse(win.cut_button.get_sensitive())

    def test_manual_depth_is_applied_when_returning_to_holder_one(self):
        win = self.make_window()
        win.r_depth.set_value(7)
        win.r_holder.set_value(2)
        win.apply_tool_detection((1, 7))
        self.assertEqual(int(win.r_holder.get_value()), 2)
        self.assertIsNone(win.corrected_tools)
        win.r_holder.set_value(1)
        self.assertEqual(int(win.r_depth.get_value()), -1)

    def test_blade_picker_allows_rotary_in_holder_one_and_ignores_later_detection_errors(self):
        win = self.make_window()
        picker = win.r_tool_selection
        win.apply_tool_detection((2, 255))
        self.assertEqual(win._text(picker), "Detect automatically")
        picker.set_selected(win.tool_picker_choices.index("rotary"))
        win.apply_tool_detection((2, 255))
        self.assertEqual(win.r_holder.get_value(), 1)
        self.assertEqual(win.send_holder_buttons[1].get_label(), "Tool Holder 1\nRotary blade")
        self.assertFalse(win.r_depth.get_sensitive())
        self.assertEqual(win.job.blocked, [])
        self.assertEqual(win.job.settings.holder, 1)
        self.assertNotIn(b"TF", win.job.stream)

        win.r_holder.set_value(2)
        picker.set_selected(win.tool_picker_choices.index("rotary"))
        self.assertEqual(win.r_holder.get_value(), 2)
        self.assertEqual(win.send_holder_buttons[2].get_label(), "Tool Holder 2\nRotary blade")
        self.assertEqual(win.job.settings.holder, 2)
        self.assertIn(b"J2\x03", win.job.stream)
        self.assertNotIn(b"TF", win.job.stream)

        picker.set_selected(0)
        self.assertIn("No tool detected", win.send_holder_buttons[2].get_label())

        win.r_holder.set_value(1)
        self.assertEqual(win._text(picker), "Rotary blade")
        picker.set_selected(0)
        self.assertEqual(win._text(picker), "Detect automatically")
        self.assertTrue(win.r_depth.get_sensitive())

    def test_a_pending_tool_probe_blocks_other_commands_and_recovers_after_failure(self):
        win = self.make_window()
        with mock.patch.object(gui.threading, "Thread") as thread, \
             mock.patch.object(gui.GLib, "idle_add", side_effect=lambda fn, *a: fn(*a)), \
             mock.patch.object(gui.cutters, "open_link", side_effect=OSError("gone")):
            win.detect_tools()
            win.detect_tools()
            win.on_refresh_status()
            thread.assert_called_once()
            self.assertFalse(win.check_cutter_status.get_sensitive())
            self.assertFalse(win.cut_button.get_sensitive())
            thread.call_args.kwargs["target"]()
        self.assertTrue(win.check_cutter_status.get_sensitive())
        self.assertFalse(win._checking_status)

    def test_tools_are_read_once_per_connection_and_not_during_a_job_in_gtk(self):
        win = self.make_window()
        cutter = mock.MagicMock()
        cutter.__enter__.return_value = cutter
        cutter.tool_codes.return_value = (2, 0)

        class Immediate:
            def __init__(self, target=None, daemon=False, **_kwargs):
                self._target = target

            def start(self):
                self._target()

        with mock.patch.object(gui.threading, "Thread", Immediate), \
             mock.patch.object(gui.GLib, "idle_add", side_effect=lambda fn, *a: fn(*a)), \
             mock.patch.object(gui.cutters, "open_link", return_value=cutter):
            win.detect_tools()
            self.assertEqual(win.detected_tools, (2, 0))
            win.detect_tools()
            self.assertEqual(cutter.tool_codes.call_count, 1)

            win.tools_connection = None
            win._sending = True
            win.detect_tools()
            self.assertEqual(cutter.tool_codes.call_count, 1)
            win._sending = False

            win.active_job = win.job
            win.detect_tools()
            self.assertEqual(cutter.tool_codes.call_count, 1)
            win.active_job = None

    def test_active_and_paused_job_details_and_control_states_in_gtk(self):
        from cutline import transport
        win = self.make_window()
        win.r_force.set_value(25)
        win.rebuild()
        original_job = win.job
        self.assertEqual(original_job.settings.force, 25)

        control = transport.CutControl(lambda: None)
        win.cut_control = control
        win.active_job = original_job
        win._sending = True
        win.update_send_actions()

        # Running state
        self.assertEqual(control.state, "running")
        self.assertEqual(win.pause_cut.get_label(), "Pause Cut")
        self.assertTrue(win.pause_cut.get_sensitive())
        self.assertEqual(win.cancel_cut.get_label(), "Cancel Cut")
        self.assertTrue(win.cancel_cut.get_sensitive())
        self.assertIn("Sending to the cutter", win.send_status.get_label())

        # Pausing state
        control.toggle_pause()
        self.assertEqual(control.state, "pausing")
        win.update_send_actions()
        self.assertEqual(win.pause_cut.get_label(), "Pausing…")
        self.assertTrue(win.pause_cut.get_sensitive())
        self.assertEqual(win.cancel_cut.get_label(), "Cancel Cut")
        self.assertTrue(win.cancel_cut.get_sensitive())
        self.assertIn("Pausing", win.send_status.get_label())

        # Paused state
        with control._condition:
            control._set_state("paused")
        win.update_send_actions()
        self.assertEqual(control.state, "paused")
        self.assertEqual(win.pause_cut.get_label(), "Resume Cut")
        self.assertTrue(win.pause_cut.get_sensitive())
        self.assertEqual(win.cancel_cut.get_label(), "Cancel Cut")
        self.assertTrue(win.cancel_cut.get_sensitive())
        self.assertIn("Cut paused", win.send_status.get_label())

        # Calling rebuild or on_changed while active does NOT change the active job
        win.r_force.set_value(10)
        win.rebuild()
        win.on_changed()
        self.assertIs(win.active_job, original_job)
        self.assertEqual(win.active_job.settings.force, 25)

        # Canceling state
        control.cancel()
        self.assertEqual(control.state, "canceling")
        win.update_send_actions()
        self.assertEqual(win.cancel_cut.get_label(), "Stopping…")
        self.assertFalse(win.cancel_cut.get_sensitive())
        self.assertFalse(win.pause_cut.get_sensitive())
        self.assertIn("Stopping", win.send_status.get_label())

        # Finishing state
        control.finishing()
        self.assertEqual(control.state, "finishing")
        win.update_send_actions()
        self.assertFalse(win.cancel_cut.get_sensitive())
        self.assertFalse(win.pause_cut.get_sensitive())
        self.assertIn("Waiting for the cutter", win.send_status.get_label())

        # Terminal state reset restores editable controls
        win._send_done()
        self.assertIsNone(win.cut_control)
        self.assertIsNone(win.active_job)
        self.assertFalse(win._sending)
        self.assertFalse(win.pause_cut.get_visible())
        self.assertFalse(win.cancel_cut.get_visible())

    def test_gtk_objects_rename_lock_and_group_hierarchy_survive_undo_and_reopen(self):
        from gi.repository import Gdk

        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        shapes = (
            editor_model.Shape('Rectangle', 20, 20, 40, 30, group=1),
            editor_model.Shape('Ellipse', 80, 20, 30, 30, group=1),
            editor_model.Shape('Rectangle', 140, 20, 30, 30),
        )
        design.commit(shapes, (0, 1))
        # Layer 1 + group header + 2 child rows + 1 ungrouped row = 5 rows, as in Illustrator's Layers panel.
        def list_rows():
            found = []
            idx = 0
            while (item := design.objects.get_row_at_index(idx)) is not None:
                found.append(item)
                idx += 1
            return found

        rows = list_rows()
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[1]._object_entry[0], 'group')

        # Collapse and expand preserve selection.
        design.toggle_group_collapsed(1)
        self.assertEqual(len(list_rows()), 3)
        self.assertEqual(design.selected_indices(), (0, 1))
        design.toggle_group_collapsed(1)

        # Rename and Undo/Redo.
        design.set_selection((2,))
        design.rename_object('Cut Frame')
        self.assertEqual(design.project.shapes[2].name, 'Cut Frame')
        design.change_history(design.history.undo)
        self.assertEqual(design.project.shapes[2].name, '')
        design.change_history(design.history.redo)
        self.assertEqual(design.project.shapes[2].name, 'Cut Frame')

        # Lock blocks field edits, transforms, arrow nudge, and delete until unlocked.
        design.toggle_lock()
        self.assertTrue(design.project.shapes[2].locked)
        self.assertEqual(design.lock_button.get_label(), 'Unlock')
        before_x = design.project.shapes[2].x
        design.fields['x'].set_value(design.fields['x'].get_value() + 12)   # X is the reference point, not .x
        design.transform_objects('right')
        design.canvas_key(None, Gdk.KEY_Right, 0, Gdk.ModifierType(0))
        design.delete_shape(None)
        self.assertEqual(len(design.project.shapes), 3)
        self.assertEqual(design.project.shapes[2].x, before_x)
        self.assertEqual(design.project.shapes[2].rotation, 0)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'gtk-v7.scc-template'
            editor_model.save_project(path, design.project)
            self.assertEqual(editor_model.load_project(path), design.project)

        design.toggle_lock()
        self.assertFalse(design.project.shapes[2].locked)
        design.fields['x'].set_value(design.fields['x'].get_value() + 12)   # X is the reference point, not .x
        self.assertEqual(design.project.shapes[2].x, before_x + 12)

    def test_gtk_drawing_constraints_transform_origin_and_cut_sample_tools(self):
        from gi.repository import Gdk

        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        design.commit((), ())
        gesture = mock.Mock()
        shift = Gdk.ModifierType.SHIFT_MASK
        shift_alt = shift | Gdk.ModifierType.ALT_MASK

        with mock.patch.object(design.canvas, 'viewport', return_value=(0, 0, 2)):
            # Shift-constrained Line snaps to 45 degrees.
            design.tool.set_selected(design.tools.index('Line'))
            gesture.get_current_event_state.return_value = shift
            design.drag_begin(gesture, 40, 40)
            design.drag_end(gesture, 40, 6)
            line = design.project.shapes[0]
            self.assertEqual(line.kind, 'Line')
            self.assertAlmostEqual(line.height, 0, places=3)
            self.assertGreater(line.width, 19)

            # Shift+Alt Rectangle draws a centered square.
            design.tool.set_selected(design.tools.index('Rectangle'))
            gesture.get_current_event_state.return_value = shift_alt
            design.drag_begin(gesture, 120, 120)
            design.drag_end(gesture, 40, 20)
            square = design.project.shapes[1]
            self.assertAlmostEqual(square.width, square.height, places=3)
            self.assertAlmostEqual(square.x + square.width / 2, 60, places=3)
            self.assertAlmostEqual(square.y + square.height / 2, 60, places=3)

            # Freehand closes when ending near start.
            design.tool.set_selected(design.tools.index('Freehand'))
            gesture.get_current_event_state.return_value = Gdk.ModifierType(0)
            design.drag_begin(gesture, 200, 40)
            for dx, dy in ((40, 0), (40, 40), (0, 40), (1, 1)):
                design.drag_update(gesture, dx, dy)
            design.drag_end(gesture, 1, 1)
            self.assertTrue(design.project.shapes[2].closed)

            # Polygon finishes open on Enter.
            design.tool.set_selected(design.tools.index('Polygon'))
            gesture.get_current_event_state.return_value = Gdk.ModifierType(0)
            design.pick_polygon_point(gesture, 1, 20, 160)
            gesture.get_current_event_state.return_value = shift
            design.pick_polygon_point(gesture, 1, 60, 166)
            design.canvas_key(None, Gdk.KEY_Return, 0, Gdk.ModifierType(0))
            open_poly = design.project.shapes[3]
            self.assertFalse(open_poly.closed)

            # Transform origin rotates square around top-left corner.
            design.set_selection((1,))
            design.set_rotation_origin(0, 0)
            self.assertEqual(design.rotation_center, (square.x, square.y))
            design.transform_objects('right')
            rotated = design.project.shapes[1]
            self.assertEqual(rotated.rotation, 90)
            self.assertAlmostEqual(rotated.x + rotated.width / 2, square.x - square.height / 2, places=3)
            design.change_history(design.history.undo)

            # Eyedropper copies style and action onto selection.
            styled = editor_model.Shape('Rectangle', 20, 20, 40, 40, stroke='#d0202e', fill='#f7c600', action='Score')
            target = editor_model.Shape('Rectangle', 90, 20, 40, 40, stroke='', fill='', action='Cut')
            design.commit((styled, target), (1,))
            self.assertTrue(design.canvas_key(None, Gdk.KEY_i, 0, Gdk.ModifierType(0)))
            self.assertEqual(design.active_tool, 'Eyedropper')
            design.drag_begin(gesture, 80, 80)
            copied = design.project.shapes[1]
            self.assertEqual((copied.stroke, copied.fill, copied.action), ('#d0202e', '#f7c600', 'Score'))

            # Knife splits a closed rectangle into two pieces.
            design.set_selection((1,))
            self.assertTrue(design.canvas_key(None, Gdk.KEY_k, 0, Gdk.ModifierType(0)))
            self.assertEqual(design.active_tool, 'Knife')
            gesture.get_current_event_state.return_value = Gdk.ModifierType(0)
            # Below the 24 px ruler band: a press on the ruler drags out a guide.
            design.drag_begin(gesture, 220, 30)
            design.drag_end(gesture, 0, 110)
            self.assertEqual(len(design.project.shapes), 3)
            design.change_history(design.history.undo)
            self.assertEqual(len(design.project.shapes), 2)

            # Eraser removes material from a closed shape and undoes cleanly.
            design.set_selection((1,))
            self.assertTrue(design.canvas_key(None, Gdk.KEY_e, 0, Gdk.ModifierType(0)))
            self.assertEqual(design.active_tool, 'Eraser')
            self.assertTrue(design.eraser_options.get_visible())
            design.eraser_size.set_value(6)
            design.drag_begin(gesture, 220, 30)
            design.drag_update(gesture, 0, 50)
            design.drag_end(gesture, 0, 110)
            self.assertGreaterEqual(len(design.project.shapes), 3)
            design.change_history(design.history.undo)
            self.assertEqual(len(design.project.shapes), 2)

    def test_gtk_design_to_send_walkthrough_compound_save_and_last_path_undo(self):
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        outer = editor_model.Shape('Rectangle', 30, 30, 60, 60, name='Frame')
        inner = editor_model.Shape('Rectangle', 45, 45, 30, 30)
        design.replace_document(editor_model.Project(279.4, 215.9, (outer, inner)))
        design.set_selection((0, 1))
        design.modify_shapes('Make Compound Path')
        self.assertEqual(len(design.project.shapes), 1)
        self.assertEqual(design.project.shapes[0].kind, 'Compound')
        design.modify_shapes('Release Compound Path')
        self.assertEqual(len(design.project.shapes), 2)
        design.set_selection((0,))
        design.rename_object('Outer Cut')
        design.toggle_lock()
        self.assertTrue(design.project.shapes[0].locked)

        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'walkthrough.scc-template'
            editor_model.save_project(target, design.project)
            reopened = editor_model.load_project(target)
        self.assertEqual(reopened, design.project)

        design.open_send()
        self.assertTrue(win.send_open)
        self.assertIsNotNone(win.job)
        self.assertFalse(win.job.blocked)
        self.assertEqual(len(win.job.paths), 2)

        win.on_edit_template()
        design.set_selection((0,))
        design.toggle_lock()
        design.set_selection((0, 1))
        design.delete_shape(None)
        self.assertEqual(design.project.shapes, ())
        design.open_send()
        self.assertFalse(win.send_open)
        design.change_history(design.history.undo)
        self.assertEqual(len(design.project.shapes), 2)
        design.open_send()
        self.assertTrue(win.send_open)
        self.assertEqual(len(win.job.paths), 2)

    def test_every_panel_is_a_tab_or_a_section_and_its_command_selects_it(self):
        from cutline.design_tools import menu_label
        from tests import menu_inventory
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.commit((editor_model.Shape('Rectangle', 20, 20, 60, 40),), (0,))
        titles = [title for _key, title, *_rest in design._panels]
        self.assertEqual(menu_inventory.missing(titles, menu_inventory.PANELS['gtk']), [])
        # Properties | Layers | Send on top; every former window is a tab in the strip below, in order.
        self.assertEqual(design.dock_top.keys, ['properties', 'layers', 'send'])
        self.assertEqual(design.dock_tabs.keys,
                         ['page', 'grid', 'transform', 'replicate', 'modify', 'offset', 'warp', 'rhinestone',
                          'emboss', 'trace', 'nesting'])
        for key in design.dock_tabs.keys:
            self.assertEqual(design.dock_tabs.get_tab_label(design.panel_tabs[key]).get_tooltip_text(),
                             design.dock_tabs.titles[key])
        actions = {menu_label(label): action for label, _accel, action in self.menu_entries(design.menu_bar.get_menu_model())}
        for label, key in menu_inventory.PANEL_COMMANDS['gtk'].items():
            with self.subTest(command=label):
                design.open_panel('page' if key != 'page' else 'transform')
                design.dock_top.select('layers')
                name = actions[label].split('.', 1)[1]
                design.menu_actions.lookup_action(name).activate(None)
                self.assertIn(key, design.shown_panels())
                if key in design.panel_tabs:
                    self.assertEqual(design.dock_tabs.current_key(), key)
                    self.assertIs(design.dock_tabs.page(key), design.panel_tabs[key])
                else:
                    self.assertEqual(design.dock_top.current_key(), 'properties', "a section's command shows Properties")
                    self.assertTrue(design.panel_sections[key].get_visible())
        # The page command, from the File menu, selects the tab even with the dock hidden.
        design.toggle_panels()
        self.assertFalse(design.dock.get_visible())
        design.menu_actions.activate_action('page-options', None)
        self.assertTrue(design.dock.get_visible())
        self.assertEqual(design.dock_tabs.current_key(), 'page')

    def test_the_toolbar_button_beside_import_starts_a_new_design_and_page_setup_stays_in_the_file_menu(self):
        from cutline import icons
        from cutline.design_tools import COMMAND_ICONS
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        button = design.new_button
        doc_tools = design.save_button.get_parent()
        self.assertIs(button.get_parent(), doc_tools)
        row = []
        child = doc_tools.get_first_child()
        while child is not None:
            row.append(child)
            child = child.get_next_sibling()
        self.assertEqual(row, [design.save_button, design.import_button, button],
                         'with the document actions: after Save and Import, before Undo')
        self.assertEqual(design.tools_bar.get_first_child(), doc_tools)
        self.assertEqual(button.get_tooltip_text(), 'New Design (Ctrl+N)\nStart a blank design.')
        design.set_selection(())
        self.assertEqual(design.selected_indices(), ())
        self.assertTrue(button.get_sensitive(), 'always enabled, selection or not')
        self.assertEqual(COMMAND_ICONS['new'].strokes, icons.ICONS['new'].strokes)
        # It does what File > New does: the New Document dialog chooses the page.
        with mock.patch.object(design, 'new_project') as new_project:
            button.emit('clicked')
        new_project.assert_called_once_with(None)
        # No toolbar button is left that looks like a new page and opens Page Setup instead.
        self.assertFalse(hasattr(design, 'page_setup_button'))
        self.assertFalse([child for child in row if 'Page Setup' in (child.get_tooltip_text() or '')])
        # Page Setup is still a command: File > Page Setup… (Ctrl+F1) selects its tab.
        design.open_panel('transform')
        self.assertNotEqual(design.dock_tabs.current_key(), 'page')
        design.menu_actions.activate_action('page-options', None)
        self.assertEqual(design.dock_tabs.current_key(), 'page')
        self.assertIn('page', design.shown_panels())

    def test_a_section_collapses_from_its_header_and_the_session_remembers(self):
        from cutline import gtk_controls
        self.addCleanup(gtk_controls.SECTION_STATE.clear)
        gtk_controls.SECTION_STATE.clear()
        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.open_panel('page')
        page = design.panel_scrolls['page'].get_child().get_child()
        section = page.sections['Registration Marks']
        self.assertEqual(section.get_label(), 'Registration Marks')
        self.assertTrue(section.get_expanded())
        self.assertIs(design.register.get_parent(), section.body, 'the controls under a heading are in its section')
        self.assertTrue(design.register.is_ancestor(section))
        section.set_expanded(False)
        self.assertFalse(section.get_expanded())
        # A collapsed Gtk.Expander takes its child out of the widget tree: the controls are hidden.
        self.assertFalse(design.register.is_ancestor(section), 'collapsing hides the controls')
        self.assertTrue(page.sections['Media Size'].get_expanded(), 'other sections stay open')
        self.assertEqual(gtk_controls.SECTION_STATE[('Page Setup', 'Registration Marks')], False)
        # Another window in this session starts with the section as it was left.
        later = self.make_window()
        later.on_edit_template()
        later_page = later.design.panel_scrolls['page'].get_child().get_child()
        self.assertFalse(later_page.sections['Registration Marks'].get_expanded())
        self.assertTrue(later_page.sections['Media Size'].get_expanded())
        later_page.sections['Registration Marks'].set_expanded(True)
        self.assertEqual(gtk_controls.SECTION_STATE[('Page Setup', 'Registration Marks')], True)
        # Properties' own sections collapse the same way, and a section's command opens it.
        design.commit((editor_model.Shape('Rectangle', 20, 20, 40, 30),), (0,))
        cut = design.panel_sections['line'].section
        self.assertTrue(cut.get_expanded())
        cut.set_expanded(False)
        design.open_panel('line')
        self.assertTrue(cut.get_expanded())

    def test_the_dock_tabs_fit_the_narrowest_window_by_scrolling(self):
        win = self.make_window()
        win.present()
        win.on_edit_template()
        design = win.design
        for _ in range(100):
            gui.GLib.MainContext.default().iteration(False)
        # The strips ask for no more width than the dock: tabs that do not fit scroll.
        for tabs in (design.dock_top, design.dock_tabs):
            header = tabs.get_first_child()
            self.assertEqual(header.get_css_name(), 'header')
            minimum = header.measure(gui.Gtk.Orientation.HORIZONTAL, -1)[0]
            self.assertLessEqual(minimum, 260, 'the strip never widens the dock')
            self.assertTrue(tabs.get_scrollable())
        labels = sum(design.dock_tabs.get_tab_label(design.panel_tabs[key]).get_parent().measure(
            gui.Gtk.Orientation.HORIZONTAL, -1)[1] for key in design.dock_tabs.keys)
        self.assertLess(minimum, labels, 'the strip asks for less than its tabs: the rest scrolls')
        self.assertLessEqual(design.dock.measure(gui.Gtk.Orientation.HORIZONTAL, -1)[0],
                             max(260, design._saved_sidebar_width), 'the dock asks for no more than before')
        design.open_panel('nesting')
        self.assertEqual(design.dock_tabs.current_key(), 'nesting')
        self.assertTrue(design.panel_tabs['nesting'].get_visible())

    def test_the_dock_tabs_mark_the_selected_tab_in_both_themes(self):
        import io
        from PIL import Image
        from cutline import appearance
        from cutline.gtk_controls import DockTabs
        if not gui.Gtk.init_check() or gui.Gdk.Display.get_default() is None:
            self.skipTest('a display is required to create GTK widgets')
        gui.Adw.init()
        gui._install_cut_settings_css(gui.Gdk.Display.get_default())   # as the main window does
        self.addCleanup(gui.apply_theme, 'System')
        for theme in ('Dark', 'Light'):
            colors = appearance.THEME_COLORS[theme]
            gui.apply_theme(theme)
            window = gui.Gtk.Window(default_width=260, default_height=120)
            self.addCleanup(window.destroy)
            tabs = DockTabs('Panels')
            for key in ('page', 'transform', 'replicate'):
                tabs.add(key, key.title(), gui.Gtk.Box())
            holder = gui.Gtk.Box(orientation=gui.Gtk.Orientation.VERTICAL, css_classes=['scc-design'])
            holder.append(tabs)
            window.set_child(holder)
            window.present()
            tabs.select('transform')
            context = gui.GLib.MainContext.default()
            for _ in range(200):
                context.iteration(False)
            snapshot = gui.Gtk.Snapshot()
            gui.Gtk.WidgetPaintable.new(window).snapshot(snapshot, 260, 120)
            texture = window.get_renderer().render_texture(snapshot.to_node(), None)
            image = Image.open(io.BytesIO(texture.save_to_png_bytes().get_data())).convert('RGB')

            def colour(x, y):
                return '#%02x%02x%02x' % image.getpixel((int(x), int(y)))

            with self.subTest(theme=theme):
                selected = tabs.get_tab_label(tabs.page('transform')).get_parent()
                other = tabs.get_tab_label(tabs.page('page')).get_parent()
                placed, box = selected.compute_bounds(window)
                self.assertTrue(placed)
                marker = colour(box.get_x() + box.get_width() / 2, box.get_y() + box.get_height() - 1)
                face = colour(box.get_x() + 2, box.get_y() + 2)
                placed, box_other = other.compute_bounds(window)
                strip = colour(box_other.get_x() + 2, box_other.get_y() + box_other.get_height() - 1)
                self.assertEqual(marker, colors['accent'], 'the selected tab is underlined in the accent')
                self.assertEqual(face, colors['panel'], 'the selected tab is a lighter block')
                self.assertEqual(strip, colors['header'], 'the rest of the strip is on the header colour')
                self.assertGreaterEqual(appearance.contrast(marker, strip), 3.0)
                self.assertGreaterEqual(appearance.contrast(marker, face), 3.0)
                # The tab text: the theme's text on the selected tab, its dim text on the strip, both at 4.5:1.
                self.assertGreaterEqual(appearance.contrast(colors['text'], colors['panel']), 4.5)
                self.assertGreaterEqual(appearance.contrast(colors['dim_text'], colors['header']), 4.5)
                spots = {colour(x, y) for x in range(int(box_other.get_x()), int(box_other.get_x() + box_other.get_width()))
                         for y in range(int(box_other.get_y()), int(box_other.get_y() + box_other.get_height() - 2))}
                self.assertIn(colors['dim_text'], spots, 'the other tab is lettered in the dim text')
                spots = {colour(x, y) for x in range(int(box.get_x()), int(box.get_x() + box.get_width()))
                         for y in range(int(box.get_y()), int(box.get_y() + box.get_height() - 2))}
                self.assertIn(colors['text'], spots, 'the selected tab is lettered in the text colour')
            window.destroy()

    def test_new_document_presets_create_the_page_they_name(self):
        from cutline import new_document
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        dialog = design.new_document_dialog
        self.assertTrue(dialog.get_visible(), 'a blank start offers New Document')
        self.assertEqual(design.dock_tabs.current_key(), 'page', 'Page Setup stays in its tab')
        self.assertEqual(dialog.tabs.keys, ['Recent', 'Cut Mats', 'Paper and Card', 'Print and Cut'])
        self.assertEqual(len(dialog.boxes['Recent'].get_selected_children()), 0, 'nothing created yet')
        self.assertEqual(dialog.current_preset().key, 'sheet:Letter', 'Letter is the first choice')
        # Every card makes the page it names: size, mat and marks.
        for group in ('Cut Mats', 'Paper and Card', 'Print and Cut'):
            for preset in new_document.presets()[group]:
                with self.subTest(preset=preset.name):
                    self.assertTrue(dialog.select(preset.key))
                    self.assertEqual(dialog.current_group(), group)
                    self.assertEqual((dialog.width.get_value(), dialog.height.get_value()), (preset.width, preset.height))
                    project = dialog.project()
                    self.assertEqual((project.width, project.height, project.mat), (preset.width, preset.height, preset.mat))
                    self.assertEqual(project.registration is not None, preset.registration)
                    self.assertEqual(project.shapes, ())
        dialog.select('mat:cameo-12x12')
        self.assertEqual(dialog.mat_keys[dialog.mat.get_selected()], 'cameo-12x12')
        self.assertEqual(dialog.project().width, 304.8)
        # Edited details still make a page, in the unit chosen, turned as asked.
        dialog.select('sheet:A4')
        dialog.units.set_selected(1)
        self.assertAlmostEqual(dialog.width.get_value(), 210 / 25.4, places=2)
        # The box shows inches to two places; the page stays the sheet named, to the millimetre.
        self.assertEqual((dialog.project().width, dialog.project().height), (210, 297))
        dialog.units.set_selected(0)
        self.assertEqual((dialog.project().width, dialog.project().height), (210, 297), 'mm, in, mm: still A4')
        self.assertAlmostEqual(dialog.width.get_value(), 210, places=6)
        dialog.units.set_selected(1)
        dialog.orientation.set_selected(1)
        self.assertAlmostEqual(dialog.width.get_value(), 297 / 25.4, places=2)
        self.assertEqual((dialog.project().width, dialog.project().height), (297, 210), 'turned in inches')
        dialog.units.set_selected(0)
        dialog.width.set_value(300)
        dialog.height.set_value(150)
        dialog.name.set_text('Banner')
        dialog.registration.set_active(True)
        self.assertEqual(dialog.orientation.get_selected(), 1)
        self.assertTrue(dialog.create_button.get_sensitive())
        dialog.width.set_value(0.5)
        self.assertFalse(dialog.create_button.get_sensitive(), "out of Page Setup's range")
        dialog.width.set_value(300)
        # A double-click or Enter on a card creates (child-activated); Create does the same.
        dialog.boxes['Paper and Card'].emit('child-activated', dialog.cards['sheet:A4'].get_parent())
        self.assertFalse(dialog.get_visible(), 'Create closes the dialog')
        self.assertEqual((design.project.width, design.project.height), (300, 150))
        self.assertIsNotNone(design.project.registration)
        self.assertEqual(design.project.shapes, ())
        self.assertEqual(design.source_name, 'Banner')
        # Recent remembers it, newest first, and the next dialog opens on it.
        self.assertEqual([(page.name, page.width, page.height, page.registration) for page in new_document.recent_pages()],
                         [('Banner', 300, 150, True)])
        again = design.new_project(None)
        self.assertEqual(again.current_group(), 'Recent')
        self.assertEqual(again.current_preset().name, 'Banner')
        self.assertEqual(again.project().width, 300)
        again.select('mat:portrait-8x12')
        again.create()
        self.assertEqual([page.name for page in new_document.recent_pages()], ['Portrait 8 × 12 in', 'Banner'])
        self.assertEqual(design.project.mat, 'portrait-8x12')
        third = design.new_project(None)
        third.select('recent:1')
        third.create()
        self.assertEqual([page.name for page in new_document.recent_pages()], ['Banner', 'Portrait 8 × 12 in'])
        # A changed design stays open, and the new one gets a tab of its own.
        design.commit((editor_model.Shape('Rectangle', 20, 20, 40, 30),), (0,))
        changed = design.document
        fourth = design.new_project(None)
        fourth.select('sheet:A4')
        fourth.name.set_text('Kept')
        with mock.patch.object(gui.Adw.AlertDialog, 'present') as asked:
            fourth.create()
        asked.assert_not_called()
        self.assertFalse(fourth.get_visible())
        self.assertIsNone(design.new_document_dialog)
        self.assertEqual((design.project.width, design.project.height, design.source_name), (210, 297, 'Kept'))
        self.assertIn(changed, design.designs)
        self.assertTrue(changed.history.current.shapes)

    def test_a_send_setting_keeps_the_focus_while_the_design_is_drawn_again(self):
        """PASSES ON BASE: written for the merge of zoro11031/cutline 4581401, which must keep what the fork already did."""
        win = self.make_window()
        win.present()
        win.stack.set_visible_child_name('layout')
        self.assertTrue(win.send_open)
        win.r_radius.grab_focus()
        before, project = win.get_focus(), win.design.project
        win.r_radius.set_value(win.r_radius.get_value() + 1)
        self.assertNotEqual(win.design.project, project)
        self.assertIs(win.get_focus(), before)

    def test_choosing_another_tab_shows_its_design_and_send_takes_that_one(self):
        win = self.make_window()
        design = win.design
        shapes = [editor_model.Shape('Rectangle', 20, 20, 40, 30), editor_model.Shape('Ellipse', 20, 20, 40, 30)]
        for name, shape in zip(('first', 'second'), shapes):
            design.open_document(editor_model.Project(200, 200, (shape,)), None, name)
        first, second = design.designs
        self.assertTrue(win.open_send_workspace())
        self.assertEqual((win.source_name, win.reviewed_document), ('second', second))
        design.show_design(first)
        self.assertFalse(win.send_open)
        self.assertTrue(win.open_send_workspace())
        self.assertEqual((win.source_name, win.reviewed_document), ('first', first))
        # Equal designs are still two designs.
        design.open_document(editor_model.Project(200, 200, (shapes[0],)), None, 'copy')
        self.assertFalse(win.send_open)
        self.assertTrue(win.open_send_workspace())
        self.assertEqual(win.source_name, 'copy')

    def test_new_document_card_layouts_make_the_marks_their_sheets_print(self):
        from cutline import layout_presets, new_document
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        dialog = design.new_document_dialog
        layouts = {**layout_presets.CARD_LAYOUTS, **layout_presets.BUILTIN}
        # Card Maker's borderless portrait sheet has its marks at 3.5 mm; the MTG Cameo sheets have their own arms.
        printed = {'default': (10, 8.0264), 'default-portrait': (3.5, None), 'mtg-cameo-letter': (10, 8.0264),
                   'mtg-cameo-a4': (10, 9.398)}
        for key, (inset, arm) in printed.items():
            with self.subTest(key):
                self.assertTrue(dialog.select(f'cards:{key}'))
                marks = job.build(**layouts[key].options()).marks   # what Send prints for the layout
                project = dialog.project()
                self.assertEqual(project.registration.on_page(project.width, project.height), marks)
                self.assertEqual(project.registration.inset_mm, inset)
                if arm is not None:
                    self.assertEqual(project.registration.length_mm, arm)
                self.assertIn(f'{inset:g} mm inset', dialog.summary.get_label(), 'the details say which marks')
        dialog.registration.set_active(False)
        self.assertIsNone(dialog.project().registration)
        dialog.select('print:Letter:portrait')
        self.assertEqual(dialog.project().registration.inset_mm, 10)
        # Created, the page has the layout's marks, and so does the page made again from Recent.
        dialog.select('cards:default-portrait')
        made = dialog.project().registration
        dialog.create()
        self.assertEqual(design.project.registration, made)
        again = design.new_project(None)
        self.assertEqual(again.current_preset().key, 'recent:0')
        self.assertEqual(again.project().registration, made)
        self.assertEqual([page.layout for page in new_document.recent_pages()], ['default-portrait'])
        again.close()

    def test_new_document_starts_on_the_designs_mat(self):
        """PASSES ON BASE: GTK's dialog already started on the design's mat (run against the base
        code); only Qt's lost it. This guards GTK through the same change made for Qt."""
        from cutline.gtk_new_document import NewDocumentDialog
        win = self.make_window()
        dialog = NewDocumentDialog(win, lambda _details: None, unit='mm', mat='cameo-12x12')
        self.addCleanup(dialog.destroy)
        self.assertEqual(dialog.mat_keys[dialog.mat.get_selected()], 'cameo-12x12')
        self.assertEqual(dialog.project().mat, 'cameo-12x12')

    def test_new_document_keeps_the_exact_size_when_focus_passes_through_a_box(self):
        """GTK sets a spin button to the value on view when focus leaves it: A4 in inches shows
        8.27 in, and passing through the box must not make the page 210.058 mm wide."""
        from cutline.gtk_new_document import NewDocumentDialog
        win = self.make_window()
        dialog = NewDocumentDialog(win, lambda _details: None, unit='mm')
        self.addCleanup(dialog.destroy)
        dialog.present()
        dialog.select('sheet:A4')
        dialog.units.set_selected(1)

        def settle():
            for _ in range(50):
                gui.GLib.MainContext.default().iteration(False)

        for box in (dialog.width, dialog.height):
            box.grab_focus()
            settle()
            dialog.name.grab_focus()
            settle()
        # Focus did pass through: each box now holds the two places it shows.
        self.assertEqual((round(dialog.width.get_value(), 9), round(dialog.height.get_value(), 9)), (8.27, 11.69))
        self.assertEqual((dialog.project().width, dialog.project().height), (210, 297))
        dialog.units.set_selected(0)
        self.assertAlmostEqual(dialog.width.get_value(), 210, places=6)
        self.assertAlmostEqual(dialog.height.get_value(), 297, places=6)

    def test_gtk_second_pass_panel_rail_origin_grid_fit_and_persistence(self):
        from cutline import config
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(config, 'CONFIG_DIR', Path(folder)):
            win = self.make_window()
            win.present()
            win.on_edit_template()
            design = win.design
            shapes = tuple(editor_model.Shape('Path', 10 + i * 20, 20, 63, 88,
                                              points=((0, 0), (1, 0), (1, 1), (0, 1))) for i in range(8))
            design.commit(shapes, (0,))

            # Eight identical shapes have distinguishable names in Objects.
            row_labels = []
            for idx in range(8):
                row = design.objects.get_row_at_index(idx + 1)  # row 0 is Layer 1
                lbl = row.get_child().get_last_child()
                row_labels.append(lbl.get_text())
            self.assertEqual(len(set(row_labels)), 8)
            self.assertTrue(row_labels[0].startswith('Path 1 · 63 × 88'))
            self.assertTrue(row_labels[7].startswith('Path 8 · 63 × 88'))

            # Properties follows the selection; a panel's command selects its tab.
            design.set_selection(())
            self.assertEqual(design.shown_panels(), ['page'])
            self.assertTrue(design.properties_empty.get_visible())
            design.set_selection((0,))
            self.assertEqual(design.shown_panels(), ['line', 'align', 'page'])
            design.open_panel('replicate')
            self.assertEqual(design.dock_tabs.current_key(), 'replicate')
            self.assertEqual(design.shown_panels(), ['line', 'align', 'replicate'])
            design.open_panel('page')
            self.assertEqual(design.shown_panels(), ['line', 'align', 'page'])

            # Interactive 3x3 Origin Grid updates rotation center.
            design.origin_cells[(0.0, 0.0)].emit('clicked')
            self.assertIsNotNone(design.rotation_center)
            self.assertAlmostEqual(design.rotation_center[0], design.project.shapes[0].x, places=3)

            # Inline rename + direct lock toggle.
            design.commit_inline_name(0, 'Card One')
            self.assertEqual(design.project.shapes[0].name, 'Card One')
            design.set_object_locked(1, True)
            self.assertTrue(design.project.shapes[1].locked)

            # Units and layout preferences persist.
            design.set_unit('in')
            self.assertIn('in', design.status.get_text())
            design.set_sidebar_visible(False)
            saved = config.load_design_ui()
            self.assertEqual(saved['units'], 'in')
            self.assertTrue(saved['sidebar_collapsed'])

            # Distinct fit actions and Page Focus execute cleanly without changing physical mat.
            design.canvas.fit_mat()
            design.canvas.fit_page()
            design.canvas.fit_selection()
            orig_mat = design.project.mat
            design.toggle_page_focus()
            self.assertFalse(design.show_mat.get_active())
            self.assertEqual(design.project.mat, orig_mat)
            design.toggle_page_focus()
            self.assertTrue(design.show_mat.get_active())
            self.assertEqual(design.fields['x'].get_digits(), 3)
            self.assertIsInstance(design.lock_aspect, gui.Gtk.Switch)

    def test_tested_preset_checkbox_in_gtk_cut_settings_and_send_dialog(self):
        win = self.make_window()
        win.r_skip.set_text("4")
        # A derived user preset initially shows the offcut summary hint and unchecked toggle.
        presets.save_blade_settings(presets.STARTING_NAME, new_name="Derived Cardstock",
                                    force=26, speed=4, depth=6, passes=2)
        win.refresh_preset_choices("Derived Cardstock")
        win._load_materials()
        win.on_preset()
        win.rebuild()
        self.assertFalse(win.r_preset_tested.get_active())
        self.assertTrue(win.r_preset_tested.get_sensitive())
        self.assertIn("offcut", win.summary_note.get_label())

        win.r_preset_tested.set_active(True)
        self.assertIn("Derived Cardstock", config.tested_presets())
        self.assertEqual(win.summary_note.get_label(), "")
        self.assertEqual(gui.confirmation.build_send_confirmation(win.job, ("auto", None)).untested_presets, ())

        win.r_preset_tested.set_active(False)
        self.assertNotIn("Derived Cardstock", config.tested_presets())
        self.assertIn("offcut", win.summary_note.get_label())

        # Send dialog shows the checkbox when untested, and persists it only on Cut (not Cancel).
        presented = []
        with mock.patch.object(gui.Adw.AlertDialog, "present", lambda dlg, _parent: presented.append(dlg)), \
             mock.patch.object(win, "wireless_ready", return_value=True), \
             mock.patch.object(win, "_connection", return_value=("auto", "/dev/usb/lp0", None)), \
             mock.patch.object(gui.cutters, "usb_refusal", return_value=""):
            win.on_cut()
        self.assertEqual(len(presented), 1)
        extra = presented[0].get_extra_child()
        self.assertIsInstance(extra, gui.Gtk.Box)
        check = extra.get_first_child()
        self.assertIsInstance(check, gui.Gtk.CheckButton)
        check.set_active(True)

        # Cancel leaves preset untested.
        win._cut_response(presented[0], "cancel", win.job, ("auto", "/dev/usb/lp0", None), False, None,
                          check, ("Derived Cardstock",))
        self.assertNotIn("Derived Cardstock", config.tested_presets())

        # Confirming Cut marks it tested and clears the summary note.
        with mock.patch.object(win, "wireless_ready", return_value=True), \
             mock.patch.object(win, "_connection", return_value=("auto", "/dev/usb/lp0", None)), \
             mock.patch.object(gui.cutters, "usb_refusal", return_value=""), \
             mock.patch.object(gui.threading, "Thread") as thread_cls:
            win._cut_response(presented[0], "cut", win.job, ("auto", "/dev/usb/lp0", None), False, None,
                              check, ("Derived Cardstock",))
        thread_cls.assert_called_once()
        self.assertIn("Derived Cardstock", config.tested_presets())
        self.assertTrue(win.r_preset_tested.get_active())
        self.assertEqual(win.summary_note.get_label(), "")

        # Measured presets are checked and insensitive.
        win.lock_job_controls(False)
        win._sending = False
        win.active_job = None
        presets.save_tested_settings("Measured Gtk Stock", gui.graphtec.CutSettings(force=22, speed=5, depth=5, passes=2),
                                     win._text(win.r_cutter))
        win.refresh_preset_choices("Measured Gtk Stock")
        win._load_materials()
        win.on_preset()
        self.assertTrue(win.r_preset_tested.get_active())
        self.assertFalse(win.r_preset_tested.get_sensitive())

    def test_gtk_startup_auto_connects_sole_known_bluetooth_cutter_only_when_no_usb(self):
        classic = ("bluetooth", "AA:BB:CC:00:11:22")
        other = ("ble", "C0:00:00:00:00:01")
        listing = {classic: "CAMEO 4-1234 · Bluetooth Classic · AA:BB:CC:00:11:22"}
        device = graphtec.device_by_name("Silhouette Cameo 4")
        app = self.make_window().get_application()

        def fresh_window(usb_records):
            with mock.patch.object(gui.transport, "usb_endpoints", return_value=usb_records), \
                 mock.patch.object(cutters, "wireless_choices", return_value={}):
                w = gui.Window(app)
                self.addCleanup(w.destroy)
                with mock.patch.object(w, "on_refresh_status"):
                    w.refresh_usb()
                return w

        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(config, "CONFIG_DIR", Path(folder)), \
             mock.patch.object(gui.transport, "open_transport", side_effect=gui.transport.NotFound("offline")), \
             mock.patch.object(cutters, "wireless_choices", return_value={}):
            # 1. Unknown cutter on startup does not auto-connect; verified connection remembers it.
            with mock.patch.object(gui.transport, "usb_endpoints", return_value=[]):
                first = fresh_window([])
                with mock.patch.object(first, "on_refresh_status") as refresh:
                    first._wireless_done(listing)
                refresh.assert_not_called()
                self.assertNotIn(classic, config.known_wireless_cutters())

                fake_link = mock.MagicMock(device=device)
                fake_link.__enter__.return_value = fake_link
                fake_link.status_and_tools.return_value = ("ready", ())
                fake_link.firmware_version.return_value = "1.15"
                with mock.patch.object(cutters, "open_link", return_value=fake_link), \
                     mock.patch.object(gui.threading, "Thread", side_effect=lambda target, daemon=True: types.SimpleNamespace(start=target)), \
                     mock.patch.object(gui.GLib, "idle_add", side_effect=lambda fn, *a: fn(*a)):
                    first.r_bluetooth.set_selected(1)
                self.assertIn(classic, config.known_wireless_cutters())

            # 2. Next startup with no USB and only that known Bluetooth cutter auto-connects.
            with mock.patch.object(gui.transport, "usb_endpoints", return_value=[]):
                second = fresh_window([])
                fake_link = mock.MagicMock(device=device)
                fake_link.__enter__.return_value = fake_link
                fake_link.status_and_tools.return_value = ("ready", ())
                fake_link.firmware_version.return_value = "1.15"
                with mock.patch.object(cutters, "open_link", return_value=fake_link), \
                     mock.patch.object(gui.threading, "Thread", side_effect=lambda target, daemon=True: types.SimpleNamespace(start=target)), \
                     mock.patch.object(gui.GLib, "idle_add", side_effect=lambda fn, *a: fn(*a)):
                    second._wireless_done(listing)
                self.assertEqual(second._automatic_endpoint(), classic)
                self.assertEqual(second.verified_wireless, classic)
                self.assertTrue(second.wireless_ready())

            # 3. USB cutter present -> does not auto-connect to Bluetooth.
            with mock.patch.object(gui.transport, "usb_endpoints", return_value=[(device, "", (1, 2))]):
                with_usb = fresh_window([(device, "", (1, 2))])
                with mock.patch.object(with_usb, "on_refresh_status") as refresh:
                    with_usb._wireless_done(listing)
                refresh.assert_not_called()
                self.assertEqual(with_usb._automatic_endpoint(), (1, 2))

            # 4. Multiple Bluetooth cutters -> does not auto-connect.
            with mock.patch.object(gui.transport, "usb_endpoints", return_value=[]):
                two_bt = fresh_window([])
                with mock.patch.object(two_bt, "on_refresh_status") as refresh:
                    two_bt._wireless_done({**listing, other: "CAMEO 5 · Bluetooth LE · C0:00:00:00:00:01"})
                refresh.assert_not_called()

            # 5. Later refresh after empty startup does not auto-connect.
            with mock.patch.object(gui.transport, "usb_endpoints", return_value=[]):
                later = fresh_window([])
                with mock.patch.object(later, "on_refresh_status") as refresh:
                    later._wireless_done({})
                    later._wireless_done(listing)
                refresh.assert_not_called()

    def test_phase3_ux_send_by_surfacing_and_unexported_sticker_handoff(self):
        from io import StringIO
        from cutline import importer

        win = self.make_window()
        win.present()
        two_color = importer.load_svg(StringIO(
            '<svg xmlns="http://www.w3.org/2000/svg" width="279.4mm" height="215.9mm" '
            'viewBox="0 0 279.4 215.9">'
            '<rect x="50" y="50" width="30" height="30" stroke="#ff0000" fill="none"/>'
            '<rect x="100" y="50" width="30" height="30" stroke="#0000ff" fill="none"/></svg>'))
        win.set_artwork(two_color, "tokens.svg")
        self.assertTrue(win.send_modes.get_visible())
        win.r_send_mode.set_selected(1)  # Line
        self.assertEqual(len(win._send_rows), 2)
        self.assertTrue(all(row[2].get_active() for row in win._send_rows))
        self.assertEqual(win.job.blocked, [])

        win.on_edit_template(blank=True)
        design = win.design
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "token.png"
            make_image(image)
            with mock.patch.object(design, "file_dialog", side_effect=lambda _t, opened, **_: opened(image)):
                design.place_sticker()
            self.assertFalse(win.send_from_design())
            self.assertFalse(win.send_open)
            self.assertIn("Export Print & Cut", design.status.get_text())

    def test_canvas_double_click_edits_text_and_switches_to_point_edit(self):
        win = self.make_window()
        win.on_edit_template(blank=True)
        design = win.design
        rect = editor_model.Shape('Rectangle', 30, 30, 40, 30)
        text = editor_model.Shape(
            'Path',
            x=120.0, y=30.0, width=40.0, height=25.0,
            points=((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)),
            text=editor_model.TextSpec('Hello', 'DejaVu Sans', 12),
        )
        design.commit((rect, text), ())
        with mock.patch.object(design.canvas, 'viewport', return_value=(0.0, 0.0, 2.0)):
            with mock.patch.object(design, 'text_dialog') as edit_text:
                design.pick_polygon_point(None, 2, 140.0 * 2.0, 42.0 * 2.0)
            edit_text.assert_called_once_with()
            self.assertEqual(design.selected_indices(), (1,))
            self.assertEqual(design.active_tool, 'Select')

            design.pick_polygon_point(None, 2, 50.0 * 2.0, 45.0 * 2.0)
            self.assertEqual(design.selected_indices(), (0,))
            self.assertEqual(design.active_tool, 'Point Edit')

            design.pick_polygon_point(None, 2, 5.0 * 2.0, 5.0 * 2.0)
            self.assertEqual(design.active_tool, 'Select')

    def test_canvas_context_menu_selects_unselected_shape_and_compact_footer(self):
        win = self.make_window()
        win.present()
        win.on_edit_template()
        design = win.design
        rect = editor_model.Shape('Rectangle', 30, 30, 40, 30)
        text = editor_model.Shape(
            'Path',
            x=120.0, y=30.0, width=40.0, height=25.0,
            points=((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)),
            text=editor_model.TextSpec('Hello', 'DejaVu Sans', 12),
        )
        design.commit((rect, text), ())

        def collect_labels(menu_model):
            found = []
            for i in range(menu_model.get_n_items()):
                label = menu_model.get_item_attribute_value(i, 'label')
                if label is not None:
                    found.append(label.get_string())
                for link in ('section', 'submenu'):
                    child = menu_model.get_item_link(i, link)
                    if child is not None:
                        found.extend(collect_labels(child))
            return found

        with mock.patch.object(design.canvas, 'viewport', return_value=(0.0, 0.0, 2.0)):
            design.point_context(None, 1, 50.0 * 2.0, 45.0 * 2.0)
            self.assertEqual(design.selected_indices(), (0,))
            popover = design._canvas_context_menu
            self.assertIsInstance(popover, gui.Gtk.PopoverMenu)
            labels = collect_labels(popover.get_menu_model())
            for expected in ('Cut', 'Copy', 'Paste', 'Paste in Front', 'Duplicate', 'Delete',
                             'Group', 'Ungroup', 'Arrange', 'Bring to Front', 'Bring Forward',
                             'Send Backward', 'Send to Back', 'Lock / Unlock',
                             'Convert to Path', 'Detach Lines'):
                self.assertIn(expected, labels)
            self.assertNotIn('Edit Text…', labels)
            popover.popdown()

            design.point_context(None, 1, 140.0 * 2.0, 42.0 * 2.0)
            self.assertEqual(design.selected_indices(), (1,))
            text_labels = collect_labels(design._canvas_context_menu.get_menu_model())
            self.assertIn('Edit Text…', text_labels)
            design._canvas_context_menu.popdown()

        with mock.patch.object(win, 'get_width', return_value=900):
            design._update_footer_compact()
            self.assertFalse(design.tool_hint.get_visible())
            self.assertEqual(design.status.get_xalign(), 0.0)
            design.tool.set_selected(design.tools.index('Point Edit'))
            self.assertTrue(design.tool_hint.get_visible())
            self.assertEqual(design.status.get_xalign(), 1.0)
            design.tool.set_selected(design.tools.index('Select'))
            self.assertFalse(design.tool_hint.get_visible())
            self.assertEqual(design.status.get_xalign(), 0.0)
        with mock.patch.object(win, 'get_width', return_value=1280):
            design._update_footer_compact()
            self.assertTrue(design.tool_hint.get_visible())
            self.assertEqual(design.status.get_xalign(), 1.0)

    def test_sheet_preview_shows_calibration_start_offset_and_minimum_height(self):
        import cairo
        from io import StringIO
        from cutline import verify

        preview = self.make_window().preview
        art = importer.load_svg(StringIO(DROP_SVG))  # 30 x 20 mm at (10, 10)
        plan = job.build(imported=art, use_document_page=True, registration=False,
                         offset_mm=(1, 2), start_offset_mm=(3, 5), min_start_y_mm=30)
        self.assertFalse(plan.blocked)
        cut = verify.decode(plan.stream).trimmed().path_bboxes()[0]
        self.assertEqual((cut.x, cut.y), (14, 30))  # 10 + 1 calibration + 3 right; minimum sets the top
        preview.set_job(plan)
        image = cairo.ImageSurface(cairo.FORMAT_RGB24, 3200, 2400)
        cr = cairo.Context(image)
        preview.draw_sheet(cr, 3200, 2400)
        image.flush()
        data, stride = image.get_data(), image.get_stride()

        def ink(x_mm, y_mm):
            x, y = map(int, cr.user_to_device(x_mm, y_mm))
            pos = y * stride + x * 4
            return min(data[pos:pos + 3]) < 150

        self.assertTrue(ink(cut.x, cut.y + cut.h / 2))
        self.assertTrue(ink(cut.x + cut.w / 2, cut.y))
        self.assertFalse(ink(25, 12))  # not also in the old, calibration-only position

    def test_a_destroyed_window_takes_its_timers_with_it(self):
        """The USB and wireless timers each refer to the window. They were removed in handlers of
        its "destroy" signal, which GTK 4 emits only once nothing refers to the window, so they
        ran on, and held it, for the rest of the process (cutline#77)."""
        from gi.repository import GLib

        started = []
        add = GLib.timeout_add_seconds

        def recording(*args, **kwargs):
            started.append(add(*args, **kwargs))
            return started[-1]

        with mock.patch.object(gui.GLib, 'timeout_add_seconds', recording):
            win = self.make_window()
        context = GLib.MainContext.default()
        self.assertTrue(started, 'the window starts its USB and wireless timers')
        win.design.show_message("Cut file opened")
        started.append(win.design._notice_timer_id)
        with mock.patch.object(win.design.dock, "get_height", return_value=500):
            win.design._on_dock_split()
        started.append(win.design._split_save_id)
        self.assertEqual([source for source in started if context.find_source_by_id(source) is None], [])
        win.destroy()
        self.assertEqual([source for source in started if context.find_source_by_id(source) is not None], [],
                         'a timer of a destroyed window is still running')

    def test_layer_options_is_destroyed_with_its_window(self):
        """Layer Options is a window of its own, and GTK keeps every toplevel until it is destroyed.
        Hiding it did not do that, and neither did destroying the window it belongs to (cutline#77)."""
        win = self.make_window()
        win.on_edit_template()
        options = win.design.layer_details
        toplevels = gui.Gtk.Window.get_toplevels()

        def listed():
            return any(toplevels.get_item(i) == options for i in range(toplevels.get_n_items()))

        self.assertTrue(listed())
        win.destroy()
        self.assertFalse(listed(), 'Layer Options is still one of GTK\'s toplevels')

    def test_a_row_the_objects_list_drops_is_freed(self):
        """Every refresh of the Objects list drops its rows and builds new ones. An object's row
        stayed alive for good: its drop handler held the row's own box, a ring through GTK that
        Python cannot collect, and through the handler the whole workspace (cutline#77)."""
        import gc

        win = self.make_window()
        win.on_edit_template()
        design = win.design
        design.history = editor_model.History(editor_model.Project(
            215.9, 279.4, (editor_model.Shape('Rectangle', 20, 20, 30, 30),)))
        design.refresh_objects()
        row = design.objects.get_row_at_index(1)   # row 0 is Layer 1
        self.assertEqual(row._object_entry, ('shape', 0))
        freed = []
        watch = row.get_child().weak_ref(freed.append, "the row's box")
        del row
        design.refresh_objects()
        gc.collect()
        self.assertEqual(freed, ["the row's box"], watch)


@unittest.skipUnless(gui is not None, 'GTK and PyGObject are required')
class TestMachineCalibrationGtk(unittest.TestCase):
    setUp = TestDesignWorkspace.setUp
    make_window = TestDesignWorkspace.make_window

    def test_distance_readings_belong_to_one_cutter_and_are_added_once(self):
        from contextlib import nullcontext
        from cutline import calibration
        from tests.test_calibration import SimulatedCutter

        class Now:
            def __init__(self, target, daemon=None):
                self.target = target

            def start(self):
                self.target()
        held = calibration.MachineCalibration(0, 0, -50, 0)
        cutters = {(1, 2): SimulatedCutter("Silhouette Cameo 4", held), (1, 3): SimulatedCutter("Silhouette Cameo 5"),
                   (1, 4): SimulatedCutter("Silhouette Cameo 5")}
        win = self.make_window()
        with mock.patch.object(gui.threading, "Thread", Now), \
             mock.patch.object(gui.GLib, "idle_add", lambda fn, *a: fn(*a)), \
             mock.patch.object(gui.cutters, "open_link", side_effect=lambda c, *_a: nullcontext(cutters[c[1]])), \
             mock.patch.object(gui.transport, "usb_endpoints", return_value=[
                 (cutter.device, "", address) for address, cutter in cutters.items()]), \
             mock.patch.object(win, "on_refresh_status"), mock.patch.object(win, "toast") as toast, \
             mock.patch.object(win, "_machine_confirm", side_effect=lambda _kind, then, *_a, **_k: then()):
            win.refresh_usb()
            for first, second, read in ((1, 2, True), (2, 3, False)):
                with self.subTest(first=first, read=read):
                    win.r_bluetooth.set_selected(first)
                    if read:
                        win.read_machine_calibration()
                        self.assertEqual(win._machine_cal, held)
                    win.r_machine_across.set_value(203)
                    win.r_machine_refine_across.set_value(203)
                    win.update_machine_calibration()
                    self.assertEqual(win.r_machine_across.get_value(), 203, "the same cutter keeps them")
                    win.r_bluetooth.set_selected(second)
                    self.assertEqual((win.r_machine_across.get_value(), win.r_machine_refine_across.get_value()),
                                     (200, 200))
            # A save that failed after its write is not added again.
            win.r_bluetooth.set_selected(1)
            win.r_machine_refine_across.set_value(200.5)
            win.store_machine_calibration("distance", refine=True)
            self.assertEqual((cutters[1, 2].stored, toast.call_args.args[0]),
                             (held, gui.MACHINE_CALIBRATION["unread"]), "nothing is added to values never read")
            win.read_machine_calibration()
            cutter = cutters[1, 2]
            win.r_machine_refine_across.set_value(200.5)
            with mock.patch.object(calibration, "_settle", side_effect=ValueError("The cutter stayed busy.")):
                win.store_machine_calibration("distance", refine=True)
            self.assertEqual(cutter.stored.stretch_x, -75, "the write went through")
            cutter.busy = 0
            cutter.replies.clear()
            win.store_machine_calibration("distance", refine=True)
            self.assertEqual(cutter.stored.stretch_x, -75)
            self.assertEqual(toast.call_args.args[0], gui.MACHINE_CALIBRATION["changed"])

    def test_reads_stores_resets_and_cuts_through_the_cutter(self):
        from contextlib import nullcontext
        from cutline.calibration import MachineCalibration
        from tests.test_calibration import SimulatedCutter
        win = self.make_window()
        cutter = SimulatedCutter(stored=MachineCalibration(10, -6, 0, 0))

        class Now:
            def __init__(self, target, daemon=None):
                self.target = target

            def start(self):
                self.target()

        confirmed = []

        def confirm(kind, then, label, *, body=None, destructive=False, heading=None):
            confirmed.append((kind, label, body, destructive))
            headings.append(heading)
            then()

        headings = []
        with mock.patch.object(gui.threading, "Thread", Now), \
             mock.patch.object(gui.GLib, "idle_add", lambda fn, *a: fn(*a)), \
             mock.patch.object(gui.cutters, "open_link", return_value=nullcontext(cutter)), \
             mock.patch.object(gui.cutters, "usb_refusal", return_value=""), \
             mock.patch.object(win, "_connection", return_value=("auto", (1, 2))), \
             mock.patch.object(win, "_machine_confirm", side_effect=confirm), \
             mock.patch.object(win, "toast") as toast:
            win.read_machine_calibration()
            self.assertIn("X +0.50 mm", win.machine_status.get_subtitle())
            self.assertIn("A–B 200.0 mm", win.machine_status.get_subtitle())
            win.r_machine_x.set_value(-0.5)
            win.store_machine_calibration("offset")
            self.assertEqual(cutter.stored.offset_x, 0)
            self.assertEqual(toast.call_args.args[0], gui.MACHINE_CALIBRATION["stored"])
            self.assertIn("+0.50 → +0.00 mm", confirmed[-1][2])
            win.r_machine_along.set_value(198.5)
            win.store_machine_calibration("distance")
            self.assertEqual(cutter.stored.stretch_y, 76)
            # The distances are exact readings. What was saved stays in the fields, and saving it
            # again asks nothing: it is not added a second time.
            self.assertAlmostEqual(win.r_machine_along.get_value(), 198.5, places=1)
            asked = len(confirmed)
            win.store_machine_calibration("distance")
            self.assertEqual(len(confirmed), asked)
            self.assertEqual(toast.call_args.args[0], gui.MACHINE_CALIBRATION["distance_unchanged"])
            self.assertEqual(cutter.stored.stretch_y, 76)
            # The live readout is the reading's own scale, not that on top of the stored +0.76 %.
            win.r_machine_along.set_value(199)
            self.assertIn("along +0.50 %", win.machine_distance_preview.get_subtitle())
            win.r_machine_along.set_value(198.5)
            # Studio ruler (absolute) mode prefills the stored offset and writes directly. The
            # switch is the offset's alone: a distance typed and not saved is left as it is.
            win.r_machine_along.set_value(197)
            win.r_machine_absolute.set_active(True)
            self.assertAlmostEqual(win.r_machine_y.get_value(), -0.3, places=2)
            self.assertAlmostEqual(win.r_machine_along.get_value(), 197, places=1)
            win.r_machine_x.set_value(0.25)
            win.store_machine_calibration("offset")
            self.assertEqual(cutter.stored.offset_x, 5)
            # As an exact total the default value is a change: it is stored, with the usual question.
            win.r_machine_y.set_value(0)
            win.store_machine_calibration("offset")
            self.assertEqual(confirmed[-1][1::2], ("Save Offset", False))
            self.assertEqual(cutter.stored, MachineCalibration(5, 0, 0, 76))
            # Reported 2026-12-13: with 200 mm in both fields Save Distance refused, although the
            # cutter held a distance adjustment. 200 mm is the default and is stored as that, with
            # the usual question, whichever way the offset's switch is set. The offset is kept.
            win.r_machine_absolute.set_active(False)
            self.assertAlmostEqual(win.r_machine_along.get_value(), 197, places=1)
            win.r_machine_along.set_value(200)
            win.store_machine_calibration("distance")
            self.assertEqual(confirmed[-1][1::2], ("Save Distance", False))
            self.assertIn("It holds A–B 200.0 mm, 1–2 198.5 mm now. This replaces both.", confirmed[-1][2])
            self.assertEqual(cutter.stored, MachineCalibration(5, 0, 0, 0))
            asked = len(confirmed)
            win.store_machine_calibration("distance")
            self.assertEqual(len(confirmed), asked)
            self.assertEqual(toast.call_args.args[0], gui.MACHINE_CALIBRATION["distance_unchanged"])
            win.r_machine_across.set_value(201)
            win.store_machine_calibration("distance")
            self.assertEqual(cutter.stored, MachineCalibration(5, 0, -50, 0))
            # Lines cut again with that adjustment stored are measured through it. The adjusted
            # measurement is added to it, once: its fields go back to 200 mm, which adds nothing,
            # and the readings above now say what the cutter holds.
            # It is added whichever way the offset's switch is set.
            self.assertEqual(len(win.machine_buttons), 7)       # its button is busy and idle with the rest
            win.r_machine_absolute.set_active(True)
            asked = len(confirmed)
            win.store_machine_calibration("distance", refine=True)
            self.assertEqual(len(confirmed), asked)
            self.assertEqual(toast.call_args.args[0], gui.MACHINE_CALIBRATION["nothing_measured"])
            win.r_machine_refine_across.set_value(200.5)
            self.assertIn("across -0.75 %", win.machine_refine_preview.get_subtitle())
            win.store_machine_calibration("distance", refine=True)
            self.assertEqual(confirmed[-1][1::2], ("Add to Distance", False))
            self.assertEqual(headings[-1], gui.MACHINE_CALIBRATION["refine_confirm"])
            self.assertIn("across -0.50 % → -0.75 %", confirmed[-1][2])
            self.assertEqual(cutter.stored, MachineCalibration(5, 0, -75, 0))
            # Every distance field is back at 200 mm: the exact 201 is no longer what is stored.
            fields = (win.r_machine_across, win.r_machine_along,
                      win.r_machine_refine_across, win.r_machine_refine_along)
            self.assertEqual([field.get_value() for field in fields], [200] * 4)
            self.assertIn("across -0.75 %", win.machine_refine_preview.get_subtitle())      # 200 mm on top of it
            win.r_machine_absolute.set_active(False)
            for field in fields:
                field.set_value(197)
            win.store_machine_calibration("reset")
            self.assertEqual(cutter.stored, MachineCalibration())
            self.assertEqual(toast.call_args.args[0], gui.MACHINE_CALIBRATION["reset_done"])
            self.assertEqual([field.get_value() for field in fields], [200] * 4)
            # Send's Feed Options are for Send's cuts. Left at Feed with a distance, they do not park a
            # calibration sheet below its last cut: it comes back to where it was loaded.
            win.r_end_position.set_selected(list(graphtec.END_POSITIONS).index("below"))
            win.r_feed.set_value(12)
            with mock.patch.object(cutter, "run", wraps=cutter.run) as run:
                win.cut_calibration_squares()
                win.cut_distance_lines()
            home = graphtec.frame(graphtec.return_to_start_commands(cutter.device))
            for call in run.call_args_list:
                sent = b"".join(step.data for step in call.args[0] if step.kind == "write")
                self.assertTrue(sent.endswith(home), sent[-40:])
            self.assertEqual(win.options()["end_feed_mm"], 12)
            # Both keep the link until the cutter has finished. Let go behind the last write, a Cameo 5
            # Alpha on Bluetooth LE was reported to cut A and B and never 1 and 2; why is not known.
            self.assertEqual([call.kwargs for call in run.call_args_list], [{"wait_done": True}] * 2)
            self.assertEqual(confirmed[-2][1], "Cut")
            self.assertTrue(confirmed[-2][3])
            self.assertIn("Force", confirmed[-2][2])
            # Unsupported model is refused before cutting.
            win.r_cutter.set_selected(
                [d.name for d in gui.graphtec.DEVICES].index("Silhouette Cameo 3"))
            count_before = len(confirmed)
            win.cut_calibration_squares()
            self.assertEqual(len(confirmed), count_before)
            self.assertIn("can't store a calibration", toast.call_args.args[0])

    def test_a_test_cut_keeps_the_link_until_the_cutter_has_finished(self):
        win = self.make_window()
        cutter = mock.MagicMock(can_read=True)
        cutter.status.return_value = "ready"
        cutter.run.return_value = 12
        link = mock.MagicMock()
        link.__enter__.return_value = cutter
        samples = mock.Mock(steps=("steps",), device=gui.graphtec.device_by_name("Silhouette Cameo 4"))

        class Now:
            def __init__(self, target, daemon=None):
                self.target = target

            def start(self):
                self.target()

        with mock.patch.object(gui.threading, "Thread", Now), \
             mock.patch.object(gui.GLib, "idle_add", lambda fn, *a: fn(*a)), \
             mock.patch.object(gui.cutters, "open_link", return_value=link), \
             mock.patch.object(gui.cutters, "usb_refusal", return_value=""), \
             mock.patch.object(win, "wireless_ready", return_value=True), \
             mock.patch.object(win, "toast") as toast:
            win._test_cut_response(None, "cut", samples, ("auto", (1, 2)))
        cutter.run.assert_called_once_with(samples.steps, wait_done=True)
        self.assertEqual(toast.call_args.args[0], "Test cut sent: 12 bytes")

    def test_software_offset_warning_and_clear(self):
        win = self.make_window()
        win.r_cal_x.set_value(0.5)
        win.on_save_calibration()
        self.assertTrue(win.machine_offset_warning.get_visible())
        win.clear_software_offset()
        self.assertFalse(win.machine_offset_warning.get_visible())
        self.assertEqual(gui.config.cut_offset(), (0.0, 0.0))


class TestOpenDialogs(unittest.TestCase):
    def test_svg_button_opens_a_filtered_file_dialog(self):
        window = mock.Mock(_job_locked=False, _sending=False)
        with mock.patch.object(gui.Gtk, 'FileDialog') as dialog:
            gui.Window.on_open_artwork(window)
        dialog.return_value.open.assert_called_once()
        filters = dialog.return_value.set_filters.call_args.args[0]
        self.assertEqual(filters.get_n_items(), 1)
        filt = filters.get_item(0)
        self.assertEqual(filt.get_name(), 'Cut templates (SVG, DXF, GSD, Studio3, 2MF, StencilCraft, embroidery)')
        for name, accepted in (('tokens.svg', True), ('TOKENS.SVG', True), ('pack.2MF', True), ('CARD.GSD', True),
                               ('rosette.StencilCraft', True), ('rose.PES', True), ('notes.txt', False)):
            entry = gui.Gio.FileInfo()
            entry.set_display_name(name)
            self.assertEqual(filt.match(entry), accepted)

    def test_pdf_button_opens_a_filtered_file_dialog(self):
        window = mock.Mock(_job_locked=False, _sending=False)
        with mock.patch.object(gui.Gtk, 'FileDialog') as dialog:
            gui.Window.on_pick_pdf(window)
        dialog.return_value.open.assert_called_once()
        filters = dialog.return_value.set_filters.call_args.args[0]
        self.assertEqual(filters.get_n_items(), 2)
        filt = filters.get_item(0)
        self.assertEqual(filt.get_name(), 'Print files')
        self.assertEqual(filters.get_item(1).get_name(), 'All files')
        dialog.return_value.set_default_filter.assert_called_once_with(filt)
        for name, mime, accepted in (
                ('Job.ZiP','application/octet-stream',True),
                ('Job.pdf','application/octet-stream',True),
                ('archive.zip','application/zip',True),
                ('vector.svg','image/svg+xml',False)):
            with self.subTest(name=name, mime=mime):
                entry = gui.Gio.FileInfo()
                entry.set_display_name(name)
                entry.set_content_type(mime)
                self.assertEqual(filt.match(entry), accepted)

    def test_a_failed_import_keeps_the_previous_artwork_and_job(self):
        previous = object()
        window = types.SimpleNamespace(imported=previous, toast=mock.Mock(), clear_bundle=mock.Mock(),
                                       _job_locked=False, _sending=False)
        window.load_artwork_file = types.MethodType(gui.Window.load_artwork_file, window)
        with mock.patch.object(gui.Gtk, 'FileDialog') as dialog, \
             mock.patch('cutline.importer.load', side_effect=ValueError('bad file')):
            gui.Window.on_open_artwork(window)
            callback = dialog.return_value.open.call_args.args[2]
            dialog.return_value.open_finish.return_value.get_path.return_value = '/tmp/invalid.svg'
            callback(dialog.return_value, mock.Mock())
        self.assertIs(window.imported, previous)
        window.toast.assert_called_once()

    def test_multipage_svg_prompts_then_loads_the_selected_page(self):
        path = Path("/tmp/multipage.svg")
        artwork = mock.Mock()
        window = types.SimpleNamespace(clear_bundle=mock.Mock(), set_artwork=mock.Mock(),
                                       _job_locked=False, _sending=False)
        window.load_artwork_file = types.MethodType(gui.Window.load_artwork_file, window)
        with mock.patch.object(gui.Adw, "AlertDialog") as dialog, \
             mock.patch.object(gui.Gtk, "SpinButton") as spin, \
             mock.patch.object(importer, "load", side_effect=[importer.InkscapePageRequired(3),
                                                            artwork]) as load:
            window.load_artwork_file(path)
            spin.new_with_range.assert_called_once_with(1, 3, 1)
            window.set_artwork.assert_not_called()
            spin.new_with_range.return_value.get_value_as_int.return_value = 2
            dialog.return_value.connect.call_args.args[1](dialog.return_value, "open")
        self.assertEqual(load.call_args_list, [mock.call(path, page=None), mock.call(path, page=2)])
        window.set_artwork.assert_called_once_with(artwork, "multipage.svg · Page 2")

    def test_group_assignments_keep_explicit_order_and_omit_disabled_rows(self):
        from cutline import actions

        def row(key, active, preset, holder, order):
            enabled = mock.Mock()
            enabled.get_active.return_value = active
            slot = mock.Mock()
            slot.get_selected.return_value = holder
            position = mock.Mock()
            position.get_value.return_value = order
            return key, None, enabled, preset, slot, position

        window = types.SimpleNamespace(_text=lambda value: value, _send_overrides={},
                                       _active_send_mode=lambda: "layer", _send_rows=[
            row("Cut", True, "Plain paper test", 1, 3),
            row("Guide", False, "Plain paper test", 0, 2),
            row("Score", True, "Pen, no blade", 2, 1),
        ])
        self.assertEqual(gui.Window._group_assignments(window), (
            actions.Assignment("Score", "Pen, no blade", 2),
            actions.Assignment("Cut", "Plain paper test", 1),
        ))

    def test_show_weed_settings_changes_visibility_only(self):
        window = types.SimpleNamespace(r_show_weed=mock.Mock(), _text=mock.Mock(),
            r_weed_border=mock.Mock(), r_weed_lines=mock.Mock(), weed_group=mock.Mock())
        window.r_weed_border.get_value.return_value = 3
        for mode, imported, visible in (("Auto", None, False), ("Auto", object(), True),
                                        ("Always", None, True), ("Never", object(), False)):
            with self.subTest(mode=mode, imported=bool(imported)):
                window._text.return_value = mode
                window.imported = imported
                gui.Window._update_weed_controls(window)
                # The group stays, so Show Weed Settings can be changed back; its values come and go.
                window.r_weed_border.set_visible.assert_called_with(visible)
                window.r_weed_lines.set_visible.assert_called_with(visible)
                window.r_weed_border.set_sensitive.assert_called_with(imported is not None)
        self.assertEqual(window.weed_group.set_visible.call_count, 0)
        self.assertEqual(window.r_weed_border.set_value.call_count, 0)

    def test_colorblind_preference_preserves_calibration(self):
        window = types.SimpleNamespace(preview=mock.Mock(), toast=mock.Mock())
        toggle = mock.Mock()
        toggle.get_active.return_value = True
        with mock.patch.object(gui.config, 'load_settings', return_value={'cut_offset_mm': [0.2, -0.1]}), \
             mock.patch.object(gui.config, 'save_settings') as save:
            gui.Window.on_colorblind_changed(window, toggle)
        window.preview.set_colorblind.assert_called_once_with(True)
        self.assertEqual(save.call_args.args[0],
                         {'cut_offset_mm': [0.2, -0.1], 'colorblind_mode': True})


@unittest.skipUnless(gui is not None, 'PyGObject is not installed')
class TestCutConfirmationGuard(unittest.TestCase):
    def test_a_checked_unchanged_idle_job_is_allowed(self):
        checked = job.build(offset_mm=(0, 0))
        self.assertFalse(checked.blocked)
        self.assertEqual(gui.cut_refusal(checked, checked, False), '')

    def test_a_changed_job_is_refused(self):
        first = job.build(offset_mm=(0, 0))
        changed = job.build(force=20, offset_mm=(0, 0))
        self.assertTrue(gui.cut_refusal(changed, first, False))

    def test_a_blocked_job_is_refused(self):
        checked = job.build(cutter='Silhouette Portrait', offset_mm=(0, 0))
        self.assertTrue(checked.blocked)
        self.assertTrue(gui.cut_refusal(checked, checked, False))

    def test_an_active_send_is_refused(self):
        checked = job.build(offset_mm=(0, 0))
        self.assertTrue(gui.cut_refusal(checked, checked, True))

    def test_no_job_is_refused(self):
        self.assertTrue(gui.cut_refusal(None, None, False))


@unittest.skipUnless(gui is not None, 'PyGObject is not installed')
class TestSheetRequestGuard(unittest.TestCase):
    def make_window(self, token):
        return types.SimpleNamespace(_sheet_token=token, pdf_bundle=None, job=None, checked_marks=None,
            pdf_check_state=gui.sheet_mod.RegistrationDecision.NONE, preview=mock.Mock(),
            sheet_result=mock.Mock(), rebuild=mock.Mock())

    def test_current_result_updates_artwork_and_measurement(self):
        token = object()
        window = self.make_window(token)
        report = gui.sheet_mod.SheetReport("print.pdf", 1, 279.4, 215.9, 200, [])
        gui.Window._sheet_done(window, report, [], b'png', token)
        self.assertIs(window.sheet_report, report)
        window.preview.set_pdf.assert_called_once_with(b'png', 279.4, 215.9)

    def test_stale_result_cannot_replace_the_current_preview(self):
        window = self.make_window(object())
        gui.Window._sheet_done(window, mock.Mock(marks=[], found=[]), [], b'old', object())
        window.preview.set_pdf.assert_not_called()
        window.rebuild.assert_not_called()
        self.assertFalse(window.preview.set_pdf.called)

    def test_stale_failure_cannot_clear_the_current_preview(self):
        window = self.make_window(object())
        gui.Window._sheet_failed(window, 'old failure', object())
        window.preview.set_pdf.assert_not_called()
        self.assertFalse(window.preview.set_pdf.called)

    def test_current_failure_clears_the_previous_preview(self):
        token = object()
        window = self.make_window(token)
        gui.Window._sheet_failed(window, 'bad PDF', token)
        window.preview.set_pdf.assert_called_once_with()
        self.assertIsNone(window.sheet_report)
