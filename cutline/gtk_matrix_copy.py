"""Matrix Copy for GTK: the copies on the sheet on the left, their settings on the right."""

from dataclasses import replace

from gi.repository import Adw, Gtk

from . import design_tiles, matrix_copy
from .gtk_controls import protect_settings_wheel
from .gtk_design_tiles import TilePreview

NAMES, HELP = matrix_copy.CONTROL_NAMES, matrix_copy.HELP


def show_sheets(box, layout):
    """List the sheets of `layout` in a drop-down or combo row and select the one it is for.
    Returns whether there are several. A caller's own handler runs, so it ignores the sheet it has."""
    titles = layout.sheet_titles() if layout else []
    model = box.get_model()
    if titles != [model.get_string(index) for index in range(model.get_n_items())]:
        model.splice(0, model.get_n_items(), titles)
    if layout:
        box.set_selected(layout.sheet - 1)
    return len(titles) > 1


class MatrixCopyDialog(Adw.Window):
    """`on_chosen(options)` is called for Apply Copies, and `on_chosen(None)` for Remove Copies."""

    def __init__(self, parent, artwork, sheet_mm, on_chosen, *, options=None, active=False, registration=False):
        super().__init__(title="Matrix Copy", transient_for=parent, modal=True, destroy_with_parent=True,
                         default_width=840, default_height=560)
        self.artwork, self.sheet_mm, self.on_chosen = artwork, sheet_mm, on_chosen
        self.options = options or matrix_copy.Options()
        self.registration = registration
        self._loading = False
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        self.set_content(view)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        view.set_content(body)
        row = Gtk.Box(vexpand=True)
        body.append(row)

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, hexpand=True,
                       margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        self.show_sheet = Gtk.DropDown(model=Gtk.StringList(), visible=False)
        self.show_sheet.update_property([Gtk.AccessibleProperty.LABEL], [NAMES["show"]])
        self.show_sheet.connect("notify::selected", lambda *_: self._show())
        left.append(self.show_sheet)
        self.preview = TilePreview()
        self.preview.update_property([Gtk.AccessibleProperty.LABEL], ["Preview"])
        left.append(self.preview)
        row.append(left)
        row.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, width_request=290,
                        margin_start=14, margin_end=14, margin_top=12, margin_bottom=12)
        right.append(Gtk.Label(label="Copies of the whole job", xalign=0, css_classes=["heading"]))
        grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        right.append(grid)

        def number(line, key, low, high, digits, value=None):
            name = NAMES[key] + (" (mm)" if digits else "")
            box = Gtk.SpinButton.new_with_range(low, high, 1)
            box.set_digits(digits)
            box.set_numeric(True)
            box.set_hexpand(True)
            box.set_value(getattr(self.options, key) if value is None else value)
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
        self.several = Gtk.CheckButton(label=NAMES["several"], tooltip_text=HELP["several"],
                                       active=self.options.total > 0)
        self.several.connect("toggled", lambda *_: self._edited())
        grid.attach(self.several, 0, 6, 2, 1)
        self.total = number(7, "total", 1, matrix_copy.MAX_TOTAL, 0, self.options.total or 20)

        def caption(text=""):
            label = Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=34, css_classes=["caption"])
            right.append(label)
            return label

        self.marks_note = caption(matrix_copy.REGISTRATION_NOTE)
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
            self.gap_y.get_value(), self.fill.get_active(), self.margin.get_value(),
            self.total.get_value_as_int() if self.several.get_active() else 0)
        self._refresh()

    def _show(self):
        index = self.show_sheet.get_selected()
        if not self._loading and index != Gtk.INVALID_LIST_POSITION:
            self.options = replace(self.options, sheet=index + 1)
            self._refresh()

    def _refresh(self):
        fill = self.options.fill
        for box in (self.columns, self.rows):
            box.set_sensitive(not fill)
        self.margin.set_sensitive(fill)
        self.total.set_sensitive(self.several.get_active())
        self.marks_note.set_visible(self.registration and matrix_copy.moves_copies(self.options))
        try:
            copied, layout, text, usable = matrix_copy.preview(self.artwork, self.options, self.sheet_mm)
        except ValueError as error:
            copied, layout, text, usable = None, None, str(error), False
        self._loading = True
        self.show_sheet.set_visible(show_sheets(self.show_sheet, layout))
        self._loading = False
        self.preview.show_scene(design_tiles.Scene(*self.sheet_mm, paths=copied.paths) if copied else None)
        self.summary.set_label(text)
        self.apply_button.set_sensitive(usable)

    def apply(self):
        # A spin button commits typed digits when it loses focus; Enter in one arrives here first.
        for box in (self.columns, self.rows, self.gap_x, self.gap_y, self.margin, self.total):
            box.update()
        if self.apply_button.get_sensitive():
            self._finish(replace(self.options, sheet=1))

    def _finish(self, options):
        self.on_chosen(options)
        self.close()
