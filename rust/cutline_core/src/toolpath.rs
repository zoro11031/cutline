//! Path ordering and strict interior containment hierarchy for Cutline toolpaths.

use std::cmp::Ordering;
use std::collections::HashMap;
use std::f64::consts::PI;
use std::slice;

/// Ordering mode: preserve design order (stable-sorted by descending depth when interior-first).
pub const ORDER_DESIGN: u32 = 0;
/// Ordering mode: greedy nearest-start from current endpoint (within descending depth).
pub const ORDER_NEAREST: u32 = 1;
/// Ordering mode: minimize roller movement (descending depth, then y ascending, then x ascending).
pub const ORDER_ROLLERS: u32 = 2;

/// Flag: compute strict interior containment depths and cut inner contours before outer borders.
pub const FLAG_INTERIOR_FIRST: u32 = 1 << 0;

/// C-ABI status codes.
pub const STATUS_OK: i32 = 0;
pub const STATUS_NULL_PTR: i32 = 1;
pub const STATUS_INVALID_MODE: i32 = 2;
pub const STATUS_INVALID_OFFSETS: i32 = 3;
pub const STATUS_NON_FINITE: i32 = 4;
/// A panic was caught at the C boundary.
pub const STATUS_INTERNAL: i32 = 5;

const TOUCH_EPS: f64 = 1e-9;
const TURNS: i64 = 2_000_000;

#[derive(Clone, Copy, Debug, PartialEq)]
struct Point {
    x: f64,
    y: f64,
}

#[derive(Clone, Copy, Debug)]
struct BBox {
    min_x: f64,
    min_y: f64,
    max_x: f64,
    max_y: f64,
}

struct Contour<'a> {
    points: &'a [Point],
    closed: bool,
    bounds: BBox,
    edges: Vec<(Point, Point)>,
    plain: bool,
}

#[inline]
fn orient(a: Point, b: Point, c: Point) -> f64 {
    (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)
}

#[inline]
fn touches(a: Point, b: Point, p: Point) -> bool {
    orient(a, b, p).abs() <= TOUCH_EPS
        && a.x.min(b.x) - TOUCH_EPS <= p.x
        && p.x <= a.x.max(b.x) + TOUCH_EPS
        && a.y.min(b.y) - TOUCH_EPS <= p.y
        && p.y <= a.y.max(b.y) + TOUCH_EPS
}

#[inline]
fn intersects(a: Point, b: Point, c: Point, d: Point) -> bool {
    (orient(a, b, c) * orient(a, b, d) < 0.0 && orient(c, d, a) * orient(c, d, b) < 0.0)
        || touches(a, b, c)
        || touches(a, b, d)
        || touches(c, d, a)
        || touches(c, d, b)
}

#[inline]
fn inside(point: Point, edges: &[(Point, Point)]) -> bool {
    let x = point.x;
    let y = point.y;
    let mut crossings = 0usize;
    for &(a, b) in edges {
        if (a.y > y) != (b.y > y) && x < a.x + (b.x - a.x) * (y - a.y) / (b.y - a.y) {
            crossings += 1;
        }
    }
    crossings % 2 == 1
}

#[inline]
fn is_plain_coord(z: f64) -> bool {
    z == 0.0 || (1e-100..=1e100).contains(&z.abs())
}

fn is_plain(points: &[Point]) -> bool {
    points
        .iter()
        .all(|p| is_plain_coord(p.x) && is_plain_coord(p.y))
}

fn contour_edges(points: &[Point], closed: bool) -> Vec<(Point, Point)> {
    let n = points.len();
    if n == 0 {
        return Vec::new();
    }
    if n == 1 {
        return if closed {
            vec![(points[0], points[0])]
        } else {
            Vec::new()
        };
    }
    let cap = if closed { n } else { n - 1 };
    let mut edges = Vec::with_capacity(cap);
    for w in points.windows(2) {
        edges.push((w[0], w[1]));
    }
    if closed {
        edges.push((points[n - 1], points[0]));
    }
    edges
}

