"""Focused tests for Qt canvas visual cues (ticks and unclipped overflow)."""

import os
from types import SimpleNamespace
import unittest

from cutline import job, sheet

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QBuffer, QRectF
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtWidgets import QApplication, QGraphicsLineItem, QGraphicsPathItem, QGraphicsScene
    from cutline import qt_canvas
except ImportError:
    qt_canvas = None


@unittest.skipIf(qt_canvas is None, "PySide6 is unavailable")
class QtCanvasCuesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_tick_style_distinguishes_half_and_full_units(self):
        self.assertGreater(qt_canvas.FULL_UNIT_TICK_PX, qt_canvas.HALF_UNIT_TICK_PX)
        self.assertEqual(qt_canvas.HALF_UNIT_TICK_PX, 4.0)
        self.assertEqual(qt_canvas.FULL_UNIT_TICK_PX, 8.0)

        full_color = QColor("#303840")
        half_color = QColor("#707880")
        self.assertEqual(qt_canvas.mat_tick_style(1, full_color, half_color), (4.0, half_color))
        self.assertEqual(qt_canvas.mat_tick_style(2, full_color, half_color), (8.0, full_color))
        self.assertEqual(qt_canvas.mat_tick_style(3, full_color, half_color), (4.0, half_color))

    def test_draw_mat_ticks_and_offscreen_preview_render_unclipped(self):
        scene = QGraphicsScene()
        full_color = QColor("#303840")
        half_color = QColor("#707880")
        qt_canvas.draw_mat_ticks(scene, 50.8, 30.0, full_color, half_color)
        lines = [item.line() for item in scene.items() if isinstance(item, QGraphicsLineItem)]
        lengths = sorted({round(max(line.dx(), line.dy()), 3) for line in lines})
        self.assertEqual(lengths, [4.0, 8.0])

        preview = qt_canvas.Preview()
        preview.resize(320, 240)
        preview.set_page_bounds(QRectF(0, 0, 100, 100))
        overflow = SimpleNamespace(points=((120.0, 10.0), (150.0, 10.0), (150.0, 40.0)), closed=True)
        item = qt_canvas.draw_path(preview.scene(), overflow, qt_canvas.pen("#15784e"))
        self.assertIsInstance(item, QGraphicsPathItem)
        self.assertTrue(item.isVisible())
        self.assertFalse(preview.sceneRect().contains(item.boundingRect()))

        image = QImage(320, 240, QImage.Format.Format_ARGB32)
        painter = QPainter(image)
        try:
            preview.render(painter)
        finally:
            painter.end()
        preview.close()
        preview.deleteLater()

    def marked_sheet(self):
        """A job and a report on its print: the first mark in place, the second missing."""
        plan = job.build()
        marks = plan.marks
        square, ell = marks.square, marks.ells[0]
        found = [sheet.FoundMark("top-left square", (square.x, square.y), (square.x, square.y), square, "square", square.w),
                 sheet.FoundMark("top-right L", (ell.corner_x, ell.corner_y), None, None, "ell", ell.length)]
        size = plan.grid.sheet_w_mm, plan.grid.sheet_h_mm
        return plan, sheet.SheetReport("print.pdf", 1, *size, 200, found)

    def test_a_missing_mark_is_flagged_on_the_sheet(self):
        plan, report = self.marked_sheet()
        preview = qt_canvas.Preview()
        blank = QImage(20, 20, QImage.Format.Format_RGB32)
        blank.fill(QColor("white"))
        data = QBuffer()
        data.open(QBuffer.OpenModeFlag.WriteOnly)
        blank.save(data, "PNG")
        preview.show_job(plan)
        preview.show_pdf(bytes(data.data()), (report.page_w_mm, report.page_h_mm), report)
        badges = {item.good: item for item in preview.scene().items() if isinstance(item, qt_canvas.MarkBadge)}
        self.assertEqual(set(badges), {True, False})
        self.assertGreater(badges[False].x(), badges[True].x())
        preview.deleteLater()
