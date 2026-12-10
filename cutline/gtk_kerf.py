"""Page Setup's Kerf section in the GTK Design window.

The kerf kept with a design (editor_model.Kerf, StencilCraft's kerf): its width
in the window's units, corner join and limit, and whether cut output is
compensated. Each change is one undo step. Kept apart from editor.py so that
file only builds it and asks it to refresh. The controls' names and help are
desktop_help's, as in the Qt window.
"""

from __future__ import annotations

from dataclasses import replace

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from . import editor_model, kerf as kerf_mod  # noqa: E402
from .desktop_help import KERF_JOIN_LABELS, KERF_SECTION, PAGE_CONTROL_NAMES as NAMES, PAGE_HELP  # noqa: E402

JOINS = kerf_mod.JOINS
JOIN_LABELS = tuple(KERF_JOIN_LABELS[join] for join in JOINS)


class KerfPanel:
    def __init__(self, design, inspector):
        """`inspector` is the Page tab's column: the kerf is a collapsible section of it."""
        self.design = design
        design.heading(inspector, KERF_SECTION)
        self.section = getattr(inspector, "sections", {}).get(KERF_SECTION)
        self.width = design.spin(inspector, NAMES["kerf_width_mm"], 0, kerf_mod.MAX_WIDTH_MM, 0, step=0.05,
                                 digits=3)
        self.width_label = self.width.get_parent().get_first_child()
        row = Gtk.Box(spacing=6)
        row.append(Gtk.Label(label=NAMES["kerf_join"], xalign=0, hexpand=True))
        self.join = Gtk.DropDown.new_from_strings(JOIN_LABELS)
        self.join.update_property([Gtk.AccessibleProperty.LABEL], [NAMES["kerf_join"]])
        row.append(self.join)
        inspector.append(row)
        self.limit = design.spin(inspector, NAMES["kerf_limit"], 1, 100, kerf_mod.DEFAULT_LIMIT, step=0.5, digits=2)
        self.apply = Gtk.CheckButton(label=NAMES["kerf_apply"])
        inspector.append(self.apply)
        for key, field in (("kerf_width_mm", self.width), ("kerf_join", self.join), ("kerf_limit", self.limit),
                           ("kerf_apply", self.apply)):
            field.set_tooltip_text(PAGE_HELP[key])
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
        self.width_label.set_label("Width (in)" if inches else NAMES["kerf_width_mm"])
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