fn contour_bounds(points: &[Point]) -> BBox {
    let mut min_x = points[0].x;
    let mut max_x = points[0].x;
    let mut min_y = points[0].y;
    let mut max_y = points[0].y;
    for &p in &points[1..] {
        if p.x < min_x {
            min_x = p.x;
        }
        if p.x > max_x {
            max_x = p.x;
        }
        if p.y < min_y {
            min_y = p.y;
        }
        if p.y > max_y {
            max_y = p.y;
        }
    }
    BBox {
        min_x,
        min_y,
        max_x,
        max_y,
    }
}

/// Spatial and line-bucket edge index matching `cutline.toolpath._EdgeIndex`.
struct EdgeIndex {
    origin_x: f64,
    origin_y: f64,
    nx: usize,
    ny: usize,
    size: f64,
    pad: f64,
    offset_width: f64,
    entries: Vec<(usize, Point, Point)>,
    cells: Vec<Vec<usize>>,
    lines: HashMap<(i64, i64), Vec<usize>>,
}

impl EdgeIndex {
    fn new(borders: &[(usize, &[(Point, Point)])]) -> Self {
        let mut min_x = f64::INFINITY;
        let mut min_y = f64::INFINITY;
        let mut max_x = f64::NEG_INFINITY;
        let mut max_y = f64::NEG_INFINITY;
        let mut count = 0usize;

        for &(_, edges) in borders {
            for &(c, _) in edges {
                if c.x < min_x {
                    min_x = c.x;
                }
                if c.x > max_x {
                    max_x = c.x;
                }
                if c.y < min_y {
                    min_y = c.y;
                }
                if c.y > max_y {
                    max_y = c.y;
                }
                count += 1;
            }
        }

        let scale = min_x
            .abs()
            .max(min_y.abs())
            .max(max_x.abs())
            .max(max_y.abs());
        let pad = 1.000001e-9 + 1e-7 * scale;
        let offset_width = 1e-5 * scale;
        let origin_x = min_x - 2.0 * pad;
        let origin_y = min_y - 2.0 * pad;
        let width = max_x - min_x + 4.0 * pad;
        let height = max_y - min_y + 4.0 * pad;
        let count_f = count as f64;
        let size = (width * height / count_f)
            .sqrt()
            .max(width / count_f)
            .max(height / count_f);
        let nx = (width / size) as usize + 1;
        let ny = (height / size) as usize + 1;

        let mut index = EdgeIndex {
            origin_x,
            origin_y,
            nx,
            ny,
            size,
            pad,
            offset_width,
            entries: Vec::with_capacity(count),
            cells: vec![Vec::new(); nx * ny],
            lines: HashMap::new(),
        };

        for &(j, edges) in borders {
            for &(c, d) in edges {
                let entry_id = index.entries.len();
                index.entries.push((j, c, d));
                let (x0, x1, y0, y1) = index.box_range(c, d);
                for cy in y0..=y1 {
                    let row = cy * index.nx;
                    for cx in x0..=x1 {
                        index.cells[row + cx].push(entry_id);
                    }
                }
                if let Some(key) = index.line_key(c, d) {
                    index.lines.entry(key).or_default().push(entry_id);
                }
            }
        }

        index
    }

    #[inline]
    fn box_range(&self, a: Point, b: Point) -> (usize, usize, usize, usize) {
        let max_x = self.nx as isize - 1;
        let max_y = self.ny as isize - 1;
        let x0 = (((a.x.min(b.x) - self.pad - self.origin_x) / self.size).floor() as isize)
            .clamp(0, max_x) as usize;
        let x1 = (((a.x.max(b.x) + self.pad - self.origin_x) / self.size).floor() as isize)
            .clamp(0, max_x) as usize;
        let y0 = (((a.y.min(b.y) - self.pad - self.origin_y) / self.size).floor() as isize)
            .clamp(0, max_y) as usize;
        let y1 = (((a.y.max(b.y) + self.pad - self.origin_y) / self.size).floor() as isize)
            .clamp(0, max_y) as usize;
        (x0, x1, y0, y1)
    }

    #[inline]
    fn line_key(&self, a: Point, b: Point) -> Option<(i64, i64)> {
        let u = b.x - a.x;
        let v = b.y - a.y;
        if u == 0.0 && v == 0.0 {
            return None;
        }
        let turn = (((2.0 * u * v).atan2(u * u - v * v) / PI + 1.0) * (TURNS as f64) / 2.0)
            .floor() as i64;
        let offset = (u * a.y - v * a.x).abs() / u.hypot(v);
        let offset_bucket = if self.offset_width != 0.0 {
            (offset / self.offset_width).floor() as i64
        } else {
            0
        };
        Some((turn.rem_euclid(TURNS), offset_bucket))
    }

