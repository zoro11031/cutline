"""Perforated cuts: a dashed line style cut as separate dashes.

Silhouette Studio 5.0.556.1 cuts an object with a dashed line style as one
short open cut per dash, with the head lifted across each gap. The lengths
below were read from its USB stream on a Cameo 4 (2026-12-10, 20 plotter
units per mm, line thickness 0). The pattern starts with a cut at the start
of each path and runs on around corners without restarting (a 31 mm square in
the same capture).
"""

from __future__ import annotations

import dataclasses
import math

from .template import CutPath

# (cut, gap, cut, gap, ...) in mm, keyed by the Design line style.
PATTERNS: dict[str, tuple[float, ...]] = {
    "dotted": (1.0, 1.0),
    "dashed": (2.5, 2.5),
    "dashed-5": (5.0, 5.0),
    "dashed-3-1": (3.0, 1.0),
    "dash-dot": (5.0, 1.5, 1.5, 1.5),
}

# Dashes shorter than this at the end of a path are not cut.
MIN_DASH_MM = 0.05


def pattern(style: str) -> tuple[float, ...] | None:
    """The dash pattern for a line style, or None for a solid line."""
    return PATTERNS.get(style)


def _check(lengths) -> tuple[float, ...]:
    values = tuple(float(v) for v in lengths)
    if len(values) < 2 or len(values) % 2 or not all(math.isfinite(v) and v > 0 for v in values):
        raise ValueError("A dash pattern is pairs of positive cut and gap lengths.")
    return values


def perforate(path: CutPath, lengths) -> tuple[CutPath, ...]:
    """The dashes of `path` cut with `lengths`, as open paths in path order."""
    lengths = _check(lengths)
    points = list(path.points) + ([path.points[0]] if path.closed and path.points else [])
    dashes: list[CutPath] = []
    index, left = 0, lengths[0]   # the pattern entry in progress and what remains of it
    current: list[tuple[float, float]] = [points[0]] if points else []

    def finish():
        if len(current) >= 2 and sum(math.dist(a, b) for a, b in zip(current, current[1:])) >= MIN_DASH_MM:
            dashes.append(dataclasses.replace(path, points=tuple(current), closed=False))

    for a, b in zip(points, points[1:]):
        seg = math.dist(a, b)
        done = 0.0
        while seg - done > 1e-9:
            step = min(left, seg - done)
            done += step
            left -= step
            t = done / seg
            p = (round(a[0] + (b[0] - a[0]) * t, 9), round(a[1] + (b[1] - a[1]) * t, 9))
            if t >= 1 - 1e-12:
                p = b
            if index % 2 == 0:
                current.append(p)
            if left <= 1e-9:
                if index % 2 == 0:
                    finish()
                    current = []
                else:
                    current = [p]
                index = (index + 1) % len(lengths)
                left = lengths[index]
    if index % 2 == 0:
        finish()
    return tuple(dashes)


def perforate_all(paths, style: str):
    """Each path as it is cut with `style`: dashes, or the path itself."""
    lengths = pattern(style)
    for path in paths:
        if lengths is None:
            yield path
        else:
            yield from perforate(path, lengths)
