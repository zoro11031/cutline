"""Studio's Library panel for the Qt Design window: the offline library of
the user's own designs, searchable by name, category, and tag, with a
Recycle Bin and a backup archive."""

from __future__ import annotations

from pathlib import Path
import zipfile

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout)

from . import config, editor_model as model, library
from .qt_controls import button as styled_button, dialog_footer

ALL = library.ALL_CATEGORIES
describe = library.describe
THUMBNAIL_SIZE = library.THUMBNAIL_SIZE


def _valid_color(value: str) -> QColor | None:
    if not value:
        return None
    color = QColor(value)
    return color if color.isValid() else None


def render_thumbnail_pixmap(data: library.ThumbnailData, size: int = THUMBNAIL_SIZE) -> QPixmap:
    """Render normalized thumbnail geometry onto a subtle paper card QPixmap."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    card = QRectF(1.5, 1.5, size - 3.0, size - 3.0)
    card_path = QPainterPath()
    card_path.addRoundedRect(card, 5.0, 5.0)
    painter.fillPath(card_path, QColor("#fafaf9"))
    painter.setPen(QPen(QColor("#d6d3d1"), 1.0))
    painter.drawPath(card_path)
    painter.setClipPath(card_path)

    if data.is_empty:
        margin = max(8.0, size * 0.23)
        box = QRectF(margin, margin, size - 2.0 * margin, size - 2.0 * margin)
        painter.setPen(QPen(QColor("#cbd5e1"), 1.25, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(box, 3.0, 3.0)
    else:
        pad = 6.0
        inner = max(1.0, size - 2.0 * pad)
        for sticker in data.stickers:
            sticker_pixmap = QPixmap()
            if not (sticker_pixmap.loadFromData(sticker.png_bytes, "PNG") and not sticker_pixmap.isNull()):
                continue
            x = pad + sticker.x * inner
            y = pad + sticker.y * inner
            w = sticker.width * inner
            h = sticker.height * inner
            painter.save()
            painter.translate(x + w / 2.0, y + h / 2.0)
            if sticker.rotation:
                painter.rotate(sticker.rotation)
            if sticker.flip_x or sticker.flip_y:
                painter.scale(-1.0 if sticker.flip_x else 1.0, -1.0 if sticker.flip_y else 1.0)
            painter.drawPixmap(QRectF(-w / 2.0, -h / 2.0, w, h), sticker_pixmap, QRectF(sticker_pixmap.rect()))
            painter.restore()

        default_stroke = QColor(library.DEFAULT_THUMBNAIL_STROKE)
        for path in data.paths:
            if not path.points:
                continue
            stroke = _valid_color(path.stroke) or default_stroke
            fill = _valid_color(path.fill) if path.closed else None
            if len(path.points) == 1:
                px = pad + path.points[0][0] * inner
                py = pad + path.points[0][1] * inner
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(stroke))
                painter.drawEllipse(QPointF(px, py), 1.5, 1.5)
                continue
            qpath = QPainterPath()
            qpath.moveTo(pad + path.points[0][0] * inner, pad + path.points[0][1] * inner)
            for px, py in path.points[1:]:
                qpath.lineTo(pad + px * inner, pad + py * inner)
            if path.closed:
                qpath.closeSubpath()
            if fill is not None:
                painter.fillPath(qpath, QBrush(fill))
            pen = QPen(stroke, 1.25)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.strokePath(qpath, pen)

    painter.end()
    return pixmap


def thumbnail_icon(entry: library.LibraryEntry, size: int = THUMBNAIL_SIZE) -> QIcon:
    """Return a 48x48 QIcon thumbnail for a library entry."""
    return QIcon(render_thumbnail_pixmap(library.thumbnail_data(entry), size))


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
        self.recycled.setToolTip("Deleted designs kept until the bin is emptied.")
        self.recycled.toggled.connect(self.refresh)
        filters.addWidget(self.search, 1)
        filters.addWidget(self.category)
        filters.addWidget(self.recycled)
        layout.addLayout(filters)
        self.entries = QListWidget()
        self.entries.setAccessibleName("Designs")
        self.entries.setIconSize(QSize(THUMBNAIL_SIZE, THUMBNAIL_SIZE))
        self.entries.setSpacing(2)
        self.entries.itemSelectionChanged.connect(self.update_buttons)
        self.entries.itemDoubleClicked.connect(lambda _item: None if self.recycled.isChecked() else self.insert())
        layout.addWidget(self.entries, 1)
        self.empty = QLabel()
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setProperty("role", "caption")
        self.empty.setContentsMargins(16, 24, 16, 24)
        self.empty.hide()
        layout.addWidget(self.empty, 1)
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.hide()
        layout.addWidget(self.feedback)

        actions = QHBoxLayout()
        self.insert_button = self.button(actions, "Insert", self.insert, "Add the design to the page.")
        self.insert_button.setProperty("role", "primary")
        self.open_button = self.button(actions, "Open", self.open, "Replace the open design with this one.")
        actions.addStretch(1)
        self.delete_button = self.button(actions, "Delete", self.delete, "Move the design to the Recycle Bin.")
        self.restore_button = self.button(actions, "Restore", self.restore, "Move the design back to the library.")
        self.empty_bin_button = self.button(actions, "Empty Recycle Bin", self.empty_bin,
                                            "Permanently delete everything in the Recycle Bin.")
        self.empty_bin_button.setProperty("role", "destructive")
        layout.addLayout(actions)
        more = QHBoxLayout()
        self.save_button = self.button(more, "Save Selection to Library…", self.save_selection,
                                       "Keep the selected objects in the library.")
        self.button(more, "Back Up…", self.export, "Save the library as a zip archive.")
        self.button(more, "Restore Backup…", self.import_archive, "Add designs from a library archive.")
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
            item = QListWidgetItem(thumbnail_icon(entry), describe(entry))
            item.setData(Qt.ItemDataRole.UserRole, entry)
            tags = ", ".join(entry.tags)
            tip = f"{entry.category} · {tags}" if tags else entry.category
            item.setToolTip(tip)
            self.entries.addItem(item)
        has_shown = bool(shown)
        self.entries.setVisible(has_shown)
        self.empty.setVisible(not has_shown)
        if has_shown:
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
        self.empty_bin_button.setEnabled(bool(library.recycled_entries(self.directory)) if in_bin else False)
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
        count = len(library.recycled_entries(self.directory))
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setWindowTitle("Empty Recycle Bin?")
        dialog.setText(f"Permanently delete {count} design{'s' if count != 1 else ''}?")
        delete_button = dialog.addButton("Empty Recycle Bin", QMessageBox.ButtonRole.DestructiveRole)
        delete_button.setProperty("role", "destructive")
        cancel_button = dialog.addButton(QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(cancel_button)
        dialog.exec()
        if dialog.clickedButton() is delete_button:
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
        dialog = QDialog(self)
        dialog.setWindowTitle("Save to Library")
        dialog.setMinimumWidth(360)
        outer = QVBoxLayout(dialog)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(10)
        form = QFormLayout()
        name_edit = QLineEdit(dialog)
        name_edit.setPlaceholderText("Name")
        name_edit.setAccessibleName("Name")
        tags_edit = QLineEdit(dialog)
        tags_edit.setPlaceholderText("Tags (comma-separated, optional)")
        tags_edit.setAccessibleName("Tags")
        form.addRow("Name", name_edit)
        form.addRow("Tags", tags_edit)
        outer.addLayout(form)
        cancel_btn = styled_button("Cancel", dialog.reject, role="secondary")
        save_btn = styled_button("Save", dialog.accept, primary=True)
        save_btn.setDefault(True)
        save_btn.setEnabled(False)
        name_edit.textChanged.connect(lambda text: save_btn.setEnabled(bool(text.strip())))
        outer.addLayout(dialog_footer(cancel=cancel_btn, primary=save_btn))
        self.save_dialog = dialog
        self.save_name = name_edit
        self.save_tags = tags_edit
        self.save_confirm = save_btn
        name_edit.setFocus()
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name = name_edit.text().strip()
        if not name:
            return
        tags = tags_edit.text()
        chosen = self.category.currentText()
        category = chosen if chosen != ALL else "User Designs"
        try:
            library.save_to_library(name, project, category=category, directory=self.directory,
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
            self.report(f"Saved library backup to {Path(value).name}.")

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
