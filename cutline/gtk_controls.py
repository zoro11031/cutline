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


def lines_height(label, lines):
    """How tall `lines` lines of `label`'s text are, in pixels, in its current font."""
    return label.create_pango_layout("\n".join("X" * lines)).get_pixel_size()[1]


class NoticeText(Gtk.ScrolledWindow):
    """The text of the notice over the canvas: `label` wraps, shows at most `lines` lines,
    and scrolls inside the notice for the rest, so a long message never pushes the
    design off the window. Its scroll bar shows whenever there is more."""

    def __init__(self, label, lines):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER, vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                         propagate_natural_height=True, overlay_scrolling=False, hexpand=True,
                         css_classes=['scc-notice-text'])
        self.label, self.lines = label, lines
        label.set_wrap(True)
        self.set_child(label)
        self.set_max_content_height(self.most())

    def most(self):
        """The tallest the notice's text gets: `lines` lines."""
        return lines_height(self.label, self.lines)

    def show_text(self, text):
        self.label.set_text(text)
        self.fit()
        self.get_vadjustment().set_value(0)
        # A hidden notice takes the theme's font only once it shows: measure again then.
        GLib.idle_add(self.fit)

    def fit(self):
        if self.get_max_content_height() != self.most():
            self.set_max_content_height(self.most())
        return False


def workspace_header():
    """The window's one header. Send is a tab of Design's dock, so there is no switch here."""
    header = Adw.HeaderBar()
    header.set_title_widget(Adw.WindowTitle(title="Cutline"))
    return header


def workspace_tools(**properties):
    return Gtk.Box(spacing=8, **properties)


def wrapping_row(*children, spacing=6, fill=False):
    """Controls side by side, wrapping onto further lines where the pane is too narrow for
    them: the pane never widens for their labels. `fill` stretches each line across the row."""
    if hasattr(Adw, "WrapBox"):
        row = Adw.WrapBox(child_spacing=spacing, line_spacing=spacing)
        if fill:
            row.set_justify(Adw.JustifyMode.FILL)
    else:   # before libadwaita 1.7: one under another
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    for child in children:
        row.append(child)
    return row


def zoom_controls(zoom_by, fit, *, fit_button=None, slider=None, center=None):
    """The Craft apps' zoom strip: Fit and Center pills, then − slider + and the percentage."""
    box = Gtk.Box(spacing=4)
    if fit_button is None:
        fit_button = Gtk.Button(label="Fit", tooltip_text="Fit to view", css_classes=["scc-pill"])
        fit_button.connect("clicked", lambda _button: fit())
    box.append(fit_button)
    if center is not None:
        center_button = Gtk.Button(label="Center", tooltip_text="Center the page", css_classes=["scc-pill"])
        center_button.connect("clicked", lambda _button: center())
        box.append(center_button)
        box.center_button = center_button
    level = Gtk.Label(label="100%", width_chars=5)
    for label, tip, factor in (("−", "Zoom out", 0.8), ("+", "Zoom in", 1.25)):
        widget = Gtk.Button(label=label, tooltip_text=tip, css_classes=["flat", "scc-zoom-step"])
        widget.connect("clicked", lambda _button, factor=factor: zoom_by(factor))
        box.append(widget)
        if factor < 1 and slider is not None:
            box.append(slider)
    box.append(level)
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
    # Forward to the nearest vertically scrollable pane.
    pane = controller.get_widget().get_ancestor(Gtk.ScrolledWindow)
    while pane is not None and pane.get_policy()[1] == Gtk.PolicyType.NEVER:
        parent = pane.get_parent()
        pane = parent.get_ancestor(Gtk.ScrolledWindow) if parent is not None else None
    if pane is not None:
        adjustment = pane.get_vadjustment()
        step = adjustment.get_step_increment() if controller.get_unit() == Gdk.ScrollUnit.WHEEL else 1
        adjustment.set_value(adjustment.get_value() + delta * step)
    return True


