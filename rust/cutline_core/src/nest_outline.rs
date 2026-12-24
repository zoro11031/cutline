//! Nesting by outline: small shapes may sit in the gaps and holes of larger ones.
//!
//! The area is cut into thin rows. Each shape is reduced, row by row, to the x-intervals
//! its material covers anywhere in that row, which always contain the real shape, so two
//! shapes whose intervals stay apart in every row cannot overlap. Rows fix the vertical
//! positions tried; horizontal positions are exact.

use crate::nest::{
    MAX_ROTATIONS, STATUS_INTERNAL, STATUS_INVALID_OFFSETS, STATUS_LIMIT, STATUS_NON_FINITE,
    STATUS_NULL_PTR, STATUS_OK,
};
use std::collections::HashMap;
use std::slice;

/// Row height in mm, and the most rows an area is cut into; a longer area gets taller rows.
const ROW_MM: f64 = 0.2;
const MAX_ROWS: f64 = 8000.0;
/// How far an edge may reach into a row without counting, and past the area without being refused.
const EDGE_EPS: f64 = 1e-7;
const FIT_EPS: f64 = 1e-6;

/// Ring flags.
pub const RING_CLOSED: u8 = 1;
/// The rings of this part leave holes that other shapes may use.
pub const RING_HOLES: u8 = 2;

type Point = (f64, f64);
type Interval = (f64, f64);

struct Part {
    rings: Vec<Vec<Point>>,
    closed: Vec<bool>,
    holes: bool,
}

/// Rows of sorted, disjoint intervals.
type Rows = Vec<Vec<Interval>>;

fn merge(row: &mut Vec<Interval>) {
    if row.len() < 2 {
        return;
    }
    row.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
    let mut last = 0;
    for i in 1..row.len() {
        if row[i].0 <= row[last].1 {
            row[last].1 = row[last].1.max(row[i].1);
        } else {
            last += 1;
            row[last] = row[i];
        }
    }
    row.truncate(last + 1);
}

fn ring_edges(ring: &[Point], closed: bool) -> impl Iterator<Item = (Point, Point)> + '_ {
    let n = ring.len();
    let count = if closed || n == 1 { n } else { n - 1 };
    (0..count).map(move |i| (ring[i], ring[(i + 1) % n]))
}

/// Pushes the x-extent of a segment into every row it passes through.
fn cover_edge(a: Point, b: Point, y0: f64, step: f64, rows: &mut Rows) {
    let (top, bottom) = if a.1 <= b.1 { (a, b) } else { (b, a) };
    let first = (((top.1 - y0 + EDGE_EPS) / step).floor()).max(0.0);
    let last = (((bottom.1 - y0 - EDGE_EPS) / step).ceil() - 1.0).max(first);
    if first >= rows.len() as f64 || bottom.1 < y0 - EDGE_EPS {
        return;
    }
    let last = last.min(rows.len() as f64 - 1.0) as usize;
    let rise = bottom.1 - top.1;
    let at = |y: f64| {
        if rise <= 0.0 {
            top.0
        } else {
            top.0 + (bottom.0 - top.0) * ((y - top.1) / rise).clamp(0.0, 1.0)
        }
    };
    for k in first as usize..=last {
        let (l, r) = if rise <= 2.0 * EDGE_EPS {
            (top.0, bottom.0)
        } else {
            (at(y0 + k as f64 * step), at(y0 + (k + 1) as f64 * step))
        };
        rows[k].push((l.min(r), l.max(r)));
    }
}

/// The crossings of `rings` with the middle of each row, as (x, winding direction).
fn crossings<'a>(rings: impl Iterator<Item = &'a Vec<Point>>, y0: f64, step: f64, count: usize) -> Vec<Vec<(f64, i32)>> {
    let mut out = vec![Vec::new(); count];
    for ring in rings {
        for (a, b) in ring_edges(ring, true) {
            let (lo, hi, dir) = if a.1 <= b.1 { (a, b, 1) } else { (b, a, -1) };
            // Rows whose middle y satisfies lo.y <= y < hi.y.
            let first = ((lo.1 - y0) / step - 1.5).floor().max(0.0);
            let mut k = first as usize;
            while k < count {
                let y = y0 + (k as f64 + 0.5) * step;
                if y >= hi.1 {
                    break;
                }
                if y >= lo.1 {
                    out[k].push((lo.0 + (hi.0 - lo.0) * (y - lo.1) / (hi.1 - lo.1), dir));
                }
                k += 1;
            }
        }
    }
    for row in &mut out {
        row.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
    }
    out
}

