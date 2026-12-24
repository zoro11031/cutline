//! Cut order of a .studio3 document (which subpath the pen cuts next, and where it starts) and the
//! cut commands Studio derives from it.
//!
//! Sample numbers refer to tests/fixtures/studio3/studio5/. The rules:
//!
//! - A zero-length subpath is not cut (18). shortcut: judged on the rounded cutter units; whether one
//!   on the page is also dropped, or only one off the page as in 18, is unsampled.
//! - A closed subpath waits until every subpath wholly inside it (of any shape) is cut (15, 16). An
//!   island inside a hole waits like any other content: its container's hole is cut after it (39).
//! - From the pen at (0, 0) Studio repeatedly picks the cheapest-to-reach subpath that is not waiting,
//!   in document order on a tie. Before cutting it, it cuts nearest-first any subpath that lies inside
//!   its bounding box without being wholly inside it (probes 27 and 28 rule out a vertex-inside or
//!   centroid-inside rule). If it cut any, it chooses the picked one's start again from the pen with the
//!   pick weight (probes 29-35). The pen rests where the last cut ended.
//!
//! Exact on 42 of 43 samples (20 documents Studio saved, 23 probes it re-saved). The exception is 19,
//! where Studio keeps the start the octagon had when picked: ten probes, including its own cluster
//! entered the same way (35), choose again, and the cause was not found (cutline#5).
//!
//! Costs are compared exactly, so `py_hypot` follows CPython's `math.hypot` bit for bit. Squared
//! distances only rule out candidates that cannot win.

use std::cmp::Reverse;
use std::io::Write;
use std::ptr;

use crate::studio3_doc::{
    controls, polyline, quantize, validate_shape, QuantSubpath, QuantVertex, STATUS_INTERNAL, STATUS_NULL_PTR,
    STATUS_OK, STATUS_OVERFLOW,
};

// Two weights on page y (the feed axis), measured separately (cutline#5).

/// Chooses which subpath is cut next, a picked subpath's start once something has been cut before it,
/// and an open path's starting end. Ladder probes re-saved by Studio put the crossover between 2.0 and
/// 2.05 on the main geometry; probe 35 (19's cluster turned 180 degrees, entered as in 19) needs at least
/// 2.03; the fixtures allow 2.03 to 2.09. Probes 42 and 43 (one line, both vertex orders) start at the
/// end only a weight above 1.9 prefers; fixture 13 caps it near 2.4.
const PICK_WEIGHT: f64 = 2.04;
/// Chooses where a closed subpath starts: sample 15's 120-gon starts where only 1.711 to 1.826 put it.
const START_WEIGHT: f64 = 1.79;
const UNITS: f64 = 20.0;
/// A point this close to a boundary (mm) counts as inside (16: the circle touches its rectangle).
const INSIDE_EPS: f64 = 1e-3;
/// Most pairs in one E command (15: the 120-gon's E is split 21+21+21+21+21+15).
const E_MAX_PAIRS: usize = 21;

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

/// Cutter units: an f32 multiply, then round half up (02: 283.92499 * 20 -> 5678.5 -> 5679).
fn cutter_units(v: f64) -> Result<i64, i32> {
    let scaled = ((v as f32) as f64 * UNITS) as f32;
    let units = (scaled as f64 + 0.5).floor();
    if units.abs() < 9e18 {
        Ok(units as i64)
    } else {
        Err(-STATUS_OVERFLOW)
    }
}

/// Whether the point is within `INSIDE_EPS` of an edge of the polygon, or inside it by the even-odd
/// rule. The order of the float operations is part of the result.
fn point_in_polygon((x, y): (f64, f64), poly: &[(f64, f64)]) -> bool {
    const EPS2: f64 = INSIDE_EPS * INSIDE_EPS;
    let mut c = false;
    for (i, &(x1, y1)) in poly.iter().enumerate() {
        let (x2, y2) = poly[if i + 1 == poly.len() { 0 } else { i + 1 }];
        let l2 = (x2 - x1) * (x2 - x1) + (y2 - y1) * (y2 - y1);
        let t = if l2 == 0.0 {
            0.0
        } else {
            let u = ((x - x1) * (x2 - x1) + (y - y1) * (y2 - y1)) / l2;
            let lo = if u < 1.0 { u } else { 1.0 };
            if lo > 0.0 { lo } else { 0.0 }
        };
        let (dx, dy) = (x - x1 - t * (x2 - x1), y - y1 - t * (y2 - y1));
        let d2 = dx * dx + dy * dy;
        if !(d2 > EPS2 * (1.0 + 1e-9)) && py_hypot(dx, dy) < INSIDE_EPS {
            return true;
        }
        if (y1 > y) != (y2 > y) && x < x1 + (y - y1) * (x2 - x1) / (y2 - y1) {
            c = !c;
        }
    }
    c
}

