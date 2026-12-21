//! Geometry kernels for kerf compensation.

use std::slice;

use crate::geometry;

const OK: i32 = 0;
const ERR_INVALID: i32 = -1;
const ERR_OVERFLOW: i32 = -2;
const ERR_INTERNAL: i32 = -4;

const DISTINCT_TOL: f64 = 1e-9;

#[inline]
unsafe fn pts_slice<'a>(pts_ptr: *const f64, n_pts: usize) -> Result<&'a [f64], i32> {
    if n_pts == 0 {
        return Ok(&[]);
    }
    if pts_ptr.is_null() {
        return Err(ERR_INVALID);
    }
    let len = n_pts.checked_mul(2).ok_or(ERR_OVERFLOW)?;
    if len > isize::MAX as usize / std::mem::size_of::<f64>() {
        return Err(ERR_OVERFLOW);
    }
    let pts = unsafe { slice::from_raw_parts(pts_ptr, len) };
    if pts.iter().any(|v| !v.is_finite()) {
        return Err(ERR_INVALID);
    }
    Ok(pts)
}

#[inline]
fn box_reach(b: [f64; 4]) -> [f64; 4] {
    let max_abs = b[0].abs().max(b[1].abs()).max(b[2].abs()).max(b[3].abs());
    let pad = 1e-9 * (1.0 + max_abs);
    [b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad]
}

#[inline]
fn could_hold(reach: [f64; 4], b: [f64; 4]) -> bool {
    reach[0] <= b[0] && b[2] <= reach[2] && reach[1] <= b[1] && b[3] <= reach[3]
}

#[inline]
fn point_dist(pts: &[f64], a: usize, b: usize) -> f64 {
    (pts[2 * a] - pts[2 * b]).hypot(pts[2 * a + 1] - pts[2 * b + 1])
}

/// Removes consecutive duplicate vertices within `1e-9` and trailing vertices
/// within `1e-9` of the first kept vertex, writing kept indices to `out_indices`.
pub fn distinct_indices_slice(pts: &[f64], out_indices: &mut [u32]) -> Result<usize, i32> {
    let n_pts = pts.len() / 2;
    if n_pts > u32::MAX as usize {
        return Err(ERR_OVERFLOW);
    }
    if out_indices.len() < n_pts {
        return Err(ERR_INVALID);
    }
    let mut written = 0usize;
    for i in 0..n_pts {
        if written == 0 || point_dist(pts, out_indices[written - 1] as usize, i) > DISTINCT_TOL {
            out_indices[written] = i as u32;
            written += 1;
        }
    }
    while written > 1
        && point_dist(pts, out_indices[0] as usize, out_indices[written - 1] as usize)
            <= DISTINCT_TOL
    {
        written -= 1;
    }
    Ok(written)
}

/// Computes containment depth for each ring in a packed list of contours.
///
/// Open rings and rings with fewer than 3 points receive `-1`. Each closed ring
/// with at least 3 points receives the count of other closed rings that contain
/// all of its vertices by the even-odd rule.
pub fn depths_slice(
    all_pts: &[f64],
    counts: &[u32],
    closed: &[u8],
    out_depths: &mut [i32],
) -> Result<(), i32> {
    let n_rings = counts.len();
    if closed.len() != n_rings || out_depths.len() != n_rings {
        return Err(ERR_INVALID);
    }
    if n_rings > i32::MAX as usize {
        return Err(ERR_OVERFLOW);
    }

    let mut offsets = Vec::with_capacity(n_rings + 1);
    offsets.push(0usize);
    let mut total_pts = 0usize;
    for &c in counts {
        total_pts = total_pts.checked_add(c as usize).ok_or(ERR_OVERFLOW)?;
        offsets.push(total_pts);
    }
    if total_pts.checked_mul(2) != Some(all_pts.len()) {
        return Err(ERR_INVALID);
    }

    let mut solid_indices = Vec::new();
    let mut bounds = vec![[0.0_f64; 4]; n_rings];
    let mut reaches = vec![[0.0_f64; 4]; n_rings];
    let mut is_solid = vec![false; n_rings];

    for i in 0..n_rings {
        if closed[i] != 0 && counts[i] >= 3 {
            let start = offsets[i] * 2;
            let end = offsets[i + 1] * 2;
            let ring = &all_pts[start..end];
            let Some(b) = geometry::points_bounds_slice(ring) else {
                out_depths[i] = -1;
                continue;
            };
            is_solid[i] = true;
            bounds[i] = b;
            reaches[i] = box_reach(b);
            solid_indices.push(i);
        } else {
            out_depths[i] = -1;
        }
    }

    for &i in &solid_indices {
        let start_i = offsets[i] * 2;
        let end_i = offsets[i + 1] * 2;
        let ring_i = &all_pts[start_i..end_i];
        let n_i = counts[i] as usize;
        let box_i = bounds[i];
        let mut depth = 0_i32;

        for &j in &solid_indices {
            if j == i || !could_hold(reaches[j], box_i) {
                continue;
            }
            let start_j = offsets[j] * 2;
            let end_j = offsets[j + 1] * 2;
            let ring_j = &all_pts[start_j..end_j];
            let mut all_inside = true;
            for k in 0..n_i {
                if !geometry::point_in_polygon_slice(ring_i[2 * k], ring_i[2 * k + 1], ring_j) {
                    all_inside = false;
                    break;
                }
            }
            if all_inside {
                depth += 1;
            }
        }
        out_depths[i] = depth;
    }

    Ok(())
}

