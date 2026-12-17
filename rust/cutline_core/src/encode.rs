//! GP-GL path-command byte-stream encoder and dashed perforation splitter.

use std::ptr;
use std::slice;

const CMD_ETX: u8 = 0x03;
const SU_PER_MM: f64 = 20.0;
const MIN_DASH_MM: f64 = 0.05;
const EPS: f64 = 1e-9;
const SNAP_T: f64 = 1.0 - 1e-12;
const ROUND9_SCALE: f64 = 1_000_000_000.0;
const ROUND9_LIMIT: f64 = 9_007_199.0;
/// Most dash and gap boundaries `perforate_path` will visit. Each one may store
/// one output point, so this also bounds the output at about 80 MB. Without it,
/// a coordinate near 1e16 mm makes `done + step == done` and the loop never ends.
pub const MAX_PERFORATION_STEPS: usize = 5_000_000;

pub const ENCODE_OK: i32 = 0;
pub const ENCODE_ERR_NULL: i32 = 1;
pub const ENCODE_ERR_INVALID: i32 = 2;
pub const ENCODE_ERR_OVERFLOW: i32 = 3;
/// The input would need more work or memory than `MAX_PERFORATION_STEPS` allows.
pub const ENCODE_ERR_LIMIT: i32 = 4;
/// A panic was caught at the C boundary.
pub const ENCODE_ERR_INTERNAL: i32 = 5;

/// Convert millimeters to Silhouette units (1/20 mm), matching Python's
/// `int(round(mm * 20.0))` (IEEE-754 round-half-to-even).
#[inline]
fn su(mm: f64) -> Option<i64> {
    let scaled = mm * SU_PER_MM;
    if !scaled.is_finite() {
        return None;
    }
    let rounded = scaled.round_ties_even();
    // Exact range of f64 values that convert to i64 without saturation:
    // [-2^63, 2^63).
    if rounded >= -9_223_372_036_854_775_808.0 && rounded < 9_223_372_036_854_775_808.0 {
        Some(rounded as i64)
    } else {
        None
    }
}

/// Append an ASCII base-10 signed integer directly to `out`.
#[inline]
fn push_i64(out: &mut Vec<u8>, v: i64) {
    if v < 0 {
        out.push(b'-');
    }
    let mut n = v.unsigned_abs();
    let mut tmp = [0u8; 20];
    let mut i = tmp.len();
    loop {
        i -= 1;
        tmp[i] = b'0' + (n % 10) as u8;
        n /= 10;
        if n == 0 {
            break;
        }
    }
    out.extend_from_slice(&tmp[i..]);
}

/// Append one ETX-framed `M<y>,<x>` or `D<y>,<x>` command.
#[inline]
fn push_cmd(out: &mut Vec<u8>, op: u8, x_mm: f64, y_mm: f64) -> Result<(), i32> {
    let y_su = su(y_mm).ok_or(ENCODE_ERR_INVALID)?;
    let x_su = su(x_mm).ok_or(ENCODE_ERR_INVALID)?;
    out.push(op);
    push_i64(out, y_su);
    out.push(b',');
    push_i64(out, x_su);
    out.push(CMD_ETX);
    Ok(())
}

