"""Qt drawing primitives for the physical sheet and Design workspace."""

from math import ceil, floor, log10

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGraphicsItem, QGraphicsScene, QGraphicsView, QHBoxLayout,
                               QSlider, QVBoxLayout, QWidget)

from . import appearance, toolpath, toolpath_preview, ui_tokens, vector_regions
from .desktop_help import TOOL_PATH_HELP
from .design_tools import COMMAND_ICONS, zoom_percent
from .qt_controls import button, draw_check_badge, paint_icon, set_choices, styled_label

PREVIEW_MODES = ("Cut paths", "Print PDF", "Overlay")
HALF_UNIT_TICK_PX = 4.0
FULL_UNIT_TICK_PX = 8.0


def rect(box):
    return QRectF(box.x, box.y, box.w, box.h)


def pen(color, width=0, dashed=False):
    pen_style = QPen(QColor(color), width)
    if dashed:
        pen_style.setStyle(Qt.PenStyle.DashLine)
    return pen_style


LINE_JOINS = {"corner": Qt.PenJoinStyle.SvgMiterJoin, "round": Qt.PenJoinStyle.RoundJoin}
LINE_ENDS = {"flat": Qt.PenCapStyle.FlatCap, "square": Qt.PenCapStyle.SquareCap, "round": Qt.PenCapStyle.RoundCap}


def shape_pen(shape, color, dashed=False):
    """The pen for a shape's line, with its width, corners and ends. `dashed` marks a line on screen only."""
    line = pen(color, shape.line_width_mm, dashed)
    line.setJoinStyle(LINE_JOINS[shape.line_corner])
    line.setMiterLimit(vector_regions.MITER_LIMIT)
    line.setCapStyle(LINE_ENDS["flat" if dashed else shape.line_cap])
    return line


def draw_path(scene, contour, line, fill=Qt.BrushStyle.NoBrush):
    return draw_contours(scene, (contour,), line, fill)


def draw_contours(scene, contours, line, fill=Qt.BrushStyle.NoBrush):
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)
    for contour in contours:
        if contour.points:
            path.moveTo(*contour.points[0])
            for point in contour.points[1:]:
                path.lineTo(*point)
            if contour.closed:
                path.closeSubpath()
    return None if path.isEmpty() else scene.addPath(path, line, fill if isinstance(fill, QBrush) else QBrush(fill))


def draw_marks(scene, marks, *, ink=True, outline=False, zones=True):
    hatch = QBrush(QColor(124, 108, 97, 115), Qt.BrushStyle.DiagCrossPattern)
    for zone in marks.corner_zones() if zones else ():
        scene.addRect(rect(zone), QPen(Qt.PenStyle.NoPen), hatch)
    if outline:
        x, y = marks.origin_mm
        scene.addRect(x, y, marks.reg_width_mm, marks.reg_length_mm, pen("#ca4242"))
    if ink:
        no_pen = QPen(Qt.PenStyle.NoPen)
        if marks.square:
            scene.addRect(rect(marks.square), no_pen, QBrush(Qt.GlobalColor.black))
        for ell in marks.ells:
            stroke = pen("#101217", ell.thickness)
            stroke.setCapStyle(Qt.PenCapStyle.FlatCap)     # butt ends, as printed; Qt's default squares them off
            for arm in ell.arms():
                scene.addLine(*arm, stroke)


def draw_paper(scene, page, shadow=True, reveal=0, border=None):
    """The media. `reveal` (0-100) is Studio's Reveal Cutting Mat: how much
    of the mat shows through the paper. `border`, when given, is the thin
    accent line the Craft apps draw round the page, a screen pixel wide."""
    no_pen = QPen(Qt.PenStyle.NoPen)
    if shadow:
        for shift, alpha in ((2.6, 12), (1.8, 17), (0.9, 24)):
            scene.addRect(page.translated(shift, shift), no_pen, QBrush(QColor(12, 23, 37, alpha)))
    edge = _screen_pen(border, 1.2) if border else pen("#9aa7b4")
    scene.addRect(page, edge, QBrush(QColor(255, 255, 255, round(255 * (1 - reveal / 100)))))


def draw_guides(scene, page, guides):
    guide_pen = pen("#00a3cc", 0, dashed=True)
    for orient, pos in guides:
        if orient == "h" and 0 <= pos <= page.height():
            scene.addLine(page.left(), pos, page.right(), pos, guide_pen)
        elif orient == "v" and 0 <= pos <= page.width():
            scene.addLine(pos, page.top(), pos, page.bottom(), guide_pen)


def mat_tick_style(index, full_color, half_color):
    """Return (length_px, color) with longer, darker ticks on full units."""
    if index % 2 == 0:
        return FULL_UNIT_TICK_PX, full_color
    return HALF_UNIT_TICK_PX, half_color


