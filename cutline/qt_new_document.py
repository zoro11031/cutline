"""Design's New Document dialog, in the Craft apps' style: preset cards by group
(Recent, Cut Mats, Paper and Card, Print and Cut), each drawn in code, with the
details of the chosen page on the right and Create / Cancel. Click picks a
card, double-click creates, the arrow keys move between cards. What it makes
is what Page Setup can set up: new_document.project_for(details)."""

from dataclasses import replace

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QStackedWidget,
                               QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from . import graphtec, new_document
from .qt_controls import DockTabBar, _dimmest_legible, _mix, accent_color, design_divider, styled_label

CARD = QSize(132, 128)
PAGE_BOX = 68   # the page outline fits a square this wide, at its aspect
SIZE_SAMPLE = "888.8 × 888.8 mm"   # as wide as the widest size line a card shows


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
        """CARD, grown where a larger text size needs it to hold the name and size lines."""
        bold = QFont(option.font)
        bold.setWeight(QFont.Weight.DemiBold)
        line = QFontMetrics(bold).height()
        widest = QFontMetrics(self.size_font(option.font)).horizontalAdvance(SIZE_SAMPLE)
        # paint's layout: 4 px around the face, the page box 10 px down, 4 px to the name, 1 px to the size.
        return QSize(max(CARD.width(), widest + 24), max(CARD.height(), 93 + 2 * line))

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
        painter.setBrush(QColor("#ffffff") if preset.mark != new_document.GRID else QColor("#e0e0e0"))
        painter.setPen(QPen(_mix(window, text, 0.55), 1))
        painter.drawRect(page)
        painter.setPen(QPen(accent if preset.mark in (new_document.MARKS, new_document.CARDS) else QColor("#9a9a9a"), 1))
        for (x0, y0), (x1, y1) in new_document.mark_geometry(preset.mark, preset.width, preset.height):
            painter.drawLine(page.left() + x0 * scale, page.top() + y0 * scale,
                             page.left() + x1 * scale, page.top() + y1 * scale)
        # Name, bold, then the size in the dialog's unit.
        font = QFont(option.font)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(text)
        metrics = painter.fontMetrics()
        name_rect = QRectF(rect.left() + 6, box.bottom() + 4, rect.width() - 12, metrics.height())
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                         metrics.elidedText(preset.name, Qt.TextElideMode.ElideRight, int(name_rect.width())))
        painter.setFont(self.size_font(option.font))
        painter.setPen(_dimmest_legible(text, face))
        size_rect = QRectF(rect.left() + 6, name_rect.bottom() + 1, rect.width() - 12, metrics.height())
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
        self.setProperty("role", "presetCards")

    def add(self, preset):
        item = QListWidgetItem(preset.name)
        item.setData(Qt.ItemDataRole.UserRole, preset)
        item.setToolTip(f"{preset.name}\n{preset.size_text()}")
        self.addItem(item)
        return item

    def preset(self, item=None):
        item = item or self.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None