/// Area of a closed polyline. CPython 3.12 and later add floats with a running correction, and equal
/// areas decide which subpath waits, so this adds the same way.
fn area(points: &[(f64, f64)]) -> f64 {
    let (mut sum, mut low) = (0.0_f64, 0.0_f64);
    for (i, a) in points.iter().enumerate() {
        let b = points[if i + 1 == points.len() { 0 } else { i + 1 }];
        let v = a.0 * b.1 - b.0 * a.1;
        let t = sum + v;
        low += if sum.abs() >= v.abs() { (sum - t) + v } else { (v - t) + sum };
        sum = t;
    }
    (if low != 0.0 && low.is_finite() { sum + low } else { sum }).abs() / 2.0
}

fn bbox(points: impl Iterator<Item = (f64, f64)>) -> [f64; 4] {
    points.fold([f64::INFINITY, f64::INFINITY, f64::NEG_INFINITY, f64::NEG_INFINITY], |b, (x, y)| {
        [b[0].min(x), b[1].min(y), b[2].max(x), b[3].max(y)]
    })
}

/// For each subpath, the ones that must be cut before it and the ones cut first when it is picked.
fn dependencies(subs: &[&QuantSubpath]) -> (Vec<Vec<u32>>, Vec<Vec<u32>>) {
    let outlines: Vec<Vec<(f64, f64)>> = subs
        .iter()
        .map(|s| {
            let mut pts = Vec::with_capacity(s.verts.len() + 1);
            polyline(s, 16, |x, y| pts.push((x, y)));
            pts
        })
        .collect();
    let areas: Vec<f64> = subs.iter().zip(&outlines).map(|(s, o)| if s.closed { area(o) } else { 0.0 }).collect();
    let boxes: Vec<[f64; 4]> = outlines.iter().map(|o| bbox(o.iter().copied())).collect();
    let n = subs.len();
    let (mut waits, mut loose) = (vec![Vec::new(); n], vec![Vec::new(); n]);
    for i in (0..n).filter(|&i| subs[i].closed) {
        let a = boxes[i];
        for j in 0..n {
            let b = boxes[j];
            let inside = |m: f64| a[0] - m <= b[0] && a[1] - m <= b[1] && b[2] <= a[2] + m && b[3] <= a[3] + m;
            // A subpath wholly inside another lies inside its box, give or take the boundary tolerance,
            // so the box test rules most pairs out first.
            if !(areas[j] < areas[i]) || !inside(INSIDE_EPS) {
                continue;
            }
            if outlines[j].iter().all(|&p| point_in_polygon(p, &outlines[i])) {
                waits[i].push(j as u32);
            } else if inside(0.0) {
                loose[i].push(j as u32);
            }
        }
    }
    (waits, loose)
}

/// What the walk needs of one subpath. Vertices stay in page mm as stored (f32): rounding them to cutter
/// units turns exact ties into false preferences (17, 18).
struct Target<'a> {
    closed: bool,
    verts: &'a [QuantVertex],
    clockwise: bool,
    bbox: [f64; 4],
}