def draw_mat_ticks(scene, width, height, full_color, half_color, *, step_mm=12.7, px_mm=1.0):
    """Draw half-unit and full-unit ruler ticks along the top and left mat edges."""
    if step_mm <= 0 or px_mm <= 0:
        return
    full_pen = pen(full_color)
    half_pen = pen(half_color)
    index = 1
    while index * step_mm < width:
        length, color = mat_tick_style(index, full_color, half_color)
        x = index * step_mm
        scene.addLine(x, 0.0, x, length * px_mm, full_pen if color == full_color else half_pen)
        index += 1
    index = 1
    while index * step_mm < height:
        length, color = mat_tick_style(index, full_color, half_color)
        y = index * step_mm
        scene.addLine(0.0, y, length * px_mm, y, full_pen if color == full_color else half_pen)
        index += 1


def draw_feed_arrow(scene, width, color):
    center = width / 2
    arrow = QPolygonF([QPointF(center + dx, y) for dx, y in (
        (0, -11), (5, -6), (2, -6), (2, -2), (-2, -2), (-2, -6), (-5, -6))])
    item = scene.addPolygon(arrow, QPen(Qt.PenStyle.NoPen), QBrush(QColor(color)))
    item.setToolTip("Feed this edge into the cutter")


def crosshair(scene, x, y, color, radius):
    stroke = pen(color, 0.27)
    scene.addLine(x - radius, y, x + radius, y, stroke)
    scene.addLine(x, y - radius, x, y + radius, stroke)


class MarkBadge(QGraphicsItem):
    """A check result beside a mark, on its page-corner side, the same size at every zoom."""

    RADIUS = 10

    def __init__(self, found, box, colorblind):
        super().__init__()
        self.good, self.colorblind = found.matches, colorblind
        right, down = found.outward
        self.center = QPointF(right, down) * (self.RADIUS + 1)
        self.setPos(box.x2 if right > 0 else box.x, box.y2 if down > 0 else box.y)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
        self.setZValue(1)
        self.setToolTip(found.describe())

    def boundingRect(self):
        reach = self.RADIUS + 2
        return QRectF(self.center.x() - reach, self.center.y() - reach, 2 * reach, 2 * reach)

    def paint(self, painter, _option, _widget=None):
        draw_check_badge(painter, self.center, self.RADIUS, self.good, self.colorblind, ring="white")


def draw_found_mark(scene, found, colorblind):
    """One measured mark: a badge, and for a mismatch the expected place (dashed) and the ink found."""
    box = found.ink_box if found.matches else found.expected_box
    if not found.matches:
        line = pen(ui_tokens.check_color(False, colorblind), 2, dashed=True)
        line.setCosmetic(True)
        scene.addRect(rect(box), line)
        if found.ink_box:
            line = QPen(line)
            line.setStyle(Qt.PenStyle.SolidLine)
            scene.addRect(rect(found.ink_box), line)
    scene.addItem(MarkBadge(found, box, colorblind))


class SheetView(QGraphicsView):
    zoom_changed = Signal(int)
    ZOOM_LIMITS = 0.2, 20       # times the fitted scale

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setMinimumSize(320, 250)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.page_bounds = QRectF()
        self.fitted = True
        self.fit_scale = 1.0
        self.setAccessibleName("Sheet preview")

    def actual_percent(self):
        """100% is actual size: scene units are millimeters."""
        return zoom_percent(self.transform().m11(), self.logicalDpiX())

    def fit(self):
        if not self.page_bounds.isEmpty():
            self.fitInView(self.page_bounds, Qt.AspectRatioMode.KeepAspectRatio)
            self.fitted = True
            self.fit_scale = self.transform().m11()
            self.zoom_changed.emit(self.actual_percent())

    def set_page_bounds(self, bounds):
        changed = bounds != self.page_bounds
        self.page_bounds = bounds
        if changed:
            self.setSceneRect(self.scroll_bounds())
        return changed

    def scroll_bounds(self):
        """What the view can scroll over: the page's bounds, and a little more."""
        return self.page_bounds.adjusted(-1, -1, 1, 1)

    def adopt_view(self, other):
        """Show what another view of the same size shows: its zoom, and the same millimetre at each pixel."""
        self.setTransform(other.transform())
        self.horizontalScrollBar().setValue(other.horizontalScrollBar().value())
        self.verticalScrollBar().setValue(other.verticalScrollBar().value())
        self.fitted, self.fit_scale = other.fitted, other.fit_scale

    def zoom_by(self, factor, *, mouse=False):
        scale = self.transform().m11() * factor
        ratio = scale / self.fit_scale
        if not self.ZOOM_LIMITS[0] <= ratio <= self.ZOOM_LIMITS[1]:
            return
        anchor = (self.ViewportAnchor.AnchorUnderMouse if mouse else self.ViewportAnchor.AnchorViewCenter)
        self.setTransformationAnchor(anchor)
        self.scale(factor, factor)
        self.fitted = False
        self.zoom_changed.emit(self.actual_percent())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fitted:
            self.fit()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_by(1.25 ** (event.angleDelta().y() / 120), mouse=True)
            event.accept()
        else:
            super().wheelEvent(event)

    def drawBackground(self, painter, exposed):
        dark = self.palette().window().color().lightness() < 128
        painter.fillRect(exposed, QColor(appearance.canvas_colors(dark)["pasteboard"]))
        if self.transform().m11() >= 0.8:
            grid = QColor(255, 255, 255, 23) if dark else QColor(22, 42, 67, 28)
            painter.setPen(QPen(grid, 0))
            step = 6
            for x in range(floor(exposed.left() / step) * step, floor(exposed.right()) + 1, step):
                for y in range(floor(exposed.top() / step) * step, floor(exposed.bottom()) + 1, step):
                    painter.drawPoint(x, y)