/// Computes whether `piece` must be reversed to match the winding sign of `src`,
/// and the start index (in the post-reversal order) nearest to `src[0]`.
pub fn align_contour_slice(piece: &[f64], src: &[f64]) -> Result<(bool, usize), i32> {
    let n_piece = piece.len() / 2;
    let n_src = src.len() / 2;
    if n_piece == 0 || n_src == 0 {
        return Err(ERR_INVALID);
    }
    let piece_area = geometry::signed_area_slice(piece);
    let src_area = geometry::signed_area_slice(src);
    let reversed = (piece_area > 0.0) != (src_area > 0.0);

    let src_x = src[0];
    let src_y = src[1];
    let mut best_idx = 0usize;
    let mut best_dist = f64::INFINITY;
    for k in 0..n_piece {
        let idx = if reversed { n_piece - 1 - k } else { k };
        let d = (piece[2 * idx] - src_x).hypot(piece[2 * idx + 1] - src_y);
        if d < best_dist {
            best_dist = d;
            best_idx = k;
        }
    }
    Ok((reversed, best_idx))
}

/// Deduplicates consecutive vertices within `1e-9` and trailing vertices within
/// `1e-9` of the first vertex, writing kept vertex indices into `out_indices`.
///
/// # Safety
///
/// - If `n_pts > 0`, `pts_ptr` must point to at least `2 * n_pts` valid `f64` values.
/// - If `n_pts > 0`, `out_indices` must point to at least `out_cap` writable `u32` values.
/// - `out_len` must point to a valid writable `usize`.
#[no_mangle]
pub unsafe extern "C" fn cutline_kerf_distinct(
    pts_ptr: *const f64,
    n_pts: usize,
    out_indices: *mut u32,
    out_cap: usize,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(ERR_INTERNAL, || {
        if out_len.is_null() {
            return ERR_INVALID;
        }
        let pts = match unsafe { pts_slice(pts_ptr, n_pts) } {
            Ok(p) => p,
            Err(code) => return code,
        };
        if n_pts == 0 {
            unsafe { *out_len = 0 };
            return OK;
        }
        if out_indices.is_null() || out_cap < n_pts {
            return ERR_INVALID;
        }
        if n_pts > (u32::MAX as usize).min(isize::MAX as usize / std::mem::size_of::<u32>()) {
            return ERR_OVERFLOW;
        }
        let out = unsafe { slice::from_raw_parts_mut(out_indices, n_pts) };
        match distinct_indices_slice(pts, out) {
            Ok(written) => {
                unsafe { *out_len = written };
                OK
            }
            Err(code) => code,
        }
    })
}