    fn visit_near<F>(&self, a: Point, b: Point, seen: &mut [u32], stamp: u32, mut f: F)
    where
        F: FnMut(usize, Point, Point) -> bool,
    {
        let (x0, x1, y0, y1) = self.box_range(a, b);
        for cy in y0..=y1 {
            let row = cy * self.nx;
            for cx in x0..=x1 {
                for &entry_id in &self.cells[row + cx] {
                    if seen[entry_id] == stamp {
                        continue;
                    }
                    seen[entry_id] = stamp;
                    let (j, c, d) = self.entries[entry_id];
                    if f(j, c, d) {
                        return;
                    }
                }
            }
        }
        if let Some((turn, offset)) = self.line_key(a, b) {
            let turns = [
                (turn - 1).rem_euclid(TURNS),
                turn,
                (turn + 1).rem_euclid(TURNS),
            ];
            let offsets = [offset - 1, offset, offset + 1];
            for &t in &turns {
                for &o in &offsets {
                    if let Some(bucket) = self.lines.get(&(t, o)) {
                        for &entry_id in bucket {
                            if seen[entry_id] == stamp {
                                continue;
                            }
                            seen[entry_id] = stamp;
                            let (j, c, d) = self.entries[entry_id];
                            if f(j, c, d) {
                                return;
                            }
                        }
                    }
                }
            }
        }
    }
}

fn build_contours<'a>(
    points: &'a [Point],
    offsets: &[u32],
    closed: &[u8],
) -> Vec<Contour<'a>> {
    let n = closed.len();
    let mut contours = Vec::with_capacity(n);
    for i in 0..n {
        let start = offsets[i] as usize;
        let end = offsets[i + 1] as usize;
        let pts = &points[start..end];
        let is_closed = closed[i] != 0;
        let bounds = contour_bounds(pts);
        let edges = contour_edges(pts, is_closed);
        let plain = is_plain(pts);
        contours.push(Contour {
            points: pts,
            closed: is_closed,
            bounds,
            edges,
            plain,
        });
    }
    contours
}

fn compute_interior_depths(contours: &[Contour<'_>]) -> Vec<u32> {
    let n = contours.len();
    if n == 0 {
        return Vec::new();
    }

    let mut nesting: Vec<Vec<usize>> = vec![Vec::new(); n];
    let mut is_indexed = vec![false; n];
    let mut any_indexed = false;

    for i in 0..n {
        let bi = contours[i].bounds;
        let p0 = contours[i].points[0];
        let plain_i = contours[i].plain;
        for j in 0..n {
            if j == i || !contours[j].closed {
                continue;
            }
            let bj = contours[j].bounds;
            if bj.min_x < bi.min_x
                && bi.min_x <= bi.max_x
                && bi.max_x < bj.max_x
                && bj.min_y < bi.min_y
                && bi.min_y <= bi.max_y
                && bi.max_y < bj.max_y
                && inside(p0, &contours[j].edges)
            {
                nesting[i].push(j);
                if plain_i && contours[j].plain {
                    is_indexed[j] = true;
                    any_indexed = true;
                }
            }
        }
    }

    let index = if any_indexed {
        let borders: Vec<(usize, &[(Point, Point)])> = (0..n)
            .filter(|&j| is_indexed[j])
            .map(|j| (j, contours[j].edges.as_slice()))
            .collect();
        Some(EdgeIndex::new(&borders))
    } else {
        None
    };

    let mut seen: Vec<u32> = index
        .as_ref()
        .map(|idx| vec![0u32; idx.entries.len()])
        .unwrap_or_default();
    let mut stamp: u32 = 0;

    let mut depths = vec![0u32; n];
    let mut waiting: Vec<usize> = Vec::new();

    for i in 0..n {
        if nesting[i].is_empty() {
            depths[i] = 0;
            continue;
        }
        let plain_i = contours[i].plain;
        let edges_i = &contours[i].edges;
        let mut met_count = 0usize;
        waiting.clear();

        for &j in &nesting[i] {
            if plain_i && contours[j].plain {
                waiting.push(j);
            } else {
                let border = &contours[j].edges;
                let mut hit = false;
                'slow: for &(a, b) in edges_i {
                    for &(c, d) in border {
                        if intersects(a, b, c, d) {
                            hit = true;
                            break 'slow;
                        }
                    }
                }
                if hit {
                    met_count += 1;
                }
            }
        }

        if let Some(ref idx) = index {
            if !waiting.is_empty() {
                for &(a, b) in edges_i {
                    if waiting.is_empty() {
                        break;
                    }
                    stamp = stamp.wrapping_add(1);
                    if stamp == 0 {
                        seen.fill(0);
                        stamp = 1;
                    }
                    idx.visit_near(a, b, &mut seen, stamp, |j, c, d| {
                        if let Some(pos) = waiting.iter().position(|&w| w == j) {
                            if intersects(a, b, c, d) {
                                waiting.swap_remove(pos);
                                met_count += 1;
                                return waiting.is_empty();
                            }
                        }
                        false
                    });
                }
            }
        }

        depths[i] = (nesting[i].len() - met_count) as u32;
    }

    depths
}

