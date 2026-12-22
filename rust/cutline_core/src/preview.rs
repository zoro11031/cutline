//! Tool-path decoding for the sheet preview.
//!
//! Reads a GP-GL stream into straight moves in sheet millimeters, with the
//! tool state each cut is made with, as flat little-endian arrays.
//!
//! Buffer layout (all little-endian):
//! - header: u32 moves, u32 blocks, u32 cuts, u32 reserved, f64 start x, f64 start y
//! - blocks, 8 x i64 each: holder, force, speed, depth, overcut start, overcut end (tenths of
//!   a millimeter), flags (bit 0 force set, bit 1 speed set, bit 2 depth set), reserved
//! - f64 arrays of length `moves`: end x, end y, tool movement before the move, move length
//! - u32 arrays of length `moves`: path, block, passes
//! - u8 array of length `moves`: 1 for a cut, 0 for travel

use std::collections::HashMap;
use std::hash::{BuildHasherDefault, Hasher};
use std::ptr;
use std::slice;

use crate::graphtec::parse_py_int;

const CMD_ETX: u8 = 0x03;
const CMD_ESC: u8 = 0x1b;
const SU_PER_MM: f64 = 20.0;

pub const PREVIEW_OK: i32 = 0;
pub const PREVIEW_ERR_NULL: i32 = 1;
pub const PREVIEW_ERR_PARSE: i32 = 2;
pub const PREVIEW_ERR_OVERFLOW: i32 = 3;

/// A multiplicative hasher for the integer point keys; they are not attacker chosen.
#[derive(Default)]
struct PointHasher(u64);

impl Hasher for PointHasher {
    fn finish(&self) -> u64 {
        self.0
    }

    fn write(&mut self, bytes: &[u8]) {
        for &b in bytes {
            self.write_u64(b as u64);
        }
    }

    fn write_i64(&mut self, value: i64) {
        self.write_u64(value as u64);
    }

    fn write_u64(&mut self, value: u64) {
        self.0 = (self.0.rotate_left(5) ^ value).wrapping_mul(0x517c_c1b7_2722_0a95);
    }
}

type PassKey = ((i64, i64), (i64, i64));

#[derive(Clone, Copy, Default)]
struct Tool {
    force: Option<i64>,
    speed: Option<i64>,
    depth: Option<i64>,
    overcut: Option<(i64, i64)>,
}

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
struct Block {
    holder: i64,
    force: Option<i64>,
    speed: Option<i64>,
    depth: Option<i64>,
    overcut: (i64, i64),
}

#[derive(Default)]
pub struct Preview {
    pub start: (f64, f64),
    pub cuts: u32,
    blocks: Vec<Block>,
    pub end_x: Vec<f64>,
    pub end_y: Vec<f64>,
    pub begins: Vec<f64>,
    pub length: Vec<f64>,
    pub path: Vec<u32>,
    pub block: Vec<u32>,
    pub passes: Vec<u32>,
    pub cut: Vec<u8>,
}

impl Preview {
    pub fn moves(&self) -> usize {
        self.cut.len()
    }
}

#[inline]
fn su_to_mm(units: i64) -> f64 {
    (units as f64) / SU_PER_MM
}

/// Python's `math.dist` for two coordinates: the extended-precision norm
/// CPython uses, so lengths match the Python reader to the last bit.
fn py_dist(x: f64, y: f64) -> f64 {
    let (ax, ay) = (x.abs(), y.abs());
    if ax.is_infinite() || ay.is_infinite() {
        return f64::INFINITY;
    }
    if x.is_nan() || y.is_nan() {
        return f64::NAN;
    }
    let max = ax.max(ay);
    if max == 0.0 {
        return 0.0;
    }
    let exponent = frexp_exponent(max);
    if exponent < -1000 || exponent > 1000 {
        return x.hypot(y);
    }
    let scale = 2f64.powi(-exponent);
    let mut csum = 1.0_f64;
    let (mut frac1, mut frac2) = (0.0_f64, 0.0_f64);
    for v in [ax, ay] {
        let s = v * scale;
        let hi = s * s;
        let lo = s.mul_add(s, -hi);
        let sum = csum + hi;
        let sum_lo = (csum - sum) + hi;
        csum = sum;
        frac1 += lo;
        frac2 += sum_lo;
    }
    let mut h = (csum - 1.0 + (frac1 + frac2)).sqrt();
    let hi = -h * h;
    let lo = (-h).mul_add(h, -hi);
    let sum = csum + hi;
    let sum_lo = (csum - sum) + hi;
    csum = sum;
    frac1 += lo;
    frac2 += sum_lo;
    h += (csum - 1.0 + (frac1 + frac2)) / (2.0 * h);
    h / scale
}

