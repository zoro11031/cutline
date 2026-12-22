//! Bounding-box nesting kernel with polygon rotation and placement search.

use std::slice;

/// C-ABI status codes.
pub const STATUS_OK: i32 = 0;
pub const STATUS_NULL_PTR: i32 = 1;
pub const STATUS_INVALID_OFFSETS: i32 = 2;
pub const STATUS_NON_FINITE: i32 = 3;
/// `rotations` is above `MAX_ROTATIONS`.
pub const STATUS_LIMIT: i32 = 4;
/// A panic was caught at the C boundary.
pub const STATUS_INTERNAL: i32 = 5;

/// Most rotation angles tried per unit. Each angle allocates and scans; the
/// interface offers at most 8.
pub const MAX_ROTATIONS: u32 = 3600;

const FIT_EPS: f64 = 1e-6;

#[derive(Clone, Copy, Debug)]
struct Point {
    x: f64,
    y: f64,
}

#[derive(Clone, Copy, Debug)]
struct PlacedBox {
    x: f64,
    y: f64,
    w: f64,
    h: f64,
}

#[derive(Clone, Copy, Debug)]
struct BestPlacement {
    y: f64,
    x: f64,
    w: f64,
    h: f64,
    angle: f64,
    rot_min_x: f64,
    rot_min_y: f64,
}

struct UnitInfo<'a> {
    points: &'a [Point],
    area: f64,
    cx: f64,
    cy: f64,
    bounds: (f64, f64, f64, f64),
}

