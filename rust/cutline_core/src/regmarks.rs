//! Registration mark geometry, corner exclusion zones, clearance checks,
//! arm-length search, and scan window math.

use std::slice;

pub const REGMARKS_OK: i32 = 0;
pub const REGMARKS_ERR_INVALID: i32 = -1;
pub const REGMARKS_ERR_OVERFLOW: i32 = -2;
pub const REGMARKS_ERR_INTERNAL: i32 = -4;

pub const MIN_LENGTH_MM: f64 = 5.0;
pub const MAX_LENGTH_MM: f64 = 20.0;
pub const MIN_THICKNESS_MM: f64 = 0.5;
pub const MAX_THICKNESS_MM: f64 = 1.5;
pub const MAX_INSET_MM: f64 = 86.36;
pub const DEFAULT_OVERLAP_TOL: f64 = 1e-9;
pub const ARM_SEARCH_STEP_MM: f64 = 0.25;

pub const PATTERN_THREE: i32 = 3;
pub const PATTERN_FOUR: i32 = 4;

#[inline]
fn all_finite(vals: &[f64]) -> bool {
    vals.iter().all(|v| v.is_finite())
}

#[inline]
unsafe fn rects_slice<'a>(ptr: *const f64, n_rects: usize) -> Result<&'a [f64], i32> {
    if n_rects == 0 {
        return Ok(&[]);
    }
    if ptr.is_null() {
        return Err(REGMARKS_ERR_INVALID);
    }
    let len = n_rects.checked_mul(4).ok_or(REGMARKS_ERR_OVERFLOW)?;
    if len > isize::MAX as usize / std::mem::size_of::<f64>() {
        return Err(REGMARKS_ERR_OVERFLOW);
    }
    Ok(unsafe { slice::from_raw_parts(ptr, len) })
}

#[inline]
fn rect_overlaps(
    ax: f64,
    ay: f64,
    aw: f64,
    ah: f64,
    bx: f64,
    by: f64,
    bw: f64,
    bh: f64,
    tol: f64,
) -> bool {
    let ax2 = ax + aw;
    let ay2 = ay + ah;
    let bx2 = bx + bw;
    let by2 = by + bh;
    ax < bx2 - tol && bx < ax2 - tol && ay < by2 - tol && by < ay2 - tol
}

#[inline]
fn rect_gap(
    ax: f64,
    ay: f64,
    aw: f64,
    ah: f64,
    bx: f64,
    by: f64,
    bw: f64,
    bh: f64,
) -> f64 {
    let ax2 = ax + aw;
    let ay2 = ay + ah;
    let bx2 = bx + bw;
    let by2 = by + bh;
    let dx = (bx - ax2).max(ax - bx2).max(0.0);
    let dy = (by - ay2).max(ay - by2).max(0.0);
    if dx == 0.0 || dy == 0.0 {
        dx.max(dy)
    } else {
        dx.hypot(dy)
    }
}

#[inline]
fn corner_zone(anchor_x: f64, anchor_y: f64, dx: f64, dy: f64, side: f64) -> [f64; 4] {
    let x = if dx > 0.0 { anchor_x } else { anchor_x - side };
    let y = if dy > 0.0 { anchor_y } else { anchor_y - side };
    [x, y, side, side]
}

fn pattern_zones(
    left: f64,
    top: f64,
    right: f64,
    bottom: f64,
    length_mm: f64,
    square_mm: f64,
    pattern: i32,
) -> ([[f64; 4]; 4], usize) {
    let tr = corner_zone(right, top, -1.0, 1.0, length_mm);
    let bl = corner_zone(left, bottom, 1.0, -1.0, length_mm);
    if pattern == PATTERN_FOUR {
        let tl = corner_zone(left, top, 1.0, 1.0, length_mm);
        let br = corner_zone(right, bottom, -1.0, -1.0, length_mm);
        ([tl, tr, bl, br], 4)
    } else {
        let s = length_mm.max(square_mm);
        let sq = [left, top, s, s];
        ([tr, bl, sq, [0.0; 4]], 3)
    }
}

