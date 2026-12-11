"""Help > Glossary in the Qt windows: the sections on the left, the terms of the chosen
section on the right, and a search across every section."""

from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QTextBrowser, QVBoxLayout

from .desktop_help import GLOSSARY_TITLE, glossary_sections
from .qt_controls import button


class Glossary(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(GLOSSARY_TITLE)
        self.resize(720, 600)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        self.search = QLineEdit(placeholderText="Search")
        self.search.setAccessibleName("Search the glossary")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.show_matches)
        outer.addWidget(self.search)
        row = QHBoxLayout()
        row.setSpacing(16)
        self.sections = QListWidget()
        self.sections.setAccessibleName("Glossary sections")
        self.sections.setFixedWidth(180)
        self.sections.currentRowChanged.connect(lambda _row: self.show_section())
        row.addWidget(self.sections)
        self.text = QTextBrowser()
        self.text.setAccessibleName("Glossary terms")
        self.text.setOpenLinks(False)
        self.text.document().setDocumentMargin(12)
        row.addWidget(self.text, 1)
        outer.addLayout(row, 1)
        footer = QHBoxLayout()
        footer.addStretch(1)
        footer.addWidget(button("Close", self.close))
        outer.addLayout(footer)
        self.found = ()
        self.show_matches("")

    def show_matches(self, query):
        """List the sections that have a matching term; with a search, every match shows at once."""
        self.query = query.strip()
        self.found = glossary_sections(self.query)
        blocked = self.sections.blockSignals(True)
        self.sections.clear()
        if self.query and self.found:
            self.sections.addItem(QListWidgetItem("All matches"))
        for section, _entries in self.found:
            self.sections.addItem(QListWidgetItem(section))
        self.sections.setCurrentRow(0 if self.found else -1)
        self.sections.blockSignals(blocked)
        self.show_section()

    def shown(self):
        """The (section, entries) on the right now."""
        row = self.sections.currentRow()
        if row < 0:
            return ()
        if self.query:
            return self.found if row == 0 else (self.found[row - 1],)
        return (self.found[row],)

    def show_section(self):
        shown = self.shown()
        if not shown:
            self.text.setHtml("<p>No terms match.</p>")
            return
        parts = []
        for section, entries in shown:
            parts.append(f"<h2>{escape(section)}</h2>")
            parts.extend(f"<p><b>{escape(term)}</b><br>{escape(text)}</p>" for term, text in entries)
        self.text.setHtml("".join(parts))
        self.text.verticalScrollBar().setValue(0)

    def open_at(self):
        """Show the window where it was left, in front."""
        self.show()
        self.raise_()
        self.activateWindow()
        self.search.setFocus(Qt.FocusReason.OtherFocusReason)
