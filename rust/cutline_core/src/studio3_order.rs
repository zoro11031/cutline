//! Cut order of a .studio3 document: which subpath the pen cuts next, and where it starts.
//!
//! Mirrors `studio3_derived.cut_order`. Costs are compared exactly, so `py_hypot` follows CPython's
//! `math.hypot` bit for bit; a tie that CPython sees must be a tie here.

use std::slice;

pub const STATUS_OK: i32 = 0;
pub const STATUS_NULL_PTR: i32 = 1;
pub const STATUS_INVALID_INPUT: i32 = 2;
pub const STATUS_NON_FINITE: i32 = 3;
pub const STATUS_INTERNAL: i32 = 4;
pub const STATUS_OVERFLOW: i32 = 5;

const PICK_WEIGHT: f64 = 2.04;
const START_WEIGHT: f64 = 1.79;
const UNITS: f64 = 20.0;

/// `math.hypot(a, b)` as CPython computes it for two finite arguments: scale by a power of two,
/// sum the squares in double-double, and apply one correction step.
pub fn py_hypot(a: f64, b: f64) -> f64 {
    let max = a.abs().max(b.abs());
    if max == 0.0 || !max.is_finite() || max < f64::MIN_POSITIVE {
        return a.hypot(b);
    }
    let e = ((max.to_bits() >> 52) & 0x7ff) as i32 - 1022; // frexp exponent
    if e >= 1023 {
        return 4.0 * py_hypot(a * 0.25, b * 0.25);
    }
    let scale = f64::from_bits(((1023 - e) as u64) << 52); // ldexp(1.0, -e)
    let mut csum = 1.0_f64;
    let mut frac1 = 0.0_f64;
    let mut frac2 = 0.0_f64;
    for v in [a, b] {
        let x = v.abs() * scale;
        let (phi, plo) = dl_mul(x, x);
        let (shi, slo) = dl_fast_sum(csum, phi);
        csum = shi;
        frac1 += plo;
        frac2 += slo;
    }
    let mut h = (csum - 1.0 + (frac1 + frac2)).sqrt();
    let (phi, plo) = dl_mul(-h, h);
    let (shi, slo) = dl_fast_sum(csum, phi);
    csum = shi;
    frac1 += plo;
    frac2 += slo;
    let x = csum - 1.0 + (frac1 + frac2);
    h += x / (2.0 * h);
    h / scale
}

fn dl_mul(x: f64, y: f64) -> (f64, f64) {
    let z = x * y;
    (z, x.mul_add(y, -z))
}

fn dl_fast_sum(a: f64, b: f64) -> (f64, f64) {
    let x = a + b;
    (x, (a - x) + b)
}

/// `math.hypot(a, b)` as CPython computes it, for tests that compare the two.
#[no_mangle]
pub extern "C" fn cutline_core_studio3_hypot(a: f64, b: f64) -> f64 {
    crate::ffi_guard(f64::NAN, || py_hypot(a, b))
}

/// Cutter units as `studio3_derived.cu` rounds them: an f32 multiply, then round half up.
fn cutter_units(v: f64) -> i64 {
    let scaled = ((v as f32) as f64 * UNITS) as f32;
    (scaled as f64 + 0.5).floor() as i64
}

