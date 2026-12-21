//! Computational geometry kernels for 2D polylines and polygons.

use std::slice;

#[inline]
unsafe fn pts_slice<'a>(pts_ptr: *const f64, n_pts: usize) -> Option<&'a [f64]> {
    if n_pts == 0 {
        return Some(&[]);
    }
    if pts_ptr.is_null() {
        return None;
    }
    let len = n_pts.checked_mul(2)?;
    Some(unsafe { slice::from_raw_parts(pts_ptr, len) })
}

pub fn polyline_length_slice(pts: &[f64], closed: bool) -> f64 {
    let n = pts.len() / 2;
    if n < 2 {
        return 0.0;
    }
    let mut total = 0.0;
    let mut px = pts[0];
    let mut py = pts[1];
    for i in 1..n {
        let qx = pts[2 * i];
        let qy = pts[2 * i + 1];
        total += (qx - px).hypot(qy - py);
        px = qx;
        py = qy;
    }
    if closed {
        total += (pts[0] - px).hypot(pts[1] - py);
    }
    total
}

pub fn signed_area_slice(pts: &[f64]) -> f64 {
    let n = pts.len() / 2;
    if n < 3 {
        return 0.0;
    }
    let mut acc = 0.0;
    let mut ax = pts[0];
    let mut ay = pts[1];
    for i in 1..n {
        let bx = pts[2 * i];
        let by = pts[2 * i + 1];
        acc += ax * by - bx * ay;
        ax = bx;
        ay = by;
    }
    acc += ax * pts[1] - pts[0] * ay;
    0.5 * acc
}

pub fn point_in_polygon_slice(px: f64, py: f64, pts: &[f64]) -> bool {
    let n = pts.len() / 2;
    if n < 3 {
        return false;
    }
    let mut inside = false;
    let mut ax = pts[2 * (n - 1)];
    let mut ay = pts[2 * (n - 1) + 1];
    for i in 0..n {
        let bx = pts[2 * i];
        let by = pts[2 * i + 1];
        if (ay > py) != (by > py) && px < ax + (py - ay) / (by - ay) * (bx - ax) {
            inside = !inside;
        }
        ax = bx;
        ay = by;
    }
    inside
}

#[inline]
pub fn point_to_segment_distance_coords(
    px: f64,
    py: f64,
    ax: f64,
    ay: f64,
    bx: f64,
    by: f64,
) -> f64 {
    let dx = bx - ax;
    let dy = by - ay;
    let length_sq = dx * dx + dy * dy;
    if length_sq == 0.0 {
        return (px - ax).hypot(py - ay);
    }
    if !length_sq.is_finite() {
        let len = dx.hypot(dy);
        if len == 0.0 {
            return (px - ax).hypot(py - ay);
        }
        if !len.is_finite() {
            return f64::NAN;
        }
        let ux = dx / len;
        let uy = dy / len;
        let t = (((px - ax) * ux + (py - ay) * uy) / len).clamp(0.0, 1.0);
        return (px - (ax + t * dx)).hypot(py - (ay + t * dy));
    }
    let mut t = ((px - ax) * dx + (py - ay) * dy) / length_sq;
    if t < 0.0 {
        t = 0.0;
    } else if t > 1.0 {
        t = 1.0;
    }
    (px - (ax + t * dx)).hypot(py - (ay + t * dy))
}

#[inline]
fn point_to_segment_dist_sq(px: f64, py: f64, ax: f64, ay: f64, bx: f64, by: f64) -> f64 {
    let dx = bx - ax;
    let dy = by - ay;
    let length_sq = dx * dx + dy * dy;
    if length_sq == 0.0 {
        let rx = px - ax;
        let ry = py - ay;
        return rx * rx + ry * ry;
    }
    let mut t = ((px - ax) * dx + (py - ay) * dy) / length_sq;
    if t < 0.0 {
        t = 0.0;
    } else if t > 1.0 {
        t = 1.0;
    }
    let rx = px - (ax + t * dx);
    let ry = py - (ay + t * dy);
    rx * rx + ry * ry
}

