"""Exercise the Qt frontend without a display or a hardware cutter."""

from dataclasses import replace
import io
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from cutline import (actions, appearance, cli, config, corner_test, cutters, design_tools, editor_model, icons,
                     job, materials, path_edit, presets, sticker_trace, transport)
from tests.test_vector_editing import compound_project
from tests.test_sticker_print import make_image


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


DROP_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="80mm" viewBox="0 0 100 80"><rect x="10" y="10" width="30" height="20" fill="none" stroke="red"/></svg>'

TWO_LINE_DXF = "\n".join((
    "0", "SECTION", "2", "ENTITIES",
    "0", "LINE", "8", "0", "10", "10", "20", "10", "11", "40", "21", "10",
    "0", "LINE", "8", "0", "10", "10", "20", "20", "11", "10", "21", "50",
    "0", "ENDSEC", "0", "EOF", ""))
"""Two loose LINE entities, one horizontal and one vertical: what a CAD drawing is made of."""

try:
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QPalette, QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog, QLabel,
                                   QInputDialog, QMenu, QPushButton)
    from cutline import qt_controls, qt_gui
except ImportError:
    qt_gui = None


def delete_windows_after(test):
    """Delete every top-level widget when the test ends. deleteLater only queues
    a delete, and with no event loop running nothing carried it out, so windows
    piled up and each later test ran slower until a full run never finished.
    Sweeping all top-levels also takes windows a test forgot and widgets the
    code leaves unparented. Registered after the config patch, so it runs first."""
    def sweep():
        for widget in QApplication.topLevelWidgets():
            widget.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    test.addCleanup(sweep)


@unittest.skipIf(qt_gui is None, "Install PySide6 to run Qt frontend tests")
class TestQtFrontend(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # A step is never slow here, however busy the machine: a slow one waits for the handle to rest.
        steps = mock.patch.object(qt_controls.FormSlider, "SLOW", 1000)
        steps.start()
        self.addCleanup(steps.stop)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config_path = Path(folder.name)
        patcher = mock.patch.object(qt_gui.config, "CONFIG_DIR", self.config_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        device = qt_gui.graphtec.device_by_name("Silhouette Cameo 4")
        endpoint = mock.patch.object(transport, "usb_endpoints", return_value=[(device, "", (1, 2))])
        endpoint.start()
        self.addCleanup(endpoint.stop)
        # The tier stays offline even with a cutter on the bus: automatic tool
        # detection opens a link, so nothing may reach real hardware.
        offline = mock.patch.object(transport, "open_transport",
                                    side_effect=transport.NotFound("offline test"))
        offline.start()
        self.addCleanup(offline.stop)
        # Nor may a background refresh reach the radio (an LE scan, an inquiry).
        radio = mock.patch.object(cutters, "wireless_choices", return_value={})
        radio.start()
        self.addCleanup(radio.stop)
        delete_windows_after(self)
        self.window = qt_gui.Window()
        with mock.patch.object(self.window, "check_device"):
            self.window.refresh_usb()
        self.addCleanup(self.window.deleteLater)

    def test_scan_start_offset_is_kept_for_the_cutter_and_moves_the_next_jobs_scan(self):
        window = self.window
        right, down = (window.scan_offset_fields[key] for key in ("right", "down"))
        form = window.registration_form
        self.assertEqual((right.value(), down.value()), (0, 0))
        self.assertEqual((right.minimum(), right.maximum()), tuple(qt_gui.graphtec.SCAN_OFFSET_MM))
        self.assertIn(b"TB123,3918,5188,118,118\x03", window.job.stream)
        right.setValue(12.5)
        self.assertEqual(qt_gui.config.scan_offset(), (12.5, 0.0))
        self.assertIn(b"TB123,3918,5188,118,368\x03", window.job.stream)
        self.assertIn("Mark scan starts 12.5 mm right from default (Scan start offset).",
                      window.job.warnings)
        self.assertNotIn("scan_offset_mm", window.job_options(), "every job reads the saved one itself")
        window.offsets_toggle.setChecked(True)
        form = window.offsets_form
        self.assertTrue(form.isRowVisible(right) and form.isRowVisible(down))
        window.controls["auto_search"].setChecked(False)
        self.assertFalse(form.isRowVisible(right) or form.isRowVisible(down))
        window.controls["auto_search"].setChecked(True)
        self.assertTrue(form.isRowVisible(right) and form.isRowVisible(down))
        window.controls["registration"].setChecked(False)
        self.assertFalse(form.isRowVisible(right) or form.isRowVisible(down))
        window.controls["registration"].setChecked(True)
        with mock.patch.object(qt_gui.config, "save_scan_offset", side_effect=OSError("disk full")):
            down.setValue(4)
        self.assertEqual(window.last_message, "Scan start offset was not saved: disk full")
        self.assertEqual((right.value(), down.value()), (12.5, 0))
        self.assertIn(b"TB123,3918,5188,118,368\x03", window.job.stream)
        window.active_job = object()
        window.update_enabled_fields()
        self.assertFalse(right.isEnabled() or down.isEnabled())
        window.active_job = None
        window.update_enabled_fields()
        self.assertTrue(right.isEnabled() and down.isEnabled())

    def test_cut_start_offset_and_minimum_start_height_are_kept_and_move_the_next_job_without_a_scan(self):
        from cutline import verify
        window = self.window
        fields, form = window.start_shift_fields, window.offsets_form
        window.offsets_toggle.setChecked(True)
        right, down, min_y = (fields[key] for key in ("right", "down", "min_y"))
        self.assertEqual([field.value() for field in fields.values()], [0, 0, 0])
        self.assertEqual((right.minimum(), right.maximum()), tuple(qt_gui.graphtec.START_OFFSET_MM))
        self.assertEqual((min_y.minimum(), min_y.maximum()), tuple(qt_gui.graphtec.MIN_START_Y_MM))
        # Shown while scanning is on too: test cuts and calibration distance lines still use them.
        self.assertTrue(all(form.isRowVisible(field) for field in fields.values()))
        registered = window.job.stream
        window.controls["registration"].setChecked(False)
        self.assertTrue(all(form.isRowVisible(field) for field in fields.values()))

        def top_left():
            points = [point for path in verify.decode(window.job.stream).paths for point in path]
            return round(min(x for x, _ in points), 2), round(min(y for _, y in points), 2)

        left, top = top_left()
        right.setValue(3)
        down.setValue(5)
        self.assertEqual(qt_gui.config.start_offset(), (3.0, 5.0))
        self.assertEqual(window.job.blocked, [])
        self.assertEqual(top_left(), (round(left + 3, 2), round(top + 5, 2)))
        self.assertIn("The cuts start 3 mm right and 5 mm down of their usual place (Cut start offset).",
                      window.job.warnings)
        self.assertNotIn("start_offset_mm", window.job_options(), "every job reads the saved one itself")
        self.assertLess(top + 5, 30)
        min_y.setValue(30)
        self.assertEqual(qt_gui.config.min_start_y(), 30.0)
        self.assertEqual(top_left(), (round(left + 3, 2), 30.0))
        self.assertEqual(window.job.blocked, [])
        with mock.patch.object(qt_gui.config, "save_min_start_y", side_effect=OSError("disk full")):
            min_y.setValue(10)
        self.assertEqual(window.last_message, "Cut start offset was not saved: disk full")
        self.assertEqual([field.value() for field in fields.values()], [3, 5, 30])
        self.assertEqual(top_left(), (round(left + 3, 2), 30.0))
        window.active_job = object()
        window.update_enabled_fields()
        self.assertFalse(any(field.isEnabled() for field in fields.values()))
        window.active_job = None
        window.update_enabled_fields()
        self.assertTrue(all(field.isEnabled() for field in fields.values()))
        window.controls["registration"].setChecked(True)
        self.assertTrue(all(form.isRowVisible(field) for field in fields.values()))
        self.assertEqual([field.value() for field in fields.values()], [3, 5, 30])
        self.assertEqual(window.job.stream, registered)

    def test_checks_in_a_group_line_up(self):
        win = self.window
        win.send_advanced.disclosure.setChecked(True)
        QApplication.processEvents()
        checks = [win.blade[f] for f in ("software_overcut", "sharpen_corners")]
        win.blade["software_overcut"].setChecked(True)
        win.blade["sharpen_corners"].setChecked(False)
        QApplication.processEvents()
        box = {check.mapTo(win, check.rect().topLeft()).x() for check in checks}
        text = {check.caption.mapTo(win, check.caption.rect().topLeft()).x() for check in checks}
        self.assertEqual((len(box), len(text)), (1, 1))

    def test_everyday_cards_start_their_fields_at_one_x(self):
        window = self.window
        window.resize(1280, 800)
        window.show()
        QApplication.processEvents()
        root = window.tabs.widget()
        cutter = window.detected.mapTo(root, QPoint()).x()
        material = window.controls["preset"].mapTo(root, QPoint()).x()
        self.assertEqual(cutter, material)

    def test_card_action_sits_on_the_title_line_and_frees_its_row_when_hidden(self):
        window = self.window
        window.resize(1280, 800)
        window.show()
        QApplication.processEvents()
        box = window.settings_box
        holder = window.blade["holder"]
        action_top = window.material_guide.mapTo(box, QPoint()).y()
        action_bottom = action_top + window.material_guide.height()
        with_action = holder.mapTo(box, QPoint()).y()
        self.assertGreaterEqual(with_action, action_bottom)
        window.material_guide.hide()
        QApplication.processEvents()
        self.assertLessEqual(holder.mapTo(box, QPoint()).y(), with_action)

    def test_design_title_is_centered_on_the_window(self):
        window = self.window
        window.resize(1600, 800)
        window.show()
        window.open_design()
        QApplication.processEvents()
        design = window.design
        title = design.document_title
        header = title.center_on
        self.assertIsNotNone(header)
        text = title.text_rect()
        center = title.mapTo(header, text.center()).x()
        self.assertLessEqual(abs(center - header.width() // 2), 2)

    def test_linux_usb_permission_error_offers_inline_setup_and_flatpak_dialog(self):
        from cutline import linux_usb

        window = self.window
        self.assertFalse(window.usb_access_needed)
        self.assertFalse(window.usb_access_button.isVisibleTo(window))

        def run_sync(fn, cb):
            try:
                value = fn()
            except Exception as exc:
                cb(None, exc)
            else:
                cb(value, None)

        with mock.patch.object(linux_usb, "is_linux", return_value=True), \
                mock.patch.object(linux_usb, "can_install_via_pkexec", return_value=True), \
                mock.patch.object(window.tasks, "run", side_effect=run_sync), \
                mock.patch.object(window, "open_link",
                                  side_effect=transport.UsbPermissionError("Linux denied USB access")):
            window.check_device()

        self.assertTrue(window.usb_access_needed)
        self.assertEqual(window.connection_status.text(), linux_usb.BLOCKED_STATUS_TEXT)
        self.assertEqual(window.usb_access_button.text(), "Grant USB Access…")

        with mock.patch.object(linux_usb, "is_linux", return_value=True), \
                mock.patch.object(linux_usb, "can_install_via_pkexec", return_value=True), \
                mock.patch.object(window.tasks, "run", side_effect=run_sync), \
                mock.patch.object(linux_usb, "install_udev_rules",
                                  return_value=linux_usb.InstallResult("installed", "USB access granted.")) as install_fn, \
                mock.patch.object(window, "check_device") as recheck:
            window.setup_usb_access()

        install_fn.assert_called_once_with(method="pkexec")
        self.assertFalse(window.usb_access_needed)
        recheck.assert_called_once()

        with mock.patch.object(linux_usb, "is_linux", return_value=True), \
                mock.patch.object(linux_usb, "can_install_via_pkexec", return_value=False):
            dialog = window.build_usb_setup_dialog()
            self.assertIn("70-cutline.rules", dialog.command_box.toPlainText())
            dialog.copy_button.click()
            self.assertEqual(dialog.copy_button.text(), "Copy Command")
            self.assertEqual(window.last_message, "Command copied.")
            dialog.close()

    def test_design_panels_fit_the_dock_and_screen(self):
        window = self.window
        window.open_design()
        design = window.design
        window.resize(1200, 760)
        window.show()
        self.app.processEvents()
        for key in ("offset", "warp", "rhinestone", "emboss", "replicate", "nesting", "page"):
            with self.subTest(key=key):
                design.dock.open(key)
                self.app.processEvents()
                page = design.dock.tab(key)
                self.assertTrue(page.isVisible())
                self.assertIn(key, design.dock.shown())
                self.assertLessEqual(page.width(), design.dock.width())
                self.assertLessEqual(window.height(), window.screen().availableGeometry().height())
                design.dock.open("grid")
                self.assertFalse(page.isVisible())
                self.assertNotIn(key, design.dock.shown())

    def test_offset_replicate_and_nest_preview_the_result_until_applied(self):
        window = self.window
        window.open_design()
        design = window.design
        shapes = (editor_model.Shape("Rectangle", 30, 40, 20, 10), editor_model.Shape("Ellipse", 80, 40, 20, 20))
        design.replace_document(editor_model.Project(279.4, 215.9, shapes))
        design.refresh((0,))
        self.assertEqual(design.preview(), (), "no panel on view, no preview")

        design.dock.open("offset")
        self.assertEqual(editor_model.bounds(design.preview()), editor_model.geometry.Rect(29, 39, 22, 12))
        design.offset_distance.setValue(3)
        self.assertEqual(editor_model.bounds(design.preview()), editor_model.geometry.Rect(27, 37, 26, 16))
        self.assertEqual(design.project.shapes, shapes, "a preview never enters the design")
        design.offset_preview.setChecked(False)
        self.assertEqual(design.preview(), ())
        design.offset_preview.setChecked(True)
        design.offset_button.click()
        self.assertEqual(len(design.project.shapes), 3)
        self.assertEqual(design.preview(), (), "no preview right after Apply")
        design.offset_distance.setValue(1)
        self.assertTrue(design.preview(), "a change shows it again")
        design.dock.open("grid")  # another tab: Offset is off view
        self.assertEqual(design.preview(), (), "the panel left view")

        design.replace_document(editor_model.Project(279.4, 215.9, shapes))
        design.refresh((0,))
        design.dock.open("replicate")
        design.replicate_method.setCurrentIndex(design.replicate_method.findData("grid"))
        self.assertEqual(len(design.preview()), 3, "a 2 × 2 grid adds three copies")
        design.columns.setValue(3)
        self.assertEqual(len(design.preview()), 5)
        design.replicate_button.click()
        self.assertEqual(len(design.project.shapes), 2 + 5)
        design.dock.open("grid")

        design.replace_document(editor_model.Project(279.4, 215.9, shapes))
        design.refresh((0, 1))
        design.dock.open("nesting")
        moved = design.preview()
        self.assertTrue(moved)
        design.nest_button.click()
        self.assertTrue(all(shape in design.project.shapes for shape in moved), "Nest placed what it previewed")
        design.dock.open("grid")

    def test_path_operations_say_what_they_need_and_join_the_toolbar_for_two_shapes(self):
        window = self.window
        window.open_design()
        design = window.design
        shapes = (editor_model.Shape("Rectangle", 30, 40, 20, 10), editor_model.Shape("Rectangle", 40, 40, 20, 10))
        design.replace_document(editor_model.Project(279.4, 215.9, shapes))
        design.dock.open("modify")
        for selection, two in (((), False), ((0,), False), ((0, 1), True)):
            with self.subTest(selection=selection):
                design.refresh(selection)
                self.assertEqual(design.path_tools.isVisibleTo(window), two)
                self.assertEqual(design.modify_hint.isVisibleTo(design.dock.tab("modify")), not two)
                weld = design.modify_buttons["Weld"]
                self.assertEqual(weld.isEnabled(), two)
                self.assertEqual(weld.toolTip(), "" if two else "Select two or more shapes.")
        design.path_buttons["Weld"].click()
        self.assertEqual(len(design.project.shapes), 1)

    def test_selecting_objects_never_moves_the_ribbon_or_the_panels_below_it(self):
        """A multiple selection brings Group and Align into the ribbon. Under the app's style sheet, the
        Selection menu button made it taller, and in a narrower window the ribbon took a second row
        while the options could still shrink to fit; either pushed every panel down."""
        window = self.window
        window.show()
        window.open_design()
        design = window.design
        design.replace_document(editor_model.Project(279.4, 215.9, tuple(
            editor_model.Shape("Rectangle", 20 + 40 * i, 20, 30, 30) for i in range(3))))
        design.refresh(())

        def layout(rows):   # as a click and Ctrl-clicks in the Layers panel select them
            design.objects.clearSelection()
            for row in rows:
                design.objects.item(row).setSelected(True)
            # Before any event runs: controls hidden just now must not count, or the strip stacks for a moment.
            self.assertTrue(design.commands.side_by_side(design.commands.width()), rows)
            QTest.qWait(50)
            self.assertEqual(len(design.selection()), len(rows), "the panel's selection reached the design")
            return design.commands.height(), design.dock.mapTo(window, QPoint()).y()
        layout((1, 2))
        # The narrowest window where a selection's options still fit beside the document commands:
        # their fields shrink instead of the ribbon taking a second row.
        tight = design.tools_bar.sizeHint().width() + design.options_bar.minimumSizeHint().width() + 8
        self.assertLess(tight, design.tools_bar.sizeHint().width() + design.options_bar.sizeHint().width(),
                        "at this width the options get less than they ask for")
        for width in (1093, 900, tight):   # 1093: 1366 × 768 at Windows' 125%
            window.resize(width, 614)
            self.assertEqual(window.width(), width)
            with self.subTest(width=width):
                found = {rows: layout(rows) for rows in ((), (1,), (1, 2), (1, 2, 3))}
                self.assertEqual(len(set(found.values())), 1, f"(ribbon height, Properties top) by selection: {found}")
                self.assertLess(found[()][0], 2 * design.tools_bar.sizeHint().height(), "the ribbon is one row")

    def test_a_task_that_ends_after_its_window_is_gone_is_dropped(self):
        # The thread used to emit on the window's own object: an error once that was deleted, a crash during it.
        import threading
        from PySide6.QtWidgets import QWidget
        from cutline.qt_controls import Tasks
        for closed, expected in ((False, [("done", None)]), (True, [])):
            with self.subTest(closed=closed), mock.patch.object(threading, "excepthook") as failed:
                owner, finish, seen = QWidget(), threading.Event(), []
                before = set(threading.enumerate())
                Tasks(owner).run(lambda: finish.wait(10) and "done", lambda *result: seen.append(result))
                worker, = set(threading.enumerate()) - before
                if closed:
                    owner.deleteLater()
                    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                finish.set()
                worker.join(10)
                QApplication.processEvents()
                self.assertEqual(seen, expected)
                failed.assert_not_called()

    def test_a_callback_in_the_windows_thread_may_wait_for_a_worker(self):
        import threading
        from PySide6.QtWidgets import QWidget
        from cutline.qt_controls import Tasks
        window, reported = QWidget(), threading.Event()
        tasks = Tasks(window)

        def wait_for_a_worker(*_):
            threading.Thread(target=lambda: (tasks.send(lambda *_: None), reported.set()), daemon=True).start()
            self.assertTrue(reported.wait(10), "the worker could not report while the callback ran")
        tasks.send(wait_for_a_worker)
        self.assertTrue(reported.is_set())

    def test_a_task_that_ends_as_cutline_exits_is_dropped(self):
        # PySide deletes its objects in an exit handler, while worker threads still run.
        import subprocess
        import sys
        script = """
import atexit, threading
finish = threading.Event()
def after_pyside():   # registered before PySide's handler, so it runs after it
    print("deleted:", not isValid(Tasks.results))
    finish.set()
    worker.join(10)
atexit.register(after_pyside)
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid
from cutline.qt_controls import Tasks
app, window = QApplication([]), QWidget()
before = set(threading.enumerate())
Tasks(window).run(lambda: finish.wait(30), print)
worker, = set(threading.enumerate()) - before
"""
        ended = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).parents[1], timeout=60,
                               env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, capture_output=True, text=True)
        self.assertEqual((ended.returncode, ended.stdout), (0, "deleted: True\n"), ended.stderr)
        self.assertNotIn("Exception in thread", ended.stderr)

    def test_a_busy_cutter_never_traps_the_window(self):
        from PySide6.QtGui import QCloseEvent
        window = self.window
        window.checking_status = True
        try:
            with mock.patch.object(window, "confirm", return_value=False) as confirm:
                event = QCloseEvent()
                window.closeEvent(event)
            self.assertFalse(event.isAccepted(), "Keep Working keeps the window")
            self.assertIn("busy", confirm.call_args.args[0])
            with mock.patch.object(window, "confirm", return_value=True), \
                    mock.patch.object(window, "cut_control") as control:
                event = QCloseEvent()
                event.ignore()
                window.closeEvent(event)
            self.assertTrue(event.isAccepted(), "Quit Anyway closes")
            control.cancel.assert_called_once()
        finally:
            window.checking_status = False

    def test_calibrate_cutter_is_its_own_window_that_says_why_it_cannot_run(self):
        from PySide6.QtWidgets import QPushButton
        window = self.window
        self.assertTrue(window.calibrate_button.isVisibleTo(window.tabs))
        with mock.patch.object(window, "connection", return_value=("usb", "")):
            window.open_machine_calibration()
            self.app.processEvents()
            self.assertTrue(window.calibration_dialog.isVisible())
            self.assertEqual(window.machine_status.text(), "Connect a cutter to calibrate.")
            self.assertFalse(window.machine_squares.isEnabled())
        # Enter in a reading must not press Read or anything else.
        self.assertFalse(any(b.autoDefault() or b.isDefault()
                             for b in window.calibration_dialog.findChildren(QPushButton)))
        window.calibration_dialog.close()

    def simulated_calibration(self, window, cutters):
        """Run *window*'s calibration at once, on simulated *cutters* by USB address."""
        from contextlib import nullcontext

        def run_now(work, done):
            try:
                value = work()
            except Exception as error:      # noqa: BLE001 - what Tasks reports
                done(None, error)
            else:
                done(value, None)
        for patch in (mock.patch.object(window.tasks, "run", side_effect=run_now),
                      mock.patch.object(window, "check_device"),
                      mock.patch.object(window, "open_link", side_effect=lambda c: nullcontext(cutters[c[1]])),
                      mock.patch.object(transport, "usb_endpoints", side_effect=lambda *_a, **_k: [
                          (cutter.device, "", address) for address, cutter in cutters.items()])):
            patch.start()
            self.addCleanup(patch.stop)
        window.refresh_usb()

    def test_distance_readings_are_not_carried_to_another_cutter(self):
        from cutline.calibration import MachineCalibration
        from tests.test_calibration import SimulatedCutter
        window = self.window
        held = MachineCalibration(0, 0, -50, 0)
        cutters = {(1, 2): SimulatedCutter("Silhouette Cameo 4", held), (1, 3): SimulatedCutter("Silhouette Cameo 5"),
                   (1, 4): SimulatedCutter("Silhouette Cameo 5")}
        self.simulated_calibration(window, cutters)

        def choose(address):
            window.detected.setCurrentIndex(window.detected.findData(address))
            window.select_detected()
            self.assertEqual(window.connection()[1], address)
        for first, second, read in (((1, 2), (1, 3), True), ((1, 3), (1, 4), False)):
            with self.subTest(first=first, read=read):
                choose(first)
                if read:
                    window.read_machine_calibration()
                    self.assertEqual(window._machine_cal, held)
                window.machine_across.setValue(203)
                window.machine_refine_across.setValue(203)
                window.refresh_send()
                self.assertEqual(window.machine_across.value(), 203, "the same cutter keeps them")
                choose(second)
                self.assertEqual((window.machine_across.value(), window.machine_refine_across.value()), (200, 200))

    def test_an_adjusted_distance_is_not_added_twice_after_a_failed_save(self):
        from cutline import calibration
        from tests.test_calibration import SimulatedCutter
        window = self.window
        cutter = SimulatedCutter("Silhouette Cameo 4", calibration.MachineCalibration(0, 0, -50, 0))
        self.simulated_calibration(window, {(1, 2): cutter})
        window.machine_refine_across.setValue(200.5)
        with mock.patch.object(window, "confirm", return_value=True):
            window.store_machine_calibration("distance", refine=True)
        self.assertEqual(cutter.stored.stretch_x, -50, "nothing is added to values never read")
        self.assertEqual(window.machine_feedback.text(), qt_gui.MACHINE_CALIBRATION["unread"])
        window.read_machine_calibration()
        window.machine_refine_across.setValue(200.5)
        with mock.patch.object(window, "confirm", return_value=True):
            with mock.patch.object(calibration, "_settle", side_effect=ValueError("The cutter stayed busy.")):
                window.store_machine_calibration("distance", refine=True)
            self.assertEqual(cutter.stored.stretch_x, -75, "the write went through")
            cutter.busy = 0
            cutter.replies.clear()
            window.store_machine_calibration("distance", refine=True)
        self.assertEqual(cutter.stored.stretch_x, -75)
        self.assertEqual(window.machine_feedback.text(), qt_gui.MACHINE_CALIBRATION["changed"])

    def test_machine_calibration_reads_stores_resets_and_cuts(self):
        from contextlib import nullcontext
        from cutline.calibration import MachineCalibration
        from tests.test_calibration import SimulatedCutter
        window = self.window
        device = qt_gui.graphtec.device_by_name("Silhouette Cameo 4")
        cutter = SimulatedCutter(stored=MachineCalibration(10, -6, 0, 0))
        busy_states = []
        refine_busy = []

        def run_now(work, done):
            refine_busy.append(window.machine_refine.isEnabled())
            busy_states.append((window.machine_read.isEnabled(), window.machine_offset.isEnabled(),
                                window.machine_status.text()))
            try:
                value = work()
            except Exception as error:      # noqa: BLE001
                done(None, error)
            else:
                done(value, None)

        with mock.patch.object(window, "check_device"), \
             mock.patch.object(transport, "usb_endpoints", return_value=[(device, "", (1, 2))]):
            window.refresh_usb()

        with mock.patch.object(transport, "usb_endpoints", return_value=[(device, "", (1, 2))]), \
             mock.patch.object(window.tasks, "run", side_effect=run_now), \
             mock.patch.object(window, "open_link", return_value=nullcontext(cutter)), \
             mock.patch.object(window, "confirm", return_value=True) as confirm:
            window.read_machine_calibration()
            self.assertEqual(busy_states[-1][:2], (False, False))
            self.assertEqual((refine_busy[-1], window.machine_refine.isEnabled()), (False, True))
            self.assertIn("Reading", busy_states[-1][2])
            self.assertTrue(window.machine_read.isEnabled())
            self.assertIn("X +0.50 mm, Y -0.30 mm", window.machine_status.text())
            self.assertIn("A–B 200.0 mm", window.machine_status.text())
            # Readings that add nothing: no question for a pair the cutter has at zero. For a pair it
            # has a value for, an offer to set that one back to zero, and declining it stores nothing.
            with mock.patch.object(window, "confirm", return_value=False) as untouched:
                window.store_machine_calibration("distance")
                self.assertEqual(untouched.call_count, 0)
                window.store_machine_calibration("offset")
            self.assertEqual(untouched.call_count, 1)
            self.assertEqual(untouched.call_args.kwargs.get("confirm_label"), "Set to Zero")
            self.assertIn("X +0.50 mm, Y -0.30 mm", untouched.call_args.args[1])
            self.assertEqual(cutter.stored, MachineCalibration(10, -6, 0, 0))
            window.machine_x.setValue(-0.5)
            window.store_machine_calibration("offset")
            self.assertEqual((cutter.stored.offset_x, cutter.stored.offset_y), (0, -6))
            self.assertEqual(window.machine_x.value(), 0)
            self.assertIn("+0.50 → +0.00 mm", confirm.call_args.args[1])
            window.machine_across.setValue(201)
            self.assertIn("-0.50 %", window.machine_distance_preview.text())
            window.store_machine_calibration("distance")
            self.assertEqual((cutter.stored.stretch_x, cutter.stored.stretch_y), (-50, 0))
            # The distances are exact readings. What was saved stays in the fields, and saving it
            # again asks nothing: it is not added a second time.
            self.assertAlmostEqual(window.machine_across.value(), 201.0, places=1)
            asked = confirm.call_count
            window.store_machine_calibration("distance")
            self.assertEqual(confirm.call_count, asked)
            self.assertEqual(cutter.stored.stretch_x, -50)
            # The live readout is the reading's own scale, not that on top of the stored -0.50 %.
            window.machine_across.setValue(200.5)
            self.assertIn("across -0.25 %", window.machine_distance_preview.text())
            window.machine_across.setValue(201)
            # Studio ruler (absolute) mode prefills the stored offset and writes directly. The
            # switch is the offset's alone: a distance typed and not saved is left as it is.
            window.machine_across.setValue(203)
            window.machine_absolute.setChecked(True)
            self.assertAlmostEqual(window.machine_y.value(), -0.3, places=2)
            self.assertAlmostEqual(window.machine_across.value(), 203.0, places=1)
            window.machine_x.setValue(0.25)
            window.store_machine_calibration("offset")
            self.assertEqual(cutter.stored.offset_x, 5)
            # As an exact total the default value is a change: it is stored, with the usual question.
            window.machine_y.setValue(0)
            window.store_machine_calibration("offset")
            self.assertEqual(confirm.call_args.kwargs.get("confirm_label"), "Save Offset")
            self.assertEqual(cutter.stored, MachineCalibration(5, 0, -50, 0))
            window.machine_absolute.setChecked(False)
            self.assertAlmostEqual(window.machine_across.value(), 203.0, places=1)
            # Reported 2026-12-13: with 200 mm in both fields Save Distance refused, although the
            # cutter held a distance adjustment. 200 mm is the default and is stored as that, with
            # the usual question, whichever way the offset's switch is set. The offset is kept.
            window.machine_across.setValue(200)
            window.store_machine_calibration("distance")
            self.assertEqual(confirm.call_args.kwargs.get("confirm_label"), "Save Distance")
            self.assertIn("It holds A–B 201.0 mm, 1–2 200.0 mm now. This replaces both.", confirm.call_args.args[1])
            self.assertEqual(cutter.stored, MachineCalibration(5, 0, 0, 0))
            window.machine_along.setValue(198.5)
            window.store_machine_calibration("distance")
            self.assertEqual(cutter.stored, MachineCalibration(5, 0, 0, 76))
            # Lines cut again with that adjustment stored are measured through it. The adjusted
            # measurement is added to it, once: its fields go back to 200 mm, which adds nothing,
            # and the readings above now say what the cutter holds.
            # It is added whichever way the offset's switch is set.
            window.machine_absolute.setChecked(True)
            asked = confirm.call_count
            window.store_machine_calibration("distance", refine=True)
            self.assertEqual(confirm.call_count, asked)
            self.assertEqual(window.machine_feedback.text(), qt_gui.MACHINE_CALIBRATION["nothing_measured"])
            window.machine_refine_along.setValue(199.5)
            self.assertIn("along +1.01 %", window.machine_refine_preview.text())
            window.store_machine_calibration("distance", refine=True)
            self.assertEqual(confirm.call_args.args[0], qt_gui.MACHINE_CALIBRATION["refine_confirm"])
            self.assertEqual(confirm.call_args.kwargs.get("confirm_label"), "Add to Distance")
            self.assertIn("along +0.76 % → +1.01 %", confirm.call_args.args[1])
            self.assertEqual(cutter.stored, MachineCalibration(5, 0, 0, 101))
            # Every distance field is back at 200 mm: the exact 198.5 is no longer what is stored.
            fields = (window.machine_across, window.machine_along,
                      window.machine_refine_across, window.machine_refine_along)
            self.assertEqual([field.value() for field in fields], [200] * 4)
            self.assertIn("along +1.01 %", window.machine_refine_preview.text())     # 200 mm on top of it
            window.machine_absolute.setChecked(False)
            for field in fields:
                field.setValue(197)
            window.store_machine_calibration("reset")
            self.assertEqual(cutter.stored, MachineCalibration())
            self.assertEqual([field.value() for field in fields], [200] * 4)
            # Send's Feed Options are for Send's cuts. Left at Feed with a distance, they do not park a
            # calibration sheet below its last cut: it comes back to where it was loaded.
            window.select("end_position", "below")
            window.controls["end_feed_mm"].setValue(12)
            with mock.patch.object(window, "send_steps") as send:
                window.cut_calibration_squares()
                window.cut_distance_lines()
            self.assertEqual(send.call_count, 2)
            home = qt_gui.graphtec.frame(qt_gui.graphtec.return_to_start_commands(device))
            for call in send.call_args_list:
                sent = b"".join(step.data for step in call.args[2] if step.kind == "write")
                self.assertTrue(sent.endswith(home), sent[-40:])
            self.assertEqual(window.job_options()["end_feed_mm"], 12)
            # Both keep the link until the cutter has finished. Let go behind the last write, a Cameo 5
            # Alpha on Bluetooth LE was reported to cut A and B and never 1 and 2; why is not known.
            self.assertEqual([call.kwargs.get("wait_done") for call in send.call_args_list], [True, True])
            self.assertEqual(confirm.call_args.kwargs.get("confirm_label"), "Cut")
            self.assertTrue(confirm.call_args.kwargs.get("destructive"))
            self.assertIn("Force", confirm.call_args.args[1])
            # Software offset warning shows and clears cleanly.
            window.cal_x.setValue(0.5)
            window.save_calibration()
            self.assertFalse(window.machine_offset_box.isHidden())
            window.clear_software_offset()
            self.assertTrue(window.machine_offset_box.isHidden())
            self.assertEqual(qt_gui.config.cut_offset(), (0.0, 0.0))
        with mock.patch.object(transport, "usb_endpoints", return_value=[(device, "", (1, 2))]), \
             mock.patch.object(window, "open_link",
                               return_value=nullcontext(SimulatedCutter("Silhouette Cameo 3"))), \
             mock.patch.object(window.tasks, "run", side_effect=run_now), \
             mock.patch.object(window, "message") as message:
            window.read_machine_calibration()
        self.assertIn("can't store a calibration", message.call_args.args[0])
        # Selecting a non-Cameo-4 cutter blocks cutting squares before opening the cutter.
        window.select("cutter", "Silhouette Cameo 3")
        with mock.patch.object(window, "confirm") as refused_confirm, \
             mock.patch.object(window, "message") as refused_msg:
            window.cut_calibration_squares()
        self.assertEqual(refused_confirm.call_count, 0)
        self.assertIn("can't store a calibration", refused_msg.call_args.args[0])

    def test_a_test_cut_waits_for_the_cutter_to_finish(self):
        window = self.window
        with mock.patch.object(window, "connection", return_value=("auto", (1, 2), None)), \
             mock.patch.object(window, "confirm", return_value=True), \
             mock.patch.object(window, "send_steps") as send:
            window.confirm_test_cut()
        self.assertEqual(send.call_count, 1, window.last_message)
        self.assertIs(send.call_args.kwargs.get("wait_done"), True)

    def test_calibration_sheet_and_distance_map_are_saved_where_chosen(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "cal.pdf"
            with mock.patch.object(self.window, "choose_output", return_value=path):
                self.window.save_calibration_sheet()
            self.assertIn(b"/Title (Cutline calibration sheet)", path.read_bytes())
            dist = Path(folder) / "dist.svg"
            with mock.patch.object(self.window, "choose_output", return_value=dist):
                self.window.save_distance_map()
            self.assertIn("Cutline distance test map", dist.read_text())

    def test_save_dialogs_start_in_the_save_folder_and_remember_it(self):
        with TemporaryDirectory() as folder:
            downloads = Path(folder)
            with mock.patch.object(qt_gui.config, "save_folder", return_value=downloads), \
                    mock.patch.object(qt_gui.config, "remember_save_folder") as remember, \
                    mock.patch.object(QFileDialog, "getSaveFileName",
                                      return_value=(str(downloads / "cal.pdf"), "")) as dialog:
                chosen = self.window.choose_output("Save Calibration Sheet", "calibration-sheet.pdf")
            self.assertEqual(dialog.call_args.args[2], str(downloads / "calibration-sheet.pdf"))
            self.assertEqual(chosen, downloads / "cal.pdf")
            remember.assert_called_once_with(str(downloads / "cal.pdf"))

    def test_multiple_usb_cutters_require_an_endpoint_choice(self):
        window = self.window
        device = qt_gui.graphtec.device_by_name("Silhouette Cameo 4")
        with mock.patch.object(window, "check_device"), mock.patch.object(transport, "usb_endpoints",
                               return_value=[(device, "", (1, 2)), (device, "", (1, 3))]):
            window.refresh_usb()
            self.assertIsNone(window.connection()[1])
            self.assertFalse(window.send_button.isEnabled())
            window.detected.setCurrentIndex(window.detected.findData((1, 3)))
            self.assertEqual(window.connection()[1], (1, 3))
            self.assertTrue(window.send_button.isEnabled())

    def test_scan_for_cutters_is_offered_while_no_cutter_is_found(self):
        window = self.window
        classic = ("bluetooth", "01:23:45:AB:CD:EF")
        with mock.patch.object(window, "check_device"), \
             mock.patch.object(transport, "usb_endpoints", return_value=[]):
            window.wireless_choices = {}
            window.refresh_usb()
            self.assertFalse(window.scan_cutters.isHidden())
            self.assertTrue(window.scan_cutters.isEnabled())
            self.assertTrue(window.discover.isHidden())
            self.assertEqual(window.connection_status.text(), cutters.NO_CUTTER_TEXT)
            with mock.patch.object(window.tasks, "run") as run:
                window.scan_cutters.click()
            self.assertEqual(run.call_count, 1)
            self.assertFalse(window.scan_cutters.isEnabled())
            self.assertEqual(window.connection_status.text(), cutters.SCANNING_TEXT)
            window._wireless_done({}, None)
            self.assertFalse(window.scan_cutters.isHidden())
            self.assertTrue(window.scan_cutters.isEnabled())
            self.assertEqual(window.connection_status.text(), cutters.NO_CUTTER_TEXT)
            window._wireless_done({classic: "CAMEO 4-1234 · Bluetooth Classic · 01:23:45:AB:CD:EF"}, None)
            self.assertTrue(window.scan_cutters.isHidden())
            self.assertFalse(window.discover.isHidden())
            self.assertIsNone(window.connection()[1])
        with mock.patch.object(window, "check_device"):
            window._wireless_done({}, None)
            window.refresh_usb()
        self.assertTrue(window.scan_cutters.isHidden())  # the USB cutter is back
        self.assertEqual(window.connection()[1], (1, 2))

    def test_only_scan_and_refresh_cutters_search_for_unpaired_cutters(self):
        window = self.window
        with mock.patch.object(window.tasks, "run") as run, \
             mock.patch.object(cutters, "wireless_choices", return_value={}) as choices:
            window.refresh_wireless()                        # the 30 s timer
            run.call_args.args[0]()
            self.assertEqual(choices.call_args, mock.call(search=False))
            window.refresh_wireless(search=True)             # asked for while the refresh runs
            self.assertEqual(run.call_count, 1)
            window._wireless_done({}, None)
            self.assertEqual(run.call_count, 2)              # queued, not dropped
            run.call_args.args[0]()
            self.assertEqual(choices.call_args, mock.call(search=True))
            window._wireless_done({}, None)
            window.find_cutters()                            # Refresh Cutters
            run.call_args.args[0]()
            self.assertEqual(choices.call_args, mock.call(search=True))

    def test_the_refresh_timer_reads_a_verified_cutter_again_only_on_a_held_link(self):
        # LE has no held link: each read is a new session, and the window is busy, refusing to cut, while it lasts.
        device = qt_gui.graphtec.device_by_name("Silhouette Cameo 4")

        def answers(work, done):
            done((device, "Silhouette Cameo 4 · ready", ()), None)

        for endpoint, label, again in (
                (("ble", "C0:00:00:00:00:01"), "CAMEO 5 ALPHA · Bluetooth LE · C0:00:00:00:00:01", False),
                (("bluetooth", "AA:BB:CC:00:11:22"), "CAMEO 4-1234 · Bluetooth Classic · AA:BB:CC:00:11:22", True)):
            with self.subTest(mode=endpoint[0]), \
                 mock.patch.object(transport, "usb_endpoints", return_value=[]), \
                 mock.patch.object(cutters, "unpaired", return_value=False):
                window = qt_gui.Window()                                      # its own: the first cutter stays preferred
                self.addCleanup(window.deleteLater)
                window._wireless_done({}, None)
                window._wireless_done({endpoint: label}, None)
                with mock.patch.object(window.tasks, "run", side_effect=answers):
                    window.detected.setCurrentIndex(window.detected.findData(endpoint))
                self.assertEqual(window.verified_wireless, (*endpoint, None))
                with mock.patch.object(window, "check_device") as check:
                    window._wireless_done({endpoint: label}, None)          # the 30 s timer
                self.assertEqual(check.call_count, 1 if again else 0)
                with mock.patch.object(window, "check_device") as check:      # found again under another name: not a new choice
                    window._wireless_done({endpoint: "Unknown Silhouette cutter" + label[label.index(" · "):]}, None)
                self.assertEqual(check.call_count, 1 if again else 0)
                window.verified_wireless = None                               # one that has not answered is read
                with mock.patch.object(window, "check_device") as check:
                    window._wireless_done({endpoint: label}, None)
                self.assertEqual(check.call_count, 1)

    def test_a_test_cut_keeps_the_link_until_the_cutter_has_finished(self):
        window = self.window
        with mock.patch.object(window, "connection", return_value=("auto", (1, 2), None)), \
             mock.patch.object(window, "confirm", return_value=True), \
             mock.patch.object(window, "send_steps") as send:
            window.confirm_test_cut()
        self.assertEqual(send.call_count, 1, window.last_message)
        self.assertIs(send.call_args.kwargs.get("wait_done"), True)

    def test_choosing_a_cutter_reads_its_status_and_pairs_an_unpaired_one(self):
        # As in Studio: selecting a cutter reads it, and pairs one the search found.
        window = self.window
        classic = ("bluetooth", "AA:BB:CC:00:11:22")
        listing = {classic: "CAMEO 4-1234 · Bluetooth Classic · AA:BB:CC:00:11:22"}
        for unpaired in (True, False):
            with self.subTest(unpaired=unpaired), \
                 mock.patch.object(transport, "usb_endpoints", return_value=[]), \
                 mock.patch.object(cutters, "unpaired", side_effect=lambda e, u=unpaired: u and e == classic), \
                 mock.patch.object(window, "detect_tools") as detect, \
                 mock.patch.object(window.tasks, "run") as run:
                window._wireless_done({}, None)
                detect.reset_mock()
                run.reset_mock()
                window._wireless_done(listing, None)
                self.assertIsNone(window.connection()[1])
                window.detected.setCurrentIndex(window.detected.findData(classic))
                self.assertIsNone(window.connection()[1])
                self.assertEqual(window.connection_status.text(),
                                 "Pairing with cutter…" if unpaired else "Connecting…")
                self.assertEqual(detect.call_count, 0)
                self.assertEqual(run.call_count, 1)          # the status read, which pairs first
                window.checking_status = False

    def test_template_import_works_while_startup_status_is_pending(self):
        window = self.window
        classic = ("bluetooth", "AA:BB:CC:00:11:22")
        source = Path(__file__).parent / "fixtures" / "studio3" / "letter-catan-v2.studio3"
        with mock.patch.object(transport, "usb_endpoints", return_value=[]), \
             mock.patch.object(window.tasks, "run") as run, \
             mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(source), "")) as picker:
            window._wireless_done({classic: "CAMEO 4-1234 · Bluetooth Classic"}, None)
            popup = window.controls["layout_preset"]
            window.show()
            popup.showPopup()
            window.detected.setCurrentIndex(window.detected.findData(classic))
            self.assertTrue(popup.isEnabled())
            self.assertTrue(popup.view().isVisible())
            window.select("layout_preset", "mtg-cameo-a4")
            self.assertEqual(window.job.grid.sheet_name, "A4")
            popup.hidePopup()
            run.assert_called_once()
            self.assertTrue(window.busy)
            self.assertFalse(window.send_button.isEnabled())
            self.assertTrue(window.open_artwork_button.isEnabled())
            self.assertTrue(window.open_print_button.isEnabled())
            self.assertTrue(window.guide_shape.isEnabled())
            window.open_design()
            self.assertFalse(window.send_open)
            window.show_send()
            window.open_artwork_button.click()
            picker.assert_called_once()
            self.assertEqual(window.job.paths, window.artwork.paths)
            self.shortcut("Ctrl+O").trigger()
            self.assertEqual(picker.call_count, 2)
            run.call_args.args[1](None, transport.NotFound("offline test"))
            self.assertFalse(window.busy)
            window.sending = True
            window.refresh_send()
            self.assertFalse(window.open_artwork_button.isEnabled())
            window.open_artwork()
            self.assertEqual(picker.call_count, 2)
            artwork = window.artwork
            window.load_artwork(source)
            self.assertIs(window.artwork, artwork)

    def test_a_listed_cutter_that_does_not_answer_is_not_called_connected(self):
        # A discovered cutter may stop responding before it is selected.
        window = self.window
        classic = ("bluetooth", "AA:BB:CC:00:11:22")
        listing = {classic: "CAMEO 4-1234 · Bluetooth Classic · AA:BB:CC:00:11:22"}
        for answers in (True, False):
            cutter = mock.MagicMock()
            cutter.status_and_tools.return_value = ("unloaded", None)
            cutter.firmware_version.return_value = "1.20"
            cutter.device = qt_gui.graphtec.device_by_name("Silhouette Cameo 4")
            link = mock.MagicMock()
            link.__enter__.return_value = cutter
            if not answers:
                link.__enter__.side_effect = transport.NotFound("No cutter detected at AA:BB:CC:00:11:22.")
            with self.subTest(answers=answers), \
                 mock.patch.object(transport, "usb_endpoints", return_value=[]), \
                 mock.patch.object(window, "open_link", return_value=link), \
                 mock.patch.object(window.tasks, "run", side_effect=self._run_now):
                window._wireless_done({}, None)
                window._wireless_done(listing, None)
                window.detected.setCurrentIndex(window.detected.findData(classic))
                self.assertEqual(window.connection()[:2], classic if answers else ("auto", None))
                self.assertEqual(window.detected.findData(classic) >= 0, answers)
                text = window.connection_status.text()
                self.assertNotIn("Connected", text)
                if answers:
                    self.assertEqual(text, "Silhouette Cameo 4 · unloaded · 1.20")
                    link.__enter__.side_effect = transport.NotFound("cutter powered off")
                    window._wireless_done({}, None)
                    self.assertIsNone(window.connection()[1])
                    self.assertFalse(window.send_button.isEnabled())
                    self.assertLess(window.detected.findData(classic), 0)
                else:
                    self.assertEqual(text, cutters.NOT_DETECTED_TEXT)

    @staticmethod
    def _run_now(work, done):
        try:
            value = work()
        except Exception as error:
            return done(None, error)
        return done(value, None)

    def test_check_status_button_reads_status(self):
        with mock.patch.object(self.window.tasks, "run"):
            self.window.refresh_cutter.click()
        self.assertEqual(self.window.connection_status.text(), "Reading cutter status…")

    def test_refresh_keeps_an_explicit_cutter_and_does_not_switch_on_disconnect(self):
        window = self.window
        device = qt_gui.graphtec.device_by_name("Silhouette Cameo 4")
        first, other = (1, 2), (1, 3)
        with mock.patch.object(window, "check_device"), mock.patch.object(transport, "usb_endpoints") as detect:
            detect.return_value = [(device, "", first), (device, "", other)]
            window.refresh_usb()
            window.detected.setCurrentIndex(window.detected.findData(first))
            window.set_cutter_status("Ready")
            detect.return_value.reverse()
            window.refresh_usb()
            self.assertEqual(window.connection()[1], first)
            self.assertEqual(window.connection_status.text(), "Ready")
            detect.return_value = [(device, "", other)]
            window.refresh_usb()
            self.assertIsNone(window.connection()[1])
            self.assertFalse(window.send_button.isEnabled())

    def test_default_and_advanced_settings_use_the_shared_verified_plans(self):
        window = self.window
        expected = job.build(radius_mm=3.2)
        self.assertEqual(window.job.stream, expected.stream)
        self.assertEqual(window.job.steps, expected.steps)
        window.blade["force"].setValue(23)
        window.blade["speed"].setValue(17)
        window.blade["sharpen_corners"].setChecked(True)
        window.blade["corner_start_mm"].setValue(0.4)
        window.select("mat", "cameo-12x12")
        window.select("end_position", "start")
        expected = job.build(radius_mm=3.2, force=23, speed=17, mat="cameo-12x12", end_position="start",
                             blade_options={"sharpen_corners": True, "corner_start_mm": 0.4})
        self.assertEqual(window.job.stream, expected.stream)
        self.assertEqual(window.job.blocked, [])

    def test_send_editors_update_the_job_from_the_same_controls(self):
        window = self.window
        window.open_send_workspace()
        self.assertEqual(window.tabs.currentIndex(), window.tab("Send"))
        self.assertEqual(window.choice("preset"), presets.STARTING_NAME)
        window.blade["passes"].setValue(3)
        window.blade["force"].slider.setValue(22)
        self.assertEqual(window.blade["force"].value(), 22)
        self.assertEqual(window.job.settings.force, 22)
        self.assertEqual(window.job.settings.passes, 3)
        # The number and the job follow the handle before the mouse is let go.
        window.blade["force"].slider.setSliderDown(True)
        window.blade["force"].slider.setSliderPosition(17)
        QApplication.processEvents()
        self.assertEqual(window.blade["force"].value(), 17)
        self.assertEqual(window.job.settings.force, 17)
        window.blade["force"].slider.setSliderDown(False)
        window.blade["track_enhancing"].setChecked(False)
        self.assertFalse(window.job.settings.track_enhancing)
        cut_job = window.tabs.widget(window.tab("Send"))
        for widget in (window.controls["preset"], window.material_note, window.save_preset_btn,
                       window.delete_preset_btn, window.blade["force"]):
            self.assertTrue(cut_job.isAncestorOf(widget), "material choice and saving live on Cut Job")

    def test_layout_preset_tracks_and_restores_defaults(self):
        win = self.window
        self.assertEqual(win.controls["layout_preset"].currentText(), "Letter · Standard (8 cards)")
        original = win.job.paths
        win.select("sheet", "A4")
        self.assertEqual(win.controls["layout_preset"].currentText(), "Custom")
        win.select("layout_preset", "default")
        self.assertEqual(win.controls["layout_preset"].currentText(), "Letter · Standard (8 cards)")
        self.assertEqual(win.job.paths, original)

    def test_published_template_is_selected_in_layout_and_can_be_cleared(self):
        window = self.window
        window.select("layout_preset", "scm-a4-standard-borderless")
        self.assertEqual(len(window.job.paths), 9)
        self.assertEqual(window.job.marks.inset_mm, 3.5)
        self.assertFalse(window.controls["card"].isEnabled())
        self.assertIn("SCM A4", window.source_label.text())
        window.use_generated.click()
        self.assertIsNone(window.artwork)
        self.assertEqual(window.choice("layout_preset"), "")
        self.assertTrue(window.controls["card"].isEnabled())

    def test_a_blank_design_from_send_opens_beside_the_edited_one(self):
        window = self.window
        original_job = window.job
        window.open_design(blank=True)
        design = window.design
        self.assertEqual(design.project.shapes, ())
        self.assertTrue(design.dock.empty.isVisibleTo(design), "an empty design offers Page Setup")
        self.assertEqual((design.project.width, design.project.height),
                         (original_job.grid.sheet_w_mm, original_job.grid.sheet_h_mm))
        self.assertEqual(design.project.mat, original_job.mat)
        self.assertEqual(design.project.registration, editor_model.Registration.from_marks(original_job.marks))
        self.assertIs(window.job, original_job)
        design.add_default_shape()
        window.open_send_workspace()
        previous = design.project
        self.assertTrue(window.send_open)
        window.open_design()
        self.assertEqual(design.project, previous)
        with mock.patch.object(qt_gui.QMessageBox, "question") as asked:
            window.open_design(blank=True)
            asked.assert_not_called()
        self.assertEqual(design.project.shapes, ())
        self.assertEqual([document.history.current for document in design.designs], [previous, design.project])
        design.add_default_shape()
        previous = design.project
        target = self.config_path / "saved.scc-template"
        with mock.patch.object(qt_gui.QMessageBox, "question", return_value=qt_gui.QMessageBox.StandardButton.Save), \
                mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            self.assertTrue(design.close_design())
        self.assertEqual(editor_model.load_project(target), previous)
        window.open_design(blank=True)
        self.assertEqual(design.project.shapes, ())
        window.open_design(replace_design=True)
        self.assertTrue(design.project.shapes)

    def test_a_blank_start_opens_new_document_and_page_setup_stays_in_its_tab(self):
        window = self.window
        window.open_design(blank=True)
        design = window.design
        dialog = design.new_document_dialog
        self.assertTrue(dialog.isVisible(), "a blank start offers New Document")
        self.assertEqual(design.project.shapes, ())
        dialog.reject()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(design.dock.bottom.current_key(), "page", "Page Setup stays where it was")
        self.assertTrue(design.media.isVisibleTo(design.dock))

    def test_add_shape_by_keyboard_focuses_transform_and_undoes(self):
        window = self.window
        window.show()
        window.open_design(blank=True)
        design = window.design
        design.new_document_dialog.reject()   # a blank start offers New Document; keep the blank page
        window.activateWindow()
        design.tool.setCurrentText("Ellipse")
        design.add_shape_button.setFocus()
        QTest.keyClick(design.add_shape_button, Qt.Key.Key_Space)
        self.app.processEvents()
        shape, = design.project.shapes
        self.assertEqual(shape.kind, "Ellipse")
        self.assertEqual(design.selection(), (0,))
        self.assertTrue(design.context_fields["x"].hasFocus())
        design.set_reference(editor_model.REFERENCE_POINTS.index("Top left"))   # X is the left edge for this test
        design.context_fields["x"].setValue(42)
        self.assertEqual(design.project.shapes[0].x, 42)
        design.undo()
        design.undo()
        self.assertEqual(design.project.shapes, ())

    def test_sticker_readiness_follows_multiple_images_and_undo(self):
        from dataclasses import replace
        self.window.open_design(blank=True)
        design = self.window.design
        image = self.config_path / "sticker.png"
        make_image(image)
        sticker = sticker_trace.place(image, design.project.width, design.project.height)
        traced = sticker_trace.trace(sticker, source="Automatic", threshold=128, keep_holes=True, bleed_mm=0)
        design.commit_shapes((traced, sticker), (0,))
        self.assertFalse(design.export_action.isEnabled())
        with mock.patch.object(design, "trace_sticker") as trace:
            design.trace_next_button.click()
            trace.assert_called_once()
        self.assertEqual(design.selection(), (1,))
        design.commit_shapes((traced, replace(sticker, action="None")), ())
        self.assertTrue(design.export_action.isEnabled())
        self.assertTrue(design.trace_next_button.isHidden())
        design.undo()
        self.assertFalse(design.export_action.isEnabled())

    def test_summary_puts_the_sheet_and_scan_cover_before_the_verification_detail(self):
        window = self.window
        window.rebuild()
        lines = window.summary.text().split("\n")
        self.assertTrue(lines[0].startswith("Letter landscape"), lines)
        self.assertIn("checked and inside", lines[-1])
        if window.job.mask_hints:
            self.assertIn("Cover card", lines[1])

    def test_generated_cards_open_in_design_as_named_cards(self):
        # Row 0 of the panel is the layer the objects sit in, as in Illustrator's Layers panel.
        window = self.window
        window.open_design()
        design = window.design
        self.assertEqual(design.project.shapes[0].name, "Card 1")
        self.assertTrue(design.objects.item(1).text().startswith("Card 1"))

    def test_send_to_cutter_stays_visible_from_any_step(self):
        window = self.window
        window.show()
        self.app.processEvents()
        self.assertIsInstance(window.tabs, qt_gui.SectionColumn)
        for name in ("Layout", "Sheet", "Send"):
            window.tabs.setCurrentIndex(window.tab(name))
            window.refresh_send()
            self.assertTrue(window.send_button.isVisible(), name)
            self.assertFalse(window.review_button.isVisible(), name)
        # Before a PDF is open, Printed Sheet is one note and one button.
        window.tabs.setCurrentIndex(window.tab("Sheet"))
        self.assertTrue(window.open_print_button.isVisibleTo(window.tabs))
        for control in (window.measure_button, window.close_print, window.sheet_page_number,
                        window.sheet_result_box, window.sheet_advanced.disclosure):
            self.assertFalse(control.isVisibleTo(window.tabs))
        window.tabs.setCurrentIndex(window.tab("Layout"))
        self.assertFalse(window.use_generated.isVisibleTo(window.tabs), "already the card layout")
        window.tabs.setCurrentIndex(window.tab("Sheet"))
        window.pdf = object()
        window.update_sheet_controls()
        self.assertTrue(window.measure_button.isVisibleTo(window.tabs))
        self.assertTrue(window.sheet_result_box.isVisibleTo(window.tabs))
        window.pdf = None
        window.update_sheet_controls()
        window.open_material_guide()
        self.assertFalse(window.tabs.step_bar.isVisibleTo(window.tabs))
        window.close_material_guide()
        self.assertTrue(window.tabs.step_bar.isVisibleTo(window.tabs))

    def test_setup_guide_shows_each_step_and_follows_send(self):
        window = self.window
        window.show_setup_guide()
        guide = window.setup_guide
        self.assertEqual(guide.rows["cutter"][1].text(), "Cameo 4 · USB 1:2")
        self.assertFalse(guide.rows["cutter"][0].pixmap().isNull())
        self.assertEqual(guide.rows["cutter"][0].accessibleName(), "Done")
        mark, status, act = guide.rows["material"]
        self.assertIn("not tested on this stock", status.text())
        self.assertTrue(act.isDefault(), "the next step's button is the one Enter presses")
        self.assertFalse(guide.send_button.isDefault())
        with mock.patch.object(window, "open_material_guide") as dial_in:
            guide.rows["material"][2].click()
        dial_in.assert_called_once()
        window.controls["registration"].setChecked(False)
        window.refresh_send()
        self.assertEqual(guide.rows["sheet"][1].text(), "Registration marks are off")
        self.assertTrue(guide.rows["sheet"][2].isHidden())
        window.show_setup_guide()
        self.assertIs(window.setup_guide, guide, "Help → Setup Guide again raises the open one")
        guide.close()
        self.app.processEvents()
        QApplication.sendPostedEvents(None, qt_gui.QEvent.Type.DeferredDelete)
        self.assertIsNone(window.setup_guide)

    def test_send_steps_switch_pages_and_show_live_summaries(self):
        window = self.window
        window.resize(1280, 800)
        window.show()
        self.app.processEvents()
        tabs = window.tabs
        layout, sheet_index, cut = (window.tab(name) for name in ("Layout", "Sheet", "Send"))
        # Cut Job opens by default while all three step tabs show live summaries.
        self.assertEqual(tabs.currentIndex(), cut)
        self.assertTrue(tabs.is_expanded(cut))
        self.assertEqual(tabs.section(layout)._summary_text, "Letter · Landscape · 8 cards")
        self.assertEqual(tabs.section(sheet_index)._summary_text, "No print file")
        # Clicking a step switches cleanly to that page.
        tabs.section(layout).click()
        self.assertEqual(tabs.currentIndex(), layout)
        self.assertTrue(tabs.section(layout).page.isVisibleTo(tabs))
        self.assertFalse(tabs.section(cut).page.isVisibleTo(tabs))
        # A failed check flags the Printed Sheet step tab in warning style.
        window.pdf = Path("cards.pdf")
        window.pdf_check_state = qt_gui.sheet.RegistrationDecision.FAILED
        window.refresh_send()
        self.assertEqual(tabs.section(sheet_index)._summary_text, "cards.pdf · Marks not found")
        self.assertEqual(tabs.section(sheet_index).summary.property("role"), "warning")
        # Following review switches directly to Printed Sheet.
        window.follow_review()
        self.assertEqual(tabs.currentIndex(), sheet_index)
        window.pdf, window.pdf_check_state = None, qt_gui.sheet.RegistrationDecision.NONE

    def test_cutter_model_shows_only_when_it_adds_something(self):
        window = self.window
        window.refresh_usb()
        index = next(i for i in range(window.detected.count()) if window.detected.itemData(i))
        window.detected.setCurrentIndex(index)
        window.select("cutter", "Silhouette Cameo 4")
        window.cutter_model.setCurrentIndex(window.cutter_model.findData(qt_gui.cutters.AUTO))
        window.refresh_send()
        self.assertFalse(window.cutter_form.isRowVisible(window.cutter_model))
        forced = next(i for i in range(window.cutter_model.count())
                      if window.cutter_model.itemData(i) != qt_gui.cutters.AUTO)
        window.cutter_model.setCurrentIndex(forced)
        window.refresh_send()
        self.assertTrue(window.cutter_form.isRowVisible(window.cutter_model), "a forced model stays in view")

    def test_what_to_cut_names_the_source_and_open_routes_by_type(self):
        window = self.window
        self.assertTrue(window.source_label.text().startswith("Card layout"))
        self.assertFalse(window.use_generated.isEnabled())
        with TemporaryDirectory() as folder:
            svg = Path(folder, "deck.svg")
            svg.write_text(DROP_SVG)
            window.open_any_path(svg)
            self.assertTrue(window.source_label.text().startswith("Cut file: deck.svg"))
            self.assertTrue(window.use_generated.isEnabled())
            project = Path(folder, "tag.scc-template")
            editor_model.save_project(project, editor_model.Project(200, 150, (editor_model.Shape("Ellipse", 10, 10, 20, 20),)))
            window.open_any_path(project)
            self.assertFalse(window.send_open)
            self.assertEqual([s.kind for s in window.design.project.shapes], ["Ellipse"])
            window.open_send_workspace()
            self.assertTrue(window.source_label.text().startswith("Design: tag.scc-template"))
            with mock.patch.object(window, "measure_sheet"):
                window.open_any_path(Path(folder, "print.pdf"))
            self.assertEqual(window.pdf, Path(folder, "print.pdf"))
            window.open_any_path(Path(folder, "notes.txt"))
            self.assertIn("Cannot open notes.txt", window.notice.text())
            self.assertFalse(window.toast.isHidden(), "said in the Send tab, where the file was opened")
            self.assertIn("Cannot open notes.txt", window.last_message)
        window.use_generated.click()
        self.assertTrue(window.source_label.text().startswith("Card layout"))
        window.edit_in_design()
        self.assertFalse(window.send_open)
        self.assertTrue(window.design.project.shapes, "Send's cut paths, as a design")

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
        window = self.window
        window.open_design(blank=True)
        design = window.design
        with TemporaryDirectory() as folder:
            path = Path(folder, "stickers.svg")
            path.write_text(sticker_svg)
            design.open_path(path)
        self.assertEqual([s.layer for s in design.project.shapes], ["Kiss Cut", "Die Cut"])
        self.assertEqual([s.stroke for s in design.project.shapes], ["#0000ff", "#ff0000"])
        window.open_send_workspace()
        self.assertTrue(window.source_label.text().startswith("Design: stickers.svg"))
        self.assertEqual(list(window.group_rows), ["Kiss Cut", "Die Cut"])
        self.assertEqual(window.job.blocked, [])

    def test_the_glossary_is_in_the_help_menu_with_sections_and_search(self):
        from PySide6.QtWidgets import QPushButton
        window = self.window
        help_menu = next(action.menu() for action in window.menu_bar.actions() if action.text() == "&Help")
        self.assertIn("Glossary", [action.text() for action in help_menu.actions()])
        self.assertNotIn("What do these settings do?", [b.text() for b in window.findChildren(QPushButton)],
                         "the glossary is only in the Help menu")
        glossary = window.show_glossary()
        self.assertIs(window.show_glossary(), glossary, "one window, kept")
        tops = [glossary.contents.topLevelItem(i).text(0) for i in range(glossary.contents.topLevelItemCount())]
        self.assertEqual(tops, ["Send", "Design"])
        glossary.select("Send", "More Cut Options", "Blade")
        blade = ("Send", "More Cut Options", "Blade")
        self.assertEqual([titles for titles, _ in glossary.shown()], [blade])
        glossary.search.setText("corner join")
        self.assertEqual([(titles, [term for term, _ in terms]) for titles, terms in glossary.shown()],
                         [(blade, ["Kerf corner join"])])
        glossary.search.setText("no such term")
        self.assertEqual((glossary.contents.topLevelItemCount(), glossary.shown()), (0, ()))
        glossary.close()

    def test_design_keeps_the_help_menu(self):
        window = self.window
        window.open_design()
        menus = {action.text(): action.menu() for action in window.design.menu_bar.actions()}
        self.assertIn("&Help", menus)
        labels = [action.text() for action in menus["&Help"].actions()]
        self.assertEqual(labels[:4], ["Setup Guide", "Glossary", "Troubleshoot a Cut…", "Save Debug Log…"])
        out = self.config_path / "qt-debug.txt"
        saved = window.save_debug_log(out)
        self.assertEqual(saved, out)
        self.assertIn("Frontend: qt", out.read_text(encoding="utf-8"))

    def test_file_menu_places_an_image(self):
        """File ▸ Place Image… (Illustrator's Place; Image ▸ Place Image… before the Craft menus) is the only
        button-style way to place an image since the unused ribbon button went (#21)."""
        window = self.window
        window.open_design()
        design = window.design
        design.replace_document(editor_model.Project(215.9, 279.4))
        menus = {action.text(): action.menu() for action in design.menu_bar.actions()}
        place, = [action for action in menus["&File"].actions() if action.text() == "Place Image…"]
        self.assertTrue(place.isVisible() and place.isEnabled())
        image = self.config_path / "sticker.png"
        make_image(image)
        with mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(image), "")) as picker:
            place.trigger()
        picker.assert_called_once()
        shape, = design.project.shapes
        self.assertEqual((shape.kind, shape.sticker.name), ("Sticker", "sticker.png"))

    def test_sticker_workspace_traces_exports_and_loads_paired_geometry(self):
        window = self.window
        window.open_design()
        design = window.design
        design.replace_document(editor_model.Project(215.9, 279.4))
        image = self.config_path / "sticker.png"
        make_image(image)
        with mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(image), "")):
            design.place_sticker()
        self.assertTrue(design.trace_button.isEnabled())
        self.assertFalse(design.project.artwork().paths)
        self.assertFalse(design.review_button.isEnabled())
        design.select(())
        self.assertIn("sticker.png", design.export_requirement.text())
        window.show()
        window.resize(720, 520)
        self.app.processEvents()
        self.assertEqual(window.size().toTuple(), (720, 520))
        self.assertLess(design.dock.top.geometry().bottom(), design.dock.bottom.geometry().top())
        design.dock.top.select("layers")
        self.app.processEvents()
        self.assertTrue(design.objects.isVisible())
        self.assertFalse(design.trace_next_button.isHidden())

        def apply_trace(dialog):
            buttons = dialog.findChild(QDialogButtonBox)
            buttons.button(QDialogButtonBox.StandardButton.Ok).click()
            return dialog.result()

        with mock.patch.object(QDialog, "exec", apply_trace):
            design.trace_next_button.click()
        self.assertTrue(design.review_button.isEnabled())
        self.assertEqual(len(design.project.artwork().paths), 3)
        self.assertIn("Export Print", design.review_button.text())
        target = self.config_path / "stickers.zip"
        # The export opens in Printed Sheet by itself: no trip through the file manager.
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")), \
             mock.patch.object(design.export_tasks, "run", side_effect=lambda work, done: done(work(), None)), \
             mock.patch.object(window.tasks, "run", side_effect=lambda work, done: done(work(), None)):
            design.review_button.click()
        self.assertEqual(window.pdf, target)
        self.assertIn("opened in Send", design.status.text())
        window.open_send_workspace()
        self.assertTrue(window.send_open)
        self.assertEqual(window.pdf, target, "Send keeps the exported Print & Cut file")
        self.assertTrue(window.bundle_checked)
        self.assertEqual(len(window.job.paths), 3)
        self.assertFalse(window.job.blocked)
        # Editing the design after the export: stay in Design and point to Export Print & Cut.
        window.open_design()
        design.commit_shapes(design.project.shapes + (editor_model.Shape("Rectangle", 5, 5, 5, 5),),
                             (len(design.project.shapes),))
        window.open_send_workspace()
        self.assertFalse(window.send_open)
        self.assertIn("changed after export", design.status.text())
        self.assertIn("changed after export", window.notice.text())
        self.assertIn("changed after export", window.last_message)

    def test_wheel_moves_the_pane_without_changing_the_focused_setting(self):
        window = self.window
        window.resize(980, 620)
        window.show()
        window.open_send_workspace()
        self.app.processEvents()
        page = window.tabs.currentWidget()
        scroll = page.verticalScrollBar()
        self.assertGreater(scroll.maximum(), 0)
        force = window.blade["force"]
        for widget, value in ((force, force.value), (force.lineEdit(), force.value), (force.slider, force.value),
                              (window.controls["preset"], window.controls["preset"].currentIndex)):
            with self.subTest(widget=type(widget).__name__):
                widget.setFocus()
                scroll.setValue(0)
                before = value()
                center = widget.rect().center()
                wheel = QWheelEvent(QPointF(center), QPointF(widget.mapToGlobal(center)), QPoint(), QPoint(0, -120),
                                    Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                    Qt.ScrollPhase.NoScrollPhase, False)
                QApplication.sendEvent(widget, wheel)
                self.assertEqual(value(), before)
                self.assertGreater(scroll.value(), 0)

    def test_workspace_uses_readable_text_on_disabled_and_accent_buttons(self):
        import re
        from cutline.qt_controls import _contrast, accent_color, workspace_style

        for background, text in (("#f5f5f5", "#202020"), ("#222629", "#eeeeee")):
            palette = QPalette()
            palette.setColor(QPalette.ColorRole.Window, QColor(background))
            palette.setColor(QPalette.ColorRole.Button, QColor(background))
            palette.setColor(QPalette.ColorRole.ButtonText, QColor(text))
            palette.setColor(QPalette.ColorRole.Highlight, QColor("#38afe0"))
            palette.setColor(QPalette.ColorRole.HighlightedText, QColor("white"))
            style = workspace_style(palette)
            disabled = re.search(r'QPushButton:disabled \{ background: (#[0-9a-f]+); color: (#[0-9a-f]+)', style)
            primary = re.search(r'QPushButton\[role="primary"\] \{\s*background: (#[0-9a-f]+);\s*color: (#[0-9a-f]+);', style)
            self.assertIsNotNone(disabled)
            self.assertIsNotNone(primary)
            self.assertEqual(primary[1], accent_color(palette).name())
            self.assertGreaterEqual(_contrast(*(QColor(color) for color in disabled.groups())), 4.5)
            self.assertGreaterEqual(_contrast(*(QColor(color) for color in primary.groups())), 4.5)
            # ... and still visibly dimmer than enabled text, which reads at well over 4.5:1.
            enabled = _contrast(QColor(text), QColor(background))
            self.assertLess(_contrast(*(QColor(color) for color in disabled.groups())), enabled / 2.5)

    def test_only_the_primary_action_is_filled_with_the_accent(self):
        import re
        from cutline.qt_controls import accent_color, workspace_style

        palette = QPalette()
        style = workspace_style(palette)
        holder = re.search(r'QPushButton\[role="holder"\]:checked \{[^}]*background: (#[0-9a-f]+)', style)
        self.assertIsNotNone(holder)
        self.assertNotEqual(holder[1], accent_color(palette).name())

    def test_checkbox_outlines_stand_out_in_light_and_dark_themes(self):
        import re
        from cutline.qt_controls import _contrast, workspace_style

        # The second pair is the dark theme where unchecked boxes disappeared:
        # the theme's mid color sat almost on the panel.
        for base, text, mid in (("#ffffff", "#202020", "#b8b8b8"), ("#1e2124", "#eeeeee", "#2a2e32")):
            palette = QPalette()
            palette.setColor(QPalette.ColorRole.Base, QColor(base))
            palette.setColor(QPalette.ColorRole.Text, QColor(text))
            palette.setColor(QPalette.ColorRole.Mid, QColor(mid))
            style = workspace_style(palette)
            edge = re.search(r"QCheckBox::indicator:unchecked \{[^}]*border: 1px solid (#[0-9a-f]+)", style)
            self.assertIsNotNone(edge, "the outline is a computed color, not palette(mid)")
            self.assertGreaterEqual(_contrast(QColor(edge[1]), QColor(base)), 3)

    def test_compound_and_text_reopen_and_review_as_verified_contours(self):
        window = self.window
        window.open_design()
        design = window.design
        project = compound_project()
        design.replace_document(project)

        self.assertFalse(design.text_button.isEnabled(), "Edit Text needs text selected")
        design.begin_text(at=(60, 40))
        design.text_box.setPlainText("O")
        design.finish_text()
        self.assertIsNone(design.text_box)
        self.assertTrue(design.text_button.isEnabled())
        self.assertEqual(design.project.shapes[1].text.value, "O")
        design.change_selected(x=110, y=40)
        path = self.config_path / "compounds.scc-template"
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            self.assertTrue(design.save())
        reopened = editor_model.load_project(path)
        with mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            design.open_project()
        self.assertEqual(design.project, reopened)
        window.open_send_workspace()
        self.assertFalse(window.job.blocked)
        self.assertCountEqual(window.job.paths, reopened.artwork().paths)
        self.assertEqual(len(window.job.paths), 4)

    def test_send_does_not_reuse_deleted_design_paths(self):
        window = self.window
        window.show()
        window.open_design(blank=True)
        design = window.design
        design.commit_shapes((editor_model.Shape("Rectangle", 30, 30),), (0,))
        window.open_send_workspace()
        self.assertEqual(len(window.job.paths), 1)
        previous = window.reviewed_design
        window.open_design()
        design.commit_shapes((), ())
        window.open_send_workspace()
        self.assertFalse(window.send_open)
        self.assertIn("No cut paths in this design", design.status.text())
        self.assertTrue(design.notice_bar.isVisible())
        self.assertIs(window.reviewed_design, previous)
        design.undo()
        self.assertFalse(design.notice_bar.isVisible())
        window.open_send_workspace()
        self.assertEqual(len(window.job.paths), 1)
        self.assertIs(window.reviewed_design, previous)

    def test_workspace_switch_leaves_an_empty_design_open_without_reviewing_it(self):
        window = self.window
        original_job = window.job
        window.open_send_workspace()
        window.open_design()
        design = window.design
        design.commit_shapes((), ())
        self.assertTrue(design.review_button.isHidden())
        self.assertIn(design.dock.SEND, design.dock.top.keys, "the Send tab is there to choose")
        window.open_send_workspace()
        self.assertEqual(window.tabs.currentIndex(), window.tab("Send"))
        self.assertIsNone(window.reviewed_design)
        self.assertEqual(window.job.paths, original_job.paths)
        window.open_design()
        self.assertFalse(window.send_open)
        self.assertFalse(design.project.shapes)

    def test_send_is_a_tab_of_the_dock_beside_properties_and_layers(self):
        window = self.window
        dock = window.design.dock
        self.assertEqual([dock.top.tab_text(key) for key in dock.top.keys], ["Properties", "Layers", "Send"])
        self.assertIs(dock.top.page(dock.SEND), window.send_view)
        self.assertEqual(dock.top.current_key(), dock.SEND, "Cutline opens on Send")
        self.assertFalse(window.preview.isHidden(), "the preview lies over the canvas while Send is on view")
        self.assertTrue(dock.bottom.isHidden(), "the panel tabs edit the design: Send has the whole dock")
        window.open_send_workspace()
        self.assertEqual(dock.top.current_key(), dock.SEND, "choosing the current tab keeps it current")
        # A click on another tab shows the design: the preview goes, the panel tabs come back.
        dock.top.select(dock.LAYERS)
        self.assertFalse(window.send_open)
        self.assertTrue(window.preview.isHidden())
        self.assertFalse(dock.bottom.isHidden())
        dock.top.select(dock.PROPERTIES)
        self.assertTrue(window.preview.isHidden())
        # And a click on Send hands the design over, as the Send switch did.
        with mock.patch.object(window, "send_from_design", wraps=window.send_from_design) as handoff:
            dock.top.select(dock.SEND)
        handoff.assert_called_once_with()
        self.assertTrue(window.send_open)
        self.assertFalse(window.preview.isHidden())
        # A panel's command is for the design: it leaves Send for its tab.
        window.design.dock.open("transform")
        self.assertFalse(window.send_open)
        self.assertEqual(dock.bottom.current_key(), "transform")
        self.assertTrue(window.preview.isHidden())

    def test_a_refused_tab_change_puts_the_tab_back(self):
        window = self.window
        dock = window.design.dock
        # A cut is running: the design stays covered, and the message says why.
        window.active_job = object()
        dock.top.select(dock.PROPERTIES)
        self.assertEqual(dock.top.current_key(), dock.SEND)
        self.assertFalse(window.preview.isHidden())
        self.assertIn("Wait for the cutter operation", window.notice.text())
        window.active_job = None
        dock.top.select(dock.PROPERTIES)
        self.assertEqual(dock.top.current_key(), dock.PROPERTIES)
        # A design with nothing to cut, after one was sent: Send stays closed.
        design = window.design
        design.commit_shapes((editor_model.Shape("Rectangle", 30, 30),), (0,))
        dock.top.select(dock.SEND)
        self.assertTrue(window.send_open)
        dock.top.select(dock.PROPERTIES)
        design.commit_shapes((), ())
        dock.top.select(dock.SEND)
        self.assertEqual(dock.top.current_key(), dock.PROPERTIES)
        self.assertTrue(window.preview.isHidden())
        self.assertIn("No cut paths in this design", design.status.text())

    def test_an_edit_made_under_send_shows_the_design(self):
        window = self.window
        design = window.design
        window.open_design()
        design.commit_shapes((editor_model.Shape("Rectangle", 30, 30),), (0,))
        window.open_send_workspace()
        self.assertTrue(window.send_open)
        design.undo()   # Ctrl+Z works anywhere in the window
        self.assertFalse(window.send_open, "the change is shown, not made out of sight")
        self.assertTrue(window.preview.isHidden())
        window.open_send_workspace()
        # Choosing a tool is for the design too.
        design.tool.setCurrentText("Rectangle")
        self.assertFalse(window.send_open)
        # What Send itself changes leaves Send on view: a setting, or the untouched design it draws again.
        window.open_send_workspace()
        window.blade["force"].setValue(window.blade["force"].value() + 1)
        self.assertTrue(window.send_open)

    def test_the_untouched_design_follows_sends_layout(self):
        window = self.window
        design = window.design
        self.assertEqual(len(design.project.shapes), len(window.job.grid.cards))
        self.assertEqual((design.project.width, design.project.height),
                         (window.job.grid.sheet_w_mm, window.job.grid.sheet_h_mm))
        window.select("layout_preset", "mtg-cameo-a4")
        self.assertEqual(window.job.grid.sheet_name, "A4")
        self.assertTrue(window.send_open, "drawing the design again leaves Send on view")
        self.assertEqual((design.project.width, design.project.height),
                         (window.job.grid.sheet_w_mm, window.job.grid.sheet_h_mm), "Design shows Send's sheet")
        self.assertEqual(len(design.project.shapes), len(window.job.grid.cards))
        self.assertFalse(design.history.past, "nothing to undo: the design is still as Cutline drew it")
        # A design someone has worked on is theirs: Send's layout no longer redraws it.
        window.open_design()
        design.commit_shapes(design.project.shapes[:1], (0,))
        edited = design.project
        window.show_send()   # as the Cutter menu's commands do: nothing is handed over
        window.select("layout_preset", qt_gui.layout_presets.DEFAULT_KEY)
        self.assertEqual(design.project, edited)

    def test_cut_groups_appear_only_for_a_grouped_send(self):
        window = self.window
        window.tabs.setCurrentIndex(window.tab("Send"))
        window.refresh_send()
        self.assertTrue(window.group_box.isHidden(), "no artwork: the empty Cut groups box stays hidden")
        window.open_design()
        design = window.design
        design.commit_shapes((editor_model.Shape("Rectangle", 30, 40),
                              editor_model.Shape("Line", 80, 40, action="Score")), (0, 1))
        window.review_design(design.project, editor_model.ALL_ACTIONS)
        window.refresh_send()
        self.assertFalse(window.group_box.isHidden(), "grouped artwork shows its groups")

    def test_a_design_layers_settings_fill_sends_groups_and_reach_the_cut(self):
        from dataclasses import replace

        window = self.window
        window.open_design()
        design = window.design
        shapes = (editor_model.Shape("Rectangle", 20, 20, 30, 30, layer="Kiss"),
                  editor_model.Shape("Ellipse", 80, 20, 30, 30, layer="Die"))
        layers = (editor_model.Layer("Die", material="Cardstock", holder=2, overrides=(("force", 7),)),
                  editor_model.Layer("Kiss", material="Lost material"))
        window.review_design(replace(design.project, shapes=shapes, layers=layers), "Cut")
        window.refresh_send()
        self.assertEqual(window.group_assignments(), (
            actions.Assignment("Die", "Cardstock", 2, (("force", 7),)),),
            "a layer whose material is not saved here is not sent with other settings")
        boxes = {box.title(): box for box in (window.group_layout.itemAt(i).widget()
                                              for i in range(window.group_layout.count()))}
        note = lambda title: boxes[title].findChild(QLabel)
        self.assertEqual(note("Die · 1 paths").text(), "Layer sets force 7")
        self.assertEqual(note("Kiss · 1 paths").text(), 'Material "Lost material" is not saved. Choose a material.')
        with mock.patch.object(qt_gui.send_sections, "cut_summary", return_value=("", False)) as summary:
            window.refresh_section_summaries()
        self.assertEqual(summary.call_args.kwargs["missing"], 1, "the collapsed summary says a group is waiting")
        # Choosing a saved material clears the note and the warning; the group is then the user's to send.
        window.group_rows["Kiss"][1].setCurrentIndex(window.group_rows["Kiss"][1].findData("Cardstock"))
        self.assertTrue(note("Kiss · 1 paths").isHidden())
        with mock.patch.object(qt_gui.send_sections, "cut_summary", return_value=("", False)) as summary:
            window.refresh_section_summaries()
        self.assertEqual(summary.call_args.kwargs["missing"], 0)

    def shortcut(self, keys):
        """The window's one command with these keys, live wherever the focus is in it."""
        from PySide6.QtGui import QKeySequence
        wanted = QKeySequence(keys)
        found = [action for action in self.window.design.actions() if wanted in action.shortcuts()]
        self.assertEqual(len(found), 1, keys)
        self.assertEqual(found[0].shortcutContext(), qt_gui.Qt.ShortcutContext.WidgetWithChildrenShortcut)
        return found[0]

    def test_send_keeps_its_keyboard_shortcuts_in_the_one_window(self):
        window = self.window
        window.show()
        self.app.processEvents()
        preview, canvas = window.preview, window.design.canvas
        for keys, page in (("Ctrl+1", "Layout"), ("Ctrl+2", "Sheet"), ("Ctrl+3", "Send")):
            self.shortcut(keys).trigger()
            self.assertEqual(window.tabs.currentIndex(), window.tab(page), keys)
        # One Open…: with Send on view it takes designs, cut files, and print files alike.
        with mock.patch.object(window, "select_open", return_value=None) as opened:
            self.shortcut("Ctrl+O").trigger()
        opened.assert_called_once()
        # The zoom keys are the canvas's, and the preview over it goes along.
        scale = preview.transform().m11()
        self.shortcut("Ctrl+=").trigger()
        self.assertAlmostEqual(preview.transform().m11(), scale * 1.25)
        self.shortcut("Ctrl+-").trigger()
        self.assertAlmostEqual(preview.transform().m11(), scale)
        self.shortcut("Ctrl+0").trigger()
        self.assertEqual(preview.transform(), canvas.transform())
        # Silhouette Studio's Show Design key (Ctrl+F1 is its Design Page Settings, Page Setup in Design).
        self.shortcut("Ctrl+Alt+D").trigger()
        self.assertFalse(window.send_open)
        # With the design on view, Open… opens a design.
        with mock.patch.object(QFileDialog, "getOpenFileName", return_value=("", "")) as picker, \
                mock.patch.object(window, "select_open", return_value=None) as opened:
            self.shortcut("Ctrl+O").trigger()
        picker.assert_called_once()
        opened.assert_not_called()
        self.shortcut("Ctrl+F2").trigger()
        self.assertTrue(window.send_open)
        # Nothing that moves the cutter is one keystroke away: these are all the keys Send adds.
        added = [action for action in (*self.menu_actions_of(window.menu_bar, "&Help"), *window.send_menu.actions(),
                                       *window.cutter_menu.actions(), window.close_print_action,
                                       window.paired_cut_action, window.package_action,
                                       window.edit_in_design_action, window.reset_layout_action,
                                       window.export_templates_action, *window.material_actions)
                 if not action.shortcut().isEmpty()]
        self.assertEqual(sorted(action.text() for action in added), ["Cut Job", "Layout", "Printed Sheet", "Setup Guide"])
        self.assertEqual(window.send_view.actions(), [], "the Send tab has no keys of its own to escape that list")

    def test_send_palette_selects_a_material_from_layout(self):
        window = self.window
        window.show()
        presets.save_blade_settings(presets.STARTING_NAME, new_name="Palette stock", force=16,
                                    speed=5, depth=None, passes=2)
        window.refresh_preset_choices()
        window.load_materials()
        window.tabs.setCurrentIndex(window.tab("Layout"))
        self.assertNotEqual(window.job.preset.name, "Palette stock")
        with mock.patch.object(qt_controls.CommandPaletteDialog, "exec"):
            self.shortcut("Ctrl+Alt+K").trigger()
        dialog = window.command_palette_dialog
        dialog.search.setText("Material: Palette stock")
        dialog.search.returnPressed.emit()
        self.assertEqual(window.tabs.currentIndex(), window.tab("Send"))
        self.assertEqual(window.choice("preset"), "Palette stock")
        self.assertEqual(window.job.preset.name, "Palette stock")
        self.assertEqual(window.job.settings.force, 16)

    def test_troubleshooting_opens_the_controls_its_advice_names(self):
        window = self.window
        help_menu = next(action.menu() for action in window.menu_bar.actions() if action.text() == "&Help")
        self.assertIn("Troubleshoot a Cut…", [action.text() for action in help_menu.actions()])
        window.follow_troubleshooting(qt_gui.OPEN_SHEET)
        self.assertEqual(window.tabs.currentIndex(), window.tab("Sheet"))
        window.follow_troubleshooting(qt_gui.DIAL_IN)
        self.assertEqual(window.tabs.currentIndex(), window.tab("Send"))
        self.assertTrue(window.tuning)
        window.tabs.setCurrentIndex(window.tab("Sheet"))
        window.follow_troubleshooting(qt_gui.CUT_SETTINGS)
        self.assertEqual(window.tabs.currentIndex(), window.tab("Send"))
        with mock.patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Rejected) as shown, \
                mock.patch.object(window, "follow_troubleshooting") as follow:
            window.troubleshoot_cut(False)
            window.troubleshoot_cut(qt_gui.REGISTRATION_PROBLEM)
        self.assertEqual(shown.call_count, 2)
        follow.assert_not_called()
        with mock.patch.object(window, "open_machine_calibration") as cal:
            window.follow_troubleshooting(qt_gui.CALIBRATE)
        cal.assert_called_once_with()

    def test_file_menu_changes_pages_only_after_opening_the_print_file(self):
        window = self.window
        window.open_send_workspace()
        file_menu, *_ = window.menu_bar.actions()
        open_print = next(action for action in file_menu.menu().actions() if action.text() == "Open…")
        with mock.patch.object(window, "select_open", return_value=None):
            open_print.trigger()
        self.assertEqual(window.tabs.currentIndex(), window.tab("Send"))
        self.assertIsNone(window.pdf)
        path = Path("print.pdf")
        with mock.patch.object(window, "select_open", return_value=path), \
             mock.patch.object(window, "measure_sheet") as measure:
            open_print.trigger()
        self.assertEqual(window.tabs.currentIndex(), window.tab("Sheet"))
        self.assertEqual(window.pdf, path)
        measure.assert_called_once()

    def test_choosing_a_material_applies_it_and_saving_updates_that_material(self):
        window = self.window
        with mock.patch.object(presets, "factory_presets", return_value={}):
            presets.save_blade_settings(presets.STARTING_NAME, new_name="Sample", force=16,
                                        speed=5, depth=None, passes=2)
            window.refresh_preset_choices()
            window.load_materials()
            self.assertEqual(window.job.settings.force, 25)
            self.assertIn("Card Maker guide", window.material_note.text())
            window.select("preset", "Sample")
            self.assertEqual(window.job.settings.force, 16)
            self.assertTrue(window.save_preset_btn.isEnabled())
            window.blade["force"].setValue(18)
            window.save_preset()
            self.assertEqual(presets.get("Sample").cut_settings().force, 18)
            window.save_preset("Copy of Sample")
            self.assertEqual(window.choice("preset"), "Copy of Sample")
            self.assertEqual(window.job.preset.name, "Copy of Sample")

    def test_material_actions_fit_the_compact_panel(self):
        window = self.window
        window.resize(850, 600)
        window.show()
        window.tabs.setCurrentIndex(window.tab("Send"))
        window.send_advanced.disclosure.setChecked(True)
        self.app.processEvents()
        page = window.tabs.currentWidget()
        self.assertEqual(page.horizontalScrollBar().maximum(), 0)

        font = window.font()
        font.setPointSize(15)
        window.setFont(font)
        window.resize(720, 520)
        QTest.qWait(30)
        self.assertEqual(page.horizontalScrollBar().maximum(), 0)
        for button in (window.save_preset_btn, window.save_new_preset_btn, window.delete_preset_btn,
                       window.import_csv_btn, window.import_folder_btn, window.restore_materials_btn):
            self.assertGreaterEqual(button.width(), button.minimumSizeHint().width(), button.text())

    def test_delete_acts_on_the_chosen_material_and_only_custom_ones(self):
        window = self.window
        window.load_materials()
        self.assertFalse(window.delete_preset_btn.isEnabled(), "built-in presets cannot be deleted")

        with TemporaryDirectory() as folder, \
             mock.patch.object(presets, "user_dir", return_value=Path(folder)):
            custom = presets.save_blade_settings(
                presets.STARTING_NAME, force=18, speed=10, depth=2, passes=1,
                new_name="Custom Qt Test")
            window.refresh_preset_choices()
            window.load_materials()
            window.select("preset", "Custom Qt Test")
            self.assertEqual(window.job.settings.force, 18)
            self.assertTrue(window.delete_preset_btn.isEnabled())
            self.assertIn("Custom Qt Test", window.delete_preset_btn.text())
            with mock.patch.object(window, "confirm", return_value=True) as confirm:
                window.delete_selected_preset()
            self.assertEqual(confirm.call_args.kwargs.get("confirm_label"), "Delete Preset")
            self.assertFalse(custom.exists())
            self.assertEqual(window.choice("preset"), presets.STARTING_NAME)
            self.assertFalse(window.delete_preset_btn.isEnabled())

    def test_manual_depth_fits_with_a_large_font(self):
        window = self.window
        font = self.app.font()
        font.setPointSize(18)
        window.resize(980, 760)
        window.show()
        window.open_send_workspace()
        window.blade["depth"].setValue(-1)
        field = window.blade["depth"]
        entry = field.lineEdit()
        field.setFont(font)
        entry.setFont(font)
        self.app.processEvents()
        self.assertEqual(entry.text(), "Manual")
        self.assertEqual(entry.font().pointSize(), 18)
        self.assertGreaterEqual(entry.contentsRect().width(),
                                entry.fontMetrics().horizontalAdvance(entry.text()) + 4)
        self.assertIsNone(window.job.settings.depth)

    def test_workspace_menus_open_send_settings_and_run_design_commands(self):
        window = self.window
        design = window.design
        self.assertIs(window.menu_bar, design.menu_bar, "one menu bar: the window's")
        menus = {action.text().replace("&", ""): action.menu() for action in window.menu_bar.actions()}
        self.assertEqual(tuple(menus), ("File", "Edit", "Object", "Type", "Select", "Effect", "Cutter", "View",
                                        "Window", "Help"))
        window.open_design()
        advanced = next(action for action in window.send_menu.actions() if action.text() == "More Cut Options")
        self.assertIn(window.send_menu.menuAction(), menus["View"].actions())
        advanced.trigger()
        self.assertTrue(window.send_open, "a Send command puts Send on view")
        self.assertEqual(window.tabs.currentIndex(), window.tab("Send"))
        self.assertTrue(window.send_advanced.disclosure.isChecked())
        # The sheet lies on the mat Design shows, whose rim has the feed arrow, above the sheet.
        arrow = next(item for item in window.preview.scene().items() if item.toolTip() == "Feed this edge into the cutter")
        self.assertAlmostEqual(arrow.sceneBoundingRect().center().x(), design.mat_bounds().width() / 2)
        self.assertLess(arrow.sceneBoundingRect().bottom(), 0)
        # Without the mat the sheet has an arrow of its own, at its middle.
        design.show_mat.setChecked(False)
        window.rebuild()
        arrow = next(item for item in window.preview.scene().items() if item.toolTip() == "Feed this edge into the cutter")
        self.assertAlmostEqual(arrow.sceneBoundingRect().center().x(), window.job.grid.sheet_w_mm / 2)
        design.show_mat.setChecked(True)
        window.open_design()
        self.assertIs(menus["Cutter"], window.cutter_menu)
        cutter_items = [action.text() for action in menus["Cutter"].actions() if not action.isSeparator()]
        self.assertIn("Calibrate Cutter…", cutter_items)
        self.assertTrue(all(action.shortcut().isEmpty() for action in menus["Cutter"].actions()),
                        "nothing that moves the cutter is one keystroke away")
        guide = next(action for action in menus["Cutter"].actions() if action.text() == "Dial In a Material…")
        guide.trigger()
        self.assertTrue(window.send_open)
        self.assertTrue(window.tuning)
        window.close_material_guide()
        window.open_design()
        self.assertIn(design.save_action, menus["File"].actions())
        select_all = next(action for action in menus["Select"].actions() if action.text() == "Select All")
        select_all.trigger()
        self.assertEqual(len(design.selection()), len(design.project.shapes))

    @staticmethod
    def menu_actions(bar):
        """Every command in a menu bar, submenus included, by its label."""
        found = []

        def walk(menu):
            for action in menu.actions():
                if action.menu():
                    walk(action.menu())
                elif action.text():
                    found.append(action)

        for action in bar.actions():
            walk(action.menu())
        return found

    def test_both_menu_bars_keep_the_craft_apps_order_and_no_menu_is_empty(self):
        from tests import menu_inventory
        window = self.window
        window.open_design()
        for bar in (window.menu_bar, window.design.menu_bar):
            titles = [action.text() for action in bar.actions()]
            self.assertTrue(menu_inventory.in_craft_order(titles), titles)
            self.assertEqual([title for title in titles if not self.menu_actions_of(bar, title)], [])

    def menu_actions_of(self, bar, title):
        menu = next(action.menu() for action in bar.actions() if action.text() == title)
        return [action for action in menu.actions() if not action.isSeparator()]

    def test_every_command_from_before_the_craft_menus_is_still_in_a_menu(self):
        from tests import menu_inventory
        window = self.window
        send = [action.text() for action in self.menu_actions(window.menu_bar)]
        self.assertEqual(menu_inventory.missing(send, menu_inventory.SEND), [])
        window.open_design()
        design = [action.text() for action in self.menu_actions(window.design.menu_bar)]
        self.assertEqual(menu_inventory.missing(design, menu_inventory.DESIGN), [])

    def test_design_keys_follow_silhouette_then_illustrator_and_none_is_shared(self):
        window = self.window
        window.open_design()
        actions = self.menu_actions(window.design.menu_bar)
        by_label = {action.text(): action for action in actions}
        # menu.md's keys: Silhouette Studio's where it has one, else Illustrator's.
        expected = {
            "Import…": ["Ctrl+Shift+O"], "Library…": [], "Page Setup…": ["Ctrl+F1"],
            "Redo": ["Ctrl+Shift+Z", "Ctrl+Y"], "Paste in Front": ["Ctrl+F"], "Preferences…": ["Ctrl+K"],
            "Select All": ["Ctrl+A"], "Deselect": ["Ctrl+Shift+A"], "Weld": ["Ctrl+Shift+W"], "Simplify": ["Ctrl+J"],
            "Paper Grid": ["Ctrl+'"], "Snap to Grid": ["Ctrl+Shift+'"], "Guides": ["Ctrl+;"],
            "Print Border": ["Ctrl+Shift+P"], "Cut Border": ["Ctrl+Shift+L"], "Page Focus": [],
            "Grid Settings…": ["Ctrl+F4"], "Send": ["Ctrl+F2", "Ctrl+L"], "Setup Guide": ["F1"],
        }
        for label, keys in expected.items():
            with self.subTest(label=label):
                self.assertEqual([key.toString() for key in by_label[label].shortcuts()], keys)
        keys = [key.toString() for action in actions for key in action.shortcuts()]
        self.assertEqual(sorted({key for key in keys if keys.count(key) > 1}), [], "one key, one command")

    def test_preferences_round_trip_with_the_menus(self):
        from cutline import qt_controls
        app = QApplication.instance()
        self.addCleanup(qt_controls.apply_theme, app, "System")
        window = self.window
        window.open_design()
        design = window.design
        named = [action for action in self.menu_actions(window.menu_bar) if action.text() == "Preferences…"]
        self.assertEqual(named, [window.preferences_action], "one Preferences in the window")
        preferences = next(action for action in design.edit_menu.actions() if action.text() == "Preferences…")
        self.assertIs(preferences, window.preferences_action)
        self.assertEqual(preferences.shortcut().toString(), "Ctrl+K")
        preferences.trigger()
        fields = window.preference_fields
        self.assertEqual(fields["theme"].currentText(), "Dark", "nothing saved: Dark")
        self.assertEqual(fields["units"].currentData(), design.unit)
        was = window.colorblind.isChecked()
        self.assertEqual(fields["colorblind"].isChecked(), was)
        from cutline import desktop_help
        self.assertEqual(fields["colorblind"].toolTip(), desktop_help.COLORBLIND_HELP, "the shared help text")

        def mat_fill():
            return {item.brush().color().name() for item in design.canvas.scene().items()
                    if hasattr(item, "brush") and item.brush().color().name() in ("#e0e0e0", "#f3f5f8")}

        fields["theme"].setCurrentText("Light")
        self.assertEqual(qt_gui.config.theme(), "Light")
        self.assertGreater(app.palette().window().color().lightnessF(), 0.5)
        self.assertEqual(mat_fill(), {"#f3f5f8"})
        fields["theme"].setCurrentText("Dark")
        self.assertEqual(qt_gui.config.theme(), "Dark")
        self.assertEqual(app.palette().window().color().name(), "#323232")
        self.assertEqual(app.palette().base().color().name(), "#1e1e1e")
        self.assertEqual(qt_controls.accent_color(app.palette()).name(), "#378ef0")
        self.assertIn("#378ef0", window.shell.styleSheet())
        self.assertEqual(mat_fill(), {"#e0e0e0"})
        other = "in" if design.unit == "mm" else "mm"
        fields["units"].setCurrentIndex(fields["units"].findData(other))
        self.assertEqual(design.unit, other)
        self.assertTrue(design.unit_actions[other].isChecked(), "View ▸ Units agrees")
        self.assertEqual(qt_gui.config.load_design_ui()["units"], other)
        fields["colorblind"].setChecked(not was)
        self.assertEqual(window.colorblind.isChecked(), not was)
        self.assertEqual(qt_gui.config.load_settings()["colorblind_mode"], not was)
        window.preferences.reject()
        # The menus change them back; the dialog reads what they set.
        back = "mm" if other == "in" else "in"
        design.unit_actions[back].trigger()
        window.colorblind.setChecked(was)
        preferences.trigger()
        fields = window.preference_fields
        self.assertEqual((fields["theme"].currentText(), fields["units"].currentData(), fields["colorblind"].isChecked()),
                         ("Dark", back, was))
        window.preferences.reject()

    # The Dark and Light themes' type before Text size, unrounded: 9 pt body text (appearance.METRICS)
    # and the sizes workspace_style derives from it. Default must still set these.
    TODAY_TYPE = {"title": 11.25, "panelTitle": 10.08, "caption": 8.5, "fieldLabel": 8.55}
    # And as the style sheet wrote them, to a tenth (9.0 × 0.95 is 8.5499... in floating point).
    TODAY_SHEET = (9.0, {"title": 11.2, "panelTitle": 10.1, "caption": 8.5, "fieldLabel": 8.5})

    @classmethod
    def applied_type(cls, window):
        """The app's body text size and the label roles' sizes in the workspaces' style sheet, in points."""
        import re
        sheet = window.shell.styleSheet()
        roles = {role: float(re.search(r'QLabel\[role="%s"\] \{ font-size: ([\d.]+)pt;' % role, sheet).group(1))
                 for role in cls.TODAY_TYPE}
        return QApplication.instance().font().pointSizeF(), roles

    def test_text_size_in_preferences_scales_the_theme_type_and_is_saved(self):
        from cutline import desktop_help
        app = QApplication.instance()
        self.addCleanup(qt_controls.apply_theme, app, "System")
        window = self.window
        window.set_theme("Dark")
        window.preferences_action.trigger()
        field = window.preference_fields["text_size"]
        self.assertEqual([field.itemText(i) for i in range(field.count())], ["Small", "Default", "Large", "Larger"])
        self.assertEqual(field.currentText(), "Default", "nothing saved: Default")
        self.assertEqual((field.accessibleName(), field.toolTip()),
                         (desktop_help.TEXT_SIZE_NAME, desktop_help.TEXT_SIZE_HELP), "the shared name and help")
        form = window.preferences.layout()
        self.assertEqual(form.labelForField(field).text(), desktop_help.TEXT_SIZE_NAME)
        self.assertEqual(form.getWidgetPosition(field)[0],
                         form.getWidgetPosition(window.preference_fields["theme"])[0] + 1, "the row under Theme")
        self.assertEqual(self.applied_type(window), self.TODAY_SHEET, "Default: the sizes as they were")
        for name, factor in (("Larger", 1.33), ("Small", 0.83), ("Large", 1.17)):
            field.setCurrentText(name)
            self.assertEqual(qt_gui.config.load_settings()["text_size"], name, "saved as it changes")
            body, roles = self.applied_type(window)
            self.assertAlmostEqual(body, 9.0 * factor, places=6, msg=name)
            for role, today in self.TODAY_TYPE.items():
                self.assertAlmostEqual(roles[role], today * factor, delta=0.051, msg=(name, role))
        window.set_theme("Light")
        self.assertAlmostEqual(app.font().pointSizeF(), 9.0 * 1.17, places=6, msg="a theme change keeps the size")
        # System: the desktop's own size is the base. Offscreen Qt's desktop font is 9 pt, the
        # themes' own size, so the desktop here is given 11 pt to tell the two apart.
        from PySide6.QtGui import QFont
        style, palette, font = qt_controls._THEME["system"]
        desktop = QFont(font)
        desktop.setPointSizeF(11.0)
        with mock.patch.dict(qt_controls._THEME, {"system": (style, palette, desktop)}):
            window.set_theme("System")
            field.setCurrentText("Default")
            self.assertEqual(app.font(), desktop, "System at Default: the desktop's font, untouched")
            body, roles = self.applied_type(window)
            self.assertEqual(roles["title"], round(11.0 * 1.25, 1))
            field.setCurrentText("Larger")
            self.assertAlmostEqual(app.font().pointSizeF(), 11.0 * 1.33, places=6)
            for role, size in self.applied_type(window)[1].items():   # both to a tenth: 0.05 × 1.33 + 0.05 apart
                self.assertAlmostEqual(size, roles[role] * 1.33, delta=0.12, msg=role)
        window.preferences.reject()

    def test_a_restart_applies_the_saved_text_size_and_nonsense_reads_as_default(self):
        app = QApplication.instance()
        self.addCleanup(qt_controls.apply_theme, app, "System")
        qt_gui.config.save_theme("Dark")
        qt_gui.config.save_text_size("Larger")
        qt_gui.apply_saved_appearance(app)   # as main() does, before the window
        window = qt_gui.Window()
        body, roles = self.applied_type(window)
        self.assertAlmostEqual(body, 9.0 * 1.33, places=6)
        self.assertAlmostEqual(roles["title"], self.TODAY_TYPE["title"] * 1.33, delta=0.051)
        window.open_preferences()
        self.assertEqual(window.preference_fields["text_size"].currentText(), "Larger")
        window.preferences.reject()
        qt_gui.config.save_settings({"theme": "Dark", "text_size": "Huge"})
        qt_gui.apply_saved_appearance(app)
        window = qt_gui.Window()
        self.assertEqual(self.applied_type(window), self.TODAY_SHEET, "an unknown size: Default")
        window.open_preferences()
        self.assertEqual(window.preference_fields["text_size"].currentText(), "Default")
        window.preferences.reject()

    def test_main_starts_with_the_saved_theme_and_text_size(self):
        app = QApplication.instance()
        self.addCleanup(qt_controls.apply_theme, app, "System")
        qt_gui.config.save_theme("Dark")
        qt_gui.config.save_text_size("Large")
        started = mock.Mock()
        started.return_value.exec.return_value = 0
        with mock.patch.object(qt_gui, "QApplication", started), mock.patch.object(qt_gui, "Window"), \
                mock.patch.object(qt_gui, "apply_theme") as applied, \
                mock.patch.object(qt_gui.debug_log, "configure"), mock.patch.object(qt_gui, "_set_windows_app_id"):
            self.assertEqual(qt_gui.main([]), 0)
        applied.assert_called_once_with(started.return_value, "Dark", "Large")

    def test_a_desktop_font_given_in_pixels_is_scaled_in_the_system_theme(self):
        from PySide6.QtGui import QFont
        app = QApplication.instance()
        self.addCleanup(qt_controls.apply_theme, app, "System")
        qt_controls.apply_theme(app, "System")      # so the desktop's own look is on record
        style, palette, font = qt_controls._THEME["system"]
        pixels = QFont(font)
        pixels.setPixelSize(15)
        with mock.patch.dict(qt_controls._THEME, {"system": (style, palette, pixels)}):
            qt_controls.apply_theme(app, "System", "Larger")
            self.assertEqual(app.font().pixelSize(), 20)        # 15 x 1.33
            qt_controls.apply_theme(app, "System", "Default")
            self.assertEqual(app.font().pixelSize(), 15)

    def test_new_document_cards_grow_to_hold_a_larger_text_size(self):
        """Each card's size line fits inside the card, in millimetres and inches; at Default the cards
        keep their size."""
        from PySide6.QtGui import QFontMetrics
        from PySide6.QtWidgets import QStyleOptionViewItem
        from cutline import qt_new_document
        app = QApplication.instance()
        self.addCleanup(qt_controls.apply_theme, app, "System")
        for size in ("Default", "Larger"):
            qt_controls.apply_theme(app, "Dark", size)
            dialog = qt_new_document.NewDocumentDialog()
            option = QStyleOptionViewItem()
            option.font = dialog.lists["Paper and Card"].font()
            card = dialog.delegate.sizeHint(option, None)
            if size == "Default":
                self.assertEqual(card, qt_new_document.CARD)
            line = QFontMetrics(dialog.delegate.size_font(option.font))
            room = card.width() - 20   # paint's text rectangle: 4 px around the face, 6 px inside it
            for preset in (preset for group in dialog.groups.values() for preset in group):
                for unit in ("mm", "in"):
                    self.assertLessEqual(line.horizontalAdvance(preset.size_text(unit)), room,
                                         (size, preset.name, unit))
            dialog.deleteLater()

    def test_the_app_reopens_on_the_material_used_last(self):
        window = self.window
        names = [window.controls["preset"].itemData(i) for i in range(window.controls["preset"].count())]
        other = next(name for name in names if name != qt_gui.config.DEFAULT_PRESET)
        window.select("preset", other)
        self.assertEqual(qt_gui.config.load_settings()["last_preset"], other)
        with mock.patch.object(window, "check_device"):
            reopened = qt_gui.Window()
        self.assertEqual(reopened.choice("preset"), other)
        self.assertEqual(reopened.blade["force"].value(),
                         presets.get(other, reopened.choice("cutter")).cut_settings().force)
        reopened.close()

        qt_gui.config.save_settings(dict(qt_gui.config.load_settings(), last_preset="A material since deleted"))
        fresh = qt_gui.Window()
        self.assertEqual(fresh.choice("preset"), qt_gui.config.DEFAULT_PRESET)
        fresh.close()

    def test_the_material_test_compares_two_settings_and_hides_pass_counts(self):
        window = self.window
        blade = window.blade
        window.tabs.setCurrentIndex(window.tab("Send"))
        self.assertTrue(window.staged_passes_btn.isVisibleTo(window))
        blade["force"].setValue(10)
        window.open_material_guide()
        # One pass at a time, and force, speed and depth live in A and B.
        for hidden in (blade["passes"], window.staged_passes_btn, blade["force"], blade["speed"]):
            self.assertFalse(hidden.isVisibleTo(window))
        a, b = window.guide_headers["A"], window.guide_headers["B"]
        self.assertTrue(a.text().startswith("Cut Settings A"))
        self.assertTrue(b.text().startswith("Cut Settings B"))
        self.assertIn("F10", a.text())
        self.assertIn("F10", b.text())
        self.assertTrue(a.isChecked(), "A opens with the test")
        self.assertEqual(window.guide_fields["A"]["force"].value(), 10, "both start from Cut Settings")
        self.assertEqual(window.guide_fields["B"]["force"].value(), 10)

        # Each opens and closes on its own; both can be open.
        b.setChecked(True)
        self.assertTrue(a.isChecked() and b.isChecked())
        self.assertTrue(window.guide_bodies["B"].isVisibleTo(window))
        a.setChecked(False)
        self.assertFalse(window.guide_bodies["A"].isVisibleTo(window))
        self.assertTrue(window.guide_bodies["B"].isVisibleTo(window))

        # The dropdown by Cut One Pass picks which one cuts.
        window.guide_fields["B"]["force"].setValue(28)
        self.assertEqual(blade["force"].value(), 10, "editing B leaves the chosen A alone")
        self.assertEqual(window.guide_pass_name, "A")
        window.guide_slot_choice.setCurrentIndex(window.guide_slot_choice.findData("B"))
        self.assertEqual(window.guide_pass_name, "B")
        self.assertEqual(blade["force"].value(), 28)
        window.guide_fields["B"]["force"].setValue(30)
        self.assertEqual(blade["force"].value(), 30)
        window.guide_slot_choice.setCurrentIndex(window.guide_slot_choice.findData("A"))
        self.assertEqual(blade["force"].value(), 10)

        window.guide_apply.click()
        self.assertEqual(window.guide_fields["A"]["force"].value(), blade["force"].value(),
                         "starting settings land in the chosen setting")

        window.back_to_send.click()
        for shown in (blade["passes"], window.staged_passes_btn, blade["force"]):
            self.assertTrue(shown.isVisibleTo(window))

        # When staged passes are configured, A inherits the final stage and B inherits Stage 1.
        stage = qt_gui.graphtec.PassStage
        window.set_blade_settings(qt_gui.graphtec.CutSettings().with_stages((stage(8, 12, 6, 1), stage(25, 12, 6, 1))))
        window.open_material_guide()
        self.assertFalse(window.staged_passes_panel.isVisibleTo(window))
        self.assertEqual(window.guide_fields["A"]["force"].value(), 25)
        self.assertEqual(window.guide_fields["A"]["speed"].value(), 12)
        self.assertEqual(window.guide_fields["B"]["force"].value(), 8)
        self.assertEqual(window.guide_fields["B"]["speed"].value(), 12)
        window.back_to_send.click()

    def test_staged_passes_dialog_and_default_off_advanced_depth(self):
        window = self.window
        blade = window.blade
        stage = qt_gui.graphtec.PassStage
        window.tabs.setCurrentIndex(window.tab("Send"))
        self.assertFalse(window.send_advanced.disclosure.isChecked(), "no need to open Advanced Options")
        self.assertTrue(window.staged_passes_btn.isVisibleTo(window))
        self.assertFalse(window.staged_passes_panel.isVisibleTo(window))

        blade["passes"].setValue(2)
        blade["depth"].setValue(6)
        dialog = window.edit_staged_passes()
        self.assertTrue(dialog.allow_different_depths.isEnabled())
        self.assertFalse(dialog.allow_different_depths.isChecked())
        self.assertFalse(dialog.depth_header.isVisibleTo(dialog))
        self.assertFalse(dialog.rows[0]["depth"].isVisibleTo(dialog))
        self.assertFalse(dialog.depth_warning.isVisibleTo(dialog))

        # Add 3 stages, edit force/speed/passes, reorder, and apply.
        dialog.rows[0]["force"].setValue(9)
        dialog.rows[0]["speed"].setValue(4)
        dialog.add_stage.click()
        dialog.rows[1]["force"].setValue(15)
        dialog.rows[1]["speed"].setValue(6)
        dialog.rows[1]["passes"].setValue(3)
        dialog.add_stage.click()
        dialog.rows[2]["force"].setValue(23)
        dialog.rows[2]["speed"].setValue(9)
        dialog.up[2].click()
        dialog.down[0].click()
        dialog.apply.click()

        def cuts():
            return [(s.force, s.speed, s.depth, s.passes) for s in (g.settings for g in window.job.action_groups)]

        self.assertEqual(cuts(), [(23, 9, 6, 1), (9, 4, 6, 2), (15, 6, 6, 3)])
        self.assertEqual(blade["passes"].value(), 6)
        self.assertFalse(window.staged_passes_btn.isVisibleTo(window))
        self.assertTrue(window.staged_passes_panel.isVisibleTo(window))
        self.assertEqual(len(window.stage_row_buttons), 3)
        for hidden in (blade["force"], blade["speed"], blade["passes"]):
            self.assertFalse(hidden.isVisibleTo(window))
        self.assertTrue(blade["depth"].isVisibleTo(window))

        # Underlying model fields still update the final stage and enforce total pass minimum.
        blade["passes"].setValue(1)
        self.assertEqual(blade["passes"].value(), 4)
        blade["force"].setValue(27)
        self.assertEqual(cuts()[-1], (27, 6, 6, 1))

        # Clicking a stage row opens the editor focused on that stage.
        dialog = window.edit_staged_passes(focus=1)
        self.assertFalse(dialog.allow_different_depths.isChecked())
        dialog.allow_different_depths.setChecked(True)
        self.assertTrue(dialog.depth_header.isVisibleTo(dialog))
        self.assertTrue(dialog.rows[0]["depth"].isVisibleTo(dialog))
        self.assertTrue(dialog.depth_warning.isVisibleTo(dialog))
        dialog.rows[0]["depth"].setValue(2)
        dialog.rows[1]["depth"].setValue(4)
        dialog.rows[2]["depth"].setValue(6)
        dialog.apply.click()
        self.assertEqual(cuts(), [(23, 9, 2, 1), (9, 4, 4, 2), (27, 6, 6, 1)])
        self.assertFalse(blade["depth"].isVisibleTo(window), "varying per-stage depth hides single depth control")

        window.save_preset("Three staged")
        self.assertEqual(presets.get("Three staged").cut_settings().stages(), (
            stage(23, 9, 2, 1), stage(9, 4, 4, 2), stage(27, 6, 6, 1),
        ))
        dialog = window.edit_staged_passes()
        self.assertTrue(dialog.allow_different_depths.isChecked())
        self.assertTrue(dialog.depth_warning.isVisibleTo(dialog))
        dialog.allow_different_depths.setChecked(False)
        self.assertFalse(dialog.depth_warning.isVisibleTo(dialog))
        dialog.remove[0].click()
        dialog.apply.click()
        self.assertEqual(cuts(), [(9, 4, 6, 2), (27, 6, 6, 1)])
        self.assertTrue(blade["depth"].isVisibleTo(window), "shared depth restores single depth control")

        # Manual depth disables the advanced depth toggle.
        blade["depth"].setValue(-1)
        dialog = window.edit_staged_passes()
        self.assertFalse(dialog.allow_different_depths.isEnabled())
        self.assertFalse(dialog.allow_different_depths.isChecked())
        self.assertFalse(dialog.depth_warning.isVisibleTo(dialog))
        dialog.reject()

        # Holder 2 disables the advanced depth toggle.
        blade["depth"].setValue(6)
        blade["holder"].setValue(2)
        dialog = window.edit_staged_passes()
        self.assertFalse(dialog.allow_different_depths.isEnabled())
        self.assertFalse(dialog.allow_different_depths.isChecked())
        dialog.reject()
        blade["holder"].setValue(1)

    def test_stage_rows_are_as_tall_as_their_text(self):
        """The Send tab is narrow and its buttons are low: neither may cut a row's text off."""
        window = self.window
        stage = qt_gui.graphtec.PassStage
        window.open_send_workspace()
        window.set_blade_settings(qt_gui.graphtec.CutSettings().with_stages(
            tuple(stage(30 + i, 20 + i, 8 + i, 10) for i in range(3))))
        window.show()
        qt_gui.QApplication.processEvents()
        self.assertEqual(len(window.stage_row_buttons), 3)
        for row in window.stage_row_buttons:
            for label in row.findChildren(qt_gui.QLabel):
                needed = label.heightForWidth(label.width()) if label.wordWrap() else label.sizeHint().height()
                self.assertGreaterEqual(label.height(), needed, label.text())

    def test_staged_passes_collapses_excess_stages_at_four_or_more(self):
        window = self.window
        stage = qt_gui.graphtec.PassStage
        window.tabs.setCurrentIndex(window.tab("Send"))

        three = tuple(stage(10 + i * 3, 6, 6, 1) for i in range(3))
        window.set_blade_settings(qt_gui.graphtec.CutSettings().with_stages(three))
        self.assertEqual(len(window.stage_row_buttons), 3)
        self.assertIsNone(window.stage_toggle_btn)

        four = tuple(stage(10 + i * 3, 6, 6, 1) for i in range(4))
        window.set_blade_settings(qt_gui.graphtec.CutSettings().with_stages(four))
        self.assertEqual(len(window.stage_row_buttons), 3)
        self.assertIsNotNone(window.stage_toggle_btn)
        window.stage_toggle_btn.click()
        self.assertEqual(len(window.stage_row_buttons), 4)
        self.assertIsNotNone(window.stage_toggle_btn)
        window.stage_toggle_btn.click()
        self.assertEqual(len(window.stage_row_buttons), 3)

        seven = tuple(stage(8 + i * 3, 6, 6, 1) for i in range(7))
        window.set_blade_settings(qt_gui.graphtec.CutSettings().with_stages(seven))
        self.assertEqual(len(window.stage_row_buttons), 3)
        window.stage_toggle_btn.click()
        self.assertEqual(len(window.stage_row_buttons), 7)

        # Dropping below 4 stages removes the toggle and resets expanded state.
        window.set_blade_settings(qt_gui.graphtec.CutSettings().with_stages(three))
        self.assertIsNone(window.stage_toggle_btn)
        self.assertFalse(window._stages_expanded)

    def test_staged_passes_wheel_scrolls_without_changing_values(self):
        stages = (qt_gui.graphtec.PassStage(8, 4, 6, 2),) * 12
        self.window.set_blade_settings(qt_gui.graphtec.CutSettings().with_stages(stages))
        dialog = self.window.edit_staged_passes()
        dialog.allow_different_depths.setChecked(True)
        self.app.processEvents()
        dialog.rows[0]["force"].setFocus()
        scroll = dialog.scroll.verticalScrollBar()
        for field in dialog.rows[0].values():
            scroll.setValue(0)
            center = field.rect().center()
            wheel = QWheelEvent(QPointF(center), QPointF(field.mapToGlobal(center)), QPoint(), QPoint(0, -120),
                                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(field, wheel)
            self.assertEqual(tuple(dialog.stages()), stages)
            self.assertGreater(scroll.value(), 0)
        dialog.reject()

    def test_staged_passes_keep_first_automatic_depth_when_editing_final_stage(self):
        window = self.window
        depth = window.blade["depth"]
        depth.setValue(-1)
        dialog = window.edit_staged_passes()
        dialog.add_stage.click()
        dialog.apply.click()
        depth.setValue(2)
        window.save_preset("From manual")
        depth.setValue(8)
        self.assertEqual([g.settings.depth for g in window.job.action_groups], [2, 8])
        window.select("preset", presets.STARTING_NAME)
        window.select("preset", "From manual")
        depth.setValue(6)
        self.assertEqual([g.settings.depth for g in window.job.action_groups], [2, 6])

    def test_send_keeps_the_view_when_the_canvas_was_resized_behind_it(self):
        # A second tab, or the window, changes the canvas's size while Send's preview is hidden.
        window = self.window
        window.resize(1280, 900)
        window.show()
        window.show_workspace(False)
        QApplication.processEvents()
        canvas = window.design.canvas
        window.resize(1280, 760)
        QApplication.processEvents()
        view = canvas.transform()
        window.show_workspace(True)
        QApplication.processEvents()
        self.assertEqual(canvas.transform(), view)
        self.assertEqual(window.preview.transform(), view)
        self.assertTrue(canvas.fitted)

    def test_a_click_on_a_stage_row_takes_a_typed_depth_and_opens_the_editor(self):
        # The click is what sets the typed depth. It was lost when that replaced the row under it.
        window = self.window
        window.resize(1280, 900)
        window.show()
        window.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(window))
        stage = qt_gui.graphtec.PassStage
        window.set_blade_settings(qt_gui.graphtec.CutSettings().with_stages((stage(8, 12, None, 1), stage(25, 12, None, 1))))
        depth, row = window.blade["depth"], window.stage_row_buttons[0]
        pane = depth
        while not isinstance(pane, qt_controls.QScrollArea):
            pane = pane.parentWidget()
        pane.ensureWidgetVisible(window.staged_passes_panel)
        QApplication.processEvents()
        depth.setFocus()
        depth.selectAll()
        QTest.keyClicks(depth, "7")
        point = row.mapTo(window, row.rect().center())
        self.assertIs(window.childAt(point), row)
        with mock.patch.object(window, "edit_staged_passes") as edit:
            QTest.mouseClick(window.windowHandle(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        edit.assert_called_once_with(focus=0)
        self.assertEqual([g.settings.depth for g in window.job.action_groups], [7, 7])

    def test_stepping_depth_gives_unset_stages_the_depth_it_is_left_at(self):
        window = self.window
        window.show()
        window.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(window))
        stage = qt_gui.graphtec.PassStage
        manual = qt_gui.graphtec.CutSettings().with_stages((stage(8, 12, None, 1), stage(25, 12, None, 1)))
        depth, elsewhere = window.blade["depth"], window.controls["preset"]
        depths = lambda: [g.settings.depth for g in window.job.action_groups]
        for control, key in ((depth, Qt.Key.Key_Up), (depth.slider, Qt.Key.Key_Right)):
            with self.subTest(control=type(control).__name__):
                elsewhere.setFocus()
                window.set_blade_settings(manual)
                control.setFocus()
                for value in (0, 1, 2):
                    QTest.keyClick(control, key)
                    self.assertEqual(depths(), [value, value])
                    self.assertTrue(depth.isVisibleTo(window))
                elsewhere.setFocus()
                depth.setValue(4)
                self.assertEqual(depths(), [2, 4], "left once, a later change is the last stage's")
                self.assertFalse(depth.isVisibleTo(window))

    def test_dragging_depth_gives_unset_stages_the_depth_it_ends_on(self):
        window = self.window
        stage = qt_gui.graphtec.PassStage
        manual = qt_gui.graphtec.CutSettings().with_stages((stage(8, 12, None, 1), stage(25, 12, None, 1)))
        window.set_blade_settings(manual)
        depth = window.blade["depth"]

        def drag(slider, *values):
            slider.setSliderDown(True)
            for value in values:
                slider.setSliderPosition(value)
                QApplication.processEvents()
                self.assertEqual([s.depth for s in window._effective_stages()], [value, value])
            slider.setSliderDown(False)

        drag(depth.slider, 1, 5)
        self.assertEqual([g.settings.depth for g in window.job.action_groups], [5, 5])
        # Its row goes once the stages differ, but only after the handle is let go.
        depth.slider.setSliderDown(True)
        depth.slider.setSliderPosition(7)
        QApplication.processEvents()
        self.assertTrue(depth.slider.isVisibleTo(window))
        depth.slider.setSliderDown(False)
        self.assertFalse(depth.slider.isVisibleTo(window))
        self.assertEqual([g.settings.depth for g in window.job.action_groups], [5, 7])

        # A tool that sets no depth, reported during the drag, still sends the depth to Manual.
        window.set_blade_settings(manual)
        depth.slider.setSliderDown(True)
        depth.slider.setSliderPosition(3)
        QApplication.processEvents()
        window.apply_tool_detection((3, 0))
        depth.slider.setSliderPosition(4)
        depth.slider.setSliderDown(False)
        self.assertEqual(depth.value(), -1)
        self.assertEqual([g.settings.depth for g in window.job.action_groups], [None, None])
        window.apply_tool_detection(())

        # The same when each step is slow and the stages follow only once the handle rests or is let go.
        window.set_blade_settings(manual)
        with mock.patch.object(qt_controls.FormSlider, "SLOW", -1):
            depth.slider.setSliderDown(True)
            for value in (1, 5):
                depth.slider.setSliderPosition(value)
                QApplication.processEvents()
            self.assertEqual(depth.value(), 1)
            depth.slider.setSliderDown(False)
        self.assertEqual([g.settings.depth for g in window.job.action_groups], [5, 5])

        window.set_blade_settings(manual)
        window.open_material_guide()
        self.addCleanup(window.close_material_guide)
        drag(window.guide_fields["A"]["depth"].slider, 1, 5)
        self.assertEqual([s.depth for s in window._effective_stages()], [5, 5])

    def test_send_has_the_docks_width_and_height_and_moves_nothing(self):
        window = self.window
        window.resize(1800, 900)
        window.show()
        self.app.processEvents()
        design = window.design
        self.assertTrue(window.send_open)
        # Step tabs in task order.
        self.assertEqual([window.tabs.tabText(i) for i in range(window.tabs.count())], ["Layout", "Printed Sheet", "Cut Job"])
        self.assertEqual(design.sidebar.width(), 320, "the dock's own width at this window size")
        self.assertEqual(window.send_view.height(), design.dock.top.stack.height())
        self.assertGreater(window.send_view.height(), design.sidebar.height() - 60, "Send has the dock's whole height")
        for index in range(window.tabs.count()):
            window.tabs.setCurrentIndex(index)
            self.app.processEvents()
            self.assertEqual(window.tabs.currentWidget().horizontalScrollBar().maximum(), 0, window.tabs.tabText(index))

        def places():
            self.app.processEvents()
            return {name: (widget.mapTo(window, QPoint()), widget.size()) for name, widget in (
                ("header", design.menu_bar.parentWidget()), ("commands", design.commands), ("tools", design.tool_scroll),
                ("canvas", design.canvas), ("dock", design.sidebar), ("tabs", design.dock.top.bar),
                ("status", design.status), ("zoom", design.zoom))}

        sending = places()
        self.assertEqual((window.preview.mapTo(window, QPoint()), window.preview.size()), sending["canvas"],
                         "the preview covers the canvas, edge to edge")
        page = design.canvas.mapFromScene(0, 0), design.canvas.mapFromScene(design.project.width, design.project.height)
        self.assertEqual((window.preview.mapFromScene(0, 0),
                          window.preview.mapFromScene(design.project.width, design.project.height)), page,
                         "the sheet lies exactly on the design's page")
        window.open_design()
        self.assertEqual(places(), sending, "nothing moves or resizes between Send and Design")
        self.assertEqual((design.canvas.mapFromScene(0, 0),
                          design.canvas.mapFromScene(design.project.width, design.project.height)), page)
        window.open_send_workspace()
        self.assertEqual(places(), sending)

    def test_a_blank_page_started_from_send_is_not_drawn_over(self):
        window = self.window
        window.open_design(blank=True)
        design = window.design
        self.assertEqual(design.project.shapes, ())
        window.show_send()
        window.select("layout_preset", "mtg-cameo-a4")
        self.assertEqual(window.job.grid.sheet_name, "A4")
        self.assertEqual(design.project.shapes, (), "a page someone started is theirs, though nothing is on it yet")

    def test_a_send_setting_that_redraws_the_design_keeps_the_view(self):
        from PySide6.QtCore import QPointF

        window = self.window
        window.resize(1280, 800)
        window.show()
        self.app.processEvents()
        design, preview = window.design, window.preview
        canvas = design.canvas
        preview.zoom_by(2.0)
        self.app.processEvents()
        view = canvas.transform().m11(), canvas.mapFromScene(QPointF(0, 0))
        shapes = design.project.shapes
        window.controls["radius_mm"].setValue(window.controls["radius_mm"].value() + 1)
        self.app.processEvents()
        self.assertNotEqual(design.project.shapes, shapes, "the untouched design is drawn again from Send's job")
        self.assertEqual((canvas.transform().m11(), canvas.mapFromScene(QPointF(0, 0))), view,
                         "on the same page, so the zoom and position stay")
        self.assertEqual(preview.transform(), canvas.transform())
        # A new sheet needs a refit even when the mat has not changed.
        window.select("layout_preset", "mtg-cameo-a4")
        self.app.processEvents()
        sheet = window.job.grid.sheet_w_mm, window.job.grid.sheet_h_mm
        self.assertEqual(sheet, (297, 210))
        self.assertTrue(preview.viewport().rect().contains(preview.mapFromScene(QPointF(0, 0))))
        self.assertTrue(preview.viewport().rect().contains(preview.mapFromScene(QPointF(*sheet))))

    def test_test_cuts_leave_the_dock_under_user_control(self):
        window = self.window
        design = window.design
        for material in (False, True):
            with self.subTest(material=material), mock.patch.object(window.tasks, "run"), \
                    mock.patch.object(window, "confirm", return_value=True):
                if material:
                    window.open_material_guide()
                design.set_sidebar_visible(False)
                if material:
                    window.confirm_guide_pass()
                else:
                    window.confirm_test_cut()
                self.assertTrue(window.sending)
                self.assertTrue(design.sidebar_holder.isHidden())
                design.set_sidebar_visible(True)
                self.assertFalse(design.sidebar_holder.isHidden())
                design.set_sidebar_visible(False)
                self.assertTrue(design.sidebar_holder.isHidden())
            window.release_job()

    def test_the_dock_stays_open_while_a_cut_runs(self):
        window = self.window
        window.show()
        self.app.processEvents()
        design = window.design
        design.toggle_panels()
        self.assertTrue(design.sidebar_holder.isHidden(), "with no cut running, the panels hide")
        with mock.patch.object(window.tasks, "run"):
            window.start_send(window.job, window.connection())
        self.assertFalse(design.sidebar_holder.isHidden(), "a cut brings back the dock: its Pause and Cancel are there")
        design.toggle_panels()  # restore the tools hidden before the cut
        self.assertTrue(design.tool_scroll.isVisible())
        design.toggle_panels()  # refusing to hide the dock must not hide just the tools
        self.assertTrue(design.tool_scroll.isVisible() and design.commands.isVisible())
        design.set_sidebar_visible(False)
        self.assertFalse(design.sidebar_holder.isHidden())
        self.assertTrue(window.pause_cut.isVisible() and window.cancel_cut.isVisible())
        with mock.patch.object(window, "bundle", True), mock.patch.object(window, "exported_design", (window.pdf,)), \
                mock.patch.object(window, "message"):
            next(c for c in window.palette_commands() if c.category == "Workspace").callback()
            self.assertTrue(window.send_open)
            for key in ("properties", "offset"):
                design.dock._rail_buttons[key].click()
                self.assertTrue(window.send_open)
                self.assertFalse(design.sidebar_holder.isHidden())
        window.release_job()
        design.set_sidebar_visible(False)
        self.assertTrue(design.sidebar_holder.isHidden())

    def test_leaving_send_goes_back_to_the_tab_it_was_chosen_from(self):
        window = self.window
        dock = window.design.dock
        dock.top.select(dock.LAYERS)
        dock.top.select(dock.SEND)
        self.assertTrue(window.send_open)
        window.open_design()
        self.assertEqual(dock.top.current_key(), dock.LAYERS)

    def test_the_preview_title_gives_way_with_an_ellipsis_in_a_narrow_dock(self):
        window = self.window
        window.resize(1800, 900)
        window.show()
        self.app.processEvents()
        title = window.preview_title
        self.assertEqual(title.shown_text(), "Sheet preview")
        window.resize(840, 600)
        self.app.processEvents()
        self.assertEqual(window.design.sidebar.width(), 260, "the dock at its narrowest")
        self.assertEqual(title.text(), "Sheet preview", "the whole title is still what a screen reader gets")
        self.assertTrue(title.shown_text().endswith("…"), title.shown_text())
        self.assertLessEqual(title.fontMetrics().horizontalAdvance(title.shown_text()), title.contentsRect().width())

    def test_the_preview_and_the_canvas_share_one_view(self):
        window = self.window
        window.resize(1280, 800)
        window.show()
        self.app.processEvents()
        design, preview = window.design, window.preview
        canvas = design.canvas

        def same_view():
            return (preview.transform() == canvas.transform()
                    and preview.mapToScene(QPoint(0, 0)) == canvas.mapToScene(QPoint(0, 0)))

        self.assertTrue(same_view())
        # The window's zoom strip zooms the canvas: the preview over it follows.
        design.zoom.in_button.click()
        design.zoom.in_button.click()
        self.assertTrue(same_view())
        # Zooming and panning the preview itself moves the canvas under it, so Design opens where Send was left.
        preview.zoom_by(1.25)
        scale = preview.transform().m11()
        preview.horizontalScrollBar().setValue(preview.horizontalScrollBar().value() + 40)
        preview.verticalScrollBar().setValue(preview.verticalScrollBar().value() + 25)
        self.assertEqual(canvas.transform().m11(), scale)
        self.assertTrue(same_view())
        self.assertEqual(design.zoom.level.text(), f"{canvas.actual_percent()}%")
        corner = canvas.mapToScene(QPoint(0, 0))
        window.open_design()
        self.assertEqual(canvas.mapToScene(QPoint(0, 0)), corner)
        # A resize keeps them together too.
        window.open_send_workspace()
        window.resize(1100, 700)
        self.app.processEvents()
        self.assertEqual(preview.size(), canvas.size())
        self.assertTrue(same_view())
        # The rulers Design shows are painted over the preview, and its key keeps clear of them.
        self.assertEqual(window.paint_preview_rulers.__self__, window)
        design.rulers.setChecked(False)
        self.assertEqual(window.paint_preview_rulers(None), 0)

    def test_a_send_sheet_larger_than_the_designs_page_is_all_in_reach(self):
        """Send's job need not be the design: a design someone worked on keeps its page while Send
        cuts a larger sheet. The one view the two share scrolls over all of that sheet, Fit Preview
        fits it, and going between the tabs still moves nothing."""
        from PySide6.QtCore import QPointF, QRectF

        window = self.window
        window.resize(1280, 800)
        window.show()
        self.app.processEvents()
        design, preview = window.design, window.preview
        canvas = design.canvas
        own = canvas.sceneRect()
        # The design's own sheet lies inside its page: the canvas scrolls over what it always did.
        self.assertEqual(canvas.cover, QRectF(0, 0, design.project.width, design.project.height))
        self.assertEqual(canvas.scroll_bounds(), canvas.page_bounds.adjusted(-1, -1, 1, 1))
        window.open_design()
        design.commit_shapes(design.project.shapes[:1], (0,))   # the design is its author's now
        window.show_send()
        window.select("layout_preset", "")
        window.select("sheet", "A3")
        self.app.processEvents()
        sheet = QRectF(0, 0, window.job.grid.sheet_w_mm, window.job.grid.sheet_h_mm)
        self.assertGreater(sheet.width(), design.project.width, "Send's sheet is larger than the design's page")
        self.assertEqual(canvas.cover, sheet)
        self.assertTrue(canvas.sceneRect().contains(sheet))
        self.assertNotEqual(canvas.sceneRect(), own)

        def far_corner():
            return preview.mapFromScene(QPointF(sheet.width(), sheet.height()))

        # Zoomed in and scrolled to the end, the sheet's far corner is on view.
        preview.zoom_by(2.0)
        for bar in (preview.horizontalScrollBar(), preview.verticalScrollBar()):
            bar.setValue(bar.maximum())
        self.app.processEvents()
        view = preview.viewport().rect()
        self.assertLessEqual(far_corner().x(), view.width())
        self.assertLessEqual(far_corner().y(), view.height())
        # Fit Preview shows all of it.
        window.fit_preview()
        self.app.processEvents()
        origin = preview.mapFromScene(QPointF(0, 0))
        self.assertTrue(view.contains(origin) and view.contains(far_corner()), (origin, far_corner(), view))
        # And the tabs still move nothing: the page is where it was, under the design and under Send.
        at = canvas.mapFromScene(QPointF(0, 0))
        window.open_design()
        self.app.processEvents()
        self.assertEqual(canvas.mapFromScene(QPointF(0, 0)), at)
        window.show_send()
        self.app.processEvents()
        self.assertEqual(preview.mapFromScene(QPointF(0, 0)), at)

    def test_connection_method_defaults_to_automatic_inside_advanced_options(self):
        window = self.window
        window.show()
        window.open_send_workspace()
        self.assertEqual(window.link.currentData(), "auto")
        self.assertFalse(window.link.isVisible())
        self.assertTrue(window.detected.isVisible())
        toggle = window.send_advanced.disclosure
        toggle.click()
        self.assertTrue(window.link.isVisible())
        self.assertFalse(window.identifier.isVisible())
        self.assertFalse(window.channel.isVisible())
        window.link.setCurrentIndex(window.link.findData("ble"))
        self.assertTrue(window.identifier.isVisible())
        self.assertFalse(window.channel.isVisible())
        window.link.setCurrentIndex(window.link.findData("bluetooth"))
        self.assertTrue(window.channel.isVisible())
        toggle.click()
        self.assertFalse(window.link.isVisible())
        self.assertEqual(window.link.currentData(), "bluetooth")

    def test_sheet_failure_offers_review_and_keeps_previous_paths_out_of_the_job(self):
        window = self.window
        window.show()
        rows = [dict(sheet=n, frontPage=n, svg=f"sheet-{n}.svg") for n in (1, 2)]
        project = editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 40, 40),))
        matched = mock.Mock(rows=rows, first_cut=0, layout={"sheet": "Letter", "portrait": False})
        matched.mat_placement.return_value = "Load the print face-up."
        matched.artwork.side_effect = [project.artwork("Cut"), qt_gui.bundle.BundleError("Unreadable SVG"),
                                       project.artwork("Cut")]
        with mock.patch.object(qt_gui.bundle, "load", return_value=matched), \
             mock.patch.object(window, "measure_sheet") as measure:
            window.load_bundle(Path("project.zip"))
            window.sheet_page_number.setValue(2)
            self.assertIs(window.bundle, matched)
            self.assertIsNone(window.artwork)
            self.assertIsNone(window.job)
            self.assertIn("Unreadable SVG", window.sheet_result.text())
            window.open_send_workspace()
            self.assertEqual(window.tabs.currentIndex(), window.tab("Send"))
            self.assertFalse(window.send_button.isVisible())
            self.assertFalse(window.send_button.isEnabled())
            self.assertTrue(window.review_button.isVisible())
            self.assertEqual(window.review_button.text(), "Review Printed Sheet")
            window.review_button.click()
            window.sheet_page_number.setValue(1)
            self.assertIsNotNone(window.artwork)
            self.assertEqual(measure.call_count, 2)
            window.close_print.click()
            self.assertIsNone(window.pdf)
            self.assertIsNone(window.bundle)
            self.assertTrue(window.controls["sheet"].isEnabled())

    def test_material_selection_resolves_the_active_holder_variant(self):
        variants = {f"Sample · Holder {slot}": presets.Preset(
            f"Sample · Holder {slot}", "", "silhouette", {"force": force},
            factory_id=str(slot), factory_group="sample", factory_holder=slot)
            for slot, force in ((1, 12), (2, 21))}
        window = self.window
        with mock.patch.object(presets, "factory_presets", return_value=variants):
            window.refresh_preset_choices()
            window.blade["holder"].holders.button(2).click()
            window.select("preset", "Sample · Holder 1")
            self.assertEqual(window.choice("preset"), "Sample · Holder 2")
            self.assertEqual(window.job.settings.force, 21)
            self.assertEqual(window.job.settings.holder, 2)

    def test_material_guide_batch_passes_and_unconfirmed_recovery_buttons(self):
        from cutline import starting_guide

        window = self.window
        window.show()
        window.open_send_workspace()
        window.material_guide.click()
        self.app.processEvents()

        # Batch count updates the send button label and upper limit tracks remaining passes (50 max).
        self.assertEqual(window.guide_batch_passes.maximum(), 50)
        window.guide_batch_passes.setValue(4)
        self.assertEqual(window.guide.batch_passes, 4)
        self.assertEqual(window.guide_send.text(), "Cut 4 Passes…")

        # Unconfirmed batch exposes Retry and Count buttons; clicking Count actually records all 4 passes.
        trial = window.guide.prepare(("auto", None), window.job_options(), window.job)
        window.guide.record(trial, starting_guide.PassUnconfirmed("dropped"), name="A")
        window.update_guide()
        self.assertTrue(window.guide_retry.isVisible())
        self.assertTrue(window.guide_confirm_pass.isVisible())
        self.assertEqual(window.guide_confirm_pass.text(), "Count 4 Passes")
        window.guide_confirm_pass.click()
        self.assertEqual(window.guide.completed, 4)
        self.assertFalse(window.guide.uncertain)
        self.assertEqual(window.guide_batch_passes.maximum(), 46)

        # Next unconfirmed pass can be unlocked with Retry without changing the 4 completed passes.
        window.guide_batch_passes.setValue(1)
        trial2 = window.guide.prepare(("auto", None), window.job_options(), window.job)
        window.guide.record(trial2, starting_guide.PassUnconfirmed("dropped"), name="A")
        window.update_guide()
        self.assertEqual(window.guide_confirm_pass.text(), "Count Pass")
        window.guide_retry.click()
        self.assertEqual(window.guide.completed, 4)
        self.assertTrue(window.guide.can_cut)

    def test_advanced_controls_and_tool_profiles_are_independent(self):
        window = self.window
        window.show()
        window.open_send_workspace()
        self.app.processEvents()
        self.assertTrue(window.send_advanced.isHidden())
        # Acceleration and the overcut settings wait in Advanced Options;
        # Track Enhancing stays in Cut Settings.
        self.assertFalse(window.blade["acceleration"].isVisible())
        self.assertFalse(window.blade["sharpen_corners"].isVisible())
        self.assertTrue(window.blade["track_enhancing"].isVisible())
        self.assertTrue(window.corner_button.isVisible())
        window.blade["force"].slider.setValue(28)
        window.blade["holder"].holders.button(2).click()
        window.blade["force"].setValue(12)
        self.assertFalse(window.blade["depth"].slider.isEnabled())
        window.blade["holder"].holders.button(1).click()
        self.assertEqual(window.blade["force"].slider.value(), 28)
        self.assertEqual(window.job.settings.holder, 1)
        window.send_advanced.disclosure.click()
        window.select("end_position", "start")
        window.send_advanced.disclosure.click()
        self.assertEqual(window.job.end_position, "start")

        window.open_design()
        design = window.design
        design.commit_shapes((editor_model.Shape("Rectangle", 30, 40, holder=1),
                              editor_model.Shape("Line", 95, 40, holder=2)), (0,))
        design.show_document()
        self.assertIn("page", design.dock.shown())
        self.assertTrue(design.dock.panels["page"].body.isVisibleTo(design.dock))
        design.print_border.setChecked(True)
        self.assertTrue(design.print_border.isChecked())
        window.open_send_workspace()
        self.assertFalse(window.job.blocked)
        self.assertEqual([(group.settings.holder, group.settings.force) for group in window.job.action_groups],
                         [(1, 28), (2, 12)])

    def test_studio3_import_and_preview_keep_the_document_geometry(self):
        source = Path(__file__).parent / "fixtures" / "studio3" / "letter-catan-v2.studio3"
        window = self.window
        window.load_artwork(source)
        self.assertEqual(window.choice("sheet"), "Document Size")
        self.assertEqual(window.job.grid.sheet_w_mm, window.artwork.page_size_mm[0])
        self.assertEqual(window.job.paths, window.artwork.paths)
        window.open_design()
        self.assertEqual(len(window.design.project.shapes), 9)

    def test_a_layered_2mf_sends_by_its_layers_and_a_design_saves_as_one(self):
        from cutline import twomf
        material = presets.Preset("Qt layer vinyl", "Settings you saved.", "measured",
                                  dict(force=11, speed=4, passes=1, depth=2, blade_diameter_mm=0.9, lift_head=True))
        project = editor_model.Project(279.4, 215.9, (
            editor_model.Shape("Rectangle", 20, 20, 30, 30, layer="Kiss"),
            editor_model.Shape("Ellipse", 80, 20, 30, 30, layer="Die")), layers=(
            editor_model.Layer("Die", material=material.name, overrides=(("force", 7),)), editor_model.Layer("Kiss")))
        window = self.window
        with TemporaryDirectory() as folder, \
             mock.patch.object(presets, "user_dir", return_value=Path(folder, "presets")):
            package = Path(folder, "layers.2mf")
            twomf.write(package, None, [material], material.name, project)
            window.load_artwork(package)
            self.assertEqual(window.group_assignments(), (
                actions.Assignment("Die", material.name, None, (("force", 7),)),
                actions.Assignment("Kiss", actions.CURRENT_SETTINGS, None)))
            # Collapsed, Cut Job counts the layers: each cuts with its own material.
            with mock.patch.object(qt_gui.send_sections, "cut_summary", return_value=("", False)) as summary:
                window.refresh_section_summaries()
            self.assertEqual(summary.call_args.kwargs["groups"], 2)
            saved_rows = ("layer", (("Die", material.name, None, True, 1),
                                    ("Kiss", actions.CURRENT_SETTINGS, None, False, 2)))
            twomf.write(package, None, [material], material.name, project, send=saved_rows)
            window.load_artwork(package)
            self.assertEqual(window.group_assignments(), (
                actions.Assignment("Die", material.name, None, (("force", 7),)),))


            window.open_design()
            window.review_design(project, "Cut")
            saved_as = Path(folder, "design.2mf")
            with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(saved_as), "")):
                window.save_package()
            saved = twomf.read(saved_as)
            self.assertEqual(saved.project, project)
            self.assertTrue(saved.studio3.startswith(b"silhouette05;"), "a Studio3 beside it for older releases")
            self.assertEqual(saved.cutter, window.choice("cutter"))
            self.assertIn(material.name, [m.name for m in saved.materials])

    def test_a_layered_2mf_opens_in_design_and_edit_in_design_keeps_its_layers(self):
        from cutline import twomf
        material = presets.Preset("Qt design vinyl", "Settings you saved.", "derived",
                                  dict(force=11, speed=4, passes=1, depth=2, blade_diameter_mm=0.9))
        project = editor_model.Project(279.4, 215.9, (
            editor_model.Shape("Rectangle", 20, 20, 30, 30, layer="Kiss", stroke="#ff0000"),
            editor_model.Shape("Ellipse", 80, 20, 30, 30, layer="Die", stroke="#0000ff")), layers=(
            editor_model.Layer("Die", material=material.name), editor_model.Layer("Kiss")))
        window = self.window
        self.assertFalse(window.package_action.isEnabled(), "the card layout has no design to pack")
        with TemporaryDirectory() as folder, \
             mock.patch.object(presets, "user_dir", return_value=Path(folder, "presets")):
            package = Path(folder, "layers.2mf")
            twomf.write(package, None, [material], material.name, project, cutter="Silhouette Cameo 5")
            with mock.patch.object(window, "message") as message:
                window.load_artwork(package)
            self.assertTrue(window.package_action.isEnabled())
            self.assertTrue(any("saved for the Cameo 5" in call.args[0] for call in message.call_args_list),
                            "a package saved for another cutter says so")
            window.edit_in_design()
            self.assertEqual(window.design.project.layers, project.layers, "Edit in Design opens the packaged design")
            window.design.open_path(package)
            self.assertEqual(window.design.project.layers, project.layers, "Design's Open takes a .2mf")
            self.assertIn(material.name, presets.all_presets())

    def test_color_groups_travel_in_a_2mf_and_come_back(self):
        window = self.window
        project = editor_model.Project(279.4, 215.9, (
            editor_model.Shape("Rectangle", 20, 20, 30, 30, stroke="#ff0000"),
            editor_model.Shape("Rectangle", 80, 20, 30, 30, stroke="#0000ff")))
        with TemporaryDirectory() as folder, \
             mock.patch.object(presets, "user_dir", return_value=Path(folder, "presets")):
            window.open_design()
            window.review_design(project, "Cut")
            window.select("send_mode", "line")
            red = next(key for key in window.group_rows if "ff0000" in key)
            window.group_rows[red][1].setCurrentIndex(window.group_rows[red][1].findData("Cardstock"))
            saved = Path(folder, "colors.2mf")
            with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(saved), "")):
                window.save_package()
            window.use_artwork(None, "", kind=qt_gui.sources.CARD)
            window.load_artwork(saved)
            self.assertEqual(window.choice("send_mode"), "line")
            self.assertEqual(window.group_rows[red][1].currentData(), "Cardstock")

    def test_package_marks_apply_immediately_and_do_not_follow_a_plain_cut_file(self):
        from cutline import regmarks, twomf

        window = self.window
        marks = editor_model.Registration.from_marks(window.job.marks)
        material = window.job.preset
        project = editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 40, 40, 30, 30),),
                                       registration=replace(marks, square_mm=6, anchor=regmarks.OUTER))
        with TemporaryDirectory() as folder:
            package = Path(folder, "marks.2mf")
            twomf.write(package, None, [material], material.name, project)
            # A later preset refresh can repair the preview after an incorrect first build.
            window.controls["registration"].setChecked(False)
            with mock.patch.object(job, "build", wraps=job.build) as build:
                window.load_artwork(package)
            first = next(call.kwargs for call in build.call_args_list if call.kwargs.get("imported") is not None)
            self.assertTrue(first["registration"])
            self.assertEqual((first["mark_square_mm"], first["mark_anchor"]), (6, regmarks.OUTER))
            self.assertEqual((window.job.marks.square_mm, window.job.marks.anchor), (6, regmarks.OUTER))
            svg = Path(folder, "plain.svg")
            svg.write_text(DROP_SVG)
            window.load_artwork(svg)
            self.assertEqual((window.job.marks.square_mm, window.job.marks.anchor), (regmarks.SQUARE_MM, regmarks.CENTER))

    def test_a_2mf_opens_with_its_material_and_saves_the_settings_as_set(self):
        from cutline import twomf
        source = Path(__file__).parent / "fixtures" / "studio3" / "letter-catan-v2.studio3"
        material = presets.Preset("Qt 2mf vinyl", "Settings you saved.", "measured",
                                  dict(force=11, speed=4, passes=1, depth=2, blade_diameter_mm=0.9, lift_head=True))
        window = self.window
        with TemporaryDirectory() as folder, \
             mock.patch.object(presets, "user_dir", return_value=Path(folder, "presets")):
            package = Path(folder, "deck.2mf")
            twomf.write(package, source.read_bytes(), [material], material.name)
            window.load_artwork(package)
            self.assertEqual(window.choice("preset"), material.name)
            self.assertEqual(window.job.settings.force, 11)
            window.blade["force"].setValue(14)
            package.unlink()
            with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(package), "")):
                window.save_package()
            saved = twomf.read(package)
            self.assertEqual(saved.studio3, source.read_bytes())
            self.assertEqual(saved.materials[0].settings["force"], 14)
            typed = Path(folder, "box 1.5mm")
            with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(typed), "")):
                window.save_package()
                self.assertTrue(Path(folder, "box 1.5mm.2mf").is_file())
                with mock.patch.object(window, "message") as message:
                    window.save_package()
                self.assertIn("already exists", message.call_args.args[0])
            window.reset_artwork()
            with mock.patch.object(window, "message") as message:
                window.save_package()
            self.assertIn("Open a Studio3", message.call_args.args[0])

    def test_design_draw_save_and_review_with_the_same_project_format(self):
        window = self.window
        window.show()
        window.open_design()
        self.app.processEvents()
        design = window.design
        design.commit_shapes((), ())
        design.tool.setCurrentIndex(design.tool.findData("Rectangle"))
        canvas = design.canvas
        start, end = (canvas.mapFromScene(x, y) for x, y in ((30, 35), (63, 70)))
        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(canvas.viewport(), end)
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=end)
        shape, = design.project.shapes
        self.assertEqual(shape.kind, "Rectangle")
        self.assertAlmostEqual(shape.width, 33, delta=1.0)
        self.assertAlmostEqual(shape.height, 35, delta=1.0)
        target = self.config_path / "drawing.scc-template"
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            self.assertTrue(design.save())
        self.assertEqual(editor_model.load_project(target), design.project)
        window.open_send_workspace()
        self.assertEqual(window.tabs.currentIndex(), window.tab("Send"))
        self.assertEqual(len(window.job.paths), 1)
        self.assertFalse(window.job.blocked)

    def test_switching_to_send_sends_the_edited_design_like_studio(self):
        window = self.window
        generated = len(window.job.paths)
        window.open_design()
        design = window.design
        window.open_send_workspace()
        self.assertEqual(len(window.job.paths), generated, "a design only looked at leaves Send alone")
        window.open_design()
        cut = editor_model.Shape("Rectangle", 30, 40)
        score = editor_model.Shape("Line", 80, 40, action="Score")
        design.commit_shapes((cut, score), (0, 1))
        window.open_send_workspace()
        self.assertTrue(window.send_open)
        self.assertEqual(window.tabs.currentIndex(), window.tab("Send"))
        self.assertEqual(len(window.job.paths), 2)
        self.assertEqual(sorted(window.group_rows), ["Cut", "Score"], "mixed actions get their own groups")
        self.assertNotIn("design", window.send_refusal(window.job, window.connection()).lower())

    def test_separate_insets_reach_the_job_from_send_and_from_a_design(self):
        window = self.window
        separate = window.controls["separate_insets"]
        self.assertFalse(window.marks_form.isRowVisible(window.controls["mark_left_inset_mm"]))
        separate.setChecked(True)
        self.assertFalse(window.marks_form.isRowVisible(window.controls["mark_inset_mm"]))
        self.assertTrue(window.marks_form.isRowVisible(window.controls["mark_left_inset_mm"]))
        window.controls["mark_left_inset_mm"].setValue(8)
        window.controls["mark_top_inset_mm"].setValue(9)
        self.assertEqual(window.job_options()["mark_insets_mm"], (8, 9, 10, 10))
        window.rebuild()
        self.assertEqual(window.job.marks.origin_mm, (8, 9))
        separate.setChecked(False)
        self.assertIsNone(window.job_options()["mark_insets_mm"])
        window.open_design()
        design = window.design
        design.commit_shapes((editor_model.Shape("Rectangle", 60, 60),), (0,))
        design.register.setChecked(True)
        design.separate_insets.setChecked(True)
        design.side_insets[0].setValue(6)
        window.open_send_workspace()
        self.assertTrue(separate.isChecked())
        self.assertEqual(window.job.marks.origin_mm, (6, 10))
        self.assertEqual(window.job.blocked, [])
        window.open_design()
        design.register.setChecked(False)
        window.open_send_workspace()
        self.assertFalse(separate.isChecked(), "a design without marks clears Send's separate insets")

    def test_newly_opened_send_artwork_is_not_replaced_by_an_older_design(self):
        window = self.window
        window.open_design()
        window.design.commit_shapes((editor_model.Shape("Rectangle", 30, 40),), (0,))
        window.open_send_workspace()
        self.assertEqual(len(window.job.paths), 1)
        window.reset_artwork()
        generated = len(window.job.paths)
        self.assertGreater(generated, 1)
        window.open_design()
        window.open_send_workspace()
        self.assertEqual(len(window.job.paths), generated)

    def test_an_unusable_design_stays_in_design_with_the_reason(self):
        window = self.window
        window.open_design()
        design = window.design
        with mock.patch.object(qt_gui.editor_model, "send_handoff",
                               return_value=("invalid", "Draw or resize the paths before sending.")):
            window.open_send_workspace()
        self.assertFalse(window.send_open)
        self.assertIn("resize the paths", design.status.text())

    def test_send_refuses_a_design_edit_it_has_not_used(self):
        window = self.window
        window.open_design()
        design = window.design
        design.commit_shapes((editor_model.Shape("Rectangle", 30, 40),), (0,))
        window.open_send_workspace()
        self.assertEqual(window.send_refusal(window.job, window.connection()), "")
        design.commit_shapes((editor_model.Shape("Ellipse", 30, 40),), (0,))  # edited without switching
        self.assertIn("unsent edits", window.send_refusal(window.job, window.connection()))

    def test_send_rechecks_the_connection_and_only_passes_checked_steps(self):
        window = self.window
        expected = window.job
        connection = window.connection()
        cutter = mock.MagicMock()
        cutter.__enter__.return_value = cutter
        cutter.can_read = True
        cutter.status.return_value = "ready"
        cutter.run.return_value = 123

        def synchronous(work, callback):
            callback(work(), None)

        with mock.patch.object(window.tasks, "run", side_effect=synchronous), \
             mock.patch.object(transport, "open_transport", return_value=cutter) as connect:
            window.start_send(expected, connection, scan_only=True)
            self.assertEqual(cutter.run.call_args.args, (expected.registration_steps(),))
            self.assertFalse(window.busy)
            window.start_send(expected, connection)
            self.assertEqual(cutter.run.call_args.args, (expected.steps,))
            self.assertTrue(cutter.run.call_args.kwargs["wait_done"])
            self.assertIsInstance(cutter.run.call_args.kwargs["control"], transport.CutControl)
            self.assertIsNone(window.cut_control)
            window.link.setCurrentIndex(window.link.findData("ble"))
            self.assertIn("connection changed", window.send_refusal(expected, connection))
            window.start_send(expected, connection)
            self.assertEqual(connect.call_count, 2)

    def test_pdf_measurement_retains_the_render_on_blade_changes(self):
        from PIL import Image

        window = self.window
        window.pdf = Path("print.pdf")
        bitmap = Image.new("RGB", (64, 48), (10, 150, 220))
        png = io.BytesIO()
        bitmap.save(png, format="PNG")
        report = mock.Mock(marks=())
        window.report = report
        window.checked_marks = window.job.marks
        window.preview.show_pdf(png.getvalue(), (279.4, 215.9), report)
        window.blade["force"].setValue(20)
        self.assertIs(window.report, report)
        self.assertFalse(window.preview.pdf.isNull())
        window.controls["mark_inset_mm"].setValue(11)
        self.assertIsNone(window.report)
        self.assertIsNone(window.preview.report)
        self.assertFalse(window.preview.pdf.isNull())

    def test_corner_test_sends_only_one_square_and_leaves_the_layout_in_place(self):
        window = self.window
        self.assertEqual(tuple(window.tabs.tabText(i) for i in range(window.tabs.count())),
                         ("Layout", "Printed Sheet", "Cut Job"))
        window.blade["passes"].setValue(4)
        plan = window.job
        sample = corner_test.build(plan, bleed_mm=window.controls["bleed_mm"].value())
        cutter = mock.MagicMock()
        cutter.__enter__.return_value = cutter
        cutter.can_read = True
        cutter.status.return_value = "ready"
        cutter.run.return_value = 123

        with mock.patch.object(window, "confirm", return_value=True) as confirm, \
             mock.patch.object(window.tasks, "run", side_effect=lambda work, done: done(work(), None)), \
             mock.patch.object(transport, "open_transport", return_value=cutter):
            window.corner_button.click()
        self.assertIn(sample.describe(), confirm.call_args.args[1])
        cutter.run.assert_called_once_with(sample.job.steps, wait_done=True)
        self.assertIs(window.job, plan)
        self.assertEqual(window.blade["passes"].value(), 4)

    def test_local_materials_file_is_used_and_invalid_replacement_is_refused(self):
        window = self.window
        source = self.config_path / "local.csv"
        source.write_text("category,uuid,parent_uuid,name_resolved,(force.pressure),(speed),(blade_depth)\n"
                          "Category,ID,Parent,Name,Force,Speed,Depth\n"
                          "group,g,,Sample vinyl,,,\n"
                          "leaf,l,g,,16,8,0.3\n")
        with mock.patch.object(window, "select_open", return_value=source):
            window.choose_material_csv()
        self.assertEqual(materials.find_condition_csv().read_bytes(), source.read_bytes())
        self.assertGreaterEqual(window.controls["preset"].findData("Sample vinyl"), 0)
        window.select("preset", "Sample vinyl")
        self.assertEqual([window.blade[field].value() for field in ("force", "speed", "depth")], [16, 8, 3])

        invalid = self.config_path / "unusable.csv"
        invalid.write_text("category,uuid,parent_uuid,name_resolved,(force.pressure),(speed)\n"
                           "Category,ID,Parent,Name,Force,Speed\n"
                           "group,g,,Sample vinyl,,\n")
        with mock.patch.object(window, "select_open", return_value=invalid):
            window.choose_material_csv()
        self.assertEqual(materials.find_condition_csv().read_bytes(), source.read_bytes())

    def test_starting_guide_repeats_one_confirmed_pass_and_applies_the_count(self):
        window = self.window
        window.open_material_guide()
        window.guide_apply.click()
        self.assertEqual([window.blade[field].value() for field in ("force", "speed", "depth", "passes")],
                         [25, 25, 7, 1])
        window.guide.prepare(window.connection(), window.job_options(), window.job, "square")
        fake = mock.MagicMock()
        fake.__enter__.return_value = fake
        fake.can_read = True
        fake.status.return_value = "ready"
        fake.run.return_value = 200

        with mock.patch.object(window.tasks, "run", side_effect=lambda work, done: done(work(), None)), \
             mock.patch.object(transport, "open_transport", return_value=fake), \
             mock.patch.object(window, "confirm", return_value=True) as confirm:
            window.guide_send.click()
            self.assertTrue(window.guide_send.isEnabled())
            self.assertEqual(window.guide_outcome.currentData(), "")
            self.assertEqual(window.guide_send.text(), "Repeat One Pass")
            confirm.assert_called_once()

            # Changed settings are a new cut on the same spot: no "Repeat", and it asks first.
            window.blade["force"].setValue(27)
            self.assertEqual(window.guide_send.text(), "Cut One Pass…")
            confirm.return_value = False
            window.guide_send.click()
            self.assertEqual(len(fake.run.call_args_list), 1, "declining sends nothing")
            title, body = confirm.call_args.args
            self.assertEqual(title, "Cut With Changed Settings?")
            self.assertIn("last cut at Force 25", body)
            self.assertIn("uses Force 27", body)
            confirm.return_value = True
            window.guide_send.click()
            self.assertEqual(len(fake.run.call_args_list), 2)
            self.assertEqual(window.guide.spot, 1)
            self.assertEqual(window.guide.completed, 2)
            self.assertEqual(window.guide.tested_settings.force, 27)
        self.assertEqual(confirm.call_count, 3)
        self.assertIn("2 completed passes", window.guide_status.text())
        self.assertTrue(window.guide_use.isEnabled())
        with mock.patch.object(qt_gui, "QInputDialog") as dialog:
            dialog.return_value.exec.return_value = 1
            dialog.return_value.textValue.return_value = "310 gsm Matte"
            window.guide_use.click()
        dialog.return_value.setWindowTitle.assert_called_once_with("Save Material Preset?")
        saved = presets.get("310 gsm Matte")
        self.assertEqual(saved.origin, "measured")
        self.assertEqual(saved.cut_settings(), window.guide.tested_settings)
        self.assertTrue(saved.cut_settings().track_enhancing)
        self.assertEqual(window.choice("preset"), "310 gsm Matte")
        self.assertEqual((window.blade["force"].value(), window.blade["passes"].value()), (27, 2))
        window.guide_next.click()
        self.assertEqual(window.guide.spot, 2)
        self.assertFalse(window.guide_use.isEnabled())
        self.assertIn("Spot 1 · 2 passes", window.guide_history.text())
        self.assertEqual(window.preview.test_spots[0].passes, 2)

    def test_guide_marked_sheet_export_uses_the_preview_placement(self):
        window = self.window
        window.open_material_guide()
        self.assertIn("Registration off", window.footer_status.text())
        window.guide_registration.setChecked(True)
        self.assertIn("Registration scan before each pass", window.footer_status.text())
        path = self.config_path / "marked-test.svg"
        with mock.patch.object(window, "choose_output", return_value=path):
            window.guide_marked_sheet.click()
        self.assertTrue(window.preview.test_placement.registered)
        self.assertFalse(window.guide_registration.isEnabled())
        self.assertIn("registration-marks-DO-NOT-CUT", path.read_text())
        self.assertTrue(window.preview.trial.sheet.registration)

    def test_qt_launcher_can_be_selected_explicitly_or_automatically(self):
        with mock.patch.object(qt_gui, "main", return_value=0) as launch:
            with mock.patch.dict(os.environ, XDG_CURRENT_DESKTOP="ubuntu:GNOME"):
                self.assertEqual(cli.main(["gui", "--frontend", "qt"]), 0)
            with mock.patch.dict(os.environ, XDG_CURRENT_DESKTOP="KDE"):
                self.assertEqual(cli.main(["gui"]), 0)
        self.assertEqual(launch.call_args_list, [mock.call([]), mock.call([])])

    def test_launcher_prefers_gtk_on_gnome_and_falls_back_to_qt(self):
        gtk = mock.Mock()
        gtk.main.return_value = 0
        with mock.patch.dict(os.environ, XDG_CURRENT_DESKTOP="ubuntu:GNOME"):
            with mock.patch.object(cli, "import_module", return_value=gtk) as load:
                self.assertEqual(cli.main(["gui"]), 0)
            load.assert_called_once_with(".gui", "cutline")
            gtk.main.assert_called_once_with([])
            with mock.patch.object(cli, "import_module", side_effect=[ImportError, qt_gui]) as load:
                with mock.patch.object(qt_gui, "main", return_value=0) as launch:
                    self.assertEqual(cli.main(["gui"]), 0)
                launch.assert_called_once_with([])
            self.assertEqual(load.call_args_list, [mock.call(".gui", "cutline"), mock.call(".qt_gui", "cutline")])

    def test_preview_zoom_survives_settings_edits_and_fit_restores_the_view(self):
        window = self.window
        window.show()
        self.app.processEvents()
        zoom = window.design.zoom   # the window's one zoom strip: the preview shares the canvas's view
        window.design.canvas.fit()
        fitted = zoom.level.text()
        zoom.in_button.click()
        scale = window.preview.transform().m11()
        # 100% is actual size: the preview draws in millimeters.
        actual = round(scale * 25.4 / window.preview.logicalDpiX() * 100)
        self.assertEqual(zoom.level.text(), f"{actual}%")
        self.assertAlmostEqual(actual, int(fitted[:-1]) * 1.25, delta=1)
        window.blade["speed"].setValue(12)
        self.assertAlmostEqual(window.preview.transform().m11(), scale)
        window.design.canvas.fit()
        self.assertEqual(zoom.level.text(), fitted)
        self.assertEqual(window.preview.transform(), window.design.canvas.transform())

    def test_material_guide_requires_a_selected_cutter_to_send(self):
        window = self.window
        window.open_material_guide()
        self.assertTrue(window.guide_send.isEnabled())

        window.detected.setCurrentIndex(0)
        self.assertFalse(window.guide_send.isEnabled())
        self.assertIn("select a cutter", window.guide_status.text().lower())

        with mock.patch.object(window, "check_device"):
            window.detected.setCurrentIndex(window.detected.findData((1, 2)))
        self.assertTrue(window.guide_send.isEnabled())
        self.assertNotIn("select a cutter", window.guide_status.text().lower())

    def test_material_guide_shape_and_size_controls_update_the_clickable_grid(self):
        window = self.window
        window.open_material_guide()
        small = len(window.preview.test_grid)
        window.guide_shape.setCurrentIndex(window.guide_shape.findData("card"))
        window.guide_size.setCurrentIndex(window.guide_size.findData(88.0))
        self.assertLess(len(window.preview.test_grid), small)
        self.assertEqual(window.preview.trial.sheet.shape, "card")
        self.assertEqual(window.preview.trial.sheet.size_mm, 88.0)
        number, box = max(window.preview.test_grid.items())
        self.assertTrue(window.on_preview_spot_clicked(box.x + 2, box.y + 2))
        self.assertEqual(window.guide.spot, number)
        self.assertEqual(window.preview.trial.sheet.cells[0].rect, box)

        window.guide.record(window.preview.trial)
        window.update_guide()
        window.guide_shape.setCurrentIndex(window.guide_shape.findData("ring"))
        self.assertNotEqual(window.guide.spot, number)
        self.assertEqual(window.guide.spot_rect(number), box)
        self.assertEqual(len(window.preview.trial.sheet.paths), 2)

    def test_resumed_material_guide_checks_spots_against_the_current_cutter(self):
        from cutline import config
        window = self.window
        with mock.patch.object(config, "start_offset", return_value=(55, 0)):
            window.select("cutter", "Silhouette Cameo 4 Plus")
            window.open_material_guide()
            self.assertEqual(window.guide.spot_rect(12).x, 235)
            window.back_to_send.click()
            window.select("cutter", "Silhouette Cameo 4")
            window.open_material_guide()
            window.guide_spot_selector.setValue(12)
            self.assertEqual(window.guide.spot_rect(12).x, 15)
            self.assertEqual(window.preview.trial.sheet.cells[0].rect, window.guide.spot_rect(12))

    def test_material_guide_previews_fresh_spots_without_replacing_the_job(self):
        window = self.window
        window.show()
        self.app.processEvents()
        window.open_material_guide()
        self.app.processEvents()
        first = window.preview.trial.sheet.extent()
        self.assertEqual(window.preview_title.text(), "Material test sheet")
        self.assertFalse(window.send_button.isVisible())
        self.assertTrue(window.guide_send.isVisible())
        self.assertIn("Spot 1 · Cut Settings A", window.footer_status.text())
        self.assertFalse(window.scan_button.isVisible())
        self.assertFalse(window.corner_button.isVisible())
        self.assertTrue(window.settings_box.isVisible())
        self.assertFalse(window.cutter_box.isVisible())

        window.guide_next.click()
        self.assertFalse(window.preview.trial.sheet.extent().overlaps(first))
        self.assertEqual(window.guide_spot_selector.value(), 2)

        window.guide_spot_selector.setValue(1)
        self.assertEqual(window.guide.spot, 1)

        spot2_rect = window.guide.spot_rect(2)
        self.assertTrue(window.preview.on_spot_clicked(spot2_rect.x + 2, spot2_rect.y + 2))
        self.assertEqual(window.guide.spot, 2)
        self.assertEqual(window.guide_spot_selector.value(), 2)

        self.assertFalse(window.material_guide.isVisibleTo(window), "no way back into a test already open")
        window.back_to_send.click()
        self.assertTrue(window.material_guide.isVisibleTo(window))
        self.assertEqual(window.material_guide.text(), "Resume Material Test")
        window.material_guide.click()
        self.assertTrue(window.tuning)

        # Changing cut settings while active does not silently advance spots
        window.blade["force"].setValue(28)
        self.assertEqual(window.guide.spot, 2)

        window.back_to_send.click()
        self.assertIsNone(window.preview.trial)
        self.assertTrue(window.send_button.isVisible())
        self.assertTrue(window.scan_button.isVisible())
        self.assertTrue(window.corner_button.isVisible())
        self.assertTrue(window.cutter_box.isVisible())
        self.assertEqual(window.job.settings.force, 28)

    def test_qt_workspace_toggle_and_matched_zip_restrictions(self):
        window = self.window
        window.tabs.setCurrentIndex(window.tab("Sheet"))
        self.assertEqual(window.tabs.currentIndex(), window.tab("Sheet"))
        window.open_design()
        self.assertFalse(window.send_open)
        window.show_send()
        self.assertEqual(window.tabs.currentIndex(), window.tab("Sheet"))

        # Matched ZIP locked dialog
        window.bundle = mock.MagicMock()
        with mock.patch("cutline.qt_gui.QMessageBox") as msg_cls:
            box = msg_cls.return_value
            action_btn = mock.MagicMock()
            box.addButton.side_effect = lambda text, role: action_btn if text == "Open Printed Sheet" else mock.MagicMock()
            box.clickedButton.return_value = action_btn
            window.open_design()
            box.setWindowTitle.assert_called_with("Matched Cut Paths Locked")
            self.assertEqual(window.tabs.currentIndex(), window.tab("Sheet"))

    def test_footer_actions_carry_their_roles_and_warnings_stay_readable(self):
        from cutline import qt_controls

        window = self.window
        roles = {"send_button": "primary", "review_button": "primary", "back_to_send": "secondary",
                 "scan_button": "secondary", "corner_button": "secondary",
                 "pause_cut": "secondary", "cancel_cut": "destructive"}
        for name, role in roles.items():
            widget = getattr(window, name)
            self.assertEqual(widget.property("role"), role, name)
            self.assertGreaterEqual(widget.minimumHeight(), appearance.METRICS["control"], name)

        # Every role resolves against the theme, in light and in dark.
        for name, window_color, text_color in (("light", "#f6f5f4", "#1b1b1b"), ("dark", "#1e1e1e", "#f2f2f2")):
            with self.subTest(theme=name):
                palette = QPalette()
                palette.setColor(QPalette.ColorRole.Window, QColor(window_color))
                palette.setColor(QPalette.ColorRole.WindowText, QColor(text_color))
                palette.setColor(QPalette.ColorRole.Button, QColor(window_color))
                palette.setColor(QPalette.ColorRole.ButtonText, QColor(text_color))
                css = qt_controls.workspace_style(palette)
                self.assertNotIn("@", css, "a theme token was left unresolved")
                self.assertIn('QLabel[role="warning"]', css)
                self.assertIn('QPushButton[role="destructive"]:pressed', css)
                self.assertIn('QPushButton[role="secondary"]:pressed', css)

        # A refusal is marked as a warning, not left to read as ordinary status.
        window.pdf = Path("print.pdf")
        window.controls["registration"].setChecked(True)
        window.rebuild()
        window.pdf_check_state = qt_gui.sheet.RegistrationDecision.FAILED
        window.refresh_send()
        self.assertEqual(window.footer_status.property("role"), "warning")
        self.assertFalse(window.footer_warning_icon.isHidden())
        self.assertFalse(window.footer_status.text().startswith("⚠"))
        self.assertIn("Registration check failed", window.footer_status.text())

        window.pdf_check_state = qt_gui.sheet.RegistrationDecision.PASSED
        window.refresh_send()
        self.assertEqual(window.footer_status.property("role"), "body")
        self.assertTrue(window.footer_warning_icon.isHidden())
        self.assertFalse(window.footer_status.text().startswith("⚠"))

    def test_the_material_test_survives_settings_edits_and_tab_switches(self):
        window = self.window
        window.open_material_guide()
        self.assertTrue(window.tuning)
        window.guide_next.click()
        spot = window.guide.spot
        self.assertEqual(spot, 2)

        window.open_cut_settings()
        self.assertTrue(window.tuning, "editing cut settings closed the material test")
        self.assertEqual(window.tabs.currentIndex(), window.tab("Send"))
        self.assertTrue(window.settings_box.isVisibleTo(window))
        self.assertFalse(window.send_button.isVisibleTo(window))

        window.blade["force"].setValue(window.blade["force"].value() + 3)
        self.assertEqual(window.guide.spot, spot)
        self.assertTrue(window.tuning)

        window.tabs.setCurrentIndex(window.tab("Sheet"))
        window.tabs.setCurrentIndex(window.tab("Send"))
        self.assertTrue(window.tuning)
        self.assertEqual(window.guide.spot, spot)

        self.assertFalse(window.preset_actions.isVisibleTo(window), "the guide saves its own presets")
        window.open_cut_settings()
        self.assertTrue(window.tuning)
        window.open_send_workspace()
        self.assertTrue(window.tuning)

        window.back_to_send.click()
        self.assertFalse(window.tuning)
        self.assertTrue(window.send_button.isVisibleTo(window))
        self.assertEqual(window.material_guide.text(), "Resume Material Test")

    def test_every_test_spot_can_be_reached_from_the_keyboard(self):
        window = self.window
        window.open_material_guide()
        selector = window.guide_spot_selector
        self.assertTrue(selector.isEnabled())

        selector.setValue(4)
        self.assertEqual(window.guide.spot, 4)
        self.assertIn("Spot 4 · Untouched stock", window.guide_status.text())

        selector.setValue(1)
        self.assertEqual(window.guide.spot, 1)
        window.guide_next.click()
        self.assertEqual(selector.value(), window.guide.spot)

        # The selector never offers a spot the sheet does not have.
        self.assertEqual(selector.maximum(), max(window.guide.max_spots, window.guide.spot))
        with self.assertRaisesRegex(ValueError, "spots"):
            window.guide.select_spot(window.guide.max_spots + 1)

    def test_a_matched_zip_explains_itself_before_an_edit_is_attempted(self):
        window = self.window
        self.assertFalse(window.bundle_notice_bar.isVisible())
        window.bundle = mock.MagicMock()
        window.refresh_send()
        self.assertTrue(window.bundle_notice_bar.isVisibleTo(window))
        self.assertIn("locked to printed sheet", window.bundle_notice.text())
        window.bundle = None
        window.refresh_send()
        self.assertFalse(window.bundle_notice_bar.isVisibleTo(window))

    def test_installed_tool_status_and_registration_failure_are_available_in_qt(self):
        window = self.window
        cutter = mock.MagicMock()
        cutter.__enter__.return_value = cutter
        cutter.can_read = True
        cutter.device = window.job.device
        cutter.status.return_value = "ready"
        cutter.status_and_tools.return_value = ("ready · Holder 1 AutoBlade", (2, 0))
        cutter.run.side_effect = transport.RegistrationFailed()
        with mock.patch.object(window.tasks, "run", side_effect=lambda work, done: done(work(), None)), \
             mock.patch.object(transport, "open_transport", return_value=cutter):
            window.refresh_cutter.click()
        self.assertIn("Holder 1 AutoBlade", window.connection_status.text())
        cutter.status_and_tools.assert_called_once_with()
        cutter.tool_codes.assert_not_called()

        def rejected(_work, done):
            done(None, cutter.run.side_effect)

        with mock.patch.object(window.tasks, "run", side_effect=rejected):
            window.start_send(window.job, window.connection(), scan_only=True)
        self.assertEqual(window.tabs.currentIndex(), window.tab("Sheet"))
        self.assertFalse(window.scan_box.isHidden())
        self.assertNotIn("Commands sent before the reply", window.scan_result.text())
        self.assertIn("Commands sent before the reply", window.scan_diagnostics.text())
        self.assertTrue(window.scan_diagnostics.isHidden())
        window.copy_scan.click()
        self.assertIn(window.scan_result.text(), self.app.clipboard().text())
        self.assertIn("Commands sent before the reply", self.app.clipboard().text())

    def test_sheet_preview_shows_calibration_start_offset_and_minimum_height(self):
        from PySide6.QtWidgets import QGraphicsPathItem
        from cutline import importer, verify

        preview = self.window.preview
        art = importer.load_svg(io.StringIO(DROP_SVG))  # 30 x 20 mm at (10, 10)
        plan = job.build(imported=art, use_document_page=True, registration=False,
                         offset_mm=(1, 2), start_offset_mm=(3, 5), min_start_y_mm=30)
        self.assertFalse(plan.blocked)
        cut = verify.decode(plan.stream).trimmed().path_bboxes()[0]
        self.assertEqual((cut.x, cut.y), (14, 30))  # 10 + 1 calibration + 3 right; minimum sets the top
        preview.show_job(plan)
        boxes = [item.mapRectToScene(item.path().boundingRect()).getRect()
                 for item in preview.scene().items() if isinstance(item, QGraphicsPathItem)]
        self.assertIn((cut.x, cut.y, cut.w, cut.h), boxes)
        self.assertNotIn((11, 12, 30, 20), boxes)

    def test_qt_preview_produces_a_nonempty_render(self):
        window = self.window
        window.show()
        self.app.processEvents()
        image = window.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
        self.assertGreaterEqual(image.width(), 900)
        self.assertGreater(len(set(bytes(image.constBits()))), 15)

    def tool_path_pixels(self):
        """How many pixels of the preview carry the cut color, the tool marker's, and the lifted marker's."""
        self.app.processEvents()
        image = self.window.preview.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
        data = bytes(image.constBits())          # the image must outlive the read
        cut = head = lifted = 0
        for blue, green, red in zip(data[0::4], data[1::4], data[2::4]):
            cut += red < 60 and 90 < green < 140 and blue > 150           # #0072b2, pass 1
            head += red > 190 and green < 100 and 70 < blue < 150         # #d6336c
            lifted += 90 < red < 135 and 50 < green < 95 and blue > 200   # #7048e8
        return cut, head, lifted

    def lifted_marker_rows(self):
        """Lifted-marker pixels in the marker's top three rows and its bottom three, and its height: (apex, base, rows)."""
        self.app.processEvents()
        image = self.window.preview.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
        data, stride = bytes(image.constBits()), image.bytesPerLine()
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

    def blocked_legend_pixels(self):
        """How many pixels of the preview carry the color a blocked job is drawn in (#ae3332)."""
        self.app.processEvents()
        image = self.window.preview.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
        data = bytes(image.constBits())
        return sum(150 < red < 190 and green < 70 and blue < 70
                   for blue, green, red in zip(data[0::4], data[1::4], data[2::4]))

    def test_tool_path_view_plays_the_checked_stream_at_the_chosen_speed(self):
        from cutline import toolpath_preview
        window = self.window
        window.show()
        preview, bar = window.preview, window.toolpath_bar
        # Wall time stands still, so the bar's own timer moves nothing: the test is the clock, through step().
        bar.clock = mock.Mock(**{"restart.return_value": 0})
        self.assertFalse(bar.isVisible())
        self.assertIsNone(preview.toolpath, "nothing is decoded until the view is asked for")
        plain = self.tool_path_pixels()   # the page's own border is near the cut colour
        window.toolpath_toggle.setChecked(True)
        path, playback = preview.toolpath, preview.playback
        self.assertTrue(bar.isVisible())
        self.assertEqual(path.cuts, len(window.job.paths))
        self.assertEqual(path, toolpath_preview.from_job(window.job))
        item = preview.toolpath_item
        self.assertIn(item, preview.scene().items())
        # The whole cut, stopped: every stroke is drawn and the scrubber is at the end.
        self.assertEqual(len(item.drawn()), len(item.strokes))
        self.assertEqual((bar.position.value(), bar.play_button.text()), (bar.STEPS, "Play"))
        self.assertEqual(bar.status.text(), path.describe(path.total_mm))
        bar.color.setCurrentIndex(bar.color.findData("pass"))
        item = preview.toolpath_item
        whole_cut, key_head, key_lifted = self.tool_path_pixels()
        self.assertGreater(whole_cut, 500)
        # The cut is done, so the sheet has no tool marker: these are the two icons in the key,
        # drawn as the markers are and not as a line's swatch (three rows high).
        self.assertGreater(key_head, 10)
        self.assertGreater(key_lifted, 10)
        self.assertGreaterEqual(self.lifted_marker_rows()[2], 7)

        bar.play_button.click()
        self.assertEqual((playback.position_mm, playback.playing), (0.0, True))
        self.assertTrue(bar.timer.isActive())
        self.assertEqual((bar.play_button.text(), bar.position.value()), ("Pause", 0))
        self.assertEqual(item.drawn(), [])
        bar.step(2.0)
        self.assertEqual(playback.position_mm, 2 * toolpath_preview.PLAYBACK_MM_PER_S)
        bar.speed.setCurrentIndex(bar.speed.findData(4.0))
        bar.step(1.0)
        self.assertEqual(playback.position_mm, 6 * toolpath_preview.PLAYBACK_MM_PER_S)
        self.assertEqual(bar.status.text(), path.describe(600.0))
        self.assertEqual(bar.position.value(), round(600 / path.total_mm * bar.STEPS))
        part_cut, part_head, part_lifted = self.tool_path_pixels()
        self.assertGreater(part_cut, 100)
        self.assertLess(part_cut, whole_cut * 0.6, "the cuts not reached yet are not in the cut color")
        self.assertTrue(path.tool(600.0)[1])
        self.assertGreater(part_head, key_head + 10, "the tool marker is on the sheet")
        self.assertAlmostEqual(part_lifted, key_lifted, delta=4, msg="the blade is down: the marker is the cutting one")
        # The picture is of the place playback has reached: the last stroke stops where the tool is.
        index, points = item.drawn()[-1]
        self.assertLess(math.dist(points[-1], path.locate(600.0)[1]), 1e-9)
        self.assertLess(len(points), len(item.strokes[index].points))

        bar.play_button.click()
        self.assertEqual((playback.playing, bar.play_button.text(), bar.timer.isActive()), (False, "Play", False))
        bar.step(5.0)
        self.assertEqual(playback.position_mm, 600.0, "paused")
        bar.position.setValue(bar.STEPS // 2)
        self.assertAlmostEqual(playback.position_mm, path.total_mm / 2)
        self.assertEqual(bar.status.text(), path.describe(path.total_mm / 2))
        bar.play_button.click()
        bar.step(1e6)
        self.assertEqual((playback.position_mm, playback.playing), (path.total_mm, False))
        self.assertEqual((bar.play_button.text(), bar.position.value()), ("Play", bar.STEPS))
        self.assertFalse(bar.timer.isActive())
        # Moving the scrubber while the cut plays takes over: playback would pull it back.
        bar.play_button.click()
        bar.step(1.0)
        self.assertTrue(playback.playing)
        bar.position.setValue(100)
        self.assertEqual((playback.playing, bar.play_button.text(), bar.timer.isActive()), (False, "Play", False))
        self.assertAlmostEqual(playback.position_mm, path.total_mm / 10)
        bar.step(5.0)
        self.assertAlmostEqual(playback.position_mm, path.total_mm / 10)
        # On the way to the first cut the tool is up: the marker changes color and shape.
        bar.position.setValue(1)
        self.assertFalse(path.tool(playback.position_mm)[1])
        _cut, down, lifted = self.tool_path_pixels()
        self.assertAlmostEqual(down, key_head, delta=4, msg="no cutting marker while the tool travels")
        self.assertGreater(lifted, key_lifted + 10, "the lifted marker is on the sheet")
        # A triangle pointing up: a point at the top and a wide base. A crosshair is as narrow at both.
        apex, base, _rows = self.lifted_marker_rows()
        self.assertGreater(base, 3 * apex)

        window.toolpath_toggle.setChecked(False)
        self.assertFalse(bar.isVisible())
        self.assertIsNone(preview.toolpath_item)
        self.assertEqual(self.tool_path_pixels(), plain)
        self.assertEqual(preview.legend_hits, [], "no key drawn: nothing of it left to click")

    def test_tool_path_colors_travel_and_legend_follow_the_bar(self):
        window = self.window
        window.show()
        window.blade["passes"].setValue(2)
        window.toolpath_toggle.setChecked(True)
        preview, bar = window.preview, window.toolpath_bar
        self.assertEqual(preview.toolpath.max_passes, 2)
        markers = ["Tool, blade down", "Tool, lifted"]
        self.assertEqual([label for _color, label, _style, _key in preview.toolpath_legend()],
                         ["Cuts, first to last (16)", "Travel, tool up", *markers])
        self.assertTrue(any(not preview.toolpath_item.strokes[index].cut for index, _points in preview.toolpath_item.drawn()))
        bar.color.setCurrentIndex(bar.color.findData("pass"))
        bar.travel.setChecked(False)
        self.assertEqual((preview.toolpath_color, preview.toolpath_travel), ("pass", False))
        # Travel stays in the key, unticked, so it can be switched back on there.
        self.assertEqual([label for _color, label, _style, _key in preview.toolpath_legend()],
                         ["Pass 1", "Pass 2", "Travel, tool up", *markers])
        self.assertEqual(preview.toolpath_hidden, {"travel"})
        item = preview.toolpath_item
        self.assertEqual(len(item.drawn()), 16)
        self.assertTrue(all(item.strokes[index].cut for index, _points in item.drawn()))
        self.assertEqual(len({item.strokes[index].color for index, _points in item.drawn()}), 2)

        def click(key):       # a click on the row's box in the key, as drawn
            self.app.processEvents()
            preview.grab()
            box = next(box for box, row in preview.legend_hits if row == key)
            QTest.mouseClick(preview.viewport(), Qt.MouseButton.LeftButton, pos=box.center().toPoint())
        outline = preview.toolpath_item.pending.elementCount()
        click("pass2")
        self.assertEqual(preview.toolpath_hidden, {"travel", "pass2"})
        self.assertLess(preview.toolpath_item.pending.elementCount(), outline, "its gray outline goes with it")
        shown = preview.toolpath_item.drawn()
        self.assertEqual(len(shown), 8)
        self.assertEqual({preview.toolpath_item.strokes[index].key for index, _points in shown}, {"pass1"})
        click("travel")
        self.assertTrue(bar.travel.isChecked(), "the bar's Travel box follows the key")
        self.assertEqual(preview.toolpath_hidden, {"pass2"})
        click("pass2")
        self.assertEqual(preview.toolpath_hidden, set())
        self.assertEqual(len(preview.toolpath_item.drawn()), len(preview.toolpath_item.strokes))
        click(None)           # a tool marker's row names a shape: nothing to switch
        self.assertEqual(preview.toolpath_hidden, set())
        # Only a left press switches a row, and each press of a quick pair does.
        row = next(box for box, key in preview.legend_hits if key == "pass2").center().toPoint()
        for other in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            QTest.mouseClick(preview.viewport(), other, pos=row)
            # Checked after each: two presses that both switched the row would leave it as it was.
            self.assertEqual(preview.toolpath_hidden, set(), other)
        from PySide6.QtGui import QMouseEvent
        second = QMouseEvent(QEvent.Type.MouseButtonDblClick, QPointF(row), QPointF(preview.viewport().mapToGlobal(row)),
                             Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(preview.viewport(), second)
        self.assertEqual(preview.toolpath_hidden, {"pass2"}, "the second press of a quick pair switches the row too")
        click("pass2")
        self.assertEqual(preview.toolpath_hidden, set())
        # Another color mode has other paths, all shown; travel keeps its setting.
        click("pass1")
        bar.travel.setChecked(False)
        bar.color.setCurrentIndex(bar.color.findData("settings"))
        self.assertEqual(preview.toolpath_hidden, {"travel"})
        bar.color.setCurrentIndex(bar.color.findData("pass"))
        # So does another job: its passes are not this one's.
        click("pass2")
        window.blade["passes"].setValue(3)
        self.assertEqual(preview.toolpath_hidden, {"travel"})
        window.blade["passes"].setValue(2)
        # The cut colors say nothing of the checks, so a blocked job says so in the legend.
        from cutline import toolpath_preview
        self.assertFalse(window.job.blocked)
        self.assertEqual(self.blocked_legend_pixels(), 0)
        preview.show_job(replace(window.job, collisions=["card 1 overlaps the top-left mark"]))
        self.assertEqual([label for _color, label, _style, _key in preview.toolpath_legend()],
                         [toolpath_preview.BLOCKED_LABEL, "Pass 1", "Pass 2", "Travel, tool up", *markers])
        self.assertGreater(self.blocked_legend_pixels(), 30, "the legend's row is drawn")

    def test_tool_path_follows_the_job_and_yields_to_the_material_test(self):
        window = self.window
        window.show()
        window.toolpath_toggle.setChecked(True)
        preview, bar = window.preview, window.toolpath_bar
        first = preview.toolpath
        bar.position.setValue(250)
        place = preview.playback.position_mm
        # A rebuild that sends the same bytes keeps the place.
        window.rebuild()
        self.assertIs(preview.toolpath, first)
        self.assertEqual(preview.playback.position_mm, place)
        self.assertIsNotNone(preview.toolpath_item)
        # A changed job is read again and shown whole.
        bar.play_button.click()
        window.blade["passes"].setValue(3)
        self.assertEqual(preview.toolpath.cuts, 3 * first.cuts)
        self.assertEqual((preview.playback.position_mm, preview.playback.playing), (preview.toolpath.total_mm, False))
        self.assertEqual(bar.status.text(), preview.toolpath.describe(preview.toolpath.total_mm))
        self.assertFalse(bar.timer.isActive())
        # The material test sheet takes the preview, and gives it back.
        bar.play_button.click()
        window.open_material_guide()
        self.assertTrue(window.toolpath_toggle.isHidden())
        self.assertTrue(bar.isHidden())
        self.assertFalse(preview.playback.playing)
        self.assertIsNone(preview.toolpath_item)
        self.assertEqual(preview.toolpath_legend(), ())
        window.close_material_guide()
        self.assertFalse(window.toolpath_toggle.isHidden())
        self.assertFalse(bar.isHidden())
        self.assertIsNotNone(preview.toolpath_item)

    def test_standalone_pdf_registration_check_gates_hardware_actions_in_qt(self):
        from cutline import sheet
        window = self.window
        window.pdf = Path("test_sheet.pdf")
        window.controls["registration"].setChecked(True)
        window.rebuild()
        self.assertTrue(window.job.registration)

        # Pending check
        window.pdf_check_state = sheet.RegistrationDecision.CHECKING
        window.tabs.setCurrentIndex(window.tab("Send"))
        window.refresh_send()
        self.assertTrue(window.send_button.isHidden())
        self.assertFalse(window.review_button.isHidden())
        self.assertFalse(window.measure_button.isEnabled())
        self.assertEqual(window.measure_button.text(), "Checking PDF Marks…")
        self.assertEqual(window.review_tab(), "Sheet")
        self.assertFalse(window.send_button.isEnabled())
        self.assertFalse(window.corner_button.isEnabled())
        self.assertFalse(window.scan_button.isEnabled())
        self.assertIn("pending", window.send_refusal(window.job, window.connection()))

        # Failed check
        window.pdf_check_state = sheet.RegistrationDecision.FAILED
        window.refresh_send()
        self.assertEqual(window.review_tab(), "Sheet")
        self.assertFalse(window.send_button.isEnabled())
        self.assertFalse(window.corner_button.isEnabled())
        self.assertFalse(window.scan_button.isEnabled())
        self.assertEqual(window.send_refusal(window.job, window.connection()),
                         "Registration check failed. Open Printed Sheet to see the missing marks.")

        # Error check
        window.pdf_check_state = sheet.RegistrationDecision.ERROR
        window.refresh_send()
        self.assertEqual(window.review_tab(), "Sheet")
        self.assertFalse(window.send_button.isEnabled())
        self.assertFalse(window.corner_button.isEnabled())
        self.assertFalse(window.scan_button.isEnabled())
        self.assertEqual(window.send_refusal(window.job, window.connection()),
                         "Could not measure registration marks on the print file. Open Printed Sheet to review.")

        # Passed check
        window.pdf_check_state = sheet.RegistrationDecision.PASSED
        window.refresh_send()
        self.assertEqual(window.review_tab(), "Send")
        self.assertFalse(window.send_button.isHidden())
        self.assertTrue(window.review_button.isHidden())
        self.assertTrue(window.measure_button.isEnabled())
        self.assertEqual(window.measure_button.text(), "Check PDF Marks")
        self.assertTrue(window.send_button.isEnabled())
        self.assertTrue(window.corner_button.isEnabled())
        self.assertTrue(window.scan_button.isEnabled())
        self.assertEqual(window.send_refusal(window.job, window.connection()), "")

        # Registration off: blank stock cut is allowed even if PDF check was failed
        window.pdf_check_state = sheet.RegistrationDecision.FAILED
        window.controls["registration"].setChecked(False)
        window.rebuild()
        self.assertFalse(window.job.registration)
        window.refresh_send()
        self.assertEqual(window.review_tab(), "Send")
        self.assertTrue(window.send_button.isEnabled())
        self.assertTrue(window.corner_button.isEnabled())
        # Scan only is refused when registration is off
        self.assertIn("Scan for printed marks", window.send_refusal(window.job, window.connection(), scan_only=True))

        # No PDF open: device scan allowed when registration is on
        window.controls["registration"].setChecked(True)
        window.clear_printed_sheet()
        window.rebuild()
        self.assertIsNone(window.pdf)
        self.assertTrue(window.job.registration)
        window.refresh_send()
        self.assertEqual(window.review_tab(), "Send")
        self.assertTrue(window.send_button.isEnabled())
        self.assertTrue(window.corner_button.isEnabled())
        self.assertTrue(window.scan_button.isEnabled())

    def test_a_blank_pdf_fails_the_registration_check_and_blocks_the_send(self):
        import shutil
        import subprocess

        if not shutil.which("rsvg-convert") or not shutil.which("pdftoppm"):
            self.skipTest("needs rsvg-convert and pdftoppm")
        window = self.window
        window.controls["registration"].setChecked(True)
        window.rebuild()
        marks = window.job.marks
        blank = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{marks.sheet_w_mm}mm" '
                 f'height="{marks.sheet_h_mm}mm" viewBox="0 0 {marks.sheet_w_mm} {marks.sheet_h_mm}">'
                 f'<rect width="100%" height="100%" fill="#ffffff"/></svg>')
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        svg = Path(folder.name) / "blank.svg"
        svg.write_text(blank)
        pdf = Path(folder.name) / "blank.pdf"
        rendered = subprocess.run(["rsvg-convert", "-f", "pdf", str(svg), "-o", str(pdf)],
                                  capture_output=True, check=False)
        self.assertEqual(rendered.returncode, 0, rendered.stderr)

        window.pdf = pdf
        with mock.patch.object(window.tasks, "run", side_effect=lambda work, done: done(work(), None)):
            window.measure_sheet()
        self.assertEqual(window.pdf_check_state, qt_gui.sheet.RegistrationDecision.FAILED)
        self.assertEqual(window.send_refusal(window.job, window.connection()),
                         "Registration check failed. Open Printed Sheet to see the missing marks.")
        self.assertFalse(window.send_button.isEnabled())
        self.assertFalse(window.scan_button.isEnabled())
        self.assertFalse(window.corner_button.isEnabled())
        self.assertEqual(window.review_tab(), "Sheet")

    def test_a_passed_check_survives_blade_edits_and_a_late_result_cannot_authorize_it(self):
        from cutline import sheet

        window = self.window
        window.pdf = Path("print.pdf")
        window.controls["registration"].setChecked(True)
        window.rebuild()
        window.checked_marks = window.job.marks
        window.pdf_check_state = sheet.RegistrationDecision.PASSED
        window.report = mock.Mock(marks=())

        window.blade["force"].setValue(window.blade["force"].value() + 1)
        window.blade["speed"].setValue(window.blade["speed"].value() + 1)
        window.blade["passes"].setValue(2)
        self.assertEqual(window.pdf_check_state, sheet.RegistrationDecision.PASSED)
        self.assertEqual(window.send_refusal(window.job, window.connection()), "")

        # Changing the mark geometry mid-check invalidates it, and the late result is dropped.
        started = []
        with mock.patch.object(window.tasks, "run", side_effect=lambda work, done: started.append(done)):
            window.measure_sheet()
        self.assertEqual(window.pdf_check_state, sheet.RegistrationDecision.CHECKING)
        window.controls["mark_inset_mm"].setValue(window.controls["mark_inset_mm"].value() + 1)
        self.assertEqual(window.pdf_check_state, sheet.RegistrationDecision.NONE)
        self.assertIsNone(window.checked_marks)
        started[0]((mock.Mock(marks=(), preview_rotation=0), [], b""), None)
        self.assertEqual(window.pdf_check_state, sheet.RegistrationDecision.NONE)
        self.assertIn("Sheet", window.send_refusal(window.job, window.connection()))
        self.assertFalse(window.send_button.isEnabled())

    def test_changing_pdf_orientation_mode_invalidates_the_check_with_unchanged_marks(self):
        window = self.window
        window.pdf = Path("print.pdf")
        window.controls["registration"].setChecked(True)
        window.rebuild()
        with mock.patch.object(window.tasks, "run"):
            window.measure_sheet()
        marks = window.checked_marks
        with mock.patch.object(qt_gui.layout_presets, "is_published", return_value=True):
            window.rebuild()
        self.assertEqual(window.job.marks, marks)
        self.assertIsNone(window.sheet_token)
        self.assertIn("Sheet", window.send_refusal(window.job, window.connection()))
        self.assertFalse(window.send_button.isEnabled())

    def test_a_refused_connection_returns_the_window_to_an_editable_state(self):
        window = self.window
        plan, connection = window.job, window.connection()
        answers = ["", "the cutter moved"]

        # The cutter is fine when the job is checked and gone by the time the link opens.
        with mock.patch.object(qt_gui.cutters, "usb_refusal",
                               side_effect=lambda *_: answers.pop(0) if answers else ""), \
             mock.patch.object(window.tasks, "run") as run, \
             mock.patch.object(window, "message") as message:
            window.start_send(plan, connection)
        run.assert_not_called()
        message.assert_called_with("the cutter moved")
        self.assertIsNone(window.active_job)
        self.assertFalse(window.busy)
        self.assertTrue(window.blade["force"].isEnabled())
        self.assertTrue(window.controls["sheet"].isEnabled())
        self.assertTrue(window.cutter_model.isEnabled())
        self.assertTrue(window.send_button.isEnabled())

    def test_a_matched_bundle_keeps_its_layout_locked_across_a_rebuild(self):
        window = self.window
        window.lock_bundle_controls(True)
        for key in window.BUNDLE_LOCKED:
            self.assertFalse(window.controls[key].isEnabled(), key)
        window.rebuild()
        window.update_enabled_fields()
        for key in window.BUNDLE_LOCKED:
            self.assertFalse(window.controls[key].isEnabled(), key)
        self.assertFalse(window.skip.isEnabled())
        window.lock_bundle_controls(False)
        self.assertTrue(window.controls["pattern"].isEnabled())
        self.assertTrue(window.controls["mark_inset_mm"].isEnabled())
        self.assertTrue(window.skip.isEnabled())

    def test_kerf_corners_that_cannot_be_saved_are_reported(self):
        with mock.patch.object(config, "save_kerf_corners", side_effect=OSError("disk full")):
            self.window.change_kerf_corners()
        self.assertEqual(self.window.last_message, "Kerf corner settings were not saved: disk full")

    def test_a_running_job_locks_the_material_and_its_library(self):
        window = self.window
        with TemporaryDirectory() as folder, \
             mock.patch.object(presets, "user_dir", return_value=Path(folder)):
            custom = presets.save_blade_settings(presets.STARTING_NAME, force=18, speed=10, depth=2,
                                                 passes=1, new_name="Locked Qt Test")
            window.refresh_preset_choices()
            window.load_materials()
            window.select("preset", "Locked Qt Test")
            window.update_enabled_fields()
            idle = [b.isEnabled() for b in window.material_buttons()]
            self.assertTrue(all(idle), "idle: every material action is available")
            self.assertTrue(window.controls["preset"].isEnabled())

            window.active_job = window.job
            window.update_enabled_fields()
            self.assertFalse(window.controls["preset"].isEnabled())
            self.assertFalse(any(b.isEnabled() for b in window.material_buttons()))
            with mock.patch.object(window, "message") as message, \
                 mock.patch.object(window, "load_preset") as load, \
                 mock.patch.object(window, "confirm", return_value=True):
                window.delete_selected_preset()
                window.save_preset()
                window.restore_materials()
            load.assert_not_called()
            self.assertTrue(custom.exists(), "a running job's material is not deleted")
            self.assertEqual(message.call_count, 3)
            self.assertIn("running", message.call_args.args[0])

            window.active_job = None
            window.update_enabled_fields()
            self.assertTrue(all(b.isEnabled() for b in window.material_buttons()), "unlocked again")

    def test_the_holder_tabs_name_the_detected_tool_and_depth_follows_it(self):
        window = self.window
        picker = window.blade["holder"].holders
        window.blade["depth"].setValue(7)

        window.apply_tool_detection((2, 0))
        self.assertEqual(picker.button(1).text(), "Tool Holder 1\nAutoBlade")
        self.assertEqual(picker.button(2).text(), "Tool Holder 2\nEmpty")
        self.assertEqual(window.blade["depth"].value(), 7)

        with mock.patch.object(window, "message") as message:
            window.apply_tool_detection((1, 7))
        self.assertEqual(picker.button(1).text(), "Tool Holder 1\nRatchet blade")
        self.assertEqual(picker.button(2).text(), "Tool Holder 2\nPen")
        self.assertEqual(window.blade["depth"].value(), -1)
        self.assertIn("Ratchet blade", message.call_args.args[0])

        # The same reply again does not fight an operator who sets depth back.
        window.blade["depth"].setValue(5)
        with mock.patch.object(window, "message") as message:
            window.apply_tool_detection((1, 7))
        message.assert_not_called()
        self.assertEqual(window.blade["depth"].value(), 5)

    def test_an_unread_holder_is_not_reported_as_empty(self):
        window = self.window
        picker = window.blade["holder"].holders
        window.apply_tool_detection((2, 0))
        window.detected_tools = ()
        window.update_holder_labels()
        self.assertEqual(picker.button(1).text(), "Tool Holder 1")
        self.assertEqual(picker.button(2).text(), "Tool Holder 2")

    def test_manual_depth_is_applied_when_returning_to_holder_one(self):
        window = self.window
        window.blade["depth"].setValue(7)
        window.blade["holder"].setValue(2)
        window.apply_tool_detection((1, 7))
        self.assertEqual(window.blade["holder"].value(), 2)
        self.assertIsNone(window.corrected_tools)
        window.blade["holder"].setValue(1)
        self.assertEqual(window.blade["depth"].value(), -1)

    def test_blade_picker_can_override_failed_detection_and_allows_rotary_in_holder_one(self):
        window = self.window
        picker = window.tool_picker
        holders = window.blade["holder"]
        self.assertEqual(picker.currentText(), "Detect automatically")
        for name in ("AutoBlade", "Ratchet blade", "Manual blade (1 mm)", "Manual blade (2 mm)",
                     "Deep-cut blade", "Fabric blade", "Premium blade", "Kraft blade (2 mm)",
                     "Kraft blade (3 mm)", "Rotary blade", "Other manual blade"):
            self.assertGreaterEqual(picker.findText(name), 0)
        window.apply_tool_detection((2, 255))
        # Select rotary for holder 1
        picker.setCurrentIndex(picker.findData("rotary"))
        window.apply_tool_detection((2, 255))
        self.assertEqual(holders.value(), 1)
        self.assertEqual(holders.holders.button(1).text(), "Tool Holder 1\nRotary blade")
        self.assertFalse(window.blade["depth"].isEnabled())
        self.assertEqual(window.job.blocked, [])
        self.assertEqual(window.job.settings.holder, 1)
        self.assertNotIn(b"TF", window.job.stream)

        # Select rotary for holder 2
        holders.setValue(2)
        picker.setCurrentIndex(picker.findData("rotary"))
        self.assertEqual(holders.value(), 2)
        self.assertEqual(holders.holders.button(2).text(), "Tool Holder 2\nRotary blade")
        self.assertEqual(window.job.settings.holder, 2)
        self.assertIn(b"J2\x03", window.job.stream)
        self.assertNotIn(b"TF", window.job.stream)

        # Clear holder 2
        picker.setCurrentIndex(picker.findData(""))
        self.assertIn("No tool detected", holders.holders.button(2).text())

        # Switch back to holder 1: manual rotary is still selected
        holders.setValue(1)
        self.assertEqual(picker.currentData(), "rotary")
        picker.setCurrentIndex(picker.findData(""))
        self.assertEqual(picker.currentText(), "Detect automatically")
        self.assertTrue(window.blade["depth"].isEnabled())

    def test_tools_are_read_once_per_connection_and_not_during_a_job(self):
        window = self.window
        cutter = mock.MagicMock()
        cutter.__enter__.return_value = cutter
        cutter.tool_codes.return_value = (2, 0)
        with mock.patch.object(window.tasks, "run", side_effect=lambda work, done: done(work(), None)), \
             mock.patch.object(window, "open_link", return_value=cutter):
            window.detect_tools()
            self.assertEqual(window.detected_tools, (2, 0))
            window.detect_tools()
            self.assertEqual(cutter.tool_codes.call_count, 1)

            window.active_job = window.job
            window.tools_connection = None
            window.detect_tools()
            self.assertEqual(cutter.tool_codes.call_count, 1)

            window.active_job = None
            window.sending = True
            window.detect_tools()
            self.assertEqual(cutter.tool_codes.call_count, 1)
            window.sending = False

    def test_a_cutter_that_cannot_report_its_tools_is_never_queried(self):
        window = self.window
        window.select("cutter", "Silhouette Portrait 2")
        self.assertFalse(qt_gui.graphtec.device_by_name("Silhouette Portrait 2").detects_tools)
        with mock.patch.object(window, "open_link") as link:
            window.detect_tools()
        link.assert_not_called()
        self.assertEqual(window.detected_tools, ())

    def test_tool_probe_prevents_overlapping_commands_and_releases_after_failure(self):
        window = self.window
        with mock.patch.object(window.tasks, "run") as run:
            window.detect_tools()
            window.detect_tools()
            window.check_device()
            run.assert_called_once()
            self.assertFalse(window.refresh_cutter.isEnabled())
            self.assertFalse(window.send_button.isEnabled())
            run.call_args.args[1](None, OSError("gone"))
        self.assertTrue(window.refresh_cutter.isEnabled())
        self.assertTrue(window.blade["force"].isEnabled())
        self.assertFalse(window.busy)

    def test_active_and_paused_job_details_and_control_states_in_qt(self):
        window = self.window
        window.blade["force"].setValue(25)
        window.rebuild()
        original_job = window.job
        self.assertEqual(original_job.settings.force, 25)

        control = transport.CutControl(lambda: None)
        window.cut_control = control
        window.active_job = original_job
        window.sending = True
        window.update_enabled_fields()
        window.refresh_send()

        # Job controls are disabled while active
        self.assertFalse(window.open_artwork_button.isEnabled())
        # File › Open… is Design's Open… too, so it stays enabled: over Send it says why nothing opens.
        with mock.patch.object(window, "select_open") as chooser:
            window.design.open_from_menu()
        chooser.assert_not_called()
        self.assertIn("Wait for it to finish before opening a file", window.last_message)
        self.assertFalse(window.open_print_button.isEnabled())
        self.assertFalse(window.blade["holder"].holders.button(2).isEnabled())
        self.assertFalse(window.blade["force"].isEnabled())
        self.assertFalse(window.blade["speed"].isEnabled())
        self.assertFalse(window.controls["sheet"].isEnabled())
        self.assertFalse(window.cutter_model.isEnabled())

        # Running state
        self.assertEqual(control.state, "running")
        self.assertEqual(window.pause_cut.text(), "Pause Cut")
        self.assertTrue(window.pause_cut.isEnabled())
        self.assertEqual(window.cancel_cut.text(), "Cancel Cut")
        self.assertTrue(window.cancel_cut.isEnabled())
        self.assertIn("Sending to the cutter", window.footer_status.text())

        # Pausing state
        control.toggle_pause()
        self.assertEqual(control.state, "pausing")
        window.refresh_send()
        self.assertEqual(window.pause_cut.text(), "Pausing…")
        self.assertTrue(window.pause_cut.isEnabled())
        self.assertEqual(window.cancel_cut.text(), "Cancel Cut")
        self.assertTrue(window.cancel_cut.isEnabled())
        self.assertIn("Pausing", window.footer_status.text())

        # Paused state
        with control._condition:
            control._set_state("paused")
        window.refresh_send()
        self.assertEqual(control.state, "paused")
        self.assertEqual(window.pause_cut.text(), "Resume Cut")
        self.assertTrue(window.pause_cut.isEnabled())
        self.assertEqual(window.cancel_cut.text(), "Cancel Cut")
        self.assertTrue(window.cancel_cut.isEnabled())
        self.assertIn("Cut paused", window.footer_status.text())

        # Calling rebuild while paused does NOT change the active job or rebuild preview
        window.blade["force"].setValue(10)
        window.rebuild()
        self.assertIs(window.active_job, original_job)
        self.assertEqual(window.active_job.settings.force, 25)

        # Canceling state
        control.cancel()
        self.assertEqual(control.state, "canceling")
        window.refresh_send()
        self.assertEqual(window.cancel_cut.text(), "Stopping…")
        self.assertFalse(window.cancel_cut.isEnabled())
        self.assertFalse(window.pause_cut.isEnabled())
        self.assertIn("Stopping", window.footer_status.text())

        # Finishing state
        control.finishing()
        self.assertEqual(control.state, "finishing")
        window.refresh_send()
        self.assertFalse(window.cancel_cut.isEnabled())
        self.assertFalse(window.pause_cut.isEnabled())
        self.assertIn("Waiting for the cutter", window.footer_status.text())

        # Terminal state reset restores editable controls
        window.cut_control = None
        window.active_job = None
        window.sending = False
        window.update_enabled_fields()
        window.rebuild()
        window.refresh_send()
        self.assertTrue(window.blade["force"].isEnabled())
        self.assertTrue(window.blade["speed"].isEnabled())
        self.assertTrue(window.controls["sheet"].isEnabled())
        self.assertTrue(window.cutter_model.isEnabled())
        self.assertFalse(window.pause_cut.isVisible())
        self.assertFalse(window.cancel_cut.isVisible())

    def test_design_to_send_walkthrough_compound_save_and_last_path_undo(self):
        window = self.window
        window.open_design()
        design = window.design
        outer = editor_model.Shape("Rectangle", 30, 30, 60, 60, name="Frame")
        inner = editor_model.Shape("Rectangle", 45, 45, 30, 30)
        design.replace_document(editor_model.Project(279.4, 215.9, (outer, inner)))
        design.select((0, 1))
        design.modify_shapes("Make Compound Path")
        self.assertEqual(len(design.project.shapes), 1)
        self.assertEqual(design.project.shapes[0].kind, "Compound")
        # Release compound path before editing individual nodes.
        design.modify_shapes("Release Compound Path")
        self.assertEqual(len(design.project.shapes), 2)
        design.select((0,))
        design.rename_object("Outer Cut")
        design.toggle_lock()
        self.assertTrue(design.project.shapes[0].locked)

        with TemporaryDirectory() as folder:
            target = Path(folder) / "walkthrough.scc-template"
            editor_model.save_project(target, design.project)
            reopened = editor_model.load_project(target)
        self.assertEqual(reopened, design.project)

        # Switching to Send applies the edited design and builds a verified job.
        window.open_send_workspace()
        self.assertTrue(window.send_open)
        self.assertIsNotNone(window.job)
        self.assertFalse(window.job.blocked)
        self.assertEqual(len(window.job.paths), 2)

        # Returning to Design, unlocking and removing the last cut path blocks Send handoff until undone.
        window.open_design()
        window.resize(1280, 800)
        window.show()
        self.app.processEvents()
        design_header = design.menu_bar.parentWidget().geometry()
        canvas_at, canvas_size = design.canvas.mapTo(window, QPoint()), design.canvas.size()
        window.open_send_workspace()
        self.app.processEvents()
        self.assertEqual(design.menu_bar.parentWidget().geometry(), design_header)
        self.assertEqual((design.canvas.mapTo(window, QPoint()), design.canvas.size()), (canvas_at, canvas_size))
        self.assertEqual((window.preview.mapTo(window, QPoint()), window.preview.size()), (canvas_at, canvas_size))
        window.open_design()
        design.select((0,))
        design.toggle_lock()
        design.select((0, 1))
        design.delete()
        self.assertEqual(design.project.shapes, ())
        window.open_send_workspace()
        self.assertFalse(window.send_open, "removing the last cut path keeps Design open")
        design.undo()
        self.assertEqual(len(design.project.shapes), 2)
        window.open_send_workspace()
        self.assertTrue(window.send_open)
        self.assertEqual(len(window.job.paths), 2)

    def test_tested_preset_checkbox_in_cut_settings_and_send_confirmation(self):
        window = self.window
        window.tabs.setCurrentIndex(window.tab("Send"))
        self.assertFalse(window.tested_preset_check.isChecked())
        self.assertTrue(window.tested_preset_check.isEnabled())

        # Toggling in Cut Settings persists and silences the warning; untoggling restores it.
        window.tested_preset_check.setChecked(True)
        self.assertIn(presets.STARTING_NAME, qt_gui.config.tested_presets())
        silenced = qt_gui.confirmation.build_send_confirmation(window.job, ("auto", "/dev/usb/lp0"))
        self.assertEqual(silenced.untested_presets, ())
        window.tested_preset_check.setChecked(False)
        self.assertNotIn(presets.STARTING_NAME, qt_gui.config.tested_presets())

        # Measured presets appear checked and disabled.
        presets.save_tested_settings("Measured Cardstock", qt_gui.graphtec.CutSettings(force=24, speed=4, depth=6, passes=3),
                                     window.choice("cutter"))
        window.refresh_preset_choices("Measured Cardstock")
        window.load_materials()
        self.assertTrue(window.tested_preset_check.isChecked())
        self.assertFalse(window.tested_preset_check.isEnabled())

        # Back to the untested starting preset: Cancel with checkbox checked does not persist; Cut does.
        window.select("preset", presets.STARTING_NAME)
        self.assertFalse(window.tested_preset_check.isChecked())
        self.assertTrue(window.tested_preset_check.isEnabled())

        def fake_exec(check_box_state, click_cut):
            def runner(box):
                cb = box.checkBox()
                self.assertIsNotNone(cb)
                cb.setChecked(check_box_state)
                for btn in box.buttons():
                    if click_cut and btn.text() == "Cut":
                        box.setClickedButton(btn) if hasattr(box, "setClickedButton") else btn.click()
                        return 0
                    if not click_cut and btn.text() != "Cut":
                        btn.click()
                        return 0
                return 0
            return runner

        with mock.patch.object(window, "send_refusal", return_value=""), \
             mock.patch.object(window, "connection", return_value=("auto", "/dev/usb/lp0", None)), \
             mock.patch.object(window, "start_send") as send:
            with mock.patch.object(qt_gui.QMessageBox, "exec", fake_exec(True, False)):
                window.confirm_send()
            send.assert_not_called()
            self.assertNotIn(presets.STARTING_NAME, qt_gui.config.tested_presets())

            with mock.patch.object(qt_gui.QMessageBox, "exec", fake_exec(True, True)):
                window.confirm_send()
            send.assert_called_once()
            self.assertIn(presets.STARTING_NAME, qt_gui.config.tested_presets())
            self.assertTrue(window.tested_preset_check.isChecked())

            # Next send confirmation no longer shows the untested checkbox or warning.
            saw_checkbox = []
            def inspect_second_exec(box):
                saw_checkbox.append((box.checkBox(), box.text()))
                for btn in box.buttons():
                    if btn.text() != "Cut":
                        btn.click()
                        return 0
                return 0
            with mock.patch.object(qt_gui.QMessageBox, "exec", inspect_second_exec):
                window.confirm_send()
            self.assertEqual(len(saw_checkbox), 1)
            self.assertIsNone(saw_checkbox[0][0])
            self.assertNotIn("hardware test", saw_checkbox[0][1])

    def test_startup_auto_connects_sole_known_bluetooth_cutter_only_when_no_usb(self):
        classic = ("bluetooth", "AA:BB:CC:00:11:22")
        other = ("ble", "C0:00:00:00:00:01")
        listing = {classic: "CAMEO 4-1234 · Bluetooth Classic · AA:BB:CC:00:11:22"}
        device = qt_gui.graphtec.device_by_name("Silhouette Cameo 4")

        # 1. Unknown cutter on startup does not auto-connect; once verified manually, it is remembered.
        with mock.patch.object(transport, "usb_endpoints", return_value=[]):
            first = qt_gui.Window()
            self.addCleanup(first.deleteLater)
            with mock.patch.object(first, "check_device") as check:
                first.refresh_usb()
                first._wireless_done(listing, None)
            check.assert_not_called()
            self.assertNotIn(classic, qt_gui.config.known_wireless_cutters())

            # Simulate verifying the Bluetooth cutter via check_device -> remembers it in config.
            def run_sync(work, done):
                done((device, "Silhouette Cameo 4 · ready · 1.15", ()), None)

            with mock.patch.object(first.tasks, "run", side_effect=run_sync):
                first.detected.setCurrentIndex(first.detected.findData(classic))
            self.assertIn(classic, qt_gui.config.known_wireless_cutters())

        # 2. Next startup with no USB and only that known Bluetooth cutter auto-connects and enables Send.
        with mock.patch.object(transport, "usb_endpoints", return_value=[]):
            second = qt_gui.Window()
            self.addCleanup(second.deleteLater)
            calls = []
            def run_sync(work, done):
                calls.append(True)
                done((device, "Silhouette Cameo 4 · ready · 1.15", ()), None)

            with mock.patch.object(second.tasks, "run", side_effect=run_sync):
                second.refresh_usb()
                second._wireless_done(listing, None)
            self.assertEqual(len(calls), 1)
            self.assertEqual(second.detected.currentData(), classic)
            self.assertEqual(second.verified_wireless, (*classic, None))
            self.assertTrue(second.send_button.isEnabled())

        # 3. Startup with a USB cutter present does NOT auto-connect to Bluetooth.
        with mock.patch.object(transport, "usb_endpoints", return_value=[(device, "", (1, 2))]):
            with_usb = qt_gui.Window()
            self.addCleanup(with_usb.deleteLater)
            with mock.patch.object(with_usb, "check_device") as check:
                with_usb.refresh_usb()
                check.reset_mock()
                with_usb._wireless_done(listing, None)
            check.assert_not_called()
            self.assertEqual(with_usb.detected.currentData(), (1, 2))

        # 4. Startup with two Bluetooth cutters present does NOT auto-connect.
        with mock.patch.object(transport, "usb_endpoints", return_value=[]):
            two_bt = qt_gui.Window()
            self.addCleanup(two_bt.deleteLater)
            with mock.patch.object(two_bt, "check_device") as check:
                two_bt.refresh_usb()
                two_bt._wireless_done({**listing, other: "CAMEO 5 · Bluetooth LE · C0:00:00:00:00:01"}, None)
            check.assert_not_called()

        # 5. Only runs on initial startup, not on later background refreshes after startup found nothing.
        with mock.patch.object(transport, "usb_endpoints", return_value=[]):
            later = qt_gui.Window()
            self.addCleanup(later.deleteLater)
            with mock.patch.object(later, "check_device") as check:
                later.refresh_usb()
                later._wireless_done({}, None)
                later._wireless_done(listing, None)
            check.assert_not_called()

    def test_phase3_ux_note_sizing_calibration_feedback_groups_and_sticker_handoff(self):
        from io import StringIO
        from cutline import importer

        window = self.window
        window.resize(1280, 800)
        window.show()
        self.app.processEvents()

        # 1. PDF registration check Note expands its QGroupBox without vertical clipping.
        window.sheet_result_box.setVisible(True)
        long_readout = (
            "top-left square: expected (10.00, 10.00) found (10.03, 10.03) off by +0.03, +0.03 mm\n"
            "top-right L: expected (269.40, 10.00) found (269.41, 10.02) off by +0.01, +0.02 mm\n"
            "bottom-left L: expected (10.00, 205.90) found (10.02, 205.88) off by +0.02, -0.02 mm"
        )
        window.sheet_result.show_result(False, "PDF marks need attention", long_readout)
        self.app.processEvents()
        self.assertGreaterEqual(window.sheet_result_box.height(), window.sheet_result.height() + 20)

        # 2. Calibration dialog shows inline feedback inside the dialog itself.
        window.open_machine_calibration()
        window.store_machine_calibration("offset")
        self.assertFalse(window.machine_feedback.isHidden())
        self.assertTrue(bool(window.machine_feedback.text()))
        window.calibration_dialog.close()

        # 3. Multi-color SVG surfaces Send by outside Advanced and enables discovered groups by default.
        two_color = importer.load_svg(StringIO(
            '<svg xmlns="http://www.w3.org/2000/svg" width="279.4mm" height="215.9mm" '
            'viewBox="0 0 279.4 215.9">'
            '<rect x="50" y="50" width="30" height="30" stroke="#ff0000" fill="none"/>'
            '<rect x="100" y="50" width="30" height="30" stroke="#0000ff" fill="none"/></svg>'))
        window.use_artwork(two_color, "tokens.svg")
        self.assertFalse(window.group_mode_box.isHidden())
        self.assertFalse(window.send_advanced.disclosure.isChecked())
        window.select("send_mode", "line")
        self.assertEqual(len(window.group_rows), 2)
        self.assertTrue(all(row[0].isChecked() for row in window.group_rows.values()))
        self.assertEqual(window.job.blocked, [])

        # 4. Unexported sticker sheet stays in Design instead of stranding the user in Send.
        window.open_design(blank=True)
        design = window.design
        image = self.config_path / "token.png"
        make_image(image)
        with mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(image), "")):
            design.place_sticker()
        window.open_send_workspace()
        self.assertFalse(window.send_open)
        self.assertIn("Export Print & Cut", design.status.text())

    def test_favorite_material_pins_preset_with_star_prefix_and_keeps_underlying_name(self):
        window = self.window
        combo = window.controls["preset"]
        names = [combo.itemData(i) for i in range(combo.count())]
        target = next(name for name in reversed(names) if name != presets.STARTING_NAME)
        window.select("preset", target)
        self.assertFalse(window.favorite_preset_btn.isChecked())

        window.favorite_preset_btn.click()
        self.assertTrue(window.favorite_preset_btn.isChecked())
        self.assertEqual(window.choice("preset"), target)
        self.assertIn(target, qt_gui.config.favorite_presets())
        self.assertEqual(combo.itemData(0), presets.STARTING_NAME)
        self.assertEqual(combo.itemData(1), target)
        self.assertEqual(combo.itemText(1), f"★ {target}")

        window.favorite_preset_btn.click()
        self.assertFalse(window.favorite_preset_btn.isChecked())
        self.assertNotIn(target, qt_gui.config.favorite_presets())
        self.assertEqual(window.choice("preset"), target)
        self.assertEqual(combo.currentText(), target)

    def test_send_displays_live_cut_travel_and_duration_estimate(self):
        window = self.window
        window.rebuild()
        estimate = qt_gui.config.format_cut_estimate(window.job, include_paths=True)
        self.assertTrue(estimate)
        self.assertIn(estimate, window.summary.text())

    def test_send_opens_a_tiled_file_at_its_first_sheet_with_cuts(self):
        from cutline import design_tiles

        # The rectangle prints on every sheet; the only cut is on the last one.
        project = editor_model.Project(500, 400, (
            editor_model.Shape("Rectangle", 20, 20, 440, 350, fill="#cfe3f5", action="None"),
            editor_model.Shape("Ellipse", 420, 330, 30, 30)))
        plan = design_tiles.plan(project, design_tiles.Options(215.9, 279.4))
        cutting = [sheet.number for sheet in plan.sheets if sheet.paths]
        self.assertGreater(cutting[0], 1)
        window = self.window
        with TemporaryDirectory() as folder, mock.patch.object(window, "measure_sheet"):
            path = design_tiles.export_print_and_cut(Path(folder, "tiles.zip"), plan, cutter="Silhouette Cameo 4")
            window.load_bundle(path)
            self.assertEqual(window.sheet_page_number.value(), cutting[0])
            self.assertEqual(len(window.artwork.paths), 1)
            window.sheet_page_number.setValue(1)
            self.assertIsNone(window.artwork)
            self.assertIn("nothing to cut", window.sheet_result.text())

    def test_going_back_to_send_keeps_a_tiled_file_of_a_design_that_only_cuts(self):
        from cutline import design_tiles

        window = self.window
        window.open_design()
        project = editor_model.Project(500, 400, (editor_model.Shape("Rectangle", 20, 20, 440, 350),))
        window.design.replace_document(project)
        plan = design_tiles.plan(project, design_tiles.Options(215.9, 279.4))
        with TemporaryDirectory() as folder, mock.patch.object(window, "measure_sheet"):
            path = design_tiles.export_print_and_cut(Path(folder, "tiles.zip"), plan, cutter="Silhouette Cameo 4")
            self.assertTrue(window.open_exported_bundle(path, project))
            window.open_design()
            window.send_from_design()
            self.assertIsNotNone(window.bundle)
            self.assertEqual(len(window.bundle.rows), len(plan.sheets))

    def test_matrix_copy_repeats_the_job_and_gives_it_back(self):
        from cutline import matrix_copy

        window = self.window
        self.assertFalse(window.matrix_copy_action.isEnabled(), "the card layout has nothing to copy")
        self.assertIsNone(window.open_matrix_copy())
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape("Rectangle", 20, 20, 30, 40),))
        window.use_artwork(project.artwork("Cut"), "part.svg", kind=qt_gui.sources.CUT_FILE)
        self.assertTrue(window.matrix_copy_action.isEnabled())
        self.assertTrue(window.controls["registration"].isChecked())
        window.skip.setText("0")

        dialog = window.open_matrix_copy()
        dialog.show()
        self.assertTrue(dialog.marks_note.isVisible())
        self.assertFalse(dialog.remove_button.isVisible())
        dialog.columns.setValue(9)
        self.assertFalse(dialog.apply_button.isEnabled(), "nine columns run off the sheet")
        dialog.columns.setValue(3)
        dialog.apply_button.click()
        self.assertEqual(window.job.blocked, [])
        self.assertEqual(len(window.job.paths), 6)
        self.assertEqual(len(window.artwork.paths), 1, "Edit in Design still opens one")
        self.assertFalse(window.controls["registration"].isChecked())
        self.assertIn("3 × 2", window.matrix_copy_button.text())

        window.controls["registration"].setChecked(True)
        self.assertIn(matrix_copy.REGISTRATION_ERROR, window.job.blocked)
        window.controls["registration"].setChecked(False)

        dialog = window.open_matrix_copy()
        dialog.fill.setChecked(True)
        self.assertFalse(dialog.columns.isEnabled())
        dialog.apply_button.click()
        self.assertGreater(len(window.job.paths), 6)
        window.open_matrix_copy().remove_button.click()
        self.assertEqual(len(window.job.paths), 1)
        self.assertTrue(window.controls["registration"].isChecked(), "the scan it turned off is back on")

        dialog = window.open_matrix_copy()
        dialog.fill.setChecked(False)
        dialog.columns.setValue(1)
        dialog.rows.setValue(1)
        dialog.apply_button.click()
        self.assertTrue(window.controls["registration"].isChecked(), "one copy leaves the scan on")
        self.assertIsNone(window.matrix_copy)

        window.open_matrix_copy().apply_button.click()
        self.assertGreater(len(window.job.paths), 1)
        window.use_artwork(project.artwork("Cut"), "next.svg", kind=qt_gui.sources.CUT_FILE)
        self.assertIsNone(window.matrix_copy, "another file is not copied unasked")
        self.assertTrue(window.controls["registration"].isChecked())

    def test_nest_job_packs_the_job_and_gives_it_back(self):
        from cutline import nest_job

        window, marks = self.window, self.window.controls["registration"]
        self.assertIsNone(window.open_nest_job())
        project = editor_model.Project(900, 900, tuple(
            editor_model.Shape("Rectangle", 200 * i, 150 * i, 30, 40) for i in range(5)))
        artwork = project.artwork("Cut")
        window.use_artwork(artwork, "part.svg", kind=qt_gui.sources.CUT_FILE)
        window.select("sheet", "Letter")
        self.assertTrue(marks.isChecked())
        self.assertTrue(window.nest_job_action.isEnabled())
        self.assertIn(window.nest_job_action, window.design.file_menu.actions())
        dialog = window.open_nest_job()
        dialog.show()
        self.assertTrue(dialog.marks_note.isVisible())
        self.assertFalse(dialog.remove_button.isVisible())
        dialog.margin.setValue(100)
        self.assertFalse(dialog.apply_button.isEnabled(), "five do not fit in 16 mm")
        dialog.margin.setValue(6)
        dialog.apply_button.click()
        self.assertEqual(window.job.blocked, [])
        self.assertLess(max(y for p in window.job.paths for _, y in p.points), 100)
        self.assertIs(window.artwork, artwork, "Edit in Design still opens the original")
        self.assertFalse(marks.isChecked())
        marks.setChecked(True)
        self.assertIn(nest_job.REGISTRATION_ERROR, window.job.blocked)
        marks.setChecked(False)

        dialog = window.open_matrix_copy()
        dialog.columns.setValue(1)
        dialog.apply_button.click()
        self.assertEqual(len(window.job.paths), 10)
        window.open_matrix_copy().remove_button.click()
        self.assertEqual(len(window.job.paths), 5)
        window.open_nest_job().remove_button.click()
        self.assertIsNone(window.job_nest)
        self.assertTrue(marks.isChecked(), "the scan it turned off is back on")
        window.open_nest_job().apply_button.click()
        window.use_artwork(artwork, "next.svg", kind=qt_gui.sources.CUT_FILE)
        self.assertIsNone(window.job_nest, "another file is not nested unasked")
        self.assertTrue(marks.isChecked())

    def test_one_copy_a_sheet_gets_the_mark_scan_back(self):
        from cutline import matrix_copy

        window = self.window
        marks = window.controls["registration"]
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape("Rectangle", 20, 20, 30, 40),))
        window.use_artwork(project.artwork("Cut"), "part.svg", kind=qt_gui.sources.CUT_FILE)
        window.set_matrix_copy(matrix_copy.Options())
        self.assertFalse(marks.isChecked())
        window.set_matrix_copy(matrix_copy.Options(columns=1, rows=1, total=5))
        self.assertTrue(marks.isChecked(), "each printed sheet is cut where its marks are")
        window.open_nest_job().apply_button.click()
        self.assertFalse(marks.isChecked())
        window.open_nest_job().remove_button.click()
        self.assertIsNotNone(window.matrix_copy)
        self.assertTrue(marks.isChecked())

    def test_a_package_without_marks_stays_without_them_after_matrix_copy(self):
        from cutline import twomf

        window = self.window
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape("Rectangle", 20, 20, 30, 40),))
        window.use_artwork(project.artwork("Cut"), "part.svg", kind=qt_gui.sources.CUT_FILE)
        window.open_matrix_copy().apply_button.click()
        self.assertFalse(window.controls["registration"].isChecked())
        material = window.job.preset
        with TemporaryDirectory() as folder:
            package = Path(folder, "unmarked.2mf")
            twomf.write(package, None, [material], material.name, project)
            window.load_artwork(package)
        self.assertFalse(window.controls["registration"].isChecked(), "nothing is printed to scan for")
        self.assertFalse(window.job.registration)

    def test_copies_on_several_sheets_wait_for_each_one_to_be_loaded(self):
        from contextlib import nullcontext
        from cutline import matrix_copy

        window = self.window
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape("Rectangle", 20, 20, 30, 40),))
        window.use_artwork(project.artwork("Cut"), "part.svg", kind=qt_gui.sources.CUT_FILE)
        dialog = window.open_matrix_copy()
        dialog.show()
        self.assertFalse(dialog.show_sheet.isVisible())
        dialog.several.setChecked(True)
        dialog.total.setValue(10)   # 2 x 2 on a sheet
        self.assertEqual(dialog.show_sheet.count(), 3)
        first = dialog.preview.grab().toImage()
        dialog.show_sheet.setCurrentIndex(2)
        self.assertNotEqual(dialog.preview.grab().toImage(), first)
        dialog.apply_button.click()
        self.assertEqual((window.copy_sheet.count(), window.copy_sheet.currentIndex()), (3, 0), "starts at the first")
        self.assertEqual(len(window.job.paths), 4)
        window.copy_sheet.setCurrentIndex(2)
        self.assertEqual(len(window.job.paths), 2)
        window.copy_sheet.setCurrentIndex(0)

        window.detected.setCurrentIndex(1)
        sent, asked, answers, errors = [], [], [], []

        def confirm(title, _prompt, **options):
            asked.append((title, options["confirm_label"], len(sent)))
            return answers.pop(0)

        def cut(_link, steps, **_options):
            if errors:
                raise errors.pop()
            sent.append(steps)

        def run_now(work, done):
            try:
                value = work()
            except Exception as error:      # noqa: BLE001
                done(None, error)
            else:
                done(value, None)

        with mock.patch.object(window, "confirm", side_effect=confirm), \
             mock.patch.object(window.tasks, "run", side_effect=run_now), \
             mock.patch.object(window, "open_link", return_value=nullcontext(None)), \
             mock.patch.object(transport, "run_when_ready", side_effect=cut):
            answers[:] = [True, False]
            window.confirm_send()
            self.app.processEvents()
            self.assertEqual(asked, [("Cut sheet 1 of 3?", "Cut", 0),
                                     ("Cut sheet 2 of 3?", "Sheet Is Loaded, Cut", 1)])
            self.assertEqual(len(sent), 1, "sheet 2 was declined, so nothing more was sent")
            self.assertEqual(window.job.copies.sheet, 2)

            answers[:], errors[:] = [True], [transport.CutCanceled("Cut canceled.")]
            window.confirm_send()
            self.app.processEvents()
            self.assertEqual((len(sent), window.job.copies.sheet), (1, 2), "a canceled sheet is still to be cut")

            answers[:] = [True, True]
            window.confirm_send()
            self.app.processEvents()
            self.assertEqual(asked[-1], ("Cut sheet 3 of 3?", "Sheet Is Loaded, Cut", 2))
            self.assertEqual((len(sent), answers), (3, []))
            self.assertEqual(window.job.copies.sheet, 1, "ready for another run, and nothing asked for it")
            asked.clear()

            window.set_matrix_copy(matrix_copy.Options(2, 2))
            window.rebuild()
            self.assertFalse(window.copy_sheet_form.isRowVisible(window.copy_sheet))
            answers[:] = [True]
            window.confirm_send()
            self.app.processEvents()
            self.assertEqual(len(asked), 1, "a single sheet asks once")

    def test_every_send_palette_command_runs(self):
        window = self.window
        self.assertIsNone(window.pdf)
        commands = [c for c in window.palette_commands() if c.category != "Material"]
        self.assertGreater(len(commands), 10)
        self.addCleanup(window.close_material_guide)
        with mock.patch.object(QDialog, "exec", return_value=0), \
             mock.patch.object(qt_gui.QMessageBox, "exec", return_value=0), \
             mock.patch.object(QFileDialog, "getOpenFileName", return_value=("", "")), \
             mock.patch.object(window, "confirm", return_value=False), \
             mock.patch.object(window.tasks, "run"):
            for command in commands:
                with self.subTest(command=command.label):
                    # Nothing is running when a command is picked, whatever the last one started.
                    window.checking_status = window.wireless_scanning = False
                    window.last_message = ""
                    command.callback()
                    if command.label == "Check PDF Marks":
                        self.assertEqual(window.last_message, "Open a PDF first.")

    def test_a_palette_material_does_not_change_a_running_job(self):
        window = self.window
        command = [c for c in window.palette_commands() if c.category == "Material"][7]
        before = window.choice("preset"), window.blade_values()
        self.assertNotIn(before[0], command.label)
        window.active_job = window.job
        window.update_enabled_fields()
        command.callback()
        self.assertEqual((window.choice("preset"), window.blade_values()), before)
        window.release_job()
        self.assertEqual(window.job.settings.force, window.blade["force"].value())
        command.callback()
        self.assertIn(window.choice("preset"), command.label)

    def test_a_theme_change_never_sets_a_style_sheet_inside_another(self):
        # Doing so deletes the style Qt is applying: a segmentation fault in QWidget.setStyleSheet.
        from cutline import qt_controls
        window, app = self.window, QApplication.instance()
        self.addCleanup(qt_controls.apply_theme, app, "System")
        window.show()
        real, depth, deepest = window.shell.setStyleSheet, [0], [0]

        def counted(text):
            depth[0] += 1
            deepest[0] = max(deepest[0], depth[0])
            try:
                real(text)
            finally:
                depth[0] -= 1

        window.open_preferences()
        with mock.patch.object(window.shell, "setStyleSheet", counted):
            for theme in ("Dark", "Light", "Dark"):
                window.preference_fields["theme"].setCurrentText(theme)
        self.assertEqual(deepest[0], 1)

    def test_tool_path_view_survives_a_layout_that_cannot_be_built(self):
        window = self.window
        window.toolpath_toggle.setChecked(True)
        self.assertTrue(window.preview.toolpath_legend())
        legends = []
        window.preview.toolpath_changed.connect(lambda: legends.append(window.preview.toolpath_legend()))
        errors = []
        with mock.patch.object(qt_gui.job, "build", side_effect=ValueError("bad layout")), \
             mock.patch("sys.excepthook", lambda *error: errors.append(error)):
            window.rebuild()
        self.assertEqual(errors, [])
        self.assertTrue(legends)
        self.assertFalse(window.toolpath_bar.series_button.isEnabled())

    def test_material_marks_and_a_send_survive_settings_that_cannot_be_saved(self):
        window = self.window
        material = next(c for c in window.palette_commands() if c.category == "Material" and "tarting" not in c.label)
        material.callback()
        conf = mock.Mock(untested_presets=("X",))
        errors = []
        with mock.patch.object(qt_gui.config, "save_settings", side_effect=OSError("disk full")), \
             mock.patch("sys.excepthook", lambda *error: errors.append(error)):
            window.tested_preset_check.click()
            self.assertIn("disk full", window.last_message)
            self.assertFalse(window.tested_preset_check.isChecked())
            window.favorite_preset_btn.click()
            self.assertFalse(window.favorite_preset_btn.isChecked())
            with mock.patch.object(window, "send_refusal", return_value=""), \
                 mock.patch.object(qt_gui.confirmation, "build_send_confirmation", return_value=conf), \
                 mock.patch.object(window, "confirm", side_effect=lambda *_a, on_checked, **_k: on_checked() or True), \
                 mock.patch.object(window, "start_send") as send:
                window.confirm_send()
            send.assert_called_once()
        self.assertEqual(errors, [])

    def test_a_plain_design_after_a_print_and_cut_file_does_not_use_its_marks(self):
        window = self.window
        exported = editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 40, 40),))
        matched = mock.Mock(rows=[dict(sheet=1, frontPage=1, svg="sheet-1.svg")], first_cut=0,
                            layout={"sheet": "Letter", "portrait": False})
        matched.mat_placement.return_value = "Load the print face-up."
        matched.artwork.return_value = exported.artwork("Cut")
        window.open_design()
        with mock.patch.object(qt_gui.bundle, "load", return_value=matched), \
             mock.patch.object(window, "measure_sheet"):
            self.assertTrue(window.open_exported_bundle(Path("project.zip"), exported))
        window.bundle_checked = True
        window.open_design()
        self.assertFalse(window.send_open)
        window.design.replace_document(editor_model.Project(150, 150))
        window.design.commit_shapes((editor_model.Shape("Rectangle", 40, 40),), (0,))
        window.send_from_design()
        self.assertIsNone(window.bundle)
        self.assertFalse(window.bundle_locked)
        self.assertFalse(window.job.registration)
        self.assertEqual((window.job.grid.sheet_w_mm, window.job.grid.sheet_h_mm), (150, 150))

    def test_a_running_job_keeps_its_artwork_when_an_edited_design_is_sent(self):
        window = self.window
        window.open_design()
        artwork, project = window.artwork, window.design.project
        window.active_job = plan = window.job
        window.design.commit_shapes((*project.shapes, editor_model.Shape("Rectangle", 40, 40)), ())
        window.send_from_design()
        self.assertTrue(window.send_open, "Cancel Cut is in Send")
        self.assertIs(window.artwork, artwork)
        self.assertIsNone(window.reviewed_design)
        window.release_job()
        self.assertIs(window.job, plan)
        window.send_from_design()
        self.assertIsNotNone(window.artwork)

    def test_a_test_depth_a_manual_blade_cannot_use_returns_to_manual(self):
        # The field and its slider once set each other without end here, and the window froze.
        window = self.window
        window.checking_status = False
        window.tool_picker.setCurrentIndex(window.tool_picker.findText("Ratchet blade"))
        self.assertTrue(window.tool_selection.manual_depth)
        window.open_material_guide()
        self.addCleanup(window.close_material_guide)
        field = window.guide_fields["A"]["depth"]
        real, calls = window.rebuild, []

        def counted():
            calls.append(1)
            if len(calls) > 10:   # break the loop, so a failure does not hang the suite
                field.blockSignals(True)
            real()

        with mock.patch.object(window, "rebuild", counted):
            for control in (field, field.slider):
                calls.clear()
                control.setValue(3)
                self.assertLess(len(calls), 5)
                self.assertEqual((field.value(), field.slider.value()), (-1, -1))

    def test_a_cut_file_too_large_to_save_opens_in_design_with_a_warning(self):
        window = self.window
        project = editor_model.Project(1200, 300, (editor_model.Shape("Rectangle", 40, 40),))
        self.assertTrue(editor_model.unsaveable(project))
        with mock.patch.object(window, "job_project", return_value=project):
            window.open_design(replace_design=True)
        design = window.design
        self.assertFalse(window.send_open)
        self.assertEqual(design.project, project)
        self.assertIn(editor_model.unsaveable(project), design.notice_label.text())
        self.assertFalse(design.notice_bar.isHidden())

    def test_a_skip_slot_that_is_not_a_plain_number_is_ignored(self):
        self.window.skip.setText("²")
        self.window.rebuild()
        self.assertIsNotNone(self.window.job)


def model_layer_of(project, shape):
    return editor_model.layer_of(project, shape)


def qt_design_meta_role():
    from cutline import qt_design
    return qt_design.OBJECT_META_ROLE


@unittest.skipIf(qt_gui is None, "Install PySide6 to run Qt frontend tests")
class TestQtIndicators(unittest.TestCase):
    """Ticked and unticked check boxes and radio buttons show a box or ring in every theme.

    In the first Dark theme a ticked box showed its tick and no box: Fusion
    outlined it a step darker than the charcoal panel. The edge must reach the
    3:1 a control's boundary needs against the panel it sits on."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def indicator_contrast(self, widget, element):
        """The strongest contrast with the panel along the indicator's outermost two
        pixels (its edge), and inside them (its tick or dot)."""
        from PySide6.QtWidgets import QStyle, QStyleOptionButton
        from cutline import appearance
        option = QStyleOptionButton()
        widget.initStyleOption(option)
        box = widget.style().subElementRect(element, option, widget)
        image = widget.grab().toImage()
        panel = image.pixelColor(widget.width() - 2, widget.height() - 2).name()
        depth = {(x, y): min(x - box.left(), box.right() - x, y - box.top(), box.bottom() - y)
                 for x in range(box.left(), box.right() + 1) for y in range(box.top(), box.bottom() + 1)}
        ring = [point for point, inside in depth.items() if inside < 2]
        middle = [point for point, inside in depth.items() if inside >= 3]
        self.assertGreater(len(ring), 20, "the indicator was found")

        def strongest(points):
            return max(appearance.contrast(image.pixelColor(x, y).name(), panel) for x, y in points)

        return strongest(ring), strongest(middle)

    def test_ticked_and_unticked_indicators_have_a_visible_edge_in_dark_and_light(self):
        from PySide6.QtWidgets import QCheckBox, QRadioButton, QStyle, QVBoxLayout, QWidget
        from cutline import qt_controls
        self.addCleanup(qt_controls.apply_theme, self.app, "System")
        for theme in ("Dark", "Light"):
            qt_controls.apply_theme(self.app, theme)
            panel = QWidget()
            self.addCleanup(panel.deleteLater)
            panel.setObjectName("workspace")   # as the app's workspaces are styled
            panel.setStyleSheet(qt_controls.workspace_style(self.app.palette()))
            column = QVBoxLayout(panel)
            buttons = []
            for kind, element in ((QCheckBox, QStyle.SubElement.SE_CheckBoxIndicator),
                                  (QRadioButton, QStyle.SubElement.SE_RadioButtonIndicator)):
                for ticked in (True, False):
                    button = kind("Option")
                    button.setAutoExclusive(False)
                    button.setChecked(ticked)
                    column.addWidget(button)
                    buttons.append((kind.__name__, ticked, button, element))
            panel.show()
            self.app.processEvents()
            for name, ticked, button, element in buttons:
                with self.subTest(theme=theme, kind=name, ticked=ticked):
                    edge, middle = self.indicator_contrast(button, element)
                    self.assertGreaterEqual(edge, 3.0, "the box or ring shows")
                    if ticked:
                        self.assertGreaterEqual(middle, 3.0, "the tick or dot shows")
                    else:
                        self.assertLess(middle, 3.0, "an unticked box is empty")
            panel.hide()


@unittest.skipIf(qt_gui is None, "Install PySide6 to run Qt frontend tests")
class TestQtDesignEditor(unittest.TestCase):
    """Drive the Qt design editor itself, offscreen."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # A step is never slow here, however busy the machine: a slow one waits for the handle to rest.
        steps = mock.patch.object(qt_controls.FormSlider, "SLOW", 1000)
        steps.start()
        self.addCleanup(steps.stop)
        delete_windows_after(self)

    def editor(self, project=None):
        from cutline import qt_design

        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = mock.patch.object(qt_gui.config, "CONFIG_DIR", Path(folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        delete_windows_after(self)
        project = project or editor_model.Project(279.4, 215.9, ())
        device = qt_gui.graphtec.device_by_name("Silhouette Cameo 4")
        design = qt_design.Design(project, device, lambda *_: None, lambda *_: None)

        def drop():   # a test that made two windows: the sweep may have taken this one already
            try:
                design.deleteLater()
            except RuntimeError:
                pass
        self.addCleanup(drop)
        return design

    def test_the_command_palette_opens_and_runs_its_commands(self):
        from cutline import qt_design

        called = []
        with mock.patch.multiple(qt_design.Design, **{
                name: (lambda _self, name=name: called.append(name))
                for name in ("new_project", "open_project", "import_art")}):
            design = self.editor()
            with mock.patch.object(qt_gui.QDialog, "exec"):
                dialog = design.open_command_palette()
            self.addCleanup(dialog.deleteLater)
            commands = {command.label: command.callback for command in design.palette_commands()}
            for label in ("New Design", "Open…", "Import…"):
                commands[label]()
        self.assertEqual(called, ["new_project", "open_project", "import_art"])
        shown = design.show_mat.isChecked()
        commands["Page Focus"]()
        self.assertIs(design.show_mat.isChecked(), not shown)
        commands["Page Focus"]()
        self.assertIs(design.show_mat.isChecked(), shown)

    def test_cut_edge_on_a_path_it_cannot_weld_leaves_the_editor_working(self):
        from cutline import importer
        from cutline.template import CutPath
        design = self.editor()
        line = editor_model.editable_import(importer.Imported(
            (CutPath(((10, 10), (40, 10)), closed=True, label="line"),), 100, 100, "test", "note", []))[0]
        design.commit_shapes(tuple(line), (0,))
        project = editor_model.with_layers(design.project)
        design.history.commit(replace(project, layers=tuple(replace(layer, cut_edge=True) for layer in project.layers)))
        design.refresh((0,))
        self.assertTrue(design.undo_action.isEnabled())
        self.assertIn("closed contours", design.status.text())

    def test_a_design_saves_opens_and_closes_when_open_recent_cannot_be_saved(self):
        design = self.editor()
        with TemporaryDirectory() as folder, \
             mock.patch.object(qt_gui.config, "save_settings", side_effect=OSError("disk full")):
            path = Path(folder) / "card.scc-template"
            design.commit_shapes((editor_model.Shape("Rectangle", 40, 40),), (0,))
            with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
                self.assertTrue(design.save())
                design.save_selection()
            self.assertEqual(design.saved, design.project)
            design.open_path(path)
            self.assertEqual(design.path, path)
            design.clear_recent()
            self.assertIn("disk full", design.notice_label.text())

    def test_a_command_run_while_typing_keeps_both_its_result_and_the_text(self):
        design = self.editor(editor_model.Project(200, 200))
        design.commit_shapes((editor_model.Shape("Rectangle", 40, 40),), (0,))
        design.begin_text(at=(50, 50))
        design.text_box.setPlainText("hi")
        design.duplicate_action.trigger()
        self.assertFalse(design.refuse_locked(), "the selection names objects that exist")
        design.finish_text()
        shapes = design.project.shapes
        self.assertEqual((len(shapes), sum(bool(shape.text) for shape in shapes)), (3, 1))

    def test_a_second_text_box_stays_open_when_the_first_loses_focus(self):
        design = self.editor(editor_model.Project(200, 200))
        design.show()
        design.activateWindow()
        QApplication.processEvents()
        design.begin_text(at=(50, 50))
        first = design.text_box
        design.begin_text(at=(90, 90))
        first.finished.emit()
        self.assertIsNotNone(design.text_box)
        self.assertIsNot(design.text_box, first)

    def test_an_unsaved_design_is_offered_a_file_name_from_its_whole_name(self):
        design = self.editor()
        for source, stem in ((".", "design"), ("A/B", "A-B"), ("C:A\\B", "C-A-B"), ("Card 2.5 in", "Card 2.5 in"),
                             ("cards.svg", "cards"), (None, "design")):
            design.source = source
            with mock.patch.object(QFileDialog, "getSaveFileName", return_value=("", "")) as chooser:
                self.assertFalse(design.save())
                design.export_studio3()
            names = [Path(call.args[2]).name for call in chooser.call_args_list]
            self.assertEqual(names[0], f"{stem}.scc-template")
            self.assertEqual(names[1:], [f"{stem}.studio3"] * len(names[1:]))

    def test_a_trace_area_is_dropped_with_the_image_it_was_drawn_on(self):
        with TemporaryDirectory() as folder:
            make_image(Path(folder) / "art.png")
            image = sticker_trace.place(Path(folder) / "art.png", 200, 200)
        design = self.editor(editor_model.Project(200, 200, (image, replace(image, x=100))))
        design.select((0,))
        design.canvas.trace_area = area = (0.1, 0.1, 0.5, 0.5)
        design.refresh_selection()
        self.assertEqual(design.canvas.trace_area, area, "the same image keeps it")
        design.select((1,))
        self.assertIsNone(design.canvas.trace_area)
        design.select((0,))
        design.canvas.trace_area = area
        design.replace_document(editor_model.Project(200, 200, (image,)))
        self.assertIsNone(design.canvas.trace_area)

    def test_delete_during_a_drag_ends_the_drag(self):
        design = self.editor(editor_model.Project(200, 200))
        design.show()
        design.commit_shapes((editor_model.Shape("Rectangle", 40, 40, 30, 30),
                              editor_model.Shape("Rectangle", 120, 120, 30, 30)), (1,))
        design.tool.setCurrentText("Select")
        QApplication.processEvents()
        view, left = design.canvas.viewport(), Qt.MouseButton.LeftButton

        def at(x, y):
            return design.canvas.mapFromScene(QPointF(x, y))

        QTest.mousePress(view, left, pos=at(135, 135))
        QTest.mouseMove(view, at(150, 140))
        QTest.mouseMove(view, at(155, 145))
        self.assertIsNotNone(design.canvas.draft)
        errors = []
        with mock.patch("sys.excepthook", lambda *error: errors.append(error)):
            design.delete()
            self.assertIsNone(design.canvas.draft)
            QTest.mouseMove(view, at(160, 150))
            QTest.mouseRelease(view, left, pos=at(160, 150))
        self.assertEqual(errors, [])
        self.assertEqual([shape.x for shape in design.project.shapes], [40])

    def test_a_click_passes_through_objects_on_a_hidden_layer(self):
        from PySide6.QtCore import QPointF

        under = editor_model.Shape("Rectangle", 20, 20, 60, 80, layer="Bottom")
        over = editor_model.Shape("Rectangle", 20, 20, 60, 80, layer="Top")
        design = self.editor()  # one editor: a second one's cleanup deletes the first
        picked = {}
        for hidden in (False, True):
            design.history = editor_model.History(editor_model.Project(
                279.4, 215.9, (under, over), layers=(editor_model.Layer("Top", visible=not hidden), editor_model.Layer("Bottom"))))
            picked[hidden] = design.canvas.shape_at(QPointF(50, 60))
            self.assertFalse(design.refuse_locked((1,)), "a hidden layer is not a locked one")
        self.assertEqual(picked, {False: 1, True: 0}, "the top object is picked only while its layer shows")
        design.history = editor_model.History(editor_model.Project(
            279.4, 215.9, (under, over), layers=(editor_model.Layer("Top", locked=True), editor_model.Layer("Bottom"))))
        self.assertTrue(design.refuse_locked((1,)), "a locked layer refuses edits to its objects")
        self.assertFalse(design.project.shapes[1].locked)

    def test_layers_panel_nests_objects_and_drags_them_between_layers(self):
        from PySide6.QtCore import Qt
        design = self.editor(editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 20, 20, 30, 30),
                                                                 editor_model.Shape("Ellipse", 80, 20, 30, 30))))

        def rows():
            return [design.objects.item(r).data(Qt.ItemDataRole.UserRole) for r in range(design.objects.count())]

        def row_of(kind, key):
            return next(design.objects.item(r) for r, entry in enumerate(rows()) if entry[:2] == (kind, key))

        self.assertEqual([entry[:2] for entry in rows()], [("layer", "Layer 1"), ("shape", 0), ("shape", 1)],
                         "every object sits in a layer, and Layer 1 is there from the start")
        self.assertEqual({model_layer_of(design.project, shape) for shape in design.project.shapes}, {"Layer 1"})
        design.new_layer_button.click()
        self.assertEqual({shape.layer for shape in design.project.shapes}, {"Layer 1"},
                         "a new layer writes the objects' layer out, so they stay on Layer 1")
        self.assertEqual(design.current_layer, "Layer 2", "a new layer goes on top and becomes the current one")
        self.assertEqual([entry[1] for entry in rows() if entry[0] == "layer"], ["Layer 2", "Layer 1"])

        design.select((1,))
        design.objects.layer_dropped.emit(row_of("layer", "Layer 2"))   # dropped on Layer 2's row
        ellipse = next(i for i, shape in enumerate(design.project.shapes) if shape.kind == "Ellipse")
        self.assertEqual(design.project.shapes[ellipse].layer, "Layer 2")
        self.assertEqual([entry[:2] for entry in rows()][:2], [("layer", "Layer 2"), ("shape", ellipse)])

        design.select((ellipse,))
        design.objects.reordered.emit(design.objects.count())   # dragged below the last object of Layer 1
        self.assertEqual({shape.layer for shape in design.project.shapes}, {"Layer 1"})

        layer_one = row_of("layer", "Layer 1")
        design.objects.clearSelection()
        layer_one.setSelected(True)
        design.objects.reordered.emit(0)   # Layer 1 dragged above Layer 2
        self.assertEqual([layer.name for layer in design.project.layers], ["Layer 1", "Layer 2"])

        design.activate_object_item(row_of("layer", "Layer 2"))   # a double-click
        self.assertFalse(design.layer_details.isHidden())
        self.assertEqual(design.layer_details.windowTitle(), "Layer Options: Layer 2")
        design.layer_details.hide()

    def test_a_drop_the_panel_handles_does_not_report_a_move(self):
        """The Layers panel rebuilds itself from the project on a drop. In InternalMove mode,
        QAbstractItemView.startDrag then removes the selected rows itself when the drop reports
        MoveAction (qabstractitemview.cpp, clearOrRemove), and the rebuilt panel has the dropped
        objects selected: they vanished until their layer was closed and opened again. A real drag
        can't run offscreen (its QDrag.exec returns at once), so this checks what startDrag reads."""
        from PySide6.QtCore import QPointF
        design = self.editor(editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 20, 20, 30, 30),
                                                                 editor_model.Shape("Ellipse", 80, 20, 30, 30))))
        design.new_layer_button.click()   # Layer 2 on top; both objects stay on Layer 1
        objects = design.objects

        def entries():
            return [objects.item(r).data(Qt.ItemDataRole.UserRole)[:2] for r in range(objects.count())]

        def ellipse():
            return next(i for i, shape in enumerate(design.project.shapes) if shape.kind == "Ellipse")

        def drop_ellipse_at(point):
            design.select((ellipse(),))
            event = mock.Mock()
            event.source.return_value = objects
            event.position.return_value = QPointF(point)
            objects.dropEvent(event)
            event.accept.assert_called()
            self.assertNotEqual(event.setDropAction.call_args.args[0], Qt.DropAction.MoveAction,
                                "a MoveAction makes startDrag delete the dropped rows from the rebuilt panel")

        drop_ellipse_at(objects.visualItemRect(objects.item(entries().index(("layer", "Layer 2")))).center())
        self.assertEqual(design.project.shapes[ellipse()].layer, "Layer 2", "dropped on Layer 2's row")
        last = objects.visualItemRect(objects.item(objects.count() - 1))
        drop_ellipse_at(QPoint(last.center().x(), last.bottom() - 1))   # between rows: below Layer 1's last object
        self.assertEqual(design.project.shapes[ellipse()].layer, "Layer 1", "dropped between rows of Layer 1")

    def test_layers_are_color_coded_and_their_objects_indent_under_them(self):
        from PySide6.QtCore import QRect
        from cutline.qt_design import OBJECT_META_ROLE, ObjectRowDelegate
        design = self.editor(editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 20, 20, 30, 30),)))
        layer_row, shape_row = design.objects.item(0), design.objects.item(1)
        self.assertEqual([row.data(OBJECT_META_ROLE)["color"] for row in (layer_row, shape_row)], ["#4f80ff"] * 2,
                         "Layer 1 is light blue, as in Illustrator, and so is the stripe on its objects' rows")
        rect = QRect(0, 0, 300, 28)
        layer_parts, shape_parts = (ObjectRowDelegate.hit_rects(rect, row.data(OBJECT_META_ROLE))
                                    for row in (layer_row, shape_row))
        self.assertEqual(layer_parts[1:3], shape_parts[1:3], "eye and lock keep their columns")
        self.assertGreater(shape_parts[3].left(), layer_parts[3].left(), "an object indents under its layer")

        design.activate_object_item(layer_row)   # Layer Options
        design.layer_color.setCurrentIndex(design.layer_color.findData("#ff6600"))
        self.assertEqual(design.project.layers[0].color, "#ff6600")
        self.assertEqual(design.objects.item(1).data(OBJECT_META_ROLE)["color"], "#ff6600")
        design.select((0,))
        self.assertEqual(editor_model.selection_color(design.project, design.selection()), "#ff6600")
        design.layer_details.hide()

    def test_layer_options_eye_and_delete_work_on_the_layer_not_its_objects(self):
        design = self.editor(editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 20, 20, 30, 30),
                                                                 editor_model.Shape("Ellipse", 80, 20, 30, 30))))
        design.open_layer_options("Layer 1")
        design.layer_material.setCurrentIndex(design.layer_material.findData("Cardstock"))
        use, value = design.layer_overrides["force"]
        use.setChecked(True)
        value.setValue(7)
        layer, = design.project.layers
        self.assertEqual((layer.material, layer.overrides), ("Cardstock", (("force", 7),)))
        self.assertEqual(design.objects.item(0).data(qt_design_meta_role()).get("tag"), "Cardstock · force 7")
        design.layer_cut_edge.setChecked(True)
        design.layer_pause.setChecked(True)
        self.assertEqual((design.project.layers[0].cut_edge, design.project.layers[0].pause_after), (True, True))
        self.assertEqual(design.objects.item(0).data(qt_design_meta_role()).get("tag"),
                         "Cardstock · force 7 · Cut Edge · pause after")
        self.assertTrue(all(path.label.startswith("Cut Edge") for path in design.project.artwork().paths),
                        "Cut Edge sends the outline of the layer's objects")
        design.layer_cut_edge.setChecked(False)
        design.layer_pause.setChecked(False)

        design.add_default_shape()
        self.assertEqual(design.project.shapes[-1].layer, "Layer 1", "a new object goes on the current layer")
        design.commit_shapes((replace(design.project.shapes[0], visible=False), *design.project.shapes[1:]), ())
        design.toggle_item_visibility(design.objects.item(0))   # the layer's eye
        self.assertFalse(design.project.layers[0].visible)
        self.assertEqual([shape.visible for shape in design.project.shapes], [False, True, True],
                         "hiding the layer leaves each object's own eye as it was")
        self.assertEqual(design.project.artwork().paths, (), "a hidden layer sends nothing")
        design.toggle_item_visibility(design.objects.item(0))
        self.assertEqual([shape.visible for shape in design.project.shapes], [False, True, True])
        design.toggle_item_lock(design.objects.item(0))
        self.assertTrue(design.refuse_locked((1,)), "a locked layer refuses edits to its objects")
        self.assertFalse(design.project.shapes[1].locked)
        design.toggle_item_lock(design.objects.item(0))

        design.layer_name.setText("Kiss")
        design.layer_name.editingFinished.emit()
        self.assertEqual({shape.layer for shape in design.project.shapes}, {"Kiss"})
        with mock.patch.object(design, "message") as message:
            design.delete_layer()
        self.assertIn("at least one layer", message.call_args.args[0])
        design.change_layers(design.new_layer)
        design.set_current_layer("Kiss")
        design.delete_layer()
        self.assertEqual(design.project.shapes, (), "deleting a layer deletes its objects, as Illustrator does")
        design.history.undo()
        design.refresh(())
        self.assertEqual(len(design.project.shapes), 3, "Undo brings them back")

    def test_deleting_a_layer_keeps_the_objects_selected_on_another(self):
        shapes = tuple(editor_model.Shape("Rectangle", 20 + 30 * i, 20, 20, 20, layer=name)
                       for i, name in enumerate(("A", "A", "B", "B")))
        design = self.editor(editor_model.Project(279.4, 215.9, shapes,
                                                  layers=(editor_model.Layer("A"), editor_model.Layer("B"))))
        design.select((2, 3))
        design.set_current_layer("A")
        design.delete_layer()
        self.assertEqual([shape.layer for shape in design.project.shapes], ["B", "B"])
        self.assertEqual(tuple(design.selection()), (0, 1))

    def test_a_layer_material_not_saved_here_is_shown_not_replaced(self):
        design = self.editor(editor_model.Project(
            279.4, 215.9, (editor_model.Shape("Rectangle", 20, 20, 30, 30, layer="Die"),),
            layers=(editor_model.Layer("Die", material="Lost material"),)))
        design.open_layer_options("Die")
        self.assertEqual(design.layer_material.currentText(), "Lost material (not saved here)")
        self.assertEqual(design.project.layers[0].material, "Lost material", "showing it must not change it")
        design.layer_details.hide()

    def test_export_studio3_writes_the_design(self):
        design = self.editor(editor_model.Project(279.4, 215.9, (editor_model.Shape("Ellipse", 20, 20, 40, 30),)))
        with TemporaryDirectory() as folder:
            target = Path(folder, "design.studio3")
            with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                design.export_studio3()
            self.assertEqual(len(qt_gui.importer.load(target).paths), 1)
            self.assertIn("Saved design.studio3", design.status.text())

    def test_export_studio3_refuses_an_object_off_the_page_before_asking_where(self):
        design = self.editor(editor_model.Project(279.4, 215.9, (editor_model.Shape("Ellipse", -20, 20, 40, 30),)))
        with mock.patch.object(QFileDialog, "getSaveFileName") as dialog:
            design.export_studio3()
        dialog.assert_not_called()
        self.assertIn("above or left of the page", design.status.text())

    def test_a_hidden_or_locked_layer_takes_no_objects_and_locks_arrange_and_group(self):
        layers = (editor_model.Layer("Kiss", visible=False), editor_model.Layer("Die", locked=True))
        design = self.editor(editor_model.Project(279.4, 215.9, (
            editor_model.Shape("Rectangle", 20, 20, 30, 30, layer="Die"),
            editor_model.Shape("Rectangle", 80, 20, 30, 30)), layers=layers))
        design.current_layer = "Kiss"
        design.add_shape(editor_model.Shape("Ellipse", 150, 20, 30, 30))
        self.assertEqual(design.project.shapes[-1].layer, "", "a new object does not vanish onto a hidden layer")
        self.assertIn("Kiss is hidden", design.status.text())
        design.select((1,))
        design.current_layer = "Die"
        design.move_selection_to_layer()
        self.assertEqual(design.project.shapes[1].layer, "", "nothing moves onto a locked layer")
        self.assertIn("Die is locked", design.status.text())
        before = design.project.shapes
        design.select((0,))
        self.assertEqual(tuple(design.selection()), (0,), "clicking an object on a locked layer still selects it")
        design.arrange("front")
        design.reorder(1)
        design.group()
        self.assertEqual(design.project.shapes, before, "a locked layer's objects keep their order and grouping")

    def test_properties_layer_picker_moves_the_selection_and_refuses_a_locked_layer(self):
        layers = (editor_model.Layer("Kiss"), editor_model.Layer("Open"), editor_model.Layer("Die", locked=True))
        design = self.editor(editor_model.Project(279.4, 215.9, (
            editor_model.Shape("Rectangle", 20, 20, 30, 30, layer="Kiss"),
            editor_model.Shape("Rectangle", 80, 20, 30, 30)), layers=layers))
        design.select((1,))
        self.assertEqual(design.object_layer.currentData(), "Kiss", "an object naming no layer is on the first")
        self.assertEqual(design.object_layer.findData(""), -1, "every object is on a layer: there is no 'No layer'")
        design.select((0,))
        self.assertEqual(design.object_layer.currentData(), "Kiss")
        self.assertIn("Kiss", design.objects.item(0).text(), "the Objects row names the layer")
        design.object_layer.setCurrentIndex(design.object_layer.findData("Open"))
        self.assertEqual(design.project.shapes[0].layer, "Open")
        design.select((0,))
        design.object_layer.setCurrentIndex(design.object_layer.findData("Die"))
        self.assertEqual(design.project.shapes[0].layer, "Open", "nothing goes onto a locked layer")
        self.assertIn("Die is locked", design.status.text())
        design.undo_action.trigger()
        self.assertEqual(design.project.shapes[0].layer, "Kiss", "the change is one undo step")

    def test_a_closed_design_leaves_no_widgets_behind(self):
        # Each Design once left a hidden Place Image button and the toolbox's "Select" label alive, unparented.
        from cutline import qt_design
        before = set(QApplication.topLevelWidgets())
        with TemporaryDirectory() as folder, mock.patch.object(qt_gui.config, "CONFIG_DIR", Path(folder)):
            design = qt_design.Design(editor_model.Project(279.4, 215.9, ()),
                                      qt_gui.graphtec.device_by_name("Silhouette Cameo 4"), lambda *_: None, lambda *_: None)
            design.deleteLater()
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        left = [f"{type(w).__name__} {getattr(w, 'text', str)()!r}" for w in QApplication.topLevelWidgets() if w not in before]
        self.assertEqual(left, [])

    def drag(self, canvas, start, end, modifiers=None):
        if modifiers is None:
            modifiers = Qt.KeyboardModifier.NoModifier
        start, end = canvas.mapFromScene(QPointF(*start)), canvas.mapFromScene(QPointF(*end))
        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(canvas.viewport(), end)
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, modifiers, end)

    def click(self, canvas, point):
        QTest.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas.mapFromScene(QPointF(*point)))

    def drop_on_canvas(self, design, paths):
        from PySide6.QtCore import QMimeData, QUrl
        from PySide6.QtGui import QDragEnterEvent, QDropEvent

        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        viewport = design.canvas.viewport()
        # Qt delivers a drop only to the widget that accepted the drag's entry.
        enter = QDragEnterEvent(viewport.rect().center(), Qt.DropAction.CopyAction, mime,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, enter)
        self.assertTrue(enter.isAccepted())
        event = QDropEvent(QPointF(viewport.rect().center()), Qt.DropAction.CopyAction, mime,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, event)
        self.app.processEvents()
        return event

    def test_guides_are_dragged_from_the_rulers_moved_and_dropped_back(self):
        design = self.editor(editor_model.Project(279.4, 215.9, ()))
        design.resize(1000, 700)
        design.show()
        design.rulers.setChecked(True)
        self.app.processEvents()
        canvas = design.canvas
        viewport = canvas.viewport()
        band = canvas.RULER_BAND
        page_point = canvas.mapFromScene(QPointF(100, 80))
        # From the top ruler, straight down onto the page: a horizontal guide.
        start = QPoint(page_point.x(), band // 2)
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(viewport, page_point)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=page_point)
        self.assertEqual(len(design.project.guides), 1)
        orient, position = design.project.guides[0]
        self.assertEqual(orient, "h")
        self.assertAlmostEqual(position, 80, delta=1)
        self.assertTrue(design.show_guides.isChecked())
        # Grab it on the page and drop it back on the ruler: removed.
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=page_point)
        QTest.mouseMove(viewport, start)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=start)
        self.assertEqual(design.project.guides, ())
        design.undo()
        self.assertEqual(len(design.project.guides), 1, "each guide change is one undo step")

    def test_open_recent_and_save_selection(self):
        shapes = (editor_model.Shape("Rectangle", 10, 10, 20, 20), editor_model.Shape("Ellipse", 50, 10, 20, 20))
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.select(())
        self.assertFalse(design.save_selection_action.isEnabled())
        with TemporaryDirectory() as folder:
            target = Path(folder, "part.scc-template")
            design.select((1,))
            with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                design.save_selection_action.trigger()
            saved = editor_model.load_project(target)
            self.assertEqual([shape.kind for shape in saved.shapes], ["Ellipse"])
            self.assertIsNone(design.path, "the open design keeps its own name")
            design.fill_recent_menu()
            items = [action for action in design.recent_menu.actions() if not action.isSeparator()]
            self.assertEqual(items[0].text(), "part.scc-template")
            self.assertEqual(items[-1].text(), "Clear Recent")
            items[0].trigger()
            self.assertEqual([shape.kind for shape in design.project.shapes], ["Ellipse"])
            items[-1].trigger()
            design.fill_recent_menu()
            self.assertEqual([a.text() for a in design.recent_menu.actions()], ["Clear Recent"])

    def test_separate_insets_replace_the_one_inset_in_page_setup(self):
        design = self.editor()
        design.register.setChecked(True)
        self.assertFalse(design.marks_form.isRowVisible(design.side_insets[0]))
        design.separate_insets.setChecked(True)
        self.assertFalse(design.marks_form.isRowVisible(design.inset))
        self.assertTrue(design.marks_form.isRowVisible(design.side_insets[0]))
        design.side_insets[2].setValue(12)
        self.assertEqual(design.project.registration.insets_mm, (10, 10, 12, 10))
        design.separate_insets.setChecked(False)
        self.assertIsNone(design.project.registration.insets_mm)

    def test_reveal_cutting_mat_lets_the_mat_show_through_the_paper(self):
        from PySide6.QtWidgets import QGraphicsRectItem
        design = self.editor(editor_model.Project(215.9, 279.4, (), mat="cameo-12x12"))
        design.show_mat.setChecked(True)
        self.assertIsNotNone(design.mat_bounds())

        def paper_alpha():
            design.canvas.redraw()
            rects = [item for item in design.canvas.scene().items() if isinstance(item, QGraphicsRectItem)
                     and item.rect().width() == 215.9 and item.rect().height() == 279.4
                     and item.brush().color().red() == 255]
            return rects[0].brush().color().alpha()

        self.assertEqual(paper_alpha(), 255)
        design.reveal_mat.setValue(60)
        self.assertEqual(paper_alpha(), round(255 * 0.4))

        # The number and the paper follow the handle before the mouse is let go.
        slider = design.reveal_mat.slider
        slider.setSliderDown(True)
        slider.setSliderPosition(20)
        QApplication.processEvents()
        self.assertEqual(design.reveal_mat.value(), 20)
        self.assertEqual(paper_alpha(), round(255 * 0.8))
        slider.setSliderDown(False)

    def test_orientation_turns_objects_with_the_page_only_when_ticked(self):
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape("Rectangle", 10, 20, 30, 40),))
        design = self.editor(project)
        design.orientation.setCurrentIndex(design.orientation.findData(False))
        self.assertEqual(design.project, replace(project, width=279.4, height=215.9))
        design.orientation.setCurrentIndex(design.orientation.findData(True))
        design.rotate_objects.setChecked(True)
        design.orientation.setCurrentIndex(design.orientation.findData(False))
        self.assertEqual(design.project, editor_model.rotate_page(project, True))
        design.orientation.setCurrentIndex(design.orientation.findData(True))
        self.assertEqual(design.project, project)

    def test_ticking_after_the_orientation_change_turns_objects_and_page_setup_remembers_until_reopened(self):
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape("Rectangle", 10, 20, 30, 40),))
        landscape = replace(project, width=279.4, height=215.9)
        design = self.editor(project)
        design.open_page_setup()
        design.orientation.setCurrentIndex(design.orientation.findData(False))
        self.assertEqual(design.project, landscape)
        design.rotate_objects.setChecked(True)
        self.assertEqual(design.project, editor_model.rotate_page(project, True))
        design.rotate_objects.setChecked(False)
        self.assertEqual(design.project, landscape)
        design.open_page_setup()  # raised again while open: it still remembers the portrait it opened with
        design.rotate_objects.setChecked(True)
        self.assertEqual(design.project, editor_model.rotate_page(project, True))
        design.rotate_objects.setChecked(False)
        design.dock.open("grid")  # another tab: Page Setup is off view
        self.assertNotIn("page", design.dock.shown())
        design.open_page_setup()  # opened again: the page as it is now is the one to turn from
        design.rotate_objects.setChecked(True)
        self.assertEqual(design.project, landscape)

    def test_a_refused_tick_leaves_the_box_unticked(self):
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape("Rectangle", 900, -990, 30, 40),))
        design = self.editor(project)
        design.open_page_setup()
        design.orientation.setCurrentIndex(design.orientation.findData(False))
        design.rotate_objects.setChecked(True)
        self.assertEqual(design.project, replace(project, width=279.4, height=215.9))
        self.assertFalse(design.rotate_objects.isChecked())

    def test_a_refused_untick_leaves_the_box_ticked(self):
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape("Rectangle", 10, 20, 30, 40),))
        design = self.editor(project)
        design.open_page_setup()
        design.orientation.setCurrentIndex(design.orientation.findData(False))
        design.rotate_objects.setChecked(True)
        moved = design.project.shapes[0]
        design.history.commit(replace(design.project, shapes=(replace(moved, y=1000),)))
        design.rotate_objects.setChecked(False)
        self.assertEqual(design.project.shapes[0].rotation, 90)
        self.assertTrue(design.rotate_objects.isChecked())

    def test_a_refused_turn_keeps_showing_the_page_orientation(self):
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape("Rectangle", 900, -990, 30, 40),))
        design = self.editor(project)
        design.rotate_objects.setChecked(True)
        design.orientation.setCurrentIndex(design.orientation.findData(False))
        self.assertEqual(design.project, project)
        self.assertEqual(design.orientation.currentData(), True)

    def test_library_saves_searches_inserts_and_recycles(self):
        from cutline import library
        shapes = (editor_model.Shape("Rectangle", 10, 10, 20, 20), editor_model.Shape("Ellipse", 50, 10, 20, 20))
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.select((1,))
        design.open_library()
        dialog = design.library_dialog
        self.assertIn("Library is empty", dialog.empty.text())
        self.assertTrue(dialog.save_button.isEnabled())
        def fill_save(dlg):
            dialog.save_name.setText("Round tag")
            dialog.save_tags.setText("gift, circle")
            return 1
        with mock.patch("PySide6.QtWidgets.QDialog.exec", fill_save):
            dialog.save_button.click()
        self.assertEqual(dialog.entries.count(), 1)
        self.assertTrue(dialog.entries.item(0).text().startswith("Round tag — User Designs · gift, circle"))
        dialog.search.setText("square")
        self.assertEqual(dialog.entries.count(), 0)
        self.assertIn("No designs match", dialog.empty.text())
        dialog.search.setText("round")
        dialog.entries.setCurrentRow(0)
        dialog.insert_button.click()
        self.assertEqual([s.kind for s in design.project.shapes], ["Rectangle", "Ellipse", "Ellipse"])
        self.assertEqual(design.selection(), (2,))
        dialog.entries.setCurrentRow(0)
        dialog.delete_button.click()
        self.assertEqual(dialog.entries.count(), 0)
        dialog.recycled.setChecked(True)
        self.assertEqual(dialog.entries.count(), 1)
        self.assertTrue(dialog.restore_button.isVisible() or not dialog.isVisible())
        dialog.entries.setCurrentRow(0)
        dialog.restore_button.click()
        dialog.recycled.setChecked(False)
        self.assertEqual([e.name for e in library.list_entries()], ["Round tag"])
        dialog.close()

    def test_basic_shapes_menu_places_each_shape(self):
        design = self.editor()
        objects = next(a.menu() for a in design.menu_bar.actions() if a.text() == "&Object")
        basic = next(a.menu() for a in objects.actions() if a.text() == "Basic Shapes")
        names = [a.text() for a in basic.actions()]
        self.assertIn("Heart", names)
        next(a for a in basic.actions() if a.text() == "Star").trigger()
        self.assertEqual(design.project.shapes[-1].name, "Star")
        self.assertEqual(design.selection(), (len(design.project.shapes) - 1,))

    def test_design_menus_offer_every_shared_command(self):
        from cutline.design_tools import SHARED_DESIGN_COMMANDS, menu_label
        design = self.editor()
        labels = set()

        def walk(menu):
            for action in menu.actions():
                if action.menu():
                    walk(action.menu())
                elif not action.isSeparator():
                    labels.add(menu_label(action.text()))

        for action in design.menu_bar.actions():
            walk(action.menu())
        self.assertEqual(SHARED_DESIGN_COMMANDS - labels, set(), "GTK has these and Qt does not")

    def test_the_selection_box_picks_up_what_it_touches_straight_lines_too(self):
        # QRectF.contains() is False for a box of no width or height, so a dragged selection box left every
        # straight horizontal or vertical line behind: a DXF of loose lines could not be picked up at all.
        # And the box picks up what it TOUCHES, VectorCraft's rule: it used to need each object whole.
        design = self.editor(editor_model.Project(279.4, 215.9, (
            editor_model.Shape("Rectangle", 20, 20, 30, 30), editor_model.Shape("Line", 70, 35, 30, 0),
            editor_model.Shape("Line", 115, 20, 0, 30), editor_model.Shape("Rectangle", 150, 20, 30, 30))))
        design.resize(900, 640)
        design.show()
        self.app.processEvents()
        self.drag(design.canvas, (10, 10), (130, 60))
        self.assertEqual(sorted(design.selection()), [0, 1, 2],
                         "the box holds the rectangle and both lines; the far rectangle is outside it")
        design.select(())
        self.drag(design.canvas, (60, 10), (130, 60))
        self.assertEqual(sorted(design.selection()), [1, 2], "two lines alone are picked up too")
        design.select(())
        self.drag(design.canvas, (10, 10), (85, 60))
        self.assertEqual(sorted(design.selection()), [0, 1], "a line the box only crosses is picked up too")
        design.select(())
        self.drag(design.canvas, (10, 10), (25, 25))
        self.assertEqual(sorted(design.selection()), [0], "and so is a shape whose corner is all the box reaches")
        design.select((0,))
        self.drag(design.canvas, (55, 70), (140, 90))
        self.assertEqual(sorted(design.selection()), [], "a box that touches nothing selects nothing")

        # A locked object and one on a locked layer are passed over, or one crossed edge of a locked
        # background would make the whole selection immovable. A click still selects one.
        locked = self.editor(editor_model.Project(279.4, 215.9, (
            editor_model.Shape("Rectangle", 20, 20, 30, 30),
            editor_model.Shape("Rectangle", 60, 20, 30, 30, locked=True),
            editor_model.Shape("Rectangle", 100, 20, 30, 30, layer="Back")),
            layers=(editor_model.Layer("Art"), editor_model.Layer("Back", locked=True))))
        locked.resize(900, 640)
        locked.show()
        self.app.processEvents()
        locked.select(())
        self.drag(locked.canvas, (10, 10), (140, 60))
        self.assertEqual(sorted(locked.selection()), [0])
        self.click(locked.canvas, (75, 35))
        self.assertEqual(sorted(locked.selection()), [1], "a click still selects a locked object")

    def test_a_drawing_of_several_objects_imports_as_one_group(self):
        own = editor_model.group_selection((editor_model.Shape("Rectangle", 120, 20, 30, 30),
                                            editor_model.Shape("Rectangle", 160, 20, 30, 30)), (0, 1))
        design = self.editor(editor_model.Project(279.4, 215.9, own))
        with TemporaryDirectory() as folder:
            dxf, svg = Path(folder, "lines.dxf"), Path(folder, "one.svg")
            dxf.write_text(TWO_LINE_DXF)
            svg.write_text(DROP_SVG)
            design.import_art_path(dxf)
            self.assertEqual(sorted(design.selection()), [2, 3], "the import is selected")
            design.import_art_path(svg)
        shapes = design.project.shapes
        self.assertEqual(len(shapes), 5, design.notice_label.text())
        self.assertEqual([shape.group for shape in shapes[:2]], [1, 1], "the design's own group is untouched")
        self.assertEqual([shape.group for shape in shapes[2:4]], [2, 2], "the DXF's two lines arrive as one group")
        self.assertIsNone(shapes[4].group, "a drawing of one object needs no group")
        design.select((2,))
        design.group(release=True)
        self.assertEqual([shape.group for shape in design.project.shapes[2:4]], [None, None], "Ungroup releases it")

    def test_center_on_page_is_in_both_align_menus_and_centers_what_is_selected(self):
        from PySide6.QtWidgets import QMenu
        shapes = (editor_model.Shape("Rectangle", 10, 10, 20, 10), editor_model.Shape("Rectangle", 50, 30, 10, 10),
                  editor_model.Shape("Ellipse", 150, 150, 10, 10))
        design = self.editor(editor_model.Project(200, 100, shapes))
        actions = [action for menu in design.findChildren(QMenu) for action in menu.actions()
                   if action.text() == "Center on Page"]
        self.assertEqual(len(actions), 2, "Object > Align and the toolbar's Align menu")
        for action in actions:
            design.select((0,))
            action.trigger()
            box = editor_model.bounds(design.project.shapes[:1])
            self.assertAlmostEqual(box.x + box.w / 2, 100, msg="one object alone can be centered")
            self.assertAlmostEqual(box.y + box.h / 2, 50)
            self.assertEqual(design.project.shapes[1:], shapes[1:], "nothing else moves")
            design.undo()
            self.assertEqual(design.project.shapes, shapes, "one undo step")
        design.select((0, 1))
        actions[0].trigger()
        box = editor_model.bounds(design.project.shapes[:2])
        self.assertAlmostEqual(box.x + box.w / 2, 100, msg="several are centered as one block")
        self.assertAlmostEqual(box.y + box.h / 2, 50)
        self.assertEqual(design.project.shapes[1].x - design.project.shapes[0].x, 40)
        design.undo()
        design.select(())
        self.assertFalse(actions[0].isEnabled())
        locked = (replace(shapes[0], locked=True), *shapes[1:])
        design.commit_shapes(locked, (0,))
        actions[0].trigger()
        self.assertEqual(design.project.shapes, locked, "a locked object stays where it is")
        self.assertIn("Unlock", design.status.text())

    def test_one_object_aligns_to_the_page_and_align_to_chooses_what_several_meet(self):
        shapes = (editor_model.Shape("Rectangle", 30, 40, 20, 10), editor_model.Shape("Rectangle", 90, 70, 10, 30))
        design = self.editor(editor_model.Project(200, 100, shapes))
        design.resize(1100, 700)
        design.show()
        self.app.processEvents()
        left, space = design.alignment_buttons["Align Left"], design.alignment_buttons["Space Horizontally"]
        self.assertEqual(sorted(action.text() for action in design.align_to_actions),
                         ["Align to Page", "Align to Page", "Align to Selection", "Align to Selection"],
                         "Object > Align and the toolbar's Align menu")
        design.select(())
        self.assertFalse(left.isEnabled())
        self.assertIn("Select an object to align", left.toolTip())

        design.select((0,))
        self.assertEqual(design.align_to, "Selection")
        self.assertEqual(design.align_to_choice.currentData(), "Page", "one object alone aligns to the page")
        self.assertEqual([action.data() for action in design.align_to_actions if action.isChecked()], ["Page", "Page"])
        self.assertTrue(design.align_button.isVisibleTo(design), "the toolbar offers Align for one object")
        self.assertIn("align", design.dock.shown(), "and so does the Arrange section")
        self.assertTrue(left.isEnabled())
        self.assertFalse(space.isEnabled())
        self.assertIn("Select three objects to space", space.toolTip(),
                      "what Align To's own choice needs: a second object ends aligning to the page")
        left.click()
        self.assertEqual(design.project.shapes[0].x, 0, "the page's left edge")
        self.assertEqual(design.project.shapes[1], shapes[1])
        design.undo()
        self.assertEqual(design.project.shapes, shapes, "one undo step")
        design.alignment_buttons["Center Vertically"].click()
        self.assertEqual(design.project.shapes[0].y, 45)
        design.undo()

        design.select((0, 1))
        self.assertEqual(design.align_to_choice.currentData(), "Selection")
        self.assertIn("Select three objects to space", space.toolTip())
        left.click()
        self.assertEqual([shape.x for shape in design.project.shapes], [30, 30], "they meet each other")
        design.undo()
        next(action for action in design.align_to_actions if action.data() == "Page").trigger()
        self.assertEqual(design.align_to, "Page")
        self.assertEqual(design.align_to_choice.currentData(), "Page")
        self.assertTrue(space.isEnabled(), "two are enough between the page's edges")
        left.click()
        self.assertEqual([shape.x for shape in design.project.shapes], [0, 0], "each meets the page")
        design.undo()
        space.click()
        self.assertEqual([shape.x for shape in design.project.shapes], [0, 190])
        design.undo()
        design.align_to_choice.setCurrentIndex(design.align_to_choice.findData("Selection"))
        self.assertEqual(design.align_to, "Selection")
        self.assertEqual([action.data() for action in design.align_to_actions if action.isChecked()],
                         ["Selection", "Selection"])
        design.select((1,))
        self.assertEqual((design.align_to, design.align_to_choice.currentData()), ("Selection", "Page"),
                         "what one object shows is not what is chosen")
        design.select((0, 1))
        self.assertEqual(design.align_to_choice.currentData(), "Selection")

    def test_a_turned_object_turns_about_the_point_x_and_y_show(self):
        # One control (review of b2e5722, M2): the cell picked on the Reference point grid is the point X
        # and Y show AND the point rotation turns about, for a turned object too. Its box turns with it
        # (VectorCraft), so Top left is the object's own corner, not a corner of the upright box round it.
        turned = replace(editor_model.Shape("Rectangle", 20, 30, 40, 20), rotation=45)
        design = self.editor(editor_model.Project(200, 100, (turned,)))
        design.resize(1100, 700)
        design.show()
        self.app.processEvents()
        design.select((0,))
        design.origin_grid.buttons[(0.0, 0.0)].click()
        corner = editor_model.reference_point(design.project.shapes, (0,), editor_model.REFERENCE_POINTS.index("Top left"))
        upright = editor_model.bounds(design.project.shapes)
        self.assertGreater(abs(corner[0] - upright.x), 5, "the two readings differ for this object")
        for shown, center, expected in zip((design.fields["x"].value(), design.fields["y"].value()),
                                           design.canvas.rotation_center, corner):
            self.assertAlmostEqual(shown, expected, delta=0.01)
            self.assertAlmostEqual(center, expected)

    def test_x_and_y_are_the_reference_point_and_a_typed_size_keeps_it_in_place(self):
        names = editor_model.REFERENCE_POINTS
        shapes = (editor_model.Shape("Rectangle", 30, 40, 20, 10), editor_model.Shape("Rectangle", 90, 70, 10, 30))
        design = self.editor(editor_model.Project(200, 100, shapes))
        design.resize(1100, 700)
        design.show()
        self.app.processEvents()
        fields = design.fields

        def typed(field, value):
            fields[field].setValue(value)
            return design.project.shapes

        # The Transform panel's Reference point grid, which already chose what rotations turn about,
        # is the one control: there is no second grid.
        grid = design.origin_grid
        self.assertEqual((design.reference, grid._active), (names.index("Center"), (0.5, 0.5)))
        self.assertEqual(len(design.findChildren(type(grid))), 1)
        design.select((0,))
        self.assertEqual((fields["x"].value(), fields["y"].value()), (40, 45), "the middle of the box")
        grid.buttons[(0.0, 0.0)].click()
        self.assertEqual(design.reference, names.index("Top left"))
        self.assertEqual((fields["x"].value(), fields["y"].value()), (30, 40))
        self.assertEqual(design.project.shapes, shapes, "choosing a point moves nothing")
        self.assertEqual(len(design.history.past), 0)
        self.assertEqual(design.context_fields["x"].value(), 30, "the toolbar's fields follow")
        self.assertEqual(design.canvas.rotation_center, (30, 40), "and rotations turn about it, as before")
        grid.buttons[(1.0, 0.5)].click()
        self.assertEqual((design.reference, fields["x"].value(), fields["y"].value()), (names.index("Right"), 50, 45))

        design.set_reference(names.index("Center"))
        self.assertEqual(grid._active, (0.5, 0.5), "the grid shows a point chosen elsewhere")
        self.assertTrue(grid.buttons[(0.5, 0.5)].isChecked())
        self.assertEqual(design.canvas.rotation_center, (50, 45), "which leaves the center of rotation alone")
        self.assertEqual((typed("x", 0)[0].x, typed("y", 0)[0].y), (-10, -5), "X 0, Y 0 puts the middle on the corner")
        design.undo()
        design.undo()
        self.assertEqual(design.project.shapes, shapes, "one undo step a value")
        wide = typed("width", 40)[0]
        self.assertEqual((wide.x, wide.width, wide.y), (20, 40, 40), "from the middle it grows both ways")
        self.assertEqual(fields["x"].value(), 40, "and X does not change")
        design.undo()
        design.set_reference(names.index("Right"))
        self.assertEqual(typed("width", 40)[0].x, 10, "from the right edge it grows to the left")
        design.undo()
        design.set_reference(names.index("Bottom"))
        self.assertEqual(typed("height", 30)[0].y, 20, "from the bottom edge it grows upward")
        design.undo()
        design.set_reference(names.index("Top left"))
        turned = typed("rotation", 90)[0]
        corner = editor_model.reference_point((turned,), (0,), 0)
        self.assertAlmostEqual(corner[0], 30, msg="a typed angle turns the object about the chosen point")
        self.assertAlmostEqual(corner[1], 40)
        design.undo()

        design.set_reference(names.index("Center"))
        design.select((0, 1))
        self.assertEqual((fields["x"].value(), fields["y"].value()), (65, 70), "several: the box round them all")
        self.assertEqual([shape.x for shape in typed("x", 100)], [65, 125])
        design.undo()
        design.set_reference(names.index("Bottom right"))
        typed("width", 140)
        box = editor_model.bounds(design.project.shapes)
        self.assertAlmostEqual(box.w, 140)
        self.assertAlmostEqual(box.x + box.w, 100, msg="the bottom right corner stays")
        self.assertAlmostEqual(box.y + box.h, 100)

    def test_a_pdf_imports_into_design_at_true_size(self):
        try:
            import cairo  # noqa: F401
            from cutline import importer
            importer._poppler_document(Path("missing.pdf"))
        except ImportError:
            self.skipTest("pycairo is needed")
        except ValueError as error:
            if "Install" in str(error):
                self.skipTest(str(error))
        design = self.editor()
        with TemporaryDirectory() as folder:
            design.import_art_path(cairo_pdf(Path(folder, "art.pdf")))
        shape, = design.project.shapes
        box = editor_model.bounds((shape,))
        self.assertAlmostEqual(box.x, 10, delta=0.01)
        self.assertAlmostEqual(box.w, 30, delta=0.01)

    def test_image_effects_panel_adjusts_a_placed_image(self):
        design = self.editor(editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 10, 10, 20, 20),)))
        design.select((0,))
        self.assertFalse(design.effect_fields["brightness"].isEnabled())
        with TemporaryDirectory() as folder:
            image = Path(folder, "sticker.png")
            make_image(image)
            design.place_image_path(image)
        design.effect_fields["brightness"].setValue(40)
        design.effect_fields["hue"].setValue(-90)
        self.assertEqual(design.project.shapes[1].sticker.effects, (40, 0, 0, -90))
        self.assertTrue(design.effects_reset.isEnabled())
        design.select((0,))
        self.assertEqual(design.effect_fields["brightness"].value(), 0, "the fields follow the selection")
        self.assertEqual(design.project.shapes[1].sticker.effects, (40, 0, 0, -90))
        design.select((1,))
        self.assertEqual(design.effect_fields["brightness"].value(), 40)
        design.effects_reset.click()
        self.assertEqual(design.project.shapes[1].sticker.effects, (0, 0, 0, 0))

    def test_dragging_an_image_effect_slider_shows_each_value_and_is_one_undo_step(self):
        design = self.editor(editor_model.Project(279.4, 215.9, ()))
        with TemporaryDirectory() as folder:
            image = Path(folder, "sticker.png")
            make_image(image)
            design.place_image_path(image)
        before = design.project
        steps = len(design.history.past)
        slider = design.effect_fields["brightness"].slider
        slider.setSliderDown(True)
        for value in (10, 25, 40):
            slider.setSliderPosition(value)
            QApplication.processEvents()
            self.assertEqual(design.effect_fields["brightness"].value(), value)
            self.assertEqual(design.project.shapes[0].sticker.effects[0], value, "the image follows the handle")
        slider.setSliderDown(False)
        self.assertEqual(design.project.shapes[0].sticker.effects[0], 40)
        self.assertEqual(len(design.history.past), steps + 1, "one drag, one undo step")
        design.undo()
        self.assertEqual(design.project, before)
        # A drag that ends where it began leaves nothing to undo.
        slider.setSliderDown(True)
        slider.setSliderPosition(30)
        QApplication.processEvents()
        slider.setSliderPosition(0)
        slider.setSliderDown(False)
        self.assertEqual(design.project, before)
        self.assertEqual(len(design.history.past), steps)
        # Two drags are two steps.
        for value in (15, 35):
            slider.setSliderDown(True)
            slider.setSliderPosition(value)
            slider.setSliderDown(False)
        self.assertEqual(len(design.history.past), steps + 2)
        # Another edit while the handle is held stays its own step, and is not merged away.
        slider.setSliderDown(True)
        design.add_default_shape()
        design.select((0,))
        edited = len(design.history.past)
        for value in (45, 55, 65):
            slider.setSliderPosition(value)
            QApplication.processEvents()
        slider.setSliderDown(False)
        self.assertEqual(len(design.history.past), edited + 1)
        design.undo()
        self.assertEqual([len(design.project.shapes), design.project.shapes[0].sticker.effects[0]], [2, 35])

    def test_a_slider_whose_steps_are_slow_waits_for_the_handle_to_rest(self):
        from PySide6.QtWidgets import QWidget
        seen = []
        host = QWidget()
        field = qt_controls.Form(host).number("Value", 0, 0, 100, 1, 0, lambda: seen.append(field.value()), slider=True)
        slider = field.slider
        slider.setSliderDown(True)
        for value in (10, 20):
            slider.setSliderPosition(value)
            QApplication.processEvents()
        self.assertEqual(seen, [10, 20])
        slider.slow = True
        for value in (30, 40):
            slider.setSliderPosition(value)
            QApplication.processEvents()
        self.assertEqual(seen, [10, 20])
        QTest.qWait(3 * slider.REST_MS)
        self.assertEqual(seen, [10, 20, 40])
        slider.slow = True
        slider.setSliderPosition(50)
        slider.setSliderDown(False)
        self.assertEqual(seen, [10, 20, 40, 50], "letting go applies the last value at once, and only once")
        slider.setValue(60)
        self.assertEqual(seen[-1], 60)

    def test_an_effect_drag_that_outlives_its_selection_leaves_the_first_image_as_dragged(self):
        design = self.editor(editor_model.Project(279.4, 215.9, ()))
        with TemporaryDirectory() as folder:
            for name in ("one.png", "two.png"):
                make_image(Path(folder, name))
                design.place_image_path(Path(folder, name))
        design.select((0,))
        slider = design.effect_fields["brightness"].slider
        slider.setSliderDown(True)
        slider.setSliderPosition(30)
        QApplication.processEvents()
        self.assertEqual(design.project.shapes[0].sticker.effects[0], 30)
        design.select((1,))            # the selection moves while the handle is still held
        slider.setSliderPosition(50)
        slider.setSliderDown(False)
        self.assertEqual(design.project.shapes[0].sticker.effects[0], 30, "the first image keeps its drag")
        self.assertEqual(design.project.shapes[1].sticker.effects[0], 50)

    def test_shadow_is_set_shown_and_cleared_from_line_and_fill(self):
        from PySide6.QtWidgets import QGraphicsPathItem
        design = self.editor(editor_model.Project(279.4, 215.9, (
            editor_model.Shape("Rectangle", 10, 10, 20, 20, fill="#22aa66"),)))
        design.select((0,))
        self.assertFalse(design.shadow_check.isChecked())
        self.assertFalse(design.shadow_form.isRowVisible(design.shadow_x), "settings hide while Shadow is off")
        design.shadow_check.setChecked(True)
        self.assertEqual(design.project.shapes[0].shadow, editor_model.SHADOW_DEFAULT)
        self.assertTrue(design.shadow_form.isRowVisible(design.shadow_x))
        design.shadow_x.setValue(4)
        design.shadow_opacity.setValue(30)
        self.assertEqual(design.project.shapes[0].shadow, (4.0, 1.5, "#000000", 30))
        shadows = [item for item in design.canvas.scene().items()
                   if isinstance(item, QGraphicsPathItem) and abs(item.opacity() - 0.3) < 1e-6]
        self.assertEqual(len(shadows), 1, "the shadow is drawn under the shape")
        self.assertAlmostEqual(shadows[0].path().boundingRect().x(), 14, delta=0.01)
        design.shadow_check.setChecked(False)
        self.assertEqual(design.project.shapes[0].shadow, ())
        self.assertFalse(design.shadow_form.isRowVisible(design.shadow_opacity))

    def test_a_sketch_fill_is_set_drawn_and_cleared(self):
        design = self.editor(editor_model.Project(279.4, 215.9, (
            editor_model.Shape("Rectangle", 10, 10, 20, 20), editor_model.Shape("Line", 60, 10, 20, 20))))
        design.select((1,))
        self.assertFalse(design.sketch_check.isEnabled(), "a line has no inside")
        design.select((0,))
        self.assertFalse(design.sketch_form.isRowVisible(design.sketch_spacing), "settings hide while it is off")
        plain = len(design.canvas.scene().items())
        design.sketch_check.setChecked(True)
        self.assertEqual(design.project.shapes[0].sketch, (2.0, 45, False, True))
        self.assertTrue(design.sketch_form.isRowVisible(design.sketch_spacing))
        self.assertEqual(len(design.canvas.scene().items()), plain + 1, "the lines are drawn")
        design.sketch_spacing.setValue(4)
        design.sketch_angle.setValue(0)
        design.sketch_pattern.setCurrentIndex(design.sketch_pattern.findData("crosshatch"))
        design.sketch_outline.setChecked(False)
        self.assertEqual(design.project.shapes[0].sketch, (4, 0, True, False))
        self.assertEqual(len(design.project.artwork().paths), 11)
        design.select((0, 1))
        self.assertTrue(design.sketch_check.isChecked(), "the line does not hide the rectangle's sketch")
        design.undo()
        self.assertEqual(design.project.shapes[0].sketch, (4, 0, True, True))
        design.select((0,))
        design.sketch_check.setChecked(False)
        self.assertEqual(design.project.shapes[0].sketch, ())
        self.assertFalse(design.sketch_form.isRowVisible(design.sketch_outline.parentWidget()))

    def test_a_stipple_fill_is_set_drawn_and_kept_apart(self):
        design = self.editor(editor_model.Project(279.4, 215.9, (editor_model.Shape("Ellipse", 10, 10, 40, 40),)))
        design.select((0,))
        plain = len(design.canvas.scene().items())
        design.sketch_check.setChecked(True)
        design.sketch_pattern.setCurrentIndex(design.sketch_pattern.findData("stipple"))
        self.assertEqual(design.project.shapes[0].sketch, ("stipple", 20, 0.8, True))
        rows = {name: design.sketch_form.isRowVisible(getattr(design, name))
                for name in ("sketch_spacing", "sketch_angle", "stipple_density", "stipple_size")}
        self.assertEqual(rows, {"sketch_spacing": False, "sketch_angle": False, "stipple_density": True,
                                "stipple_size": True})
        self.assertEqual(len(design.canvas.scene().items()), plain + 1, "the dots are drawn")
        design.stipple_density.setValue(10)
        self.assertEqual(design.project.shapes[0].sketch, ("stipple", 10, 0.8, True))
        design.stipple_size.setValue(9)
        self.assertEqual(design.project.shapes[0].sketch, ("stipple", 10, 0.8, True), "dots that overlap are refused")
        self.assertEqual(design.stipple_size.value(), 0.8)
        self.assertIn("too large", design.notice_label.text())
        design.sketch_pattern.setCurrentIndex(design.sketch_pattern.findData("spiral"))
        self.assertEqual(design.project.shapes[0].sketch, ("spiral", 2, 0, True))
        self.assertTrue(design.sketch_form.isRowVisible(design.sketch_spacing))
        self.assertFalse(design.sketch_form.isRowVisible(design.sketch_angle), "a spiral has no angle")
        design.sketch_pattern.setCurrentIndex(design.sketch_pattern.findData("waves"))
        design.sketch_angle.setValue(30)
        self.assertEqual(design.project.shapes[0].sketch, ("waves", 2, 30, True))
        design.sketch_pattern.setCurrentIndex(design.sketch_pattern.findData("lines"))
        self.assertEqual(design.project.shapes[0].sketch, (2.0, 30, False, True))

    def test_a_sketch_edge_is_set_drawn_and_kept_apart(self):
        design = self.editor(editor_model.Project(279.4, 215.9, (
            editor_model.Shape("Rectangle", 10, 10, 40, 40), editor_model.Shape("Line", 100, 10, 40, 20))))
        design.select((0,))
        self.assertFalse(design.edge_form.isRowVisible(design.edge_pattern), "settings hide while it is off")
        design.edge_check.setChecked(True)
        self.assertEqual(design.project.shapes[0].edge, ("sketch", 2, 0.4))
        design.edge_strokes.setValue(3)
        self.assertEqual(design.project.shapes[0].edge, ("sketch", 3, 0.4))
        rows = [design.edge_form.isRowVisible(field) for field in (design.edge_strokes, design.edge_wander,
                                                                   design.edge_spacing, design.edge_size)]
        self.assertEqual(rows, [True, True, False, False])
        design.sketch_check.setChecked(True)
        self.assertFalse(design.sketch_form.isRowVisible(design.sketch_outline.parentWidget()),
                         "the edge replaces the outline either way")
        design.edge_pattern.setCurrentIndex(design.edge_pattern.findData("dots"))
        self.assertEqual(design.project.shapes[0].edge, ("dots", 2, 0.8))
        design.edge_size.setValue(5)
        self.assertEqual(design.project.shapes[0].edge, ("dots", 2, 0.8), "dots that overlap are refused")
        self.assertEqual(design.edge_size.value(), 0.8)
        design.select((1,))
        self.assertFalse(design.edge_check.isChecked())
        design.edge_check.setChecked(True)
        self.assertEqual(design.project.shapes[1].edge[0], "sketch", "an open line takes an edge")
        drawn = len(design.canvas.scene().items())
        with mock.patch.object(editor_model, "sketch_lines", return_value=()):
            design.canvas.redraw()      # as while an edge is too dense
        self.assertEqual(len(design.canvas.scene().items()), drawn, "the outline is drawn in its place")
        design.edge_check.setChecked(False)
        self.assertEqual(design.project.shapes[1].edge, ())

    def test_a_sketch_fill_with_too_many_lines_is_not_applied(self):
        from cutline import sketch
        design = self.editor(editor_model.Project(279.4, 215.9, (editor_model.Shape("Ellipse", 10, 10, 90, 90),)))
        design.select((0,))
        design.sketch_check.setChecked(True)
        with mock.patch.object(sketch, "MAX_WORK", 20_000):
            design.sketch_spacing.setValue(0.2)
            self.assertEqual(design.project.shapes[0].sketch[0], 2)
            self.assertEqual(design.sketch_spacing.value(), 2, "the field shows the spacing in use")
            self.assertIn("Increase its line spacing", design.notice_label.text())
        with mock.patch.object(sketch, "MAX_WORK", 100):
            design.fields["width"].setValue(280)
            self.assertIn("Increase its line spacing", design.status.text(), "resized past the limit: the reason, no crash")

    def test_gradient_and_pattern_fills_from_line_and_fill(self):
        design = self.editor(editor_model.Project(279.4, 215.9, (
            editor_model.Shape("Rectangle", 10, 10, 40, 20, fill="#000000"),)))
        design.select((0,))
        self.assertFalse(design.fill_form.isRowVisible(design.gradient_angle))
        design.fill_kind.setCurrentIndex(design.fill_kind.findData("gradient"))
        self.assertEqual(design.project.shapes[0].gradient, ("#ffffff", 0))
        self.assertTrue(design.fill_form.isRowVisible(design.gradient_angle))
        design.gradient_angle.setValue(90)
        self.assertEqual(design.project.shapes[0].gradient, ("#ffffff", 90))
        with TemporaryDirectory() as folder:
            image = Path(folder, "tile.png")
            make_image(image)
            with mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(image), "")):
                design.fill_kind.setCurrentIndex(design.fill_kind.findData("pattern"))
        shape = design.project.shapes[0]
        self.assertEqual((shape.gradient, shape.pattern[1]), ((), 20))
        design.pattern_width.setValue(10)
        self.assertEqual(design.project.shapes[0].pattern[1], 10)
        design.fill_kind.setCurrentIndex(design.fill_kind.findData("color"))
        self.assertEqual((design.project.shapes[0].gradient, design.project.shapes[0].pattern), ((), ()))

    def test_trace_controls_follow_a_placed_image(self):
        design = self.editor(editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 10, 10, 20, 20),)))
        design.select((0,))
        trace = (*design.trace_styles.values(), design.trace_area_button, design.trace_threshold,
                 design.trace_high_pass, design.trace_smoothing, design.trace_preview)
        self.assertFalse(any(widget.isEnabled() for widget in trace))
        # Until an image is selected each panel is one line.
        for hint, body in ((design.trace_hint, design.trace_body), (design.effects_hint, design.effects_body)):
            self.assertFalse(hint.isHidden())
            self.assertTrue(body.isHidden())
        with TemporaryDirectory() as folder:
            image = Path(folder, "sticker.png")
            make_image(image)
            design.place_image_path(image)
        self.assertEqual(design.selection(), (1,))
        self.assertTrue(all(widget.isEnabled() for widget in trace))
        for hint, body in ((design.trace_hint, design.trace_body), (design.effects_hint, design.effects_body)):
            self.assertTrue(hint.isHidden())
            self.assertFalse(body.isHidden())

    def test_files_dropped_on_the_canvas_are_imported_placed_or_skipped(self):
        design = self.editor()
        self.assertTrue(design.canvas.acceptDrops())
        with TemporaryDirectory() as folder:
            svg, image, note = Path(folder, "art.svg"), Path(folder, "sticker.png"), Path(folder, "notes.txt")
            svg.write_text(DROP_SVG)
            make_image(image)
            note.write_text("not artwork")
            event = self.drop_on_canvas(design, [svg, image, note])
        self.assertTrue(event.isAccepted())
        kinds = [shape.kind for shape in design.project.shapes]
        self.assertEqual(len(kinds), 2)
        self.assertEqual(kinds[-1], "Sticker")
        self.assertIsNotNone(design.project.shapes[-1].sticker)
        self.assertIn("notes.txt", design.notice_label.text())

    def test_a_project_dropped_alone_opens_and_one_mixed_with_artwork_is_refused(self):
        design = self.editor()
        with TemporaryDirectory() as folder:
            project = Path(folder, "saved.scc-template")
            editor_model.save_project(project, editor_model.Project(200, 150, (editor_model.Shape("Ellipse", 10, 10, 20, 20),)))
            svg = Path(folder, "art.svg")
            svg.write_text(DROP_SVG)
            self.drop_on_canvas(design, [project, svg])
            self.assertEqual(design.project.shapes, ())
            self.assertIn("on its own", design.notice_label.text())
            self.drop_on_canvas(design, [project])
        self.assertEqual((design.project.width, design.project.height), (200, 150))
        self.assertEqual([shape.kind for shape in design.project.shapes], ["Ellipse"])

    def test_workspace_context_geometry_visibility_and_order_keep_project_history(self):
        # Row 0 of the panel is the layer the objects sit in, as in Illustrator's Layers panel.
        shapes = (editor_model.Shape("Rectangle", 20, 20, 25, 15),
                  editor_model.Shape("Ellipse", 70, 35, 20, 10))
        design = self.editor(editor_model.Project(216, 279, shapes))
        design.resize(720, 520)
        design.show()
        self.app.processEvents()
        self.assertGreater(design.context_fields["x"].lineEdit().width(), 10)
        design.set_reference(editor_model.REFERENCE_POINTS.index("Top left"))   # X is the left edge for this test
        design.context_fields["x"].setValue(28)
        self.assertEqual(design.project.shapes[0].x, 28)
        self.assertEqual(design.fields["x"].value(), 28)
        design.objects.item(1).setCheckState(Qt.CheckState.Unchecked)
        self.assertFalse(design.project.shapes[0].visible)
        self.assertEqual(len(design.project.artwork().paths), 1)
        design.reorder_objects(3)
        self.assertEqual([shape.kind for shape in design.project.shapes], ["Ellipse", "Rectangle"])
        design.undo()
        self.assertEqual([shape.kind for shape in design.project.shapes], ["Rectangle", "Ellipse"])
        # Properties and Objects have no collapse toggles: a split handle
        # sets their heights, and the canvas always keeps its own.
        self.assertFalse(hasattr(design.dock, "disclosure"))
        self.assertFalse(hasattr(design, "objects_disclosure"))
        self.assertEqual(design.sidebar_holder.height(), design.panes.height())

    def test_one_object_has_a_selection_toolbar_shown_as_buttons_or_as_its_menu(self):
        # One object has a selection toolbar now (Align), so the toolbar is on view while a design opens.
        # This is NOT the regression test for AdaptiveCommands.settle(): it passes without it (review of
        # b2e5722, M4). test_design_ribbon_fits_and_preserves_selection_during_resize is, and fails there.
        from PySide6.QtGui import QFont

        design = self.editor()
        design.setFont(QFont(design.font().family(), 14))
        design.replace_document(editor_model.Project(216, 279, (
            editor_model.Shape("Rectangle", 20, 20, 20, 10), editor_model.Shape("Ellipse", 80, 40, 20, 15))),
            source="A long file name " * 20 + ".scc-template")
        design.resize(1280, 800)
        design.show()
        self.app.processEvents()
        adaptive = design.adaptive_selection
        self.assertEqual(design.selection(), (0,), "a design opens with its first object selected")
        self.assertTrue(adaptive.isVisibleTo(design))
        self.assertNotEqual(adaptive.inline.isVisible(), adaptive.overflow.isVisible(), "one or the other")
        design.select((0, 1))
        self.app.processEvents()
        self.assertNotEqual(adaptive.inline.isVisible(), adaptive.overflow.isVisible(), "one or the other")

    def test_design_ribbon_fits_and_preserves_selection_during_resize(self):
        # Also the regression test for AdaptiveCommands.settle(): without it the menu button Qt went on
        # showing beside the buttons never takes the focus, and the hasFocus() assertion below fails.
        from PySide6.QtGui import QFont

        shapes = (editor_model.Shape("Rectangle", 20, 20, 20, 10, group=1),
                  editor_model.Shape("Rectangle", 50, 30, 20, 10, group=1),
                  editor_model.Shape("Ellipse", 80, 40, 20, 15))
        design = self.editor()
        design.setFont(QFont(design.font().family(), 14))
        title = "A long file name " * 20 + ".scc-template"
        design.replace_document(editor_model.Project(216, 279, shapes), source=title)
        design.resize(1280, 800)
        design.show()
        design.select((0, 1, 2))
        self.app.processEvents()
        self.assertTrue(design.group_ribbon_button.isVisible())
        design.group_ribbon_button.setFocus()
        design.resize(720, 520)
        self.app.processEvents()
        self.assertEqual(design.width(), 720)
        self.assertTrue(design.adaptive_selection.inline.isVisible() or design.adaptive_selection.overflow.isVisible())
        if design.adaptive_selection.overflow.isVisible():
            self.assertTrue(design.adaptive_selection.overflow.hasFocus())
        self.assertEqual(design.document_title.accessibleName(), title)
        self.assertTrue(design.import_button.isVisible() and design.new_button.isVisible())
        design.dock.top.select("layers")
        self.app.processEvents()
        self.assertTrue(design.objects.isVisible() and design.add_shape_button.isVisible())
        self.assertEqual(design.objects.horizontalScrollBar().maximum(), 0)
        self.assertEqual(design.dock.pages.horizontalScrollBar().maximum(), 0)
        self.assertGreaterEqual(design.canvas.width(), 340)
        self.assertEqual(design.selection(), (0, 1, 2))
        design.tool.setCurrentText("Point Edit")
        self.app.processEvents()
        # Inline when they fit (the hint now lives in the status bar), else in the overflow menu.
        self.assertTrue(design.adaptive_points.inline.isVisible() or design.adaptive_points.overflow.isVisible())

    def test_design_inspector_switches_between_named_panels(self):
        shapes = (editor_model.Shape("Rectangle", 20, 20, 60, 40),
                  editor_model.Shape("Ellipse", 100, 30, 40, 40),
                  editor_model.Shape("Rounded rectangle", 40, 90, 30, 30, radius=4))
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.resize(1100, 720)
        design.show()
        design.select(())
        self.app.processEvents()
        dock = design.dock
        self.assertEqual(list(dock.panels), ["line", "text", "effects", "align", "page", "grid", "transform",
                                             "replicate", "modify", "offset", "warp", "rhinestone", "emboss", "trace", "nesting"])
        # Nothing selected: Properties says so; the first panel tab, Page Setup, is on view below.
        self.assertEqual(dock.shown(), ["page"])
        self.assertTrue(dock.empty.isVisibleTo(design))
        self.assertEqual(dock.top.tab_text("properties"), "Properties")
        self.assertEqual(dock.top.current_key(), "properties")
        dock.top.select("layers")
        self.assertTrue(design.objects.isVisibleTo(design), "Layers is the tab beside Properties")
        self.assertFalse(dock.pages.isVisibleTo(design))
        dock.top.select("properties")
        # Sections follow the selection, all visible together.
        design.select((0,))
        self.assertEqual(dock.shown(), ["line", "align", "page"], "one object has Arrange too: it aligns to the page")
        self.assertFalse(dock.empty.isVisibleTo(design))
        design.select((0, 1))
        self.assertEqual(dock.shown(), ["line", "align", "page"])
        # A panel's command selects its tab and leaves Properties alone.
        dock.open("replicate")
        self.assertEqual(dock.bottom.current_key(), "replicate")
        self.assertEqual(dock.shown(), ["line", "align", "replicate"])
        self.assertEqual(dock.current_title(), "Replicate")
        # One Replicate method at a time.
        design.replicate_method.setCurrentIndex(design.replicate_method.findData("grid"))
        self.assertTrue(design.replicate_bodies["grid"].isVisibleTo(dock.tab("replicate")))
        self.assertFalse(design.replicate_bodies["preset"].isVisibleTo(dock.tab("replicate")))
        dock.open("page")
        self.assertEqual(dock.shown(), ["line", "align", "page"])

        # Controls follow the selection by enabling, not by moving.
        design.select(())
        self.assertFalse(design.action.isEnabled())
        self.assertFalse(design.fields["x"].isEnabled())
        design.select((2,))
        self.assertTrue(design.action.isEnabled())
        self.assertTrue(design.fields["radius"].isEnabled())
        self.assertTrue(design.alignment_buttons["Align Left"].isEnabled(), "one object aligns to the page")
        design.select((0,))
        self.assertFalse(design.fields["radius"].isEnabled(), "only rounded rectangles have a radius")

        # Several objects edit as one box instead of showing stale values.
        design.select((0, 1))
        self.assertTrue(design.alignment_buttons["Align Left"].isEnabled())
        self.assertEqual([design.fields[key].value() for key in ("x", "y", "width", "height")], [80, 45, 120, 50],
                         "X and Y are the middle of the box round both")
        design.set_reference(editor_model.REFERENCE_POINTS.index("Top left"))
        self.assertEqual([design.fields[key].value() for key in ("x", "y", "width", "height")], [20, 20, 120, 50])
        self.assertFalse(design.fields["rotation"].isEnabled())
        design.fields["x"].setValue(30)
        self.assertEqual([shape.x for shape in design.project.shapes[:2]], [30, 110])
        design.fields["width"].setValue(240)
        scaled = design.project.shapes[:2]
        self.assertEqual((scaled[0].x, scaled[0].y), (30, 20))
        self.assertAlmostEqual(scaled[0].width, 120)
        self.assertAlmostEqual(scaled[1].height, 80)
        self.assertEqual(design.project.shapes[2], shapes[2])

        # The page's mark geometry shows only while registration is on.
        dock.open("page")
        design.register.setChecked(False)
        self.assertFalse(design.inset.isVisibleTo(design))
        design.register.setChecked(True)
        self.assertTrue(design.inset.isVisibleTo(design))

    def design_menu_actions(self, design):
        """Every QAction in Design's menus by its plain label, submenus included."""
        found = {}

        def walk(menu):
            for action in menu.actions():
                if action.menu() is not None:
                    walk(action.menu())
                elif action.text():
                    found[design_tools.menu_label(action.text())] = action
        for top in design.menu_bar.actions():
            if top.menu() is not None:
                walk(top.menu())
        return found

    def test_every_panel_is_a_tab_or_a_section_and_its_command_selects_it(self):
        from tests import menu_inventory

        design = self.editor(editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 20, 20, 60, 40),)))
        design.resize(1100, 720)
        design.show()
        dock = design.dock
        titles = [dock._titles[key] for key in dock.panels]
        self.assertEqual(menu_inventory.missing(titles, menu_inventory.PANELS["qt"]), [])
        # Properties | Layers on top; every former window is a tab in the strip below, in order.
        self.assertEqual(dock.top.keys, ["properties", "layers"])
        self.assertEqual(dock.bottom.keys, ["page", "grid", "transform", "replicate", "modify", "offset",
                                            "warp", "rhinestone", "emboss", "trace", "nesting"])
        for key in dock.bottom.keys:
            self.assertEqual(dock.bottom.bar.tabToolTip(dock.bottom.keys.index(key)), dock._titles[key])
        actions = self.design_menu_actions(design)
        for label, key in {**menu_inventory.PANEL_COMMANDS["qt"], "Warp": "warp",
                           "Rhinestones": "rhinestone", "Emboss": "emboss"}.items():
            with self.subTest(command=label):
                dock.open("page" if key != "page" else "grid")
                dock.top.select("layers")
                actions[label].trigger()
                self.app.processEvents()
                self.assertIn(key, dock.shown())
                if dock.is_tab(key):
                    self.assertEqual(dock.bottom.current_key(), key)
                    self.assertTrue(dock.tab(key).isVisibleTo(design))
                else:
                    self.assertEqual(dock.top.current_key(), "properties", "a section's command shows Properties")
                    self.assertTrue(dock.panels[key].isVisibleTo(design))
        # The page command, from the File menu, selects the tab even with the dock hidden.
        design.toggle_panels()
        self.assertFalse(design.sidebar.isVisible())
        self.design_menu_actions(design)["Page Setup"].trigger()
        self.assertTrue(design.sidebar.isVisible())
        self.assertEqual(dock.bottom.current_key(), "page")

    def test_the_toolbar_button_beside_import_starts_a_new_design_and_page_setup_stays_in_the_file_menu(self):
        design = self.editor()
        design.resize(1100, 720)
        design.show()
        button = design.new_button
        self.assertIs(button.parentWidget(), design.tools_bar)
        row = [child for child in design.tools_bar.findChildren(qt_controls.DesignIconButton)
               if child.parentWidget() is design.tools_bar]
        # Where each button is drawn, not the order they were made in: that order survives a misplaced button.
        self.app.processEvents()
        order = [widget.mapTo(design.tools_bar, QPoint()).x()
                 for widget in (design.save_button, design.import_button, button, design.undo_button)]
        self.assertEqual(order, sorted(set(order)), "with the document actions: after Save and Import, before Undo")
        self.assertEqual(button.accessibleName(), "New Design")
        self.assertEqual(button.toolTip(), "New Design (Ctrl+N)\nStart a blank design.")
        self.assertTrue(button.isEnabled(), "always enabled, selection or not")
        self.assertEqual(design.selection(), ())
        self.assertEqual(design_tools.COMMAND_ICONS["new"].strokes, icons.ICONS["new"].strokes)
        self.assertEqual(button.tool, design_tools.COMMAND_ICONS["new"])
        # It does what File > New does: the New Document dialog chooses the page.
        self.assertIsNone(getattr(design, "new_document_dialog", None))
        button.click()
        self.app.processEvents()
        self.assertTrue(design.new_document_dialog.isVisible())
        design.new_document_dialog.reject()
        self.assertIs(button.defaultAction(), self.design_menu_actions(design)["New"], "File > New's own action")
        # No toolbar button is left that looks like a new page and opens Page Setup instead.
        self.assertFalse(hasattr(design, "page_setup_button"))
        self.assertFalse([child for child in row if "Page Setup" in child.toolTip()])
        # Page Setup is still a command: File > Page Setup… selects its tab.
        design.dock.open("grid")
        self.assertNotEqual(design.dock.bottom.current_key(), "page")
        self.design_menu_actions(design)["Page Setup"].trigger()
        self.app.processEvents()
        self.assertEqual(design.dock.bottom.current_key(), "page")
        self.assertTrue(design.dock.panels["page"].isVisibleTo(design))
        self.assertIn("page", design.dock.shown())

    def test_a_section_collapses_from_its_header_and_the_session_remembers(self):
        self.addCleanup(qt_controls.SECTION_STATE.clear)
        qt_controls.SECTION_STATE.clear()
        design = self.editor()
        design.resize(1100, 720)
        design.show()
        design.dock.open("page")
        self.app.processEvents()
        page = design.dock.panels["page"]
        section = page.sections["Registration marks"]
        self.assertEqual(section.header.text(), "Registration marks")
        self.assertTrue(section.is_expanded())
        self.assertTrue(design.register.isVisibleTo(design))
        self.assertTrue(page.sections["Media"].is_expanded())
        section.header.click()
        self.assertFalse(section.is_expanded())
        self.assertFalse(section.body.isVisibleTo(page), "the header hides the section's controls")
        self.assertFalse(design.register.isVisibleTo(design))
        self.assertTrue(design.media.isVisibleTo(design), "other sections stay open")
        self.assertEqual(qt_controls.SECTION_STATE[("Page Setup", "Registration marks")], False)
        # Another window in this session starts with the section as it was left.
        later = self.editor()
        self.assertFalse(later.dock.panels["page"].sections["Registration marks"].is_expanded())
        self.assertTrue(later.dock.panels["page"].sections["Media"].is_expanded())
        later.dock.panels["page"].sections["Registration marks"].header.click()
        self.assertTrue(later.dock.panels["page"].sections["Registration marks"].is_expanded())
        self.assertEqual(qt_controls.SECTION_STATE[("Page Setup", "Registration marks")], True)
        # Properties' own sections collapse the same way.
        design.select(())
        design.commit_shapes((editor_model.Shape("Rectangle", 20, 20, 40, 30),), (0,))
        self.app.processEvents()
        cut = design.dock._sections["line"].section
        self.assertTrue(design.action.isVisibleTo(design))
        cut.header.click()
        self.assertFalse(design.action.isVisibleTo(design))
        design.dock.open("line")
        self.assertTrue(cut.is_expanded(), "a section's command opens it")

    def test_the_dock_tabs_fit_the_minimum_window_by_scrolling(self):
        design = self.editor()
        design.show()
        design.resize(720, 520)
        self.app.processEvents()
        self.assertEqual(design.size().toTuple(), (720, 520))
        self.assertLessEqual(design.minimumSizeHint().width(), 720)
        self.assertLessEqual(design.minimumSizeHint().height(), 520)
        bar = design.dock.bottom.bar
        self.assertLessEqual(bar.width(), design.sidebar.width())
        tabs = sum(bar.tabRect(index).width() for index in range(bar.count()))
        self.assertGreater(tabs, bar.width(), "the strip holds more than fits")
        self.assertLess(bar.minimumSizeHint().width(), 260, "the strip asks for less than the dock: the rest scrolls")
        self.assertLess(bar.minimumSizeHint().width(), tabs)
        for index in range(bar.count()):
            self.assertEqual(bar.tabRect(index).width(), bar.tabSizeHint(index).width(), "no tab is squeezed")
        self.assertEqual(bar.tabText(bar.count() - 1), "Nest")
        design.dock.open("nesting")
        self.app.processEvents()
        last = bar.tabRect(bar.count() - 1)
        self.assertTrue(0 <= last.left() and last.right() <= bar.width(), "the strip scrolls to the selected tab")
        self.assertGreaterEqual(design.canvas.width(), 240)

    def test_the_dock_tabs_mark_the_selected_tab_in_both_themes(self):
        self.addCleanup(qt_controls.apply_theme, self.app, "System")
        for theme in ("Dark", "Light"):
            qt_controls.apply_theme(self.app, theme)
            design = self.editor()
            design.resize(1100, 720)
            design.show()
            design.dock.open("transform")
            self.app.processEvents()
            with self.subTest(theme=theme):
                bar = design.dock.bottom.bar
                strip, selected, marker, text, dim = (color.name() for color in bar.colors())
                self.assertGreaterEqual(appearance.contrast(marker, strip), 3.0, "the marker against the strip")
                self.assertGreaterEqual(appearance.contrast(marker, selected), 3.0, "the marker against its tab")
                self.assertGreaterEqual(appearance.contrast(text, selected), 4.5, "the selected tab's text")
                self.assertGreaterEqual(appearance.contrast(dim, strip), 4.5, "the other tabs' text")
                # The painter draws them: the marker runs under the selected tab and only there.
                image = bar.grab().toImage()
                rect = bar.tabRect(bar.currentIndex())
                under = QColor(image.pixel(rect.center().x(), rect.bottom() - 1)).name()
                self.assertEqual(under, marker)
                other = bar.tabRect(0 if bar.currentIndex() else 1)
                self.assertEqual(QColor(image.pixel(other.center().x(), other.bottom() - 1)).name(), strip)
                self.assertEqual(QColor(image.pixel(rect.center().x(), rect.top() + 2)).name(), selected)

    def test_new_document_presets_create_the_page_they_name(self):
        from cutline import new_document

        design = self.editor(editor_model.Project(100, 100, ()))
        design.resize(1100, 720)
        design.show()
        dialog = design.new_project()
        self.assertTrue(dialog.isVisible())
        self.assertIs(dialog, design.new_document_dialog)
        self.assertEqual([dialog.tabs.tabText(i) for i in range(dialog.tabs.count())],
                         ["Recent", "Cut Mats", "Paper and Card", "Print and Cut"])
        self.assertEqual(dialog.lists["Recent"].count(), 0, "nothing created yet")
        self.assertEqual(dialog.current_preset().key, "sheet:Letter", "Letter is the first choice")
        # Every card makes the page it names: size, mat and marks.
        for group in ("Cut Mats", "Paper and Card", "Print and Cut"):
            cards = dialog.lists[group]
            for row in range(cards.count()):
                preset = cards.preset(cards.item(row))
                with self.subTest(preset=preset.name):
                    self.assertTrue(dialog.select(preset.key))
                    self.assertEqual(dialog.current_group(), group)
                    self.assertEqual((dialog.width.value(), dialog.height.value()), (preset.width, preset.height))
                    project = dialog.project()
                    self.assertEqual((project.width, project.height, project.mat), (preset.width, preset.height, preset.mat))
                    self.assertEqual(project.registration is not None, preset.registration)
                    self.assertEqual(project.shapes, ())
        self.assertEqual(dialog.lists["Cut Mats"].count(), len(qt_gui.graphtec.MATS))
        # A mat preset: the mat's own size and the mat itself.
        dialog.select("mat:cameo-12x12")
        self.assertEqual(dialog.mat.currentData(), "cameo-12x12")
        self.assertEqual(dialog.project().width, 304.8)
        # Edited details still make a page, in the unit chosen, turned as asked.
        dialog.select("sheet:A4")
        dialog.units.setCurrentIndex(dialog.units.findData("in"))
        self.assertAlmostEqual(dialog.width.value(), 210 / 25.4, places=2)
        # The box shows inches to two places; the page stays the sheet named, to the millimetre.
        self.assertEqual((dialog.project().width, dialog.project().height), (210, 297))
        dialog.units.setCurrentIndex(dialog.units.findData("mm"))
        self.assertEqual((dialog.width.value(), dialog.height.value()), (210, 297), "mm, in, mm: still A4")
        dialog.units.setCurrentIndex(dialog.units.findData("in"))
        dialog.orientation.setCurrentIndex(dialog.orientation.findData(False))
        self.assertAlmostEqual(dialog.width.value(), 297 / 25.4, places=2)
        self.assertEqual((dialog.project().width, dialog.project().height), (297, 210), "turned in inches")
        dialog.units.setCurrentIndex(dialog.units.findData("mm"))
        dialog.width.setValue(300)
        dialog.height.setValue(150)
        dialog.name.setText("Banner")
        dialog.name.textEdited.emit("Banner")
        dialog.registration.setChecked(True)
        self.assertEqual(dialog.orientation.currentData(), False)
        self.assertTrue(dialog.create_button.isEnabled())
        dialog.width.setValue(0.5)
        self.assertFalse(dialog.create_button.isEnabled(), "out of Page Setup's range")
        dialog.width.setValue(300)
        # Keys: arrows move between cards, Enter creates; a double-click creates too.
        dialog.select("sheet:Letter")
        cards = dialog.lists["Paper and Card"]
        QTest.keyClick(cards, Qt.Key.Key_Right)
        self.assertEqual(dialog.current_preset().key, "sheet:A4")
        QTest.keyClick(cards, Qt.Key.Key_Left)
        self.assertEqual(dialog.current_preset().key, "sheet:Letter")
        dialog.width.setValue(300)
        dialog.height.setValue(150)
        dialog.name.setText("Banner")
        dialog.name.textEdited.emit("Banner")
        dialog.registration.setChecked(True)
        made = []
        dialog.created.connect(made.append)
        cards.itemDoubleClicked.emit(cards.currentItem())
        self.assertEqual(len(made), 1)
        self.assertFalse(dialog.isVisible(), "Create closes the dialog")
        self.assertEqual((design.project.width, design.project.height), (300, 150))
        self.assertIsNotNone(design.project.registration)
        self.assertEqual(design.project.shapes, ())
        self.assertEqual(design.source, "Banner")
        self.assertEqual(design.document_title.text(), "Banner")
        # Recent remembers it, newest first, and the next dialog opens on it.
        self.assertEqual([(page.name, page.width, page.height, page.registration) for page in new_document.recent_pages()],
                         [("Banner", 300, 150, True)])
        again = design.new_project()
        self.assertEqual(again.current_group(), "Recent")
        self.assertEqual(again.current_preset().name, "Banner")
        self.assertEqual(again.project().width, 300)
        again.select("mat:portrait-8x12")
        again.create()
        recent = new_document.recent_pages()
        self.assertEqual([page.name for page in recent], ["Portrait 8 × 12 in", "Banner"])
        self.assertEqual(design.project.mat, "portrait-8x12")
        # The same page again moves to the top rather than repeating.
        third = design.new_project()
        third.select("recent:1")
        third.create()
        self.assertEqual([page.name for page in new_document.recent_pages()], ["Banner", "Portrait 8 × 12 in"])
        # A changed design keeps its tab, and the new page opens in another.
        design.add_default_shape()
        changed = design.project
        fourth = design.new_project()
        fourth.select("sheet:A4")
        fourth.name.setText("Kept")
        fourth.name.textEdited.emit("Kept")
        with mock.patch.object(qt_gui.QMessageBox, "question") as asked:
            fourth.create()
        asked.assert_not_called()
        self.assertFalse(fourth.isVisible())
        self.assertIn(changed, [document.history.current for document in design.designs])
        self.assertEqual((design.project.width, design.project.height, design.source), (210, 297, "Kept"))

    def test_new_document_card_layouts_make_the_marks_their_sheets_print(self):
        from cutline import layout_presets, new_document

        design = self.editor(editor_model.Project(100, 100, ()))
        dialog = design.new_project()
        layouts = {**layout_presets.CARD_LAYOUTS, **layout_presets.BUILTIN}
        # Card Maker's borderless portrait sheet has its marks at 3.5 mm; the MTG Cameo sheets have their own arms.
        printed = {"default": (10, 8.0264), "default-portrait": (3.5, None), "mtg-cameo-letter": (10, 8.0264),
                   "mtg-cameo-a4": (10, 9.398)}
        for key, (inset, arm) in printed.items():
            with self.subTest(key):
                self.assertTrue(dialog.select(f"cards:{key}"))
                marks = job.build(**layouts[key].options()).marks   # what Send prints for the layout
                project = dialog.project()
                self.assertEqual(project.registration.on_page(project.width, project.height), marks)
                self.assertEqual(project.registration.inset_mm, inset)
                if arm is not None:
                    self.assertEqual(project.registration.length_mm, arm)
                self.assertIn(f"{inset:g} mm inset", dialog.summary.text(), "the details say which marks")
        # Without marks there are none; a sheet that is not a card layout keeps Page Setup's defaults.
        dialog.registration.setChecked(False)
        self.assertIsNone(dialog.project().registration)
        dialog.select("print:Letter:portrait")
        self.assertEqual(dialog.project().registration.inset_mm, 10)
        # Created, the page has the layout's marks, and so does the page made again from Recent.
        dialog.select("cards:default-portrait")
        made = dialog.project().registration
        dialog.create()
        self.assertEqual(design.project.registration, made)
        again = design.new_project()
        self.assertEqual(again.current_preset().key, "recent:0")
        self.assertEqual(again.project().registration, made)
        self.assertEqual([page.layout for page in new_document.recent_pages()], ["default-portrait"])

    def test_new_document_starts_on_the_designs_mat(self):
        from cutline import qt_new_document

        design = self.editor(editor_model.Project(100, 100, ()))
        dialog = qt_new_document.NewDocumentDialog(design, unit="mm", mat="cameo-12x12")
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.mat.currentData(), "cameo-12x12")
        self.assertEqual(dialog.project().mat, "cameo-12x12")

    def tile_poster(self):
        return self.editor(editor_model.Project(500, 400, (
            editor_model.Shape("Rectangle", 20, 20, 440, 350, fill="#cfe3f5"),
            editor_model.Shape("Ellipse", 60, 60, 200, 150))))

    def test_tile_design_previews_and_exports_every_sheet(self):
        from cutline import bundle, qt_design

        design = self.tile_poster()
        design.export_tasks.run = lambda work, done: done(work(), None)
        design.on_exported = mock.Mock(return_value=True)
        dialog = design.open_tiles()
        self.assertTrue(dialog.registration.isChecked(), "a design that prints starts with marks")
        count = len(dialog.plan.sheets)
        self.assertEqual(dialog.show_sheet.count(), count + 1)
        whole = dialog.preview.grab().toImage()
        dialog.show_sheet.setCurrentIndex(2)
        self.assertNotEqual(dialog.preview.grab().toImage(), whole)
        with TemporaryDirectory() as folder:
            target = Path(folder, "poster.zip")
            with mock.patch.object(qt_design.QFileDialog, "getSaveFileName", return_value=("", "")):
                dialog.export_button.click()
            self.assertTrue(dialog.isVisible(), "canceling returns to the window")
            with mock.patch.object(qt_design.QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                dialog.export_button.click()
            self.assertEqual(len(bundle.load(target).rows), count)
        design.on_exported.assert_called_once_with(target, design.project, design.document)
        self.assertIn(f"{count} sheets", design.status.text())

    def test_tile_design_settings_plan_again_and_save_cut_files(self):
        from cutline import qt_design

        design = self.tile_poster()
        design.export_tasks.run = lambda work, done: done(work(), None)
        dialog = design.open_tiles()
        before = len(dialog.plan.sheets)
        dialog.size_box.setCurrentText("Cameo Pro 24 × 24 in")
        self.assertEqual((dialog.options.width, dialog.options.height), (609.6, 609.6))
        self.assertLess(len(dialog.plan.sheets), before)
        dialog.registration.setChecked(False)
        self.assertIsNone(dialog.plan.marks)
        self.assertTrue(dialog.margin.isEnabled())
        dialog.width_box.setValue(60)
        dialog.height_box.setValue(60)
        dialog.overlap.setValue(50)   # all of the room on the sheet
        self.assertIsNone(dialog.plan)
        self.assertFalse(dialog.export_button.isEnabled())
        dialog.size_box.setCurrentText("Letter")
        count = len(dialog.plan.sheets)
        with TemporaryDirectory() as folder:
            with mock.patch.object(qt_design.QFileDialog, "getExistingDirectory", return_value=folder):
                dialog.export_button.click()
            self.assertEqual(len(list(Path(folder).glob("*/*.scc-template"))), count)
        self.assertFalse(design.open_tiles().options.registration, "the last settings are kept")

    def test_tile_design_in_inches_keeps_the_exact_sheet(self):
        from cutline.qt_design_tiles import TileDialog

        design = self.tile_poster()
        dialog = TileDialog(design.project, design, unit="in")
        self.addCleanup(dialog.deleteLater)
        dialog.size_box.setCurrentText("A4")
        dialog.overlap.setValue(0.5)
        self.assertEqual(sorted((dialog.options.width, dialog.options.height)), [210, 297])
        self.assertAlmostEqual(dialog.options.overlap, 12.7)

    def test_offset_and_modify_work_from_their_panels(self):
        shapes = (editor_model.Shape("Rectangle", 20, 20, 40, 40), editor_model.Shape("Rectangle", 40, 40, 40, 40))
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.select(())
        self.assertFalse(design.offset_button.isEnabled())
        self.assertFalse(design.modify_buttons["Weld"].isEnabled())
        design.select((0,))
        design.offset_distance.setValue(2)
        design.offset_button.click()
        self.assertEqual(len(design.project.shapes), 3)
        self.assertAlmostEqual(design.project.shapes[2].width, 44, delta=0.01)
        design.undo()
        design.select((0, 1))
        design.modify_buttons["Weld"].click()
        self.assertEqual(len(design.project.shapes), 1)

    def test_view_options_live_in_the_view_menu_and_redraw(self):
        design = self.editor()
        menus = {action.text().replace("&", ""): action.menu() for action in design.menu_bar.actions()}
        show = next(action.menu() for action in menus["View"].actions() if action.text() == "Show")
        self.assertEqual([action.text() for action in show.actions()],
                         ["Rulers", "Paper Grid", "Guides", "Cutting Mat", "Mat Grid",
                          "Cut Border", "Print Border", "Crosshairs"])
        self.assertIn(design.snap, menus["View"].actions())
        with mock.patch.object(design.canvas, "redraw") as redraw:
            design.show_grid.setChecked(True)
        self.assertEqual(redraw.call_count, 1)
        self.assertTrue(design.grid_check.isChecked(), "the Grid panel follows View → Show → Paper Grid")
        grid = next(action for action in menus["View"].actions() if action.text() == "Grid Settings…")
        grid.trigger()
        self.assertIn("grid", design.dock.shown())
        design.spacing.setValue(10)
        design.snap.setChecked(True)
        self.assertEqual(design.canvas.point(QPointF(13, 26)), (10, 30), "snapping uses the panel's spacing")
        self.assertTrue(design.snap_check.isChecked())
        design.snap.setChecked(False)
        design.option_snap.click()
        self.assertTrue(design.snap.isChecked())
        design.snap.setChecked(False)
        self.assertFalse(design.option_snap.isChecked())

    def test_photoshop_toolbox_groups_tools_behind_corner_marks(self):
        design = self.editor()
        design.resize(720, 520)
        design.show()
        self.app.processEvents()
        palette = design.tool
        self.assertEqual(list(palette.slots), ["Select", "Point Edit", "Shape tools", "Path tools", "Type",
                                               "Cut tools", "Sample tools", "View tools"])
        self.assertEqual([title for title, button in palette.slots.items() if button.flyout],
                         ["Shape tools", "Path tools", "Cut tools", "Sample tools", "View tools"])
        rounded = palette.button_for("Rounded rectangle")
        self.assertEqual(rounded.accessibleName(), "Rectangle")
        QTest.keyClick(design.canvas, Qt.Key.Key_U)
        self.assertEqual(rounded.accessibleName(), "Rounded rectangle")
        self.assertIn("(U)", rounded.toolTip())
        self.assertTrue(rounded.isChecked())
        self.assertEqual(palette.currentData(), "Rounded rectangle")
        self.assertTrue(design.radius_option.isVisibleTo(design))
        QTest.keyClick(design.canvas, Qt.Key.Key_V)
        self.assertEqual(palette.currentData(), "Select")
        self.assertFalse(design.draw_options.isVisibleTo(design))
        QTest.keyClick(design.canvas, Qt.Key.Key_T)
        self.assertEqual(palette.currentData(), "Type")

        shape_items = [action.text() for action in palette.menus["Shape tools"].actions()]
        self.assertIn("Add a shape", shape_items)
        heart = next(action for action in palette.menus["Shape tools"].actions() if action.text() == "Heart")
        before = len(design.project.shapes)
        heart.trigger()
        self.assertEqual(len(design.project.shapes), before + 1, "a basic shape from the shape flyout")
        design.undo()
        palette.show_group["Path tools"]()
        menu = palette.menus["Path tools"]
        self.assertTrue(menu.isVisible())
        self.assertEqual([action.text().split("\t")[0] for action in menu.actions()],
                         ["Polygon", "Curve", "Arc", "Freehand", "Smooth Freehand"])
        menu.close()
        palette.choices["Curve"].trigger()
        self.assertTrue(palette.slots["Path tools"].isChecked())
        self.assertEqual(palette.slots["Path tools"].accessibleName(), "Curve")
        self.assertTrue(design.close_polygon.isVisibleTo(design))
        palette.setCurrentText("Select")
        palette.slots["Path tools"].click()
        self.assertEqual(palette.currentData(), "Curve", "a group remembers its last tool")
        self.assertTrue(design.canvas.hasFocus())

        canvas = design.canvas.mapTo(design, QPoint())
        dock = design.dock.mapTo(design, QPoint())
        self.assertLess(palette.mapTo(design, QPoint()).x(), canvas.x())
        self.assertLess(canvas.x(), dock.x())
        self.assertEqual(design.dock.shown(), ["page"], "no selection: Properties is empty, Page Setup's tab below")
        self.assertFalse(design.fields["x"].isVisibleTo(design))
        self.assertTrue(design.tools_bar.isVisibleTo(design))
        self.assertTrue(design.import_button.isVisibleTo(design))
        self.assertTrue(design.new_button.isVisibleTo(design))
        self.assertTrue(design.add_shape_button.isVisibleTo(design))
        self.assertTrue(design.undo_button.isVisibleTo(design))
        self.assertFalse(design.selection_tools.isVisibleTo(design))
        palette.setCurrentText("Select")
        self.assertIn("Draw a shape", design.tool_hint.text())

        design.commit_shapes((editor_model.Shape("Rectangle", 20, 20, 40, 30),
                              editor_model.Shape("Ellipse", 80, 20, 30, 30)), (0, 1))
        self.assertTrue(design.selection_tools.isVisibleTo(design))
        self.app.processEvents()
        self.assertTrue(design.group_ribbon_button.isVisibleTo(design))
        self.assertTrue(design.align_button.isVisibleTo(design))
        self.assertEqual(design.save_state.text(), "Unsaved")
        self.assertEqual(design.dock.shown(), ["line", "align", "page"], "two shapes: Cut and Fill plus Arrange")

    def test_new_shapes_take_the_options_bar_settings(self):
        design = self.editor()
        design.resize(900, 640)
        design.show()
        self.app.processEvents()
        design.tool.setCurrentText("Rounded rectangle")
        design.new_action.setCurrentIndex(design.new_action.findData("Score"))
        design.new_radius.setValue(6)
        self.drag(design.canvas, (30, 30), (80, 70))
        shape, = design.project.shapes
        self.assertEqual((shape.kind, shape.action, shape.radius), ("Rounded rectangle", "Score", 6))
        design.tool.setCurrentText("Ellipse")
        design.new_action.setCurrentIndex(design.new_action.findData("Cut"))
        self.drag(design.canvas, (100, 30), (130, 60))
        self.assertEqual(design.project.shapes[1].action, "Cut")

    def test_select_scales_from_a_corner_and_rotates_with_the_grip(self):
        shape = editor_model.Shape("Rounded rectangle", 50, 60, 20, 30, radius=3)
        design = self.editor(editor_model.Project(279.4, 215.9, (shape,)))
        design.resize(900, 640)
        design.show()
        self.app.processEvents()
        palette, canvas = design.tool, design.canvas
        self.assertEqual(palette.currentData(), "Select")
        design.select((0,))

        start = canvas.mapFromScene(QPointF(70, 90))
        end = canvas.mapFromScene(QPointF(90, 120))
        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(canvas.viewport(), end)
        self.assertEqual(design.history.current.shapes, (shape,))
        self.assertGreater(design.project.shapes[0].width, shape.width)
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=end)
        scaled = design.project.shapes[0]
        self.assertEqual((scaled.x, scaled.y), (shape.x, shape.y))
        self.assertAlmostEqual(scaled.width, 40, delta=1)
        self.assertAlmostEqual(scaled.height, 60, delta=1)
        self.assertAlmostEqual(scaled.radius, 6, delta=0.2)
        self.assertEqual(len(design.history.past), 1)
        design.undo()
        self.assertEqual(design.project.shapes, (shape,))

        # Dragging inside still moves, as with Photoshop's Move tool.
        self.drag(canvas, (60, 75), (70, 85))
        moved = design.project.shapes[0]
        self.assertAlmostEqual(moved.x, 60, delta=0.5)
        self.assertAlmostEqual(moved.y, 70, delta=0.5)
        self.assertEqual((moved.width, moved.height), (shape.width, shape.height))
        design.undo()

        handle = canvas.rotation_handle()
        grip = handle.positions()[1]
        turned = editor_model.rotate_point(grip, handle.center, 88)
        self.drag(canvas, grip, turned, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(design.project.shapes[0].rotation, 90)
        design.undo()
        self.assertEqual(design.project.shapes, (shape,))
        QTest.keyClick(canvas, Qt.Key.Key_F9)
        self.assertFalse(design.dock.isVisibleTo(design))
        self.assertTrue(palette.isHidden())
        QTest.keyClick(canvas, Qt.Key.Key_F9)
        self.assertTrue(design.dock.isVisibleTo(design))

    def test_select_rotates_several_objects_and_escape_cancels(self):
        shapes = (editor_model.Shape("Rectangle", 50, 60, 20, 20),
                  editor_model.Shape("Rectangle", 90, 80, 20, 20))
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.resize(900, 640)
        design.show()
        self.app.processEvents()
        canvas = design.canvas
        design.select((0,))
        self.assertTrue(design.alignment_buttons["Align Left"].isEnabled(), "one object aligns to the page")
        design.select((0, 1))
        self.assertTrue(design.alignment_buttons["Align Left"].isEnabled())
        self.assertFalse(design.alignment_buttons["Space Horizontally"].isEnabled())
        handle = canvas.rotation_handle()
        grip = handle.positions()[1]
        end = editor_model.rotate_point(grip, handle.center, 42)
        start_view = canvas.mapFromScene(QPointF(*grip))
        end_view = canvas.mapFromScene(QPointF(*end))

        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start_view)
        QTest.mouseMove(canvas.viewport(), end_view)
        self.assertNotEqual(design.project.shapes, shapes)
        self.assertEqual(design.history.current.shapes, shapes)
        QTest.keyClick(canvas, Qt.Key.Key_Escape)
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=end_view)
        self.assertEqual(design.selection(), (0, 1))
        self.assertEqual(design.project.shapes, shapes)

        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start_view)
        QTest.mouseMove(canvas.viewport(), end_view)
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start_view)
        self.assertEqual(design.project.shapes, shapes)
        self.assertFalse(design.history.past)

        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start_view)
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.ShiftModifier, end_view)
        self.assertEqual([shape.rotation for shape in design.project.shapes], [45, 45])
        self.assertEqual(len(design.history.past), 1)
        self.assertAlmostEqual(sum(shape.x for shape in design.project.shapes) / 2, 70)
        self.assertAlmostEqual(sum(shape.y for shape in design.project.shapes) / 2, 70)
        design.undo()
        self.assertEqual(design.project.shapes, shapes)
        design.transform_buttons["left"].click()
        self.assertEqual([shape.rotation for shape in design.project.shapes], [270, 270])
        design.undo()
        design.alignment_buttons["Align Left"].click()
        self.assertEqual([shape.x for shape in design.project.shapes], [50, 50])

    def test_curve_tool_traces_a_smooth_closed_outline_through_each_click(self):
        design = self.editor()
        design.resize(900, 640)
        design.show()
        self.app.processEvents()
        canvas = design.canvas
        QTest.keyClick(canvas, Qt.Key.Key_C)
        self.assertEqual(design.tool.currentData(), "Curve")
        clicks = ((40, 40), (90, 35), (100, 80), (45, 90))
        for point in clicks:
            self.click(canvas, point)
        self.assertFalse(design.project.shapes, "nothing is added until the outline is finished")
        self.click(canvas, clicks[0])
        outline, = design.project.shapes
        self.assertEqual(outline.kind, "Path")
        self.assertTrue(outline.closed)
        points = outline.paths()[0].points
        self.assertGreater(len(points), len(clicks), "a curve, not a polygon")
        self.assertEqual(len(outline.points), len(clicks), "the clicks stay editable points")
        for click in clicks:
            # Each click lands within a screen pixel of where it was aimed.
            self.assertLess(min(math.dist(click, point) for point in points), 0.5)

        # Studio: a double-click stops drawing and leaves the path open.
        for point in ((150, 40), (170, 60), (190, 40)):
            self.click(canvas, point)
        QTest.mouseDClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas.mapFromScene(QPointF(190, 40)))
        opened = design.project.shapes[1]
        self.assertFalse(opened.closed)
        self.assertEqual(len(opened.points), 3)

        # Closing needs three points, and says so.
        self.click(canvas, (150, 140))
        self.click(canvas, (170, 140))
        design.close_polygon.click()
        self.assertEqual(len(design.project.shapes), 2)
        self.assertIn("three or more points", design.status.text())

    def test_keyboard_point_edit_nudges_one_node_and_supports_undo(self):
        from cutline import path_edit

        shape = editor_model.Shape("Ellipse", 20, 25, 30, 20)
        design = self.editor(editor_model.Project(216, 279, (shape,)))
        design.show()
        design.tool.setCurrentText("Point Edit")
        canvas = design.canvas
        before = path_edit.nodes(shape)
        QTest.keyClick(canvas, Qt.Key.Key_Right)
        self.assertEqual(design.project.shapes, (shape,))
        QTest.keyClick(canvas, Qt.Key.Key_BracketLeft)
        self.assertEqual(canvas.node_point, len(before.points) - 1)
        QTest.keyClick(canvas, Qt.Key.Key_BracketRight)
        QTest.keyClick(canvas, Qt.Key.Key_Right)
        after = path_edit.nodes(design.project.shapes[0])
        self.assertEqual(after.points[0], (before.points[0][0] + 1, before.points[0][1]))
        self.assertEqual(after.points[1:], before.points[1:])
        self.assertEqual(len(design.history.past), 1)
        design.undo()
        self.assertEqual(design.project.shapes, (shape,))

    def test_point_editing_works_as_in_studio(self):
        square = editor_model.Shape("Rectangle", 40, 40, 60, 60, action="Score")
        design = self.editor(editor_model.Project(279.4, 215.9, (square,)))
        design.resize(900, 640)
        design.show()
        self.app.processEvents()
        canvas = design.canvas
        # Double-clicking a shape enters Point Editing.
        QTest.mouseDClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas.mapFromScene(QPointF(70, 40)))
        self.assertEqual(design.tool.currentData(), "Point Edit")
        self.assertTrue(design.point_options.isVisibleTo(design) or design.adaptive_points.overflow.isVisible())
        # Clicking the outline adds a point; clicking inside does not.
        self.click(canvas, (70, 70))
        self.assertEqual(design.project.shapes[0].kind, "Rectangle")
        design.select((0,))
        self.click(canvas, (70, 40.4))
        path = design.project.shapes[0]
        self.assertEqual((path.kind, len(path.points), path.action), ("Path", 5, "Score"))
        self.assertEqual(canvas.node_point, 1)
        added = path_edit.nodes(path).points[1]
        self.assertAlmostEqual(added[0], 70, delta=0.5)
        self.assertEqual(added[1], 40, "the new point lies on the edge, not where the pointer was")
        # Make Curve, then drag its handle out: the top edge bows.
        design.point_buttons["Make Curve"].click()
        nodes = path_edit.nodes(design.project.shapes[0])
        handle = nodes.handles[1][1]
        self.drag(canvas, handle, (handle[0], handle[1] - 15))
        top = [p for p in design.project.shapes[0].paths()[0].points if 72 < p[0] < 98]
        self.assertTrue(any(p[1] < 36 for p in top))
        # Delete removes the chosen point, not the object.
        canvas.node_point = 1
        QTest.keyClick(canvas, Qt.Key.Key_Delete)
        self.assertEqual(len(design.project.shapes), 1)
        self.assertEqual(len(design.project.shapes[0].points), 4)
        # Break Path opens it; dragging one end onto the other closes it again.
        canvas.node_point = 0
        design.point_buttons["Break Path"].click()
        opened = design.project.shapes[0]
        self.assertFalse(opened.closed)
        ends = path_edit.nodes(opened).points
        far = (ends[-1][0] + 12, ends[-1][1] + 12)
        self.drag(canvas, ends[-1], far)
        self.assertFalse(design.project.shapes[0].closed)
        self.drag(canvas, far, ends[0])
        self.assertTrue(design.project.shapes[0].closed)
        # Double-clicking empty canvas leaves Point Editing.
        QTest.mouseDClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas.mapFromScene(QPointF(200, 180)))
        self.assertEqual(design.tool.currentData(), "Select")

    def test_a_hole_takes_new_points_and_curves_without_releasing_the_compound_path(self):
        shape = editor_model.compound_shape((((40, 40), (100, 40), (100, 100), (40, 100)),
                                             ((55, 55), (85, 55), (85, 85), (55, 85))))
        design = self.editor(editor_model.Project(279.4, 215.9, (shape,)))
        design.resize(900, 640)
        design.show()
        design.tool.setCurrentText("Point Edit")
        design.select((0,))
        self.app.processEvents()
        canvas = design.canvas
        self.click(canvas, (70, 55.3))
        self.assertEqual([len(ring) for ring in design.project.shapes[0].contours], [4, 5])
        self.assertEqual(canvas.node_point, 5)
        design.point_buttons["Smooth"].click()
        self.drag(canvas, (70, 55), (70, 47))
        curved, = design.project.shapes
        self.assertEqual((curved.kind, len(curved.contours)), ("Compound", 2))
        self.assertLess(min(y for _, y in curved.paths()[1].points), 48)
        self.assertFalse(canvas.grab().isNull())   # the points and handles paint
        design.point_buttons["Break Path"].click()
        self.assertEqual(design.project.shapes, (curved,))
        self.assertIn("Release Compound Path", design.status.text())
        QTest.keyClick(canvas, Qt.Key.Key_Delete)
        self.assertEqual([len(ring) for ring in design.project.shapes[0].contours], [4, 4])
        self.assertEqual(canvas.node_point, 4)
        for _ in range(3):
            design.undo()
        self.assertEqual([len(ring) for ring in design.project.shapes[0].contours], [4, 5])

    def test_line_corners_ends_and_print_line_follow_the_selection(self):
        shapes = (editor_model.Shape("Line", 40, 60, 60, 0), editor_model.Shape("Rectangle", 40, 90, 60, 40, line_width_mm=2))
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.show()
        design.select((0,))
        self.assertFalse(design.print_line.isChecked())
        design.line_cap.setCurrentIndex(design.line_cap.findData("round"))
        design.line_corner.setCurrentIndex(design.line_corner.findData("round"))
        design.print_line.click()
        line = design.project.shapes[0]
        self.assertEqual((line.line_cap, line.line_corner, line.print_line, line.line_width_mm),
                         ("round", "round", True, editor_model.PRINTED_LINE_MM))
        self.assertEqual(design.project.shapes[1], shapes[1])
        self.assertAlmostEqual(design.line_width.value(), editor_model.PRINTED_LINE_MM)
        self.assertTrue(design.review_button.isVisibleTo(design), "a printed line makes a Print & Cut design")
        design.select((0, 1))
        self.assertEqual((design.line_cap.currentIndex(), design.print_line.isChecked()), (-1, False))
        design.select((1,))
        design.transfer_properties(0)
        self.assertEqual(editor_model.line_look(design.project.shapes[1]), editor_model.line_look(line))
        self.assertFalse(design.canvas.grab().isNull())

    def test_drawing_tools_and_their_modifier_keys(self):
        design = self.editor()
        design.resize(900, 640)
        design.show()
        self.app.processEvents()
        canvas = design.canvas
        shift, alt = Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.AltModifier
        design.tool.setCurrentText("Rectangle")
        self.drag(canvas, (20, 20), (60, 35), shift)
        square = design.project.shapes[-1]
        self.assertAlmostEqual(square.width, square.height, delta=0.5, msg="Shift draws a square")
        design.tool.setCurrentText("Ellipse")
        self.drag(canvas, (100, 100), (120, 110), alt)
        ellipse = design.project.shapes[-1]
        self.assertAlmostEqual(ellipse.x + ellipse.width / 2, 100, delta=0.5, msg="Alt draws from the center")
        design.tool.setCurrentText("Line")
        self.drag(canvas, (20, 150), (60, 162), shift)
        line = design.project.shapes[-1]
        self.assertAlmostEqual(line.height, 0, delta=0.5, msg="Shift keeps a line at 45° steps")
        design.tool.setCurrentText("Regular Polygon")
        self.assertTrue(design.sides_option.isVisibleTo(design))
        design.sides.setValue(6)
        self.drag(canvas, (150, 20), (190, 60))
        hexagon = design.project.shapes[-1]
        self.assertEqual((hexagon.kind, len(hexagon.points), hexagon.closed), ("Path", 6, True))
        design.tool.setCurrentText("Arc")
        self.drag(canvas, (200, 100), (240, 140))
        arc = design.project.shapes[-1]
        self.assertFalse(arc.closed)
        middle = arc.paths()[0].points[len(arc.paths()[0].points) // 2]
        self.assertGreater(middle[0] - 200, 20, "the arc bows away from the straight line")
        design.tool.setCurrentText("Smooth Freehand")
        start = canvas.mapFromScene(QPointF(30, 180))
        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
        for x, y in ((40, 170), (55, 172), (60, 185), (50, 195), (36, 192), (30.2, 180.4)):
            QTest.mouseMove(canvas.viewport(), canvas.mapFromScene(QPointF(x, y)))
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas.mapFromScene(QPointF(30.2, 180.4)))
        drawn = design.project.shapes[-1]
        self.assertTrue(drawn.closed, "ending where it started closes the shape")
        self.assertTrue(drawn.handles, "smooth freehand draws curves, not a polyline")

    def test_knife_eraser_and_eyedropper(self):
        shapes = (editor_model.Shape("Rectangle", 20, 20, 60, 40),
                  editor_model.Shape("Ellipse", 120, 20, 40, 40, action="Score", stroke="#1f6f3a"))
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.resize(900, 640)
        design.show()
        self.app.processEvents()
        canvas = design.canvas
        design.tool.setCurrentText("Knife")
        self.drag(canvas, (50, 5), (50, 75))
        self.assertEqual(len(design.project.shapes), 3, "the rectangle is split in two; the ellipse untouched")
        self.assertEqual(design.project.shapes[-1], shapes[1])
        design.undo()
        design.tool.setCurrentText("Eraser")
        self.assertTrue(design.eraser_options.isVisibleTo(design))
        design.eraser_size.setValue(4)
        self.drag(canvas, (30, 10), (30, 70))
        widths = sorted(round(shape.width) for shape in design.project.shapes[:-1])
        self.assertEqual(len(widths), 2)
        self.assertLess(widths[0], 10)
        design.undo()
        design.select((0,))
        design.tool.setCurrentText("Eyedropper")
        self.click(canvas, (140, 20))
        first = design.project.shapes[0]
        self.assertEqual((first.action, first.stroke), ("Score", "#1f6f3a"))

    def test_side_handles_stretch_and_the_red_point_sets_corner_radius(self):
        shapes = (editor_model.Shape("Rounded rectangle", 40, 40, 60, 40, radius=4),)
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.resize(900, 640)
        design.show()
        self.app.processEvents()
        canvas = design.canvas
        design.select((0,))
        self.drag(canvas, (100, 60), (130, 60))
        stretched = design.project.shapes[0]
        self.assertAlmostEqual(stretched.width, 90, delta=0.6)
        self.assertAlmostEqual(stretched.x, 40, places=9, msg="only one axis stretches")
        self.assertAlmostEqual(stretched.height, 40, places=9, msg="only one axis stretches")
        design.undo()
        self.assertEqual(self.color_at(canvas, canvas.radius_handle()), "#e0313f", "drawn where it is grabbed")
        self.drag(canvas, canvas.radius_handle(), (52, 40))
        self.assertAlmostEqual(design.project.shapes[0].radius, 12, delta=0.6)

    @staticmethod
    def color_at(canvas, point):
        return canvas.viewport().grab().toImage().pixelColor(canvas.mapFromScene(QPointF(*point))).name()

    def test_the_text_box_handle_sets_where_lines_wrap(self):
        from cutline import design_text, text_box

        if "DejaVu Sans" not in design_text.installed_families():
            self.skipTest("test font DejaVu Sans is not installed")
        text = design_text.shape(editor_model.TextSpec("one two three", "DejaVu Sans", 10), 60, 60)
        design = self.editor(editor_model.Project(279.4, 215.9, (text,)))
        design.resize(900, 640)
        design.show()
        self.app.processEvents()
        design.select((0,))
        x, y = design.canvas.wrap_handle().point
        self.assertEqual(self.color_at(design.canvas, (x, y)), text_box.COLOR, "drawn where it is grabbed")
        self.drag(design.canvas, (x, y), (x - 40, y))
        wrapped = design.project.shapes[0]
        self.assertAlmostEqual(wrapped.text.wrap_mm, text.width - 40, delta=2)
        self.assertGreater(wrapped.height, text.height * 1.5)
        self.assertEqual(design.wrap_width.value(), wrapped.text.wrap_mm)
        design.undo()
        self.assertEqual(design.project.shapes[0], text)
        design.commit_shapes((replace(text, locked=True),), (0,))
        self.drag(design.canvas, (x, y), (x - 40, y))
        self.assertEqual(design.project.shapes[0].text, text.text)

    def test_color_swatches_offer_studio_colors_clear_and_canvas_sampling(self):
        shapes = (editor_model.Shape("Rectangle", 20, 20, 40, 40),
                  editor_model.Shape("Ellipse", 120, 20, 40, 40, stroke="#1f6f3a", fill="#f7c600"))
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.resize(900, 640)
        design.show()
        self.app.processEvents()
        design.select((0,))
        swatch = design.line_color
        self.assertEqual(len(swatch.swatches), 17, "Clear plus sixteen basic colors")
        swatch.swatches["#d0202e"].click()
        self.assertEqual(design.project.shapes[0].stroke, "#d0202e")
        swatch.swatches[""].click()
        self.assertEqual(design.project.shapes[0].stroke, "")
        swatch.pick_from_canvas.emit()
        self.click(design.canvas, (140, 20))
        self.assertEqual(design.project.shapes[0].stroke, "#1f6f3a")
        self.assertEqual(design.selection(), (0,), "sampling does not change the selection")
        design.select((0, 1))
        self.assertFalse(design.line_color.mixed, "both now share the sampled line color")
        self.assertTrue(design.fill_color.mixed)

    def test_transform_panel_moves_rotates_scales_and_shears(self):
        design = self.editor(editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 50, 50, 20, 10),)))
        design.select(())
        self.assertFalse(design.scale_button.isEnabled())
        design.select((0,))
        design.nudge.setValue(2)
        [b for b in design.dock.panels["transform"].findChildren(QPushButton) if b.text() == "→"][0].click()
        self.assertEqual(design.project.shapes[0].x, 52)
        design.move_by_x.setValue(-2)
        design.move_by_y.setValue(5)
        design.move_by_button.click()
        self.assertEqual((design.project.shapes[0].x, design.project.shapes[0].y), (50, 55))
        design.rotate_buttons["+90°"].click()
        self.assertEqual(design.project.shapes[0].rotation, 90)
        design.undo()
        design.scale_buttons["200%"].click()
        self.assertEqual((design.project.shapes[0].width, design.project.shapes[0].height), (40, 20))
        design.undo()
        design.shear_buttons["H +15°"].click()
        self.assertEqual(design.project.shapes[0].kind, "Path")
        design.undo()
        # Center of rotation: O shows it, and Rotate By turns about it.
        QTest.keyClick(design.canvas, Qt.Key.Key_O)
        self.assertTrue(design.center_check.isChecked())
        design.canvas.rotation_center = (50, 55)
        design.rotate_buttons["+90°"].click()
        moved = editor_model.bounds(design.project.shapes)
        self.assertAlmostEqual(moved.x, 40, delta=0.01, msg="turned about the chosen center, not its own")
        QTest.keyClick(design.canvas, Qt.Key.Key_O)
        self.assertIsNone(design.canvas.rotation_center)

    def test_replicate_presets_mirror_and_fill_page(self):
        design = self.editor(editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 10, 10, 20, 20),)))
        design.select((0,))
        design.replicate_gap.setValue(2)
        design.replicate_preset.setCurrentIndex(design.replicate_preset.findData("Row of 3"))
        design.preset_button.click()
        self.assertEqual([s.x for s in design.project.shapes], [10, 32, 54])
        self.assertEqual(design.selection(), (1, 2))
        design.undo()
        design.select((0,))
        design.replicate_preset.setCurrentIndex(design.replicate_preset.findData("Mirror copy right"))
        design.preset_button.click()
        self.assertTrue(design.project.shapes[1].flip_x)
        design.undo()
        design.select((0,))
        design.replicate_preset.setCurrentIndex(design.replicate_preset.findData("Rotate 3 copies around the center"))
        design.preset_button.click()
        self.assertEqual(len(design.project.shapes), 4)
        design.undo()
        design.select((0,))
        design.replicate_preset.setCurrentIndex(design.replicate_preset.findData("Fill Page"))
        design.preset_button.click()
        x, y, w, h = design.cut_area()
        self.assertEqual(len(design.project.shapes), int((w + 2) // 22) * int((h + 2) // 22))

    def test_warp_applies_what_it_previewed_as_one_undo_step(self):
        shapes = (editor_model.Shape("Rectangle", 30, 40, 60, 10), editor_model.Shape("Ellipse", 100, 40, 20, 20))
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.select((0, 1))
        design.dock.open("warp")
        first = design.preview()
        self.assertEqual(len(first), 2)
        design.warp_style.setCurrentIndex(design.warp_style.findData("wave"))
        design.warp_amount.setValue(-80)
        moved = design.preview()
        self.assertNotEqual(moved, first)
        self.assertEqual(design.project.shapes, shapes, "a preview never enters the design")
        design.warp_button.click()
        self.assertEqual(design.project.shapes, moved)
        self.assertEqual(design.preview(), (), "no preview right after Apply")
        design.undo()
        self.assertEqual(design.project.shapes, shapes)

    def test_rhinestones_apply_what_they_previewed_as_one_undo_step(self):
        shapes = (editor_model.Shape("Rectangle", 30, 40, 60, 40),)
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.select(())
        design.dock.open("rhinestone")
        self.assertFalse(design.stone_button.isEnabled())
        design.select((0,))
        first = design.preview()
        self.assertTrue(first)
        design.stone_size.setCurrentIndex(design.stone_size.findData("SS16"))
        self.assertEqual(design.stone_hole.value(), 4.5, "the hole follows the stone size")
        design.stone_place.setCurrentIndex(design.stone_place.findData("linear"))
        shown = design.preview()
        self.assertNotEqual(shown, first)
        self.assertEqual(design.project.shapes, shapes, "a preview never enters the design")
        design.stone_button.click()
        self.assertEqual(design.project.shapes, shown)
        self.assertEqual(design.preview(), (), "no preview right after Add Stones")
        self.assertIn(f"{len(shown[1].contours)} SS16", design.stone_summary.text())
        design.undo()
        self.assertEqual(design.project.shapes, shapes)

    def test_single_stones_are_placed_and_removed_by_clicking(self):
        shapes = (editor_model.Shape("Rectangle", 30, 40, 60, 40),)
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.resize(1200, 800)
        design.show()
        design.dock.open("rhinestone")
        design.select((0,))
        design.stone_single.click()
        self.assertFalse(design.stone_button.isEnabled())
        self.assertEqual(design.preview(), ())

        def click(point):
            at = design.canvas.mapFromScene(QPointF(*point))
            QTest.mouseClick(design.canvas.viewport(), Qt.MouseButton.LeftButton, pos=at)

        click((60, 60))
        click((100, 60))
        self.assertEqual(design.selection(), (0,), "the shape under a stone is not picked up or dropped")
        self.assertEqual(design.project.shapes[0], shapes[0])
        self.assertEqual(len(design.project.shapes[1].contours), 2)
        click((103, 60))
        self.assertIn("Too close", design.status.text())
        self.assertEqual(len(design.project.shapes[1].contours), 2)
        click((100, 60))
        self.assertEqual(len(design.project.shapes[1].contours), 1)
        design.undo()
        at = design.canvas.mapFromScene(QPointF(150, 100))
        before = design.project.shapes
        QTest.mouseClick(design.canvas.viewport(), Qt.MouseButton.LeftButton, pos=at)
        QTest.mouseDClick(design.canvas.viewport(), Qt.MouseButton.LeftButton, pos=at)
        self.assertNotEqual(design.project.shapes, before)
        QTest.keyClick(design.canvas, Qt.Key.Key_Escape)
        self.assertFalse(design.stone_single.isChecked())
        self.assertTrue(design.stone_button.isEnabled())
        design.stone_single.click()
        design.dock.open("offset")
        self.assertFalse(design.stone_single.isChecked(), "another panel stops it")
        design.dock.open("rhinestone")
        design.stone_single.click()
        design.tool.setCurrentText("Rectangle")
        self.assertFalse(design.stone_single.isChecked(), "another tool stops it")

    def test_own_stones_and_patterns_in_the_rhinestones_panel(self):
        from cutline import rhinestone

        shapes = (editor_model.Shape("Rectangle", 30, 40, 60, 40),)
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.dock.open("rhinestone")
        design.select((0,))
        self.assertFalse(design.stone_delete.isEnabled(), "standard sizes stay")
        design.stone_new.click()
        dialog = design.stone_dialog
        self.assertFalse(dialog.save.isEnabled())
        dialog.name.setText("Pearl")
        dialog.stone.setValue(4)
        self.assertEqual(dialog.hole.value(), 4.5)
        dialog.save.click()
        self.assertEqual(rhinestone.saved_stones(), {"Pearl": (4.0, 4.5)})
        self.assertEqual((design.stone_size.currentData(), design.stone_hole.value()), ("Pearl", 4.5))
        design.stone_pattern_add.click()
        design.stone_size.setCurrentIndex(design.stone_size.findData("SS6"))
        design.stone_pattern_add.click()
        self.assertIn("Pearl, SS6", design.stone_pattern_label.text())
        shown = design.preview()
        design.stone_button.click()
        self.assertEqual(design.project.shapes, shown)
        self.assertEqual([shape.name for shape in shown[1:]], ["Pearl rhinestones", "SS6 rhinestones"])
        design.stone_pattern_clear.click()
        self.assertEqual(design.stone_pattern, ())
        design.stone_size.setCurrentIndex(design.stone_size.findData("Pearl"))
        design.stone_delete.click()
        self.assertEqual(rhinestone.saved_stones(), {})
        self.assertEqual((design.stone_size.currentData(), design.stone_hole.value()), ("SS10", 3.3))
        self.assertEqual(design.project.shapes, shown)

    def test_emboss_applies_what_it_previewed_and_mirroring_is_undoable(self):
        shapes = (editor_model.Shape("Rectangle", 30, 40, 60, 40),)
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.select(())
        design.dock.open("emboss")
        self.assertFalse(design.emboss_button.isEnabled())
        design.select((0,))
        self.assertTrue(design.preview())
        design.emboss_score.setChecked(True)
        design.emboss_passes.setValue(2)
        design.emboss_pattern.setCurrentIndex(design.emboss_pattern.findData("spiral"))
        self.assertFalse(design.emboss_form.isRowVisible(design.emboss_angle))
        self.assertTrue(design.emboss_form.isRowVisible(design.emboss_passes))
        shown = design.preview()
        self.assertEqual(design.project.shapes, shapes, "a preview never enters the design")
        design.emboss_button.click()
        self.assertEqual(design.project.shapes, shown)
        self.assertEqual([shape.holder for shape in shown], [1, 2, 2])
        design.undo()
        self.assertEqual(design.project.shapes, shapes)
        design.emboss_mirror.setChecked(True)
        self.assertTrue(design.project.mirrored)
        design.undo()
        self.assertFalse(design.project.mirrored)
        self.assertFalse(design.emboss_mirror.isChecked())

    def test_modify_offset_and_nesting_panels(self):
        shapes = (editor_model.Shape("Rectangle", 0, 0, 40, 40), editor_model.Shape("Rectangle", 20, 20, 40, 40))
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.select((0, 1))
        for name in ("Weld", "Subtract", "Subtract All", "Intersect", "Divide", "Crop", "Make Compound Path"):
            self.assertTrue(design.modify_buttons[name].isEnabled(), name)
        design.modify_buttons["Divide"].click()
        self.assertEqual(len(design.project.shapes), 3)
        design.undo()
        design.select((0,))
        design.offset_join.setCurrentIndex(design.offset_join.findData("round"))
        design.offset_distance.setValue(3)
        design.internal_offset_button.click()
        self.assertAlmostEqual(design.project.shapes[-1].width, 34, delta=0.01, msg="Internal Offset insets")
        design.undo()
        design.select((0, 1))
        design.nest_rotations.setCurrentIndex(design.nest_rotations.findData(1))
        design.nest_button.click()
        boxes = [editor_model.bounds((shape,)) for shape in design.project.shapes]
        self.assertFalse(boxes[0].x < boxes[1].x + boxes[1].w and boxes[1].x < boxes[0].x + boxes[0].w
                         and boxes[0].y < boxes[1].y + boxes[1].h and boxes[1].y < boxes[0].y + boxes[0].h,
                         "nested shapes no longer overlap")
        self.assertIn("Nested 2", design.status.text())

    def test_trace_panel_traces_an_area_of_a_placed_image(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        picture = Path(folder.name) / "art.png"
        make_image(picture)
        placed = sticker_trace.place(picture, 279.4, 215.9)
        design = self.editor(editor_model.Project(279.4, 215.9, (placed,)))
        design.resize(1100, 720)
        design.show()
        design.dock.open("trace")
        self.app.processEvents()
        design.select(())
        self.assertFalse(design.trace_styles["Trace"].isEnabled())
        design.select((0,))
        self.assertTrue(design.trace_styles["Trace"].isEnabled())
        design.trace_area_button.click()
        self.assertTrue(design.canvas.tracing_area)
        frame = editor_model.bounds((placed,))
        self.drag(design.canvas, (frame.x - 2, frame.y - 2), (frame.x + frame.w + 2, frame.y + frame.h + 2))
        self.assertEqual(design.canvas.trace_area, (0, 0, 1, 1))
        design.trace_styles["Trace Outer Edge"].click()
        self.assertGreater(len(design.project.shapes), 1)
        self.assertTrue(all(s.kind in ("Path", "Compound") for s in design.project.shapes[1:]))
        self.assertIsNone(design.canvas.trace_area, "the area is used once, as in Studio")

    def test_grid_styles_rulers_and_crosshairs_draw(self):
        design = self.editor()
        design.resize(900, 640)
        design.show()
        self.app.processEvents()
        lines = lambda: sum(1 for item in design.canvas.scene().items() if item.type() == 6)  # noqa: E731
        design.show_grid.setChecked(True)
        square = lines()
        design.grid_divisions.setValue(2)
        self.assertGreater(lines(), square, "divisions add minor lines")
        design.grid_style.setCurrentIndex(design.grid_style.findData("isometric"))
        self.assertGreater(lines(), 0)
        design.rulers.setChecked(True)
        design.crosshairs.setChecked(True)
        self.assertTrue(design.ruler_check.isChecked() and design.crosshair_check.isChecked())
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QMouseEvent
        viewport = design.canvas.viewport()
        QApplication.sendEvent(viewport, QMouseEvent(QEvent.Type.MouseMove, QPointF(300, 300),
                                                     viewport.mapToGlobal(QPointF(300, 300)), Qt.MouseButton.NoButton,
                                                     Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        self.assertIsNotNone(design.canvas.pointer, "the pointer is tracked without a button held")
        self.assertFalse(design.canvas.viewport().grab().isNull())

    def test_right_click_menu_hand_and_arrange(self):
        shapes = (editor_model.Shape("Rectangle", 20, 20, 40, 40), editor_model.Shape("Ellipse", 30, 30, 40, 40))
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.select((0,))
        menu = QMenu()
        design.fill_context_menu(menu)
        labels = [action.text() for action in menu.actions() if action.text()]
        for label in ("Cut", "Copy", "Paste", "Paste in Front", "Duplicate", "Delete", "Group", "Ungroup",
                      "Arrange", "Mirror", "Make Compound Path", "Release Compound Path", "Edit Points"):
            self.assertIn(label, labels)
        design.arrange("front")
        self.assertEqual(design.project.shapes, (shapes[1], shapes[0]))
        self.assertEqual(design.selection(), (1,))
        design.arrange("back")
        self.assertEqual(design.project.shapes, shapes)
        canvas = design.canvas
        design.resize(900, 640)
        design.show()
        self.app.processEvents()
        canvas.zoom_by(3)
        before = canvas.horizontalScrollBar().value()
        design.tool.setCurrentText("Hand")
        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(300, 300))
        QTest.mouseMove(canvas.viewport(), QPoint(200, 300))
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(200, 300))
        self.assertGreater(canvas.horizontalScrollBar().value(), before)
        self.assertEqual(design.project.shapes, shapes, "the Hand tool never edits")

    def test_the_zoom_slider_follows_the_zoom_and_center_puts_the_page_in_the_middle(self):
        design = self.editor()
        design.resize(1100, 720)
        design.show()
        self.app.processEvents()
        canvas, slider = design.canvas, design.zoom.slider
        design.zoom.in_button.click()
        self.assertAlmostEqual(10 ** (slider.value() / 100), 1.25, delta=0.02)
        before = canvas.actual_percent()
        slider.setValue(slider.value() + 30)    # hundredths of log10: twice the zoom
        self.assertAlmostEqual(canvas.actual_percent() / before, 2, delta=0.05)
        for end, limit in ((slider.minimum(), 0.2), (slider.maximum(), 20)):
            slider.setValue(end)
            self.assertAlmostEqual(canvas.transform().m11() / canvas.fit_scale / limit, 1, delta=0.03)
            self.assertEqual(design.zoom.level.text(), f"{canvas.actual_percent()}%")
        for value in (slider.minimum(), 0, 60):   # the sheet smaller than the view, fitted, and larger
            slider.setValue(value)
            canvas.horizontalScrollBar().setValue(canvas.horizontalScrollBar().minimum())
            before = canvas.actual_percent()
            design.zoom.center_button.click()
            self.assertEqual(canvas.actual_percent(), before)
            page = canvas.mapFromScene(QPointF(279.4 / 2, 215.9 / 2))
            band = canvas.RULER_BAND
            self.assertAlmostEqual(page.x(), (canvas.viewport().width() + band) / 2, delta=2)
            self.assertAlmostEqual(page.y(), (canvas.viewport().height() + band) / 2, delta=2)
        # Switching tabs keeps the view where it is.
        slider.setValue(-50)
        design.zoom.center_button.click()
        before = canvas.mapFromScene(QPointF(0, 0))
        for _ in range(10):
            design._leave_design()
            design._enter_design(design.selection())
        self.assertLessEqual((canvas.mapFromScene(QPointF(0, 0)) - before).manhattanLength(), 2)
        # The room Center made around the sheet goes with Fit, so a fitted sheet does not scroll away.
        design.canvas.fit()
        for bar in (canvas.horizontalScrollBar(), canvas.verticalScrollBar()):
            self.assertLessEqual(bar.maximum() - bar.minimum(), canvas.RULER_BAND)
        # A step of the zoom buttons that the slider cannot show exactly is not rounded to it.
        design.zoom.in_button.click()
        self.assertAlmostEqual(canvas.transform().m11() / canvas.fit_scale, 1.25, places=6)
        design.resize(900, 720)
        self.app.processEvents()
        self.assertFalse(slider.isVisibleTo(design))
        self.assertFalse(design.zoom.center_button.isVisibleTo(design))

    def test_measure_tool_scales_a_photo_to_a_known_length(self):
        photo = editor_model.Shape("Rectangle", 20, 20, 100, 50)
        other = editor_model.Shape("Rectangle", 150, 20, 10, 10)
        design = self.editor(editor_model.Project(279.4, 215.9, (photo, other)))
        design.resize(1100, 720)
        design.show()
        self.app.processEvents()
        canvas = design.canvas
        # Measure has no key: Illustrator's has none and M is now the Rectangle's.
        QTest.keyClick(canvas, Qt.Key.Key_M)
        self.assertEqual(design.tool.currentData(), "Rectangle")
        from cutline.design_tools import WORKSPACE_TOOL_NAMES
        design.tool.setCurrentIndex(WORKSPACE_TOOL_NAMES.index("Measure"))
        self.assertEqual(design.tool.currentData(), "Measure")
        self.assertTrue(design.measure_options.isVisibleTo(design))
        self.drag(canvas, (20, 30), (60, 30))
        measured = design.measurement()[0]
        self.assertAlmostEqual(measured, 40, delta=0.5)
        self.assertEqual(design.measure_label.text(), f"{measured:.2f} mm at 0.0°")
        design.select(())
        self.assertFalse(design.scale_to_button.isEnabled(), "nothing selected to scale")
        design.select((0,))
        self.assertTrue(design.scale_to_button.isEnabled())
        with mock.patch.object(QInputDialog, "getDouble", return_value=(30.0, True)):
            design.scale_to_button.click()
        factor = 30 / measured
        start = design.canvas.measure[0]
        scaled = design.project.shapes[0]
        self.assertAlmostEqual(scaled.width, 100 * factor)
        self.assertAlmostEqual(scaled.height, 50 * factor)
        # Scaled about where the measurement started, so that point stays put.
        self.assertAlmostEqual(scaled.x, start[0] + (20 - start[0]) * factor)
        self.assertAlmostEqual(scaled.y, start[1] + (20 - start[1]) * factor)
        self.assertEqual(design.project.shapes[1], other, "only the selection is scaled")
        self.assertEqual(design.measure_label.text(), "30.00 mm at 0.0°")
        QTest.keyClick(canvas, Qt.Key.Key_Escape)
        self.assertEqual(design.measure_label.text(), "Drag across a known distance")

    def test_copy_and_paste_carry_an_outline_into_a_new_design(self):
        from cutline import qt_design

        self.addCleanup(setattr, qt_design, "_clipboard", qt_design._clipboard)
        shapes = (editor_model.Shape("Rectangle", 20, 20, group=1), editor_model.Shape("Ellipse", 70, 20, group=1),
                  editor_model.Shape("Line", 10, 100))
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.select((0, 1))
        design.copy_action.trigger()
        design.replace_document(editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 5, 5, group=1),)))
        self.assertTrue(design.paste_action.isEnabled())
        design.paste_action.trigger()
        pasted = design.project.shapes[1:]
        width = editor_model.bounds(shapes[:2]).w
        self.assertEqual([(shape.kind, shape.x, shape.y) for shape in pasted],
                         [("Rectangle", 20 + width + 2, 20), ("Ellipse", 70 + width + 2, 20)],
                         "Studio pastes just to the right of the original")
        self.assertEqual({shape.group for shape in pasted}, {2}, "a pasted group gets a number of its own")
        self.assertEqual(design.selection(), (1, 2))
        design.paste_front_action.trigger()
        self.assertEqual([(shape.x, shape.y) for shape in design.project.shapes[3:]], [(20, 20), (70, 20)],
                         "Paste in Front keeps the copy exactly in place")
        design.cut_action.trigger()
        self.assertEqual(len(design.project.shapes), 3)

    def test_type_tool_places_text_where_clicked_and_edits_text_it_hits(self):
        design = self.editor()
        design.resize(900, 640)
        design.show()
        self.app.processEvents()
        canvas = design.canvas
        QTest.keyClick(canvas, Qt.Key.Key_T)
        self.click(canvas, (60, 50))
        self.assertIsNotNone(design.text_box, "the Text tool opens a box on the page")
        QTest.keyClicks(design.text_box, "A")
        self.assertEqual(design.history.current.shapes, (), "typing previews; nothing is committed yet")
        self.assertEqual(design.project.shapes[0].text.value, "A", "the outline follows the typing")
        QTest.keyClick(design.text_box, Qt.Key.Key_Escape)
        self.assertIsNone(design.text_box)
        text = design.project.shapes[0]
        self.assertAlmostEqual(text.x, 60, delta=0.5)
        self.assertAlmostEqual(text.y, 50, delta=0.5)
        self.assertEqual(text.text.value, "A")
        box = editor_model.bounds((text,))
        self.click(canvas, (box.x + box.w / 2, box.y + box.h / 2))
        self.assertIsNotNone(design.text_box, "clicking text with the Text tool edits it")
        self.assertEqual(design.text_box.toPlainText(), "A")
        QTest.keyClicks(design.text_box, "B")
        QTest.keyClick(design.text_box, Qt.Key.Key_Escape)
        self.assertEqual(len(design.project.shapes), 1)
        self.assertEqual(design.project.shapes[0].text.value, "AB")

    def test_locked_text_refuses_the_text_panel_and_the_path_commands(self):
        from cutline import design_text

        family = design_text.installed_families()[0]
        text = replace(design_text.shape(editor_model.TextSpec("Hi", family, 10), 30, 30), locked=True)
        design = self.editor(editor_model.Project(279.4, 215.9, (text,)))
        design.select((0,))
        before = design.project
        design.text_style_buttons["bold"].click()
        self.assertEqual(design.project, before)
        self.assertFalse(design.text_style_buttons["bold"].isChecked(), "the panel shows the text as it is")
        with mock.patch.object(design_text, "release_path") as release, \
             mock.patch.object(design_text, "set_on_path") as set_on_path:
            design.release_text_path()
            design.text_to_path()
        release.assert_not_called()
        set_on_path.assert_not_called()

    def test_letters_selected_in_the_text_box_are_styled_on_their_own(self):
        from cutline import design_text, text_runs

        if "DejaVu Sans" not in design_text.installed_families():
            self.skipTest("test font DejaVu Sans is not installed")
        lettering = design_text.shape(editor_model.TextSpec("Hi you", "DejaVu Sans", 10), 30, 30)
        design = self.editor(editor_model.Project(279.4, 215.9, (lettering,)))
        design.show()
        design.activateWindow()
        self.app.processEvents()
        design.begin_text(index=0)
        box = design.text_box

        def select(start, end):
            cursor = box.textCursor()
            cursor.setPosition(start)
            cursor.setPosition(end, cursor.MoveMode.KeepAnchor)
            box.setTextCursor(cursor)

        def letters(at):
            return "".join(c for c, style in zip(design.project.shapes[0].text.value,
                                                 text_runs.letters(design.project.shapes[0].text)) if style[at])

        select(3, 6)
        bold = design.text_style_buttons["bold"]
        bold.setFocus()
        self.assertIs(design.text_box, box, "the style controls keep the text box open")
        bold.click()
        QTest.keyClick(box, Qt.Key.Key_U, Qt.KeyboardModifier.ControlModifier)
        select(0, 2)
        self.assertFalse(bold.isChecked(), "the panel shows the selected letters")
        design.text_size.setValue(60)
        cursor = box.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        box.setTextCursor(cursor)
        QTest.keyClicks(box, "r")
        QTest.keyClick(box, Qt.Key.Key_Escape)
        self.assertEqual((letters(2), letters(4)), ("your", "your"))
        self.assertEqual([round(style[1]) for style in text_runs.letters(design.project.shapes[0].text)],
                         [21, 21, 10, 10, 10, 10, 10])
        design.char_spacing.setValue(120)
        self.assertEqual(letters(2), "your", "a change to the whole text keeps the letters' styles")
        design.undo_action.trigger()
        design.undo_action.trigger()
        self.assertEqual(design.project.shapes[0], lettering, "all the typing is one undo")

    def test_leaving_the_text_style_controls_finishes_the_text(self):
        design = self.editor(editor_model.Project(200, 200))
        design.show()
        design.activateWindow()
        self.app.processEvents()
        design.begin_text(at=(50, 50))
        QTest.keyClicks(design.text_box, "hi")
        design.text_size.setFocus()
        self.assertIsNotNone(design.text_box)
        design.canvas.setFocus()
        self.assertIsNone(design.text_box)
        self.assertEqual(design.project.shapes[0].text.value, "hi")

    def test_text_style_panel_restyles_text_and_sets_it_on_a_path(self):
        from cutline import design_text

        if "DejaVu Sans" not in design_text.installed_families():
            self.skipTest("test font DejaVu Sans is not installed")
        lettering = design_text.shape(editor_model.TextSpec("Hi", "DejaVu Sans", 10), 30, 30)
        line = editor_model.Shape("Line", 20, 120, width=150, height=0)
        design = self.editor(editor_model.Project(279.4, 215.9, (lettering, line)))
        design.select((0,))
        self.assertTrue(design.text_button.isEnabled())
        self.assertFalse(design.release_path_button.isEnabled())
        self.assertFalse(design.text_to_path_button.isEnabled(), "Text to Path needs a guide selected too")
        design.text_style_buttons["bold"].click()
        self.assertTrue(design.project.shapes[0].text.bold)
        self.assertNotEqual(design.project.shapes[0].contours, lettering.contours)
        design.text_style_buttons["underline"].click()
        self.assertTrue(design.project.shapes[0].text.underline)
        design.char_spacing.setValue(200)
        self.assertEqual(design.project.shapes[0].text.char_spacing, 200)
        self.assertGreater(design.project.shapes[0].width, lettering.width)

        design.select((0, 1))
        self.assertTrue(design.text_to_path_button.isEnabled())
        design.text_to_path_button.click()
        text, guide = design.project.shapes
        self.assertEqual(len(text.text.path), 2)
        self.assertEqual(guide.action, "None", "Studio stops cutting the guide once text sits on it")
        self.assertAlmostEqual(text.y + text.height, 120, delta=3)
        self.assertTrue(design.release_path_button.isEnabled())
        design.release_path_button.click()
        released = design.project.shapes[0]
        self.assertEqual(released.text.path, ())
        self.assertTrue(released.text.bold, "releasing keeps the style")
        design.undo_action.trigger()
        self.assertTrue(design.project.shapes[0].text.path, "each step is one undo")

    def test_a_pixscan_photo_is_placed_at_true_size_and_not_cut(self):
        from tests.test_pixscan import photograph
        from cutline import pixscan

        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        good = Path(folder.name) / "mat.png"
        photograph(pixscan.MATS[2]).save(good)
        blank = Path(folder.name) / "blank.png"
        # White, as the GTK test's: a new QImage holds whatever memory it got, which
        # can read as marks (it failed once in five runs of its batch on the merged tree).
        image = QImage(400, 300, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        image.save(str(blank))
        design = self.editor()
        with mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(blank), "")):
            design.import_pixscan()
        self.assertEqual(design.project.shapes, ())
        self.assertIn("No PixScan markers", design.status.text())
        with mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(good), "")):
            design.import_pixscan()
        photo, = design.project.shapes
        self.assertEqual((photo.kind, photo.width, photo.height, photo.action), ("Sticker", 275, 215, "None"))
        self.assertEqual(design.selection(), (0,))
        self.assertIn("PixScan mat 2", design.status.text())
        self.assertIn("not known yet", design.status.text())

    def test_replicate_works_from_its_panel(self):
        design = self.editor(editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 10, 10, 20, 20),)))
        design.select(())
        self.assertFalse(design.replicate_button.isEnabled())
        design.select((0,))
        design.columns.setValue(3)
        design.rows.setValue(1)
        design.x_gap.setValue(5)
        design.replicate_button.click()
        self.assertEqual([shape.x for shape in design.project.shapes], [10, 35, 60])

    def test_design_zoom_has_keyboard_shortcuts_scoped_to_the_editor(self):
        from PySide6.QtGui import QKeySequence
        design = self.editor()
        levels = []
        design.canvas.zoom_changed.connect(levels.append)
        for keys in ("Ctrl+=", "Ctrl+-", "Ctrl+0"):
            found = [a for a in design.actions() if QKeySequence(keys) in a.shortcuts()]
            self.assertEqual(len(found), 1, keys)
            self.assertEqual(found[0].shortcutContext(), qt_gui.Qt.ShortcutContext.WidgetWithChildrenShortcut)
            found[0].trigger()
        self.assertEqual(len(levels), 3)

    def test_a_long_checkbox_label_wraps_instead_of_being_clipped(self):
        design = self.editor()
        design.show()
        self.app.processEvents()
        caption = getattr(design.register, "caption", None)
        self.assertIsNotNone(caption, "the registration checkbox should carry a wrapping label")
        self.assertEqual(caption.text(), "Add registration marks")
        self.assertTrue(caption.wordWrap())
        self.assertEqual(design.register.accessibleName(), "Add registration marks")
        initial = design.register.isChecked()
        QTest.mouseClick(caption, Qt.MouseButton.LeftButton)
        self.assertEqual(design.register.isChecked(), not initial)
        design.register.setDisabled(True)
        self.assertFalse(caption.isEnabled())
        QTest.mouseClick(caption, Qt.MouseButton.LeftButton)
        self.assertEqual(design.register.isChecked(), not initial)

    def test_simplify_reduces_a_selected_path_without_an_error_message(self):
        curve = tuple((index / 24, (index / 24) ** 2) for index in range(25))
        project = editor_model.Project(279.4, 215.9, (
            editor_model.Shape("Path", 30, 30, 60, 60, points=curve, closed=False),))
        design = self.editor(project)
        design.select((0,))
        with mock.patch.object(design, "message") as message:
            design.convert_selection(True)
        message.assert_not_called()
        shape, = design.project.shapes
        self.assertLess(len(shape.points), len(curve))
        self.assertEqual(shape.kind, "Path")
        design.undo()
        self.assertEqual(len(design.project.shapes[0].points), len(curve))

    def test_simplifying_an_untraced_sticker_reports_instead_of_raising(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        image = Path(folder.name) / "art.png"
        make_image(image)
        placed = sticker_trace.place(image, 279.4, 215.9)
        design = self.editor(editor_model.Project(279.4, 215.9, (placed,)))
        design.select((0,))
        with mock.patch.object(design, "message") as message:
            design.convert_selection(True)
        message.assert_called_once()
        self.assertIn("Trace", message.call_args.args[0])

    def test_objects_rename_lock_and_group_hierarchy_survive_undo_and_reopen(self):
        # Row 0 of the panel is the layer the objects sit in, as in Illustrator's Layers panel.
        shapes = (
            editor_model.Shape("Rectangle", 20, 20, 40, 30, group=1),
            editor_model.Shape("Ellipse", 80, 20, 30, 30, group=1),
            editor_model.Shape("Rectangle", 140, 20, 30, 30),
        )
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.show()
        self.app.processEvents()
        # Group header + 2 indented children + 1 ungrouped shape = 4 visual rows.
        self.assertEqual(design.objects.count(), 5)
        self.assertIn("Group 1 (2 objects)", design.objects.item(1).text())

        # Collapsing the group hides its children while preserving selection.
        design.select((0, 1))
        design.toggle_group_collapsed(1)
        self.assertEqual(design.objects.count(), 3)
        self.assertEqual(design.selection(), (0, 1))
        design.toggle_group_collapsed(1)
        self.assertEqual(design.objects.count(), 5)

        # Rename and Undo/Redo.
        design.select((2,))
        design.rename_object("Outer Border")
        self.assertEqual(design.project.shapes[2].name, "Outer Border")
        self.assertIn("Outer Border", design.objects.item(4).text())
        design.undo()
        self.assertEqual(design.project.shapes[2].name, "")
        design.redo()
        self.assertEqual(design.project.shapes[2].name, "Outer Border")

        # Lock blocks numeric edit, transform, arrow nudge, and delete until unlocked.
        design.toggle_lock()
        self.assertTrue(design.project.shapes[2].locked)
        self.assertEqual(design.objects_lock.text(), "Unlock")
        before_x = design.project.shapes[2].x
        target_x = design.fields["x"].value() + 10
        design.fields["x"].setValue(target_x)
        design.transform_objects("right")
        QTest.keyClick(design.canvas, Qt.Key.Key_Right)
        design.delete()
        self.assertEqual(len(design.project.shapes), 3)
        self.assertEqual(design.project.shapes[2].x, before_x)
        self.assertEqual(design.project.shapes[2].rotation, 0)

        # Save and reopen preserves name, lock, and group hierarchy.
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        target = Path(folder.name) / "named-locked.scc-template"
        editor_model.save_project(target, design.project)
        reopened = editor_model.load_project(target)
        self.assertEqual(reopened, design.project)

        # Unlocking restores editing and supports Undo.
        design.toggle_lock()
        self.assertFalse(design.project.shapes[2].locked)
        design.set_reference(editor_model.REFERENCE_POINTS.index("Top left"))   # X is the left edge for this test
        design.fields["x"].setValue(before_x + 10)
        self.assertEqual(design.project.shapes[2].x, before_x + 10)
        design.undo()
        self.assertEqual(design.project.shapes[2].x, before_x)

        # Group visibility toggle hides all members in one undo step.
        design.objects.item(1).setCheckState(Qt.CheckState.Unchecked)
        self.assertEqual([s.visible for s in design.project.shapes[:2]], [False, False])
        design.undo()
        self.assertEqual([s.visible for s in design.project.shapes[:2]], [True, True])

    def test_second_pass_panel_rail_persistence_origin_grid_fit_and_distinguishable_names(self):
        # Row 0 of the panel is the layer the objects sit in, as in Illustrator's Layers panel.
        from cutline import config, graphtec, qt_design
        shapes = tuple(editor_model.Shape("Path", 10 + i * 20, 20, 63, 88,
                                          points=((0, 0), (1, 0), (1, 1), (0, 1))) for i in range(8))
        design = self.editor(editor_model.Project(279.4, 215.9, shapes, guides=(("h", 50.0), ("v", 100.0))))
        design.resize(1210, 800)
        design.show()
        self.app.processEvents()

        # Eight identical shapes are individually identifiable in Objects.
        labels = [design.objects.item(i).text() for i in range(1, 9)]
        self.assertEqual(len(set(labels)), 8)
        self.assertTrue(labels[0].startswith("Path 1 · 63 × 88"))
        self.assertTrue(labels[7].startswith("Path 8 · 63 × 88"))

        # Direct Eye and Lock icon clicks on a row toggle visibility and lock.
        design.toggle_item_visibility(design.objects.item(1))
        self.assertFalse(design.project.shapes[0].visible)
        design.toggle_item_visibility(design.objects.item(1))
        self.assertTrue(design.project.shapes[0].visible)
        design.toggle_item_lock(design.objects.item(2))
        self.assertTrue(design.project.shapes[1].locked)
        design.toggle_item_lock(design.objects.item(2))
        self.assertFalse(design.project.shapes[1].locked)

        # Inline rename commits custom name cleanly.
        design.commit_inline_rename(design.objects.item(1), "Hero Card")
        self.assertEqual(design.project.shapes[0].name, "Hero Card")

        # Interactive 3x3 OriginGrid updates rotation center.
        design.select((0,))
        design.origin_grid.select(0.0, 0.0, emit=True)
        self.assertIsNotNone(design.canvas.rotation_center)
        self.assertAlmostEqual(design.canvas.rotation_center[0], design.project.shapes[0].x, places=3)

        # Distinct fit actions (Fit to Page, Fit to Mat, Fit to Selection) all adjust view cleanly.
        design.canvas.fit_mat()
        mat_scale = design.canvas.transform().m11()
        design.canvas.fit_page()
        page_scale = design.canvas.transform().m11()
        design.canvas.fit_selection()
        sel_scale = design.canvas.transform().m11()
        self.assertGreater(sel_scale, page_scale)
        self.assertGreater(page_scale, 0)
        self.assertGreater(mat_scale, 0)

        # Units switch between mm and in, and sidebar/panel arrangement persists across sessions.
        design.set_unit("in")
        self.assertEqual(design.unit, "in")
        self.assertIn("in", design.status.text())
        design.set_sidebar_visible(False)
        saved = config.load_design_ui()
        self.assertEqual(saved["units"], "in")
        self.assertTrue(saved["sidebar_collapsed"])

        reopened = qt_design.Design(editor_model.Project(279.4, 215.9, shapes),
                                    graphtec.device_by_name("Silhouette Cameo 4"), lambda: None, lambda *_a: None)
        self.addCleanup(reopened.deleteLater)
        self.assertEqual(reopened.unit, "in")
        self.assertFalse(reopened.sidebar.isVisible())

    def test_third_pass_toolbar_compactness_splitter_behavior_page_focus_and_precision(self):
        # Row 0 of the panel is the layer the objects sit in, as in Illustrator's Layers panel.
        from cutline import config, qt_design

        shapes = (
            editor_model.Shape("Rounded rectangle", 11.853, 19.304, 62.992, 87.969, radius=3.0),
            editor_model.Shape("Rectangle", 90.0, 19.304, 63.0, 88.0, action="None"),
        )
        design = self.editor(editor_model.Project(279.4, 215.9, shapes))
        design.resize(1920, 1080)
        design.show()
        design.select((0,))
        self.app.processEvents()

        # Contextual transformation controls stay compact and adjacent even on 1920px wide screens.
        x_box = design.context_fields["x"].geometry()
        rot_box = design.context_fields["rotation"].geometry()
        self.assertLess(rot_box.right() - x_box.left(), 620)
        self.assertEqual(design.fields["x"].decimals(), 3)
        self.assertEqual(design.context_fields["x"].decimals(), 3)

        # Aspect ratio lock switch in Transform stays synced with toolbar lock button.
        design.lock_ratio.setChecked(True)
        self.assertTrue(design.context_lock_ratio.isChecked())
        design.context_lock_ratio.setChecked(False)
        self.assertFalse(design.lock_ratio.isChecked())

        # Content-driven default split hugs Transform without huge empty space, and respects manual override.
        sizes = design.sidebar.splitter.sizes()
        self.assertLess(sizes[0], 500)
        self.assertGreater(sizes[1], 400)
        design.sidebar.splitter.setSizes([310, sizes[0] + sizes[1] - 310])
        design._on_sidebar_split()
        self.assertTrue(config.load_design_ui()["sidebar_split_user"])
        pinned = design.sidebar.splitter.sizes()[0]
        design.dock.open("align")
        self.app.processEvents()
        self.assertEqual(design.sidebar.splitter.sizes()[0], pinned)

        # Page Focus hides cutting mat view without changing physical project.mat or registration.
        orig_mat = design.project.mat
        design.page_focus.setChecked(True)
        self.assertFalse(design.show_mat.isChecked())
        self.assertEqual(design.project.mat, orig_mat)
        design.page_focus.setChecked(False)
        self.assertTrue(design.show_mat.isChecked())

        # Objects metadata preserves distinct cut action alongside visibility and lock.
        meta_none = design.objects.item(2).data(qt_design.OBJECT_META_ROLE)
        self.assertEqual(meta_none["action"], "None")
        self.assertTrue(meta_none["visible"])
        self.assertFalse(meta_none["locked"])