fn fill(crossed: &[Vec<(f64, i32)>], even_odd: bool, rows: &mut Rows) {
    for (row, xs) in rows.iter_mut().zip(crossed) {
        let mut winding = 0;
        for (i, pair) in xs.windows(2).enumerate() {
            winding += pair[0].1;
            if if even_odd { i % 2 == 0 } else { winding != 0 } {
                row.push((pair[0].0, pair[1].0));
            }
        }
    }
}

/// Adds what a part covers: a point of its material moved up or down to the middle of its
/// row either stays in the material, or meets an edge inside the row. Both are covered.
fn cover_part(part: &Part, y0: f64, step: f64, rows: &mut Rows) {
    for (ring, &closed) in part.rings.iter().zip(&part.closed) {
        for (a, b) in ring_edges(ring, closed) {
            cover_edge(a, b, y0, step, rows);
        }
    }
    let count = rows.len();
    let closed = || part.rings.iter().zip(&part.closed).filter(|(_, &c)| c).map(|(r, _)| r);
    if part.holes {
        fill(&crossings(closed(), y0, step, count), true, rows);
    } else {
        for ring in closed() {
            fill(&crossings(std::iter::once(ring), y0, step, count), false, rows);
        }
    }
}

fn bounds<'a>(points: impl Iterator<Item = &'a Point>) -> (f64, f64, f64, f64) {
    points.fold(
        (f64::INFINITY, f64::INFINITY, f64::NEG_INFINITY, f64::NEG_INFINITY),
        |b, p| (b.0.min(p.0), b.1.min(p.1), b.2.max(p.0), b.3.max(p.1)),
    )
}

fn unit_bounds(unit: &[Part]) -> (f64, f64, f64, f64) {
    bounds(unit.iter().flat_map(|p| p.rings.iter().flatten()))
}

fn segments_meet(a: Point, b: Point, c: Point, d: Point) -> bool {
    let side = |p: Point, q: Point, r: Point| (q.0 - p.0) * (r.1 - p.1) - (q.1 - p.1) * (r.0 - p.0);
    if a.0.max(b.0) < c.0.min(d.0) || c.0.max(d.0) < a.0.min(b.0)
        || a.1.max(b.1) < c.1.min(d.1) || c.1.max(d.1) < a.1.min(b.1)
    {
        return false;
    }
    let (s, t) = (side(a, b, c), side(a, b, d));
    let (u, v) = (side(c, d, a), side(c, d, b));
    !((s > 0.0 && t > 0.0) || (s < 0.0 && t < 0.0) || (u > 0.0 && v > 0.0) || (u < 0.0 && v < 0.0))
}

/// Whether two rings of a part touch, as overlapping letters or doubled outlines do. What
/// lies between such rings is not a hole to rely on.
fn rings_meet(part: &Part) -> bool {
    let boxes: Vec<_> = part.rings.iter().map(|r| bounds(r.iter())).collect();
    let apart = |a: &(f64, f64, f64, f64), b: &(f64, f64, f64, f64)| a.2 < b.0 || b.2 < a.0 || a.3 < b.1 || b.3 < a.1;
    for i in 0..boxes.len() {
        for j in i + 1..boxes.len() {
            if apart(&boxes[i], &boxes[j]) {
                continue;
            }
            for (a, b) in ring_edges(&part.rings[i], true) {
                if apart(&bounds([a, b].iter()), &boxes[j]) {
                    continue;
                }
                if ring_edges(&part.rings[j], true).any(|(c, d)| segments_meet(a, b, c, d)) {
                    return true;
                }
            }
        }
    }
    false
}

