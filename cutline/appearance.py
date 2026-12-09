"""Cutline's themes and the colours they bring, shared by both frontends.

Dark follows the Craft apps' dark look: charcoal panels on a darker ground
with a blue accent. Light and System keep the toolkit's own light palette or
the desktop's. A theme changes only window chrome, panels and the canvas
around the page (the pasteboard and the cutting mat); design objects and cut
lines keep their colours in every theme.
"""

from .config import DEFAULT_THEME, THEMES  # noqa: F401 - the names the frontends offer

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

# Control boundaries the Dark theme draws, which need WCAG's 3:1 against what
# they sit on: a box on a panel, a field or a popup.
DARK_BOUNDARY_PAIRS = (("control_edge", "panel"), ("control_edge", "ground"), ("control_edge", "raised"),
                       ("accent", "panel"), ("accent", "ground"))

# Around the page: the pasteboard and the cutting mat, for a dark or a light window.
CANVAS = {
    True: {"pasteboard": "#646464", "mat": "#e0e0e0", "mat_grid": "#b4b4b4", "mat_edge": "#8a8a8a"},
    False: {"pasteboard": "#dfe3e9", "mat": "#f3f5f8", "mat_grid": "#cbd2da", "mat_edge": "#aab3bd"},
}

# Every (text, background) pair the Dark theme introduces; each must reach
# WCAG's 4.5:1 for body text.
DARK_TEXT_PAIRS = (
    ("text", "panel"), ("text", "ground"), ("text", "header"), ("text", "raised"),
    ("dim_text", "panel"), ("dim_text", "ground"), ("dim_text", "raised"),
    ("accent_text", "accent"), ("accent_link", "panel"), ("accent_link", "ground"),
)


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
