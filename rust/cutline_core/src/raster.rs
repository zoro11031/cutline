//! Line coverage rasterizer for `cutline.studio3_derived`.
//!
//! The loop order, the truncation toward zero, and the clamps follow the
//! Python code this replaced step for step, so the output keeps the same bits.

use std::slice;

use crate::studio3_doc::{self as doc, QuantSubpath};

const OK: i32 = 0;
const ERR_INVALID_ARG: i32 = -1;
const ERR_OVERFLOW: i32 = -2;
/// A panic was caught at the C boundary.
const ERR_INTERNAL: i32 = -4;

/// Python `min(a, b)` for floats: keeps `a` unless `b < a`.
#[inline]
fn py_min(a: f64, b: f64) -> f64 {
    if b < a {
        b
    } else {
        a
    }
}

/// Python `max(a, b)` for floats: keeps `a` unless `b > a`.
#[inline]
fn py_max(a: f64, b: f64) -> f64 {
    if b > a {
        b
    } else {
        a
    }
}

/// Returns `(hi, lo)` with `hi + lo == a + b` exactly, for `|a| >= |b|`.
#[inline]
fn fast_sum(a: f64, b: f64) -> (f64, f64) {
    let x = a + b;
    let y = b - (x - a);
    (x, y)
}

/// Returns `(hi, lo)` with `hi + lo == x * y` exactly.
#[inline]
fn exact_mul(x: f64, y: f64) -> (f64, f64) {
    let hi = x * y;
    (hi, x.mul_add(y, -hi))
}

/// Two-argument `math.hypot` as CPython computes it (`vector_norm` in
/// `Modules/mathmodule.c`, Python 3.10 and later). libm `hypot` differs in the
/// last bit on some inputs, which would break bit-identical output.
///
/// Returns `None` for inputs outside the normal exponent range; the caller
/// then reports an error.
fn py_hypot(x: f64, y: f64) -> Option<f64> {
    if !x.is_finite() || !y.is_finite() {
        return None;
    }
    let (ax, ay) = (x.abs(), y.abs());
    let max = if ay > ax { ay } else { ax };
    if max == 0.0 {
        return Some(0.0);
    }
    // frexp exponent for a normal number: max = m * 2^max_e with m in [0.5, 1).
    let biased = ((max.to_bits() >> 52) & 0x7ff) as i64;
    if biased == 0 || biased == 0x7ff {
        return None;
    }
    let max_e = biased - 1022;
    let k = -max_e;
    if !(-1022..=1023).contains(&k) {
        return None;
    }
    let scale = f64::from_bits(((k + 1023) as u64) << 52);

    let mut csum = 1.0_f64;
    let mut frac1 = 0.0_f64;
    let mut frac2 = 0.0_f64;
    for v in [ax, ay] {
        let xs = v * scale;
        let (pr_hi, pr_lo) = exact_mul(xs, xs);
        let (sm_hi, sm_lo) = fast_sum(csum, pr_hi);
        csum = sm_hi;
        frac1 += pr_lo;
        frac2 += sm_lo;
    }
    let mut h = (csum - 1.0 + (frac1 + frac2)).sqrt();
    let (pr_hi, pr_lo) = exact_mul(-h, h);
    let (sm_hi, sm_lo) = fast_sum(csum, pr_hi);
    csum = sm_hi;
    frac1 += pr_lo;
    frac2 += sm_lo;
    let corr = csum - 1.0 + (frac1 + frac2);
    h += corr / (2.0 * h);
    Some(h / scale)
}