/// Pairs (i, j) with subpath i closed, area[j] < area[i] and j's box inside i's box. Each pair is
/// written as three u32: i, j, and a flag word (bit 0: inside with a margin of 1e-3, bit 1: inside
/// with no margin). Returns the number of pairs, which may exceed `cap` (only `cap` are written),
/// or a negative status.
///
/// # Safety
///
/// `boxes` holds 4 f64 (min x, min y, max x, max y) per subpath, `closed` one byte and `area` one f64
/// per subpath, and `out` has room for `3 * cap` u32.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_studio3_box_pairs(
    boxes: *const f64,
    closed: *const u8,
    area: *const f64,
    n: usize,
    out: *mut u32,
    cap: usize,
) -> i64 {
    crate::ffi_guard(-(STATUS_INTERNAL as i64), || unsafe {
        if n == 0 {
            return 0;
        }
        if boxes.is_null() || closed.is_null() || area.is_null() || (out.is_null() && cap > 0) {
            return -(STATUS_NULL_PTR as i64);
        }
        let Some(box_len) = n.checked_mul(4) else {
            return -(STATUS_OVERFLOW as i64);
        };
        if cap.checked_mul(3).is_none() || (cap > 0 && cap > isize::MAX as usize / 12) {
            return -(STATUS_OVERFLOW as i64);
        }
        let boxes = slice::from_raw_parts(boxes, box_len);
        let closed = slice::from_raw_parts(closed, n);
        let area = slice::from_raw_parts(area, n);
        let mut count = 0usize;
        for i in 0..n {
            if closed[i] == 0 {
                continue;
            }
            let a = &boxes[4 * i..4 * i + 4];
            for j in 0..n {
                if j == i || !(area[j] < area[i]) {
                    continue;
                }
                let b = &boxes[4 * j..4 * j + 4];
                let inside = |m: f64| a[0] - m <= b[0] && a[1] - m <= b[1] && b[2] <= a[2] + m && b[3] <= a[3] + m;
                if !inside(1e-3) {
                    continue;
                }
                let flag = 1 | if inside(0.0) { 2 } else { 0 };
                if count < cap {
                    *out.add(3 * count) = i as u32;
                    *out.add(3 * count + 1) = j as u32;
                    *out.add(3 * count + 2) = flag;
                }
                count += 1;
            }
        }
        count as i64
    })
}

/// `studio3_derived._inside` with eps = 1e-3: whether the point is within eps of an edge of the polygon,
/// or inside it by the even-odd rule. Float operations follow the Python source in order.
fn point_in_polygon(x: f64, y: f64, poly_x: &[f64], poly_y: &[f64]) -> bool {
    const EPS: f64 = 1e-3;
    let m = poly_x.len();
    let mut c = false;
    for i in 0..m {
        let k = if i + 1 == m { 0 } else { i + 1 };
        let (x1, y1, x2, y2) = (poly_x[i], poly_y[i], poly_x[k], poly_y[k]);
        let l2 = (x2 - x1) * (x2 - x1) + (y2 - y1) * (y2 - y1);
        let t = if l2 == 0.0 {
            0.0
        } else {
            let u = ((x - x1) * (x2 - x1) + (y - y1) * (y2 - y1)) / l2;
            let lo = if u < 1.0 { u } else { 1.0 };
            if lo > 0.0 { lo } else { 0.0 }
        };
        if py_hypot(x - x1 - t * (x2 - x1), y - y1 - t * (y2 - y1)) < EPS {
            return true;
        }
        if (y1 > y) != (y2 > y) && x < x1 + (y - y1) * (x2 - x1) / (y2 - y1) {
            c = !c;
        }
    }
    c
}