/// Encode scheduled paths into an ETX-framed GP-GL byte stream.
///
/// `points_xy` holds interleaved `(x, y)` coordinates in sheet mm.
/// `path_lengths` holds the vertex count of each path; their sum must equal
/// `points_xy.len() / 2` and every path must have at least one vertex.
pub fn encode_gpgl_paths(
    points_xy: &[f64],
    path_lengths: &[u32],
    origin_x: f64,
    origin_y: f64,
) -> Result<Vec<u8>, i32> {
    if !origin_x.is_finite() || !origin_y.is_finite() {
        return Err(ENCODE_ERR_INVALID);
    }
    if points_xy.len() % 2 != 0 {
        return Err(ENCODE_ERR_INVALID);
    }
    let total_points = points_xy.len() / 2;
    let mut sum_points: usize = 0;
    for &len in path_lengths {
        if len == 0 {
            return Err(ENCODE_ERR_INVALID);
        }
        sum_points = sum_points
            .checked_add(len as usize)
            .ok_or(ENCODE_ERR_OVERFLOW)?;
    }
    if sum_points != total_points {
        return Err(ENCODE_ERR_INVALID);
    }

    let cap = total_points.saturating_mul(14);
    let mut out = Vec::with_capacity(cap);
    let mut pt_idx: usize = 0;

    for &len in path_lengths {
        let count = len as usize;
        let x0 = points_xy[pt_idx * 2] - origin_x;
        let y0 = points_xy[pt_idx * 2 + 1] - origin_y;
        push_cmd(&mut out, b'M', x0, y0)?;
        pt_idx += 1;

        for _ in 1..count {
            let x = points_xy[pt_idx * 2] - origin_x;
            let y = points_xy[pt_idx * 2 + 1] - origin_y;
            push_cmd(&mut out, b'D', x, y)?;
            pt_idx += 1;
        }
    }

    Ok(out)
}

#[inline]
fn round_9(v: f64) -> f64 {
    if !v.is_finite() || v.abs() >= ROUND9_LIMIT {
        return v;
    }
    (v * ROUND9_SCALE).round_ties_even() / ROUND9_SCALE
}

#[inline]
fn dash_length(pts: &[(f64, f64)]) -> f64 {
    let mut total = 0.0_f64;
    for w in pts.windows(2) {
        total += (w[1].0 - w[0].0).hypot(w[1].1 - w[0].1);
    }
    total
}

/// Split one polyline into dashed perforation segments and pack into a
/// little-endian binary buffer:
///
/// - Header (8 bytes): `n_dashes: u32`, `n_out_points: u32`
/// - Payload: `dash_lengths` (`n_dashes` x `u32`), `points_xy` (`n_out_points * 2` x `f64`)
pub fn perforate_path(points_xy: &[f64], closed: bool, lengths: &[f64]) -> Result<Vec<u8>, i32> {
    if lengths.len() < 2 || lengths.len() % 2 != 0 {
        return Err(ENCODE_ERR_INVALID);
    }
    for &v in lengths {
        if !v.is_finite() || v <= 0.0 {
            return Err(ENCODE_ERR_INVALID);
        }
    }
    if points_xy.len() % 2 != 0 {
        return Err(ENCODE_ERR_INVALID);
    }
    let n_pts = points_xy.len() / 2;
    if n_pts < 2 {
        return pack_dashes(&[], &[]);
    }

    let mut pts: Vec<(f64, f64)> = Vec::with_capacity(if closed { n_pts + 1 } else { n_pts });
    for i in 0..n_pts {
        let x = points_xy[i * 2];
        let y = points_xy[i * 2 + 1];
        if !x.is_finite() || !y.is_finite() {
            return Err(ENCODE_ERR_INVALID);
        }
        pts.push((x, y));
    }
    if closed {
        pts.push(pts[0]);
    }

    let mut dash_lengths: Vec<u32> = Vec::new();
    let mut out_points: Vec<f64> = Vec::new();
    let mut index: usize = 0;
    let mut left: f64 = lengths[0];
    let mut current: Vec<(f64, f64)> = vec![pts[0]];

    let finish = |cur: &[(f64, f64)],
                  lens: &mut Vec<u32>,
                  out_pts: &mut Vec<f64>|
     -> Result<(), i32> {
        if cur.len() >= 2 && dash_length(cur) >= MIN_DASH_MM {
            let count = u32::try_from(cur.len()).map_err(|_| ENCODE_ERR_OVERFLOW)?;
            lens.push(count);
            out_pts.reserve(cur.len() * 2);
            for &(x, y) in cur {
                out_pts.push(x);
                out_pts.push(y);
            }
        }
        Ok(())
    };

    let mut steps: usize = 0;
    for w in pts.windows(2) {
        let a = w[0];
        let b = w[1];
        let seg = (b.0 - a.0).hypot(b.1 - a.1);
        if !seg.is_finite() {
            return Err(ENCODE_ERR_INVALID);
        }
        let mut done = 0.0_f64;
        while seg - done > EPS {
            let step = left.min(seg - done);
            steps += 1;
            if steps > MAX_PERFORATION_STEPS {
                return Err(ENCODE_ERR_LIMIT);
            }
            done += step;
            left -= step;
            let t = done / seg;
            let p = if t >= SNAP_T {
                b
            } else {
                (
                    round_9(a.0 + (b.0 - a.0) * t),
                    round_9(a.1 + (b.1 - a.1) * t),
                )
            };
            if index % 2 == 0 {
                current.push(p);
            }
            if left <= EPS {
                if index % 2 == 0 {
                    finish(&current, &mut dash_lengths, &mut out_points)?;
                    current.clear();
                } else {
                    current.clear();
                    current.push(p);
                }
                index = (index + 1) % lengths.len();
                left = lengths[index];
            }
        }
    }
    if index % 2 == 0 {
        finish(&current, &mut dash_lengths, &mut out_points)?;
    }

    pack_dashes(&dash_lengths, &out_points)
}

