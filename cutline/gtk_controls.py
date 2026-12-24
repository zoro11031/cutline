"""Small native controls shared by the GTK workspaces."""

import math

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import config, ui_tokens


def set_hex_source(cr, color, alpha=1.0):
    cr.set_source_rgba(*(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)), alpha)


def draw_check_badge(cr, x, y, radius, good, colorblind=False, ring=0.0):
    """A disc with a tick for a passed check or an exclamation mark for a failed one."""
    cr.save()
    cr.translate(x, y)
    cr.scale(radius, radius)
    cr.set_dash([])
    cr.new_path()
    if ring:
        cr.arc(0, 0, 1 + ring, 0, 2 * math.pi)
        cr.set_source_rgb(1, 1, 1)
        cr.fill()
    cr.arc(0, 0, 1, 0, 2 * math.pi)
    set_hex_source(cr, ui_tokens.check_color(good, colorblind))
    cr.fill()
    cr.set_source_rgb(1, 1, 1)
    cr.set_line_width(0.24)
    cr.set_line_cap(1)      # round
    cr.set_line_join(1)     # round
    if good:
        for point in ui_tokens.BADGE_TICK:
            cr.line_to(*point)
    else:
        for point in ui_tokens.BADGE_BANG:
            cr.line_to(*point)
        cr.move_to(*ui_tokens.BADGE_BANG_DOT)
        cr.close_path()
    cr.stroke()
    cr.restore()


class CheckResultRow(Adw.ActionRow):
    """The outcome of a check: a badge, a title and its details, tinted by the result."""

    TINTS = ("scc-check-good", "scc-check-bad", "scc-check-good-cvd", "scc-check-bad-cvd")

    def __init__(self, title):
        super().__init__(title=title)
        self.good, self.colorblind = None, False
        self.set_subtitle_lines(0)
        self.set_use_markup(False)  # errors may quote a file name or a "<"
        self.badge = Gtk.DrawingArea(content_width=24, content_height=24, valign=Gtk.Align.CENTER, visible=False)
        self.badge.set_draw_func(self.draw_badge)
        self.add_prefix(self.badge)

    def draw_badge(self, _area, cr, width, height):
        if self.good is not None:
            draw_check_badge(cr, width / 2, height / 2, min(width, height) / 2, self.good, self.colorblind)

    def show_result(self, good, title, detail=""):
        """`good` is True or False for a result, and None before there is one."""
        self.good = good
        self.set_title(title)
        self.set_subtitle(detail)
        self.badge.set_visible(good is not None)
        self.show_tint()

    def set_colorblind(self, enabled):
        self.colorblind = enabled
        self.show_tint()

    def show_tint(self):
        for name in self.TINTS:
            self.remove_css_class(name)
        if self.good is not None:
            self.add_css_class(self.TINTS[(not self.good) + 2 * bool(self.colorblind)])
        self.badge.queue_draw()


def workspace_header(design, send, *, active):
    header = Adw.HeaderBar()
    header.set_title_widget(Adw.WindowTitle(title="Cutline"))
    switch = Gtk.Box(spacing=4)
    buttons = []
    for name, callback in (("Design", design), ("Send", send)):
        # A toggle, so assistive technology hears which workspace is current.
        # Each workspace has its own header, so its state never changes:
        # a click switches workspace and the press is put back afterwards.
        current = name == active
        button = Gtk.ToggleButton(label=name, active=current)
        button.connect("clicked", callback)
        button.connect("clicked", lambda widget, keep=current: widget.set_active(keep))
        if current:
            button.add_css_class("suggested-action")
            button.update_property([Gtk.AccessibleProperty.DESCRIPTION], ["Current workspace"])
        switch.append(button)
        buttons.append(button)
    header.pack_end(switch)
    return header, *buttons


def workspace_tools(**properties):
    return Gtk.Box(spacing=8, **properties)