pub fn point_to_polyline_distance_slice(px: f64, py: f64, pts: &[f64], closed: bool) -> f64 {
    let n = pts.len() / 2;
    if n == 0 {
        return f64::NAN;
    }
    if n == 1 {
        return (px - pts[0]).hypot(py - pts[1]);
    }
    let mut best_sq = f64::INFINITY;
    let mut ax = pts[0];
    let mut ay = pts[1];
    for i in 1..n {
        let bx = pts[2 * i];
        let by = pts[2 * i + 1];
        let d_sq = point_to_segment_dist_sq(px, py, ax, ay, bx, by);
        if d_sq < best_sq {
            best_sq = d_sq;
        }
        ax = bx;
        ay = by;
    }
    if closed {
        let d_sq = point_to_segment_dist_sq(px, py, ax, ay, pts[0], pts[1]);
        if d_sq < best_sq {
            best_sq = d_sq;
        }
    }
    if best_sq.is_finite() {
        return best_sq.sqrt();
    }
    // Overflow fallback using hypot for extreme coordinate magnitudes.
    let mut best = f64::INFINITY;
    ax = pts[0];
    ay = pts[1];
    for i in 1..n {
        let bx = pts[2 * i];
        let by = pts[2 * i + 1];
        let d = point_to_segment_distance_coords(px, py, ax, ay, bx, by);
        if d < best {
            best = d;
        }
        ax = bx;
        ay = by;
    }
    if closed {
        let d = point_to_segment_distance_coords(px, py, ax, ay, pts[0], pts[1]);
        if d < best {
            best = d;
        }
    }
    best
}

pub fn points_bounds_slice(pts: &[f64]) -> Option<[f64; 4]> {
    let n = pts.len() / 2;
    if n == 0 {
        return None;
    }
    let mut min_x = pts[0];
    let mut max_x = pts[0];
    let mut min_y = pts[1];
    let mut max_y = pts[1];
    for i in 1..n {
        let x = pts[2 * i];
        let y = pts[2 * i + 1];
        if x < min_x {
            min_x = x;
        } else if x > max_x {
            max_x = x;
        }
        if y < min_y {
            min_y = y;
        } else if y > max_y {
            max_y = y;
        }
    }
    Some([min_x, min_y, max_x, max_y])
}

fn simplify_range(
    pts: &[f64],
    n_pts: usize,
    start: usize,
    end: usize,
    tolerance: f64,
    keep: &mut [bool],
) {
    let mut stack = vec![(start, end)];
    while let Some((s, e)) = stack.pop() {
        if e <= s + 1 {
            continue;
        }
        let s_idx = if s == n_pts { 0 } else { s };
        let e_idx = if e == n_pts { 0 } else { e };
        let ax = pts[2 * s_idx];
        let ay = pts[2 * s_idx + 1];
        let bx = pts[2 * e_idx];
        let by = pts[2 * e_idx + 1];
        let dx = bx - ax;
        let dy = by - ay;
        let length_sq = dx * dx + dy * dy;

        let mut split = s;
        let mut best_dist = tolerance;
        for index in (s + 1)..e {
            let x = pts[2 * index];
            let y = pts[2 * index + 1];
            let mut along = if length_sq != 0.0 {
                ((x - ax) * dx + (y - ay) * dy) / length_sq
            } else {
                0.0
            };
            if along < 0.0 {
                along = 0.0;
            } else if along > 1.0 {
                along = 1.0;
            }
            let error = (x - ax - along * dx).hypot(y - ay - along * dy);
            if error > best_dist {
                split = index;
                best_dist = error;
            }
        }
        if split != s {
            keep[split] = true;
            stack.push((s, split));
            stack.push((split, e));
        }
    }
}

