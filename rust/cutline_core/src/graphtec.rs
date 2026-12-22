//! Single-pass GP-GL stream parser/decoder for Cutline verification.

use std::ptr;
use std::slice;

const CMD_ETX: u8 = 0x03;
const CMD_ESC: u8 = 0x1b;
const SU_PER_MM: f64 = 20.0;

pub const DECODE_OK: i32 = 0;
pub const DECODE_ERR_NULL: i32 = 1;
pub const DECODE_ERR_PARSE: i32 = 2;
pub const DECODE_ERR_OVERFLOW: i32 = 3;
/// A panic was caught at the C boundary.
pub const DECODE_ERR_INTERNAL: i32 = 4;

const FLAG_PREAMBLE_PRESENT: u32 = 1 << 0;
const FLAG_HAS_DEPTH: u32 = 1 << 1;
const FLAG_HAS_BLADE_DIAMETER: u32 = 1 << 2;
const FLAG_HAS_MARK_TYPE: u32 = 1 << 3;
const FLAG_HAS_SCAN_COMMAND: u32 = 1 << 4;

const SCAN_NONE: u32 = 0;
const SCAN_TB123: u32 = 1;
const SCAN_TB124: u32 = 2;
const SCAN_TB23: u32 = 3;

/// Decoded GP-GL stream fields before binary serialization.
#[derive(Debug, PartialEq)]
pub struct DecodedStream {
    pub body_offset: u32,
    pub forces: Vec<i64>,
    pub speeds: Vec<i64>,
    pub holders: Vec<i64>,
    pub depth: Option<i64>,
    pub blade_diameter_mm: Option<f64>,
    pub acceleration: Vec<i64>,
    pub preamble_present: bool,
    pub mark_type_range: Option<(u32, u32)>,
    pub scan_cmd_code: u32,
    pub scan_args_mm: Vec<f64>,
    /// Flat (x, y) coordinates in mm for every path with at least 2 points.
    pub points: Vec<f64>,
    /// Number of (x, y) points in each emitted path.
    pub path_lengths: Vec<u32>,
}

#[inline]
fn su_to_mm(units: i64) -> f64 {
    (units as f64) / SU_PER_MM
}

#[inline]
fn is_py_ascii_space(b: u8) -> bool {
    matches!(b, b' ' | b'\t' | b'\n' | b'\r' | 0x0b | 0x0c)
}

/// Parse an ASCII base-10 integer matching Python's `int(s)` for ASCII inputs.
/// Returns `None` on empty, malformed, non-ASCII, or `i64`-overflowing input.
pub(crate) fn parse_py_int(raw: &[u8]) -> Option<i64> {
    let mut start = 0;
    let mut end = raw.len();
    while start < end && is_py_ascii_space(raw[start]) {
        start += 1;
    }
    while end > start && is_py_ascii_space(raw[end - 1]) {
        end -= 1;
    }
    let s = &raw[start..end];
    if s.is_empty() {
        return None;
    }

    let (neg, digits) = match s[0] {
        b'-' => (true, &s[1..]),
        b'+' => (false, &s[1..]),
        _ => (false, s),
    };
    if digits.is_empty() {
        return None;
    }

    let limit: u64 = if neg {
        (i64::MAX as u64) + 1
    } else {
        i64::MAX as u64
    };

    let mut acc: u64 = 0;
    for &b in digits {
        if !b.is_ascii_digit() {
            return None;
        }
        let d = (b - b'0') as u64;
        acc = acc.checked_mul(10)?.checked_add(d)?;
        if acc > limit {
            return None;
        }
    }

    if neg {
        if acc == (i64::MAX as u64) + 1 {
            Some(i64::MIN)
        } else {
            Some(-(acc as i64))
        }
    } else {
        Some(acc as i64)
    }
}