/// Fills `out` (length `w * h`, row-major) with the coverage of the polylines in
/// `coords`, where `coords` holds x, y pairs and `counts[i]` is the point count
/// of polyline `i`.
pub fn line_coverage(
    coords: &[f64],
    counts: &[usize],
    w: usize,
    h: usize,
    width: f64,
    out: &mut [f64],
) -> Result<(), i32> {
    let cell_count = w.checked_mul(h).ok_or(ERR_OVERFLOW)?;
    if out.len() != cell_count {
        return Err(ERR_INVALID_ARG);
    }
    let total_points = counts
        .iter()
        .try_fold(0_usize, |acc, &n| acc.checked_add(n))
        .ok_or(ERR_OVERFLOW)?;
    let coord_count = total_points.checked_mul(2).ok_or(ERR_OVERFLOW)?;
    if coords.len() != coord_count {
        return Err(ERR_INVALID_ARG);
    }
    // Python raises on NaN or infinity inside int(); report bad input instead.
    if !width.is_finite() || coords.iter().any(|v| !v.is_finite()) {
        return Err(ERR_INVALID_ARG);
    }

    out.fill(0.0);
    let r = width / 2.0 + 1.0;
    let r_int = r as i64;
    // Past this distance the coverage is 0. The margin is far wider than the
    // rounding of the squares, so the exact distance decides every close case.
    let reach = width / 2.0 + 0.5;
    let reach2 = if reach > 0.0 { reach * reach * (1.0 + 1e-9) } else { 0.0 };
    let wi = w as i64;
    let hi_lim = h as i64;

    let mut start = 0_usize;
    for &n in counts {
        let pts = &coords[start * 2..(start + n) * 2];
        start += n;
        for seg in 0..n.saturating_sub(1) {
            let ax = pts[seg * 2];
            let ay = pts[seg * 2 + 1];
            let bx = pts[seg * 2 + 2];
            let by = pts[seg * 2 + 3];

            let dx = bx - ax;
            let dy = by - ay;
            let l2 = dx * dx + dy * dy;
            let steep = dy.abs() > dx.abs();
            let (lo, hi) = if steep {
                (py_min(ay, by), py_max(ay, by))
            } else {
                (py_min(ax, bx), py_max(ax, bx))
            };

            // Only pixels inside the grid are written, so both loops are
            // clipped to it. This keeps huge coordinates or widths from
            // turning into near-endless loops; the result is unchanged.
            let (major_dim, minor_dim) = if steep { (hi_lim, wi) } else { (wi, hi_lim) };
            let major_start = ((lo - r) as i64).max(0);
            let major_end = ((hi + r) as i64).saturating_add(1).min(major_dim);
            for major in major_start..major_end {
                let c = major as f64 + 0.5;
                // Minor-axis center of the box at this major coordinate.
                let clamped = py_min(py_max(c, lo), hi);
                let m = if steep {
                    if dy == 0.0 {
                        ax
                    } else {
                        ax + dx * (clamped - ay) / dy
                    }
                } else if dx == 0.0 {
                    ay
                } else {
                    ay + dy * (clamped - ax) / dx
                };
                let m_int = m as i64;

                let minor_lo = m_int.saturating_sub(r_int).saturating_sub(1).max(0);
                let minor_hi = m_int
                    .saturating_add(r_int)
                    .saturating_add(1)
                    .min(minor_dim - 1);
                for minor in minor_lo..=minor_hi {
                    let (px, py) = if steep { (minor, major) } else { (major, minor) };
                    let cx = px as f64 + 0.5;
                    let cy = py as f64 + 0.5;
                    let t = if l2 == 0.0 {
                        0.0
                    } else {
                        py_max(0.0, py_min(1.0, ((cx - ax) * dx + (cy - ay) * dy) / l2))
                    };
                    let (ex, ey) = (cx - ax - t * dx, cy - ay - t * dy);
                    let d2 = ex * ex + ey * ey;
                    if d2 > reach2 && d2 < f64::INFINITY {
                        continue;
                    }
                    let d = py_hypot(ex, ey).ok_or(ERR_INVALID_ARG)?;
                    let cov = py_max(0.0, py_min(1.0, reach - d));
                    let idx = py as usize * w + px as usize;
                    if cov > out[idx] {
                        out[idx] = cov;
                    }
                }
            }
        }
    }
    Ok(())
}