/// A unit at one angle, with its rows measured from its own top left corner.
struct Piece {
    w: f64,
    h: f64,
    angle: f64,
    rows: Rows,
    /// The widest interval of each row, and the order to test rows in: the rows most likely
    /// to be blocked, spread over the piece, come first.
    widest: Vec<f64>,
    order: Vec<usize>,
    key: Vec<i64>,
}

fn make_piece(unit: &[Part], center: Point, angle: f64, step: f64, boxes: bool) -> Piece {
    let (s, c) = if angle == 0.0 { (0.0, 1.0) } else { angle.to_radians().sin_cos() };
    let mut turned: Vec<Part> = unit
        .iter()
        .map(|part| Part {
            rings: part
                .rings
                .iter()
                .map(|ring| {
                    if angle == 0.0 {
                        return ring.clone();
                    }
                    ring.iter()
                        .map(|p| {
                            let (dx, dy) = (p.0 - center.0, p.1 - center.1);
                            (center.0 + c * dx - s * dy, center.1 + s * dx + c * dy)
                        })
                        .collect()
                })
                .collect(),
            closed: part.closed.clone(),
            holes: part.holes,
        })
        .collect();
    let b = unit_bounds(&turned);
    if boxes {
        turned = vec![Part {
            rings: vec![vec![(b.0, b.1), (b.2, b.1), (b.2, b.3), (b.0, b.3)]],
            closed: vec![true],
            holes: false,
        }];
    }
    for p in turned.iter_mut().flat_map(|part| part.rings.iter_mut().flatten()) {
        *p = (p.0 - b.0, p.1 - b.1);
    }
    let (w, h) = (b.2 - b.0, b.3 - b.1);
    let count = (((h - EDGE_EPS) / step).ceil()).clamp(1.0, MAX_ROWS + 1.0) as usize;
    let mut rows: Rows = vec![Vec::new(); count];
    for part in &turned {
        cover_part(part, 0.0, step, &mut rows);
    }
    let quantized = |v: f64| (v * 1e6).round() as i64;
    let mut key = vec![quantized(w), quantized(h)];
    for row in &mut rows {
        merge(row);
        key.push(row.len() as i64);
        key.extend(row.iter().flat_map(|&(l, r)| [quantized(l), quantized(r)]));
    }
    let widest: Vec<f64> = rows.iter().map(|row| row.iter().fold(0.0, |w: f64, &(l, r)| w.max(r - l))).collect();
    let mut order: Vec<usize> = Vec::with_capacity(count);
    order.extend((0..count).max_by(|&a, &b| widest[a].total_cmp(&widest[b])));
    let mut listed = vec![false; count];
    listed[order[0]] = true;
    let mut stride = count.next_power_of_two();
    while stride > 0 {
        for k in (0..count).step_by(stride) {
            if !std::mem::replace(&mut listed[k], true) {
                order.push(k);
            }
        }
        stride /= 2;
    }
    Piece { w, h, angle, rows, widest, order, key }
}

/// Blocks everything within `gap` of `source`, whose first row is row `at` of `sheet`, and
/// returns the rows that changed.
fn block(source: &Rows, at: usize, x: f64, gap: f64, step: f64, sheet: &mut Rows) -> std::ops::Range<usize> {
    let reach = if gap > 0.0 { (gap / step).floor() as isize + 1 } else { 0 };
    for j in -reach..=reach {
        let apart = (j.unsigned_abs().saturating_sub(1)) as f64 * step;
        if j != 0 && apart >= gap - 1e-9 {
            continue;
        }
        let wide = (gap * gap - apart * apart).max(0.0).sqrt() + EDGE_EPS;
        for (k, row) in source.iter().enumerate() {
            let to = at as isize + k as isize + j;
            if to >= 0 && (to as usize) < sheet.len() {
                sheet[to as usize].extend(row.iter().map(|&(l, r)| (x + l - wide, x + r + wide)));
            }
        }
    }
    let low = (at as isize - reach).max(0) as usize;
    let high = ((at + source.len()) as isize + reach).clamp(0, sheet.len() as isize) as usize;
    if low >= high {
        return 0..0;
    }
    sheet[low..high].iter_mut().for_each(merge);
    low..high
}

