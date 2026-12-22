"""Help > Glossary in the Qt windows: a table of contents on the left (Send and Design, their
pages and panels, and the groups of settings in each), the terms of the chosen part on the
right, and a search across all of it."""

from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QTextBrowser, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from .desktop_help import GLOSSARY_TITLE, glossary_groups, glossary_is_group, glossary_tree
from .qt_controls import button

PATH = Qt.ItemDataRole.UserRole


class Glossary(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(GLOSSARY_TITLE)
        self.resize(760, 600)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        self.search = QLineEdit(placeholderText="Search")
        self.search.setAccessibleName("Search the glossary")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.show_matches)
        outer.addWidget(self.search)
        row = QHBoxLayout()
        row.setSpacing(16)
        self.contents = QTreeWidget()
        self.contents.setHeaderHidden(True)
        self.contents.setAccessibleName("Glossary contents")
        self.contents.setFixedWidth(230)
        self.contents.currentItemChanged.connect(lambda *_: self.show_part())
        row.addWidget(self.contents)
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
        self.tree = ()
        self.show_matches("")

    def show_matches(self, query):
        """Fill the contents with the parts that have a matching term. With a search, every
        part is open and every match shows on the right until a part is chosen."""
        self.query = query.strip()
        self.tree = glossary_tree(self.query)
        blocked = self.contents.blockSignals(True)
        self.contents.clear()

        def add(parent, node, path):
            item = QTreeWidgetItem(parent, [node[0]])
            item.setData(0, PATH, path)
            if not glossary_is_group(node):
                for index, child in enumerate(node[1]):
                    add(item, child, (*path, index))
            return item

        tops = [add(self.contents, node, (index,)) for index, node in enumerate(self.tree)]
        if self.query:
            self.contents.expandAll()
            self.contents.setCurrentItem(None)
        else:
            for item in tops:
                item.setExpanded(True)
            if tops:
                self.contents.setCurrentItem(tops[0])
        self.contents.blockSignals(blocked)
        self.show_part()

    def node(self, path):
        node = ("", self.tree)
        for index in path:
            node = node[1][index]
        return node

    def shown(self):
        """The groups on the right now, as (path of titles, terms)."""
        item = self.contents.currentItem()
        if item is None:
            return tuple(group for node in self.tree for group in glossary_groups(node)) if self.query else ()
        path = item.data(0, PATH)
        above = tuple(self.node(path[:depth])[0] for depth in range(1, len(path)))
        return glossary_groups(self.node(path), above)

    def select(self, *titles):
        """Choose the part of the contents named by `titles`, from Send or Design down."""
        item = next(self.contents.topLevelItem(i) for i in range(self.contents.topLevelItemCount())
                    if self.contents.topLevelItem(i).text(0) == titles[0])
        for title in titles[1:]:
            item = next(item.child(i) for i in range(item.childCount()) if item.child(i).text(0) == title)
        self.contents.setCurrentItem(item)

    def show_part(self):
        groups = self.shown()
        if not groups:
            self.text.setHtml("<p>No terms match.</p>")
            return
        item = self.contents.currentItem()
        # Each group is headed by its path below the chosen part; with no part chosen, from the tab.
        start = len(item.data(0, PATH)) if item is not None else 0
        parts = [
            "<style>"
            "h2 { margin-top: 14px; margin-bottom: 6px; padding-bottom: 3px; border-bottom: 1px solid palette(mid); }"
            "p { margin-top: 4px; margin-bottom: 10px; line-height: 1.35; }"
            "</style>"
        ]
        for path, entries in groups:
            parts.append(f"<h2>{escape(' › '.join(path[start:]) or path[-1])}</h2>")
            parts.extend(f"<p><b>{escape(term)}</b><br>{escape(text)}</p>" for term, text in entries)
        self.text.setHtml("".join(parts))
        self.text.verticalScrollBar().setValue(0)

    def open_at(self):
        """Show the window where it was left, in front."""
        self.show()
        self.raise_()
        self.activateWindow()
        self.search.setFocus(Qt.FocusReason.OtherFocusReason)