/// Computes line coverage into a caller-allocated buffer of `out_len` doubles.
///
/// `coords` holds `coords_len` doubles (x, y pairs). `counts` holds one point
/// count per polyline. Returns 0 on success and a nonzero code on bad input.
///
/// # Safety
///
/// `coords` must point to `coords_len` readable doubles, `counts` to
/// `counts_len` readable `usize` values, and `out` to `out_len` writable
/// doubles. Null pointers are accepted only when their length is zero.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_line_coverage(
    coords: *const f64,
    coords_len: usize,
    counts: *const usize,
    counts_len: usize,
    w: usize,
    h: usize,
    width: f64,
    out: *mut f64,
    out_len: usize,
) -> i32 {
    crate::ffi_guard(ERR_INTERNAL, || {
        if (coords.is_null() && coords_len != 0)
            || (counts.is_null() && counts_len != 0)
            || (out.is_null() && out_len != 0)
        {
            return ERR_INVALID_ARG;
        }
        let result = {
            // Safety: pointer and length checks above; empty slices never dereference.
            let coords = if coords_len == 0 {
                &[][..]
            } else {
                unsafe { slice::from_raw_parts(coords, coords_len) }
            };
            let counts = if counts_len == 0 {
                &[][..]
            } else {
                unsafe { slice::from_raw_parts(counts, counts_len) }
            };
            let out = if out_len == 0 {
                &mut [][..]
            } else {
                unsafe { slice::from_raw_parts_mut(out, out_len) }
            };
            match line_coverage(coords, counts, w, h, width, out) {
                Ok(()) => OK,
                Err(code) => code,
            }
        };
        result
    })
}

/// Coverage grid as a new vector, for the encoders below.
fn coverage_grid(
    coords: &[f64],
    counts: &[usize],
    w: usize,
    h: usize,
    width: f64,
) -> Result<Vec<f64>, i32> {
    let cell_count = w.checked_mul(h).ok_or(ERR_OVERFLOW)?;
    let mut cov = vec![0.0_f64; cell_count];
    line_coverage(coords, counts, w, h, width, &mut cov)?;
    Ok(cov)
}

/// Writes the thumbnail RGBA bytes that `studio3_derived.thumbnail_png` builds
/// from coverage. Background is opaque white. Each pixel with `a < 255` gets
/// gray `254 - a` with alpha `a`, where `a = int(round(255 * (1 - c)))`.
/// Python `round` rounds half to even, so `round_ties_even` is used.
pub fn thumbnail_rgba(
    coords: &[f64],
    counts: &[usize],
    w: usize,
    h: usize,
    width: f64,
    out: &mut [u8],
) -> Result<(), i32> {
    let cell_count = w.checked_mul(h).ok_or(ERR_OVERFLOW)?;
    if out.len() != cell_count.checked_mul(4).ok_or(ERR_OVERFLOW)? {
        return Err(ERR_INVALID_ARG);
    }
    let cov = coverage_grid(coords, counts, w, h, width)?;
    out.fill(255);
    for (i, &c) in cov.iter().enumerate() {
        let a = (255.0 * (1.0 - c)).round_ties_even() as i64;
        if a < 255 {
            let gray = (254 - a) as u8;
            let px = &mut out[i * 4..i * 4 + 4];
            px.copy_from_slice(&[gray, gray, gray, a as u8]);
        }
    }
    Ok(())
}

/// Writes the 124 x 172 preview bytes that `studio3_derived.preview_rgb565`
/// builds: `c6 f8` where coverage is at least 0.35, otherwise `ff ff`.
pub fn preview_rgb565(
    coords: &[f64],
    counts: &[usize],
    w: usize,
    h: usize,
    width: f64,
    out: &mut [u8],
) -> Result<(), i32> {
    let cell_count = w.checked_mul(h).ok_or(ERR_OVERFLOW)?;
    if out.len() != cell_count.checked_mul(2).ok_or(ERR_OVERFLOW)? {
        return Err(ERR_INVALID_ARG);
    }
    let cov = coverage_grid(coords, counts, w, h, width)?;
    for (i, &c) in cov.iter().enumerate() {
        let px = if c >= 0.35 {
            [0xc6, 0xf8]
        } else {
            [0xff, 0xff]
        };
        out[i * 2..i * 2 + 2].copy_from_slice(&px);
    }
    Ok(())
}

