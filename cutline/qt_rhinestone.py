"""The Rhinestones panel of the Qt Design window. Kept apart from qt_design so that
file only calls in here."""

from __future__ import annotations

from . import rhinestone
from .desktop_help import DESIGN_HELP
from .qt_controls import styled_label


def build(design, panel):
    form = panel.form()
    design.stone_place = form.choice("Place", rhinestone.PLACES)
    design.stone_size = form.choice("Stone size", {
        size: f"{size} ({stone:g} mm)" for size, (stone, _hole) in rhinestone.SIZES.items()}, rhinestone.DEFAULT_SIZE)
    design.stone_hole = form.number("Hole (mm)", rhinestone.SIZES[rhinestone.DEFAULT_SIZE][1], *rhinestone.HOLE_MM,
                                    0.1, 2)
    design.stone_hole.setToolTip(DESIGN_HELP["stone_hole"])
    design.stone_spacing = form.number("Spacing (mm)", rhinestone.DEFAULT_SPACING_MM, *rhinestone.SPACING_MM, 0.1, 2)
    design.stone_spacing.setToolTip(DESIGN_HELP["stone_spacing"])
    design.stone_size.currentIndexChanged.connect(
        lambda *_: design.stone_hole.setValue(rhinestone.SIZES[design.stone_size.currentData()][1]))
    design.stone_summary = styled_label("", role="caption")
    design.stone_summary.setWordWrap(True)
    panel.layout_.addWidget(design.stone_summary)
    design.stone_button = design.dock_button("Add Stones", lambda: apply(design))
    design.stone_button.setToolTip(DESIGN_HELP["stone_add"])
    panel.row(design.stone_button)
    fields = (design.stone_place, design.stone_size, design.stone_hole, design.stone_spacing)
    design.stone_preview = design.preview_check(panel, fields)
    for field in fields:
        signal = field.currentIndexChanged if hasattr(field, "currentIndexChanged") else field.valueChanged
        signal.connect(lambda *_: refresh(design))
    design.dock.changed.connect(lambda: refresh(design))


def call(design):
    """The operation the panel applies, as Design.operation_call gives it."""
    return rhinestone.add_stones, (rhinestone.Settings(
        design.stone_size.currentData(), design.stone_hole.value(), design.stone_spacing.value(),
        design.stone_place.currentData()),), {}


def apply(design):
    function, args, kwargs = call(design)
    design.hold_preview()
    design.apply_transform(function, *args, **kwargs)


def refresh(design):
    """The stone counts, worked out only while the panel is open."""
    if design.dock.active_tool_panel() != "rhinestone":
        return
    selection = tuple(design.selection())
    design.stone_button.setEnabled(bool(selection))
    design.stone_summary.setText(rhinestone.summary(design.project.shapes, selection, call(design)[1][0]))