/// Parse an exact `y,x` coordinate pair (one comma, two ASCII integers).
#[inline]
fn parse_yx_pair(raw: &[u8]) -> Option<(i64, i64)> {
    let comma = raw.iter().position(|&b| b == b',')?;
    let y_bytes = &raw[..comma];
    let rest = &raw[comma + 1..];
    // Reject extra commas so `y, x = cmd[1:].split(",")` parity holds.
    if rest.contains(&b',') {
        return None;
    }
    let y = parse_py_int(y_bytes)?;
    let x = parse_py_int(rest)?;
    Some((y, x))
}

/// Decode a GP-GL byte stream in a single zero-copy pass over `stream`.
pub fn decode_gpgl(stream: &[u8]) -> Result<DecodedStream, i32> {
    if stream.len() > u32::MAX as usize {
        return Err(DECODE_ERR_OVERFLOW);
    }

    // Strip leading two-byte escape sequences (they carry no ETX).
    let mut body_offset = 0usize;
    while body_offset < stream.len() && stream[body_offset] == CMD_ESC {
        body_offset = body_offset.saturating_add(2).min(stream.len());
    }

    let mut forces: Vec<i64> = Vec::new();
    let mut speeds: Vec<i64> = Vec::new();
    let mut holders: Vec<i64> = Vec::new();
    let mut depth: Option<i64> = None;
    let mut blade_diameter_mm: Option<f64> = None;
    let mut acceleration: Vec<i64> = Vec::new();
    let mut preamble_present = false;
    let mut mark_type_range: Option<(u32, u32)> = None;
    let mut scan_cmd_code = SCAN_NONE;
    let mut scan_args_mm: Vec<f64> = Vec::new();

    // Estimate point capacity from remaining bytes (~10 bytes per M/D command).
    let approx_points = (stream.len() - body_offset) / 10;
    let mut points: Vec<f64> = Vec::with_capacity(approx_points.saturating_mul(2));
    let mut path_lengths: Vec<u32> = Vec::new();
    let mut current_start_pts: usize = 0;

    let mut cursor = body_offset;
    while cursor < stream.len() {
        let start = cursor;
        let end = match stream[cursor..].iter().position(|&b| b == CMD_ETX) {
            Some(rel) => {
                cursor = start + rel + 1;
                start + rel
            }
            None => {
                cursor = stream.len();
                stream.len()
            }
        };
        if start == end {
            continue;
        }
        let raw = &stream[start..end];

        match raw[0] {
            b'D' => {
                let (y, x) = parse_yx_pair(&raw[1..]).ok_or(DECODE_ERR_PARSE)?;
                points.push(su_to_mm(x));
                points.push(su_to_mm(y));
            }
            b'M' => {
                let cur_len = (points.len() / 2) - current_start_pts;
                if cur_len > 1 {
                    let len_u32 = u32::try_from(cur_len).map_err(|_| DECODE_ERR_OVERFLOW)?;
                    path_lengths.push(len_u32);
                } else if cur_len == 1 {
                    points.truncate(current_start_pts * 2);
                }
                current_start_pts = points.len() / 2;
                let (y, x) = parse_yx_pair(&raw[1..]).ok_or(DECODE_ERR_PARSE)?;
                points.push(su_to_mm(x));
                points.push(su_to_mm(y));
            }
            b'F' => {
                if raw.starts_with(b"FX") {
                    let args = &raw[2..];
                    let mut parts = args.split(|&b| b == b',');
                    let first = parts.next().ok_or(DECODE_ERR_PARSE)?;
                    forces.push(parse_py_int(first).ok_or(DECODE_ERR_PARSE)?);
                    if let Some(second) = parts.next() {
                        holders.push(parse_py_int(second).ok_or(DECODE_ERR_PARSE)?);
                    }
                } else if raw.starts_with(b"FC") {
                    let args = &raw[2..];
                    // FC with one argument is blade diameter; with multiple it is
                    // the per-holder cutter offset tracked separately.
                    if !args.contains(&b',') {
                        let units = parse_py_int(args).ok_or(DECODE_ERR_PARSE)?;
                        blade_diameter_mm = Some(su_to_mm(units));
                    }
                }
            }
            b'!' => {
                let args = &raw[1..];
                let mut parts = args.split(|&b| b == b',');
                let first = parts.next().ok_or(DECODE_ERR_PARSE)?;
                speeds.push(parse_py_int(first).ok_or(DECODE_ERR_PARSE)?);
                if let Some(second) = parts.next() {
                    holders.push(parse_py_int(second).ok_or(DECODE_ERR_PARSE)?);
                }
            }
            b'J' => {
                if raw == b"J1" {
                    holders.push(1);
                } else if raw == b"J2" {
                    holders.push(2);
                }
            }
            b'T' => {
                if raw.starts_with(b"TF") {
                    let args = &raw[2..];
                    let first = match args.iter().position(|&b| b == b',') {
                        Some(idx) => &args[..idx],
                        None => args,
                    };
                    depth = Some(parse_py_int(first).ok_or(DECODE_ERR_PARSE)?);
                } else if raw.starts_with(b"TJ") {
                    acceleration.push(parse_py_int(&raw[2..]).ok_or(DECODE_ERR_PARSE)?);
                } else if raw == b"TB99" {
                    preamble_present = true;
                } else if raw.starts_with(b"TB52,") {
                    mark_type_range = Some(((start + 5) as u32, (end - (start + 5)) as u32));
                } else if raw.starts_with(b"TB123,") {
                    scan_cmd_code = SCAN_TB123;
                    scan_args_mm.clear();
                    for part in raw[6..].split(|&b| b == b',') {
                        let units = parse_py_int(part).ok_or(DECODE_ERR_PARSE)?;
                        scan_args_mm.push(su_to_mm(units));
                    }
                } else if raw.starts_with(b"TB124,") {
                    scan_cmd_code = SCAN_TB124;
                    scan_args_mm.clear();
                    for part in raw[6..].split(|&b| b == b',') {
                        let units = parse_py_int(part).ok_or(DECODE_ERR_PARSE)?;
                        scan_args_mm.push(su_to_mm(units));
                    }
                } else if raw.starts_with(b"TB23,") {
                    scan_cmd_code = SCAN_TB23;
                    scan_args_mm.clear();
                    for part in raw[5..].split(|&b| b == b',') {
                        let units = parse_py_int(part).ok_or(DECODE_ERR_PARSE)?;
                        scan_args_mm.push(su_to_mm(units));
                    }
                }
            }
            _ => {}
        }
    }

    let cur_len = (points.len() / 2) - current_start_pts;
    if cur_len > 1 {
        let len_u32 = u32::try_from(cur_len).map_err(|_| DECODE_ERR_OVERFLOW)?;
        path_lengths.push(len_u32);
    } else if cur_len == 1 {
        points.truncate(current_start_pts * 2);
    }

    Ok(DecodedStream {
        body_offset: body_offset as u32,
        forces,
        speeds,
        holders,
        depth,
        blade_diameter_mm,
        acceleration,
        preamble_present,
        mark_type_range,
        scan_cmd_code,
        scan_args_mm,
        points,
        path_lengths,
    })
}