pub fn simplify_polyline_slice(
    pts: &[f64],
    tolerance: f64,
    closed: bool,
    out_indices: &mut [u32],
) -> usize {
    let n_pts = pts.len() / 2;
    if n_pts == 0 || out_indices.len() < n_pts || n_pts > u32::MAX as usize {
        return 0;
    }
    if n_pts < 3 {
        for i in 0..n_pts {
            out_indices[i] = i as u32;
        }
        return n_pts;
    }

    let mut keep = vec![false; n_pts];
    if closed {
        let x0 = pts[0];
        let y0 = pts[1];
        let mut split = 1;
        let mut max_dist = (pts[2] - x0).hypot(pts[3] - y0);
        for i in 2..n_pts {
            let d = (pts[2 * i] - x0).hypot(pts[2 * i + 1] - y0);
            if d > max_dist {
                max_dist = d;
                split = i;
            }
        }
        keep[0] = true;
        keep[split] = true;
        simplify_range(pts, n_pts, 0, split, tolerance, &mut keep);
        simplify_range(pts, n_pts, split, n_pts, tolerance, &mut keep);
    } else {
        keep[0] = true;
        keep[n_pts - 1] = true;
        simplify_range(pts, n_pts, 0, n_pts - 1, tolerance, &mut keep);
    }

    let mut written = 0;
    for (i, &k) in keep.iter().enumerate() {
        if k {
            out_indices[written] = i as u32;
            written += 1;
        }
    }
    written
}

/// Computes the total Euclidean length of a 2D polyline.
///
/// # Safety
///
/// If `n_pts > 0`, `pts_ptr` must point to at least `2 * n_pts` valid `f64` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_geom_polyline_length(
    pts_ptr: *const f64,
    n_pts: usize,
    closed: i32,
) -> f64 {
    crate::ffi_guard(f64::NAN, || {
        let Some(pts) = (unsafe { pts_slice(pts_ptr, n_pts) }) else {
            return 0.0;
        };
        polyline_length_slice(pts, closed != 0)
    })
}

/// Computes the signed shoelace area of a 2D polygon.
///
/// # Safety
///
/// If `n_pts > 0`, `pts_ptr` must point to at least `2 * n_pts` valid `f64` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_geom_signed_area(pts_ptr: *const f64, n_pts: usize) -> f64 {
    crate::ffi_guard(f64::NAN, || {
        let Some(pts) = (unsafe { pts_slice(pts_ptr, n_pts) }) else {
            return 0.0;
        };
        signed_area_slice(pts)
    })
}

/// Tests whether `(px, py)` lies inside the polygon using the even-odd rule.
/// Returns `1` if inside, `0` otherwise.
///
/// # Safety
///
/// If `n_pts > 0`, `pts_ptr` must point to at least `2 * n_pts` valid `f64` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_geom_point_in_polygon(
    px: f64,
    py: f64,
    pts_ptr: *const f64,
    n_pts: usize,
) -> i32 {
    crate::ffi_guard(-1, || {
        let Some(pts) = (unsafe { pts_slice(pts_ptr, n_pts) }) else {
            return 0;
        };
        i32::from(point_in_polygon_slice(px, py, pts))
    })
}

/// Batch even-odd point-in-polygon query for `n_queries` points against one polygon.
/// Writes `1` or `0` per query into `out_ptr`. Returns `1` on success, `0` on invalid input.
///
/// # Safety
///
/// `queries_ptr` must point to `2 * n_queries` `f64` values (when `n_queries > 0`),
/// `poly_ptr` must point to `2 * n_poly` `f64` values (when `n_poly > 0`), and
/// `out_ptr` must point to `n_queries` writable `u8` elements (when `n_queries > 0`).
#[no_mangle]
pub unsafe extern "C" fn cutline_geom_points_in_polygon(
    queries_ptr: *const f64,
    n_queries: usize,
    poly_ptr: *const f64,
    n_poly: usize,
    out_ptr: *mut u8,
) -> i32 {
    crate::ffi_guard(0, || {
        if n_queries == 0 {
            return 1;
        }
        if out_ptr.is_null() {
            return 0;
        }
        let Some(queries) = (unsafe { pts_slice(queries_ptr, n_queries) }) else {
            return 0;
        };
        let Some(poly) = (unsafe { pts_slice(poly_ptr, n_poly) }) else {
            return 0;
        };
        let out = unsafe { slice::from_raw_parts_mut(out_ptr, n_queries) };
        let Some([min_x, min_y, max_x, max_y]) = points_bounds_slice(poly) else {
            out.fill(0);
            return 1;
        };
        if n_poly < 3 {
            out.fill(0);
            return 1;
        }
        for i in 0..n_queries {
            let qx = queries[2 * i];
            let qy = queries[2 * i + 1];
            if qx < min_x || qx > max_x || qy < min_y || qy > max_y {
                out[i] = 0;
            } else {
                out[i] = u8::from(point_in_polygon_slice(qx, qy, poly));
            }
        }
        1
    })
}

