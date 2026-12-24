//! Hatch fill line generation.
//!
//! The arithmetic order here fixes the exact output coordinates; do not rearrange it or use
//! fused multiply-add. The caller passes cos and sin so that they match Python's.

use std::ptr;
use std::slice;

use crate::studio3_order::cutline_core_studio3_hypot as py_hypot;

pub const OK: i32 = 0;
pub const ERR_NULL_PTR: i32 = 1;
pub const ERR_INVALID: i32 = 2;
pub const ERR_OVERFLOW: i32 = 3;
pub const ERR_INTERNAL: i32 = 4;
pub const ERR_TOO_MANY_LINES: i32 = 5;
pub const ERR_TOO_DETAILED: i32 = 6;
pub const ERR_TOO_MANY_SEGMENTS: i32 = 7;
/// Python's `math.floor` raises for these two row counts.
pub const ERR_ROWS_NAN: i32 = 8;
pub const ERR_ROWS_INFINITE: i32 = 9;

/// Coordinates up to this size cannot overflow a product, so edges outside a scanline's
/// y range can be skipped without changing the result.
const TAME: f64 = 1e100;

#[derive(Clone, Copy)]
struct Edge {
    px: f64,
    py: f64,
    qx: f64,
    qy: f64,
}

struct Scan {
    x_start: f64,
    x_end: f64,
    ts: Vec<f64>,
    /// x of each edge that straddles the scanline, sorted, for the even-odd test.
    xs: Vec<f64>,
    pieces: Vec<(f64, f64)>,
}

impl Scan {
    fn clip(&mut self, edges: &[Edge], y: f64) {
        let (ax, ay, bx, by) = (self.x_start, y, self.x_end, y);
        let dx = bx - ax;
        let dy = by - ay;
        self.ts.clear();
        self.xs.clear();
        self.pieces.clear();
        self.ts.push(0.0);
        for e in edges {
            let ex = e.qx - e.px;
            let ey = e.qy - e.py;
            if (e.py > y) != (e.qy > y) {
                let x = e.px + (y - e.py) / (e.qy - e.py) * (e.qx - e.px);
                if !x.is_nan() {
                    self.xs.push(x);
                }
            }
            let den = dx * ey - dy * ex;
            if den.abs() < 1e-15 {
                continue;
            }
            let wx = e.px - ax;
            let wy = e.py - ay;
            let t = (wx * ey - wy * ex) / den;
            let u = (wx * dy - wy * dx) / den;
            if 0.0 < t && t < 1.0 && 0.0 <= u && u < 1.0 {
                self.ts.push(t);
            }
        }
        self.ts.push(1.0);
        self.ts.sort_unstable_by(f64::total_cmp);
        self.xs.sort_unstable_by(f64::total_cmp);

        for pair in self.ts.windows(2) {
            let (t0, t1) = (pair[0], pair[1]);
            if t1 - t0 < 1e-12 {
                continue;
            }
            let t_mid = 0.5 * (t0 + t1);
            let mx = self.x_start + dx * t_mid;
            // Inside when an odd number of crossings lie to the right of mx.
            let right = self.xs.len() - self.xs.partition_point(|&x| !(mx < x));
            if right % 2 == 0 {
                continue;
            }
            let p0 = self.x_start + dx * t0;
            let p1 = self.x_start + dx * t1;
            match self.pieces.last_mut() {
                // y - y is NaN for a non-finite y, which keeps the pieces apart.
                Some(prev) if py_hypot(p0 - prev.1, y - y) <= 1e-9 => prev.1 = p1,
                _ => self.pieces.push((p0, p1)),
            }
        }
    }
}