#[inline]
fn cmp_f64_finite(a: f64, b: f64) -> Ordering {
    a.partial_cmp(&b).unwrap_or(Ordering::Equal)
}

fn order_paths_impl(
    points: &[Point],
    offsets: &[u32],
    closed: &[u8],
    mode: u32,
    flags: u32,
    start: Point,
    out_order: &mut [u32],
) {
    let n = closed.len();
    if n == 0 {
        return;
    }

    let interior_first = (flags & FLAG_INTERIOR_FIRST) != 0;
    let depths = if interior_first {
        let contours = build_contours(points, offsets, closed);
        compute_interior_depths(&contours)
    } else {
        vec![0u32; n]
    };

    match mode {
        ORDER_DESIGN => {
            for i in 0..n {
                out_order[i] = i as u32;
            }
            if interior_first {
                out_order.sort_by(|&a, &b| depths[b as usize].cmp(&depths[a as usize]));
            }
        }
        ORDER_ROLLERS => {
            for i in 0..n {
                out_order[i] = i as u32;
            }
            out_order.sort_by(|&a, &b| {
                let ia = a as usize;
                let ib = b as usize;
                let pa = points[offsets[ia] as usize];
                let pb = points[offsets[ib] as usize];
                depths[ib]
                    .cmp(&depths[ia])
                    .then_with(|| cmp_f64_finite(pa.y, pb.y))
                    .then_with(|| cmp_f64_finite(pa.x, pb.x))
            });
        }
        ORDER_NEAREST => {
            // Group indices by descending depth while preserving original index order
            // within each depth level. Because -depth is the primary key of `min`,
            // every contour at a deeper level is always chosen before any shallower contour.
            let mut by_depth: Vec<usize> = (0..n).collect();
            if interior_first {
                by_depth.sort_by(|&a, &b| depths[b].cmp(&depths[a]));
            }

            let mut cur = start;
            let mut out_pos = 0usize;
            let mut group_start = 0usize;
            while group_start < n {
                let d = depths[by_depth[group_start]];
                let mut group_end = group_start + 1;
                while group_end < n && depths[by_depth[group_end]] == d {
                    group_end += 1;
                }
                let mut remaining: Vec<usize> = by_depth[group_start..group_end].to_vec();
                while !remaining.is_empty() {
                    let mut best_pos = 0usize;
                    let mut best_dist = f64::INFINITY;
                    for (pos, &idx) in remaining.iter().enumerate() {
                        let p0 = points[offsets[idx] as usize];
                        let dist = (cur.x - p0.x).hypot(cur.y - p0.y);
                        if dist < best_dist {
                            best_dist = dist;
                            best_pos = pos;
                        }
                    }
                    let chosen = remaining.remove(best_pos);
                    out_order[out_pos] = chosen as u32;
                    out_pos += 1;
                    let first_idx = offsets[chosen] as usize;
                    let last_idx = offsets[chosen + 1] as usize - 1;
                    cur = if closed[chosen] != 0 {
                        points[first_idx]
                    } else {
                        points[last_idx]
                    };
                }
                group_start = group_end;
            }
        }
        _ => unreachable!(),
    }
}