/// Computes even-odd containment depth for `n_rings` packed contours.
/// Writes `-1` for open rings or rings with fewer than 3 vertices.
///
/// # Safety
///
/// - If `n_pts > 0`, `pts_ptr` must point to at least `2 * n_pts` valid `f64` values.
/// - If `n_rings > 0`, `counts_ptr` must point to `n_rings` valid `u32` values,
///   `closed_ptr` must point to `n_rings` valid `u8` values, and `out_depths` must
///   point to `n_rings` writable `i32` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_kerf_depths(
    pts_ptr: *const f64,
    n_pts: usize,
    counts_ptr: *const u32,
    closed_ptr: *const u8,
    n_rings: usize,
    out_depths: *mut i32,
) -> i32 {
    crate::ffi_guard(ERR_INTERNAL, || {
        if n_rings == 0 {
            return if n_pts == 0 { OK } else { ERR_INVALID };
        }
        if counts_ptr.is_null() || closed_ptr.is_null() || out_depths.is_null() {
            return ERR_INVALID;
        }
        let pts = match unsafe { pts_slice(pts_ptr, n_pts) } {
            Ok(p) => p,
            Err(code) => return code,
        };
        if n_rings > (i32::MAX as usize).min(isize::MAX as usize / std::mem::size_of::<u32>()) {
            return ERR_OVERFLOW;
        }
        let counts = unsafe { slice::from_raw_parts(counts_ptr, n_rings) };
        let closed = unsafe { slice::from_raw_parts(closed_ptr, n_rings) };
        let out = unsafe { slice::from_raw_parts_mut(out_depths, n_rings) };
        match depths_slice(pts, counts, closed, out) {
            Ok(()) => OK,
            Err(code) => code,
        }
    })
}