/// Segments as (x0, y0, x1, y1).
#[allow(clippy::too_many_arguments)]
fn hatch(
    points: &[f64],
    counts: &[u32],
    spacing: f64,
    cos_a: f64,
    sin_a: f64,
    bidirectional: bool,
    overscan: f64,
    max_items: usize,
    max_edge_rows: usize,
) -> Result<Vec<f64>, i32> {
    let n_points = points.len() / 2;
    let local: Vec<(f64, f64)> = points
        .chunks_exact(2)
        .map(|p| {
            let (x, y) = (p[0], p[1]);
            (x * cos_a + y * sin_a, -x * sin_a + y * cos_a)
        })
        .collect();

    let (mut x0, mut y0) = (f64::INFINITY, f64::INFINITY);
    let (mut x1, mut y1) = (f64::NEG_INFINITY, f64::NEG_INFINITY);
    let mut tame = true;
    for &(x, y) in &local {
        if x < x0 {
            x0 = x;
        }
        if y < y0 {
            y0 = y;
        }
        if x > x1 {
            x1 = x;
        }
        if y > y1 {
            y1 = y;
        }
        tame &= x.abs() <= TAME && y.abs() <= TAME;
    }
    if local.is_empty() {
        return Ok(Vec::new());
    }
    let height = y1 - y0;
    if height <= 0.0 || x1 <= x0 {
        return Ok(Vec::new());
    }

    let quotient = (height / spacing).floor();
    if quotient.is_nan() {
        return Err(ERR_ROWS_NAN);
    }
    if quotient.is_infinite() {
        return Err(ERR_ROWS_INFINITE);
    }
    if quotient > max_items as f64 {
        return Err(ERR_TOO_MANY_LINES);
    }
    let rows = (quotient as usize).max(1);
    if rows.checked_mul(n_points).is_none_or(|n| n > max_edge_rows) {
        return Err(ERR_TOO_DETAILED);
    }

    let mut edges = Vec::with_capacity(n_points);
    let mut first = 0usize;
    for &count in counts {
        let n = count as usize;
        for i in 0..n {
            let (px, py) = local[first + i];
            let (qx, qy) = local[first + (i + 1) % n];
            edges.push(Edge { px, py, qx, qy });
        }
        first += n;
    }
    if tame {
        edges.sort_by(|a, b| a.py.min(a.qy).total_cmp(&b.py.min(b.qy)));
    }

    let start_y = y0 + (height - (rows - 1) as f64 * spacing) / 2.0;
    let mut scan = Scan {
        x_start: x0 - 1.0,
        x_end: x1 + 1.0,
        ts: Vec::new(),
        xs: Vec::new(),
        pieces: Vec::new(),
    };
    // Scanlines only move up, so edges enter and leave the active list once.
    let mut active: Vec<Edge> = Vec::new();
    let mut next = 0usize;
    let mut out = Vec::new();

    for k in 0..rows {
        let y = start_y + k as f64 * spacing;
        if tame {
            while next < edges.len() && edges[next].py.min(edges[next].qy) <= y {
                active.push(edges[next]);
                next += 1;
            }
            active.retain(|e| e.py.max(e.qy) >= y);
            scan.clip(&active, y);
        } else {
            scan.clip(&edges, y);
        }

        if overscan > 0.0 {
            for piece in &mut scan.pieces {
                *piece = (piece.0 - overscan, piece.1 + overscan);
            }
        }
        if bidirectional && k % 2 == 1 {
            scan.pieces.reverse();
            for piece in &mut scan.pieces {
                *piece = (piece.1, piece.0);
            }
        }
        for &(a, b) in &scan.pieces {
            out.extend_from_slice(&[
                a * cos_a - y * sin_a,
                a * sin_a + y * cos_a,
                b * cos_a - y * sin_a,
                b * sin_a + y * cos_a,
            ]);
        }
        if out.len() / 4 > max_items {
            return Err(ERR_TOO_MANY_SEGMENTS);
        }
    }
    Ok(out)
}