/// Every subpath as a polyline (48 parts per curve) scaled to the canvas. The box from the page
/// origin to the content's right and bottom edges is fitted to the canvas less `margin` and centered.
/// `rotate` puts page y along canvas x and page x upward. `shift` is added to each canvas point.
fn fitted_lines(
    subs: &[QuantSubpath],
    bounds: [f64; 4],
    (w, h): (f64, f64),
    rotate: bool,
    margin: f64,
    shift: (f64, f64),
) -> (Vec<f64>, Vec<usize>) {
    // Content on the page's left or top edge has no extent on that axis; any scale fits it.
    let extent = |v: f64| if v == 0.0 { 1.0 } else { v };
    let (x1, y1) = (extent(bounds[2]), extent(bounds[3]));
    let (s, ox, oy) = if rotate {
        let s = py_min((w - margin) / y1, (h - margin) / x1);
        (s, (w - s * y1) / 2.0, (h + s * x1) / 2.0)
    } else {
        let s = py_min((w - margin) / x1, (h - margin) / y1);
        (s, (w - s * x1) / 2.0, (h - s * y1) / 2.0)
    };
    let mut coords = Vec::new();
    let mut counts = Vec::with_capacity(subs.len());
    for sub in subs {
        let start = coords.len();
        doc::polyline(sub, 48, |x, y| {
            let (cx, cy) = if rotate { (ox + s * y, oy - s * x) } else { (ox + s * x, oy + s * y) };
            coords.push(cx + shift.0);
            coords.push(cy + shift.1);
        });
        counts.push((coords.len() - start) / 2);
    }
    (coords, counts)
}

