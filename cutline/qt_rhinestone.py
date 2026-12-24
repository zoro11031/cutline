"""The Rhinestones panel of the Qt Design window. Kept apart from qt_design so that
file only calls in here."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel, QLineEdit,
                               QPushButton)

from . import rhinestone
from .desktop_help import DESIGN_HELP
from .qt_controls import set_choices, styled_label


def _caption(panel):
    label = styled_label("", role="caption")
    label.setWordWrap(True)
    panel.layout_.addWidget(label)
    return label


def build(design, panel):
    form = panel.form()
    design.stone_pattern = ()
    design.stone_place = form.choice("Place", rhinestone.PLACES)
    design.stone_size = form.choice("Stone size", rhinestone.size_labels(), rhinestone.DEFAULT_SIZE)
    design.stone_hole = form.number("Hole (mm)", rhinestone.SIZES[rhinestone.DEFAULT_SIZE][1], *rhinestone.HOLE_MM,
                                    0.1, 2)
    design.stone_hole.setToolTip(DESIGN_HELP["stone_hole"])
    design.stone_spacing = form.number("Spacing (mm)", rhinestone.DEFAULT_SPACING_MM, *rhinestone.SPACING_MM, 0.1, 2)
    design.stone_spacing.setToolTip(DESIGN_HELP["stone_spacing"])
    design.stone_size.currentIndexChanged.connect(lambda *_: _follow_size(design))
    design.stone_new = design.dock_button("New Stone…", lambda: new_stone(design))
    design.stone_new.setToolTip(DESIGN_HELP["stone_new"])
    design.stone_delete = design.dock_button("Delete Stone", lambda: delete_stone(design))
    design.stone_delete.setToolTip(DESIGN_HELP["stone_delete"])
    panel.row(design.stone_new, design.stone_delete)
    design.stone_pattern_label = _caption(panel)
    design.stone_pattern_add = design.dock_button("Add to Pattern", lambda: change_pattern(design, add=True))
    design.stone_pattern_add.setToolTip(DESIGN_HELP["stone_pattern"])
    design.stone_pattern_clear = design.dock_button("Clear Pattern", lambda: change_pattern(design, add=False))
    panel.row(design.stone_pattern_add, design.stone_pattern_clear)
    design.stone_summary = _caption(panel)
    design.stone_button = design.dock_button("Add Stones", lambda: apply(design))
    design.stone_button.setToolTip(DESIGN_HELP["stone_add"])
    design.stone_single = QPushButton("Place Single Stones")
    design.stone_single.setCheckable(True)
    design.stone_single.setMinimumHeight(28)
    design.stone_single.setToolTip(DESIGN_HELP["stone_single"])
    design.stone_single.toggled.connect(lambda on: _place_singly(design, on))
    panel.row(design.stone_button, design.stone_single)
    fields = (design.stone_place, design.stone_size, design.stone_hole, design.stone_spacing)
    design.stone_preview = design.preview_check(panel, fields)
    for field in fields:
        signal = field.currentIndexChanged if hasattr(field, "currentIndexChanged") else field.valueChanged
        signal.connect(lambda *_: refresh(design))
    design.dock.changed.connect(lambda: refresh(design))


def _follow_size(design):
    design.stone_hole.setValue(rhinestone.sizes()[design.stone_size.currentData()][1])


def settings(design):
    return rhinestone.Settings(design.stone_size.currentData(), design.stone_hole.value(),
                               design.stone_spacing.value(), design.stone_place.currentData(), design.stone_pattern)


def call(design):
    """The operation the panel applies, as Design.operation_call gives it: none while
    single stones are placed, so no preview is in the way."""
    return None if placing(design) else (rhinestone.add_stones, (settings(design),), {})


def apply(design):
    function, args, kwargs = call(design)
    design.hold_preview()
    design.apply_transform(function, *args, **kwargs)


def change_pattern(design, *, add):
    stone = (design.stone_size.currentData(), design.stone_hole.value())
    design.stone_pattern = (*design.stone_pattern, stone) if add else ()
    refresh(design)
    design.canvas.redraw()


def refresh(design):
    """The stones to choose from and the counts, worked out only while the panel is open."""
    if design.dock.active_tool_panel() != "rhinestone":
        stop(design)
        return
    labels = rhinestone.size_labels()
    size = design.stone_size.currentData()
    if [design.stone_size.itemText(i) for i in range(design.stone_size.count())] != list(labels.values()):
        # Another window added, changed or deleted a stone.
        set_choices(design.stone_size, labels, size if size in labels else rhinestone.DEFAULT_SIZE)
        if design.stone_size.currentData() != size:
            _follow_size(design)
    selection = tuple(design.selection())
    single = placing(design)
    design.stone_delete.setEnabled(design.stone_size.currentData() not in rhinestone.SIZES)
    design.stone_pattern_label.setText(rhinestone.pattern_text(design.stone_pattern))
    design.stone_pattern_add.setEnabled(not single and len(design.stone_pattern) < rhinestone.MAX_PATTERN)
    design.stone_pattern_clear.setEnabled(not single and bool(design.stone_pattern))
    design.stone_button.setEnabled(bool(selection) and not single)
    design.stone_summary.setText(rhinestone.summary(design.project.shapes, selection, settings(design), single))


def new_stone(design):
    dialog = design.stone_dialog = QDialog(design)
    dialog.setWindowTitle("New Stone")
    form = QFormLayout(dialog)
    name = dialog.name = QLineEdit()
    name.setMaxLength(rhinestone.MAX_NAME)
    form.addRow("Name", name)
    widths = []
    for label, value in (("Stone (mm)", 3.0), ("Hole (mm)", 3.5)):
        field = QDoubleSpinBox()
        field.setRange(*rhinestone.HOLE_MM)
        field.setSingleStep(0.1)
        field.setValue(value)
        form.addRow(label, field)
        widths.append(field)
    dialog.stone, dialog.hole = stone, hole = widths
    problem = QLabel(wordWrap=True)
    form.addRow(problem)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
    dialog.save = save = buttons.button(QDialogButtonBox.StandardButton.Save)
    save.setText("Save Stone")
    form.addRow(buttons)

    def check(*_):
        try:
            rhinestone.check_stone(name.text(), stone.value(), hole.value())
        except ValueError as error:
            problem.setText(str(error))
            save.setEnabled(False)
        else:
            problem.setText("")
            save.setEnabled(True)

    def accept():
        try:
            saved = rhinestone.save_stone(name.text(), stone.value(), hole.value())
        except (OSError, ValueError) as error:
            problem.setText(f"Could not save the stone: {error}")
            return
        dialog.accept()
        set_choices(design.stone_size, rhinestone.size_labels(), saved)
        _follow_size(design)
        refresh(design)
        design.canvas.redraw()

    stone.valueChanged.connect(lambda value: hole.setValue(value + 0.5))
    name.textChanged.connect(check)
    hole.valueChanged.connect(check)
    stone.valueChanged.connect(check)
    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    check()
    dialog.open()


def delete_stone(design):
    name = design.stone_size.currentData()
    try:
        rhinestone.delete_stone(name)
    except OSError as error:
        design.message(f"Could not delete {name}: {error}", level="warning")
        return
    refresh(design)
    design.canvas.redraw()
    design.message(f"Deleted {name}. Designs that use it keep their holes.")


def placing(design):
    """Whether a click on the canvas places or removes one stone."""
    return design.stone_single.isChecked()


def stop(design):
    """End placing single stones. Returns whether it was on."""
    on = placing(design)
    design.stone_single.setChecked(False)
    return on


def _place_singly(design, on):
    if on:
        design.canvas.cancel()
        design.canvas.setCursor(Qt.CursorShape.CrossCursor)
        design.canvas.setFocus()
    else:
        design.change_cursor()
    refresh(design)
    design.canvas.redraw()


def pressed(design, event, *, double=False):
    """A press on the canvas. Returns True when it placed or removed a stone, or was the
    second press of a double-click, which would undo the first."""
    canvas, where = design.canvas, event.position()
    if (not placing(design) or canvas.space or event.button() != Qt.MouseButton.LeftButton
            or design.rulers.isChecked() and min(where.x(), where.y()) <= canvas.RULER_BAND):
        return False
    if double:
        return True
    point = canvas.mapToScene(where.toPoint())
    selection = design.selection()
    try:
        shapes, moved = rhinestone.click(design.project, (point.x(), point.y()), settings(design),
                                         design.current_layer)
    except ValueError as error:
        design.message(str(error), level="warning")
        return True
    design.commit_shapes(shapes, tuple(moved[i] for i in selection if moved[i] is not None))
    return True
