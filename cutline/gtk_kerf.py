"""Page Setup's Kerf section in the GTK Design window.

The kerf kept with a design (editor_model.Kerf, StencilCraft's kerf): its width
in the window's units, corner join and limit, and whether cut output is
compensated. Each change is one undo step. Kept apart from editor.py so that
file only builds it and asks it to refresh.
"""

from __future__ import annotations

from dataclasses import replace

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from . import editor_model, kerf as kerf_mod  # noqa: E402

JOINS = ("miter", "round", "bevel")
JOIN_LABELS = ("Miter", "Round", "Bevel")


class KerfPanel:
    def __init__(self, design, inspector):
        self.design = design
        design.heading(inspector, "Kerf")
        self.width = design.spin(inspector, "Width (mm)", 0, kerf_mod.MAX_WIDTH_MM, 0, step=0.05, digits=3)
        self.width.set_tooltip_text("The strip of material the blade or beam removes. Cut outlines move half this "
                                    "far, outward on outlines and inward on holes, as StencilCraft does.")
        self.width_label = self.width.get_parent().get_first_child()
        row = Gtk.Box(spacing=6)
        row.append(Gtk.Label(label="Corner join", xalign=0, hexpand=True))
        self.join = Gtk.DropDown.new_from_strings(JOIN_LABELS)
        self.join.update_property([Gtk.AccessibleProperty.LABEL], ["Corner join"])
        row.append(self.join)
        inspector.append(row)
        self.limit = design.spin(inspector, "Corner limit", 1, 100, kerf_mod.DEFAULT_LIMIT, step=0.5, digits=2)
        self.limit.set_tooltip_text("A miter longer than this many times the offset is bevelled.")
        self.apply = Gtk.CheckButton(label="Apply to cut output")
        inspector.append(self.apply)
        self.loading = False
        self.width.connect("value-changed", self.changed)
        self.join.connect("notify::selected", self.changed)
        self.limit.connect("value-changed", self.changed)
        self.apply.connect("toggled", self.changed)

    def sync(self):
        """Show the design's kerf, in the window's units."""
        kerf = self.design.project.kerf or editor_model.Kerf()
        self.loading = True
        inches = self.design.unit == "in"
        self.width_label.set_label("Width (in)" if inches else "Width (mm)")
        self.width.set_digits(4 if inches else 3)
        self.width.set_range(0, kerf_mod.MAX_WIDTH_MM / 25.4 if inches else kerf_mod.MAX_WIDTH_MM)
        self.width.set_increments(0.002 if inches else 0.05, 0.02 if inches else 0.5)
        self.width.set_value(self.design._to_unit(kerf.width_mm))
        self.join.set_selected(JOINS.index(kerf.join))
        self.limit.set_value(kerf.limit)
        self.limit.get_parent().set_visible(kerf.join == "miter")
        self.apply.set_active(kerf.apply)
        self.loading = False

    def kerf(self):
        """The kerf the fields describe, or None for none at all."""
        width = round(self.design._from_unit(self.width.get_value()), 6)
        kerf = editor_model.Kerf(width, self.apply.get_active(), JOINS[self.join.get_selected()],
                                 float(self.limit.get_value()))
        return None if kerf == editor_model.Kerf() and self.design.project.kerf is None else kerf

    def changed(self, *_args):
        if self.loading or self.design.loading:
            return
        kerf = self.kerf()
        if kerf is not None and (problem := kerf.problem()):
            self.design.show_message(problem, level="warning")
            self.sync()
            return
        if kerf != self.design.project.kerf:
            self.design.history.commit(replace(self.design.history.current, kerf=kerf))
            self.design.refresh_page()
            self.design.refresh_status()
        else:
            self.sync()