fn any_card_collides(
    cards: &[f64],
    n_cards: usize,
    zones: &[[f64; 4]],
    bleed_mm: f64,
    tol: f64,
) -> bool {
    let two_bleed = 2.0 * bleed_mm;
    for i in 0..n_cards {
        let base = 4 * i;
        let cx = cards[base] - bleed_mm;
        let cy = cards[base + 1] - bleed_mm;
        let cw = cards[base + 2] + two_bleed;
        let ch = cards[base + 3] + two_bleed;
        for z in zones {
            if rect_overlaps(cx, cy, cw, ch, z[0], z[1], z[2], z[3], tol) {
                return true;
            }
        }
    }
    false
}

/// Applies machine clamps for inset, arm length, and line thickness.
/// Writes `[clamped_inset, clamped_length, clamped_thickness]` into `out_ptr`.
///
/// # Safety
///
/// `out_ptr` must point to at least 3 writable `f64` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_regmarks_clamp(
    inset_mm: f64,
    length_mm: f64,
    thickness_mm: f64,
    out_ptr: *mut f64,
) -> i32 {
    crate::ffi_guard(REGMARKS_ERR_INTERNAL, || {
        if out_ptr.is_null() || !all_finite(&[inset_mm, length_mm, thickness_mm]) {
            return REGMARKS_ERR_INVALID;
        }
        let inset = inset_mm.min(MAX_INSET_MM);
        let length = length_mm.clamp(MIN_LENGTH_MM, MAX_LENGTH_MM);
        let thickness = thickness_mm.clamp(MIN_THICKNESS_MM, MAX_THICKNESS_MM);
        let out = unsafe { slice::from_raw_parts_mut(out_ptr, 3) };
        out[0] = inset;
        out[1] = length;
        out[2] = thickness;
        REGMARKS_OK
    })
}

/// Computes exact corner exclusion zones for `n_ells` L-marks and an optional top-left square.
/// Each entry in `ells_ptr` is `[anchor_x, anchor_y, dx, dy]`.
/// Writes `[x, y, w, h]` per zone into `out_zones_ptr`.
///
/// # Safety
///
/// `ells_ptr` must point to `4 * n_ells` `f64` values (when `n_ells > 0`), and
/// `out_zones_ptr` must point to `4 * (n_ells + (has_square != 0) as usize)` writable `f64` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_regmarks_corner_zones(
    ells_ptr: *const f64,
    n_ells: usize,
    length_mm: f64,
    has_square: i32,
    sq_x: f64,
    sq_y: f64,
    sq_w: f64,
    out_zones_ptr: *mut f64,
) -> i32 {
    crate::ffi_guard(REGMARKS_ERR_INTERNAL, || {
        if !length_mm.is_finite() {
            return REGMARKS_ERR_INVALID;
        }
        let include_sq = has_square != 0;
        if include_sq && !all_finite(&[sq_x, sq_y, sq_w]) {
            return REGMARKS_ERR_INVALID;
        }
        let total_zones = match n_ells.checked_add(usize::from(include_sq)) {
            Some(v) => v,
            None => return REGMARKS_ERR_OVERFLOW,
        };
        if total_zones == 0 {
            return REGMARKS_OK;
        }
        if out_zones_ptr.is_null() {
            return REGMARKS_ERR_INVALID;
        }
        let ells = match unsafe { rects_slice(ells_ptr, n_ells) } {
            Ok(v) => v,
            Err(code) => return code,
        };
        if !all_finite(ells) {
            return REGMARKS_ERR_INVALID;
        }
        let Some(out_len) = total_zones.checked_mul(4) else {
            return REGMARKS_ERR_OVERFLOW;
        };
        if out_len > isize::MAX as usize / std::mem::size_of::<f64>() {
            return REGMARKS_ERR_OVERFLOW;
        }
        let out = unsafe { slice::from_raw_parts_mut(out_zones_ptr, out_len) };

        for i in 0..n_ells {
            let base = 4 * i;
            let z = corner_zone(ells[base], ells[base + 1], ells[base + 2], ells[base + 3], length_mm);
            out[base..base + 4].copy_from_slice(&z);
        }
        if include_sq {
            let s = length_mm.max(sq_w);
            let base = 4 * n_ells;
            out[base..base + 4].copy_from_slice(&[sq_x, sq_y, s, s]);
        }
        REGMARKS_OK
    })
}

