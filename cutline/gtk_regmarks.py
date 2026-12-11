"""Page Setup's mark shape in the GTK Design window: the top-left square's size, where
each L mark's inset point is, and the warning for marks Cutline has never cut-tested.
Kept apart from editor.py so that file only builds it and asks it to refresh.

The limits are regmarks' (one definition for every window and the command line).
"""

from __future__ import annotations

from dataclasses import replace

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from . import regmarks  # noqa: E402

ANCHOR_LABELS = ("Center lines (Card Maker)", "Outer edge (StencilCraft)")


class MarkShape:
    def __init__(self, design, inspector):
        self.design = design
        self.square = design.spin(inspector, "Square (mm)", regmarks.SQUARE.low, regmarks.SQUARE.high,
                                  regmarks.SQUARE_MM, step=0.1, digits=2)
        self.square.set_tooltip_text("The top-left square's side. Card Maker prints 5 mm; StencilCraft prints "
                                     "6 mm, which has never been cut-tested with Cutline. No cutter command "
                                     "carries it.")
        row = Gtk.Box(spacing=6)
        row.append(Gtk.Label(label="L marks at the inset", xalign=0, hexpand=True, wrap=True))
        self.anchor = Gtk.DropDown.new_from_strings(ANCHOR_LABELS)
        self.anchor.update_property([Gtk.AccessibleProperty.LABEL], ["L marks at the inset"])
        self.anchor.set_tooltip_text("Which part of each L mark sits at the inset: its center lines, as Card "
                                     "Maker prints them, or its outer edge, as StencilCraft prints them at the "
                                     "page corners.")
        row.append(self.anchor)
        inspector.append(row)
        # The warning goes under "Add registration marks", outside the Mark Geometry
        # disclosure, so it shows whether or not that is open.
        self.warning = Gtk.Label(xalign=0, wrap=True, css_classes=["warning"], visible=False)
        self.warning.set_name("untested-marks")
        design.register.get_parent().insert_child_after(self.warning, design.register)
        self.square.connect("value-changed", design.change_registration)
        self.anchor.connect("notify::selected", design.change_registration)

    def apply(self, registration):
        """`registration` with the square and L placement these fields show."""
        return replace(registration, square_mm=round(self.square.get_value(), 3),
                       anchor=regmarks.ANCHORS[self.anchor.get_selected()])

    def sync(self, registration):
        """Show `registration`'s square and placement, and warn when the design's marks are
        outside what Cutline has cut."""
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
