//! Pure geometry, cubic Bezier, and node-editing kernels for `cutline.path_edit`.

use std::f64::consts::PI;
use std::slice;

const COARSE_STEPS: usize = 64;
const REFINE_ITERS: usize = 24;
const BBOX_EPS: f64 = 1e-9;

pub type Pt = (f64, f64);

#[inline]
fn all_finite(values: &[f64]) -> bool {
    values.iter().all(|v| v.is_finite())
}

#[inline]
fn pt_finite(p: Pt) -> bool {
    p.0.is_finite() && p.1.is_finite()
}

#[inline]
fn dist(a: Pt, b: Pt) -> f64 {
    crate::studio3_order::py_hypot(a.0 - b.0, a.1 - b.1)
}

#[inline]
fn lerp(p: Pt, q: Pt, t: f64) -> Pt {
    (p.0 + (q.0 - p.0) * t, p.1 + (q.1 - p.1) * t)
}

#[inline]
unsafe fn pts_slice<'a>(pts_ptr: *const f64, n_pts: usize) -> Option<&'a [f64]> {
    if n_pts == 0 {
        return Some(&[]);
    }
    if pts_ptr.is_null() {
        return None;
    }
    let len = n_pts.checked_mul(2)?;
    if len > isize::MAX as usize / std::mem::size_of::<f64>() {
        return None;
    }
    Some(unsafe { slice::from_raw_parts(pts_ptr, len) })
}

#[inline]
unsafe fn handles_slice<'a>(
    handles_ptr: *const f64,
    has_handles: bool,
    n_pts: usize,
) -> Option<&'a [f64]> {
    if !has_handles || n_pts == 0 {
        return Some(&[]);
    }
    if handles_ptr.is_null() {
        return None;
    }
    let len = n_pts.checked_mul(4)?;
    if len > isize::MAX as usize / std::mem::size_of::<f64>() {
        return None;
    }
    Some(unsafe { slice::from_raw_parts(handles_ptr, len) })
}

#[inline]
fn get_pt(pts: &[f64], i: usize) -> Pt {
    (pts[2 * i], pts[2 * i + 1])
}

#[inline]
fn get_curve(pts: &[f64], handles: &[f64], n_pts: usize, i: usize) -> (Pt, Pt, Pt, Pt) {
    let j = (i + 1) % n_pts;
    let p0 = get_pt(pts, i);
    let p3 = get_pt(pts, j);
    if handles.is_empty() {
        (p0, p0, p3, p3)
    } else {
        let c1 = (handles[4 * i + 2], handles[4 * i + 3]);
        let c2 = (handles[4 * j], handles[4 * j + 1]);
        (p0, c1, c2, p3)
    }
}

/// Evaluates the point at `t` on the cubic Bezier `(p0, c1, c2, p3)`.
#[inline]
pub fn cubic_point(p0: Pt, c1: Pt, c2: Pt, p3: Pt, t: f64) -> Pt {
    let u = 1.0 - t;
    let a = u * u * u;
    let b = 3.0 * u * u * t;
    let c = 3.0 * u * t * t;
    let d = t * t * t;
    (
        a * p0.0 + b * c1.0 + c * c2.0 + d * p3.0,
        a * p0.1 + b * c1.1 + c * c2.1 + d * p3.1,
    )
}

/// De Casteljau subdivision of cubic `(p0, c1, c2, p3)` at `t`.
/// Returns `[ab, bc, cd, abc, bcd, new]`.
pub fn split_cubic(p0: Pt, c1: Pt, c2: Pt, p3: Pt, t: f64) -> [Pt; 6] {
    let ab = lerp(p0, c1, t);
    let bc = lerp(c1, c2, t);
    let cd = lerp(c2, p3, t);
    let abc = lerp(ab, bc, t);
    let bcd = lerp(bc, cd, t);
    let new = lerp(abc, bcd, t);
    [ab, bc, cd, abc, bcd, new]
}

