"""The Emboss panel of the GTK Design window. Kept apart from editor.py so that
file only calls in here."""

from __future__ import annotations

from dataclasses import replace

from gi.repository import Gtk

from . import emboss, sketch
from .desktop_help import DESIGN_HELP


def _choice(parent, label, choices, selected=0):
    row = Gtk.Box(spacing=6)
    row.append(Gtk.Label(label=label, xalign=0, hexpand=True))
    field = Gtk.DropDown.new_from_strings(choices)
    field.set_selected(selected)
    field.update_property([Gtk.AccessibleProperty.LABEL], [label])
    row.append(field)
    parent.append(row)
    return field


def _check(parent, label, tip):
    field = Gtk.CheckButton(label=label)
    field.set_tooltip_text(tip)
    parent.append(field)
    return field


def build(design, inspector):
    default = emboss.Settings()
    design.emboss_pattern = _choice(inspector, 'Fill', list(emboss.PATTERNS.values()))
    design.emboss_spacing = design.spin(inspector, 'Spacing (mm)', *sketch.SPACING_MM, default.spacing_mm, step=0.5)
    design.emboss_angle = design.spin(inspector, 'Angle (°)', -360, 360, default.angle, step=15, digits=0)
    design.emboss_score = _check(inspector, 'Score the edge first', DESIGN_HELP['emboss_score'])
    design.emboss_tip = _choice(inspector, 'Embossing tip', list(emboss.TIPS.values()))
    design.emboss_tip.set_tooltip_text(DESIGN_HELP['emboss_tip'])
    design.emboss_passes = design.spin(inspector, 'Edge lines', *emboss.PASSES, default.passes, step=1, digits=0)
    design.emboss_passes.set_tooltip_text(DESIGN_HELP['emboss_passes'])
    design.emboss_holder = _choice(inspector, 'Tool holder', [str(holder) for holder in emboss.HOLDERS],
                                   emboss.HOLDERS.index(default.holder))
    design.emboss_summary = Gtk.Label(xalign=0, wrap=True, css_classes=['dim-label', 'caption'])
    inspector.append(design.emboss_summary)
    design.emboss_button = design.button(inspector, 'Add Emboss Lines', lambda *_: apply(design))
    design.emboss_button.set_tooltip_text(DESIGN_HELP['emboss_add'])
    design.emboss_button.add_css_class('suggested-action')
    fields = (design.emboss_pattern, design.emboss_spacing, design.emboss_angle, design.emboss_score,
              design.emboss_tip, design.emboss_passes, design.emboss_holder)
    design.emboss_preview = design.preview_check(inspector, fields)
    design.emboss_mirror = _check(inspector, 'Mirror when sent', DESIGN_HELP['emboss_mirror'])
    design.emboss_mirror.connect('toggled', lambda *_: mirror(design))
    for field in fields:
        field.connect('notify::selected' if isinstance(field, Gtk.DropDown) else
                      'toggled' if isinstance(field, Gtk.CheckButton) else 'value-changed',
                      lambda *_: refresh(design))


def call(design):
    """The operation the panel applies, as DesignWorkspace.operation_call gives it."""
    return emboss.add_lines, (emboss.Settings(
        list(emboss.PATTERNS)[design.emboss_pattern.get_selected()], round(design.emboss_spacing.get_value(), 2),
        design.emboss_angle.get_value_as_int(), design.emboss_score.get_active(),
        list(emboss.TIPS)[design.emboss_tip.get_selected()], design.emboss_passes.get_value_as_int(),
        emboss.HOLDERS[design.emboss_holder.get_selected()]),), {}


def apply(design):
    function, args, kwargs = call(design)
    design.hold_preview()
    design.apply_transform(function, *args, **kwargs)


def mirror(design):
    wanted = design.emboss_mirror.get_active()
    if wanted != design.project.mirrored:
        design.history.commit(replace(design.history.current, mirrored=wanted))
        design.refresh_status()


def refresh(design):
    """The settings in use and what they need, worked out only while the panel is open."""
    if design._active_panel != 'emboss':
        return
    settings = call(design)[1][0]
    filled = settings.pattern != 'outline'
    for field, used in ((design.emboss_spacing, filled),
                        (design.emboss_angle, settings.pattern in ('lines', 'crosshatch')),
                        (design.emboss_tip, settings.score), (design.emboss_passes, settings.score),
                        (design.emboss_holder, not settings.score)):
        field.get_parent().set_visible(used)
    design.emboss_mirror.set_active(design.project.mirrored)
    selection = tuple(design.selected_indices())
    design.emboss_button.set_sensitive(bool(selection))
    design.emboss_summary.set_label(emboss.summary(design.project.shapes, selection, settings))