fn pack_dashes(dash_lengths: &[u32], out_points: &[f64]) -> Result<Vec<u8>, i32> {
    let n_dashes = u32::try_from(dash_lengths.len()).map_err(|_| ENCODE_ERR_OVERFLOW)?;
    let n_points = u32::try_from(out_points.len() / 2).map_err(|_| ENCODE_ERR_OVERFLOW)?;

    let total_bytes = 8usize
        .checked_add(dash_lengths.len().checked_mul(4).ok_or(ENCODE_ERR_OVERFLOW)?)
        .and_then(|n| n.checked_add(out_points.len().checked_mul(8)?))
        .ok_or(ENCODE_ERR_OVERFLOW)?;

    let mut buf = Vec::with_capacity(total_bytes);
    buf.extend_from_slice(&n_dashes.to_le_bytes());
    buf.extend_from_slice(&n_points.to_le_bytes());
    for &len in dash_lengths {
        buf.extend_from_slice(&len.to_le_bytes());
    }
    for &v in out_points {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    Ok(buf)
}

unsafe fn write_output_buffer(
    buf: Vec<u8>,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) {
    if buf.is_empty() {
        *out_ptr = ptr::null_mut();
        *out_len = 0;
        return;
    }
    let boxed: Box<[u8]> = buf.into_boxed_slice();
    let len = boxed.len();
    let raw = Box::into_raw(boxed) as *mut u8;
    *out_ptr = raw;
    *out_len = len;
}

/// C-ABI entry point: encode scheduled paths into an ETX-framed GP-GL stream.
///
/// On success (`ENCODE_OK == 0`), writes an allocated buffer pointer and byte
/// length into `*out_ptr` and `*out_len`. The caller must release that buffer
/// once via `cutline_core_free_buffer(*out_ptr, *out_len)`.
///
/// # Safety
///
/// - `out_ptr` and `out_len` must be valid, non-null, writable pointers.
/// - If `n_points > 0`, `points_xy` must point to `n_points * 2` readable `f64`s.
/// - If `n_paths > 0`, `path_lengths` must point to `n_paths` readable `u32`s.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_encode_gpgl_paths(
    points_xy: *const f64,
    n_points: usize,
    path_lengths: *const u32,
    n_paths: usize,
    origin_x: f64,
    origin_y: f64,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(ENCODE_ERR_INTERNAL, || {
        if out_ptr.is_null() || out_len.is_null() {
            return ENCODE_ERR_NULL;
        }
        *out_ptr = ptr::null_mut();
        *out_len = 0;

        if (n_points > 0 && points_xy.is_null()) || (n_paths > 0 && path_lengths.is_null()) {
            return ENCODE_ERR_NULL;
        }

        let n_coords = match n_points.checked_mul(2) {
            Some(n) => n,
            None => return ENCODE_ERR_OVERFLOW,
        };

        let result = {
            let pts = if n_coords == 0 {
                &[][..]
            } else {
                // Safety: caller guarantees `points_xy` is valid for `n_coords` f64s.
                unsafe { slice::from_raw_parts(points_xy, n_coords) }
            };
            let lens = if n_paths == 0 {
                &[][..]
            } else {
                // Safety: caller guarantees `path_lengths` is valid for `n_paths` u32s.
                unsafe { slice::from_raw_parts(path_lengths, n_paths) }
            };
            encode_gpgl_paths(pts, lens, origin_x, origin_y)
        };

        match result {
            Ok(buf) => {
                write_output_buffer(buf, out_ptr, out_len);
                ENCODE_OK
            }
            Err(code) => code,
        }
    })
}

