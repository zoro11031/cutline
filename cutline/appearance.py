"""Cutline's themes, the colours they bring and the compact metrics of the Craft
look, shared by both frontends.

Dark follows the Craft apps' dark look: charcoal panels on a darker ground with
a blue accent. Light is built from StencilCraft's light tokens with a blue
accent of its own, so the two themes agree. System keeps the desktop's look. A
theme changes only window chrome, panels and the canvas around the page (the
pasteboard, the cutting mat, the page's border); design objects, cut lines and
registration marks keep their colours in every theme.
"""

from .config import DEFAULT_TEXT_SIZE, DEFAULT_THEME, TEXT_SIZES, THEMES, text_scale  # noqa: F401 - what the frontends offer

# The Dark theme's chrome.
DARK = {
    "panel": "#323232",        # windows, panels and toolbars
    "ground": "#1e1e1e",       # fields and lists, the ground the panels sit on
    "header": "#2d2d2d",       # header and menu bars
    "raised": "#3c3c3c",       # buttons and popups
    "edge": "#555555",         # separators and outlines
    "text": "#e8e8e8",
    "dim_text": "#a8a8a8",     # placeholders and disabled labels, still legible
    "accent": "#378ef0",
    # Text on the accent: white reaches only about 3.3:1 on this blue, black about 6.3:1.
    "accent_text": "#000000",
    "accent_link": "#6aaef5",  # accent-coloured text on the panels
    "control_edge": "#8c8c8c", # the edge of an unticked check box or radio button
}

# The Light theme, from StencilCraft's light tokens (panel F3F5F8 on E6E9EE,
# white fields, text 1B1F27, muted 58606E). Their coral accent becomes a blue
# dark enough for white text, and their control edge (C3C9D3, under 1.6:1 on
# the panel) a grey that reaches 3:1.
LIGHT = {
    "panel": "#f3f5f8",
    "ground": "#ffffff",
    "header": "#e6e9ee",
    "raised": "#ffffff",
    "edge": "#d0d5dd",
    "text": "#1b1f27",
    "dim_text": "#58606e",
    "accent": "#0f6ad8",
    "accent_text": "#ffffff",
    "accent_link": "#0d64cc",  # a shade darker than the accent: 4.6:1 on the header bar
    "control_edge": "#7d8696",
}

THEME_COLORS = {"Dark": DARK, "Light": LIGHT}

# Every (text, background) pair a theme introduces; each must reach WCAG's
# 4.5:1 for body text. Icons are drawn in the text colours, so these cover them.
TEXT_PAIRS = (
    ("text", "panel"), ("text", "ground"), ("text", "header"), ("text", "raised"),
    ("dim_text", "panel"), ("dim_text", "ground"), ("dim_text", "raised"),
    ("dim_text", "header"),   # the dock's unselected tabs sit on the header colour
    ("accent_text", "accent"), ("accent_link", "panel"), ("accent_link", "ground"),
    ("accent_link", "header"), ("accent_link", "raised"),   # accent text in the header bar and in popups
)

# Control boundaries a theme draws, which need WCAG's 3:1 against what they sit
# on: a box on a panel, a field or a popup, and the accent's own edge.
BOUNDARY_PAIRS = (("control_edge", "panel"), ("control_edge", "ground"), ("control_edge", "raised"),
                  ("accent", "panel"), ("accent", "ground"), ("accent", "header"))   # the selected tab's marker

# Around the page: the pasteboard, the cutting mat (a rounded board) and the
# page's thin border, for a dark or a light window.
CANVAS = {
    True: {"pasteboard": "#646464", "mat": "#e0e0e0", "mat_grid": "#b4b4b4", "mat_edge": "#8a8a8a",
           "page_border": DARK["accent"]},
    False: {"pasteboard": "#dfe3e9", "mat": "#f3f5f8", "mat_grid": "#cbd2da", "mat_edge": "#aab3bd",
            "page_border": LIGHT["accent"]},
}

# The Craft apps' compact chrome, in logical pixels and points: small text, low
# controls, pill buttons and hairline dividers.
METRICS = {
    "text_pt": 9.0,            # body text
    "control": 26,             # buttons, fields and choosers
    "control_small": 22,       # segmented switches, status-bar pills, tab strips
    "radius": 4,               # fields and panels
    "pill": 11,                # buttons: just under half the control height (Qt drops a larger radius)
    "spacing": 6,
    "hairline": 1,
    "rail": 40,                # the tool rail's width
    "rail_button": 32,
    "rail_icon": 18,
    "mat_radius": 6,           # the cutting mat's corners, in millimetres on the canvas
}


def canvas_colors(dark):
    return CANVAS[bool(dark)]


def rgb(color):
    """(r, g, b) in 0..1 from '#rrggbb'."""
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) / 255 for i in (0, 2, 4))


def luminance(color):
    """WCAG 2 relative luminance of '#rrggbb'."""
    def linear(channel):
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(c) for c in rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(first, second):
    """WCAG 2 contrast ratio between two '#rrggbb' colours, 1 to 21."""
    dark, light = sorted((luminance(first), luminance(second)))
    return (light + 0.05) / (dark + 0.05)


def legible_on(background):
    """Black or white, whichever reads better on the background."""
    return max(("#000000", "#ffffff"), key=lambda text: contrast(text, background))