unsafe fn parse_inputs<'a>(
    coords: *const f64,
    n_coords: usize,
    offsets: *const u32,
    closed: *const u8,
    path_count: usize,
) -> Result<(Vec<Point>, &'a [u32], &'a [u8]), i32> {
    if coords.is_null() || offsets.is_null() || closed.is_null() {
        return Err(STATUS_NULL_PTR);
    }
    // Offsets are u32 and strictly increasing from 0, so a valid count fits in
    // u32. This also keeps `path_count + 1` from wrapping.
    if path_count > u32::MAX as usize {
        return Err(STATUS_INVALID_OFFSETS);
    }
    // Offsets are u32 and strictly increasing from 0, so a valid count fits in
    // u32. This also keeps `path_count + 1` from wrapping.
    if path_count > u32::MAX as usize {
        return Err(STATUS_INVALID_OFFSETS);
    }

    let offsets_slice = unsafe { slice::from_raw_parts(offsets, path_count + 1) };
    let closed_slice = unsafe { slice::from_raw_parts(closed, path_count) };

    if offsets_slice[0] != 0 {
        return Err(STATUS_INVALID_OFFSETS);
    }
    for i in 0..path_count {
        if offsets_slice[i + 1] <= offsets_slice[i] {
            return Err(STATUS_INVALID_OFFSETS);
        }
    }

    let total_points = offsets_slice[path_count] as usize;
    // The offsets must describe exactly the coordinates passed in; a last
    // offset past `n_coords / 2` would read beyond the caller's buffer.
    if total_points.checked_mul(2) != Some(n_coords) {
        return Err(STATUS_INVALID_OFFSETS);
    }
    let raw_coords = unsafe { slice::from_raw_parts(coords, total_points * 2) };
    let mut points = Vec::with_capacity(total_points);
    for pair in raw_coords.chunks_exact(2) {
        let x = pair[0];
        let y = pair[1];
        if !x.is_finite() || !y.is_finite() {
            return Err(STATUS_NON_FINITE);
        }
        points.push(Point { x, y });
    }

    Ok((points, offsets_slice, closed_slice))
}

/// Computes strict interior containment depths for `path_count` contours.
///
/// Writes `depths[i]` into `out_depths[i]` for `0 <= i < path_count`.
/// Returns `STATUS_OK` (0) on success or a non-zero error code on invalid inputs.
///
/// # Safety
///
/// When `path_count > 0`, `offsets` must be valid for `path_count + 1` elements,
/// `closed` and `out_depths` must be valid for `path_count` elements, and `coords`
/// must be valid for `n_coords` elements. A mismatch with `2 * offsets[path_count]`
/// returns `STATUS_INVALID_OFFSETS`.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_interior_depths(
    coords: *const f64,
    n_coords: usize,
    offsets: *const u32,
    closed: *const u8,
    path_count: usize,
    out_depths: *mut u32,
) -> i32 {
    crate::ffi_guard(STATUS_INTERNAL, || {
        if path_count == 0 {
            return STATUS_OK;
        }
        if out_depths.is_null() {
            return STATUS_NULL_PTR;
        }

        let (points, offsets_slice, closed_slice) =
            match unsafe { parse_inputs(coords, n_coords, offsets, closed, path_count) } {
                Ok(parsed) => parsed,
                Err(code) => return code,
            };

        let contours = build_contours(&points, offsets_slice, closed_slice);
        let depths = compute_interior_depths(&contours);
        let out_slice = unsafe { slice::from_raw_parts_mut(out_depths, path_count) };
        out_slice.copy_from_slice(&depths);
        STATUS_OK
    })
}

