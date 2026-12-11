"""Help > Glossary in the GTK windows: a table of contents on the left (Send and Design, their
pages and panels, and the groups of settings in each), the terms of the chosen part on the
right, and a search across all of it, as in Qt."""

from __future__ import annotations

import gi
gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from .desktop_help import GLOSSARY_TITLE, glossary_groups, glossary_is_group, glossary_tree  # noqa: E402


def _key(path):
    return ".".join(map(str, path))


class Glossary:
    def __init__(self):
        self.dialog = Adw.Dialog(title=GLOSSARY_TITLE, content_width=760, content_height=600)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                        margin_start=12, margin_end=12, margin_top=6, margin_bottom=12)
        self.search = Gtk.SearchEntry(placeholder_text="Search")
        self.search.update_property([Gtk.AccessibleProperty.LABEL], ["Search the glossary"])
        self.search.connect("search-changed", lambda entry: self.show_matches(entry.get_text()))
        outer.append(self.search)
        row = Gtk.Box(spacing=16, vexpand=True)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_row)
        factory.connect("bind", self._bind_row)
        self.selection = Gtk.SingleSelection(autoselect=False, can_unselect=True)
        self.selection.connect("notify::selected", lambda *_: self.show_part())
        self.contents = Gtk.ListView(model=self.selection, factory=factory, css_classes=["navigation-sidebar"])
        self.contents.update_property([Gtk.AccessibleProperty.LABEL], ["Glossary contents"])
        side = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=self.contents)
        side.set_size_request(230, -1)
        row.append(side)
        self.area = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, hexpand=True)
        self.column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.area.set_child(self.column)
        row.append(self.area)
        outer.append(row)
        view.set_content(outer)
        self.dialog.set_child(view)
        self.query, self.tree, self.titles = "", (), {}
        self.show_matches("")

    def _setup_row(self, _factory, item):
        expander = Gtk.TreeExpander()
        expander.set_child(Gtk.Label(xalign=0))
        item.set_child(expander)

    def _bind_row(self, _factory, item):
        row = item.get_item()
        expander = item.get_child()
        expander.set_list_row(row)
        expander.get_child().set_label(self.titles[row.get_item().get_string()][-1])

    def _children(self, path, nodes):
        store = Gio.ListStore(item_type=Gtk.StringObject)
        for index, node in enumerate(nodes):
            child = (*path, index)
            self.titles[_key(child)] = (*self.titles.get(_key(path), ()), node[0])
            store.append(Gtk.StringObject.new(_key(child)))
        return store

    def _create(self, item):
        path = tuple(int(part) for part in item.get_string().split("."))
        node = self.node(path)
        return None if glossary_is_group(node) else self._children(path, node[1])

    def show_matches(self, query):
        """Fill the contents with the parts that have a matching term. With a search, every
        part is open and every match shows on the right until a part is chosen."""
        self.query = query.strip()
        self.tree = glossary_tree(self.query)
        self.titles = {}
        self.updating = True
        self.model = Gtk.TreeListModel.new(self._children((), self.tree), False, bool(self.query), self._create)
        self.selection.set_model(self.model)
        if not self.query:
            for index in range(len(self.tree)):
                self.model.get_child_row(index).set_expanded(True)
        self.selection.set_selected(0 if self.tree and not self.query else Gtk.INVALID_LIST_POSITION)
        self.updating = False
        self.show_part()

    def node(self, path):
        node = ("", self.tree)
        for index in path:
            node = node[1][index]
        return node

    def chosen(self):
        """The path of the part chosen in the contents, or None."""
        row = self.selection.get_selected_item()
        return None if row is None else tuple(int(part) for part in row.get_item().get_string().split("."))

    def shown(self):
        """The groups on the right now, as (path of titles, terms)."""
        path = self.chosen()
        if path is None:
            return tuple(group for node in self.tree for group in glossary_groups(node)) if self.query else ()
        return glossary_groups(self.node(path), self.titles[_key(path)][:-1])

    def select(self, *titles):
        """Choose the part of the contents named by `titles`, from Send or Design down."""
        for depth in range(1, len(titles) + 1):
            for position in range(self.model.get_n_items()):
                row = self.model.get_item(position)
                if self.titles[row.get_item().get_string()] == titles[:depth]:
                    if depth < len(titles):
                        row.set_expanded(True)
                    else:
                        self.selection.set_selected(position)
                    break

    def show_part(self):
        if getattr(self, "updating", False):
            return
        while (child := self.column.get_first_child()) is not None:
            self.column.remove(child)
        groups = self.shown()
        if not groups:
            self.column.append(Gtk.Label(label="No terms match.", xalign=0))
        # Each group is headed by its path below the chosen part; with no part chosen, from the tab.
        path = self.chosen()
        start = len(path) if path is not None else 0
        for titles, entries in groups:
            group = Adw.PreferencesGroup(title=" › ".join(titles[start:]) or titles[-1])
            for term, text in entries:
                entry = Adw.ActionRow(title=term, subtitle=text)
                entry.set_subtitle_lines(0)
                group.add(entry)
            self.column.append(group)
        self.area.get_vadjustment().set_value(0)

    def present(self, parent):
        self.dialog.present(parent)
        self.search.grab_focus()