/// Finds `(distance, segment_index, t)` of the outline point closest to `pos`.
pub fn nearest_segment_slice(
    pts: &[f64],
    handles: &[f64],
    n_pts: usize,
    closed: bool,
    pos: Pt,
) -> Option<(f64, usize, f64)> {
    let seg_count = if closed {
        n_pts
    } else {
        n_pts.checked_sub(1)?
    };
    if seg_count == 0 || !pt_finite(pos) || !all_finite(pts) || !all_finite(handles) {
        return None;
    }

    let (px, py) = pos;
    let mut best: Option<(f64, usize, f64)> = None;
    let steps_f = COARSE_STEPS as f64;

    for i in 0..seg_count {
        let (p0, c1, c2, p3) = get_curve(pts, handles, n_pts, i);
        if let Some((best_d, _, _)) = best {
            // A cubic lies inside the box of its control points, so the distance
            // to that box bounds every sample on it from below.
            let min_x = p0.0.min(c1.0).min(c2.0).min(p3.0);
            let max_x = p0.0.max(c1.0).max(c2.0).max(p3.0);
            let min_y = p0.1.min(c1.1).min(c2.1).min(p3.1);
            let max_y = p0.1.max(c1.1).max(c2.1).max(p3.1);
            let dx = (min_x - px).max(0.0).max(px - max_x);
            let dy = (min_y - py).max(0.0).max(py - max_y);
            if dx.hypot(dy) > best_d + BBOX_EPS {
                continue;
            }
        }
        for step in 0..=COARSE_STEPS {
            let t = step as f64 / steps_f;
            let d = dist(cubic_point(p0, c1, c2, p3, t), pos);
            if best.is_none_or(|(bd, _, _)| d < bd) {
                best = Some((d, i, t));
            }
        }
    }

    let (_, seg, t0) = best?;
    let mut lo = (t0 - 1.0 / steps_f).max(0.0);
    let mut hi = (t0 + 1.0 / steps_f).min(1.0);
    let (p0, c1, c2, p3) = get_curve(pts, handles, n_pts, seg);
    for _ in 0..REFINE_ITERS {
        let span = (hi - lo) / 3.0;
        let m1 = lo + span;
        let m2 = hi - span;
        let d1 = dist(cubic_point(p0, c1, c2, p3, m1), pos);
        let d2 = dist(cubic_point(p0, c1, c2, p3, m2), pos);
        if d1 < d2 {
            hi = m2;
        } else {
            lo = m1;
        }
    }
    let t = (lo + hi) / 2.0;
    let d = dist(cubic_point(p0, c1, c2, p3, t), pos);
    Some((d, seg, t))
}

/// Finds `(distance, kind, index, side)` of the closest point or handle.
/// `kind` is `0` for point, `1` for handle.
pub fn nearest_node_slice(
    pts: &[f64],
    handles: &[f64],
    has_entry: Option<&[u8]>,
    n_pts: usize,
    pos: Pt,
) -> Option<(f64, i32, usize, i32)> {
    if n_pts == 0 || !pt_finite(pos) || !all_finite(pts) || !all_finite(handles) {
        return None;
    }
    let mut found = false;
    let mut best_d = f64::INFINITY;
    let mut best_kind = -1_i32;
    let mut best_idx = 0_usize;
    let mut best_side = 0_i32;

    let check_handles = !handles.is_empty();
    for i in 0..n_pts {
        let p = get_pt(pts, i);
        let d = dist(p, pos);
        if d < best_d {
            found = true;
            best_d = d;
            best_kind = 0;
            best_idx = i;
            best_side = 0;
        }
        let enabled = check_handles
            && match has_entry {
                Some(flags) => flags[i] != 0,
                None => true,
            };
        if enabled {
            for side in 0..2 {
                let q = (handles[4 * i + 2 * side], handles[4 * i + 2 * side + 1]);
                if q != p {
                    let dq = dist(q, pos);
                    if dq < best_d {
                        found = true;
                        best_d = dq;
                        best_kind = 1;
                        best_idx = i;
                        best_side = side as i32;
                    }
                }
            }
        }
    }
    if !found {
        return Some((f64::INFINITY, -1, 0, 0));
    }
    Some((best_d, best_kind, best_idx, best_side))
}

