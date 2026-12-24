"""Tile Design for Qt: the sheet settings on the right, the split design on the left."""

from dataclasses import replace

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QSizePolicy, QVBoxLayout, QWidget)

from . import design_tiles, design_tools, ui_tokens
from .qt_controls import button, design_divider, dialog_footer, styled_label

NAMES, HELP = design_tiles.CONTROL_NAMES, design_tiles.HELP


def _outline(rings, closed=True):
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)
    for ring in rings:
        path.moveTo(*ring[0])
        for point in ring[1:]:
            path.lineTo(*point)
        if closed:
            path.closeSubpath()
    return path


class TilePreview(QWidget):
    """Paints a design_tiles.Scene. The paper is white in both themes."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(280, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.scene = None

    def show_scene(self, scene):
        self.scene = scene
        if scene is not None:
            self.fills = [(_outline(rings), color) for rings, color in scene.fills]
            self.cuts = QPainterPath()
            for path in scene.paths:
                self.cuts.addPath(_outline((path.points,), path.closed))
        self.update()

    def paintEvent(self, _event):
        scene = self.scene
        if scene is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = min((self.width() - 24) / scene.width, (self.height() - 24) / scene.height)
        painter.translate((self.width() - scene.width * scale) / 2, (self.height() - scene.height * scale) / 2)
        painter.scale(scale, scale)

        def pen(color, width=1.0):
            made = QPen(QColor(color), width)
            made.setCosmetic(True)
            return made

        accent = QColor(ui_tokens.ACCENT_LIGHT)
        painter.setPen(pen("#808080"))
        painter.setBrush(QColor("#ffffff"))
        painter.drawRect(QRectF(0, 0, scene.width, scene.height))
        painter.save()
        if scene.marks is not None:   # one sheet: its part of the design only
            frame = scene.frames[0][0]
            painter.setClipRect(QRectF(frame.x, frame.y, frame.w, frame.h))
        painter.setPen(Qt.PenStyle.NoPen)
        for outline, color in self.fills:
            painter.fillPath(outline, QColor(color or "#d5d8de"))
        painter.restore()
        shade = QColor(accent)
        shade.setAlpha(60)
        for rect in scene.overlaps:
            painter.fillRect(QRectF(rect.x, rect.y, rect.w, rect.h), shade)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(pen("#d02020", 1.2))
        painter.drawPath(self.cuts)
        dashed = pen(accent)
        dashed.setStyle(Qt.PenStyle.DashLine)
        for rect, _number in scene.frames:
            painter.setPen(dashed)
            painter.drawRect(QRectF(rect.x, rect.y, rect.w, rect.h))
        if scene.marks is not None:
            marks = scene.marks
            if marks.square is not None:
                box = marks.square
                painter.fillRect(QRectF(box.x, box.y, box.w, box.h), QColor("#000000"))
            stroke = QPen(QColor("#000000"), marks.thickness_mm)
            stroke.setCapStyle(Qt.PenCapStyle.FlatCap)
            painter.setPen(stroke)
            for ell in marks.ells:
                for x1, y1, x2, y2 in ell.arms():
                    painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
        self._numbers(painter, scene, scale, accent)
        painter.end()

    def _numbers(self, painter, scene, scale, accent):
        """Each sheet's number on a white disk, at a readable size whatever the zoom."""
        origin = painter.transform()
        painter.resetTransform()
        painter.scale(self.devicePixelRatioF(), self.devicePixelRatioF())
        ratio = self.devicePixelRatioF()
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        for rect, number in scene.frames:
            if not number:
                continue
            middle = origin.map(QPointF(rect.x + rect.w / 2, rect.y + rect.h / 2)) / ratio
            side = painter.fontMetrics().height() * 1.6
            if min(rect.w, rect.h) * scale < side * 0.8:
                continue   # the sheets are drawn too small to number; the Show list names them
            disk = QRectF(middle.x() - side / 2, middle.y() - side / 2, side, side)
            painter.setPen(QPen(accent, 1.5))
            painter.setBrush(QColor("#ffffff"))
            painter.drawEllipse(disk)
            painter.setPen(accent)
            painter.drawText(disk, Qt.AlignmentFlag.AlignCenter, str(number))