/// For each pair (outer, inner) of polygons, whether every vertex of the inner one is inside the outer
/// one (`studio3_derived`'s old `_encloses`). Polygon p has vertices `pstart[p]..pstart[p + 1]` of
/// `xs`/`ys`. Writes 1 or 0 per pair to `out`. Returns a status.
///
/// # Safety
///
/// `pstart` holds `n + 1` offsets, `xs` and `ys` `pstart[n]` values, `outer` and `inner` `m` indices
/// below `n`, and `out` `m` bytes.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_studio3_encloses(
    n: usize,
    pstart: *const usize,
    xs: *const f64,
    ys: *const f64,
    m: usize,
    outer: *const u32,
    inner: *const u32,
    out: *mut u8,
) -> i32 {
    crate::ffi_guard(STATUS_INTERNAL, || unsafe {
        if m == 0 {
            return STATUS_OK;
        }
        if pstart.is_null() || outer.is_null() || inner.is_null() || out.is_null() {
            return STATUS_NULL_PTR;
        }
        if n >= isize::MAX as usize / 64 || m >= isize::MAX as usize / 64 {
            return STATUS_OVERFLOW;
        }
        let pstart = slice::from_raw_parts(pstart, n + 1);
        if pstart[0] != 0 || pstart.windows(2).any(|w| w[1] < w[0]) {
            return STATUS_INVALID_INPUT;
        }
        let total = pstart[n];
        if total > isize::MAX as usize / std::mem::size_of::<f64>() {
            return STATUS_OVERFLOW;
        }
        if total > 0 && (xs.is_null() || ys.is_null()) {
            return STATUS_NULL_PTR;
        }
        let xs = if total > 0 { slice::from_raw_parts(xs, total) } else { &[] };
        let ys = if total > 0 { slice::from_raw_parts(ys, total) } else { &[] };
        let outer = slice::from_raw_parts(outer, m);
        let inner = slice::from_raw_parts(inner, m);
        let out = slice::from_raw_parts_mut(out, m);
        if xs.iter().chain(ys.iter()).any(|v| !v.is_finite()) {
            return STATUS_NON_FINITE;
        }
        if outer.iter().chain(inner.iter()).any(|&p| p as usize >= n) {
            return STATUS_INVALID_INPUT;
        }
        for k in 0..m {
            let (o, i) = (outer[k] as usize, inner[k] as usize);
            let (ox, oy) = (&xs[pstart[o]..pstart[o + 1]], &ys[pstart[o]..pstart[o + 1]]);
            let all_in = (pstart[i]..pstart[i + 1]).all(|v| point_in_polygon(xs[v], ys[v], ox, oy));
            out[k] = all_in as u8;
        }
        STATUS_OK
    })
}

struct Pen<'a> {
    done: Vec<bool>,
    blocked: Vec<usize>,
    unblocks: Vec<Vec<u32>>,
    ready: Vec<u32>,
    ready_at: Vec<usize>,
    out_index: &'a mut [u32],
    out_start: &'a mut [i32],
    count: usize,
    px: f64,
    py: f64,
}

impl Pen<'_> {
    /// Cut subpath i from start k: record it, release what waited on it, and leave the pen where it ends.
    fn cut(&mut self, w: &Walk, i: usize, k: i32) {
        self.done[i] = true;
        let at = self.ready_at[i];
        if at != usize::MAX {
            self.ready.swap_remove(at);
            if at < self.ready.len() {
                self.ready_at[self.ready[at] as usize] = at;
            }
            self.ready_at[i] = usize::MAX;
        }
        for &j in &self.unblocks[i] {
            self.blocked[j as usize] -= 1;
            if self.blocked[j as usize] == 0 {
                self.ready_at[j as usize] = self.ready.len();
                self.ready.push(j);
            }
        }
        self.out_index[self.count] = i as u32;
        self.out_start[self.count] = k;
        self.count += 1;
        let r = w.verts(i);
        let v = if w.closed[i] != 0 {
            r.start + k as usize
        } else if k < 0 {
            r.start
        } else {
            r.end - 1
        };
        self.px = w.xs[v];
        self.py = w.ys[v];
    }
}

struct Walk<'a> {
    closed: &'a [u8],
    vstart: &'a [usize],
    xs: &'a [f64],
    ys: &'a [f64],
    cux: Vec<i64>,
    cuy: Vec<i64>,
    cw: Vec<bool>,
    bbox: Vec<[f64; 4]>,
}

