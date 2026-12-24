"""Studio's Library panel for the GTK Design window, matching the Qt one:
the offline library of the user's own designs, searchable by name,
category, and tag, with a Recycle Bin and a backup archive."""

from __future__ import annotations

from functools import lru_cache
from io import BytesIO
import math
from pathlib import Path
import zipfile

import cairo
from gi.repository import Adw, Gtk

from . import editor_model as model, library

ALL = library.ALL_CATEGORIES
describe = library.describe
THUMBNAIL_SIZE = library.THUMBNAIL_SIZE


def _hex_rgb(value: str) -> tuple[float, float, float] | None:
    if len(value) != 7 or not value.startswith('#'):
        return None
    try:
        return (int(value[1:3], 16) / 255.0, int(value[3:5], 16) / 255.0, int(value[5:7], 16) / 255.0)
    except ValueError:
        return None


_CARD_FILL_RGB = _hex_rgb('#fafaf9')
_CARD_BORDER_RGB = _hex_rgb('#d6d3d1')
_EMPTY_STROKE_RGB = _hex_rgb('#cbd5e1')
_DEFAULT_STROKE_RGB = _hex_rgb(library.DEFAULT_THUMBNAIL_STROKE)


def _rounded_rect(cr, x: float, y: float, w: float, h: float, radius: float) -> None:
    r = min(radius, w / 2.0, h / 2.0)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.close_path()


@lru_cache(maxsize=64)
def _sticker_surface(png_bytes: bytes):
    try:
        return cairo.ImageSurface.create_from_png(BytesIO(png_bytes))
    except Exception:
        return None


def draw_thumbnail(cr, width: int, height: int, data: library.ThumbnailData) -> None:
    """Draw normalized thumbnail geometry onto a subtle paper card via Cairo."""
    size = min(width, height)
    if size <= 0:
        return
    cr.save()
    cr.translate((width - size) / 2.0, (height - size) / 2.0)

    _rounded_rect(cr, 1.5, 1.5, size - 3.0, size - 3.0, 5.0)
    cr.set_source_rgb(*_CARD_FILL_RGB)
    cr.fill_preserve()
    cr.set_source_rgb(*_CARD_BORDER_RGB)
    cr.set_line_width(1.0)
    cr.stroke()

    _rounded_rect(cr, 1.5, 1.5, size - 3.0, size - 3.0, 5.0)
    cr.clip()

    if data.is_empty:
        margin = max(8.0, size * 0.23)
        _rounded_rect(cr, margin, margin, size - 2.0 * margin, size - 2.0 * margin, 3.0)
        cr.set_source_rgb(*_EMPTY_STROKE_RGB)
        cr.set_line_width(1.25)
        cr.set_dash([3.0, 2.0])
        cr.stroke()
    else:
        pad = 6.0
        inner = max(1.0, size - 2.0 * pad)
        for sticker in data.stickers:
            surface = _sticker_surface(sticker.png_bytes)
            if surface is None:
                continue
            sw, sh = surface.get_width(), surface.get_height()
            w = sticker.width * inner
            h = sticker.height * inner
            if sw <= 0 or sh <= 0 or w <= 0 or h <= 0:
                continue
            x = pad + sticker.x * inner
            y = pad + sticker.y * inner
            cr.save()
            cr.translate(x + w / 2.0, y + h / 2.0)
            if sticker.rotation:
                cr.rotate(math.radians(sticker.rotation))
            if sticker.flip_x or sticker.flip_y:
                cr.scale(-1.0 if sticker.flip_x else 1.0, -1.0 if sticker.flip_y else 1.0)
            cr.scale(w / sw, h / sh)
            cr.set_source_surface(surface, -sw / 2.0, -sh / 2.0)
            cr.paint()
            cr.restore()

        cr.set_line_width(1.25)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        for path in data.paths:
            if not path.points:
                continue
            stroke = _hex_rgb(path.stroke) or _DEFAULT_STROKE_RGB
            fill = _hex_rgb(path.fill) if path.closed else None
            if len(path.points) == 1:
                px = pad + path.points[0][0] * inner
                py = pad + path.points[0][1] * inner
                cr.new_path()
                cr.arc(px, py, 1.5, 0.0, math.tau)
                cr.set_source_rgb(*stroke)
                cr.fill()
                continue
            cr.new_path()
            cr.move_to(pad + path.points[0][0] * inner, pad + path.points[0][1] * inner)
            for px, py in path.points[1:]:
                cr.line_to(pad + px * inner, pad + py * inner)
            if path.closed:
                cr.close_path()
            if fill is not None:
                cr.set_source_rgb(*fill)
                cr.fill_preserve()
            cr.set_source_rgb(*stroke)
            cr.stroke()

    cr.restore()


