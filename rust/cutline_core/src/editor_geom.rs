//! Design canvas geometry for `cutline/editor_model.py`: outlines of shapes, and the point and box tests
//! made against them.
//!
//! Float operations follow the order of the Python they replaced, so results match bit for bit.

use std::slice;

use crate::studio3_order::py_hypot;

pub const STATUS_NULL_PTR: i64 = 1;
pub const STATUS_INVALID_INPUT: i64 = 2;
pub const STATUS_OVERFLOW: i64 = 3;
pub const STATUS_INTERNAL: i64 = 4;

/// `xy` holds points of the page.
pub const MODE_PAGE: i32 = 0;
/// `xy` holds points in the 0..1 frame of the shape.
pub const MODE_FRAME: i32 = 1;
/// An ellipse of `n` points filling the frame; `xy` is not read.
pub const MODE_ELLIPSE: i32 = 2;

const MAX_POINTS: usize = isize::MAX as usize / 4096;

type Point = (f64, f64);

/// Where the finished points go: turned and flipped, counted, measured and written.
struct Sink<'a> {
    turn: Option<[f64; 6]>,
    out: &'a mut [f64],
    count: usize,
    extent: [f64; 4],
}

impl Sink<'_> {
    fn push(&mut self, (mut x, mut y): Point) {
        if let Some([cx, cy, cfx, sfy, sfx, cfy]) = self.turn {
            (x, y) = (cx + cfx * (x - cx) - sfy * (y - cy), cy + sfx * (x - cx) + cfy * (y - cy));
        }
        if let Some(slot) = self.out.get_mut(2 * self.count..2 * self.count + 2) {
            slot[0] = x;
            slot[1] = y;
        }
        // The comparisons of Python's min() and max(), which keep the first of equal values.
        let e = &mut self.extent;
        if self.count == 0 {
            *e = [x, y, x, y];
        } else {
            if x < e[0] {
                e[0] = x;
            }
            if y < e[1] {
                e[1] = y;
            }
            if x > e[2] {
                e[2] = x;
            }
            if y > e[3] {
                e[3] = y;
            }
        }
        self.count += 1;
    }
}

fn cubic_point(p0: Point, c1: Point, c2: Point, p3: Point, t: f64) -> Point {
    let u = 1.0 - t;
    let (a, b, c, d) = (u * u * u, 3.0 * u * u * t, 3.0 * u * t * t, t * t * t);
    (a * p0.0 + b * c1.0 + c * c2.0 + d * p3.0, a * p0.1 + b * c1.1 + c * c2.1 + d * p3.1)
}

fn dist(a: Point, b: Point) -> f64 {
    py_hypot(a.0 - b.0, a.1 - b.1)
}

/// One path with Bezier handles, `handles` being (in x, in y, out x, out y) per point in the frame. A
/// point without a handle has the point itself there. Returns false for a segment of no finite length.
fn flatten(xy: &[f64], handles: &[f64], closed: bool, place: impl Fn(f64, f64) -> Point, sink: &mut Sink) -> bool {
    let count = xy.len() / 2;
    let anchor = |i: usize| place(xy[2 * i], xy[2 * i + 1]);
    let first = anchor(0);
    let mut last = first;
    let mut emitted = 1usize;
    sink.push(first);
    for i in 0..if closed { count } else { count - 1 } {
        let j = (i + 1) % count;
        let (a, b) = (anchor(i), anchor(j));
        let c1 = place(handles[4 * i + 2], handles[4 * i + 3]);
        let c2 = place(handles[4 * j], handles[4 * j + 1]);
        if c1 == a && c2 == b {
            sink.push(b);
            last = b;
            emitted += 1;
            continue;
        }
        let length = (dist(a, c1) + dist(c1, c2) + dist(c2, b)) / 0.4;
        if !length.is_finite() {
            return false;
        }
        let steps = length.round_ties_even().clamp(8.0, 64.0) as u32;
        for step in 1..=steps {
            last = cubic_point(a, c1, c2, b, step as f64 / steps as f64);
            sink.push(last);
        }
        emitted += steps as usize;
    }
    if closed && emitted > 1 && last == first {
        // The dropped point repeats the first, so the extent already covers it.
        sink.count -= 1;
    }
    true
}

