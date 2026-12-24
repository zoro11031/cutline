"""The Emboss panel of the Qt Design window. Kept apart from qt_design so that
file only calls in here."""

from __future__ import annotations

from . import emboss, sketch
from .desktop_help import DESIGN_HELP
from .qt_controls import styled_label


def build(design, panel):
    form = panel.form()
    design.emboss_form = form
    changed = lambda *_: refresh(design)
    default = emboss.Settings()
    design.emboss_pattern = form.choice("Fill", emboss.PATTERNS, changed=changed)
    design.emboss_spacing = form.number("Spacing (mm)", default.spacing_mm, *sketch.SPACING_MM, 0.5, 2, changed)
    design.emboss_angle = form.number("Angle (°)", default.angle, -360, 360, 15, 0, changed)
    design.emboss_score = form.check("Score the edge first", changed=changed)
    design.emboss_score.setToolTip(DESIGN_HELP["emboss_score"])
    design.emboss_tip = form.choice("Embossing tip", emboss.TIPS, changed=changed)
    design.emboss_tip.setToolTip(DESIGN_HELP["emboss_tip"])
    design.emboss_passes = form.number("Edge lines", default.passes, *emboss.PASSES, 1, 0, changed)
    design.emboss_passes.setToolTip(DESIGN_HELP["emboss_passes"])
    design.emboss_holder = form.choice("Tool holder", {holder: str(holder) for holder in emboss.HOLDERS},
                                       default.holder, changed=changed)
    design.emboss_summary = styled_label("", role="caption")
    design.emboss_summary.setWordWrap(True)
    panel.layout_.addWidget(design.emboss_summary)
    design.emboss_button = design.dock_button("Add Emboss Lines", lambda: apply(design))
    design.emboss_button.setToolTip(DESIGN_HELP["emboss_add"])
    panel.row(design.emboss_button)
    design.emboss_preview = design.preview_check(panel, (
        design.emboss_pattern, design.emboss_spacing, design.emboss_angle, design.emboss_score,
        design.emboss_tip, design.emboss_passes, design.emboss_holder))
    design.emboss_mirror = panel.form().check("Mirror when sent", changed=lambda *_: mirror(design))
    design.emboss_mirror.setToolTip(DESIGN_HELP["emboss_mirror"])
    design.dock.changed.connect(changed)


def call(design):
    """The operation the panel applies, as Design.operation_call gives it."""
    return emboss.add_lines, (emboss.Settings(
        design.emboss_pattern.currentData(), design.emboss_spacing.value(), int(design.emboss_angle.value()),
        design.emboss_score.isChecked(), design.emboss_tip.currentData(), int(design.emboss_passes.value()),
        design.emboss_holder.currentData()),), {}


def apply(design):
    function, args, kwargs = call(design)
    design.hold_preview()
    design.apply_transform(function, *args, **kwargs)


def mirror(design):
    if design.emboss_mirror.isChecked() != design.project.mirrored:
        design.change_project(mirrored=design.emboss_mirror.isChecked())


def refresh(design):
    """The settings in use and what they need, worked out only while the panel is open."""
    if not hasattr(design, "emboss_mirror") or design.dock.active_tool_panel() != "emboss":
        return
    settings = call(design)[1][0]
    filled = settings.pattern != "outline"
    for field, used in ((design.emboss_spacing, filled),
                        (design.emboss_angle, settings.pattern in ("lines", "crosshatch")),
                        (design.emboss_tip, settings.score), (design.emboss_passes, settings.score),
                        (design.emboss_holder, not settings.score)):
        design.emboss_form.setRowVisible(field, used)
    design.emboss_mirror.setChecked(design.project.mirrored)
    selection = tuple(design.selection())
    design.emboss_button.setEnabled(bool(selection))
    design.emboss_summary.setText(emboss.summary(design.project.shapes, selection, settings))
