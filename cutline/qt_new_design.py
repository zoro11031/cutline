"""The New Design dialog for Qt: presets by group on the left, the page's settings on
the right. Click selects a preset, double-click or Enter creates the design, and the
arrow keys move between presets."""

from dataclasses import replace

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox,
                               QFormLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QStackedWidget,
                               QStyle, QStyledItemDelegate, QTabBar, QVBoxLayout, QWidget)

from . import graphtec, new_design
from .qt_controls import _dimmest_legible, _mix, accent_color, button, design_divider, dialog_footer, styled_label

CARD = QSize(160, 144)
PAGE_BOX = 68   # the page outline fits a square this wide, at its aspect
NAME_SAMPLE = "portrait (9 cards)"   # the longest line of a preset name wrapped to two


class PresetDelegate(QStyledItemDelegate):
    """One preset as a card: the page outline at its aspect with its mark, the name and the size."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.unit = "mm"

    @staticmethod
    def size_font(font):
        """The size line's font: a step under the name's."""
        font = QFont(font)
        font.setWeight(QFont.Weight.Normal)
        font.setPointSizeF(max(7.5, font.pointSizeF() * 0.9))
        return font

    def sizeHint(self, option, _index):
        """CARD, or larger if the font needs it to fit two lines of name and one of size."""
        bold = QFont(option.font)
        bold.setWeight(QFont.Weight.DemiBold)
        metrics = QFontMetrics(bold)
        # paint's layout: 4 px around the face, the page box 10 px down, 4 px to the name, 1 px to the size.
        return QSize(max(CARD.width(), metrics.horizontalAdvance(NAME_SAMPLE) + 24),
                     max(CARD.height(), 93 + 3 * metrics.height()))

    def paint(self, painter, option, index):
        preset = index.data(Qt.ItemDataRole.UserRole)
        if preset is None:
            return
        pal = option.palette
        window = pal.window().color()
        text = pal.windowText().color()
        dark = window.lightnessF() <= 0.5
        accent = accent_color(pal)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        rect = QRectF(option.rect).adjusted(4, 4, -4, -4)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        face = _mix(window, QColor("#ffffff"), 0.04) if dark else QColor("#ffffff")
        painter.setBrush(face)
        painter.setPen(QPen(accent if selected else _mix(window, text, 0.18), 2 if selected else 1))
        painter.drawRoundedRect(rect, 6, 6)
        # The page at its aspect, white with a thin edge, in the box at the top of the card.
        box = QRectF(rect.left(), rect.top() + 10, rect.width(), PAGE_BOX)
        scale = (PAGE_BOX - 8) / max(preset.width, preset.height)
        page_w, page_h = preset.width * scale, preset.height * scale
        page = QRectF(box.center().x() - page_w / 2, box.center().y() - page_h / 2, page_w, page_h)
        painter.setBrush(QColor("#ffffff") if preset.mark != new_design.GRID else QColor("#e0e0e0"))
        painter.setPen(QPen(_mix(window, text, 0.55), 1))
        painter.drawRect(page)
        painter.setPen(QPen(accent if preset.mark in (new_design.MARKS, new_design.CARDS) else QColor("#9a9a9a"), 1))
        for (x0, y0), (x1, y1) in new_design.mark_geometry(preset.mark, preset.width, preset.height):
            painter.drawLine(page.left() + x0 * scale, page.top() + y0 * scale,
                             page.left() + x1 * scale, page.top() + y1 * scale)
        # Name, bold, then the size in the dialog's unit.
        font = QFont(option.font)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(text)
        metrics = painter.fontMetrics()
        name_rect = QRectF(rect.left() + 6, box.bottom() + 4, rect.width() - 12, 2 * metrics.height())
        flags = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
        used = painter.boundingRect(name_rect, flags, preset.name)
        painter.drawText(name_rect, flags, preset.name)
        painter.setFont(self.size_font(option.font))
        painter.setPen(_dimmest_legible(text, face))
        size_top = min(used.bottom(), name_rect.bottom()) + 1
        size_rect = QRectF(rect.left() + 6, size_top, rect.width() - 12, metrics.height())
        painter.drawText(size_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                         preset.size_text(self.unit))
        painter.restore()


class PresetList(QListWidget):
    """A group's cards in a grid; the arrow keys move between them."""

    def __init__(self, delegate):
        super().__init__()
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        self.setFlow(QListWidget.Flow.LeftToRight)
        self.setWrapping(True)
        self.setSpacing(2)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setItemDelegate(delegate)
        self.setFrameShape(QListWidget.Shape.NoFrame)

    def add(self, preset):
        item = QListWidgetItem(preset.name)
        item.setData(Qt.ItemDataRole.UserRole, preset)
        item.setToolTip(f"{preset.name}\n{preset.size_text()}")
        self.addItem(item)
        return item

    def preset(self, item=None):
        item = item or self.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None