/// The widest free stretch of a row between 0 and `width`.
fn widest_gap(row: &[Interval], width: f64) -> f64 {
    let (mut from, mut gap) = (0.0_f64, 0.0_f64);
    for &(l, r) in row {
        gap = gap.max(l.min(width) - from);
        from = from.max(r);
    }
    gap.max(width - from)
}

/// The leftmost x from 0 to `max_x` where the piece is clear of everything, with its top at row `at`.
fn leftmost(piece: &Piece, at: usize, max_x: f64, sheet: &Rows, room: &[f64]) -> Option<f64> {
    if piece.widest.iter().zip(&room[at..]).any(|(wide, gap)| *wide > gap + 2.0 * FIT_EPS) {
        return None;
    }
    let mut x = 0.0;
    let n = piece.rows.len();
    let (mut turn, mut clear) = (0, 0);
    // Each blocked row pushes x right to the first place that row allows; done when all agree.
    while clear < n {
        let k = piece.order[turn];
        if let Some(taken) = sheet.get(at + k).filter(|row| !row.is_empty()) {
            let before = x;
            let mut again = true;
            while again {
                again = false;
                for &(l, r) in &piece.rows[k] {
                    let i = taken.partition_point(|b| b.1 <= x + l);
                    if i < taken.len() && taken[i].0 < x + r {
                        let next = taken[i].1 - l;
                        // Rounding may leave x + l just short of the edge it was moved to.
                        x = if next > x { next } else { x + EDGE_EPS };
                        if !(x <= max_x) {
                            return None;
                        }
                        again = true;
                    }
                }
            }
            if x != before {
                clear = 0;
            }
        }
        clear += 1;
        turn = (turn + 1) % n;
    }
    Some(x)
}

struct Placement {
    angle: f64,
    /// The top left corner of the turned unit's bounds.
    at: Point,
}

