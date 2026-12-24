"""The Rhinestones panel of the GTK Design window. Kept apart from editor.py so that
file only calls in here."""

from __future__ import annotations

from gi.repository import Gtk

from . import rhinestone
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


def build(design, inspector):
    design.stone_place = _choice(inspector, 'Place', list(rhinestone.PLACES.values()))
    design.stone_size = _choice(
        inspector, 'Stone size', [f'{size} ({stone:g} mm)' for size, (stone, _hole) in rhinestone.SIZES.items()],
        list(rhinestone.SIZES).index(rhinestone.DEFAULT_SIZE))
    design.stone_hole = design.spin(inspector, 'Hole (mm)', *rhinestone.HOLE_MM,
                                    rhinestone.SIZES[rhinestone.DEFAULT_SIZE][1])
    design.stone_hole.set_tooltip_text(DESIGN_HELP['stone_hole'])
    design.stone_spacing = design.spin(inspector, 'Spacing (mm)', *rhinestone.SPACING_MM,
                                       rhinestone.DEFAULT_SPACING_MM)
    design.stone_spacing.set_tooltip_text(DESIGN_HELP['stone_spacing'])
    design.stone_size.connect('notify::selected', lambda *_: design.stone_hole.set_value(
        list(rhinestone.SIZES.values())[design.stone_size.get_selected()][1]))
    design.stone_summary = Gtk.Label(xalign=0, wrap=True, css_classes=['dim-label', 'caption'])
    inspector.append(design.stone_summary)
    design.stone_button = design.button(inspector, 'Add Stones', lambda *_: apply(design))
    design.stone_button.set_tooltip_text(DESIGN_HELP['stone_add'])
    design.stone_button.add_css_class('suggested-action')
    fields = (design.stone_place, design.stone_size, design.stone_hole, design.stone_spacing)
    design.stone_preview = design.preview_check(inspector, fields)
    for field in fields:
        field.connect('notify::selected' if isinstance(field, Gtk.DropDown) else 'value-changed',
                      lambda *_: refresh(design))


def call(design):
    """The operation the panel applies, as DesignWorkspace.operation_call gives it."""
    return rhinestone.add_stones, (rhinestone.Settings(
        list(rhinestone.SIZES)[design.stone_size.get_selected()], round(design.stone_hole.get_value(), 2),
        round(design.stone_spacing.get_value(), 2), list(rhinestone.PLACES)[design.stone_place.get_selected()]),), {}


def apply(design):
    function, args, kwargs = call(design)
    design.hold_preview()
    design.apply_transform(function, *args, **kwargs)


def refresh(design):
    """The stone counts, worked out only while the panel is open."""
    if design._active_panel != 'rhinestone':
        return
    selection = tuple(design.selected_indices())
    design.stone_button.set_sensitive(bool(selection))
    design.stone_summary.set_label(rhinestone.summary(design.project.shapes, selection, call(design)[1][0]))
