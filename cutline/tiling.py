"""Tile oversized cut geometry into physical sheets with overlap and marks.

Geometry is clipped to each tile's rectangle using Liang-Barsky segment
clipping. Closed contours wholly inside a tile stay closed; contours that cross
a tile boundary become open runs ending on the edge, with no synthetic seam
cuts added along the tile boundary. Registration corner brackets and overlap
guide segments are emitted separately from cut paths.
"""

from __future__ import annotations

import dataclasses
import math
from typing import Iterable

from .template import CutPath, finish_svg, svg_number

_MERGE_TOL_MM = 1e-9
_MARK_MARGIN_MM = 4.0
_GUIDE_LENGTH_MM = 5.0


@dataclasses.dataclass(frozen=True)
class TileSpec:
    """Configuration for splitting paths into tiled sheets."""

    tile_width_mm: float
    tile_height_mm: float
    overlap_mm: float = 0.0
    max_tiles: int = 4096
    mark_arm_mm: float = 5.0


@dataclasses.dataclass(frozen=True)
class TilePage:
    """One non-empty tile in local coordinates with cut paths, guides, and marks."""

    col: int
    row: int
    origin_x_mm: float
    origin_y_mm: float
    width_mm: float
    height_mm: float
    paths: tuple[CutPath, ...]
    guides: tuple[CutPath, ...]
    marks: tuple[CutPath, ...]


def _validate_spec(spec: TileSpec) -> None:
    for name, value in (
        ("tile_width_mm", spec.tile_width_mm),
        ("tile_height_mm", spec.tile_height_mm),
        ("overlap_mm", spec.overlap_mm),
        ("mark_arm_mm", spec.mark_arm_mm),
    ):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{name} must be a finite number.")
    if spec.tile_width_mm <= 0.0 or spec.tile_height_mm <= 0.0:
        raise ValueError("Tile dimensions must be positive.")
    if spec.overlap_mm < 0.0 or spec.overlap_mm >= min(spec.tile_width_mm, spec.tile_height_mm):
        raise ValueError("overlap_mm must be >= 0 and smaller than both tile dimensions.")
    if isinstance(spec.max_tiles, bool) or not isinstance(spec.max_tiles, int) or spec.max_tiles < 1:
        raise ValueError("max_tiles must be a positive integer.")
    if spec.mark_arm_mm < 0.0:
        raise ValueError("mark_arm_mm must be >= 0.")


def _axis_tiles(span: float, tile_size: float, advance: float) -> int:
    if span <= tile_size or tile_size <= 0.0 or advance <= 0.0:
        return 1
    extra = math.ceil((span - tile_size) / advance)
    return max(1, extra + 1)


def _path_bounds(path: CutPath) -> tuple[float, float, float, float] | None:
    if not path.points:
        return None
    xs = [p[0] for p in path.points]
    ys = [p[1] for p in path.points]
    return min(xs), min(ys), max(xs), max(ys)


def _parse_bounds(
    bounds: object,
    paths: list[CutPath],
) -> tuple[float, float, float, float] | None:
    if bounds is None:
        boxes = [b for p in paths if (b := _path_bounds(p)) is not None]
        if not boxes:
            return None
        return (
            min(b[0] for b in boxes),
            min(b[1] for b in boxes),
            max(b[2] for b in boxes),
            max(b[3] for b in boxes),
        )
    if hasattr(bounds, "x0") and hasattr(bounds, "y0") and hasattr(bounds, "x1") and hasattr(bounds, "y1"):
        raw = (bounds.x0, bounds.y0, bounds.x1, bounds.y1)
    else:
        raw = tuple(bounds)  # type: ignore[arg-type]
    if len(raw) != 4:
        raise ValueError("bounds must be (x0, y0, x1, y1).")
    x0, y0, x1, y1 = (float(v) for v in raw)
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
        raise ValueError("bounds coordinates must be finite.")
    if x1 < x0 or y1 < y0:
        raise ValueError("bounds must satisfy x1 >= x0 and y1 >= y0.")
    return x0, y0, x1, y1


