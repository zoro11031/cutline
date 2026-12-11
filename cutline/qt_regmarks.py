"""Page Setup's mark shape in the Qt Design window: the top-left square's size, where
each L mark's inset point is, and the warning for marks Cutline has never cut-tested.
Kept apart from qt_design so that file only builds it and asks it to refresh.

The limits are regmarks' (one definition for every window and the command line).
"""

from __future__ import annotations

from dataclasses import replace

from . import regmarks

ANCHOR_LABELS = {regmarks.CENTER: "Center lines (Card Maker)", regmarks.OUTER: "Outer edge (StencilCraft)"}


class MarkShape:
    def __init__(self, design, form):
        self.design = design
        self.form = form
        self.square = form.number("Square (mm)", regmarks.SQUARE_MM, regmarks.SQUARE.low, regmarks.SQUARE.high,
                                  0.1, 2, design.change_marks)
        self.square.setToolTip("The top-left square's side. Card Maker prints 5 mm; StencilCraft prints 6 mm, "
                               "which has never been cut-tested with Cutline. No cutter command carries it.")
        self.anchor = form.choice("L marks at the inset", ANCHOR_LABELS, changed=design.change_marks)
        self.anchor.setToolTip("Which part of each L mark sits at the inset: its center lines, as Card Maker "
                               "prints them, or its outer edge, as StencilCraft prints them at the page corners.")
        self.warning = form.note()
        self.warning.setObjectName("untestedMarks")

    def apply(self, registration):
        """`registration` with the square and L placement these fields show."""
        return replace(registration, square_mm=round(self.square.value(), 3), anchor=self.anchor.currentData())

    def sync(self, registration, shown):
        """Show `registration`'s square and placement, and warn when the design's marks are
        outside what Cutline has cut."""
        self.square.setValue(registration.square_mm)
        self.anchor.setCurrentIndex(self.anchor.findData(registration.anchor))
        self.form.setRowVisible(self.square, shown and registration.pattern == regmarks.THREE)
        self.form.setRowVisible(self.anchor, shown)
        project = self.design.project
        text = ""
        if shown and project.registration is not None:
            text = regmarks.untested_warning(project.registration.on_page(project.width, project.height))
        self.warning.setText(text)
        self.form.setRowVisible(self.warning, bool(text))