impl Target<'_> {
    fn new(sub: &QuantSubpath) -> Target<'_> {
        let vs = &sub.verts;
        // shortcut: winding from the anchors only (handles ignored; zero area counts as counterclockwise);
        // a tie on a curve-only or self-intersecting subpath is unsampled
        let mut sum = 0.0_f64;
        for (i, a) in vs.iter().enumerate() {
            let b = &vs[(i + 1) % vs.len()];
            sum += a.x * b.y - b.x * a.y;
        }
        Target { closed: sub.closed, verts: vs, clockwise: sum > 0.0, bbox: bbox(vs.iter().map(|v| (v.x, v.y))) }
    }

    fn cost(&self, k: usize, pen: (f64, f64)) -> f64 {
        py_hypot(self.verts[k].x - pen.0, PICK_WEIGHT * (self.verts[k].y - pen.1))
    }

    /// (cost, start) from the pen. Closed: the cheapest vertex by weight w, costed at the pick weight; on an
    /// exact tie the larger y, then the larger x if the subpath winds clockwise (y down), else the smaller x
    /// (13, 16 and probes 36-41). Open: 0, or -1 when its last vertex is the cheaper end (11, 13, 15).
    fn reach(&self, pen: (f64, f64), w: f64) -> (f64, i32) {
        if !self.closed {
            let (last, first) = (self.cost(self.verts.len() - 1, pen), self.cost(0, pen));
            return if last < first { (last, -1) } else { (first, 0) };
        }
        let square = |v: &QuantVertex| {
            let (dx, dy) = (v.x - pen.0, w * (v.y - pen.1));
            dx * dx + dy * dy
        };
        let least = self.verts.iter().map(square).fold(f64::INFINITY, f64::min);
        // Wider than the rounding of the squares, so every vertex that could be cheapest is compared exactly.
        let limit = least * (1.0 + 1e-12) + f64::MIN_POSITIVE;
        let units = |v: f64| cutter_units(v).unwrap_or(i64::MAX);
        let mut best: Option<((f64, Reverse<i64>, i64), usize)> = None;
        for (k, v) in self.verts.iter().enumerate() {
            if square(v) > limit {
                continue;
            }
            let x = units(v.x);
            let key = (py_hypot(v.x - pen.0, w * (v.y - pen.1)), Reverse(units(v.y)), if self.clockwise { -x } else { x });
            if best.map_or(true, |b| key < b.0) {
                best = Some((key, k));
            }
        }
        let k = best.unwrap().1;
        (self.cost(k, pen), k as i32)
    }

    /// Square of a lower bound on the cost from the pen: the distance to the box at the smaller weight.
    fn least_square(&self, pen: (f64, f64)) -> f64 {
        let [x0, y0, x1, y1] = self.bbox;
        let dx = (x0 - pen.0).max(pen.0 - x1).max(0.0);
        let dy = START_WEIGHT * (y0 - pen.1).max(pen.1 - y1).max(0.0);
        dx * dx + dy * dy
    }
}

/// (index, start) of the cheapest candidate, the lowest index on a tie. The one with the nearest box is
/// scored first; a candidate whose box is farther than the best cost found is not scored.
fn nearest(targets: &[Target], cands: &[u32], pen: (f64, f64), bounds: &mut Vec<f64>) -> (usize, i32) {
    bounds.clear();
    bounds.extend(cands.iter().map(|&c| targets[c as usize].least_square(pen)));
    let mut first = 0;
    for (at, &b) in bounds.iter().enumerate() {
        if b < bounds[first] {
            first = at;
        }
    }
    let i = cands[first] as usize;
    let (cost, k) = targets[i].reach(pen, START_WEIGHT);
    let mut best = (cost, i, k);
    for (&c, &bound) in cands.iter().zip(bounds.iter()) {
        let i = c as usize;
        if bound * (1.0 - 1e-9) > best.0 * best.0 || i == best.1 {
            continue;
        }
        let (cost, k) = targets[i].reach(pen, START_WEIGHT);
        if (cost, i) < (best.0, best.1) {
            best = (cost, i, k);
        }
    }
    (best.1, best.2)
}

struct Pen<'a> {
    targets: &'a [Target<'a>],
    done: Vec<bool>,
    blocked: Vec<usize>,
    unblocks: Vec<Vec<u32>>,
    ready: Vec<u32>,
    ready_at: Vec<usize>,
    order: Vec<(u32, i32)>,
    at: (f64, f64),
}

impl Pen<'_> {
    /// Cut subpath i from start k: record it, release what waited on it, and leave the pen where it ends.
    fn cut(&mut self, i: usize, k: i32) {
        self.done[i] = true;
        let at = self.ready_at[i];
        self.ready.swap_remove(at);
        if let Some(&moved) = self.ready.get(at) {
            self.ready_at[moved as usize] = at;
        }
        for &j in &self.unblocks[i] {
            self.blocked[j as usize] -= 1;
            if self.blocked[j as usize] == 0 {
                self.ready_at[j as usize] = self.ready.len();
                self.ready.push(j);
            }
        }
        self.order.push((i as u32, k));
        let t = &self.targets[i];
        let end = if t.closed {
            k as usize
        } else if k < 0 {
            0
        } else {
            t.verts.len() - 1
        };
        self.at = (t.verts[end].x, t.verts[end].y);
    }
}

