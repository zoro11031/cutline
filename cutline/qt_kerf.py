"""Page Setup's Kerf section in the Qt Design window.

The kerf kept with a design (editor_model.Kerf, StencilCraft's kerf): its width
in the window's units, corner join and limit, and whether cut output is
compensated. Each change is one undo step. Kept apart from qt_design so that
file only builds it and asks it to refresh.
"""

from __future__ import annotations

from . import editor_model as model, kerf as kerf_mod

JOIN_LABELS = {"miter": "Miter", "round": "Round", "bevel": "Bevel"}


class KerfPanel:
    def __init__(self, design, panel):
        self.design = design
        form = panel.form("Kerf")
        self.form = form
        self.width = form.number("Width (mm)", 0, 0, kerf_mod.MAX_WIDTH_MM, 0.05, 3, self.changed)
        self.width.setToolTip("The strip of material the blade or beam removes. Cut outlines move half this "
                              "far, outward on outlines and inward on holes, as StencilCraft does.")
        self.join = form.choice("Corner join", JOIN_LABELS, changed=self.changed)
        self.limit = form.number("Corner limit", kerf_mod.DEFAULT_LIMIT, 1, 100, 0.5, 2, self.changed)
        self.limit.setToolTip("A miter longer than this many times the offset is bevelled.")
        self.apply = form.check("Apply to cut output", changed=self.changed)
        self.apply_row = self.apply.parentWidget() if hasattr(self.apply, "caption") else self.apply
        self.loading = False

    def sync(self):
        """Show the design's kerf, in the window's units."""
        kerf = self.design.project.kerf or model.Kerf()
        self.loading = True
        inches = self.design.unit == "in"
        self.width.setSuffix("")
        self.form.labelForField(self.width).setText("Width (in)" if inches else "Width (mm)")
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
