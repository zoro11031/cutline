"""Sketch fills: lines or dots inside a closed Design object.

A sketch is (line spacing in mm, angle in degrees, crosshatch, outline). The lines take the
object's action, layer and tool holder; the outline is left out of the job when `outline` is
False. The hatching itself is pattern_fill.hatch_contours. The other line patterns put their
name first: (pattern, line spacing, angle, outline). Dots are (layout, dots per square cm, dot
size in mm, outline): see stipple.py.
"""

from __future__ import annotations

from collections import OrderedDict
import math

from . import insets, pattern_fill, stipple, vector_regions

DEFAULT = (2.0, 45, False, True)
# Patterns that keep their name in the sketch. ROUND ones follow the outline and have no angle.
ROUND = {"concentric": "Concentric", "spiral": "Spiral"}
NAMED = {"dashes": "Dashes", "waves": "Waves", "zigzag": "Zigzag", **ROUND}
PATTERNS = {"lines": "Lines", "crosshatch": "Crosshatch", **NAMED, **stipple.KINDS}
SPACING_MM = (0.2, 100)
TOO_DENSE = "The sketch fill has too many lines for this shape. Increase its line spacing."

# Pieces shorter than this, left where a line clips a corner, are not worth a pen or blade drop.
MIN_LINE_MM = 0.1
# Lines times outline points. Hatching takes seconds past MAX_WORK, and longer than a frame past DRAG_WORK.
MAX_WORK = 2_000_000
DRAG_WORK = 20_000
MAX_LINES = pattern_fill.MAX_ITEMS
# Points in the waves or zigzags that are clipped to the outline.
MAX_WAVE_POINTS = 200_000
DRAG_WAVE_POINTS = 5_000

_CACHE_SIZE = 256
_cache: OrderedDict = OrderedDict()


def pattern(sketch):
    """Which of PATTERNS a sketch fill draws."""
    return sketch[0] if isinstance(sketch[0], str) else "crosshatch" if sketch[2] else "lines"


def make(kind, spacing, angle, density, size, outline):
    """The sketch fill for a pattern, from the settings that pattern uses."""
    if kind in stipple.KINDS:
        return kind, int(density), round(size, 2), outline
    if kind in ROUND:
        return kind, round(spacing, 2), 0, outline
    if kind in NAMED:
        return kind, round(spacing, 2), int(angle), outline
    return round(spacing, 2), int(angle), kind == "crosshatch", outline


def settings(sketch):
    """(spacing, angle, density, size) for the fields that edit a sketch fill. Those its pattern
    does not use hold their defaults."""
    kind = pattern(sketch)
    spacing, angle = DEFAULT[:2]
    density, size = stipple.DEFAULT[1:3]
    if kind in stipple.KINDS:
        density, size = sketch[1:3]
    elif kind in ROUND:
        spacing = sketch[1]
    elif kind in NAMED:
        spacing, angle = sketch[1:3]
    else:
        spacing, angle = sketch[:2]
    return spacing, angle, density, size


def fields(kind):
    """Which of the (spacing, angle, density, size) fields a pattern uses."""
    dotted = kind in stipple.KINDS
    return not dotted, not dotted and kind not in ROUND, dotted, dotted


def closed(sketch):
    """Whether the marks of a sketch fill are rings rather than open lines."""
    return sketch[0] == "concentric" or sketch[0] in stipple.KINDS


def _work(contours, spacing, angles):
    points = sum(len(ring) for ring in contours)
    rows = 0
    for angle in angles:
        s, c = math.sin(math.radians(angle)), math.cos(math.radians(angle))
        across = [y * c - x * s for ring in contours for x, y in ring]
        rows += (max(across) - min(across)) / spacing
    return rows * points


def marks(key, contours, sketch, *, wait=True):
    """The marks of a sketch fill inside `contours`, each a line or ring of points (see closed).
    `key` names the outline, so the marks of an outline seen before are not worked out again. With
    wait=False, None when they would take too long to draw during a drag. Raises ValueError when
    there are too many."""
    key = (key, *sketch[:3])
    found = _cache.get(key)
    if found is not None:
        _cache.move_to_end(key)
        return found
    contours = tuple(contours() if callable(contours) else contours)
    if not contours:
        return ()
    if sketch[0] in stipple.KINDS:
        found = stipple.dots(contours, *sketch[1:3], sketch[0], wait=wait)
    else:
        found = _lines(contours, pattern(sketch), *settings(sketch)[:2], wait)
    if found is not None:
        _cache[key] = found
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    return found


