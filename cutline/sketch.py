"""Sketch fills: hatch lines or stipple dots inside a closed Design object.

A sketch is (line spacing in mm, angle in degrees, crosshatch, outline). The lines take the
object's action, layer and tool holder; the outline is left out of the job when `outline` is
False. The hatching itself is pattern_fill.hatch_contours. A stipple fill takes the place of the
lines with dots, as ("stipple", dots per square cm, dot size in mm, outline): see stipple.py.
"""

from __future__ import annotations

from collections import OrderedDict
import math

from . import pattern_fill, stipple

DEFAULT = (2.0, 45, False, True)
PATTERNS = {"lines": "Lines", "crosshatch": "Crosshatch", stipple.KIND: "Stipple"}
SPACING_MM = (0.2, 100)
TOO_DENSE = "The sketch fill has too many lines for this shape. Increase its line spacing."

# Pieces shorter than this, left where a line clips a corner, are not worth a pen or blade drop.
MIN_LINE_MM = 0.1
# Lines times outline points. Hatching takes seconds past MAX_WORK, and longer than a frame past DRAG_WORK.
MAX_WORK = 2_000_000
DRAG_WORK = 20_000

_CACHE_SIZE = 256
_cache: OrderedDict = OrderedDict()


def pattern(sketch):
    """Which of PATTERNS a sketch fill draws."""
    return stipple.KIND if sketch[0] == stipple.KIND else "crosshatch" if sketch[2] else "lines"


def make(kind, spacing, angle, density, size, outline):
    """The sketch fill for a pattern, from the settings that pattern uses."""
    if kind == stipple.KIND:
        return kind, int(density), round(size, 2), outline
    return round(spacing, 2), int(angle), kind == "crosshatch", outline


def _work(contours, spacing, angles):
    points = sum(len(ring) for ring in contours)
    rows = 0
    for angle in angles:
        s, c = math.sin(math.radians(angle)), math.cos(math.radians(angle))
        across = [y * c - x * s for ring in contours for x, y in ring]
        rows += (max(across) - min(across)) / spacing
    return rows * points


def marks(key, contours, sketch, *, wait=True):
    """The hatch lines inside `contours`, as (start, end) pairs, or the dots of a stipple fill, as
    rings of points. `key` names the outline, so the marks of an outline seen before are not worked out again. With wait=False, None when they would take
    too long to draw during a drag. Raises ValueError when there are too many."""
    key = (key, *sketch[:3])
    found = _cache.get(key)
    if found is not None:
        _cache.move_to_end(key)
        return found
    contours = tuple(contours() if callable(contours) else contours)
    if not contours:
        return ()
    found = (stipple.dots(contours, *sketch[1:3], wait=wait) if sketch[0] == stipple.KIND
             else _hatch(contours, *sketch[:3], wait))
    if found is not None:
        _cache[key] = found
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    return found


def _hatch(contours, spacing, angle, cross, wait):
    work = _work(contours, spacing, (angle, angle + 90) if cross else (angle,))
    if work > MAX_WORK:
        raise ValueError(TOO_DENSE)
    if not wait and work > DRAG_WORK:
        return None
    settings = pattern_fill.FillSettings(spacing, angle, cross_hatch=cross, bidirectional=True)
    try:
        segments = pattern_fill.hatch_contours(contours, settings)
    except ValueError as error:
        raise ValueError(TOO_DENSE) from error
    return tuple((tuple(a), tuple(b)) for a, b in segments if math.dist(a, b) >= MIN_LINE_MM)