class NewDocumentDialog(QDialog):
    """New Document. created(details) fires with the page to make; the dialog closes itself."""

    created = Signal(object)

    def __init__(self, parent=None, *, unit="mm", mat=None, groups=None):
        super().__init__(parent)
        self.setWindowTitle("New Document")
        self.setObjectName("newDocument")
        self.setMinimumSize(620, 420)
        self.resize(720, 460)
        self.groups = groups or new_document.presets()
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
        self.tabs = DockTabBar()
        self.tabs.setAccessibleName("Preset groups")
        column.addWidget(self.tabs)
        column.addWidget(design_divider())
        self.stack = QStackedWidget()
        column.addWidget(self.stack, 1)
        self.lists = {}
        for group in new_document.GROUPS:
            cards = PresetList(self.delegate)
            cards.setAccessibleName(f"{group} presets")
            for preset in self.groups.get(group, ()):
                cards.add(preset)
            cards.currentItemChanged.connect(lambda item, _previous=None, cards=cards: self._picked(cards, item))
            cards.itemActivated.connect(lambda _item: self.create())
            cards.itemDoubleClicked.connect(lambda _item: self.create())
            self.lists[group] = cards
            self.stack.addWidget(cards)
            self.tabs.addTab(group)
        self.tabs.currentChanged.connect(self._group_changed)
        body.addWidget(left, 1)
        body.addWidget(design_divider(vertical=True))

        # Right: the details of the page to make.
        right = QWidget()
        right.setObjectName("newDocumentDetails")
        right.setFixedWidth(236)
        form_column = QVBoxLayout(right)
        form_column.setContentsMargins(14, 12, 14, 12)
        form_column.setSpacing(8)
        form_column.addWidget(styled_label("Preset Details", role="panelTitle"))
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
        for key in new_document.UNITS:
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
        footer = QHBoxLayout()
        footer.setContentsMargins(12, 8, 12, 8)
        outer.addLayout(footer)
        footer.addStretch(1)
        self.buttons = QDialogButtonBox()
        self.create_button = self.buttons.addButton("Create", QDialogButtonBox.ButtonRole.AcceptRole)
        self.create_button.setDefault(True)
        self.cancel_button = self.buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        self.buttons.accepted.connect(self.create)
        self.buttons.rejected.connect(self.reject)
        footer.addWidget(self.buttons)

        self.width.valueChanged.connect(lambda _value: self._edited())
        self.height.valueChanged.connect(lambda _value: self._edited())
        self.name.textEdited.connect(lambda _text: self._edited())
        self.units.currentIndexChanged.connect(lambda _index: self._unit_changed())
        self.orientation.currentIndexChanged.connect(lambda _index: self._orientation_changed())
        self.mat.currentIndexChanged.connect(lambda _index: self._edited())
        self.registration.toggled.connect(lambda _checked: self._edited())

        first = new_document.first_preset(self.groups)
        if mat in graphtec.MAT_OPTIONS and first.group != new_document.RECENT:
            first = replace(first, mat=mat)   # the design's mat, unless Recent says which
        self.select(first.key)
        # Selecting shows the card's own details; the first card shows these, with the design's mat.
        self._show(new_document.Details.of(first, unit))

    # Cards -------------------------------------------------------------------------------------
    def select(self, key):
        """Select the card with this preset key, switching to its group."""
        for index, group in enumerate(new_document.GROUPS):
            cards = self.lists[group]
            for row in range(cards.count()):
                if cards.item(row).data(Qt.ItemDataRole.UserRole).key == key:
                    self.tabs.setCurrentIndex(index)
                    self.stack.setCurrentIndex(index)
                    cards.setCurrentRow(row)
                    cards.setFocus()
                    return True
        return False

    def current_group(self):
        return new_document.GROUPS[self.tabs.currentIndex()]

    def current_preset(self):
        return self.lists[self.current_group()].preset()

    def _group_changed(self, index):
        self.stack.setCurrentIndex(index)
        cards = self.lists[new_document.GROUPS[index]]
        if cards.currentItem() is None and cards.count():
            cards.setCurrentRow(0)
        elif cards.currentItem() is not None:
            self._picked(cards, cards.currentItem())
        cards.setFocus()

    def _picked(self, cards, item):
        if item is None:
            return
        preset = cards.preset(item)
        self._show(new_document.Details.of(preset, self.units.currentData()))

    # Details -----------------------------------------------------------------------------------
    def _show(self, details):
        self._loading = True
        try:
            self.details = details
            self.name.setText(details.name)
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
        return new_document.Details(self.name.text().strip(), width, height,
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
        self.details = new_document.Details(details.name, details.width, details.height, details.unit, portrait,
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
            marks = new_document.marks_text(self.details)
            self.summary.setText(f"{new_document.size_text(width, height)} · {graphtec.MAT_OPTIONS[self.details.mat]}{marks}")

    def project(self):
        """The page as the details stand."""
        return new_document.project_for(self.details)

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
