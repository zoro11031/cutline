"""Small native controls shared by the GTK workspaces."""

import math

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import config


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


def workspace_header(design, send, *, active):
    header = Adw.HeaderBar()
    header.set_title_widget(Adw.WindowTitle(title="Cutline"))
    # A compact segmented control, as the Craft apps switch modes.
    switch = Gtk.Box(spacing=0, css_classes=["linked", "scc-segmented"], valign=Gtk.Align.CENTER)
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


class ZoomLevel(Gtk.Label):
    """The zoom percentage. Setting it moves the zoom slider beside it, so the two agree."""

    def __init__(self, scale):
        super().__init__(label="100%", width_chars=5)
        self.scale = scale
        self.syncing = False

    def set_label(self, text):
        super().set_label(text)
        try:
            percent = float(text.rstrip("%"))
        except ValueError:
            return
        self.syncing = True
        self.scale.set_value(math.log10(max(ZOOM_RANGE[0], min(ZOOM_RANGE[1], percent))))
        self.syncing = False

    def percent(self):
        try:
            return max(1.0, float(self.get_label().rstrip("%")))
        except ValueError:
            return 100.0


ZOOM_RANGE = (10, 1000)   # the slider's range, in percent, on a log scale


def zoom_controls(zoom_by, fit, *, fit_button=None, center=None):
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
    scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, *(math.log10(v) for v in ZOOM_RANGE), 0.01)
    scale.set_draw_value(False)
    scale.set_size_request(110, -1)
    scale.update_property([Gtk.AccessibleProperty.LABEL], ["Zoom"])
    level = ZoomLevel(scale)
    scale.connect("value-changed", lambda widget: None if level.syncing else
                  zoom_by(10 ** widget.get_value() / level.percent()))
    for label, tip, action in (("−", "Zoom out", lambda: zoom_by(0.8)), (None, None, None),
                               ("+", "Zoom in", lambda: zoom_by(1.25))):
        if label is None:
            box.append(scale)
            continue
        widget = Gtk.Button(label=label, tooltip_text=tip, css_classes=["flat", "scc-zoom-step"])
        widget.connect("clicked", lambda _button, call=action: call())
        box.append(widget)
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