/// Checks which cards (grown by `bleed_mm`) overlap any exclusion zone (grown by `padding_mm`).
/// For each card `i`, writes the first colliding zone index into `out_zone_idx[i]`, or `-1`.
/// Returns the number of colliding cards on success (fits in `i32`), or a negative error code.
///
/// # Safety
///
/// `cards_ptr` must point to `4 * n_cards` `f64` values, `zones_ptr` must point to `4 * n_zones`
/// `f64` values, and `out_zone_idx` must point to `n_cards` writable `i32` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_regmarks_collisions(
    cards_ptr: *const f64,
    n_cards: usize,
    zones_ptr: *const f64,
    n_zones: usize,
    bleed_mm: f64,
    padding_mm: f64,
    tol: f64,
    out_zone_idx: *mut i32,
) -> i32 {
    crate::ffi_guard(REGMARKS_ERR_INTERNAL, || {
        if !all_finite(&[bleed_mm, padding_mm, tol]) {
            return REGMARKS_ERR_INVALID;
        }
        if n_cards == 0 {
            return REGMARKS_OK;
        }
        if n_cards > (i32::MAX as usize).min(isize::MAX as usize / std::mem::size_of::<i32>())
            || n_zones > i32::MAX as usize
        {
            return REGMARKS_ERR_OVERFLOW;
        }
        if out_zone_idx.is_null() {
            return REGMARKS_ERR_INVALID;
        }
        let cards = match unsafe { rects_slice(cards_ptr, n_cards) } {
            Ok(v) => v,
            Err(code) => return code,
        };
        let zones = match unsafe { rects_slice(zones_ptr, n_zones) } {
            Ok(v) => v,
            Err(code) => return code,
        };
        if !all_finite(cards) || !all_finite(zones) {
            return REGMARKS_ERR_INVALID;
        }
        let out = unsafe { slice::from_raw_parts_mut(out_zone_idx, n_cards) };
        if n_zones == 0 {
            out.fill(-1);
            return REGMARKS_OK;
        }

        let two_bleed = 2.0 * bleed_mm;
        let two_pad = 2.0 * padding_mm;
        let mut count: i32 = 0;

        for i in 0..n_cards {
            let cb = 4 * i;
            let cx = cards[cb] - bleed_mm;
            let cy = cards[cb + 1] - bleed_mm;
            let cw = cards[cb + 2] + two_bleed;
            let ch = cards[cb + 3] + two_bleed;
            let mut hit: i32 = -1;
            for j in 0..n_zones {
                let zb = 4 * j;
                let zx = zones[zb] - padding_mm;
                let zy = zones[zb + 1] - padding_mm;
                let zw = zones[zb + 2] + two_pad;
                let zh = zones[zb + 3] + two_pad;
                if rect_overlaps(cx, cy, cw, ch, zx, zy, zw, zh, tol) {
                    hit = j as i32;
                    count += 1;
                    break;
                }
            }
            out[i] = hit;
        }
        count
    })
}

