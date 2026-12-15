"""Studio's Library panel for the Qt Design window: the offline library of
the user's own designs, searchable by name, category, and tag, with a
Recycle Bin and a backup archive."""

from __future__ import annotations

from pathlib import Path
import zipfile

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout)

from . import config, editor_model as model, library

ALL = library.ALL_CATEGORIES
describe = library.describe


class LibraryDialog(QDialog):
    def __init__(self, design, directory: Path | None = None):
        super().__init__(design)
        self.design, self.directory = design, directory
        self.setWindowTitle("Library")
        self.resize(560, 460)
        layout = QVBoxLayout(self)
        filters = QHBoxLayout()
        self.search = QLineEdit(placeholderText="Search names, categories, and tags")
        self.search.setAccessibleName("Search the library")
        self.search.textChanged.connect(self.refresh)
        self.category = QComboBox()
        self.category.setAccessibleName("Category")
        self.category.currentIndexChanged.connect(self.refresh)
        self.recycled = QCheckBox("Recycle Bin")
        self.recycled.setToolTip("Designs deleted from the library, until the bin is emptied.")
        self.recycled.toggled.connect(self.refresh)
        filters.addWidget(self.search, 1)
        filters.addWidget(self.category)
        filters.addWidget(self.recycled)
        layout.addLayout(filters)
        self.entries = QListWidget()
        self.entries.setAccessibleName("Designs")
        self.entries.itemSelectionChanged.connect(self.update_buttons)
        self.entries.itemDoubleClicked.connect(lambda _item: None if self.recycled.isChecked() else self.insert())
        layout.addWidget(self.entries, 1)
        self.empty = QLabel()
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty)
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.hide()
        layout.addWidget(self.feedback)

        actions = QHBoxLayout()
        self.insert_button = self.button(actions, "Insert", self.insert, "Add the design to the page.")
        self.open_button = self.button(actions, "Open", self.open, "Open the design in place of this one.")
        self.delete_button = self.button(actions, "Delete", self.delete, "Move the design to the Recycle Bin.")
        self.restore_button = self.button(actions, "Restore", self.restore, "Move the design back to the library.")
        self.empty_bin_button = self.button(actions, "Empty Recycle Bin", self.empty_bin,
                                            "Delete everything in the Recycle Bin for good.")
        actions.addStretch(1)
        layout.addLayout(actions)
        more = QHBoxLayout()
        self.save_button = self.button(more, "Save Selection to Library…", self.save_selection,
                                       "Keep the selected objects in the library.")
        self.button(more, "Back Up…", self.export, "Save the whole library as one archive.")
        self.button(more, "Restore Backup…", self.import_archive, "Add the designs from a library archive.")
        more.addStretch(1)
        self.button(more, "Close", self.accept, "")
        layout.addLayout(more)
        self.refresh()

    @staticmethod
    def button(row, label, callback, tip):
        widget = QPushButton(label)
        widget.clicked.connect(lambda: callback())
        if tip:
            widget.setToolTip(tip)
        row.addWidget(widget)
        return widget

    def refresh(self):
        in_bin = self.recycled.isChecked()
        entries = library.recycled_entries(self.directory) if in_bin else library.list_entries(self.directory)
        categories = sorted({entry.category for entry in entries})
        current = self.category.currentText()
        self.category.blockSignals(True)
        self.category.clear()
        self.category.addItems([ALL, *categories])
        self.category.setCurrentText(current if current in categories else ALL)
        self.category.blockSignals(False)
        query = self.search.text().strip().lower()
        chosen = self.category.currentText()
        shown = [entry for entry in entries
                 if (chosen == ALL or entry.category == chosen)
                 and (not query or query in " ".join((entry.name, entry.category, *entry.tags)).lower())]
        self.entries.clear()
        for entry in shown:
            item = QListWidgetItem(describe(entry))
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setToolTip(str(entry.file_path))
            self.entries.addItem(item)
        if shown:
            self.empty.setText("")
        elif in_bin:
            self.empty.setText("The Recycle Bin is empty.")
        elif entries:
            self.empty.setText("No designs match. Clear the search or choose All categories.")
        else:
            self.empty.setText("The library is empty. Select objects and choose Save Selection to Library.")
        self.update_buttons()

    def selected(self):
        item = self.entries.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None and item.isSelected() else None

    def update_buttons(self):
        in_bin = self.recycled.isChecked()
        chosen = self.selected() is not None
        for widget in (self.insert_button, self.open_button, self.delete_button):
            widget.setVisible(not in_bin)
            widget.setEnabled(chosen)
        self.restore_button.setVisible(in_bin)
        self.restore_button.setEnabled(chosen)
        self.empty_bin_button.setVisible(in_bin)
        self.empty_bin_button.setEnabled(self.entries.count() > 0)
        self.save_button.setEnabled(bool(self.design.selection()) and not in_bin)

    def report(self, text, *, level="info"):
        self.feedback.setProperty("role", "warning" if level == "warning" else "caption")
        self.feedback.style().unpolish(self.feedback)
        self.feedback.style().polish(self.feedback)
        self.feedback.setText(text)
        self.feedback.setVisible(bool(text))
        self.design.message(text, level=level)

    def load(self):
        entry = self.selected()
        if entry is None:
            return None
        try:
            return library.load_entry(entry.file_path, self.directory)
        except (OSError, ValueError) as error:
            self.report(str(error), level="warning")
            return None

    def insert(self):
        if self.recycled.isChecked():
            return
        project = self.load()
        if project is None:
            return
        shapes = self.design.project.shapes
        self.design.commit_shapes(shapes + project.shapes, range(len(shapes), len(shapes) + len(project.shapes)))
        self.report(f"Inserted {self.selected().name}.")

    def open(self):
        project = self.load()
        if project is not None and self.design.may_replace():
            self.design.replace_document(project, None, self.selected().name)
            self.accept()

    def delete(self):
        entry = self.selected()
        if entry is not None:
            try:
                library.recycle_entry(entry.file_path, self.directory)
            except (OSError, ValueError) as error:
                self.report(str(error), level="warning")
                return
            self.report(f"Moved {entry.name} to the Recycle Bin.")
            self.refresh()

    def restore(self):
        entry = self.selected()
        if entry is not None:
            try:
                library.restore_entry(entry.file_path, self.directory)
            except (OSError, ValueError) as error:
                self.report(str(error), level="warning")
                return
            self.refresh()

    def empty_bin(self):
        count = self.entries.count()
        answer = QMessageBox.question(
            self, "Empty Recycle Bin?", f"Delete {count} design{'s' if count != 1 else ''} for good?",
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Discard:
            try:
                library.empty_recycle_bin(self.directory)
            except OSError as error:
                self.report(str(error), level="warning")
            self.refresh()

    def save_selection(self):
        try:
            project = model.selection_project(self.design.project, self.design.selection())
        except ValueError as error:
            self.report(str(error), level="warning")
            return
        name, ok = QInputDialog.getText(self, "Save to Library", "Name")
        if not ok or not name.strip():
            return
        tags, ok = QInputDialog.getText(self, "Save to Library", "Tags, separated by commas (optional)")
        if not ok:
            return
        chosen = self.category.currentText()
        category = chosen if chosen != ALL else "User Designs"
        try:
            library.save_to_library(name.strip(), project, category=category, directory=self.directory,
                                    tags=library.parse_tags(tags),
                                    width=project.width, height=project.height)
        except (OSError, ValueError) as error:
            self.report(str(error), level="warning")
            return
        self.recycled.setChecked(False)
        self.refresh()

    def export(self):
        value, _ = QFileDialog.getSaveFileName(self, "Back Up Library", str(config.save_folder() / "cutline-library.zip"),
                                               "Zip archives (*.zip)")
        if value:
            config.remember_save_folder(value)
            try:
                library.export_library(Path(value), self.directory)
            except (OSError, ValueError) as error:
                self.report(str(error), level="warning")
                return
            self.report(f"Saved the library to {Path(value).name}.")

    def import_archive(self):
        value, _ = QFileDialog.getOpenFileName(self, "Restore Library Backup", "", "Zip archives (*.zip)")
        if not value:
            return
        try:
            count = library.import_library(Path(value), self.directory)
        except (OSError, ValueError, zipfile.BadZipFile) as error:
            self.report(str(error), level="warning")
            return
        self.report(f"Added {count} design{'s' if count != 1 else ''} to the library.")
        self.refresh()