class TileDialog(QDialog):
    """Tile Design. `chosen(plan)` is emitted for the footer's button; the owner saves and closes."""

    chosen = Signal(object)

    def __init__(self, project, parent=None, *, unit="mm", options=None):
        super().__init__(parent)
        self.setWindowTitle("Tile Design")
        self.setMinimumSize(620, 460)
        self.resize(860, 580)
        self.project = project
        self.scale = design_tools.mm_per_unit(unit)
        self.unit = unit
        self.options = options or design_tiles.starting_options(project)
        self.plan = None
        self._loading = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        body = QHBoxLayout()
        body.setSpacing(0)
        outer.addLayout(body, 1)

        left = QVBoxLayout()
        left.setContentsMargins(12, 12, 12, 12)
        left.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.show_sheet = QComboBox()
        self.show_sheet.setAccessibleName(NAMES["show"])
        caption = QLabel(NAMES["show"])
        caption.setBuddy(self.show_sheet)
        row.addWidget(caption)
        row.addWidget(self.show_sheet, 1)
        left.addLayout(row)
        self.preview = TilePreview()
        self.preview.setAccessibleName("Preview")
        left.addWidget(self.preview, 1)
        body.addLayout(left, 1)
        divider = design_divider(vertical=True)
        divider.setMaximumHeight(16777215)
        body.addWidget(divider)

        right = QWidget()
        right.setFixedWidth(270)
        column = QVBoxLayout(right)
        column.setContentsMargins(14, 12, 14, 12)
        column.setSpacing(8)
        column.addWidget(styled_label("Sheet", role="panelTitle"))
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(10)
        column.addLayout(form)

        def number(key, low, high):
            box = QDoubleSpinBox(decimals=2 if unit == "in" else 1, minimum=low / self.scale, maximum=high / self.scale,
                                 singleStep=0.1 if unit == "in" else 1, keyboardTracking=False)
            box.setSuffix(f" {unit}")
            box.valueChanged.connect(lambda _value: self._edited())
            return add(key, box)

        def add(key, widget):
            widget.setAccessibleName(NAMES[key])
            widget.setToolTip(HELP.get(key, ""))
            form.addRow(NAMES[key], widget)
            return widget

        self.size_box = add("size", QComboBox())
        self.size_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.size_box.addItems([name for name, _w, _h in design_tiles.sheet_sizes()] + [design_tiles.CUSTOM])
        self.width_box = number("width", design_tiles.MIN_MM, design_tiles.MAX_MM)
        self.height_box = number("height", design_tiles.MIN_MM, design_tiles.MAX_MM)
        self.orientation = add("orientation", QComboBox())
        self.orientation.addItems(["Portrait", "Landscape"])
        self.overlap = number("overlap", 0, design_tiles.MAX_OVERLAP_MM)
        self.registration = QCheckBox(NAMES["registration"])
        self.registration.setToolTip(HELP["registration"])
        form.addRow(self.registration)
        self.margin = number("margin", 0, 100)

        def caption_label(name):
            label = styled_label("", role="caption")
            label.setObjectName(name)
            label.setWordWrap(True)
            column.addWidget(label)
            return label

        self.untested = caption_label("untested")
        self.untested.setText(design_tiles.UNTESTED)
        self.notes = caption_label("notes")
        column.addStretch(1)
        self.summary = caption_label("summary")
        body.addWidget(right)

        outer.addWidget(design_divider())
        self.export_button = button("", self.export, primary=True)
        self.export_button.setDefault(True)
        self.cancel_button = button("Cancel", self.reject, role="secondary")
        footer = dialog_footer(cancel=self.cancel_button, primary=self.export_button)
        footer.setContentsMargins(12, 8, 12, 8)
        outer.addLayout(footer)

        self.size_box.currentTextChanged.connect(self._size_chosen)
        self.orientation.currentIndexChanged.connect(self._turned)
        self.registration.toggled.connect(lambda _on: self._edited())
        self.show_sheet.currentIndexChanged.connect(lambda _index: self._show_scene())
        self._load()

    def _load(self):
        """Show `options` in the controls, then plan the sheets."""
        options = self.options
        self._loading = True
        self.size_box.setCurrentText(design_tiles.size_name(options.width, options.height))
        self.orientation.setCurrentIndex(0 if options.width <= options.height else 1)
        for box, value in ((self.width_box, options.width), (self.height_box, options.height),
                           (self.overlap, options.overlap), (self.margin, options.margin)):
            box.setValue(value / self.scale)
        self.registration.setChecked(options.registration)
        self._loading = False
        self._refresh()

    def _size_chosen(self, name):
        if not self._loading and name != design_tiles.CUSTOM:
            self.options = design_tiles.resized(self.options, name)
            self._load()

    def _turned(self, index):
        options = self.options
        if not self._loading and (options.width <= options.height) != (index == 0):
            self.options = replace(options, width=options.height, height=options.width)
            self._load()

    def _millimeters(self, box, held):
        """The box's value, or the exact one it was given while it still shows that rounded."""
        value = box.value() * self.scale
        return held if abs(value - held) <= 0.5 * 10 ** -box.decimals() * self.scale + 1e-9 else value

    def _edited(self):
        if self._loading:
            return
        held = self.options
        self.options = design_tiles.Options(
            self._millimeters(self.width_box, held.width), self._millimeters(self.height_box, held.height),
            self._millimeters(self.overlap, held.overlap), self.registration.isChecked(),
            self._millimeters(self.margin, held.margin))
        self._load()

    def _refresh(self):
        try:
            self.plan, problem = design_tiles.plan(self.project, self.options), ""
        except ValueError as error:
            self.plan, problem = None, str(error)
        marks = self.options.registration
        self.margin.setEnabled(not marks)
        self.untested.setVisible(marks)
        self.export_button.setText((design_tiles.EXPORT_LABEL if marks else design_tiles.CUT_FILES_LABEL).replace("&", "&&"))
        self.export_button.setEnabled(self.plan is not None)
        self.summary.setText(self.plan.summary() if self.plan else problem)
        self.notes.setText("\n".join(self.plan.notes) if self.plan else "")
        self.notes.setVisible(bool(self.plan and self.plan.notes))
        chosen = self.show_sheet.currentIndex()
        self._loading = True
        self.show_sheet.clear()
        self.show_sheet.addItem(design_tiles.WHOLE_DESIGN)
        self.show_sheet.addItems([sheet.title() for sheet in self.plan.sheets] if self.plan else [])
        self.show_sheet.setCurrentIndex(chosen if 0 < chosen < self.show_sheet.count() else 0)
        self.show_sheet.setEnabled(self.plan is not None)
        self._loading = False
        self._show_scene()

    def _show_scene(self):
        if self._loading:
            return
        index = self.show_sheet.currentIndex()
        if self.plan is None:
            self.preview.show_scene(None)
        elif index <= 0:
            self.preview.show_scene(design_tiles.overview(self.plan))
        else:
            self.preview.show_scene(design_tiles.sheet_scene(self.plan, self.plan.sheets[index - 1]))

    def export(self):
        if self.plan is not None:
            self.chosen.emit(self.plan)