/// Computes smooth Bezier handles for `from_clicks`.
/// `out` must have length `4 * n_pts` (`in_x, in_y, out_x, out_y` per point).
pub fn smooth_handles_slice(pts: &[f64], n_pts: usize, closed: bool, out: &mut [f64]) -> bool {
    if n_pts < 3 || out.len() < 4 * n_pts || !all_finite(pts) {
        return false;
    }
    for i in 0..n_pts {
        let p = get_pt(pts, i);
        let (tx, ty) = if !closed && (i == 0 || i == n_pts - 1) {
            let neighbor = if i == 0 {
                get_pt(pts, 1)
            } else {
                get_pt(pts, n_pts - 2)
            };
            let (dx, dy) = if i == 0 {
                (neighbor.0 - p.0, neighbor.1 - p.1)
            } else {
                (p.0 - neighbor.0, p.1 - neighbor.1)
            };
            (dx / 3.0, dy / 3.0)
        } else {
            let before = get_pt(pts, (i + n_pts - 1) % n_pts);
            let after = get_pt(pts, (i + 1) % n_pts);
            ((after.0 - before.0) / 6.0, (after.1 - before.1) / 6.0)
        };
        out[4 * i] = p.0 - tx;
        out[4 * i + 1] = p.1 - ty;
        out[4 * i + 2] = p.0 + tx;
        out[4 * i + 3] = p.1 + ty;
    }
    true
}

/// Writes `sides` (clamped to `3..=64`) regular-polygon vertices inscribed in the box.
pub fn regular_polygon_into(
    left: f64,
    top: f64,
    width: f64,
    height: f64,
    sides: i32,
    out: &mut [f64],
) -> usize {
    if ![left, top, width, height].iter().all(|v| v.is_finite()) {
        return 0;
    }
    let clamped = sides.clamp(3, 64) as usize;
    if out.len() < clamped * 2 {
        return 0;
    }
    let cx = left + width / 2.0;
    let cy = top + height / 2.0;
    let rx = width / 2.0;
    let ry = height / 2.0;
    let n_f = clamped as f64;
    for k in 0..clamped {
        let angle = -PI / 2.0 + 2.0 * PI * (k as f64) / n_f;
        out[2 * k] = cx + rx * angle.cos();
        out[2 * k + 1] = cy + ry * angle.sin();
    }
    clamped
}

// ---------------------------------------------------------------------------
// C ABI
// ---------------------------------------------------------------------------

/// Evaluates a cubic Bezier at `t` into `out_xy` (`[x, y]`).
/// Returns `1` on success, `0` on invalid or non-finite input.
///
/// # Safety
///
/// `out_xy` must point to 2 writable `f64` values.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn cutline_path_edit_cubic_point(
    p0x: f64,
    p0y: f64,
    c1x: f64,
    c1y: f64,
    c2x: f64,
    c2y: f64,
    p3x: f64,
    p3y: f64,
    t: f64,
    out_xy: *mut f64,
) -> i32 {
    crate::ffi_guard(0, || {
        if out_xy.is_null() || !all_finite(&[p0x, p0y, c1x, c1y, c2x, c2y, p3x, p3y, t]) {
            return 0;
        }
        let p = cubic_point((p0x, p0y), (c1x, c1y), (c2x, c2y), (p3x, p3y), t);
        let out = unsafe { slice::from_raw_parts_mut(out_xy, 2) };
        out[0] = p.0;
        out[1] = p.1;
        1
    })
}

