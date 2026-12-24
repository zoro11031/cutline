"""Warp presets for the Design editor: bend the selection as one piece.

Each preset moves a point by where it sits in the selection's box: `u` runs
from -1 at the left edge to 1 at the right, and `v` from -1 at the top to 1
at the bottom. The amount runs from -1 to 1. Every preset keeps its box from
folding over itself across that range, so an outline that does not cross
itself still does not after a warp.

The results are ordinary paths. Curves are flattened to within `TOLERANCE_MM`,
so everything downstream cuts what the canvas shows.
"""

from __future__ import annotations

import math
from dataclasses import replace

from . import editor_model as model
from . import geometry

TOLERANCE_MM = 0.02
MAX_SPLITS = 12         # halvings of one edge; far more than the tolerance needs
MIN_SPAN_MM = 1e-6
# Bulge, Dome and Bowl scale the height. Inward they stop at a quarter of it,
# because at zero the two edges would meet.
INWARD = 0.75
# How much narrower Taper's narrow edge gets at full amount. The sides also
# never lean past 45 degrees, or a line of text would shear out of shape.
TAPER = 0.75


def _arc(u, v, w, h, a):
    """The box bent around a circle, up to a half turn. The inside edge keeps
    its length, so the radius never reaches zero."""
    turn = abs(a) * math.pi
    inside = w / turn
    side = 1 if a > 0 else -1
    angle = u * turn / 2
    radius = inside + (1 - side * v) * h / 2
    return radius * math.sin(angle), side * (inside - radius * math.cos(angle))


def _arch(u, v, w, h, a):
    return u * w / 2, v * h / 2 - a * w / 2 * (1 - u * u)


def _height(a, u):
    """How much taller the box is at u, for the presets that scale it."""
    return 1 + (a if a > 0 else INWARD * a) * (1 - u * u)


def _dome(u, v, w, h, a):
    return u * w / 2, h / 2 - (1 - v) * h / 2 * _height(a, u)


def _bowl(u, v, w, h, a):
    return u * w / 2, (1 + v) * h / 2 * _height(a, u) - h / 2


def _bulge(u, v, w, h, a):
    return u * w / 2, v * h / 2 * _height(a, u)


def _wave(u, v, w, h, a):
    return u * w / 2, v * h / 2 + a * w / 6 * math.sin(math.pi * u)


def _rise(u, v, w, h, a):
    return u * w / 2, v * h / 2 - a * w / 4 * math.sin(math.pi * u / 2)


def _taper(u, v, w, h, a):
    toward = (1 - v) / 2 if a > 0 else (1 + v) / 2
    inset = min(TAPER * w / 2, h) * abs(a) * toward
    return u * (w / 2 - inset), v * h / 2


_PRESETS = {
    "arc": ("Arc", _arc), "arch": ("Arch", _arch), "dome": ("Dome", _dome), "bowl": ("Bowl", _bowl),
    "bulge": ("Bulge", _bulge), "wave": ("Wave", _wave), "rise": ("Rise", _rise), "taper": ("Taper", _taper),
}
STYLES = {key: label for key, (label, _function) in _PRESETS.items()}
DEFAULT_AMOUNT = 50


def _bent(points, closed, place):
    """The outline with every edge drawn through `place`, split until the
    straight pieces stay within the tolerance of the curve."""
    ends = list(points)
    if closed:
        ends.append(ends[0])
    out = [place(ends[0])]

    def edge(a, pa, b, pb, splits):
        at = [(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t) for t in (0.25, 0.5, 0.75)]
        placed = [place(p) for p in at]
        # Three points, because an S curve crosses its chord in the middle.
        if splits and any(_from_chord(p, pa, pb) > TOLERANCE_MM for p in placed):
            edge(a, pa, at[1], placed[1], splits - 1)
            edge(at[1], placed[1], b, pb, splits - 1)
        else:
            out.append(pb)

    for a, b in zip(ends, ends[1:]):
        edge(a, out[-1], b, place(b), MAX_SPLITS)
    if closed:
        out.pop()
    return tuple(out)


def _from_chord(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length)) if length else 0.0
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _turned(points, angle):
    if not angle:
        return tuple(points)
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return tuple((c * x - s * y, s * x + c * y) for x, y in points)


def _box(outlines):
    left, top, right, bottom = geometry.points_bounds([p for points in outlines for p in points])
    return left, top, right - left, bottom - top


def warp_selection(shapes, selection, style, amount):
    """The selected objects warped together, as (shapes, selection). `amount`
    is a percentage from -100 to 100; a negative one warps the other way.

    Objects that all share one rotation are warped along it, so turned text
    arches across its own baseline and not across the page."""
    shapes, selection = tuple(shapes), tuple(selection)
    if style not in _PRESETS:
        raise ValueError("Choose a warp style.")
    if not math.isfinite(amount) or not amount or abs(amount) > 100:
        raise ValueError("Enter a warp amount from -100 to 100 other than 0.")
    if not selection:
        raise ValueError("Select text or shapes to warp.")
    if any(shapes[i].sticker for i in selection):
        raise ValueError("Placed images cannot be warped. Deselect the image first.")

    turns = {round(shapes[i].rotation % 360, 6) for i in selection}
    turn = turns.pop() if len(turns) == 1 else 0
    paths = {i: shapes[i].paths() for i in selection}
    flat = {i: [_turned(path.points, -turn) for path in paths[i]] for i in selection}
    left, top, w, h = _box([points for outlines in flat.values() for points in outlines])
    label, function = _PRESETS[style]
    if w < MIN_SPAN_MM or (h < MIN_SPAN_MM and style in ("dome", "bowl", "bulge", "taper")):
        raise ValueError(f"{label} has no effect on a straight line. Choose another style.")
    a, cx, cy = amount / 100, left + w / 2, top + h / 2

    def place(point):
        u = (point[0] - cx) / (w / 2)
        v = (point[1] - cy) / (h / 2) if h >= MIN_SPAN_MM else 0.0
        return function(u, v, w, h, a)

    bent = {i: [_bent(points, path.closed, place) for points, path in zip(flat[i], paths[i])] for i in selection}
    # The warped selection stays centered where it was.
    x, y, bw, bh = _box([points for outlines in bent.values() for points in outlines])
    dx, dy = cx - x - bw / 2, cy - y - bh / 2
    out = list(shapes)
    for i in selection:
        moved = tuple(replace(path, points=_turned(((px + dx, py + dy) for px, py in points), turn))
                      for points, path in zip(bent[i], paths[i]))
        shape = shapes[i]
        out[i] = replace(model.styled_contours(moved, shape, compound=shape.kind == "Compound"),
                         shadow=shape.shadow, gradient=shape.gradient, pattern=shape.pattern)
    return tuple(out), selection
