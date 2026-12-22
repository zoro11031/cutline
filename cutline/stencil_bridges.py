"""Stencil bridge splitting and leather punch point placement."""

from __future__ import annotations

import math
from typing import Iterable, Sequence

Point = tuple[float, float]

# Standard leather punch hole diameters in millimeters.
PUNCH_SIZES_MM: tuple[float, ...] = (1.0, 3.0, 5.0)

_MAX_PUNCH_POINTS = 100_000
_EPS = 1e-12


def _validate_positive_finite(value: float, name: str) -> float:
    val = float(value)
    if not math.isfinite(val) or val <= 0.0:
        raise ValueError(f"{name} must be a positive finite number")
    return val


def _validate_points(points: Iterable[Sequence[float]]) -> list[Point]:
    validated: list[Point] = []
    for pt in points:
        if len(pt) != 2:
            raise ValueError("each point must be an (x, y) pair")
        x = float(pt[0])
        y = float(pt[1])
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError("point coordinates must be finite")
        validated.append((x, y))
    if len(validated) < 2:
        raise ValueError("polyline must contain at least two points")
    return validated


def _build_edges(
    points: list[Point], closed: bool
) -> tuple[list[tuple[Point, Point, float, float]], float]:
    edges: list[tuple[Point, Point, float, float]] = []
    total = 0.0
    n = len(points)
    pair_count = n if closed else n - 1
    for i in range(pair_count):
        p0 = points[i]
        p1 = points[(i + 1) % n]
        seg_len = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        if seg_len > 0.0:
            next_total = total + seg_len
            edges.append((p0, p1, total, next_total))
            total = next_total
    if total <= 0.0:
        raise ValueError("polyline must have positive length")
    return edges, total


def _point_at(edges: list[tuple[Point, Point, float, float]], total: float, s: float) -> Point:
    if s <= 0.0:
        return edges[0][0]
    if s >= total:
        return edges[-1][1]
    for p0, p1, s0, s1 in edges:
        if s <= s1:
            t = (s - s0) / (s1 - s0)
            return (p0[0] + t * (p1[0] - p0[0]), p0[1] + t * (p1[1] - p0[1]))
    return edges[-1][1]


def _slice_polyline(
    edges: list[tuple[Point, Point, float, float]],
    total: float,
    start_s: float,
    end_s: float,
) -> list[Point]:
    out: list[Point] = [_point_at(edges, total, start_s)]
    for _, p1, _, s1 in edges:
        if start_s + _EPS < s1 < end_s - _EPS:
            if math.hypot(p1[0] - out[-1][0], p1[1] - out[-1][1]) > _EPS:
                out.append(p1)
    end_pt = _point_at(edges, total, end_s)
    if math.hypot(end_pt[0] - out[-1][0], end_pt[1] - out[-1][1]) > _EPS:
        out.append(end_pt)
    return out


def punch_points(
    points: Iterable[Sequence[float]],
    *,
    spacing_mm: float,
    diameter_mm: float,
    closed: bool = False,
) -> list[Point]:
    """Return evenly spaced punch centers along an open or closed polyline.

    For closed polylines, spacing adjusts slightly so the points wrap evenly
    around the perimeter without overlapping at the seam.
    """
    spacing = _validate_positive_finite(spacing_mm, "spacing_mm")
    _validate_positive_finite(diameter_mm, "diameter_mm")
    pts = _validate_points(points)
    edges, total = _build_edges(pts, closed)

    if closed:
        count = max(1, round(total / spacing))
        step = total / count
    else:
        count = math.floor(total / spacing) + 1
        step = spacing

    if count > _MAX_PUNCH_POINTS:
        raise ValueError(f"more than {_MAX_PUNCH_POINTS} punch points; increase spacing_mm")

    return [_point_at(edges, total, k * step) for k in range(count)]


def bridge_contour(
    points: Iterable[Sequence[float]],
    *,
    bridge_width_mm: float,
    count: int = 2,
    closed: bool = True,
) -> list[list[Point]]:
    """Split a contour into open cut segments separated by evenly spaced bridges.

    Each bridge leaves a gap of ``bridge_width_mm`` along the contour so stencil
    islands stay attached to the surrounding sheet.
    """
    width = _validate_positive_finite(bridge_width_mm, "bridge_width_mm")
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValueError("count must be an integer >= 1")
    pts = _validate_points(points)
    edges, total = _build_edges(pts, closed)

    if count * width >= total:
        raise ValueError("bridges cover the entire perimeter")

    segments: list[list[Point]] = []
    if closed:
        period = total / count
        cut_len = period - width
        for i in range(count):
            start_s = i * period
            end_s = start_s + cut_len
            segments.append(_slice_polyline(edges, total, start_s, end_s))
    else:
        cut_len = (total - count * width) / (count + 1)
        for i in range(count + 1):
            start_s = i * (cut_len + width)
            end_s = total if i == count else start_s + cut_len
            segments.append(_slice_polyline(edges, total, start_s, end_s))

    return segments