class ZoomControls(QWidget):
    """The Craft apps' zoom strip: Fit and Center pills, then − slider + and the percentage."""

    def __init__(self, canvas, *, fit_button=None):
        super().__init__()
        self.canvas = canvas
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        small = appearance.METRICS["control_small"]
        self.fit_button = fit_button if fit_button is not None else button("Fit", canvas.fit)
        self.center_button = button("Center", canvas.center_page)
        self.out_button = button("−", lambda: canvas.zoom_by(0.8))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        # Hundredths of log10 of the zoom over the fitted one, so a step is the same change anywhere.
        low, high = (100 * log10(limit) for limit in canvas.ZOOM_LIMITS)
        self.slider.setRange(ceil(low), floor(high))
        self.slider.setMinimumWidth(1)    # shrinks first, so compact windows keep their size
        self.slider.setMaximumWidth(110)
        self.slider.setProperty("role", "cutSlider")
        self.slider.valueChanged.connect(self.slide)
        self.in_button = button("+", lambda: canvas.zoom_by(1.25))
        self.level = styled_label("100%", "metric")
        self.level.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.level.setMinimumWidth(32)
        for widget in (self.fit_button, self.center_button):
            widget.setFixedHeight(small)
            widget.setProperty("role", "statusPill")
        self.center_button.setMinimumWidth(1)       # as the slider
        for widget in (self.out_button, self.in_button):
            widget.setFixedSize(small - 6, small)
            widget.setProperty("role", "flatTool")
        for widget, label in ((self.out_button, "Zoom out"), (self.in_button, "Zoom in"), (self.slider, "Zoom"),
                              (self.fit_button, "Fit to view"), (self.center_button, "Center the page")):
            widget.setAccessibleName(label)
            widget.setToolTip(label)
        for widget in (self.fit_button, self.center_button, self.out_button, self.slider, self.in_button, self.level):
            row.addWidget(widget)
        canvas.zoom_changed.connect(self.show_level)

    def zoom_ratio(self):
        return self.canvas.transform().m11() / self.canvas.fit_scale

    def show_level(self, percent):
        self.level.setText(f"{percent}%")
        with QSignalBlocker(self.slider):
            self.slider.setValue(round(100 * log10(self.zoom_ratio())))

    def slide(self, value):
        self.canvas.zoom_by(10 ** (value / 100) / self.zoom_ratio())


def _polyline(points):
    path = QPainterPath(QPointF(*points[0]))
    for point in points[1:]:
        path.lineTo(*point)
    return path


def _screen_pen(color, width, dashed=False):
    """A pen whose width is in screen pixels at any zoom."""
    stroke = QPen(QColor(color), width)
    stroke.setCosmetic(True)
    stroke.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    if dashed:
        stroke.setStyle(Qt.PenStyle.DashLine)
    return stroke


def draw_tool_marker(painter, x, y, pixel, cutting, width=2):
    """The tool at (x, y): a crosshair in a circle while the blade is down, a triangle pointing up while it is lifted.
    Shape as well as color, so it reads without color vision. The sheet and the legend draw the same one."""
    painter.setBrush(QColor(255, 255, 255, 190))
    if cutting:
        painter.setPen(_screen_pen(toolpath_preview.HEAD_COLOR, width))
        painter.drawEllipse(QPointF(x, y), 6 * pixel, 6 * pixel)
        painter.drawLine(QPointF(x - 10 * pixel, y), QPointF(x + 10 * pixel, y))
        painter.drawLine(QPointF(x, y - 10 * pixel), QPointF(x, y + 10 * pixel))
    else:
        painter.setPen(_screen_pen(toolpath_preview.LIFTED_HEAD_COLOR, width))
        painter.drawPolygon(QPolygonF([QPointF(x, y - 11 * pixel), QPointF(x + 10 * pixel, y + 7 * pixel),
                                       QPointF(x - 10 * pixel, y + 7 * pixel)]))
        painter.setBrush(QColor(toolpath_preview.LIFTED_HEAD_COLOR))
        painter.drawEllipse(QPointF(x, y), 1.5 * pixel, 1.5 * pixel)


