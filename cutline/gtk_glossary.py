"""Help > Glossary in the GTK windows: the sections on the left, the terms of the chosen
section on the right, and a search across every section, as in Qt."""

from __future__ import annotations

import gi
gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gtk  # noqa: E402

from .desktop_help import GLOSSARY_TITLE, glossary_sections  # noqa: E402


class Glossary:
    def __init__(self):
        self.dialog = Adw.Dialog(title=GLOSSARY_TITLE, content_width=720, content_height=600)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                        margin_start=12, margin_end=12, margin_top=6, margin_bottom=12)
        self.search = Gtk.SearchEntry(placeholder_text="Search")
        self.search.update_property([Gtk.AccessibleProperty.LABEL], ["Search the glossary"])
        self.search.connect("search-changed", lambda entry: self.show_matches(entry.get_text()))
        outer.append(self.search)
        row = Gtk.Box(spacing=16, vexpand=True)
        self.sections = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.sections.update_property([Gtk.AccessibleProperty.LABEL], ["Glossary sections"])
        self.sections.connect("row-selected", lambda *_: self.show_section())
        side = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=self.sections)
        side.set_size_request(180, -1)
        row.append(side)
        self.area = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, hexpand=True)
        self.column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.area.set_child(self.column)
        row.append(self.area)
        outer.append(row)
        view.set_content(outer)
        self.dialog.set_child(view)
        self.query, self.found = "", ()
        self.show_matches("")

    def names(self):
        """The section list as shown: "All matches" first while searching."""
        return (["All matches"] if self.query and self.found else []) + [section for section, _ in self.found]

    def show_matches(self, query):
        self.query = query.strip()
        self.found = glossary_sections(self.query)
        self.updating = True
        self.sections.remove_all()
        for name in self.names():
            self.sections.append(Gtk.Label(label=name, xalign=0))
        self.updating = False
        first = self.sections.get_row_at_index(0)
        if first is not None:
            self.sections.select_row(first)
        else:
            self.show_section()

    def shown(self):
        """The (section, entries) on the right now."""
        selected = self.sections.get_selected_row()
        if selected is None:
            return ()
        index = selected.get_index()
        if self.query:
            return self.found if index == 0 else (self.found[index - 1],)
        return (self.found[index],)

    def show_section(self):
        if getattr(self, "updating", False):
            return
        while (child := self.column.get_first_child()) is not None:
            self.column.remove(child)
        shown = self.shown()
        if not shown:
            self.column.append(Gtk.Label(label="No terms match.", xalign=0))
        for section, entries in shown:
            group = Adw.PreferencesGroup(title=section)
            for term, text in entries:
                entry = Adw.ActionRow(title=term, subtitle=text)
                entry.set_subtitle_lines(0)
                group.add(entry)
            self.column.append(group)
        self.area.get_vadjustment().set_value(0)

    def present(self, parent):
        self.dialog.present(parent)
        self.search.grab_focus()
