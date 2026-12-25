"""Sketch and stipple edges: hand-drawn strokes or dots in place of an object's outline.

An edge (editor_model.Shape.edge) is ("sketch", strokes, wander in mm) or (pattern, spacing in mm,
dot size in mm). A sketch edge goes along the outline that many times, each stroke wandering up to
that far from it. "dots" are small circles centered on the outline, and "stipple" dots are moved a
little off it. The strokes and dots are the same every time, so what is sent is what the canvas
showed.
"""

from __future__ import annotations

import math
import random

from . import stipple

DOTTED = {"dots": "Dots", "stipple": "Stipple"}
PATTERNS = {"sketch": "Hand drawn", **DOTTED}
DEFAULT = ("sketch", 2, 0.4)
DOT_DEFAULT = ("dots", 2.0, 0.8)
STROKES = (1, 10)
WANDER_MM = (0.1, 5)
SPACING_MM = (0.2, 100)
MAX_DOTS = stipple.MAX_DOTS
MAX_POINTS = 100_000
TOO_LONG = "The sketch edge is too detailed for this shape. Lower its strokes or increase its wander."
TOO_DENSE = f"The edge has more than {MAX_DOTS:,} dots on this shape. Increase its dot spacing."
OVERLAP = "The edge's dots are too large for their spacing. Lower the dot size or increase the spacing."

# A stroke wanders one way and then another over this many times the distance it may wander.
_WAVE = 8
_STEPS = 10      # points between two turns of a stroke


def make(kind, strokes, wander, spacing, size):
    """The edge for a pattern, from the settings that pattern uses."""
    if kind in DOTTED:
        return kind, round(spacing, 2), round(size, 2)
    return kind, int(strokes), round(wander, 2)


def settings(edge):
    """(strokes, wander, spacing, size) for the fields that edit an edge. Those its pattern does not
    use hold their defaults."""
    if edge[0] in DOTTED:
        return *DEFAULT[1:], *edge[1:]
    return *edge[1:], *DOT_DEFAULT[1:]


def fields(kind):
    """Which of the (strokes, wander, spacing, size) fields a pattern uses."""
    dotted = kind in DOTTED
    return not dotted, not dotted, dotted, dotted


def reach(edge):
    """The farthest a stroke or dot can be from the outline."""
    kind, first, second = edge
    return second if kind not in DOTTED else second / 2 + (first / 2 if kind == "stipple" else 0)


def problem(spacing, size):
    """Why dots this large and this close cannot be drawn apart from each other, or ""."""
    return OVERLAP if size > spacing else ""


def marks(outlines, edge):
    """The strokes or dots along `outlines`, given as (points, closed), in the same form. Raises
    ValueError when there are too many or the dots would overlap."""
    kind, first, second = edge
    lines = [(points, _lengths(points, closed), closed) for points, closed in outlines]
    lines = [line for line in lines if line[1][-1] > 0]
    if kind not in DOTTED:
        return _strokes(lines, first, second)
    if text := problem(first, second):
        raise ValueError(text)
    if sum(lengths[-1] / first for _points, lengths, _closed in lines) > MAX_DOTS:
        raise ValueError(TOO_DENSE)
    ring = stipple.circle(second)
    return tuple((tuple((x + dx, y + dy) for dx, dy in ring), True)
                 for x, y in _centers(lines, first, second, kind == "stipple"))


def _lengths(points, closed):
    """How far along the outline each point is, and its first one again when it is closed."""
    out = [0.0]
    for a, b in zip(points, (*points[1:], points[0]) if closed else points[1:]):
        out.append(out[-1] + math.dist(a, b))
    return out


def _strokes(lines, strokes, wander):
    plans = []
    for points, lengths, closed in lines:
        turns = max(3, math.ceil(lengths[-1] / (_WAVE * wander)))
        plans.append((points, lengths, closed, turns))
    if sum(turns * _STEPS + len(points) for points, _lengths_, _closed, turns in plans) * strokes > MAX_POINTS:
        raise ValueError(TOO_LONG)
    found = []
    for number, (points, lengths, closed, turns) in enumerate(plans):
        ends = (*points, points[0]) if closed else points
        for stroke in range(strokes):
            chance = random.Random(f"{number} {stroke}")
            moves = []
            for _ in range(turns if closed else turns + 1):
                turn, reach = chance.random() * math.tau, wander * math.sqrt(chance.random())
                moves.append((reach * math.cos(turn), reach * math.sin(turn)))
            if closed:
                moves.append(moves[0])
            line, turn_mm = [], lengths[-1] / turns
            for (a, b), start, end in zip(zip(ends, ends[1:]), lengths, lengths[1:]):
                pieces = max(1, math.ceil((end - start) / turn_mm * _STEPS))
                line.extend(_moved(a, b, i / pieces, start + (end - start) * i / pieces, turn_mm, moves)
                            for i in range(pieces if end > start else 0))
            if not closed:
                line.append(_moved(ends[-1], ends[-1], 0, lengths[-1], turn_mm, moves))
            found.append((tuple(line), closed))
    return tuple(found)


def _moved(a, b, share, along, turn_mm, moves):
    """The point `share` of the way from a to b, moved as the stroke wanders `along` the outline."""
    turn = min(int(along / turn_mm), len(moves) - 2)
    ease = (1 - math.cos(math.pi * min(along / turn_mm - turn, 1))) / 2
    (ax, ay), (bx, by) = moves[turn], moves[turn + 1]
    return (a[0] + (b[0] - a[0]) * share + ax + (bx - ax) * ease,
            a[1] + (b[1] - a[1]) * share + ay + (by - ay) * ease)


def _centers(lines, spacing, size, scattered):
    """Places for the dots, evenly spaced along each outline. One that would touch a dot already
    placed, as in a sharp corner, is left out."""
    chance = random.Random(0)
    placed, cells = [], {}
    for points, lengths, closed in lines:
        count = max(1, min(round(lengths[-1] / spacing), math.floor(lengths[-1] / size)))
        ends = (*points, points[0]) if closed else points
        segment = 0
        for i in range(count if closed else count + 1):
            along = lengths[-1] * i / count
            while segment < len(lengths) - 2 and lengths[segment + 1] < along:
                segment += 1
            a, b = ends[segment], ends[segment + 1]
            share = (along - lengths[segment]) / ((lengths[segment + 1] - lengths[segment]) or 1)
            x, y = a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share
            if scattered:
                turn, reach = chance.random() * math.tau, spacing / 2 * math.sqrt(chance.random())
                x, y = x + reach * math.cos(turn), y + reach * math.sin(turn)
            column, row = math.floor(x / size), math.floor(y / size)
            near = (dot for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dot in cells.get((column + dx, row + dy), ()))
            if all(math.dist((x, y), dot) >= size - 1e-9 for dot in near):
                cells.setdefault((column, row), []).append((x, y))
                placed.append((x, y))
                if len(placed) > MAX_DOTS:      # even the shortest outline gets a dot
                    raise ValueError(TOO_DENSE)
    return placed