/// Rings given by `offsets` (`rings + 1` point indices), or one ring of all `n` points when it is null.
unsafe fn ring_offsets<'a>(offsets: *const usize, rings: usize, n: usize, one: &'a mut [usize; 2]) -> Option<&'a [usize]> {
    if offsets.is_null() {
        *one = [0, n];
        return Some(&one[..]);
    }
    if rings >= MAX_POINTS {
        return None;
    }
    let offsets = slice::from_raw_parts(offsets, rings + 1);
    let ordered = offsets[0] == 0 && offsets[rings] == n && offsets.windows(2).all(|w| w[0] <= w[1]);
    ordered.then_some(offsets)
}

/// The outline of a shape on the page. Writes up to `cap` points to `out` (which may be null with `cap`
/// zero) and, when there is at least one point, (min x, min y, max x, max y) to `extent`. Returns the
/// number of points, which may exceed `cap`, or a negated status. Without handles each ring of the
/// result has as many points as its input; with them, `starts` tells where each ring begins.
///
/// # Safety
///
/// `xy` holds `2 * n` values (unused for `MODE_ELLIPSE`), `offsets` is null or holds `rings + 1` values,
/// `handles` is null or holds `4 * n` values, `params` holds 10 values (x, y, width and height of the
/// frame, then center x and y, cos * flip x, sin * flip y, sin * flip x and cos * flip y, which are read
/// only when `turned`), `out` holds `2 * cap` values and `extent` 4. `starts` is null or holds `rings + 1`
/// values, and is written only when `handles` and `offsets` are given.
#[no_mangle]
pub unsafe extern "C" fn cutline_editor_outline(
    mode: i32,
    xy: *const f64,
    n: usize,
    offsets: *const usize,
    rings: usize,
    handles: *const f64,
    closed: i32,
    params: *const f64,
    turned: i32,
    out: *mut f64,
    cap: usize,
    extent: *mut f64,
    starts: *mut usize,
) -> i64 {
    crate::ffi_guard(-STATUS_INTERNAL, || unsafe {
        if extent.is_null() || params.is_null() || (out.is_null() && cap > 0) || (mode != MODE_ELLIPSE && xy.is_null() && n > 0) {
            return -STATUS_NULL_PTR;
        }
        if n > MAX_POINTS || cap > MAX_POINTS {
            return -STATUS_OVERFLOW;
        }
        if !matches!(mode, MODE_PAGE | MODE_FRAME | MODE_ELLIPSE) {
            return -STATUS_INVALID_INPUT;
        }
        let xy: &[f64] = if mode == MODE_ELLIPSE || n == 0 { &[] } else { slice::from_raw_parts(xy, 2 * n) };
        let out: &mut [f64] = if cap == 0 { &mut [] } else { slice::from_raw_parts_mut(out, 2 * cap) };
        let [x, y, w, h, turn @ ..] = params.cast::<[f64; 10]>().read_unaligned();
        let turn = (turned != 0).then_some(turn);
        let mut sink = Sink { turn, out, count: 0, extent: [0.0; 4] };
        let place = |px: f64, py: f64| (x + px * w, y + py * h);
        if mode == MODE_ELLIPSE {
            let (rx, ry) = (w / 2.0, h / 2.0);
            for i in 0..n {
                let angle = 2.0 * std::f64::consts::PI * i as f64 / n as f64;
                sink.push((x + rx * (1.0 + angle.cos()), y + ry * (1.0 + angle.sin())));
            }
        } else if !handles.is_null() {
            let mut one = [0; 2];
            let Some(ends) = ring_offsets(offsets, rings, n, &mut one) else {
                return -STATUS_INVALID_INPUT;
            };
            if mode != MODE_FRAME || ends.windows(2).any(|w| w[0] == w[1]) {
                return -STATUS_INVALID_INPUT;
            }
            let handles = slice::from_raw_parts(handles, 4 * n);
            let starts = if offsets.is_null() { std::ptr::null_mut() } else { starts };
            for (i, w) in ends.windows(2).enumerate() {
                if !starts.is_null() {
                    *starts.add(i) = sink.count;
                }
                if !flatten(&xy[2 * w[0]..2 * w[1]], &handles[4 * w[0]..4 * w[1]], closed != 0, place, &mut sink) {
                    return -STATUS_INVALID_INPUT;
                }
            }
            if !starts.is_null() {
                *starts.add(ends.len() - 1) = sink.count;
            }
        } else {
            // The rings lie end to end, so their bounds need no separate pass.
            let mut one = [0; 2];
            if ring_offsets(offsets, rings, n, &mut one).is_none() {
                return -STATUS_INVALID_INPUT;
            }
            for p in xy.chunks_exact(2) {
                sink.push(if mode == MODE_FRAME { place(p[0], p[1]) } else { (p[0], p[1]) });
            }
        }
        if sink.count > 0 {
            *extent.cast::<[f64; 4]>() = sink.extent;
        }
        sink.count as i64
    })
}