/// One hatch angle over closed contours. On success `out_ptr` holds `out_len` bytes of
/// little-endian f64, four per segment, to be freed with `cutline_core_free_buffer`.
///
/// # Safety
///
/// `points` holds `2 * n_points` f64, `counts` holds `n_polys` u32 that sum to `n_points`,
/// and `out_ptr` and `out_len` are writable.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn cutline_core_hatch(
    points: *const f64,
    n_points: usize,
    counts: *const u32,
    n_polys: usize,
    spacing: f64,
    cos_a: f64,
    sin_a: f64,
    bidirectional: u8,
    overscan: f64,
    max_items: usize,
    max_edge_rows: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(ERR_INTERNAL, || unsafe {
        if out_ptr.is_null() || out_len.is_null() {
            return ERR_NULL_PTR;
        }
        *out_ptr = ptr::null_mut();
        *out_len = 0;
        if (points.is_null() && n_points > 0) || (counts.is_null() && n_polys > 0) {
            return ERR_NULL_PTR;
        }
        if n_points > isize::MAX as usize / 16 || n_polys > isize::MAX as usize / 4 {
            return ERR_OVERFLOW;
        }
        if n_points > max_edge_rows {
            return ERR_TOO_DETAILED;
        }
        if !(spacing.is_finite() && spacing > 0.0)
            || !(overscan.is_finite() && overscan >= 0.0)
            || !cos_a.is_finite()
            || !sin_a.is_finite()
        {
            return ERR_INVALID;
        }
        let points = if n_points == 0 { &[] } else { slice::from_raw_parts(points, 2 * n_points) };
        let counts = if n_polys == 0 { &[] } else { slice::from_raw_parts(counts, n_polys) };
        let total = counts.iter().try_fold(0usize, |sum, &c| sum.checked_add(c as usize));
        if total != Some(n_points) || !points.iter().all(|v| v.is_finite()) {
            return ERR_INVALID;
        }
        match hatch(
            points,
            counts,
            spacing,
            cos_a,
            sin_a,
            bidirectional != 0,
            overscan,
            max_items,
            max_edge_rows,
        ) {
            Ok(segments) => {
                let bytes: Box<[u8]> = segments.iter().flat_map(|v| v.to_le_bytes()).collect();
                *out_len = bytes.len();
                *out_ptr = Box::into_raw(bytes) as *mut u8;
                OK
            }
            Err(status) => status,
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const SQUARE: [f64; 8] = [0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0];

    #[test]
    fn hatches_a_square() {
        let out = hatch(&SQUARE, &[4], 5.0, 1.0, 0.0, true, 0.0, 100, 1000).unwrap();
        assert_eq!(out, [0.0, 2.5, 10.0, 2.5, 10.0, 7.5, 0.0, 7.5]);
    }

    #[test]
    fn refuses_bad_input() {
        let mut p = ptr::null_mut();
        let mut len = 0usize;
        let nan = [f64::NAN; 8];
        let counts = [4u32];
        let short = [3u32];
        let call = |points: *const f64, counts: *const u32, spacing: f64, p: &mut *mut u8, len: &mut usize| unsafe {
            cutline_core_hatch(points, 4, counts, 1, spacing, 1.0, 0.0, 0, 0.0, 100, 1000, p, len)
        };
        assert_eq!(call(ptr::null(), counts.as_ptr(), 1.0, &mut p, &mut len), ERR_NULL_PTR);
        assert_eq!(call(nan.as_ptr(), counts.as_ptr(), 1.0, &mut p, &mut len), ERR_INVALID);
        assert_eq!(call(SQUARE.as_ptr(), short.as_ptr(), 1.0, &mut p, &mut len), ERR_INVALID);
        assert_eq!(call(SQUARE.as_ptr(), counts.as_ptr(), 0.0, &mut p, &mut len), ERR_INVALID);
        assert_eq!(call(SQUARE.as_ptr(), counts.as_ptr(), 0.01, &mut p, &mut len), ERR_TOO_MANY_LINES);
        assert!(p.is_null());
    }
}
