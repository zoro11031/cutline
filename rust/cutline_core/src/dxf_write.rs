//! DXF polyline output for templates.
//!
//! Numbers are written as `template.svg_number` writes them in Python.

use std::fmt::Write;
use std::ptr;
use std::slice;

pub const OK: i32 = 0;
pub const ERR_NULL_PTR: i32 = 1;
pub const ERR_INVALID: i32 = 2;
pub const ERR_OVERFLOW: i32 = 3;
pub const ERR_INTERNAL: i32 = 4;

/// Largest text this module writes.
const MAX_BYTES: usize = 1 << 31;

/// Appends `v` with four decimals, ties to even, without trailing zeros.
/// Non-finite values are written as `inf`, `-inf` and `nan`.
fn push_number(out: &mut String, v: f64) {
    if v.is_nan() {
        out.push_str("nan");
        return;
    }
    if v.is_infinite() {
        out.push_str(if v > 0.0 { "inf" } else { "-inf" });
        return;
    }
    // Exact ties are the odd multiples of 1/32. Round them here so that the result does not
    // depend on the Rust version.
    let scaled = v.abs() * 32.0;
    if scaled < 9_007_199_254_740_992.0 && scaled % 2.0 == 1.0 {
        let doubled = scaled as u128 * 625;
        let mut units = doubled / 2;
        units += units & 1;
        let sign = if v < 0.0 { "-" } else { "" };
        let _ = write!(out, "{sign}{}.{:04}", units / 10_000, units % 10_000);
    } else {
        let _ = write!(out, "{v:.4}");
    }
    let trimmed = out.trim_end_matches('0').len();
    out.truncate(trimmed);
    if out.ends_with('.') {
        out.pop();
    }
}

/// Closed or open POLYLINE entities on the CUT layer, with y measured up from `height`.
fn polylines(points: &[f64], counts: &[u32], closed: &[u8], height: f64) -> Option<String> {
    let mut out = String::new();
    let mut rest = points;
    for (&count, &is_closed) in counts.iter().zip(closed) {
        let (path, tail) = rest.split_at(2 * count as usize);
        rest = tail;
        out.push_str("  0\nPOLYLINE\n  8\nCUT\n 66\n1\n 70\n");
        out.push(if is_closed != 0 { '1' } else { '0' });
        out.push_str("\n 10\n0.0\n 20\n0.0\n 30\n0.0\n");
        for p in path.chunks_exact(2) {
            out.push_str("  0\nVERTEX\n  8\nCUT\n 10\n");
            push_number(&mut out, p[0]);
            out.push_str("\n 20\n");
            push_number(&mut out, height - p[1]);
            out.push_str("\n 30\n0.0\n");
            if out.len() > MAX_BYTES {
                return None;
            }
        }
        out.push_str("  0\nSEQEND\n  8\nCUT\n");
        if out.len() > MAX_BYTES {
            return None;
        }
    }
    Some(out)
}

/// The DXF entities for a set of cut paths. On success `out_ptr` holds `out_len` bytes of
/// ASCII, to be freed with `cutline_core_free_buffer`. Non-finite coordinates are allowed
/// and written as Python writes them.
///
/// # Safety
///
/// `points` holds `2 * n_points` f64, `counts` holds `n_paths` u32 that sum to `n_points`,
/// `closed` holds `n_paths` bytes, and `out_ptr` and `out_len` are writable.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn cutline_core_dxf_polylines(
    points: *const f64,
    n_points: usize,
    counts: *const u32,
    closed: *const u8,
    n_paths: usize,
    height: f64,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(ERR_INTERNAL, || unsafe {
        if out_ptr.is_null() || out_len.is_null() {
            return ERR_NULL_PTR;
        }
        *out_ptr = ptr::null_mut();
        *out_len = 0;
        if (points.is_null() && n_points > 0) || ((counts.is_null() || closed.is_null()) && n_paths > 0) {
            return ERR_NULL_PTR;
        }
        if n_points > isize::MAX as usize / 16 || n_paths > isize::MAX as usize / 4 {
            return ERR_OVERFLOW;
        }
        let points = if n_points == 0 { &[] } else { slice::from_raw_parts(points, 2 * n_points) };
        let (counts, closed) = if n_paths == 0 {
            (&[][..], &[][..])
        } else {
            (slice::from_raw_parts(counts, n_paths), slice::from_raw_parts(closed, n_paths))
        };
        let total = counts.iter().try_fold(0usize, |sum, &c| sum.checked_add(c as usize));
        if total != Some(n_points) {
            return ERR_INVALID;
        }
        let Some(text) = polylines(points, counts, closed, height) else {
            return ERR_OVERFLOW;
        };
        let bytes = text.into_bytes().into_boxed_slice();
        *out_len = bytes.len();
        *out_ptr = Box::into_raw(bytes) as *mut u8;
        OK
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn number(v: f64) -> String {
        let mut out = String::from("10\n");
        push_number(&mut out, v);
        out.split_off(3)
    }

    #[test]
    fn numbers_match_python() {
        // Expected values are Python's svg_number.
        for (v, text) in [
            (0.0, "0"),
            (-0.0, "-0"),
            (-0.00001, "-0"),
            (10.0, "10"),
            (100.5, "100.5"),
            (0.03125, "0.0312"),
            (0.09375, "0.0938"),
            (-2.15625, "-2.1562"),
            (f64::INFINITY, "inf"),
            (f64::NEG_INFINITY, "-inf"),
            (-f64::NAN, "nan"),
        ] {
            assert_eq!(number(v), text, "{v}");
        }
    }

    #[test]
    fn refuses_bad_input() {
        let points = [0.0_f64; 4];
        let counts = [3_u32];
        let closed = [1_u8];
        let mut p = ptr::null_mut();
        let mut len = 0usize;
        unsafe {
            assert_eq!(
                cutline_core_dxf_polylines(points.as_ptr(), 2, counts.as_ptr(), closed.as_ptr(), 1, 1.0, &mut p, &mut len),
                ERR_INVALID
            );
            assert_eq!(
                cutline_core_dxf_polylines(ptr::null(), 2, counts.as_ptr(), closed.as_ptr(), 1, 1.0, &mut p, &mut len),
                ERR_NULL_PTR
            );
        }
        assert!(p.is_null());
    }
}
