"""Cutline: a GTK4 / libadwaita front end.

Layout, Sheet, Materials and Send share one live preview.

The preview is not decoration.  A cut template is a set of coordinates that
have to agree with ink already on a sheet, and the fastest way to catch a
template that is subtly wrong is to look at it next to the marks it has to
line up with.  So the preview draws what the cutter will actually do: the
sheet, the registration marks at their real size, the exclusion zones around
them, and the flattened cut paths - the same points that go down the wire,
not an idealized redraw.

The Cut button follows the rule the printer driver settled on: it stays
insensitive until the job has been built and every check has passed for the
exact settings currently on screen.  Changing any control tears the result
down again, so the button can never be describing a different job from the one
in front of you.

The same module id has to serve as the GApplication id, the installed
.desktop basename and the installed icon name, or the window gets a generic
placeholder icon from the compositor.
"""

from __future__ import annotations

from dataclasses import asdict, replace
import io
import math
import pathlib
import threading
import time
import traceback
import zipfile
import cairo

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from . import (actions, appearance, bluetooth, bundle, config, confirmation, corner_test, debug_log, geometry, graphtec, job as job_mod, layout_presets, linux_usb, matrix_copy, nest_job, preset_files, presets, regmarks, sources,
               sheet as sheet_mod, starting_guide, template, testcut, toolpath, toolpath_preview, tooling, transport, twomf)  # noqa: E402

_log = debug_log.get_logger("gtk")
from . import calibration as machine_calibration  # noqa: E402
from . import open_designs  # noqa: E402
from . import send_sections  # noqa: E402
from . import ui_tokens  # noqa: E402
from . import gtk_release  # noqa: E402
from .design_tools import COMMAND_ICONS, zoom_percent  # noqa: E402
from .desktop_help import (BLADE_VALUE_TEXT, CALIBRATE, CONTROL_HELP, CUT_PROBLEMS, CUT_SETTINGS,  # noqa: E402
                           DIAL_IN, GLOSSARY_TITLE, MACHINE_CALIBRATION, OPEN_SHEET, QUIT_BUSY, REGISTRATION_PROBLEM,
                           TOOL_PATH_HELP, WEED_VISIBILITY_HELP, AFTER_CUTTING, GROUP_HELP, CONNECTION_HELP)
from .desktop_help import COLORBLIND_HELP, TEXT_SIZE_HELP, TEXT_SIZE_NAME  # noqa: E402
from .editor_canvas import DesignCanvas, draw_feed_arrow, draw_icon, draw_mat_ticks  # noqa: E402
from .gtk_controls import (CheckResultRow, choose_inkscape_page, disclosure, draw_check_badge, menu_item,  # noqa: E402
                           protect_settings_wheel, save_file, set_hex_source, wrapping_row)
from .holder_settings import HolderSettings, KerfState, for_holder  # noqa: E402
from . import kerf as kerf_mod  # noqa: E402
from .desktop_help import KERF_FROM_BLADE_TEXT, KERF_HELP, KERF_JOIN_LABELS, KERF_NAMES  # noqa: E402
from .desktop_help import SCAN_OFFSET_HELP, SCAN_OFFSET_NAMES, SCAN_OFFSET_NOT_SAVED  # noqa: E402
from .desktop_help import START_SHIFT_HELP, START_SHIFT_NAMES, START_SHIFT_NOT_SAVED  # noqa: E402

# The Kerf row's lowest value, shown as "Blade's kerf": no override for this tool holder.
KERF_FROM_BLADE = -0.05

APP_ID = "io.github.zoro11031.Cutline"
PREVIEW_MODES = ("Cut paths", "Print PDF", "Overlay")

_CUT_SETTINGS_CSS = """
@define-color cutline_accent __ACCENT__;
@define-color cutline_accent_fg __ACCENT_FG__;
@define-color cutline_dim_text mix(@window_fg_color, @window_bg_color, 0.3);
@define-color cutline_panel @window_bg_color;
@define-color cutline_header @headerbar_bg_color;
@define-color cutline_text @window_fg_color;
/* The Craft apps' compact chrome (appearance.METRICS): pill buttons, low controls. */
.scc-workspace button.text-button:not(.flat), .scc-design button.text-button:not(.flat),
.scc-workspace menubutton.scc-pill > button, .scc-design menubutton.scc-pill > button, button.scc-pill {
    border-radius: 999px;
    min-height: 22px;
    padding: 2px 12px;
}
.scc-workspace entry, .scc-design entry, .scc-workspace spinbutton, .scc-design spinbutton { min-height: 24px; }
.scc-zoom-step { min-width: 20px; min-height: 20px; padding: 0; }
/* One accent in the window, the same as Qt's: primary buttons, checks and
   sliders follow the workspace toggle. Variables for libadwaita 1.6 and
   later, named colors for older runtimes. */
:root {
    --accent-bg-color: __ACCENT__;
    --accent-fg-color: __ACCENT_FG__;
}
@define-color accent_bg_color @cutline_accent;
@define-color accent_fg_color @cutline_accent_fg;
.scc-tabs button { min-width: 0; padding: 6px 12px; }
.scc-cut-settings row > box.header { min-height: 36px; padding: 4px 12px; }
.scc-cut-settings spinbutton button { min-width: 18px; min-height: 28px; padding: 0 4px; }
.scc-cut-settings .holder-tabs { padding: 6px 8px; }
.scc-cut-settings .cut-toggles { padding: 6px 12px; }
.scc-workspace button:disabled {
    opacity: 1;
    filter: none;
    color: mix(@window_fg_color, @window_bg_color, 0.35);
    background: alpha(@window_fg_color, 0.08);
    box-shadow: none;
}
.scc-workspace headerbar button.toggle:checked,
.scc-design .scc-design-rail button.toggle:checked,
.scc-design .scc-design-rail button.flat:checked,
.scc-design .scc-panel-rail button.toggle:checked,
.scc-design .scc-panel-rail button.flat:checked,
.scc-design .scc-origin-cell.active {
    background-color: @cutline_accent;
    background-image: none;
    color: @cutline_accent_fg;
}
/* The selected tool: an outlined square in the accent, as in the Craft apps. */
.scc-design .scc-design-rail button.toggle:checked,
.scc-design .scc-design-rail button.flat:checked {
    background: transparent;
    box-shadow: inset 0 0 0 2px @cutline_accent;
    color: @cutline_accent;
}
.scc-design-commands {
    border: 0;
    border-bottom: 1px solid alpha(@window_fg_color, 0.14);
    border-radius: 0;
    background: mix(@window_bg_color, @view_bg_color, 0.35);
}
.scc-design-sidebar {
    border: 0;
    border-radius: 0;
    background: @window_bg_color;
}
/* The Craft apps' dock tabs: a strip on the header colour, the selected tab a
   lighter block with an accent line under it, the rest in dim text. */
notebook.scc-dock-tabs > header {
    background-color: @cutline_header;
    background-image: none;
    border: 0;
    border-bottom: 1px solid alpha(@window_fg_color, 0.14);
    padding: 0;
    box-shadow: none;
}
notebook.scc-dock-tabs > header > tabs { margin: 0; }
notebook.scc-dock-tabs > header > tabs > tab {
    min-height: 22px;
    min-width: 0;
    padding: 4px 9px;
    margin: 0;
    border-radius: 0;
    background-color: transparent;
    background-image: none;
    color: @cutline_dim_text;
    font-weight: 500;
    box-shadow: none;
}
notebook.scc-dock-tabs > header > tabs > tab:hover { background-color: alpha(@window_fg_color, 0.06); }
notebook.scc-dock-tabs > header > tabs > tab:checked {
    background-color: @cutline_panel;
    background-image: none;
    color: @cutline_text;
    font-weight: 700;
    box-shadow: inset 0 -2px @cutline_accent;
}
notebook.scc-dock-tabs > header > tabs > tab:focus-visible { outline: 1px solid @cutline_accent; outline-offset: -3px; }
notebook.scc-dock-tabs > header > tabs > arrow { min-width: 12px; color: @window_fg_color; }
notebook.scc-dock-tabs > stack { background-color: @cutline_panel; }
.scc-new-document flowboxchild {
    padding: 0;
    border-radius: 8px;
    border: 1px solid alpha(@window_fg_color, 0.18);
    background-color: alpha(@window_fg_color, 0.04);
}
.scc-new-document flowboxchild:selected {
    background-color: alpha(@cutline_accent, 0.12);
    border-color: @cutline_accent;
    box-shadow: inset 0 0 0 1px @cutline_accent;
}
.scc-new-document flowboxchild:focus-visible { outline: 1px solid @cutline_accent; outline-offset: 2px; }
.scc-section > title { padding: 3px 0; min-height: 22px; }
.scc-section > title > arrow { min-width: 10px; min-height: 10px; }
.scc-section > title:hover { background-color: alpha(@window_fg_color, 0.06); border-radius: 4px; }
.scc-design-rail, .scc-panel-rail {
    background: mix(@window_bg_color, @view_bg_color, 0.35);
}
.scc-design-options { border: 0; }
.scc-design-commands entry, .scc-design-commands spinbutton {
    min-height: 30px;
    padding: 0 6px;
}
.scc-design .scc-objects-list {
    background: @window_bg_color;
    border: 0;
    box-shadow: none;
}
.scc-design .scc-objects-list row {
    min-height: 32px;
    padding: 0;
    border-radius: 4px;
}
.scc-design .scc-objects-list row:selected,
.scc-design .boxed-list row:selected {
    background: alpha(@cutline_accent, 0.28);
    color: @view_fg_color;
}
.scc-design-rail button:focus-visible, .scc-panel-rail button:focus-visible,
.scc-design-commands button:focus-visible,
.scc-design-commands menubutton > button:focus-visible, .scc-design-sidebar button:focus-visible {
    outline: 2px solid @cutline_accent;
    outline-offset: -2px;
}
.scc-design-rail .scc-tool-flyout > button { min-width: 14px; padding: 0; }
.scc-transform-grid spinbutton { min-height: 30px; min-width: 0; }
.scc-transform-grid spinbutton > text { min-width: 56px; padding: 0 4px; }
.scc-transform-grid spinbutton > button { min-width: 18px; min-height: 26px; padding: 0 2px; }
.scc-origin-cell {
    min-width: 9px;
    min-height: 9px;
    padding: 0;
    margin: 5px;
    border-radius: 1px;
    background: alpha(@window_fg_color, 0.45);
}
.scc-object-visibility:checked, .scc-object-lock:checked { background: transparent; }
.scc-object-visibility, .scc-object-lock { padding: 2px 4px; min-height: 26px; min-width: 26px; }
.scc-object-lock { opacity: 0.34; }
.scc-object-lock:hover { opacity: 0.85; }
.scc-object-lock.locked { opacity: 1.0; color: @cutline_accent; }
.scc-notice {
    border: 0;
    border-bottom: 1px solid @cutline_accent;
    border-radius: 0;
    background: alpha(@cutline_accent, 0.12);
}
.scc-notice.scc-notice-warning {
    border-color: @error_color;
    background: alpha(@error_color, 0.12);
}
/* The notice's text is three lines high at most: a scroll bar short enough to fit beside them. */
.scc-notice-text scrollbar slider { min-height: 16px; }
.scc-notice-text scrollbar.vertical > range > trough { margin-top: 0; margin-bottom: 0; }
row.scc-check-good { background: alpha(__CHECK_GOOD__, 0.18); }
row.scc-check-bad { background: alpha(__CHECK_BAD__, 0.18); }
row.scc-check-good-cvd { background: alpha(__CHECK_GOOD_CVD__, 0.18); }
row.scc-check-bad-cvd { background: alpha(__CHECK_BAD_CVD__, 0.18); }
row.scc-check-good .title, row.scc-check-bad .title,
row.scc-check-good-cvd .title, row.scc-check-bad-cvd .title { font-weight: bold; }
row.scc-check-good .subtitle, row.scc-check-bad .subtitle,
row.scc-check-good-cvd .subtitle, row.scc-check-bad-cvd .subtitle { font-weight: normal; opacity: 1; }
.scc-send-steps {
    border-bottom: 1px solid alpha(currentColor, 0.14);
}
.scc-send-step {
    border-radius: 0;
    border: 0;
    border-bottom: 2px solid transparent;
    padding: 6px 8px;
    background: transparent;
}
.scc-send-step:hover {
    background: alpha(currentColor, 0.05);
}
.scc-send-step:checked {
    border-bottom: 2px solid @cutline_accent;
    background: alpha(@cutline_accent, 0.08);
}
.stage-list {
    border-top: 1px solid alpha(currentColor, 0.14);
    border-bottom: 1px solid alpha(currentColor, 0.14);
}
button.stage-row {
    background: transparent;
    border: 0;
    border-radius: 0;
    box-shadow: none;
    padding: 6px 8px;
    min-height: 30px;
    font-weight: normal;
}
button.stage-row.has-divider {
    border-top: 1px solid alpha(currentColor, 0.12);
}
button.stage-row:hover {
    background: alpha(currentColor, 0.06);
}
button.stage-row:focus-visible {
    outline: 2px solid @cutline_accent;
    outline-offset: -2px;
}
button.stage-toggle {
    background: transparent;
    border: 0;
    border-top: 1px solid alpha(currentColor, 0.12);
    border-radius: 0;
    box-shadow: none;
    padding: 5px 8px 5px 34px;
    min-height: 28px;
    color: alpha(currentColor, 0.65);
    font-weight: normal;
}
button.stage-toggle:hover {
    background: alpha(currentColor, 0.06);
    color: currentColor;
}
button.stage-toggle:focus-visible {
    outline: 2px solid @cutline_accent;
    outline-offset: -2px;
}
.stage-index {
    color: alpha(currentColor, 0.65);
    font-weight: 600;
}
.stage-passes {
    color: alpha(currentColor, 0.65);
}
"""


_theme_providers = {}


def _accent_css(dark):
    accent = ui_tokens.ACCENT_DARK if dark else ui_tokens.ACCENT_LIGHT
    return (_CUT_SETTINGS_CSS
            .replace("__ACCENT__", accent)
            .replace("__CHECK_GOOD__", ui_tokens.CHECK_GOOD[0])
            .replace("__CHECK_BAD__", ui_tokens.CHECK_BAD[0])
            .replace("__CHECK_GOOD_CVD__", ui_tokens.CHECK_GOOD[1])
            .replace("__CHECK_BAD_CVD__", ui_tokens.CHECK_BAD[1])
            .replace("__ACCENT_FG__", ui_tokens.ACCENT_FG))


def _install_cut_settings_css(display):
    key = id(display)
    manager = Adw.StyleManager.get_default()
    provider = _theme_providers.get(key)
    if provider is None:
        provider = Gtk.CssProvider()
        _theme_providers[key] = provider
        Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        manager.connect("notify::dark", lambda mgr, _p, p=provider: p.load_from_data(_accent_css(mgr.get_dark()).encode()))
    provider.load_from_data(_accent_css(manager.get_dark()).encode())


_THEME_PROVIDER = {}


def _theme_css(d, scale=1.0):
    """A Craft theme (appearance.THEME_COLORS) as Adwaita colours, with the Craft
    apps' compact text times the text size's factor. Adwaita 1.6 and later read
    CSS variables; earlier releases read the named colours."""
    colors = {
        "window-bg-color": d["panel"], "window-fg-color": d["text"],
        "view-bg-color": d["ground"], "view-fg-color": d["text"],
        "headerbar-bg-color": d["header"], "headerbar-fg-color": d["text"],
        "headerbar-backdrop-color": d["panel"],
        "sidebar-bg-color": d["panel"], "sidebar-fg-color": d["text"],
        "popover-bg-color": d["raised"], "popover-fg-color": d["text"],
        "dialog-bg-color": d["panel"], "dialog-fg-color": d["text"],
        "accent-bg-color": d["accent"], "accent-fg-color": d["accent_text"], "accent-color": d["accent_link"],
    }
    if (Adw.get_major_version(), Adw.get_minor_version()) >= (1, 6):
        body = ":root {\n" + "".join(f"    --{name}: {value};\n" for name, value in colors.items()) + "}\n"
    else:
        body = "".join(f"@define-color {name.replace('-', '_')} {value};\n" for name, value in colors.items())
    # Adwaita rings an unticked box in 15% of the text colour, about 1.5:1 on
    # the panel: give it an edge that reaches 3:1. Popover menus draw their own
    # checks and keep them.
    edges = ("checkbutton > check:not(:checked):not(:indeterminate), "
             "checkbutton > radio:not(:checked):not(:indeterminate) "
             f"{{ box-shadow: inset 0 0 0 2px {d['control_edge']}; }}\n")
    # Adwaita sizes its titles, headings and captions in percent of this, so they scale with it.
    text = (f"window {{ font-size: {round(appearance.METRICS['text_pt'] * scale, 2)}pt; }}\n"
            # Adwaita dims secondary text by opacity, under 4.5:1 on these panels: use the theme's dim text.
            f".dim-label {{ opacity: 1; color: {d['dim_text']}; }}\n")
    return (body + edges + text + f"@define-color cutline_accent {d['accent']};\n"
            f"@define-color cutline_accent_fg {d['accent_text']};\n"
            f"@define-color cutline_dim_text {d['dim_text']};\n"
            f"@define-color cutline_panel {d['panel']};\n"
            f"@define-color cutline_header {d['header']};\n"
            f"@define-color cutline_text {d['text']};\n")


def apply_theme(name, display=None, text_size=appearance.DEFAULT_TEXT_SIZE):
    """Dark, Light or System for the whole app. Dark and Light force Adwaita's
    dark or light scheme and recolour it with the Craft theme's tokens; System
    follows the desktop's preference with Adwaita's own colours. The text size
    scales the type, the theme's compact size or the desktop's own, by its factor."""
    schemes = {"Dark": Adw.ColorScheme.FORCE_DARK, "Light": Adw.ColorScheme.FORCE_LIGHT}
    Adw.StyleManager.get_default().set_color_scheme(schemes.get(name, Adw.ColorScheme.DEFAULT))
    display = display or Gdk.Display.get_default()
    if display is None:
        return
    provider = _THEME_PROVIDER.get(display)
    if provider is None:
        provider = _THEME_PROVIDER[display] = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
    tokens = appearance.THEME_COLORS.get(name)
    scale = appearance.text_scale(text_size)
    if tokens:
        css = _theme_css(tokens, scale)
    elif scale != 1:
        # A percentage on the top-level window is of the desktop's font, and follows it when it changes.
        css = f"/* Adwaita's own colours */\nwindow {{ font-size: {round(scale * 100, 2)}%; }}\n"
    else:
        css = "/* Adwaita's own colours */\n"
    provider.load_from_data(css.encode())


# Design's display units, by the labels its View › Units menu uses.
UNIT_CHOICES = (("mm", "Millimeters (mm)"), ("in", "Inches (in)"))


class StatusIcon(Gtk.DrawingArea):
    """The Send summary's state, drawn with Cutline's icons: checked, a problem, or a file to open."""

    ICONS = {'ok': 'status_ok', 'problem': 'status_problem', 'open': 'status_open'}

    def __init__(self, state='ok'):
        super().__init__(content_width=16, content_height=16, valign=Gtk.Align.CENTER)
        self.state = state
        self.on_state = None   # called after the state is set
        self.set_draw_func(self._draw)

    def set_state(self, state):
        self.state = state
        self.queue_draw()
        if self.on_state is not None:
            self.on_state()

    def _draw(self, _area, cr, width, height):
        color = self.get_color()
        cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
        cr.translate((width - 16) / 2, (height - 16) / 2)
        cr.scale(16 / 24, 16 / 24)
        draw_icon(cr, COMMAND_ICONS[self.ICONS[self.state]])


def cut_refusal(current, confirmed, sending):
    """Recheck the job at confirmation, including changes while a dialog is open."""
    if sending:
        return send_sections.BUSY
    if confirmed is None or current is not confirmed:
        return 'The job changed. Check and confirm the current job again.'
    if confirmed.blocked:
        return 'The job does not check out.'
    return ''


def sheet_request_current(current, returned):
    return current is not None and returned is current


def design_review_pending(window):
    """Why Design must be reviewed before Send's job is cut, or "": it has unsent edits, or shows another design."""
    return open_designs.pending_reason(getattr(window, "design", None), getattr(window, "reviewed_design", None),
                                       getattr(window, "reviewed_document", None))


def sheet_refusal(window):
    """Why Design or Printed Sheet must be reviewed before sending, or ""."""
    if reason := design_review_pending(window):
        return reason
    pdf_state = getattr(window, "pdf_check_state", sheet_mod.RegistrationDecision.NONE)
    if getattr(window, "pdf_bundle", None) and not getattr(window, "bundle_checked", False):
        return send_sections.bundle_refusal(row_error=False, has_artwork=True, check_state=pdf_state)
    job = getattr(window, "job", None)
    if job and job.registration_steps() and getattr(window, "pdf_path", None) is not None:
        allowed, pdf_reason = sheet_mod.RegistrationDecision.evaluate(
            pdf_state, has_pdf=True, registration_on=True)
        if not allowed:
            return pdf_reason
    return ""


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------

def _combo(title, items, selected=0, subtitle=None):
    row = Adw.ComboRow(title=title)
    if subtitle:
        row.set_subtitle(subtitle)
    row.set_model(Gtk.StringList.new([str(i) for i in items]))
    row.set_selected(selected)
    return row


def _spin(title, lower, upper, value, step=1.0, digits=0, subtitle=None):
    row = Adw.SpinRow(
        title=title,
        adjustment=Gtk.Adjustment(lower=lower, upper=upper, value=value,
                                  step_increment=step,
                                  page_increment=step * 10))
    row.set_digits(digits)
    if subtitle:
        row.set_subtitle(subtitle)
    return row


def _switch(title, active, subtitle=None):
    row = Adw.SwitchRow(title=title, active=active)
    if subtitle:
        row.set_subtitle(subtitle)
    return row


def _special_value(row, value, text):
    def display(spin):
        if spin.get_value() == value:
            spin.set_text(text)
            return True
        return False

    def typed(spin):
        # GTK reads its box again when the focus leaves, and would take the word for 0: text
        # without a number changes nothing.
        spin.set_update_policy(Gtk.SpinButtonUpdatePolicy.ALWAYS if any(map(str.isdigit, spin.get_text()))
                               else Gtk.SpinButtonUpdatePolicy.IF_VALID)

    row.set_width_chars(max(row.get_width_chars(), len(text)))
    row.connect("changed", typed)
    row.connect("output", display)
    display(row)
    typed(row)
    return row


from . import cutters


class ControlPage(Gtk.ScrolledWindow):
    """Scrollable controls that fill their pane instead of a preferences clamp."""

    def __init__(self):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER,
                         vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                         hexpand=True, vexpand=True)
        self.controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        # 12 at the sides, as the dock's other panels have: the Send tab is a few hundred pixels wide.
        for side in ('top', 'bottom', 'start', 'end'):
            getattr(self.controls, 'set_margin_' + side)(16 if side in ('top', 'bottom') else 12)
        self.set_child(self.controls)

    def add(self, group):
        self.controls.append(group)


class SectionStack(Gtk.Box):
    """Send's settings as a segmented 3-step inspector (Layout | Printed Sheet | Cut Job)
    with live 1-line summaries always visible in the top step strip."""

    visible_child_name = GObject.Property(type=str, default="", nick="visible-child-name")

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0, hexpand=True, vexpand=True)
        self.step_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, homogeneous=True,
                                css_classes=["scc-send-steps"])
        self.append(self.step_bar)
        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.NONE, hexpand=True, vexpand=True)
        self.append(self.pages)
        self.sections = {}
        self._page_widgets = {}
        self._first_tab = None

    def add_titled(self, page, name, title):
        page.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        page.set_vexpand(True)
        self.pages.add_named(page, name)
        tab = Gtk.ToggleButton(hexpand=True, css_classes=["flat", "scc-send-step"])
        tab.update_property([Gtk.AccessibleProperty.LABEL], [title])
        if self._first_tab is None:
            self._first_tab = tab
        else:
            tab.set_group(self._first_tab)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        heading = Gtk.Label(label=title, xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=["heading"])
        summary = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=["caption", "dim-label"])
        inner.append(heading)
        inner.append(summary)
        tab.set_child(inner)
        tab.heading, tab.summary = heading, summary
        tab.connect("toggled", self._on_tab_toggled, name)
        self.step_bar.append(tab)
        self.sections[name] = tab
        self._page_widgets[name] = page
        if not self.visible_child_name:
            self.set_visible_child_name(name)

    def _on_tab_toggled(self, tab, name):
        if tab.get_active() and self.visible_child_name != name:
            self.pages.set_visible_child_name(name)
            self.visible_child_name = name

    def set_step_bar_visible(self, visible):
        self.step_bar.set_visible(visible)

    def is_expanded(self, name):
        return self.visible_child_name == name

    def set_summary(self, name, text, attention=False):
        tab = self.sections.get(name)
        if tab is None:
            return
        summary = tab.summary
        summary.set_label(text)
        tab.set_tooltip_text(f"{tab.heading.get_label()}: {text}" if text else tab.heading.get_label())
        for css, wanted in (("warning", attention), ("dim-label", not attention)):
            (summary.add_css_class if wanted else summary.remove_css_class)(css)

    def get_visible_child_name(self):
        return self.visible_child_name

    def get_child_by_name(self, name):
        return self._page_widgets.get(name)

    def get_visible_child(self):
        return self._page_widgets.get(self.visible_child_name)

    def set_visible_child_name(self, name):
        if name not in self.sections or not self._page_widgets[name].get_visible():
            return
        self.pages.set_visible_child_name(name)
        self.visible_child_name = name
        if not self.sections[name].get_active():
            self.sections[name].set_active(True)

    def scroll_to(self, widget, margin=0):
        page = self.get_visible_child()
        if page is None:
            return GLib.SOURCE_REMOVE
        placed, bounds = widget.compute_bounds(page.controls)
        if placed:
            page.get_vadjustment().set_value(max(0, bounds.get_y() - margin))
        return GLib.SOURCE_REMOVE


# --------------------------------------------------------------------------
# the preview
# --------------------------------------------------------------------------