class ToolPathItem(QGraphicsItem):
    """The simulated cut: what the tool has done by the playback position, and where it is.

    Playback repaints this one item. Strokes, their painter paths and the
    legend are built once; a frame draws the strokes begun so far.
    """

    def __init__(self, path, color_by, hidden, playback):
        super().__init__()
        self.path, self.hidden, self.playback = path, frozenset(hidden), playback
        self.strokes = path.strokes(color_by)
        self.legend = path.legend(color_by)
        self.outlines = [_polyline(stroke.points) for stroke in self.strokes]
        self.pending = QPainterPath()
        for stroke, outline in zip(self.strokes, self.outlines):
            if stroke.cut and stroke.key not in self.hidden:
                self.pending.addPath(outline)
        left, top, right, bottom = path.bounds()
        self.bounds = QRectF(left, top, right - left, bottom - top).adjusted(-8, -8, 8, 8)

    def boundingRect(self):
        return self.bounds

    def drawn(self):
        """What a frame shows: (stroke index, its points so far) for each stroke begun, in order."""
        return toolpath_preview.frame(self.strokes, self.playback.position_mm, self.hidden)

    def paint(self, painter, _option, _widget=None):
        position = self.playback.position_mm
        pixel = 1 / (painter.worldTransform().m11() or 1)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(_screen_pen(toolpath_preview.PENDING_COLOR, 1))
        painter.drawPath(self.pending)
        for index, points in self.drawn():
            stroke = self.strokes[index]
            painter.setPen(_screen_pen(stroke.color, 2.2 if stroke.cut else 1, dashed=not stroke.cut))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(self.outlines[index] if points is stroke.points else _polyline(points))
            if stroke.starts_cut:
                # Where the blade comes down: the seam of a closed cut.
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(stroke.color))
                painter.drawEllipse(QPointF(*stroke.points[0]), 3 * pixel, 3 * pixel)
            elif stroke.key == "overcut":
                # The corner it is made at, ringed so it shows at any zoom.
                ring = toolpath_preview.OVERCUT_RING_PX * pixel
                painter.setPen(_screen_pen(stroke.color, 1.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QPointF(*stroke.points[0]), ring, ring)
        if position < self.path.total_mm:
            (x, y), cutting = self.path.tool(position)
            draw_tool_marker(painter, x, y, pixel, cutting)


class Preview(SheetView):
    toolpath_changed = Signal()

    def __init__(self):
        super().__init__()
        self.job = self.report = self.pdf_size = None
        # The Tool Path view: the checked stream as moves, and how far playback has got.
        self.toolpath_view = False
        self.toolpath = None
        self.toolpath_key = None
        self.toolpath_color = "order"
        self.toolpath_hidden = set()      # keys of the legend rows switched off
        self.legend_hits = []             # (rectangle, key) of the legend rows as last drawn, for clicks
        self.toolpath_item = None
        self.playback = toolpath_preview.Playback()
        self.trial = None
        self.test_placement = None
        self.test_spots = ()
        self.test_grid = {}
        self.active_spot_rect = None
        self.on_spot_clicked = None
        self.pdf = QImage()
        self.mode = "Overlay"
        self.colorblind = False
        # Set by lie_over: the design canvas this preview covers, and what it draws of that canvas.
        self.canvas = None
        self.backdrop = None      # draws the canvas's mat under the sheet; returns whether it drew one
        self.rulers = None        # paints the canvas's rulers over this view
        self._following = False

    def lie_over(self, canvas, *, backdrop=None, rulers=None):
        """Cover a design canvas without the page moving: this view keeps the canvas's zoom and
        scroll, gives the canvas whatever is zoomed or panned here, and draws the same mat and rulers."""
        self.canvas, self.backdrop, self.rulers = canvas, backdrop, rulers
        self.setMinimumSize(0, 0)
        self.setViewportUpdateMode(self.ViewportUpdateMode.FullViewportUpdate)
        canvas.zoom_changed.connect(lambda _percent: self.follow_canvas())
        self.zoom_changed.connect(lambda _percent: self.lead_canvas())
        for own, theirs in ((self.horizontalScrollBar(), canvas.horizontalScrollBar()),
                            (self.verticalScrollBar(), canvas.verticalScrollBar())):
            theirs.valueChanged.connect(lambda _value: self.follow_canvas())
            theirs.rangeChanged.connect(lambda _low, _high: self.follow_canvas())
            own.valueChanged.connect(lambda _value: self.lead_canvas())

    def follow_canvas(self):
        """Take the canvas's view. A hidden preview takes it when it is next shown."""
        if self.canvas is None or self._following or not self.isVisible():
            return
        self._following = True
        try:
            self.setSceneRect(self.canvas.sceneRect())
            self.adopt_view(self.canvas)
        finally:
            self._following = False
        self.viewport().update()   # the rulers are painted in window pixels

    def lead_canvas(self):
        """Zoomed or panned here: the canvas goes along, so the design is where the sheet was left."""
        if self.canvas is None or self._following or not self.isVisible():
            return
        self._following = True
        try:
            self.canvas.adopt_view(self)
            self.canvas.fitted = False
            self.canvas.zoom_changed.emit(self.canvas.actual_percent())
        finally:
            self._following = False
        self.viewport().update()

    def set_page_bounds(self, bounds):
        if self.canvas is None:
            return super().set_page_bounds(bounds)
        # Over a canvas the scene is the canvas's, so both scroll alike. The canvas makes room for
        # this sheet (without the margin render_sheet gave it) where it is larger than the design's page.
        changed = bounds != self.page_bounds
        self.page_bounds = bounds
        self.canvas.set_cover(bounds.adjusted(12, 12, -12, -12))
        return changed

    def fit(self):
        if self.canvas is None:
            super().fit()
        else:
            self.follow_canvas()

    def showEvent(self, event):
        super().showEvent(event)
        self.follow_canvas()

    def resizeEvent(self, event):
        # Resizing scrolls this view, which must not lead the canvas to the view this one had before:
        # it is resized as it is shown, when the canvas's size changed while it was hidden.
        following, self._following = self._following, True
        try:
            super().resizeEvent(event)
        finally:
            self._following = following
        self.follow_canvas()

    def paper(self, scene, page):
        """The blank sheet. Over a canvas, the canvas draws it, on its mat when it shows one; the
        mat has the feed arrow, so only a sheet without one gets its own."""
        if self.backdrop is None:
            draw_paper(scene, page)
        elif self.backdrop(scene, page):
            return
        full_tick = self.palette().mid().color()
        half_tick = QColor(full_tick)
        half_tick.setAlpha(140)
        draw_mat_ticks(scene, page.width(), page.height(), full_tick, half_tick)
        draw_feed_arrow(scene, page.width(), self.palette().windowText().color())

    @property
    def toolpath_travel(self):
        return "travel" not in self.toolpath_hidden

    def legend_key_at(self, point):
        """The key of the legend row at a point of the view, if the row can be switched."""
        return next((key for box, key in self.legend_hits if key and box.contains(point)), None)

    def toggle_toolpath_key(self, key):
        """Hide a legend row's strokes, or show them again."""
        self.toolpath_hidden ^= {key}
        self.render_sheet()
        self.toolpath_changed.emit()

    def press_on_key(self, event):
        """A left press on a row of the key switches it. Any other press is the sheet's."""
        key = self.legend_key_at(event.position()) if event.button() == Qt.MouseButton.LeftButton else None
        if key:
            self.toggle_toolpath_key(key)
            event.accept()
        return bool(key)

    def mouseDoubleClickEvent(self, event):
        # The second press of a quick pair arrives here: it switches the row as the first did.
        if not self.press_on_key(event):
            super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event):
        if self.press_on_key(event):
            return
        if self.test_placement and self.on_spot_clicked:
            scene_pos = self.mapToScene(event.pos())
            if self.on_spot_clicked(scene_pos.x(), scene_pos.y()):
                event.accept()
                return
        super().mousePressEvent(event)

    def show_job(self, job):
        self.job = job
        self.load_toolpath()
        self.render_sheet()
        self.toolpath_changed.emit()

    def load_toolpath(self):
        """Read the job's stream when the Tool Path view is on. A rebuild that
        sends the same bytes keeps playback where it was."""
        job = self.job if self.toolpath_view else None
        key = (job.stream, job.marks.origin_mm, job.registration) if job else None
        if key != self.toolpath_key:
            self.toolpath_key = key
            self.toolpath = toolpath_preview.from_job(job) if job else None
            # Another job's passes and tools are not this one's: its paths all start shown. Travel keeps its setting.
            self.toolpath_hidden &= {"travel"}
            self.playback.load(self.toolpath.total_mm if self.toolpath else 0.0)
            self.toolpath_changed.emit()

    def set_toolpath_view(self, on):
        self.toolpath_view = bool(on)
        # The legend is drawn in window pixels, which a scrolled partial repaint would smear.
        # So are the rulers of a canvas this view lies over.
        self.setViewportUpdateMode(self.ViewportUpdateMode.FullViewportUpdate if on or self.canvas is not None
                                   else self.ViewportUpdateMode.MinimalViewportUpdate)
        self.load_toolpath()
        self.render_sheet()
        self.toolpath_changed.emit()

    def set_toolpath_style(self, color_by, travel):
        # Another color mode has other paths: they all start shown. Travel keeps its setting.
        kept = self.toolpath_hidden - {"travel"} if color_by == self.toolpath_color else set()
        self.toolpath_color, self.toolpath_hidden = color_by, kept | (set() if travel else {"travel"})
        self.render_sheet()

    def refresh_toolpath(self):
        """Playback moved: repaint the tool path, and nothing else."""
        if self.toolpath_item is not None:
            self.toolpath_item.update()

    def toolpath_legend(self):
        """What the colors mean, and that a blocked job is blocked: (color, label, style, key) rows."""
        if self.toolpath_item is None or self.job is None:   # a job just dropped, its drawing not yet redone
            return ()
        # The cut colors say nothing of the checks, so the legend does.
        blocked = ((("#b55713" if self.colorblind else "#ae3332", toolpath_preview.BLOCKED_LABEL, self.colorblind, None),)
                   if self.job.blocked else ())
        return blocked + self.toolpath_item.legend

    def drawBackground(self, painter, exposed):
        if self.canvas is None:
            super().drawBackground(painter, exposed)
        else:
            self.canvas.drawBackground(painter, exposed)   # the pasteboard, as the canvas under this view paints it

    def drawForeground(self, painter, _exposed):
        # The rulers of the canvas under this view, and how wide a band they take on the left.
        band = (self.rulers(painter) or 0) if self.rulers is not None else 0
        rows = self.toolpath_legend()
        self.legend_hits = []
        if not rows:
            return
        painter.save()
        painter.resetTransform()
        metrics = painter.fontMetrics()
        line = metrics.height() + 4
        width = 62 + max(metrics.horizontalAdvance(label) for _color, label, _style, _key in rows)
        # Bottom left: the tool starts from the top-left mark, which a legend there would hide.
        height = 10 + line * len(rows)
        # A key taller than the view keeps its top rows, where the paths are.
        box = QRectF(10 + band, max(10 + band, self.viewport().height() - 10 - height), width, height)
        surface = self.palette().window().color()
        surface.setAlpha(225)
        painter.setPen(QPen(self.palette().mid().color(), 1))
        painter.setBrush(surface)
        painter.drawRoundedRect(box, 5, 5)
        markers = (toolpath_preview.MARKER_DOWN, toolpath_preview.MARKER_UP)
        text = self.palette().windowText().color()
        for number, (color, label, style, key) in enumerate(rows):
            middle = box.top() + 5 + line * number + line / 2
            self.legend_hits.append((QRectF(box.left(), middle - line / 2, box.width(), line), key))
            if key:
                # Click to hide or show the row's strokes: an open eye while they show.
                painter.save()
                painter.translate(box.left() + 7, middle - 7)
                painter.scale(14 / 24, 14 / 24)
                paint_icon(painter, COMMAND_ICONS["visibility_off" if key in self.toolpath_hidden else "visibility"], text)
                painter.restore()
            left, right = box.left() + 26, box.left() + 48
            if style in markers:
                # The marker itself, smaller, where a line's swatch would be.
                draw_tool_marker(painter, (left + right) / 2, middle + (0 if style == markers[0] else 1), 0.6,
                                 style == markers[0], 1.5)
            elif style == toolpath_preview.RAMP:
                ramp = QLinearGradient(left, middle, right, middle)
                stops = toolpath_preview.ORDER_STOPS
                for number, stop in enumerate(stops):
                    ramp.setColorAt(number / (len(stops) - 1), QColor(stop))
                painter.setPen(QPen(QBrush(ramp), 3))
                painter.drawLine(QPointF(left, middle), QPointF(right, middle))
            else:
                painter.setPen(_screen_pen(color, 1.5 if style else 3, style))
                painter.drawLine(QPointF(left, middle), QPointF(right, middle))
            painter.setPen(text)
            painter.drawText(QPointF(box.left() + 54, middle + metrics.ascent() / 2 - 1), label)
        painter.restore()

    def show_pdf(self, png=None, size=None, report=None):
        self.pdf = QImage.fromData(png) if png else QImage()
        self.pdf_size, self.report = size, report
        self.render_sheet()

    def show_trial(self, trial, spots=(), placement=None, active_rect=None, *, grid=None):
        placement = trial.placement if trial else placement
        grid = grid or {}
        if ((trial, spots, placement, active_rect, grid)
                != (self.trial, self.test_spots, self.test_placement, self.active_spot_rect, self.test_grid)):
            self.trial, self.test_spots, self.test_placement, self.active_spot_rect = trial, spots, placement, active_rect
            self.test_grid = grid
            self.render_sheet()

    def render_sheet(self):
        scene = self.scene()
        scene.clear()
        self.toolpath_item = None
        if self.test_placement:
            self.draw_trial(scene)
            return
        # The Tool Path view is of the job, so it shows the job over a printed sheet too.
        job = self.job if self.toolpath_view or self.mode != "Print PDF" or self.pdf.isNull() else None
        image = not self.pdf.isNull() and (self.mode != "Cut paths" or job is None)
        if not job and not image:
            self.set_page_bounds(QRectF(0, 0, 250, 160))
            text = scene.addSimpleText("Choose a layout or open a cut template")
            text.setBrush(self.palette().windowText().color())
            text.setPos(self.page_bounds.center() - text.boundingRect().center())
            if self.fitted:
                self.fit()
            return
        width, height = (job.grid.sheet_w_mm, job.grid.sheet_h_mm) if job else self.pdf_size
        page = QRectF(0, 0, width, height)
        bounds = page
        if image:
            bounds = page.united(QRectF(0, 0, *self.pdf_size))
        refit = self.set_page_bounds(bounds.adjusted(-12, -12, 12, 12))
        self.paper(scene, page)
        if image:
            item = scene.addPixmap(QPixmap.fromImage(self.pdf))
            item.setTransform(item.transform().scale(self.pdf_size[0] / self.pdf.width(),
                                                      self.pdf_size[1] / self.pdf.height()))
        if job:
            self.draw_job(scene, job, image)
        if refit or self.fitted:
            self.fit()

    def draw_trial(self, scene):
        placement = self.test_placement
        page = QRectF(0, 0, placement.width, placement.height)
        refit = self.set_page_bounds(page.adjusted(-12, -12, 12, 12))
        self.paper(scene, page)
        if placement.marks:
            draw_marks(scene, placement.marks)
        active = self.trial.sheet.cells[0] if self.trial else None
        active_rect = active.rect if active else self.active_spot_rect
        for number, area in self.test_grid.items():
            if area == active_rect:
                continue
            box = rect(area)
            scene.addRect(box, pen("#b5c2cc", 0.45))
            label = scene.addSimpleText(str(number))
            label.setBrush(QColor("#4f616e"))
            label.setScale(0.45)
            label.setPos(box.left() + 1, box.top() + 2)
        if active_rect:
            box = rect(active_rect)
            scene.addRect(box, pen("#000000", 0.75), QBrush(QColor(46, 142, 177, 45)))
            scene.addRect(box.adjusted(0.35, 0.35, -0.35, -0.35), pen("#ffffff", 0.45, dashed=True))
        for spot in self.test_spots:
            box = rect(spot.rect)
            color = "#984d12" if spot.uncertain else "#166356"
            item = scene.addRect(box, pen(color, 0.35), QBrush(QColor(49, 141, 125, 28)))
            item.setToolTip(f"Spot {spot.number} · {spot.count}")
            unit = "pass" if spot.passes == 1 else "passes"
            label = scene.addSimpleText(f"{spot.number}\n{spot.passes} {unit}{'?' if spot.uncertain else ''}")
            label.setBrush(QColor(color))
            label.setScale(0.45)
            label.setPos(box.left() + 1, box.top() + 2)
        active_num = (active.index + 1) if active else None
        if active_rect and (active_num is None or all(spot.number != active_num for spot in self.test_spots)):
            label = scene.addSimpleText(str(active_num) if active_num else "")
            label.setBrush(QColor("#12394d"))
            label.setScale(0.45)
            label.setPos(active_rect.x + 1, active_rect.y + 2)
        if self.trial:
            for path in self.trial.sheet.paths:
                draw_path(scene, path, pen("#103e64", 0.6))
        if refit or self.fitted:
            self.fit()
        elif active_rect:
            self.ensureVisible(rect(active_rect), 20, 20)

    def draw_job(self, scene, job, image):
        good, bad = (ui_tokens.check_color(value, self.colorblind) for value in (True, False))
        if not image:
            crowded = {hint["index"] for hint in job.mask_hints}
            skipped = set(job.skip)
            for index, box in enumerate(job.grid.cards):
                if index not in skipped:
                    if index in crowded:
                        tint = QColor(234, 157, 60, 51)
                        if self.colorblind:
                            item = scene.addRect(rect(box), QPen(QColor(181, 87, 19), 0.4, Qt.PenStyle.DashLine),
                                                 QBrush(tint, Qt.BrushStyle.DiagCrossPattern))
                        else:
                            item = scene.addRect(rect(box), QPen(Qt.PenStyle.NoPen), QBrush(tint))
                        # Say what the tint means where it is: this card sits by the
                        # bottom-left mark and is covered while the cutter scans.
                        item.setToolTip("Near bottom-left mark: cover during scan, then uncover before cutting.")
                        note = scene.addSimpleText("Cover during scan")
                        note.setBrush(QColor("#8a4410"))
                        note.setScale(0.42)
                        width = note.boundingRect().width() * note.scale()
                        note.setPos(box.x + (box.w - width) / 2, box.y + box.h / 2 - 2)
                    else:
                        tint = QColor(48, 126, 165, 18)
                        scene.addRect(rect(box), QPen(Qt.PenStyle.NoPen), QBrush(tint))
        if job.registration:
            # Over a print, the keep-out hatching would hide the marks. It stays while the job has a problem.
            draw_marks(scene, job.marks, ink=not image, zones=not image or bool(job.blocked))
            crosshair(scene, *job.marks.origin_mm, "#ad561b", 2.2)
        if self.toolpath_view and self.toolpath is not None:
            # The stream already carries the calibration and start shift.
            self.toolpath_item = ToolPathItem(self.toolpath, self.toolpath_color, self.toolpath_hidden, self.playback)
            scene.addItem(self.toolpath_item)
        offset = job.preview_offset_mm
        for contour in () if self.toolpath_item else job.paths:
            weed = toolpath.is_weed_path(contour)
            item = draw_path(scene, contour, pen(bad if job.blocked else "#3477b8" if weed else good,
                                                 dashed=weed or (self.colorblind and bool(job.blocked))))
            if item:
                item.setPos(*offset)
        if image and job.registration and self.report:
            for found in self.report.marks:
                draw_found_mark(scene, found, self.colorblind)


