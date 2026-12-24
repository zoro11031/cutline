"""Focused tests for GTK canvas visual cues (half-unit and full-unit mat border ticks)."""

from io import BytesIO, StringIO
import unittest

from cutline import importer, job, sheet, ui_tokens

try:
    import cairo
    from cutline import editor_canvas, gui
except ImportError:
    cairo = None
    editor_canvas = None
    gui = None


SAMPLE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="80mm" viewBox="0 0 100 80">'
    '<rect x="20" y="20" width="30" height="20" fill="none" stroke="#000"/>'
    '</svg>'
)


@unittest.skipIf(gui is None or cairo is None, "GTK, PyGObject, and pycairo are required")
class GtkCanvasCuesTests(unittest.TestCase):
    def test_tick_style_distinguishes_half_and_full_units(self):
        self.assertGreater(editor_canvas.FULL_UNIT_TICK_PX, editor_canvas.HALF_UNIT_TICK_PX)
        self.assertEqual(editor_canvas.HALF_UNIT_TICK_PX, 4.0)
        self.assertEqual(editor_canvas.FULL_UNIT_TICK_PX, 8.0)

        full_color = (0.2, 0.22, 0.25, 1.0)
        half_color = (0.2, 0.22, 0.25, 0.55)
        self.assertEqual(editor_canvas.mat_tick_style(1, full_color, half_color), (4.0, half_color))
        self.assertEqual(editor_canvas.mat_tick_style(2, full_color, half_color), (8.0, full_color))
        self.assertEqual(editor_canvas.mat_tick_style(3, full_color, half_color), (4.0, half_color))

    def test_draw_mat_ticks_renders_distinct_half_and_full_ticks(self):
        scale = 4
        width_mm, height_mm = 50.8, 30.0
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(width_mm * scale), int(height_mm * scale))
        cr = cairo.Context(surface)
        cr.set_source_rgb(1.0, 1.0, 1.0)
        cr.paint()
        cr.scale(scale, scale)

        full_color = (0.1, 0.1, 0.1, 1.0)
        half_color = (0.1, 0.1, 0.1, 0.4)
        editor_canvas.draw_mat_ticks(cr, width_mm, height_mm, full_color, half_color, hair=1.0 / scale)
        surface.flush()
        data, stride = surface.get_data(), surface.get_stride()

        def pixel_rgb(x_mm, y_mm):
            px = min(surface.get_width() - 1, max(0, int(round(x_mm * scale))))
            py = min(surface.get_height() - 1, max(0, int(round(y_mm * scale))))
            best = (255, 255, 255)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    nx = min(surface.get_width() - 1, max(0, px + dx))
                    ny = min(surface.get_height() - 1, max(0, py + dy))
                    pos = ny * stride + nx * 4
                    rgb = tuple(data[pos:pos + 3])
                    if sum(rgb) < sum(best):
                        best = rgb
            return best

        # Top edge: 12.7 mm is half-unit (4 mm), 25.4 mm is full-unit (8 mm).
        self.assertLess(max(pixel_rgb(12.7, 2.0)), 220)
        self.assertEqual(pixel_rgb(12.7, 6.0), (255, 255, 255))
        self.assertLess(max(pixel_rgb(25.4, 6.0)), 100)
        # Full-unit tick is darker than half-unit tick.
        self.assertLess(pixel_rgb(25.4, 2.0)[0], pixel_rgb(12.7, 2.0)[0])

        # Left edge: 12.7 mm is half-unit (4 mm), 25.4 mm is full-unit (8 mm).
        self.assertLess(max(pixel_rgb(2.0, 12.7)), 220)
        self.assertEqual(pixel_rgb(6.0, 12.7), (255, 255, 255))
        self.assertLess(max(pixel_rgb(6.0, 25.4)), 100)

    def test_send_preview_draw_sheet_includes_mat_ticks(self):
        art = importer.load_svg(StringIO(SAMPLE_SVG))
        plan = job.build(imported=art, use_document_page=True, registration=False)
        self.assertFalse(plan.blocked)

        preview = gui.Preview()
        preview.set_job(plan)
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 1000, 800)
        cr = cairo.Context(surface)
        preview.draw_sheet(cr, 1000, 800)
        surface.flush()
        data, stride = surface.get_data(), surface.get_stride()

        def pixel_luma(x_mm, y_mm):
            px, py = map(int, map(round, cr.user_to_device(x_mm, y_mm)))
            best = 255.0
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    nx = min(surface.get_width() - 1, max(0, px + dx))
                    ny = min(surface.get_height() - 1, max(0, py + dy))
                    pos = ny * stride + nx * 4
                    luma = sum(data[pos:pos + 3]) / 3.0
                    if luma < best:
                        best = luma
            return best

        # White paper interior away from ticks vs full-unit tick at x=25.4, y=6.0 vs half-unit at x=12.7, y=6.0.
        self.assertGreater(pixel_luma(12.7, 6.0), 250.0)
        self.assertLess(pixel_luma(25.4, 6.0), 220.0)
        self.assertLess(pixel_luma(12.7, 2.0), 240.0)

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
        png = BytesIO()
        blank = cairo.ImageSurface(cairo.FORMAT_RGB24, 20, 20)
        cr = cairo.Context(blank)
        cr.set_source_rgb(1, 1, 1)
        cr.paint()
        blank.write_to_png(png)
        preview = gui.Preview()
        preview.set_job(plan)
        preview.set_sheet(report)
        preview.set_pdf(png.getvalue(), report.page_w_mm, report.page_h_mm)
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 1000, 800)
        cr = cairo.Context(surface)
        preview.draw_sheet(cr, 1000, 800)
        surface.flush()
        data, stride = surface.get_data(), surface.get_stride()
        for mark in report.marks:
            box, (right, down) = mark.expected_box, mark.outward
            x, y = cr.user_to_device(box.x2 if right > 0 else box.x, box.y)
            # Inside the badge's disc, left of its symbol.
            at = round(y + 11 * down) * stride + round(x + 11 * right - 7) * 4
            color = "#" + bytes(reversed(data[at:at + 3])).hex()
            self.assertEqual(color, ui_tokens.check_color(mark.matches))
