"""Shared design tokens used by both Qt QSS and GTK CSS."""

# Primary accent adapted to surface lightness (WCAG-checked in qt_controls.py).
ACCENT_LIGHT = "#3d5599"
ACCENT_DARK = "#4c64ad"
ACCENT_FG = "#ffffff"

# Semantic destructive action color.
DESTRUCTIVE_LIGHT = "#c0392b"
DESTRUCTIVE_DARK = "#e05c54"

# Spacing scale (px).
SPACE_XS = 4
SPACE_SM = 8
SPACE_MD = 12
SPACE_LG = 16

# Standard control heights (px).
CONTROL_HEIGHT = 30
TOOLBAR_HEIGHT = 36

# Result of a check, as (normal, colorblind mode). White symbols on these pass 4.5:1.
CHECK_GOOD = ("#15784e", "#1764ad")
CHECK_BAD = ("#ae3332", "#b55713")
# The symbols in a result badge, in units of its radius around its center.
BADGE_TICK = ((-0.44, 0.04), (-0.12, 0.36), (0.46, -0.32))
BADGE_BANG = ((0.0, -0.52), (0.0, 0.12))
BADGE_BANG_DOT = (0.0, 0.48)


def check_color(good, colorblind=False):
    """The color of a passed or failed check, or None before there is a result."""
    return None if good is None else (CHECK_GOOD if good else CHECK_BAD)[bool(colorblind)]