#[inline]
fn points_bounds(pts: &[Point]) -> (f64, f64, f64, f64) {
    let mut min_x = f64::INFINITY;
    let mut min_y = f64::INFINITY;
    let mut max_x = f64::NEG_INFINITY;
    let mut max_y = f64::NEG_INFINITY;
    for &p in pts {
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
    (min_x, min_y, max_x, max_y)
}

#[inline]
fn rotated_bounds(pts: &[Point], cx: f64, cy: f64, angle_deg: f64) -> (f64, f64, f64, f64) {
    if angle_deg == 0.0 {
        return points_bounds(pts);
    }
    let rad = angle_deg.to_radians();
    let c = rad.cos();
    let s = rad.sin();
    let mut min_x = f64::INFINITY;
    let mut min_y = f64::INFINITY;
    let mut max_x = f64::NEG_INFINITY;
    let mut max_y = f64::NEG_INFINITY;
    for &p in pts {
        let dx = p.x - cx;
        let dy = p.y - cy;
        let rx = cx + c * dx - s * dy;
        let ry = cy + s * dx + c * dy;
        if rx < min_x {
            min_x = rx;
        }
        if rx > max_x {
            max_x = rx;
        }
        if ry < min_y {
            min_y = ry;
        }
        if ry > max_y {
            max_y = ry;
        }
    }
    (min_x, min_y, max_x, max_y)
}

/// Placed boxes kept sorted by `y` so a row query touches only boxes whose
/// vertical extent can intersect the row.
struct RowIndex {
    boxes: Vec<PlacedBox>,
    max_h: f64,
}

impl RowIndex {
    fn with_capacity(n: usize) -> Self {
        RowIndex {
            boxes: Vec::with_capacity(n),
            max_h: f64::NEG_INFINITY,
        }
    }

    fn insert(&mut self, pb: PlacedBox) {
        let at = self.boxes.partition_point(|b| b.y <= pb.y);
        self.boxes.insert(at, pb);
        if pb.h > self.max_h {
            self.max_h = pb.h;
        }
    }

    /// Appends every box that overlaps the band `[y, y + h)` vertically, using
    /// the same comparisons as the full overlap test.
    fn row(&self, y: f64, h: f64, out: &mut Vec<PlacedBox>) {
        out.clear();
        let hi = self.boxes.partition_point(|b| b.y < y + h - FIT_EPS);
        let max_h = self.max_h;
        let lo = self.boxes[..hi].partition_point(|b| b.y + max_h - FIT_EPS <= y);
        for pb in &self.boxes[lo..hi] {
            if y < pb.y + pb.h - FIT_EPS && pb.y < y + h - FIT_EPS {
                out.push(*pb);
            }
        }
    }
}

/// Sorts a row by left edge and fills `reach[i]` with the largest right edge
/// (`pb.x + pb.w - FIT_EPS`) among the first `i + 1` boxes.
fn prepare_row(row: &mut [PlacedBox], reach: &mut Vec<f64>) {
    row.sort_unstable_by(|a, b| a.x.total_cmp(&b.x));
    reach.clear();
    let mut top = f64::NEG_INFINITY;
    for pb in row.iter() {
        let t = pb.x + pb.w - FIT_EPS;
        if t > top {
            top = t;
        }
        reach.push(top);
    }
}

/// Returns the index of the first `x` in `xs[from..]` that does not overlap
/// any box of `row` horizontally, or `xs.len()` when none does. `xs` is
/// ascending and `row` is prepared by `prepare_row`. A box can block `x` only
/// when `pb.x < x + w - eps`, which is a prefix of the sorted row, and it does
/// block it when `x < pb.x + pb.w - eps`. For `x' >= x` the first condition
/// still holds, so every candidate below the prefix's largest right edge is
/// blocked too.
fn first_free_x(xs: &[f64], from: usize, w: f64, row: &[PlacedBox], reach: &[f64]) -> usize {
    let mut i = from;
    while i < xs.len() {
        let x = xs[i];
        let limit = x + w - FIT_EPS;
        let k = row.partition_point(|pb| pb.x < limit);
        if k == 0 || !(x < reach[k - 1]) {
            return i;
        }
        let jump = reach[k - 1];
        i += xs[i..].partition_point(|&v| v < jump);
    }
    xs.len()
}

fn nest_pack_units(
    points: &[Point],
    offsets: &[u32],
    area_x: f64,
    area_y: f64,
    area_w: f64,
    area_h: f64,
    padding: f64,
    rotations: u32,
    out_placed: &mut [u8],
    out_angles: &mut [f64],
    out_rects: &mut [f64],
) {
    let unit_count = out_placed.len();
    out_placed.fill(0);
    out_angles.fill(0.0);
    out_rects.fill(0.0);

    if unit_count == 0 {
        return;
    }

    let mut units = Vec::with_capacity(unit_count);
    for u in 0..unit_count {
        let start = offsets[u] as usize;
        let end = offsets[u + 1] as usize;
        let unit_pts = &points[start..end];
        let bounds = points_bounds(unit_pts);
        let w = bounds.2 - bounds.0;
        let h = bounds.3 - bounds.1;
        units.push(UnitInfo {
            points: unit_pts,
            area: w * h,
            cx: if w.is_finite() { bounds.0 + w * 0.5 } else { bounds.0 * 0.5 + bounds.2 * 0.5 },
            cy: if h.is_finite() { bounds.1 + h * 0.5 } else { bounds.1 * 0.5 + bounds.3 * 0.5 },
            bounds,
        });
    }

    let mut order: Vec<usize> = (0..unit_count).collect();
    order.sort_by(|&a, &b| units[b].area.total_cmp(&units[a].area));

    let n_rot = rotations.max(1);
    let angles: Vec<f64> = (0..n_rot)
        .map(|k| 360.0 * (k as f64) / (n_rot as f64))
        .collect();

    let mut placed_boxes = RowIndex::with_capacity(unit_count);
    let mut row: Vec<PlacedBox> = Vec::new();
    let mut reach: Vec<f64> = Vec::new();
    let mut xs: Vec<f64> = Vec::with_capacity(unit_count + 1);
    let mut ys: Vec<f64> = Vec::with_capacity(unit_count + 1);
    let max_x_limit = area_x + area_w + FIT_EPS;
    let max_y_limit = area_y + area_h + FIT_EPS;
    let half_pad = padding * 0.5;

    for &u in &order {
        let info = &units[u];

        xs.clear();
        xs.push(area_x);
        for pb in &placed_boxes.boxes {
            xs.push(pb.x + pb.w);
        }
        xs.sort_by(f64::total_cmp);
        xs.dedup();

        ys.clear();
        ys.push(area_y);
        for pb in &placed_boxes.boxes {
            ys.push(pb.y + pb.h);
        }
        ys.sort_by(f64::total_cmp);
        ys.dedup();

        let mut best: Option<BestPlacement> = None;

        for &angle in &angles {
            let (rmin_x, rmin_y, rmax_x, rmax_y) = if angle == 0.0 {
                info.bounds
            } else {
                rotated_bounds(info.points, info.cx, info.cy, angle)
            };
            let w = (rmax_x - rmin_x) + padding;
            let h = (rmax_y - rmin_y) + padding;
            if !rmin_x.is_finite()
                || !rmin_y.is_finite()
                || !w.is_finite()
                || !h.is_finite()
                || w < 0.0
                || h < 0.0
            {
                continue;
            }

            'y_loop: for &y in &ys {
                if !max_y_limit.is_finite() || !(y + h <= max_y_limit) {
                    break;
                }
                if let Some(ref cur) = best {
                    if y > cur.y {
                        break;
                    }
                }
                placed_boxes.row(y, h, &mut row);
                {
                    prepare_row(&mut row, &mut reach);
                    let i = first_free_x(&xs, 0, w, &row, &reach);
                    if i >= xs.len() {
                        continue;
                    }
                    let x = xs[i];
                    if !max_x_limit.is_finite() || !(x + w <= max_x_limit) {
                        continue;
                    }
                    if let Some(ref cur) = best {
                        if y == cur.y && x >= cur.x {
                            continue;
                        }
                    }
                    best = Some(BestPlacement {
                        y,
                        x,
                        w,
                        h,
                        angle,
                        rot_min_x: rmin_x,
                        rot_min_y: rmin_y,
                    });
                    break 'y_loop;
                }
            }
        }

        if let Some(b) = best {
            out_placed[u] = 1;
            out_angles[u] = b.angle;
            out_rects[4 * u] = b.x;
            out_rects[4 * u + 1] = b.y;
            out_rects[4 * u + 2] = b.x + half_pad - b.rot_min_x;
            out_rects[4 * u + 3] = b.y + half_pad - b.rot_min_y;
            placed_boxes.insert(PlacedBox {
                x: b.x,
                y: b.y,
                w: b.w,
                h: b.h,
            });
        }
    }
}