class NewDesignDialog(QDialog):
    """New Design. The dialog closes, then created(details) is emitted."""

    created = Signal(object)

    def __init__(self, parent=None, *, unit="mm", mat=None, groups=None):
        super().__init__(parent)
        self.setWindowTitle("New Design")
        self.setMinimumSize(620, 420)
        self.resize(780, 480)
        self.groups = groups or new_design.presets()
        self.details = None
        self._loading = False
        self.delegate = PresetDelegate(self)
        self.delegate.unit = unit
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        outer.addLayout(body, 1)

        # Left: the groups as tabs over their cards.
        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setAccessibleName("Preset groups")
        column.addWidget(self.tabs)
        column.addWidget(design_divider())
        self.stack = QStackedWidget()
        column.addWidget(self.stack, 1)
        self.lists = {}
        for group in self.groups:
            cards = PresetList(self.delegate)
            cards.setAccessibleName(f"{group} presets")
            for preset in self.groups[group]:
                cards.add(preset)
            cards.currentItemChanged.connect(lambda item, _previous=None, cards=cards: self._picked(cards, item))
            cards.itemActivated.connect(lambda _item: self.create())
            cards.itemDoubleClicked.connect(lambda _item: self.create())
            self.lists[group] = cards
            self.stack.addWidget(cards)
            self.tabs.addTab(group)
        self.tabs.currentChanged.connect(self._group_changed)
        body.addWidget(left, 1)
        divider = design_divider(vertical=True)
        divider.setMaximumHeight(16777215)   # as tall as the dialog, not a toolbar
        body.addWidget(divider)

        # Right: the details of the page to make.
        right = QWidget()
        right.setFixedWidth(236)
        form_column = QVBoxLayout(right)
        form_column.setContentsMargins(14, 12, 14, 12)
        form_column.setSpacing(8)
        form_column.addWidget(styled_label("Page", role="panelTitle"))
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(10)
        form_column.addLayout(form)
        self.name = QLineEdit()
        self.name.setAccessibleName("Name")
        self.name.setPlaceholderText("Untitled")
        form.addRow("Name", self.name)
        self.width = QDoubleSpinBox(decimals=2, minimum=0.01, maximum=1000, singleStep=1, keyboardTracking=False)
        self.width.setAccessibleName("Width")
        self.height = QDoubleSpinBox(decimals=2, minimum=0.01, maximum=1000, singleStep=1, keyboardTracking=False)
        self.height.setAccessibleName("Height")
        form.addRow("Width", self.width)
        form.addRow("Height", self.height)
        self.units = QComboBox()
        self.units.setAccessibleName("Units")
        for key in new_design.UNITS:
            self.units.addItem(key, key)
        self.units.setCurrentIndex(self.units.findData(unit))
        form.addRow("Units", self.units)
        self.orientation = QComboBox()
        self.orientation.setAccessibleName("Orientation")
        self.orientation.addItem("Portrait", True)
        self.orientation.addItem("Landscape", False)
        form.addRow("Orientation", self.orientation)
        self.mat = QComboBox()
        self.mat.setAccessibleName("Cutting mat")
        for key, label in graphtec.MAT_OPTIONS.items():
            self.mat.addItem(label, key)
        form.addRow("Mat", self.mat)
        self.registration = QCheckBox("Registration marks")
        self.registration.setAccessibleName("Registration marks")
        form.addRow(self.registration)
        self.problem = styled_label("", role="caption")
        self.problem.setWordWrap(True)
        form_column.addWidget(self.problem)
        form_column.addStretch(1)
        self.summary = styled_label("", role="caption")
        self.summary.setWordWrap(True)
        form_column.addWidget(self.summary)
        body.addWidget(right)

        outer.addWidget(design_divider())
        self.create_button = button("Create", self.create, primary=True)
        self.create_button.setDefault(True)
        self.cancel_button = button("Cancel", self.reject, role="secondary")
        footer = dialog_footer(cancel=self.cancel_button, primary=self.create_button)
        footer.setContentsMargins(12, 8, 12, 8)
        outer.addLayout(footer)

        self.width.valueChanged.connect(lambda _value: self._edited())
        self.height.valueChanged.connect(lambda _value: self._edited())
        self.name.textEdited.connect(lambda _text: self._edited())
        self.units.currentIndexChanged.connect(lambda _index: self._unit_changed())
        self.orientation.currentIndexChanged.connect(lambda _index: self._orientation_changed())
        self.mat.currentIndexChanged.connect(lambda _index: self._edited())
        self.registration.toggled.connect(lambda _checked: self._edited())

        first = new_design.first_preset(self.groups)
        if mat in graphtec.MAT_OPTIONS and first.group != new_design.RECENT:
            first = replace(first, mat=mat)   # keep the open design's mat
        self.select(first.key)
        self._show(new_design.Details.of(first, unit))

    # Cards -------------------------------------------------------------------------------------
    def select(self, key):
        """Select the card with this preset key, switching to its group."""
        for index, cards in enumerate(self.lists.values()):
            for row in range(cards.count()):
                if cards.item(row).data(Qt.ItemDataRole.UserRole).key == key:
                    self.tabs.setCurrentIndex(index)
                    self.stack.setCurrentIndex(index)
                    cards.setCurrentRow(row)
                    cards.setFocus()
                    return True
        return False

    def current_group(self):
        return self.tabs.tabText(self.tabs.currentIndex())

    def current_preset(self):
        return self.lists[self.current_group()].preset()

    def _group_changed(self, index):
        self.stack.setCurrentIndex(index)
        cards = self.lists[self.tabs.tabText(index)]
        if cards.currentItem() is None and cards.count():
            cards.setCurrentRow(0)
        elif cards.currentItem() is not None:
            self._picked(cards, cards.currentItem())
        cards.setFocus()

    def _picked(self, cards, item):
        if item is None:
            return
        preset = cards.preset(item)
        self._show(new_design.Details.of(preset, self.units.currentData()))

    # Details -----------------------------------------------------------------------------------
    def _show(self, details):
        self._loading = True
        try:
            self.details = details
            self.name.setText(details.name)
            self.name.setCursorPosition(0)
            self.width.setValue(details.width)
            self.height.setValue(details.height)
            self.units.setCurrentIndex(self.units.findData(details.unit))
            self.orientation.setCurrentIndex(self.orientation.findData(details.portrait))
            self.mat.setCurrentIndex(self.mat.findData(details.mat))
            self.registration.setChecked(details.registration)
        finally:
            self._loading = False
        self._refresh()

    def _exact(self, spin, held):
        """The box's value, or the exact `held` one while the box shows it rounded to its
        decimals: 8.27 in on view keeps A4's 8.2677 in, so a round trip keeps 210 mm."""
        value = spin.value()
        return held if abs(value - held) <= 0.5 * 10 ** -spin.decimals() + 1e-12 else value

    def _from_form(self):
        held = self.details
        width = self._exact(self.width, held.width) if held is not None else self.width.value()
        height = self._exact(self.height, held.height) if held is not None else self.height.value()
        return new_design.Details(self.name.text().strip(), width, height,
                                    self.units.currentData(), self.orientation.currentData(),
                                    self.mat.currentData(), self.registration.isChecked(),
                                    held.layout if held is not None else "")

    def _edited(self):
        if self._loading:
            return
        details = self._from_form()
        portrait = details.width <= details.height
        self._loading = True
        self.orientation.setCurrentIndex(self.orientation.findData(portrait))
        self._loading = False
        self.details = new_design.Details(details.name, details.width, details.height, details.unit, portrait,
                                            details.mat, details.registration, details.layout)
        self._refresh()

    def _unit_changed(self):
        if self._loading or self.details is None:
            return
        unit = self.units.currentData()
        self.delegate.unit = unit
        for cards in self.lists.values():
            cards.viewport().update()
        edited = replace(self._from_form(), unit=self.details.unit)   # the values on view, in the unit they were in
        self._show(edited.in_unit(unit))

    def _orientation_changed(self):
        if self._loading or self.details is None:
            return
        self._show(self._from_form().turned(self.orientation.currentData()))

    def _refresh(self):
        problem = self.details.problem() if self.details is not None else "Choose a preset."
        self.problem.setText(problem or "")
        self.create_button.setEnabled(problem is None)
        if self.details is not None:
            width, height = self.details.size_mm()
            marks = new_design.marks_text(self.details)
            self.summary.setText(f"{new_design.size_text(width, height)} · "
                                 f"{graphtec.MAT_OPTIONS[self.details.mat]}{marks}")

    def project(self):
        """The design Create would make."""
        return new_design.project_for(self.details)

    def create(self):
        if self.details is None or self.details.problem():
            return
        details = self.details
        self.accept()
        self.created.emit(details)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.create_button.isEnabled():
            self.create()
            return
        super().keyPressEvent(event)