class Preview(Gtk.DrawingArea):
    """Draws the sheet, the marks, their exclusion zones and the cut paths."""

    __gsignals__ = {"pdf-changed": (GObject.SignalFlags.RUN_LAST, None, ()),
                    "zoom-changed": (GObject.SignalFlags.RUN_LAST, None, (int,)),
                    "toolpath-changed": (GObject.SignalFlags.RUN_LAST, None, ())}

    def __init__(self):
        super().__init__()
        self.mode = "Overlay"
        self.job = None
        # The Tool Path view: the checked stream as moves, and how far playback has got.
        self.toolpath_view = False
        self.toolpath = None
        self.toolpath_key = None
        self.toolpath_color = "order"
        self.toolpath_hidden = set()      # keys of the legend rows switched off
        self.legend_hits = []             # (left, top, right, bottom, key) of the legend rows as last drawn, for clicks
        self.pan_from_key = False
        self.toolpath_strokes = ()
        self.toolpath_rows = ()
        self.playback = toolpath_preview.Playback()
        self.trial = None
        self.test_placement = None
        self.test_spots = ()
        self.test_grid = {}
        self.active_spot_rect = None
        self.on_spot_clicked = None
        self.zoom = 1.0
        self.pan = self.pan_start = (0, 0)
        self.sheet = None          # a sheet.SheetReport, when a PDF is loaded
        self.pdf_surface = None
        self.pdf_size_mm = None
        self.colorblind = False
        self.set_draw_func(self._draw)
        self.set_content_width(280)
        self.set_content_height(300)
        self.set_hexpand(True)
        self.set_vexpand(True)
        pan = Gtk.GestureDrag(button=1)
        pan.connect("drag-begin", self.begin_pan)
        pan.connect("drag-update", self.pan_preview)
        self.add_controller(pan)
        click = Gtk.GestureClick(button=1)
        click.connect("pressed", self.on_preview_clicked)
        self.add_controller(click)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self.scroll_zoom)
        self.add_controller(scroll)
        # Set by lie_over: the design canvas this preview covers, and what it draws of that canvas.
        self.canvas = None
        self.backdrop = None     # draws the canvas's mat and page under the sheet; returns whether it drew a mat
        self.rulers = None       # draws the canvas's rulers over this view; returns the width of their band
        self.pointer = None
        pointer = Gtk.EventControllerMotion()
        pointer.connect("motion", lambda _motion, x, y: setattr(self, "pointer", (x, y)))
        pointer.connect("leave", lambda *_: setattr(self, "pointer", None))
        self.add_controller(pointer)

    def lie_over(self, canvas, *, backdrop=None, rulers=None):
        """Cover a design canvas without the page moving: this view takes the canvas's camera
        (its zoom and pan), gives the canvas whatever is zoomed or panned here, and draws the same
        pasteboard, mat and rulers. The canvas redraws this view whenever it redraws."""
        self.canvas, self.backdrop, self.rulers = canvas, backdrop, rulers
        self.set_content_width(0)
        self.set_content_height(0)
        self.set_focusable(True)   # so the canvas under it, whose keys edit the design, need not have focus
        canvas.followers.append(self)

    def camera(self, width, height, sheet_width, sheet_height):
        """(x, y, scale): where the sheet's top-left corner is drawn, and pixels per millimetre.
        Over a canvas, the canvas's own: the same millimetre at the same pixel as the design's page."""
        if self.canvas is not None:
            return self.canvas.viewport(width, height)
        _, _, scale = self.viewport(width, height, sheet_width, sheet_height)
        scale = max(0.01, scale * self.zoom)
        return ((width - sheet_width * scale) / 2 + self.pan[0],
                (height - sheet_height * scale) / 2 + self.pan[1], scale)

    def to_sheet_mm(self, px, py):
        sheet_w, sheet_h = self.page_size()
        dx, dy, scale = self.camera(self.get_width(), self.get_height(), sheet_w, sheet_h)
        return (px - dx) / scale, (py - dy) / scale

    @property
    def toolpath_travel(self):
        return "travel" not in self.toolpath_hidden

    def legend_key_at(self, x, y):
        """The key of the legend row at a point of the widget, if the row can be switched."""
        return next((key for left, top, right, bottom, key in self.legend_hits
                     if key and left <= x <= right and top <= y <= bottom), None)

    def toggle_toolpath_key(self, key):
        """Hide a legend row's strokes, or show them again."""
        self.toolpath_hidden ^= {key}
        self.queue_draw()
        self.emit("toolpath-changed")

    def on_preview_clicked(self, gesture, n_press, x, y):
        key = self.legend_key_at(x, y)
        if key:
            self.toggle_toolpath_key(key)
            return
        if self.test_placement and hasattr(self, "on_spot_clicked") and self.on_spot_clicked:
            sx, sy = self.to_sheet_mm(x, y)
            self.on_spot_clicked(sx, sy)

    def set_job(self, job):
        before = self.page_size()
        self.job = job
        self.load_toolpath()
        if self.page_size() != before:
            self.fit()
        self.queue_draw()

    def load_toolpath(self):
        """Read the job's stream when the Tool Path view is on. A rebuild that
        sends the same bytes keeps playback where it was."""
        job = self.job if self.toolpath_view else None
        key = (job.stream, job.marks.origin_mm, job.registration) if job else None
        if key != self.toolpath_key:
            self.toolpath_key = key
            self.toolpath = toolpath_preview.from_job(job) if job else None
            # Another job's passes and tools are not this one's: its paths all start shown. Travel keeps its setting.
            self.toolpath_hidden &= {"travel"}
            self.style_toolpath()
            self.playback.load(self.toolpath.total_mm if self.toolpath else 0.0)
            self.emit("toolpath-changed")

    def style_toolpath(self):
        """Strokes and legend for the color mode, built once and not on every frame."""
        path = self.toolpath
        self.toolpath_strokes = path.strokes(self.toolpath_color) if path else ()
        self.toolpath_rows = path.legend(self.toolpath_color) if path else ()

    def set_toolpath_view(self, on):
        self.toolpath_view = bool(on)
        self.load_toolpath()
        self.queue_draw()
        self.emit("toolpath-changed")

    def set_toolpath_style(self, color_by, travel):
        # Another color mode has other paths: they all start shown. Travel keeps its setting.
        kept = self.toolpath_hidden - {"travel"} if color_by == self.toolpath_color else set()
        self.toolpath_color, self.toolpath_hidden = color_by, kept | (set() if travel else {"travel"})
        self.style_toolpath()
        self.queue_draw()

    def toolpath_shown(self):
        """Whether this draw is of the tool path: the view is on, and the test sheet does not have the preview."""
        return self.toolpath_view and self.toolpath is not None and not self.test_placement

    def toolpath_legend(self):
        """What the colors mean, and that a blocked job is blocked: (color, label, style, key) rows."""
        if not self.toolpath_shown():
            return ()
        # The cut colors say nothing of the checks, so the legend does.
        blocked = ((("#d95900" if self.colorblind else "#d93326", toolpath_preview.BLOCKED_LABEL, self.colorblind, None),)
                   if self.job.blocked else ())
        return blocked + self.toolpath_rows

    def toolpath_frame(self):
        """What this frame shows: (stroke index, its points so far) for each stroke begun."""
        return toolpath_preview.frame(self.toolpath_strokes, self.playback.position_mm, self.toolpath_hidden)

    def draw_toolpath(self, cr, pixel):
        """The simulated cut up to the playback position, and the tool at it."""
        def trace(points):
            cr.move_to(*points[0])
            for point in points[1:]:
                cr.line_to(*point)

        position = self.playback.position_mm
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_dash([])
        cr.set_source_rgb(*toolpath_preview.rgb(toolpath_preview.PENDING_COLOR))
        cr.set_line_width(pixel)
        for stroke in self.toolpath_strokes:
            if stroke.cut and stroke.key not in self.toolpath_hidden:
                trace(stroke.points)
        cr.stroke()
        for index, points in self.toolpath_frame():
            stroke = self.toolpath_strokes[index]
            cr.set_source_rgb(*toolpath_preview.rgb(stroke.color))
            cr.set_line_width((2.2 if stroke.cut else 1) * pixel)
            cr.set_dash([] if stroke.cut else [4 * pixel, 3 * pixel])
            trace(points)
            cr.stroke()
            if stroke.starts_cut:
                # Where the blade comes down: the seam of a closed cut.
                cr.arc(*stroke.points[0], 3 * pixel, 0, 2 * math.pi)
                cr.fill()
            elif stroke.key == "overcut":
                # The corner it is made at, ringed so it shows at any zoom.
                cr.set_line_width(1.5 * pixel)
                cr.new_sub_path()
                cr.arc(*stroke.points[0], toolpath_preview.OVERCUT_RING_PX * pixel, 0, 2 * math.pi)
                cr.stroke()
        cr.set_dash([])
        if position < self.toolpath.total_mm:
            (x, y), cutting = self.toolpath.tool(position)
            self.draw_tool_marker(cr, x, y, pixel, cutting)

    @staticmethod
    def draw_tool_marker(cr, x, y, pixel, cutting):
        """The tool at (x, y): a crosshair in a circle while the blade is down, a triangle pointing up while it is
        lifted. Shape as well as color, so it reads without color vision. The sheet and the legend draw the same one."""
        cr.set_dash([])
        cr.set_line_width(2 * pixel)
        if cutting:
            cr.arc(x, y, 6 * pixel, 0, 2 * math.pi)
            cr.set_source_rgba(1, 1, 1, 0.75)
            cr.fill_preserve()
            cr.set_source_rgb(*toolpath_preview.rgb(toolpath_preview.HEAD_COLOR))
            cr.move_to(x - 10 * pixel, y)
            cr.line_to(x + 10 * pixel, y)
            cr.move_to(x, y - 10 * pixel)
            cr.line_to(x, y + 10 * pixel)
            cr.stroke()
        else:
            cr.move_to(x, y - 11 * pixel)
            cr.line_to(x + 10 * pixel, y + 7 * pixel)
            cr.line_to(x - 10 * pixel, y + 7 * pixel)
            cr.close_path()
            cr.set_source_rgba(1, 1, 1, 0.75)
            cr.fill_preserve()
            cr.set_source_rgb(*toolpath_preview.rgb(toolpath_preview.LIFTED_HEAD_COLOR))
            cr.stroke()
            cr.arc(x, y, 1.5 * pixel, 0, 2 * math.pi)
            cr.fill()

    def draw_toolpath_legend(self, cr, height, band=0):
        """The key, at the bottom left: `band` pixels right of the edge, and below the top by as
        much, where rulers are drawn over this view."""
        rows = self.toolpath_legend()
        self.legend_hits = []
        if not rows:
            return
        dark = Adw.StyleManager.get_default().get_dark()
        cr.translate(band, 0)
        cr.select_font_face("Sans")
        cr.set_font_size(12)
        line = 18
        width = 62 + max(cr.text_extents(label).x_advance for _color, label, _style, _key in rows)
        # Bottom left: the tool starts from the top-left mark, which a legend there would hide.
        # A key taller than the view keeps its top rows, where the paths are.
        top = max(10 + band, height - 20 - line * len(rows))
        cr.rectangle(10, top, width, 10 + line * len(rows))
        cr.set_source_rgba(*((0.14, 0.15, 0.17) if dark else (0.97, 0.97, 0.98)), 0.88)
        cr.fill_preserve()
        cr.set_source_rgb(0.5, 0.5, 0.52)
        cr.set_line_width(1)
        cr.stroke()
        markers = (toolpath_preview.MARKER_DOWN, toolpath_preview.MARKER_UP)
        text = (0.9, 0.91, 0.93) if dark else (0.13, 0.15, 0.18)
        for number, (color, label, style, key) in enumerate(rows):
            middle = top + 5 + line * number + line / 2
            self.legend_hits.append((band + 10, middle - line / 2, band + 10 + width, middle + line / 2, key))
            if key:
                # Click to hide or show the row's strokes: an open eye while they show.
                cr.save()
                cr.set_source_rgb(*text)
                cr.translate(17, middle - 7)
                cr.scale(14 / 24, 14 / 24)
                draw_icon(cr, COMMAND_ICONS['visibility_off' if key in self.toolpath_hidden else 'visibility'])
                cr.restore()
            left, right = 36, 58
            if style in markers:
                # The marker itself, smaller, where a line's swatch would be.
                self.draw_tool_marker(cr, (left + right) / 2, middle + (0 if style == markers[0] else 1), 0.7,
                                      style == markers[0])
            else:
                if style == toolpath_preview.RAMP:
                    ramp = cairo.LinearGradient(left, middle, right, middle)
                    stops = toolpath_preview.ORDER_STOPS
                    for position, stop in enumerate(stops):
                        ramp.add_color_stop_rgb(position / (len(stops) - 1), *toolpath_preview.rgb(stop))
                    cr.set_source(ramp)
                else:
                    cr.set_source_rgb(*toolpath_preview.rgb(color))
                cr.set_line_width(1.5 if style is True else 3)
                cr.set_dash([4, 3] if style is True else [])
                cr.move_to(left, middle)
                cr.line_to(right, middle)
                cr.stroke()
                cr.set_dash([])
            cr.set_source_rgb(*text)
            cr.move_to(64, middle + 4)
            cr.show_text(label)

    def set_trial(self, trial, spots=(), placement=None, active_rect=None, *, grid=None):
        placement = trial.placement if trial else placement
        grid = grid or {}
        if ((trial, spots, placement, active_rect, grid)
                != (self.trial, self.test_spots, self.test_placement, self.active_spot_rect, self.test_grid)):
            previous = self.page_size()
            self.trial, self.test_spots, self.test_placement, self.active_spot_rect = trial, spots, placement, active_rect
            self.test_grid = grid
            if self.page_size() != previous:
                self.fit()
            self.queue_draw()

    def page_size(self):
        if self.test_placement:
            return self.test_placement.width, self.test_placement.height
        if self.job:
            return self.job.grid.sheet_w_mm, self.job.grid.sheet_h_mm
        return self.pdf_size_mm

    def actual_percent(self, *_args):
        """100% is actual size: the preview draws in millimeters at 96 px per inch. Over a
        canvas, the canvas's zoom, as the window's zoom readout shows it."""
        if self.canvas is not None:
            _, _, scale = self.canvas.viewport(max(1, self.canvas.get_width()), max(1, self.canvas.get_height()))
            return zoom_percent(scale)
        size = self.page_size()
        if not size:
            return 100
        sheet_w, sheet_h = size
        width, height = max(64, self.get_width()), max(64, self.get_height())
        _, _, scale = self.camera(width, height, sheet_w, sheet_h)
        return zoom_percent(scale)

    def fit(self):
        """Fit the sheet in the view. Over a canvas the view is the canvas's: a new sheet keeps it,
        and the window's Fit Preview fits the canvas to the sheet."""
        if self.canvas is None:
            self.zoom = 1.0
            self.pan = (0, 0)
        self.emit("zoom-changed", self.actual_percent())
        self.queue_draw()

    def zoom_by(self, factor, anchor=None):
        if self.canvas is not None:
            self.canvas.zoom_by(factor, anchor)   # one view: the canvas zooms, and redraws this
        else:
            self.zoom = min(8.0, max(0.3, self.zoom * factor))
        self.emit("zoom-changed", self.actual_percent())
        self.queue_draw()

    def scroll_zoom(self, controller, _dx, dy):
        if not dy or not controller.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK:
            return False
        self.zoom_by(1.25 if dy < 0 else 0.8, self.pointer)
        return True

    def begin_pan(self, _gesture, x, y):
        self.pan_start = self.canvas.pan if self.canvas is not None else self.pan
        # A press on the key switches a row; dragging on from it does not move the sheet.
        self.pan_from_key = self.legend_key_at(x, y) is not None

    def pan_preview(self, _gesture, dx, dy):
        if self.pan_from_key:
            return
        pan = self.pan_start[0] + dx, self.pan_start[1] + dy
        if self.canvas is not None:
            # Panned here, panned there: the design is where the sheet was left.
            self.canvas.pan = pan
            self.canvas.queue_draw()
        else:
            self.pan = pan
        self.queue_draw()

    def set_sheet(self, report):
        self.sheet = report
        self.queue_draw()

    def set_pdf(self, png=None, width_mm=None, height_mm=None):
        before = self.page_size()
        had_pdf = self.pdf_surface is not None
        self.pdf_surface = (cairo.ImageSurface.create_from_png(io.BytesIO(png))
                            if png is not None else None)
        self.pdf_size_mm = (width_mm, height_mm) if png is not None else None
        if had_pdf != (self.pdf_surface is not None):
            self.emit("pdf-changed")
        if self.page_size() != before:
            self.fit()
        self.queue_draw()

    def set_mode(self, mode):
        self.mode = mode
        self.queue_draw()

    def set_colorblind(self, enabled):
        self.colorblind = bool(enabled)
        self.queue_draw()

    @staticmethod
    def viewport(width, height, sheet_width, sheet_height):
        scale = min((width - 32) / sheet_width, (height - 32) / sheet_height)
        return (width - sheet_width * scale) / 2, (height - sheet_height * scale) / 2, scale

    def apply_camera(self, cr, width, height, sheet_width, sheet_height):
        x, y, scale = self.camera(width, height, sheet_width, sheet_height)
        cr.translate(x, y)
        cr.scale(scale, scale)
        return scale

    def paper(self, cr, width, height, scale, border):
        """The blank sheet and its feed arrow. Over a canvas the canvas draws it, on its mat when
        it shows one; the mat has the feed arrow, so only a sheet without one gets its own."""
        if self.backdrop is not None:
            if not self.backdrop(cr, width, height, scale):
                self.draw_orientation(cr, width, scale)
            return
        cr.set_source_rgb(1, 1, 1)
        cr.rectangle(0, 0, width, height)
        cr.fill_preserve()
        cr.set_line_width(1 / scale)
        cr.set_source_rgb(*border)
        cr.stroke()
        self.draw_orientation(cr, width, scale)

    def draw_trial(self, cr, width, height):
        sheet_w, sheet_h = self.page_size()
        scale = self.apply_camera(cr, width, height, sheet_w, sheet_h)
        self.paper(cr, sheet_w, sheet_h, scale, (0.55, 0.62, 0.68))
        marks = self.test_placement.marks
        if marks:
            DesignCanvas.draw_marks(cr, marks, scale)
        active = self.trial.sheet.cells[0] if self.trial else None
        active_rect = active.rect if active else self.active_spot_rect
        cr.set_line_width(0.45)
        cr.select_font_face("Sans")
        cr.set_font_size(min(6, max(4, 11 / scale)))
        for number, box in self.test_grid.items():
            if box == active_rect:
                continue
            cr.rectangle(box.x, box.y, box.w, box.h)
            cr.set_source_rgb(0.71, 0.76, 0.8)
            cr.stroke()
            cr.move_to(box.x + 1, box.y + 6)
            cr.set_source_rgb(0.31, 0.38, 0.43)
            cr.show_text(str(number))
        if active_rect:
            sample = active_rect
            cr.rectangle(sample.x, sample.y, sample.w, sample.h)
            cr.set_source_rgba(0.18, 0.56, 0.69, 0.20)
            cr.fill_preserve()
            cr.set_source_rgb(0, 0, 0)
            cr.set_line_width(0.75)
            cr.stroke()
            cr.set_source_rgb(1, 1, 1)
            cr.set_line_width(0.45)
            cr.set_dash([1.0, 1.0])
            cr.rectangle(sample.x + 0.35, sample.y + 0.35, sample.w - 0.7, sample.h - 0.7)
            cr.stroke()
            cr.set_dash([])
            active_num = (active.index + 1) if active else None
            if active_num is None or all(spot.number != active_num for spot in self.test_spots):
                cr.move_to(sample.x + 1, sample.y + 6)
                cr.set_source_rgb(0.07, 0.22, 0.30)
                cr.show_text(str(active_num) if active_num else "")
        for spot in self.test_spots:
            box = spot.rect
            color = (0.60, 0.30, 0.07) if spot.uncertain else (0.09, 0.39, 0.34)
            cr.rectangle(box.x, box.y, box.w, box.h)
            cr.set_source_rgba(*color, 0.12)
            cr.fill_preserve()
            cr.set_source_rgb(*color)
            cr.stroke()
            cr.move_to(box.x + 1, box.y + 6)
            cr.show_text(f"{spot.number}: {spot.passes}{'?' if spot.uncertain else ''}")
        if self.trial:
            cr.set_source_rgb(0.05, 0.24, 0.39)
            cr.set_line_width(0.6)
            for path in self.trial.sheet.paths:
                cr.move_to(*path.points[0])
                for point in path.points[1:]:
                    cr.line_to(*point)
                if path.closed:
                    cr.close_path()
                cr.stroke()

    @staticmethod
    def draw_orientation(cr, width, scale):
        dark = Adw.StyleManager.get_default().get_dark()
        color = (0.83, 0.87, 0.91) if dark else (0.32, 0.37, 0.41)
        draw_feed_arrow(cr, width, color, min(1, 1.2 / scale))

    def _draw(self, _area, cr, width, height):
        cr.save()
        self.draw_sheet(cr, width, height)
        cr.restore()
        # In window pixels, over the sheet at any zoom: the rulers of a canvas this view lies over,
        # and the key, clear of them.
        cr.save()
        band = self.rulers(cr, width, height) if self.rulers is not None else 0
        cr.restore()
        self.draw_toolpath_legend(cr, height, band or 0)

    def draw_sheet(self, cr, width, height):
        dark = Adw.StyleManager.get_default().get_dark()
        cr.set_source_rgb(*appearance.rgb(appearance.canvas_colors(dark)["pasteboard"]))
        cr.paint()
        if self.test_placement:
            self.draw_trial(cr, width, height)
            return

        pdf = self.pdf_surface if self.mode != "Cut paths" or self.job is None else None
        pdf_size = self.pdf_size_mm if pdf is not None else None
        # The Tool Path view is of the job, so it shows the job over a printed sheet too.
        j = self.job if self.toolpath_view or self.mode != "Print PDF" or pdf is None else None
        if j is None and pdf_size is None:
            cr.set_source_rgb(0.5, 0.5, 0.52)
            cr.select_font_face("Sans")
            cr.set_font_size(13)
            msg = "Choose a layout to see the template"
            extents = cr.text_extents(msg)
            cr.move_to((width - extents.width) / 2, height / 2)
            cr.show_text(msg)
            return

        W, H = (j.grid.sheet_w_mm, j.grid.sheet_h_mm) if j else pdf_size
        canvas_w, canvas_h = (max(W, pdf_size[0]), max(H, pdf_size[1])) if pdf_size else (W, H)
        scale = self.apply_camera(cr, width, height, canvas_w, canvas_h)
        hair = 1.0 / scale

        # the sheet: over a canvas, on the canvas's mat and in its page's colours
        mat = self.backdrop(cr, W, H, scale) if self.backdrop is not None else False
        if self.backdrop is None:
            cr.set_source_rgb(1, 1, 1)
            cr.rectangle(0, 0, W, H)
            cr.fill()
        if pdf is not None:
            cr.save()
            cr.scale(pdf_size[0] / pdf.get_width(), pdf_size[1] / pdf.get_height())
            cr.set_source_surface(pdf)
            cr.paint()
            cr.restore()
        if self.backdrop is None:
            cr.set_source_rgb(0.6, 0.6, 0.62)
            cr.set_line_width(hair)
            cr.rectangle(0, 0, W, H)
            cr.stroke()
            draw_mat_ticks(cr, W, H, (0.6, 0.6, 0.62, 1.0), (0.6, 0.6, 0.62, 140 / 255), hair=hair)
        if not mat:
            self.draw_orientation(cr, W, scale)
        if j is None:
            return

        mk = j.marks
        good_color = (0.0, 0.35, 0.75) if self.colorblind else (0.1, 0.55, 0.25)
        bad_color = (0.85, 0.35, 0.0) if self.colorblind else (0.85, 0.2, 0.15)

        if j.registration:
            # exclusion zones, so a collision is visible rather than described. Over a print
            # they would hide the marks, so there they show only while the job has a problem.
            cr.set_source_rgba(*bad_color, 0.13)
            for z in mk.corner_zones() if pdf is None or j.blocked else ():
                cr.rectangle(z.x, z.y, z.w, z.h)
                cr.fill()

            # registration marks, at their printed size
            cr.set_source_rgba(0, 0, 0, 0.0 if pdf is not None else 1.0)
            if mk.square is not None:
                s = mk.square
                cr.rectangle(s.x, s.y, s.w, s.h)
                cr.fill()
            cr.set_line_width(mk.thickness_mm)
            cr.set_line_cap(cairo.LINE_CAP_BUTT)   # flat ends, as printed (1 would be ROUND)
            for ell in mk.ells:
                for x1, y1, x2, y2 in ell.arms():
                    cr.move_to(x1, y1)
                    cr.line_to(x2, y2)
                    cr.stroke()

        # Amber marks the card by the bottom-left mark, to cover for the scan.
        crowded = {h["index"] for h in j.mask_hints}
        skipped = set(j.skip)
        for i, rect in enumerate(j.grid.cards):
            if i in skipped:
                continue
            if pdf is not None:
                continue
            if i in crowded:
                cr.set_source_rgba(0.90, 0.64, 0.23, 0.38)
                cr.rectangle(rect.x, rect.y, rect.w, rect.h)
                cr.fill()
                cr.save()
                cr.set_source_rgba(0.71, 0.34, 0.07, 0.9)
                cr.set_line_width(0.4)
                cr.set_dash([1.5, 1.5], 0)
                cr.rectangle(rect.x, rect.y, rect.w, rect.h)
                cr.stroke()
                cr.restore()
            else:
                cr.set_source_rgba(0.25, 0.5, 0.85, 0.12)
                cr.rectangle(rect.x, rect.y, rect.w, rect.h)
                cr.fill()

        if self.toolpath_shown():
            # The stream already carries the calibration and start shift.
            cr.save()
            self.draw_toolpath(cr, hair)
            cr.restore()
        cr.save()
        cr.translate(*j.preview_offset_mm)
        bad = bool(j.blocked)
        cr.set_line_width(max(hair, 0.25))
        for p in () if self.toolpath_shown() else j.paths:
            weed = toolpath.is_weed_path(p)
            cr.set_source_rgb(*(bad_color if bad else (0.1, 0.45, 0.75) if weed else good_color))
            cr.set_dash([2.0, 1.0] if weed or (self.colorblind and bad) else [])
            pts = p.points
            if not pts:
                continue
            cr.move_to(*pts[0])
            for x, y in pts[1:]:
                cr.line_to(x, y)
            if p.closed:
                cr.close_path()
            cr.stroke()
        cr.restore()

        # where the marks actually are on a loaded PDF, against where the
        # template wants them. This is the whole alignment question, visible.
        if pdf is not None and self.sheet is not None and j.registration:
            for fm in self.sheet.marks:
                box = fm.ink_box if fm.matches else fm.expected_box
                if not fm.matches:
                    # The expected place is dashed; the ink found, if any, is solid.
                    set_hex_source(cr, ui_tokens.check_color(False, self.colorblind))
                    cr.set_line_width(2 * hair)
                    cr.set_dash([5 * hair, 3 * hair])
                    cr.rectangle(box.x, box.y, box.w, box.h)
                    cr.stroke()
                    cr.set_dash([])
                    if fm.ink_box is not None:
                        cr.rectangle(fm.ink_box.x, fm.ink_box.y, fm.ink_box.w, fm.ink_box.h)
                        cr.stroke()
                # Beside the mark, toward its page corner, the same size at every zoom.
                right, down = fm.outward
                draw_check_badge(cr, (box.x2 if right > 0 else box.x) + right * 11 * hair,
                                 (box.y2 if down > 0 else box.y) + down * 11 * hair,
                                 10 * hair, fm.matches, self.colorblind, ring=0.15)

        # the registration origin: every cut coordinate is measured from here
        if not j.registration:
            return
        ox, oy = mk.origin_mm
        cr.set_source_rgb(0.9, 0.45, 0.1)
        cr.set_line_width(max(hair, 0.3))
        cr.move_to(ox - 3, oy)
        cr.line_to(ox + 3, oy)
        cr.move_to(ox, oy - 3)
        cr.line_to(ox, oy + 3)
        cr.stroke()


class ToolPathBar(Gtk.Box):
    """Play, scrub and color the Tool Path view of a Preview."""

    STEPS = 1000

    def __init__(self, preview):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.preview = preview
        self.timer = None
        self.last_tick = 0.0
        # Two short rows: the bar sits in the Send tab, which is a few hundred pixels wide.
        row = Gtk.Box(spacing=8)
        self.append(row)
        options = Gtk.Box(spacing=8)
        self.append(options)
        self.play_button = Gtk.Button(label="Play", width_request=64)
        self.play_button.set_tooltip_text(TOOL_PATH_HELP["play"])
        self.play_button.connect("clicked", lambda _button: self.toggle_play())
        row.append(self.play_button)
        self.position = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, self.STEPS, 1)
        self.position.set_draw_value(False)
        self.position.set_hexpand(True)
        self.position.set_increments(1, self.STEPS // 20)
        self.position.set_tooltip_text(TOOL_PATH_HELP["position"])
        self.position.update_property([Gtk.AccessibleProperty.LABEL], ["Tool path position"])
        self.position_changed_id = self.position.connect("value-changed", lambda scale: self.seek(scale.get_value()))
        row.append(self.position)
        sim_label = Gtk.Label(label="Sim:", css_classes=["dim-label", "caption"])
        sim_label.set_tooltip_text(TOOL_PATH_HELP["speed"])
        row.append(sim_label)
        self.speeds = tuple(toolpath_preview.PLAYBACK_SPEEDS)
        self.speed = Gtk.DropDown.new_from_strings(list(toolpath_preview.PLAYBACK_SPEEDS.values()))
        self.speed.set_selected(self.speeds.index(1.0))
        self.speed.set_tooltip_text(TOOL_PATH_HELP["speed"])
        self.speed.update_property([Gtk.AccessibleProperty.LABEL], ["Simulated playback speed"])
        self.speed.connect("notify::selected", lambda *_: self.change_speed())
        options.append(self.speed)
        self.colors = tuple(toolpath_preview.COLOR_MODES)
        self.color = Gtk.DropDown.new_from_strings(list(toolpath_preview.COLOR_MODES.values()))
        self.color.set_selected(self.colors.index(preview.toolpath_color))
        self.color.set_tooltip_text(TOOL_PATH_HELP["color"])
        self.color.update_property([Gtk.AccessibleProperty.LABEL], ["Color tool path by"])
        self.color.connect("notify::selected", lambda *_: self.change_style())
        self.color.set_hexpand(True)
        options.append(self.color)
        self.travel = Gtk.CheckButton(label="Travel", active=preview.toolpath_travel)
        self.travel.set_tooltip_text(TOOL_PATH_HELP["travel"])
        self.travel_toggled_id = self.travel.connect("toggled", lambda _button: self.change_style())
        row.append(self.travel)
        self.series_popover = Gtk.Popover()
        self.series_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                                  margin_top=6, margin_bottom=6, margin_start=8, margin_end=8)
        self.series_popover.set_child(self.series_box)
        self.series_button = Gtk.MenuButton(label="Series", popover=self.series_popover,
                                            tooltip_text="Show or hide individual tool path series.")
        self.series_button.update_property([Gtk.AccessibleProperty.LABEL], ["Tool path series visibility"])
        row.append(self.series_button)
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.status.add_css_class("dim-label")
        self.append(self.status)
        preview.connect("toolpath-changed", lambda _preview: self.sync())
        # A closed window stops playing, so its timer ends with it.
        self.connect("unrealize", lambda _bar: self.pause())
        self.sync()

    def toggle_play(self):
        self.preview.playback.toggle()
        self.last_tick = time.monotonic()
        self.preview.queue_draw()
        self.sync()

    def pause(self):
        self.preview.playback.pause()
        self.sync()

    def tick(self):
        now = time.monotonic()
        seconds, self.last_tick = now - self.last_tick, now
        self.step(seconds)
        if self.preview.playback.playing:
            return GLib.SOURCE_CONTINUE
        self.timer = None
        return GLib.SOURCE_REMOVE

    def step(self, seconds):
        """Play for this much wall time. The timer calls it; so can a test."""
        if self.preview.playback.advance(seconds):
            self.preview.queue_draw()
        self.sync()

    def seek(self, value):
        # Moving the scrubber takes over from playback, which would pull it back.
        self.preview.playback.pause()
        self.preview.playback.seek(value / self.STEPS)
        self.preview.queue_draw()
        self.sync()

    def change_speed(self):
        self.preview.playback.speed = self.speeds[self.speed.get_selected()]

    def change_style(self):
        self.preview.set_toolpath_style(self.colors[self.color.get_selected()], self.travel.get_active())

    def sync(self):
        """Put the controls where playback is."""
        playback, path = self.preview.playback, self.preview.toolpath
        ready = bool(path and path.move_count)
        for widget in (self.play_button, self.position):
            widget.set_sensitive(ready)
        self.play_button.set_label("Pause" if playback.playing else "Play")
        # The key on the sheet switches travel too.
        with self.travel.handler_block(self.travel_toggled_id):
            self.travel.set_active(self.preview.toolpath_travel)
        with self.position.handler_block(self.position_changed_id):
            self.position.set_value(round(playback.fraction * self.STEPS))
        self.status.set_label(path.describe(playback.position_mm) if path else "No job to preview.")
        self._sync_series_menu()
        if playback.playing and self.timer is None:
            self.timer = GLib.timeout_add(33, self.tick)

    def _sync_series_menu(self):
        while (child := self.series_box.get_first_child()) is not None:
            self.series_box.remove(child)
        rows = [(label, key) for _color, label, _style, key in self.preview.toolpath_legend() if key]
        self.series_button.set_sensitive(bool(rows))
        for label, key in rows:
            check = Gtk.CheckButton(label=label, active=key not in self.preview.toolpath_hidden)
            check.connect("toggled", lambda _btn, k=key: self.preview.toggle_toolpath_key(k))
            self.series_box.append(check)


# --------------------------------------------------------------------------
# the window
# --------------------------------------------------------------------------