/// The subpaths in the order Studio cuts them: (index into `all`, start). The start is a vertex index
/// for a closed subpath; for an open one it is 0, or -1 when it is cut from its last vertex.
fn cut_order(all: &[QuantSubpath]) -> Result<Vec<(u32, i32)>, i32> {
    let mut kept = Vec::with_capacity(all.len());
    for (i, sub) in all.iter().enumerate() {
        let mut first = None;
        let mut extends = false;
        for v in &sub.verts {
            let at = (cutter_units(v.x)?, cutter_units(v.y)?);
            extends |= *first.get_or_insert(at) != at;
        }
        if extends {
            kept.push(i as u32);
        }
    }
    let subs: Vec<&QuantSubpath> = kept.iter().map(|&i| &all[i as usize]).collect();
    let n = subs.len();
    let (waits, loose) = dependencies(&subs);
    let targets: Vec<Target> = subs.iter().map(|s| Target::new(s)).collect();

    let blocked: Vec<usize> = waits.iter().map(Vec::len).collect();
    let mut unblocks = vec![Vec::new(); n];
    for (i, inner) in waits.iter().enumerate() {
        for &j in inner {
            unblocks[j as usize].push(i as u32);
        }
    }
    let ready: Vec<u32> = (0..n as u32).filter(|&i| blocked[i as usize] == 0).collect();
    let mut ready_at = vec![usize::MAX; n];
    for (at, &i) in ready.iter().enumerate() {
        ready_at[i as usize] = at;
    }
    let mut pen = Pen { targets: &targets, done: vec![false; n], blocked, unblocks, ready, ready_at,
                        order: Vec::with_capacity(n), at: (0.0, 0.0) };
    let mut bounds = Vec::new();
    // A subpath waits only on smaller ones, so something is always ready.
    while pen.order.len() < n {
        let (i, mut k) = nearest(&targets, &pen.ready, pen.at, &mut bounds);
        loop {
            let pend: Vec<u32> =
                loose[i].iter().copied().filter(|&j| !pen.done[j as usize] && pen.blocked[j as usize] == 0).collect();
            if pend.is_empty() {
                break;
            }
            let (j, kj) = nearest(&targets, &pend, pen.at, &mut bounds);
            pen.cut(j, kj);
            k = targets[i].reach(pen.at, PICK_WEIGHT).1;
        }
        pen.cut(i, k);
    }
    Ok(pen.order.into_iter().map(|(i, k)| (kept[i as usize], k)).collect())
}

/// The cut commands of every subpath in cut order, each ended by 0x03. A curved segment is one absolute
/// BZ (flag 0 when it opens the subpath, else 1). Straight segments are relative E, consecutive ones
/// merged, opened by an absolute M when the subpath starts with a line (15 confirms M, E, BZ1 and BZ1
/// after an E).
fn cut_commands(all: &[QuantSubpath]) -> Result<Vec<u8>, i32> {
    let mut out = Vec::new();
    let mut walk: Vec<QuantVertex> = Vec::new();
    for (i, start) in cut_order(all)? {
        let sub = &all[i as usize];
        walk.clear();
        if sub.closed {
            let k = start as usize;
            walk.extend_from_slice(&sub.verts[k..]);
            walk.extend_from_slice(&sub.verts[..=k]);
        } else if start < 0 {
            // From the other end the vertices reverse and the handles swap.
            walk.extend(sub.verts.iter().rev().map(|v| QuantVertex { in_h: v.out_h, out_h: v.in_h, ..*v }));
        } else {
            walk.extend_from_slice(&sub.verts);
        }
        let mut pairs = 0; // in the E command being written, 0 when none is open
        for (j, seg) in walk.windows(2).enumerate() {
            let (a, b) = (&seg[0], &seg[1]);
            let (ax, ay) = (cutter_units(a.x)?, cutter_units(a.y)?);
            let (bx, by) = (cutter_units(b.x)?, cutter_units(b.y)?);
            let written = if let Some((c1, c2)) = controls(a, b) {
                if pairs > 0 {
                    out.push(3);
                    pairs = 0;
                }
                let (x1, y1) = (cutter_units(c1.0)?, cutter_units(c1.1)?);
                let (x2, y2) = (cutter_units(c2.0)?, cutter_units(c2.1)?);
                write!(out, "BZ{},{ay},{ax},{y1},{x1},{y2},{x2},{by},{bx},0\x03", (j > 0) as u8)
            } else {
                if j == 0 {
                    let _ = write!(out, "M{ay},{ax}\x03");
                }
                if pairs == E_MAX_PAIRS {
                    out.push(3);
                    pairs = 0;
                }
                let lead = if pairs == 0 { "E" } else { "," };
                pairs += 1;
                write!(out, "{lead}{},{}", by - ay, bx - ax)
            };
            written.map_err(|_| -STATUS_INTERNAL)?;
        }
        if pairs > 0 {
            out.push(3);
        }
    }
    Ok(out)
}