/// The exponent e with max = m * 2^e and 0.5 <= m < 1, for a normal positive max.
fn frexp_exponent(max: f64) -> i32 {
    let bits = (max.to_bits() >> 52) & 0x7ff;
    if bits == 0 {
        -1022 - (max.to_bits().leading_zeros() as i32 - 12)
    } else {
        bits as i32 - 1022
    }
}

struct Reader {
    here: (i64, i64),
    ox: f64,
    oy: f64,
    travelled: f64,
    seen: HashMap<PassKey, u32, BuildHasherDefault<PointHasher>>,
    out: Preview,
    cutting: bool,
    current_block: u32,
}

impl Reader {
    #[inline]
    fn sheet(&self, point: (i64, i64)) -> (f64, f64) {
        (self.ox + su_to_mm(point.0), self.oy + su_to_mm(point.1))
    }

    fn add(&mut self, target: (i64, i64), cut: bool) {
        if target == self.here {
            return;
        }
        let (ax, ay) = self.sheet(self.here);
        let (bx, by) = self.sheet(target);
        let length = py_dist(ax - bx, ay - by);
        let mut passes = 1u32;
        if cut {
            let key = if self.here <= target {
                (self.here, target)
            } else {
                (target, self.here)
            };
            let count = self.seen.entry(key).or_insert(0);
            *count += 1;
            passes = *count;
        }
        let out = &mut self.out;
        out.end_x.push(bx);
        out.end_y.push(by);
        out.begins.push(self.travelled);
        out.length.push(length);
        out.path.push(if cut { out.cuts.wrapping_sub(1) } else { out.cuts });
        out.block.push(self.current_block);
        out.passes.push(passes);
        out.cut.push(cut as u8);
        self.travelled += length;
        self.here = target;
    }
}

fn parse_yx(raw: &[u8]) -> Option<(i64, i64)> {
    let comma = raw.iter().position(|&b| b == b',')?;
    let rest = &raw[comma + 1..];
    if rest.contains(&b',') {
        return None;
    }
    Some((parse_py_int(&raw[..comma])?, parse_py_int(rest)?))
}

/// Reads a stream the way `toolpath_preview.decode` does: the tool starts at
/// the origin, `M` lifts it, `D` lowers it, `H` goes home.
pub fn decode_preview(stream: &[u8], ox: f64, oy: f64) -> Result<Preview, i32> {
    if stream.len() > u32::MAX as usize {
        return Err(PREVIEW_ERR_OVERFLOW);
    }
    let mut offset = 0usize;
    while offset < stream.len() && stream[offset] == CMD_ESC {
        offset = offset.saturating_add(2).min(stream.len());
    }
    let mut reader = Reader {
        here: (0, 0),
        ox,
        oy,
        travelled: 0.0,
        seen: HashMap::default(),
        out: Preview::default(),
        cutting: false,
        current_block: 0,
    };
    reader.out.start = reader.sheet((0, 0));
    let capacity = (stream.len() - offset) / 10;
    let out = &mut reader.out;
    out.end_x.reserve(capacity);
    out.end_y.reserve(capacity);
    out.begins.reserve(capacity);
    out.length.reserve(capacity);
    out.path.reserve(capacity);
    out.block.reserve(capacity);
    out.passes.reserve(capacity);
    out.cut.reserve(capacity);

    let mut tools: HashMap<i64, Tool> = HashMap::new();
    let mut block_indices: HashMap<Block, usize> = HashMap::new();
    let mut selected = 1i64;
    for raw in stream[offset..].split(|&b| b == CMD_ETX) {
        if raw.is_empty() {
            continue;
        }
        if raw == b"J1" || raw == b"J2" {
            selected = (raw[1] - b'0') as i64;
        } else if raw.starts_with(b"FX") || raw.starts_with(b"!") || raw.starts_with(b"TF") {
            let prefix = if raw[0] == b'!' { 1 } else { 2 };
            let mut values = raw[prefix..].split(|&b| b == b',');
            let value = parse_py_int(values.next().unwrap_or(b"")).ok_or(PREVIEW_ERR_PARSE)?;
            let holder = match values.next() {
                Some(text) => parse_py_int(text).ok_or(PREVIEW_ERR_PARSE)?,
                None => 1,
            };
            let tool = tools.entry(holder).or_default();
            match raw[0] {
                b'F' => tool.force = Some(value),
                b'!' => tool.speed = Some(value),
                _ => tool.depth = Some(value),
            }
        } else if raw.starts_with(b"FF") {
            let values: Vec<&[u8]> = raw[2..].split(|&b| b == b',').collect();
            if values.len() == 3 {
                let first = parse_py_int(values[0]).ok_or(PREVIEW_ERR_PARSE)?;
                let second = parse_py_int(values[1]).ok_or(PREVIEW_ERR_PARSE)?;
                let holder = parse_py_int(values[2]).ok_or(PREVIEW_ERR_PARSE)?;
                tools.entry(holder).or_default().overcut = Some((first, second));
            }
        } else if raw[0] == b'M' || raw[0] == b'D' {
            let (y, x) = parse_yx(&raw[1..]).ok_or(PREVIEW_ERR_PARSE)?;
            if raw[0] == b'M' {
                reader.cutting = false;
                reader.add((x, y), false);
                continue;
            }
            if !reader.cutting {
                reader.cutting = true;
                reader.out.cuts += 1;
                let tool = tools.get(&selected).copied().unwrap_or_default();
                let state = Block {
                    holder: selected,
                    force: tool.force,
                    speed: tool.speed,
                    depth: tool.depth,
                    overcut: tool.overcut.unwrap_or((0, 0)),
                };
                let index = match block_indices.get(&state) {
                    Some(&index) => index,
                    None => {
                        let index = reader.out.blocks.len();
                        reader.out.blocks.push(state);
                        block_indices.insert(state, index);
                        index
                    }
                };
                reader.current_block = index as u32;
            }
            reader.add((x, y), true);
        } else if raw == b"H" {
            reader.cutting = false;
            reader.add((0, 0), false);
        }
    }
    Ok(reader.out)
}