def zoom_controls(zoom_by, fit, *, fit_button=None, slider=None, center=None):
    """Zoom out, percentage, zoom in and Fit. Design adds its slider and a Center button."""
    box = Gtk.Box(spacing=4)
    level = Gtk.Label(label="100%", width_chars=5)
    for label, tip, action in (("−", "Zoom out", lambda: zoom_by(0.8)),
                               ("+", "Zoom in", lambda: zoom_by(1.25))):
        widget = Gtk.Button(label=label, tooltip_text=tip)
        widget.connect("clicked", lambda _button, call=action: call())
        box.append(widget)
    box.insert_child_after(level, box.get_first_child())
    if fit_button is None:
        fit_button = Gtk.Button(label="Fit", tooltip_text="Fit to view")
        fit_button.connect("clicked", lambda _button: fit())
    box.append(fit_button)
    if slider is not None:
        box.insert_child_after(slider, box.get_first_child())
        box.reorder_child_after(level, fit_button.get_prev_sibling())
    if center is not None:
        center_button = Gtk.Button(label="Center", tooltip_text="Center the page")
        center_button.connect("clicked", lambda _button: center())
        box.append(center_button)
        box.center_button = center_button
    return box, level


def protect_settings_wheel(widget):
    if isinstance(widget, (Gtk.SpinButton, Gtk.Scale, Gtk.DropDown, Adw.SpinRow, Adw.ComboRow)):
        controller = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        controller.set_propagation_limit(Gtk.PropagationLimit.SAME_NATIVE)
        controller.connect("scroll", _scroll_settings_pane)
        widget.add_controller(controller)
        return
    if isinstance(widget, Gtk.Expander) and not widget.get_expanded():
        protect_settings_wheel(widget.get_child())   # not a child widget until it opens
    child = widget.get_first_child()
    while child is not None:
        protect_settings_wheel(child)
        child = child.get_next_sibling()


def _scroll_settings_pane(controller, _dx, delta):
    # The nearest pane that actually scrolls: a section in Send's column is a
    # scrolled window that no longer scrolls on its own.
    pane = controller.get_widget().get_ancestor(Gtk.ScrolledWindow)
    while pane is not None and pane.get_policy()[1] == Gtk.PolicyType.NEVER:
        parent = pane.get_parent()
        pane = parent.get_ancestor(Gtk.ScrolledWindow) if parent is not None else None
    if pane is not None:
        adjustment = pane.get_vadjustment()
        step = adjustment.get_step_increment() if controller.get_unit() == Gdk.ScrollUnit.WHEEL else 1
        adjustment.set_value(adjustment.get_value() + delta * step)
    return True


def disclosure(parent, title="Advanced Options"):
    toggle = Gtk.Expander(label=title, hexpand=True)
    toggle.get_label_widget().add_css_class("heading")
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_top=10)
    toggle.set_child(body)
    parent.append(toggle)
    return body, toggle


# Whether each section is open, by (panel title, section title). It lasts until
# Cutline closes, so a new window starts with the sections as they were left.
SECTION_STATE = {}


class Section(Gtk.Expander):
    """A heading that folds the controls under it away."""

    def __init__(self, title, body, *, owner, css_classes=('heading',), **properties):
        super().__init__(label=title, child=body, hexpand=True,
                         expanded=SECTION_STATE.get((owner, title), True), **properties)
        self.get_label_widget().set_css_classes(css_classes)
        self.connect("notify::expanded", lambda *_: SECTION_STATE.update({(owner, title): self.get_expanded()}))


class PanelColumn(Gtk.Box):
    """A Design panel's column of controls. After section(), appended controls
    go in that section until end_section()."""

    def __init__(self, title, **properties):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, **properties)
        self.title = title
        self.current = None

    def section(self, title, **properties):
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=6)
        super().append(Section(title, body, owner=self.title, **properties))
        self.current = body

    def end_section(self):
        self.current = None

    def append(self, child):
        if self.current is None:
            super().append(child)
        else:
            self.current.append(child)


def save_file(parent, title, name, chosen):
    """Save a sheet or file: the dialog starts in the last folder saved to,
    else Downloads, and `chosen` gets the path the user picked."""
    dialog = Gtk.FileDialog(title=title, initial_name=name)
    dialog.set_initial_folder(Gio.File.new_for_path(str(config.save_folder())))

    def done(chooser, result):
        try:
            path = chooser.save_finish(result).get_path()
        except GLib.Error:
            return
        if path is not None:
            config.remember_save_folder(path)
            chosen(path)

    dialog.save(parent, None, done)


