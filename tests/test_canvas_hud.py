"""Tests for the Design canvas precision drag HUD and smart-snap guide lines."""

from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from cutline import canvas_hud, config, cutters, editor_model, geometry, graphtec

try:
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication
    from cutline import qt_design
except ImportError:
    qt_design = None

try:
    import cairo
    from cutline import gui
    from cutline.editor import Drag
    from gi.repository import Gdk
except ImportError:
    gui = None


_GTK_APP_SERIAL = 0


class TestCanvasHudFormatting(unittest.TestCase):
    def test_format_size_respects_mm_and_inches(self):
        self.assertEqual(canvas_hud.format_size(63.0, 88.0, "mm"), "63.0 × 88.0 mm")
        self.assertEqual(canvas_hud.format_size(63.0, 88.0, "in"), "2.48 × 3.46 in")
        self.assertEqual(canvas_hud.format_size(-12.34, 0.0, "mm"), "12.3 × 0.0 mm")

    def test_format_delta_respects_units_and_normalizes_negative_zero(self):
        self.assertEqual(canvas_hud.format_delta(12.5, -4.0, "mm"), "dX +12.5, dY -4.0 mm")
        self.assertEqual(canvas_hud.format_delta(25.4, -12.7, "in"), "dX +1.00, dY -0.50 in")
        self.assertEqual(canvas_hud.format_delta(-0.0001, 0.0, "mm"), "dX +0.0, dY +0.0 mm")

    def test_format_angle_and_radius(self):
        self.assertEqual(canvas_hud.format_angle(45.0), "45.0°")
        self.assertEqual(canvas_hud.format_angle(-15.25), "-15.2°")
        self.assertEqual(canvas_hud.format_angle(-0.001), "0.0°")
        self.assertEqual(canvas_hud.format_radius(3.0, "mm"), "R 3.0 mm")
        self.assertEqual(canvas_hud.format_radius(2.54, "in"), "R 0.10 in")
        self.assertEqual(canvas_hud.format_radius(-1.0, "mm"), "R 0.0 mm")


class TestSmartSnapGuides(unittest.TestCase):
    def test_snaps_to_nearby_edge_and_emits_alignment_guides(self):
        moving = geometry.Rect(10.6, 20.0, 30.0, 40.0)
        other = geometry.Rect(10.0, 80.0, 50.0, 20.0)
        result = canvas_hud.smart_snap_guides(moving, [other], threshold_mm=1.5)
        self.assertAlmostEqual(result.dx, -0.6, places=4)
        self.assertAlmostEqual(result.dy, 0.0, places=4)
        self.assertEqual(result.vertical, ((10.0, 20.0, 100.0),))
        self.assertEqual(result.horizontal, ())

    def test_snaps_centers_and_ignores_distant_targets(self):
        moving = geometry.Rect(20.0, 30.8, 20.0, 20.0)  # center (30.0, 40.8)
        other = geometry.Rect(70.0, 35.0, 20.0, 10.0)   # center (80.0, 40.0)
        snapped = canvas_hud.smart_snap_guides(moving, [other], threshold_mm=1.0)
        self.assertAlmostEqual(snapped.dx, 0.0, places=4)
        self.assertAlmostEqual(snapped.dy, -0.8, places=4)
        self.assertEqual(snapped.vertical, ())
        self.assertEqual(snapped.horizontal, ((40.0, 20.0, 90.0),))

        distant = canvas_hud.smart_snap_guides(moving, [other], threshold_mm=0.2)
        self.assertEqual(distant, canvas_hud.SnapGuides(0.0, 0.0, (), ()))

    def test_page_center_and_exact_alignment_emit_guides(self):
        moving = geometry.Rect(90.0, 50.0, 20.0, 20.0)  # centered on x=100
        result = canvas_hud.smart_snap_guides(moving, [], threshold_mm=0.05, page_size=(200.0, 150.0))
        self.assertAlmostEqual(result.dx, 0.0, places=4)
        self.assertEqual(result.vertical, ((100.0, 0.0, 150.0),))
        self.assertEqual(result.horizontal, ())

    def test_hud_position_flips_and_clamps_inside_viewport(self):
        px, py = canvas_hud.hud_position(100, 100, 90, 24, 600, 400, inset_left=24, inset_top=24)
        self.assertEqual((px, py), (116, 118))
        # Near bottom-right corner: flips above and left of the anchor.
        fx, fy = canvas_hud.hud_position(590, 390, 90, 24, 600, 400, inset_left=24, inset_top=24)
        self.assertLessEqual(fx + 90, 592)
        self.assertLessEqual(fy + 24, 392)
        # Near top-left corner: stays clear of the ruler band.
        cx, cy = canvas_hud.hud_position(0, 0, 90, 24, 600, 400, inset_left=24, inset_top=24)
        self.assertGreaterEqual(cx, 32)
        self.assertGreaterEqual(cy, 32)