/// Splits a cubic Bezier at `t` via de Casteljau subdivision into `out_pts` (12 doubles:
/// `ab, bc, cd, abc, bcd, new`). Returns `1` on success, `0` on invalid or non-finite input.
///
/// # Safety
///
/// `out_pts` must point to 12 writable `f64` values.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn cutline_path_edit_split_cubic(
    p0x: f64,
    p0y: f64,
    c1x: f64,
    c1y: f64,
    c2x: f64,
    c2y: f64,
    p3x: f64,
    p3y: f64,
    t: f64,
    out_pts: *mut f64,
) -> i32 {
    crate::ffi_guard(0, || {
        if out_pts.is_null() || !all_finite(&[p0x, p0y, c1x, c1y, c2x, c2y, p3x, p3y, t]) {
            return 0;
        }
        let parts = split_cubic((p0x, p0y), (c1x, c1y), (c2x, c2y), (p3x, p3y), t);
        let out = unsafe { slice::from_raw_parts_mut(out_pts, 12) };
        for (i, p) in parts.iter().enumerate() {
            out[2 * i] = p.0;
            out[2 * i + 1] = p.1;
        }
        1
    })
}

/// Finds the outline point closest to `(px, py)`.
/// Writes `(distance, segment_index, t)` into `out_dist`, `out_seg`, `out_t`.
/// Returns `1` on success, `0` on invalid input or when there are no segments.
///
/// # Safety
///
/// `pts_ptr` must point to `2 * n_pts` readable `f64` values. If `has_handles != 0`,
/// `handles_ptr` must point to `4 * n_pts` readable `f64` values. `out_dist`, `out_seg`,
/// and `out_t` must be valid for writes.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn cutline_path_edit_nearest_segment(
    pts_ptr: *const f64,
    handles_ptr: *const f64,
    has_handles: i32,
    n_pts: usize,
    closed: i32,
    px: f64,
    py: f64,
    out_dist: *mut f64,
    out_seg: *mut usize,
    out_t: *mut f64,
) -> i32 {
    crate::ffi_guard(0, || {
        if out_dist.is_null() || out_seg.is_null() || out_t.is_null() {
            return 0;
        }
        let Some(pts) = (unsafe { pts_slice(pts_ptr, n_pts) }) else {
            return 0;
        };
        let Some(handles) = (unsafe { handles_slice(handles_ptr, has_handles != 0, n_pts) })
        else {
            return 0;
        };
        let Some((d, seg, t)) = nearest_segment_slice(pts, handles, n_pts, closed != 0, (px, py))
        else {
            return 0;
        };
        unsafe {
            *out_dist = d;
            *out_seg = seg;
            *out_t = t;
        }
        1
    })
}

/// Finds the closest point or handle to `(px, py)`.
/// Writes `(distance, kind, index, side)` into the output pointers (`kind`: 0=point, 1=handle).
/// Returns `1` on success, `0` on invalid input or empty point list.
///
/// # Safety
///
/// `pts_ptr` must point to `2 * n_pts` readable `f64` values. If `has_handles != 0`,
/// `handles_ptr` must point to `4 * n_pts` readable `f64` values. If `has_entry_ptr` is
/// non-null, it must point to `n_pts` readable bytes. Output pointers must be valid for writes.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn cutline_path_edit_nearest_node(
    pts_ptr: *const f64,
    handles_ptr: *const f64,
    has_handles: i32,
    has_entry_ptr: *const u8,
    n_pts: usize,
    px: f64,
    py: f64,
    out_dist: *mut f64,
    out_kind: *mut i32,
    out_index: *mut usize,
    out_side: *mut i32,
) -> i32 {
    crate::ffi_guard(0, || {
        if out_dist.is_null() || out_kind.is_null() || out_index.is_null() || out_side.is_null() {
            return 0;
        }
        let Some(pts) = (unsafe { pts_slice(pts_ptr, n_pts) }) else {
            return 0;
        };
        let Some(handles) = (unsafe { handles_slice(handles_ptr, has_handles != 0, n_pts) })
        else {
            return 0;
        };
        let has_entry = if has_entry_ptr.is_null() || n_pts == 0 {
            None
        } else {
            if n_pts > isize::MAX as usize / std::mem::size_of::<u8>() {
                return 0;
            }
            Some(unsafe { slice::from_raw_parts(has_entry_ptr, n_pts) })
        };
        let Some((d, kind, idx, side)) =
            nearest_node_slice(pts, handles, has_entry, n_pts, (px, py))
        else {
            return 0;
        };
        unsafe {
            *out_dist = d;
            *out_kind = kind;
            *out_index = idx;
            *out_side = side;
        }
        1
    })
}

