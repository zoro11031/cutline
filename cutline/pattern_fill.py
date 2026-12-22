"""Pattern fill and wavy edge geometry in pure Python.

Generates clipped hatch/cross-hatch scanlines inside even-odd contours and
sinusoidal normal-displaced polylines along open or closed edges. All lengths
are in millimeters and angles in degrees.
"""

from __future__ import annotations

import dataclasses
import math
from typing import Iterable, Sequence

Point = tuple[float, float]
Segment = list[Point]

MAX_ITEMS = 20_000
MAX_POINTS = 500_000
MAX_MM = 100_000.0


@dataclasses.dataclass(frozen=True)
class FillSettings:
    """Parameters for hatch pattern generation."""

    line_interval_mm: float
    angle_deg: float = 0.0
    cross_hatch: bool = False
    bidirectional: bool = False
    overscan_mm: float = 0.0


def _check_finite_point(pt: Sequence[float]) -> Point:
    if len(pt) != 2:
        raise ValueError(f"Point must have 2 coordinates, got {len(pt)}")
    x = float(pt[0])
    y = float(pt[1])
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError(f"Point coordinates must be finite, got ({x}, {y})")
    return (x, y)


def _check_positive(value: float, max_val: float, name: str) -> float:
    val = float(value)
    if not math.isfinite(val) or val <= 0.0 or val > max_val:
        raise ValueError(f"{name} must be > 0 and <= {max_val} (got {value})")
    return val


def _check_non_negative(value: float, max_val: float, name: str) -> float:
    val = float(value)
    if not math.isfinite(val) or val < 0.0 or val > max_val:
        raise ValueError(f"{name} must be >= 0 and <= {max_val} (got {value})")
    return val


def _check_finite(value: float, name: str) -> float:
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite (got {value})")
    return val


def _bounds(polys: Sequence[Sequence[Point]]) -> tuple[float, float, float, float] | None:
    x0 = math.inf
    y0 = math.inf
    x1 = -math.inf
    y1 = -math.inf
    any_pt = False
    for poly in polys:
        for x, y in poly:
            any_pt = True
            if x < x0:
                x0 = x
            if y < y0:
                y0 = y
            if x > x1:
                x1 = x
            if y > y1:
                y1 = y
    if not any_pt:
        return None
    return (x0, y0, x1, y1)


def _inside(polys: Sequence[Sequence[Point]], px: float, py: float) -> bool:
    """Even-odd point-in-polygon test over a set of closed contours."""
    odd = False
    for poly in polys:
        n = len(poly)
        for i in range(n):
            ax, ay = poly[i]
            bx, by = poly[(i + 1) % n]
            if (ay > py) != (by > py) and px < ax + (py - ay) / (by - ay) * (bx - ax):
                odd = not odd
    return odd


def _crossings(
    polys: Sequence[Sequence[Point]],
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> list[float]:
    dx = bx - ax
    dy = by - ay
    ts: list[float] = []
    for poly in polys:
        n = len(poly)
        for i in range(n):
            px, py = poly[i]
            qx, qy = poly[(i + 1) % n]
            ex = qx - px
            ey = qy - py
            den = dx * ey - dy * ex
            if abs(den) < 1e-15:
                continue
            wx = px - ax
            wy = py - ay
            t = (wx * ey - wy * ex) / den
            u = (wx * dy - wy * dx) / den
            if 0.0 < t < 1.0 and 0.0 <= u < 1.0:
                ts.append(t)
    return ts


def _clip_scanline(
    polys: Sequence[Sequence[Point]],
    x_start: float,
    x_end: float,
    y: float,
) -> list[tuple[Point, Point]]:
    ts = [0.0]
    ts.extend(_crossings(polys, x_start, y, x_end, y))
    ts.append(1.0)
    ts.sort()

    dx = x_end - x_start
    segments: list[tuple[Point, Point]] = []
    for i in range(len(ts) - 1):
        t0 = ts[i]
        t1 = ts[i + 1]
        if t1 - t0 < 1e-12:
            continue
        t_mid = 0.5 * (t0 + t1)
        mx = x_start + dx * t_mid
        if _inside(polys, mx, y):
            p0 = (x_start + dx * t0, y)
            p1 = (x_start + dx * t1, y)
            if segments and math.hypot(p0[0] - segments[-1][1][0], p0[1] - segments[-1][1][1]) <= 1e-9:
                prev_start, _ = segments[-1]
                segments[-1] = (prev_start, p1)
            else:
                segments.append((p0, p1))
    return segments


def _hatch_single_angle(
    polys: list[list[Point]],
    spacing: float,
    angle_deg: float,
    bidirectional: bool,
    overscan_mm: float,
) -> list[Segment]:
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)

    local: list[list[Point]] = [
        [(x * cos_a + y * sin_a, -x * sin_a + y * cos_a) for x, y in poly]
        for poly in polys
    ]
    bbox = _bounds(local)
    if bbox is None:
        return []
    x0, y0, x1, y1 = bbox
    height = y1 - y0
    if height <= 0.0 or x1 <= x0:
        return []

    rows = max(1, math.floor(height / spacing))
    if rows > MAX_ITEMS:
        raise ValueError(f"line_interval_mm {spacing} would need more than {MAX_ITEMS} lines")
    edge_count = sum(len(p) for p in local)
    if rows * edge_count > 50 * MAX_POINTS:
        raise ValueError("Contours are too detailed for this line_interval_mm")

    start_y = y0 + (height - (rows - 1) * spacing) / 2.0
    out: list[Segment] = []

    for k in range(rows):
        y = start_y + k * spacing
        pieces = _clip_scanline(local, x0 - 1.0, x1 + 1.0, y)
        if overscan_mm > 0.0:
            pieces = [
                ((p0[0] - overscan_mm, p0[1]), (p1[0] + overscan_mm, p1[1]))
                for p0, p1 in pieces
            ]
        if bidirectional and (k % 2 == 1):
            pieces.reverse()
            pieces = [(p1, p0) for p0, p1 in pieces]

        for p0, p1 in pieces:
            w0 = (p0[0] * cos_a - p0[1] * sin_a, p0[0] * sin_a + p0[1] * cos_a)
            w1 = (p1[0] * cos_a - p1[1] * sin_a, p1[0] * sin_a + p1[1] * cos_a)
            out.append([w0, w1])
        if len(out) > MAX_ITEMS:
            raise ValueError(f"Hatch exceeded {MAX_ITEMS} segments")

    return out


