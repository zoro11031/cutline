"""Matrix Copy for GTK: the copies on the sheet on the left, their settings on the right."""

from gi.repository import Adw, Gtk

from . import design_tiles, matrix_copy
from .gtk_controls import protect_settings_wheel
from .gtk_design_tiles import TilePreview

NAMES, HELP = matrix_copy.CONTROL_NAMES, matrix_copy.HELP


class MatrixCopyDialog(Adw.Window):
    """`on_chosen(options)` is called for Apply Copies, and `on_chosen(None)` for Remove Copies."""

    def __init__(self, parent, artwork, sheet_mm, on_chosen, *, options=None, active=False, registration=False):
        super().__init__(title="Matrix Copy", transient_for=parent, modal=True, destroy_with_parent=True,
                         default_width=840, default_height=560)
        self.artwork, self.sheet_mm, self.on_chosen = artwork, sheet_mm, on_chosen
        self.options = options or matrix_copy.Options()
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        self.set_content(view)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        view.set_content(body)
        row = Gtk.Box(vexpand=True)
        body.append(row)

        self.preview = TilePreview()
        for side in ("top", "bottom", "start", "end"):
            getattr(self.preview, f"set_margin_{side}")(12)
        self.preview.update_property([Gtk.AccessibleProperty.LABEL], ["Preview"])
        row.append(self.preview)
        row.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, width_request=290,
                        margin_start=14, margin_end=14, margin_top=12, margin_bottom=12)
        right.append(Gtk.Label(label="Copies of the whole job", xalign=0, css_classes=["heading"]))
        grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        right.append(grid)

        def number(line, key, low, high, digits):
            name = NAMES[key] + (" (mm)" if digits else "")
            box = Gtk.SpinButton.new_with_range(low, high, 1)
            box.set_digits(digits)
            box.set_numeric(True)
            box.set_hexpand(True)
            box.set_value(getattr(self.options, key))
            box.set_tooltip_text(HELP.get(key))
            box.update_property([Gtk.AccessibleProperty.LABEL], [name])
            box.connect("value-changed", lambda *_: self._edited())
            grid.attach(Gtk.Label(label=name, xalign=0), 0, line, 1, 1)
            grid.attach(box, 1, line, 1, 1)
            return box

        self.columns = number(0, "columns", 1, matrix_copy.MAX_PER_SIDE, 0)
        self.rows = number(1, "rows", 1, matrix_copy.MAX_PER_SIDE, 0)
        self.gap_x = number(2, "gap_x", 0, matrix_copy.MAX_SPACING_MM, 2)
        self.gap_y = number(3, "gap_y", 0, matrix_copy.MAX_SPACING_MM, 2)
        self.fill = Gtk.CheckButton(label=NAMES["fill"], tooltip_text=HELP["fill"], active=self.options.fill)
        self.fill.connect("toggled", lambda *_: self._edited())
        grid.attach(self.fill, 0, 4, 2, 1)
        self.margin = number(5, "margin", 0, matrix_copy.MAX_MARGIN_MM, 2)

        def caption(text=""):
            label = Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=34, css_classes=["caption"])
            right.append(label)
            return label

        self.marks_note = caption(matrix_copy.REGISTRATION_NOTE)
        self.marks_note.set_visible(registration)
        right.append(Gtk.Box(vexpand=True))
        self.summary = caption()
        settings = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_width=True, child=right)
        settings.set_hexpand(False)
        row.append(settings)

        body.append(Gtk.Separator())
        footer = Gtk.Box(spacing=8, margin_start=12, margin_end=12, margin_top=8, margin_bottom=8)
        self.remove_button = Gtk.Button(label="Remove Copies", visible=active)
        self.remove_button.connect("clicked", lambda *_: self._finish(None))
        self.cancel_button = Gtk.Button(label="Cancel")
        self.cancel_button.connect("clicked", lambda *_: self.close())
        self.apply_button = Gtk.Button(label="Apply Copies", css_classes=["suggested-action"])
        self.apply_button.connect("clicked", lambda *_: self.apply())
        footer.append(self.remove_button)
        footer.append(Gtk.Box(hexpand=True))
        footer.append(self.cancel_button)
        footer.append(self.apply_button)
        body.append(footer)
        self.set_default_widget(self.apply_button)
        protect_settings_wheel(right)
        self._refresh()

    def _edited(self):
        self.options = matrix_copy.Options(
            self.columns.get_value_as_int(), self.rows.get_value_as_int(), self.gap_x.get_value(),
            self.gap_y.get_value(), self.fill.get_active(), self.margin.get_value())
        self._refresh()

    def _refresh(self):
        fill = self.options.fill
        for box in (self.columns, self.rows):
            box.set_sensitive(not fill)
        self.margin.set_sensitive(fill)
        try:
            copied, text, usable = matrix_copy.preview(self.artwork, self.options, self.sheet_mm)
        except ValueError as error:
            copied, text, usable = None, str(error), False
        self.preview.show_scene(design_tiles.Scene(*self.sheet_mm, paths=copied.paths) if copied else None)
        self.summary.set_label(text)
        self.apply_button.set_sensitive(usable)

    def apply(self):
        # A spin button commits typed digits when it loses focus; Enter in one arrives here first.
        for box in (self.columns, self.rows, self.gap_x, self.gap_y, self.margin):
            box.update()
        if self.apply_button.get_sensitive():
            self._finish(self.options)

    def _finish(self, options):
        self.on_chosen(options)
        self.close()