class ToolPathBar(QWidget):
    """Play, scrub and color the Tool Path view of a Preview."""

    STEPS = 1000

    def __init__(self, preview):
        super().__init__()
        self.preview = preview
        rows = QVBoxLayout(self)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(4)
        # Two short rows: the bar sits in the Send tab, which is a few hundred pixels wide.
        row = QHBoxLayout()
        row.setSpacing(8)
        rows.addLayout(row)
        options = QHBoxLayout()
        options.setSpacing(8)
        rows.addLayout(options)
        self.play_button = button("Play", self.toggle_play)
        self.play_button.setMinimumWidth(64)
        self.play_button.setToolTip(TOOL_PATH_HELP["play"])
        row.addWidget(self.play_button)
        self.position = QSlider(Qt.Orientation.Horizontal)
        self.position.setRange(0, self.STEPS)
        self.position.setPageStep(self.STEPS // 20)
        self.position.setAccessibleName("Tool path position")
        self.position.setToolTip(TOOL_PATH_HELP["position"])
        self.position.valueChanged.connect(self.seek)
        row.addWidget(self.position, 1)
        sim_label = styled_label("Sim:", "caption")
        sim_label.setToolTip(TOOL_PATH_HELP["speed"])
        row.addWidget(sim_label)
        self.speed = QComboBox()
        set_choices(self.speed, toolpath_preview.PLAYBACK_SPEEDS, 1.0)
        self.speed.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.speed.setMinimumContentsLength(3)
        self.speed.setAccessibleName("Simulated playback speed")
        self.speed.setToolTip(TOOL_PATH_HELP["speed"])
        self.speed.currentIndexChanged.connect(self.change_speed)
        options.addWidget(self.speed)
        self.color = QComboBox()
        set_choices(self.color, toolpath_preview.COLOR_MODES, preview.toolpath_color)
        self.color.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.color.setMinimumContentsLength(8)
        self.color.setAccessibleName("Color tool path by")
        self.color.setToolTip(TOOL_PATH_HELP["color"])
        self.color.currentIndexChanged.connect(self.change_style)
        options.addWidget(self.color, 1)
        self.travel = QCheckBox("Travel")
        self.travel.setChecked(preview.toolpath_travel)
        self.travel.setToolTip(TOOL_PATH_HELP["travel"])
        self.travel.toggled.connect(self.change_style)
        row.addWidget(self.travel)
        from PySide6.QtWidgets import QMenu, QToolButton
        self.series_menu = QMenu(self)
        self.series_button = QToolButton()
        self.series_button.setText("Series")
        self.series_button.setAccessibleName("Tool path series visibility")
        self.series_button.setToolTip("Show or hide individual tool path series.")
        self.series_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.series_button.setMenu(self.series_menu)
        row.addWidget(self.series_button)
        self.status = styled_label(role="body")
        self.status.setAccessibleName("Tool path progress")
        self.status.setWordWrap(True)
        rows.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.tick)
        self.clock = QElapsedTimer()
        preview.toolpath_changed.connect(self.sync)
        self.sync()

    def toggle_play(self):
        self.preview.playback.toggle()
        self.clock.start()
        self.preview.refresh_toolpath()
        self.sync()

    def pause(self):
        self.preview.playback.pause()
        self.sync()

    def tick(self):
        self.step(self.clock.restart() / 1000)

    def step(self, seconds):
        """Play for this much wall time. The timer calls it; so can a test."""
        if self.preview.playback.advance(seconds):
            self.preview.refresh_toolpath()
        self.sync()

    def seek(self, value):
        # Moving the scrubber takes over from playback, which would pull it back.
        self.preview.playback.pause()
        self.preview.playback.seek(value / self.STEPS)
        self.preview.refresh_toolpath()
        self.sync()

    def change_speed(self):
        self.preview.playback.speed = self.speed.currentData()

    def change_style(self):
        self.preview.set_toolpath_style(self.color.currentData(), self.travel.isChecked())

    def sync(self):
        """Put the controls where playback is."""
        playback, path = self.preview.playback, self.preview.toolpath
        ready = bool(path and path.move_count)
        for widget in (self.play_button, self.position):
            widget.setEnabled(ready)
        self.play_button.setText("Pause" if playback.playing else "Play")
        # The key on the sheet switches travel too.
        blocked = self.travel.blockSignals(True)
        self.travel.setChecked(self.preview.toolpath_travel)
        self.travel.blockSignals(blocked)
        blocked = self.position.blockSignals(True)
        self.position.setValue(round(playback.fraction * self.STEPS))
        self.position.blockSignals(blocked)
        self.status.setText(path.describe(playback.position_mm) if path else "No job to preview.")
        self._sync_series_menu()
        if playback.playing and not self.timer.isActive():
            self.timer.start()
        elif not playback.playing:
            self.timer.stop()

    def _sync_series_menu(self):
        rows = [(label, key) for _color, label, _style, key in self.preview.toolpath_legend() if key]
        self.series_menu.clear()
        self.series_button.setEnabled(bool(rows))
        for label, key in rows:
            action = self.series_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(key not in self.preview.toolpath_hidden)
            action.triggered.connect(lambda _checked=False, k=key: self.preview.toggle_toolpath_key(k))
