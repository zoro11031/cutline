"""Perforated cuts: a dashed line style cut as separate dashes.

Silhouette Studio 5.0.556.1 cuts an object with a dashed line style as one
short open cut per dash, with the head lifted across each gap. The lengths
below were read from its USB stream on a Cameo 4 (2026-12-10, 20 plotter
units per mm, line thickness 0). The pattern starts with a cut at the start
of each path and runs on around corners without restarting (a 31 mm square in
the same capture).
"""

from __future__ import annotations

import array
import ctypes
import dataclasses
import itertools
import math
import struct

from . import _native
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


_NATIVE_HEADER = struct.Struct("<2I")
# Status 2 means a point is not finite; the Python splitter handles that input.
_PERFORATE_INVALID = 2
_PERFORATE_STATUS = {
    0: "the native library returned no output",
    1: "a required pointer was null",
    2: "a point is not finite",
    3: "a size or count overflowed",
    4: "the path needs too many dashes; use longer cut and gap lengths",
    5: "the native library hit an internal error",
}
_native_lib_cache: ctypes.CDLL | None = None
_native_perforate_fn = None
_native_free_fn = None


def _native_perforator():
    global _native_lib_cache, _native_perforate_fn, _native_free_fn
    lib = _native.load()
    if lib is None:
        return None, None
    if lib is not _native_lib_cache:
        try:
            perf_fn = lib.cutline_core_perforate_path
            free_fn = lib.cutline_core_free_buffer
        except AttributeError:
            return None, None
        perf_fn.argtypes = [
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint8,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_size_t),
        ]
        perf_fn.restype = ctypes.c_int32
        _native_lib_cache = lib
        _native_perforate_fn = perf_fn
        _native_free_fn = free_fn
    return _native_perforate_fn, _native_free_fn


def _perforate_native(path: CutPath, lengths: tuple[float, ...]) -> tuple[CutPath, ...] | None:
    perf_fn, free_fn = _native_perforator()
    if perf_fn is None:
        return None
    n_pts = len(path.points)
    if n_pts < 2:
        return ()

    try:
        pts = array.array("d", itertools.chain.from_iterable(path.points))
        pat = array.array("d", lengths)
    except (TypeError, ValueError, OverflowError):
        return None

    out_ptr = ctypes.c_void_p()
    out_len = ctypes.c_size_t()
    rc = perf_fn(
        pts.buffer_info()[0],
        n_pts,
        1 if path.closed else 0,
        pat.buffer_info()[0],
        len(pat),
        ctypes.byref(out_ptr),
        ctypes.byref(out_len),
    )
    if rc != 0 or not out_ptr.value or out_len.value < _NATIVE_HEADER.size:
        if out_ptr.value:
            free_fn(out_ptr, out_len)
        if rc == _PERFORATE_INVALID:
            return None
        _native.raise_status("Perforating a path", rc, _PERFORATE_STATUS)

    try:
        mv = memoryview((ctypes.c_ubyte * out_len.value).from_address(out_ptr.value))
        n_dashes, n_out_pts = _NATIVE_HEADER.unpack_from(mv, 0)
        if n_dashes == 0:
            return ()
        offset = _NATIVE_HEADER.size
        dash_lengths = struct.unpack_from(f"<{n_dashes}I", mv, offset)
        offset += n_dashes * 4
        coords = struct.unpack_from(f"<{n_out_pts * 2}d", mv, offset)
        dashes: list[CutPath] = []
        idx = 0
        for count in dash_lengths:
            end = idx + count * 2
            dash_pts = tuple(zip(coords[idx:end:2], coords[idx + 1:end:2]))
            dashes.append(dataclasses.replace(path, points=dash_pts, closed=False))
            idx = end
        return tuple(dashes)
    finally:
        free_fn(out_ptr, out_len)


def _perforate_python(path: CutPath, lengths: tuple[float, ...]) -> tuple[CutPath, ...]:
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


def perforate(path: CutPath, lengths) -> tuple[CutPath, ...]:
    """The dashes of `path` cut with `lengths`, as open paths in path order."""
    lengths = _check(lengths)
    native = _perforate_native(path, lengths)
    if native is not None:
        return native
    return _perforate_python(path, lengths)


def perforate_all(paths, style: str):
    """Each path as it is cut with `style`: dashes, or the path itself."""
    lengths = pattern(style)
    for path in paths:
        if lengths is None:
            yield path
        else:
            yield from perforate(path, lengths)