def _thumbnail_widget(entry: library.LibraryEntry) -> Gtk.DrawingArea:
    data = library.thumbnail_data(entry)
    area = Gtk.DrawingArea(content_width=THUMBNAIL_SIZE, content_height=THUMBNAIL_SIZE, valign=Gtk.Align.CENTER)
    area.set_draw_func(lambda _area, cr, width, height, thumb=data: draw_thumbnail(cr, width, height, thumb))
    return area


class LibraryDialog:
    def __init__(self, design, directory: Path | None = None):
        self.design, self.directory = design, directory
        self.dialog = Adw.Dialog(title='Library', content_width=560, content_height=460)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                       margin_start=12, margin_end=12, margin_top=8, margin_bottom=12)
        view.set_content(body)
        self.dialog.set_child(view)

        filters = Gtk.Box(spacing=6)
        self.search = Gtk.SearchEntry(placeholder_text='Search names, categories, and tags', hexpand=True)
        self.search.update_property([Gtk.AccessibleProperty.LABEL], ['Search the library'])
        self.search.connect('search-changed', lambda *_: self.refresh())
        self.category_names = [ALL]
        self.category = Gtk.DropDown.new_from_strings(self.category_names)
        self.category.update_property([Gtk.AccessibleProperty.LABEL], ['Category'])
        self.category_signal = self.category.connect('notify::selected', lambda *_: self.show_category())
        self.recycled = Gtk.CheckButton(label='Recycle Bin')
        self.recycled.set_tooltip_text('Deleted designs, until emptied.')
        self.recycled.connect('toggled', lambda *_: self.refresh())
        for widget in (self.search, self.category, self.recycled):
            filters.append(widget)
        body.append(filters)

        self.entries = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, activate_on_single_click=False)
        self.entries.update_property([Gtk.AccessibleProperty.LABEL], ['Designs'])
        self.entries.connect('row-selected', lambda *_: self.update_buttons())
        self.entries.connect('row-activated', lambda *_: None if self.recycled.get_active() else self.insert())
        self.empty = Gtk.Label(xalign=0.5, justify=Gtk.Justification.CENTER, wrap=True,
                               margin_top=24, margin_bottom=24, margin_start=16, margin_end=16,
                               css_classes=['dim-label'])
        self.entries.set_placeholder(self.empty)
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(self.entries)
        body.append(scroll)
        self.feedback = Gtk.Label(xalign=0, wrap=True, visible=False, css_classes=['dim-label'])
        body.append(self.feedback)

        actions = Gtk.Box(spacing=6)
        self.insert_button = self.button(actions, 'Insert', self.insert, 'Add to the page.')
        self.insert_button.add_css_class('suggested-action')
        self.open_button = self.button(actions, 'Open', self.open, 'Replace the open design.')
        spacer = Gtk.Box(hexpand=True)
        actions.append(spacer)
        self.delete_button = self.button(actions, 'Delete', self.delete, 'Move to Recycle Bin.')
        self.restore_button = self.button(actions, 'Restore', self.restore, 'Restore to library.')
        self.empty_bin_button = self.button(actions, 'Empty Recycle Bin', self.empty_bin,
                                            'Permanently delete all items in the Recycle Bin.')
        self.empty_bin_button.add_css_class('destructive-action')
        body.append(actions)
        more = Gtk.Box(spacing=6)
        self.save_button = self.button(more, 'Save Selection to Library…', self.save_selection,
                                       'Save selected objects to the library.')
        self.button(more, 'Back Up…', self.export, 'Export library as a zip archive.')
        self.button(more, 'Restore Backup…', self.import_archive, 'Import designs from a library archive.')
        body.append(more)
        self.shown = []
        self.refresh()

    @staticmethod
    def button(row, label, callback, tip):
        widget = Gtk.Button(label=label, tooltip_text=tip)
        widget.connect('clicked', lambda *_: callback())
        row.append(widget)
        return widget

    def present(self):
        self.dialog.present(self.design.parent)

    def show_category(self):
        # GTK crashes when a drop-down is given a new list while it reports a choice: keep the list.
        self.refresh(relist=False)

    def refresh(self, *, relist=True):
        in_bin = self.recycled.get_active()
        entries = library.recycled_entries(self.directory) if in_bin else library.list_entries(self.directory)
        if relist:
            current = self.category_names[self.category.get_selected()] if self.category_names else ALL
            self.category_names = [ALL, *sorted({entry.category for entry in entries})]
            self.category.handler_block(self.category_signal)
            self.category.set_model(Gtk.StringList.new(self.category_names))
            self.category.set_selected(self.category_names.index(current) if current in self.category_names else 0)
            self.category.handler_unblock(self.category_signal)
        query = self.search.get_text().strip().lower()
        chosen = self.category_names[self.category.get_selected()]
        self.shown = [entry for entry in entries
                      if (chosen == ALL or entry.category == chosen)
                      and (not query or query in ' '.join((entry.name, entry.category, *entry.tags)).lower())]
        self.entries.remove_all()
        for entry in self.shown:
            tags = ', '.join(entry.tags)
            tip = f'{entry.category} · {tags}' if tags else entry.category
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10,
                          margin_top=4, margin_bottom=4, margin_start=6, margin_end=6,
                          tooltip_text=tip)
            box.append(_thumbnail_widget(entry))
            box.append(Gtk.Label(label=describe(entry), xalign=0, ellipsize=3, hexpand=True, valign=Gtk.Align.CENTER))
            self.entries.append(Gtk.ListBoxRow(child=box))
        if self.shown:
            self.empty.set_text('')
        elif in_bin:
            self.empty.set_text('The Recycle Bin is empty.')
        elif entries:
            self.empty.set_text('No designs match.')
        else:
            self.empty.set_text('Library is empty.')
        self.update_buttons()

    def selected(self):
        row = self.entries.get_selected_row()
        return self.shown[row.get_index()] if row is not None else None

    def update_buttons(self):
        in_bin = self.recycled.get_active()
        chosen = self.selected() is not None
        for widget in (self.insert_button, self.open_button, self.delete_button):
            widget.set_visible(not in_bin)
            widget.set_sensitive(chosen)
        self.restore_button.set_visible(in_bin)
        self.restore_button.set_sensitive(chosen)
        self.empty_bin_button.set_visible(in_bin)
        self.empty_bin_button.set_sensitive(bool(library.recycled_entries(self.directory)) if in_bin else False)
        self.save_button.set_sensitive(bool(self.design.selected_indices()) and not in_bin)

    def report(self, text, *, level='info'):
        self.feedback.set_text(text)
        self.feedback.set_visible(bool(text))
        for css, wanted in (('warning', level == 'warning'), ('dim-label', level != 'warning')):
            (self.feedback.add_css_class if wanted else self.feedback.remove_css_class)(css)
        self.design.show_message(text, level=level)

    def load(self):
        entry = self.selected()
        if entry is None:
            return None
        try:
            return library.load_entry(entry.file_path, self.directory)
        except (OSError, ValueError) as error:
            self.report(str(error), level='warning')
            return None

    def insert(self):
        if self.recycled.get_active():
            return
        project = self.load()
        if project is None:
            return
        shapes = self.design.project.shapes
        self.design.commit(shapes + project.shapes, range(len(shapes), len(shapes) + len(project.shapes)))
        self.report(f'Inserted {self.selected().name}.')

    def open(self):
        project, entry = self.load(), self.selected()
        if project is None:
            return

        def replace():
            self.design.replace_document(project, None, entry.name)
            self.dialog.close()

        self.design.confirm_discard(replace)

    def delete(self):
        entry = self.selected()
        if entry is not None:
            try:
                library.recycle_entry(entry.file_path, self.directory)
            except (OSError, ValueError) as error:
                self.report(str(error), level='warning')
                return
            self.report(f'Moved {entry.name} to the Recycle Bin.')
            self.refresh()

    def restore(self):
        entry = self.selected()
        if entry is not None:
            try:
                library.restore_entry(entry.file_path, self.directory)
            except (OSError, ValueError) as error:
                self.report(str(error), level='warning')
                return
            self.refresh()

    def empty_bin(self):
        count = len(library.recycled_entries(self.directory))
        alert = Adw.AlertDialog(heading='Empty Recycle Bin?',
                                body=f"Permanently delete {count} design{'s' if count != 1 else ''}?")
        alert.add_response('cancel', 'Cancel')
        alert.add_response('discard', 'Empty Recycle Bin')
        alert.set_response_appearance('discard', Adw.ResponseAppearance.DESTRUCTIVE)
        alert.set_default_response('cancel')
        alert.set_close_response('cancel')
        alert.connect('response::discard', lambda *_: self.empty_bin_now())
        self.empty_alert = alert
        alert.present(self.design.parent)

    def empty_bin_now(self):
        try:
            library.empty_recycle_bin(self.directory)
        except OSError as error:
            self.report(str(error), level='warning')
        self.refresh()

    def save_selection(self):
        try:
            project = model.selection_project(self.design.project, self.design.selected_indices())
        except ValueError as error:
            self.report(str(error), level='warning')
            return
        alert = Adw.AlertDialog(heading='Save to Library')
        fields = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        name = Gtk.Entry(placeholder_text='Name', activates_default=True)
        name.update_property([Gtk.AccessibleProperty.LABEL], ['Name'])
        tags = Gtk.Entry(placeholder_text='Tags (comma-separated, optional)', activates_default=True)
        tags.update_property([Gtk.AccessibleProperty.LABEL], ['Tags'])
        fields.append(name)
        fields.append(tags)
        alert.set_extra_child(fields)
        alert.add_response('cancel', 'Cancel')
        alert.add_response('save', 'Save')
        alert.set_default_response('save')
        alert.set_close_response('cancel')
        alert.set_response_appearance('save', Adw.ResponseAppearance.SUGGESTED)

        def save(*_):
            title = name.get_text().strip()
            if not title:
                return
            chosen = self.category_names[self.category.get_selected()]
            try:
                library.save_to_library(title, project, category=chosen if chosen != ALL else 'User Designs',
                                        tags=library.parse_tags(tags.get_text()),
                                        directory=self.directory, width=project.width, height=project.height)
            except (OSError, ValueError) as error:
                self.report(str(error), level='warning')
                return
            self.recycled.set_active(False)
            self.refresh()

        alert.connect('response::save', save)
        self.name_alert, self.name_entry, self.tags_entry = alert, name, tags
        alert.present(self.design.parent)

    def export(self):
        def write(path):
            try:
                library.export_library(path, self.directory)
            except (OSError, ValueError) as error:
                self.report(str(error), level='warning')
                return
            self.report(f'Saved library backup to {path.name}.')

        self.design.file_dialog('Back Up Library', write, save_name='cutline-library.zip')

    def import_archive(self):
        def read(path):
            try:
                count = library.import_library(path, self.directory)
            except (OSError, ValueError, zipfile.BadZipFile) as error:
                self.report(str(error), level='warning')
                return
            self.report(f"Added {count} design{'s' if count != 1 else ''} to the library.")
            self.refresh()

        self.design.file_dialog('Restore Library Backup', read, filters=('*.zip', '*.ZIP'))