fn preview_byte_len(blocks_len: usize, moves_len: usize) -> Result<usize, i32> {
    32usize
        .checked_add(blocks_len.checked_mul(64).ok_or(PREVIEW_ERR_OVERFLOW)?)
        .and_then(|n| n.checked_add(moves_len.checked_mul(45)?))
        .ok_or(PREVIEW_ERR_OVERFLOW)
}

fn pack(p: &Preview) -> Result<Vec<u8>, i32> {
    let n = p.moves();
    let total = preview_byte_len(p.blocks.len(), n)?;
    let mut buf = Vec::with_capacity(total);
    buf.extend_from_slice(&(n as u32).to_le_bytes());
    buf.extend_from_slice(&(p.blocks.len() as u32).to_le_bytes());
    buf.extend_from_slice(&p.cuts.to_le_bytes());
    buf.extend_from_slice(&0u32.to_le_bytes());
    buf.extend_from_slice(&p.start.0.to_le_bytes());
    buf.extend_from_slice(&p.start.1.to_le_bytes());
    for b in &p.blocks {
        let flags = b.force.is_some() as i64 | (b.speed.is_some() as i64) << 1 | (b.depth.is_some() as i64) << 2;
        for value in [
            b.holder,
            b.force.unwrap_or(0),
            b.speed.unwrap_or(0),
            b.depth.unwrap_or(0),
            b.overcut.0,
            b.overcut.1,
            flags,
            0,
        ] {
            buf.extend_from_slice(&value.to_le_bytes());
        }
    }
    for column in [&p.end_x, &p.end_y, &p.begins, &p.length] {
        for value in column {
            buf.extend_from_slice(&value.to_le_bytes());
        }
    }
    for column in [&p.path, &p.block, &p.passes] {
        for value in column {
            buf.extend_from_slice(&value.to_le_bytes());
        }
    }
    buf.extend_from_slice(&p.cut);
    Ok(buf)
}