def _lines(contours, kind, spacing, angle, wait):
    angles = (angle, angle + 90) if kind in ("crosshatch", *ROUND) else (angle,)
    work = _work(contours, spacing, angles)
    if work > MAX_WORK:
        raise ValueError(TOO_DENSE)
    if not wait and work > DRAG_WORK:
        return None
    if kind in ROUND:
        levels = insets.levels(contours, spacing, spacing, TOO_DENSE)
        found = insets.spiral(levels) if kind == "spiral" else [ring for _depth, rings in levels for ring in rings]
    elif kind in ("waves", "zigzag"):
        found = _waves(contours, spacing, angle, kind == "zigzag", wait)
        if found is None:
            return None
    else:
        fill = pattern_fill.FillSettings(spacing, angle, cross_hatch=kind == "crosshatch", bidirectional=True)
        try:
            found = pattern_fill.hatch_contours(contours, fill)
        except ValueError as error:
            raise ValueError(TOO_DENSE) from error
        if kind == "dashes":
            found = _dashes(contours, found, spacing, angle)
    found = tuple(tuple(map(tuple, line)) for line in found if _longer(line, MIN_LINE_MM))
    if len(found) > MAX_LINES:
        raise ValueError(TOO_DENSE)
    return found


def _longer(line, length):
    for a, b in zip(line, line[1:]):
        length -= math.dist(a, b)
        if length <= 0:
            return True
    return False


def _turned(points, angle):
    """Points turned so that lines at `angle` run level."""
    s, c = math.sin(math.radians(angle)), math.cos(math.radians(angle))
    return tuple((x * c + y * s, y * c - x * s) for x, y in points)


def _dashes(contours, lines, spacing, angle):
    """Lines cut into dashes twice as long as the spacing, with a gap of one spacing between them.
    Each row starts half a step along from the one before, as bricks do."""
    level = [_turned(ring, angle) for ring in contours]
    left = min(x for ring in level for x, _ in ring)
    top = min(y for ring in level for _, y in ring)
    step = 3 * spacing
    if sum(math.dist(*line) for line in lines) / step > MAX_LINES:
        raise ValueError(TOO_DENSE)
    found = []
    for line in lines:
        (a, y), (b, _) = _turned(line, angle)
        start = left + (step / 2 if math.floor((y - top) / spacing) % 2 else 0)
        pieces = []
        for n in range(math.floor((min(a, b) - start) / step), math.floor((max(a, b) - start) / step) + 1):
            low, high = max(min(a, b), start + n * step), min(max(a, b), start + n * step + 2 * spacing)
            if high > low:
                pieces.append(((low, y), (high, y)))
        if a > b:
            pieces = [(end, begin) for begin, end in reversed(pieces)]
        found.extend(_turned(piece, -angle) for piece in pieces)
    return found


def _waves(contours, spacing, angle, zigzag, wait):
    """Waves or zigzags a line spacing apart. One wave is twice as long as the spacing, and half as
    high from trough to crest."""
    level = [_turned(ring, angle) for ring in contours]
    left, right = min(x for ring in level for x, _ in ring), max(x for ring in level for x, _ in ring)
    top, bottom = min(y for ring in level for _, y in ring), max(y for ring in level for _, y in ring)
    # Within half a plotter unit (0.025 mm) of a smooth wave.
    steps = 2 if zigzag else max(8, math.ceil(7 * math.sqrt(spacing)))
    dx = 2 * spacing / steps
    columns = math.ceil((right - left) / dx) + 2
    rows = math.ceil((bottom - top) / spacing - 0.5) + 1
    if columns * rows > MAX_WAVE_POINTS:
        raise ValueError(TOO_DENSE)
    if not wait and columns * rows > DRAG_WAVE_POINTS:
        return None
    height = [spacing / 4 * math.cos(math.tau * i / steps) for i in range(steps)]
    first = top + spacing / 2
    waves = [[(left - dx / 2 + i * dx, first + row * spacing + height[i % steps]) for i in range(columns)]
             for row in range(rows)]
    placed = []
    for line in vector_regions.clip_lines(level, waves):
        if line[0][0] > line[-1][0]:
            line = line[::-1]
        placed.append((round((line[0][1] - first) / spacing), line))
    # Back and forth along the rows, which keeps the lifted moves short.
    placed.sort(key=lambda item: (item[0], -item[1][0][0] if item[0] % 2 else item[1][0][0]))
    return [_turned(line[::-1] if row % 2 else line, -angle) for row, line in placed]