@unittest.skipUnless(qt_design is not None, "PySide6 is required")
class TestQtCanvasHud(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = mock.patch.object(config, "CONFIG_DIR", Path(folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        shapes = (
            editor_model.Shape("Rounded rectangle", 10.0, 20.0, 30.0, 40.0, radius=4.0),
            editor_model.Shape("Rectangle", 10.0, 80.0, 50.0, 20.0),
        )
        project = editor_model.Project(279.4, 215.9, shapes)
        device = graphtec.device_by_name("Silhouette Cameo 4")
        self.design = qt_design.Design(project, device, lambda *_: None, lambda *_: None)
        self.addCleanup(self.design.deleteLater)
        self.canvas = self.design.canvas
        self.design.select((0,))

    def _render_canvas(self):
        image = QImage(320, 240, QImage.Format.Format_ARGB32)
        image.fill(0)
        self.canvas.viewport().render(image)
        return image

    def test_qt_move_smart_snap_guides_and_hud_lifecycle(self):
        self.design.smart_snap.setChecked(True)
        self.canvas.start = QPointF(25.0, 40.0)
        self.canvas.edit = "move"
        self.canvas.active = (0,)
        self.canvas.dragging = True
        self.canvas.pointer = QPointF(25.5, 45.0)
        self.canvas.update_drag(QPointF(25.5, 45.0))

        vertical, _horizontal = self.canvas.snap_guides
        self.assertTrue(any(abs(x - 10.0) < 1e-3 for x, _, _ in vertical))
        hud = self.canvas.hud_text_and_anchor()
        self.assertIsNotNone(hud)
        self.assertEqual(hud[0], "dX +0.0, dY +5.0 mm")
        self._render_canvas()

        # Ending or canceling the drag clears both guides and HUD.
        self.canvas.cancel()
        self.assertEqual(self.canvas.snap_guides, ((), ()))
        self.assertIsNone(self.canvas.hud_text_and_anchor())

    def test_qt_hud_formats_rotate_scale_radius_and_draw(self):
        self.canvas.dragging = True
        self.canvas.active = (0,)
        self.canvas.draft = self.design.history.current.shapes

        self.canvas.edit = "rotate"
        self.canvas.angle = 30.0
        self.assertEqual(self.canvas.hud_text_and_anchor()[0], "30.0°")

        self.canvas.edit = "scale"
        self.assertEqual(self.canvas.hud_text_and_anchor()[0], "30.0 × 40.0 mm")

        self.canvas.edit = "radius"
        self.assertEqual(self.canvas.hud_text_and_anchor()[0], "R 4.0 mm")

        self.canvas.edit = "draw"
        drawn = editor_model.Shape("Rectangle", 5.0, 5.0, 25.4, 50.8)
        self.canvas.draft = self.design.history.current.shapes + (drawn,)
        self.design.set_unit("in")
        self.assertEqual(self.canvas.hud_text_and_anchor()[0], "1.00 × 2.00 in")
        self._render_canvas()


@unittest.skipUnless(gui is not None, "GTK and PyGObject are required")
class TestGtkCanvasHud(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = mock.patch.object(config, "CONFIG_DIR", Path(folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_gtk_draw_with_hud_and_snap_guides(self):
        if not gui.Gtk.init_check() or Gdk.Display.get_default() is None:
            self.skipTest("a display is required to create GTK widgets")
        gui.Adw.init()
        global _GTK_APP_SERIAL
        _GTK_APP_SERIAL += 1
        app = gui.Adw.Application(
            application_id=f"org.printing.CanvasHudTest.Run{_GTK_APP_SERIAL}",
            flags=gui.Gio.ApplicationFlags.NON_UNIQUE,
        )
        self.assertTrue(app.register(None))
        with mock.patch.object(gui.transport, "usb_endpoints", return_value=[]), \
                mock.patch.object(gui.transport, "open_transport",
                                  side_effect=gui.transport.NotFound("offline test")), \
                mock.patch.object(cutters, "wireless_choices", return_value={}):
            window = gui.Window(app)
            self.addCleanup(window.destroy)
            window.design.dock_top.select("properties")
            self.assertFalse(window.send_open)
            editor = window.design
            self.assertIsNotNone(editor)
            shapes = (
                editor_model.Shape("Rounded rectangle", 10.0, 20.0, 30.0, 40.0, radius=3.5),
                editor_model.Shape("Rectangle", 10.0, 80.0, 50.0, 20.0),
            )
            editor.history.commit(replace(editor.project, shapes=shapes))
            editor.smart_snap.set_active(True)
            moved = editor_model.move(shapes, (0,), 0.0, 5.0)
            editor.draft = replace(editor.project, shapes=moved)
            editor.drag = Drag("move", 25.0, 40.0, 2.0, indices=(0,))
            editor.canvas.pointer = (140.0, 120.0)

            hud = editor.canvas.hud_text_and_anchor(20.0, 20.0, 2.0)
            self.assertIsNotNone(hud)
            self.assertEqual(hud[0], "dX +0.0, dY +5.0 mm")

            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 640, 480)
            cr = cairo.Context(surface)
            editor.canvas.draw(editor.canvas, cr, 640, 480)

            editor.drag = Drag("rotate", 25.0, 40.0, 2.0, indices=(0,), angle=45.0)
            self.assertEqual(editor.canvas.hud_text_and_anchor(20.0, 20.0, 2.0)[0], "45.0°")

            editor.drag = Drag("radius", 25.0, 40.0, 2.0, indices=(0,))
            self.assertEqual(editor.canvas.hud_text_and_anchor(20.0, 20.0, 2.0)[0], "R 3.5 mm")

            editor.drag = Drag("scale", 25.0, 40.0, 2.0, indices=(0,))
            self.assertEqual(editor.canvas.hud_text_and_anchor(20.0, 20.0, 2.0)[0], "30.0 × 40.0 mm")

            drawn = editor_model.Shape("Rectangle", 5.0, 5.0, 25.4, 50.8)
            editor.draft = replace(editor.project, shapes=shapes + (drawn,))
            editor.drag = Drag("Rectangle", 5.0, 5.0, 2.0)
            editor.unit = "in"
            self.assertEqual(editor.canvas.hud_text_and_anchor(20.0, 20.0, 2.0)[0], "1.00 × 2.00 in")
            editor.canvas.draw(editor.canvas, cr, 640, 480)

            editor.cancel_drag()
            self.assertIsNone(editor.canvas.hud_text_and_anchor(20.0, 20.0, 2.0))