/// Writes the cut order of a flattened document: `out_index` gets the subpath cut at each step,
/// `out_start` its start (see `cut_order`), `out_count` the number of steps, which leaves out
/// zero-length subpaths. Returns 0 or a negated `studio3_doc` status.
///
/// # Safety
///
/// The shape pointers follow the rules of `cutline_core_studio3_doc_bounds`; `out_index` and
/// `out_start` must hold `n_subpaths` elements and `out_count` one.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_studio3_cut_order(
    n_subpaths: usize,
    sub_counts: *const u64,
    sub_closed: *const u8,
    n_vertices: usize,
    v_flags: *const u8,
    n_coords: usize,
    coords: *const f64,
    out_index: *mut u32,
    out_start: *mut i32,
    out_count: *mut usize,
) -> i32 {
    crate::ffi_guard(-STATUS_INTERNAL, || unsafe {
        if out_count.is_null() || (n_subpaths > 0 && (out_index.is_null() || out_start.is_null())) {
            return -STATUS_NULL_PTR;
        }
        *out_count = 0;
        let order = validate_shape(n_subpaths, sub_counts, sub_closed, n_vertices, v_flags, n_coords, coords)
            .and_then(|shape| cut_order(&quantize(&shape)));
        match order {
            Ok(order) => {
                for (at, (i, k)) in order.iter().enumerate() {
                    *out_index.add(at) = *i;
                    *out_start.add(at) = *k;
                }
                *out_count = order.len();
                STATUS_OK
            }
            Err(code) => code,
        }
    })
}

