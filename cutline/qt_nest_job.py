"""Nest Job for Qt: the nested sheet on the left, its settings on the right."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QVBoxLayout, QWidget)

from . import design_tiles, nest_job
from .qt_controls import button, design_divider, dialog_footer, styled_label
from .qt_design_tiles import TilePreview

NAMES, HELP = nest_job.CONTROL_NAMES, nest_job.HELP


class NestJobDialog(QDialog):
    """`chosen(options)` is emitted for Apply Layout, and `chosen(None)` for Remove Layout."""

    chosen = Signal(object)

    def __init__(self, artwork, sheet_mm, parent=None, *, options=None, active=False, registration=False):
        super().__init__(parent)
        self.setWindowTitle("Nest Job")
        self.setMinimumSize(600, 420)
        self.resize(820, 540)
        self.artwork, self.sheet_mm = artwork, sheet_mm
        self.options = options or nest_job.Options()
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
        column.addWidget(styled_label("Nest the whole job", role="panelTitle"))
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(10)
        column.addLayout(form)

        def named(key, control):
            control.setAccessibleName(NAMES[key])
            control.setToolTip(HELP[key])
            return control

        def length(key, most):
            box = named(key, QDoubleSpinBox(decimals=2, maximum=most, suffix=" mm", keyboardTracking=False))
            box.setValue(getattr(self.options, key))
            box.valueChanged.connect(lambda _value: self._edited())
            form.addRow(NAMES[key], box)
            return box

        self.rotations = named("rotations", QComboBox())
        for turns, label in nest_job.ROTATIONS.items():
            self.rotations.addItem(label, turns)
        self.rotations.setCurrentIndex(self.rotations.findData(self.options.rotations))
        self.rotations.currentIndexChanged.connect(lambda _index: self._edited())
        form.addRow(NAMES["rotations"], self.rotations)
        self.padding = length("padding", nest_job.MAX_PADDING_MM)
        self.margin = length("margin", nest_job.MAX_MARGIN_MM)
        self.interlock = named("interlock", QCheckBox(NAMES["interlock"]))
        self.interlock.setChecked(self.options.interlock)
        self.interlock.toggled.connect(lambda _on: self._edited())
        form.addRow(self.interlock)

        def caption(text, name):
            label = QLabel(text)
            label.setProperty("role", "caption")
            label.setObjectName(name)
            label.setWordWrap(True)
            return label

        self.marks_note = caption(nest_job.REGISTRATION_NOTE, "marksNote")
        self.marks_note.setVisible(registration)
        column.addWidget(self.marks_note)
        column.addWidget(caption(nest_job.DESIGN_NOTE, "designNote"))
        column.addStretch(1)
        self.summary = caption("", "summary")
        column.addWidget(self.summary)
        body.addWidget(right)

        outer.addWidget(design_divider())
        self.apply_button = button("Apply Layout", self.apply, primary=True)
        self.apply_button.setDefault(True)
        self.remove_button = button("Remove Layout", lambda: self._finish(None), role="secondary")
        self.remove_button.setVisible(active)
        self.cancel_button = button("Cancel", self.reject, role="secondary")
        footer = dialog_footer(cancel=self.cancel_button, primary=self.apply_button, left=(self.remove_button,))
        footer.setContentsMargins(12, 8, 12, 8)
        outer.addLayout(footer)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._refresh()

    def _edited(self):
        self.options = nest_job.Options(self.rotations.currentData(), self.padding.value(), self.margin.value(),
                                        self.interlock.isChecked())
        self._refresh()

    def _refresh(self):
        try:
            moved, text, usable = nest_job.preview(self.artwork, self.options, self.sheet_mm)
        except ValueError as error:
            moved, text, usable = None, str(error), False
        self.preview.show_scene(design_tiles.Scene(*self.sheet_mm, paths=moved.paths) if moved else None)
        self.summary.setText(text)
        self.apply_button.setEnabled(usable)

    def apply(self):
        # A spin box commits typed digits when it loses focus; Enter in one arrives here first.
        for box in (self.padding, self.margin):
            box.interpretText()
        if self.apply_button.isEnabled():
            self._finish(self.options)

    def _finish(self, options):
        self.chosen.emit(options)
        self.accept()