/// Computes smooth Bezier handles (`4 * n_pts` doubles: `in_x, in_y, out_x, out_y`) for clicks.
/// Returns `1` on success, `0` on invalid input (`n_pts < 3`, null pointers, non-finite coords).
///
/// # Safety
///
/// `pts_ptr` must point to `2 * n_pts` readable `f64` values and `out_handles` must point to
/// `4 * n_pts` writable `f64` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_path_edit_smooth_handles(
    pts_ptr: *const f64,
    n_pts: usize,
    closed: i32,
    out_handles: *mut f64,
) -> i32 {
    crate::ffi_guard(0, || {
        if n_pts < 3 || out_handles.is_null() {
            return 0;
        }
        let Some(pts) = (unsafe { pts_slice(pts_ptr, n_pts) }) else {
            return 0;
        };
        let Some(out_len) = n_pts.checked_mul(4) else {
            return 0;
        };
        if out_len > isize::MAX as usize / std::mem::size_of::<f64>() {
            return 0;
        }
        let out = unsafe { slice::from_raw_parts_mut(out_handles, out_len) };
        if smooth_handles_slice(pts, n_pts, closed != 0, out) {
            1
        } else {
            0
        }
    })
}

/// Writes `sides` (clamped to `3..=64`) regular-polygon vertices inscribed in the given box.
/// Returns the number of vertices written (`3..=64`) on success, or `0` on invalid input.
///
/// # Safety
///
/// `out_pts` must point to at least `2 * out_cap` writable `f64` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_path_edit_regular_polygon(
    left: f64,
    top: f64,
    width: f64,
    height: f64,
    sides: i32,
    out_pts: *mut f64,
    out_cap: usize,
) -> i32 {
    crate::ffi_guard(0, || {
        if out_pts.is_null() {
            return 0;
        }
        let len = out_cap.min(64) * 2;
        let out = unsafe { slice::from_raw_parts_mut(out_pts, len) };
        regular_polygon_into(left, top, width, height, sides, out) as i32
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cubic_point_endpoints_and_midpoint() {
        let p0 = (0.0, 0.0);
        let c1 = (0.0, 10.0);
        let c2 = (10.0, 10.0);
        let p3 = (10.0, 0.0);
        assert_eq!(cubic_point(p0, c1, c2, p3, 0.0), p0);
        assert_eq!(cubic_point(p0, c1, c2, p3, 1.0), p3);
        let mid = cubic_point(p0, c1, c2, p3, 0.5);
        assert!((mid.0 - 5.0).abs() < 1e-12);
        assert!((mid.1 - 7.5).abs() < 1e-12);
    }

    #[test]
    fn split_cubic_matches_cubic_point() {
        let (p0, c1, c2, p3) = ((0.0, 0.0), (2.0, 8.0), (7.0, 9.0), (12.0, 1.0));
        let t = 0.37;
        let parts = split_cubic(p0, c1, c2, p3, t);
        let pt = cubic_point(p0, c1, c2, p3, t);
        assert!((parts[5].0 - pt.0).abs() < 1e-12);
        assert!((parts[5].1 - pt.1).abs() < 1e-12);
        // Check a point on the first sub-curve at s=0.5 equals original at t*0.5.
        let left = cubic_point(p0, parts[0], parts[3], parts[5], 0.5);
        let orig = cubic_point(p0, c1, c2, p3, t * 0.5);
        assert!((left.0 - orig.0).abs() < 1e-12);
        assert!((left.1 - orig.1).abs() < 1e-12);
    }

    #[test]
    fn nearest_segment_on_square_and_curve() {
        let pts = [0.0, 0.0, 40.0, 0.0, 40.0, 40.0, 0.0, 40.0];
        let (d, seg, t) = nearest_segment_slice(&pts, &[], 4, true, (20.0, 1.5)).unwrap();
        assert_eq!(seg, 0);
        assert!((d - 1.5).abs() < 1e-6);
        assert!((t - 0.5).abs() < 1e-6);

        // Open path with 1 point has no segments.
        assert!(nearest_segment_slice(&[0.0, 0.0], &[], 1, false, (0.0, 0.0)).is_none());
    }

    #[test]
    fn nearest_node_respects_entry_mask() {
        let pts = [0.0, 0.0, 20.0, 0.0];
        let handles = [0.0, 0.0, 10.0, 0.0, 10.0, 0.0, 20.0, 0.0];
        let (d, kind, idx, side) =
            nearest_node_slice(&pts, &handles, None, 2, (9.5, 0.0)).unwrap();
        assert!((d - 0.5).abs() < 1e-12);
        assert_eq!((kind, idx, side), (1, 0, 1));

        // Mask out point 0 handles; point 1 in-handle (10, 0) should win.
        let (d, kind, idx, side) =
            nearest_node_slice(&pts, &handles, Some(&[0, 1]), 2, (9.5, 0.0)).unwrap();
        assert!((d - 0.5).abs() < 1e-12);
        assert_eq!((kind, idx, side), (1, 1, 0));

        // Mask out all handles; nearest point wins.
        let (d, kind, idx, _) =
            nearest_node_slice(&pts, &handles, Some(&[0, 0]), 2, (9.5, 0.0)).unwrap();
        assert!((d - 9.5).abs() < 1e-12);
        assert_eq!((kind, idx), (0, 0));
    }

    #[test]
    fn smooth_handles_open_and_closed() {
        let pts = [0.0, 0.0, 30.0, -10.0, 50.0, 20.0, 10.0, 30.0];
        let mut out = [0.0; 16];
        assert!(smooth_handles_slice(&pts, 4, true, &mut out));
        // Point 0 closed: before=(10, 30), after=(30, -10), tangent=(20/6, -40/6).
        assert!((out[2] - 20.0 / 6.0).abs() < 1e-12);
        assert!((out[3] + 40.0 / 6.0).abs() < 1e-12);
        assert!(!smooth_handles_slice(&pts[..4], 2, false, &mut out));
    }

    #[test]
    fn regular_polygon_clamps_sides() {
        let mut out = [0.0; 128];
        assert_eq!(regular_polygon_into(0.0, 0.0, 20.0, 20.0, 1, &mut out), 3);
        assert!((out[0] - 10.0).abs() < 1e-12);
        assert!((out[1] - 0.0).abs() < 1e-12);
        assert_eq!(regular_polygon_into(0.0, 0.0, 20.0, 20.0, 999, &mut out), 64);
        assert_eq!(regular_polygon_into(0.0, 0.0, f64::NAN, 20.0, 4, &mut out), 0);
    }

    #[test]
    fn ffi_rejects_null_and_non_finite() {
        unsafe {
            assert_eq!(
                cutline_path_edit_cubic_point(
                    0.0, 0.0, 1.0, 1.0, 2.0, 1.0, 3.0, 0.0, 0.5, std::ptr::null_mut()
                ),
                0
            );
            let mut xy = [0.0; 2];
            assert_eq!(
                cutline_path_edit_cubic_point(
                    0.0, 0.0, f64::NAN, 1.0, 2.0, 1.0, 3.0, 0.0, 0.5, xy.as_mut_ptr()
                ),
                0
            );
            let mut d = 0.0;
            let mut seg = 0_usize;
            let mut t = 0.0;
            assert_eq!(
                cutline_path_edit_nearest_segment(
                    std::ptr::null(),
                    std::ptr::null(),
                    0,
                    4,
                    1,
                    0.0,
                    0.0,
                    &mut d,
                    &mut seg,
                    &mut t,
                ),
                0
            );
        }
    }
}
