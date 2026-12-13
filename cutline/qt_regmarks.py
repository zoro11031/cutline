"""Page Setup's mark shape in the Qt Design window: the top-left square's size, where
each L mark's inset point is, and the warning for marks not yet tested on a cutter.
Kept apart from qt_design so that file only builds it and asks it to refresh.

The limits are regmarks' (one definition for every window and the command line); the
controls' names and help are desktop_help's, as in the GTK window.
"""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QTimer

from . import regmarks
from .qt_controls import Inspector
from .desktop_help import ANCHOR_LABELS, PAGE_CONTROL_NAMES, PAGE_HELP


class MarkShape:
    def __init__(self, design, form):
        self.design = design
        self.form = form
        self.square = form.number(PAGE_CONTROL_NAMES["mark_square_mm"], regmarks.SQUARE_MM, regmarks.SQUARE.low,
                                  regmarks.SQUARE.high, 0.1, 2, design.change_marks)
        self.square.setToolTip(PAGE_HELP["mark_square_mm"])
        self.anchor = form.choice(PAGE_CONTROL_NAMES["mark_anchor"],
                                  {anchor: ANCHOR_LABELS[anchor] for anchor in regmarks.ANCHORS},
                                  changed=design.change_marks)
        self.anchor.setToolTip(PAGE_HELP["mark_anchor"])
        self.anchor.setAccessibleName(PAGE_CONTROL_NAMES["mark_anchor"])
        # The warning icon and caption-size text, under the mark settings.
        self.warning = form.note(warning=True)
        self.warning.setObjectName("untestedMarks")

    def apply(self, registration):
        """`registration` with the square and L placement these fields show."""
        return replace(registration, square_mm=round(self.square.value(), 3), anchor=self.anchor.currentData())

    def sync(self, registration, shown):
        """Show `registration`'s square and placement, and warn when the design's marks
        have not been tested on a cutter."""
        self.square.setValue(registration.square_mm)
        self.anchor.setCurrentIndex(self.anchor.findData(registration.anchor))
        self.form.setRowVisible(self.square, shown and registration.pattern == regmarks.THREE)
        self.form.setRowVisible(self.anchor, shown)
        project = self.design.project
        text = ""
        if shown and project.registration is not None:
            text = regmarks.untested_warning(project.registration.on_page(project.width, project.height))
        changed = text != self.warning.text()
        self.warning.setText(text)
        self.form.setRowVisible(self.warning, bool(text))
        window = self.warning.window()
        if changed and window is not self.design.window():
            # Page Setup's own window: room for the warning, or none. After the wrapped
            # warning has taken its width, so its height is known.
            QTimer.singleShot(0, window, lambda: Inspector.fit_window(window))
