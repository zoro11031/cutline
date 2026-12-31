"""Design page, mat, registration overlay and live drawing feedback."""

import base64
from functools import lru_cache
from io import BytesIO
import math

import cairo

from gi.repository import Adw, Gdk, Gtk

from . import (appearance, canvas_hud, editor_model, path_edit, perforation, sticker_print, sticker_trace, text_box,
               vector_regions)
from .design_tools import (DRAWING_TOOLS, HANDLE_ROTATE_MODES, HANDLE_SCALE_MODES, PREVIEW_COLOR, TRANSFORM_MODES, TURN_RIGHT, UNSENT_OUTLINE_COLOR, grid_lines, radius_handle, ruler_scale,
                           rotation_handle, zoom_percent)


def fill_source(shape):
    """The fill as it prints: a color, Studio's linear gradient (0° runs left
    to right), or a pattern tiled from the shape's top-left corner."""
    box = editor_model.bounds((shape,))
    if shape.pattern:
        encoded, tile_mm = shape.pattern
        tile = _sticker_surface(base64.b64decode(encoded))
        source = cairo.SurfacePattern(tile)
        source.set_extend(cairo.EXTEND_REPEAT)
        scale = tile.get_width() / tile_mm
        matrix = cairo.Matrix(scale, 0, 0, scale, -box.x * scale, -box.y * scale)
        source.set_matrix(matrix)
        return source
    if shape.gradient:
        color, angle = shape.gradient
        cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        corners = [x * cos + y * sin for x in (box.x, box.x2) for y in (box.y, box.y2)]
        offset = (max(corners) - min(corners)) / 2
        center_x, center_y = box.x + box.w / 2, box.y + box.h / 2
        source = cairo.LinearGradient(center_x - cos * offset, center_y - sin * offset,
                                      center_x + cos * offset, center_y + sin * offset)
        source.add_color_stop_rgb(0, *_rgb(shape.fill))
        source.add_color_stop_rgb(1, *_rgb(color))
        return source
    return cairo.SolidPattern(*_rgb(shape.fill))


@lru_cache(maxsize=4)
def _sticker_surface(png):
    return cairo.ImageSurface.create_from_png(BytesIO(png))


@lru_cache(maxsize=8)
def _trace_overlay(sticker, area, threshold, high_pass, smoothing):
    """Studio paints what Trace will outline in yellow; cached per setting."""
    return cairo.ImageSurface.create_from_png(BytesIO(
        sticker_trace.preview_png(sticker, area, threshold, high_pass, smoothing)))


def _rgb(value):
    return tuple(int(value[i:i+2], 16) / 255 for i in (1, 3, 5))


def draw_strokes(context, strokes):
    for first, *rest in strokes:
        context.move_to(*first)
        for point in rest:
            context.line_to(*point)
    context.stroke()


def rounded_rectangle(cr, x, y, width, height, radius):
    radius = max(0.0, min(radius, width / 2, height / 2))
    cr.new_sub_path()
    cr.arc(x + width - radius, y + radius, radius, -math.pi / 2, 0)
    cr.arc(x + width - radius, y + height - radius, radius, 0, math.pi / 2)
    cr.arc(x + radius, y + height - radius, radius, math.pi / 2, math.pi)
    cr.arc(x + radius, y + radius, radius, math.pi, 3 * math.pi / 2)
    cr.close_path()


def draw_icon(context, tool):
    """Draw a Tool's icon in the context's color, on the 24-unit grid: its strokes
    with a round pen of each stroke's width, then its solid parts."""
    context.set_line_cap(cairo.LINE_CAP_ROUND)
    context.set_line_join(cairo.LINE_JOIN_ROUND)
    for stroke, width in tool.pens():
        context.set_line_width(width)
        draw_strokes(context, (stroke,))
    source = context.get_source()
    for polygon, alpha in tool.fills:
        context.push_group()
        context.set_source(source)
        (first, *rest) = polygon
        context.move_to(*first)
        for point in rest:
            context.line_to(*point)
        context.close_path()
        context.fill()
        context.pop_group_to_source()
        context.paint_with_alpha(alpha)
        context.set_source(source)


def _grid(cr, width, height, spacing):
    for index in range(1, math.ceil(width / spacing)):
        x = index * spacing
        cr.move_to(x, 0)
        cr.line_to(x, height)
    for index in range(1, math.ceil(height / spacing)):
        y = index * spacing
        cr.move_to(0, y)
        cr.line_to(width, y)
    cr.stroke()


HALF_UNIT_TICK_PX = 4.0
FULL_UNIT_TICK_PX = 8.0


def mat_tick_style(index, full_color, half_color):
    """Return (length_px, color) with longer, darker ticks on full units."""
    if index % 2 == 0:
        return FULL_UNIT_TICK_PX, full_color
    return HALF_UNIT_TICK_PX, half_color


def draw_mat_ticks(cr, width, height, full_color, half_color, *, step_mm=12.7, px_mm=1.0, hair=1.0):
    """Draw half-unit and full-unit ruler ticks along the top and left mat edges."""
    if step_mm <= 0 or px_mm <= 0:
        return
    cr.save()
    cr.set_line_width(hair)
    for is_full, target in ((True, full_color), (False, half_color)):
        rgba = (*target, 1.0) if len(target) == 3 else target
        cr.set_source_rgba(*rgba)
        index = 1
        while index * step_mm < width:
            length, _ = mat_tick_style(index, full_color, half_color)
            if (index % 2 == 0) == is_full:
                x = index * step_mm
                cr.move_to(x, 0.0)
                cr.line_to(x, length * px_mm)
            index += 1
        index = 1
        while index * step_mm < height:
            length, _ = mat_tick_style(index, full_color, half_color)
            if (index % 2 == 0) == is_full:
                y = index * step_mm
                cr.move_to(0.0, y)
                cr.line_to(length * px_mm, y)
            index += 1
        cr.stroke()
    cr.restore()