/// Computes the nearest exclusion zone index and separation distance (mm) for each card.
/// Separation is zero on overlapping axes and Euclidean on diagonal corners.
///
/// # Safety
///
/// `cards_ptr` must point to `4 * n_cards` `f64` values, `zones_ptr` must point to `4 * n_zones`
/// `f64` values, `out_zone_idx` must point to `n_cards` writable `i32` values, and `out_gaps`
/// must point to `n_cards` writable `f64` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_regmarks_mask_gaps(
    cards_ptr: *const f64,
    n_cards: usize,
    zones_ptr: *const f64,
    n_zones: usize,
    out_zone_idx: *mut i32,
    out_gaps: *mut f64,
) -> i32 {
    crate::ffi_guard(REGMARKS_ERR_INTERNAL, || {
        if n_cards == 0 {
            return REGMARKS_OK;
        }
        if n_zones > i32::MAX as usize
            || n_cards > isize::MAX as usize / std::mem::size_of::<f64>()
        {
            return REGMARKS_ERR_OVERFLOW;
        }
        if out_zone_idx.is_null() || out_gaps.is_null() {
            return REGMARKS_ERR_INVALID;
        }
        let cards = match unsafe { rects_slice(cards_ptr, n_cards) } {
            Ok(v) => v,
            Err(code) => return code,
        };
        let zones = match unsafe { rects_slice(zones_ptr, n_zones) } {
            Ok(v) => v,
            Err(code) => return code,
        };
        if !all_finite(cards) || !all_finite(zones) {
            return REGMARKS_ERR_INVALID;
        }
        let out_idx = unsafe { slice::from_raw_parts_mut(out_zone_idx, n_cards) };
        let out_g = unsafe { slice::from_raw_parts_mut(out_gaps, n_cards) };
        if n_zones == 0 {
            out_idx.fill(-1);
            out_g.fill(f64::INFINITY);
            return REGMARKS_OK;
        }

        for i in 0..n_cards {
            let cb = 4 * i;
            let cx = cards[cb];
            let cy = cards[cb + 1];
            let cw = cards[cb + 2];
            let ch = cards[cb + 3];
            let mut best_idx: i32 = -1;
            let mut best_gap = f64::INFINITY;
            for j in 0..n_zones {
                let zb = 4 * j;
                let gap = rect_gap(cx, cy, cw, ch, zones[zb], zones[zb + 1], zones[zb + 2], zones[zb + 3]);
                if best_idx < 0 || gap < best_gap {
                    best_idx = j as i32;
                    best_gap = gap;
                }
            }
            out_idx[i] = best_idx;
            out_g[i] = best_gap;
        }
        REGMARKS_OK
    })
}

/// Searches arm lengths from `MIN_LENGTH_MM` (5.0) to `MAX_LENGTH_MM` (20.0) in 0.25 mm steps
/// for the longest arm whose exact corner exclusion zones do not collide with any card grown
/// by `bleed_mm`. If no arm clears, writes `MIN_LENGTH_MM` and sets `*out_found = 0`.
///
/// # Safety
///
/// `cards_ptr` must point to `4 * n_cards` `f64` values (when `n_cards > 0`), `out_length` must
/// point to 1 writable `f64`, and `out_found` must point to 1 writable `i32`.
#[no_mangle]
pub unsafe extern "C" fn cutline_regmarks_find_arm_length(
    left: f64,
    top: f64,
    right: f64,
    bottom: f64,
    cards_ptr: *const f64,
    n_cards: usize,
    bleed_mm: f64,
    square_mm: f64,
    pattern: i32,
    out_length: *mut f64,
    out_found: *mut i32,
) -> i32 {
    crate::ffi_guard(REGMARKS_ERR_INTERNAL, || {
        if out_length.is_null() || out_found.is_null() {
            return REGMARKS_ERR_INVALID;
        }
        if pattern != PATTERN_THREE && pattern != PATTERN_FOUR {
            return REGMARKS_ERR_INVALID;
        }
        if !all_finite(&[left, top, right, bottom, bleed_mm, square_mm]) {
            return REGMARKS_ERR_INVALID;
        }
        let cards = match unsafe { rects_slice(cards_ptr, n_cards) } {
            Ok(v) => v,
            Err(code) => return code,
        };
        if !all_finite(cards) {
            return REGMARKS_ERR_INVALID;
        }

        let mut best: Option<f64> = None;
        let mut candidate = MIN_LENGTH_MM;
        while candidate <= MAX_LENGTH_MM + DEFAULT_OVERLAP_TOL {
            let (zones, zcount) = pattern_zones(left, top, right, bottom, candidate, square_mm, pattern);
            if any_card_collides(cards, n_cards, &zones[..zcount], bleed_mm, DEFAULT_OVERLAP_TOL) {
                break;
            }
            best = Some(candidate);
            candidate += ARM_SEARCH_STEP_MM;
        }

        unsafe {
            match best {
                Some(len) => {
                    *out_length = len;
                    *out_found = 1;
                }
                None => {
                    *out_length = MIN_LENGTH_MM;
                    *out_found = 0;
                }
            }
        }
        REGMARKS_OK
    })
}

