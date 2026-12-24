"""Nest Job for GTK: the nested sheet on the left, its settings on the right."""

from gi.repository import Adw, Gtk

from . import design_tiles, nest_job
from .gtk_controls import protect_settings_wheel
from .gtk_design_tiles import TilePreview

NAMES, HELP = nest_job.CONTROL_NAMES, nest_job.HELP


class NestJobDialog(Adw.Window):
    """`on_chosen(options)` is called for Apply Layout, and `on_chosen(None)` for Remove Layout."""

    def __init__(self, parent, artwork, sheet_mm, on_chosen, *, options=None, active=False, registration=False):
        super().__init__(title="Nest Job", transient_for=parent, modal=True, destroy_with_parent=True,
                         default_width=840, default_height=560)
        self.artwork, self.sheet_mm, self.on_chosen = artwork, sheet_mm, on_chosen
        self.options = options or nest_job.Options()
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
        right.append(Gtk.Label(label="Nest the whole job", xalign=0, css_classes=["heading"]))
        grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        right.append(grid)

        def attach(line, key, control, unit=""):
            control.set_tooltip_text(HELP[key])
            control.update_property([Gtk.AccessibleProperty.LABEL], [NAMES[key] + unit])
            control.set_hexpand(True)
            grid.attach(Gtk.Label(label=NAMES[key] + unit, xalign=0), 0, line, 1, 1)
            grid.attach(control, 1, line, 1, 1)
            return control

        def length(line, key, most):
            box = attach(line, key, Gtk.SpinButton.new_with_range(0, most, 1), " (mm)")
            box.set_digits(2)
            box.set_numeric(True)
            box.set_value(getattr(self.options, key))
            box.connect("value-changed", lambda *_: self._edited())
            return box

        self.rotations = attach(0, "rotations", Gtk.DropDown.new_from_strings(list(nest_job.ROTATIONS.values())))
        self.rotations.set_selected(list(nest_job.ROTATIONS).index(self.options.rotations))
        self.rotations.connect("notify::selected", lambda *_: self._edited())
        self.padding = length(1, "padding", nest_job.MAX_PADDING_MM)
        self.margin = length(2, "margin", nest_job.MAX_MARGIN_MM)
        self.interlock = Gtk.CheckButton(label=NAMES["interlock"], tooltip_text=HELP["interlock"],
                                         active=self.options.interlock)
        self.interlock.connect("toggled", lambda *_: self._edited())
        grid.attach(self.interlock, 0, 3, 2, 1)

        def caption(text=""):
            label = Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=34, css_classes=["caption"])
            right.append(label)
            return label

        self.marks_note = caption(nest_job.REGISTRATION_NOTE)
        self.marks_note.set_visible(registration)
        caption(nest_job.DESIGN_NOTE)
        right.append(Gtk.Box(vexpand=True))
        self.summary = caption()
        settings = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_width=True, child=right)
        settings.set_hexpand(False)
        row.append(settings)

        body.append(Gtk.Separator())
        footer = Gtk.Box(spacing=8, margin_start=12, margin_end=12, margin_top=8, margin_bottom=8)
        self.remove_button = Gtk.Button(label="Remove Layout", visible=active)
        self.remove_button.connect("clicked", lambda *_: self._finish(None))
        self.cancel_button = Gtk.Button(label="Cancel")
        self.cancel_button.connect("clicked", lambda *_: self.close())
        self.apply_button = Gtk.Button(label="Apply Layout", css_classes=["suggested-action"])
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
        self.options = nest_job.Options(list(nest_job.ROTATIONS)[self.rotations.get_selected()],
                                        self.padding.get_value(), self.margin.get_value(), self.interlock.get_active())
        self._refresh()

    def _refresh(self):
        try:
            moved, text, usable = nest_job.preview(self.artwork, self.options, self.sheet_mm)
        except ValueError as error:
            moved, text, usable = None, str(error), False
        self.preview.show_scene(design_tiles.Scene(*self.sheet_mm, paths=moved.paths) if moved else None)
        self.summary.set_label(text)
        self.apply_button.set_sensitive(usable)

    def apply(self):
        # A spin button commits typed digits when it loses focus; Enter in one arrives here first.
        for box in (self.padding, self.margin):
            box.update()
        if self.apply_button.get_sensitive():
            self._finish(self.options)

    def _finish(self, options):
        self.on_chosen(options)
        self.close()