/// The points of each ring as (x, y) pairs, after checking the pointers and offsets.
unsafe fn rings_of<'a>(
    xy: *const f64,
    offsets: *const usize,
    rings: usize,
    n: usize,
) -> Result<impl Iterator<Item = &'a [[f64; 2]]> + Clone, i64> {
    if offsets.is_null() || (xy.is_null() && n > 0) {
        return Err(STATUS_NULL_PTR);
    }
    if n > MAX_POINTS {
        return Err(STATUS_OVERFLOW);
    }
    let mut one = [0; 2];
    if ring_offsets(offsets, rings, n, &mut one).is_none() {
        return Err(STATUS_INVALID_INPUT);
    }
    let offsets: &'a [usize] = slice::from_raw_parts(offsets, rings + 1);
    let points: &'a [[f64; 2]] = if n == 0 { &[] } else { slice::from_raw_parts(xy.cast(), n) };
    Ok(offsets.windows(2).map(move |w| &points[w[0]..w[1]]))
}

/// The segments of a ring, with the closing one last.
fn edges(ring: &[[f64; 2]], closed: bool) -> impl Iterator<Item = ([f64; 2], [f64; 2])> + '_ {
    let count = if closed { ring.len() } else { ring.len().saturating_sub(1) };
    (0..count).map(move |i| (ring[i], ring[if i + 1 == ring.len() { 0 } else { i + 1 }]))
}

fn near(point: Point, a: [f64; 2], b: [f64; 2], tolerance: f64) -> bool {
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let mut t = 0.0;
    if a != b {
        let u = ((point.0 - a[0]) * dx + (point.1 - a[1]) * dy) / (dx * dx + dy * dy);
        let low = if u < 1.0 { u } else { 1.0 };
        t = if low > 0.0 { low } else { 0.0 };
    }
    dist(point, (a[0] + t * dx, a[1] + t * dy)) <= tolerance
}

/// Whether the point is inside the closed rings by the even-odd rule (`toolpath._inside`), or within
/// `tolerance` of a segment. Returns 1, 0 or a negated status.
///
/// # Safety
///
/// `xy` holds `2 * n` values and `offsets` `rings + 1` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_editor_hit(
    xy: *const f64,
    offsets: *const usize,
    rings: usize,
    n: usize,
    closed: i32,
    px: f64,
    py: f64,
    tolerance: f64,
) -> i64 {
    crate::ffi_guard(-STATUS_INTERNAL, || unsafe {
        let all = match rings_of(xy, offsets, rings, n) {
            Ok(all) => all,
            Err(status) => return -status,
        };
        let closed = closed != 0;
        if closed {
            let mut inside = false;
            for (a, b) in all.clone().flat_map(|ring| edges(ring, true)) {
                if (a[1] > py) != (b[1] > py) && px < a[0] + (b[0] - a[0]) * (py - a[1]) / (b[1] - a[1]) {
                    inside = !inside;
                }
            }
            if inside {
                return 1;
            }
        }
        all.flat_map(|ring| edges(ring, closed)).any(|(a, b)| near((px, py), a, b, tolerance)) as i64
    })
}

/// Liang-Barsky: is any part of the segment a-b inside the box?
fn meets_box(a: [f64; 2], b: [f64; 2], [left, top, right, bottom]: [f64; 4]) -> bool {
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let (mut enter, mut leave) = (0.0, 1.0);
    for (step, room) in [(-dx, a[0] - left), (dx, right - a[0]), (-dy, a[1] - top), (dy, bottom - a[1])] {
        if step == 0.0 {
            if room < 0.0 {
                return false;
            }
        } else if step < 0.0 {
            if room / step > enter {
                enter = room / step;
            }
        } else if room / step < leave {
            leave = room / step;
        }
        if enter > leave {
            return false;
        }
    }
    true
}