#[allow(clippy::too_many_arguments)]
fn pack(
    units: &[Vec<Part>],
    border: &Part,
    fixed: &[Part],
    area: (f64, f64, f64, f64),
    padding: f64,
    rotations: u32,
    boxes: bool,
) -> Vec<Option<Placement>> {
    let mut out: Vec<Option<Placement>> = units.iter().map(|_| None).collect();
    let half = padding / 2.0;
    let (x0, y0) = (area.0 + half, area.1 + half);
    let (width, height) = (area.2 - padding, area.3 - padding);
    if !(width >= -FIT_EPS && height >= -FIT_EPS) || !(x0 + width).is_finite() || !(y0 + height).is_finite() {
        return out;
    }
    let step = ROW_MM.max(height / MAX_ROWS);
    let count = ((height / step).ceil() as usize).max(1);
    let mut sheet: Rows = vec![Vec::new(); count];
    // What is blocked from the start, over rows above and below the area too, so that edges
    // there keep their distance.
    let mut stamp = |gap: f64, cover: &dyn Fn(f64, &mut Rows)| {
        let extra = (gap / step).ceil() as usize + 2;
        let top = -(extra as f64) * step;
        let mut covered: Rows = vec![Vec::new(); count + 2 * extra];
        cover(top, &mut covered);
        covered.iter_mut().for_each(merge);
        let mut all: Rows = vec![Vec::new(); covered.len()];
        block(&covered, 0, 0.0, gap, step, &mut all);
        for (row, blocked) in sheet.iter_mut().zip(&mut all[extra..]) {
            row.append(blocked);
            merge(row);
        }
    };
    let moved = |part: &Part| Part {
        rings: part.rings.iter().map(|r| r.iter().map(|p| (p.0 - x0, p.1 - y0)).collect()).collect(),
        closed: part.closed.clone(),
        holes: part.holes,
    };
    if !border.rings.is_empty() {
        let border = moved(border);
        stamp(half, &|top, outside| {
            let crossed = crossings(border.rings.iter(), top, step, outside.len());
            for (row, xs) in outside.iter_mut().zip(crossed) {
                let mut from = f64::NEG_INFINITY;
                for pair in xs.chunks_exact(2) {
                    row.push((from, pair[0].0));
                    from = pair[1].0;
                }
                row.push((from, f64::INFINITY));
            }
            for ring in &border.rings {
                for (a, b) in ring_edges(ring, true) {
                    cover_edge(a, b, top, step, outside);
                }
            }
        });
    }
    if !fixed.is_empty() {
        let fixed: Vec<Part> = fixed.iter().map(moved).collect();
        stamp(padding, &|top, covered| fixed.iter().for_each(|part| cover_part(part, top, step, covered)));
    }

    let mut room: Vec<f64> = sheet.iter().map(|row| widest_gap(row, width)).collect();
    let mut order: Vec<usize> = (0..units.len()).collect();
    let size = |u: usize| {
        let b = unit_bounds(&units[u]);
        (b.2 - b.0) * (b.3 - b.1)
    };
    let sizes: Vec<f64> = (0..units.len()).map(size).collect();
    order.sort_by(|&a, &b| sizes[b].total_cmp(&sizes[a]));

    let turns = rotations.max(1);
    // Rows already known to have no room for a piece. The sheet only fills up, so they stay so.
    let mut tried: HashMap<Vec<i64>, usize> = HashMap::new();
    for u in order {
        let b = unit_bounds(&units[u]);
        if !((b.2 - b.0).is_finite() && (b.3 - b.1).is_finite()) {
            continue;
        }
        let center = (b.0 + (b.2 - b.0) / 2.0, b.1 + (b.3 - b.1) / 2.0);
        let mut best: Option<(f64, f64, usize, Piece)> = None;
        for turn in 0..turns {
            let angle = 360.0 * turn as f64 / turns as f64;
            let piece = make_piece(&units[u], center, angle, step, boxes);
            if piece.w > width + FIT_EPS || piece.h > height + FIT_EPS {
                continue;
            }
            let max_x = (width - piece.w).max(0.0) + FIT_EPS;
            let from = tried.get(&piece.key).copied().unwrap_or(0);
            let mut k = from;
            while k < count && k as f64 * step + piece.h <= height + FIT_EPS {
                let bottom = k as f64 * step + piece.h;
                if best.as_ref().is_some_and(|cur| bottom > cur.0 + FIT_EPS) {
                    break;
                }
                if let Some(x) = leftmost(&piece, k, max_x, &sheet, &room) {
                    let better = best
                        .as_ref()
                        .is_none_or(|cur| bottom < cur.0 - FIT_EPS || x < cur.1 - FIT_EPS);
                    tried.insert(piece.key.clone(), k);
                    if better {
                        best = Some((bottom, x, k, piece));
                    }
                    break;
                }
                k += 1;
                if k as f64 * step + piece.h > height + FIT_EPS || k >= count {
                    tried.insert(piece.key.clone(), k);
                }
            }
        }
        if let Some((_, x, k, piece)) = best {
            for row in block(&piece.rows, k, x, padding, step, &mut sheet) {
                room[row] = widest_gap(&sheet[row], width);
            }
            out[u] = Some(Placement { angle: piece.angle, at: (x0 + x, y0 + k as f64 * step) });
        }
    }
    out
}

/// Numbers parts so that those whose material touches, or lies inside another's outline, share one.
fn touching(parts: &[Part]) -> Vec<usize> {
    fn find(root: &mut [usize], mut i: usize) -> usize {
        while root[i] != i {
            root[i] = root[root[i]];
            i = root[i];
        }
        i
    }
    let mut root: Vec<usize> = (0..parts.len()).collect();
    let b = bounds(parts.iter().flat_map(|p| p.rings.iter().flatten()));
    if !(b.3 - b.1).is_finite() {
        return root;
    }
    let step = ROW_MM.max((b.3 - b.1) / MAX_ROWS);
    let count = (((b.3 - b.1) / step).ceil() as usize).max(1);
    let mut rows: Vec<Vec<(f64, f64, usize)>> = vec![Vec::new(); count];
    for (number, part) in parts.iter().enumerate() {
        let own = bounds(part.rings.iter().flatten());
        let first = (((own.1 - b.1) / step).floor() as usize).min(count - 1);
        let tall = ((own.3 - own.1) / step).ceil() as usize + 2;
        let mut covered: Rows = vec![Vec::new(); tall.min(count - first)];
        cover_part(part, b.1 + first as f64 * step, step, &mut covered);
        for (k, row) in covered.iter_mut().enumerate() {
            merge(row);
            rows[first + k].extend(row.iter().map(|&(l, r)| (l, r, number)));
        }
    }
    for row in &mut rows {
        row.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
        let mut right = (f64::NEG_INFINITY, 0);
        for &(l, r, number) in row.iter() {
            if l <= right.0 {
                let (a, b) = (find(&mut root, right.1), find(&mut root, number));
                root[a.max(b)] = a.min(b);
            }
            if r > right.0 {
                right = (r, number);
            }
        }
    }
    (0..parts.len()).map(|i| find(&mut root, i)).collect()
}