impl Walk<'_> {
    fn verts(&self, i: usize) -> std::ops::Range<usize> {
        self.vstart[i]..self.vstart[i + 1]
    }

    /// (cost, start) of subpath i from the pen: for a closed subpath the vertex index within it, chosen
    /// at weight w, costed at the pick weight; for an open one 0, or -1 for its last vertex.
    fn reach(&self, i: usize, px: f64, py: f64, w: f64) -> (f64, i32) {
        let r = self.verts(i);
        if self.closed[i] != 0 {
            let mut best: Option<(f64, std::cmp::Reverse<i64>, i64, usize)> = None;
            let cw = self.cw[i];
            for v in r.clone() {
                let c = py_hypot(self.xs[v] - px, w * (self.ys[v] - py));
                let cx = self.cux[v];
                let cy = std::cmp::Reverse(self.cuy[v]);
                let better = match best {
                    None => true,
                    Some(b) => {
                        if (c, cy) != (b.0, b.1) {
                            (c, cy) < (b.0, b.1)
                        } else if cw {
                            std::cmp::Reverse(cx) < std::cmp::Reverse(b.2)
                        } else {
                            cx < b.2
                        }
                    }
                };
                if better {
                    best = Some((c, cy, cx, v));
                }
            }
            let v = best.unwrap().3;
            let cost = py_hypot(self.xs[v] - px, PICK_WEIGHT * (self.ys[v] - py));
            (cost, (v - r.start) as i32)
        } else {
            let (f, l) = (r.start, r.end - 1);
            let last = py_hypot(self.xs[l] - px, PICK_WEIGHT * (self.ys[l] - py));
            let first = py_hypot(self.xs[f] - px, PICK_WEIGHT * (self.ys[f] - py));
            if last < first {
                (last, -1)
            } else {
                (first, 0)
            }
        }
    }

    /// (cost, index, start) of the cheapest candidate, the lowest index on a tie. A candidate whose box
    /// is already farther than the best cost found (shaved below float rounding) is not scored.
    fn nearest(&self, cands: &[u32], px: f64, py: f64) -> (f64, usize, i32) {
        let mut best: Option<(f64, usize, i32)> = None;
        for &c in cands {
            let i = c as usize;
            if let Some(b) = best {
                let [x0, y0, x1, y1] = self.bbox[i];
                let dx = if px < x0 { x0 - px } else if px > x1 { px - x1 } else { 0.0 };
                let dy = if py < y0 { y0 - py } else if py > y1 { py - y1 } else { 0.0 };
                if dx.hypot(START_WEIGHT * dy) * (1.0 - 1e-9) > b.0 {
                    continue;
                }
            }
            let (cost, k) = self.reach(i, px, py, START_WEIGHT);
            if best.map_or(true, |b| (cost, i) < (b.0, b.1)) {
                best = Some((cost, i, k));
            }
        }
        best.unwrap()
    }
}