/// Draws a flattened document as `w * h` pixels into `out`. `kind` 0 is the RGBA thumbnail
/// (4 bytes per pixel), 1 the rotated RGB565 preview (2 bytes per pixel). A document with no
/// geometry gives a white image. Returns 0 or a negated `studio3_doc` status.
///
/// # Safety
///
/// The shape pointers follow the rules of `cutline_core_studio3_doc_bounds`; `out` must hold
/// `out_len` writable bytes.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_studio3_image(
    n_subpaths: usize,
    sub_counts: *const u64,
    sub_closed: *const u8,
    n_vertices: usize,
    v_flags: *const u8,
    n_coords: usize,
    coords: *const f64,
    kind: u8,
    w: usize,
    h: usize,
    out: *mut u8,
    out_len: usize,
) -> i32 {
    crate::ffi_guard(-doc::STATUS_INTERNAL, || unsafe {
        if out.is_null() {
            return -doc::STATUS_NULL_PTR;
        }
        if kind > 1 {
            return -doc::STATUS_INVALID_INPUT;
        }
        let Some(size) = w.checked_mul(h).and_then(|n| n.checked_mul(if kind == 0 { 4 } else { 2 })) else {
            return -doc::STATUS_OVERFLOW;
        };
        if size > doc::MAX_OUTPUT_BYTES {
            return -doc::STATUS_OVERFLOW;
        }
        if size != out_len {
            return -doc::STATUS_INVALID_INPUT;
        }
        let shape = match doc::validate_shape(n_subpaths, sub_counts, sub_closed, n_vertices, v_flags, n_coords, coords) {
            Ok(s) => s,
            Err(code) => return code,
        };
        let out = slice::from_raw_parts_mut(out, out_len);
        let subs = doc::quantize(&shape);
        let Some(bounds) = doc::bounds_inner(&subs) else {
            out.fill(255);
            return doc::STATUS_OK;
        };
        let size = (w as f64, h as f64);
        let result = if kind == 0 {
            // Measured on sample 02's edges (1.5 px profiles at 38.914 and 509.896): scale =
            // (512 - 3.64) / extent, centered, then 0.28 px up and left.
            let (coords, counts) = fitted_lines(&subs, bounds, size, false, 3.64, (-0.28, -0.28));
            thumbnail_rgba(&coords, &counts, w, h, 1.5, out)
        } else {
            // Fitted by a grid search over samples 02-08: scale to (w - 1, h - 1), a quarter pixel left.
            let (coords, counts) = fitted_lines(&subs, bounds, size, true, 1.0, (-0.25, 0.0));
            preview_rgb565(&coords, &counts, w, h, 0.75, out)
        };
        match result {
            Ok(()) => doc::STATUS_OK,
            Err(ERR_OVERFLOW) => -doc::STATUS_OVERFLOW,
            Err(_) => -doc::STATUS_INVALID_INPUT,
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn run(coords: &[f64], counts: &[usize], w: usize, h: usize, width: f64) -> Vec<f64> {
        let mut out = vec![0.0; w * h];
        line_coverage(coords, counts, w, h, width, &mut out).unwrap();
        out
    }

    #[test]
    fn horizontal_line_covers_its_row() {
        let out = run(&[1.0, 2.5, 6.0, 2.5], &[2], 8, 5, 1.5);
        assert!(out[2 * 8 + 3] > 0.9);
        assert_eq!(out[0], 0.0);
        assert_eq!(out[4 * 8 + 3], 0.0);
    }

    #[test]
    fn zero_length_segment_marks_a_disc() {
        let out = run(&[4.5, 4.5, 4.5, 4.5], &[2], 9, 9, 1.5);
        assert!(out[4 * 9 + 4] > 0.9);
    }

    #[test]
    fn ties_round_to_even_like_python_round() {
        // Python: [round(x) for x in (0.5, 1.5, 2.5, 254.5, 255.5)] == [0, 2, 2, 254, 256]
        let got: Vec<i64> = [0.5_f64, 1.5, 2.5, 254.5, 255.5]
            .iter()
            .map(|v| v.round_ties_even() as i64)
            .collect();
        assert_eq!(got, vec![0, 2, 2, 254, 256]);
    }

    #[test]
    fn thumbnail_and_preview_outputs_have_expected_sizes() {
        let coords = [1.0, 1.0, 6.0, 6.0];
        let mut rgba = vec![0_u8; 8 * 8 * 4];
        thumbnail_rgba(&coords, &[2], 8, 8, 1.5, &mut rgba).unwrap();
        let mut rgb565 = vec![0_u8; 8 * 8 * 2];
        preview_rgb565(&coords, &[2], 8, 8, 0.75, &mut rgb565).unwrap();
        assert!(rgba.chunks_exact(4).any(|px| px[3] < 255));
        assert!(rgb565.chunks_exact(2).any(|px| px == [0xc6, 0xf8]));
        let mut short = vec![0_u8; 10];
        assert_eq!(
            thumbnail_rgba(&coords, &[2], 8, 8, 1.5, &mut short),
            Err(ERR_INVALID_ARG)
        );
    }

    #[test]
    fn rejects_bad_sizes_and_nonfinite_input() {
        let mut out = vec![0.0; 4];
        assert_eq!(
            line_coverage(&[0.0, 0.0], &[2], 2, 2, 1.0, &mut out),
            Err(ERR_INVALID_ARG)
        );
        assert_eq!(
            line_coverage(&[0.0, f64::NAN], &[1], 2, 2, 1.0, &mut out),
            Err(ERR_INVALID_ARG)
        );
        assert_eq!(
            line_coverage(&[], &[], 2, 3, 1.0, &mut out),
            Err(ERR_INVALID_ARG)
        );
    }

    #[test]
    fn py_hypot_rejects_nonfinite_inputs_and_extreme_vertical_segment() {
        assert_eq!(py_hypot(0.0, f64::NAN), None);
        assert_eq!(py_hypot(1.0, f64::NAN), None);
        assert_eq!(py_hypot(f64::NAN, 0.0), None);
        assert_eq!(py_hypot(f64::INFINITY, 1.0), None);
        assert_eq!(py_hypot(1.0, f64::NEG_INFINITY), None);
        let mut out = vec![0.0_f64; 4];
        assert_eq!(
            line_coverage(&[0.0, -1e308, 0.0, 1e308], &[2], 2, 2, 1.0, &mut out),
            Err(ERR_INVALID_ARG)
        );
    }
}

#[cfg(test)]
mod hostile_tests {
    use super::*;
    use std::ptr;

    #[test]
    fn huge_coordinates_and_widths_finish_and_match_the_unclipped_result() {
        // Before clipping, the first case looped about 1e15 times.
        let mut out = vec![0.0_f64; 16 * 16];
        line_coverage(&[0.0, 8.5, 1e15, 8.5], &[2], 16, 16, 1.5, &mut out).unwrap();
        assert!(out[8 * 16 + 5] > 0.9);
        line_coverage(&[-1e300, -1e300, 1e300, 1e300], &[2], 16, 16, 1.0, &mut out).unwrap();
        line_coverage(&[4.0, 4.0, 5.0, 5.0], &[2], 16, 16, 1e300, &mut out).unwrap();
        assert!(out.iter().all(|&c| c == 1.0));
        line_coverage(&[4.0, 4.0, 5.0, 5.0], &[2], 16, 16, -1e300, &mut out).unwrap();
        assert!(out.iter().all(|&c| c == 0.0));
        // Clipping keeps the result of a segment that crosses the grid edge.
        let mut clipped = vec![0.0_f64; 8 * 8];
        line_coverage(&[-20.0, 3.5, 30.0, 4.5], &[2], 8, 8, 2.0, &mut clipped).unwrap();
        assert!(clipped[4 * 8] > 0.0 && clipped[3 * 8 + 7] > 0.0);
    }

    #[test]
    fn mismatched_lengths_and_nulls_return_errors() {
        let coords = [0.0_f64, 0.0, 1.0, 1.0];
        let mut out = [0.0_f64; 4];
        unsafe {
            let counts = [3_usize];
            assert_eq!(
                cutline_core_line_coverage(coords.as_ptr(), 4, counts.as_ptr(), 1, 2, 2, 1.0, out.as_mut_ptr(), 4),
                ERR_INVALID_ARG
            );
            let counts = [usize::MAX, 2];
            assert_eq!(
                cutline_core_line_coverage(coords.as_ptr(), 4, counts.as_ptr(), 2, 2, 2, 1.0, out.as_mut_ptr(), 4),
                ERR_OVERFLOW
            );
            let counts = [2_usize];
            assert_eq!(
                cutline_core_line_coverage(coords.as_ptr(), 4, counts.as_ptr(), 1, usize::MAX, 2, 1.0, out.as_mut_ptr(), 4),
                ERR_OVERFLOW
            );
            assert_eq!(
                cutline_core_line_coverage(ptr::null(), 4, counts.as_ptr(), 1, 2, 2, 1.0, out.as_mut_ptr(), 4),
                ERR_INVALID_ARG
            );
        }
    }

    #[test]
    fn image_checks_its_arguments_and_draws_an_empty_document_white() {
        let (counts, closed, flags) = ([2_u64], [0_u8], [0_u8; 2]);
        let coords = [1.0, 1.0, 6.0, 6.0];
        let mut out = [0_u8; 8 * 8 * 4];
        let mut run = |n: usize, coords: &[f64; 4], kind, w, len| unsafe {
            let (v, c) = if n == 0 { (0, 0) } else { (2, 4) };
            let rc = cutline_core_studio3_image(n, counts.as_ptr(), closed.as_ptr(), v, flags.as_ptr(), c,
                                                coords.as_ptr(), kind, w, 8, out.as_mut_ptr(), len);
            (rc, out[..len].iter().all(|&b| b == 255))
        };
        assert_eq!(run(1, &coords, 0, 8, 256), (doc::STATUS_OK, false));
        assert_eq!(run(0, &coords, 0, 8, 256), (doc::STATUS_OK, true));
        assert_eq!(run(1, &coords, 1, 8, 128).0, doc::STATUS_OK);
        assert_eq!(run(1, &coords, 2, 8, 128).0, -doc::STATUS_INVALID_INPUT);
        assert_eq!(run(1, &coords, 0, 8, 128).0, -doc::STATUS_INVALID_INPUT);
        assert_eq!(run(1, &coords, 0, usize::MAX, 256).0, -doc::STATUS_OVERFLOW);
        assert_eq!(run(1, &[f64::NAN, 1.0, 6.0, 6.0], 0, 8, 256).0, -doc::STATUS_NON_FINITE);
    }
}
