"""Page Setup's mark shape in the Qt Design window: the top-left square's size, where
each L mark's inset point is, and the warning for marks Cutline has never cut-tested.
Kept apart from qt_design so that file only builds it and asks it to refresh.

The limits are regmarks' (one definition for every window and the command line); the
controls' names and help are desktop_help's, as in the GTK window.
"""

from __future__ import annotations

from dataclasses import replace

from . import regmarks
from .desktop_help import ANCHOR_LABELS, PAGE_CONTROL_NAMES, PAGE_HELP

NAMES = PAGE_CONTROL_NAMES


class MarkShape:
    def __init__(self, design, form):
        self.design = design
        self.form = form
        self.square = form.number(NAMES["mark_square_mm"], regmarks.SQUARE_MM, regmarks.SQUARE.low,
                                  regmarks.SQUARE.high, 0.1, 2, design.change_marks)
        self.square.setToolTip(PAGE_HELP["mark_square_mm"])
        self.anchor = form.choice(NAMES["mark_anchor"], {anchor: ANCHOR_LABELS[anchor] for anchor in regmarks.ANCHORS},
                                  changed=design.change_marks)
        self.anchor.setToolTip(PAGE_HELP["mark_anchor"])
        self.anchor.setAccessibleName(NAMES["mark_anchor"])
        # The warning icon and caption-size text, under the mark settings.
        self.warning = form.note(warning=True)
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
