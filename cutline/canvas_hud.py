"""Pure-Python formatting and smart-snap alignment helpers for the Design canvas HUD."""

from __future__ import annotations

from dataclasses import dataclass

from .design_tools import mm_per_unit


def _clean(value: float, decimals: int) -> float:
    rounded = round(float(value), decimals)
    return 0.0 if abs(rounded) < 1e-12 else rounded


def _unit_spec(unit: str) -> tuple[float, int, str]:
    if unit == "in":
        return mm_per_unit("in"), 2, "in"
    return 1.0, 1, "mm"


def format_size(w_mm: float, h_mm: float, unit: str = "mm") -> str:
    """Format width and height for the live canvas HUD."""
    scale, decimals, label = _unit_spec(unit)
    w = _clean(abs(w_mm) / scale, decimals)
    h = _clean(abs(h_mm) / scale, decimals)
    return f"{w:.{decimals}f} × {h:.{decimals}f} {label}"


def format_delta(dx_mm: float, dy_mm: float, unit: str = "mm") -> str:
    """Format a relative move offset for the live canvas HUD."""
    scale, decimals, label = _unit_spec(unit)
    dx = _clean(dx_mm / scale, decimals)
    dy = _clean(dy_mm / scale, decimals)
    return f"dX {dx:+.{decimals}f}, dY {dy:+.{decimals}f} {label}"


def format_angle(deg: float) -> str:
    """Format a rotation angle in degrees for the live canvas HUD."""
    angle = _clean(deg, 1)
    return f"{angle:.1f}°"


def format_radius(r_mm: float, unit: str = "mm") -> str:
    """Format a corner radius for the live canvas HUD."""
    scale, decimals, label = _unit_spec(unit)
    radius = _clean(max(0.0, r_mm) / scale, decimals)
    return f"R {radius:.{decimals}f} {label}"


def format_box_width(width_mm: float, unit: str = "mm") -> str:
    """Format a text box's width for the live canvas HUD."""
    scale, decimals, label = _unit_spec(unit)
    return f"Box width {_clean(width_mm / scale, decimals):.{decimals}f} {label}"


@dataclass(frozen=True)
class SnapGuides:
    """Smart-snap offset and alignment guide segments in page millimeters.

    ``vertical`` entries are ``(x, y1, y2)`` segments; ``horizontal`` entries
    are ``(y, x1, x2)`` segments.
    """

    dx: float
    dy: float
    vertical: tuple[tuple[float, float, float], ...] = ()
    horizontal: tuple[tuple[float, float, float], ...] = ()


def _rect_tuple(box) -> tuple[float, float, float, float]:
    if hasattr(box, "x") and hasattr(box, "y") and hasattr(box, "w") and hasattr(box, "h"):
        return float(box.x), float(box.y), float(box.w), float(box.h)
    x, y, w, h = box
    return float(x), float(y), float(w), float(h)


def _merge_guides(snapped_anchors, snapped_span, targets, epsilon=1e-3):
    matched: list[tuple[float, float, float]] = []
    for target_pos, span_a, span_b in targets:
        if any(abs(anchor - target_pos) <= epsilon for anchor in snapped_anchors):
            lo = min(snapped_span[0], span_a)
            hi = max(snapped_span[1], span_b)
            merged = False
            for idx, (pos, cur_lo, cur_hi) in enumerate(matched):
                if abs(pos - target_pos) <= epsilon:
                    matched[idx] = (pos, min(cur_lo, lo), max(cur_hi, hi))
                    merged = True
                    break
            if not merged:
                matched.append((round(target_pos, 4), round(lo, 4), round(hi, 4)))
    matched.sort(key=lambda item: item[0])
    return tuple(matched)


def smart_snap_guides(moving_box, other_boxes, threshold_mm: float, *,
                      page_size: tuple[float, float] | None = None,
                      guides=()) -> SnapGuides:
    """Compute smart-snap deltas and alignment guide segments for a moving box.

    Checks left/center/right and top/center/bottom edges of ``moving_box``
    against ``other_boxes``, optional ``page_size`` edges/centers, and optional
    ruler ``guides`` (``('h'|'v', pos_mm)``).
    """
    if threshold_mm < 0:
        return SnapGuides(0.0, 0.0)

    mx, my, mw, mh = _rect_tuple(moving_box)
    x_targets: list[tuple[float, float, float]] = []
    y_targets: list[tuple[float, float, float]] = []

    if page_size is not None:
        pw, ph = float(page_size[0]), float(page_size[1])
        for pos in (0.0, pw / 2.0, pw):
            x_targets.append((pos, 0.0, ph))
        for pos in (0.0, ph / 2.0, ph):
            y_targets.append((pos, 0.0, pw))
    else:
        pw = ph = 0.0

    for orient, pos in guides:
        pos = float(pos)
        if orient == "v":
            x_targets.append((pos, 0.0, ph if page_size is not None else my + mh))
        elif orient == "h":
            y_targets.append((pos, 0.0, pw if page_size is not None else mx + mw))

    for other in other_boxes:
        ox, oy, ow, oh = _rect_tuple(other)
        for pos in (ox, ox + ow / 2.0, ox + ow):
            x_targets.append((pos, oy, oy + oh))
        for pos in (oy, oy + oh / 2.0, oy + oh):
            y_targets.append((pos, ox, ox + ow))

    x_anchors = (mx, mx + mw / 2.0, mx + mw)
    y_anchors = (my, my + mh / 2.0, my + mh)

    dx = 0.0
    snapped_x = False
    if x_targets:
        best_dx = min((target - anchor for target, _, _ in x_targets for anchor in x_anchors), key=abs)
        if abs(best_dx) <= threshold_mm:
            dx = best_dx
            snapped_x = True

    dy = 0.0
    snapped_y = False
    if y_targets:
        best_dy = min((target - anchor for target, _, _ in y_targets for anchor in y_anchors), key=abs)
        if abs(best_dy) <= threshold_mm:
            dy = best_dy
            snapped_y = True

    sx, sy = mx + dx, my + dy
    vertical = (
        _merge_guides((sx, sx + mw / 2.0, sx + mw), (sy, sy + mh), x_targets)
        if snapped_x else ()
    )
    horizontal = (
        _merge_guides((sy, sy + mh / 2.0, sy + mh), (sx, sx + mw), y_targets)
        if snapped_y else ()
    )
    return SnapGuides(dx=dx, dy=dy, vertical=vertical, horizontal=horizontal)


def hud_position(anchor_x: float, anchor_y: float, pill_w: float, pill_h: float,
                 view_w: float, view_h: float, *,
                 inset_left: float = 0.0, inset_top: float = 0.0,
                 offset_x: float = 16.0, offset_y: float = 18.0,
                 margin: float = 8.0) -> tuple[float, float]:
    """Place a HUD pill near an anchor point while keeping it inside the viewport."""
    x = anchor_x + offset_x
    y = anchor_y + offset_y
    if x + pill_w > view_w - margin:
        x = anchor_x - pill_w - offset_x
    if y + pill_h > view_h - margin:
        y = anchor_y - pill_h - offset_y
    min_x = inset_left + margin
    min_y = inset_top + margin
    max_x = max(min_x, view_w - pill_w - margin)
    max_y = max(min_y, view_h - pill_h - margin)
    return max(min_x, min(max_x, x)), max(min_y, min(max_y, y))
