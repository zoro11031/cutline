"""Edit a copy of the full pass sequence before applying it to Send."""

from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QLabel, QScrollArea,
                               QSpinBox, QToolButton, QVBoxLayout, QWidget)

from .graphtec import MAX_PASSES, PassStage
from .qt_controls import SettingsWheel, button, styled_label

DEPTH_WARNING = ("Changing depth between passes is rarely needed and not yet verified on hardware. "
                 "Set depth for the stock and adjust force and speed first.")


class StagedPassesDialog(QDialog):
    def __init__(self, parent, stages, focus=0):
        super().__init__(parent)
        self.settings_wheel = SettingsWheel(self)
        self.setWindowTitle("Staged Passes")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._final_depth = stages[-1].depth
        self._saved_depths = None
        can_vary_depth = self._final_depth is not None
        has_different_depths = can_vary_depth and any(stage.depth != self._final_depth for stage in stages)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Stages run top to bottom."))
        if not can_vary_depth:
            manual_note = QLabel(
                "Blade depth is set manually on the cutter. Select an AutoBlade depth in Cut Settings to set depth per stage."
            )
            manual_note.setWordWrap(True)
            layout.addWidget(manual_note)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        layout.addWidget(self.scroll)

        self.allow_different_depths = QCheckBox("Allow different blade depths (advanced)")
        self.allow_different_depths.setEnabled(can_vary_depth)
        self.allow_different_depths.setChecked(has_different_depths)
        self.allow_different_depths.toggled.connect(self._toggle_depths)
        layout.addWidget(self.allow_different_depths)

        self.depth_warning = styled_label(DEPTH_WARNING, "warning")
        self.depth_warning.setWordWrap(True)
        self.depth_warning.setVisible(has_different_depths)
        layout.addWidget(self.depth_warning)

        self.unified_depth_note = styled_label("", "caption")
        self.unified_depth_note.setWordWrap(True)
        self.unified_depth_note.setVisible(False)
        layout.addWidget(self.unified_depth_note)

        actions = QHBoxLayout()
        self.add_stage = button("Add stage", self._add, role="secondary")
        self.add_stage.setAutoDefault(False)
        actions.addWidget(self.add_stage)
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

        self._show_stages(stages, max(0, min(focus, len(stages) - 1)))
        # Leave space for both a scrollbar and two-digit stage numbers.
        width = self.scroll.widget().sizeHint().width() + self.scroll.verticalScrollBar().sizeHint().width()
        self.scroll.setMinimumWidth(width + self.fontMetrics().height())
        self.scroll.setMinimumHeight(8 * self.fontMetrics().height())

    def _show_depth_controls(self) -> bool:
        return self._final_depth is not None and self.allow_different_depths.isChecked()

    def stages(self):
        if self._final_depth is None:
            return [PassStage(force=row["force"].value(), speed=row["speed"].value(),
                              depth=None, passes=row["passes"].value())
                    for row in self.rows]
        if not self.allow_different_depths.isChecked():
            final_depth = self.rows[-1]["depth"].value()
            return [PassStage(force=row["force"].value(), speed=row["speed"].value(),
                              depth=final_depth, passes=row["passes"].value())
                    for row in self.rows]
        return [PassStage(**{key: field.value() if field.value() >= 0 else None for key, field in row.items()})
                for row in self.rows]

    def _show_stages(self, stages, focus):
        body = QWidget()
        grid = QGridLayout(body)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        headers = {}
        for column, name in enumerate(("Stage", "Force", "Speed", "Depth", "Passes")):
            label = QLabel(name)
            headers[name] = label
            grid.addWidget(label, 0, column)
        self.depth_header = headers["Depth"]
        self.rows, self.up, self.down, self.remove = [], [], [], []
        for i, stage in enumerate(stages):
            last = i == len(stages) - 1
            grid.addWidget(QLabel(f"Stage {i + 1} (final)" if last else f"Stage {i + 1}"), i + 1, 0)
            row = {}
            for column, (key, high) in enumerate((("force", 40), ("speed", 30), ("depth", 10), ("passes", MAX_PASSES)), 1):
                field = QSpinBox()
                value = getattr(stage, key)
                field.setAccessibleName(f"Stage {i + 1} {key}")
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
                move.setToolTip(f"Move Stage {i + 1} {'up' if step < 0 else 'down'}")
                move.setAccessibleName(move.toolTip())
                move.setEnabled(enabled)
                move.clicked.connect(lambda checked=False, i=i, step=step: self._move(i, step))
                target.append(move)
                grid.addWidget(move, i + 1, column)
            remove = button("Remove", lambda i=i: self._move(i, 0), role="secondary")
            remove.setAccessibleName(f"Remove Stage {i + 1}")
            remove.setAutoDefault(False)
            remove.setEnabled(len(stages) > 1)
            self.remove.append(remove)
            grid.addWidget(remove, i + 1, 7)
        old = self.scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        self.scroll.setWidget(body)
        self._apply_depth_visibility()
        self._limit()
        field = self.rows[focus]["force"]
        field.setFocus()
        self.scroll.ensureWidgetVisible(field)

    def _apply_depth_visibility(self):
        show = self._show_depth_controls()
        self.depth_header.setVisible(show)
        for row in self.rows:
            row["depth"].setVisible(show)
        self.depth_warning.setVisible(show)
        if not show and self._final_depth is not None and self.rows:
            final_depth = self.rows[-1]["depth"].value()
            self.unified_depth_note.setText(f"All stages use Stage {len(self.rows)} depth ({final_depth}).")
            self.unified_depth_note.setVisible(True)
        else:
            self.unified_depth_note.setVisible(False)

    def _toggle_depths(self, checked):
        if self._final_depth is not None and self.rows:
            if not checked:
                self._saved_depths = [row["depth"].value() for row in self.rows]
                final_depth = self.rows[-1]["depth"].value()
                for row in self.rows:
                    row["depth"].setValue(final_depth)
            elif self._saved_depths is not None and len(self._saved_depths) == len(self.rows):
                for row, depth in zip(self.rows, self._saved_depths):
                    row["depth"].setValue(depth)
        self._apply_depth_visibility()
        if checked and self.scroll.widget() is not None:
            width = self.scroll.widget().sizeHint().width() + self.scroll.verticalScrollBar().sizeHint().width()
            self.scroll.setMinimumWidth(max(self.scroll.minimumWidth(), width + self.fontMetrics().height()))

    def _limit(self):
        total = sum(row["passes"].value() for row in self.rows)
        self.total.setText(f"Total passes: {total} of {MAX_PASSES}")
        self.add_stage.setEnabled(total < MAX_PASSES)
        for row in self.rows:
            field = row["passes"]
            field.setMaximum(field.value() + MAX_PASSES - total)

    def _add(self):
        stages = self.stages()
        stages.append(replace(stages[-1], passes=1))
        self._show_stages(stages, -1)

    def _move(self, index, step):
        stages = self.stages()
        stage = stages.pop(index)
        if step:
            stages.insert(index + step, stage)
        self._show_stages(stages, min(index + step, len(stages) - 1))