/// The pen's walk over the subpaths. Subpath i has vertices `vstart[i]..vstart[i + 1]` of `xs`/`ys`
/// (anchors in page mm, already rounded to f32). `waits` and `loose` are CSR lists (offsets of n + 1
/// entries, then indices): the subpaths that must be cut before i, and those cut first when i is
/// picked. Writes the subpath cut at each step to `out_index` and its start to `out_start`.
///
/// # Safety
///
/// Every pointer is valid for the lengths implied by `n`, `vstart[n]` and the offset arrays, and
/// `out_index` and `out_start` for `n` elements.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_studio3_walk(
    n: usize,
    closed: *const u8,
    vstart: *const usize,
    xs: *const f64,
    ys: *const f64,
    waits_off: *const usize,
    waits: *const u32,
    loose_off: *const usize,
    loose: *const u32,
    out_index: *mut u32,
    out_start: *mut i32,
) -> i32 {
    crate::ffi_guard(STATUS_INTERNAL, || unsafe {
        if n == 0 {
            return STATUS_OK;
        }
        if closed.is_null() || vstart.is_null() || xs.is_null() || ys.is_null() || waits_off.is_null()
            || loose_off.is_null() || out_index.is_null() || out_start.is_null()
        {
            return STATUS_NULL_PTR;
        }
        if n >= isize::MAX as usize / 64 {
            return STATUS_OVERFLOW;
        }
        let vstart = slice::from_raw_parts(vstart, n + 1);
        let waits_off = slice::from_raw_parts(waits_off, n + 1);
        let loose_off = slice::from_raw_parts(loose_off, n + 1);
        if vstart[0] != 0
            || waits_off[0] != 0
            || loose_off[0] != 0
            || vstart.windows(2).any(|w| w[1] <= w[0])
            || waits_off.windows(2).any(|w| w[1] < w[0])
            || loose_off.windows(2).any(|w| w[1] < w[0])
        {
            return STATUS_INVALID_INPUT;
        }
        let total = vstart[n];
        let waits_len = waits_off[n];
        let loose_len = loose_off[n];
        if total > isize::MAX as usize / std::mem::size_of::<f64>()
            || waits_len > isize::MAX as usize / std::mem::size_of::<u32>()
            || loose_len > isize::MAX as usize / std::mem::size_of::<u32>()
        {
            return STATUS_OVERFLOW;
        }
        if (waits_len > 0 && waits.is_null()) || (loose_len > 0 && loose.is_null()) {
            return STATUS_NULL_PTR;
        }
        let closed = slice::from_raw_parts(closed, n);
        let xs = slice::from_raw_parts(xs, total);
        let ys = slice::from_raw_parts(ys, total);
        let waits = if waits_len > 0 { slice::from_raw_parts(waits, waits_len) } else { &[] };
        let loose = if loose_len > 0 { slice::from_raw_parts(loose, loose_len) } else { &[] };
        let out_index = slice::from_raw_parts_mut(out_index, n);
        let out_start = slice::from_raw_parts_mut(out_start, n);
        if xs.iter().chain(ys.iter()).any(|v| !v.is_finite()) {
            return STATUS_NON_FINITE;
        }
        if waits.iter().chain(loose.iter()).any(|&j| j as usize >= n) {
            return STATUS_INVALID_INPUT;
        }
        if (0..n).any(|i| loose[loose_off[i]..loose_off[i + 1]].iter().any(|&j| j as usize == i)) {
            return STATUS_INVALID_INPUT;
        }

        let mut w = Walk {
            closed,
            vstart,
            xs,
            ys,
            cux: xs.iter().map(|&v| cutter_units(v)).collect(),
            cuy: ys.iter().map(|&v| cutter_units(v)).collect(),
            cw: Vec::with_capacity(n),
            bbox: Vec::with_capacity(n),
        };
        for i in 0..n {
            let r = w.verts(i);
            let m = r.len();
            let mut sum = 0.0_f64;
            let (mut x0, mut y0, mut x1, mut y1) = (f64::INFINITY, f64::INFINITY, f64::NEG_INFINITY, f64::NEG_INFINITY);
            for k in 0..m {
                let (a, b) = (r.start + k, r.start + (k + 1) % m);
                sum += xs[a] * ys[b] - xs[b] * ys[a];
                x0 = x0.min(xs[a]);
                y0 = y0.min(ys[a]);
                x1 = x1.max(xs[a]);
                y1 = y1.max(ys[a]);
            }
            w.cw.push(closed[i] != 0 && sum > 0.0);
            w.bbox.push([x0, y0, x1, y1]);
        }

        let blocked: Vec<usize> = (0..n).map(|i| waits_off[i + 1] - waits_off[i]).collect();
        let mut unblocks: Vec<Vec<u32>> = vec![Vec::new(); n];
        for i in 0..n {
            for &j in &waits[waits_off[i]..waits_off[i + 1]] {
                unblocks[j as usize].push(i as u32);
            }
        }
        let ready: Vec<u32> = (0..n as u32).filter(|&i| blocked[i as usize] == 0).collect();
        let mut ready_at: Vec<usize> = vec![usize::MAX; n];
        for (at, &i) in ready.iter().enumerate() {
            ready_at[i as usize] = at;
        }
        let mut pen = Pen { done: vec![false; n], blocked, unblocks, ready, ready_at,
                            out_index, out_start, count: 0, px: 0.0, py: 0.0 };

        while pen.count < n {
            if pen.ready.is_empty() {
                return STATUS_INVALID_INPUT; // a cycle in `waits`
            }
            let (_, i, mut k) = w.nearest(&pen.ready, pen.px, pen.py);
            loop {
                let pend: Vec<u32> = loose[loose_off[i]..loose_off[i + 1]]
                    .iter()
                    .copied()
                    .filter(|&j| !pen.done[j as usize] && pen.blocked[j as usize] == 0)
                    .collect();
                if pend.is_empty() {
                    break;
                }
                let (_, j, kj) = w.nearest(&pend, pen.px, pen.py);
                pen.cut(&w, j, kj);
                k = w.reach(i, pen.px, pen.py, PICK_WEIGHT).1;
            }
            pen.cut(&w, i, k);
        }
        STATUS_OK
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hypot_of_a_pythagorean_pair_is_exact() {
        assert_eq!(py_hypot(3.0, 4.0), 5.0);
        assert_eq!(py_hypot(0.0, -2.5), 2.5);
        assert_eq!(py_hypot(0.0, 0.0), 0.0);
    }

    #[test]
    fn polygon_membership_counts_the_boundary_as_inside() {
        let (px, py) = ([0.0, 10.0, 10.0, 0.0], [0.0, 0.0, 10.0, 10.0]);
        assert!(point_in_polygon(5.0, 5.0, &px, &py));
        assert!(point_in_polygon(10.0, 5.0, &px, &py));
        assert!(point_in_polygon(10.0005, 5.0, &px, &py));
        assert!(!point_in_polygon(10.01, 5.0, &px, &py));
        assert!(!point_in_polygon(-1.0, 5.0, &px, &py));
    }

    #[test]
    fn encloses_checks_every_vertex_and_validates() {
        let pstart = [0usize, 4, 8, 12];
        let xs = [0.0, 10.0, 10.0, 0.0, 2.0, 4.0, 4.0, 2.0, 5.0, 15.0, 15.0, 5.0];
        let ys = [0.0, 0.0, 10.0, 10.0, 2.0, 2.0, 4.0, 4.0, 5.0, 5.0, 15.0, 15.0];
        let (outer, inner, mut out) = ([0u32, 0, 1], [1u32, 2, 0], [9u8; 3]);
        let run = |outer: &[u32], inner: &[u32], out: &mut [u8]| unsafe {
            cutline_core_studio3_encloses(3, pstart.as_ptr(), xs.as_ptr(), ys.as_ptr(), outer.len(),
                                          outer.as_ptr(), inner.as_ptr(), out.as_mut_ptr())
        };
        assert_eq!(run(&outer, &inner, &mut out), STATUS_OK);
        assert_eq!(out, [1, 0, 0]);
        assert_eq!(run(&[3], &[0], &mut out), STATUS_INVALID_INPUT);
        let bad = [f64::NAN; 12];
        let status = unsafe {
            cutline_core_studio3_encloses(3, pstart.as_ptr(), bad.as_ptr(), ys.as_ptr(), 1, outer.as_ptr(),
                                          inner.as_ptr(), out.as_mut_ptr())
        };
        assert_eq!(status, STATUS_NON_FINITE);
    }

    #[test]
    fn cutter_units_round_half_up() {
        assert_eq!(cutter_units(283.92499), 5679);
        assert_eq!(cutter_units(0.024), 0);
        assert_eq!(cutter_units(0.025), 1);
    }

    #[test]
    fn two_squares_are_cut_nearest_first() {
        let closed = [1u8, 1];
        let vstart = [0usize, 4, 8];
        let xs = [50.0, 60.0, 60.0, 50.0, 10.0, 20.0, 20.0, 10.0];
        let ys = [50.0, 50.0, 60.0, 60.0, 10.0, 10.0, 20.0, 20.0];
        let off = [0usize, 0, 0];
        let (mut idx, mut st) = ([0u32; 2], [0i32; 2]);
        let status = unsafe {
            cutline_core_studio3_walk(2, closed.as_ptr(), vstart.as_ptr(), xs.as_ptr(), ys.as_ptr(), off.as_ptr(),
                                      std::ptr::null(), off.as_ptr(), std::ptr::null(), idx.as_mut_ptr(), st.as_mut_ptr())
        };
        assert_eq!(status, STATUS_OK);
        assert_eq!(idx, [1, 0]);
    }

    #[test]
    fn hypot_handles_large_finite_exponents() {
        let h = py_hypot(5e307, 1e308);
        assert!(h.is_finite(), "expected finite hypot, got {h}");
        assert!((h - 5e307_f64.hypot(1e308)).abs() / h < 1e-15);
        assert_eq!(py_hypot(f64::MAX, 0.0), f64::MAX);
    }

    #[test]
    fn walk_rejects_self_reference_in_loose() {
        let closed = [1u8, 1];
        let vstart = [0usize, 4, 8];
        let xs = [0.0, 10.0, 10.0, 0.0, 20.0, 30.0, 30.0, 20.0];
        let ys = [0.0, 0.0, 10.0, 10.0, 0.0, 0.0, 10.0, 10.0];
        let waits_off = [0usize, 0, 0];
        let loose_off = [0usize, 1, 1];
        let loose = [0u32];
        let (mut idx, mut st) = ([0u32; 2], [0i32; 2]);
        let status = unsafe {
            cutline_core_studio3_walk(
                2,
                closed.as_ptr(),
                vstart.as_ptr(),
                xs.as_ptr(),
                ys.as_ptr(),
                waits_off.as_ptr(),
                std::ptr::null(),
                loose_off.as_ptr(),
                loose.as_ptr(),
                idx.as_mut_ptr(),
                st.as_mut_ptr(),
            )
        };
        assert_eq!(status, STATUS_INVALID_INPUT);
    }

    #[test]
    fn encloses_and_walk_validate_offsets_and_overflow() {
        let mut out = [0u8; 1];
        let outer = [0u32];
        let inner = [0u32];
        let bad_pstart = [0usize, usize::MAX];
        let status = unsafe {
            cutline_core_studio3_encloses(
                1,
                bad_pstart.as_ptr(),
                std::ptr::null(),
                std::ptr::null(),
                1,
                outer.as_ptr(),
                inner.as_ptr(),
                out.as_mut_ptr(),
            )
        };
        assert_eq!(status, STATUS_OVERFLOW);

        let closed = [1u8, 1];
        let non_mono_vstart = [0usize, 5, 3];
        let off = [0usize, 0, 0];
        let xs = [0.0; 5];
        let ys = [0.0; 5];
        let (mut idx, mut st) = ([0u32; 2], [0i32; 2]);
        let status = unsafe {
            cutline_core_studio3_walk(
                2,
                closed.as_ptr(),
                non_mono_vstart.as_ptr(),
                xs.as_ptr(),
                ys.as_ptr(),
                off.as_ptr(),
                std::ptr::null(),
                off.as_ptr(),
                std::ptr::null(),
                idx.as_mut_ptr(),
                st.as_mut_ptr(),
            )
        };
        assert_eq!(status, STATUS_INVALID_INPUT);

        let overflow_vstart = [0usize, usize::MAX / 4, usize::MAX / 2];
        let status = unsafe {
            cutline_core_studio3_walk(
                2,
                closed.as_ptr(),
                overflow_vstart.as_ptr(),
                xs.as_ptr(),
                ys.as_ptr(),
                off.as_ptr(),
                std::ptr::null(),
                off.as_ptr(),
                std::ptr::null(),
                idx.as_mut_ptr(),
                st.as_mut_ptr(),
            )
        };
        assert_eq!(status, STATUS_OVERFLOW);
    }

    #[test]
    fn reach_handles_i64_min_without_overflow() {
        let w = Walk {
            closed: &[1],
            vstart: &[0, 2],
            xs: &[0.0, 0.0],
            ys: &[0.0, 0.0],
            cux: vec![i64::MIN, 0],
            cuy: vec![i64::MIN, i64::MIN],
            cw: vec![true],
            bbox: vec![[0.0, 0.0, 0.0, 0.0]],
        };
        let (cost, start) = w.reach(0, 0.0, 0.0, START_WEIGHT);
        assert_eq!(cost, 0.0);
        // cw=true prefers larger x (0 > i64::MIN), so vertex index 1.
        assert_eq!(start, 1);
    }
}