/// Reads rings into parts. `ring_part` is ascending; the rings of a part share its flags for holes.
unsafe fn read_parts(
    coords: *const f64,
    n_coords: usize,
    ring_offsets: *const u32,
    ring_flags: *const u8,
    ring_part: *const u32,
    n_rings: usize,
) -> Result<Vec<Part>, i32> {
    if coords.is_null() || ring_offsets.is_null() || ring_flags.is_null() || ring_part.is_null() {
        return Err(STATUS_NULL_PTR);
    }
    if n_rings == 0 || n_rings > u32::MAX as usize {
        return Err(STATUS_INVALID_OFFSETS);
    }
    let offsets = unsafe { slice::from_raw_parts(ring_offsets, n_rings + 1) };
    if offsets[0] != 0 || offsets.windows(2).any(|w| w[1] <= w[0]) {
        return Err(STATUS_INVALID_OFFSETS);
    }
    if (offsets[n_rings] as usize).checked_mul(2) != Some(n_coords) {
        return Err(STATUS_INVALID_OFFSETS);
    }
    let coords = unsafe { slice::from_raw_parts(coords, n_coords) };
    if coords.iter().any(|v| !v.is_finite()) {
        return Err(STATUS_NON_FINITE);
    }
    let flags = unsafe { slice::from_raw_parts(ring_flags, n_rings) };
    let numbers = unsafe { slice::from_raw_parts(ring_part, n_rings) };
    let mut parts: Vec<Part> = Vec::new();
    for ring in 0..n_rings {
        // Parts are numbered 0, 1, 2, ... with none left out.
        let expected = parts.len();
        if numbers[ring] as usize == expected {
            parts.push(Part { rings: Vec::new(), closed: Vec::new(), holes: true });
        } else if numbers[ring] as usize + 1 != expected {
            return Err(STATUS_INVALID_OFFSETS);
        }
        let part = parts.last_mut().expect("a part was just added");
        let span = 2 * offsets[ring] as usize..2 * offsets[ring + 1] as usize;
        part.rings.push(coords[span].chunks_exact(2).map(|p| (p[0], p[1])).collect());
        part.closed.push(flags[ring] & RING_CLOSED != 0);
        part.holes &= flags[ring] & (RING_CLOSED | RING_HOLES) == RING_CLOSED | RING_HOLES;
    }
    for part in &mut parts {
        part.holes = part.holes && !rings_meet(part);
    }
    Ok(parts)
}