/// Computes the Euclidean distance from `(px, py)` to segment `(ax, ay)-(bx, by)`.
#[no_mangle]
pub extern "C" fn cutline_geom_point_to_segment_distance(
    px: f64,
    py: f64,
    ax: f64,
    ay: f64,
    bx: f64,
    by: f64,
) -> f64 {
    crate::ffi_guard(f64::NAN, || {
        point_to_segment_distance_coords(px, py, ax, ay, bx, by)
    })
}

/// Computes the minimum Euclidean distance from `(px, py)` to a polyline.
/// Returns `NaN` if the polyline is empty or `pts_ptr` is null.
///
/// # Safety
///
/// If `n_pts > 0`, `pts_ptr` must point to at least `2 * n_pts` valid `f64` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_geom_point_to_polyline_distance(
    px: f64,
    py: f64,
    pts_ptr: *const f64,
    n_pts: usize,
    closed: i32,
) -> f64 {
    crate::ffi_guard(f64::NAN, || {
        let Some(pts) = (unsafe { pts_slice(pts_ptr, n_pts) }) else {
            return f64::NAN;
        };
        point_to_polyline_distance_slice(px, py, pts, closed != 0)
    })
}

/// Simplifies a polyline using Douglas-Peucker, writing kept vertex indices into `out_indices`.
/// Returns the number of kept vertices, or `0` on invalid input.
///
/// # Safety
///
/// `pts_ptr` must point to `2 * n_pts` `f64` values and `out_indices` must point to at least
/// `out_cap` writable `u32` elements (`out_cap >= n_pts`).
#[no_mangle]
pub unsafe extern "C" fn cutline_geom_simplify_polyline(
    pts_ptr: *const f64,
    n_pts: usize,
    tolerance: f64,
    closed: i32,
    out_indices: *mut u32,
    out_cap: usize,
) -> usize {
    crate::ffi_guard(0, || {
        if n_pts == 0 || out_indices.is_null() || out_cap < n_pts {
            return 0;
        }
        let Some(pts) = (unsafe { pts_slice(pts_ptr, n_pts) }) else {
            return 0;
        };
        let out = unsafe { slice::from_raw_parts_mut(out_indices, out_cap) };
        simplify_polyline_slice(pts, tolerance, closed != 0, out)
    })
}

/// Computes `[min_x, min_y, max_x, max_y]` for a point sequence into `out_bounds`.
/// Returns `1` on success, `0` on empty or null input.
///
/// # Safety
///
/// `pts_ptr` must point to `2 * n_pts` `f64` values and `out_bounds` must point to 4 writable
/// `f64` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_geom_bounds(
    pts_ptr: *const f64,
    n_pts: usize,
    out_bounds: *mut f64,
) -> i32 {
    crate::ffi_guard(0, || {
        if n_pts == 0 || out_bounds.is_null() {
            return 0;
        }
        let Some(pts) = (unsafe { pts_slice(pts_ptr, n_pts) }) else {
            return 0;
        };
        let Some(bounds) = points_bounds_slice(pts) else {
            return 0;
        };
        let out = unsafe { slice::from_raw_parts_mut(out_bounds, 4) };
        out.copy_from_slice(&bounds);
        1
    })
}