class Window(Adw.ApplicationWindow):

    def __init__(self, app):
        super().__init__(application=app, title="Cutline",
                         default_width=1120, default_height=760)
        self._released = False
        self._queued = set()   # ids of idle callbacks asked for and not yet run
        self.job = None
        self.sheet_report = None
        self.pdf_path = None
        self.pdf_bundle = None
        self.bundle_row_error = None
        self.bundle_checked = False
        self.pdf_check_state = sheet_mod.RegistrationDecision.NONE
        self.checked_marks = None
        self.checked_scm_orientation = False
        self.detected_tools = ()
        self.tool_selection = tooling.ToolSelection()
        self.tools_connection = None
        self.corrected_tools = None
        self._machine_cal = None
        self._machine_cal_connection = None
        self._machine_readings_connection = None   # the cutter the distance fields were typed for
        self.depth_controls = []        # (the number, its slider)
        self._bundle_locked = False
        self._job_locked = False
        self._job_control_states = {}
        self.active_job = None
        self._sheet_token = None
        self.imported = None
        self.matrix_copy = self.last_matrix_copy = None   # copies in this job, and the last ones applied
        self.copies_hid_marks = False   # applying them turned the mark scan off
        self.job_nest = self.last_job_nest = None         # Nest Job's options in this job, and the last ones applied
        self._send_source = None
        self._send_mode = "simple"
        self._send_profiles = ()
        self._send_choices = {}
        self._send_defaults = {}
        self._send_overrides = {}
        self._send_missing = {}   # Send groups held off because their material is not saved here
        self._send_rows = []
        self.template_shapes = ()
        self.design = None
        self.exported_design = None  # (bundle path, design project) from Design's last Print & Cut export
        self.reviewed_design = self.design_origin = None
        # The Design tabs that Send's job, Send's own artwork, and that export were taken from or seen with.
        self.reviewed_document = self.origin_document = self.exported_document = None
        self._close_confirmed = False
        self._building = False
        self._sending = False
        self.cut_control = None
        self._checking_status = False
        self.tuning = False
        self.last_send_tab = "cut"
        self.holder_state = HolderSettings()
        self.kerf_state = KerfState()
        self.kerf_state.join, self.kerf_state.limit = config.kerf_corners()
        self.blade_kerf_table = config.blade_kerf()      # each blade's kerf, edited in More Cut Options
        self.kerf_built = {}                             # the holders' kerf the last job was built with
        self.design_mark_shape = None                    # (square_mm, anchor) from Design Page Setup or .2mf
        self.guide = starting_guide.Guide(config.CONFIG_DIR / "material-test.json")
        self._suppress = True        # don't rebuild while constructing rows

        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        self.connect('close-request', self.confirm_window_close)
        self._switching = 0          # above zero while this window chooses the dock's tab itself
        self._adopting = False       # true while Design is given Send's job as its document
        self._followed = None        # what the untouched design was last drawn from
        self._sent_project = self._sent_document = None    # the design, and its tab, when Send was last put on view
        self.design_follows = False  # whether the design is Send's job as Cutline drew it

        # One window: Design fills it, and Send is a tab of Design's dock (build_design).
        # Send, top to bottom: the preview's controls, what the checks found, the settings in
        # task order (what to cut, the printed sheet, then the cutter and how to cut), the
        # summary, and the actions. The preview itself lies over Design's canvas.
        send = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0, css_classes=["scc-send-panel"])
        # The tab never asks the dock for more room than the dock has: what does not fit scrolls
        # instead of widening the dock (and moving the canvas) or lengthening Properties and
        # Layers, which share the dock's tab strip and so its smallest size.
        self.send_view = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC, child=send)
        self.send_view.update_property([Gtk.AccessibleProperty.LABEL], ["Send"])
        # Each step scrolls independently inside the Send tab.
        self.stack = SectionStack()

        self.preview = Preview()
        self.preview.on_spot_clicked = self.on_preview_spot_clicked
        self.preview_bar = preview_bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                                                 margin_start=12, margin_end=12, margin_top=8, margin_bottom=6)
        preview_controls = Gtk.Box(spacing=6)
        preview_bar.append(preview_controls)
        self.preview_title = Gtk.Label(label="Sheet preview", xalign=0, hexpand=True, css_classes=["heading"],
                                       ellipsize=Pango.EllipsizeMode.END, width_chars=1)
        preview_controls.append(self.preview_title)
        self.preview_mode = Gtk.DropDown.new_from_strings(PREVIEW_MODES)
        self.preview_mode.set_selected(PREVIEW_MODES.index("Overlay"))
        self.preview_mode.set_tooltip_text("Switch between cut paths, printed PDF, and overlay verification.")
        self.preview_mode.set_visible(False)
        self.preview_mode.update_property([Gtk.AccessibleProperty.LABEL], ["Preview mode"])
        self.preview_mode.connect("notify::selected", lambda picker, *_: self.preview.set_mode(
            PREVIEW_MODES[picker.get_selected()]))
        self.preview.connect("pdf-changed", lambda preview: self.preview_mode.set_visible(
            not self.tuning and preview.pdf_surface is not None))
        # As a slicer's preview: the cut as the cutter is told to make it, to play and scrub.
        self.toolpath_toggle = Gtk.ToggleButton(label="Tool Path")
        self.toolpath_toggle.set_tooltip_text(TOOL_PATH_HELP["view"])
        self.toolpath_toggle.connect("toggled", self.on_toolpath_view_changed)
        preview_controls.append(self.toolpath_toggle)
        # The zoom is the canvas's, under the preview: the footer's strip zooms both.
        self.toolpath_bar = ToolPathBar(self.preview)
        self.toolpath_bar.set_visible(False)

        self.colorblind_toggle = Gtk.CheckButton(label='Colorblind mode')
        self.colorblind_toggle.set_tooltip_text(COLORBLIND_HELP)
        self.colorblind_toggle.connect('toggled', self.on_colorblind_changed)
        self.colorblind_toggle.set_active(bool(config.load_settings().get('colorblind_mode', False)))

        self.summary_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                                    margin_start=12, margin_end=12, margin_top=8)
        self.summary_card.add_css_class('card')
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for side in ('top', 'bottom', 'start', 'end'):
            getattr(inner, 'set_margin_' + side)(14)
        status = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.summary_icon = StatusIcon()
        self.summary_title = Gtk.Label(label='Checking layout', xalign=0, wrap=True, hexpand=True)
        self.summary_title.add_css_class('heading')
        status.append(self.summary_icon)
        status.append(self.summary_title)
        self.summary_title.set_hexpand(True)
        inner.append(status)
        self.summary_layout = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.summary_material = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.summary_material.add_css_class('dim-label')
        self.summary_note = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.summary_note.add_css_class('dim-label')
        inner.append(self.summary_layout)
        inner.append(self.summary_material)
        inner.append(self.summary_note)
        self.summary_card.append(inner)
        self.summary_inner = inner
        self.summary_lines = (self.summary_layout, self.summary_material, self.summary_note)
        self.summary_short = False
        self.summary_hidden = ''   # the lines a short tab leaves out, for the tooltip and assistive technology
        self.summary_icon.on_state = self.fit_summary
        for line in self.summary_lines:
            line.connect('notify::label', self.fit_summary)
        self.summary_card.set_has_tooltip(True)
        self.summary_card.connect('query-tooltip', self.summary_tooltip)

        # "Options", short enough for the dock: it keeps its old name for assistive technology.
        self.preview_options = Gtk.MenuButton(label="Options", tooltip_text="Preview Options")
        self.preview_options.update_property([Gtk.AccessibleProperty.LABEL], ["Preview Options"])
        popup = Gtk.Popover()
        options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                          margin_top=8, margin_bottom=8, margin_start=10, margin_end=10)
        self.advanced_toggle = Gtk.CheckButton(label="Job details")
        options.append(self.advanced_toggle)
        options.append(self.colorblind_toggle)
        popup.set_child(options)
        self.preview_options.set_popover(popup)
        preview_controls.append(self.preview_options)
        # Offered only over a printed sheet, on a row of its own.
        preview_bar.append(self.preview_mode)
        preview_bar.append(self.toolpath_bar)
        self.checks = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True)
        self.checks.add_css_class("monospace")
        self.checks.add_css_class("dim-label")
        scroller = Gtk.ScrolledWindow(vexpand=False, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                      margin_start=12, margin_end=12, margin_top=8)
        scroller.set_size_request(-1, 190)
        scroller.set_child(self.checks)
        self.advanced_panel = scroller
        scroller.set_visible(False)
        self.advanced_toggle.connect('toggled',
            lambda toggle: self.advanced_panel.set_visible(toggle.get_active()))

        self.banner = Adw.Banner(revealed=False, use_markup=False)
        self.bundle_banner = Adw.Banner(
            title="The cut paths are locked to the printed sheet.",
            button_label="Open Printed Sheet", revealed=False)
        self.bundle_banner.connect("button-clicked",
                                   lambda *_: self.stack.set_visible_child_name("sheet"))
        for part in (preview_bar, self.banner, self.bundle_banner, Gtk.Separator(), self.stack,
                     self.summary_card, scroller):
            send.append(part)

        self._page_layout()
        self._page_sheet()
        self._page_cut()
        self.stack.set_visible_child_name("cut")
        self._load_materials()
        self.on_preset()
        self.add_control_help()
        send.append(self._send_bar())
        # The tab's height, as the dock gives it: a short one keeps less of the summary.
        self.send_view.get_vadjustment().connect('changed', self.fit_summary)
        protect_settings_wheel(send)
        self.build_send_commands()

        self._suppress = False
        self.on_changed()
        self.build_design()
        self.stack.connect("notify::visible-child-name", self.on_page_changed)
        self._idle(self.refresh_usb)
        self._idle(self.refresh_wireless)
        # Every 3 minutes: often enough to keep a held Bluetooth link open (it closes after 5 idle minutes).
        self._timers = [GLib.timeout_add_seconds(180, lambda: (self.refresh_wireless(), True)[1]),
                        GLib.timeout_add_seconds(2, lambda: (self.refresh_usb(), True)[1])]
        # GTK 4 emits a window's "destroy" only once nothing refers to the window, and each timer
        # refers to it, so a handler of "destroy" that removed them never ran. The application
        # says when a window is destroyed, by the user closing it or by destroy() (cutline#77).
        self._removed = app.connect("window-removed", self._window_removed)

    def _window_removed(self, app, window):
        """This window was destroyed: stop what it started that GTK does not stop for it."""
        if window is not self:
            return
        app.disconnect(self._removed)
        context = GLib.MainContext.default()
        while self._timers:
            # A timer whose callback raised has ended by itself, and removing it by id again is a GLib warning.
            source = context.find_source_by_id(self._timers.pop())
            if source is not None:
                source.destroy()
        if self.design is not None:
            self.design.destroy_windows()

    def on_page_changed(self, stack, _param):
        page = stack.get_visible_child_name()
        if page:
            self.last_send_tab = page
        self.update_send_actions()

    # The commands Send adds to Design's menus: (menu, label, action, callback name, key). Design's
    # menu bar is the window's; Send's Open… is Design's File › Open… while Send is on view.
    SEND_FILE_COMMANDS = (
        (("Close Print File", "close-print", "close_printed_sheet", None),
         ("Save Paired Cut File…", "paired-cut", "on_save_bundle_file", None),
         ("Save Design and Material as .2mf…", "save-2mf", "on_save_package", None)),
        # The same two choices as Send's "What to cut", by the same names.
        (("Edit in Design", "design", "edit_in_design", None),
         ("Nest Job…", "nest-job", "open_nest_job", None),
         ("Matrix Copy…", "matrix-copy", "open_matrix_copy", None),
         ("Use Card Layout", "reset-layout", "on_clear_artwork", None)),
        (("Export Cut Templates…", "export-templates", "on_export", None),),
        # The material library's commands: Send shows no buttons for them.
        (("Import Materials…", "import-materials", "on_choose_material_csv", None),
         ("Import Materials from Folder…", "import-materials-folder", "on_choose_material_folder", None),
         ("Restore Default Materials…", "restore-materials", "on_restore_default_materials", None),
         ("Export Presets…", "export-presets", "on_export_presets", None),
         ("Import Presets…", "import-presets", "on_import_presets", None)),
    )
    # Send's commands in Design's Help menu, after Save Debug Log… (build_menus).
    SEND_HELP_COMMANDS = (("Save Cutter Commands…", "save-cutter-commands", "on_dump", None),)
    SEND_SECTIONS = (("Layout", "layout"), ("Printed Sheet", "sheet"), ("Cut Job", "cut"))

    def build_send_commands(self):
        """Send's commands, as actions on the window, made before the first job is built: its
        checks enable and disable them. The menus that show them are Design's (build_menus).
        Nothing that moves the cutter gets a key: sending stays a deliberate click."""
        self.workspace_actions = Gio.SimpleActionGroup()
        self.insert_action_group("workspace", self.workspace_actions)

        def command(name, callback):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda *_: callback())
            self.workspace_actions.add_action(action)
            return action

        for section in (*self.SEND_FILE_COMMANDS, self.SEND_HELP_COMMANDS):
            for _label, name, method, _key in section:
                command(name, lambda method=method: getattr(self, method)())
        self.close_print_action = self.workspace_actions.lookup_action("close-print")
        self.paired_cut_action = self.workspace_actions.lookup_action("paired-cut")
        self.package_action = self.workspace_actions.lookup_action("save-2mf")
        self.nest_job_action = self.workspace_actions.lookup_action("nest-job")
        self.matrix_copy_action = self.workspace_actions.lookup_action("matrix-copy")
        self.reset_layout_action = self.workspace_actions.lookup_action("reset-layout")
        for _label, name in self.SEND_SECTIONS:
            command(name, lambda name=name: self.open_send_section(name))
        command("cut-settings", self.open_cut_settings)
        command("advanced-settings", self.open_send_advanced)
        command("fit-preview", self.fit_preview)

        # One Cutter menu, in Design's menu bar. Each command puts Send on view first, where
        # what it does shows. No keys: nothing that moves the cutter is one keystroke away.
        self.cutter_menu_model = cutter = Gio.Menu()

        def hardware(label, name, callback):
            command(name, lambda: (self.show_send(), callback()))
            cutter.append_item(menu_item(label, f"workspace.{name}"))

        hardware("Refresh Cutters", "cutter-refresh", self.on_scan_cutters)
        hardware("Check Status", "cutter-status", self.on_refresh_status)
        hardware(cutters.SCAN_LABEL, "cutter-scan", self.on_scan_cutters)
        hardware("Dial In a Material…", "cutter-dial-in", self.open_material_guide)
        hardware("Corner Test Cut…", "cutter-corner-test", lambda: self.on_cut(corner=True))
        hardware("Calibrate Cutter…", "cutter-calibration", self.open_machine_calibration)

    def build_menus(self):
        """Send's commands in Design's menu bar, which is the window's. Edit › Preferences…,
        Help and Window › Design are Design's own already; Send adds to File, View and Help."""
        design = self.design
        for section in self.SEND_FILE_COMMANDS:
            items = Gio.Menu()
            for label, name, _method, key in section:
                items.append_item(menu_item(label, f"workspace.{name}", key))
            design.file_menu.append_section(None, items)
        # Save Cutter Commands… follows Save Debug Log…, as in Send's own Help menu before the dock.
        help_menu = design.help_menu
        labels = [help_menu.get_item_attribute_value(i, "label", None) for i in range(help_menu.get_n_items())]
        at = next((i + 1 for i, label in enumerate(labels) if label and label.get_string() == "Save Debug Log…"),
                  len(labels))
        for offset, (label, name, _method, key) in enumerate(self.SEND_HELP_COMMANDS):
            help_menu.insert_item(at + offset, menu_item(label, f"workspace.{name}", key))

        self.send_menu = sections = Gio.Menu()
        pages = Gio.Menu()
        for number, (label, name) in enumerate(self.SEND_SECTIONS, 1):
            key = f"<Control>{number}"
            pages.append_item(menu_item(label, f"workspace.{name}", key))
            design.shortcuts.add_shortcut(Gtk.Shortcut.new(
                Gtk.ShortcutTrigger.parse_string(key), Gtk.NamedAction.new(f"workspace.{name}")))
        sections.append_section(None, pages)
        settings = Gio.Menu()
        settings.append_item(menu_item("Cut Settings", "workspace.cut-settings"))
        settings.append_item(menu_item("More Cut Options", "workspace.advanced-settings"))
        sections.append_section(None, settings)
        fit = Gio.Menu()
        fit.append_item(menu_item("Fit Preview", "workspace.fit-preview"))
        sections.append_section(None, fit)
        place = Gio.Menu()
        place.append_submenu("Send", sections)
        design.view_menu.append_section(None, place)

    def build_design(self):
        """Design, which fills the window, with Send as a tab of its dock and Send's preview over
        its canvas. It opens on Send's first job, drawn as a design."""
        from .editor import DesignWorkspace
        from .editor_model import Project

        plan = self.job
        device = plan.device if plan else graphtec.device_by_name(self._text(self.r_cutter))
        project = None
        if plan is not None:
            try:
                project = self.job_project(plan)
            except ValueError:
                pass
        # The design follows Send's job until someone works on it (follow_send): a blank page
        # made because the saved layout does not build is drawn again once a layout does.
        self.design_follows = True
        if project is None:   # the saved layout no longer builds: a blank page of the default sheet
            width, height = geometry.SHEETS[config.DEFAULT_SHEET].size(False)
            project = Project(width, height, (), None, list(graphtec.MAT_OPTIONS)[self.r_mat.get_selected()])
        self.design = design = DesignWorkspace(self, project, self.open_send_workspace, self.review_design,
                                               cutter=device)
        design.open_for_send = self.on_open_any
        design.keep_dock = lambda: self.cut_control is not None
        self.menu_bar = design.menu_bar
        self.build_menus()
        design.set_send(self.send_view)
        design.cover_canvas(self.preview)
        self.preview.lie_over(design.canvas, backdrop=design.canvas.draw_sheet, rulers=self.paint_preview_rulers)
        self.toasts.set_child(design.view)
        self.forget_sent_design()
        self._followed = self.follow_key(plan)
        # Cutline opens on Send, as it always has: the sheet, and what cuts it.
        self.show_workspace(True)
        design.on_send_toggled = self.choose_workspace
        design.on_changed = self.design_edited
        design.on_tab_chosen = self.design_tab_chosen
        design.document.placeholder = not (self.imported or self.template_shapes)
        self.update_send_actions()

    def paint_preview_rulers(self, cr, width, height):
        """Design's rulers, on the preview that covers them. Returns the width of their band."""
        design = self.design
        if design is None or not design.show_rulers.get_active():
            return 0
        canvas = design.canvas
        x, y, scale = canvas.viewport(width, height)
        canvas.draw_rulers(cr, width, height, x, y, scale, Adw.StyleManager.get_default().get_dark(),
                           getattr(design, 'unit', 'mm'), pointer=None)
        return canvas.RULER_BAND

    def palette_commands(self):
        from .command_palette import PaletteCommand

        def click(button):
            if button.get_visible() and button.is_sensitive():
                button.emit("clicked")
            else:
                self.toast("This command is unavailable with the current job.")

        def choose_material(name):
            if self.r_preset.is_sensitive() and name in self._preset_names:
                self.stack.set_visible_child_name("cut")
                self.r_preset.set_selected(self._preset_names.index(name))

        cmds = [
            PaletteCommand("Switch to Design", "Workspace", self.on_edit_template, "Ctrl+Alt+D", "editor draw"),
            PaletteCommand("Open Layout", "Send", lambda: self.stack.set_visible_child_name("layout"), "Ctrl+1", "sheet card"),
            PaletteCommand("Open Printed Sheet", "Send", lambda: self.stack.set_visible_child_name("sheet"), "Ctrl+2", "pdf marks"),
            PaletteCommand("Open Cut Job", "Send", lambda: self.stack.set_visible_child_name("cut"), "Ctrl+3", "material force speed"),
            PaletteCommand("Open File…", "File", self.on_open_any, "Ctrl+O", "svg dxf pdf zip 2mf"),
            PaletteCommand("Open Print File…", "File", self.on_pick_pdf, "", "pdf sheet"),
            PaletteCommand("Check PDF Marks", "Printed Sheet", lambda: click(self.measure_button), "", "registration align"),
            PaletteCommand("Nest Job…", "Send", self.open_nest_job, "", "pack layout media interlock material"),
            PaletteCommand("Matrix Copy…", "Send", self.open_matrix_copy, "", "repeat grid rows columns fill page"),
            PaletteCommand("Toggle Tool Path", "View", lambda: click(self.toolpath_toggle), "", "preview animation"),
            PaletteCommand("Dial In a Material…", "Cutter", lambda: click(self.material_guide), "", "test pass stock"),
            PaletteCommand("Calibrate Cutter…", "Cutter", self.open_machine_calibration, "", "offset distance"),
            PaletteCommand("Refresh Cutters", "Cutter", self.on_scan_cutters, "", "usb bluetooth"),
            PaletteCommand("Check Cutter Status", "Cutter", lambda: click(self.check_cutter_status), "", "connection"),
            PaletteCommand("Test Registration", "Cutter", lambda: click(self.scan_button), "", "scan marks"),
            PaletteCommand("Corner Test Cut…", "Cutter", lambda: click(self.corner_button), "", "test"),
            PaletteCommand("Send to Cutter", "Cutter", lambda: click(self.cut_button), "", "cut job"),
            PaletteCommand("Setup Guide", "Help", self.show_setup_guide, "F1", "getting started"),
            PaletteCommand(GLOSSARY_TITLE, "Help", self.show_glossary, "", "terms settings"),
            PaletteCommand("Troubleshoot a Cut…", "Help", self.troubleshoot_cut, "", "problem fix"),
        ]
        for name in self._preset_names:
            cmds.append(PaletteCommand(f"Material: {name}", "Material", lambda n=name: choose_material(n),
                                       "", "preset stock"))
        return cmds

    def open_command_palette(self):
        if self.design is not None and not self.send_open:
            return self.design.open_command_palette()
        from .gtk_controls import show_command_palette

        self.command_palette_parts = show_command_palette(self, self.palette_commands())
        return self.command_palette_parts

    def refresh_section_summaries(self):
        """The summary under each step title."""
        grid = getattr(self.job, "grid", None) if self.job is not None else None
        layout = send_sections.layout_summary(
            self.source_kind, getattr(self, "source_name", ""),
            sheet_name=getattr(grid, "sheet_name", ""), portrait=getattr(grid, "portrait", None),
            cards=getattr(grid, "count", 0) if grid is not None else 0)
        print_file = pathlib.Path(self.pdf_path).name if self.pdf_path else None
        printed = send_sections.sheet_summary(
            print_file, state=self.pdf_check_state, registration=self.r_register.get_active(),
            needs_cut_file=bool(self.pdf_bundle) and self.imported is None and not self.bundle_row_error,
            file_error=bool(self.pdf_bundle) and bool(self.bundle_row_error))
        cutter = self._text(self.r_cutter) if self.r_bluetooth.get_selected() > 0 else ""
        grouped = self._active_send_mode() != "simple"
        cut = send_sections.cut_summary(cutter, material=self._text(self.r_preset),
                                        passes=int(self.r_passes.get_value()),
                                        groups=len(self._group_assignments()) if grouped else None,
                                        missing=len(self._send_missing) if grouped else 0)
        for name, (text, attention) in ((send_sections.LAYOUT, layout), (send_sections.SHEET, printed),
                                        (send_sections.CUT, cut)):
            self.stack.set_summary(name, text, attention)
        self.refresh_setup_guide()

    def open_cut_settings(self):
        """Show the editable cut settings. An open material test stays open:
        only Exit Material Test closes one."""
        self.show_send()
        self.stack.set_visible_child_name("cut")
        self._idle(self.scroll_send_to, self.cut_settings)

    def open_machine_calibration(self):
        self.update_machine_calibration()
        # Reading moves nothing, so the stored values show without a click.
        if self._machine_cal is None and not self.machine_calibration_reason():
            self.read_machine_calibration()
        self.calibration_dialog.present(self)

    def open_send_advanced(self):
        self.show_send()
        self.stack.set_visible_child_name("cut")
        self.send_advanced.set_expanded(True)
        self._idle(self.scroll_send_to, self.send_advanced)

    def fit_preview(self):
        """Fit the sheet Send previews, which is not always the design's page (a material test's is its own)."""
        if self.open_send_workspace() and (size := self.preview.page_size()):
            self.design.canvas.fit_rect(0, 0, *size)

    def open_send_section(self, name):
        """View › Send: open Send at one of its sections."""
        if self.open_send_workspace():
            self.stack.set_visible_child_name(name)

    SHORT_SEND_TAB = 520   # px: under this height the settings would have only a few lines to scroll in

    def fit_summary(self, *_args):
        """In a short window the summary, pinned under the settings, left them a few lines to
        scroll in. A layout that checks out then keeps its verdict and its note -- what to cover
        for the scan, a warning: what the user has to act on -- and the two lines that describe
        the job give way to the settings. Those are in the card's tooltip, its accessible
        description and Job details. A problem keeps every line."""
        height = self.send_view.get_vadjustment().get_page_size()
        short = 0 < height < self.SHORT_SEND_TAB and self.summary_icon.state == 'ok'
        self.summary_short = short
        for line in (self.summary_layout, self.summary_material):
            line.set_visible(not short)
        self.summary_note.set_visible(not short or bool(self.summary_note.get_label()))
        for side in ('top', 'bottom'):
            getattr(self.summary_inner, 'set_margin_' + side)(8 if short else 14)
        described = (self.summary_layout.get_label(), self.summary_material.get_label()) if short else ()
        hidden = '\n'.join(text for text in described if text)
        if hidden != self.summary_hidden:
            self.summary_hidden = hidden
            self.summary_card.update_property([Gtk.AccessibleProperty.DESCRIPTION], [hidden])

    def summary_tooltip(self, _card, _x, _y, _keyboard, tooltip):
        """The lines a short tab leaves out of the summary."""
        if not self.summary_hidden:
            return False
        tooltip.set_text(self.summary_hidden)
        return True

    def _send_bar(self):
        """The foot of the Send tab: the status line over the actions."""
        bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, css_classes=["scc-send-actions"],
                      margin_start=12, margin_end=12, margin_top=8, margin_bottom=10)
        # A refusal has to be readable: it wraps in the width the tab has, so it never widens the dock.
        self.send_status = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, hexpand=True)
        self.send_warning_icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
        self.send_warning_icon.set_visible(False)
        status_row = Gtk.Box(spacing=6)
        status_row.append(self.send_warning_icon)
        status_row.append(self.send_status)
        bar.append(status_row)
        self.review_send = Gtk.Button(label="Review Cut Job")
        self.review_send.add_css_class("suggested-action")
        self.review_send.connect("clicked", self.on_review_send)
        self.cut_button = Gtk.Button(label="Send to Cutter")
        self.cut_button.add_css_class("suggested-action")
        self.cut_button.connect("clicked", self.on_cut)
        self.cancel_cut = Gtk.Button(label="Cancel Cut")
        self.cancel_cut.add_css_class("destructive-action")
        self.cancel_cut.connect("clicked", lambda *_: self.cut_control.cancel())
        self.pause_cut = Gtk.Button(label="Pause Cut")
        self.pause_cut.add_css_class("flat")
        self.pause_cut.connect("clicked", lambda *_: self.cut_control.toggle_pause())
        self.guide_send = Gtk.Button(label="Cut One Pass…", css_classes=["suggested-action"])
        self.guide_send.connect("clicked", self.on_guide_pass)
        self.back_to_send = Gtk.Button(label="Exit Material Test")
        self.back_to_send.connect("clicked", self.close_material_guide)
        # In the old bar's order, the primary last. At most two show at once: side by side, or
        # one under the other where the tab is too narrow for both.
        self.send_actions = wrapping_row(self.back_to_send, self.guide_send, self.pause_cut, self.cancel_cut,
                                         self.cut_button, self.review_send)
        self.send_actions.set_halign(Gtk.Align.END)
        bar.append(self.send_actions)
        return bar

    def send_review_destination(self):
        if design_review_pending(self):
            return "design", "Review Design"
        if self.pdf_bundle:
            if self.imported is None:
                return "sheet", "Review Printed Sheet"
            if not self.bundle_checked:
                return "sheet", "Review Printed Sheet"
        elif self.pdf_path is not None and self.job and self.job.registration:
            if self.pdf_check_state != sheet_mod.RegistrationDecision.PASSED:
                return "sheet", "Review Printed Sheet"
        return "cut", "Review Cut Job"

    def on_review_send(self, *_args):
        if self.tuning:
            self.close_material_guide()
        destination, _ = self.send_review_destination()
        if destination == "design":
            self.on_edit_template()
        else:
            self.stack.set_visible_child_name(destination)
            if destination == "sheet":
                action = self.measure_button
                if self.bundle_row_error:
                    action = self.r_sheet_page
                elif self.pdf_bundle and self.imported is None:
                    action = self.save_paired_cut
                if action.get_sensitive():
                    action.grab_focus()
            elif self.cut_button.get_sensitive():
                self.cut_button.grab_focus()

    def open_send_workspace(self, *_args):
        """Choose the Send tab, as a click on it does: the design is handed
        over first, and a design that cannot be sent keeps the window on
        Design. An open material test stays open: only Exit Material Test
        closes one. Returns whether Send is on view."""
        if self.send_open:
            self.stack.set_visible_child_name("cut")
        else:
            self.design.show_send(True)
        return self.send_open

    def _update_range_feedback(self):
        if not hasattr(self, "range_warning_row") or not hasattr(self, "r_force"):
            return
        device = self.job.device if self.job is not None else None
        if device is None:
            name = self._text(self.r_cutter)
            device = next((d for d in graphtec.DEVICES if d.name == name), None)
        if device is None:
            self.range_warning_row.set_visible(False)
            return
        short_name = device.name.removeprefix("Silhouette ")
        for key, upper in (("force", device.max_pressure), ("speed", device.max_speed)):
            tip = f"{CONTROL_HELP[key]} Range on {short_name} is 1–{upper}."
            if key in self.send_rows:
                self.send_rows[key].set_tooltip_text(tip)
            getattr(self, f"r_{key}").set_tooltip_text(tip)
        warnings = actions.stage_range_warnings(self._effective_stages(), device, short_name)
        text = " ".join(warnings)
        self.range_warning.set_label(text)
        self.range_warning_row.set_visible(bool(text) and not self.tuning)

    def update_send_actions(self):
        if not hasattr(self, "send_status"):
            return
        if hasattr(self, "bundle_banner"):
            self.bundle_banner.set_revealed(self.pdf_bundle is not None and not self.tuning)
        page = self.stack.get_visible_child_name()
        destination, label = self.send_review_destination()
        self.review_send.set_label(label)
        self.refresh_section_summaries()
        # A material test uses its own blank sheet: the layout and printed
        # sheet sections don't apply while it runs.
        for name in ("layout", "sheet"):
            self.stack.get_child_by_name(name).set_visible(not self.tuning)
        # Cutter model matters only when no cutter is chosen (prepare for a
        # model) or when one was forced; on Auto with a cutter chosen it
        # repeats what Selected cutter already says.
        self.r_send_cutter.set_visible(not (
            list(cutters.MODELS)[self.r_send_cutter.get_selected()] == cutters.AUTO
            and self.r_bluetooth.get_selected() > 0))
        editable = not (self._job_locked or self._sending)
        device = graphtec.device_by_name(self._text(self.r_cutter))
        for button in self.send_holder_buttons.values():
            button.set_sensitive(editable and device.two_tools)
        for row in (self.r_kerf, self.r_kerf_join, self.r_kerf_limit, *self.blade_kerf_rows.values()):
            row.set_sensitive(editable)
        for control in (self.open_artwork_button, self.open_print_button):
            control.set_sensitive(editable)
        # File › Open… stays enabled, as it is Design's Open… too: on_open_any says why nothing opens.
        self.close_print_action.set_enabled(editable and self.pdf_path is not None)
        self.update_sheet_controls()
        self.update_machine_calibration()
        self.paired_cut_action.set_enabled(self.pdf_bundle is not None)
        self.package_action.set_enabled(self.can_save_package())
        can_reset_layout = self.imported is not None or self.pdf_bundle is not None
        self.reset_layout_action.set_enabled(editable and can_reset_layout)
        self.use_generated.set_sensitive(editable and can_reset_layout)
        self.use_generated.set_visible(can_reset_layout)
        self.nest_job_action.set_enabled(self.can_matrix_copy())
        self.nest_job_button.set_sensitive(self.can_matrix_copy())
        self.nest_job_button.set_visible(self.imported is not None and self.pdf_bundle is None)
        self.nest_job_button.set_label(nest_job.button_label(self.job_nest))
        self.matrix_copy_action.set_enabled(self.can_matrix_copy())
        self.matrix_copy_button.set_sensitive(self.can_matrix_copy())
        self.matrix_copy_button.set_visible(self.imported is not None and self.pdf_bundle is None)
        self.matrix_copy_button.set_label(matrix_copy.button_label(self.matrix_copy))
        if self.job is not None or self.matrix_copy is None:   # a refused job keeps the sheets it had
            from .gtk_matrix_copy import show_sheets
            was, self._suppress = self._suppress, True
            self.copy_sheet.set_visible(show_sheets(self.copy_sheet, self.job and self.job.copies))
            self._suppress = was
        self.copy_sheet.set_sensitive(self.can_matrix_copy())
        self.use_generated.set_tooltip_text(
            "Discard the custom cut template and restore the generated card layout."
            if can_reset_layout
            else "Already using the generated layout."
        )
        # The primary button is Send to Cutter, unless a step must
        # come first; then it names that step and takes you to it.
        self.review_send.set_visible(not self.tuning and destination != "cut")
        at_send = not self.tuning and destination == "cut" and self.cut_control is None
        self.cut_button.set_visible(at_send)
        show_scan_test = not self.tuning and bool(self.job and self.job.registration_steps())
        self.registration_test.set_visible(show_scan_test)
        self.scan_button.set_visible(show_scan_test)
        self.corner_button.set_visible(not self.tuning)
        control = self.cut_control
        for button in (self.pause_cut, self.cancel_cut):
            button.set_visible(control is not None)
        if control is not None:
            if self.design is not None and not self.design.dock.get_visible():
                self.design.set_sidebar_visible(True, persist=False)
            pause_label, pause_sensitive, cancel_label, cancel_sensitive = control.buttons
            self.pause_cut.set_label(pause_label)
            self.pause_cut.set_sensitive(pause_sensitive)
            self.cancel_cut.set_label(cancel_label)
            self.cancel_cut.set_sensitive(cancel_sensitive)
        # A material test cuts one pass at a time with Cut Settings A or B:
        # the job's pass count, staging and its own force, speed and depth step aside.
        self._update_staged_passes_ui()
        self.stack.set_step_bar_visible(not self.tuning)
        self._update_range_feedback()
        if self.tuning:
            self.send_cutter_group.set_visible(not bool(self._connection()[1]))
            self.send_modes.set_visible(False)
            self.send_groups.set_visible(False)
            self.registration_group.set_visible(False)
            self.cut_settings.set_visible(True)
            self.preset_tested_row.set_visible(False)
            self.preset_actions.set_visible(False)
            self.send_advanced.set_visible(False)
            self.guide_view.set_visible(True)
        else:
            self.send_cutter_group.set_visible(True)
            self.send_modes.set_visible(self._shows_send_modes())
            self.send_groups.set_visible(self.imported is not None and self._active_send_mode() != "simple")
            self.registration_group.set_visible(True)
            self.cut_settings.set_visible(True)
            self.preset_tested_row.set_visible(True)
            self.preset_actions.set_visible(True)
            self.send_advanced.set_visible(True)
            self.guide_view.set_visible(False)
        self.back_to_send.set_visible(self.tuning)
        self.guide_send.set_visible(self.tuning and page == "cut")
        self.material_guide.set_label("Resume Material Test" if self.guide.has_tests else "Dial In a Material…")
        self.material_guide.set_visible(not self.tuning)
        job = self.job
        mode, identifier, *_ = self._connection()
        can_check = bool(identifier) and not (self._sending or self._checking_status)
        self.check_cutter_status.set_sensitive(can_check)
        self.r_bluetooth.set_sensitive(editable and not self._checking_status)
        self.r_tool_selection.set_sensitive(editable and can_check)
        pdf_refusal = ""
        if job and job.registration_steps() and self.pdf_path is not None:
            allowed, pdf_reason = sheet_mod.RegistrationDecision.evaluate(
                self.pdf_check_state, has_pdf=True, registration_on=True)
            if not allowed:
                pdf_refusal = pdf_reason
        reason = (
            control.status_text if control is not None else
            send_sections.SENDING if self._sending else
            send_sections.CHECKING_STATUS if self._checking_status else
            send_sections.DESIGN_PENDING if destination == "design" else
            send_sections.bundle_refusal(row_error=self.bundle_row_error, has_artwork=False, check_state=None)
            if self.bundle_row_error or (self.pdf_bundle and self.imported is None) else
            pdf_refusal if pdf_refusal else
            send_sections.bundle_refusal(row_error=False, has_artwork=True, check_state=self.pdf_check_state)
            if destination == "sheet" else
            "Check this layout before sending." if job is None or job.blocked else
            "Select a Bluetooth cutter." if mode in bluetooth.BLUETOOTH_MODES and not identifier else
            "Check the cutter connection first." if not self.wireless_ready() else
            ""
        )
        if not reason:
            reason = cutters.usb_refusal(self._connection(), job.device, self.selected_cutter())
        self.scan_button.set_sensitive(not reason and bool(job.registration_steps()))
        if not reason and job.settings.passes <= 0:
            reason = send_sections.NO_PASSES
        self.cut_button.set_sensitive(not reason)
        self.corner_button.set_sensitive(not reason)
        if not self.tuning:
            display_job = self.active_job or job
            is_send_page = self.stack.get_visible_child_name() == "cut"
            if reason in send_sections.MISSING_CUTTER_REASONS and not is_send_page:
                status = "No cutter connected."
                self.send_warning_icon.set_visible(False)
                self.send_status.set_label(status)
                self.send_status.set_tooltip_text(status)
                self.send_status.remove_css_class("warning")
            else:
                if reason:
                    status = reason
                else:
                    status = send_sections.footer_summary(display_job)
                    estimate = config.format_cut_estimate(display_job)
                    if estimate:
                        status = f"{status} · {estimate}"
                self.send_warning_icon.set_visible(bool(reason))
                self.send_status.set_label(status)
                self.send_status.set_tooltip_text(status)
                warned = bool(reason)
                if warned != self.send_status.has_css_class("warning"):
                    getattr(self.send_status, "add_css_class" if warned else "remove_css_class")("warning")
        self.update_guide()
        self.update_tuning_preview()

    def save_debug_log(self, path=None):
        def write_to(target):
            connection = self._connection()
            extra = {
                "Frontend": "gtk",
                "Selected model": str(self.selected_cutter() or ""),
                "Connection mode": str(connection[0]),
                "Cutter status": self.connection_status.get_subtitle() or "",
            }
            try:
                saved = debug_log.save_report(target, extra=extra)
            except OSError as exc:
                self.toast(f"Could not save debug log. {exc}")
                return None
            self.toast(f"Debug log saved to {saved}.")
            return saved

        if path is not None:
            return write_to(path)
        save_file(self, "Save Debug Log", "cutline-debug-log.txt", write_to)
        return None

    def _set_usb_access_needed(self, needed):
        self._usb_access_needed = bool(needed) and linux_usb.is_linux()
        self.usb_access_button.set_label(linux_usb.action_label())
        self.usb_access_button.set_visible(self._usb_access_needed)
        self.usb_access_button.set_sensitive(
            not self._setting_up_usb and not self._sending and not self._checking_status
        )

    def build_usb_setup_dialog(self, detail=None):
        body = linux_usb.MANUAL_DIALOG_BODY
        if detail:
            body = f"{body}\n\n{detail}"
        command_text = linux_usb.manual_setup_command()
        dialog = Adw.AlertDialog(heading=linux_usb.MANUAL_DIALOG_TITLE, body=body)
        view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                            wrap_mode=Gtk.WrapMode.NONE,
                            top_margin=8, bottom_margin=8, left_margin=10, right_margin=10)
        view.get_buffer().set_text(command_text)
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                      vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                      min_content_width=460, min_content_height=110)
        scroller.set_child(view)
        scroller.add_css_class("card")
        dialog.set_extra_child(scroller)
        dialog.add_response("close", "Close")
        dialog.add_response("copy", "Copy Command")
        dialog.set_response_appearance("copy", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("copy")
        dialog.set_close_response("close")
        dialog.connect("response::copy", lambda *_: (
            self.get_clipboard().set(command_text),
            self.toast("Command copied."),
        ))
        dialog.command_text = command_text
        return dialog

    def show_usb_setup_dialog(self, detail=None):
        self.build_usb_setup_dialog(detail=detail).present(self)

    def setup_usb_access(self, *_args):
        if not linux_usb.is_linux() or self._setting_up_usb:
            return
        if not linux_usb.can_install_via_pkexec():
            self.show_usb_setup_dialog()
            return
        self._setting_up_usb = True
        self.usb_access_button.set_sensitive(False)
        self.connection_status.set_subtitle("Granting USB access…")

        def done(result):
            self._setting_up_usb = False
            if result.status == "installed":
                self._set_usb_access_needed(False)
                self.connection_status.set_subtitle(result.message)
                self.toast(result.message)
                connection = self._connection()
                if connection[0] == "auto" and connection[1] and not cutters.wireless_endpoint(connection):
                    self.on_refresh_status()
            elif result.status == "canceled":
                self.connection_status.set_subtitle(
                    linux_usb.BLOCKED_STATUS_TEXT if self._usb_access_needed else result.message
                )
                self._set_usb_access_needed(self._usb_access_needed)
            else:
                self.connection_status.set_subtitle(
                    linux_usb.BLOCKED_STATUS_TEXT if self._usb_access_needed else result.message
                )
                self._set_usb_access_needed(self._usb_access_needed)
                self.toast(result.message)
                self.show_usb_setup_dialog(detail=result.message)
            return False

        def work():
            try:
                result = linux_usb.install_udev_rules(method="pkexec")
            except Exception as exc:                  # noqa: BLE001
                result = linux_usb.InstallResult("error", str(exc))
            self._idle(done, result)

        threading.Thread(target=work, daemon=True).start()

    def setup_steps(self):
        """The Setup Guide's steps for Send as it is now (send_sections.setup_steps)."""
        grid = getattr(self.job, "grid", None) if self.job is not None else None
        layout, _ = send_sections.layout_summary(
            self.source_kind, getattr(self, "source_name", ""), sheet_name=getattr(grid, "sheet_name", ""),
            portrait=getattr(grid, "portrait", None), cards=getattr(grid, "count", 0) if grid is not None else 0)
        name = self._text(self.r_preset)
        preset = getattr(self, "_materials", {}).get(name)
        tested = preset is not None and (preset.origin == "measured" or config.is_preset_tested(preset))
        return send_sections.setup_steps(
            layout=layout, cutter=self._text(self.r_bluetooth) if self.r_bluetooth.get_selected() > 0 else "",
            material=name, tested=tested, has_tests=self.guide.has_tests, registration=self.r_register.get_active(),
            sheet_file=pathlib.Path(self.pdf_path).name if self.pdf_path else None, marks=self.pdf_check_state)

    def show_setup_guide(self, *_args):
        """Help → Setup Guide: each step of a first cut, where it stands, and the control that does it."""
        if getattr(self, "setup_guide", None) is not None:
            self.setup_guide.present(self)
            return
        actions = {"source": lambda: self.on_open_any(), "cutter": lambda: self.refresh_cutters_button.emit("clicked"),
                   "material": lambda: self.open_material_guide(),
                   "sheet": lambda: self.open_print_button.emit("clicked"),
                   "marks": lambda: self.scan_button.emit("clicked")}
        group = Adw.PreferencesGroup()
        dialog = self.setup_guide = Adw.Dialog(title="Set Up Your First Cut", content_width=600)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=6, margin_bottom=18,
                       margin_start=18, margin_end=18)
        body.append(group)
        titles = {"source": "What to cut", "cutter": "Cutter", "material": "Material",
                  "sheet": "Printed sheet", "marks": "Registration marks"}
        dialog.rows = {}
        for key, heading_text in titles.items():
            row = Adw.ActionRow(title=heading_text)
            row.set_use_markup(False)
            mark = Gtk.Image()
            row.add_prefix(mark)
            act = Gtk.Button(valign=Gtk.Align.CENTER)
            act.connect("clicked", lambda _b, key=key: actions[key]())
            row.add_suffix(act)
            group.add(row)
            dialog.rows[key] = (row, mark, act)
        footer = Gtk.Box(spacing=12, halign=Gtk.Align.END)
        close = Gtk.Button(label="Close")
        close.connect("clicked", lambda *_: dialog.close())
        dialog.send_button = Gtk.Button(label="Go to Send")

        def go_to_send(*_):
            if not self.send_open:
                self.show_send()
            dialog.close()
        dialog.send_button.connect("clicked", go_to_send)
        footer.append(close)
        footer.append(dialog.send_button)
        body.append(footer)
        view = Adw.ToolbarView(content=body)
        view.add_top_bar(Adw.HeaderBar())
        dialog.set_child(view)
        dialog.connect("closed", lambda *_: setattr(self, "setup_guide", None))
        self.refresh_setup_guide()
        dialog.present(self)

    def refresh_setup_guide(self):
        """The Setup Guide follows Send: each step's state, and the next step's button as the one to press."""
        dialog = getattr(self, "setup_guide", None)
        if dialog is None:
            return
        steps = self.setup_steps()
        by_key = {step.key: step for step in steps}
        upcoming = send_sections.next_step(steps)
        icons = {send_sections.DONE: ("object-select-symbolic", "Done"),
                 send_sections.ATTENTION: ("dialog-warning-symbolic", "Check this")}
        for key, (row, mark, act) in dialog.rows.items():
            step = by_key.get(key)
            row.set_visible(step is not None)
            if step is None:
                continue
            row.set_subtitle(step.status)
            icon, label = icons.get(step.state, (None, ""))
            mark.set_from_icon_name(icon)
            mark.set_opacity(1 if icon else 0)
            mark.update_property([Gtk.AccessibleProperty.LABEL], [label])
            act.set_label(step.action)
            act.set_visible(bool(step.action))
            if step.key == "marks":
                act.set_sensitive(self.scan_button.get_sensitive())
            if upcoming is not None and step.key == upcoming.key:
                act.add_css_class("suggested-action")
            else:
                act.remove_css_class("suggested-action")
        if upcoming is None:
            dialog.send_button.add_css_class("suggested-action")
        else:
            dialog.send_button.remove_css_class("suggested-action")

    def show_glossary(self, *_args):
        """Help > Glossary: one window for Send and Design, kept while Cutline is open."""
        from .gtk_glossary import Glossary
        if getattr(self, "glossary", None) is None:
            self.glossary = Glossary()
        self.glossary.present(self)
        return self.glossary

    def troubleshoot_cut(self, symptom=None, *_args):
        problems = tuple(CUT_PROBLEMS)
        dialog = Adw.AlertDialog(heading="Troubleshoot a Cut")
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        choices = Gtk.DropDown.new_from_strings(problems)
        choices.update_property([Gtk.AccessibleProperty.LABEL], ["What happened?"])
        if isinstance(symptom, str) and symptom in CUT_PROBLEMS:
            choices.set_selected(problems.index(symptom))
        content.append(choices)
        body = Gtk.Label(wrap=True, xalign=0, max_width_chars=56)
        content.append(body)
        dialog.set_extra_child(content)
        dialog.add_response("close", "Close")
        dialog.add_response("follow", OPEN_SHEET)
        dialog.set_close_response("close")
        self.troubleshoot_dialog = dialog

        def selected():
            return CUT_PROBLEMS[problems[choices.get_selected()]]

        def update(*_):
            text, action = selected()
            body.set_label(text)
            dialog.set_response_label("follow", action or OPEN_SHEET)
            dialog.set_response_enabled("follow", action is not None)

        choices.connect("notify::selected", update)
        dialog.connect("response::follow", lambda *_: self.follow_troubleshooting(selected()[1]))
        update()
        dialog.present(self)
        return dialog

    def follow_troubleshooting(self, action):
        if action == OPEN_SHEET:
            self.close_material_guide()
            self.show_send()   # Help › Troubleshoot can be opened over the design
            self.stack.set_visible_child_name("sheet")
        elif action == DIAL_IN:
            self.open_material_guide()
        elif action == CUT_SETTINGS:
            self.open_cut_settings()
        elif action == CALIBRATE:
            self.open_machine_calibration()

    def open_material_guide(self, *_args):
        if self.guide.placement is None:
            try:
                self.guide.placement = self.guide.make_placement(self.job, self.options())
            except (ValueError, KeyError):
                pass
        self.material_guide.set_label("Resume Material Test")
        if self.design is not None:
            self.show_send()   # the test sheet shows in the preview, over the canvas
        self.stack.set_visible_child_name("cut")
        self.tuning = True
        self.start_guide_slots()
        self.update_send_actions()

    def scroll_send_to(self, target):
        if target.get_mapped():
            self.stack.scroll_to(target, 12)
        return GLib.SOURCE_REMOVE

    def close_material_guide(self, *_args):
        self.tuning = False
        self.stack.set_visible_child_name("cut")
        self.update_send_actions()

    GUIDE_SLOT_KEYS = ("force", "speed", "depth")

    def add_guide_slots(self, group):
        """Cut Settings A and B: two settings to compare, each opening on its
        own. "Cut with" picks which one cuts, and each pass records it."""
        self.guide_headers, self.guide_fields = {}, {}
        for name in ("A", "B"):
            header = Adw.ExpanderRow(title=f"Cut Settings {name}")
            self.guide_fields[name] = {}
            for field, title, low, high in (("force", "Force", 1, 40), ("speed", "Speed", 1, 30),
                                            ("depth", "Blade depth", -1, 10)):
                row, precision, slider = self._slider_row(field, title, low, high, low if low > 0 else -1,
                                                          lambda *_a, name=name: self.change_guide_slot(name))
                if field == "depth":
                    self.add_depth_control(precision, slider)
                header.add_row(row)
                self.guide_fields[name][field] = precision
            group.add(header)
            self.guide_headers[name] = header

    @property
    def guide_slot(self):
        return "AB"[self.guide_slot_choice.get_selected()]

    @property
    def guide_pass_name(self):
        return self.guide_slot

    def guide_slot_values(self, name):
        return {key: (None if field.get_value() < 0 else int(field.get_value()))
                for key, field in self.guide_fields[name].items()}

    def _refresh_guide_slot_header(self, name):
        if not hasattr(self, "guide_headers") or name not in self.guide_headers:
            return
        values = self.guide_slot_values(name)
        depth = "Manual" if values["depth"] is None else f"D{values['depth']}"
        self.guide_headers[name].set_title(f"Cut Settings {name} · F{values['force']} S{values['speed']} {depth}")

    def _show_guide_slot_values(self, name, values):
        previous, self._guide_slot_loading = getattr(self, "_guide_slot_loading", False), True
        try:
            for key, field in self.guide_fields[name].items():
                field.set_value(-1 if values[key] is None else values[key])
        finally:
            self._guide_slot_loading = previous
        self._refresh_guide_slot_header(name)

    def _blade_slot_values(self):
        return {key: (None if field.get_value() < 0 else int(field.get_value()))
                for key, field in (("force", self.r_force), ("speed", self.r_speed), ("depth", self.r_depth))}

    def start_guide_slots(self):
        """Start A from the final stage and B from the first, with A open."""
        main = self._blade_slot_values()
        first = self.current_holder_profile()[1].stages()[0]
        self._show_guide_slot_values("A", main)
        self._show_guide_slot_values("B", dict(force=first.force, speed=first.speed, depth=first.depth))
        self.guide_headers["A"].set_expanded(True)
        self.guide_slot_choice.set_selected(0)

    def use_guide_slot(self):
        self.set_guide_blade_values(self.guide_slot_values(self.guide_slot))

    def change_guide_slot(self, name):
        self._refresh_guide_slot_header(name)
        if not getattr(self, "_guide_slot_loading", False) and name == self.guide_slot:
            self.use_guide_slot()

    def sync_guide_slot(self):
        """Settings changed from elsewhere land in the chosen setting."""
        values = self._blade_slot_values()
        if values != self.guide_slot_values(self.guide_slot):
            self._show_guide_slot_values(self.guide_slot, values)

    def update_tuning_preview(self):
        trial = None
        if self.tuning:
            trial = self.guide.trial
            if trial is None:
                try:
                    trial = self.guide_proposal()
                except (ValueError, KeyError):
                    pass
        placement = self.guide.placement if self.tuning else None
        active_rect = self.guide.spot_rect(self.guide.spot) if self.tuning else None
        self.preview.set_trial(trial, self.guide.spots if self.tuning else (), placement, active_rect,
                               grid=self.guide.fresh_spots() if self.tuning else {})
        if self.preview.test_placement:
            title = "Material test sheet"
        elif self.toolpath_toggle.get_active():
            title = "Tool Path preview (simulated)"
        else:
            title = "Sheet preview"
        self.preview_title.set_label(title)
        self.preview_mode.set_visible(not self.tuning and self.preview.pdf_surface is not None)
        # The material test sheet has the preview while a material is dialled in.
        if self.tuning:
            self.toolpath_bar.pause()
        self.toolpath_toggle.set_visible(not self.tuning)
        self.toolpath_bar.set_visible(not self.tuning and self.toolpath_toggle.get_active())
        self.summary_card.set_visible(not self.tuning)
        self.preview_options.set_visible(not self.tuning)
        self.advanced_panel.set_visible(not self.tuning and self.advanced_toggle.get_active())

    # ---- pages -------------------------------------------------------
    def _page_layout(self):
        page = ControlPage()

        group = Adw.PreferencesGroup(
            title='Printed-sheet preset',
            description='Choose the layout you printed.')
        self.r_layout_preset = _combo(
            'Layout preset', ['Custom'] + [p.name for p in layout_presets.desktop_presets().values()])
        keys = tuple(layout_presets.desktop_presets())
        self.card_layout_index = {key: keys.index(key) + 1 for key in layout_presets.CARD_LAYOUTS}
        self.default_layout_index = self.card_layout_index[layout_presets.DEFAULT_KEY]
        self.r_layout_preset.set_selected(self.default_layout_index)
        self.r_layout_preset.connect('notify::selected', self.on_layout_preset)
        group.add(self.r_layout_preset)
        page.add(group)

        # What Send will cut, said once, with the ways to change it beside it.
        gsrc = Adw.PreferencesGroup(title="What to cut")
        self.source_kind, self.source_name = sources.CARD, ""
        self.design_mark_shape = None
        self.import_row = Adw.ActionRow(
            title=sources.headline(sources.CARD),
            subtitle="Using the sheet and card settings below")
        self.import_row.set_subtitle_lines(0)
        self.import_row.set_use_markup(False)  # file names may contain "&"
        self.open_artwork_button = open_btn = Gtk.Button(label="Open…")
        open_btn.set_tooltip_text("Open a design, cut file (SVG, DXF, Studio3), or printed sheet "
                                  "(PDF, Print & Cut ZIP).")
        open_btn.connect("clicked", self.on_open_any)
        self.draw_in_design_btn = draw_btn = Gtk.Button(label="Edit in Design")
        draw_btn.set_tooltip_text("Open the cut job in Design.")
        draw_btn.connect("clicked", lambda *_: self.edit_in_design())
        # Shown only when there is something else to go back from.
        self.use_generated = Gtk.Button(label="Use Card Layout", sensitive=False, visible=False)
        self.use_generated.set_tooltip_text("Cut the card layout from the settings below.")
        self.use_generated.connect("clicked", self.on_clear_artwork)
        actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                          margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        # Side by side, or one under the other where the Send tab is too narrow for both.
        actions.append(wrapping_row(open_btn, draw_btn, fill=True))
        self.nest_job_button = Gtk.Button(label=nest_job.button_label(None), visible=False)
        self.nest_job_button.set_tooltip_text("Pack the objects of this job onto the sheet. The design stays as drawn.")
        self.nest_job_button.connect("clicked", lambda *_: self.open_nest_job())
        actions.append(self.nest_job_button)
        self.matrix_copy_button = Gtk.Button(label=matrix_copy.button_label(None), visible=False)
        self.matrix_copy_button.set_tooltip_text("Cut the whole job several times on one sheet, in rows and columns.")
        self.matrix_copy_button.connect("clicked", lambda *_: self.open_matrix_copy())
        actions.append(self.matrix_copy_button)
        actions.append(self.use_generated)
        gsrc.add(self.import_row)
        gsrc.add(Adw.PreferencesRow(child=actions, activatable=False, selectable=False))
        self.copy_sheet = _combo("Sheet to cut", [])
        self.copy_sheet.set_visible(False)
        self.copy_sheet.connect("notify::selected", lambda *_: self.choose_copy_sheet(self.copy_sheet.get_selected()))
        gsrc.add(self.copy_sheet)
        self.r_color = _combo("Line color", ["All colors"], subtitle="Cut only lines of this color.")
        self.r_color.connect("notify::selected", self.on_changed)
        page.add(gsrc)

        g = Adw.PreferencesGroup(title="Sheet and cards")
        self.r_engine = _combo(
            "Layout engine",
            ["Silhouette Card Maker", "Centered grid"],
            subtitle="Match the printed card layout.")
        self.r_sheet = _combo("Sheet", sorted(geometry.SHEETS),
                              sorted(geometry.SHEETS).index("Letter"))
        self.r_card = _combo("Card size", [geometry.card_label(key) for key in sorted(geometry.CARDS)],
                             sorted(geometry.CARDS).index("standard"))
        self.r_orient = _combo("Orientation",
                               ["Best fit", "Portrait", "Landscape"])
        g.add(self.r_sheet)
        g.add(self.r_card)
        g.add(self.r_orient)
        page.add(g)

        advanced, _expander = disclosure(page.controls, "More Layout Options")
        g2 = Adw.PreferencesGroup(title="Cut layout")
        g2.add(self.r_engine)
        g2.add(self.r_color)
        self.r_mode = _combo(
            "Cut mode", ["Rounded", "Square", "Cross-cuts"],
            subtitle="Cross-cuts cut straight across for a corner punch")
        self.r_radius = _spin("Corner radius (mm)", 0, 10, 3.2, 0.1, 1)
        g2.add(self.r_mode)
        g2.add(self.r_radius)
        advanced.append(g2)

        g3 = Adw.PreferencesGroup(
            title="Registration marks",
            description="Match printed marks.")
        self.r_pattern = _combo(
            "Pattern", ["Type 1 (3 marks)", "4 marks"],
            subtitle="Cameo 5 Alpha uses 4 marks.")
        self.r_inset = _spin("Inset (mm)", regmarks.INSET.low, regmarks.INSET.high, 10.0, 0.5, 2)
        self.r_separate = _switch("Separate insets", False)
        self.r_side_insets = tuple(_spin(f"{side.title()} (mm)", regmarks.INSET.low, regmarks.INSET.high, 10.0, 0.5, 2)
                                   for side in regmarks.INSET_SIDES)
        self.r_separate.connect("notify::active", lambda *_: self._show_insets())
        self.r_length = _spin("Arm length (mm)", 0, regmarks.LENGTH.high, 0.0, 0.1, 4)
        _special_value(self.r_length, 0, "Auto")
        self.r_thickness = _spin("Thickness (mm)", regmarks.THICKNESS.low, regmarks.THICKNESS.high, 1.0, 0.05, 2)
        self.r_bleed = _spin("Bleed (mm)", 0, 5, 0.0, 0.25, 2)
        self.r_skip = Adw.EntryRow(title="Skip slots")
        self.r_skip.set_tooltip_text("Zero-based card indices to skip (e.g., 0, 3).")
        for r in (self.r_pattern, self.r_inset, self.r_separate, *self.r_side_insets, self.r_length,
                  self.r_thickness, self.r_bleed, self.r_skip):
            g3.add(r)
        advanced.append(g3)
        self._show_insets()

        g4 = Adw.PreferencesGroup(title="Templates")
        row = Adw.ActionRow(
            use_markup=False, title="Write SVG, DXF and a proof",
            subtitle=str(config.TEMPLATE_DIR))
        btn = Gtk.Button(label="Export")
        btn.set_valign(Gtk.Align.CENTER)
        btn.connect("clicked", self.on_export)
        row.add_suffix(btn)
        row.set_activatable_widget(btn)
        g4.add(row)
        advanced.append(g4)

        for r in (self.r_engine, self.r_sheet, self.r_card, self.r_orient,
                  self.r_mode, self.r_pattern):
            r.connect("notify::selected", self.on_changed)
        for r in (self.r_radius, self.r_inset, self.r_length,
                  self.r_thickness, self.r_bleed, *self.r_side_insets):
            r.connect("notify::value", self.on_changed)
        self.r_separate.connect("notify::active", self.on_changed)
        self.r_skip.connect("changed", self.on_changed)

        self.stack.add_titled(page, "layout", "Layout")

    def _page_sheet(self):
        page = ControlPage()
        g = Adw.PreferencesGroup(title="Print file")
        self.sheet_row = Adw.ActionRow(title="No print file open",
                                       subtitle="Open a printed PDF.")
        self.sheet_row.set_subtitle_lines(0)
        self.sheet_row.set_use_markup(False)  # file names may contain "&"
        self.open_print_button = pick = Gtk.Button(label="Open Print File…")
        pick.set_valign(Gtk.Align.CENTER)
        pick.connect("clicked", self.on_pick_pdf)
        self.close_print = Gtk.Button(label="Close File", valign=Gtk.Align.CENTER)
        self.close_print.connect("clicked", self.close_printed_sheet)
        g.add(self.sheet_row)
        file_actions = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        file_actions.append(pick)
        file_actions.append(self.close_print)
        g.add(Adw.PreferencesRow(child=file_actions, activatable=False, selectable=False))
        save_actions = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        save_print = Gtk.Button(label="Save Print PDF…")
        save_print.connect("clicked", self.on_save_bundle_print)
        self.save_paired_cut = Gtk.Button(label="Save Paired Cut File…")
        self.save_paired_cut.connect("clicked", self.on_save_bundle_file)
        save_actions.append(save_print)
        save_actions.append(self.save_paired_cut)
        self.bundle_export = Adw.PreferencesRow(child=save_actions, activatable=False, selectable=False)
        self.bundle_export.set_visible(False)
        g.add(self.bundle_export)

        self.r_sheet_page = _spin("PDF page", 1, 99, 1)
        self.r_sheet_dpi = _combo("Measurement resolution", ["150", "200", "300"], 1)
        g.add(self.r_sheet_page)
        self.sheet_page_changed_id = self.r_sheet_page.connect('notify::value', self.on_sheet_number_changed)
        self.r_sheet_dpi.connect('notify::selected', self.on_pdf_page_changed)

        self.remeasure_row = remeasure = Adw.ActionRow(
            title="Registration marks",
            subtitle="Check again after changing the layout or marks.")
        self.measure_button = Gtk.Button(label="Check PDF Marks", valign=Gtk.Align.CENTER)
        self.measure_button.connect("clicked", lambda *_: self.measure_sheet())
        remeasure.add_suffix(self.measure_button)
        g.add(remeasure)
        page.add(g)

        self.sheet_result_group = g2 = Adw.PreferencesGroup(title="PDF registration check")
        self.sheet_result = CheckResultRow("Not checked")
        self.sheet_result.set_colorblind(self.preview.colorblind)
        self.colorblind_toggle.connect('toggled', lambda toggle: self.sheet_result.set_colorblind(toggle.get_active()))
        g2.add(self.sheet_result)
        self.sheet_marks_expander = Adw.ExpanderRow(title="Mark coordinates", visible=False)
        self.sheet_marks_details = Adw.ActionRow(title="", subtitle="")
        self.sheet_marks_details.set_subtitle_lines(0)
        self.sheet_marks_expander.add_row(self.sheet_marks_details)
        g2.add(self.sheet_marks_expander)
        self.scan_result = Adw.ActionRow(title="Last cutter scan")
        self.scan_result.set_subtitle_lines(0)
        self.scan_result.set_use_markup(False)
        self.scan_result.set_visible(False)
        copy_scan_btn = Gtk.Button(label="Copy Details", valign=Gtk.Align.CENTER)
        copy_scan_btn.set_tooltip_text("Copy the last cutter scan details.")
        copy_scan_btn.connect("clicked", lambda *_: self._copy_scan_details())
        troubleshoot_scan_btn = Gtk.Button(label="Troubleshoot…", valign=Gtk.Align.CENTER)
        troubleshoot_scan_btn.connect("clicked", lambda *_: self.troubleshoot_cut(REGISTRATION_PROBLEM))
        self.scan_result.add_suffix(copy_scan_btn)
        self.scan_result.add_suffix(troubleshoot_scan_btn)
        g2.add(self.scan_result)

        page.add(g2)
        advanced, self.sheet_advanced = disclosure(page.controls, "More Sheet Options")
        pdf_options = Adw.PreferencesGroup(title="PDF check")
        pdf_options.add(self.r_sheet_dpi)
        advanced.append(pdf_options)

        self.update_sheet_controls()
        self.stack.add_titled(page, "sheet", "Printed Sheet")

    def add_advanced_cut_settings(self, advanced):
        """Blade, Overcut and Cut Order, the first groups of More Cut Options."""
        blade = Adw.PreferencesGroup(title="Blade", description=GROUP_HELP["Blade"])
        self.send_sliders, self.send_rows = getattr(self, "send_sliders", {}), getattr(self, "send_rows", {})
        row, self.r_acceleration, slider = self._slider_row("acceleration", "Acceleration", -1, 3, -1,
                                                            self.on_changed)
        self.send_sliders["acceleration"], self.send_rows["acceleration"] = slider, row
        blade.add(row)
        self.r_diameter = _spin("Tool Offset (mm)", 0, 2.3, 0.9, 0.05, 2)
        blade.add(self.r_diameter)
        advanced.append(blade)

        # Each blade's own kerf, kept in the settings file. A tool holder cuts with its
        # blade's unless Kerf in Cut Settings overrides it.
        blade_kerf = Adw.PreferencesGroup(title=KERF_NAMES["blade_kerf"])
        self.blade_kerf_rows = {}
        for key, name in tooling.BLADE_TYPES.items():
            row = _spin(f"{name} (mm)", 0, kerf_mod.MAX_WIDTH_MM, self.blade_kerf_table.get(key, 0.0), 0.05, 2)
            row.set_tooltip_text(KERF_HELP["blade_kerf"])
            row.connect("notify::value", self.on_blade_kerf, key)
            self.blade_kerf_rows[key] = row
            blade_kerf.add(row)
        self.r_kerf_join = _combo(KERF_NAMES["kerf_join"], list(KERF_JOIN_LABELS.values()),
                                  list(KERF_JOIN_LABELS).index(self.kerf_state.join))
        self.r_kerf_limit = _spin(KERF_NAMES["kerf_limit"], 1, 100, self.kerf_state.limit, 0.5, 2)
        self.r_kerf_join.set_tooltip_text(KERF_HELP["kerf_join"])
        self.r_kerf_limit.set_tooltip_text(KERF_HELP["kerf_limit"])
        self.r_kerf_join.connect("notify::selected", self.on_kerf_corners)
        self.r_kerf_limit.connect("notify::value", self.on_kerf_corners)
        blade_kerf.add(self.r_kerf_join)
        blade_kerf.add(self.r_kerf_limit)
        advanced.append(blade_kerf)

        overcut = Adw.PreferencesGroup(title="Overcut", description=GROUP_HELP["Overcut"])
        self.r_software_overcut = _switch("Software Overcut", True)
        self.r_corners = _switch("Point Overcut", False)
        self.r_corner_start = _spin("Start Point Overcut (mm)", 0, 0.9, 0.1, 0.1, 1)
        self.r_corner_end = _spin("End Point Overcut (mm)", 0, 0.9, 0.1, 0.1, 1)
        self.r_overcut = _spin("Seam Overcut (mm)", 0, 1000, 0, 0.1, 2)
        for row in (self.r_software_overcut, self.r_corners, self.r_corner_start, self.r_corner_end, self.r_overcut):
            overcut.add(row)
        advanced.append(overcut)

        order = Adw.PreferencesGroup(title="Cut Order", description=GROUP_HELP["Cut Order"])
        self.r_path_order = _combo("Cut Order Sorting", list(toolpath.PATH_ORDERS.values()))
        self.r_interiors = _switch("Sort Interior Contours First", False)
        self.r_delicate = _switch("Delicate Media Path", False)
        self.r_pass_order = _combo("Pass order", list(toolpath.PASS_ORDERS.values()))
        self.r_alternate = _switch("Alternate pass direction", False)
        for row in (self.r_path_order, self.r_interiors, self.r_delicate, self.r_pass_order, self.r_alternate):
            order.add(row)
        advanced.append(order)

        for row in (self.r_path_order, self.r_pass_order):
            row.connect("notify::selected", self.on_changed)
        for r in (self.r_corners, self.r_alternate, self.r_interiors, self.r_delicate, self.r_software_overcut):
            r.connect("notify::active", self.on_changed)
        for r in (self.r_diameter, self.r_corner_start, self.r_corner_end, self.r_overcut):
            r.connect("notify::value", self.on_changed)

    def add_weed_settings(self, advanced):
        """Weed Settings, with the choice of when its values show inside the group."""
        self.weed_group = Adw.PreferencesGroup(title="Weed Settings", description=GROUP_HELP["Weed Settings"])
        modes = ["Auto", "Always", "Never"]
        preferred = config.load_settings().get("show_weed_settings")
        self.r_show_weed = _combo("Show Weed Settings", modes, modes.index(preferred) if preferred in modes else 0)
        self.r_show_weed.connect("notify::selected", self.on_show_weed_settings)
        self.r_weed_border = _spin("Weed Border Padding (mm)", 0, 1000, 0, 0.5, 2,
                                   subtitle="Positive padding adds a cut border")
        self.r_weed_lines = _combo("Weed Lines", list(toolpath.WEED_LINES.values()))
        for row in (self.r_show_weed, self.r_weed_border, self.r_weed_lines):
            self.weed_group.add(row)
        self.r_weed_lines.connect("notify::selected", self.on_changed)
        self.r_weed_border.connect("notify::value", self.on_changed)
        advanced.append(self.weed_group)

    def _page_cut(self):
        self.send_page = page = ControlPage()
        normal = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.add(normal)
        cutter_names = [d.name for d in graphtec.DEVICES]
        self.r_cutter = _combo("Resolved cutter", cutter_names, cutter_names.index(presets.DEFAULT_CUTTER))
        self.r_cutter.connect("notify::selected", self.on_material_cutter_changed)
        self.r_cutter.connect("notify::selected", self.on_changed)
        self.send_modes = Adw.PreferencesGroup(title="Send by")
        self.r_send_mode = _combo("Mode", ["Standard", "Line", "Fill", "Layer"])
        self.r_send_mode.set_tooltip_text("Use one set of cut settings, or assign settings by color or layer.")
        self.r_send_mode.connect("notify::selected", self.on_changed)
        self.send_modes.add(self.r_send_mode)
        self.send_groups = Adw.PreferencesGroup(
            title="Cut groups", description="Choose which groups to cut and in what order.")

        self.registration_group = g = Adw.PreferencesGroup(title="Registration")
        self.r_register = _switch("Scan for printed marks", True)
        self.r_auto = _switch("Find marks automatically", True)
        g.add(self.r_register)
        g.add(self.r_auto)
        offsets_expander = Adw.ExpanderRow(title="Scan and Start Offsets")
        scan_right, scan_down = config.scan_offset()
        self.r_scan_right = _spin(SCAN_OFFSET_NAMES["right"], *graphtec.SCAN_OFFSET_MM, scan_right, 0.5, 2)
        self.r_scan_down = _spin(SCAN_OFFSET_NAMES["down"], *graphtec.SCAN_OFFSET_MM, scan_down, 0.5, 2)
        for key, row in (("right", self.r_scan_right), ("down", self.r_scan_down)):
            row.set_tooltip_text(SCAN_OFFSET_HELP[key])
            row.connect("notify::value", self.on_scan_offset_changed)
            offsets_expander.add_row(row)
        # Shown while scanning is on too: test cuts and calibration distance lines still use them.
        self.start_shift_rows = {}
        for key, saved, span in zip(("right", "down", "min_y"), self._saved_start_shift(),
                                    (graphtec.START_OFFSET_MM, graphtec.START_OFFSET_MM, graphtec.MIN_START_Y_MM)):
            row = _spin(START_SHIFT_NAMES[key], *span, saved, 0.5, 2)
            row.set_tooltip_text(START_SHIFT_HELP[key])
            row.connect("notify::value", self.on_start_shift_changed)
            offsets_expander.add_row(row)
            self.start_shift_rows[key] = row
        g.add(offsets_expander)
        self.scan_button = Gtk.Button(label="Test Registration")
        self.scan_button.set_valign(Gtk.Align.CENTER)
        self.scan_button.set_tooltip_text("Scan the marks without cutting.")
        self.scan_button.connect("clicked", lambda *_: self.on_cut(scan_only=True))
        self.corner_button = Gtk.Button(label="Corner Test Cut…", valign=Gtk.Align.CENTER)
        self.corner_button.set_tooltip_text("Cut one 3 mm square in a clear corner.")
        self.corner_button.connect("clicked", lambda *_: self.on_cut(corner=True))
        registration_test = Adw.ActionRow(title="Registration scan")
        registration_test.add_suffix(self.scan_button)
        g.add(registration_test)
        self.registration_test = registration_test
        corner_test_row = Adw.ActionRow(title="Small test cut")
        corner_test_row.add_suffix(self.corner_button)
        g.add(corner_test_row)
        self.r_register.connect("notify::active", self.on_changed)
        self.r_auto.connect("notify::active", self.on_changed)

        self.send_cutter_group = g2 = Adw.PreferencesGroup(title="Cutter")
        self.refresh_cutters_button = scan = Gtk.Button(label="Refresh Cutters")
        scan.connect("clicked", self._scan_bluetooth)
        self.check_cutter_status = Gtk.Button(label="Check Status", valign=Gtk.Align.CENTER)
        self.check_cutter_status.connect("clicked", self.on_refresh_status)
        self.calibrate_button = Gtk.Button(label="Calibrate…", valign=Gtk.Align.CENTER,
                                           tooltip_text="Adjust cut offset and distance.")
        self.calibrate_button.connect("clicked", lambda *_: self.open_machine_calibration())
        # Beside the title, wrapping onto more lines in the Send tab's width.
        cutter_actions = wrapping_row(scan, self.check_cutter_status, self.calibrate_button)
        cutter_actions.set_halign(Gtk.Align.END)
        g2.set_header_suffix(cutter_actions)
        self.r_send_cutter = _combo("Cutter model", list(cutters.MODELS.values()))
        self.r_send_cutter.connect("notify::selected", self.on_send_cutter)
        g2.add(self.r_send_cutter)
        normal.prepend(g2)
        self.r_connection = _combo("Connection method", ["Automatic", *bluetooth.BLUETOOTH_MODES.values()])
        self.r_connection.set_tooltip_text(
            "Automatic scans USB and Bluetooth. Select a Bluetooth mode to connect manually.")
        self.r_bluetooth = _combo("Selected cutter", ["Select a cutter"])
        # The value as the subtitle: "Silhouette Cameo 4 · USB 1:2" is cut off beside the title.
        self.r_bluetooth.set_use_subtitle(True)
        self.r_bluetooth_id = Adw.EntryRow(title="Bluetooth identifier")
        self.r_bluetooth_channel = _spin("Channel", 1, 30, 1, 1, 0)
        self.r_bluetooth_channel.set_tooltip_text("Default Bluetooth Classic channel is 1.")
        self._bluetooth_devices = []
        self._usb_devices = {}
        self._wireless_choices = {}
        self._wireless_scanning = False
        self._search_pending = False
        self.preferred_endpoint = None
        self.verified_wireless = None
        self._startup_wireless_autoconnect = True
        self.endpoint_changed_id = self.r_bluetooth.connect("notify::selected", self.select_detected)
        g2.add(self.r_bluetooth)
        self.connection_status = Adw.ActionRow(title="Cutter status")
        self.connection_status.set_subtitle_lines(0)
        self.connection_status.set_use_markup(False)  # errors may contain "<" or "&"
        # Offered only while no cutter is available, as in Silhouette Studio.
        self._manual_scanning = False
        self.scan_cutters_button = Gtk.Button(label=cutters.SCAN_LABEL, valign=Gtk.Align.CENTER,
                                              css_classes=["suggested-action"], visible=False)
        self.scan_cutters_button.connect("clicked", self.on_scan_cutters)
        self.connection_status.add_suffix(self.scan_cutters_button)
        self._usb_access_needed = False
        self._setting_up_usb = False
        self.usb_access_button = Gtk.Button(label=linux_usb.action_label(), valign=Gtk.Align.CENTER,
                                            css_classes=["suggested-action"], visible=False)
        self.usb_access_button.connect("clicked", self.setup_usb_access)
        self.connection_status.add_suffix(self.usb_access_button)
        g2.add(self.connection_status)
        self.r_connection.connect("notify::selected", self.on_connection_changed)
        self.on_connection_changed()
        self.r_bluetooth_id.connect("changed", self.on_connection_target_changed)
        self.r_bluetooth_channel.connect("notify::value", self.on_connection_target_changed)
        normal.append(self.send_modes)
        normal.append(self.send_groups)
        self.cut_settings = self.cut_settings_group()
        normal.append(self.cut_settings)
        normal.append(g)
        advanced, self.send_advanced = disclosure(normal, "More Cut Options")
        self.add_advanced_cut_settings(advanced)
        media = Adw.PreferencesGroup(title="Feed and Mat", description=GROUP_HELP["Feed and Mat"])
        self.r_mat = _combo("Cutting mat", list(graphtec.MAT_OPTIONS.values()))
        self.r_end_position = _combo("After cutting", [AFTER_CUTTING[key] for key in graphtec.END_POSITIONS])
        self.r_feed = _spin("Feed Distance (mm)", 0, max(d.length_mm for d in graphtec.DEVICES),
                            0, 0.5, 2, subtitle="Distance beyond the farthest cut")
        for row in (self.r_mat, self.r_end_position):
            media.add(row)
            row.connect("notify::selected", self.on_changed)
        media.add(self.r_feed)
        self.r_feed.connect("notify::value", self.on_changed)
        advanced.append(media)
        self.add_weed_settings(advanced)
        bluetooth_options = Adw.PreferencesGroup(title="Connection", description=GROUP_HELP["Connection"])
        bluetooth_options.add(self.r_connection)
        bluetooth_options.add(self.r_bluetooth_id)
        bluetooth_options.add(self.r_bluetooth_channel)
        advanced.append(bluetooth_options)
        self.material_library_group()

        self.guide_view = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, visible=False)
        page.add(self.guide_view)
        guide = Adw.PreferencesGroup(title="Dial In a Material", description=starting_guide.GUIDE_TEXT)
        self.guide_shape = _combo("Test shape", list(testcut.TEST_SHAPES.values()))
        self.guide_size = _combo("Sample size", list(starting_guide.SAMPLE_SIZES.values()))
        for field in (self.guide_shape, self.guide_size):
            field.set_tooltip_text("Changing sample settings after a cut selects a new spot.")
            guide.add(field)
        self.guide_shape_id = self.guide_shape.connect("notify::selected", self.on_guide_sample)
        self.guide_size_id = self.guide_size.connect("notify::selected", self.on_guide_sample)
        self.guide_spot_selector = _spin("Test spot", 1, 999, 1, 1, 0)
        self.guide_spot_selector.set_tooltip_text("Select a spot here or in the preview.")
        self.guide_spot_selector.connect("notify::value", self.on_guide_spot_selected)
        guide.add(self.guide_spot_selector)
        self.add_guide_slots(guide)
        self.guide_status = Adw.ActionRow(title="Spot 1")
        self.guide_status.set_subtitle_lines(0)
        guide.add(self.guide_status)
        self.guide_history = Adw.ActionRow(title="Pass counts by spot")
        self.guide_history.set_subtitle_lines(0)
        guide.add(self.guide_history)
        self.guide_retry, self.guide_confirm_pass = self.guide_buttons(
            guide,
            ("Retry Spot", self.on_guide_retry),
            ("Count Pass", self.on_guide_confirm_pass),
        )
        self.guide_retry.set_tooltip_text("Unlock this spot to retry.")
        self.guide_confirm_pass.set_tooltip_text("Record the last pass and continue.")
        self.guide_recovery_row = self.guide_retry.get_parent()
        self.guide_recovery_row.set_visible(False)
        self.guide_slot_choice = _combo("Cut with", ["Cut Settings A", "Cut Settings B"])
        self.guide_slot_choice.set_tooltip_text("Settings for the next pass.")
        self.guide_slot_choice.connect("notify::selected", lambda *_: self.use_guide_slot())
        guide.add(self.guide_slot_choice)
        self.guide_batch_passes = _spin("Passes to cut", 1, starting_guide.MAX_JOB_PASSES, 1, 1, 0)
        self.guide_batch_passes.set_tooltip_text("Passes per run on this spot.")
        self.guide_batch_passes_id = self.guide_batch_passes.connect("notify::value", self.on_guide_batch_changed)
        guide.add(self.guide_batch_passes)
        self.guide_next = self.guide_button(guide, "Next Spot", self.on_guide_next)
        self.guide_use, self.guide_apply = self.guide_buttons(
            guide, ("Use Tested Settings…", self.on_guide_use), ("Use Starting Settings", self.on_guide_start))
        self.guide_view.append(guide)
        extras, _expander = disclosure(self.guide_view, "Test Options")
        tips = Adw.PreferencesGroup(title="Test sheet")
        self.guide_registration = Adw.SwitchRow(title="Use Registration Marks", active=self.guide.registered)
        self.guide_registration.connect("notify::active", self.change_guide_registration)
        tips.add(self.guide_registration)
        self.guide_marked_sheet = self.guide_button(tips, "Save Marked Test Sheet…", self.save_guide_marked_sheet)
        self.guide_reset = self.guide_button(tips, "New Test Sheet", self.on_guide_reset)
        extras.append(tips)
        help_group = Adw.PreferencesGroup(title="Troubleshooting")
        self.guide_outcome = _combo("Optional symptom", list(starting_guide.OUTCOMES.values()))
        self.guide_outcome.connect("notify::selected", self.on_guide_outcome)
        help_group.add(self.guide_outcome)
        self.guide_advice = Adw.ActionRow(title="What to try next")
        self.guide_advice.set_subtitle_lines(0)
        help_group.add(self.guide_advice)
        detail = Adw.ActionRow(title="One change at a time", subtitle=starting_guide.TUNING_TIPS)
        detail.set_subtitle_lines(0)
        help_group.add(detail)
        self.guide_button(help_group, "Troubleshoot a Cut…", self.troubleshoot_cut)
        extras.append(help_group)

        self.build_machine_calibration()

        # For cutters that cannot store a calibration: collapsed inside Calibrate Cutter, matching Qt.
        sw_group = Adw.PreferencesGroup()
        sw_row = Adw.ExpanderRow(title="Software Offset",
                                 subtitle=MACHINE_CALIBRATION["software_offset_hint"])
        dx, dy = config.cut_offset()
        self.r_cal_x = _spin("X (mm)", -5, 5, dx, 0.05, 2, subtitle="+ moves cuts right, − moves left.")
        self.r_cal_y = _spin("Y (mm)", -5, 5, dy, 0.05, 2, subtitle="+ moves cuts down, − moves up.")
        sw_row.add_row(self.r_cal_x)
        sw_row.add_row(self.r_cal_y)
        save_cal = Adw.ActionRow(title="Save offset")
        cal_btn = Gtk.Button(label="Save Software Offset")
        cal_btn.set_valign(Gtk.Align.CENTER)
        cal_btn.connect("clicked", self.on_save_calibration)
        save_cal.add_suffix(cal_btn)
        sw_row.add_row(save_cal)
        sw_group.add(sw_row)
        self.calibration_box.append(sw_group)
        protect_settings_wheel(sw_group)
        for r in (self.r_cal_x, self.r_cal_y):
            r.connect("notify::value", self.on_changed)

        gtest = Adw.PreferencesGroup(
            title="Test-Cut Matrix",
            description="Test multiple settings on one blank sheet.")
        self.r_test_shape = _combo("Shape", list(testcut.TEST_SHAPES.values()))
        gtest.add(self.r_test_shape)
        self.r_test_force = Adw.EntryRow(title="Force values")
        self.r_test_force.set_text("25,29,33")
        self.r_test_passes = Adw.EntryRow(title="Pass counts")
        self.r_test_passes.set_text("1,2,3,4")
        gtest.add(self.r_test_force)
        gtest.add(self.r_test_passes)
        test_row = Adw.ActionRow(
            title="Cut a test sheet",
            subtitle="Registration off; load a blank offcut.")
        test_btn = Gtk.Button(label="Test Cut…")
        test_btn.set_valign(Gtk.Align.CENTER)
        test_btn.connect("clicked", self.on_test_cut)
        test_row.add_suffix(test_btn)
        gtest.add(test_row)
        extras.append(gtest)   # a material test, so it sits with Dial In a Material

        self.stack.add_titled(page, "cut", "Cut Job")

    def cut_settings_group(self):
        group = Adw.PreferencesGroup(title="Cut Settings", css_classes=["scc-cut-settings"])
        _install_cut_settings_css(self.get_display())
        self.material_guide = Gtk.Button(label="Dial In a Material…", valign=Gtk.Align.CENTER)
        self.material_guide.connect("clicked", self.open_material_guide)
        group.set_header_suffix(self.material_guide)
        self.r_holder = _spin("Tool Holder", 1, 2, 1)
        self.r_holder.connect("notify::value", self.on_changed)
        self.send_holder_buttons = self.tool_holder_picker(group)
        self.r_tool_selection = _combo("Blade", ["Detect automatically"])
        self.r_tool_selection.set_tooltip_text(
            "Override detected blade type.")
        self.tool_picker_choices = ("",)
        self.tool_picker_id = self.r_tool_selection.connect("notify::selected", self.on_tool_selection)
        group.add(self.r_tool_selection)
        # The lowest value is "Blade's kerf": this holder cuts with the kerf saved for its blade.
        # The line under the title says where the holder's kerf comes from.
        self.r_kerf = _spin(KERF_NAMES["kerf"], KERF_FROM_BLADE, kerf_mod.MAX_WIDTH_MM, KERF_FROM_BLADE, 0.05, 2)
        _special_value(self.r_kerf, KERF_FROM_BLADE, KERF_FROM_BLADE_TEXT)
        self.r_kerf.set_tooltip_text(KERF_HELP["kerf"])
        self.kerf_id = self.r_kerf.connect("notify::value", self.on_kerf)
        group.add(self.r_kerf)
        choices = config.ordered_preset_choices(presets.all_presets())
        self._preset_names = [name for name, _ in choices]
        labels = [label for _, label in choices]
        # Open on the material used last, when it still exists.
        last = config.load_settings().get("last_preset")
        chosen = last if isinstance(last, str) and last in self._preset_names else config.DEFAULT_PRESET
        default = self._preset_names.index(chosen) if chosen in self._preset_names else 0
        self.r_preset = _combo("Material", labels, default)
        self.favorite_preset_btn = Gtk.ToggleButton(label="☆", valign=Gtk.Align.CENTER, css_classes=["flat"])
        self.favorite_preset_btn.set_tooltip_text("Pin material to top of list")
        self.favorite_preset_btn.update_property([Gtk.AccessibleProperty.LABEL], ["Favorite material"])
        self.favorite_preset_id = self.favorite_preset_btn.connect("toggled", self.on_toggle_preset_favorite)
        self.r_preset.add_suffix(self.favorite_preset_btn)
        self.preset_changed_id = self.r_preset.connect("notify::selected", self.on_preset)
        group.add(self.r_preset)
        # Its own row, so a long provenance never truncates the material's name.
        self.material_note = Gtk.Label(xalign=0, wrap=True, selectable=True, css_classes=["dim-label", "caption"],
                                       margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        self.material_note_row = Adw.PreferencesRow(child=self.material_note, activatable=False, selectable=False)
        group.add(self.material_note_row)
        # An action row with the check as its prefix, so the title lines up with the rows around it.
        self.r_preset_tested = Gtk.CheckButton(valign=Gtk.Align.CENTER)
        self.r_preset_tested.set_tooltip_text("Suppress untested-material warning for this material.")
        self.preset_tested_id = self.r_preset_tested.connect("notify::active", self.on_toggle_preset_tested)
        self.preset_tested_row = Adw.ActionRow(title="Tested on this stock", activatable_widget=self.r_preset_tested)
        self.preset_tested_row.add_prefix(self.r_preset_tested)
        self.r_preset_tested.bind_property("sensitive", self.preset_tested_row, "sensitive",
                                           GObject.BindingFlags.SYNC_CREATE)
        self.send_sliders, self.send_rows = getattr(self, "send_sliders", {}), getattr(self, "send_rows", {})
        for field, title, low, high, value in (
                ("force", "Force", 1, 40, 30), ("speed", "Speed", 1, 30, 3),
                ("passes", "Passes", 1, graphtec.MAX_PASSES, 3), ("depth", "Blade depth", -1, 10, 7)):
            row, precision, slider = self._slider_row(field, title, low, high, value, self.on_changed,
                                                      inline=field == "passes")
            group.add(row)
            setattr(self, f"r_{field}", precision)
            self.send_sliders[field] = slider
            self.send_rows[field] = row
            if field == "passes":
                slider.set_visible(False)
            elif field == "depth":
                self.add_depth_control(precision, slider)
        self.range_warning = Gtk.Label(xalign=0, wrap=True, css_classes=["warning", "caption"],
                                       margin_top=4, margin_bottom=6, margin_start=12, margin_end=12)
        self.range_warning_row = Adw.PreferencesRow(child=self.range_warning, activatable=False,
                                                    selectable=False, visible=False)
        group.add(self.range_warning_row)
        self.pass_stages = ()
        self.connect("notify::focus-widget", lambda *_: self.settle_stage_depths())
        self._stage_rows_key = self._stage_rows_layout = None
        self._stages_expanded = False
        self.stage_row_buttons = []
        self.stage_toggle_button = None
        self.staged_passes_button = Gtk.Button(label="Staged Passes…", halign=Gtk.Align.START)
        self.staged_passes_button.set_tooltip_text(CONTROL_HELP["staged_passes"])
        self.staged_passes_button.connect("clicked", self.open_staged_passes)
        stages_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                             margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
        stages_box.append(self.staged_passes_button)
        self.r_staged_passes = Adw.PreferencesRow(child=stages_box, activatable=False, selectable=False)
        group.add(self.r_staged_passes)
        panel_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                            margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
        panel_header = Gtk.Box(spacing=8)
        self.staged_passes_title = Gtk.Label(xalign=0, hexpand=True, css_classes=["heading"])
        self.edit_stages_button = Gtk.Button(label="Edit…", valign=Gtk.Align.CENTER)
        self.edit_stages_button.set_tooltip_text(CONTROL_HELP["staged_passes"])
        self.edit_stages_button.connect("clicked", self.open_staged_passes)
        panel_header.append(self.staged_passes_title)
        panel_header.append(self.edit_stages_button)
        self.stage_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["stage-list"])
        panel_box.append(panel_header)
        panel_box.append(self.stage_list_box)
        self.staged_passes_panel = panel_box
        self.r_staged_passes_panel = Adw.PreferencesRow(child=panel_box, activatable=False,
                                                        selectable=False, visible=False)
        group.add(self.r_staged_passes_panel)
        # As in Studio's Modify Settings: Line Segment Overcut beside the blade values.
        self.r_lift = Gtk.CheckButton(label="Line Segment Overcut")
        self.r_lift.connect("notify::active", self.on_changed)
        self.r_track = Gtk.CheckButton(label="Track Enhancing")
        self.r_track.connect("notify::active", self.on_changed)
        # Side by side, or one under the other where the Send tab is too narrow for both.
        toggles = wrapping_row(self.r_lift, self.r_track, spacing=16)
        toggles.add_css_class("cut-toggles")
        group.add(Adw.PreferencesRow(child=toggles, activatable=False, selectable=False))
        # One place to choose a material: where it comes from is the Material
        # row's subtitle, and saving the tuned values sits after the values.
        self.save_preset_btn = Gtk.Button(label="Update Preset")
        self.save_preset_btn.connect("clicked", self.on_save_blade_preset)
        self.save_new_preset_btn = Gtk.Button(label="Save as New…")
        self.save_new_preset_btn.connect("clicked", self.on_save_new_preset)
        # Beside the other material actions, shown only for a material that can be deleted or reverted.
        self.delete_preset_btn = Gtk.Button(label="Delete Preset")
        # It names the material, whatever its length: the label shortens instead of widening the tab.
        self.delete_preset_btn.get_child().set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.delete_preset_btn.connect("clicked", self.on_delete_selected_preset)
        # Side by side, or one under the other where the Send tab is too narrow for them.
        saving = wrapping_row(self.save_preset_btn, self.save_new_preset_btn, self.delete_preset_btn,
                              spacing=8, fill=True)
        for side in ('top', 'bottom', 'start', 'end'):
            getattr(saving, 'set_margin_' + side)(6 if side in ('top', 'bottom') else 12)
        self.preset_actions = Adw.PreferencesRow(child=saving, activatable=False, selectable=False)
        group.add(self.preset_actions)
        # It silences a warning, so it follows the actions instead of sitting among the values.
        group.add(self.preset_tested_row)
        return group

    def material_library_group(self):
        """The material import and restore buttons; their commands are in the File menu."""
        library = Adw.PreferencesGroup(title="Material library")
        self.import_csv_btn = Gtk.Button(label="Import CSV…")
        self.import_csv_btn.connect("clicked", self.on_choose_material_csv)
        self.import_folder_btn = Gtk.Button(label="Import Folder…")
        self.import_folder_btn.connect("clicked", lambda *_: self.on_choose_material_csv(folder=True))
        self.restore_materials_btn = Gtk.Button(label="Restore Defaults…")
        self.restore_materials_btn.connect("clicked", self.on_restore_default_materials)
        for buttons in ((self.import_csv_btn, self.import_folder_btn), (self.restore_materials_btn,)):
            # Side by side, or one under the other where the Send tab is too narrow for both.
            row = wrapping_row(*buttons, spacing=8, fill=True)
            for side in ('top', 'bottom', 'start', 'end'):
                getattr(row, 'set_margin_' + side)(6 if side in ('top', 'bottom') else 12)
            library.add(Adw.PreferencesRow(child=row, activatable=False, selectable=False))
        return library

    def tool_holder_picker(self, group):
        row = Gtk.Box(css_classes=["linked", "holder-tabs"], homogeneous=True)
        buttons = {}
        for slot in (1, 2):
            tab = Gtk.ToggleButton(label=f"Tool Holder {slot}", active=slot == int(self.r_holder.get_value()),
                                   tooltip_text=CONTROL_HELP["holder"])
            if slot == 2:
                tab.set_group(buttons[1])
            tab.connect("toggled", lambda widget, number=slot: self.r_holder.set_value(number)
                        if widget.get_active() else None)
            row.append(tab)
            buttons[slot] = tab
        slot_row = Adw.PreferencesRow(child=row, activatable=False, selectable=False)
        group.add(slot_row)
        return buttons

    def add_control_help(self):
        for field, row in {
            "force": self.r_force, "speed": self.r_speed, "passes": self.r_passes, "depth": self.r_depth,
            "holder": self.r_holder, "acceleration": self.r_acceleration, "blade_diameter_mm": self.r_diameter,
            "lift_head": self.r_lift, "sharpen_corners": self.r_corners, "corner_start_mm": self.r_corner_start, "corner_end_mm": self.r_corner_end,
            "track_enhancing": self.r_track, "path_order": self.r_path_order, "pass_order": self.r_pass_order,
            "interior_first": self.r_interiors, "delicate_media": self.r_delicate, "overcut_mm": self.r_overcut,
            "software_overcut": self.r_software_overcut, "alternate_direction": self.r_alternate,
            "weed_border_mm": self.r_weed_border, "weed_lines": self.r_weed_lines,
            "registration": self.r_register, "auto_search": self.r_auto, "mark_inset_mm": self.r_inset, "separate_insets": self.r_separate,
            "mark_length_mm": self.r_length, "mark_thickness_mm": self.r_thickness, "bleed_mm": self.r_bleed,
            "mat": self.r_mat, "end_position": self.r_end_position, "end_feed_mm": self.r_feed,
        }.items():
            row.set_tooltip_text(CONTROL_HELP[field])
        self.r_show_weed.set_tooltip_text(WEED_VISIBILITY_HELP)
        for field, slider in self.send_sliders.items():
            slider.set_tooltip_text(CONTROL_HELP[field])
        # In More Cut Options every setting also shows what it does, as its row's subtitle.
        for field, row in (("acceleration", self.send_rows["acceleration"]), ("blade_diameter_mm", self.r_diameter),
                           ("software_overcut", self.r_software_overcut), ("sharpen_corners", self.r_corners),
                           ("corner_start_mm", self.r_corner_start), ("corner_end_mm", self.r_corner_end),
                           ("overcut_mm", self.r_overcut), ("path_order", self.r_path_order),
                           ("interior_first", self.r_interiors), ("delicate_media", self.r_delicate),
                           ("pass_order", self.r_pass_order), ("alternate_direction", self.r_alternate),
                           ("mat", self.r_mat), ("end_position", self.r_end_position), ("end_feed_mm", self.r_feed),
                           ("weed_border_mm", self.r_weed_border), ("weed_lines", self.r_weed_lines)):
            row.set_subtitle(CONTROL_HELP[field])
        self.r_show_weed.set_subtitle(WEED_VISIBILITY_HELP)
        self.r_connection.set_subtitle(CONNECTION_HELP)

    def on_toolpath_view_changed(self, toggle):
        on = toggle.get_active()
        if not on:
            self.toolpath_bar.pause()
        self.preview.set_toolpath_view(on)
        self.toolpath_bar.set_visible(on and not self.tuning)
        if not self.preview.test_placement:
            self.preview_title.set_label("Tool Path preview (simulated)" if on else "Sheet preview")

    def design_unit(self):
        return self.design.unit if self.design is not None else config.load_design_ui()["units"]

    def set_design_unit(self, unit):
        """The units Design shows: its View › Units menu and Preferences both land here."""
        if self.design is not None:
            self.design.set_unit(unit)
        elif unit != config.load_design_ui()["units"]:
            try:
                config.save_design_ui({"units": unit})
            except OSError as exc:
                self.toast(f'Could not save the units: {exc}')

    def save_preference(self, save, value):
        try:
            save(value)
        except OSError as exc:
            self.toast(f'Could not save preference: {exc}')

    def set_theme(self, name):
        apply_theme(name, self.get_display(), config.text_size())
        try:
            config.save_theme(name)
        except OSError as exc:
            self.toast(f'Could not save the theme: {exc}')

    def set_text_size(self, name):
        apply_theme(config.theme(), self.get_display(), name)
        try:
            config.save_text_size(name)
        except OSError as exc:
            self.toast(f'Could not save the text size: {exc}')

    def open_preferences(self):
        """Edit › Preferences…: the theme, the text size, Design's units and the
        colorblind palette. Each applies and saves as it changes, and each reads
        what the menus and the Preview Options toggle last set."""
        dialog = Adw.PreferencesDialog(title="Preferences")
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup()
        theme = Adw.ComboRow(title="Theme", model=Gtk.StringList.new(list(config.THEMES)))
        theme.set_selected(config.THEMES.index(config.theme()))
        sizes = list(config.TEXT_SIZES)
        text_size = Adw.ComboRow(title=TEXT_SIZE_NAME, subtitle=TEXT_SIZE_HELP, model=Gtk.StringList.new(sizes))
        text_size.set_selected(sizes.index(config.text_size()))
        units = Adw.ComboRow(title="Units", subtitle="What Design measures in",
                             model=Gtk.StringList.new([label for _key, label in UNIT_CHOICES]))
        units.set_selected([key for key, _label in UNIT_CHOICES].index(self.design_unit()))
        colorblind = Adw.SwitchRow(title="Colorblind mode", subtitle=self.colorblind_toggle.get_tooltip_text())
        colorblind.set_active(self.colorblind_toggle.get_active())
        theme.connect("notify::selected", lambda row, _param: self.set_theme(config.THEMES[row.get_selected()]))
        text_size.connect("notify::selected", lambda row, _param: self.set_text_size(sizes[row.get_selected()]))
        units.connect("notify::selected", lambda row, _param: self.set_design_unit(UNIT_CHOICES[row.get_selected()][0]))
        colorblind.connect("notify::active", lambda row, _param: self.colorblind_toggle.set_active(row.get_active()))
        for row in (theme, text_size, units, colorblind):
            group.add(row)
        page.add(group)
        dialog.add(page)
        self.preferences = dialog
        self.preference_rows = {"theme": theme, "text_size": text_size, "units": units, "colorblind": colorblind}
        dialog.present(self)
        return dialog

    def on_colorblind_changed(self, toggle):
        self.preview.set_colorblind(toggle.get_active())
        settings = config.load_settings()
        settings['colorblind_mode'] = toggle.get_active()
        try:
            config.save_settings(settings)
        except OSError as exc:
            self.toast(f'Could not save colorblind preference: {exc}')

    def on_layout_preset(self, *_a):
        if self._suppress:
            return
        selected = self.r_layout_preset.get_selected()
        if selected == 0:
            if layout_presets.is_published(self.imported):
                self.on_clear_artwork()
            return
        profile = tuple(layout_presets.desktop_presets().values())[selected - 1]
        self.clear_bundle()
        options = profile.options()
        was, self._suppress = self._suppress, True
        self.imported = None
        self.job_nest = None
        self.set_matrix_copy(None)
        self.forget_sent_design()
        self.template_shapes = ()
        self.source_kind, self.source_name = sources.CARD, ""
        self.design_mark_shape = None
        self.import_row.set_title(sources.headline(sources.CARD))
        self.import_row.set_subtitle('Using the sheet and card settings below')
        self.r_color.set_model(Gtk.StringList.new(['All colors']))
        self.r_color.set_selected(0)
        self.r_engine.set_selected(0 if options['engine'] == 'scm' else 1)
        self.r_sheet.set_selected(sorted(geometry.SHEETS).index(options['sheet']))
        self.r_card.set_selected(sorted(geometry.CARDS).index(options['card']))
        self.r_orient.set_selected({None: 0, True: 1, False: 2}[options['portrait']])
        self.r_mode.set_selected(0)
        self.r_radius.set_value(options['radius_mm'])
        self.r_pattern.set_selected(0)
        self.r_inset.set_value(options['mark_inset_mm'])
        self.r_separate.set_active(False)
        self.r_length.set_value(options['mark_length_mm'] or 0)
        self.r_thickness.set_value(options['mark_thickness_mm'])
        self.r_bleed.set_value(options['bleed_mm'])
        self.r_skip.set_text('')
        self.r_register.set_active(True)
        self.r_auto.set_active(True)
        self._suppress = was
        if isinstance(profile, layout_presets.PublishedTemplate):
            self.set_artwork(profile.artwork(), profile.name, kind=sources.TEMPLATE)
        else:
            self._update_document_sheet(None)
            self.on_changed()

    def _text(self, row):
        if row is getattr(self, "r_preset", None) and hasattr(self, "_preset_names"):
            idx = row.get_selected()
            if 0 <= idx < len(self._preset_names):
                return self._preset_names[idx]
        model = row.get_model()
        return model.get_string(row.get_selected())

    def options(self, *, holder_profiles=True) -> dict:
        orient = self._text(self.r_orient)
        portrait = {"Best fit": None, "Portrait": True,
                    "Landscape": False}[orient]
        engine = "scm" if self._text(self.r_engine) == "Silhouette Card Maker" \
            else "centered"
        length = self.r_length.get_value()
        send_mode = self._active_send_mode()
        options = dict(
            sheet=self._text(self.r_sheet),
            card=sorted(geometry.CARDS)[self.r_card.get_selected()],
            portrait=portrait,
            engine=engine,
            preset_name=self._text(self.r_preset),
            cutter=self._text(self.r_cutter),
            mode=template.MODES[self.r_mode.get_selected()],
            radius_mm=self.r_radius.get_value(),
            mark_inset_mm=self.r_inset.get_value(),
            mark_insets_mm=(tuple(r.get_value() for r in self.r_side_insets)
                            if self.r_separate.get_active() else None),
            mark_length_mm=(None if length <= 0 else length),
            mark_thickness_mm=self.r_thickness.get_value(),
            pattern=regmarks.PATTERNS[self.r_pattern.get_selected()],
            force=int(self.r_force.get_value()),
            speed=int(self.r_speed.get_value()),
            passes=int(self.r_passes.get_value()),
            depth=(int(self.r_depth.get_value())
                   if self.r_depth.get_sensitive() and self.r_depth.get_value() >= 0 else None),
            manual_depth=self.tool_selection.manual_depth,
            blade_options=self._blade_options(),
            bleed_mm=self.r_bleed.get_value(),
            registration=self.r_register.get_active(),
            auto_search=self.r_auto.get_active(),
            mat=list(graphtec.MAT_OPTIONS)[self.r_mat.get_selected()],
            end_position=list(graphtec.END_POSITIONS)[self.r_end_position.get_selected()],
            end_feed_mm=self.r_feed.get_value() if self.r_end_position.get_selected() == 0 else 0,
            skip=self._skip_indices(),
            offset_mm=(self.r_cal_x.get_value(), self.r_cal_y.get_value()),
            imported=self._selected_artwork() if send_mode == "simple" else self.imported,
            send_mode=send_mode,
            assignments=self._group_assignments() if send_mode != "simple" else (),
            weed_border_mm=self.r_weed_border.get_value() if self.imported else 0,
            weed_lines=(list(toolpath.WEED_LINES)[self.r_weed_lines.get_selected()]
                        if self.imported and self.r_weed_border.get_value() else "none"),
            copies=self.matrix_copy,
            nest=self.job_nest,
        )
        if holder_profiles and send_mode != "simple":
            options["holder_profiles"] = self.holder_state.profiles(*self.current_holder_profile())
        self.kerf_built = options["holder_kerf"] = self.kerf_state.settings(
            self.blade_kerf_table, self.tool_selection, self.detected_tools)
        if options["sheet"] == "Document Size":
            options.update(sheet=config.DEFAULT_SHEET, use_document_page=True)
        if self.design_mark_shape is not None:
            options["mark_square_mm"], options["mark_anchor"] = self.design_mark_shape
        if self.pdf_bundle:
            options.update(self.pdf_bundle.layout, engine='scm', mode=template.ROUNDED,
                           bleed_mm=0, registration=True, skip=(), imported=self.imported)
        return options

    def _active_send_mode(self):
        return list(actions.SEND_MODES)[self.r_send_mode.get_selected()] if self.imported else "simple"

    def _group_assignments(self):
        ordered = sorted(self._send_rows, key=lambda entry: entry[-1].get_value())
        overrides = self._send_overrides if self._active_send_mode() == "layer" else {}
        return tuple(actions.Assignment(key, self._text(profile), holder.get_selected() or None,
                                        overrides.get(key, ()))
                     for key, _row, enabled, profile, holder, _order in ordered if enabled.get_active())

    def _shows_send_modes(self):
        source = self.imported
        if self.tuning or source is None:
            return False
        if self._active_send_mode() != "simple":
            return True
        paths = getattr(source, "paths", None)
        if not isinstance(paths, (tuple, list)):
            return False
        return (len(actions.group_paths(paths, "line")) > 1
                or len(actions.group_paths(paths, "layer")) > 1
                or len(actions.group_paths(paths, "fill")) > 1)

    def _refresh_send_groups(self):
        source = self.imported
        mode = self._active_send_mode()
        self.send_modes.set_visible(self._shows_send_modes())
        self.r_color.set_sensitive(source is not None and mode == "simple" and self.pdf_bundle is None)
        self.send_groups.set_visible(mode != "simple")
        cutter = self._text(self.r_cutter)
        holder_profiles = tuple(actions.HOLDER_SETTINGS.values())
        profiles = (*holder_profiles, *sorted(presets.all_presets(cutter))) if mode != "simple" else ()
        same_source = self._send_source is source
        if same_source and self._send_mode == mode and self._send_profiles == profiles:
            return
        if same_source:
            self._send_choices[self._send_mode] = {
                key: (enabled.get_active(), self._text(profile), holder.get_selected(), order.get_value())
                for key, _row, enabled, profile, holder, order in self._send_rows}
        else:
            self._send_choices.clear()
        for _, row, *_ in self._send_rows:
            self.send_groups.remove(row)
        self._send_rows = []
        self._send_missing = {}
        self._send_source, self._send_mode, self._send_profiles = source, mode, profiles
        if mode == "simple":
            return

        found = actions.group_paths(source.paths, mode)
        choices = self._send_choices.get(mode, self._send_defaults if mode == "layer" else {})
        names = [actions.CURRENT_SETTINGS, *profiles]
        for index, (key, paths) in enumerate(found.items(), 1):
            active, preset_name, slot, position = choices.get(key, (True, names[0], 0, index))
            p_unit = "path" if len(paths) == 1 else "paths"
            extra = (self._send_overrides.get(key) or ()) if mode == "layer" else ()
            missing = "" if preset_name in names else preset_name
            if missing:  # never cut a missing material with other settings unseen
                active = False
                self._send_missing[key] = missing
            row = Adw.ExpanderRow(title=key, use_markup=False, subtitle=" · ".join(   # a layer name may contain "&"
                (f"{len(paths)} {p_unit}", *send_sections.group_notes(extra, missing))), expanded=len(found) <= 4)
            enabled = _switch("Send this group", active)
            preset = _combo("Preset", names, names.index(preset_name) if preset_name in names else 0)
            holder = _combo("Tool Holder", ["Use preset", "1", "2"], slot or 0)
            order = _spin("Send order", 1, len(found), position)
            if missing:
                settle = (lambda *_, key=key, row=row, extra=extra, plain=f"{len(paths)} {p_unit}":
                          self._settle_group_material(key, row, plain, extra))
                enabled.connect("notify::active", settle)
                preset.connect("notify::selected", settle)
            for control, prop in ((enabled, "active"), (preset, "selected"),
                                  (holder, "selected"), (order, "value")):
                row.add_row(control)
                control.connect(f"notify::{prop}", self.on_changed)
                protect_settings_wheel(control)
            self.send_groups.add(row)
            self._send_rows.append((key, row, enabled, preset, holder, order))

    def _settle_group_material(self, key, row, plain, extra):
        """The user has turned on or re-chosen a group whose material was missing: drop the note."""
        if self._send_missing.pop(key, None) is None:
            return
        row.set_subtitle(" · ".join((plain, *send_sections.group_notes(extra))))
        self.refresh_section_summaries()

    def _selected_artwork(self):
        """The imported drawing, narrowed to one line color if chosen."""
        if self.imported is None:
            return None
        choice = self._text(self.r_color)
        if choice == "All colors":
            return self.imported
        return self.imported.only(choice)

    def _skip_indices(self):
        """Parse the skip field, ignoring anything that is not a number."""
        out = []
        for part in self.r_skip.get_text().replace(";", ",").split(","):
            part = part.strip()
            if part.isdecimal():
                out.append(int(part))
        return tuple(sorted(set(out)))

    # ---- rebuilding ---------------------------------------------------
    def on_changed(self, *_a):
        if self._suppress or self.active_job is not None:
            return
        fixed_layout = self.pdf_bundle or layout_presets.is_published(self.imported)
        for control in (self.r_sheet, self.r_orient, self.r_engine, self.r_card, self.r_mode, self.r_radius):
            control.set_sensitive(not fixed_layout)
        device = graphtec.device_by_name(self._text(self.r_cutter))
        self.restore_holder(device)
        self.update_holder_labels()
        self.correct_detected_depth()
        self.r_holder.set_sensitive(device.two_tools)
        self.r_depth.set_sensitive(device.autoblade and (not device.two_tools or self.r_holder.get_value() == 1)
                                   and not self.tool_selection.manual_depth)
        self.settle_stage_depths()
        self._update_staged_passes_ui()
        self.r_acceleration.set_sensitive(device.detects_tools)
        self.r_lift.set_sensitive(device.cameo3_on)
        corner_capable = device.cameo3_on and self.r_diameter.get_value() > 0
        self.r_corners.set_sensitive(corner_capable)
        # Lean panels: a setting's own values show only while it is on.
        for extension in (self.r_corner_start, self.r_corner_end):
            extension.set_visible(corner_capable and self.r_corners.get_active())
        self.r_feed.set_visible(self.r_end_position.get_selected() == 0)
        self.r_auto.set_visible(self.r_register.get_active())
        for row in (self.r_scan_right, self.r_scan_down):
            row.set_visible(self.r_register.get_active() and self.r_auto.get_active())
        self._update_weed_controls()
        self._refresh_send_groups()
        self.job = None
        self.cut_button.set_sensitive(False)
        self.rebuild()
        orientation_changed = self.checked_scm_orientation != layout_presets.is_published(self.imported)
        if self.pdf_bundle and not self.bundle_row_error and self._sheet_token is None:
            self.measure_sheet()
        elif self.pdf_path and not self.pdf_bundle and self.checked_marks is not None and (
                self.checked_marks != (self.job.marks if self.job else None) or orientation_changed):
            self._sheet_token = None
            self.sheet_report = None
            self.checked_marks = None
            self.pdf_check_state = sheet_mod.RegistrationDecision.NONE
            self.preview.set_sheet(None)
            if orientation_changed:
                self.preview.set_pdf()
            self.scan_result.set_visible(False)
            self.sheet_result.show_result(None, 'Registration settings changed', 'Check PDF Marks again.')
            self.update_send_actions()

    def _update_weed_controls(self):
        mode = self._text(self.r_show_weed)
        can_weed = self.imported is not None
        shown = mode == "Always" or (mode == "Auto" and can_weed)
        self.r_weed_border.set_visible(shown)
        self.r_weed_lines.set_visible(shown)
        self.r_weed_border.set_sensitive(can_weed)
        self.r_weed_lines.set_sensitive(can_weed and self.r_weed_border.get_value() > 0)

    def on_show_weed_settings(self, *_args):
        self._update_weed_controls()
        settings = config.load_settings()
        settings["show_weed_settings"] = self._text(self.r_show_weed)
        try:
            config.save_settings(settings)
        except OSError as exc:
            self.toast(f"Could not save Weed Settings visibility. {exc}")

    @staticmethod
    def _slider_row(field, title, low, high, value, changed, *, inline=False):
        """A cut setting as a slider with its exact value beside it, under the setting's name:
        the Send tab is too narrow for all three on one line, so the row wraps as Qt's form
        wraps a long row. `inline` keeps the name beside the value (Passes, whose slider is hidden)."""
        pieces = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        if inline:
            row = Adw.ActionRow(title=title)
            row.add_suffix(pieces)
        else:
            row = Adw.PreferencesRow(title=title, activatable=False, selectable=False)
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                           margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
            body.append(Gtk.Label(label=title, xalign=0, wrap=True))
            # What the setting does, where an action row would show its subtitle (More Cut Options).
            caption = Gtk.Label(xalign=0, wrap=True, visible=False, css_classes=["dim-label", "caption"])
            body.append(caption)
            row.set_subtitle = lambda text, caption=caption: (caption.set_label(text), caption.set_visible(bool(text)))
            row.get_subtitle = caption.get_label
            body.append(pieces)
            row.set_child(body)
        adjustment = Gtk.Adjustment(lower=low, upper=high, value=value, step_increment=1, page_increment=10)
        # Under its name the slider takes what the value leaves, so every slider starts at
        # the same x and, with one width for every value box, ends at the same x too.
        slider = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=adjustment,
                           draw_value=False, hexpand=True)
        slider.set_round_digits(0)      # a drag stops only on the whole numbers the value box shows
        slider.update_property([Gtk.AccessibleProperty.LABEL], [title])
        precision = Gtk.SpinButton(adjustment=adjustment, width_chars=max(map(len, BLADE_VALUE_TEXT.values())))
        precision.update_property([Gtk.AccessibleProperty.LABEL], [f"{title} value"])
        if field in BLADE_VALUE_TEXT:
            _special_value(precision, -1, BLADE_VALUE_TEXT[field])
        precision.bind_property("sensitive", slider, "sensitive", GObject.BindingFlags.SYNC_CREATE)
        precision.connect("value-changed", changed)
        pieces.append(slider)
        pieces.append(precision)
        return row, precision, slider

    def _effective_stages(self):
        return graphtec.CutSettings(
            force=int(self.r_force.get_value()),
            speed=int(self.r_speed.get_value()),
            passes=int(self.r_passes.get_value()),
            depth=int(self.r_depth.get_value()) if self._sends_blade_depth() else None,
            pass_stages=graphtec.stage_depths(self.pass_stages, None) if not self._sends_blade_depth() else self.pass_stages,
        ).stages()

    def _toggle_stages_expanded(self, *_args):
        self._stages_expanded = not self._stages_expanded
        self._update_staged_passes_ui()

    def _make_stage_row(self, index: int, stage, *, show_depth: bool, divider: bool):
        classes = ["stage-row", "has-divider"] if divider else ["stage-row"]
        btn = Gtk.Button(css_classes=classes)
        btn.set_tooltip_text(f"Edit Stage {index + 1}")
        btn.connect("clicked", lambda _btn, i=index: self.open_staged_passes(focus=i))
        row_box = Gtk.Box(spacing=8)
        btn.labels = (Gtk.Label(xalign=0, width_chars=2, css_classes=["stage-index"]),
                      Gtk.Label(xalign=0, hexpand=True, wrap=True),
                      Gtk.Label(xalign=1, css_classes=["stage-passes"]))
        for label in btn.labels:
            row_box.append(label)
        btn.set_child(row_box)
        self._show_stage(btn, index, stage, show_depth=show_depth)
        return btn

    @staticmethod
    def _show_stage(btn, index, stage, *, show_depth):
        for label, text in zip(btn.labels, actions.format_stage_row(index + 1, stage, show_depth=show_depth)):
            label.set_label(text)
        btn.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [actions.format_stage_accessible_label(index + 1, stage, show_depth=show_depth)],
        )

    def _populate_stage_rows(self, stages, *, show_depth: bool):
        if len(stages) <= actions.EXCESS_STAGE_THRESHOLD:
            self._stages_expanded = False
        collapsible = len(stages) > actions.EXCESS_STAGE_THRESHOLD
        key = (stages, show_depth, self._stages_expanded)
        if key == self._stage_rows_key:
            return
        self._stage_rows_key = key
        visible, hidden_count = actions.visible_stage_entries(stages, expanded=self._stages_expanded)
        layout = (tuple(index for index, _stage in visible), hidden_count, self._stages_expanded)
        if layout == self._stage_rows_layout:
            # The same rows with new values. A click on a row can be what sets a typed number, and
            # GTK never returns from that click if its button is removed.
            for btn, (index, stage) in zip(self.stage_row_buttons, visible):
                self._show_stage(btn, index, stage, show_depth=show_depth)
            return
        self._stage_rows_layout = layout
        while (child := self.stage_list_box.get_first_child()) is not None:
            self.stage_list_box.remove(child)
        self.stage_row_buttons = []
        self.stage_toggle_button = None

        def make_toggle():
            label = Gtk.Label(label=actions.staged_passes_toggle_label(hidden_count), xalign=0, hexpand=True)
            toggle = Gtk.Button(child=label, css_classes=["stage-toggle"])
            toggle.connect("clicked", self._toggle_stages_expanded)
            self.stage_toggle_button = toggle
            return toggle

        if hidden_count > 0:
            head = visible[:actions.HEAD_STAGE_COUNT]
            tail = visible[actions.HEAD_STAGE_COUNT:]
            for pos, (index, stage) in enumerate(head):
                btn = self._make_stage_row(index, stage, show_depth=show_depth, divider=pos > 0)
                self.stage_list_box.append(btn)
                self.stage_row_buttons.append(btn)
            self.stage_list_box.append(make_toggle())
            for index, stage in tail:
                btn = self._make_stage_row(index, stage, show_depth=show_depth, divider=True)
                self.stage_list_box.append(btn)
                self.stage_row_buttons.append(btn)
        else:
            for pos, (index, stage) in enumerate(visible):
                btn = self._make_stage_row(index, stage, show_depth=show_depth, divider=pos > 0)
                self.stage_list_box.append(btn)
                self.stage_row_buttons.append(btn)
            if collapsible:
                self.stage_list_box.append(make_toggle())

    def add_depth_control(self, field, slider):
        self.depth_controls.append((field, slider))
        slider.connect("state-flags-changed", self._on_depth_slider_state)

    def _depth_held(self):
        # GTK marks a widget active while the mouse button is down on it.
        return any(slider.get_state_flags() & Gtk.StateFlags.ACTIVE for _field, slider in self.depth_controls)

    def _depth_in_use(self):
        """Whether Blade depth is being set: its slider is held, or it has the focus."""
        focus = self.get_focus()
        return self._depth_held() or (focus is not None and any(
            focus == widget or focus.is_ancestor(widget) for pair in self.depth_controls for widget in pair))

    def settle_stage_depths(self):
        """Stages with no depth follow Blade depth while it is being set, and keep the one it is left at."""
        if self.pass_stages and not self._depth_in_use() and self._sends_blade_depth():
            self.pass_stages = graphtec.stage_depths(self.pass_stages, int(self.r_depth.get_value()))

    def _on_depth_slider_state(self, _slider, previous):
        if previous & Gtk.StateFlags.ACTIVE and not self._depth_held():
            self.on_changed()

    def _update_staged_passes_ui(self):
        staged = bool(self.pass_stages) and not self.tuning
        stages = self._effective_stages() if staged else ()
        varying_depth = actions.stage_has_varying_depth(stages) if staged else False
        for field in ("force", "speed", "passes", "depth"):
            if field in self.send_rows:
                # The depth row is never hidden while it is in use.
                visible = not self.tuning and (
                    not staged or (field == "depth" and (not varying_depth or self._depth_in_use())))
                self.send_rows[field].set_visible(visible)
        if hasattr(self, "r_staged_passes"):
            self.r_staged_passes.set_visible(not self.tuning and not staged)
        if hasattr(self, "r_staged_passes_panel"):
            self.r_staged_passes_panel.set_visible(staged)
            if staged:
                self.staged_passes_title.set_label(
                    actions.staged_passes_summary_title(sum(s.passes for s in stages), len(stages)))
                self._populate_stage_rows(stages, show_depth=varying_depth)

    def open_staged_passes(self, *_args, focus=0):
        from .gtk_staged_passes import StagedPassesDialog
        dialog = StagedPassesDialog(self.current_holder_profile()[1].stages(), self._apply_staged_passes,
                                    focus=focus)
        self._staged_passes_dialog = dialog
        dialog.connect("closed", lambda *_: setattr(self, "_staged_passes_dialog", None))
        dialog.present(self)
        return dialog

    def _apply_staged_passes(self, stages):
        if self._job_locked or self._sending:
            return
        # A late tool detection can switch to Manual while the editor is open.
        if not self._sends_blade_depth():
            stages = tuple(replace(stage, depth=None) for stage in stages)
        previous, self._suppress = self._suppress, True
        try:
            self._load_pass_stages(graphtec.CutSettings().with_stages(stages))
        finally:
            self._suppress = previous
        self.on_changed()

    def _sends_blade_depth(self):
        """Whether the final stage sends a blade depth: an AutoBlade in holder 1, with Blade depth off Manual.
        Asked of the cutter and the values, not of a control's state, which a running job changes."""
        device = graphtec.device_by_name(self._text(self.r_cutter))
        return (device.autoblade and (not device.two_tools or self.r_holder.get_value() == 1)
                and not self.tool_selection.manual_depth and self.r_depth.get_value() >= 0
                and self.r_diameter.get_value() > 0)

    def _blade_options(self):
        acceleration = int(self.r_acceleration.get_value())
        # Stages not yet given a depth (it is still being set) are cut at the one shown, not at the preset's.
        stages = graphtec.stage_depths(
            self.pass_stages, int(self.r_depth.get_value()) if self._sends_blade_depth() else None)
        return dict(holder=int(self.r_holder.get_value()) if self.r_holder.get_sensitive() else 1,
                    acceleration=acceleration if acceleration >= 0 else None,
                    blade_diameter_mm=round(self.r_diameter.get_value(), 2),
                    lift_head=self.r_lift.get_active(), sharpen_corners=self.r_corners.get_active(),
                    corner_start_mm=round(self.r_corner_start.get_value(), 1),
                    corner_end_mm=round(self.r_corner_end.get_value(), 1),
                    path_order=list(toolpath.PATH_ORDERS)[self.r_path_order.get_selected()],
                    pass_order=list(toolpath.PASS_ORDERS)[self.r_pass_order.get_selected()],
                    alternate_direction=self.r_alternate.get_active(),
                    overcut_mm=round(self.r_overcut.get_value(), 2),
                    software_overcut=self.r_software_overcut.get_active(),
                    interior_first=self.r_interiors.get_active(),
                    delicate_media=self.r_delicate.get_active(),
                    track_enhancing=self.r_track.get_active(),
                    pass_stages=stages, light_passes=0, light_force=None, light_speed=None, light_depth=None)

    def current_holder_profile(self):
        preset = presets.get(self._text(self.r_preset), self._text(self.r_cutter))
        settings = replace(preset.cut_settings(), force=int(self.r_force.get_value()),
                           speed=int(self.r_speed.get_value()), passes=int(self.r_passes.get_value()),
                           depth=int(self.r_depth.get_value()) if self._sends_blade_depth() else None,
                           **self._blade_options())
        return preset, settings

    def restore_holder(self, device):
        slot = int(self.r_holder.get_value()) if device.two_tools else 1
        fresh = slot not in self.holder_state.drafts
        saved = None
        if slot != self.holder_state.active:
            # The controls already name the new holder. Keep the old holder's AutoBlade values.
            preset, settings = self.current_holder_profile()
            depth = int(self.r_depth.get_value())
            saved = self.holder_state.switch(slot, preset, replace(
                settings, depth=depth if depth >= 0 else None, pass_stages=self.pass_stages))
        self._suppress = True
        try:
            if saved:
                preset, settings = saved
                if fresh and preset.factory_group:
                    try:
                        preset = presets.for_context(preset, device.name, slot)
                    except ValueError:
                        preset = presets.get(presets.STARTING_NAME, device.name)
                    settings = for_holder(preset.cut_settings(), slot)
                self.refresh_preset_choices(preset.name)
                self._load_blade_settings(settings)
                self._on_select_material_preset()
            self.send_holder_buttons[2].set_sensitive(device.two_tools)
            self.send_holder_buttons[slot].set_active(True)
        finally:
            self._suppress = False

    def _load_pass_stages(self, settings):
        self.pass_stages = settings.stages()[:-1]
        self.r_passes.set_range(1 + sum(stage.passes for stage in self.pass_stages), graphtec.MAX_PASSES)
        self.r_force.set_value(settings.force)
        self.r_speed.set_value(settings.speed)
        self.r_passes.set_value(settings.passes)
        self.r_depth.set_value(-1 if settings.depth is None else settings.depth)

    def _load_blade_settings(self, settings):
        self._load_pass_stages(settings)
        self.r_holder.set_value(settings.holder)
        self.r_acceleration.set_value(-1 if settings.acceleration is None else settings.acceleration)
        self.r_diameter.set_value(settings.blade_diameter_mm)
        self.r_lift.set_active(settings.lift_head)
        self.r_corners.set_active(settings.sharpen_corners)
        self.r_corner_start.set_value(settings.corner_start_mm)
        self.r_corner_end.set_value(settings.corner_end_mm)
        self.r_path_order.set_selected(list(toolpath.PATH_ORDERS).index(settings.path_order))
        self.r_pass_order.set_selected(list(toolpath.PASS_ORDERS).index(settings.pass_order))
        self.r_alternate.set_active(settings.alternate_direction)
        self.r_overcut.set_value(settings.overcut_mm)
        self.r_software_overcut.set_active(settings.software_overcut)
        self.r_interiors.set_active(settings.interior_first)
        self.r_delicate.set_active(settings.delicate_media)
        self.r_track.set_active(settings.track_enhancing)

    def on_save_new_preset(self, *_args):
        entry = Gtk.Entry(placeholder_text="Preset name", activates_default=True)
        dialog = Adw.AlertDialog(heading="Save as New Preset", extra_child=entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("save", "Save")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")
        dialog.connect("response::save", lambda *_: self.on_save_blade_preset(new_name=entry.get_text()))
        dialog.present(self)
        entry.grab_focus()

    def on_save_blade_preset(self, *_a, new_name=None):
        if self._job_locked or self._sending:
            return
        name = self._text(self.r_preset)
        try:
            saved = presets.save_blade_settings(
                name,
                force=int(self.r_force.get_value()), speed=int(self.r_speed.get_value()),
                depth=int(self.r_depth.get_value()) if self._sends_blade_depth() else None,
                passes=int(self.r_passes.get_value()), blade_options=self._blade_options(),
                new_name=new_name, cutter=self._text(self.r_cutter))
        except (OSError, ValueError) as exc:
            self.toast(f"Could not save preset: {exc}")
            return
        if saved is None:
            self.toast("Preset settings are already saved.")
            return
        active_name = new_name.strip() if new_name is not None else name
        self.refresh_preset_choices(active_name)
        self._load_materials()
        self.on_changed()
        self.toast(f"Saved {active_name}.")

    def on_preset(self, *_a):
        name, cutter = self._text(self.r_preset), self._text(self.r_cutter)
        slot = self.holder_state.active
        try:
            p = presets.for_context(presets.get(name, cutter), cutter, slot)
        except ValueError as error:
            self.toast(str(error))
            p = presets.get(presets.STARTING_NAME, cutter)
        if p.name != name:
            index = self._preset_names.index(p.name)
            with self.r_preset.handler_block(self.preset_changed_id):
                self.r_preset.set_selected(index)
        self._on_select_material_preset()
        was = self._suppress
        self._suppress = True
        self._load_blade_settings(for_holder(p.cut_settings(), slot))
        self._suppress = was
        self._remember_preset(p.name)
        self.on_changed()

    def _remember_preset(self, name):
        settings = config.load_settings()
        if settings.get("last_preset") == name:
            return
        settings["last_preset"] = name
        try:
            config.save_settings(settings)
        except OSError as exc:
            self.toast(f"Could not save the material choice: {exc}")

    def refresh_preset_choices(self, name=None):
        name = name or self._text(self.r_preset)
        choices = config.ordered_preset_choices(presets.all_presets(self._text(self.r_cutter)))
        self._preset_names = [preset_name for preset_name, _ in choices]
        labels = [label for _, label in choices]
        if name not in self._preset_names:
            name = config.DEFAULT_PRESET
        with self.r_preset.handler_block(self.preset_changed_id):
            self.r_preset.set_model(Gtk.StringList.new(labels))
            self.r_preset.set_selected(self._preset_names.index(name))

    def rebuild(self):
        if self._suppress or self._building or self.active_job is not None:
            return
        if self.pdf_bundle and self.imported is None:
            self.job = None
            self.preview.set_job(None)
            self.summary_icon.set_state('open')
            self.summary_title.set_label('Cut paths unavailable' if self.bundle_row_error else 'Older cut file')
            self.summary_layout.set_label(self.bundle_row_error or 'Use Sheet → Save Paired Cut File.')
            self.summary_material.set_label('')
            self.summary_note.set_label('' if self.bundle_row_error else
                                        'A newer Print & Cut file includes SVG paths for direct cutting.')
            self.checks.set_text('')
            self.update_send_actions()
            self.banner.set_revealed(False)
            return
        self._building = True
        try:
            opts = self.options()
            if self.r_layout_preset.get_selected() in (0, *self.card_layout_index.values()):
                matched = self.pdf_bundle is None and layout_presets.matching_card_layout(opts)
                self._suppress = True
                try:
                    self.r_layout_preset.set_selected(self.card_layout_index.get(matched, 0))
                finally:
                    self._suppress = False
            j = job_mod.build(**opts)
        except geometry.LayoutImpossible as exc:
            self.job = None
            self.preview.set_job(None)
            self.checks.set_text("")
            self.summary_icon.set_state('problem')
            self.summary_title.set_label('Layout needs attention')
            self.summary_layout.set_label(str(exc))
            self.summary_material.set_label('')
            self.summary_note.set_label('Fix layout errors to continue.')
            self.banner.set_title(str(exc))
            self.banner.set_revealed(True)
            self.update_send_actions()
            self._building = False
            return
        except Exception as exc:              # noqa: BLE001
            self.job = None
            self.preview.set_job(None)
            self.checks.set_text(traceback.format_exc())
            self.summary_icon.set_state('problem')
            self.summary_title.set_label('Could not check the layout')
            self.summary_layout.set_label(str(exc))
            self.summary_material.set_label('')
            self.summary_note.set_label('Open Job details to see the full report.')
            self.banner.set_title(f"Could not build the job: {exc}")
            self.banner.set_revealed(True)
            self.update_send_actions()
            self._building = False
            return

        self.job = j
        self.preview.set_job(j)
        failed_pdf = self.pdf_bundle and self.sheet_report is not None and not self.bundle_checked
        self.summary_icon.set_state('problem' if j.blocked or failed_pdf else 'ok')
        self.summary_title.set_label(
            'Layout needs attention' if j.blocked else
            'PDF registration needs attention' if failed_pdf else 'Layout checked')
        orientation = 'portrait' if j.grid.portrait else 'landscape'
        dimensions = f'{j.grid.sheet_w_mm:g} × {j.grid.sheet_h_mm:g} mm'
        ver_text = confirmation.verification_statement(j)
        # What to do comes first; the verification detail last.
        self.summary_layout.set_label(f'{j.grid.sheet_name} {orientation} · {dimensions}\n{ver_text}')
        caption = send_sections.material_summary(j)
        estimate = config.format_cut_estimate(j, include_paths=True)
        if estimate:
            caption = f"{caption} · {estimate}"
        self.summary_material.set_label(caption)
        self._update_summary_note(j)

        lines = [f"{label}: {value}" for label, value in j.summary()]
        lines.append("")
        for r in j.rows:
            lines.append(f"[{'ok  ' if r.ok else 'FAIL'}] {r.label}: {r.got}")
        for c in j.collisions:
            lines.append(f"[FAIL] collision: {c}")
        for o in j.off_sheet:
            lines.append(f"[FAIL] off sheet: {o}")
        for w in j.warnings:
            lines.append(f"[warn] {w}")
        if j.mask_hints:
            lines.append("")
            lines.append("COVER FOR THE SCAN:")
            for h in j.mask_hints:
                lines.append(f"  {h['text']}")
            lines.append("Uncover before cutting. Run Test Registration to verify marks.")
        self.checks.set_text("\n".join(lines))

        blocked = j.blocked
        if blocked:
            p_unit = "problem" if len(blocked) == 1 else "problems"
            self.banner.set_title(f"{len(blocked)} {p_unit}: {blocked[0]}")
            self.banner.set_revealed(True)
        elif not j.registration:
            self.banner.set_title(
                "Registration is OFF: blade will cut in sheet coordinates (for blank sheets only)")
            self.banner.set_revealed(True)
        else:
            self.banner.set_revealed(False)

        self.follow_send()
        self.update_send_actions()
        self._building = False

    # ---- actions ------------------------------------------------------
    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=5))

    def on_export(self, *_a):
        if self.job is None:
            self.toast("Nothing to export: fix the layout first.")
            return
        j = self.job
        stem = (f"{j.grid.sheet_name.lower()}-{j.grid.card.name}-"
                f"{j.grid.cols}x{j.grid.rows}-"
                f"{'portrait' if j.grid.portrait else 'landscape'}-{j.mode}")
        try:
            written = job_mod.write_templates(j, stem)
        except OSError as exc:
            self.toast(f"Could not write: {exc}")
            return
        f_unit = "file" if len(written) == 1 else "files"
        self.toast(f"Wrote {len(written)} {f_unit} to {config.TEMPLATE_DIR}")

    def on_dump(self, *_a):
        if self.job is None:
            self.toast("Nothing to save yet.")
            return
        stream = self.job.stream

        def chosen(path):
            try:
                pathlib.Path(path).write_bytes(stream)
            except OSError as error:
                self.toast(str(error))
            else:
                self.toast(f"Wrote {len(stream):,} bytes")

        save_file(self, "Save Cutter Commands", "cut-stream.bin", chosen)

    # ---- imported artwork --------------------------------------------
    def on_open_artwork(self, *_a):
        if self._job_locked or self._sending:
            return
        dialog = Gtk.FileDialog(title="Open Cut Template")
        filt = Gtk.FileFilter()
        filt.set_name("Cut templates (SVG, DXF, GSD, Studio3, 2MF, StencilCraft, embroidery)")
        filt.add_pattern("*.svg")
        filt.add_pattern("*.SVG")
        filt.add_pattern("*.dxf")
        filt.add_pattern("*.DXF")
        filt.add_pattern("*.studio3")
        filt.add_pattern("*.STUDIO3")
        filt.add_suffix("gsd")
        filt.add_suffix("2mf")
        filt.add_suffix("stencilcraft")
        for suffix in sources.EMBROIDERY_SUFFIXES:
            filt.add_suffix(suffix[1:])
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filt)
        dialog.set_filters(filters)

        def done(d, result):
            try:
                gfile = d.open_finish(result)
            except GLib.Error:
                return
            filename = gfile.get_path()
            if filename is None:
                self.toast("Choose a local cut file.")
                return
            self.load_artwork_file(pathlib.Path(filename))

        dialog.open(self, None, done)

    def on_open_any(self, *_args):
        """Send's one Open…: a design opens in Design, a cut file in Send, and
        a PDF or Print & Cut ZIP as the printed sheet."""
        if self._job_locked or self._sending:
            # File › Open… stays enabled, as it is Design's Open… too: say why nothing opens.
            self.toast("The cutter is running this job. Wait for it to finish before opening a file.")
            return
        dialog = Gtk.FileDialog(title="Open")
        chooser = Gtk.FileFilter()
        chooser.set_name("Designs, cut files, and print files")
        for pattern in sources.OPEN_PATTERNS:
            chooser.add_suffix(pattern[2:])
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(chooser)
        dialog.set_filters(filters)

        def done(d, result):
            try:
                gfile = d.open_finish(result)
            except GLib.Error:
                return
            filename = gfile.get_path()
            if filename is None:
                self.toast("Choose a local file.")
                return
            self.open_any_path(pathlib.Path(filename))

        dialog.open(self, None, done)

    def open_any_path(self, path):
        target = sources.open_target(path)
        if target == "design":
            self.on_edit_template()
            if not self.send_open:
                self.design.open_recent(path)
        elif target == "print":
            self.open_print_path(path)
        elif target == "cut":
            self.load_artwork_file(path)
        else:
            self.toast(f"Cannot open {path.name}. Use a design, SVG, DXF, GSD, Studio3, AI, EPS, "
                       "embroidery, PDF, or Print & Cut ZIP.")

    def edit_in_design(self):
        """Open what Send will cut in Design: the design itself, or Send's cut
        paths as a new design."""
        if self.source_kind == sources.DESIGN and self.design is not None:
            self.on_edit_template()
            self.show_open_design(self.reviewed_document)
        else:
            self.on_edit_template(replace_design=True)

    def load_artwork_file(self, path, page=None):
        if self._job_locked or self._sending:
            return
        from . import importer
        try:
            cutter = self._text(self.r_cutter) if path.suffix.lower() == ".2mf" else None
            opened = twomf.open_cut_file(path, cutter, page)
        except importer.InkscapePageRequired as exc:
            choose_inkscape_page(self, path, exc.count, lambda page: self.load_artwork_file(path, page), exc.kind)
            return
        except Exception as exc:              # noqa: BLE001
            self.toast(f"Could not read {path.name}: {exc}")
            return
        artwork, design_bytes, package, names, material, project = (
            opened.artwork, opened.design, opened.package, opened.names, opened.material, opened.project)
        self.clear_bundle()
        self.template_shapes = ()
        name = f"{path.name} · Page {page}" if page is not None else path.name
        self.design_mark_shape = None
        if package and project is not None:
            # The first build must use the package’s marks, even if only the square or anchor differs.
            was, self._suppress = self._suppress, True
            try:
                self.apply_project_page(project)
            finally:
                self._suppress = was
        # Before the job is built, which draws an unedited design from the package.
        self.package_name = path.stem
        self.package_design = (artwork, design_bytes, project)
        self.set_artwork(artwork, name)
        if package:
            self.refresh_preset_choices(material)
            self._load_materials()
            self.on_preset()
            if project is not None and project.layers and package.send is None:
                from .editor_model import send_defaults, send_overrides
                self.package_design = (artwork, self.package_design[1], project)
                self._send_defaults = send_defaults(project, artwork)
                self._send_overrides = send_overrides(project, artwork)
                self._send_choices.pop("layer", None)
                self._send_mode = None   # rebuild from the package's layers, not the rows on screen
                self.r_send_mode.set_selected(list(actions.SEND_MODES).index("layer"))
                self.on_changed()   # the mode may have been Layer already
            elif (saved := twomf.send_rows(package, names)) is not None:
                mode, rows = saved
                if project is not None:
                    from .editor_model import send_overrides
                    self._send_overrides = send_overrides(project, artwork)
                self.package_design = (artwork, self.package_design[1], project)
                self._send_choices[mode] = {key: (on, material, holder or 0, order)
                                            for key, (on, material, holder, order) in rows.items()}
                self._send_mode = None   # rebuild from the package's rows, not the rows on screen
                self.r_send_mode.set_selected(list(actions.SEND_MODES).index(mode))
                self.on_changed()   # the mode may have been this one already
            if note := twomf.cutter_note(package, self._text(self.r_cutter)):
                self.toast(f"Opened {path.name}. {note}")

    def on_save_package(self, *_args):
        """Write the open design and the material as set now to a .2mf: a Studio3
        file as opened, or a design sent from Design with its layers and theirs."""
        from . import editor_model
        artwork, design, project = getattr(self, "package_design", (None, None, None))
        if getattr(self, "reviewed_design", None) is not None:   # Send holds a design from Design
            design, project = None, self.reviewed_design
        elif (design is None and project is None) or artwork is not self.imported:
            self.toast("Open a Studio3 or .2mf file, or send from Design.")
            return
        elif (project is not None and self.job is not None and not twomf.is_stencilcraft(design)
              and not editor_model.same_sheet(shown := self.job_project(self.job), project)):
            design, project = None, shown   # the sheet, mat or marks were changed in Send
        preset, settings = self.current_holder_profile()
        preset = replace(preset, settings=asdict(settings))
        mode = self._active_send_mode()
        rows = {key: (enabled.get_active(), self._text(profile), holder.get_selected() or None, int(order.get_value()))
                for key, _row, enabled, profile, holder, order in self._send_rows}
        cutter = self._text(self.r_cutter)
        try:
            design, materials, project, send = twomf.from_send(project, design, mode, rows, preset, cutter)
        except ValueError as error:
            self.toast(str(error))
            return

        def chosen(path):
            path = pathlib.Path(path)
            if path.suffix.lower() != ".2mf":
                path = path.with_name(path.name + ".2mf")
                if path.exists():
                    self.toast(f"{path.name} already exists. Choose it in the dialog to replace it.")
                    return
            try:
                twomf.write(path, design, materials, preset.name, project, cutter=cutter, send=send)
            except (OSError, ValueError) as error:
                self.toast(str(error))
            else:
                self.toast(f"Saved {path.name} with {', '.join(dict.fromkeys(m.name for m in materials))}.")

        save_file(self, "Save Design and Material", getattr(self, "package_name", "design") + ".2mf", chosen)

    def can_save_package(self):
        """Save Design and Material packs a design from Design, or the Studio3 or .2mf open in Send."""
        if getattr(self, "reviewed_design", None) is not None:
            return True
        artwork, studio3, project = getattr(self, "package_design", (None, None, None))
        return artwork is not None and artwork is self.imported and (studio3 is not None or project is not None)

    def packaged_project(self):
        """The Cutline design inside the .2mf open in Send, or None."""
        artwork, _studio3, project = getattr(self, "package_design", (None, None, None))
        return project if project is not None and artwork is self.imported else None

    @property
    def send_open(self):
        """Whether the Send tab, and with it the preview over the canvas, is on view."""
        return self.design is not None and self.design.sending()

    def show_workspace(self, send):
        """Put Send or the design on view: the dock's tab, and the preview over
        the canvas. Nothing is checked or handed over here."""
        on = bool(send)
        self._switching += 1
        try:
            self.design.show_send(on)
        finally:
            self._switching -= 1
        if on:
            self._sent_project, self._sent_document = self.design.project, self.design.document
            self.preview.set_visible(True)
            self.preview.queue_draw()   # on the mat and under the rulers the design shows now
            self.preview.grab_focus()   # not the canvas under it: its keys edit the design
        else:
            self.toolpath_bar.pause()
            self.preview.set_visible(False)
            self.design.canvas.grab_focus()

    def choose_workspace(self, sending):
        """The dock's Send tab was chosen, or left for Properties or Layers.
        Either can be refused, and then the tab goes back."""
        if self._switching:
            return
        if sending:
            if not self.send_from_design():
                self.show_workspace(False)
        else:
            self.show_workspace(not self.may_open_design())

    def design_edited(self):
        """The design changed while Send covers it (Undo, a toolbar command, a
        file opened): show it, so the change is seen. Send takes the design
        again when its tab is next chosen."""
        if (self.send_open and not self._adopting
                and (self.design.project != self._sent_project or self.design.document is not self._sent_document)
                and self.may_open_design(quiet=True)):
            self.show_workspace(False)

    def may_open_design(self, *, replacing=False, quiet=False):
        """Whether the design can be shown now. Says why not, unless `quiet`."""
        if self._sending:
            if not quiet:
                self.toast('Wait for the current job to finish before opening Design.')
            return False
        exported = self.exported_design
        if self.pdf_bundle and exported is not None and self.pdf_path == exported[0] and not replacing:
            # The bundle is this design's own export: go back to the design.
            # Send says to export again if it changes.
            if not quiet:
                self.show_open_design(self.exported_document)
            return True
        if self.pdf_bundle:
            if quiet:
                return False
            dialog = Adw.AlertDialog(
                heading="Matched Cut Paths Locked",
                body="Matched cut paths are locked to the printed sheet. Unlock or clear in Printed Sheet.")
            dialog.add_response("cancel", "Cancel")
            dialog.add_response("sheet", "Open Printed Sheet")
            dialog.set_response_appearance("sheet", Adw.ResponseAppearance.SUGGESTED)
            dialog.set_default_response("sheet")
            dialog.set_close_response("cancel")

            def response(_dialog, resp):
                if resp == "sheet":
                    self.show_send()
                    self.stack.set_visible_child_name("sheet")

            dialog.connect("response", response)
            dialog.present(self)
            return False
        return True

    def design_registration(self, plan):
        """The marks a design drawn from Send's job gets."""
        from .editor_model import sent_registration

        return sent_registration(plan, self.imported, paused=self.copies_hid_marks)

    def job_project(self, plan, *, blank=False):
        """Send's job as a design: its sheet, mat and marks, and its cut paths as shapes. A .2mf
        open in Send gives the shapes and layers of the design inside it, not its cut paths."""
        from .editor_model import Project, card_shapes, editable_import

        registration = self.design_registration(plan)
        if not blank and (packaged := self.packaged_project()) is not None:
            return replace(packaged, width=plan.grid.sheet_w_mm, height=plan.grid.sheet_h_mm,
                           registration=registration, mat=plan.mat)
        shapes = () if blank else (self.template_shapes or (
            editable_import(self.imported)[0] if self.imported else card_shapes(plan.paths, len(plan.grid.cards))))
        return Project(plan.grid.sheet_w_mm, plan.grid.sheet_h_mm, shapes, registration, plan.mat)

    def give_design(self, project, plan, *, follows=True, keep_view=False, own_tab=False):
        """Make a project drawn from Send's job the design's document. The design then counts
        as seen: only later edits replace Send's artwork. `follows`: Send's job may draw it
        again while nobody works on it (a blank page started from Send does not). `keep_view`:
        leave the zoom and position as they are. `own_tab`: open it beside the other designs,
        or in the open tab if nobody has touched it."""
        self._adopting = True
        try:
            if own_tab:
                self.design.open_document(project)
            else:
                self.design.replace_document(project, keep_view=keep_view)
        finally:
            self._adopting = False
        self.design.cutter = plan.device
        self.design.menu_actions.lookup_action('holder-2').set_enabled(plan.device.two_tools)
        if follows or self.reviewed_design is None:
            self.forget_sent_design()
        # else a blank page beside the design Send still holds: that one's later edits must still count
        self.design.document.placeholder = follows and not (self.imported or self.template_shapes)
        self.design_follows = follows
        self._followed = self.follow_key(plan)
        self._sent_project, self._sent_document = self.design.project, self.design.document

    def follow_key(self, plan):
        """What job_project draws a design from. The same key draws the same design."""
        if plan is None:
            return None
        registration = self.design_registration(plan)
        return (self.imported if self.imported is not None else plan.paths, self.template_shapes,
                plan.grid.sheet_w_mm, plan.grid.sheet_h_mm, registration, plan.mat)

    def design_untouched(self):
        """Whether the design is still Send's job as Cutline drew it: never
        edited, opened from a file, started as a new document or saved."""
        design = self.design
        return (design is not None and self.design_follows and self.reviewed_design is None
                and design.document is self.origin_document
                and design.project_path is None and design.source_name is None
                and design.project == self.design_origin and design.project == design.saved)

    def follow_send(self):
        """Draw the untouched design again from Send's job when the job's cut
        paths, sheet, marks or mat change, so Design shows what Send will cut, as
        opening Design from Send used to make it. A design someone has worked
        on is theirs, and stays."""
        plan = self.job
        if plan is None or not self.design_untouched():
            return
        key = self.follow_key(plan)
        if key == self._followed:
            return
        try:
            project = self.job_project(plan)
        except ValueError:
            return
        if project == self.design.project:
            self._followed = key
        else:
            # The same page drawn again (a corner radius, a card count) leaves the view where it is.
            now = self.design.project
            same_page = (project.width, project.height, project.mat) == (now.width, now.height, now.mat)
            self.give_design(project, plan, keep_view=same_page)

    def on_edit_template(self, *_args, blank=False, replace_design=False):
        """Show the design. `replace_design` first makes Send's cut paths the
        design; `blank` an empty page of Send's sheet, and then asks for the
        new document."""
        replacing = blank or replace_design
        if not self.may_open_design(replacing=replacing):
            return
        if not replacing:
            self.show_workspace(False)
            return
        plan = self.job
        if plan is None:
            self.toast('Select a sheet before opening Design.')
            return
        from . import editor_model
        try:
            project = self.job_project(plan, blank=blank)
        except ValueError as error:
            self.toast(str(error))
            return
        self.give_design(project, plan, follows=not blank, own_tab=blank or not self.design_untouched())
        self.show_workspace(False)
        if problem := editor_model.unsaveable(project):   # a cut file's page may be longer than a design's
            self.design.show_message(f"This design cannot be saved. {problem}", level="warning")
        if blank:
            # A blank start: New Document chooses the page, as in the Craft apps.
            self.design.new_document()

    def send_from_design(self, *_args):
        """Hand off the design in the open tab or explain why it cannot be sent.
        Returns whether Send is on view."""
        from .editor_model import sticker_send_refusal

        verdict, detail = open_designs.handoff(
            self.design, origin=self.design_origin, origin_document=self.origin_document,
            sent=self.reviewed_design, sent_document=self.reviewed_document,
            exported=self.held_export(), exported_document=self.exported_document)
        if self._sending or self._job_locked:
            # A running job keeps its artwork, and its Pause and Cancel buttons are in Send.
            self.show_send()
            if verdict != "keep":
                self.toast("Wait for the cutter to finish, then send the design again.")
            return True
        if verdict == "invalid":
            self.design.show_message(detail, level='warning')
            return False
        if verdict == "apply":
            return self.review_design(self.design.project, detail)
        if verdict == "stickers":
            exported = self.exported_design
            msg = sticker_send_refusal(self.design.project, exported, self.pdf_bundle is not None, self.pdf_path)
            if msg:
                self.design.show_message(msg, level='warning')
                self.toast(msg)
                return False
        if verdict != "keep":
            self.forget_sent_design()
        self.show_send()
        return True

    def forget_sent_design(self):
        """Send has artwork of its own now: the design as it stands counts as
        seen, so only later edits replace that artwork."""
        self.reviewed_design = self.reviewed_document = None
        design = getattr(self, "design", None)
        self.design_origin = design.project if design is not None else None
        self.origin_document = design.document if design is not None else None

    def forget_design_origin(self):
        """The person went to another open design: going to Send from it sends it, edited or not."""
        self.design_origin = self.origin_document = None
        self.update_send_actions()

    def design_tab_chosen(self):
        """Another open design was chosen by its tab. Send shows the job of the one it was given, so
        the design comes on view, and Send takes it when its tab is next chosen."""
        self.forget_design_origin()
        if self.send_open and self.may_open_design(quiet=True):
            self.show_workspace(False)

    def show_open_design(self, document):
        """Go to a design's tab, if it is still open."""
        if document is not None and document in self.design.designs:
            self.design.show_design(document)

    def show_send(self, *_args):
        """Put Send on view as it stands, at the section it was left on. The
        design is not handed over: this is the end of a handoff, and what the
        Cutter menu's commands do first."""
        self.show_workspace(True)
        target = getattr(self, "last_send_tab", "cut")
        if target in ("layout", "sheet", "cut"):
            self.stack.set_visible_child_name(target)
        else:
            self.stack.set_visible_child_name("cut")
        self.update_send_actions()

    def _idle(self, callback, *args):
        """GLib.idle_add for the window's own callbacks, most of them a worker thread's report. A
        queued callback holds its window, so destroy() withdraws the ones that have not run, and one
        asked for after it is not queued at all."""
        if self._released:
            return 0

        def run():
            again = False
            try:
                again = False if self._released else callback(*args)
            finally:   # a callback that raises is not called again either
                if not again:
                    queued['done'] = True
                    self._queued.discard(queued.get('id'))
            return again

        # A worker thread asks, the main loop runs: the callback can have run, and finished, before its
        # id is known here. Only a real source id is kept: a test's stand-in for idle_add runs the
        # callback at once and returns whatever that returned.
        queued = {}
        source_id = GLib.idle_add(run)
        if type(source_id) is int and 'done' not in queued:
            queued['id'] = source_id
            self._queued.add(source_id)
        return source_id

    def destroy(self):
        """Destroy the window and free it. GTK 4's destroy alone frees nothing while Python still
        refers to the window, and every handler does: see gtk_release. Closing the window from the
        desktop does not come through here; that ends the process, which frees it another way."""
        if self._released:
            return
        self._released = True
        # What a signal sets off while the widgets go must not be read as the user's doing.
        self._suppress = True
        design = getattr(self, 'design', None)   # None in a window whose construction stopped part-way
        if design is not None:
            design.loading = True
        context = GLib.MainContext.default()
        for source_id in tuple(self._queued):
            # An id whose callback ran in the instant before it was noted here finds nothing.
            if (source := context.find_source_by_id(source_id)) is not None:
                source.destroy()
        self._queued.clear()
        gtk_release.release(self, *(() if design is None else (design,)))

    def confirm_window_close(self, *_args):
        if self._sending and not self._close_confirmed:
            title, body, label = QUIT_BUSY
            dialog = Adw.AlertDialog(heading=title, body=body)
            dialog.add_response("keep", "Keep Working")
            dialog.add_response("quit", label)
            dialog.set_response_appearance("quit", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.set_default_response("keep")
            dialog.set_close_response("keep")

            def quit_now():
                if self.cut_control is not None:
                    try:
                        self.cut_control.cancel()
                    except Exception:  # noqa: BLE001 - quitting anyway
                        pass
                self._close_confirmed = True
                self.close()

            def answered(_dialog, response):
                if response == "quit":
                    if self.design is None:
                        quit_now()
                    else:
                        self.design.settle_edits()
                        self.design.confirm_close(quit_now)

            dialog.connect("response", answered)
            dialog.present(self)
            return True
        if self._close_confirmed or self.design is None:
            return False
        self.design.settle_edits()
        if not self.design.designs.unsaved():
            return False

        def discard():
            self._close_confirmed = True
            self.close()

        self.design.confirm_close(discard)
        return True

    def apply_project_page(self, project):
        self.r_mat.set_selected(list(graphtec.MAT_OPTIONS).index(project.mat))
        self.r_register.set_active(project.registration is not None)
        self.copies_hid_marks = False   # the project says whether to scan, not the job before it
        self.r_separate.set_active(False)
        self.design_mark_shape = None
        if (marks := project.registration) is not None:
            self.r_pattern.set_selected(regmarks.PATTERNS.index(marks.pattern))
            self.r_inset.set_value(marks.inset_mm)
            self.r_separate.set_active(marks.insets_mm is not None)
            for row, value in zip(self.r_side_insets, marks.insets_mm or ()):
                row.set_value(value)
            self.r_length.set_value(marks.length_mm)
            self.r_thickness.set_value(marks.thickness_mm)
            self.design_mark_shape = (marks.square_mm, marks.anchor)

    def review_design(self, project, action):
        """Make a design Send's job, and show Send. Returns whether it did."""
        from .editor_model import ALL_ACTIONS, send_defaults, send_overrides
        artwork = project.artwork(action)
        if not artwork.paths or any(path.length_mm() <= 0 for path in artwork.paths):
            self.design.show_message('Draw or resize the paths before reviewing.', level='warning')
            return False
        self.clear_bundle()   # a Print & Cut file's marks and layout are not this design's
        self.tuning = False
        group_defaults = send_defaults(project, artwork)
        self.template_shapes = project.shapes
        self._suppress = True
        try:
            self.r_layout_preset.set_selected(0)
            self.r_mode.set_selected(0)
            send_mode = "layer" if group_defaults or action == ALL_ACTIONS else "simple"
            self.r_send_mode.set_selected(list(actions.SEND_MODES).index(send_mode))
            self.r_skip.set_text('')
            self.apply_project_page(project)
        finally:
            self._suppress = False
        # Before the job is built, which draws a design nobody has worked on again from Send's paths.
        self.reviewed_design, self.reviewed_document = project, self.design.document
        self.set_artwork(artwork, self.design.document.name, group_defaults, kind=sources.DESIGN,
                         group_overrides=send_overrides(project, artwork))
        self.show_send()
        self.stack.set_visible_child_name("cut")
        return True

    def set_artwork(self, artwork, name, group_defaults=None, *, kind=None, group_overrides=None):
        if kind != sources.DESIGN:
            self.forget_sent_design()
        self.imported = artwork
        self.job_nest = None
        self.set_matrix_copy(None, restore_marks=kind != sources.DESIGN)   # a design brings its own setting
        self.source_kind = kind or (sources.CARD if artwork is None else sources.CUT_FILE)
        self.source_name = name if artwork is not None else ""
        self._send_defaults = group_defaults or {}
        self._send_overrides = group_overrides or {}
        self.import_row.set_title(sources.headline(self.source_kind, name))
        lines = [artwork.describe(), *artwork.warnings] if artwork else ['Cut template for Silhouette Studio']
        self.import_row.set_subtitle("\n".join(lines))
        # A document that says its kerf applies to output sets the tool holders' override.
        kerf_message = self.kerf_state.take(artwork.kerf if artwork is not None else None, name)
        if kerf_message:
            self.toast(kerf_message)
        was, self._suppress = self._suppress, True
        if not layout_presets.is_published(artwork):
            self.r_layout_preset.set_selected(0)
        self._update_document_sheet(artwork)
        self.r_color.set_model(Gtk.StringList.new(["All colors", *(artwork.colors() if artwork else ())]))
        self.r_color.set_selected(0)
        self._suppress = was
        self.on_changed()

    def can_matrix_copy(self):
        return (self.imported is not None and self.pdf_bundle is None and not self.tuning
                and not self._job_locked and not self._sending)

    def set_matrix_copy(self, copies, *, restore_marks=True):
        self.matrix_copy = matrix_copy.in_force(copies)
        self.last_matrix_copy = self.matrix_copy or self.last_matrix_copy
        self.sync_layout_marks(restore_marks)

    def sync_layout_marks(self, restore=True):
        """Copied and nested jobs are cut without the mark scan. A job cut where it was drawn gets the
        scan back if they turned it off, one copy a sheet too."""
        was, self._suppress = self._suppress, True
        moved = self.job_nest or (self.matrix_copy and matrix_copy.moves_copies(self.matrix_copy))
        if moved and self.r_register.get_active():
            self.copies_hid_marks = True
            self.r_register.set_active(False)
        elif not moved:
            if self.copies_hid_marks and restore:
                self.r_register.set_active(True)
            self.copies_hid_marks = False
        self._suppress = was

    def open_nest_job(self):
        """Pack the job's objects onto the sheet, leaving the design as it is."""
        from .gtk_nest_job import NestJobDialog

        if not self.can_matrix_copy():
            self.toast("Open a cut file or send a design first. Printed sheets cannot be nested.")
            return None
        options = self.options()

        def chosen(nest):
            if not self.can_matrix_copy():
                return
            self.job_nest, self.last_job_nest = nest, nest or self.last_job_nest
            self.sync_layout_marks()
            self.on_changed()

        dialog = self.nest_job_dialog = NestJobDialog(
            self, options["imported"], job_mod.sheet_size_mm(**options), chosen, active=self.job_nest is not None,
            options=self.job_nest or self.last_job_nest, registration=options["registration"])
        dialog.present()
        return dialog

    def choose_copy_sheet(self, index):
        """Show and cut another of the sheets the copies are spread over."""
        if (self.matrix_copy and not self._suppress and self.can_matrix_copy()
                and index not in (Gtk.INVALID_LIST_POSITION, self.matrix_copy.sheet - 1)):
            self.matrix_copy = replace(self.matrix_copy, sheet=index + 1)
            was, self._suppress = self._suppress, True
            self.r_skip.set_text("")   # skipped paths were on the other sheet
            self._suppress = was
            self.on_changed()

    def finish_copy_sheet(self, copies, layout):
        """A sheet of copies is cut: go to the next and ask for it. Only that answer sends it."""
        following = matrix_copy.next_sheet(copies, layout)
        if following is None or self.matrix_copy is not copies:
            return
        self.choose_copy_sheet(following.sheet - 1)
        if following.sheet > 1:
            self.on_cut()

    def open_matrix_copy(self):
        """Repeat the whole job in rows and columns on the sheet."""
        from .gtk_matrix_copy import MatrixCopyDialog

        if not self.can_matrix_copy():
            self.toast("Open a cut file or send a design first. Printed sheets cannot be copied.")
            return None
        options = self.options()
        sheet_mm = job_mod.sheet_size_mm(**options)
        try:
            artwork = nest_job.in_job(options["imported"], self.job_nest, sheet_mm)
        except ValueError as error:
            self.toast(str(error))
            return None

        def chosen(copies):
            if not self.can_matrix_copy():
                return
            self.set_matrix_copy(copies)
            was, self._suppress = self._suppress, True
            self.r_skip.set_text("")   # the numbers belonged to the paths as they were
            self._suppress = was
            self.on_changed()

        dialog = self.matrix_copy_dialog = MatrixCopyDialog(
            self, artwork, sheet_mm, chosen, active=self.matrix_copy is not None,
            options=matrix_copy.starting_options(self.last_matrix_copy, self.matrix_copy),
            registration=options["registration"])
        dialog.present()
        return dialog

    def _update_document_sheet(self, artwork):
        sheets = sorted(geometry.SHEETS)
        current = self._text(self.r_sheet)
        native = artwork is not None and artwork.use_document_page
        if native:
            self.r_sheet.set_model(Gtk.StringList.new([*sheets, "Document Size"]))
            self.r_sheet.set_selected(len(sheets))
            self.r_orient.set_selected(1 if artwork.width_mm <= artwork.height_mm else 2)
        elif current == "Document Size":
            self.r_sheet.set_model(Gtk.StringList.new(sheets))
            self.r_sheet.set_selected(sheets.index(config.DEFAULT_SHEET))
        elif self.r_sheet.get_model().get_n_items() > len(sheets):
            self.r_sheet.set_model(Gtk.StringList.new(sheets))
            self.r_sheet.set_selected(sheets.index(current))

    def on_clear_artwork(self, *_a):
        if self._job_locked or self._sending or (self.imported is None and self.pdf_bundle is None):
            return
        self.clear_bundle()
        self.imported = None
        self.job_nest = None
        self.set_matrix_copy(None)
        self.forget_sent_design()
        self.template_shapes = ()
        was, self._suppress = self._suppress, True
        self.r_layout_preset.set_selected(0)
        self._update_document_sheet(None)
        self.r_color.set_model(Gtk.StringList.new(["All colors"]))
        self.r_color.set_selected(0)
        self._suppress = was
        self.source_kind, self.source_name = sources.CARD, ""
        self.design_mark_shape = None
        self.import_row.set_title(sources.headline(sources.CARD))
        self.import_row.set_subtitle(
            "Using the sheet and card settings below")
        self.on_changed()

    def _show_insets(self):
        separate = self.r_separate.get_active()
        self.r_inset.set_visible(not separate)
        for row in self.r_side_insets:
            row.set_visible(separate)

    # ---- the printed sheet -------------------------------------------
    def bundle_locked_controls(self):
        return (self.r_layout_preset, self.r_sheet, self.r_orient, self.r_engine,
                self.r_card, self.r_pattern, self.r_inset, self.r_separate, *self.r_side_insets,
                self.r_length, self.r_thickness, self.r_bleed, self.r_register, self.r_mode,
                self.r_radius, self.r_skip, self.r_color)

    def lock_bundle_layout(self, locked):
        self._bundle_locked = bool(locked)
        for widget in self.bundle_locked_controls():
            widget.set_sensitive(not locked)

    def job_controls(self):
        """Every settings widget a running job owns, so none of them can be edited."""
        widgets = [value for name, value in vars(self).items()
                   if name.startswith("r_") and isinstance(value, Gtk.Widget)]
        widgets.extend(widget for widget in (getattr(self, "use_generated", None),
                                             getattr(self, "material_guide", None))
                       if widget is not None)
        widgets.extend(widget for _, _, *fields in self._send_rows for widget in fields)
        widgets.extend(self.start_shift_rows.values())
        widgets.extend(self.material_buttons())
        return tuple(widgets)

    def lock_job_controls(self, locked):
        """A sent job owns its settings: show them, and refuse edits until it ends."""
        if locked and not self._job_locked:
            self._job_control_states = {widget: widget.get_sensitive() for widget in self.job_controls()}
            for widget in self._job_control_states:
                widget.set_sensitive(False)
        self._job_locked = locked
        if not locked:
            for widget, sensitive in self._job_control_states.items():
                widget.set_sensitive(sensitive)
            self._job_control_states.clear()
            self.on_changed()
            if self._bundle_locked:
                self.lock_bundle_layout(True)

    def clear_bundle(self):
        if not self.pdf_bundle:
            return
        self.pdf_bundle = None
        self.bundle_export.set_visible(False)
        self.lock_bundle_layout(False)
        self.clear_printed_sheet()

    def update_sheet_controls(self):
        loaded = self.pdf_path is not None
        editable = not (self._job_locked or self._sending)
        self.close_print.set_sensitive(editable and loaded)
        self.close_print.set_tooltip_text("Close the open PDF." if loaded else "No print file open.")
        checking = self.pdf_check_state == sheet_mod.RegistrationDecision.CHECKING
        can_measure = editable and loaded and self.bundle_row_error is None
        self.measure_button.set_sensitive(can_measure and not checking)
        self.measure_button.set_label("Checking PDF Marks…" if checking else "Check PDF Marks")
        self.measure_button.set_tooltip_text(
            "Measure printed registration marks on the open PDF."
            if can_measure
            else (self.bundle_row_error or "Open a PDF first.")
        )
        self.r_sheet_page.set_sensitive(loaded and (not self.pdf_bundle or len(self.pdf_bundle.rows) > 1))
        # Before a PDF is open the section is one note and one button.
        for widget in (self.close_print, self.r_sheet_page, self.remeasure_row, self.sheet_result,
                       self.sheet_advanced):
            widget.set_visible(loaded)
        self.sheet_result_group.set_visible(loaded or self.scan_result.get_visible())

    def clear_printed_sheet(self):
        self.bundle_checked = False
        self.pdf_check_state = sheet_mod.RegistrationDecision.NONE
        self.checked_marks = None
        self.bundle_row_error = None
        self.pdf_path = None
        self._sheet_token = None
        self.sheet_report = None
        self.preview.set_sheet(None)
        self.preview.set_pdf()
        self.sheet_row.set_title('No print file open')
        self.sheet_row.set_subtitle('Open a printed PDF.')
        self.sheet_result.show_result(None, 'Not checked')
        self.scan_result.set_visible(False)
        self.r_sheet_page.set_title('PDF page')
        self.r_sheet_page.set_subtitle('')
        self.r_sheet_page.set_value(1)
        self.r_sheet_page.get_adjustment().set_upper(99)
        self.update_sheet_controls()

    def close_printed_sheet(self, *_args):
        if self._job_locked or self._sending:
            return
        if self.pdf_bundle:
            self.on_clear_artwork()
        else:
            self.clear_printed_sheet()
            self.rebuild()

    def select_bundle_sheet(self):
        row = self.pdf_bundle.rows[int(self.r_sheet_page.get_value())-1]
        self.bundle_row_error = None
        try:
            artwork = self.pdf_bundle.artwork(row) if 'svg' in row else None
        except bundle.BundleError as exc:
            self.bundle_row_error = str(exc)
            artwork = None
        self.describe_bundle_sheet(row)
        self.bundle_checked = False
        self.pdf_check_state = sheet_mod.RegistrationDecision.NONE
        self._sheet_token = self.sheet_report = None
        self.preview.set_sheet(None)
        self.preview.set_pdf()
        self.scan_result.set_visible(False)
        self.update_sheet_controls()
        self.set_artwork(artwork, self.pdf_path.name if self.pdf_path else (row.get('svg') or row['cutFile']),
                         kind=sources.PRINT_AND_CUT)
        if self.bundle_row_error:
            self.sheet_result.show_result(False, "Could not open cut paths", self.bundle_row_error)

    def describe_bundle_sheet(self, row):
        self.sheet_row.set_subtitle(
            f'{self.pdf_bundle.describe(row)}\n'
            + self.pdf_bundle.mat_placement())

    def on_save_bundle_file(self, *_args):
        matched = self.pdf_bundle
        if matched is None:
            return
        row = matched.rows[int(self.r_sheet_page.get_value()) - 1]
        try:
            name = matched.cut_file_name(row)
        except bundle.BundleError as error:
            self.toast(str(error))
            return
        self.save_bundle_member("Save Paired Cut File", name, lambda path: matched.save_cut_file(row, path))

    def on_save_bundle_print(self, *_args):
        matched = self.pdf_bundle
        if matched:
            self.save_bundle_member("Save Print PDF", pathlib.Path(matched.pdf).name, matched.save_print_pdf)

    def save_bundle_member(self, title, name, save):
        def chosen(path):
            try:
                self.toast(f"Saved {save(path).name}.")
            except bundle.BundleError as error:
                self.toast(str(error))

        save_file(self, title, name, chosen)

    def on_pick_pdf(self, *_a):
        if self._job_locked or self._sending:
            return
        dialog = Gtk.FileDialog(title="Open Print File")
        filt = Gtk.FileFilter()
        filt.set_name('Print files')
        for suffix in ('pdf', 'zip'):
            filt.add_suffix(suffix)
        all_files = Gtk.FileFilter()
        all_files.set_name('All files')
        all_files.add_pattern('*')
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filt)
        filters.append(all_files)
        dialog.set_filters(filters)
        dialog.set_default_filter(filt)

        def done(d, result):
            if self._job_locked or self._sending:
                return
            try:
                gfile = d.open_finish(result)
            except GLib.Error:
                return
            filename = gfile.get_path()
            if filename is None:
                self.toast('Choose a local print file.')
                return
            self.open_print_path(pathlib.Path(filename))

        dialog.open(self, None, done)

    def open_print_path(self, path):
        """A printed sheet: a PDF to check, or a matched Print & Cut ZIP."""
        if self._job_locked or self._sending:
            return
        if path.suffix.lower() == '.zip' or zipfile.is_zipfile(path):
            if self.load_bundle_path(path):
                self.stack.set_visible_child_name("sheet")
            return
        if self.pdf_bundle:
            self.on_clear_artwork()
        self.pdf_path = path
        self.preview.set_pdf()
        with self.r_sheet_page.handler_block(self.sheet_page_changed_id):
            self.r_sheet_page.set_value(1)
        self.sheet_row.set_title(self.pdf_path.name)
        self.sheet_row.set_subtitle(str(self.pdf_path.parent))
        self.update_sheet_controls()
        self.measure_sheet()
        self.stack.set_visible_child_name("sheet")

    def held_export(self):
        """The project of Design's last Print & Cut export while Send holds it, or None."""
        path, project = self.exported_design or (None, None)
        return project if self.pdf_bundle is not None and self.pdf_path == path else None

    def open_exported_bundle(self, path, project, document=None):
        """Export Print & Cut from Design: open it in Printed Sheet straight
        away instead of a trip through the file manager. Returns whether it opened."""
        if self._job_locked or self._sending:
            return False
        follows, self.design_follows = self.design_follows, False   # the export's sheet is not drawn over its design
        if not self.load_bundle_path(path):
            self.design_follows = follows
            return False
        self.exported_design = (path, project)
        # The design it was exported from, which may no longer be the one in the open tab.
        self.exported_document = document or (self.design.document if self.design is not None else None)
        self.update_send_actions()
        return True

    def load_bundle_path(self, path):
        """A matched Print & Cut file as Send's printed sheet and cut paths."""
        try:
            matched = bundle.load(path)
            first = matched.first_cut
            row = matched.rows[first]
            artwork = matched.artwork(row) if 'svg' in row else None
        except bundle.BundleError as exc:
            self.toast(str(exc))
            return False
        self.clear_bundle()
        self.design_mark_shape = None
        self.pdf_bundle = matched
        self.bundle_export.set_visible(True)
        self.lock_bundle_layout(True)
        self.pdf_path = path
        self._sheet_token = self.sheet_report = None
        self.preview.set_sheet(None)
        self.preview.set_pdf()
        self.sheet_row.set_title(path.name)
        self._suppress = True
        self.r_sheet_page.set_title('Matched sheet')
        self.r_sheet_page.set_subtitle('which matched sheet to check and cut')
        self.r_sheet_page.get_adjustment().set_upper(len(matched.rows))
        self.r_sheet_page.set_value(first + 1)
        self._suppress = False
        self.describe_bundle_sheet(row)
        self.update_sheet_controls()
        self.set_artwork(artwork, self.pdf_path.name if self.pdf_path else (row.get('svg') or row['cutFile']),
                         kind=sources.PRINT_AND_CUT)
        return True

    def on_pdf_page_changed(self, *_a):
        if self._suppress or self.pdf_path is None:
            return
        self._sheet_token = None
        self.pdf_check_state = sheet_mod.RegistrationDecision.NONE
        self.checked_marks = None
        self.preview.set_pdf()
        self.measure_sheet()

    def on_sheet_number_changed(self, *_a):
        if self.pdf_bundle and not self._suppress:
            self.select_bundle_sheet()
        else:
            self.on_pdf_page_changed()

    def measure_sheet(self):
        if self._job_locked or self._sending or self.bundle_row_error:
            return
        path = getattr(self, "pdf_path", None)
        matched = self.pdf_bundle
        if path is None or (self.job is None and not matched):
            self.toast("Load a PDF and fix the layout first.")
            return
        self.scan_result.set_visible(False)
        self.sheet_result.show_result(None, "Checking PDF marks…")
        marks = matched.marks() if matched else self.job.marks
        page = int(self.r_sheet_page.get_value())
        if matched:
            row = matched.rows[page-1]
            self.bundle_checked = False
        dpi = int(self._text(self.r_sheet_dpi))
        orient_scm = layout_presets.is_published(self.imported)
        token = self._sheet_token = object()
        self.pdf_check_state = sheet_mod.RegistrationDecision.CHECKING
        self.checked_marks = marks
        self.checked_scm_orientation = orient_scm
        self.sheet_report = None
        self.preview.set_sheet(None)
        self.update_send_actions()

        def work():
            from . import sheet as sheet_mod
            try:
                if matched:
                    report, image = matched.measure(row, marks, dpi)
                else:
                    report, image = sheet_mod.measure_preview(path, marks, page, dpi, orient_scm=orient_scm)
                problems = report.problems(marks.sheet_w_mm, marks.sheet_h_mm)
                png = io.BytesIO()
                image.save(png, format='PNG')
            except Exception as exc:              # noqa: BLE001
                self._idle(self._sheet_failed, str(exc), token)
                return
            self._idle(self._sheet_done, report, problems, png.getvalue(), token)

        threading.Thread(target=work, daemon=True).start()

    def _sheet_failed(self, message, token):
        if not sheet_request_current(self._sheet_token, token):
            return
        self.pdf_check_state = sheet_mod.RegistrationDecision.ERROR
        self.sheet_report = None
        self.checked_marks = None
        self.preview.set_sheet(None)
        self.preview.set_pdf()
        self.sheet_result.show_result(False, "Could not check PDF marks", message)
        if hasattr(self, "sheet_marks_expander"):
            self.sheet_marks_expander.set_visible(False)
        self.rebuild()

    def _copy_scan_details(self):
        text = f"{self.scan_result.get_title()}\n{self.scan_result.get_subtitle()}".strip()
        if not text:
            return
        clipboard = self.get_clipboard()
        if clipboard is not None:
            clipboard.set(text)
        self.send_status.set_label("Scan details copied.")

    def _sheet_done(self, report, problems, png, token):
        if not sheet_request_current(self._sheet_token, token):
            return
        self.sheet_report = report
        self.bundle_checked = bool(self.pdf_bundle) and not problems
        self.pdf_check_state = (sheet_mod.RegistrationDecision.FAILED if problems
                                else sheet_mod.RegistrationDecision.PASSED)
        self.preview.set_sheet(report)
        self.preview.set_pdf(png, report.page_w_mm, report.page_h_mm)
        self.sheet_result.show_result(not problems, *report.result(problems))
        if hasattr(self, "sheet_marks_expander"):
            mark_lines = "\n".join(m.describe() for m in report.marks)
            self.sheet_marks_details.set_subtitle(mark_lines)
            self.sheet_marks_expander.set_expanded(False)
            self.sheet_marks_expander.set_visible(bool(mark_lines))
        self.rebuild()

    # ---- Silhouette's own materials ----------------------------------
    def on_choose_material_folder(self, *_args):
        """File › Import Materials from Folder…"""
        self.on_choose_material_csv(folder=True)

    def on_choose_material_csv(self, *_args, folder=False):
        from . import materials

        if self._job_locked or self._sending:
            return
        dialog = Gtk.FileDialog(title="Choose Studio factory folder" if folder else "Choose Silhouette condition.csv")
        filt = Gtk.FileFilter()
        filt.set_name("CSV files")
        filt.add_suffix("csv")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filt)
        dialog.set_filters(filters)

        def done(chooser, result):
            try:
                path = (chooser.select_folder_finish(result) if folder else chooser.open_finish(result)).get_path()
                if path is not None:
                    materials.select_condition_csv(path)
                    active = self._text(self.r_preset)
                    self.refresh_preset_choices()
                    self._load_materials()
                    if self._text(self.r_preset) != active:
                        self.on_preset()
                    else:
                        self.on_changed()
                    self.toast(f"Loaded {len(presets.factory_presets(self._text(self.r_cutter)))} material presets.")
            except GLib.Error:
                return
            except (OSError, ValueError) as error:
                self.toast(str(error))

        (dialog.select_folder if folder else dialog.open)(self, None, done)

    def on_material_cutter_changed(self, *_args):
        selected = self._text(self.r_preset)
        self.refresh_preset_choices()
        self._load_materials()
        active = self._materials[self._text(self.r_preset)]
        if active.factory_id or active.name != selected:
            self.on_preset()

    def _update_summary_note(self, j=None):
        j = self.job if j is None else j
        if j is None:
            return
        failed_pdf = self.pdf_bundle and self.sheet_report is not None and not self.bundle_checked
        mask_hint_text = j.cover_note()
        problem = (j.blocked[0] if j.blocked else
                   'Open Printed Sheet to see which marks failed the PDF check.' if failed_pdf else
                   j.warnings[0] if j.warnings else '')
        self.summary_note.set_label(
            problem or mask_hint_text or
            ('Test these material settings on an offcut.'
             if j.preset.origin == 'derived' and not config.is_preset_tested(j.preset) else ''))
        # A problem reads in the warning color; a hint stays dim.
        for css, wanted in (('warning', bool(problem)), ('dim-label', not problem)):
            (self.summary_note.add_css_class if wanted else self.summary_note.remove_css_class)(css)

    def _on_select_material_preset(self, *_args):
        name, cutter = self._text(self.r_preset), self._text(self.r_cutter)
        preset = getattr(self, "_materials", {}).get(name)
        note_text = presets.display_note(preset, tested=config.is_preset_tested(preset))
        untested = bool(note_text) and ("never cut" in note_text.lower() or (
            preset is not None and preset.origin == "derived" and not config.is_preset_tested(preset)))
        self.material_note.set_label(note_text)
        if hasattr(self, "material_note_row"):
            self.material_note_row.set_visible(bool(note_text))
        for css, wanted in (("warning", untested), ("dim-label", not untested)):
            (self.material_note.add_css_class if wanted else self.material_note.remove_css_class)(css)
        measured = preset is not None and preset.origin == "measured"
        with self.r_preset_tested.handler_block(self.preset_tested_id):
            self.r_preset_tested.set_active(config.is_preset_tested(preset))
        is_fav = bool(name and name in config.favorite_presets())
        with self.favorite_preset_btn.handler_block(self.favorite_preset_id):
            self.favorite_preset_btn.set_active(is_fav)
        self.favorite_preset_btn.set_label("★" if is_fav else "☆")
        self.favorite_preset_btn.set_sensitive(preset is not None and not (self._job_locked or self._sending))
        self.r_preset_tested.set_sensitive(preset is not None and not measured and not (self._job_locked or self._sending))
        self.r_preset_tested.set_tooltip_text(
            "Saved from Dial In a Material." if measured
            else "Stops the untested-material warning for this material."
        )
        action = presets.removal_action(name, cutter) if preset else ""
        self.delete_preset_btn.set_label(f"Revert '{name}' to Default" if action == "restore" else f"Delete '{name}'")
        # It names the material, whatever its length: the label shortens instead of widening the
        # tab, and the tooltip has it whole.
        self.delete_preset_btn.get_child().set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.delete_preset_btn.set_tooltip_text(self.delete_preset_btn.get_label())
        self.delete_preset_btn.set_sensitive(bool(action) and not (self._job_locked or self._sending))
        self.delete_preset_btn.set_visible(bool(action))
        self.delete_preset_btn.set_tooltip_text(None if action else "Built-in presets cannot be deleted.")
        self.save_preset_btn.set_tooltip_text(f"Save the current values to '{name}'.")

    def on_toggle_preset_tested(self, *_args):
        if self._suppress:
            return
        preset = getattr(self, "_materials", {}).get(self._text(self.r_preset))
        if preset is None or preset.origin == "measured":
            return
        self.save_preference(lambda tested: config.set_preset_tested(preset.name, tested),
                             self.r_preset_tested.get_active())
        self._on_select_material_preset()
        self._update_summary_note()

    def on_toggle_preset_favorite(self, *_args):
        if self._suppress or self._job_locked or self._sending:
            return
        name = self._text(self.r_preset)
        if not name:
            return
        self.save_preference(lambda favorite: config.set_preset_favorite(name, favorite),
                             self.favorite_preset_btn.get_active())
        self.refresh_preset_choices(name)
        self._on_select_material_preset()

    def material_buttons(self):
        return (self.save_preset_btn, self.save_new_preset_btn, self.delete_preset_btn,
                self.import_csv_btn, self.import_folder_btn, self.restore_materials_btn)

    def on_delete_selected_preset(self, *_args):
        if self._job_locked or self._sending:
            return
        name, cutter = self._text(self.r_preset), self._text(self.r_cutter)
        action = presets.removal_action(name, cutter)
        if not action:
            return
        restore = action == "restore"
        prompt = presets.removal_prompt(name, action)
        dialog = Adw.AlertDialog(heading=prompt.title, body=prompt.body)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", prompt.confirm)
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response("cancel")
        dialog.set_default_response("cancel")

        def delete_confirmed(_dialog, response):
            if response != "delete":
                return
            if not presets.delete_preset(name, cutter):
                self.toast(f"Could not remove '{name}'.")
                return
            if not restore:
                self.save_preference(lambda tested: config.set_preset_tested(name, tested), False)
                self.save_preference(lambda favorite: config.set_preset_favorite(name, favorite), False)
            self.holder_state.forget(name)
            self.refresh_preset_choices()
            self._load_materials()
            self.on_preset()
            self.toast(prompt.done)

        dialog.connect("response", delete_confirmed)
        dialog.present(self)

    def _load_materials(self):
        self._materials = presets.all_presets(self._text(self.r_cutter))
        self._on_select_material_preset()

    def on_export_presets(self, *_args):
        cutter = self._text(self.r_cutter)
        saved = sorted(preset_files.exportable(cutter))
        if not saved:
            self.toast("No saved presets to export.")
            return
        dialog = Adw.AlertDialog(heading="Export Presets", body="Presets to export")
        checks = []
        listing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for name in saved:
            check = Gtk.CheckButton(label=name, active=True)
            listing.append(check)
            checks.append(check)
        scroller = Gtk.ScrolledWindow(child=listing, min_content_height=min(320, 32 * len(saved)),
                                      hscrollbar_policy=Gtk.PolicyType.NEVER)
        dialog.set_extra_child(scroller)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("export", "Export")
        dialog.set_response_appearance("export", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response("cancel")
        dialog.set_default_response("export")

        def checked():
            return [check.get_label() for check in checks if check.get_active()]

        for check in checks:
            check.connect("toggled", lambda *_: dialog.set_response_enabled("export", bool(checked())))

        def chosen(path, names):
            path = pathlib.Path(path)
            if path.suffix.lower() != preset_files.SUFFIX:
                path = path.with_name(path.name + preset_files.SUFFIX)
                if path.exists():
                    self.toast(f"{path.name} already exists. Choose it in the dialog to replace it.")
                    return
            try:
                written = preset_files.export(path, names, cutter)
            except (OSError, ValueError) as error:
                self.toast(str(error))
                return
            self.toast(f"Exported {len(written)} preset{'' if len(written) == 1 else 's'} to {path.name}.")

        def respond(_dialog, response):
            if response == "export" and (names := checked()):
                save_file(self, "Export Presets", "cutline-presets.json", lambda path: chosen(path, names))

        dialog.connect("response", respond)
        dialog.present(self)

    def on_import_presets(self, *_args):
        if self._job_locked or self._sending:
            return
        dialog = Gtk.FileDialog(title="Import Presets")
        filt = Gtk.FileFilter()
        filt.set_name("Cutline presets")
        filt.add_suffix("json")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filt)
        dialog.set_filters(filters)

        def done(chooser, result):
            try:
                path = chooser.open_finish(result).get_path()
            except GLib.Error:
                return
            if path is None or self._job_locked or self._sending:
                return
            cutter = self._text(self.r_cutter)
            try:
                imported = preset_files.import_file(path, cutter)
            except (OSError, ValueError) as error:
                self.toast(str(error))
                return
            self.refresh_preset_choices()
            self._load_materials()
            self.toast(imported.summary(cutter))

        dialog.open(self, None, done)

    def on_restore_default_materials(self, *_args):
        if self._job_locked or self._sending:
            return
        dialog = Adw.AlertDialog(heading="Restore Default Materials?",
                                 body="Edits to built-in materials will be backed up. Custom materials stay available.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("restore", "Restore")
        dialog.set_close_response("cancel")
        dialog.set_default_response("cancel")

        def restore(_dialog, response):
            if response != "restore":
                return
            active = self._text(self.r_preset)
            is_override = presets.removal_action(active, self._text(self.r_cutter)) == "restore"
            try:
                count, directory = presets.restore_default_materials()
            except OSError as exc:
                self.toast(f"Could not restore defaults. {exc}")
                return
            if count:
                self.refresh_preset_choices()
                self._load_materials()
                if self._text(self.r_preset) != active or is_override:
                    self.on_preset()
                self.toast(f"Restored {count} material presets. Backup at {directory}.")
            else:
                self.toast("Default materials are already restored.")

        dialog.connect("response", restore)
        dialog.present(self)

    @staticmethod
    def _saved_start_shift():
        return (*config.start_offset(), config.min_start_y())

    def on_start_shift_changed(self, *_a):
        """Save Cut start offset and Minimum start height. The next job reads them from config."""
        asked = tuple(round(self.start_shift_rows[key].get_value(), 3) for key in ("right", "down", "min_y"))
        if self._suppress or asked == self._saved_start_shift():
            return
        try:
            config.save_start_offset(*asked[:2])
            config.save_min_start_y(asked[2])
        except (OSError, ValueError) as error:
            self.toast(f"{START_SHIFT_NOT_SAVED}: {error}")
            was, self._suppress = self._suppress, True
            try:
                for row, value in zip(self.start_shift_rows.values(), self._saved_start_shift()):
                    row.set_value(value)
            finally:
                self._suppress = was
        self.on_changed()

    def on_scan_offset_changed(self, *_a):
        """Save Scan start offset right and down. The next job reads them from config."""
        asked = round(self.r_scan_right.get_value(), 3), round(self.r_scan_down.get_value(), 3)
        if self._suppress or asked == config.scan_offset():
            return
        try:
            config.save_scan_offset(*asked)
        except (OSError, ValueError) as error:
            self.toast(f"{SCAN_OFFSET_NOT_SAVED}: {error}")
            was, self._suppress = self._suppress, True
            try:
                for row, value in zip((self.r_scan_right, self.r_scan_down), config.scan_offset()):
                    row.set_value(value)
            finally:
                self._suppress = was
        self.on_changed()

    # ---- calibration and test cuts -----------------------------------
    def on_save_calibration(self, *_a):
        dx = round(self.r_cal_x.get_value(), 3)
        dy = round(self.r_cal_y.get_value(), 3)
        try:
            config.save_cut_offset(dx, dy)
        except OSError as error:
            self.toast(f"Could not save the offset. {error}")
            return
        self.toast(f"Offset saved: X {dx:+g}, Y {dy:+g} mm")
        self.update_machine_calibration()
        self.rebuild()

    def clear_software_offset(self, *_a):
        try:
            config.save_cut_offset(0.0, 0.0)
        except OSError as error:
            self.toast(f"Could not clear the offset. {error}")
            return
        self.r_cal_x.set_value(0.0)
        self.r_cal_y.set_value(0.0)
        self.toast("Cutline offset cleared.")
        self.update_machine_calibration()
        self.rebuild()

    @staticmethod
    def guide_button(group, label, handler):
        button = Gtk.Button(label=label, halign=Gtk.Align.START)
        button.connect("clicked", handler)
        group.add(button)
        return button

    @staticmethod
    def guide_buttons(group, *actions):
        # Side by side, or one under another where the Send tab is too narrow for them.
        row = wrapping_row(fill=True)
        row.set_margin_top(6)
        buttons = []
        for label, handler in actions:
            button = Gtk.Button(label=label)
            button.connect("clicked", handler)
            row.append(button)
            buttons.append(button)
        group.add(row)
        return buttons

    def on_guide_spot_selected(self, row, _param=None):
        spot = int(row.get_value())
        if self.guide.spot == spot or self._sending:
            return
        try:
            self.guide.select_spot(spot)
        except ValueError as error:
            self.toast(str(error))
            row.set_value(self.guide.spot)
            return
        self.persist_guide()
        self.update_guide()
        self.update_tuning_preview()

    def on_preview_spot_clicked(self, x, y):
        if not self.tuning or self._sending:
            return False
        spot = self.guide.spot_for_point(x, y)
        if spot is not None:
            try:
                self.guide.select_spot(spot)
            except ValueError as error:
                self.toast(str(error))
                return False
            self.persist_guide()
            self.update_guide()
            self.update_tuning_preview()
            return True
        return False

    def update_guide(self):
        busy = self._sending
        for field in (self.guide_apply, self.guide_next, self.guide_reset, self.guide_slot_choice,
                      self.guide_batch_passes):
            field.set_sensitive(not busy)
        state = self.guide
        max_batch = max(1, state.remaining_passes)
        if state.batch_passes > max_batch:
            state.batch_passes = max_batch
        with self.guide_batch_passes.handler_block(self.guide_batch_passes_id):
            self.guide_batch_passes.get_adjustment().set_upper(max_batch)
            self.guide_batch_passes.set_value(state.batch_passes)
        if self.tuning:
            state.sync_cutter(self._text(self.r_cutter))
            self.sync_guide_slot()
        self.guide_next.set_sensitive(not busy and (
            state.placement is None or any(number != state.spot for number in state.fresh_spots())))
        used = state.current_spot
        shape = state.trial.sheet.shape if state.trial else state.shape
        size = used.rect.w if used and used.rect.w in starting_guide.SAMPLE_SIZES else state.size_mm
        for field, handler, selection in (
                (self.guide_shape, self.guide_shape_id, tuple(testcut.TEST_SHAPES).index(shape)),
                (self.guide_size, self.guide_size_id, tuple(starting_guide.SAMPLE_SIZES).index(size))):
            with field.handler_block(handler):
                field.set_selected(selection)
            field.set_sensitive(not busy)
        connected = starting_guide.has_cutter_endpoint(self._connection())
        self.guide_send.set_sensitive(not busy and not self._checking_status and self.wireless_ready() and connected and state.can_cut)
        self.guide_use.set_sensitive(not busy and state.tested_settings is not None)
        self.guide_use.set_tooltip_text(state.mixed_reason or "Copy this spot's settings into Cut Settings, "
                                        "and optionally save as a material.")
        if hasattr(self, "material_guide"):
            self.material_guide.set_label("Resume Material Test" if state.has_tests else "Dial In a Material…")
            self.material_guide.set_visible(not self.tuning)
        show_recovery = state.can_retry_spot or state.can_confirm_pass
        self.guide_recovery_row.set_visible(show_recovery)
        self.guide_retry.set_visible(state.can_retry_spot)
        self.guide_retry.set_sensitive(not busy and state.can_retry_spot)
        self.guide_confirm_pass.set_visible(state.can_confirm_pass)
        self.guide_confirm_pass.set_sensitive(not busy and state.can_confirm_pass)
        if state.trial and state.trial.passes > 1:
            self.guide_confirm_pass.set_label(f"Count {state.trial.passes} Passes")
        else:
            self.guide_confirm_pass.set_label("Count Pass")
        self.guide_registration.set_sensitive(not busy and not (state.spots or state.sheet_exported))
        self.guide_marked_sheet.set_sensitive(not busy and state.registered)
        if self.tuning:
            self.send_warning_icon.set_visible(False)
            status = f"Spot {state.spot} · Cut Settings {self.guide_slot} · {state.sheet_status}"
            if busy:
                status = "Waiting for the cutter to finish…"
            elif not connected:
                status = "Select a cutter above to run a test pass."
            self.send_status.set_label(status)
            self.send_status.set_tooltip_text(status)
            self.send_status.remove_css_class("warning")
        guide_options = self.options(holder_profiles=False) if state.completed and state.trial else {}
        label = state.pass_label(guide_options)
        self.guide_send.set_label(label)
        differ = state.settings_differ(guide_options)
        title, _, body = state.summary(differ).partition("\n")
        self.guide_status.set_title(title)
        if not connected:
            body = "\n".join(filter(None, (body, "Select a cutter above to run a test pass.")))
        if state.resume_error:
            body = "\n".join(filter(None, (body, state.resume_error)))
        self.guide_status.set_subtitle("Waiting for the cutter to finish…" if self._sending else body)
        if hasattr(self, "guide_spot_selector"):
            self.guide_spot_selector.set_sensitive(not busy)
            self.guide_spot_selector.get_adjustment().set_upper(max(self.guide.max_spots, self.guide.spot))
            if int(self.guide_spot_selector.get_value()) != self.guide.spot:
                self.guide_spot_selector.set_value(self.guide.spot)
        self.guide_history.set_subtitle(state.history_text() or "Completed passes appear here.")
        self.guide_outcome.set_sensitive(not busy)
        self.guide_outcome.set_selected(tuple(starting_guide.OUTCOMES).index(state.outcome))
        advice = state.advice()
        self.guide_advice.set_subtitle(advice)
        self.guide_advice.set_visible(bool(advice))

    def on_guide_outcome(self, row, *_args):
        self.guide.inspect(tuple(starting_guide.OUTCOMES)[row.get_selected()])
        self.update_guide()

    def on_guide_sample(self, *_args):
        if self._sending:
            return
        shape = tuple(testcut.TEST_SHAPES)[self.guide_shape.get_selected()]
        size = tuple(starting_guide.SAMPLE_SIZES)[self.guide_size.get_selected()]
        try:
            self.guide.configure_sample(shape, size)
        except ValueError as error:
            self.toast(str(error))
        else:
            self.persist_guide()
        self.update_guide()
        self.update_tuning_preview()

    def set_guide_blade_values(self, values):
        fields = {"force": self.r_force, "speed": self.r_speed, "depth": self.r_depth, "passes": self.r_passes}
        previous, self._suppress = self._suppress, True
        try:
            for name, value in values.items():
                fields[name].set_value(-1 if value is None else value)
        finally:
            self._suppress = previous
        self.on_changed()

    def on_guide_start(self, *_args):
        device = graphtec.device_by_name(self._text(self.r_cutter))
        opts = self._blade_options()
        self.set_guide_blade_values(starting_guide.starting_values(device, opts["holder"], opts["blade_diameter_mm"]))
        suffix = "" if self.r_depth.get_value() >= 0 else " Set depth on the blade."
        self.toast("Starting settings applied." + suffix)

    def on_guide_use(self, *_args):
        settings = self.guide.tested_settings
        if self._sending or settings is None:
            return
        device = graphtec.device_by_name(self._text(self.r_cutter))
        if device != self.guide.trial.sheet.device or settings.holder != self._blade_options()["holder"]:
            self.toast("Select the tested cutter and tool holder first.")
            return
        previous, self._suppress = self._suppress, True
        try:
            self._load_blade_settings(settings)
        finally:
            self._suppress = previous
        self.on_changed()
        self.offer_tested_preset(settings, device.name)

    def offer_tested_preset(self, settings, cutter, name="", error=None):
        dialog = Adw.AlertDialog(
            heading="Save Material Preset?",
            body=error or "Enter a material name to save these settings.")
        entry = Gtk.Entry(text=name, placeholder_text="Material name", activates_default=True)
        dialog.set_extra_child(entry)
        dialog.add_response("skip", "Use Without Saving")
        dialog.add_response("save", "Save Preset")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("skip")

        def save(_dialog, response):
            if response != "save":
                return
            name = entry.get_text().strip()
            try:
                presets.save_tested_settings(name, settings, cutter)
            except (OSError, ValueError) as problem:
                self.offer_tested_preset(settings, cutter, name, str(problem))
            else:
                self.refresh_preset_choices(name)
                self.on_preset()
                self.toast(f"Saved {name}.")

        dialog.connect("response", save)
        dialog.present(self)

    def on_guide_next(self, *_args):
        if self._sending:
            return
        try:
            self.guide.next_spot()
        except ValueError as error:
            self.toast(str(error))
            return
        self.persist_guide()
        self.update_guide()
        self.update_tuning_preview()

    def on_guide_batch_changed(self, row, _param=None):
        if self._sending:
            return
        try:
            self.guide.set_batch_passes(int(row.get_value()))
        except ValueError as error:
            self.toast(str(error))
        self.update_guide()

    def on_guide_retry(self, *_args):
        if self._sending:
            return
        try:
            self.guide.retry_spot()
        except ValueError as error:
            self.toast(str(error))
            return
        self.persist_guide()
        self.update_guide()
        self.update_tuning_preview()
        self.toast(f"Spot {self.guide.spot} unlocked to retry.")

    def on_guide_confirm_pass(self, *_args):
        if self._sending:
            return
        try:
            self.guide.confirm_unconfirmed_pass()
        except ValueError as error:
            self.toast(str(error))
            return
        self.persist_guide()
        self.update_guide()
        self.update_tuning_preview()
        count = "pass" if self.guide.completed == 1 else "passes"
        self.toast(f"Spot {self.guide.spot} confirmed at {self.guide.completed} {count}.")

    def on_guide_reset(self, *_args):
        dialog = Adw.AlertDialog(heading="Start a New Test Sheet?",
                                 body="Start a new test sheet at Spot 1.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("new", "New Sheet")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def reset(_dialog, response):
            if response == "new" and not (self._sending):
                self.guide.reset()
                self.guide.placement = self.guide.make_placement(self.job, self.options())
                self.persist_guide()
                self.update_guide()
                self.update_tuning_preview()

        dialog.connect("response", reset)
        dialog.present(self)

    def persist_guide(self):
        try:
            self.guide.persist()
        except OSError as error:
            self.toast(f"Could not save the marked test sheet history. {error}")
            return False
        return True

    def change_guide_registration(self, row, *_args):
        self.guide.registered = row.get_active()
        if self.guide.placement is not None and not self.guide.spots:
            from dataclasses import replace
            self.guide.placement = replace(self.guide.placement, registered=self.guide.registered)
        self.update_guide()
        self.update_tuning_preview()

    # ---- machine calibration, stored in the cutter ------------------------
    def build_machine_calibration(self):
        """Calibrate Cutter: Studio's offset and distance calibration, stored
        in the cutter, as three numbered steps in a dialog of its own."""
        self._machine_cal = None
        self._machine_cal_connection = None
        self.calibration_dialog = Adw.Dialog(title="Calibrate Cutter", content_width=480, content_height=620)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                      margin_start=12, margin_end=12, margin_top=12, margin_bottom=18)
        scroll.set_child(box)
        view.set_content(scroll)
        self.calibration_dialog.set_child(view)

        def action(group, title, subtitle, label, callback, *, destructive=False):
            row = Adw.ActionRow(title=title, subtitle=subtitle)
            row.set_subtitle_lines(0)
            button = Gtk.Button(label=label)
            button.set_valign(Gtk.Align.CENTER)
            if destructive:
                button.add_css_class("destructive-action")
            button.connect("clicked", lambda *_: callback())
            row.add_suffix(button)
            group.add(row)
            return row, button

        status_group = Adw.PreferencesGroup()
        self.machine_status, read = action(status_group, "In the cutter", MACHINE_CALIBRATION["status"],
                                           "Read", self.read_machine_calibration)
        # Back to no correction at all: offset and distance to zero (still asks for confirmation).
        reset = Gtk.Button(label="Reset…", valign=Gtk.Align.CENTER,
                           tooltip_text="Reset cutter offset and distance to zero.")
        reset.connect("clicked", lambda *_: self.store_machine_calibration("reset"))
        self.machine_status.add_suffix(reset)
        self.machine_status.set_use_markup(False)
        self.machine_offset_warning, _ = action(
            status_group, "Cutline offset is on", "", "Clear", self.clear_software_offset)
        self.machine_offset_warning.set_visible(False)
        box.append(status_group)

        offset_group = Adw.PreferencesGroup()
        self.machine_sheet_row, _sheet = action(
            offset_group, "1  Print the calibration sheet", "Print at 100% scale (no fit-to-page).",
            "Save Sheet…", self.save_calibration_sheet)
        _, squares = action(offset_group, "2  Cut the squares", "Load the printed sheet on the mat.",
                            "Cut Squares…", self.cut_calibration_squares)
        rulers = Adw.ActionRow(title="3  Enter offset to align cut with cross",
                               subtitle=MACHINE_CALIBRATION["squares_hint"])
        rulers.set_subtitle_lines(0)
        offset_group.add(rulers)
        self.r_machine_x = _spin("X (mm)", -2, 2, 0, 0.05, 2, subtitle="+ moves cuts right, − moves left.")
        self.r_machine_y = _spin("Y (mm)", -2, 2, 0, 0.05, 2, subtitle="+ moves cuts down, − moves up.")
        offset_group.add(self.r_machine_x)
        offset_group.add(self.r_machine_y)
        self.r_machine_absolute = Adw.SwitchRow(
            title="Replace stored total",
            subtitle="Adds to the stored offset when off, or replaces it when on.")
        self.r_machine_absolute.connect("notify::active", self.on_machine_mode_changed)
        offset_group.add(self.r_machine_absolute)
        offset = Gtk.Button(label="Save Hardware Offset", halign=Gtk.Align.END, margin_top=8,
                            css_classes=["suggested-action"])
        offset.connect("clicked", lambda *_: self.store_machine_calibration("offset"))
        box.append(offset_group)
        box.append(offset)

        # Cuts the wrong size: Studio's distance adjustment, rarely needed.
        more_group = Adw.PreferencesGroup()
        distance_row = Adw.ExpanderRow(title="Distance Calibration")
        more_group.add(distance_row)
        for title, subtitle, label, callback, name in (
                ("Cut the distance lines", "Cuts two pairs of slits 200 mm apart on a plain sheet.",
                 "Cut Lines…", self.cut_distance_lines, "lines"),
                ("Distance map", "Reference diagram of slit positions.",
                 "Save Map…", self.save_distance_map, "map")):
            row = Adw.ActionRow(title=title, subtitle=subtitle)
            row.set_subtitle_lines(0)
            button = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
            button.connect("clicked", lambda *_, callback=callback: callback())
            row.add_suffix(button)
            distance_row.add_row(row)
            if name == "lines":
                lines = button
        self.r_machine_across = _spin("A to B (mm)", 196, 204, 200, 0.1, 1)
        self.r_machine_along = _spin("1 to 2 (mm)", 196, 204, 200, 0.1, 1)
        self.r_machine_across.connect("notify::value", lambda *_: self.update_machine_distance_preview())
        self.r_machine_along.connect("notify::value", lambda *_: self.update_machine_distance_preview())
        distance_row.add_row(self.r_machine_across)
        distance_row.add_row(self.r_machine_along)
        self.machine_distance_preview = Adw.ActionRow(title=MACHINE_CALIBRATION["lines_hint"])
        self.machine_distance_preview.set_subtitle_lines(0)
        distance = Gtk.Button(label="Save Distance", valign=Gtk.Align.CENTER)
        distance.connect("clicked", lambda *_: self.store_machine_calibration("distance"))
        self.machine_distance_preview.add_suffix(distance)
        distance_row.add_row(self.machine_distance_preview)

        # Lines cut again with an adjustment stored are measured through it, so that measurement
        # is not a ruler reading: it is added to what is stored. This was Save Distance's default.
        refine_row = Adw.ExpanderRow(title=MACHINE_CALIBRATION["refine_title"])
        more_group.add(refine_row)
        self.r_machine_refine_across = _spin("A to B (mm)", 196, 204, 200, 0.1, 1)
        self.r_machine_refine_along = _spin("1 to 2 (mm)", 196, 204, 200, 0.1, 1)
        self.r_machine_refine_across.connect("notify::value", lambda *_: self.update_machine_distance_preview())
        self.r_machine_refine_along.connect("notify::value", lambda *_: self.update_machine_distance_preview())
        refine_row.add_row(self.r_machine_refine_across)
        refine_row.add_row(self.r_machine_refine_along)
        self.machine_refine_preview = Adw.ActionRow(title=MACHINE_CALIBRATION["refine_hint"])
        self.machine_refine_preview.set_subtitle_lines(0)
        refine = Gtk.Button(label="Add to Distance", valign=Gtk.Align.CENTER)
        refine.connect("clicked", lambda *_: self.store_machine_calibration("distance", refine=True))
        self.machine_refine_preview.add_suffix(refine)
        refine_row.add_row(self.machine_refine_preview)

        box.append(more_group)
        protect_settings_wheel(view)
        self.calibration_box = box
        self.machine_buttons = [read, squares, offset, lines, distance, refine, reset]

    def calibration_sheet_name(self):
        name = self._text(self.r_sheet)
        return name if name in geometry.SHEETS else config.DEFAULT_SHEET

    def calibration_sheet_size(self):
        return geometry.sheet(self.calibration_sheet_name()).size(portrait=True)

    def build_calibration_squares(self):
        return machine_calibration.build_calibration_job(
            *self.calibration_sheet_size(), **machine_calibration.job_options(self.options()))

    def build_distance_lines(self):
        return machine_calibration.build_distance_job(
            *self.calibration_sheet_size(), **machine_calibration.job_options(self.options()))[1]

    def machine_calibration_reason(self, connection=None):
        connection = self._connection() if connection is None else connection
        return machine_calibration.unavailable_reason(
            self.selected_cutter(), self._text(self.r_cutter), connection, self.verified_wireless,
            busy=bool(self._sending or self._checking_status or self._job_locked))

    def machine_ready(self):
        return not self.machine_calibration_reason()

    def format_machine_status(self, stored=None):
        # The row's title already says "In the cutter".
        return machine_calibration.status_text(self.selected_cutter(), self._text(self.r_cutter), stored)

    def reset_machine_calibration_status(self):
        self._machine_cal = None
        self._machine_cal_connection = None
        if hasattr(self, "machine_status"):
            self.machine_status.set_subtitle(self.format_machine_status())

    def clear_machine_distances(self):
        for field in (self.r_machine_across, self.r_machine_along,
                      self.r_machine_refine_across, self.r_machine_refine_along):
            field.set_value(200)

    def sync_machine_inputs(self, stored=None):
        # The offset readings follow the exact-total switch. The distances are not touched here:
        # they are always exact readings, and start at 200 mm, which is no adjustment.
        if self.r_machine_absolute.get_active() and stored is not None:
            ox, oy = stored.offset_mm
            self.r_machine_x.set_value(ox)
            self.r_machine_y.set_value(oy)
        elif not self.r_machine_absolute.get_active():
            self.r_machine_x.set_value(0)
            self.r_machine_y.set_value(0)
        self.update_machine_distance_preview()

    def on_machine_mode_changed(self, *_args):
        known = self._machine_cal if self._machine_cal_connection == self._connection() else None
        self.sync_machine_inputs(known)

    def update_machine_distance_preview(self):
        if not hasattr(self, "machine_distance_preview"):
            return
        known = self._machine_cal if self._machine_cal_connection == self._connection() else None
        readout = machine_calibration.distance_readout(
            self.r_machine_across.get_value(), self.r_machine_along.get_value(), current=known, absolute=True)
        self.machine_distance_preview.set_subtitle(readout)
        if hasattr(self, "machine_refine_preview"):
            self.machine_refine_preview.set_subtitle(machine_calibration.distance_readout(
                self.r_machine_refine_across.get_value(), self.r_machine_refine_along.get_value(), current=known))

    def update_machine_calibration(self):
        connection = self._connection()
        reason = self.machine_calibration_reason(connection)
        for button in getattr(self, "machine_buttons", ()):
            button.set_sensitive(not reason)
            button.set_tooltip_text(reason or None)
        if hasattr(self, "machine_sheet_row"):
            self.machine_sheet_row.set_subtitle("At 100%, not fit to page.")
        if hasattr(self, "machine_offset_warning"):
            dx, dy = config.cut_offset()
            has_offset = bool(dx or dy)
            self.machine_offset_warning.set_visible(has_offset)
            if has_offset:
                self.machine_offset_warning.set_subtitle(
                    MACHINE_CALIBRATION["software_offset_warning"].format(dx=dx, dy=dy))
        if hasattr(self, "r_machine_refine_along") and connection[1] and connection != self._machine_readings_connection:
            if self._machine_readings_connection is not None:   # another cutter's distances
                self.clear_machine_distances()
            self._machine_readings_connection = connection
        if hasattr(self, "machine_status") and not self._checking_status:
            if self._machine_cal_connection != connection:
                self._machine_cal = None
                self._machine_cal_connection = None
            known = self._machine_cal if self._machine_cal_connection == connection else None
            # When calibration can't run, say why where the eye lands first.
            self.machine_status.set_subtitle(reason if reason and known is None
                                             else self.format_machine_status(known))
        self.update_machine_distance_preview()

    def _machine_confirm(self, kind, then, label, *, body=None, destructive=False, heading=None):
        dialog = Adw.AlertDialog(heading=heading or MACHINE_CALIBRATION[f"{kind}_title"],
                                 body=MACHINE_CALIBRATION[f"{kind}_prompt"] if body is None else body)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("ok", label)
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if destructive
                                       else Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response("cancel")
        dialog.set_default_response("cancel")
        dialog.connect("response", lambda _d, response: then() if response == "ok" else None)
        dialog.present(self)

    def save_calibration_sheet(self):
        try:
            plan = self.build_calibration_squares()
        except (ValueError, KeyError) as error:
            self.toast(str(error))
            return
        if plan.blocked:
            self.toast(plan.blocked[0])
            return
        def chosen(path):
            try:
                machine_calibration.write_calibration_sheet(path, plan)
            except OSError as error:
                self.toast(str(error))
            else:
                self.toast(MACHINE_CALIBRATION["sheet_saved"].format(sheet=self.calibration_sheet_name()))

        save_file(self, "Save Calibration Sheet", "calibration-sheet.pdf", chosen)

    def save_distance_map(self):
        try:
            lines = machine_calibration.distance_lines(*self.calibration_sheet_size())
        except ValueError as error:
            self.toast(str(error))
            return
        def chosen(path):
            try:
                machine_calibration.write_distance_map(path, lines)
            except OSError as error:
                self.toast(str(error))
            else:
                self.toast(MACHINE_CALIBRATION["map_saved"].format(sheet=self.calibration_sheet_name()))

        save_file(self, "Save Distance Map", "distance-map.svg", chosen)

    def cut_calibration_squares(self):
        self.send_calibration_cut(self.build_calibration_squares, "squares", "Calibration cut sent")

    def cut_distance_lines(self):
        self.send_calibration_cut(self.build_distance_lines, "lines", "Distance lines sent")

    def send_calibration_cut(self, build, kind, success):
        connection = self._connection()
        reason = self.machine_calibration_reason(connection)
        if reason:
            self.toast(reason)
            return
        try:
            plan = build()
        except (ValueError, KeyError) as error:
            self.toast(str(error))
            return
        if plan.blocked:
            self.toast(plan.blocked[0])
            return
        refusal = cutters.usb_refusal(connection, plan.device, self.selected_cutter())
        if refusal:
            self.toast(refusal)
            return

        def send():
            if not self.machine_ready() or self._connection() != connection:
                self.toast("The cutter connection changed. Try again.")
                return
            refusal = cutters.usb_refusal(connection, plan.device, self.selected_cutter())
            if refusal:
                self.toast(refusal)
                return
            self.lock_job_controls(True)
            self.guide.moved()
            self._sending = True
            self.update_send_actions()

            def work():
                try:
                    with cutters.open_link(connection, plan.device) as cutter:
                        errors = machine_calibration.machine_errors(cutter.device, cutter.can_read)
                        if errors:
                            raise ValueError(errors[0])
                        # Keep the link until the cutter has finished, as a normal cut does. Let go
                        # behind the last write, a Cameo 5 Alpha on Bluetooth LE was reported to stop
                        # after the first two of four lines; why it stops is not known.
                        sent = transport.run_when_ready(cutter, plan.steps, wait_done=True)
                    self._idle(self.toast, f"{success}: {sent:,} bytes")
                except Exception as exc:          # noqa: BLE001
                    self._idle(self.toast, f"Send failed: {exc}")
                finally:
                    self._idle(self._send_done)

            threading.Thread(target=work, daemon=True).start()

        body = f"{MACHINE_CALIBRATION[f'{kind}_prompt']}\n\n{machine_calibration.cut_summary(plan)}"
        self._machine_confirm(kind, send, "Cut", body=body, destructive=True)

    def read_machine_calibration(self):
        self.run_machine_calibration(None)

    def store_machine_calibration(self, kind, *, refine=False):
        if not self.machine_ready():
            self.toast(self.machine_calibration_reason() or "Connect an available cutter first.")
            return
        # The distances are stored as the readings they are, as Studio's rulers are: 200 mm is the
        # default, whatever the cutter holds. The offset has an adding mode, and so has the
        # adjusted measurement (`refine`), which has its own two fields.
        absolute = not refine if kind == "distance" else self.r_machine_absolute.get_active()
        readings = dict(x=self.r_machine_x.get_value(), y=self.r_machine_y.get_value(),
                        across=self.r_machine_across.get_value(), along=self.r_machine_along.get_value())
        if refine:
            readings.update(across=self.r_machine_refine_across.get_value(),
                            along=self.r_machine_refine_along.get_value())
        if kind == "offset":
            readings.update(across=None, along=None)
        elif kind == "distance":
            readings.update(x=None, y=None)
        known = self._machine_cal if self._machine_cal_connection == self._connection() else None
        if machine_calibration.nothing_measured(kind, absolute=absolute, current=known, **readings):
            # Readings that add nothing cannot take a stored value out again: offer that instead.
            offer = None if absolute else machine_calibration.zero_offer(kind, known)
            if offer is None:
                self.toast(MACHINE_CALIBRATION[
                    "distance_unchanged" if kind == "distance" and absolute else "nothing_measured"])
            else:
                self._machine_confirm(
                    kind, lambda: self.run_machine_calibration(kind, offer[0], absolute=True),
                    "Set to Zero", body=offer[1], destructive=True)
            return
        if known is None and not absolute and kind != "reset":
            # A save can fail after its write: only what was read shows whether this was added already.
            self.toast(MACHINE_CALIBRATION["unread"])
            return
        try:
            body = machine_calibration.store_preview(kind, readings, current=known, absolute=absolute)
        except ValueError as error:
            self.toast(str(error))
            return
        label = ("Reset" if kind == "reset" else "Save Offset" if kind == "offset"
                 else "Add to Distance" if refine else "Save Distance")
        self._machine_confirm(
            kind, lambda: self.run_machine_calibration(kind, readings, absolute=absolute, known=known),
            label, body=body, destructive=kind == "reset",
            heading=MACHINE_CALIBRATION["refine_confirm"] if refine else None)

    def run_machine_calibration(self, kind, readings=None, *, absolute=False, known=None):
        if not self.machine_ready():
            self.toast(self.machine_calibration_reason() or "Connect an available cutter first.")
            return
        connection = self._connection()
        previous_status = self.machine_status.get_subtitle()
        self._checking_status = True
        self.machine_status.set_subtitle(MACHINE_CALIBRATION["reading" if kind is None else "storing"])
        self.update_send_actions()

        def done(stored, error):
            self._checking_status = False
            if error:
                if self._connection() == connection:
                    self.machine_status.set_subtitle(previous_status)
                self.update_send_actions()
                self.toast(error)
                return
            if self._connection() == connection:
                self._machine_cal = stored
                self._machine_cal_connection = connection
                self.machine_status.set_subtitle(self.format_machine_status(stored))
            if self.r_machine_absolute.get_active():
                self.sync_machine_inputs(stored)
            elif kind == "offset":
                self.r_machine_x.set_value(0)
                self.r_machine_y.set_value(0)
            # Saved exact readings stay as typed: they are what is stored. A reset, or a measurement
            # added, leaves them saying something the cutter no longer holds, so they go back to
            # 200 mm (0.1 mm is too coarse to show what it holds: saved again it would change it).
            # The adjusted measurement goes back too: it is added once.
            if kind == "reset" or (kind == "distance" and not absolute):
                self.clear_machine_distances()
            self.update_machine_distance_preview()
            self.update_send_actions()
            key = "read" if kind is None else "reset_done" if kind == "reset" else "stored"
            self.toast(MACHINE_CALIBRATION[key])

        def work():
            try:
                with cutters.open_link(connection) as cutter:
                    errors = machine_calibration.machine_errors(cutter.device, cutter.can_read)
                    if errors:
                        raise ValueError(errors[0])
                    current = machine_calibration.read(cutter)
                    # The question showed what adding to `known` gives. A store that failed after its
                    # write, or another program, may have changed it since.
                    if known is not None and not absolute and kind != "reset" and current != known:
                        raise ValueError(MACHINE_CALIBRATION["changed"])
                    stored = current if kind is None else machine_calibration.write(
                        cutter, machine_calibration.target_for(
                            current, kind, absolute=absolute, **(readings or {})),
                        current=current)
            except Exception as exc:              # noqa: BLE001
                self._idle(done, None, str(exc))
            else:
                self._idle(done, stored, None)

        threading.Thread(target=work, daemon=True).start()

    def save_guide_marked_sheet(self, *_args):
        def chosen(path):
            try:
                self.guide.write_marked_sheet(path, self.job, self.options())
            except (OSError, ValueError, KeyError) as error:
                self.toast(str(error))
            else:
                self.toast("Saved the marked test sheet. Print at actual size.")
            self.update_guide()
            self.update_tuning_preview()

        save_file(self, "Save Marked Test Sheet", "material-test.svg", chosen)

    def guide_proposal(self):
        return self.guide.prepare(self._connection(), self.options(), self.job)

    def on_guide_pass(self, *_args):
        if self._sending or self._checking_status or not self.guide.can_cut or not self.wireless_ready():
            return
        try:
            trial = self.guide_proposal()
        except (ValueError, KeyError) as error:
            self.toast(str(error))
            return
        if self.guide.is_repeat(trial):
            self._guide_pass_response(None, "cut", trial)
            return
        dialog = Adw.AlertDialog(heading=self.guide.confirm_title(trial), body=self.guide.prompt(trial))
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("cut", "Cut")
        dialog.set_response_appearance("cut", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._guide_pass_response, trial)
        dialog.present(self)

    def _guide_pass_response(self, _dialog, response, trial):
        if response != "cut" or self._sending or self._checking_status or not self.guide.can_cut or not self.wireless_ready():
            return
        try:
            current = self.guide_proposal()
        except (ValueError, KeyError) as error:
            self.toast(str(error))
            return
        if trial != current:
            self.toast("Test settings or cutter connection changed. Review the pass again.")
            return
        refusal = cutters.usb_refusal(trial.connection, trial.sheet.device, self.selected_cutter())
        if refusal:
            self.toast(refusal)
            return
        if trial.placement.registered:
            try:
                self.guide.persist(pending=trial)
            except OSError as error:
                self.toast(f"Could not save the marked test sheet history. {error}")
                return
        self._sending = True
        self.update_send_actions()

        name = self.guide_pass_name

        def done(error=None):
            self.guide.record(trial, error, name)
            self._send_done()
            if self.persist_guide():
                done_msg = "Pass complete." if trial.passes == 1 else f"{trial.passes} passes complete."
                self.toast(str(error) if error else done_msg)

        def work():
            try:
                with cutters.open_link(trial.connection, trial.sheet.device) as cutter:
                    starting_guide.run_pass(cutter, trial)
            except Exception as error:
                self._idle(done, error)
            else:
                self._idle(done)

        threading.Thread(target=work, daemon=True).start()

    def on_test_cut(self, *_a):
        connection = self._connection()
        if connection[0] in bluetooth.BLUETOOTH_MODES and not connection[1]:
            self.toast("Select a Bluetooth cutter first.")
            return
        device = graphtec.device_by_name(self._text(self.r_cutter))
        opts = self.options()
        base = graphtec.CutSettings(force=opts["force"], speed=opts["speed"],
                                    passes=opts["passes"], depth=opts["depth"],
                                    **opts["blade_options"])
        try:
            ts = testcut.build(
                device, base,
                forces=self.r_test_force.get_text(),
                passes=self.r_test_passes.get_text(),
                sheet_w_mm=self.job.grid.sheet_w_mm if self.job else 215.9,
                sheet_h_mm=self.job.grid.sheet_h_mm if self.job else 279.4,
                offset_mm=opts["offset_mm"],
                shape=list(testcut.TEST_SHAPES)[self.r_test_shape.get_selected()],
                mat=opts["mat"], end_position=opts["end_position"],
                end_feed_mm=opts["end_feed_mm"])
        except ValueError as exc:
            self.toast(str(exc))
            return
        rows = "\n".join(f"{label}  {desc}" for label, desc in ts.map_rows())
        dialog = Adw.AlertDialog(
            heading=f"Cut {len(ts.cells)} test samples?",
            body="\n".join((f"{testcut.TEST_SHAPES[ts.shape]} · Load a blank offcut. Registration is off.",
                            *ts.notes)) + "\n\n" + rows)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("cut", "Cut")
        dialog.set_response_appearance("cut",
                                       Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.connect("response", self._test_cut_response, ts, connection)
        dialog.present(self)

    def _test_cut_response(self, _dialog, response, ts, connection):
        if response != "cut":
            return
        if self._sending or self._checking_status or not self.wireless_ready():
            self.toast(send_sections.BUSY)
            return
        self.guide.moved()
        refusal = cutters.usb_refusal(connection, ts.device, self.selected_cutter())
        if refusal:
            self.toast(refusal)
            return
        self._sending = True
        self.update_send_actions()

        def work():
            try:
                with cutters.open_link(connection, ts.device) as tr:
                    sent = transport.run_when_ready(tr, ts.steps, wait_done=True)
                self._idle(self.toast, f"Test cut sent: {sent:,} bytes")
            except Exception as exc:              # noqa: BLE001
                _log.exception("Send failed: %s", exc)
                self._idle(self.toast, f"Send failed: {exc}")
            finally:
                self._idle(self._send_done)

        threading.Thread(target=work, daemon=True).start()

    def selected_cutter(self):
        return list(cutters.MODELS)[self.r_send_cutter.get_selected()]

    def on_send_cutter(self, *_args):
        model = self.selected_cutter()
        if model == cutters.AUTO:
            self.on_bluetooth_selected()
        else:
            for index, device in enumerate(graphtec.DEVICES):
                if device.name == model:
                    self.r_cutter.set_selected(index)
                    break
        self.update_send_actions()

    def refresh_usb(self):
        if self._sending or self._connection_mode() != "auto":
            return False
        if cutters.usb_choices():
            self._startup_wireless_autoconnect = False
        self._refresh_cutter_list()
        self._update_scan_ui()
        if self._search_pending and not self._wireless_scanning and not self._checking_status:
            self._search_pending = False
            self.refresh_wireless(search=True)
        return False

    def _refresh_cutter_list(self):
        devices = {**cutters.usb_choices(), **self._wireless_choices}
        if cutters.wireless_endpoint(self.preferred_endpoint) and self.preferred_endpoint not in devices:
            self.preferred_endpoint = self.verified_wireless = None
        if devices != self._usb_devices:
            preferred = self.preferred_endpoint
            if cutters.wireless_endpoint(preferred) and self.verified_wireless != preferred:
                selected = None
            else:
                selected = cutters.detected_choice(devices, preferred)
            same_cutter = (selected is not None and selected == self._automatic_endpoint() and
                           devices[selected] == self._usb_devices.get(selected))
            self._usb_devices = devices
            with self.r_bluetooth.handler_block(self.endpoint_changed_id):
                self.r_bluetooth.set_model(Gtk.StringList.new(["Select a cutter", *devices.values()]))
                self.r_bluetooth.set_selected(list(devices).index(selected) + 1 if selected else 0)
            if same_cutter:
                return
            self.on_bluetooth_selected()
            if selected is None:   # otherwise on_bluetooth_selected is reading its status
                self.connection_status.set_subtitle("Select a cutter." if devices else cutters.NO_CUTTER_TEXT)

    def refresh_wireless(self, search=False):
        """Refresh the wireless list; a search also listens for unpaired
        Classic cutters (13 s), and is only run when asked for."""
        if search and (self._wireless_scanning or self._sending or self._checking_status):
            self._search_pending = True   # run it once the window is free
            self._update_scan_ui()
            return False
        if self._sending or self._wireless_scanning or self._checking_status:
            return False
        if self._connection_mode() != "auto":
            connection = self._connection()
            if (not search and connection == self.verified_wireless
                    and cutters.refresh_reads(connection, self.verified_wireless)):
                self.on_refresh_status(quiet=True)
            return False
        self._wireless_scanning = True
        self._update_scan_ui()

        def work():
            choices = {}
            try:
                choices = cutters.wireless_choices(search=search)
            except (transport.TransportError, OSError, RuntimeError):
                choices = {}
            finally:
                self._idle(self._wireless_done, choices)

        threading.Thread(target=work, daemon=True).start()
        return False

    def _wireless_done(self, choices):
        self._wireless_scanning = False
        selected = self._automatic_endpoint()
        last_label = self._wireless_choices.get(selected)
        self._wireless_choices = dict(choices)
        if last_label and cutters.wireless_endpoint(selected):
            # The selected cutter keeps the label it was chosen under, found again or not. A scan
            # can name it differently (an advertisement without its name), and a changed label
            # rebuilds the list, which reads the cutter's status as if it had just been chosen.
            self._wireless_choices[selected] = last_label
        self.refresh_usb()
        self._update_scan_ui()
        startup = self._startup_wireless_autoconnect
        self._startup_wireless_autoconnect = False
        if (startup and not self._sending and not self._checking_status
                and self.active_job is None and self._connection_mode() == "auto"):
            available = {**cutters.usb_choices(), **self._wireless_choices}
            auto = cutters.startup_wireless_choice(
                available, config.known_wireless_cutters(),
                preferred=self.preferred_endpoint or self._automatic_endpoint(),
            )
            if auto is not None:
                self.preferred_endpoint = auto
                self.on_refresh_status(pending="Connecting…", endpoint=auto)
                return False
        if (cutters.wireless_endpoint(self._automatic_endpoint())
                and cutters.refresh_reads(self._connection(), self.verified_wireless)):
            self.on_refresh_status()
        return False

    def on_scan_cutters(self, *_args):
        if self._connection_mode() == "auto":
            self.refresh_usb()
            self.refresh_wireless(search=True)
        else:
            self._scan_bluetooth(self.scan_cutters_button)

    def _update_scan_ui(self):
        """With no cutter available, offer a scan in the status row and say
        what is happening; once there is one, the header actions suffice."""
        if self._connection_mode() == "auto":
            none, scanning = not self._usb_devices, self._wireless_scanning or self._search_pending
        else:
            none = not self._bluetooth_devices and not self.r_bluetooth_id.get_text().strip()
            scanning = self._manual_scanning
        self.scan_cutters_button.set_visible(none)
        self.scan_cutters_button.set_sensitive(not scanning and not self._sending)
        self.refresh_cutters_button.set_visible(not none)
        if none:
            self.connection_status.set_subtitle(cutters.SCANNING_TEXT if scanning else cutters.NO_CUTTER_TEXT)

    def _automatic_endpoint(self):
        index = self.r_bluetooth.get_selected() - 1
        return list(self._usb_devices)[index] if 0 <= index < len(self._usb_devices) else None

    def _connection_mode(self):
        return ("auto", *bluetooth.BLUETOOTH_MODES)[self.r_connection.get_selected()]

    def on_connection_changed(self, *_args):
        mode = self._connection_mode()
        if not self._suppress:
            self._startup_wireless_autoconnect = False
        self.preferred_endpoint = None
        self.verified_wireless = None
        self._bluetooth_devices = []
        with self.r_bluetooth.handler_block(self.endpoint_changed_id):
            self.r_bluetooth.set_model(Gtk.StringList.new(["Select a cutter"]))
            self.r_bluetooth.set_selected(0)
        self.r_bluetooth_id.set_text("")
        self._usb_devices = {}
        self.r_bluetooth.set_visible(True)
        if mode == "auto":
            self._idle(self.refresh_usb)
        self.r_bluetooth_id.set_visible(mode != "auto")
        self.r_bluetooth_channel.set_visible(mode == "bluetooth")
        self.on_connection_target_changed()

    def on_connection_target_changed(self, *_args):
        if self.tools_connection is not None and self.tools_connection != self._connection():
            self.detected_tools = ()
            self.tools_connection = self.corrected_tools = None
        if self._machine_cal_connection is not None and self._machine_cal_connection != self._connection():
            self.reset_machine_calibration_status()
        changed = self.update_holder_labels()
        self._set_usb_access_needed(False)
        self.connection_status.set_subtitle("Not checked")
        self.scan_result.set_visible(False)
        self._update_scan_ui()
        if changed:
            self.on_changed()
        else:
            self.update_send_actions()

    def _scan_bluetooth(self, button):
        mode = self._connection_mode()
        if mode == "auto":
            self.refresh_usb()
            self.refresh_wireless(search=True)
            return

        def update(devices, error):
            if button is not None:
                button.set_sensitive(True)
            self._manual_scanning = False
            if mode != self._connection_mode():
                self._update_scan_ui()
                return
            if error:
                self.toast(error)
                self._update_scan_ui()
                return
            self._bluetooth_devices = devices
            self.r_bluetooth.set_model(Gtk.StringList.new(
                ["Select a cutter"] + [f"{name or 'Unnamed'} ({address})"
                                       for address, name in devices]))
            self.r_bluetooth.set_selected(0)
            if not devices:
                self.toast(f"No Silhouette cutter found over {bluetooth.BLUETOOTH_MODES[mode]}.")
            self._update_scan_ui()

        def work():
            try:
                devices, error = cutters.discover_desktop(mode), None
            except transport.TransportError as exc:
                devices, error = [], str(exc)
            except Exception as exc:  # the Scan button must come back whatever fails
                _log.exception("Bluetooth scan failed")
                devices, error = [], f"Bluetooth scan failed: {exc}"
            self._idle(update, devices, error)

        if button is not None:   # the Cutter menu and the command palette have no button of their own
            button.set_sensitive(False)
        self._manual_scanning = True
        self._update_scan_ui()
        threading.Thread(target=work, daemon=True).start()

    def select_detected(self, *_args):
        if self._checking_status:
            return
        self._startup_wireless_autoconnect = False
        if self._connection_mode() == "auto":
            endpoint = self._automatic_endpoint()
            if endpoint == self.preferred_endpoint:
                self.update_send_actions()
                return
            self.preferred_endpoint = endpoint
            if cutters.wireless_endpoint(endpoint):
                with self.r_bluetooth.handler_block(self.endpoint_changed_id):
                    self.r_bluetooth.set_selected(0)
                self.on_connection_target_changed()
                pending = "Pairing with cutter…" if cutters.unpaired(endpoint) else "Connecting…"
                self.on_refresh_status(pending=pending, endpoint=endpoint)
                return
        else:
            index = self.r_bluetooth.get_selected() - 1
            if 0 <= index < len(self._bluetooth_devices):
                mode = self._connection_mode()
                identifier = self._bluetooth_devices[index][0]
                old = self._connection()
                if old == self.verified_wireless and old[1] == identifier:
                    return
                with self.r_bluetooth.handler_block(self.endpoint_changed_id):
                    self.r_bluetooth.set_selected(0)
                self.r_bluetooth_id.set_text("")
                self.on_refresh_status(pending="Connecting…", endpoint=(mode, identifier),
                                       target=(mode, identifier, *old[2:]))
                return
        self.on_bluetooth_selected()

    def on_bluetooth_selected(self, *_args):
        index = self.r_bluetooth.get_selected() - 1
        if self._connection_mode() == "auto":
            endpoint = self._automatic_endpoint()
            model = cutters.auto_model(endpoint, self._usb_devices.get(endpoint, ""))
            if model and self.selected_cutter() == cutters.AUTO:
                self.r_cutter.set_selected(graphtec.DEVICES.index(model))
            self.on_connection_target_changed()
            if endpoint:
                # As in Studio, choosing a cutter reads its status, so a paired
                # cutter that is switched off is never shown as available; one a
                # search found is paired first.
                name = self._usb_devices.get(endpoint, "").split(" · ")[0]
                self.on_refresh_status(pending=f"Pairing with {name}…" if cutters.unpaired(endpoint)
                                       else "Checking…")
            return
        if 0 <= index < len(self._bluetooth_devices):
            identifier, name = self._bluetooth_devices[index]
            self.r_bluetooth_id.set_text(identifier)
            model = bluetooth.advertised_model(name)
            if model and self.selected_cutter() == cutters.AUTO:
                self.r_cutter.set_selected(graphtec.DEVICES.index(model))
            self.detect_tools()

    def _connection(self):
        mode = self._connection_mode()
        if mode == "auto":
            endpoint = self._automatic_endpoint()
            if endpoint and endpoint[0] in bluetooth.BLUETOOTH_MODES:
                return endpoint[0], endpoint[1]
            return mode, endpoint
        identifier = self.r_bluetooth_id.get_text().strip() or None
        if mode == "bluetooth":
            return mode, identifier, int(self.r_bluetooth_channel.get_value())
        return mode, identifier

    def update_holder_labels(self):
        buttons = getattr(self, "send_holder_buttons", None)
        if not buttons:
            return False
        device = graphtec.device_by_name(self._text(self.r_cutter))
        changed = self.tool_selection.bind(self._connection(), device)
        holder = int(self.r_holder.get_value()) if device.two_tools else 1
        choices = tooling.tool_choices(device)
        with self.r_tool_selection.handler_block(self.tool_picker_id):
            if tuple(choices) != self.tool_picker_choices:
                self.tool_picker_choices = tuple(choices)
                self.r_tool_selection.set_model(Gtk.StringList.new(list(choices.values())))
            self.r_tool_selection.set_selected(self.tool_picker_choices.index(self.tool_selection.selected(holder)))
        labels = tooling.holder_labels(self.detected_tools, device, self.tool_selection)
        for slot, button in buttons.items():
            label = labels[slot - 1] if slot <= len(labels) else f"Tool Holder {slot}"
            button.set_label(label.replace(" · ", "\n", 1))
            button.get_child().set_justify(Gtk.Justification.CENTER)
            button.get_child().set_wrap(True)
            button.update_property([Gtk.AccessibleProperty.LABEL], [label])
            button.set_tooltip_text(f"{label} (manually selected)" if self.tool_selection.selected(slot) else label)
        self.sync_kerf()
        return changed

    def kerf_holder(self):
        device = graphtec.device_by_name(self._text(self.r_cutter))
        return int(self.r_holder.get_value()) if device.two_tools else 1

    def sync_kerf(self):
        """Show the selected tool holder's kerf: its override or "Blade's kerf", and where it comes from."""
        if not hasattr(self, "r_kerf") or not hasattr(self, "r_kerf_limit"):
            return
        holder = self.kerf_holder()
        override = self.kerf_state.override[holder]
        was, self._suppress = self._suppress, True
        try:
            self.r_kerf.set_value(KERF_FROM_BLADE if override is None else override)
            self.r_kerf_join.set_selected(list(KERF_JOIN_LABELS).index(self.kerf_state.join))
            self.r_kerf_limit.set_value(self.kerf_state.limit)
        finally:
            self._suppress = was
        self.r_kerf_limit.set_visible(self.kerf_state.join == "miter")
        self.r_kerf.set_subtitle(self.kerf_state.note(holder, self.blade_kerf_table, self.tool_selection,
                                                      self.detected_tools))

    def on_kerf(self, *_args):
        if self._suppress or self.active_job is not None:
            return
        value = self.r_kerf.get_value()
        self.kerf_state.set(self.kerf_holder(), None if value < 0 else round(value, 3))
        self.on_changed()

    def on_blade_kerf(self, _row, _param, key):
        if self._suppress or self.active_job is not None:
            return
        width = round(self.blade_kerf_rows[key].get_value(), 3)
        try:
            config.save_blade_kerf(key, width)
        except (OSError, ValueError) as error:
            self.toast(f"The {tooling.BLADE_TYPES[key]}'s kerf was not saved: {error}")
        self.blade_kerf_table = {name: value for name, value in {**self.blade_kerf_table, key: width}.items() if value}
        self.on_changed()

    def on_kerf_corners(self, *_args):
        if self._suppress or self.active_job is not None:
            return
        self.kerf_state.join = list(KERF_JOIN_LABELS)[self.r_kerf_join.get_selected()]
        self.kerf_state.limit = float(self.r_kerf_limit.get_value())
        try:
            config.save_kerf_corners(self.kerf_state.join, self.kerf_state.limit)
        except (OSError, ValueError) as error:
            self.toast(f"Kerf corner settings were not saved: {error}")
        self.on_changed()

    def on_tool_selection(self, *_args):
        if self._suppress or self._sending or self._checking_status or self.active_job is not None:
            return
        if not self._connection()[1]:
            return
        device = graphtec.device_by_name(self._text(self.r_cutter))
        holder = int(self.r_holder.get_value()) if device.two_tools else 1
        choice = self.tool_picker_choices[self.r_tool_selection.get_selected()]
        self.tool_selection.select(holder, choice)
        self.on_changed()

    def apply_tool_detection(self, codes):
        """Take a holder reply, label the tabs, and send depth back to manual once."""
        self.detected_tools = tuple(codes)
        self.tools_connection = self._connection()
        self.update_holder_labels()
        self.correct_detected_depth()
        # A blade just reported can bring its own kerf: the job is rebuilt for it, so what
        # was checked is what the blade will cut.
        if self.kerf_state.settings(self.blade_kerf_table, self.tool_selection, self.detected_tools) != self.kerf_built:
            self.on_changed()

    def correct_detected_depth(self):
        # Not under a held slider, whose next move would undo it: letting go asks again.
        if self.active_job is not None or self._sending or self._depth_held():
            return
        device = graphtec.device_by_name(self._text(self.r_cutter))
        if device.two_tools and self.r_holder.get_value() != 1:
            return
        if self.tool_selection.selected(1):
            if self.tool_selection.manual_depth:
                was, self._suppress = self._suppress, True
                try:
                    self.r_depth.set_value(tooling.MANUAL_DEPTH)
                finally:
                    self._suppress = was
            return
        if not self.detected_tools or self.corrected_tools == self.detected_tools:
            return
        self.corrected_tools = self.detected_tools
        depth, reason = tooling.depth_correction(self.detected_tools, int(self.r_depth.get_value()))
        if depth is None:
            return
        self.r_depth.set_value(depth)
        self.toast(reason)

    def detect_tools(self):
        """Read the installed tools once for this connection, in the background."""
        connection = self._connection()
        device = graphtec.device_by_name(self._text(self.r_cutter))
        if (self._sending or self._checking_status or self.active_job is not None or not connection[1]
                or not device.detects_tools or self.tools_connection == connection):
            return

        self._checking_status = True
        self.update_send_actions()

        def done(codes):
            self._checking_status = False
            if connection == self._connection():
                if codes is None:
                    self.detected_tools = ()
                    self.tools_connection = connection
                    self.update_holder_labels()
                else:
                    self.apply_tool_detection(codes)
            else:
                self.detect_tools()
            self.update_send_actions()

        def work():
            try:
                with cutters.open_link(connection) as cutter:
                    codes = cutter.tool_codes()
            except Exception:                     # noqa: BLE001
                codes = None
            self._idle(done, codes)

        threading.Thread(target=work, daemon=True).start()

    def forget_tool_detection(self):
        self.detected_tools = ()
        self.tools_connection = None
        self.corrected_tools = None
        self.update_holder_labels()

    def on_refresh_status(self, *_a, pending="Checking…", endpoint=None, target=None, quiet=False):
        """Read the cutter's status. `quiet` is the periodic check that keeps the link open: it leaves
        the window usable and the status line as it is until the answer comes."""
        if self._sending or self._checking_status or self.active_job is not None:
            return
        original = self._connection()
        connection = target or endpoint or original
        automatic = self._connection_mode() == "auto"
        mode = connection[0]
        if not connection[1]:
            self.connection_status.set_subtitle("Select a cutter.")
            return
        self._checking_status = True
        if not quiet:
            self.update_send_actions()
            self.connection_status.set_subtitle(pending)

        def done(text, device, codes, cal=None, usb_blocked=False):
            self._checking_status = False
            self.update_send_actions()
            if original != self._connection():
                return
            if mode in bluetooth.BLUETOOTH_MODES:
                self.verified_wireless = connection if device is not None else None
                if device is not None:
                    try:
                        config.remember_wireless_cutter(connection[0], connection[1])
                    except OSError:
                        pass
                wireless = endpoint or self._automatic_endpoint()
                if device is None and automatic and cutters.wireless_endpoint(wireless):
                    self._wireless_choices.pop(wireless, None)
                    self.preferred_endpoint = None
                    self._refresh_cutter_list()
                    self._update_scan_ui()
                elif not automatic:
                    if device is None:
                        filtered = [(address, name) for address, name in self._bluetooth_devices
                                    if address != connection[1]]
                        if filtered != self._bluetooth_devices:
                            self._bluetooth_devices = filtered
                            with self.r_bluetooth.handler_block(self.endpoint_changed_id):
                                self.r_bluetooth.set_model(Gtk.StringList.new(["Select a cutter"] + [
                                    f"{name or 'Unnamed'} ({address})" for address, name in filtered]))
                            if self.r_bluetooth_id.get_text().strip() == connection[1]:
                                self.r_bluetooth_id.set_text("")
                    elif endpoint:
                        self.r_bluetooth_id.set_text(endpoint[1])
                        position = next((i for i, (address, _) in enumerate(self._bluetooth_devices, 1)
                                         if address == endpoint[1]), 0)
                        with self.r_bluetooth.handler_block(self.endpoint_changed_id):
                            self.r_bluetooth.set_selected(position)
                elif endpoint and endpoint in self._usb_devices:
                    with self.r_bluetooth.handler_block(self.endpoint_changed_id):
                        self.r_bluetooth.set_selected(list(self._usb_devices).index(endpoint) + 1)
                    self.on_connection_target_changed()
            self.connection_status.set_subtitle(text)
            self._set_usb_access_needed(usb_blocked)
            if device is not None and self.selected_cutter() == cutters.AUTO:
                self.r_cutter.set_selected(graphtec.DEVICES.index(device))
            if codes is not None:
                self.apply_tool_detection(codes)
            if cal is not None and self._connection() == connection:
                self._machine_cal = cal
                self._machine_cal_connection = connection
                self.machine_status.set_subtitle(self.format_machine_status(cal))
                if self.r_machine_absolute.get_active():
                    self.sync_machine_inputs(cal)
            self.update_send_actions()

        def work():
            device = None
            codes = None
            cal = None
            usb_blocked = False
            try:
                with cutters.open_link(connection) as cutter:
                    device, text, codes, cal = cutters.read_status(
                        cutter, firmware=mode in bluetooth.BLUETOOTH_MODES)
            except Exception as exc:
                if not isinstance(exc, (transport.UsbPermissionError, transport.NotFound)):
                    _log.exception("Status check failed: %s", exc)
                device = None
                usb_blocked = isinstance(exc, transport.UsbPermissionError)
                text = cutters.status_failure_text(exc)
            self._idle(done, text, device, codes, cal, usb_blocked)

        threading.Thread(target=work, daemon=True).start()

    def wireless_ready(self):
        connection = self._connection()
        return not cutters.wireless_refusal(connection, self.verified_wireless)

    def on_cut(self, *_a, scan_only=False, corner=False):
        if refusal := sheet_refusal(self):
            self.toast(refusal)
            return
        j = self.job
        refusal = cut_refusal(j, j, self._sending or self._checking_status) or (
            "" if self.wireless_ready() else "Check the cutter connection first.")
        if refusal:
            self.toast(refusal)
            return
        if not scan_only and j.settings.passes <= 0:
            self.toast(send_sections.NO_PASSES)
            return
        connection = self._connection()
        if connection[0] in bluetooth.BLUETOOTH_MODES and not connection[1]:
            self.toast("Select a Bluetooth cutter first.")
            return
        refusal = cutters.usb_refusal(connection, j.device, self.selected_cutter())
        if refusal:
            self.toast(refusal)
            return
        if corner:
            try:
                sample = corner_test.build(j, self.imported, self.template_shapes, self.r_bleed.get_value())
            except ValueError as error:
                self.toast(str(error))
                return
            dialog = Adw.AlertDialog(heading="Cut a corner test?", body=sample.describe())
            dialog.add_response("cancel", "Cancel")
            dialog.add_response("cut", "Cut Corner Test")
            dialog.set_response_appearance("cut", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.set_default_response("cancel")
            dialog.set_close_response("cancel")
            dialog.connect("response", self._cut_response, j, connection, False, sample)
            dialog.present(self)
            return
        conf = confirmation.build_send_confirmation(
            j, connection, scan_only=scan_only, bundle=self.pdf_bundle, artwork=self.imported
        )
        dialog = Adw.AlertDialog(heading=conf.title, body=conf.summary)
        exp = Gtk.Expander(label="Details")
        label = Gtk.Label(label=conf.details, wrap=True, xalign=0)
        exp.set_child(label)
        tested_check = None
        if conf.untested_presets:
            tested_check = Gtk.CheckButton(
                label="Tested on this stock (do not warn again)"
            )
            extra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            extra.append(tested_check)
            extra.append(exp)
            dialog.set_extra_child(extra)
        else:
            dialog.set_extra_child(exp)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("cut", conf.confirm_label)
        dialog.set_response_appearance(
            "cut",
            Adw.ResponseAppearance.DESTRUCTIVE if conf.destructive else Adw.ResponseAppearance.SUGGESTED,
        )
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._cut_response, j, connection, scan_only, None,
                       tested_check, conf.untested_presets)
        dialog.present(self)

    def _cut_response(self, _dialog, response, j, connection=("auto", None), scan_only=False, corner=None,
                      tested_check=None, untested_presets=()):
        if response != "cut":
            return
        if tested_check is not None and tested_check.get_active() and untested_presets:
            self.save_preference(lambda tested: config.set_presets_tested(untested_presets, tested), True)
            self._on_select_material_preset()
            self._update_summary_note(j)
        if refusal := sheet_refusal(self):
            self.toast(refusal)
            return
        refusal = cut_refusal(self.job, j, self._sending or self._checking_status) or (
            "" if self.wireless_ready() else "Check the cutter connection first.")
        if refusal:
            self.toast(refusal)
            return
        if not scan_only and j.settings.passes <= 0:
            self.toast(send_sections.NO_PASSES)
            return
        if connection != self._connection():
            self.toast("The cutter connection changed. Review and confirm the job again.")
            return
        refusal = cutters.usb_refusal(connection, j.device, self.selected_cutter())
        if refusal:
            self.toast(refusal)
            return
        checked = corner.job if corner else j
        steps = checked.registration_steps() if scan_only else checked.steps
        if not steps:
            self.toast("This job does not use registration.")
            return
        self.active_job = checked
        self.lock_job_controls(True)
        self.guide.moved()
        control = self.cut_control = (transport.CutControl(lambda: self._idle(self.update_send_actions))
                                      if not scan_only and corner is None else None)
        self._sending = True
        self.cut_button.set_sensitive(False)
        self.scan_button.set_sensitive(False)
        self.update_send_actions()
        self.scan_result.set_visible(False)
        matched = self.pdf_bundle
        row = matched.rows[int(self.r_sheet_page.get_value()) - 1] if matched else None
        report = self.sheet_report if matched else None

        copies, finished = self.matrix_copy, False

        def work():
            nonlocal finished
            mode = connection[0]
            try:
                with cutters.open_link(connection, j.device) as t:
                    started = time.monotonic()
                    transport.run_when_ready(t, steps, control=control, wait_done=bool(corner))
                message = ("Corner test sent." if corner else "Registration scan passed. No cut paths were sent."
                           if scan_only else matrix_copy.sheet_cut_message(j.copies)
                           if j.copies and j.copies.sheets > 1 else "Cut sent.")
                finished = not scan_only and corner is None
                self._idle(self._set_usb_access_needed, False)
                self._idle(self.toast, message)
            except transport.UsbPermissionError as exc:
                self._idle(self.connection_status.set_subtitle, linux_usb.BLOCKED_STATUS_TEXT)
                self._idle(self._set_usb_access_needed, True)
                self._idle(self.toast, str(exc))
            except transport.RegistrationFailed as exc:
                self._idle(self.show_registration_failure, str(exc), j, matched, row, report,
                              mode, time.monotonic() - started)
            except transport.CutCanceled as exc:
                self._idle(self.toast, str(exc))
            except Exception as exc:              # noqa: BLE001
                _log.exception("Send failed: %s", exc)
                self._idle(self.toast, f"Send failed: {exc}")
            self._idle(self._send_done)
            if finished:
                self._idle(self.finish_copy_sheet, copies, j.copies)

        threading.Thread(target=work, daemon=True).start()

    def show_registration_failure(self, message, j, matched, row, report, mode="auto", elapsed=None):
        heading = f'Sheet {row["sheet"]} registration failed' if row else 'Registration failed'
        notes = j.registration_notes(report, matched.near_marks(row) if matched else None)
        if report is None:
            notes.insert(0, "In Printed Sheet, open the print PDF to check each mark by name.")
        if matched:
            notes.append(matched.mat_placement())
        notes.append("Verify 100% print scale, uncovered marks, and no corner glare.")
        connection = bluetooth.BLUETOOTH_MODES.get(mode, "USB")
        scan_details = [f"{j.device.name} · {connection}"]
        if row:
            scan_details.append(f"PDF front page {row['frontPage']}")
        if elapsed is not None:
            scan_details.append(f"Scan rejected after {elapsed:.1f} s.")
        scan_details.append("Commands sent before the reply (one write per line)")
        scan_details.extend(j.registration_writes())
        detail = "\n\n".join([message, *notes])
        diagnostics = "\n\n".join([detail, "\n".join(scan_details)])
        self.scan_result.set_title(heading)
        self.scan_result.set_subtitle(diagnostics)
        self.scan_result.set_visible(True)
        self.sheet_result_group.set_visible(True)
        dialog = Adw.AlertDialog(heading=heading, body=detail)
        dialog.add_response("close", "Close")
        dialog.add_response("copy", "Copy scan details")
        dialog.add_response("sheet", "Review marks")
        dialog.add_response("troubleshoot", "Troubleshoot…")
        dialog.set_default_response("sheet")
        dialog.set_close_response("close")
        dialog.connect("response::copy", lambda *_: self.get_clipboard().set(diagnostics))
        dialog.connect("response::troubleshoot", lambda *_: self.troubleshoot_cut(REGISTRATION_PROBLEM))
        dialog.connect("response::sheet", lambda *_: self.stack.set_visible_child_name("sheet"))
        dialog.present(self)

    def _send_done(self):
        self.release_job()

    def release_job(self):
        """Return the window to an editable state after a send ends, however it ended."""
        self.cut_control = None
        self.active_job = None
        self._sending = False
        self.lock_job_controls(False)
        self.rebuild()
        self.update_send_actions()


class Application(Adw.Application):

    def __init__(self):
        super().__init__(application_id=APP_ID)
        Gtk.Window.set_default_icon_name(APP_ID)

    def do_activate(self):
        if self.props.active_window is None:
            apply_theme(config.theme(), text_size=config.text_size())
        win = self.props.active_window or Window(self)
        win.present()


def main(argv=None):
    debug_log.configure()
    app = Application()
    return app.run(argv or [])


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv))