/// Checks each box `[x, y, w, h]` against `[0, 0, sheet_w, sheet_h]`.
/// Writes `1` into `out_flags[i]` if the box falls outside the sheet, else `0`.
///
/// # Safety
///
/// `boxes_ptr` must point to `4 * n_boxes` `f64` values (when `n_boxes > 0`), and `out_flags`
/// must point to `n_boxes` writable `u8` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_regmarks_off_sheet(
    sheet_w: f64,
    sheet_h: f64,
    boxes_ptr: *const f64,
    n_boxes: usize,
    out_flags: *mut u8,
) -> i32 {
    crate::ffi_guard(REGMARKS_ERR_INTERNAL, || {
        if !all_finite(&[sheet_w, sheet_h]) {
            return REGMARKS_ERR_INVALID;
        }
        if n_boxes == 0 {
            return REGMARKS_OK;
        }
        if out_flags.is_null() {
            return REGMARKS_ERR_INVALID;
        }
        let boxes = match unsafe { rects_slice(boxes_ptr, n_boxes) } {
            Ok(v) => v,
            Err(code) => return code,
        };
        if !all_finite(boxes) {
            return REGMARKS_ERR_INVALID;
        }
        if n_boxes > isize::MAX as usize / std::mem::size_of::<u8>() {
            return REGMARKS_ERR_OVERFLOW;
        }
        let out = unsafe { slice::from_raw_parts_mut(out_flags, n_boxes) };
        for i in 0..n_boxes {
            let b = 4 * i;
            let x = boxes[b];
            let y = boxes[b + 1];
            let x2 = x + boxes[b + 2];
            let y2 = y + boxes[b + 3];
            out[i] = u8::from(x < 0.0 || y < 0.0 || x2 > sheet_w || y2 > sheet_h);
        }
        REGMARKS_OK
    })
}