def _same_point(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return abs(a[0] - b[0]) <= _MERGE_TOL_MM and abs(a[1] - b[1]) <= _MERGE_TOL_MM


def _rects_touch(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> bool:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    x_ok = (ax0 <= bx1 and bx0 <= ax1) if (bx0 == bx1 or ax0 == ax1) else (ax0 < bx1 and bx0 < ax1)
    y_ok = (ay0 <= by1 and by0 <= ay1) if (by0 == by1 or ay0 == ay1) else (ay0 < by1 and by0 < ay1)
    return x_ok and y_ok


def _clip_segment(
    a: tuple[float, float],
    b: tuple[float, float],
    rect: tuple[float, float, float, float],
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    x0, y0, x1, y1 = rect
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    t0 = 0.0
    t1 = 1.0
    for denom, dist in (
        (-dx, a[0] - x0),
        (dx, x1 - a[0]),
        (-dy, a[1] - y0),
        (dy, y1 - a[1]),
    ):
        if denom == 0.0:
            if dist < 0.0:
                return None
            continue
        t = dist / denom
        if denom < 0.0:
            if t > t0:
                t0 = t
        elif t < t1:
            t1 = t
        if t0 > t1:
            return None
    return (a[0] + t0 * dx, a[1] + t0 * dy), (a[0] + t1 * dx, a[1] + t1 * dy)


def _clip_polyline_runs(
    points: list[tuple[float, float]],
    rect: tuple[float, float, float, float],
) -> list[list[tuple[float, float]]]:
    runs: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    for a_in, b_in in zip(points, points[1:]):
        clipped = _clip_segment(a_in, b_in, rect)
        if clipped is None:
            if len(current) >= 2:
                runs.append(current)
            current = []
            continue
        a, b = clipped
        if _same_point(a, b):
            continue
        if not current:
            current = [a, b]
        elif _same_point(current[-1], a):
            current.append(b)
        else:
            if len(current) >= 2:
                runs.append(current)
            current = [a, b]
    if len(current) >= 2:
        runs.append(current)
    return runs


def _clip_path_to_rect(
    path: CutPath,
    bbox: tuple[float, float, float, float],
    rect: tuple[float, float, float, float],
) -> list[CutPath]:
    if len(path.points) < 2:
        return []
    rx0, ry0, rx1, ry1 = rect
    bx0, by0, bx1, by1 = bbox
    on_tile = (
        bx0 >= rx0 - _MERGE_TOL_MM
        and by0 >= ry0 - _MERGE_TOL_MM
        and bx1 <= rx1 + _MERGE_TOL_MM
        and by1 <= ry1 + _MERGE_TOL_MM
    )
    if on_tile:
        shifted = tuple((px - rx0, py - ry0) for px, py in path.points)
        return [
            CutPath(
                points=shifted,
                closed=path.closed,
                label=path.label,
                fill=path.fill,
                layer=path.layer,
                shape=path.shape,
                kerf=path.kerf,
            )
        ]

    pts = list(path.points)
    if path.closed and not _same_point(pts[0], pts[-1]):
        pts.append(pts[0])
    runs = _clip_polyline_runs(pts, rect)
    if path.closed and len(runs) >= 2 and _same_point(runs[-1][-1], runs[0][0]):
        runs[0] = runs[-1] + runs[0][1:]
        runs.pop()

    out: list[CutPath] = []
    for run in runs:
        shifted = tuple((px - rx0, py - ry0) for px, py in run)
        out.append(
            CutPath(
                points=shifted,
                closed=False,
                label=path.label,
                fill="",
                layer=path.layer,
                shape=path.shape,
                kerf=path.kerf,
            )
        )
    return out


def _build_marks(width_mm: float, height_mm: float, mark_arm_mm: float) -> tuple[CutPath, ...]:
    if mark_arm_mm <= 0.0:
        return ()
    span = 2.0 * _MARK_MARGIN_MM + mark_arm_mm
    if width_mm < span or height_mm < span:
        return ()
    m = _MARK_MARGIN_MM
    a = mark_arm_mm
    brackets = (
        ((m + a, m), (m, m), (m, m + a)),
        ((width_mm - m - a, m), (width_mm - m, m), (width_mm - m, m + a)),
        ((m + a, height_mm - m), (m, height_mm - m), (m, height_mm - m - a)),
    )
    return tuple(
        CutPath(points=pts, closed=False, label="mark", kerf=False)
        for pts in brackets
    )


def _build_guides(
    col: int,
    row: int,
    width_mm: float,
    height_mm: float,
    overlap_mm: float,
) -> tuple[CutPath, ...]:
    if overlap_mm <= 0.0:
        return ()
    guides: list[CutPath] = []
    if col > 0 and overlap_mm < width_mm:
        tick_h = min(_GUIDE_LENGTH_MM, height_mm)
        if tick_h > 0.0:
            guides.append(
                CutPath(
                    points=((overlap_mm, 0.0), (overlap_mm, tick_h)),
                    closed=False,
                    label="guide",
                    kerf=False,
                )
            )
            guides.append(
                CutPath(
                    points=((overlap_mm, max(0.0, height_mm - tick_h)), (overlap_mm, height_mm)),
                    closed=False,
                    label="guide",
                    kerf=False,
                )
            )
    if row > 0 and overlap_mm < height_mm:
        tick_w = min(_GUIDE_LENGTH_MM, width_mm)
        if tick_w > 0.0:
            guides.append(
                CutPath(
                    points=((0.0, overlap_mm), (tick_w, overlap_mm)),
                    closed=False,
                    label="guide",
                    kerf=False,
                )
            )
            guides.append(
                CutPath(
                    points=((max(0.0, width_mm - tick_w), overlap_mm), (width_mm, overlap_mm)),
                    closed=False,
                    label="guide",
                    kerf=False,
                )
            )
    return tuple(guides)


def tile_paths(
    paths: Iterable[CutPath],
    spec: TileSpec,
    bounds: tuple[float, float, float, float] | None = None,
) -> list[TilePage]:
    """Split paths into non-empty tiles according to spec.

    Each returned TilePage holds paths clipped and translated to the tile's
    local coordinates, along with separate overlap guides and corner-bracket
    registration marks.
    """
    _validate_spec(spec)
    path_list = list(paths)
    parsed_bounds = _parse_bounds(bounds, path_list)
    if parsed_bounds is None or not path_list:
        return []

    bx0, by0, bx1, by1 = parsed_bounds
    board_w = bx1 - bx0
    board_h = by1 - by0
    adv_x = spec.tile_width_mm - spec.overlap_mm
    adv_y = spec.tile_height_mm - spec.overlap_mm
    cols = _axis_tiles(board_w, spec.tile_width_mm, adv_x)
    rows = _axis_tiles(board_h, spec.tile_height_mm, adv_y)
    total_tiles = cols * rows
    if total_tiles > spec.max_tiles:
        raise ValueError(
            f"Tile count {total_tiles} exceeds max_tiles ({spec.max_tiles})."
        )

    path_boxes = [(p, _path_bounds(p)) for p in path_list]
    pages: list[TilePage] = []
    for row in range(rows):
        for col in range(cols):
            tx0 = bx0 + col * adv_x
            ty0 = by0 + row * adv_y
            tx1 = min(tx0 + spec.tile_width_mm, bx1)
            ty1 = min(ty0 + spec.tile_height_mm, by1)
            tile_rect = (tx0, ty0, tx1, ty1)
            clipped_paths: list[CutPath] = []
            for path, pbox in path_boxes:
                if pbox is None or not _rects_touch(pbox, tile_rect):
                    continue
                clipped_paths.extend(_clip_path_to_rect(path, pbox, tile_rect))
            if not clipped_paths:
                continue
            width_mm = tx1 - tx0
            height_mm = ty1 - ty0
            pages.append(
                TilePage(
                    col=col,
                    row=row,
                    origin_x_mm=tx0,
                    origin_y_mm=ty0,
                    width_mm=width_mm,
                    height_mm=height_mm,
                    paths=tuple(clipped_paths),
                    guides=_build_guides(col, row, width_mm, height_mm, spec.overlap_mm),
                    marks=_build_marks(width_mm, height_mm, spec.mark_arm_mm),
                )
            )
    return pages


def _cutpath_to_svg_d(path: CutPath) -> str:
    commands = " ".join(
        f"{'M' if i == 0 else 'L'} {svg_number(x)} {svg_number(y)}"
        for i, (x, y) in enumerate(path.points)
    )
    if path.closed:
        commands += " Z"
    return commands


def tile_to_svg(page: TilePage, path=None) -> str:
    """Serialize one TilePage to a coordinate-locked millimeter SVG.

    Cut paths go into ``<g id="cut">``; registration marks and overlap guides
    go into separate ``*-DO-NOT-CUT`` groups so cutters do not treat them as
    cut geometry.
    """
    w = svg_number(page.width_mm)
    h = svg_number(page.height_mm)
    ox = svg_number(page.origin_x_mm)
    oy = svg_number(page.origin_y_mm)
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" version="1.1" '
            f'width="{w}mm" height="{h}mm" viewBox="0 0 {w} {h}">'
        ),
        f"  <title>Cutline Tile ({page.col + 1}, {page.row + 1})</title>",
        (
            f"  <desc>col {page.col} row {page.row} | origin ({ox}, {oy}) mm | "
            f"size {w} x {h} mm | 1 user unit = 1 mm</desc>"
        ),
    ]
    if page.marks:
        out.append(
            '  <g id="registration-marks-DO-NOT-CUT" fill="none" '
            'stroke="#000000" stroke-width="0.2" stroke-linecap="butt">'
        )
        for mark in page.marks:
            if mark.points:
                out.append(f'    <path d="{_cutpath_to_svg_d(mark)}"/>')
        out.append("  </g>")
    if page.guides:
        out.append(
            '  <g id="guides-DO-NOT-CUT" fill="none" '
            'stroke="#0066cc" stroke-width="0.15" stroke-linecap="butt">'
        )
        for guide in page.guides:
            if guide.points:
                out.append(f'    <path d="{_cutpath_to_svg_d(guide)}"/>')
        out.append("  </g>")
    out.append('  <g id="cut" fill="none" stroke="#ff0000" stroke-width="0.1">')
    for cut_path in page.paths:
        if cut_path.points:
            out.append(f'    <path d="{_cutpath_to_svg_d(cut_path)}"/>')
    out.append("  </g>")
    return finish_svg(out, path)