/// Packs units into an area by their outlines, largest first, each where its lower edge is
/// highest on the page and then leftmost.
///
/// Rings are listed with offsets into `coords` (in points), flags and a part number; parts
/// are listed with a unit number. Both are ascending from 0 without gaps. With
/// `border_parts` = 1, part 0 is the closed border to stay inside. The next `fixed_parts` stay
/// where they are and the units keep `padding` from them. The units follow.
/// With `boxes`, units keep their bounding boxes apart instead of their outlines.
///
/// Writes `1` or `0` into `out_placed[u]`, degrees into `out_angles[u]`, and the top left
/// corner of the turned unit's bounds into `out_at[2*u..2*u+2]`.
///
/// # Safety
///
/// `ring_offsets` must be valid for `n_rings + 1` elements, `ring_flags` and `ring_part` for
/// `n_rings`, `coords` for `n_coords`, `part_unit` for `n_parts`, `out_placed` and
/// `out_angles` for `n_units`, and `out_at` for `2 * n_units`.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn cutline_nest_outlines(
    coords: *const f64,
    n_coords: usize,
    ring_offsets: *const u32,
    ring_flags: *const u8,
    ring_part: *const u32,
    n_rings: usize,
    part_unit: *const u32,
    n_parts: usize,
    n_units: usize,
    border_parts: u32,
    fixed_parts: usize,
    area_x: f64,
    area_y: f64,
    area_w: f64,
    area_h: f64,
    padding: f64,
    rotations: u32,
    boxes: u8,
    out_placed: *mut u8,
    out_angles: *mut f64,
    out_at: *mut f64,
) -> i32 {
    crate::ffi_guard(STATUS_INTERNAL, || {
        if part_unit.is_null() || out_placed.is_null() || out_angles.is_null() || out_at.is_null() {
            return STATUS_NULL_PTR;
        }
        if [area_x, area_y, area_w, area_h, padding].iter().any(|v| !v.is_finite())
            || area_w < 0.0
            || area_h < 0.0
            || padding < 0.0
        {
            return STATUS_NON_FINITE;
        }
        if rotations > MAX_ROTATIONS {
            return STATUS_LIMIT;
        }
        let mut parts = match unsafe { read_parts(coords, n_coords, ring_offsets, ring_flags, ring_part, n_rings) } {
            Ok(parts) => parts,
            Err(status) => return status,
        };
        if parts.len() != n_parts || border_parts > 1 || fixed_parts > n_parts || n_units == 0 || n_units > n_parts {
            return STATUS_INVALID_OFFSETS;
        }
        let numbers = unsafe { slice::from_raw_parts(part_unit, n_parts) };
        let mut border = Part { rings: Vec::new(), closed: Vec::new(), holes: true };
        let mut fixed = parts.split_off(border_parts as usize);
        if fixed_parts > fixed.len() {
            return STATUS_INVALID_OFFSETS;
        }
        let rest = fixed.split_off(fixed_parts);
        if let Some(part) = parts.pop() {
            border = part;
        }
        let mut units: Vec<Vec<Part>> = Vec::with_capacity(n_units);
        for (part, &unit) in rest.into_iter().zip(&numbers[border_parts as usize + fixed_parts..]) {
            if unit as usize == units.len() {
                units.push(Vec::new());
            } else if unit as usize + 1 != units.len() {
                return STATUS_INVALID_OFFSETS;
            }
            units.last_mut().expect("a unit was just added").push(part);
        }
        if units.len() != n_units {
            return STATUS_INVALID_OFFSETS;
        }
        let placed = pack(&units, &border, &fixed, (area_x, area_y, area_w, area_h), padding, rotations, boxes != 0);
        let out_placed = unsafe { slice::from_raw_parts_mut(out_placed, n_units) };
        let out_angles = unsafe { slice::from_raw_parts_mut(out_angles, n_units) };
        let out_at = unsafe { slice::from_raw_parts_mut(out_at, 2 * n_units) };
        for (u, placement) in placed.iter().enumerate() {
            let (flag, angle, at) = placement.as_ref().map_or((0, 0.0, (0.0, 0.0)), |p| (1, p.angle, p.at));
            out_placed[u] = flag;
            out_angles[u] = angle;
            out_at[2 * u] = at.0;
            out_at[2 * u + 1] = at.1;
        }
        STATUS_OK
    })
}

