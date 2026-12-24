"""Pattern fill and wavy edge geometry.

Generates clipped hatch/cross-hatch scanlines inside even-odd contours and
sinusoidal normal-displaced polylines along open or closed edges. All lengths
are in millimeters and angles in degrees.
"""

from __future__ import annotations

import array
import ctypes
import dataclasses
import itertools
import math
import sys
from typing import Iterable, Sequence

from . import _native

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


# Status codes of cutline_core_hatch.
_HATCH_STATUS = {
    1: "a required pointer was null",
    2: "the input was invalid",
    3: "a size or count overflowed",
    4: "the native library hit an internal error",
}


def _hatch_error(status: int, spacing: float) -> Exception:
    if status == 5:
        return ValueError(f"line_interval_mm {spacing} would need more than {MAX_ITEMS} lines")
    if status == 6:
        return ValueError("Contours are too detailed for this line_interval_mm")
    if status == 7:
        return ValueError(f"Hatch exceeded {MAX_ITEMS} segments")
    if status == 8:
        return ValueError("cannot convert float NaN to integer")
    if status == 9:
        return OverflowError("cannot convert float infinity to integer")
    _native.raise_status("Hatching", status, _HATCH_STATUS)


def _hatch_single_angle(
    polys: list[list[Point]],
    spacing: float,
    angle_deg: float,
    bidirectional: bool,
    overscan_mm: float,
) -> list[Segment]:
    lib = _native.require()
    hatch_fn = lib.cutline_core_hatch
    hatch_fn.argtypes = [
        ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
        ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_uint8, ctypes.c_double,
        ctypes.c_size_t, ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
    ]
    hatch_fn.restype = ctypes.c_int32

    coords = array.array("d", itertools.chain.from_iterable(itertools.chain.from_iterable(polys)))
    counts = array.array("I", map(len, polys))
    rad = math.radians(angle_deg)
    out_ptr = ctypes.c_void_p()
    out_len = ctypes.c_size_t()
    status = hatch_fn(
        coords.buffer_info()[0], len(coords) // 2,
        counts.buffer_info()[0], len(counts),
        spacing, math.cos(rad), math.sin(rad), bool(bidirectional), overscan_mm,
        MAX_ITEMS, 50 * MAX_POINTS,
        ctypes.byref(out_ptr), ctypes.byref(out_len),
    )
    if status != 0:
        raise _hatch_error(status, spacing)
    try:
        values = array.array("d", ctypes.string_at(out_ptr.value, out_len.value))
    finally:
        lib.cutline_core_free_buffer(out_ptr, out_len)
    if sys.byteorder == "big":
        values.byteswap()
    v = iter(values)
    return [[(x0, y0), (x1, y1)] for x0, y0, x1, y1 in zip(v, v, v, v)]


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