/// Returns the cut commands of a flattened document (see `cut_commands`) in a new buffer. Free it with
/// `cutline_core_free_buffer`. Returns 0 or a negated `studio3_doc` status.
///
/// # Safety
///
/// The shape pointers follow the rules of `cutline_core_studio3_doc_bounds`; `out_ptr` and `out_len`
/// must be valid for writes.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_studio3_cut_commands(
    n_subpaths: usize,
    sub_counts: *const u64,
    sub_closed: *const u8,
    n_vertices: usize,
    v_flags: *const u8,
    n_coords: usize,
    coords: *const f64,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(-STATUS_INTERNAL, || unsafe {
        if out_ptr.is_null() || out_len.is_null() {
            return -STATUS_NULL_PTR;
        }
        *out_ptr = ptr::null_mut();
        *out_len = 0;
        let commands = validate_shape(n_subpaths, sub_counts, sub_closed, n_vertices, v_flags, n_coords, coords)
            .and_then(|shape| cut_commands(&quantize(&shape)));
        match commands {
            Ok(bytes) => {
                *out_len = bytes.len();
                *out_ptr = Box::into_raw(bytes.into_boxed_slice()) as *mut u8;
                STATUS_OK
            }
            Err(code) => code,
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::studio3_doc::{STATUS_INVALID_INPUT, STATUS_NON_FINITE};

    fn sub(closed: bool, points: &[(f64, f64)]) -> QuantSubpath {
        let verts = points.iter().map(|&(x, y)| QuantVertex { x, y, in_h: None, out_h: None }).collect();
        QuantSubpath { closed, verts }
    }

    fn square(x: f64, y: f64, s: f64) -> QuantSubpath {
        sub(true, &[(x, y), (x + s, y), (x + s, y + s), (x, y + s)])
    }

    #[test]
    fn hypot_of_a_pythagorean_pair_is_exact() {
        assert_eq!(py_hypot(3.0, 4.0), 5.0);
        assert_eq!(py_hypot(0.0, -2.5), 2.5);
        assert_eq!(py_hypot(0.0, 0.0), 0.0);
    }

    #[test]
    fn hypot_handles_large_finite_exponents() {
        let h = py_hypot(5e307, 1e308);
        assert!(h.is_finite(), "expected finite hypot, got {h}");
        assert!((h - 5e307_f64.hypot(1e308)).abs() / h < 1e-15);
        assert_eq!(py_hypot(f64::MAX, 0.0), f64::MAX);
    }

    #[test]
    fn polygon_membership_counts_the_boundary_as_inside() {
        let poly = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)];
        assert!(point_in_polygon((5.0, 5.0), &poly));
        assert!(point_in_polygon((10.0, 5.0), &poly));
        assert!(point_in_polygon((10.0005, 5.0), &poly));
        assert!(!point_in_polygon((10.01, 5.0), &poly));
        assert!(!point_in_polygon((-1.0, 5.0), &poly));
    }

    #[test]
    fn cutter_units_round_half_up() {
        assert_eq!(cutter_units(283.92499), Ok(5679));
        assert_eq!(cutter_units(0.024), Ok(0));
        assert_eq!(cutter_units(0.025), Ok(1));
        assert_eq!(cutter_units(3e38), Err(-STATUS_OVERFLOW));
    }

    #[test]
    fn nearest_square_first_contents_before_container_and_points_dropped() {
        let order = |subs: &[QuantSubpath]| -> Vec<u32> { cut_order(subs).unwrap().iter().map(|s| s.0).collect() };
        assert_eq!(order(&[square(50.0, 50.0, 10.0), square(10.0, 10.0, 10.0)]), [1, 0]);
        assert_eq!(order(&[square(10.0, 10.0, 50.0), square(20.0, 20.0, 5.0)]), [1, 0]);
        assert_eq!(order(&[sub(false, &[(1.0, 1.0), (1.0, 1.0)]), square(20.0, 20.0, 5.0)]), [1]);
    }

    #[test]
    fn long_line_runs_split_after_21_pairs() {
        let points: Vec<(f64, f64)> = (0..24).map(|i| (1.0 + i as f64, 1.0)).collect();
        let text = String::from_utf8(cut_commands(&[sub(false, &points)]).unwrap()).unwrap();
        let commands: Vec<&str> = text.split_terminator('\x03').collect();
        assert_eq!(commands.len(), 3);
        assert_eq!(commands[0], "M20,20");
        assert_eq!(commands[1].matches(',').count(), 41);
        assert_eq!(commands[2], "E0,20,0,20");
    }

    #[test]
    fn entry_points_validate_their_input() {
        let (counts, closed, flags) = ([2_u64], [0_u8], [0_u8; 2]);
        let run = |n_vertices, coords: &[f64; 4]| unsafe {
            let (mut p, mut len) = (ptr::null_mut(), 0);
            let rc = cutline_core_studio3_cut_commands(1, counts.as_ptr(), closed.as_ptr(), n_vertices, flags.as_ptr(), 4,
                                                       coords.as_ptr(), &mut p, &mut len);
            crate::cutline_core_free_buffer(p, len);
            let (mut index, mut start, mut count) = ([0], [0], 9);
            let rc2 = cutline_core_studio3_cut_order(1, counts.as_ptr(), closed.as_ptr(), n_vertices, flags.as_ptr(), 4,
                                                     coords.as_ptr(), index.as_mut_ptr(), start.as_mut_ptr(), &mut count);
            assert_eq!((rc, count), (rc2, (rc == STATUS_OK) as usize));
            rc
        };
        assert_eq!(run(2, &[1.0, 1.0, 5.0, 5.0]), STATUS_OK);
        assert_eq!(run(1, &[1.0, 1.0, 5.0, 5.0]), -STATUS_INVALID_INPUT);
        assert_eq!(run(2, &[1.0, f64::NAN, 5.0, 5.0]), -STATUS_NON_FINITE);
        assert_eq!(run(2, &[1.0, 1.0, 3e38, 5.0]), -STATUS_OVERFLOW);
        let rc = unsafe {
            cutline_core_studio3_cut_order(1, counts.as_ptr(), closed.as_ptr(), 2, flags.as_ptr(), 4, [0.0; 4].as_ptr(),
                                           ptr::null_mut(), ptr::null_mut(), &mut 0)
        };
        assert_eq!(rc, -STATUS_NULL_PTR);
    }
}