/// C-ABI entry point: decode a stream into the packed buffer described in the module comment.
/// Release the buffer once with `cutline_core_free_buffer(*out_ptr, *out_len)`.
///
/// # Safety
///
/// - `out_ptr` and `out_len` must be valid, writable pointers.
/// - When `stream_len > 0`, `stream_ptr` must be valid for reads of `stream_len` bytes.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_preview_decode(
    stream_ptr: *const u8,
    stream_len: usize,
    origin_x: f64,
    origin_y: f64,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if out_ptr.is_null() || out_len.is_null() {
        return PREVIEW_ERR_NULL;
    }
    // Safety: caller guarantees both pointers are writable.
    unsafe {
        *out_ptr = ptr::null_mut();
        *out_len = 0;
    }
    if stream_len > 0 && stream_ptr.is_null() {
        return PREVIEW_ERR_NULL;
    }
    if stream_len > isize::MAX as usize {
        return PREVIEW_ERR_OVERFLOW;
    }
    crate::ffi_guard(PREVIEW_ERR_PARSE, || {
        let stream: &[u8] = if stream_len == 0 {
            &[]
        } else {
            // Safety: caller guarantees `stream_ptr` is valid for `stream_len` bytes.
            unsafe { slice::from_raw_parts(stream_ptr, stream_len) }
        };
        match decode_preview(stream, origin_x, origin_y) {
            Ok(p) => match pack(&p) {
                Ok(packed) => {
                    let boxed = packed.into_boxed_slice();
                    let len = boxed.len();
                    let raw = Box::into_raw(boxed) as *mut u8;
                    // Safety: caller guarantees both pointers are writable.
                    unsafe {
                        *out_ptr = raw;
                        *out_len = len;
                    }
                    PREVIEW_OK
                }
                Err(code) => code,
            },
            Err(code) => code,
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_travel_cuts_blocks_and_passes() {
        let stream = b"\x1b\x04J1\x03FX20,1\x03!5,1\x03M0,200\x03D0,600\x03D400,600\x03D0,600\x03M0,0\x03H\x03";
        let p = decode_preview(stream, 10.0, 10.0).unwrap();
        assert_eq!(p.start, (10.0, 10.0));
        assert_eq!(p.cuts, 1);
        assert_eq!(p.cut, vec![0, 1, 1, 1, 0]);
        assert_eq!(p.passes, vec![1, 1, 1, 2, 1]);
        assert_eq!(p.path, vec![0, 0, 0, 0, 1]);
        assert_eq!(p.blocks.len(), 1);
        assert_eq!(p.end_x[0], 20.0);
        assert_eq!(p.end_y[0], 10.0);
    }

    #[test]
    fn dist_matches_exact_cases() {
        assert_eq!(py_dist(3.0, 4.0), 5.0);
        assert_eq!(py_dist(0.0, 0.0), 0.0);
        assert!(py_dist(f64::NAN, 0.0).is_nan());
        assert!(py_dist(0.0, f64::NAN).is_nan());
        assert_eq!(py_dist(f64::INFINITY, f64::NAN), f64::INFINITY);
        assert_eq!(py_dist(f64::NAN, f64::NEG_INFINITY), f64::INFINITY);
    }

    #[test]
    fn preview_deduplicates_blocks_and_checks_pack_overflow() {
        let stream = b"FX10,1\x03D0,20\x03H\x03FX20,1\x03D0,40\x03H\x03FX10,1\x03D0,60\x03H\x03";
        let p = decode_preview(stream, 0.0, 0.0).unwrap();
        assert_eq!(p.blocks.len(), 2);
        assert_eq!(p.block, vec![0, 0, 1, 1, 0, 0]);
        assert_eq!(preview_byte_len(usize::MAX, 0), Err(PREVIEW_ERR_OVERFLOW));
        assert_eq!(preview_byte_len(0, usize::MAX / 45 + 1), Err(PREVIEW_ERR_OVERFLOW));
    }

    #[test]
    fn rejects_malformed_numbers() {
        assert_eq!(decode_preview(b"M1\x03", 0.0, 0.0).err(), Some(PREVIEW_ERR_PARSE));
        assert_eq!(decode_preview(b"FXa\x03", 0.0, 0.0).err(), Some(PREVIEW_ERR_PARSE));
    }

    fn call(stream: *const u8, len: usize, ox: f64) -> (i32, *mut u8, usize) {
        let mut out_ptr: *mut u8 = ptr::null_mut();
        let mut out_len: usize = 0;
        let rc = unsafe { cutline_core_preview_decode(stream, len, ox, 0.0, &mut out_ptr, &mut out_len) };
        (rc, out_ptr, out_len)
    }

    #[test]
    fn hostile_inputs_return_codes() {
        let null_out = unsafe {
            cutline_core_preview_decode(b"M0,0".as_ptr(), 4, 0.0, 0.0, ptr::null_mut(), ptr::null_mut())
        };
        assert_eq!(null_out, PREVIEW_ERR_NULL);
        let (rc, p, _) = call(ptr::null(), 5, 0.0);
        assert_eq!((rc, p.is_null()), (PREVIEW_ERR_NULL, true));
        let (rc, p, n) = call(ptr::null(), 0, 0.0);
        assert_eq!(rc, PREVIEW_OK);
        unsafe { crate::cutline_core_free_buffer(p, n) };
        let garbage: Vec<u8> = (0..4096u32).map(|i| (i.wrapping_mul(2654435761) >> 24) as u8).collect();
        let (rc, p, n) = call(garbage.as_ptr(), garbage.len(), f64::NAN);
        if rc == PREVIEW_OK {
            unsafe { crate::cutline_core_free_buffer(p, n) };
        } else {
            assert!(p.is_null());
        }
        for text in [&b"D99999999999999999999,1\x03"[..], b"FF1,2,3,4\x03J\x03!\x03", b"\x1b", b"\x03\x03\x03", b"M1,2,3\x03"] {
            let (rc, p, n) = call(text.as_ptr(), text.len(), 1.0);
            if rc == PREVIEW_OK {
                unsafe { crate::cutline_core_free_buffer(p, n) };
            } else {
                assert!(p.is_null());
            }
        }
    }
}