/// Orders `path_count` contours according to `mode` and `flags`.
///
/// Writes the resulting 0-based path indices into caller-allocated `out_order`
/// (length `path_count`). Returns `STATUS_OK` (0) on success or a non-zero error code.
///
/// # Safety
///
/// When `path_count > 0`, `offsets` must be valid for `path_count + 1` elements,
/// `closed` and `out_order` must be valid for `path_count` elements, and `coords`
/// must be valid for `n_coords` elements. A mismatch with `2 * offsets[path_count]`
/// returns `STATUS_INVALID_OFFSETS`.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_order_paths(
    coords: *const f64,
    n_coords: usize,
    offsets: *const u32,
    closed: *const u8,
    path_count: usize,
    mode: u32,
    flags: u32,
    start_x: f64,
    start_y: f64,
    out_order: *mut u32,
) -> i32 {
    crate::ffi_guard(STATUS_INTERNAL, || {
        if mode > ORDER_ROLLERS {
            return STATUS_INVALID_MODE;
        }
        if !start_x.is_finite() || !start_y.is_finite() {
            return STATUS_NON_FINITE;
        }
        if path_count == 0 {
            return STATUS_OK;
        }
        if out_order.is_null() {
            return STATUS_NULL_PTR;
        }

        let (points, offsets_slice, closed_slice) =
            match unsafe { parse_inputs(coords, n_coords, offsets, closed, path_count) } {
                Ok(parsed) => parsed,
                Err(code) => return code,
            };

        let out_slice = unsafe { slice::from_raw_parts_mut(out_order, path_count) };
        order_paths_impl(
            &points,
            offsets_slice,
            closed_slice,
            mode,
            flags,
            Point {
                x: start_x,
                y: start_y,
            },
            out_slice,
        );
        STATUS_OK
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::ptr;

    fn pack(paths: &[(&[(f64, f64)], bool)]) -> (Vec<f64>, Vec<u32>, Vec<u8>) {
        let mut coords = Vec::new();
        let mut offsets = vec![0u32];
        let mut closed = Vec::with_capacity(paths.len());
        let mut total = 0u32;
        for &(pts, is_closed) in paths {
            for &(x, y) in pts {
                coords.push(x);
                coords.push(y);
            }
            total += pts.len() as u32;
            offsets.push(total);
            closed.push(u8::from(is_closed));
        }
        (coords, offsets, closed)
    }

    fn run_order(
        paths: &[(&[(f64, f64)], bool)],
        mode: u32,
        flags: u32,
        start: (f64, f64),
    ) -> Vec<u32> {
        let (coords, offsets, closed) = pack(paths);
        let mut out = vec![0u32; paths.len()];
        let rc = unsafe {
            cutline_core_order_paths(
                coords.as_ptr(),
                coords.len(),
                offsets.as_ptr(),
                closed.as_ptr(),
                paths.len(),
                mode,
                flags,
                start.0,
                start.1,
                out.as_mut_ptr(),
            )
        };
        assert_eq!(rc, STATUS_OK);
        out
    }

    fn run_depths(paths: &[(&[(f64, f64)], bool)]) -> Vec<u32> {
        let (coords, offsets, closed) = pack(paths);
        let mut out = vec![0u32; paths.len()];
        let rc = unsafe {
            cutline_core_interior_depths(
                coords.as_ptr(),
                coords.len(),
                offsets.as_ptr(),
                closed.as_ptr(),
                paths.len(),
                out.as_mut_ptr(),
            )
        };
        assert_eq!(rc, STATUS_OK);
        out
    }

    #[test]
    fn nearest_tracks_open_and_closed_endpoints() {
        let square = [(20.0, 20.0), (30.0, 20.0), (30.0, 30.0), (20.0, 30.0)];
        let line = [(50.0, 25.0), (65.0, 26.0), (55.0, 31.0)];
        let near = [(21.0, 20.0), (49.0, 25.0)];
        let order = run_order(
            &[(&square, true), (&line, false), (&near, false)],
            ORDER_NEAREST,
            0,
            (21.0, 21.0),
        );
        assert_eq!(order, vec![2, 1, 0]);
    }

    #[test]
    fn rollers_sorts_by_y_then_x_then_original_order() {
        let p0 = [(10.0, 40.0), (15.0, 40.0)];
        let p1 = [(20.0, 20.0), (25.0, 20.0)];
        let p2 = [(10.0, 20.0), (15.0, 20.0)];
        let p3 = [(10.0, 60.0), (15.0, 60.0)];
        let order = run_order(
            &[(&p0, false), (&p1, false), (&p2, false), (&p3, false)],
            ORDER_ROLLERS,
            0,
            (10.0, 40.0),
        );
        assert_eq!(order, vec![2, 1, 0, 3]);
    }

    #[test]
    fn interior_first_handles_concave_and_crossing_open_lines() {
        let outer = [
            (10.0, 10.0),
            (70.0, 10.0),
            (70.0, 70.0),
            (50.0, 70.0),
            (50.0, 30.0),
            (30.0, 30.0),
            (30.0, 70.0),
            (10.0, 70.0),
        ];
        let crossing = [(20.0, 55.0), (60.0, 55.0)];
        let inside = [(14.0, 21.0), (25.0, 21.0)];
        let depths = run_depths(&[(&outer, true), (&crossing, false), (&inside, false)]);
        assert_eq!(depths, vec![0, 0, 1]);
        let order = run_order(
            &[(&outer, true), (&crossing, false), (&inside, false)],
            ORDER_DESIGN,
            FLAG_INTERIOR_FIRST,
            (0.0, 0.0),
        );
        assert_eq!(order, vec![2, 0, 1]);
    }

    #[test]
    fn nested_concentric_squares_cut_deepest_first() {
        let outer = [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)];
        let middle = [(10.0, 10.0), (90.0, 10.0), (90.0, 90.0), (10.0, 90.0)];
        let inner = [(25.0, 25.0), (75.0, 25.0), (75.0, 75.0), (25.0, 75.0)];
        let depths = run_depths(&[(&outer, true), (&middle, true), (&inner, true)]);
        assert_eq!(depths, vec![0, 1, 2]);
        for mode in [ORDER_DESIGN, ORDER_NEAREST, ORDER_ROLLERS] {
            let order = run_order(
                &[(&outer, true), (&middle, true), (&inner, true)],
                mode,
                FLAG_INTERIOR_FIRST,
                (0.0, 0.0),
            );
            assert_eq!(order, vec![2, 1, 0]);
        }
    }

    #[test]
    fn touching_inner_contour_is_not_strictly_inside() {
        let notch = [
            (-10.0, -10.0),
            (10.0, -10.0),
            (10.0, 10.0),
            (1.0, 10.0),
            (1.0, 0.0),
            (0.0, 0.0),
            (0.0, 10.0),
            (-10.0, 10.0),
        ];
        let touching = [(0.5, -1e-9), (3.0, -5.0), (-2.0, -5.0)];
        let clear = [(0.5, (-1e-9_f64).next_down()), (3.0, -5.0), (-2.0, -5.0)];
        assert_eq!(run_depths(&[(&notch, true), (&touching, true)]), vec![0, 0]);
        assert_eq!(run_depths(&[(&notch, true), (&clear, true)]), vec![0, 1]);
    }

    #[test]
    fn single_point_paths_and_large_sheet() {
        let mut storage: Vec<(Vec<(f64, f64)>, bool)> = Vec::new();
        for row in 0..10 {
            for col in 0..20 {
                let x = col as f64 * 12.0;
                let y = row as f64 * 12.0;
                storage.push((
                    vec![
                        (x, y),
                        (x + 10.0, y),
                        (x + 10.0, y + 10.0),
                        (x, y + 10.0),
                    ],
                    true,
                ));
            }
        }
        storage.push((vec![(5.0, 5.0)], false));
        storage.push((vec![(17.0, 5.0)], true));
        let refs: Vec<(&[(f64, f64)], bool)> =
            storage.iter().map(|(pts, c)| (pts.as_slice(), *c)).collect();
        let depths = run_depths(&refs);
        assert_eq!(depths[200], 1);
        assert_eq!(depths[201], 1);
        let order = run_order(&refs, ORDER_NEAREST, FLAG_INTERIOR_FIRST, (0.0, 0.0));
        assert_eq!(order.len(), 202);
        assert_eq!(&order[..2], &[200, 201]);
    }

    #[test]
    fn ffi_validates_empty_null_and_bad_arguments() {
        let mut out = [0u32; 1];
        unsafe {
            assert_eq!(
                cutline_core_order_paths(
                    ptr::null(),
                    0,
                    ptr::null(),
                    ptr::null(),
                    0,
                    ORDER_DESIGN,
                    0,
                    0.0,
                    0.0,
                    ptr::null_mut(),
                ),
                STATUS_OK
            );
            assert_eq!(
                cutline_core_order_paths(
                    ptr::null(),
                    0,
                    ptr::null(),
                    ptr::null(),
                    1,
                    99,
                    0,
                    0.0,
                    0.0,
                    out.as_mut_ptr(),
                ),
                STATUS_INVALID_MODE
            );
            assert_eq!(
                cutline_core_order_paths(
                    ptr::null(),
                    0,
                    ptr::null(),
                    ptr::null(),
                    1,
                    ORDER_DESIGN,
                    0,
                    f64::NAN,
                    0.0,
                    out.as_mut_ptr(),
                ),
                STATUS_NON_FINITE
            );
            assert_eq!(
                cutline_core_order_paths(
                    ptr::null(),
                    0,
                    ptr::null(),
                    ptr::null(),
                    1,
                    ORDER_DESIGN,
                    0,
                    0.0,
                    0.0,
                    out.as_mut_ptr(),
                ),
                STATUS_NULL_PTR
            );
            assert_eq!(
                cutline_core_interior_depths(ptr::null(), 0, ptr::null(), ptr::null(), 0, ptr::null_mut()),
                STATUS_OK
            );
        }
    }
}

#[cfg(test)]
mod hostile_tests {
    use super::*;
    use std::ptr;

    #[test]
    fn counts_and_coordinates_are_checked_against_each_other() {
        let coords = [0.0_f64, 0.0, 10.0, 0.0, 10.0, 10.0];
        let closed = [1_u8; 2];
        let mut out = [0_u32; 2];
        unsafe {
            // Last offset 5 points against 3 points of coordinates.
            let offsets = [0_u32, 2, 5];
            assert_eq!(
                cutline_core_interior_depths(coords.as_ptr(), 6, offsets.as_ptr(), closed.as_ptr(), 2, out.as_mut_ptr()),
                STATUS_INVALID_OFFSETS
            );
            let offsets = [0_u32, 1, 3];
            assert_eq!(
                cutline_core_order_paths(
                    coords.as_ptr(), 5, offsets.as_ptr(), closed.as_ptr(), 2,
                    ORDER_NEAREST, FLAG_INTERIOR_FIRST, 0.0, 0.0, out.as_mut_ptr(),
                ),
                STATUS_INVALID_OFFSETS
            );
            // usize::MAX + 1 would wrap to 0.
            assert_eq!(
                cutline_core_interior_depths(coords.as_ptr(), 6, offsets.as_ptr(), closed.as_ptr(), usize::MAX, out.as_mut_ptr()),
                STATUS_INVALID_OFFSETS
            );
            assert_eq!(
                cutline_core_interior_depths(coords.as_ptr(), 6, offsets.as_ptr(), closed.as_ptr(), 2, ptr::null_mut()),
                STATUS_NULL_PTR
            );
        }
    }

    #[test]
    fn nan_and_huge_coordinates_do_not_panic() {
        let closed = [1_u8; 2];
        let offsets = [0_u32, 3, 6];
        let mut out = [0_u32; 2];
        unsafe {
            let nan = [0.0_f64, 0.0, f64::NAN, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0, 1.0, 1.0];
            assert_eq!(
                cutline_core_interior_depths(nan.as_ptr(), 12, offsets.as_ptr(), closed.as_ptr(), 2, out.as_mut_ptr()),
                STATUS_NON_FINITE
            );
            let huge = [-1e300_f64, -1e300, 1e300, -1e300, 0.0, 1e300, -1.0, -1.0, 1.0, -1.0, 0.0, 1.0];
            for mode in [ORDER_DESIGN, ORDER_NEAREST, ORDER_ROLLERS] {
                assert_eq!(
                    cutline_core_order_paths(
                        huge.as_ptr(), 12, offsets.as_ptr(), closed.as_ptr(), 2,
                        mode, FLAG_INTERIOR_FIRST, 0.0, 0.0, out.as_mut_ptr(),
                    ),
                    STATUS_OK
                );
            }
            assert_eq!(
                cutline_core_interior_depths(huge.as_ptr(), 12, offsets.as_ptr(), closed.as_ptr(), 2, out.as_mut_ptr()),
                STATUS_OK
            );
        }
    }
}