def hatch_contours(
    contours: Iterable[Sequence[Sequence[float]]],
    settings: FillSettings,
) -> list[Segment]:
    """Generate clipped hatch line segments inside closed contours.

    Uses the even-odd rule so nested contours act as holes.
    """
    spacing = _check_positive(settings.line_interval_mm, MAX_MM, "line_interval_mm")
    angle = _check_finite(settings.angle_deg, "angle_deg")
    overscan = _check_non_negative(settings.overscan_mm, MAX_MM, "overscan_mm")

    polys: list[list[Point]] = []
    for contour in contours:
        pts = [_check_finite_point(p) for p in contour]
        if len(pts) >= 3:
            polys.append(pts)

    if not polys:
        return []

    segments = _hatch_single_angle(
        polys,
        spacing,
        angle,
        settings.bidirectional,
        overscan,
    )
    if settings.cross_hatch:
        cross_segments = _hatch_single_angle(
            polys,
            spacing,
            angle + 90.0,
            settings.bidirectional,
            overscan,
        )
        segments.extend(cross_segments)
        if len(segments) > MAX_ITEMS:
            raise ValueError(f"Cross-hatch exceeded {MAX_ITEMS} segments")
    return segments


def _build_walker(points: Sequence[Point], closed: bool) -> list[float]:
    cumulative = [0.0]
    acc = 0.0
    n = len(points)
    segs = n if closed else max(0, n - 1)
    for i in range(segs):
        ax, ay = points[i]
        bx, by = points[(i + 1) % n]
        acc += math.hypot(bx - ax, by - ay)
        cumulative.append(acc)
    return cumulative


def _walk_at(
    points: Sequence[Point],
    cumulative: Sequence[float],
    closed: bool,
    s: float,
) -> Point:
    total = cumulative[-1]
    s_clamped = min(max(s, 0.0), total)
    # Binary search for segment containing s_clamped.
    lo = 0
    hi = len(cumulative) - 2
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if cumulative[mid] < s_clamped:
            lo = mid
        else:
            hi = mid - 1
    seg = lo
    n = len(points)
    ax, ay = points[seg]
    bx, by = points[(seg + 1) % n if closed else seg + 1]
    seg_len = math.hypot(bx - ax, by - ay)
    if seg_len <= 0.0:
        return (ax, ay)
    t = min(max((s_clamped - cumulative[seg]) / seg_len, 0.0), 1.0)
    return (ax + (bx - ax) * t, ay + (by - ay) * t)


def _wrap_arc(s: float, total_len: float, closed: bool) -> float:
    if closed:
        return s % total_len
    return min(max(s, 0.0), total_len)


def wavy_edge(
    points: Sequence[Sequence[float]],
    *,
    amplitude_mm: float,
    wavelength_mm: float,
    closed: bool = False,
) -> list[Point]:
    """Displace a polyline sinusoidally along its local normal.

    For closed contours, the wavelength is adjusted slightly so a whole number
    of periods fits around the perimeter.
    """
    amp = _check_non_negative(amplitude_mm, MAX_MM, "amplitude_mm")
    wave = _check_positive(wavelength_mm, MAX_MM, "wavelength_mm")
    pts = [_check_finite_point(p) for p in points]

    if len(pts) < 2:
        return pts

    cumulative = _build_walker(pts, closed)
    total_len = cumulative[-1]
    if total_len <= 0.0:
        return pts

    periods = max(1.0, round(total_len / wave)) if closed else (total_len / wave)
    period = total_len / periods
    steps = max(2, math.ceil(total_len / (period / 16.0)))
    if steps > MAX_POINTS:
        raise ValueError(f"Wave exceeds {MAX_POINTS} points; increase wavelength_mm")

    count = steps if closed else steps + 1
    h = total_len / steps / 2.0
    out: list[Point] = []
    for i in range(count):
        s = i * total_len / steps
        px, py = _walk_at(pts, cumulative, closed, s)
        ax, ay = _walk_at(pts, cumulative, closed, _wrap_arc(s - h, total_len, closed))
        bx, by = _walk_at(pts, cumulative, closed, _wrap_arc(s + h, total_len, closed))
        tx = bx - ax
        ty = by - ay
        t_len = math.hypot(tx, ty)
        if t_len > 1e-12:
            tx /= t_len
            ty /= t_len
        else:
            tx, ty = 1.0, 0.0
        nx, ny = -ty, tx
        disp = amp * math.sin(math.tau * s / period)
        out.append((px + nx * disp, py + ny * disp))
    return out
