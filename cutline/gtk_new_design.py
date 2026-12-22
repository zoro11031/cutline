"""The New Design dialog for GTK: presets by group on the left, the page's settings on
the right. Click selects a preset, double-click or Enter creates the design, and the
arrow keys move between presets."""

from dataclasses import replace

from gi.repository import Adw, Gdk, Gtk, Pango

from . import graphtec, new_design, ui_tokens
from .gtk_controls import protect_settings_wheel

CARD_W, CARD_H = 124, 80   # the drawn part of a card: the page at its aspect with its mark


def _set_color(cr, color):
    rgba = Gdk.RGBA()
    rgba.parse(color)
    cr.set_source_rgb(rgba.red, rgba.green, rgba.blue)


class PresetCard(Gtk.Box):
    """One preset: the page outline at its aspect with its mark, the name and the size."""

    def __init__(self, preset, unit="mm"):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                         margin_top=4, margin_bottom=4, margin_start=4, margin_end=4)
        self.preset = preset
        self.unit = unit
        self.area = Gtk.DrawingArea(content_width=CARD_W, content_height=CARD_H, halign=Gtk.Align.CENTER)
        self.area.set_draw_func(self.draw)
        self.append(self.area)
        self.name = Gtk.Label(label=preset.name, ellipsize=Pango.EllipsizeMode.END, max_width_chars=18,
                              wrap=True, lines=2, justify=Gtk.Justification.CENTER, css_classes=["heading"])
        self.name.set_tooltip_text(preset.name)
        self.append(self.name)
        self.size = Gtk.Label(label=preset.size_text(unit), css_classes=["dim-label", "caption"])
        self.append(self.size)
        self.update_property([Gtk.AccessibleProperty.LABEL], [f"{preset.name}, {preset.size_text()}"])

    def set_unit(self, unit):
        self.unit = unit
        self.size.set_label(self.preset.size_text(unit))

    def draw(self, _area, cr, width, height):
        preset = self.preset
        scale = (min(width, height) - 10) / max(preset.width, preset.height)
        page_w, page_h = preset.width * scale, preset.height * scale
        x, y = (width - page_w) / 2, (height - page_h) / 2
        _set_color(cr, "#e0e0e0" if preset.mark == new_design.GRID else "#ffffff")
        cr.rectangle(x, y, page_w, page_h)
        cr.fill_preserve()
        _set_color(cr, "#808080")
        cr.set_line_width(1)
        cr.stroke()
        # The page is white in both themes.
        accent = preset.mark in (new_design.MARKS, new_design.CARDS)
        _set_color(cr, ui_tokens.ACCENT_LIGHT if accent else "#9a9a9a")
        for (x0, y0), (x1, y1) in new_design.mark_geometry(preset.mark, preset.width, preset.height):
            cr.move_to(x + x0 * scale, y + y0 * scale)
            cr.line_to(x + x1 * scale, y + y1 * scale)
        cr.stroke()