/// Whether a point of an outline is inside the box or a segment of it crosses the box. Returns 1, 0 or
/// a negated status.
///
/// # Safety
///
/// `xy` holds `2 * n` values and `offsets` `rings + 1` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_editor_touched(
    xy: *const f64,
    offsets: *const usize,
    rings: usize,
    n: usize,
    closed: i32,
    left: f64,
    top: f64,
    right: f64,
    bottom: f64,
) -> i64 {
    crate::ffi_guard(-STATUS_INTERNAL, || unsafe {
        let mut all = match rings_of(xy, offsets, rings, n) {
            Ok(all) => all,
            Err(status) => return -status,
        };
        all.any(|ring| {
            ring.iter().any(|p| left <= p[0] && p[0] <= right && top <= p[1] && p[1] <= bottom)
                || edges(ring, closed != 0).any(|(a, b)| meets_box(a, b, [left, top, right, bottom]))
        }) as i64
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn outline(handles: &[f64], cap: usize, out: &mut [f64]) -> i64 {
        let xy = [0.0, 0.0, 1.0, 0.0, 1.0, 1.0];
        let params = [0.0, 0.0, 10.0, 10.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0];
        let mut extent = [0.0; 4];
        unsafe {
            cutline_editor_outline(MODE_FRAME, xy.as_ptr(), 3, std::ptr::null(), 0, handles.as_ptr(), 1,
                                   params.as_ptr(), 0, out.as_mut_ptr(), cap, extent.as_mut_ptr(), std::ptr::null_mut())
        }
    }

    #[test]
    fn a_short_buffer_is_not_overrun() {
        let handles = [0.0, 0.0, 0.5, -0.5, 1.0, 0.0, 1.0, 0.0, 1.0, 1.0, 1.0, 1.0];
        let mut out = [7.0; 6];
        let count = outline(&handles, 2, &mut out);
        assert!(count > 3);
        assert_eq!(&out[4..], &[7.0, 7.0]);
    }

    #[test]
    fn each_curved_ring_closes_on_itself_and_reports_its_start() {
        // Two triangles, the second with one curved side.
        let xy = [0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0, 1.0, 1.0];
        let mut handles: Vec<f64> = xy.chunks_exact(2).flat_map(|p| [p[0], p[1], p[0], p[1]]).collect();
        handles[14] = 0.5;
        handles[15] = -0.5;
        let params = [0.0, 0.0, 10.0, 10.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0];
        let run = |offsets: &[usize]| {
            let (mut out, mut extent, mut starts) = ([0.0; 512], [0.0; 4], [9usize; 3]);
            let count = unsafe {
                cutline_editor_outline(MODE_FRAME, xy.as_ptr(), 6, offsets.as_ptr(), offsets.len() - 1,
                                       handles.as_ptr(), 1, params.as_ptr(), 0, out.as_mut_ptr(), 256,
                                       extent.as_mut_ptr(), starts.as_mut_ptr())
            };
            (count, out, starts)
        };
        let (count, out, starts) = run(&[0, 3, 6]);
        assert_eq!(starts, [0, 3, count as usize]);
        assert!(count > 9);
        assert_eq!(&out[..8], &[0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 0.0]);
        assert_eq!(run(&[0, 0, 6]).0, -STATUS_INVALID_INPUT);
    }

    #[test]
    fn bad_offsets_are_refused() {
        let xy = [0.0; 4];
        let offsets = [0usize, 3];
        let status = unsafe { cutline_editor_hit(xy.as_ptr(), offsets.as_ptr(), 1, 2, 1, 0.0, 0.0, 1.0) };
        assert_eq!(status, -STATUS_INVALID_INPUT);
    }

    #[test]
    fn edges_count_toward_a_hit() {
        let xy = [0.0, 0.0, 10.0, 0.0];
        let offsets = [0usize, 2];
        let hit = |py| unsafe { cutline_editor_hit(xy.as_ptr(), offsets.as_ptr(), 1, 2, 0, 5.0, py, 1.0) };
        assert_eq!((hit(1.0), hit(1.5)), (1, 0));
    }
}