/// Packs `unit_count` shape units into `(area_x, area_y, area_w, area_h)` by
/// bounding box, largest first, trying `rotations` evenly spaced angles.
///
/// Writes `1` or `0` into `out_placed[u]`, the chosen angle in degrees into
/// `out_angles[u]`, and `[best_x, best_y, dx, dy]` into `out_rects[4*u..4*u+4]`.
/// Returns `STATUS_OK` (0) on success or a non-zero status code on invalid input.
///
/// # Safety
///
/// When `unit_count > 0`, `unit_offsets` must be valid for `unit_count + 1` elements,
/// `coords` must be valid for `n_coords` elements (a mismatch with
/// `2 * unit_offsets[unit_count]` returns `STATUS_INVALID_OFFSETS`), `out_placed`
/// and `out_angles` must be valid for `unit_count` elements, and `out_rects` must
/// be valid for `4 * unit_count` elements.
#[no_mangle]
pub unsafe extern "C" fn cutline_nest_pack(
    coords: *const f64,
    n_coords: usize,
    unit_offsets: *const u32,
    unit_count: usize,
    area_x: f64,
    area_y: f64,
    area_w: f64,
    area_h: f64,
    padding: f64,
    rotations: u32,
    out_placed: *mut u8,
    out_angles: *mut f64,
    out_rects: *mut f64,
) -> i32 {
    crate::ffi_guard(STATUS_INTERNAL, || {
        if unit_count == 0 {
            return STATUS_OK;
        }
        if coords.is_null()
            || unit_offsets.is_null()
            || out_placed.is_null()
            || out_angles.is_null()
            || out_rects.is_null()
        {
            return STATUS_NULL_PTR;
        }
        if !area_x.is_finite()
            || !area_y.is_finite()
            || !area_w.is_finite()
            || !area_h.is_finite()
            || !padding.is_finite()
            || area_w < 0.0
            || area_h < 0.0
            || padding < 0.0
        {
            return STATUS_NON_FINITE;
        }
        if rotations > MAX_ROTATIONS {
            return STATUS_LIMIT;
        }
        // Offsets are u32 and strictly increasing from 0, so a valid count fits in
        // u32. This also keeps `unit_count + 1` from wrapping.
        if unit_count > u32::MAX as usize {
            return STATUS_INVALID_OFFSETS;
        }

        let offsets_slice = unsafe { slice::from_raw_parts(unit_offsets, unit_count + 1) };
        if offsets_slice[0] != 0 {
            return STATUS_INVALID_OFFSETS;
        }
        for i in 0..unit_count {
            if offsets_slice[i + 1] <= offsets_slice[i] {
                return STATUS_INVALID_OFFSETS;
            }
        }

        let total_points = offsets_slice[unit_count] as usize;
        let Some(total_coords) = total_points.checked_mul(2) else {
            return STATUS_INVALID_OFFSETS;
        };
        // The offsets must describe exactly the coordinates passed in; a last
        // offset past `n_coords / 2` would read beyond the caller's buffer.
        if total_coords != n_coords {
            return STATUS_INVALID_OFFSETS;
        }
        let Some(rect_len) = unit_count.checked_mul(4) else {
            return STATUS_INVALID_OFFSETS;
        };

        let raw_coords = unsafe { slice::from_raw_parts(coords, total_coords) };
        let mut points = Vec::with_capacity(total_points);
        for pair in raw_coords.chunks_exact(2) {
            let x = pair[0];
            let y = pair[1];
            if !x.is_finite() || !y.is_finite() {
                return STATUS_NON_FINITE;
            }
            points.push(Point { x, y });
        }

        let out_placed_slice = unsafe { slice::from_raw_parts_mut(out_placed, unit_count) };
        let out_angles_slice = unsafe { slice::from_raw_parts_mut(out_angles, unit_count) };
        let out_rects_slice = unsafe { slice::from_raw_parts_mut(out_rects, rect_len) };

        nest_pack_units(
            &points,
            offsets_slice,
            area_x,
            area_y,
            area_w,
            area_h,
            padding,
            rotations,
            out_placed_slice,
            out_angles_slice,
            out_rects_slice,
        );

        STATUS_OK
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::ptr;

    fn pb(x: f64, y: f64, w: f64, h: f64) -> PlacedBox {
        PlacedBox { x, y, w, h }
    }

    fn naive_overlap(x: f64, y: f64, w: f64, h: f64, placed: &[PlacedBox]) -> bool {
        placed.iter().any(|b| {
            x < b.x + b.w - FIT_EPS
                && b.x < x + w - FIT_EPS
                && y < b.y + b.h - FIT_EPS
                && b.y < y + h - FIT_EPS
        })
    }

    #[test]
    fn row_index_matches_full_overlap_test() {
        let mut state = 12345_u64;
        let mut next = move || {
            state = state.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
            ((state >> 33) as f64) / ((1_u64 << 31) as f64)
        };
        let mut index = RowIndex::with_capacity(0);
        let mut all = Vec::new();
        for _ in 0..60 {
            let b = pb(
                (next() * 20.0).floor() * 5.0,
                (next() * 20.0).floor() * 5.0,
                5.0 + (next() * 4.0).floor() * 5.0,
                5.0 + (next() * 4.0).floor() * 5.0,
            );
            index.insert(b);
            all.push(b);
        }
        let mut row = Vec::new();
        let mut reach = Vec::new();
        let xs: Vec<f64> = (0..120).map(|i| i as f64 * 2.5).collect();
        for yi in 0..60 {
            let y = yi as f64 * 2.5;
            for &(w, h) in &[(5.0, 5.0), (12.5, 7.5), (30.0, 20.0), (2.5, 40.0)] {
                index.row(y, h, &mut row);
                prepare_row(&mut row, &mut reach);
                let mut at = 0;
                for (i, &x) in xs.iter().enumerate() {
                    let free = !naive_overlap(x, y, w, h, &all);
                    let found = first_free_x(&xs, at, w, &row, &reach);
                    if free {
                        assert_eq!(found, i, "y={y} w={w} h={h}");
                        break;
                    }
                    assert!(found > i, "y={y} w={w} h={h} x={x}");
                    at = i;
                }
            }
        }
    }

    #[test]
    fn row_index_keeps_boxes_sorted_and_handles_empty() {
        let mut index = RowIndex::with_capacity(3);
        let mut row = Vec::new();
        index.row(0.0, 10.0, &mut row);
        assert!(row.is_empty());
        index.insert(pb(0.0, 30.0, 5.0, 5.0));
        index.insert(pb(0.0, 10.0, 5.0, 5.0));
        index.insert(pb(0.0, 20.0, 5.0, 40.0));
        assert!(index.boxes.windows(2).all(|p| p[0].y <= p[1].y));
        index.row(34.0, 2.0, &mut row);
        assert_eq!(row.len(), 2);
        index.row(5.0, 5.0, &mut row);
        assert!(row.is_empty());
    }

    fn rect_points(x: f64, y: f64, w: f64, h: f64) -> [f64; 8] {
        [x, y, x + w, y, x + w, y + h, x, y + h]
    }

    #[test]
    fn packs_six_rectangles_without_overlap() {
        let mut coords = Vec::new();
        let mut offsets = vec![0_u32];
        for i in 0..6 {
            coords.extend_from_slice(&rect_points(200.0 + 5.0 * (i as f64), 200.0, 30.0, 20.0));
            offsets.push((coords.len() / 2) as u32);
        }

        let mut placed = [0_u8; 6];
        let mut angles = [0.0_f64; 6];
        let mut rects = [0.0_f64; 24];
        let status = unsafe {
            cutline_nest_pack(
                coords.as_ptr(),
                coords.len(),
                offsets.as_ptr(),
                6,
                0.0,
                0.0,
                100.0,
                50.0,
                1.0,
                1,
                placed.as_mut_ptr(),
                angles.as_mut_ptr(),
                rects.as_mut_ptr(),
            )
        };
        assert_eq!(status, STATUS_OK);
        assert_eq!(placed, [1, 1, 1, 1, 1, 1]);
        assert_eq!(angles, [0.0; 6]);

        // Three across (0, 31, 62) and two down (0, 21).
        let expected_xy = [
            (0.0, 0.0),
            (31.0, 0.0),
            (62.0, 0.0),
            (0.0, 21.0),
            (31.0, 21.0),
            (62.0, 21.0),
        ];
        for (u, &(ex, ey)) in expected_xy.iter().enumerate() {
            assert!((rects[4 * u] - ex).abs() < 1e-12);
            assert!((rects[4 * u + 1] - ey).abs() < 1e-12);
        }
    }

    #[test]
    fn rotates_tall_rectangle_to_fit_wide_area() {
        let coords = rect_points(0.0, 0.0, 10.0, 60.0);
        let offsets = [0_u32, 4_u32];

        let mut placed = [0_u8; 1];
        let mut angles = [0.0_f64; 1];
        let mut rects = [0.0_f64; 4];

        // Without rotation it does not fit 80x20.
        let s1 = unsafe {
            cutline_nest_pack(
                coords.as_ptr(),
                coords.len(),
                offsets.as_ptr(),
                1,
                0.0,
                0.0,
                80.0,
                20.0,
                0.0,
                1,
                placed.as_mut_ptr(),
                angles.as_mut_ptr(),
                rects.as_mut_ptr(),
            )
        };
        assert_eq!(s1, STATUS_OK);
        assert_eq!(placed, [0]);

        // With 4 rotations (0, 90, 180, 270) it rotates 90 degrees and fits at (0, 0).
        let s2 = unsafe {
            cutline_nest_pack(
                coords.as_ptr(),
                coords.len(),
                offsets.as_ptr(),
                1,
                0.0,
                0.0,
                80.0,
                20.0,
                0.0,
                4,
                placed.as_mut_ptr(),
                angles.as_mut_ptr(),
                rects.as_mut_ptr(),
            )
        };
        assert_eq!(s2, STATUS_OK);
        assert_eq!(placed, [1]);
        assert!((angles[0] - 90.0).abs() < 1e-12);
        assert!((rects[0] - 0.0).abs() < 1e-12);
        assert!((rects[1] - 0.0).abs() < 1e-12);
    }

    #[test]
    fn rotates_diagonal_bar_at_forty_five_degrees() {
        // Long diagonal bar of length ~50 at 45 degrees has axis-aligned span ~35x35.
        // Rotating by 45 degrees aligns it vertically/horizontally to fit a 12x55 slot.
        let pts = [
            Point { x: 0.0, y: 0.0 },
            Point { x: 35.0, y: 35.0 },
            Point { x: 33.0, y: 37.0 },
            Point { x: -2.0, y: 2.0 },
        ];
        let bounds = rotated_bounds(&pts, 16.5, 18.5, 45.0);
        let w = bounds.2 - bounds.0;
        let h = bounds.3 - bounds.1;
        assert!(w < 6.0 && h > 45.0, "expected vertical bar, got {w}x{h}");

        let coords: Vec<f64> = pts.iter().flat_map(|p| [p.x, p.y]).collect();
        let offsets = [0_u32, 4_u32];
        let mut placed = [0_u8; 1];
        let mut angles = [0.0_f64; 1];
        let mut rects = [0.0_f64; 4];

        let status = unsafe {
            cutline_nest_pack(
                coords.as_ptr(),
                coords.len(),
                offsets.as_ptr(),
                1,
                10.0,
                20.0,
                12.0,
                55.0,
                1.0,
                8,
                placed.as_mut_ptr(),
                angles.as_mut_ptr(),
                rects.as_mut_ptr(),
            )
        };
        assert_eq!(status, STATUS_OK);
        assert_eq!(placed, [1]);
        assert!((angles[0] - 45.0).abs() < 1e-12);
        assert!((rects[0] - 10.0).abs() < 1e-12);
        assert!((rects[1] - 20.0).abs() < 1e-12);
    }

    #[test]
    fn sorts_largest_area_first_and_leaves_oversized_unplaced() {
        // Unit 0: 10x10 (area 100), Unit 1: 40x20 (area 800), Unit 2: 90x90 (too large).
        let mut coords = Vec::new();
        coords.extend_from_slice(&rect_points(0.0, 0.0, 10.0, 10.0));
        coords.extend_from_slice(&rect_points(0.0, 0.0, 40.0, 20.0));
        coords.extend_from_slice(&rect_points(0.0, 0.0, 90.0, 90.0));
        let offsets = [0_u32, 4_u32, 8_u32, 12_u32];

        let mut placed = [0_u8; 3];
        let mut angles = [0.0_f64; 3];
        let mut rects = [0.0_f64; 12];
        let status = unsafe {
            cutline_nest_pack(
                coords.as_ptr(),
                coords.len(),
                offsets.as_ptr(),
                3,
                5.0,
                5.0,
                60.0,
                30.0,
                0.0,
                2,
                placed.as_mut_ptr(),
                angles.as_mut_ptr(),
                rects.as_mut_ptr(),
            )
        };
        assert_eq!(status, STATUS_OK);
        assert_eq!(placed, [1, 1, 0]);
        // Unit 1 (largest fitting) gets (5, 5); unit 0 gets (45, 5).
        assert!((rects[4] - 5.0).abs() < 1e-12);
        assert!((rects[5] - 5.0).abs() < 1e-12);
        assert!((rects[0] - 45.0).abs() < 1e-12);
        assert!((rects[1] - 5.0).abs() < 1e-12);
    }

    #[test]
    fn ffi_validates_empty_null_offsets_and_non_finite() {
        let mut placed = [0_u8; 1];
        let mut angles = [0.0_f64; 1];
        let mut rects = [0.0_f64; 4];
        let coords = rect_points(0.0, 0.0, 10.0, 10.0);
        let offsets = [0_u32, 4_u32];

        unsafe {
            assert_eq!(
                cutline_nest_pack(
                    ptr::null(),
                    0,
                    ptr::null(),
                    0,
                    0.0,
                    0.0,
                    10.0,
                    10.0,
                    0.0,
                    1,
                    ptr::null_mut(),
                    ptr::null_mut(),
                    ptr::null_mut(),
                ),
                STATUS_OK
            );
            assert_eq!(
                cutline_nest_pack(
                    ptr::null(),
                    0,
                    offsets.as_ptr(),
                    1,
                    0.0,
                    0.0,
                    10.0,
                    10.0,
                    0.0,
                    1,
                    placed.as_mut_ptr(),
                    angles.as_mut_ptr(),
                    rects.as_mut_ptr(),
                ),
                STATUS_NULL_PTR
            );
            assert_eq!(
                cutline_nest_pack(
                    coords.as_ptr(),
                    coords.len(),
                    [1_u32, 4_u32].as_ptr(),
                    1,
                    0.0,
                    0.0,
                    10.0,
                    10.0,
                    0.0,
                    1,
                    placed.as_mut_ptr(),
                    angles.as_mut_ptr(),
                    rects.as_mut_ptr(),
                ),
                STATUS_INVALID_OFFSETS
            );
            assert_eq!(
                cutline_nest_pack(
                    coords.as_ptr(),
                    coords.len(),
                    [0_u32, 0_u32].as_ptr(),
                    1,
                    0.0,
                    0.0,
                    10.0,
                    10.0,
                    0.0,
                    1,
                    placed.as_mut_ptr(),
                    angles.as_mut_ptr(),
                    rects.as_mut_ptr(),
                ),
                STATUS_INVALID_OFFSETS
            );
            assert_eq!(
                cutline_nest_pack(
                    coords.as_ptr(),
                    coords.len(),
                    offsets.as_ptr(),
                    1,
                    0.0,
                    0.0,
                    f64::NAN,
                    10.0,
                    0.0,
                    1,
                    placed.as_mut_ptr(),
                    angles.as_mut_ptr(),
                    rects.as_mut_ptr(),
                ),
                STATUS_NON_FINITE
            );
            let bad_coords = [0.0, 0.0, f64::INFINITY, 0.0, 1.0, 1.0, 0.0, 1.0];
            assert_eq!(
                cutline_nest_pack(
                    bad_coords.as_ptr(),
                    bad_coords.len(),
                    offsets.as_ptr(),
                    1,
                    0.0,
                    0.0,
                    10.0,
                    10.0,
                    0.0,
                    1,
                    placed.as_mut_ptr(),
                    angles.as_mut_ptr(),
                    rects.as_mut_ptr(),
                ),
                STATUS_NON_FINITE
            );
        }
    }
}

#[cfg(test)]
mod hostile_tests {
    use super::*;

    #[test]
    fn huge_rotations_counts_and_mismatched_offsets_return_errors() {
        let coords = [0.0_f64, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0];
        let offsets = [0_u32, 4];
        let placed = [0_u8; 1];
        let angles = [0.0_f64; 1];
        let rects = [0.0_f64; 4];
        let call = |n_coords: usize, offsets: &[u32], count: usize, rotations: u32, w: f64| unsafe {
            let mut placed = placed;
            let mut angles = angles;
            let mut rects = rects;
            cutline_nest_pack(
                coords.as_ptr(), n_coords, offsets.as_ptr(), count, 0.0, 0.0, w, 100.0, 1.0, rotations,
                placed.as_mut_ptr(), angles.as_mut_ptr(), rects.as_mut_ptr(),
            )
        };
        // u32::MAX rotations would allocate 32 GiB of angles.
        assert_eq!(call(8, &offsets, 1, u32::MAX, 100.0), STATUS_LIMIT);
        assert_eq!(call(8, &offsets, 1, MAX_ROTATIONS, 100.0), STATUS_OK);
        assert_eq!(call(6, &offsets, 1, 4, 100.0), STATUS_INVALID_OFFSETS);
        assert_eq!(call(8, &[0, 9], 1, 4, 100.0), STATUS_INVALID_OFFSETS);
        assert_eq!(call(8, &offsets, usize::MAX, 4, 100.0), STATUS_INVALID_OFFSETS);
        assert_eq!(call(8, &offsets, 1, 4, f64::INFINITY), STATUS_NON_FINITE);
        assert_eq!(call(8, &offsets, 1, 4, 1e308), STATUS_OK);
    }

    #[test]
    fn rejects_negative_area_or_padding_and_skips_overflowing_bounds() {
        let coords = [0.0_f64, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0];
        let offsets = [0_u32, 4];
        let mut placed = [0_u8; 1];
        let mut angles = [0.0_f64; 1];
        let mut rects = [0.0_f64; 4];
        unsafe {
            assert_eq!(
                cutline_nest_pack(
                    coords.as_ptr(), coords.len(), offsets.as_ptr(), 1,
                    0.0, 0.0, -10.0, 10.0, 0.0, 1,
                    placed.as_mut_ptr(), angles.as_mut_ptr(), rects.as_mut_ptr(),
                ),
                STATUS_NON_FINITE
            );
            assert_eq!(
                cutline_nest_pack(
                    coords.as_ptr(), coords.len(), offsets.as_ptr(), 1,
                    0.0, 0.0, 10.0, -10.0, 0.0, 1,
                    placed.as_mut_ptr(), angles.as_mut_ptr(), rects.as_mut_ptr(),
                ),
                STATUS_NON_FINITE
            );
            assert_eq!(
                cutline_nest_pack(
                    coords.as_ptr(), coords.len(), offsets.as_ptr(), 1,
                    0.0, 0.0, 10.0, 10.0, -1.0, 1,
                    placed.as_mut_ptr(), angles.as_mut_ptr(), rects.as_mut_ptr(),
                ),
                STATUS_NON_FINITE
            );
        }

        // Extreme unit spanning [-1e308, 1e308] must not overflow center or place with NaN/inf.
        let huge = [-1e308_f64, 0.0, 1e308, 0.0, 1e308, 1.0, -1e308, 1.0];
        unsafe {
            let status = cutline_nest_pack(
                huge.as_ptr(), huge.len(), offsets.as_ptr(), 1,
                0.0, 0.0, 100.0, 100.0, 0.0, 4,
                placed.as_mut_ptr(), angles.as_mut_ptr(), rects.as_mut_ptr(),
            );
            assert_eq!(status, STATUS_OK);
            assert_eq!(placed, [0]);
        }

        // Overflowing area limit must not place a unit.
        unsafe {
            let status = cutline_nest_pack(
                coords.as_ptr(), coords.len(), offsets.as_ptr(), 1,
                1e308, 0.0, 1e308, 100.0, 0.0, 1,
                placed.as_mut_ptr(), angles.as_mut_ptr(), rects.as_mut_ptr(),
            );
            assert_eq!(status, STATUS_OK);
            assert_eq!(placed, [0]);
        }
    }
}