/// Numbers parts so that those that touch, or lie inside one another, share a number: the
/// lowest index among them. Parts are listed as for `cutline_nest_outlines`.
///
/// # Safety
///
/// As for `cutline_nest_outlines`; `out_cluster` must be valid for `n_parts` elements.
#[no_mangle]
pub unsafe extern "C" fn cutline_nest_touching(
    coords: *const f64,
    n_coords: usize,
    ring_offsets: *const u32,
    ring_flags: *const u8,
    ring_part: *const u32,
    n_rings: usize,
    n_parts: usize,
    out_cluster: *mut u32,
) -> i32 {
    crate::ffi_guard(STATUS_INTERNAL, || {
        if out_cluster.is_null() {
            return STATUS_NULL_PTR;
        }
        let mut parts = match unsafe { read_parts(coords, n_coords, ring_offsets, ring_flags, ring_part, n_rings) } {
            Ok(parts) => parts,
            Err(status) => return status,
        };
        if parts.len() != n_parts {
            return STATUS_INVALID_OFFSETS;
        }
        // What already sits in a hole belongs with the shape around it.
        parts.iter_mut().for_each(|part| part.holes = false);
        let out = unsafe { slice::from_raw_parts_mut(out_cluster, n_parts) };
        for (slot, number) in out.iter_mut().zip(touching(&parts)) {
            *slot = number as u32;
        }
        STATUS_OK
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rect(x: f64, y: f64, w: f64, h: f64) -> Vec<Point> {
        vec![(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    }

    fn part(rings: Vec<Vec<Point>>, holes: bool) -> Part {
        let closed = vec![true; rings.len()];
        let mut part = Part { rings, closed, holes };
        part.holes = holes && !rings_meet(&part);
        part
    }

    fn place(units: &[Vec<Part>], area: (f64, f64, f64, f64), padding: f64) -> Vec<Option<Point>> {
        let border = Part { rings: vec![], closed: vec![], holes: true };
        pack(units, &border, &[], area, padding, 1, false).into_iter().map(|p| p.map(|p| p.at)).collect()
    }

    fn frame(holes: bool) -> Vec<Part> {
        vec![part(vec![rect(0.0, 0.0, 40.0, 40.0), rect(5.0, 5.0, 30.0, 30.0)], holes)]
    }

    #[test]
    fn a_small_shape_sits_in_a_hole_only_when_the_hole_may_be_used() {
        let small = || vec![part(vec![rect(100.0, 0.0, 27.5, 27.5)], false)];
        let area = (0.0, 0.0, 42.0, 42.0);
        let at = place(&[frame(true), small()], area, 1.0)[1].unwrap();
        assert!(at.0 >= 6.5 - 1e-6 && at.0 + 27.5 <= 34.5 + 1e-6, "{at:?}");
        assert!(at.1 >= 6.5 - 1e-6 && at.1 + 27.5 <= 34.5 + 1e-6, "{at:?}");
        assert!(place(&[frame(false), small()], area, 1.0)[1].is_none());
        let mut inner = frame(true);
        inner.push(part(vec![rect(15.0, 15.0, 10.0, 10.0)], false));
        assert!(place(&[inner, small()], area, 1.0)[1].is_none(), "the unit fills its own hole");
    }

    #[test]
    fn doubled_or_crossing_rings_leave_no_hole() {
        let twice = vec![part(vec![rect(0.0, 0.0, 40.0, 40.0), rect(0.0, 0.0, 40.0, 40.0)], true)];
        let small = vec![part(vec![rect(100.0, 0.0, 10.0, 10.0)], false)];
        assert!(place(&[twice, small], (0.0, 0.0, 42.0, 42.0), 1.0)[1].is_none());
    }

    #[test]
    fn touching_parts_and_contained_parts_share_a_number() {
        let parts = [
            part(vec![rect(0.0, 0.0, 10.0, 10.0)], false),
            part(vec![rect(50.0, 0.0, 10.0, 10.0)], false),
            part(vec![rect(3.0, 3.0, 2.0, 2.0)], false),
            part(vec![rect(55.0, 5.0, 10.0, 10.0)], false),
            part(vec![rect(0.0, 30.0, 10.0, 10.0)], false),
        ];
        assert_eq!(touching(&parts), vec![0, 1, 0, 1, 4]);
    }

    #[test]
    fn an_exact_row_of_boxes_fits() {
        let units: Vec<_> = (0..4).map(|i| vec![part(vec![rect(30.0 * i as f64, 0.0, 10.0, 10.0)], false)]).collect();
        assert!(place(&units, (0.0, 0.0, 20.0, 20.0), 0.0).iter().all(Option::is_some));
    }
}
