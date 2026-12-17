"""Edit an ordered set of passes without changing the job until Apply."""

from dataclasses import replace
import weakref

from gi.repository import Adw, Gtk

from .graphtec import MAX_PASSES, PassLayer
from .gtk_controls import protect_settings_wheel


class PassLayersDialog(Adw.Dialog):
    def __init__(self, layers, apply):
        super().__init__(title="Pass layers", content_width=710)
        # Child signals must not keep the closed dialog (and its parent window) alive.
        dialog = weakref.proxy(self)
        self.cancel_button = Gtk.Button(label="Cancel")
        self.cancel_button.connect("clicked", lambda _: dialog.close())
        self.apply_button = Gtk.Button(label="Apply", css_classes=["suggested-action"])
        self.apply_button.connect("clicked", lambda _: dialog._apply(apply))
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.pack_start(self.cancel_button)
        header.pack_end(self.apply_button)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_start=18, margin_end=18, margin_top=6, margin_bottom=18)
        view = Adw.ToolbarView(content=body)
        view.add_top_bar(header)
        self.set_child(view)
        body.append(Gtk.Label(label="Cut from top to bottom. Each layer repeats for the number of passes shown.",
                              xalign=0, wrap=True))
        self.grid = Gtk.Grid(column_spacing=6, row_spacing=8, valign=Gtk.Align.START)
        for col, title in enumerate(("Layer", "Force", "Speed", "Depth", "Passes")):
            self.grid.attach(Gtk.Label(label=title, css_classes=["heading"]), col, 0, 1, 1)
        body.append(Gtk.ScrolledWindow(child=self.grid, propagate_natural_height=True,
                                       min_content_height=100, max_content_height=340, vexpand=True))
        footer = Gtk.Box(spacing=12)
        self.add_button = Gtk.Button(label="Add layer")
        self.add_button.connect("clicked", lambda _: dialog._add())
        footer.append(self.add_button)
        self.total = Gtk.Label(xalign=1, hexpand=True)
        footer.append(self.total)
        body.append(footer)
        self.rows = []
        for layer in layers:
            self._append(layer)
        self._refresh()

    def _append(self, layer):
        number = len(self.rows) + 1
        row = {"number": Gtk.Label()}
        for key, low, high in (("force", 1, 40), ("speed", 1, 30), ("depth", 0, 10), ("passes", 1, MAX_PASSES)):
            value = getattr(layer, key)
            if value is None:
                row[key] = Gtk.Label(label="Manual", sensitive=False)
                continue
            spin = Gtk.SpinButton.new_with_range(low, high, 1)
            spin.set_value(value)
            spin.set_hexpand(True)
            spin.set_width_chars(2)
            protect_settings_wheel(spin)
            row[key] = spin
        dialog = weakref.proxy(self)
        row["passes"].connect("value-changed", lambda _: dialog._refresh())
        for key, icon, change in (("up", "go-up-symbolic", -1), ("down", "go-down-symbolic", 1),
                                  ("remove", "user-trash-symbolic", 0)):
            button = Gtk.Button(icon_name=icon, css_classes=["flat"])
            button.connect("clicked", lambda btn, step: dialog._change(btn, step), change)
            row[key] = button
        for col, widget in enumerate(row.values()):
            self.grid.attach(widget, col, number, 1, 1)
        self.rows.append(row)

    def _refresh(self):
        total = sum(row["passes"].get_value_as_int() for row in self.rows)
        self.total.set_label(f"Total passes: {total} of {MAX_PASSES}")
        self.add_button.set_sensitive(total < MAX_PASSES)
        for number, row in enumerate(self.rows, 1):
            row["number"].set_label(str(number))
            row["up"].set_sensitive(number > 1)
            row["down"].set_sensitive(number < len(self.rows))
            row["remove"].set_sensitive(len(self.rows) > 1)
            spin = row["passes"]
            spin.set_range(1, spin.get_value_as_int() + MAX_PASSES - total)
            for key in ("force", "speed", "depth", "passes"):
                row[key].update_property([Gtk.AccessibleProperty.LABEL], [f"Layer {number} {key}"])
            for key, action in (("up", "Move up"), ("down", "Move down"), ("remove", "Remove")):
                row[key].set_tooltip_text(f"{action} (layer {number})")

    @staticmethod
    def _layer(row):
        return PassLayer(**{key: row[key].get_value_as_int() if isinstance(row[key], Gtk.SpinButton) else None
                            for key in ("force", "speed", "depth", "passes")})

    def _add(self):
        self._append(replace(self._layer(self.rows[-1]), passes=1))
        self._refresh()
        self.rows[-1]["force"].grab_focus()

    def _change(self, button, change):
        index = self.grid.query_child(button)[1] - 1
        if change:
            other = index + change
            self.rows[index], self.rows[other] = self.rows[other], self.rows[index]
            layout = self.grid.get_layout_manager()
            for i in (index, other):
                for widget in self.rows[i].values():
                    layout.get_layout_child(widget).set_row(i + 1)
        else:
            self.grid.remove_row(index + 1)
            self.rows.pop(index)
        self._refresh()

    def _apply(self, apply):
        apply(tuple(self._layer(row) for row in self.rows))
        self.close()
