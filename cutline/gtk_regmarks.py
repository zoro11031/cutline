"""Page Setup's mark shape in the GTK Design window: the top-left square's size, where
each L mark's inset point is, and the warning for marks not yet tested on a cutter.
Kept apart from editor.py so that file only builds it and asks it to refresh.

The limits are regmarks' (one definition for every window and the command line); the
controls' names and help are desktop_help's, as in the Qt window.
"""

from __future__ import annotations

from dataclasses import replace

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from . import regmarks  # noqa: E402
from .design_tools import COMMAND_ICONS  # noqa: E402
from .desktop_help import ANCHOR_LABELS as ANCHOR_NAMES, PAGE_CONTROL_NAMES, PAGE_HELP  # noqa: E402

ANCHOR_LABELS = tuple(ANCHOR_NAMES[anchor] for anchor in regmarks.ANCHORS)


class MarkShape:
    def __init__(self, design, inspector):
        from .editor import tool_image   # editor.py imports this module
        self.design = design
        self.square = design.spin(inspector, PAGE_CONTROL_NAMES["mark_square_mm"], regmarks.SQUARE.low,
                                  regmarks.SQUARE.high, regmarks.SQUARE_MM, step=0.1, digits=2)
        self.square.set_tooltip_text(PAGE_HELP["mark_square_mm"])
        row = Gtk.Box(spacing=6)
        row.append(Gtk.Label(label=PAGE_CONTROL_NAMES["mark_anchor"], xalign=0, hexpand=True, wrap=True))
        self.anchor = Gtk.DropDown.new_from_strings(ANCHOR_LABELS)
        self.anchor.update_property([Gtk.AccessibleProperty.LABEL], [PAGE_CONTROL_NAMES["mark_anchor"]])
        self.anchor.set_tooltip_text(PAGE_HELP["mark_anchor"])
        row.append(self.anchor)
        inspector.append(row)
        # The warning goes under "Add registration marks", outside the Mark Geometry
        # disclosure, so it shows whether or not that is open: the warning icon, then
        # the text in caption size, as in the Qt window.
        self.warning = Gtk.Label(xalign=0, wrap=True, hexpand=True, css_classes=["warning", "caption"], visible=False)
        self.warning.set_name("untested-marks")
        icon = tool_image(COMMAND_ICONS["status_problem"], 14)
        icon.add_css_class("warning")
        icon.set_valign(Gtk.Align.START)
        self.warning_row = Gtk.Box(spacing=6, visible=False)
        self.warning_row.append(icon)
        self.warning_row.append(self.warning)
        design.register.get_parent().insert_child_after(self.warning_row, design.register)
        self.square.connect("value-changed", design.change_registration)
        self.anchor.connect("notify::selected", design.change_registration)

    def apply(self, registration):
        """`registration` with the square and L placement these fields show."""
        return replace(registration, square_mm=round(self.square.get_value(), 3),
                       anchor=regmarks.ANCHORS[self.anchor.get_selected()])

    def sync(self, registration):
        """Show `registration`'s square and placement, and warn when the design's marks
        have not been tested on a cutter."""
        active = self.design.register.get_active()
        self.square.set_value(registration.square_mm)
        self.anchor.set_selected(regmarks.ANCHORS.index(registration.anchor))
        for widget in (self.square, self.anchor):
            widget.set_sensitive(active)
        self.square.get_parent().set_visible(registration.pattern == regmarks.THREE)
        project = self.design.project
        text = ""
        if active and project.registration is not None:
            text = regmarks.untested_warning(project.registration.on_page(project.width, project.height))
        self.warning.set_label(text)
        self.warning.set_visible(bool(text))
        self.warning_row.set_visible(bool(text))