class NewDesignDialog(Adw.Window):
    """New Design. The dialog is hidden, then on_create(details) is called."""

    def __init__(self, parent, on_create, *, unit="mm", mat=None, groups=None):
        super().__init__(title="New Design", transient_for=parent, modal=True, destroy_with_parent=True,
                         default_width=780, default_height=500)
        self.add_css_class("scc-new-design")
        self.on_create = on_create
        self.groups = groups or new_design.presets()
        self.details = None
        self._loading = False
        self.cards = {}
        self.boxes = {}
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        self.set_content(view)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        view.set_content(body)
        row = Gtk.Box(vexpand=True)
        body.append(row)

        # Left: the groups as tabs over their cards.
        self.tabs = Gtk.Notebook(show_border=False, hexpand=True, scrollable=True)
        self.tabs.update_property([Gtk.AccessibleProperty.LABEL], ["Preset groups"])
        for group in self.groups:
            flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.SINGLE, activate_on_single_click=False,
                               homogeneous=True, max_children_per_line=5, min_children_per_line=1,
                               row_spacing=4, column_spacing=4, valign=Gtk.Align.START,
                               margin_start=8, margin_end=8, margin_top=8, margin_bottom=8)
            flow.update_property([Gtk.AccessibleProperty.LABEL], [f"{group} presets"])
            for preset in self.groups[group]:
                card = PresetCard(preset, unit)
                flow.append(card)
                self.cards[preset.key] = card
            flow.connect("selected-children-changed", self._picked)
            flow.connect("child-activated", lambda *_: self.create())
            scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
            scroll.set_child(flow)
            self.boxes[group] = flow
            self.tabs.append_page(scroll, Gtk.Label(label=group))
        self.tabs.connect("switch-page", self._group_changed)
        row.append(self.tabs)
        row.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        # Right: the details of the page to make.
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, width_request=230,
                        margin_start=14, margin_end=14, margin_top=12, margin_bottom=12)
        right.append(Gtk.Label(label="Page", xalign=0, css_classes=["heading"]))
        grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        right.append(grid)

        def field(row_index, label, widget):
            caption = Gtk.Label(label=label, xalign=0)
            grid.attach(caption, 0, row_index, 1, 1)
            widget.set_hexpand(True)
            widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
            grid.attach(widget, 1, row_index, 1, 1)
            return widget

        self.name = field(0, "Name", Gtk.Entry(placeholder_text="Untitled"))
        self.width = field(1, "Width", Gtk.SpinButton.new_with_range(0.01, 1000, 1))
        self.height = field(2, "Height", Gtk.SpinButton.new_with_range(0.01, 1000, 1))
        for spin in (self.width, self.height):
            spin.set_digits(2)
            spin.set_numeric(True)
        self.units = field(3, "Units", Gtk.DropDown.new_from_strings(list(new_design.UNITS)))
        self.units.set_selected(list(new_design.UNITS).index(unit))
        self.orientation = field(4, "Orientation", Gtk.DropDown.new_from_strings(["Portrait", "Landscape"]))
        self.mat_keys = list(graphtec.MAT_OPTIONS)
        self.mat = field(5, "Mat", Gtk.DropDown.new_from_strings(list(graphtec.MAT_OPTIONS.values())))
        self.registration = Gtk.CheckButton(label="Registration marks")
        grid.attach(self.registration, 0, 6, 2, 1)
        self.problem = Gtk.Label(xalign=0, wrap=True, max_width_chars=28, css_classes=["dim-label", "caption"])
        right.append(self.problem)
        right.append(Gtk.Box(vexpand=True))
        self.summary = Gtk.Label(xalign=0, wrap=True, max_width_chars=28, css_classes=["dim-label", "caption"])
        right.append(self.summary)
        # Scrolls in a short window or at a large text size. Extra width goes to the presets.
        settings = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_width=True, child=right)
        settings.set_hexpand(False)
        row.append(settings)

        body.append(Gtk.Separator())
        footer = Gtk.Box(spacing=8, halign=Gtk.Align.END, margin_start=12, margin_end=12, margin_top=8,
                         margin_bottom=8)
        self.cancel_button = Gtk.Button(label="Cancel")
        self.cancel_button.connect("clicked", lambda *_: self.close())
        self.create_button = Gtk.Button(label="Create", css_classes=["suggested-action"])
        self.create_button.connect("clicked", lambda *_: self.create())
        footer.append(self.cancel_button)
        footer.append(self.create_button)
        body.append(footer)
        self.set_default_widget(self.create_button)
        protect_settings_wheel(right)

        self.name.connect("changed", lambda *_: self._edited())
        self.width.connect("value-changed", lambda *_: self._edited())
        self.height.connect("value-changed", lambda *_: self._edited())
        self.units.connect("notify::selected", lambda *_: self._unit_changed())
        self.orientation.connect("notify::selected", lambda *_: self._orientation_changed())
        self.mat.connect("notify::selected", lambda *_: self._edited())
        self.registration.connect("toggled", lambda *_: self._edited())

        first = new_design.first_preset(self.groups)
        if mat in graphtec.MAT_OPTIONS and first.group != new_design.RECENT:
            first = replace(first, mat=mat)   # keep the open design's mat
        self.select(first.key)
        self._show(new_design.Details.of(first, unit))

    # Cards -------------------------------------------------------------------------------------
    def select(self, key):
        """Select the card with this preset key, switching to its group."""
        card = self.cards.get(key)
        if card is None:
            return False
        child = card.get_parent()
        flow = child.get_parent()
        group = next(name for name, box in self.boxes.items() if box is flow)
        self.tabs.set_current_page(list(self.boxes).index(group))
        flow.select_child(child)
        child.grab_focus()
        return True

    def current_group(self):
        return list(self.boxes)[self.tabs.get_current_page()]

    def current_preset(self):
        selected = self.boxes[self.current_group()].get_selected_children()
        return selected[0].get_child().preset if selected else None

    def unit(self):
        return list(new_design.UNITS)[self.units.get_selected()]

    def _group_changed(self, _notebook, _page, index):
        flow = list(self.boxes.values())[index]
        selected = flow.get_selected_children()
        if selected:
            self._show(new_design.Details.of(selected[0].get_child().preset, self.unit()))
        else:
            first = flow.get_child_at_index(0)
            if first is not None:
                flow.select_child(first)

    def _picked(self, flow):
        selected = flow.get_selected_children()
        if selected and flow is self.boxes.get(self.current_group(), flow):
            self._show(new_design.Details.of(selected[0].get_child().preset, self.unit()))

    # Details -----------------------------------------------------------------------------------
    def _show(self, details):
        self._loading = True
        try:
            self.details = details
            self.name.set_text(details.name)
            self.width.set_value(details.width)
            self.height.set_value(details.height)
            self.units.set_selected(list(new_design.UNITS).index(details.unit))
            self.orientation.set_selected(0 if details.portrait else 1)
            self.mat.set_selected(self.mat_keys.index(details.mat))
            self.registration.set_active(details.registration)
        finally:
            self._loading = False
        self._refresh()

    def _exact(self, spin, held):
        """The box's value, or the exact `held` one while the box shows it rounded to its
        digits: GTK sets the value to the 8.27 in on view when focus passes through the box,
        and A4's 8.2677 in must stay 210 mm (as in the Qt dialog)."""
        value = spin.get_value()
        return held if abs(value - held) <= 0.5 * 10 ** -spin.get_digits() + 1e-12 else value

    def _from_form(self):
        held = self.details
        width = self._exact(self.width, held.width) if held is not None else self.width.get_value()
        height = self._exact(self.height, held.height) if held is not None else self.height.get_value()
        return new_design.Details(self.name.get_text().strip(), width, height,
                                    self.unit(), self.orientation.get_selected() == 0,
                                    self.mat_keys[self.mat.get_selected()], self.registration.get_active(),
                                    self.details.layout if self.details is not None else "")

    def _edited(self):
        if self._loading:
            return
        details = self._from_form()
        portrait = details.width <= details.height
        self._loading = True
        self.orientation.set_selected(0 if portrait else 1)
        self._loading = False
        self.details = new_design.Details(details.name, details.width, details.height, details.unit, portrait,
                                            details.mat, details.registration, details.layout)
        self._refresh()

    def _unit_changed(self):
        if self._loading or self.details is None:
            return
        unit = self.unit()
        for card in self.cards.values():
            card.set_unit(unit)
        edited = replace(self._from_form(), unit=self.details.unit)   # the values on view, in the unit they were in
        self._show(edited.in_unit(unit))

    def _orientation_changed(self):
        if self._loading or self.details is None:
            return
        self._show(self._from_form().turned(self.orientation.get_selected() == 0))

    def _refresh(self):
        problem = self.details.problem() if self.details is not None else "Choose a preset."
        self.problem.set_label(problem or "")
        self.create_button.set_sensitive(problem is None)
        if self.details is not None:
            width, height = self.details.size_mm()
            marks = new_design.marks_text(self.details)
            self.summary.set_label(f"{new_design.size_text(width, height)} · "
                                   f"{graphtec.MAT_OPTIONS[self.details.mat]}{marks}")

    def project(self):
        """The design Create would make."""
        return new_design.project_for(self.details)

    def create(self):
        """Hide the dialog and pass on the page. on_create closes the dialog, or shows it
        again unchanged if replacing the open design is canceled."""
        if self.details is None or self.details.problem():
            return
        details = self.details
        self.set_visible(False)
        self.on_create(details)