def draw_feed_arrow(cr, width, color, unit=1):
    center = width / 2
    cr.set_source_rgb(*color)
    cr.move_to(center, -11 * unit)
    for dx, y in ((5, -6), (2, -6), (2, -2), (-2, -2), (-2, -6), (-5, -6)):
        cr.line_to(center + dx * unit, y * unit)
    cr.close_path()
    cr.fill()


LINE_JOINS = {'corner': cairo.LINE_JOIN_MITER, 'round': cairo.LINE_JOIN_ROUND}
LINE_ENDS = {'flat': cairo.LINE_CAP_BUTT, 'square': cairo.LINE_CAP_SQUARE, 'round': cairo.LINE_CAP_ROUND}


class DesignCanvas(Gtk.DrawingArea):
    def __init__(self, editor):
        super().__init__(hexpand=True, vexpand=True, focusable=True)
        self.editor = editor
        self.zoom = 1.0
        self.pan = (0.0, 0.0)
        self.pointer = None
        # Views that lie over this canvas with its camera (Send's preview): redrawn with it.
        self.followers = []
        self.set_draw_func(self.draw)
        move = Gtk.GestureDrag(button=1)
        self.connect('resize', self.show_zoom)
        move.connect('drag-begin', editor.drag_begin)
        move.connect('drag-update', editor.drag_update)
        move.connect('drag-end', editor.drag_end)
        move.connect('cancel', editor.cancel_drag)
        self.add_controller(move)
        points = Gtk.GestureClick(button=1)
        points.connect('pressed', editor.pick_polygon_point)
        self.add_controller(points)
        context = Gtk.GestureClick(button=3)
        context.connect('pressed', editor.point_context)
        self.add_controller(context)
        pan = Gtk.GestureDrag(button=2)
        pan.connect('drag-begin', lambda *_: setattr(self, 'pan_start', self.pan))
        pan.connect('drag-update', self.pan_update)
        self.add_controller(pan)
        keyboard = Gtk.EventControllerKey()
        keyboard.connect('key-pressed', editor.canvas_key)
        keyboard.connect('key-released', editor.canvas_key_released)
        self.add_controller(keyboard)
        focus = Gtk.EventControllerFocus()
        focus.connect('leave', lambda *_: editor.release_pan())
        self.add_controller(focus)
        pointer = Gtk.EventControllerMotion()
        pointer.connect('motion', self.track_pointer)
        pointer.connect('leave', lambda *_: setattr(self, 'pointer', None))
        self.add_controller(pointer)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect('scroll', self.scroll_zoom)
        self.add_controller(scroll)

    RULER_BAND = 24
    ZOOM_LIMITS = 0.25, 8.0     # times the zoom that fits the sheet

    def queue_draw(self):
        """Redraw, and with the canvas whatever lies over it: every change of zoom, pan, page or
        mat comes through here, so a view sharing this camera never shows another."""
        super().queue_draw()
        for follower in self.followers:
            follower.queue_draw()

    def fit_rect(self, x, y, width, height):
        """Fit a rectangle of the page's millimeters in the view: Send's Fit Preview."""
        self._fit_box(x, y, width, height, pad_ratio=0.05)

    def track_pointer(self, _motion, x, y):
        self.pointer = (x, y)
        if self.editor.show_rulers.get_active() or self.editor.crosshairs.get_active():
            self.queue_draw()

    def scroll_zoom(self, controller, _dx, dy):
        if not dy or not (controller.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK):
            return False
        self.zoom_by(1.25 if dy < 0 else 1 / 1.25, self.pointer)
        return True

    def zoom_by(self, factor, anchor=None):
        width, height = self.get_width(), self.get_height()
        px, py = anchor if anchor is not None else (width / 2, height / 2)
        x, y, scale = self.viewport(width, height)
        paper_x, paper_y = (px - x) / scale, (py - y) / scale
        self.zoom = max(self.ZOOM_LIMITS[0], min(self.ZOOM_LIMITS[1], self.zoom * factor))
        x, y, scale = self.viewport(width, height)
        self.pan = (self.pan[0] + px - x - paper_x * scale,
                    self.pan[1] + py - y - paper_y * scale)
        self.show_zoom()
        self.queue_draw()

    def pan_update(self, _gesture, x, y):
        self.pan = self.pan_start[0] + x, self.pan_start[1] + y
        self.queue_draw()

    def _fit_box(self, bx, by, bw, bh, pad_ratio=0.06):
        width, height = self.get_width(), self.get_height()
        if min(width, height) < 48 or bw <= 0 or bh <= 0:
            return
        band = self.RULER_BAND if self.editor.show_rulers.get_active() else 0
        avail_w = max(40, width - band - 24)
        avail_h = max(40, height - band - 24)
        _, _, base_scale = self.viewport(width, height)
        base_scale /= max(0.01, self.zoom)
        margin = max(4.0, max(bw, bh) * pad_ratio)
        desired = min(avail_w / (bw + 2 * margin), avail_h / (bh + 2 * margin))
        self.zoom = max(self.ZOOM_LIMITS[0], min(self.ZOOM_LIMITS[1], desired / max(0.01, base_scale)))
        self.pan = (0.0, 0.0)
        left, top, scale = self.viewport(width, height)
        cx = band + (width - band) / 2
        cy = band + (height - band) / 2
        self.pan = (cx - left - (bx + bw / 2) * scale,
                    cy - top - (by + bh / 2) * scale)
        self.show_zoom()
        self.queue_draw()

    def center_page(self):
        """Keep the zoom; bring the page to the middle of the area beside the rulers."""
        width, height = self.get_width(), self.get_height()
        band = self.RULER_BAND if self.editor.show_rulers.get_active() else 0
        x, y, scale = self.viewport(width, height)
        project = self.editor.project
        self.pan = (self.pan[0] + (width + band - project.width * scale) / 2 - x,
                    self.pan[1] + (height + band - project.height * scale) / 2 - y)
        self.queue_draw()

    def fit_page(self):
        project = self.editor.project
        self._fit_box(0, 0, project.width, project.height, pad_ratio=0.05)

    def fit_mat(self):
        mat = self.editor.mat_size
        if not mat:
            self.fit_page()
            return
        self._fit_box(-8, -13, mat[0] + 16, mat[1] + 21, pad_ratio=0.04)

    def fit_selection(self):
        indices = self.editor.selected_indices()
        if not indices:
            return
        box = editor_model.bounds(self.editor.project.shapes[i] for i in indices)
        self._fit_box(box.x, box.y, box.w, box.h, pad_ratio=0.08)

    def reveal_point(self, point):
        width, height = self.get_width(), self.get_height()
        if min(width, height) < 48:
            return
        left, top, scale = self.viewport(width, height)
        x, y = left + point[0] * scale, top + point[1] * scale
        self.pan = (self.pan[0] + min(width - 24, max(24, x)) - x,
                    self.pan[1] + min(height - 24, max(24, y)) - y)

    def show_zoom(self, *_args):
        """100% is actual size: the canvas draws in millimeters at 96 px per inch."""
        _, _, scale = self.viewport(max(1, self.get_width()), max(1, self.get_height()))
        self.editor.zoom_readout.set_label(f'{zoom_percent(scale)}%')
        with self.editor.zoom_slider.handler_block(self.editor.zoom_slid):
            self.editor.zoom_slider.set_value(math.log10(self.zoom))

    def viewport(self, width, height):
        project = self.editor.project
        mat = self.editor.mat_size if self.editor.show_mat.get_active() else None
        w, h = (max(a, b) for a, b in zip((project.width, project.height), mat or (0, 0)))
        band = self.RULER_BAND if self.editor.show_rulers.get_active() else 0
        avail_w = max(40, width - band - 48)
        avail_h = max(40, height - band - 52)
        scale = max(0.01, min(avail_w / w, avail_h / h)) * self.zoom
        return (band + (width - band - w * scale) / 2 + self.pan[0],
                band + (height - band - h * scale) / 2 + self.pan[1], scale)

    def draw_sheet(self, cr, width, height, scale):
        """The blank page, `width` × `height` mm at the origin of `cr`, on the cutting mat when
        the mat is shown. Send's preview draws its sheet with this too, so what lies under a cut
        preview is what lies under the design. Returns whether the mat, which carries the feed
        arrow, was drawn."""
        editor = self.editor
        dark = Adw.StyleManager.get_default().get_dark()
        mat = editor.mat_size if editor.show_mat.get_active() else None
        if mat:
            self.draw_mat(cr, *mat, scale, editor.show_mat_grid.get_active())
        # Studio's Reveal Cutting Mat: the mat shows through the paper.
        reveal = editor.reveal_mat.get_value() / 100 if mat and hasattr(editor, 'reveal_mat') else 0
        cr.set_source_rgba(1, 1, 1, 1 - reveal)
        cr.rectangle(0, 0, width, height)
        cr.fill_preserve()
        # The page's thin accent border, as the Craft apps draw it.
        cr.set_source_rgb(*appearance.rgb(appearance.canvas_colors(dark)['page_border']))
        cr.set_line_width(1.2 / scale)
        cr.stroke()
        return bool(mat)

    def draw(self, _area, cr, width, height):
        dark = Adw.StyleManager.get_default().get_dark()
        # The pasteboard follows the theme; the page, design and cut lines do not.
        cr.set_source_rgb(*appearance.rgb(appearance.canvas_colors(dark)['pasteboard']))
        cr.paint()
        editor = self.editor
        project = editor.project
        x, y, scale = self.viewport(width, height)
        w, h = project.width, project.height
        cr.save()
        cr.translate(x, y)
        cr.scale(scale, scale)

        self.draw_sheet(cr, w, h, scale)
        if editor.print_border.get_active():
            margin = editor.print_margin.get_value()
            if 2 * margin < min(w, h):
                cr.rectangle(margin, margin, w - 2 * margin, h - 2 * margin)
                cr.set_source_rgb(0.26, 0.45, 0.63)
                cr.set_dash([2, 1])
                cr.stroke()
                cr.set_dash([])
        if editor.show_grid.get_active():
            # Studio's grid, from the geometry Qt draws too. Too dense to see
            # at this zoom: widen the spacing and drop the minor lines.
            spacing = editor.grid_spacing.get_value()
            divisions = int(editor.grid_divisions.get_value())
            widen = max(1, math.ceil(4 / (spacing * scale)))
            if widen > 1 or spacing / divisions * scale < 4:
                divisions = 1
            style = ('square', 'isometric')[editor.grid_style.get_selected()]
            color = editor.grid_color.get_rgba()
            cr.set_line_width(max(0.5, 1 / scale) * 0.8)
            for major in (False, True):
                cr.set_source_rgba(color.red, color.green, color.blue, 1.0 if major else 0.35)
                for (x1, y1), (x2, y2), is_major in grid_lines(w, h, spacing * widen, divisions, style):
                    if is_major == major:
                        cr.move_to(x1, y1)
                        cr.line_to(x2, y2)
                cr.stroke()
        if (preview := getattr(editor, 'guide_preview', None)) is not None:
            orient, position = preview
            cr.save()
            cr.set_source_rgba(0.30, 0.39, 0.68, 0.95)
            cr.set_line_width(1.2 / scale)
            cr.set_dash([4 / scale, 3 / scale])
            if orient == 'h':
                cr.move_to(0, position)
                cr.line_to(w, position)
            else:
                cr.move_to(position, 0)
                cr.line_to(position, h)
            cr.stroke()
            cr.restore()
        if getattr(editor, 'show_guides', None) and editor.show_guides.get_active() and project.guides:
            cr.save()
            cr.set_source_rgba(0.30, 0.45, 0.72, 0.85)
            cr.set_line_width(1 / scale)
            cr.set_dash([4 / scale, 3 / scale])
            for orient, pos in project.guides:
                if orient == 'h' and 0 <= pos <= h:
                    cr.move_to(0, pos)
                    cr.line_to(w, pos)
                elif orient == 'v' and 0 <= pos <= w:
                    cr.move_to(pos, 0)
                    cr.line_to(pos, h)
            cr.stroke()
            cr.restore()
        if editor.show_cut_border.get_active() and (border := editor.cut_border):
            cr.rectangle(border.x, border.y, border.w, border.h)
            cr.set_source_rgba(0.81, 0.15, 0.15, 0.8)
            cr.set_line_width(1 / scale)
            cr.stroke()
        if (marks := editor.marks) is not None:
            self.draw_marks(cr, marks, scale)

        indices = editor.selected_indices()
        mode = editor.active_tool
        colors = editor_model.object_colors(project) if indices else ()
        for i, shape in enumerate(project.shapes):
            if editor_model.shown(project, shape):
                if shape.shadow:
                    self.draw_shadow(cr, shape)
                self.draw_shape(cr, shape, i in indices and colors[i], scale, dragging=editor.drag is not None)
        preview = editor.preview() if hasattr(editor, 'preview') else ()
        if preview:
            cr.save()
            cr.set_source_rgb(*_rgb(PREVIEW_COLOR))
            cr.set_line_width(1.5 / scale)
            cr.set_dash([4 / scale, 3 / scale])
            for shape in preview:
                for path in editor_model.preview_paths(shape):
                    if path.points:
                        cr.move_to(*path.points[0])
                        for point in path.points[1:]:
                            cr.line_to(*point)
                        if path.closed:
                            cr.close_path()
            cr.stroke()
            cr.restore()
        traced = editor.traced_image() if hasattr(editor, 'trace_preview') else None
        if traced is not None and editor.trace_preview.get_active() and 'trace' in editor.shown_panels():
            try:
                settings = editor.trace_settings()
                overlay = _trace_overlay(traced.sticker, settings['area'], settings['threshold'],
                                         settings['high_pass'], settings['smoothing'])
            except ValueError:
                overlay = None
            if overlay is not None:
                (x0, y0), (rx, ry), _, (bx, by) = traced.frame().points
                cr.save()
                cr.transform(cairo.Matrix((rx - x0) / overlay.get_width(), (ry - y0) / overlay.get_width(),
                                          (bx - x0) / overlay.get_height(), (by - y0) / overlay.get_height(), x0, y0))
                cr.set_source_surface(overlay, 0, 0)
                cr.paint()
                cr.restore()
        point_edit = mode == 'Point Edit' and len(indices) == 1
        # As in Illustrator, a selection on one layer is marked in that layer's color.
        mark = _rgb(editor_model.selection_color(project, indices, colors) or '#4c64ad') if indices else None
        if indices and not editor.drawing and not point_edit:
            box = editor_model.bounds(project.shapes[i] for i in indices)
            cr.rectangle(box.x, box.y, box.w, box.h)
            cr.set_source_rgba(*mark, 0.9)
            cr.set_line_width(1.2 / scale)
            cr.stroke()
        if mode in ('Select', *TRANSFORM_MODES) and not editor.drawing:
            drag = editor.drag
            handle = rotation_handle(project.shapes, indices, scale)
            if handle:
                if mode in HANDLE_SCALE_MODES:
                    self.draw_scale_handles(cr, handle, scale, mark)
                if mode in HANDLE_ROTATE_MODES:
                    self.draw_rotation_handle(cr, drag.rotation if drag and drag.rotation else handle,
                                              drag.angle if drag else 0, scale, mark)
            if mode in HANDLE_SCALE_MODES and (corner := radius_handle(project.shapes, indices)):
                # Studio's red control point: drag it to set the corner radius.
                cr.arc(corner[0], corner[1], 3.2 / scale, 0, 2 * math.pi)
                cr.set_source_rgb(0.88, 0.19, 0.25)
                cr.fill_preserve()
                cr.set_source_rgb(0.75, 0.12, 0.18)
                cr.set_line_width(1.2 / scale)
                cr.stroke()
            wrap = text_box.wrap_handle(project.shapes, indices, scale) if mode in HANDLE_SCALE_MODES else None
            if wrap:
                if wrap.frame:
                    for corner in wrap.frame:
                        cr.line_to(*corner)
                    cr.close_path()
                    cr.set_source_rgb(*_rgb(text_box.COLOR))
                    cr.set_line_width(1.2 / scale)
                    cr.set_dash((4 / scale, 3 / scale))
                    cr.stroke()
                    cr.set_dash(())
                cr.arc(*wrap.point, 5 / scale, 0, 2 * math.pi)
                cr.set_source_rgb(*_rgb(text_box.COLOR))
                cr.fill_preserve()
                cr.set_source_rgb(1, 1, 1)
                cr.set_line_width(1.2 / scale)
                cr.stroke()
        if point_edit:
            shape = project.shapes[indices[0]]
            if path_edit.editable(shape):
                outline = path_edit.nodes(shape)
                drag = editor.drag
                chosen = drag.node[2] if drag and drag.node else editor.active_node(shape)
                self.draw_nodes(cr, outline, chosen, scale)
        if editor.rotation_center:
            rx, ry = editor.rotation_center
            cr.save()
            cr.set_source_rgb(0.12, 0.54, 0.30)
            cr.set_line_width(1.4 / scale)
            cr.arc(rx, ry, 5 / scale, 0, math.tau)
            cr.stroke()
            cr.move_to(rx - 9 / scale, ry)
            cr.line_to(rx + 9 / scale, ry)
            cr.move_to(rx, ry - 9 / scale)
            cr.line_to(rx, ry + 9 / scale)
            cr.stroke()
            cr.restore()
        if editor.knife:
            (x1, y1), (x2, y2) = editor.knife
            cr.save()
            cr.set_source_rgb(0.82, 0.13, 0.18)
            cr.set_line_width(1.6 / scale)
            cr.set_dash([5 / scale, 3 / scale])
            cr.move_to(x1, y1)
            cr.line_to(x2, y2)
            cr.stroke()
            cr.restore()
        if len(editor.eraser_stroke) > 1:
            cr.save()
            cr.set_source_rgba(0.82, 0.13, 0.18, 0.30)
            cr.set_line_width(editor._from_unit(editor.eraser_size.get_value()))
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.move_to(*editor.eraser_stroke[0])
            for point in editor.eraser_stroke[1:]:
                cr.line_to(*point)
            cr.stroke()
            cr.restore()
        if editor.measurement:
            start, end = editor.measurement
            cr.save()
            cr.set_source_rgb(0.16, 0.36, 0.73)
            cr.set_line_width(1.5 / scale)
            cr.set_dash([5 / scale, 3 / scale])
            cr.move_to(*start)
            cr.line_to(*end)
            cr.stroke()
            cr.restore()
            self.draw_vertices(cr, (start, end), scale)
        if editor.polygon:
            points = editor.polygon
            cr.move_to(*points[0])
            handles = path_edit.from_clicks(points, closed=False).handles if editor.active_tool == "Curve" else ()
            for index, point in enumerate(points[1:], 1):
                if handles:
                    cr.curve_to(*handles[index - 1][1], *handles[index][0], *point)
                else:
                    cr.line_to(*point)
            cr.set_source_rgb(0.16, 0.36, 0.73)
            cr.set_line_width(1.3 / scale)
            cr.stroke()
            self.draw_vertices(cr, editor.polygon, scale)
        if (box := editor.marquee) is not None:
            cr.rectangle(box.x, box.y, box.w, box.h)
            cr.set_source_rgba(0.30, 0.39, 0.68, 0.16)
            cr.fill_preserve()
            cr.set_source_rgba(0.30, 0.39, 0.68, 0.88)
            cr.stroke()
        self.draw_snap_guides(cr, scale)
        cr.restore()
        if editor.crosshairs.get_active() and self.pointer is not None:
            # Lines through the pointer across the whole view, as Qt's Crosshairs.
            px, py = self.pointer
            cr.set_source_rgba(0.30, 0.39, 0.68, 0.55)
            cr.set_line_width(1)
            cr.move_to(round(px) + 0.5, 0)
            cr.line_to(round(px) + 0.5, height)
            cr.move_to(0, round(py) + 0.5)
            cr.line_to(width, round(py) + 0.5)
            cr.stroke()
        if editor.show_rulers.get_active():
            self.draw_rulers(cr, width, height, x, y, scale, dark, getattr(editor, 'unit', 'mm'))
        self.draw_hud(cr, width, height, x, y, scale, dark)

    def draw_snap_guides(self, cr, scale):
        editor = self.editor
        drag = getattr(editor, 'drag', None)
        draft = getattr(editor, 'draft', None)
        smart_snap = getattr(editor, 'smart_snap', None)
        if (drag is None or draft is None or drag.mode != 'move' or not drag.indices
                or not (smart_snap and smart_snap.get_active())):
            return
        moving = editor_model.bounds(draft.shapes[i] for i in drag.indices)
        others = [editor_model.bounds((shape,)) for i, shape in enumerate(draft.shapes)
                  if i not in drag.indices and editor_model.shown(draft, shape)]
        guides = draft.guides if getattr(editor, 'show_guides', None) and editor.show_guides.get_active() else ()
        snapped = canvas_hud.smart_snap_guides(
            moving, others, 6.0 / max(scale, 1e-6),
            page_size=(draft.width, draft.height),
            guides=guides,
        )
        if not snapped.vertical and not snapped.horizontal:
            return
        overshoot = 4.0 / scale
        cr.save()
        cr.set_source_rgba(0.84, 0.20, 0.52, 0.92)
        cr.set_line_width(1.15 / scale)
        cr.set_dash([4.0 / scale, 2.5 / scale])
        for gx, y1, y2 in snapped.vertical:
            cr.move_to(gx, y1 - overshoot)
            cr.line_to(gx, y2 + overshoot)
        for gy, x1, x2 in snapped.horizontal:
            cr.move_to(x1 - overshoot, gy)
            cr.line_to(x2 + overshoot, gy)
        cr.stroke()
        cr.restore()

    def hud_text_and_anchor(self, origin_x, origin_y, scale):
        editor = self.editor
        drag = getattr(editor, 'drag', None)
        draft = getattr(editor, 'draft', None)
        if drag is None or draft is None:
            return None
        base = editor.history.current.shapes
        unit = getattr(editor, 'unit', 'mm')
        if drag.mode == 'move' and drag.indices:
            dx = draft.shapes[drag.indices[0]].x - base[drag.indices[0]].x
            dy = draft.shapes[drag.indices[0]].y - base[drag.indices[0]].y
            text = canvas_hud.format_delta(dx, dy, unit)
            box = editor_model.bounds(draft.shapes[i] for i in drag.indices)
            fallback = (origin_x + box.x2 * scale, origin_y + box.y * scale)
        elif drag.mode in ('scale', 'stretch') and drag.indices:
            box = editor_model.bounds(draft.shapes[i] for i in drag.indices)
            text = canvas_hud.format_size(box.w, box.h, unit)
            fallback = (origin_x + box.x2 * scale, origin_y + box.y * scale)
        elif drag.mode == 'rotate':
            text = canvas_hud.format_angle(drag.angle)
            cx, cy = drag.rotation.center if drag.rotation else (drag.x, drag.y)
            fallback = (origin_x + cx * scale, origin_y + cy * scale)
        elif drag.mode == 'radius' and drag.indices:
            shape = draft.shapes[drag.indices[0]]
            text = canvas_hud.format_radius(shape.radius, unit)
            fallback = (origin_x + (shape.x + shape.radius) * scale, origin_y + shape.y * scale)
        elif drag.mode == 'wrap' and drag.indices:
            shape = draft.shapes[drag.indices[0]]
            text = canvas_hud.format_box_width(shape.text.wrap_mm, unit)
            fallback = (origin_x + (shape.x + shape.width) * scale, origin_y + shape.y * scale)
        elif drag.mode in DRAWING_TOOLS and len(draft.shapes) > len(base):
            box = editor_model.bounds((draft.shapes[-1],))
            text = canvas_hud.format_size(box.w, box.h, unit)
            fallback = (origin_x + box.x2 * scale, origin_y + box.y * scale)
        else:
            return None
        return text, (self.pointer if self.pointer is not None else fallback)

    @staticmethod
    def _rounded_rect(cr, x, y, w, h, radius):
        r = min(radius, w / 2, h / 2)
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()

    def draw_hud(self, cr, width, height, origin_x, origin_y, scale, dark):
        hud = self.hud_text_and_anchor(origin_x, origin_y, scale)
        if hud is None:
            return
        text, (ax, ay) = hud
        cr.save()
        cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(11.5)
        ext = cr.text_extents(text)
        ascent, descent = cr.font_extents()[:2]
        pad_x, pad_y = 9.0, 4.0
        pill_w = ext.x_advance + 2 * pad_x
        pill_h = ascent + descent + 2 * pad_y
        band = self.RULER_BAND if self.editor.show_rulers.get_active() else 0
        px, py = canvas_hud.hud_position(ax, ay, pill_w, pill_h, width, height,
                                         inset_left=band, inset_top=band)
        bg = (34 / 255, 40 / 255, 49 / 255, 0.94) if dark else (28 / 255, 33 / 255, 40 / 255, 0.92)
        border = (1.0, 1.0, 1.0, 0.30) if dark else (1.0, 1.0, 1.0, 0.15)
        self._rounded_rect(cr, px, py, pill_w, pill_h, 6.0)
        cr.set_source_rgba(*bg)
        cr.fill_preserve()
        cr.set_source_rgba(*border)
        cr.set_line_width(1.0)
        cr.stroke()
        cr.set_source_rgba(245 / 255, 247 / 255, 250 / 255, 1.0)
        cr.move_to(px + (pill_w - ext.x_advance) / 2, py + (pill_h + ascent - descent) / 2)
        cr.show_text(text)
        cr.restore()

    @staticmethod
    def draw_scale_handles(cr, handle, scale, color=(0.30, 0.39, 0.68)):
        half = 3.5 / scale
        cr.set_line_width(1.3 / scale)
        for x, y in (*handle.corners(), *handle.sides()):
            cr.rectangle(x - half, y - half, 2 * half, 2 * half)
            cr.set_source_rgb(1, 1, 1)
            cr.fill_preserve()
            cr.set_source_rgb(*color)
            cr.stroke()

    @staticmethod
    def draw_rotation_handle(cr, handle, angle, scale, color=(0.30, 0.39, 0.68)):
        edge, (x, y) = handle.positions(angle)
        cx, cy = handle.center
        tick = 4 / scale
        cr.save()
        cr.set_source_rgb(*color)
        cr.set_line_width(1.5 / scale)
        draw_strokes(cr, ((edge, (x, y)), ((cx - tick, cy), (cx + tick, cy)),
                          ((cx, cy - tick), (cx, cy + tick))))
        cr.arc(x, y, 10 / scale, 0, 2 * math.pi)
        cr.set_source_rgb(1, 1, 1)
        cr.fill_preserve()
        cr.set_source_rgb(*color)
        cr.stroke()
        cr.translate(x, y)
        cr.scale(0.75 / scale, 0.75 / scale)
        cr.translate(-12, -12)
        cr.set_line_width(1.8)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        draw_strokes(cr, TURN_RIGHT)
        cr.restore()

    @staticmethod
    def draw_mat(cr, width, height, scale, show_grid=True):
        pad = 15
        colors = appearance.canvas_colors(Adw.StyleManager.get_default().get_dark())
        # The mat as the Craft apps draw it: a rounded light-gray board.
        cr.set_source_rgb(*appearance.rgb(colors['mat']))
        rounded_rectangle(cr, -pad, -pad, width + 2 * pad, height + 2 * pad, appearance.METRICS['mat_radius'])
        cr.fill()
        cr.set_source_rgb(*appearance.rgb(colors['mat_edge']))
        cr.set_line_width(1 / scale)
        cr.rectangle(0, 0, width, height)
        cr.stroke()
        if show_grid:
            cr.set_source_rgb(*appearance.rgb(colors['mat_grid']))
            _grid(cr, width, height, max(25.4, 4/scale))
        draw_feed_arrow(cr, width, (0.32, 0.37, 0.41))

    def draw_rulers(self, cr, view_w, view_h, origin_x, origin_y, scale, dark, unit='mm', *, pointer=True):
        """The edge rulers, on this canvas or on a view lying over it (Send's preview), which
        passes `pointer=None`: the pointer's tick is this canvas's own."""
        band = self.RULER_BAND
        pointer = self.pointer if pointer is True else pointer
        bg = (0.17, 0.19, 0.22) if dark else (0.94, 0.95, 0.97)
        page_bg = (0.21, 0.24, 0.28) if dark else (0.89, 0.91, 0.94)
        major_ink = (0.86, 0.88, 0.92, 0.76) if dark else (0.14, 0.16, 0.20, 0.76)
        half_ink = (0.86, 0.88, 0.92, 0.46) if dark else (0.14, 0.16, 0.20, 0.46)
        minor_ink = (0.86, 0.88, 0.92, 0.26) if dark else (0.14, 0.16, 0.20, 0.26)
        label_ink = (0.90, 0.92, 0.95, 0.88) if dark else (0.12, 0.14, 0.18, 0.88)
        hair = (0.85, 0.87, 0.90, 0.22) if dark else (0.15, 0.17, 0.21, 0.22)
        cr.save()
        cr.set_source_rgb(*bg)
        cr.rectangle(0, 0, view_w, band)
        cr.rectangle(0, 0, band, view_h)
        cr.fill()

        project = self.editor.project
        px0 = max(band, origin_x)
        px1 = min(view_w, origin_x + project.width * scale)
        if px1 > px0:
            cr.set_source_rgb(*page_bg)
            cr.rectangle(px0, 0, px1 - px0, band)
            cr.fill()
        py0 = max(band, origin_y)
        py1 = min(view_h, origin_y + project.height * scale)
        if py1 > py0:
            cr.set_source_rgb(*page_bg)
            cr.rectangle(0, py0, band, py1 - py0)
            cr.fill()

        unit_mm, step, label_every = ruler_scale(unit, scale)
        px_per_unit = scale * unit_mm
        ratio = max(1, round(label_every / step))
        cr.set_font_size(10.0)
        cr.set_line_width(1.0)

        left = (band - origin_x) / px_per_unit
        right = (view_w - origin_x) / px_per_unit
        for idx in range(int(math.floor(left / step)), int(math.ceil(right / step)) + 1):
            value = idx * step
            px = round(origin_x + value * px_per_unit) + 0.5
            if px < band:
                continue
            major = idx % ratio == 0
            half = ratio % 2 == 0 and idx % (ratio // 2) == 0
            cr.set_source_rgba(*(major_ink if major else half_ink if half else minor_ink))
            cr.move_to(px, band)
            cr.line_to(px, band - (10 if major else 6 if half else 3))
            cr.stroke()
            if major:
                cr.set_source_rgba(*label_ink)
                cr.move_to(px + 3.0, 12.0)
                cr.show_text(f'{value:g}')

        top = (band - origin_y) / px_per_unit
        bottom = (view_h - origin_y) / px_per_unit
        for idx in range(int(math.floor(top / step)), int(math.ceil(bottom / step)) + 1):
            value = idx * step
            py = round(origin_y + value * px_per_unit) + 0.5
            if py < band:
                continue
            major = idx % ratio == 0
            half = ratio % 2 == 0 and idx % (ratio // 2) == 0
            cr.set_source_rgba(*(major_ink if major else half_ink if half else minor_ink))
            cr.move_to(band, py)
            cr.line_to(band - (10 if major else 6 if half else 3), py)
            cr.stroke()
            if major:
                cr.save()
                cr.set_source_rgba(*label_ink)
                cr.translate(12.0, py - 3.0)
                cr.rotate(-math.pi / 2)
                cr.move_to(0, 0)
                cr.show_text(f'{value:g}')
                cr.restore()

        if pointer is not None:
            px, py = pointer
            cr.set_source_rgb(0.30, 0.39, 0.68)
            if px >= band:
                cr.move_to(round(px) + 0.5, 0)
                cr.line_to(round(px) + 0.5, band)
            if py >= band:
                cr.move_to(0, round(py) + 0.5)
                cr.line_to(band, round(py) + 0.5)
            cr.stroke()

        cr.set_source_rgb(*bg)
        cr.rectangle(0, 0, band, band)
        cr.fill()
        cr.set_source_rgba(*label_ink)
        ext = cr.text_extents(unit)
        cr.move_to((band - ext.width) / 2 - ext.x_bearing, (band + ext.height) / 2)
        cr.show_text(unit)
        cr.set_source_rgba(*hair)
        cr.move_to(0, band - 0.5)
        cr.line_to(view_w, band - 0.5)
        cr.move_to(band - 0.5, 0)
        cr.line_to(band - 0.5, view_h)
        cr.stroke()
        cr.restore()

    @staticmethod
    def draw_marks(cr, marks, scale):
        for zone in marks.corner_zones():
            cr.save()
            cr.rectangle(zone.x, zone.y, zone.w, zone.h)
            cr.clip()
            step = max(2.5, 4 / scale)
            cr.set_source_rgba(0.31, 0.34, 0.36, 0.27)
            cr.set_line_width(0.8 / scale)
            for i in range(-math.ceil(zone.h / step), math.ceil((zone.w + zone.h) / step)):
                x = zone.x + i * step
                cr.move_to(x, zone.y)
                cr.line_to(x + zone.h, zone.y2)
                cr.move_to(x, zone.y)
                cr.line_to(x - zone.h, zone.y2)
            cr.stroke()
            cr.restore()
        cr.set_source_rgb(0.05, 0.05, 0.05)
        if marks.square:
            square = marks.square
            cr.rectangle(square.x, square.y, square.w, square.h)
            cr.fill()
        cr.set_line_width(marks.thickness_mm)
        for mark in marks.ells:
            for a, b, c, d in mark.arms():
                cr.move_to(a, b)
                cr.line_to(c, d)
        cr.stroke()

    @staticmethod
    def draw_nodes(cr, outline, chosen, scale):
        blue = (0.20, 0.42, 0.80)
        for index in path_edit.adjacent_points(outline, chosen):
            if not outline.handles or not outline.handles[index]:
                continue
            point = outline.points[index]
            for handle in outline.handles[index][:2]:
                if handle == point:
                    continue
                cr.move_to(*point)
                cr.line_to(*handle)
                cr.set_source_rgb(*blue)
                cr.set_line_width(1 / scale)
                cr.stroke()
                cr.arc(*handle, 3 / scale, 0, math.tau)
                cr.fill()
        DesignCanvas.draw_vertices(cr, outline.points, scale)
        if chosen is not None:
            cr.arc(*outline.points[chosen], 5 / scale, 0, math.tau)
            cr.set_source_rgb(1, 1, 1)
            cr.fill_preserve()
            cr.set_source_rgb(*blue)
            cr.set_line_width(2 / scale)
            cr.stroke()

    @staticmethod
    def draw_vertices(cr, points, scale):
        size = 5 / scale
        for x, y in points:
            cr.rectangle(x - size/2, y - size/2, size, size)
        cr.set_source_rgb(0.16, 0.36, 0.73)
        cr.fill()

    @staticmethod
    def draw_shadow(cr, shape):
        """Studio's Shadow, as it prints: the object's coverage, offset, in
        the shadow color and opacity. Only printed objects cast one."""
        dx, dy, color, opacity = shape.shadow
        cr.save()
        cr.set_source_rgba(*_rgb(color), opacity / 100)
        if shape.sticker:
            image = _sticker_surface(shape.sticker.png_bytes())
            (x, y), (rx, ry), _, (bx, by) = shape.frame().points
            cr.transform(cairo.Matrix((rx - x) / image.get_width(), (ry - y) / image.get_width(),
                                      (bx - x) / image.get_height(), (by - y) / image.get_height(), x + dx, y + dy))
            cr.mask_surface(image, 0, 0)
        elif sticker_print.prints_fill(shape):
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            for path in shape.paths():
                cr.move_to(path.points[0][0] + dx, path.points[0][1] + dy)
                for px, py in path.points[1:]:
                    cr.line_to(px + dx, py + dy)
                cr.close_path()
            cr.fill()
        cr.restore()

    @staticmethod
    def draw_shape(cr, shape, selected, scale, dragging=False):
        """`selected` is the color a selected shape is outlined in (its layer's), or falsy."""
        if shape.sticker:
            image = _sticker_surface(shape.sticker.png_bytes())
            (x, y), (rx, ry), _, (bx, by) = shape.frame().points
            cr.save()
            cr.transform(cairo.Matrix((rx - x) / image.get_width(), (ry - y) / image.get_width(),
                                      (bx - x) / image.get_height(), (by - y) / image.get_height(), x, y))
            cr.set_source_surface(image, 0, 0)
            cr.paint()
            cr.restore()
        paths = shape.paths()
        if not paths:
            return
        for path in paths:
            cr.move_to(*path.points[0])
            for point in path.points[1:]:
                cr.line_to(*point)
            if path.closed:
                cr.close_path()
        if paths[0].closed and (shape.fill or shape.pattern):
            cr.save()
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.set_source(fill_source(shape))
            cr.fill_preserve()
            cr.restore()
        outline = cr.copy_path()
        cr.new_path()
        printed = sticker_print.prints_line(shape)
        color = _rgb(selected or (printed and sticker_print.line_color(shape)) or shape.stroke or {1: '#b2323a', 2: '#244b9a'}.get(shape.holder, '#384552'))
        cr.set_source_rgb(*color)
        line_width = shape.line_width_mm or (2 if selected else 1.25) / scale
        cr.set_line_width(line_width)
        cr.save()
        cr.set_line_join(LINE_JOINS[shape.line_corner])
        cr.set_miter_limit(vector_regions.MITER_LIMIT)
        marked = shape.action == 'Score' and not printed   # dashes on screen only
        cr.set_line_cap(LINE_ENDS['flat' if marked and shape.line_style == 'solid' else shape.line_cap])
        dashes = perforation.pattern(shape.line_style)
        sketched = ()
        if shape.sketch or shape.edge:
            try:
                sketched = editor_model.sketch_lines(shape, wait=not dragging) or ()
            except ValueError:      # too dense: Send says so
                sketched = ()
            for path in sketched:
                cr.move_to(*path.points[0])
                for point in path.points[1:]:
                    cr.line_to(*point)
                if path.closed:
                    cr.close_path()
            if marked:
                cr.set_dash([3 * line_width, 2 * line_width])
            cr.stroke()
            cr.set_dash([])
        cr.append_path(outline)
        if shape.edge and sketched and not editor_model.outline_cut(shape):
            cr.new_path()       # the edge stands in for it, selected or not
        elif not editor_model.outline_cut(shape) and not selected:
            cr.set_source_rgb(*_rgb(UNSENT_OUTLINE_COLOR))
            cr.set_line_width(1 / scale)
            cr.set_dash([4 / scale, 3 / scale])
        elif dashes:
            cr.set_dash(list(dashes))   # millimeters, as cut
        elif marked:
            cr.set_dash([3 * line_width, 2 * line_width])
        cr.stroke()
        cr.restore()