/// Serialize `DecodedStream` into a compact little-endian buffer for FFI.
///
/// Layout (all little-endian):
/// - Header (64 bytes, `<12Iqd`):
///   0: body_offset (u32)
///   1: flags (u32)
///   2: scan_cmd_code (u32)
///   3: mark_type_start (u32)
///   4: mark_type_len (u32)
///   5: n_forces (u32)
///   6: n_speeds (u32)
///   7: n_holders (u32)
///   8: n_accel (u32)
///   9: n_scan_args (u32)
///  10: n_paths (u32)
///  11: n_points (u32)
///  12: depth (i64)
///  13: blade_diameter_mm (f64)
/// - Payload:
///   forces (`n_forces` x i64)
///   speeds (`n_speeds` x i64)
///   holders (`n_holders` x i64)
///   acceleration (`n_accel` x i64)
///   scan_args_mm (`n_scan_args` x f64)
///   points (`n_points * 2` x f64)
///   path_lengths (`n_paths` x u32)
fn pack_decoded(d: &DecodedStream) -> Result<Vec<u8>, i32> {
    let n_forces = u32::try_from(d.forces.len()).map_err(|_| DECODE_ERR_OVERFLOW)?;
    let n_speeds = u32::try_from(d.speeds.len()).map_err(|_| DECODE_ERR_OVERFLOW)?;
    let n_holders = u32::try_from(d.holders.len()).map_err(|_| DECODE_ERR_OVERFLOW)?;
    let n_accel = u32::try_from(d.acceleration.len()).map_err(|_| DECODE_ERR_OVERFLOW)?;
    let n_scan_args = u32::try_from(d.scan_args_mm.len()).map_err(|_| DECODE_ERR_OVERFLOW)?;
    let n_paths = u32::try_from(d.path_lengths.len()).map_err(|_| DECODE_ERR_OVERFLOW)?;
    let n_points = u32::try_from(d.points.len() / 2).map_err(|_| DECODE_ERR_OVERFLOW)?;

    let mut flags = 0u32;
    if d.preamble_present {
        flags |= FLAG_PREAMBLE_PRESENT;
    }
    let depth_val = match d.depth {
        Some(v) => {
            flags |= FLAG_HAS_DEPTH;
            v
        }
        None => 0,
    };
    let diam_val = match d.blade_diameter_mm {
        Some(v) => {
            flags |= FLAG_HAS_BLADE_DIAMETER;
            v
        }
        None => 0.0,
    };
    let (mark_start, mark_len) = match d.mark_type_range {
        Some((s, l)) => {
            flags |= FLAG_HAS_MARK_TYPE;
            (s, l)
        }
        None => (0, 0),
    };
    if d.scan_cmd_code != SCAN_NONE {
        flags |= FLAG_HAS_SCAN_COMMAND;
    }

    let total_bytes = 64usize
        .checked_add(d.forces.len().checked_mul(8).ok_or(DECODE_ERR_OVERFLOW)?)
        .and_then(|n| n.checked_add(d.speeds.len().checked_mul(8)?))
        .and_then(|n| n.checked_add(d.holders.len().checked_mul(8)?))
        .and_then(|n| n.checked_add(d.acceleration.len().checked_mul(8)?))
        .and_then(|n| n.checked_add(d.scan_args_mm.len().checked_mul(8)?))
        .and_then(|n| n.checked_add(d.points.len().checked_mul(8)?))
        .and_then(|n| n.checked_add(d.path_lengths.len().checked_mul(4)?))
        .ok_or(DECODE_ERR_OVERFLOW)?;

    let mut buf = Vec::with_capacity(total_bytes);
    for word in [
        d.body_offset,
        flags,
        d.scan_cmd_code,
        mark_start,
        mark_len,
        n_forces,
        n_speeds,
        n_holders,
        n_accel,
        n_scan_args,
        n_paths,
        n_points,
    ] {
        buf.extend_from_slice(&word.to_le_bytes());
    }
    buf.extend_from_slice(&depth_val.to_le_bytes());
    buf.extend_from_slice(&diam_val.to_le_bytes());

    for &v in &d.forces {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    for &v in &d.speeds {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    for &v in &d.holders {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    for &v in &d.acceleration {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    for &v in &d.scan_args_mm {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    for &v in &d.points {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    for &v in &d.path_lengths {
        buf.extend_from_slice(&v.to_le_bytes());
    }

    Ok(buf)
}

/// C-ABI entry point: decode a GP-GL byte stream into a packed buffer.
///
/// On success (`DECODE_OK == 0`), writes an allocated buffer pointer and byte
/// length into `*out_ptr` and `*out_len`. The caller must release that buffer
/// once via `cutline_core_free_buffer(*out_ptr, *out_len)`.
///
/// # Safety
///
/// - `out_ptr` and `out_len` must be valid, non-null, writable pointers.
/// - When `stream_len > 0`, `stream_ptr` must be valid for reads of `stream_len` bytes.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_decode_gpgl(
    stream_ptr: *const u8,
    stream_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(DECODE_ERR_INTERNAL, || {
        if out_ptr.is_null() || out_len.is_null() {
            return DECODE_ERR_NULL;
        }
        // Safety: caller guarantees `out_ptr` and `out_len` are writable.
        unsafe {
            *out_ptr = ptr::null_mut();
            *out_len = 0;
        }
        if stream_len > 0 && stream_ptr.is_null() {
            return DECODE_ERR_NULL;
        }
        if stream_len > u32::MAX as usize || stream_len > isize::MAX as usize {
            return DECODE_ERR_OVERFLOW;
        }

        let result = (|| {
            let stream: &[u8] = if stream_len == 0 {
                &[]
            } else {
                // Safety: caller guarantees `stream_ptr` is valid for `stream_len` bytes.
                unsafe { slice::from_raw_parts(stream_ptr, stream_len) }
            };
            let decoded = decode_gpgl(stream)?;
            pack_decoded(&decoded)
        })();

        match result {
            Ok(buf) => {
                let boxed = buf.into_boxed_slice();
                let len = boxed.len();
                let raw = Box::into_raw(boxed) as *mut u8;
                // Safety: caller guarantees `out_ptr` and `out_len` are writable.
                unsafe {
                    *out_ptr = raw;
                    *out_len = len;
                }
                DECODE_OK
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
    fn decodes_settings_registration_and_paths() {
        let stream = concat!(
            "\x1b\x04",
            "TG1\x03FN0\x03TB50,0\x03TB99\x03TB52,2\x03",
            "TB123,3918,5188,118,118\x03",
            "J1\x03FX20,1\x03FX20,1\x03!5,1\x03TF4,1\x03TJ3\x03FC18\x03FC1,2,1\x03",
            "M100,200\x03D100,400\x03D300,400\x03D100,200\x03",
            "M500,0\x03SO0\x03"
        )
        .as_bytes();

        let d = decode_gpgl(stream).expect("valid stream");
        assert_eq!(d.body_offset, 2);
        assert_eq!(d.forces, vec![20, 20]);
        assert_eq!(d.speeds, vec![5]);
        assert_eq!(d.holders, vec![1, 1, 1, 1]);
        assert_eq!(d.depth, Some(4));
        assert_eq!(d.acceleration, vec![3]);
        assert_eq!(d.blade_diameter_mm, Some(0.9));
        assert!(d.preamble_present);
        assert_eq!(d.mark_type_range, Some((27, 1)));
        assert_eq!(&stream[27..28], b"2");
        assert_eq!(d.scan_cmd_code, SCAN_TB123);
        assert_eq!(d.scan_args_mm, vec![195.9, 259.4, 5.9, 5.9]);
        assert_eq!(d.path_lengths, vec![4]);
        // Wire coordinates are (y, x); decoded points are (x, y) in mm.
        assert_eq!(
            d.points,
            vec![10.0, 5.0, 20.0, 5.0, 20.0, 15.0, 10.0, 5.0]
        );
    }

    #[test]
    fn ignores_single_point_moves_and_empty_tokens() {
        let stream = b"\x03\x03M10,20\x03M30,40\x03D50,60\x03M70,80\x03";
        let d = decode_gpgl(stream).expect("valid stream");
        assert_eq!(d.body_offset, 0);
        assert_eq!(d.path_lengths, vec![2]);
        assert_eq!(d.points, vec![2.0, 1.5, 3.0, 2.5]);
    }

    #[test]
    fn handles_negative_coords_and_escape_edge_cases() {
        let stream = b"\x1b\x04\x1b\x05M-20,40\x03D-40,-60\x03";
        let d = decode_gpgl(stream).expect("valid stream");
        assert_eq!(d.body_offset, 4);
        assert_eq!(d.path_lengths, vec![2]);
        assert_eq!(d.points, vec![2.0, -1.0, -3.0, -2.0]);

        let truncated_esc = b"\x1b";
        let d2 = decode_gpgl(truncated_esc).expect("truncated esc");
        assert_eq!(d2.body_offset, 1);
        assert!(d2.points.is_empty());
    }

    #[test]
    fn rejects_malformed_numbers_and_coords() {
        assert_eq!(decode_gpgl(b"FXabc\x03"), Err(DECODE_ERR_PARSE));
        assert_eq!(decode_gpgl(b"M100\x03"), Err(DECODE_ERR_PARSE));
        assert_eq!(decode_gpgl(b"M100,200,300\x03"), Err(DECODE_ERR_PARSE));
        assert_eq!(decode_gpgl(b"D10,bad\x03"), Err(DECODE_ERR_PARSE));
    }

    #[test]
    fn c_abi_roundtrip_and_free() {
        let stream = b"\x1b\x04TB99\x03FX12\x03!4\x03M0,0\x03D20,40\x03";
        let mut out_ptr: *mut u8 = ptr::null_mut();
        let mut out_len: usize = 0;

        let rc = unsafe {
            cutline_core_decode_gpgl(
                stream.as_ptr(),
                stream.len(),
                &mut out_ptr,
                &mut out_len,
            )
        };
        assert_eq!(rc, DECODE_OK);
        assert!(!out_ptr.is_null());
        assert!(out_len >= 64);

        unsafe {
            cutline_core_free_buffer(out_ptr, out_len);
        }

        // Empty stream with null pointer is allowed.
        let rc_empty = unsafe {
            cutline_core_decode_gpgl(ptr::null(), 0, &mut out_ptr, &mut out_len)
        };
        assert_eq!(rc_empty, DECODE_OK);
        assert_eq!(out_len, 64);
        unsafe {
            cutline_core_free_buffer(out_ptr, out_len);
        }
    }
}

#[cfg(test)]
mod hostile_tests {
    use super::*;
    use crate::cutline_core_free_buffer;
    use std::ptr;

    unsafe fn decode(stream: &[u8]) -> i32 {
        let mut out: *mut u8 = ptr::null_mut();
        let mut len = 0usize;
        let rc = cutline_core_decode_gpgl(stream.as_ptr(), stream.len(), &mut out, &mut len);
        if rc == DECODE_OK {
            cutline_core_free_buffer(out, len);
        } else {
            assert!(out.is_null());
        }
        rc
    }

    #[test]
    fn null_pointers_return_null_status() {
        let mut out: *mut u8 = ptr::null_mut();
        let mut len = 0usize;
        unsafe {
            assert_eq!(cutline_core_decode_gpgl(ptr::null(), 4, &mut out, &mut len), DECODE_ERR_NULL);
            assert_eq!(cutline_core_decode_gpgl(b"M0,0".as_ptr(), 4, ptr::null_mut(), &mut len), DECODE_ERR_NULL);
            assert_eq!(cutline_core_decode_gpgl(b"M0,0".as_ptr(), usize::MAX, &mut out, &mut len), DECODE_ERR_OVERFLOW);
            assert_eq!(cutline_core_decode_gpgl(b"M0,0".as_ptr(), (u32::MAX as usize).saturating_add(1), &mut out, &mut len), DECODE_ERR_OVERFLOW);
            assert_eq!(cutline_core_decode_gpgl(ptr::null(), 0, &mut out, &mut len), DECODE_OK);
            cutline_core_free_buffer(out, len);
        }
    }

    #[test]
    fn malformed_streams_return_parse_status() {
        unsafe {
            assert_eq!(decode(b"M99999999999999999999,0\x03"), DECODE_ERR_PARSE);
            assert_eq!(decode(b"D1,2,3\x03"), DECODE_ERR_PARSE);
            assert_eq!(decode(b"D\xff\xfe,1\x03"), DECODE_ERR_PARSE);
            assert_eq!(decode(b"TB123,\x03"), DECODE_ERR_PARSE);
            assert_eq!(decode(b"FX-\x03"), DECODE_ERR_PARSE);
            assert_eq!(decode(&[0x1b; 7]), DECODE_OK);
            assert_eq!(decode(b"M-9223372036854775808,9223372036854775807\x03D0,0\x03"), DECODE_OK);
        }
    }
}