# Whether each section is open, by (panel title, section title), for the session.
SECTION_STATE = {}


class Section(Gtk.Expander):
    """A collapsible section, as the Craft apps' panels have: a small triangle
    and a bold title over the body it opens and closes. The state is kept for
    the session in SECTION_STATE."""

    def __init__(self, title, *, owner=""):
        super().__init__(label=title, hexpand=True, css_classes=["scc-section"])
        self.key = (owner, title)
        self.title = title
        self.get_label_widget().add_css_class("heading")
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=6, margin_bottom=4)
        self.set_child(self.body)
        self.set_expanded(SECTION_STATE.get(self.key, True))
        self.connect("notify::expanded", lambda *_: SECTION_STATE.__setitem__(self.key, bool(self.get_expanded())))


class PanelColumn(Gtk.Box):
    """A panel's column of controls. section(title) starts a collapsible
    section that what is appended next goes in; end_section() returns to the
    column itself."""

    def __init__(self, owner="", **properties):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, **properties)
        self.owner = owner
        self.sections = {}
        self._current = None

    def section(self, title):
        section = Section(title, owner=self.owner)
        Gtk.Box.append(self, section)
        self.sections[title] = section
        self._current = section.body
        return section

    def end_section(self):
        self._current = None

    def append(self, child):
        Gtk.Box.append(self._current if self._current is not None else self, child)


class DockTabs(Gtk.Notebook):
    """One tab group of the dock: a strip of tabs over the pages it switches.
    The strip scrolls when the tabs do not fit, so the window never grows for them."""

    def __init__(self, name):
        super().__init__(scrollable=True, show_border=False, css_classes=["scc-dock-tabs"])
        self.update_property([Gtk.AccessibleProperty.LABEL], [name])
        self.keys, self.titles = [], {}

    def add(self, key, title, page, *, label=None):
        tab = Gtk.Label(label=label or title, tooltip_text=title)
        tab.update_property([Gtk.AccessibleProperty.LABEL], [title])
        self.keys.append(key)
        self.titles[key] = title
        return self.append_page(page, tab)

    def select(self, key):
        if key in self.keys:
            self.set_current_page(self.keys.index(key))

    def current_key(self):
        index = self.get_current_page()
        return self.keys[index] if 0 <= index < len(self.keys) else None

    def page(self, key):
        return self.get_nth_page(self.keys.index(key)) if key in self.keys else None

    def tab_text(self, key):
        return self.get_tab_label(self.page(key)).get_label()


def disclosure(parent, title="Advanced Options"):
    toggle = Gtk.Expander(label=title, hexpand=True)
    toggle.get_label_widget().add_css_class("heading")
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_top=10)
    toggle.set_child(body)
    parent.append(toggle)
    return body, toggle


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
    """Searchable keyboard command palette (Ctrl+Alt+K) for Design and Send."""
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
        while (child := listbox.get_row_at_index(0)) is not None:
            listbox.remove(child)
        for cmd in visible:
            row = Gtk.Box(spacing=8, margin_start=10, margin_end=10, margin_top=7, margin_bottom=7)
            lbl = Gtk.Label(label=cmd.label, xalign=0, hexpand=True, wrap=True)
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
                scroll.get_vadjustment().set_value(0)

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
                bounds = target.get_allocation()
                scroll.get_vadjustment().clamp_page(bounds.y, bounds.y + bounds.height)
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            run_row(listbox.get_selected_row())
            return True
        return False

    # SearchEntry delays search-changed; Enter must act on the text already visible.
    search.connect("changed", lambda entry: populate(entry.get_text()))
    search.connect("activate", lambda _entry: run_row(listbox.get_selected_row()))
    listbox.connect("row-activated", lambda _box, row: run_row(row))
    key_ctrl = Gtk.EventControllerKey()
    key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    key_ctrl.connect("key-pressed", on_key)
    search.add_controller(key_ctrl)

    populate("")
    dialog.present(parent)
    search.grab_focus()
    return dialog, search, listbox