def menu_item(label, action, shortcut=None):
    """A menu entry that shows its keyboard shortcut, as Qt's menus do."""
    item = Gio.MenuItem.new(label, action)
    if shortcut:
        item.set_attribute_value("accel", GLib.Variant.new_string(shortcut.split("|")[0]))
    return item

def choose_inkscape_page(parent, path, count, opened, kind="Inkscape"):
    dialog = Adw.AlertDialog(heading=f"Choose {'an Inkscape' if kind == 'Inkscape' else 'a ' + kind} page",
                             body=f"{path.name} contains {count} pages.")
    selector = Gtk.SpinButton.new_with_range(1, count, 1)
    selector.update_property([Gtk.AccessibleProperty.LABEL], ["Page number"])
    selector.set_halign(Gtk.Align.CENTER)
    dialog.set_extra_child(selector)
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("open", "Open page")
    dialog.set_default_response("open")
    dialog.set_close_response("cancel")
    dialog.connect("response", lambda _, response: opened(selector.get_value_as_int())
                   if response == "open" else None)
    dialog.present(parent)
    selector.grab_focus()


def show_command_palette(parent, commands):
    """Searchable keyboard command palette (Ctrl+K) for Design and Send."""
    from . import command_palette

    dialog = Adw.Dialog(title="Command Palette", content_width=520, content_height=420)
    view = Adw.ToolbarView()
    view.add_top_bar(Adw.HeaderBar())
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                   margin_start=12, margin_end=12, margin_top=8, margin_bottom=12)
    search = Gtk.SearchEntry(placeholder_text="Type a command, panel, shape, or material…")
    search.update_property([Gtk.AccessibleProperty.LABEL], ["Search commands"])
    body.append(search)

    listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, css_classes=["boxed-list"])
    listbox.set_activate_on_single_click(True)
    listbox.update_property([Gtk.AccessibleProperty.LABEL], ["Matching commands"])
    empty = Gtk.Label(label="No matching commands.", margin_top=16, margin_bottom=16,
                      css_classes=["dim-label"])
    listbox.set_placeholder(empty)
    scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
    scroll.set_child(listbox)
    body.append(scroll)
    view.set_content(body)
    dialog.set_child(view)

    visible = []

    def populate(query=""):
        nonlocal visible
        visible = command_palette.filter_commands(query, commands)
        while (child := listbox.get_first_child()) is not None:
            listbox.remove(child)
        for cmd in visible:
            row = Gtk.Box(spacing=8, margin_start=10, margin_end=10, margin_top=7, margin_bottom=7)
            lbl = Gtk.Label(label=cmd.label, xalign=0, hexpand=True)
            row.append(lbl)
            meta = cmd.category + (f" · {cmd.shortcut}" if cmd.shortcut else "")
            row.append(Gtk.Label(label=meta, xalign=1, css_classes=["dim-label", "caption"]))
            list_row = Gtk.ListBoxRow(child=row)
            list_row._palette_cmd = cmd
            listbox.append(list_row)
        if visible:
            first = listbox.get_row_at_index(0)
            if first is not None:
                listbox.select_row(first)

    def run_row(row):
        cmd = getattr(row, "_palette_cmd", None)
        if cmd is None:
            return
        dialog.close()
        cmd.callback()

    def on_key(_ctrl, keyval, _keycode, _state):
        if keyval == Gdk.KEY_Escape:
            dialog.close()
            return True
        if keyval in (Gdk.KEY_Down, Gdk.KEY_Up) and visible:
            current = listbox.get_selected_row()
            idx = current.get_index() if current is not None else -1
            step = 1 if keyval == Gdk.KEY_Down else -1
            target = listbox.get_row_at_index((idx + step) % len(visible))
            if target is not None:
                listbox.select_row(target)
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            run_row(listbox.get_selected_row())
            return True
        return False

    search.connect("search-changed", lambda entry: populate(entry.get_text()))
    search.connect("activate", lambda _entry: run_row(listbox.get_selected_row()))
    listbox.connect("row-activated", lambda _box, row: run_row(row))
    key_ctrl = Gtk.EventControllerKey()
    key_ctrl.connect("key-pressed", on_key)
    search.add_controller(key_ctrl)

    populate("")
    dialog.present(parent)
    search.grab_focus()
    return dialog, search, listbox