/// C-ABI entry point: split one polyline into dashed perforation segments.
///
/// On success (`ENCODE_OK == 0`), writes an allocated buffer pointer and byte
/// length into `*out_ptr` and `*out_len`. The caller must release that buffer
/// once via `cutline_core_free_buffer(*out_ptr, *out_len)`.
///
/// # Safety
///
/// - `out_ptr` and `out_len` must be valid, non-null, writable pointers.
/// - If `n_points > 0`, `points_xy` must point to `n_points * 2` readable `f64`s.
/// - If `n_lengths > 0`, `lengths` must point to `n_lengths` readable `f64`s.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_perforate_path(
    points_xy: *const f64,
    n_points: usize,
    closed: u8,
    lengths: *const f64,
    n_lengths: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(ENCODE_ERR_INTERNAL, || {
        if out_ptr.is_null() || out_len.is_null() {
            return ENCODE_ERR_NULL;
        }
        *out_ptr = ptr::null_mut();
        *out_len = 0;

        if (n_points > 0 && points_xy.is_null()) || (n_lengths > 0 && lengths.is_null()) {
            return ENCODE_ERR_NULL;
        }

        let n_coords = match n_points.checked_mul(2) {
            Some(n) => n,
            None => return ENCODE_ERR_OVERFLOW,
        };

        let result = {
            let pts = if n_coords == 0 {
                &[][..]
            } else {
                // Safety: caller guarantees `points_xy` is valid for `n_coords` f64s.
                unsafe { slice::from_raw_parts(points_xy, n_coords) }
            };
            let pat = if n_lengths == 0 {
                &[][..]
            } else {
                // Safety: caller guarantees `lengths` is valid for `n_lengths` f64s.
                unsafe { slice::from_raw_parts(lengths, n_lengths) }
            };
            perforate_path(pts, closed != 0, pat)
        };

        match result {
            Ok(buf) => {
                write_output_buffer(buf, out_ptr, out_len);
                ENCODE_OK
            }
            Err(code) => code,
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cutline_core_free_buffer;

    #[test]
    fn su_uses_round_half_to_even() {
        // 0.025 * 20 = 0.5 -> 0 (even)
        assert_eq!(su(0.025), Some(0));
        // 0.075 * 20 = 1.5 -> 2 (even)
        assert_eq!(su(0.075), Some(2));
        // 0.125 * 20 = 2.5 -> 2 (even)
        assert_eq!(su(0.125), Some(2));
        // 0.175 * 20 = 3.5 -> 4 (even)
        assert_eq!(su(0.175), Some(4));
        // Negative ties
        assert_eq!(su(-0.025), Some(0));
        assert_eq!(su(-0.075), Some(-2));
        assert_eq!(su(-0.125), Some(-2));
        assert_eq!(su(-0.0), Some(0));
        // Non-finite
        assert_eq!(su(f64::NAN), None);
        assert_eq!(su(f64::INFINITY), None);
    }

    #[test]
    fn push_i64_formats_extremes() {
        for v in [0_i64, 1, -1, 42, -12345, i64::MAX, i64::MIN] {
            let mut out = Vec::new();
            push_i64(&mut out, v);
            assert_eq!(String::from_utf8(out).unwrap(), v.to_string());
        }
    }

    #[test]
    fn encode_gpgl_paths_shifts_swaps_and_frames() {
        // Two paths: [(10, 10), (20, 10)] and [(10, 20), (15, 25), (10, 20)]
        // Origin (10, 10) -> first path becomes (0, 0) -> (10, 0) -> wire (y, x): M0,0 D0,200
        let pts = [10.0, 10.0, 20.0, 10.0, 10.0, 20.0, 15.0, 25.0, 10.0, 20.0];
        let lens = [2_u32, 3];
        let bytes = encode_gpgl_paths(&pts, &lens, 10.0, 10.0).unwrap();
        assert_eq!(
            bytes,
            b"M0,0\x03D0,200\x03M200,0\x03D300,100\x03D200,0\x03"
        );
    }

    #[test]
    fn encode_gpgl_paths_rejects_bad_inputs() {
        assert_eq!(
            encode_gpgl_paths(&[], &[1], 0.0, 0.0),
            Err(ENCODE_ERR_INVALID)
        );
        assert_eq!(
            encode_gpgl_paths(&[1.0, 2.0], &[0], 0.0, 0.0),
            Err(ENCODE_ERR_INVALID)
        );
        assert_eq!(
            encode_gpgl_paths(&[f64::NAN, 0.0], &[1], 0.0, 0.0),
            Err(ENCODE_ERR_INVALID)
        );
        assert_eq!(
            encode_gpgl_paths(&[0.0, 0.0], &[1], f64::INFINITY, 0.0),
            Err(ENCODE_ERR_INVALID)
        );
    }

    #[test]
    fn encode_gpgl_c_abi_roundtrip_and_null_guards() {
        let pts = [10.0, 15.0, 20.0, 25.0];
        let lens = [2_u32];
        let mut out_ptr: *mut u8 = ptr::null_mut();
        let mut out_len: usize = 0;

        let rc = unsafe {
            cutline_core_encode_gpgl_paths(
                pts.as_ptr(),
                2,
                lens.as_ptr(),
                1,
                0.0,
                0.0,
                &mut out_ptr,
                &mut out_len,
            )
        };
        assert_eq!(rc, ENCODE_OK);
        assert!(!out_ptr.is_null());
        let encoded = unsafe { slice::from_raw_parts(out_ptr, out_len) }.to_vec();
        unsafe { cutline_core_free_buffer(out_ptr, out_len) };
        assert_eq!(encoded, b"M300,200\x03D500,400\x03");

        // Null output pointers
        let rc_null = unsafe {
            cutline_core_encode_gpgl_paths(
                pts.as_ptr(),
                2,
                lens.as_ptr(),
                1,
                0.0,
                0.0,
                ptr::null_mut(),
                &mut out_len,
            )
        };
        assert_eq!(rc_null, ENCODE_ERR_NULL);

        // Empty input succeeds with empty buffer
        let rc_empty = unsafe {
            cutline_core_encode_gpgl_paths(
                ptr::null(),
                0,
                ptr::null(),
                0,
                0.0,
                0.0,
                &mut out_ptr,
                &mut out_len,
            )
        };
        assert_eq!(rc_empty, ENCODE_OK);
        assert!(out_ptr.is_null());
        assert_eq!(out_len, 0);
    }

    fn unpack_dashes(buf: &[u8]) -> Vec<Vec<(f64, f64)>> {
        assert!(buf.len() >= 8);
        let n_dashes = u32::from_le_bytes(buf[0..4].try_into().unwrap()) as usize;
        let n_points = u32::from_le_bytes(buf[4..8].try_into().unwrap()) as usize;
        let mut offset = 8;
        let mut lens = Vec::with_capacity(n_dashes);
        for _ in 0..n_dashes {
            lens.push(u32::from_le_bytes(buf[offset..offset + 4].try_into().unwrap()) as usize);
            offset += 4;
        }
        let mut pts = Vec::with_capacity(n_points);
        for _ in 0..n_points {
            let x = f64::from_le_bytes(buf[offset..offset + 8].try_into().unwrap());
            let y = f64::from_le_bytes(buf[offset + 8..offset + 16].try_into().unwrap());
            pts.push((x, y));
            offset += 16;
        }
        assert_eq!(offset, buf.len());
        let mut out = Vec::with_capacity(n_dashes);
        let mut idx = 0;
        for len in lens {
            out.push(pts[idx..idx + len].to_vec());
            idx += len;
        }
        out
    }

    #[test]
    fn perforate_square_and_corner_turn() {
        let sq = [0.0, 0.0, 30.0, 0.0, 30.0, 30.0, 0.0, 30.0];
        let buf = perforate_path(&sq, true, &[2.5, 2.5]).unwrap();
        let dashes = unpack_dashes(&buf);
        assert_eq!(dashes.len(), 24);
        assert_eq!(dashes[0], vec![(0.0, 0.0), (2.5, 0.0)]);
        assert_eq!(dashes[1][0], (5.0, 0.0));

        // 31 mm square has a 3-point corner-turning dash at (31, 0)
        let sq31 = [0.0, 0.0, 31.0, 0.0, 31.0, 31.0, 0.0, 31.0];
        let buf31 = perforate_path(&sq31, true, &[2.5, 2.5]).unwrap();
        let dashes31 = unpack_dashes(&buf31);
        let turning: Vec<_> = dashes31
            .iter()
            .filter(|d| d.contains(&(31.0, 0.0)))
            .collect();
        assert_eq!(turning.len(), 1);
        assert_eq!(turning[0].len(), 3);
        assert!((dash_length(turning[0]) - 2.5).abs() < 1e-9);
    }

    #[test]
    fn perforate_dash_dot_and_short_tail_and_c_abi() {
        let line = [0.0, 0.0, 19.0, 0.0];
        let buf = perforate_path(&line, false, &[5.0, 1.5, 1.5, 1.5]).unwrap();
        let dashes = unpack_dashes(&buf);
        assert_eq!(dashes.len(), 4);
        assert_eq!(dashes[1][0], (6.5, 0.0));
        assert_eq!(dashes[2][0], (9.5, 0.0));

        // Short tail below MIN_DASH_MM is dropped
        let short_tail = [0.0, 0.0, 5.0 + MIN_DASH_MM / 2.0, 0.0];
        let mut out_ptr: *mut u8 = ptr::null_mut();
        let mut out_len: usize = 0;
        let pat = [2.5, 2.5];
        let rc = unsafe {
            cutline_core_perforate_path(
                short_tail.as_ptr(),
                2,
                0,
                pat.as_ptr(),
                2,
                &mut out_ptr,
                &mut out_len,
            )
        };
        assert_eq!(rc, ENCODE_OK);
        let packed = unsafe { slice::from_raw_parts(out_ptr, out_len) }.to_vec();
        unsafe { cutline_core_free_buffer(out_ptr, out_len) };
        let dashes_tail = unpack_dashes(&packed);
        assert_eq!(dashes_tail.len(), 1);

        // Invalid pattern rejected
        assert_eq!(perforate_path(&line, false, &[2.5]), Err(ENCODE_ERR_INVALID));
        assert_eq!(
            perforate_path(&line, false, &[0.0, 2.5]),
            Err(ENCODE_ERR_INVALID)
        );
    }
}

#[cfg(test)]
mod hostile_tests {
    use super::*;
    use crate::cutline_core_free_buffer;
    use std::ptr;

    unsafe fn perforate(pts: &[f64], lengths: &[f64]) -> i32 {
        let mut out: *mut u8 = ptr::null_mut();
        let mut len = 0usize;
        let rc = cutline_core_perforate_path(
            pts.as_ptr(), pts.len() / 2, 0, lengths.as_ptr(), lengths.len(), &mut out, &mut len,
        );
        if rc == ENCODE_OK {
            cutline_core_free_buffer(out, len);
        } else {
            assert!(out.is_null());
        }
        rc
    }

    #[test]
    fn perforation_that_would_never_finish_returns_limit() {
        unsafe {
            // At 1e17 mm one more 1 mm step no longer changes `done`.
            assert_eq!(perforate(&[0.0, 0.0, 1e17, 0.0], &[1.0, 1.0]), ENCODE_ERR_LIMIT);
            // Dashes far finer than the path.
            assert_eq!(perforate(&[0.0, 0.0, 10.0, 0.0], &[1e-300, 1e-300]), ENCODE_ERR_LIMIT);
            // A segment whose length overflows to infinity.
            assert_eq!(perforate(&[-1e308, 0.0, 1e308, 0.0], &[1.0, 1.0]), ENCODE_ERR_INVALID);
            assert_eq!(perforate(&[0.0, 0.0, f64::NAN, 0.0], &[1.0, 1.0]), ENCODE_ERR_INVALID);
            assert_eq!(perforate(&[0.0, 0.0, 10.0, 0.0], &[1.0, f64::INFINITY]), ENCODE_ERR_INVALID);
            assert_eq!(perforate(&[0.0, 0.0, 10.0, 0.0], &[1.0]), ENCODE_ERR_INVALID);
            assert_eq!(perforate(&[0.0, 0.0, 100.0, 0.0], &[1.0, 1.0]), ENCODE_OK);
        }
    }

    #[test]
    fn encoder_rejects_null_overflow_and_mismatched_counts() {
        let pts = [0.0_f64, 0.0, 1.0, 1.0];
        let mut out: *mut u8 = ptr::null_mut();
        let mut len = 0usize;
        unsafe {
            let lens = [2_u32, 5];
            assert_eq!(
                cutline_core_encode_gpgl_paths(pts.as_ptr(), 2, lens.as_ptr(), 2, 0.0, 0.0, &mut out, &mut len),
                ENCODE_ERR_INVALID
            );
            let lens = [u32::MAX, u32::MAX];
            assert_eq!(
                cutline_core_encode_gpgl_paths(pts.as_ptr(), 2, lens.as_ptr(), 2, 0.0, 0.0, &mut out, &mut len),
                ENCODE_ERR_INVALID
            );
            assert_eq!(
                cutline_core_encode_gpgl_paths(pts.as_ptr(), usize::MAX, lens.as_ptr(), 0, 0.0, 0.0, &mut out, &mut len),
                ENCODE_ERR_OVERFLOW
            );
            assert_eq!(
                cutline_core_encode_gpgl_paths(ptr::null(), 2, lens.as_ptr(), 1, 0.0, 0.0, &mut out, &mut len),
                ENCODE_ERR_NULL
            );
            let lens = [2_u32];
            assert_eq!(
                cutline_core_encode_gpgl_paths(pts.as_ptr(), 2, lens.as_ptr(), 1, f64::NAN, 0.0, &mut out, &mut len),
                ENCODE_ERR_INVALID
            );
            let huge = [0.0_f64, 0.0, 1e300, 1.0];
            assert_eq!(
                cutline_core_encode_gpgl_paths(huge.as_ptr(), 2, lens.as_ptr(), 1, 0.0, 0.0, &mut out, &mut len),
                ENCODE_ERR_INVALID
            );
            assert!(out.is_null());
        }
    }
}
