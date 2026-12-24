"""Tile Design for GTK: the sheet settings on the right, the split design on the left."""

from dataclasses import replace
import math

from gi.repository import Adw, Gdk, Gtk, PangoCairo

from . import design_tiles, design_tools, ui_tokens
from .gtk_controls import protect_settings_wheel

NAMES, HELP = design_tiles.CONTROL_NAMES, design_tiles.HELP


def _source(cr, color, alpha=1.0):
    rgba = Gdk.RGBA()
    rgba.parse(color)
    cr.set_source_rgba(rgba.red, rgba.green, rgba.blue, alpha)


def _trace(cr, ring, closed=True):
    cr.move_to(*ring[0])
    for point in ring[1:]:
        cr.line_to(*point)
    if closed:
        cr.close_path()


class TilePreview(Gtk.DrawingArea):
    """Draws a design_tiles.Scene. The paper is white in both themes."""

    def __init__(self):
        super().__init__(content_width=280, content_height=240, hexpand=True, vexpand=True)
        self.scene = None
        self.set_draw_func(self.draw)

    def show_scene(self, scene):
        self.scene = scene
        self.queue_draw()

    def draw(self, _area, cr, width, height):
        scene = self.scene
        if scene is None:
            return
        scale = min((width - 24) / scene.width, (height - 24) / scene.height)
        cr.translate((width - scene.width * scale) / 2, (height - scene.height * scale) / 2)
        cr.scale(scale, scale)
        line = 1 / scale
        cr.set_line_width(line)
        cr.rectangle(0, 0, scene.width, scene.height)
        _source(cr, "#ffffff")
        cr.fill_preserve()
        _source(cr, "#808080")
        cr.stroke()
        cr.save()
        if scene.marks is not None:   # one sheet: its part of the design only
            frame = scene.frames[0][0]
            cr.rectangle(frame.x, frame.y, frame.w, frame.h)
            cr.clip()
        cr.set_fill_rule(1)   # even-odd
        for rings, color in scene.fills:
            for ring in rings:
                _trace(cr, ring)
            _source(cr, color or "#d5d8de")
            cr.fill()
        cr.restore()
        _source(cr, ui_tokens.ACCENT_LIGHT, 0.24)
        for rect in scene.overlaps:
            cr.rectangle(rect.x, rect.y, rect.w, rect.h)
            cr.fill()
        _source(cr, "#d02020")
        cr.set_line_width(1.2 * line)
        for path in scene.paths:
            _trace(cr, path.points, path.closed)
        cr.stroke()
        _source(cr, ui_tokens.ACCENT_LIGHT)
        cr.set_line_width(line)
        cr.set_dash([4 * line, 2 * line])
        for rect, _number in scene.frames:
            cr.rectangle(rect.x, rect.y, rect.w, rect.h)
        cr.stroke()
        cr.set_dash([])
        if scene.marks is not None:
            self._marks(cr, scene.marks)
        self._numbers(cr, scene, scale)

    @staticmethod
    def _marks(cr, marks):
        _source(cr, "#000000")
        if marks.square is not None:
            cr.rectangle(marks.square.x, marks.square.y, marks.square.w, marks.square.h)
            cr.fill()
        cr.set_line_width(marks.thickness_mm)
        for ell in marks.ells:
            for x1, y1, x2, y2 in ell.arms():
                cr.move_to(x1, y1)
                cr.line_to(x2, y2)
        cr.stroke()

    def _numbers(self, cr, scene, scale):
        """Each sheet's number on a white disk, at a readable size whatever the zoom."""
        for rect, number in scene.frames:
            if not number:
                continue
            layout = self.create_pango_layout(str(number))
            text_width, text_height = layout.get_pixel_size()
            side = text_height * 1.6
            if min(rect.w, rect.h) * scale < side * 0.8:
                continue   # the sheets are drawn too small to number; the Show list names them
            cr.save()
            cr.translate(rect.x + rect.w / 2, rect.y + rect.h / 2)
            cr.scale(1 / scale, 1 / scale)
            cr.new_path()   # the last number left a point that arc would join to
            cr.arc(0, 0, side / 2, 0, 2 * math.pi)
            _source(cr, "#ffffff")
            cr.fill_preserve()
            _source(cr, ui_tokens.ACCENT_LIGHT)
            cr.set_line_width(1.5)
            cr.stroke()
            cr.move_to(-text_width / 2, -text_height / 2)
            PangoCairo.show_layout(cr, layout)
            cr.restore()


