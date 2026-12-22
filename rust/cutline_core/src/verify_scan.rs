//! Per-command and per-point scans that `cutline.verify.expectations_met` runs on a built stream.
//!
//! `observed_motion_settings` reproduces `verify._observed_motion_settings`: the holder and
//! settings active at the first drawing move of each path, or no state when they change within
//! the path. `scan_stream` adds the decoded paths in Silhouette units and the coordinate extrema.
//! Any input the Python code would parse differently, or would raise on, returns
//! `SCAN_ERR_UNSUPPORTED` so that the caller runs the Python code instead.

use std::collections::{HashMap, HashSet};
use std::ptr;
use std::slice;

use crate::graphtec::{decode_gpgl, parse_py_int};

const CMD_ETX: u8 = 0x03;
const CMD_ESC: u8 = 0x1b;
const SU_PER_MM: f64 = 20.0;
/// Rounded unit values at or above this magnitude are refused, so the cast to `i64` is exact.
const SU_LIMIT: f64 = 4_611_686_018_427_387_904.0; // 2^62

pub const SCAN_OK: i32 = 0;
pub const SCAN_ERR_NULL: i32 = 1;
pub const SCAN_ERR_UNSUPPORTED: i32 = 2;
pub const SCAN_ERR_OVERFLOW: i32 = 3;

/// Size of the serialized scan header.
pub const HEADER_BYTES: usize = 76;

/// Number of `i64` words per serialized motion state.
pub const STATE_WORDS: usize = 17;

/// The `corners` field: unset (`None` in Python), a one-value tuple, or a two-value tuple.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Corners {
    #[default]
    Unset,
    One(i64),
    Two(i64, i64),
}

