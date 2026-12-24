"""Matrix Copy for Qt: the copies on the sheet on the left, their settings on the right."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QSpinBox,
                               QVBoxLayout, QWidget)

from . import design_tiles, matrix_copy
from .qt_controls import button, design_divider, dialog_footer, styled_label
from .qt_design_tiles import TilePreview

NAMES, HELP = matrix_copy.CONTROL_NAMES, matrix_copy.HELP


class MatrixCopyDialog(QDialog):
    """`chosen(options)` is emitted for Apply Copies, and `chosen(None)` for Remove Copies."""

    chosen = Signal(object)

    def __init__(self, artwork, sheet_mm, parent=None, *, options=None, active=False, registration=False):
        super().__init__(parent)
        self.setWindowTitle("Matrix Copy")
        self.setMinimumSize(600, 420)
        self.resize(820, 540)
        self.artwork, self.sheet_mm = artwork, sheet_mm
        self.options = options or matrix_copy.Options()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        body = QHBoxLayout()
        body.setSpacing(0)
        outer.addLayout(body, 1)

        left = QVBoxLayout()
        left.setContentsMargins(12, 12, 12, 12)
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
        column.addWidget(styled_label("Copies of the whole job", role="panelTitle"))
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(10)
        column.addLayout(form)

        def add(key, box, value):
            box.setKeyboardTracking(False)
            box.setValue(value)
            box.setAccessibleName(NAMES[key])
            box.setToolTip(HELP.get(key, ""))
            box.valueChanged.connect(lambda _value: self._edited())
            form.addRow(NAMES[key], box)
            return box

        def length(key, most):
            return add(key, QDoubleSpinBox(decimals=2, maximum=most, suffix=" mm"), getattr(self.options, key))

        self.columns = add("columns", QSpinBox(minimum=1, maximum=matrix_copy.MAX_PER_SIDE), self.options.columns)
        self.rows = add("rows", QSpinBox(minimum=1, maximum=matrix_copy.MAX_PER_SIDE), self.options.rows)
        self.gap_x = length("gap_x", matrix_copy.MAX_SPACING_MM)
        self.gap_y = length("gap_y", matrix_copy.MAX_SPACING_MM)
        self.fill = QCheckBox(NAMES["fill"])
        self.fill.setToolTip(HELP["fill"])
        self.fill.setChecked(self.options.fill)
        self.fill.toggled.connect(lambda _on: self._edited())
        form.addRow(self.fill)
        self.margin = length("margin", matrix_copy.MAX_MARGIN_MM)

        def caption(text, name):
            label = QLabel(text)
            label.setProperty("role", "caption")
            label.setObjectName(name)
            label.setWordWrap(True)
            return label

        self.marks_note = caption(matrix_copy.REGISTRATION_NOTE, "marksNote")
        self.marks_note.setVisible(registration)
        column.addWidget(self.marks_note)
        column.addStretch(1)
        self.summary = caption("", "summary")
        column.addWidget(self.summary)
        body.addWidget(right)

        outer.addWidget(design_divider())
        self.apply_button = button("Apply Copies", self.apply, primary=True)
        self.apply_button.setDefault(True)
        self.remove_button = button("Remove Copies", lambda: self._finish(None), role="secondary")
        self.remove_button.setVisible(active)
        self.cancel_button = button("Cancel", self.reject, role="secondary")
        footer = dialog_footer(cancel=self.cancel_button, primary=self.apply_button, left=(self.remove_button,))
        footer.setContentsMargins(12, 8, 12, 8)
        outer.addLayout(footer)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._refresh()

    def _edited(self):
        self.options = matrix_copy.Options(self.columns.value(), self.rows.value(), self.gap_x.value(),
                                           self.gap_y.value(), self.fill.isChecked(), self.margin.value())
        self._refresh()

    def _refresh(self):
        fill = self.options.fill
        for box in (self.columns, self.rows):
            box.setEnabled(not fill)
        self.margin.setEnabled(fill)
        try:
            copied, text, usable = matrix_copy.preview(self.artwork, self.options, self.sheet_mm)
        except ValueError as error:
            copied, text, usable = None, str(error), False
        self.preview.show_scene(design_tiles.Scene(*self.sheet_mm, paths=copied.paths) if copied else None)
        self.summary.setText(text)
        self.apply_button.setEnabled(usable)

    def apply(self):
        # A spin box commits typed digits when it loses focus; Enter in one arrives here first.
        for box in (self.columns, self.rows, self.gap_x, self.gap_y, self.margin):
            box.interpretText()
        if self.apply_button.isEnabled():
            self._finish(self.options)

    def _finish(self, options):
        self.chosen.emit(options)
        self.accept()
