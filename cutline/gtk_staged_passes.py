"""Edit an ordered set of stages without changing the job until Apply."""

from dataclasses import replace
import weakref

from gi.repository import Adw, Gtk

from .graphtec import MAX_PASSES, PassStage
from .gtk_controls import protect_settings_wheel

DEPTH_WARNING = ("Changing depth between passes is rarely needed and not yet verified on hardware. "
                 "Set depth for the stock and adjust force and speed first.")


class StagedPassesDialog(Adw.Dialog):
    def __init__(self, stages, apply, focus=0):
        super().__init__(title="Staged Passes", content_width=710)
        # Child signals must not keep the closed dialog (and its parent window) alive.
        dialog = weakref.proxy(self)
        self._final_depth = stages[-1].depth
        self._saved_depths = None
        can_vary_depth = self._final_depth is not None
        has_different_depths = can_vary_depth and any(stage.depth != self._final_depth for stage in stages)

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

        body.append(Gtk.Label(label="Stages run top to bottom.",
                              xalign=0, wrap=True))
        if not can_vary_depth:
            body.append(Gtk.Label(
                label="Blade depth is set manually on the cutter. Select an AutoBlade depth in Cut Settings to set depth per stage.",
                xalign=0, wrap=True, css_classes=["dim-label"]))

        self.grid = Gtk.Grid(column_spacing=6, row_spacing=8, valign=Gtk.Align.START)
        headers = {}
        for col, title in enumerate(("Stage", "Force", "Speed", "Depth", "Passes")):
            label = Gtk.Label(label=title, css_classes=["heading"])
            headers[title] = label
            self.grid.attach(label, col, 0, 1, 1)
        self.depth_header = headers["Depth"]
        body.append(Gtk.ScrolledWindow(child=self.grid, propagate_natural_height=True,
                                       min_content_height=100, max_content_height=340, vexpand=True))

        self.allow_different_depths = Gtk.CheckButton(label="Allow different blade depths (advanced)")
        self.allow_different_depths.set_sensitive(can_vary_depth)
        self.allow_different_depths.set_active(has_different_depths)
        self.allow_different_depths.connect("toggled", lambda _: dialog._toggle_depths())
        body.append(self.allow_different_depths)

        self.depth_warning = Gtk.Label(label=DEPTH_WARNING, xalign=0, wrap=True,
                                       css_classes=["warning"], visible=has_different_depths)
        body.append(self.depth_warning)

        self.unified_depth_note = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label", "caption"], visible=False)
        body.append(self.unified_depth_note)

        footer = Gtk.Box(spacing=12)
        self.add_button = Gtk.Button(label="Add stage")
        self.add_button.connect("clicked", lambda _: dialog._add())
        footer.append(self.add_button)
        self.total = Gtk.Label(xalign=1, hexpand=True)
        footer.append(self.total)
        body.append(footer)

        self.rows = []
        for stage in stages:
            self._append(stage)
        self._refresh()
        if self.rows:
            self.rows[max(0, min(focus, len(self.rows) - 1))]["force"].grab_focus()

    def _show_depth_controls(self) -> bool:
        return self._final_depth is not None and self.allow_different_depths.get_active()

    def _append(self, stage):
        number = len(self.rows) + 1
        row = {"number": Gtk.Label(xalign=0)}
        for key, low, high in (("force", 1, 40), ("speed", 1, 30), ("depth", 0, 10), ("passes", 1, MAX_PASSES)):
            value = getattr(stage, key)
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
        show_depth = self._show_depth_controls()
        self.depth_header.set_visible(show_depth)
        self.depth_warning.set_visible(show_depth)
        self.set_content_width(760 if show_depth else 680)
        if not show_depth and self._final_depth is not None and self.rows and isinstance(self.rows[-1]["depth"], Gtk.SpinButton):
            final_depth = self.rows[-1]["depth"].get_value_as_int()
            self.unified_depth_note.set_label(f"All stages use Stage {len(self.rows)} depth ({final_depth}).")
            self.unified_depth_note.set_visible(True)
        else:
            self.unified_depth_note.set_visible(False)
        total = sum(row["passes"].get_value_as_int() for row in self.rows)
        self.total.set_label(f"Total passes: {total} of {MAX_PASSES}")
        self.add_button.set_sensitive(total < MAX_PASSES)
        for number, row in enumerate(self.rows, 1):
            last = number == len(self.rows)
            row["number"].set_label(f"Stage {number} (final)" if last else f"Stage {number}")
            row["depth"].set_visible(show_depth)
            row["up"].set_sensitive(number > 1)
            row["down"].set_sensitive(not last)
            row["remove"].set_sensitive(len(self.rows) > 1)
            spin = row["passes"]
            spin.set_range(1, spin.get_value_as_int() + MAX_PASSES - total)
            for key in ("force", "speed", "depth", "passes"):
                row[key].update_property([Gtk.AccessibleProperty.LABEL], [f"Stage {number} {key}"])
            for key, action in (("up", f"Move Stage {number} up"), ("down", f"Move Stage {number} down"),
                                ("remove", f"Remove Stage {number}")):
                row[key].set_tooltip_text(action)

    def _toggle_depths(self):
        if self._final_depth is not None and self.rows:
            if not self.allow_different_depths.get_active():
                self._saved_depths = [
                    row["depth"].get_value_as_int() if isinstance(row["depth"], Gtk.SpinButton) else None
                    for row in self.rows
                ]
                final_depth = self.rows[-1]["depth"].get_value_as_int()
                for row in self.rows:
                    if isinstance(row["depth"], Gtk.SpinButton):
                        row["depth"].set_value(final_depth)
            elif self._saved_depths is not None and len(self._saved_depths) == len(self.rows):
                for row, depth in zip(self.rows, self._saved_depths):
                    if depth is not None and isinstance(row["depth"], Gtk.SpinButton):
                        row["depth"].set_value(depth)
        self._refresh()

    def _stage(self, row, *, depth_override=None):
        if depth_override is not None:
            depth = depth_override
        elif self._final_depth is None:
            depth = None
        else:
            depth = row["depth"].get_value_as_int() if isinstance(row["depth"], Gtk.SpinButton) else None
        return PassStage(force=row["force"].get_value_as_int(),
                         speed=row["speed"].get_value_as_int(),
                         depth=depth,
                         passes=row["passes"].get_value_as_int())

    def stages(self):
        if self._final_depth is None:
            return tuple(self._stage(row) for row in self.rows)
        if not self.allow_different_depths.get_active():
            final_depth = self.rows[-1]["depth"].get_value_as_int()
            return tuple(self._stage(row, depth_override=final_depth) for row in self.rows)
        return tuple(self._stage(row) for row in self.rows)

    def _add(self):
        self._append(replace(self.stages()[-1], passes=1))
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
        apply(self.stages())
        self.close()
