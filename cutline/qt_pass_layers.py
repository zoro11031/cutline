"""Edit a copy of the full pass sequence before applying it to Send."""

from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QLabel, QScrollArea,
                               QSpinBox, QToolButton, QVBoxLayout, QWidget)

from .graphtec import MAX_PASSES, PassLayer
from .qt_controls import SettingsWheel, button


class PassLayersDialog(QDialog):
    def __init__(self, parent, layers):
        super().__init__(parent)
        self.settings_wheel = SettingsWheel(self)
        self.setWindowTitle("Pass layers")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Layers run from top to bottom. Set the pass count for each layer."))
        if layers[-1].depth is None:
            layout.addWidget(QLabel("Depth is manual for all layers. Set an AutoBlade depth in Cut Settings to change it."))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        layout.addWidget(self.scroll)
        actions = QHBoxLayout()
        self.add_layer = button("Add layer", self._add, role="secondary")
        self.add_layer.setAutoDefault(False)
        actions.addWidget(self.add_layer)
        actions.addStretch()
        self.total = QLabel()
        actions.addWidget(self.total)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.apply = buttons.addButton("Apply", QDialogButtonBox.ButtonRole.AcceptRole)
        self.apply.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._show_layers(layers, 0)
        # Leave space for both a scrollbar and two-digit layer numbers.
        width = self.scroll.widget().sizeHint().width() + self.scroll.verticalScrollBar().sizeHint().width()
        self.scroll.setMinimumWidth(width + self.fontMetrics().height())
        self.scroll.setMinimumHeight(8 * self.fontMetrics().height())

    def layers(self):
        return [PassLayer(**{key: field.value() if field.value() >= 0 else None for key, field in row.items()})
                for row in self.rows]

    def _show_layers(self, layers, focus):
        body = QWidget()
        grid = QGridLayout(body)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        for column, name in enumerate(("Layer", "Force", "Speed", "Depth", "Passes")):
            grid.addWidget(QLabel(name), 0, column)
        self.rows, self.up, self.down, self.remove = [], [], [], []
        for i, layer in enumerate(layers):
            last = i == len(layers) - 1
            grid.addWidget(QLabel(f"{i + 1} (final)" if last else str(i + 1)), i + 1, 0)
            row = {}
            for column, (key, high) in enumerate((("force", 40), ("speed", 30), ("depth", 10), ("passes", MAX_PASSES)), 1):
                field = QSpinBox()
                value = getattr(layer, key)
                field.setAccessibleName(f"Layer {i + 1} {key}")
                if value is None:
                    field.setRange(-1, -1)
                    field.setSpecialValueText("Manual")
                    field.setEnabled(False)
                else:
                    field.setRange(0 if key == "depth" else 1, high)
                    field.setValue(value)
                row[key] = field
                grid.addWidget(field, i + 1, column)
            row["passes"].valueChanged.connect(self._limit)
            self.rows.append(row)
            for column, (target, step, arrow, enabled) in enumerate((
                    (self.up, -1, Qt.ArrowType.UpArrow, i > 0),
                    (self.down, 1, Qt.ArrowType.DownArrow, not last)), 5):
                move = QToolButton(arrowType=arrow)
                move.setToolTip(f"Move layer {i + 1} {'up' if step < 0 else 'down'}")
                move.setAccessibleName(move.toolTip())
                move.setEnabled(enabled)
                move.clicked.connect(lambda checked=False, i=i, step=step: self._move(i, step))
                target.append(move)
                grid.addWidget(move, i + 1, column)
            remove = button("Remove", lambda i=i: self._move(i, 0), role="secondary")
            remove.setAccessibleName(f"Remove layer {i + 1}")
            remove.setAutoDefault(False)
            remove.setEnabled(len(layers) > 1)
            self.remove.append(remove)
            grid.addWidget(remove, i + 1, 7)
        old = self.scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        self.scroll.setWidget(body)
        self._limit()
        field = self.rows[focus]["force"]
        field.setFocus()
        self.scroll.ensureWidgetVisible(field)

    def _limit(self):
        total = sum(row["passes"].value() for row in self.rows)
        self.total.setText(f"Total passes: {total} of {MAX_PASSES}")
        self.add_layer.setEnabled(total < MAX_PASSES)
        for row in self.rows:
            field = row["passes"]
            field.setMaximum(field.value() + MAX_PASSES - total)

    def _add(self):
        layers = self.layers()
        layers.append(replace(layers[-1], passes=1))
        self._show_layers(layers, -1)

    def _move(self, index, step):
        layers = self.layers()
        layer = layers.pop(index)
        if step:
            layers.insert(index + step, layer)
        self._show_layers(layers, min(index + step, len(layers) - 1))