class TileDialog(Adw.Window):
    """Tile Design. `on_chosen(plan)` is called for the main button; the owner saves and closes."""

    def __init__(self, parent, project, on_chosen, *, unit="mm", options=None):
        super().__init__(title="Tile Design", transient_for=parent, modal=True, destroy_with_parent=True,
                         default_width=880, default_height=600)
        self.project = project
        self.on_chosen = on_chosen
        self.scale = design_tools.mm_per_unit(unit)
        self.options = options or design_tiles.starting_options(project)
        self.plan = None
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
        show = Gtk.Box(spacing=8)
        show.append(Gtk.Label(label=NAMES["show"]))
        self.show_names = Gtk.StringList()
        self.show_sheet = Gtk.DropDown(model=self.show_names, hexpand=True)
        self.show_sheet.update_property([Gtk.AccessibleProperty.LABEL], [NAMES["show"]])
        show.append(self.show_sheet)
        left.append(show)
        self.preview = TilePreview()
        self.preview.update_property([Gtk.AccessibleProperty.LABEL], ["Preview"])
        left.append(self.preview)
        row.append(left)
        row.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, width_request=280,
                        margin_start=14, margin_end=14, margin_top=12, margin_bottom=12)
        right.append(Gtk.Label(label="Sheet", xalign=0, css_classes=["heading"]))
        grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        right.append(grid)
        self._rows = 0

        def add(key, widget):
            name = NAMES[key] + (f" ({unit})" if isinstance(widget, Gtk.SpinButton) else "")
            grid.attach(Gtk.Label(label=name, xalign=0), 0, self._rows, 1, 1)
            widget.set_hexpand(True)
            widget.update_property([Gtk.AccessibleProperty.LABEL], [name])
            widget.set_tooltip_text(HELP.get(key))
            grid.attach(widget, 1, self._rows, 1, 1)
            self._rows += 1
            return widget

        def number(key, low, high):
            box = Gtk.SpinButton.new_with_range(low / self.scale, high / self.scale, 0.1 if unit == "in" else 1)
            box.set_digits(2 if unit == "in" else 1)
            box.set_numeric(True)
            box.connect("value-changed", lambda *_: self._edited())
            return add(key, box)

        self.size_names = [name for name, _w, _h in design_tiles.sheet_sizes()] + [design_tiles.CUSTOM]
        self.size_box = add("size", Gtk.DropDown.new_from_strings(self.size_names))
        self.width_box = number("width", design_tiles.MIN_MM, design_tiles.MAX_MM)
        self.height_box = number("height", design_tiles.MIN_MM, design_tiles.MAX_MM)
        self.orientation = add("orientation", Gtk.DropDown.new_from_strings(["Portrait", "Landscape"]))
        self.overlap = number("overlap", 0, design_tiles.MAX_OVERLAP_MM)
        self.registration = Gtk.CheckButton(label=NAMES["registration"], tooltip_text=HELP["registration"])
        grid.attach(self.registration, 0, self._rows, 2, 1)
        self._rows += 1
        self.margin = number("margin", 0, 100)

        def caption(text=""):
            label = Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=34, css_classes=["caption"])
            right.append(label)
            return label

        self.untested = caption(design_tiles.UNTESTED)
        self.notes = caption()
        right.append(Gtk.Box(vexpand=True))
        self.summary = caption()
        settings = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_width=True, child=right)
        settings.set_hexpand(False)
        row.append(settings)

        body.append(Gtk.Separator())
        footer = Gtk.Box(spacing=8, halign=Gtk.Align.END, margin_start=12, margin_end=12, margin_top=8,
                         margin_bottom=8)
        self.cancel_button = Gtk.Button(label="Cancel")
        self.cancel_button.connect("clicked", lambda *_: self.close())
        self.export_button = Gtk.Button(css_classes=["suggested-action"])
        self.export_button.connect("clicked", lambda *_: self.export())
        footer.append(self.cancel_button)
        footer.append(self.export_button)
        body.append(footer)
        self.set_default_widget(self.export_button)
        protect_settings_wheel(right)

        self.size_box.connect("notify::selected", lambda *_: self._size_chosen())
        self.orientation.connect("notify::selected", lambda *_: self._turned())
        self.registration.connect("toggled", lambda *_: self._edited())
        self.show_sheet.connect("notify::selected", lambda *_: self._show_scene())
        self._load()

    def _load(self):
        """Show `options` in the controls, then plan the sheets."""
        options = self.options
        self._loading = True
        self.size_box.set_selected(self.size_names.index(design_tiles.size_name(options.width, options.height)))
        self.orientation.set_selected(0 if options.width <= options.height else 1)
        for box, value in ((self.width_box, options.width), (self.height_box, options.height),
                           (self.overlap, options.overlap), (self.margin, options.margin)):
            box.set_value(value / self.scale)
        self.registration.set_active(options.registration)
        self._loading = False
        self._refresh()

    def _size_chosen(self):
        name = self.size_names[self.size_box.get_selected()]
        if not self._loading and name != design_tiles.CUSTOM:
            self.options = design_tiles.resized(self.options, name)
            self._load()

    def _turned(self):
        options = self.options
        if not self._loading and (options.width <= options.height) != (self.orientation.get_selected() == 0):
            self.options = replace(options, width=options.height, height=options.width)
            self._load()

    def _millimeters(self, box, held):
        """The box's value, or the exact one it was given while it still shows that rounded."""
        value = box.get_value() * self.scale
        return held if abs(value - held) <= 0.5 * 10 ** -box.get_digits() * self.scale + 1e-9 else value

    def _edited(self):
        if self._loading:
            return
        held = self.options
        self.options = design_tiles.Options(
            self._millimeters(self.width_box, held.width), self._millimeters(self.height_box, held.height),
            self._millimeters(self.overlap, held.overlap), self.registration.get_active(),
            self._millimeters(self.margin, held.margin))
        self._load()

    def _refresh(self):
        try:
            self.plan, problem = design_tiles.plan(self.project, self.options), ""
        except ValueError as error:
            self.plan, problem = None, str(error)
        marks = self.options.registration
        self.margin.set_sensitive(not marks)
        self.untested.set_visible(marks)
        self.export_button.set_label(design_tiles.EXPORT_LABEL if marks else design_tiles.CUT_FILES_LABEL)
        self.export_button.set_sensitive(self.plan is not None)
        self.summary.set_label(self.plan.summary() if self.plan else problem)
        self.notes.set_label("\n".join(self.plan.notes) if self.plan else "")
        self.notes.set_visible(bool(self.plan and self.plan.notes))
        chosen = self.show_sheet.get_selected()
        names = [design_tiles.WHOLE_DESIGN, *(sheet.title() for sheet in (self.plan.sheets if self.plan else ()))]
        self._loading = True
        self.show_names.splice(0, self.show_names.get_n_items(), names)
        self.show_sheet.set_selected(chosen if chosen < len(names) else 0)
        self.show_sheet.set_sensitive(self.plan is not None)
        self._loading = False
        self._show_scene()

    def _show_scene(self):
        if self._loading:
            return
        index = self.show_sheet.get_selected()
        if self.plan is None:
            self.preview.show_scene(None)
        elif not 0 < index <= len(self.plan.sheets):
            self.preview.show_scene(design_tiles.overview(self.plan))
        else:
            self.preview.show_scene(design_tiles.sheet_scene(self.plan, self.plan.sheets[index - 1]))

    def export(self):
        if self.plan is not None:
            self.on_chosen(self.plan)