impl Corners {
    fn first(self) -> Option<i64> {
        match self {
            Corners::Unset => None,
            Corners::One(a) | Corners::Two(a, _) => Some(a),
        }
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
struct Slot {
    force: Option<i64>,
    speed: Option<i64>,
    depth: Option<i64>,
    diameter: Option<i64>,
    lift: Option<i64>,
    corners: Corners,
}

/// The settings recorded for one path, in the order of the Python state tuple.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct MotionState {
    pub holder: i64,
    pub force: Option<i64>,
    pub speed: Option<i64>,
    pub depth: Option<i64>,
    pub diameter: Option<i64>,
    pub lift: Option<i64>,
    pub corners: Corners,
    pub acceleration: Option<i64>,
}

#[derive(Clone, Copy)]
enum Field {
    Force,
    Speed,
    Depth,
    Diameter,
    Lift,
    Corners,
}

/// FF values seen for one holder since the last reset: the count and the first two values.
#[derive(Default)]
struct PendingCorners {
    count: usize,
    first: Corners,
    second: Corners,
}

/// The non-empty ETX-separated commands after the leading escape sequences.
fn commands(stream: &[u8]) -> impl Iterator<Item = &[u8]> {
    let mut body = 0usize;
    while body < stream.len() && stream[body] == CMD_ESC {
        body = body.saturating_add(2).min(stream.len());
    }
    stream[body..]
        .split(|&b| b == CMD_ETX)
        .filter(|c| !c.is_empty())
}

fn field_of(command: &[u8]) -> Option<(Field, &[u8])> {
    if command[0] == b'!' {
        return Some((Field::Speed, &command[1..]));
    }
    if command.len() < 2 {
        return None;
    }
    let field = match &command[..2] {
        b"FX" => Field::Force,
        b"TF" => Field::Depth,
        b"FC" => Field::Diameter,
        b"FE" => Field::Lift,
        b"FF" => Field::Corners,
        _ => return None,
    };
    Some((field, &command[2..]))
}

fn is_motion_command(cmd: &[u8]) -> bool {
    cmd.starts_with(b"TB123,")
        || cmd.starts_with(b"TB124,")
        || cmd.starts_with(b"TB23,")
        || cmd.starts_with(b"M")
        || cmd.starts_with(b"D")
}

fn in_repeated_initial_setup(stream: &[u8], index: usize) -> bool {
    let header: Vec<&[u8]> = commands(stream)
        .take_while(|cmd| !is_motion_command(cmd))
        .collect();
    if index >= header.len() {
        return false;
    }
    const FIELDS: [&[u8]; 10] = [
        b"FX", b"TJ", b"!", b"FC", b"FE", b"FF", b"FF", b"FX", b"TJ", b"FC",
    ];
    let is_blade_command = |cmd: &[u8]| {
        FIELDS.iter().any(|prefix| cmd.starts_with(prefix))
            || cmd.starts_with(b"TF")
            || cmd.starts_with(b"J")
    };
    let start = header
        .iter()
        .position(|cmd| is_blade_command(cmd))
        .unwrap_or(header.len());
    let middle = (start + header.len()) / 2;
    let block = &header[start..middle];
    if index < middle || block.is_empty() || block != &header[middle..] {
        return false;
    }
    let has_depth = block.last().is_some_and(|cmd| cmd.starts_with(b"TF"));
    let expected_len = FIELDS.len() + usize::from(has_depth);
    if block.len() != expected_len {
        return false;
    }
    FIELDS
        .iter()
        .enumerate()
        .all(|(i, prefix)| block[i].starts_with(prefix))
}

/// Read which holder and settings were active at each path's drawing moves.
///
/// `Ok(None)` entries are paths whose settings changed between drawing moves.
/// `Err(SCAN_ERR_UNSUPPORTED)` means the Python code must decide: a number Python's `int()`
/// would read differently, or an FF sequence on which the Python code raises.
pub fn observed_motion_settings(stream: &[u8]) -> Result<Vec<Option<MotionState>>, i32> {
    let mut per_holder: HashMap<i64, Slot> = HashMap::new();
    let mut pending_forces: HashMap<i64, HashSet<i64>> = HashMap::new();
    let mut pending_corners: HashMap<i64, PendingCorners> = HashMap::new();
    let mut selected: i64 = 1;
    let mut acceleration: Option<i64> = None;
    let mut motion: Vec<Option<MotionState>> = Vec::new();
    let mut path: Option<usize> = None;
    // The state a drawing move records. Rebuilt after any command that can change it.
    let mut state: Option<MotionState> = None;
    let mut values: Vec<i64> = Vec::with_capacity(4);

    for (index, command) in commands(stream).enumerate() {
        match command[0] {
            b'D' => {
                let current = match state {
                    Some(s) => s,
                    None => {
                        let tool = per_holder.get(&selected).copied().unwrap_or_default();
                        let s = MotionState {
                            holder: selected,
                            force: tool.force,
                            speed: tool.speed,
                            depth: tool.depth,
                            diameter: tool.diameter,
                            lift: tool.lift,
                            corners: tool.corners,
                            acceleration,
                        };
                        state = Some(s);
                        s
                    }
                };
                match path {
                    None => {
                        path = Some(motion.len());
                        motion.push(Some(current));
                        pending_forces.clear();
                        pending_corners.clear();
                    }
                    Some(index) => {
                        if motion[index] != Some(current) {
                            motion[index] = None;
                        }
                    }
                }
                continue;
            }
            b'M' => {
                path = None;
                continue;
            }
            _ => {}
        }

        if let Some((field, args)) = field_of(command) {
            values.clear();
            for part in args.split(|&b| b == b',') {
                values.push(parse_py_int(part).ok_or(SCAN_ERR_UNSUPPORTED)?);
            }
            let n = values.len();
            let is_pair = matches!(field, Field::Diameter | Field::Corners) && n == 3;
            let value_count = if is_pair { 2 } else { 1 };
            let holder = if n > value_count { values[n - 1] } else { 1 };
            let slot = per_holder.entry(holder).or_default();
            match field {
                Field::Force => {
                    let seen = pending_forces.entry(holder).or_default();
                    seen.insert(values[0]);
                    slot.force = if seen.len() == 1 {
                        Some(values[0])
                    } else {
                        None
                    };
                }
                Field::Corners => {
                    let value = if is_pair {
                        Corners::Two(values[0], values[1])
                    } else {
                        Corners::One(values[0])
                    };
                    let seen = pending_corners.entry(holder).or_default();
                    seen.count += 1;
                    if seen.count == 1 {
                        seen.first = value;
                        slot.corners = value;
                    } else if seen.count == 2 {
                        seen.second = value;
                        // Python reads seen_ff[0][1], which raises on a one-value first entry.
                        let first_end = match seen.first {
                            Corners::Two(_, b) => b,
                            _ => return Err(SCAN_ERR_UNSUPPORTED),
                        };
                        slot.corners = if first_end == 0 && seen.first.first() == value.first() {
                            value
                        } else {
                            Corners::Unset
                        };
                    } else if seen.count == 4
                        && motion.is_empty()
                        && in_repeated_initial_setup(stream, index)
                    {
                        let first_end = match seen.first {
                            Corners::Two(_, b) => b,
                            _ => return Err(SCAN_ERR_UNSUPPORTED),
                        };
                        slot.corners =
                            if first_end == 0 && seen.first.first() == seen.second.first() {
                                seen.second
                            } else {
                                Corners::Unset
                            };
                    } else {
                        slot.corners = Corners::Unset;
                    }
                }
                Field::Speed => slot.speed = Some(values[0]),
                Field::Depth => slot.depth = Some(values[0]),
                Field::Diameter => slot.diameter = Some(values[0]),
                Field::Lift => slot.lift = Some(values[0]),
            }
            state = None;
        } else if command == b"J1" || command == b"J2" {
            selected = (command[1] - b'0') as i64;
            pending_forces.remove(&selected);
            pending_corners.remove(&selected);
            state = None;
        } else if command.starts_with(b"TJ") {
            acceleration = Some(parse_py_int(&command[2..]).ok_or(SCAN_ERR_UNSUPPORTED)?);
            state = None;
        } else if command == b"FY0"
            || command.starts_with(b"TB123,")
            || command.starts_with(b"TB124,")
            || command.starts_with(b"TB23,")
        {
            // Pre-scan setup or roller conditioning precedes the cut setup.
            pending_forces.clear();
            pending_corners.clear();
        }
    }
    Ok(motion)
}

/// Millimeters to Silhouette units as `graphtec.su` computes them: `int(round(mm * 20.0))`.
#[inline]
fn su(mm: f64) -> Option<i64> {
    let r = (mm * SU_PER_MM).round_ties_even();
    if r.is_finite() && r.abs() < SU_LIMIT {
        Some(r as i64)
    } else {
        None
    }
}

/// Positions in the command list (the non-empty ETX-separated commands) that the
/// sequence checks read.
#[derive(Debug, Default, PartialEq)]
pub struct CommandIndex {
    pub n_commands: u32,
    /// Index of the first scan command (TB123, TB124, TB23), M or D; `n_commands` if none.
    pub first_motion: u32,
    pub fy0: Vec<u32>,
    /// (index, code) of each scan command; code 1 is TB123, 2 is TB124, 3 is TB23.
    pub scan_commands: Vec<(u32, u32)>,
    /// Index of each command starting with FE or FF.
    pub fe_ff: Vec<u32>,
}

pub fn command_index(stream: &[u8]) -> Result<CommandIndex, i32> {
    let mut index = CommandIndex::default();
    let mut first_motion: Option<u32> = None;
    for (i, command) in commands(stream).enumerate() {
        let i = u32::try_from(i).map_err(|_| SCAN_ERR_OVERFLOW)?;
        let scan_code = if command.starts_with(b"TB123,") {
            1
        } else if command.starts_with(b"TB124,") {
            2
        } else if command.starts_with(b"TB23,") {
            3
        } else {
            0
        };
        if scan_code != 0 {
            index.scan_commands.push((i, scan_code));
        }
        if first_motion.is_none() && (scan_code != 0 || command[0] == b'M' || command[0] == b'D') {
            first_motion = Some(i);
        }
        if command == b"FY0" {
            index.fy0.push(i);
        } else if command.starts_with(b"FE") || command.starts_with(b"FF") {
            index.fe_ff.push(i);
        }
        index.n_commands = i + 1;
    }
    index.first_motion = first_motion.unwrap_or(index.n_commands);
    Ok(index)
}

/// Everything `scan_stream` reports about one stream.
#[derive(Debug, PartialEq)]
pub struct StreamScan {
    pub motion: Vec<Option<MotionState>>,
    pub path_lengths: Vec<u32>,
    /// `(su(x), su(y))` for every decoded path point, flattened.
    pub su_points: Vec<i64>,
    /// `(min x, max x, min y, max y)` in mm, taken as Python's `min` and `max` take them.
    pub extrema: Option<(f64, f64, f64, f64)>,
    /// The largest `su(y)` over all path points, or 0 without paths.
    pub last_y: i64,
    pub index: CommandIndex,
}

pub fn scan_stream(stream: &[u8]) -> Result<StreamScan, i32> {
    let decoded = decode_gpgl(stream).map_err(|_| SCAN_ERR_UNSUPPORTED)?;
    let motion = observed_motion_settings(stream)?;
    let index = command_index(stream)?;

    let mut su_points = Vec::with_capacity(decoded.points.len());
    for &v in &decoded.points {
        su_points.push(su(v).ok_or(SCAN_ERR_UNSUPPORTED)?);
    }

    let mut extrema = None;
    let mut last_y = 0i64;
    if decoded.points.len() >= 2 {
        let (mut min_x, mut max_x) = (decoded.points[0], decoded.points[0]);
        let (mut min_y, mut max_y) = (decoded.points[1], decoded.points[1]);
        // Python's min and max replace the running value only on a strict comparison.
        for pair in decoded.points.chunks_exact(2) {
            let (x, y) = (pair[0], pair[1]);
            if x < min_x {
                min_x = x;
            }
            if x > max_x {
                max_x = x;
            }
            if y < min_y {
                min_y = y;
            }
            if y > max_y {
                max_y = y;
            }
        }
        extrema = Some((min_x, max_x, min_y, max_y));
        last_y = su_points[1];
        for pair in su_points.chunks_exact(2) {
            if pair[1] > last_y {
                last_y = pair[1];
            }
        }
    }

    Ok(StreamScan {
        motion,
        path_lengths: decoded.path_lengths,
        su_points,
        extrema,
        last_y,
        index,
    })
}

fn opt_words(value: Option<i64>) -> [i64; 2] {
    match value {
        Some(v) => [1, v],
        None => [0, 0],
    }
}

/// Serialize a scan, all little-endian.
///
/// - Header (76 bytes, `<9I4dq`): n_states, n_paths, n_points, flags (bit 0: extrema present),
///   n_commands, first_motion, n_fy0, n_scan_commands, n_fe_ff, min_x, max_x, min_y, max_y,
///   last_y.
/// - States: `n_states` x 17 i64: present, holder, then (tag, value) for force, speed, depth,
///   diameter and lift, then corners as (count 0..2, a, b), then (tag, value) for acceleration.
/// - su points: `n_points * 2` x i64.
/// - Path lengths: `n_paths` x u32.
/// - FY0 indices: `n_fy0` x u32.
/// - Scan commands: `n_scan_commands` x (u32 index, u32 code).
/// - FE and FF indices: `n_fe_ff` x u32.
fn scan_byte_len(
    motion_len: usize,
    su_points_len: usize,
    path_lengths_len: usize,
    fy0_len: usize,
    scan_commands_len: usize,
    fe_ff_len: usize,
) -> Result<usize, i32> {
    let state_bytes = motion_len
        .checked_mul(STATE_WORDS)
        .and_then(|n| n.checked_mul(8))
        .ok_or(SCAN_ERR_OVERFLOW)?;
    let su_bytes = su_points_len.checked_mul(8).ok_or(SCAN_ERR_OVERFLOW)?;
    let u32_count = path_lengths_len
        .checked_add(fy0_len)
        .and_then(|n| n.checked_add(scan_commands_len.checked_mul(2)?))
        .and_then(|n| n.checked_add(fe_ff_len))
        .ok_or(SCAN_ERR_OVERFLOW)?;
    let u32_bytes = u32_count.checked_mul(4).ok_or(SCAN_ERR_OVERFLOW)?;
    HEADER_BYTES
        .checked_add(state_bytes)
        .and_then(|n| n.checked_add(su_bytes))
        .and_then(|n| n.checked_add(u32_bytes))
        .ok_or(SCAN_ERR_OVERFLOW)
}

fn pack_scan(scan: &StreamScan) -> Result<Vec<u8>, i32> {
    let n_states = u32::try_from(scan.motion.len()).map_err(|_| SCAN_ERR_OVERFLOW)?;
    let n_paths = u32::try_from(scan.path_lengths.len()).map_err(|_| SCAN_ERR_OVERFLOW)?;
    let n_points = u32::try_from(scan.su_points.len() / 2).map_err(|_| SCAN_ERR_OVERFLOW)?;
    let (flags, (min_x, max_x, min_y, max_y)) = match scan.extrema {
        Some(e) => (1u32, e),
        None => (0u32, (0.0, 0.0, 0.0, 0.0)),
    };

    let index = &scan.index;
    let n_fy0 = u32::try_from(index.fy0.len()).map_err(|_| SCAN_ERR_OVERFLOW)?;
    let n_scan = u32::try_from(index.scan_commands.len()).map_err(|_| SCAN_ERR_OVERFLOW)?;
    let n_fe_ff = u32::try_from(index.fe_ff.len()).map_err(|_| SCAN_ERR_OVERFLOW)?;

    let total_bytes = scan_byte_len(
        scan.motion.len(),
        scan.su_points.len(),
        scan.path_lengths.len(),
        index.fy0.len(),
        index.scan_commands.len(),
        index.fe_ff.len(),
    )?;
    let mut buf = Vec::with_capacity(total_bytes);
    for word in [
        n_states,
        n_paths,
        n_points,
        flags,
        index.n_commands,
        index.first_motion,
        n_fy0,
        n_scan,
        n_fe_ff,
    ] {
        buf.extend_from_slice(&word.to_le_bytes());
    }
    for v in [min_x, max_x, min_y, max_y] {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    buf.extend_from_slice(&scan.last_y.to_le_bytes());

    for state in &scan.motion {
        let mut words = [0i64; STATE_WORDS];
        if let Some(s) = state {
            words[0] = 1;
            words[1] = s.holder;
            words[2..4].copy_from_slice(&opt_words(s.force));
            words[4..6].copy_from_slice(&opt_words(s.speed));
            words[6..8].copy_from_slice(&opt_words(s.depth));
            words[8..10].copy_from_slice(&opt_words(s.diameter));
            words[10..12].copy_from_slice(&opt_words(s.lift));
            words[12..15].copy_from_slice(&match s.corners {
                Corners::Unset => [0, 0, 0],
                Corners::One(a) => [1, a, 0],
                Corners::Two(a, b) => [2, a, b],
            });
            words[15..17].copy_from_slice(&opt_words(s.acceleration));
        }
        for w in words {
            buf.extend_from_slice(&w.to_le_bytes());
        }
    }
    for &v in &scan.su_points {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    for &v in &scan.path_lengths {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    for &v in &index.fy0 {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    for &(i, code) in &index.scan_commands {
        buf.extend_from_slice(&i.to_le_bytes());
        buf.extend_from_slice(&code.to_le_bytes());
    }
    for &v in &index.fe_ff {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    Ok(buf)
}

/// C-ABI entry point: scan a GP-GL stream into a packed buffer (see `pack_scan`).
///
/// On success (`SCAN_OK`), writes an allocated buffer pointer and byte length into
/// `*out_ptr` and `*out_len`; release it once with `cutline_core_free_buffer`.
///
/// # Safety
///
/// - `out_ptr` and `out_len` must be valid, non-null, writable pointers.
/// - When `stream_len > 0`, `stream_ptr` must be valid for reads of `stream_len` bytes.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_verify_scan(
    stream_ptr: *const u8,
    stream_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if out_ptr.is_null() || out_len.is_null() {
        return SCAN_ERR_NULL;
    }
    // Safety: caller guarantees `out_ptr` and `out_len` are writable.
    unsafe {
        *out_ptr = ptr::null_mut();
        *out_len = 0;
    }
    if stream_len > 0 && stream_ptr.is_null() {
        return SCAN_ERR_NULL;
    }
    if stream_len > u32::MAX as usize || stream_len > isize::MAX as usize {
        return SCAN_ERR_OVERFLOW;
    }

    // A caught panic maps to SCAN_ERR_UNSUPPORTED: the Python scan then decides.
    let result = crate::ffi_guard(Err(SCAN_ERR_UNSUPPORTED), || {
        let stream: &[u8] = if stream_len == 0 {
            &[]
        } else {
            // Safety: caller guarantees `stream_ptr` is valid for `stream_len` bytes.
            unsafe { slice::from_raw_parts(stream_ptr, stream_len) }
        };
        pack_scan(&scan_stream(stream)?)
    });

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
            SCAN_OK
        }
        Err(code) => code,
    }
}

/// C-ABI entry point: `(su(x - ox), su(y - oy))` for `n_values` flattened (x, y) values.
///
/// Writes `n_values` little-endian i64 into `out` (`8 * n_values` bytes). Returns
/// `SCAN_ERR_UNSUPPORTED` for an odd count, a non-finite input, or a result outside +/-2^62,
/// where Python's `int(round(...))` would raise or exceed `i64`.
///
/// # Safety
///
/// - When `n_values > 0`, `values` must be valid for reads of `n_values` f64 and `out` valid
///   for writes of `8 * n_values` bytes.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_su_points(
    values: *const f64,
    n_values: usize,
    ox: f64,
    oy: f64,
    out: *mut u8,
) -> i32 {
    if n_values % 2 != 0 {
        return SCAN_ERR_UNSUPPORTED;
    }
    if n_values == 0 {
        return SCAN_OK;
    }
    if values.is_null() || out.is_null() {
        return SCAN_ERR_NULL;
    }
    let Some(out_bytes) = n_values.checked_mul(8) else {
        return SCAN_ERR_OVERFLOW;
    };
    crate::ffi_guard(SCAN_ERR_UNSUPPORTED, || {
        // Safety: caller guarantees both buffers cover `n_values` entries.
        let (input, output) = unsafe {
            (
                slice::from_raw_parts(values, n_values),
                slice::from_raw_parts_mut(out, out_bytes),
            )
        };
        match su_offset_points(input, ox, oy) {
            Some(units) => {
                for (dst, v) in output.chunks_exact_mut(8).zip(units) {
                    dst.copy_from_slice(&v.to_le_bytes());
                }
                SCAN_OK
            }
            None => SCAN_ERR_UNSUPPORTED,
        }
    })
}

pub fn su_offset_points(values: &[f64], ox: f64, oy: f64) -> Option<Vec<i64>> {
    let mut out = Vec::with_capacity(values.len());
    for pair in values.chunks_exact(2) {
        out.push(su(pair[0] - ox)?);
        out.push(su(pair[1] - oy)?);
    }
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cutline_core_free_buffer;

    fn state(holder: i64, force: i64) -> MotionState {
        MotionState {
            holder,
            force: Some(force),
            speed: None,
            depth: None,
            diameter: None,
            lift: None,
            corners: Corners::Unset,
            acceleration: None,
        }
    }

    #[test]
    fn records_settings_at_each_path() {
        let stream = b"J1\x03FX10,1\x03M0,0\x03D1,1\x03D2,2\x03FX12,1\x03M5,5\x03D6,6\x03";
        let motion = observed_motion_settings(stream).unwrap();
        // The first drawing move clears the pending forces, so the later FX is read alone.
        assert_eq!(motion, vec![Some(state(1, 10)), Some(state(1, 12))]);
    }

    #[test]
    fn pending_forces_reset_and_mixed_paths() {
        // Two different FX before any cut leave the force unknown.
        let m = observed_motion_settings(b"FX10\x03FX12\x03M0,0\x03D1,1\x03").unwrap();
        assert_eq!(m[0].unwrap().force, None);
        // FY0 clears the pending set, so the second FX stands alone.
        let m = observed_motion_settings(b"FX10\x03FY0\x03FX12\x03M0,0\x03D1,1\x03").unwrap();
        assert_eq!(m[0].unwrap().force, Some(12));
        // A setting changed inside a path marks the path as mixed.
        let m = observed_motion_settings(b"FX10\x03M0,0\x03D1,1\x03!5\x03D2,2\x03").unwrap();
        assert_eq!(m, vec![None]);
        // J2 selects holder 2, which has no settings.
        let m = observed_motion_settings(b"FX10\x03J2\x03M0,0\x03D1,1\x03").unwrap();
        assert_eq!(m[0].unwrap().holder, 2);
        assert_eq!(m[0].unwrap().force, None);
    }

    #[test]
    fn corners_follow_the_python_rules() {
        let m = observed_motion_settings(b"FF0,0,1\x03FF5,7,1\x03M0,0\x03D1,1\x03").unwrap();
        assert_eq!(m[0].unwrap().corners, Corners::Unset);
        let m = observed_motion_settings(b"FF5,0,1\x03FF5,7,1\x03M0,0\x03D1,1\x03").unwrap();
        assert_eq!(m[0].unwrap().corners, Corners::Two(5, 7));
        let m = observed_motion_settings(b"FF5\x03M0,0\x03D1,1\x03").unwrap();
        assert_eq!(m[0].unwrap().corners, Corners::One(5));
        // Python raises IndexError on a one-value first FF followed by a second.
        assert_eq!(
            observed_motion_settings(b"FF5\x03FF5\x03M0,0\x03D1,1\x03"),
            Err(SCAN_ERR_UNSUPPORTED)
        );
    }

    #[test]
    fn unparseable_numbers_are_left_to_python() {
        assert_eq!(
            observed_motion_settings(b"FX1_0\x03"),
            Err(SCAN_ERR_UNSUPPORTED)
        );
        assert_eq!(
            observed_motion_settings(b"FX\x03"),
            Err(SCAN_ERR_UNSUPPORTED)
        );
        assert_eq!(
            observed_motion_settings(b"TJ1,2\x03"),
            Err(SCAN_ERR_UNSUPPORTED)
        );
    }

    #[test]
    fn scan_reports_units_extrema_and_last_y() {
        let scan = scan_stream(b"M10,20\x03D30,40\x03M5,5\x03D-7,9\x03").unwrap();
        assert_eq!(scan.path_lengths, vec![2, 2]);
        assert_eq!(scan.su_points, vec![20, 10, 40, 30, 5, 5, 9, -7]);
        assert_eq!(scan.extrema, Some((0.25, 2.0, -0.35, 1.5)));
        assert_eq!(scan.last_y, 30);
        let empty = scan_stream(b"").unwrap();
        assert_eq!(empty.extrema, None);
        assert_eq!(empty.last_y, 0);
    }

    #[test]
    fn command_index_finds_sequence_positions() {
        let stream =
            b"\x1b\x04FY0\x03\x03FE1,1\x03TB123,1,2,3,4\x03FF1,2,1\x03M0,0\x03D1,1\x03TB23,5,6\x03";
        let index = command_index(stream).unwrap();
        assert_eq!(index.n_commands, 7);
        assert_eq!(index.first_motion, 2);
        assert_eq!(index.fy0, vec![0]);
        assert_eq!(index.scan_commands, vec![(2, 1), (6, 3)]);
        assert_eq!(index.fe_ff, vec![1, 3]);
        let none = command_index(b"FX1\x03").unwrap();
        assert_eq!(none.first_motion, 1);
    }

    #[test]
    fn su_points_round_half_to_even() {
        assert_eq!(
            su_offset_points(&[0.025, 0.075, -0.025, 0.625], 0.0, 0.5),
            Some(vec![0, -8, 0, 2])
        );
        assert_eq!(su_offset_points(&[f64::NAN, 0.0], 0.0, 0.0), None);
    }

    #[test]
    fn c_abi_roundtrip_and_free() {
        let stream = b"FX10\x03M0,0\x03D20,40\x03";
        let mut out_ptr: *mut u8 = ptr::null_mut();
        let mut out_len: usize = 0;
        let rc = unsafe {
            cutline_core_verify_scan(stream.as_ptr(), stream.len(), &mut out_ptr, &mut out_len)
        };
        assert_eq!(rc, SCAN_OK);
        assert_eq!(out_len, HEADER_BYTES + STATE_WORDS * 8 + 4 * 8 + 4);
        unsafe { cutline_core_free_buffer(out_ptr, out_len) };

        let rc =
            unsafe { cutline_core_verify_scan(b"FXx\x03".as_ptr(), 4, &mut out_ptr, &mut out_len) };
        assert_eq!(rc, SCAN_ERR_UNSUPPORTED);
        assert!(out_ptr.is_null());
    }

    #[test]
    fn verify_scan_rejects_oversized_stream_and_pack_overflow() {
        let mut out_ptr: *mut u8 = ptr::null_mut();
        let mut out_len: usize = 0;
        unsafe {
            assert_eq!(
                cutline_core_verify_scan(b"FX1\x03".as_ptr(), usize::MAX, &mut out_ptr, &mut out_len),
                SCAN_ERR_OVERFLOW
            );
            assert_eq!(
                cutline_core_verify_scan(
                    b"FX1\x03".as_ptr(),
                    (u32::MAX as usize).saturating_add(1),
                    &mut out_ptr,
                    &mut out_len,
                ),
                SCAN_ERR_OVERFLOW
            );
        }
        assert_eq!(scan_byte_len(usize::MAX, 0, 0, 0, 0, 0), Err(SCAN_ERR_OVERFLOW));
        assert_eq!(scan_byte_len(0, usize::MAX / 8 + 1, 0, 0, 0, 0), Err(SCAN_ERR_OVERFLOW));
        assert_eq!(scan_byte_len(0, 0, usize::MAX, 1, 0, 0), Err(SCAN_ERR_OVERFLOW));
    }

    #[test]
    fn random_streams_never_panic_and_match_c_abi() {
        struct Rng(u64);
        impl Rng {
            fn next_u64(&mut self) -> u64 {
                let mut x = self.0;
                x ^= x << 13;
                x ^= x >> 7;
                x ^= x << 17;
                self.0 = x;
                x
            }
            fn range(&mut self, upper: usize) -> usize {
                (self.next_u64() as usize) % upper
            }
            fn signed(&mut self, low: i32, high: i32) -> i32 {
                low + self.range((high - low + 1) as usize) as i32
            }
        }

        const NUMS: [&str; 8] = ["0", "0", "1", "2", "3", "5", "-1", "10"];
        const MISC: [&str; 5] = ["TB99", "TB52,2", "SO0", "H", ""];
        const SCANS: [&str; 4] = ["FY0", "TB123,1,2,3,4", "TB124,5,6,7,8", "TB23,9,10"];
        const HEADS: [&[u8]; 3] = [b"", b"\x1b\x04", b"\x1b\x04\x1b\x05"];

        let mut rng = Rng(20261217);
        let mut ok_count = 0usize;
        let mut stream = Vec::with_capacity(512);

        for _ in 0..3000 {
            stream.clear();
            stream.extend_from_slice(HEADS[rng.range(HEADS.len())]);
            let count = rng.range(41);
            for _ in 0..count {
                match rng.range(14) {
                    0 => {
                        stream.extend_from_slice(b"FX");
                        let n = 1 + rng.range(3);
                        for i in 0..n {
                            if i > 0 {
                                stream.push(b',');
                            }
                            stream.extend_from_slice(NUMS[rng.range(NUMS.len())].as_bytes());
                        }
                    }
                    1 => {
                        stream.push(b'!');
                        let n = 1 + rng.range(2);
                        for i in 0..n {
                            if i > 0 {
                                stream.push(b',');
                            }
                            stream.extend_from_slice(NUMS[rng.range(NUMS.len())].as_bytes());
                        }
                    }
                    2 => {
                        stream.extend_from_slice(b"TF");
                        let n = 1 + rng.range(2);
                        for i in 0..n {
                            if i > 0 {
                                stream.push(b',');
                            }
                            stream.extend_from_slice(NUMS[rng.range(NUMS.len())].as_bytes());
                        }
                    }
                    3 => {
                        stream.extend_from_slice(b"FC");
                        let n = 1 + rng.range(4);
                        for i in 0..n {
                            if i > 0 {
                                stream.push(b',');
                            }
                            stream.extend_from_slice(NUMS[rng.range(NUMS.len())].as_bytes());
                        }
                    }
                    4 => {
                        stream.extend_from_slice(b"FE");
                        let n = 1 + rng.range(2);
                        for i in 0..n {
                            if i > 0 {
                                stream.push(b',');
                            }
                            stream.extend_from_slice(NUMS[rng.range(NUMS.len())].as_bytes());
                        }
                    }
                    5 => {
                        stream.extend_from_slice(b"FF");
                        let n = [2, 3, 3, 4][rng.range(4)];
                        for i in 0..n {
                            if i > 0 {
                                stream.push(b',');
                            }
                            stream.extend_from_slice(NUMS[rng.range(NUMS.len())].as_bytes());
                        }
                    }
                    6 => stream.extend_from_slice(if rng.range(2) == 0 { b"J1" } else { b"J2" }),
                    7 => {
                        stream.extend_from_slice(b"TJ");
                        stream.extend_from_slice(NUMS[rng.range(NUMS.len())].as_bytes());
                    }
                    8 => stream.extend_from_slice(SCANS[rng.range(SCANS.len())].as_bytes()),
                    9 => {
                        let y = rng.signed(-50, 400);
                        let x = rng.signed(-50, 400);
                        stream.extend_from_slice(format!("M{y},{x}").as_bytes());
                    }
                    10 => stream.extend_from_slice(MISC[rng.range(MISC.len())].as_bytes()),
                    _ => {
                        let y = rng.signed(-50, 400);
                        let x = rng.signed(-50, 400);
                        stream.extend_from_slice(format!("D{y},{x}").as_bytes());
                    }
                }
                stream.push(0x03);
            }

            let motion_ok = observed_motion_settings(&stream).is_ok();
            let scan_ok = scan_stream(&stream).is_ok();
            let index_ok = command_index(&stream).is_ok();
            let rust_ok = motion_ok && scan_ok && index_ok;

            let mut out_ptr: *mut u8 = ptr::null_mut();
            let mut out_len: usize = 0;
            let rc = unsafe {
                cutline_core_verify_scan(stream.as_ptr(), stream.len(), &mut out_ptr, &mut out_len)
            };
            if rust_ok {
                assert_eq!(rc, SCAN_OK);
                assert!(!out_ptr.is_null());
                assert!(out_len >= HEADER_BYTES);
                unsafe { cutline_core_free_buffer(out_ptr, out_len) };
                ok_count += 1;
            } else {
                assert_eq!(rc, SCAN_ERR_UNSUPPORTED);
                assert!(out_ptr.is_null());
            }
        }
        assert!(ok_count > 2000, "expected most random streams to scan cleanly, got {ok_count}");
    }
}