/// Computes the cutter scan window parameters from mark corner coordinates.
/// Writes `[origin_x, origin_y, reg_width, reg_length, search_top, search_left]` into `out_ptr`.
///
/// # Safety
///
/// `out_ptr` must point to at least 6 writable `f64` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_regmarks_scan_window(
    origin_x: f64,
    origin_y: f64,
    top_right_x: f64,
    bottom_left_y: f64,
    search_mm: f64,
    out_ptr: *mut f64,
) -> i32 {
    crate::ffi_guard(REGMARKS_ERR_INTERNAL, || {
        if out_ptr.is_null()
            || !all_finite(&[origin_x, origin_y, top_right_x, bottom_left_y, search_mm])
        {
            return REGMARKS_ERR_INVALID;
        }
        let out = unsafe { slice::from_raw_parts_mut(out_ptr, 6) };
        out[0] = origin_x;
        out[1] = origin_y;
        out[2] = top_right_x - origin_x;
        out[3] = bottom_left_y - origin_y;
        out[4] = (origin_y - search_mm).max(0.0);
        out[5] = (origin_x - search_mm).max(0.0);
        REGMARKS_OK
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::ptr;

    #[test]
    fn clamp_limits_length_and_thickness_but_keeps_small_inset() {
        let mut out = [0.0_f64; 3];
        unsafe {
            assert_eq!(cutline_regmarks_clamp(10.0, 100.0, 5.0, out.as_mut_ptr()), REGMARKS_OK);
            assert_eq!(out, [10.0, MAX_LENGTH_MM, MAX_THICKNESS_MM]);
            assert_eq!(cutline_regmarks_clamp(3.5, 1.0, 0.1, out.as_mut_ptr()), REGMARKS_OK);
            assert_eq!(out, [3.5, MIN_LENGTH_MM, MIN_THICKNESS_MM]);
            assert_eq!(cutline_regmarks_clamp(100.0, 8.0, 1.0, out.as_mut_ptr()), REGMARKS_OK);
            assert_eq!(out, [MAX_INSET_MM, 8.0, 1.0]);
        }
    }

    #[test]
    fn corner_zones_use_exact_arm_length_square() {
        // THREE pattern: TR and BL ells plus top-left square.
        let ells = [
            269.4, 10.0, -1.0, 1.0, // top-right
            10.0, 205.9, 1.0, -1.0, // bottom-left
        ];
        let mut out = [0.0_f64; 12];
        let status = unsafe {
            cutline_regmarks_corner_zones(ells.as_ptr(), 2, 8.0, 1, 10.0, 10.0, 5.0, out.as_mut_ptr())
        };
        assert_eq!(status, REGMARKS_OK);
        assert_eq!(&out[0..4], &[261.4, 10.0, 8.0, 8.0]);
        assert_eq!(&out[4..8], &[10.0, 197.9, 8.0, 8.0]);
        assert_eq!(&out[8..12], &[10.0, 10.0, 8.0, 8.0]);

        // When arm length is shorter than square width, top-left keeps square width.
        let status = unsafe {
            cutline_regmarks_corner_zones(ells.as_ptr(), 2, 5.0, 1, 10.0, 10.0, 6.0, out.as_mut_ptr())
        };
        assert_eq!(status, REGMARKS_OK);
        assert_eq!(&out[8..12], &[10.0, 10.0, 6.0, 6.0]);
    }

    #[test]
    fn collisions_and_mask_gaps_match_geometry_rules() {
        let zones = [
            10.0, 10.0, 8.0, 8.0, // top-left
            261.4, 10.0, 8.0, 8.0, // top-right
        ];
        let cards = [
            19.5, 10.0, 63.0, 88.0, // 1.5 mm gap to top-left zone
            100.0, 100.0, 63.0, 88.0, // far from both
        ];
        let mut hits = [-9_i32; 2];
        unsafe {
            assert_eq!(
                cutline_regmarks_collisions(cards.as_ptr(), 2, zones.as_ptr(), 2, 0.0, 0.0, DEFAULT_OVERLAP_TOL, hits.as_mut_ptr()),
                0
            );
            assert_eq!(hits, [-1, -1]);

            assert_eq!(
                cutline_regmarks_collisions(cards.as_ptr(), 2, zones.as_ptr(), 2, 2.0, 0.0, DEFAULT_OVERLAP_TOL, hits.as_mut_ptr()),
                1
            );
            assert_eq!(hits, [0, -1]);

            let mut gaps = [0.0_f64; 2];
            assert_eq!(
                cutline_regmarks_mask_gaps(cards.as_ptr(), 2, zones.as_ptr(), 2, hits.as_mut_ptr(), gaps.as_mut_ptr()),
                REGMARKS_OK
            );
            assert_eq!(hits[0], 0);
            assert!((gaps[0] - 1.5).abs() < 1e-12);
        }
    }

    #[test]
    fn find_arm_length_three_and_four_patterns() {
        // Place one card near top-left at (19.0, 19.0) with zero bleed:
        // arm of 9.0 gives zone [10, 10, 9, 9], touching at edge (no overlap with tol).
        // arm of 9.25 overlaps.
        let cards = [19.0, 19.0, 63.0, 88.0];
        let mut len = 0.0_f64;
        let mut found = -1_i32;
        unsafe {
            assert_eq!(
                cutline_regmarks_find_arm_length(
                    10.0, 10.0, 269.4, 205.9,
                    cards.as_ptr(), 1, 0.0, 5.0, PATTERN_THREE,
                    &mut len, &mut found
                ),
                REGMARKS_OK
            );
            assert_eq!(found, 1);
            assert!((len - 9.0).abs() < 1e-12);

            // Card overlapping minimum arm returns MIN_LENGTH_MM with found = 0.
            let blocking = [12.0, 12.0, 63.0, 88.0];
            assert_eq!(
                cutline_regmarks_find_arm_length(
                    10.0, 10.0, 269.4, 205.9,
                    blocking.as_ptr(), 1, 0.0, 5.0, PATTERN_FOUR,
                    &mut len, &mut found
                ),
                REGMARKS_OK
            );
            assert_eq!(found, 0);
            assert_eq!(len, MIN_LENGTH_MM);
        }
    }

    #[test]
    fn scan_window_and_off_sheet_and_ffi_guards() {
        let mut win = [0.0_f64; 6];
        unsafe {
            assert_eq!(
                cutline_regmarks_scan_window(10.0, 10.0, 269.4, 205.9, 10.0, win.as_mut_ptr()),
                REGMARKS_OK
            );
            assert_eq!(win, [10.0, 10.0, 259.4, 195.9, 0.0, 0.0]);

            assert_eq!(
                cutline_regmarks_scan_window(25.0, 25.0, 254.4, 190.9, 10.0, win.as_mut_ptr()),
                REGMARKS_OK
            );
            assert_eq!(win[4], 15.0);
            assert_eq!(win[5], 15.0);

            let boxes = [-1.0, 10.0, 5.0, 5.0, 10.0, 10.0, 5.0, 5.0, 276.0, 10.0, 5.0, 5.0];
            let mut flags = [9_u8; 3];
            assert_eq!(
                cutline_regmarks_off_sheet(279.4, 215.9, boxes.as_ptr(), 3, flags.as_mut_ptr()),
                REGMARKS_OK
            );
            assert_eq!(flags, [1, 0, 1]);

            // Hostile inputs: null pointers, non-finite values, invalid pattern.
            assert_eq!(cutline_regmarks_clamp(f64::NAN, 8.0, 1.0, win.as_mut_ptr()), REGMARKS_ERR_INVALID);
            assert_eq!(cutline_regmarks_clamp(10.0, 8.0, 1.0, ptr::null_mut()), REGMARKS_ERR_INVALID);
            assert_eq!(
                cutline_regmarks_find_arm_length(
                    10.0, 10.0, 269.4, 205.9,
                    ptr::null(), 1, 0.0, 5.0, PATTERN_THREE,
                    &mut win[0], ptr::null_mut()
                ),
                REGMARKS_ERR_INVALID
            );
            let mut out_len = 0.0;
            let mut out_found = 0;
            assert_eq!(
                cutline_regmarks_find_arm_length(
                    10.0, 10.0, 269.4, 205.9,
                    ptr::null(), 0, 0.0, 5.0, 99,
                    &mut out_len, &mut out_found
                ),
                REGMARKS_ERR_INVALID
            );
            assert_eq!(
                cutline_regmarks_collisions(
                    boxes.as_ptr(), usize::MAX, boxes.as_ptr(), 1, 0.0, 0.0, 1e-9, ptr::null_mut()
                ),
                REGMARKS_ERR_OVERFLOW
            );
            assert_eq!(
                cutline_regmarks_off_sheet(f64::INFINITY, 100.0, ptr::null(), 0, ptr::null_mut()),
                REGMARKS_ERR_INVALID
            );
            assert_eq!(
                cutline_regmarks_scan_window(10.0, f64::NAN, 200.0, 200.0, 10.0, win.as_mut_ptr()),
                REGMARKS_ERR_INVALID
            );
        }
    }
}
