"""Stipple fills: dots inside a closed Design object.

A stipple is (layout, dots per square cm, dot size in mm, outline), kept where a sketch fill's
lines are (editor_model.Shape.sketch). Each dot is a small circle the tool draws or cuts. The
"stipple" layout is a staggered grid whose dots are moved a little off it, by the same amounts
every time, so what is sent is what the canvas showed. "staggered" and "grid" dots are not moved.
"""

from __future__ import annotations

import math
import random

from . import vector_regions

KIND = "stipple"
KINDS = {KIND: "Stipple", "staggered": "Staggered dots", "grid": "Dot grid"}
DEFAULT = (KIND, 20, 0.8, True)
DENSITY = (1, 400)          # dots per square cm
SIZE_MM = (0.2, 10)
MAX_DOTS = 5_000            # each one is a drop of the tool
DRAG_DOTS = 1_000
TOO_DENSE = f"The stipple fill has more than {MAX_DOTS:,} dots in this shape. Lower its density."
OVERLAP = "The stipple dots are too large for this density. Lower the dot size or density."

# How far a dot may leave its place on the grid, as a share of the gap between dots.
_SCATTER = 0.35


def spacing_mm(density, kind=KIND):
    """The distance between dots where there are `density` of them per square cm."""
    return math.sqrt(100 / density * (1 if kind == "grid" else 2 / math.sqrt(3)))


def problem(density, size, kind=KIND):
    """Why dots this large and this dense cannot be drawn apart from each other, or ""."""
    return OVERLAP if size > spacing_mm(density, kind) else ""


def estimate(contours, density):
    """About how many dots the contours hold, holes taken off."""
    return density / 100 * abs(sum(_signed_area(ring) for ring in _nested(contours)))


def _signed_area(ring):
    return sum(ax * by - bx * ay for (ax, ay), (bx, by) in zip(ring, (*ring[1:], ring[0]))) / 2


def _nested(contours):
    """The filled region as outlines one way round and holes the other."""
    return vector_regions.outlines(tuple(contours), nonzero=False)


def dots(contours, density, size, kind=KIND, *, wait=True):
    """The dots inside `contours` as rings of points, none crossing the outline. With wait=False,
    None when they would take too long to draw during a drag. Raises ValueError when there are too
    many or they would overlap."""
    if text := problem(density, size, kind):
        raise ValueError(text)
    inside = vector_regions.modify("Offset", (tuple(contours),), distance=-size / 2)
    if not inside:
        return ()
    about = estimate(inside, density)
    if about > MAX_DOTS * 1.2:
        raise ValueError(TOO_DENSE)
    if not wait and about > DRAG_DOTS:
        return None
    centers = _centers(inside, density, size, kind)
    if len(centers) > MAX_DOTS:
        raise ValueError(TOO_DENSE)
    ring = circle(size)
    return tuple(tuple((x + dx, y + dy) for dx, dy in ring) for x, y in centers)


def circle(size):
    """A dot around 0, 0."""
    # Within one plotter unit (0.05 mm) of a circle, and never fewer sides than an octagon.
    sides = max(8, math.ceil(math.pi / math.acos(max(0.0, 1 - 0.025 / (size / 2)))))
    return [(size / 2 * math.cos(math.tau * i / sides), size / 2 * math.sin(math.tau * i / sides))
            for i in range(sides)]


def _centers(contours, density, size, kind):
    gap = spacing_mm(density, kind)
    row_gap = gap if kind == "grid" else gap * math.sqrt(3) / 2
    # Two neighbors each moved this far toward the other still do not touch.
    scatter = min(_SCATTER * gap, (gap - size) / 2) if kind == KIND else 0
    xs = [x for ring in contours for x, _ in ring]
    ys = [y for ring in contours for _, y in ring]
    left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
    columns = math.floor((right - left) / gap) + 1
    rows = math.floor((bottom - top) / row_gap) + 1
    x0 = (left + right - (columns - 1) * gap) / 2
    y0 = (top + bottom - (rows - 1) * row_gap) / 2
    placed = []
    levels = [y0 + row * row_gap for row in range(-1, rows + 1)]
    for row, (y, reached) in enumerate(zip(levels, _reached(contours, levels, scatter)), -1):
        shift = x0 + ((gap / 4 if row % 2 else -gap / 4) if rows > 1 and kind != "grid" else 0)
        columns = set()
        for start, end in reached:
            columns.update(range(math.ceil((start - scatter - shift) / gap),
                                 math.floor((end + scatter - shift) / gap) + 1))
        for column in columns:
            chance = random.Random(f"{row} {column}")
            turn, reach = chance.random() * math.tau, scatter * math.sqrt(chance.random())
            placed.append((y + reach * math.sin(turn), shift + column * gap + reach * math.cos(turn), row, column))
    kept = _inside(contours, sorted(placed))
    if not kept:
        return _middle(contours, (top + bottom) / 2)
    # Back and forth along the rows, which keeps the lifted moves short.
    kept.sort(key=lambda dot: (dot[2], dot[3] if dot[2] % 2 else -dot[3]))
    return [(x, y) for y, x, _row, _column in kept]


def _reached(contours, levels, scatter):
    """For each row, the stretches of x where a dot moved up to `scatter` off it can be inside: the
    filled spans at the top of that band, and every edge within it. A thin shape across a large
    page would otherwise have a grid of millions of places to look at."""
    edges = sorted((min(a[1], b[1]), max(a[1], b[1]), a, b) for ring in contours
                   for a, b in zip(ring, (*ring[1:], ring[0])))
    level, upcoming = [], 0
    for y in levels:
        top, bottom = y - scatter, y + scatter
        while upcoming < len(edges) and edges[upcoming][0] <= bottom:
            level.append(edges[upcoming])
            upcoming += 1
        level = [edge for edge in level if edge[1] >= top]
        crossings, stretches = [], []
        for low, high, a, b in level:
            if low == high:
                stretches.append((min(a[0], b[0]), max(a[0], b[0])))
                continue
            ends = sorted(a[0] + (min(max(v, low), high) - a[1]) / (b[1] - a[1]) * (b[0] - a[0])
                          for v in (top, bottom))
            stretches.append((ends[0], ends[1]))
            if low <= top < high:
                crossings.append(a[0] + (top - a[1]) / (b[1] - a[1]) * (b[0] - a[0]))
        crossings.sort()
        yield (*stretches, *zip(crossings[::2], crossings[1::2]))


def _middle(contours, y):
    """One dot halfway across the widest part of the shape at `y`, for a shape the grid missed."""
    level = sorted(a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0]) for ring in contours
                   for a, b in zip(ring, (*ring[1:], ring[0])) if (a[1] > y) != (b[1] > y))
    spans = [(right - left, (left + right) / 2) for left, right in zip(level[::2], level[1::2])]
    return [(max(spans)[1], y)] if spans else []


def _inside(contours, placed):
    """The dots inside, by the even-odd rule. `placed` runs down the page, so only the edges
    level with a dot are looked at."""
    edges = sorted((min(a[1], b[1]), max(a[1], b[1]), a, b) for ring in contours
                   for a, b in zip(ring, (*ring[1:], ring[0])) if a[1] != b[1])
    kept, level, upcoming = [], [], 0
    for dot in placed:
        y, x = dot[:2]
        while upcoming < len(edges) and edges[upcoming][0] <= y:
            level.append(edges[upcoming])
            upcoming += 1
        level = [edge for edge in level if edge[1] > y]
        crossed = sum(x < a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0]) for _, _, a, b in level)
        if crossed % 2:
            kept.append(dot)
    return kept