/// Determines whether `piece` should be reversed to match `src`'s signed area
/// sign, and which vertex index (after optional reversal) is closest to `src[0]`.
///
/// # Safety
///
/// - `piece_ptr` must point to at least `2 * n_piece` valid `f64` values.
/// - `src_ptr` must point to at least `2 * n_src` valid `f64` values.
/// - `out_reversed` and `out_start` must be valid writable pointers.
#[no_mangle]
pub unsafe extern "C" fn cutline_kerf_align_contour(
    piece_ptr: *const f64,
    n_piece: usize,
    src_ptr: *const f64,
    n_src: usize,
    out_reversed: *mut u8,
    out_start: *mut usize,
) -> i32 {
    crate::ffi_guard(ERR_INTERNAL, || {
        if out_reversed.is_null() || out_start.is_null() {
            return ERR_INVALID;
        }
        let piece = match unsafe { pts_slice(piece_ptr, n_piece) } {
            Ok(p) => p,
            Err(code) => return code,
        };
        let src = match unsafe { pts_slice(src_ptr, n_src) } {
            Ok(p) => p,
            Err(code) => return code,
        };
        match align_contour_slice(piece, src) {
            Ok((rev, start)) => {
                unsafe {
                    *out_reversed = u8::from(rev);
                    *out_start = start;
                }
                OK
            }
            Err(code) => code,
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::ptr;

    #[test]
    fn distinct_deduplicates_consecutive_and_closing_points() {
        let pts = [
            0.0, 0.0,
            5e-10, 0.0,
            10.0, 0.0,
            10.0, 10.0,
            10.0, 10.0 + 1e-10,
            0.0, 0.0,
        ];
        let mut out = [0_u32; 6];
        let written = distinct_indices_slice(&pts, &mut out).unwrap();
        assert_eq!(&out[..written], &[0, 2, 3]);

        let single = [1.0, 2.0, 1.0, 2.0];
        let mut out_s = [0_u32; 2];
        assert_eq!(distinct_indices_slice(&single, &mut out_s).unwrap(), 1);
        assert_eq!(out_s[0], 0);
    }

    #[test]
    fn depths_handles_nesting_open_degenerate_and_touching_boxes() {
        // Outer square (0..60), hole (10..50), island (20..40), open line, touching triangle.
        let pts = [
            // 0: outer square (4 pts)
            0.0, 0.0, 60.0, 0.0, 60.0, 60.0, 0.0, 60.0,
            // 1: hole (4 pts)
            10.0, 10.0, 50.0, 10.0, 50.0, 50.0, 10.0, 50.0,
            // 2: island (4 pts)
            20.0, 20.0, 40.0, 20.0, 40.0, 40.0, 20.0, 40.0,
            // 3: open line (2 pts)
            0.0, 30.0, 60.0, 30.0,
            // 4: closed degenerate (2 pts)
            5.0, 5.0, 6.0, 6.0,
        ];
        let counts = [4_u32, 4, 4, 2, 2];
        let closed = [1_u8, 1, 1, 0, 1];
        let mut depths = [0_i32; 5];
        depths_slice(&pts, &counts, &closed, &mut depths).unwrap();
        assert_eq!(depths, [0, 1, 2, -1, -1]);

        // Triangle touching the left edge of a square stays inside (depth 1).
        let touch = [
            0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0,
            0.0, 5.0, 5.0, 3.0, 5.0, 7.0,
        ];
        let mut t_depths = [0_i32; 2];
        depths_slice(&touch, &[4, 3], &[1, 1], &mut t_depths).unwrap();
        assert_eq!(t_depths, [0, 1]);
    }

    #[test]
    fn align_contour_matches_winding_and_nearest_start() {
        // Source CW square starting at (0, 0).
        let src = [0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0];
        // Piece CCW square starting at (10, 10).
        let piece_ccw = [10.0, 10.0, 10.0, 0.0, 0.0, 0.0, 0.0, 10.0];
        let (rev, start) = align_contour_slice(&piece_ccw, &src).unwrap();
        assert!(rev);
        // After reversing: (0,10), (0,0), (10,0), (10,10) -> index 1 is (0,0).
        assert_eq!(start, 1);

        // Piece CW square rotated by 2 vertices: (10,10), (0,10), (0,0), (10,0).
        let piece_cw = [10.0, 10.0, 0.0, 10.0, 0.0, 0.0, 10.0, 0.0];
        let (rev, start) = align_contour_slice(&piece_cw, &src).unwrap();
        assert!(!rev);
        assert_eq!(start, 2);
    }

    #[test]
    fn hostile_inputs_return_error_codes() {
        let valid = [0.0_f64, 0.0, 1.0, 0.0, 1.0, 1.0];
        let non_finite = [f64::NAN, 0.0, 1.0, f64::INFINITY, 0.0, 1.0];
        let mut idx = [0_u32; 3];
        let mut out_len = 0usize;
        let mut depths = [0_i32; 2];
        let mut rev = 0_u8;
        let mut start = 0usize;

        unsafe {
            // Null pointers and non-finite coordinates.
            assert_eq!(
                cutline_kerf_distinct(ptr::null(), 3, idx.as_mut_ptr(), 3, &mut out_len),
                ERR_INVALID
            );
            assert_eq!(
                cutline_kerf_distinct(non_finite.as_ptr(), 3, idx.as_mut_ptr(), 3, &mut out_len),
                ERR_INVALID
            );
            assert_eq!(
                cutline_kerf_distinct(valid.as_ptr(), 3, ptr::null_mut(), 3, &mut out_len),
                ERR_INVALID
            );
            assert_eq!(
                cutline_kerf_distinct(valid.as_ptr(), 3, idx.as_mut_ptr(), 2, &mut out_len),
                ERR_INVALID
            );
            assert_eq!(
                cutline_kerf_distinct(valid.as_ptr(), 3, idx.as_mut_ptr(), 3, ptr::null_mut()),
                ERR_INVALID
            );
            assert_eq!(
                cutline_kerf_distinct(valid.as_ptr(), usize::MAX, idx.as_mut_ptr(), 3, &mut out_len),
                ERR_OVERFLOW
            );

            // Empty call succeeds.
            assert_eq!(
                cutline_kerf_distinct(ptr::null(), 0, ptr::null_mut(), 0, &mut out_len),
                OK
            );
            assert_eq!(out_len, 0);

            // Depths validation.
            assert_eq!(
                cutline_kerf_depths(ptr::null(), 0, ptr::null(), ptr::null(), 0, ptr::null_mut()),
                OK
            );
            assert_eq!(
                cutline_kerf_depths(valid.as_ptr(), 3, ptr::null(), ptr::null(), 1, depths.as_mut_ptr()),
                ERR_INVALID
            );
            let bad_counts = [2_u32, 2];
            let closed = [1_u8, 1];
            assert_eq!(
                cutline_kerf_depths(
                    valid.as_ptr(),
                    3,
                    bad_counts.as_ptr(),
                    closed.as_ptr(),
                    2,
                    depths.as_mut_ptr()
                ),
                ERR_INVALID
            );
            let good_counts = [3_u32];
            assert_eq!(
                cutline_kerf_depths(
                    non_finite.as_ptr(),
                    3,
                    good_counts.as_ptr(),
                    closed.as_ptr(),
                    1,
                    depths.as_mut_ptr()
                ),
                ERR_INVALID
            );

            // Align contour validation.
            assert_eq!(
                cutline_kerf_align_contour(ptr::null(), 0, valid.as_ptr(), 3, &mut rev, &mut start),
                ERR_INVALID
            );
            assert_eq!(
                cutline_kerf_align_contour(
                    valid.as_ptr(),
                    3,
                    non_finite.as_ptr(),
                    3,
                    &mut rev,
                    &mut start
                ),
                ERR_INVALID
            );
            assert_eq!(
                cutline_kerf_align_contour(valid.as_ptr(), 3, valid.as_ptr(), 3, ptr::null_mut(), &mut start),
                ERR_INVALID
            );
        }
    }
}
