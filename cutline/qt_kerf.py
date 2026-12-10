"""Page Setup's Kerf section in the Qt Design window.

The kerf kept with a design (editor_model.Kerf, StencilCraft's kerf): its width
in the window's units, corner join and limit, and whether cut output is
compensated. Each change is one undo step. Kept apart from qt_design so that
file only builds it and asks it to refresh. The controls' names and help are
desktop_help's, as in the GTK window.
"""

from __future__ import annotations

from . import editor_model as model, kerf as kerf_mod
from .desktop_help import KERF_JOIN_LABELS as JOIN_LABELS, KERF_SECTION, PAGE_CONTROL_NAMES as NAMES, PAGE_HELP


class KerfPanel:
    def __init__(self, design, panel):
        self.design = design
        form = panel.form(KERF_SECTION)      # a collapsible section of the Page tab
        self.form = form
        self.section = panel.sections.get(KERF_SECTION)
        self.width = form.number(NAMES["kerf_width_mm"], 0, 0, kerf_mod.MAX_WIDTH_MM, 0.05, 3, self.changed)
        self.join = form.choice(NAMES["kerf_join"], {join: JOIN_LABELS[join] for join in kerf_mod.JOINS},
                                changed=self.changed)
        self.limit = form.number(NAMES["kerf_limit"], kerf_mod.DEFAULT_LIMIT, 1, 100, 0.5, 2, self.changed)
        self.apply = form.check(NAMES["kerf_apply"], changed=self.changed)
        for key, field in (("kerf_width_mm", self.width), ("kerf_join", self.join), ("kerf_limit", self.limit),
                           ("kerf_apply", self.apply)):
            field.setToolTip(PAGE_HELP[key])
            field.setAccessibleName(NAMES[key])
        self.apply_row = self.apply.parentWidget() if hasattr(self.apply, "caption") else self.apply
        self.loading = False

    def sync(self):
        """Show the design's kerf, in the window's units."""
        kerf = self.design.project.kerf or model.Kerf()
        self.loading = True
        inches = self.design.unit == "in"
        self.width.setSuffix("")
        self.form.labelForField(self.width).setText("Width (in)" if inches else NAMES["kerf_width_mm"])
        self.width.setDecimals(4 if inches else 3)
        self.width.setRange(0, kerf_mod.MAX_WIDTH_MM / 25.4 if inches else kerf_mod.MAX_WIDTH_MM)
        self.width.setSingleStep(0.002 if inches else 0.05)
        self.width.setValue(self.design._to_unit(kerf.width_mm))
        self.join.setCurrentIndex(self.join.findData(kerf.join))
        self.limit.setValue(kerf.limit)
        self.apply.setChecked(kerf.apply)
        self.form.setRowVisible(self.limit, kerf.join == "miter")
        self.loading = False

    def kerf(self):
        """The kerf the fields describe, or None for none at all."""
        width = round(self.design._from_unit(self.width.value()), 6)
        kerf = model.Kerf(width, self.apply.isChecked(), self.join.currentData(), float(self.limit.value()))
        return None if kerf == model.Kerf() and self.design.project.kerf is None else kerf

    def changed(self):
        if self.loading or self.design.loading:
            return
        kerf = self.kerf()
        if kerf is not None and (problem := kerf.problem()):
            self.design.message(problem, level="warning")
            self.sync()
            return
        if kerf != self.design.project.kerf:
            self.design.change_project(kerf=kerf)
        else:
            self.sync()