/// Computes `[min_x, min_y, max_x, max_y]` for `n_polys` packed polylines in one call.
/// Returns `1` on success, `0` if any count is zero, the counts do not sum to `n_pts`,
/// or pointers are invalid.
///
/// # Safety
///
/// `counts_ptr` must point to `n_polys` `u32` values, `pts_ptr` must point to `2 * n_pts`
/// `f64` values, and `out_rects` must point to `4 * n_polys` writable `f64` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_geom_batch_bounds(
    pts_ptr: *const f64,
    n_pts: usize,
    counts_ptr: *const u32,
    n_polys: usize,
    out_rects: *mut f64,
) -> i32 {
    crate::ffi_guard(0, || {
        if n_polys == 0 {
            return 1;
        }
        if pts_ptr.is_null() || counts_ptr.is_null() || out_rects.is_null() {
            return 0;
        }
        let counts = unsafe { slice::from_raw_parts(counts_ptr, n_polys) };
        let mut total_pts: usize = 0;
        for &c in counts {
            if c == 0 {
                return 0;
            }
            let Some(next) = total_pts.checked_add(c as usize) else {
                return 0;
            };
            total_pts = next;
        }
        // The counts must describe exactly the points passed in; a sum past
        // `n_pts` would read beyond the caller's buffer.
        if total_pts != n_pts {
            return 0;
        }
        let Some(all_pts) = (unsafe { pts_slice(pts_ptr, total_pts) }) else {
            return 0;
        };
        let out_len = match n_polys.checked_mul(4) {
            Some(v) => v,
            None => return 0,
        };
        let out = unsafe { slice::from_raw_parts_mut(out_rects, out_len) };

        let mut offset = 0;
        for (idx, &count) in counts.iter().enumerate() {
            let len = (count as usize) * 2;
            let poly_pts = &all_pts[offset..offset + len];
            let Some(bounds) = points_bounds_slice(poly_pts) else {
                return 0;
            };
            out[4 * idx..4 * idx + 4].copy_from_slice(&bounds);
            offset += len;
        }
        1
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::ptr;

    #[test]
    fn polyline_length_open_closed_and_degenerate() {
        assert_eq!(polyline_length_slice(&[], false), 0.0);
        assert_eq!(polyline_length_slice(&[1.0, 2.0], true), 0.0);

        let rect = [0.0, 0.0, 3.0, 0.0, 3.0, 4.0, 0.0, 4.0];
        assert!((polyline_length_slice(&rect, false) - 10.0).abs() < 1e-12);
        assert!((polyline_length_slice(&rect, true) - 14.0).abs() < 1e-12);

        // Zero-length repeated vertex in middle.
        let dup = [0.0, 0.0, 3.0, 4.0, 3.0, 4.0, 6.0, 8.0];
        assert!((polyline_length_slice(&dup, false) - 10.0).abs() < 1e-12);
    }

    #[test]
    fn signed_area_handles_winding_and_degenerate() {
        assert_eq!(signed_area_slice(&[]), 0.0);
        assert_eq!(signed_area_slice(&[0.0, 0.0, 1.0, 1.0]), 0.0);

        // Clockwise in y-down (positive area).
        let cw = [0.0, 0.0, 10.0, 0.0, 10.0, 5.0, 0.0, 5.0];
        assert!((signed_area_slice(&cw) - 50.0).abs() < 1e-12);

        // Counter-clockwise in y-down (negative area).
        let ccw = [0.0, 0.0, 0.0, 5.0, 10.0, 5.0, 10.0, 0.0];
        assert!((signed_area_slice(&ccw) + 50.0).abs() < 1e-12);
    }

    #[test]
    fn point_in_polygon_concave_and_batch() {
        // U-shaped polygon.
        let poly = [
            0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 7.0, 10.0, 7.0, 3.0, 3.0, 3.0, 3.0, 10.0, 0.0, 10.0,
        ];
        assert!(point_in_polygon_slice(1.5, 5.0, &poly));
        assert!(!point_in_polygon_slice(5.0, 5.0, &poly));
        assert!(!point_in_polygon_slice(15.0, 5.0, &poly));

        let queries = [1.5, 5.0, 5.0, 5.0, 8.5, 5.0, -2.0, -2.0];
        let mut out = [0_u8; 4];
        let ok = unsafe {
            cutline_geom_points_in_polygon(
                queries.as_ptr(),
                4,
                poly.as_ptr(),
                poly.len() / 2,
                out.as_mut_ptr(),
            )
        };
        assert_eq!(ok, 1);
        assert_eq!(out, [1, 0, 1, 0]);
    }

    #[test]
    fn point_to_segment_and_polyline_distances() {
        assert!((cutline_geom_point_to_segment_distance(5.0, 3.0, 0.0, 0.0, 10.0, 0.0) - 3.0).abs() < 1e-12);
        assert!((cutline_geom_point_to_segment_distance(-3.0, 4.0, 0.0, 0.0, 10.0, 0.0) - 5.0).abs() < 1e-12);
        assert!((cutline_geom_point_to_segment_distance(3.0, 4.0, 0.0, 0.0, 0.0, 0.0) - 5.0).abs() < 1e-12);

        let poly = [0.0, 0.0, 10.0, 0.0, 10.0, 10.0];
        assert!((point_to_polyline_distance_slice(0.0, 5.0, &poly, false) - 5.0).abs() < 1e-12);
        let expected_closed = (5.0_f64).hypot(5.0) * 0.5;
        assert!(
            (point_to_polyline_distance_slice(0.0, 5.0, &poly, true) - expected_closed).abs()
                < 1e-12
        );
    }

    #[test]
    fn simplify_polyline_open_and_closed() {
        // Collinear middle points dropped at tolerance = 0.0.
        let line = [0.0, 0.0, 2.0, 0.0, 5.0, 0.0, 5.0, 3.0, 5.0, 6.0];
        let mut out = vec![0_u32; 5];
        let count = simplify_polyline_slice(&line, 0.0, false, &mut out);
        assert_eq!(&out[..count], &[0, 2, 4]);

        // Bump exceeding tolerance is retained.
        let bumped = [0.0, 0.0, 5.0, 2.0, 10.0, 0.0];
        let mut out_bumped = vec![0_u32; 3];
        assert_eq!(
            simplify_polyline_slice(&bumped, 1.0, false, &mut out_bumped),
            3
        );
        assert_eq!(out_bumped, vec![0, 1, 2]);
        assert_eq!(
            simplify_polyline_slice(&bumped, 2.0, false, &mut out_bumped),
            2
        );
        assert_eq!(&out_bumped[..2], &[0, 2]);

        // Closed square with collinear edge midpoints.
        let square = [
            0.0, 0.0, 5.0, 0.0, 10.0, 0.0, 10.0, 5.0, 10.0, 10.0, 5.0, 10.0, 0.0, 10.0, 0.0, 5.0,
        ];
        let mut out_sq = vec![0_u32; 8];
        let sq_count = simplify_polyline_slice(&square, 0.0, true, &mut out_sq);
        assert_eq!(&out_sq[..sq_count], &[0, 2, 4, 6]);
    }

    #[test]
    fn bounds_and_batch_bounds_and_ffi_guards() {
        let pts = [-2.5, 4.0, 10.0, -1.5, 3.0, 7.25];
        assert_eq!(points_bounds_slice(&pts), Some([-2.5, -1.5, 10.0, 7.25]));
        assert_eq!(points_bounds_slice(&[]), None);

        let batch_pts = [0.0, 0.0, 4.0, 2.0, -1.0, -3.0, 2.0, 5.0, 0.5, 1.0];
        let counts = [2_u32, 3_u32];
        let mut rects = [0.0_f64; 8];
        let ok = unsafe {
            cutline_geom_batch_bounds(batch_pts.as_ptr(), batch_pts.len() / 2, counts.as_ptr(), 2, rects.as_mut_ptr())
        };
        assert_eq!(ok, 1);
        assert_eq!(rects, [0.0, 0.0, 4.0, 2.0, -1.0, -3.0, 2.0, 5.0]);

        unsafe {
            assert_eq!(cutline_geom_polyline_length(ptr::null(), 4, 0), 0.0);
            assert_eq!(cutline_geom_signed_area(ptr::null(), 4), 0.0);
            assert_eq!(cutline_geom_point_in_polygon(0.0, 0.0, ptr::null(), 4), 0);
            assert!(cutline_geom_point_to_polyline_distance(0.0, 0.0, ptr::null(), 1, 0).is_nan());
            assert_eq!(
                cutline_geom_simplify_polyline(ptr::null(), 4, 0.1, 0, ptr::null_mut(), 4),
                0
            );
            assert_eq!(cutline_geom_bounds(ptr::null(), 4, ptr::null_mut()), 0);
            assert_eq!(
                cutline_geom_batch_bounds(ptr::null(), 0, counts.as_ptr(), 2, rects.as_mut_ptr()),
                0
            );
        }
    }
}

#[cfg(test)]
mod hostile_tests {
    use super::*;
    use std::ptr;

    #[test]
    fn null_and_overflowing_counts_return_the_error_value() {
        let pts = [0.0_f64, 0.0, 1.0, 0.0, 1.0, 1.0];
        let mut out4 = [0.0_f64; 4];
        let mut out_u8 = [0_u8; 2];
        let mut idx = [0_u32; 3];
        unsafe {
            assert_eq!(cutline_geom_polyline_length(ptr::null(), 5, 0), 0.0);
            assert_eq!(cutline_geom_point_in_polygon(0.0, 0.0, ptr::null(), 3), 0);
            assert!(cutline_geom_point_to_polyline_distance(0.0, 0.0, ptr::null(), 3, 0).is_nan());
            assert_eq!(
                cutline_geom_points_in_polygon(ptr::null(), 2, pts.as_ptr(), 3, out_u8.as_mut_ptr()),
                0
            );
            assert_eq!(
                cutline_geom_points_in_polygon(pts.as_ptr(), 2, pts.as_ptr(), 3, ptr::null_mut()),
                0
            );
            // 2 * usize::MAX overflows before any slice is built.
            assert_eq!(cutline_geom_bounds(pts.as_ptr(), usize::MAX, out4.as_mut_ptr()), 0);
            assert_eq!(cutline_geom_signed_area(pts.as_ptr(), usize::MAX), 0.0);
            assert_eq!(
                cutline_geom_simplify_polyline(pts.as_ptr(), 3, 0.1, 0, idx.as_mut_ptr(), 2),
                0
            );
        }
    }

    #[test]
    fn batch_bounds_rejects_counts_that_do_not_match_the_points() {
        let pts = [0.0_f64, 0.0, 1.0, 1.0, 2.0, 2.0, 3.0, 3.0];
        let mut rects = [0.0_f64; 8];
        unsafe {
            // Sum 5 against 4 points: would read past the buffer.
            let counts = [2_u32, 3];
            assert_eq!(cutline_geom_batch_bounds(pts.as_ptr(), 4, counts.as_ptr(), 2, rects.as_mut_ptr()), 0);
            let huge = [u32::MAX, u32::MAX];
            assert_eq!(cutline_geom_batch_bounds(pts.as_ptr(), 4, huge.as_ptr(), 2, rects.as_mut_ptr()), 0);
            let zero = [0_u32, 4];
            assert_eq!(cutline_geom_batch_bounds(pts.as_ptr(), 4, zero.as_ptr(), 2, rects.as_mut_ptr()), 0);
            let ok = [1_u32, 3];
            assert_eq!(cutline_geom_batch_bounds(pts.as_ptr(), 4, ok.as_ptr(), 2, rects.as_mut_ptr()), 1);
        }
    }

    #[test]
    fn nan_and_infinite_coordinates_do_not_panic() {
        let nan = f64::NAN;
        let inf = f64::INFINITY;
        let poly = [nan, 0.0, inf, 1.0, -inf, nan, 0.0, 0.0];
        let queries = [nan, nan, 0.5, 0.5, inf, -inf];
        let mut out = [9_u8; 3];
        let mut idx = [0_u32; 4];
        unsafe {
            assert_eq!(cutline_geom_points_in_polygon(queries.as_ptr(), 3, poly.as_ptr(), 4, out.as_mut_ptr()), 1);
            assert!(out.iter().all(|&v| v <= 1));
            assert!(cutline_geom_point_in_polygon(nan, nan, poly.as_ptr(), 4) >= 0);
            let kept = cutline_geom_simplify_polyline(poly.as_ptr(), 4, nan, 1, idx.as_mut_ptr(), 4);
            assert!((2..=4).contains(&kept));
            let kept = cutline_geom_simplify_polyline(poly.as_ptr(), 4, inf, 0, idx.as_mut_ptr(), 4);
            assert!((2..=4).contains(&kept));
            let _ = cutline_geom_point_to_polyline_distance(inf, nan, poly.as_ptr(), 4, 1);
            let _ = cutline_geom_polyline_length(poly.as_ptr(), 4, 1);
        }
    }

    #[test]
    fn point_to_segment_distance_handles_overflowing_length_sq() {
        let d = point_to_segment_distance_coords(0.0, 10.0, -1e200, 0.0, 1e200, 0.0);
        assert!(d.is_finite(), "expected finite distance, got {d}");
        assert!((d - 10.0).abs() < 1e-12);
    }
}
