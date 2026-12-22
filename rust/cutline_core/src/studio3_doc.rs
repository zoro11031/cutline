//! Binary packing, tight curve bounds, and transform serialization for `.studio3` documents.
//!
//! Mirrors the geometry packing, bounds, float32 serialization, and transform hot paths of
//! `cutline/studio3_document.py`. Every exported function validates pointers, lengths, and
//! finite `f32`-representable values, bounds allocations before allocating, and wraps its body
//! in `crate::ffi_guard`.

use std::ptr;
use std::slice;

pub const STATUS_OK: i32 = 0;
pub const STATUS_NULL_PTR: i32 = 1;
pub const STATUS_INVALID_INPUT: i32 = 2;
pub const STATUS_NON_FINITE: i32 = 3;
pub const STATUS_OVERFLOW: i32 = 4;
pub const STATUS_INTERNAL: i32 = 5;

/// Upper bounds to keep allocations and `.studio3` `u32`/`i32` length fields safe.
pub const MAX_SUBPATHS: usize = 1_000_000;
pub const MAX_VERTICES: usize = 10_000_000;
pub const MAX_OUTPUT_BYTES: usize = 256 * 1024 * 1024;
pub const TRANSFORM_BYTES: usize = 60;

const FLAG_HAS_IN: u8 = 1;
const FLAG_HAS_OUT: u8 = 2;
const FLAG_VALID_MASK: u8 = FLAG_HAS_IN | FLAG_HAS_OUT;

#[inline]
fn to_finite_f32(v: f64) -> Result<f32, i32> {
    if !v.is_finite() {
        return Err(-STATUS_NON_FINITE);
    }
    let f = v as f32;
    if !f.is_finite() {
        return Err(-STATUS_NON_FINITE);
    }
    Ok(f)
}

#[inline]
fn coords_for_flags(flags: u8) -> usize {
    2 + if (flags & FLAG_HAS_IN) != 0 { 2 } else { 0 } + if (flags & FLAG_HAS_OUT) != 0 { 2 } else { 0 }
}

struct ShapeSlices<'a> {
    sub_counts: &'a [u64],
    sub_closed: &'a [u8],
    v_flags: &'a [u8],
    coords: &'a [f64],
}

/// Validates raw FFI pointers and lengths for a flattened shape representation.
///
/// # Safety
///
/// Callers must guarantee that non-null pointers are valid for the given element counts.
unsafe fn validate_shape<'a>(
    n_subpaths: usize,
    sub_counts: *const u64,
    sub_closed: *const u8,
    n_vertices: usize,
    v_flags: *const u8,
    n_coords: usize,
    coords: *const f64,
) -> Result<ShapeSlices<'a>, i32> {
    if n_subpaths > MAX_SUBPATHS || n_vertices > MAX_VERTICES {
        return Err(-STATUS_OVERFLOW);
    }
    if n_subpaths > i32::MAX as usize || n_vertices > i32::MAX as usize {
        return Err(-STATUS_OVERFLOW);
    }
    if n_subpaths > 0 && (sub_counts.is_null() || sub_closed.is_null()) {
        return Err(-STATUS_NULL_PTR);
    }
    if n_vertices > 0 && v_flags.is_null() {
        return Err(-STATUS_NULL_PTR);
    }
    if n_coords > 0 && coords.is_null() {
        return Err(-STATUS_NULL_PTR);
    }
    if n_coords > isize::MAX as usize / std::mem::size_of::<f64>() {
        return Err(-STATUS_OVERFLOW);
    }

    let sub_counts_s = if n_subpaths > 0 {
        slice::from_raw_parts(sub_counts, n_subpaths)
    } else {
        &[]
    };
    let sub_closed_s = if n_subpaths > 0 {
        slice::from_raw_parts(sub_closed, n_subpaths)
    } else {
        &[]
    };
    let v_flags_s = if n_vertices > 0 {
        slice::from_raw_parts(v_flags, n_vertices)
    } else {
        &[]
    };
    let coords_s = if n_coords > 0 {
        slice::from_raw_parts(coords, n_coords)
    } else {
        &[]
    };

    let mut total_verts: usize = 0;
    for (&cnt, &closed) in sub_counts_s.iter().zip(sub_closed_s.iter()) {
        if closed > 1 {
            return Err(-STATUS_INVALID_INPUT);
        }
        let cnt_usize = usize::try_from(cnt).map_err(|_| -STATUS_OVERFLOW)?;
        if cnt_usize > i32::MAX as usize {
            return Err(-STATUS_OVERFLOW);
        }
        total_verts = total_verts.checked_add(cnt_usize).ok_or(-STATUS_OVERFLOW)?;
    }
    if total_verts != n_vertices {
        return Err(-STATUS_INVALID_INPUT);
    }

    let mut expected_coords: usize = 0;
    for &f in v_flags_s {
        if (f & !FLAG_VALID_MASK) != 0 {
            return Err(-STATUS_INVALID_INPUT);
        }
        expected_coords = expected_coords
            .checked_add(coords_for_flags(f))
            .ok_or(-STATUS_OVERFLOW)?;
    }
    if expected_coords != n_coords {
        return Err(-STATUS_INVALID_INPUT);
    }

    for &c in coords_s {
        to_finite_f32(c)?;
    }

    Ok(ShapeSlices {
        sub_counts: sub_counts_s,
        sub_closed: sub_closed_s,
        v_flags: v_flags_s,
        coords: coords_s,
    })
}

fn pack_local_geometry_inner(shape: &ShapeSlices<'_>, flip_y: bool) -> Result<Vec<u8>, i32> {
    // Compute exact output length first and verify u32/allocation bounds.
    let mut outer_body_len: usize = 4; // i32 (n_subpaths - 1)
    let mut v_idx: usize = 0;
    for &cnt in shape.sub_counts {
        let cnt = cnt as usize;
        let mut sub_body_len: usize = 5; // u8 closed + i32 (cnt - 1)
        for &flags in &shape.v_flags[v_idx..v_idx + cnt] {
            let hi_len = if (flags & FLAG_HAS_IN) != 0 { 9 } else { 1 };
            let ho_len = if (flags & FLAG_HAS_OUT) != 0 { 9 } else { 1 };
            // 0x01 + u32 len + 8 (point) + hi_len + ho_len + 3 (trailing zeros)
            let v_bytes = 5 + 8 + hi_len + ho_len + 3;
            sub_body_len = sub_body_len.checked_add(v_bytes).ok_or(-STATUS_OVERFLOW)?;
        }
        v_idx += cnt;
        let sub_block_len = sub_body_len.checked_add(5).ok_or(-STATUS_OVERFLOW)?;
        if sub_body_len.checked_add(4).map_or(true, |n| n > u32::MAX as usize) {
            return Err(-STATUS_OVERFLOW);
        }
        outer_body_len = outer_body_len.checked_add(sub_block_len).ok_or(-STATUS_OVERFLOW)?;
    }
    let total_len = outer_body_len.checked_add(5).ok_or(-STATUS_OVERFLOW)?;
    if total_len > MAX_OUTPUT_BYTES
        || outer_body_len.checked_add(4).map_or(true, |n| n > u32::MAX as usize)
    {
        return Err(-STATUS_OVERFLOW);
    }

    let mut out = Vec::with_capacity(total_len);
    out.push(1);
    out.extend_from_slice(&((outer_body_len + 4) as u32).to_le_bytes());
    out.extend_from_slice(&((shape.sub_counts.len() as i32) - 1).to_le_bytes());

    let mut v_at: usize = 0;
    let mut c_at: usize = 0;
    for (&cnt, &closed) in shape.sub_counts.iter().zip(shape.sub_closed.iter()) {
        let cnt = cnt as usize;
        // Reserve subpath block header; backpatch its length after writing vertices.
        out.push(1);
        let sub_len_pos = out.len();
        out.extend_from_slice(&0u32.to_le_bytes());
        let sub_body_start = out.len();
        out.push(closed);
        out.extend_from_slice(&((cnt as i32) - 1).to_le_bytes());

        for &flags in &shape.v_flags[v_at..v_at + cnt] {
            let has_in = (flags & FLAG_HAS_IN) != 0;
            let has_out = (flags & FLAG_HAS_OUT) != 0;
            let hi_len: u32 = if has_in { 9 } else { 1 };
            let ho_len: u32 = if has_out { 9 } else { 1 };
            let v_block_len: u32 = 4 + 8 + hi_len + ho_len + 3;

            let x = shape.coords[c_at] as f32;
            let raw_y = shape.coords[c_at + 1];
            let y = (if flip_y { -raw_y } else { raw_y }) as f32;
            c_at += 2;

            out.push(1);
            out.extend_from_slice(&v_block_len.to_le_bytes());
            out.extend_from_slice(&x.to_le_bytes());
            out.extend_from_slice(&y.to_le_bytes());

            if has_in {
                let ix = shape.coords[c_at] as f32;
                let raw_iy = shape.coords[c_at + 1];
                let iy = (if flip_y { -raw_iy } else { raw_iy }) as f32;
                c_at += 2;
                out.push(1);
                out.extend_from_slice(&ix.to_le_bytes());
                out.extend_from_slice(&iy.to_le_bytes());
            } else {
                out.push(0);
            }

            if has_out {
                let ox = shape.coords[c_at] as f32;
                let raw_oy = shape.coords[c_at + 1];
                let oy = (if flip_y { -raw_oy } else { raw_oy }) as f32;
                c_at += 2;
                out.push(1);
                out.extend_from_slice(&ox.to_le_bytes());
                out.extend_from_slice(&oy.to_le_bytes());
            } else {
                out.push(0);
            }

            out.extend_from_slice(&[0u8; 3]);
        }
        v_at += cnt;

        let sub_body_len = out.len() - sub_body_start;
        out[sub_len_pos..sub_len_pos + 4].copy_from_slice(&((sub_body_len + 4) as u32).to_le_bytes());
    }

    debug_assert_eq!(out.len(), total_len);
    Ok(out)
}

fn pack_page_path_inner(shape: &ShapeSlices<'_>) -> Result<Vec<u8>, i32> {
    let mut outer_body_len: usize = 4; // i32 (n_subpaths - 1)
    let mut v_idx: usize = 0;
    for &cnt in shape.sub_counts {
        let cnt = cnt as usize;
        let mut sub_len: usize = 9; // u32 size + u8 closed + i32 (cnt - 1)
        for &flags in &shape.v_flags[v_idx..v_idx + cnt] {
            let hi_len = if (flags & FLAG_HAS_IN) != 0 { 9 } else { 1 };
            let ho_len = if (flags & FLAG_HAS_OUT) != 0 { 9 } else { 1 };
            let v_bytes = 8 + hi_len + ho_len;
            sub_len = sub_len.checked_add(v_bytes).ok_or(-STATUS_OVERFLOW)?;
        }
        v_idx += cnt;
        if sub_len > u32::MAX as usize {
            return Err(-STATUS_OVERFLOW);
        }
        outer_body_len = outer_body_len.checked_add(sub_len).ok_or(-STATUS_OVERFLOW)?;
    }
    let total_len = outer_body_len.checked_add(5).ok_or(-STATUS_OVERFLOW)?;
    if total_len > MAX_OUTPUT_BYTES
        || outer_body_len.checked_add(4).map_or(true, |n| n > u32::MAX as usize)
    {
        return Err(-STATUS_OVERFLOW);
    }

    let mut out = Vec::with_capacity(total_len);
    out.push(1);
    out.extend_from_slice(&((outer_body_len + 4) as u32).to_le_bytes());
    out.extend_from_slice(&((shape.sub_counts.len() as i32) - 1).to_le_bytes());

    let mut v_at: usize = 0;
    let mut c_at: usize = 0;
    for (&cnt, &closed) in shape.sub_counts.iter().zip(shape.sub_closed.iter()) {
        let cnt = cnt as usize;
        let sub_start = out.len();
        out.extend_from_slice(&0u32.to_le_bytes());
        out.push(closed);
        out.extend_from_slice(&((cnt as i32) - 1).to_le_bytes());

        for &flags in &shape.v_flags[v_at..v_at + cnt] {
            let has_in = (flags & FLAG_HAS_IN) != 0;
            let has_out = (flags & FLAG_HAS_OUT) != 0;

            let x = shape.coords[c_at] as f32;
            let y = shape.coords[c_at + 1] as f32;
            c_at += 2;
            out.extend_from_slice(&x.to_le_bytes());
            out.extend_from_slice(&y.to_le_bytes());

            if has_in {
                let ix = shape.coords[c_at] as f32;
                let iy = shape.coords[c_at + 1] as f32;
                c_at += 2;
                out.push(1);
                out.extend_from_slice(&ix.to_le_bytes());
                out.extend_from_slice(&iy.to_le_bytes());
            } else {
                out.push(0);
            }

            if has_out {
                let ox = shape.coords[c_at] as f32;
                let oy = shape.coords[c_at + 1] as f32;
                c_at += 2;
                out.push(1);
                out.extend_from_slice(&ox.to_le_bytes());
                out.extend_from_slice(&oy.to_le_bytes());
            } else {
                out.push(0);
            }
        }
        v_at += cnt;

        let sub_len = out.len() - sub_start;
        out[sub_start..sub_start + 4].copy_from_slice(&(sub_len as u32).to_le_bytes());
    }

    debug_assert_eq!(out.len(), total_len);
    Ok(out)
}

#[derive(Clone, Copy)]
struct QuantVertex {
    x: f64,
    y: f64,
    in_h: Option<(f64, f64)>,
    out_h: Option<(f64, f64)>,
}

#[inline]
fn cubic_point(p0: (f64, f64), c1: (f64, f64), c2: (f64, f64), p3: (f64, f64), t: f64) -> (f64, f64) {
    let u = 1.0 - t;
    let a = u * u * u;
    let b = 3.0 * u * u * t;
    let c = 3.0 * u * t * t;
    let d = t * t * t;
    (
        a * p0.0 + b * c1.0 + c * c2.0 + d * p3.0,
        a * p0.1 + b * c1.1 + c * c2.1 + d * p3.1,
    )
}

#[inline]
fn extrema_ts(v0: f64, v1: f64, v2: f64, v3: f64) -> ([f64; 2], usize) {
    let a = -v0 + 3.0 * v1 - 3.0 * v2 + v3;
    let b = 2.0 * (v0 - 2.0 * v1 + v2);
    let c = v1 - v0;
    if a.abs() < 1e-12 {
        if b.abs() < 1e-12 {
            ([0.0, 0.0], 0)
        } else {
            ([-c / b, 0.0], 1)
        }
    } else {
        let disc = b * b - 4.0 * a * c;
        if disc < 0.0 {
            ([0.0, 0.0], 0)
        } else {
            let r = disc.sqrt();
            ([(-b + r) / (2.0 * a), (-b - r) / (2.0 * a)], 2)
        }
    }
}

fn bounds_inner(shape: &ShapeSlices<'_>) -> Option<[f64; 4]> {
    let mut has_any = false;
    let mut min_x = f64::INFINITY;
    let mut min_y = f64::INFINITY;
    let mut max_x = f64::NEG_INFINITY;
    let mut max_y = f64::NEG_INFINITY;

    let mut update = |x: f64, y: f64| {
        if !has_any {
            min_x = x;
            max_x = x;
            min_y = y;
            max_y = y;
            has_any = true;
        } else {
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
    };

    let mut v_at: usize = 0;
    let mut c_at: usize = 0;
    let mut verts: Vec<QuantVertex> = Vec::new();

    for (&cnt, &closed_byte) in shape.sub_counts.iter().zip(shape.sub_closed.iter()) {
        let cnt = cnt as usize;
        let closed = closed_byte != 0;
        verts.clear();
        verts.reserve(cnt);

        for &flags in &shape.v_flags[v_at..v_at + cnt] {
            let x = (shape.coords[c_at] as f32) as f64;
            let y = (shape.coords[c_at + 1] as f32) as f64;
            c_at += 2;
            let in_h = if (flags & FLAG_HAS_IN) != 0 {
                let ix = (shape.coords[c_at] as f32) as f64;
                let iy = (shape.coords[c_at + 1] as f32) as f64;
                c_at += 2;
                Some((ix, iy))
            } else {
                None
            };
            let out_h = if (flags & FLAG_HAS_OUT) != 0 {
                let ox = (shape.coords[c_at] as f32) as f64;
                let oy = (shape.coords[c_at + 1] as f32) as f64;
                c_at += 2;
                Some((ox, oy))
            } else {
                None
            };
            verts.push(QuantVertex { x, y, in_h, out_h });
        }
        v_at += cnt;

        if !closed && cnt < 2 {
            continue;
        }
        for v in &verts {
            update(v.x, v.y);
        }
        let seg_count = if closed { cnt } else { cnt - 1 };
        for j in 0..seg_count {
            let a = verts[j];
            let b = verts[(j + 1) % cnt];
            if a.out_h.is_some() || b.in_h.is_some() {
                let p0 = (a.x, a.y);
                let p3 = (b.x, b.y);
                let c1 = match a.out_h {
                    Some((ox, oy)) => (a.x + ox, a.y + oy),
                    None => p0,
                };
                let c2 = match b.in_h {
                    Some((ix, iy)) => (b.x + ix, b.y + iy),
                    None => p3,
                };
                for &(ts, n_ts) in &[
                    extrema_ts(p0.0, c1.0, c2.0, p3.0),
                    extrema_ts(p0.1, c1.1, c2.1, p3.1),
                ] {
                    for &t in &ts[..n_ts] {
                        if t > 0.0 && t < 1.0 {
                            let (ex, ey) = cubic_point(p0, c1, c2, p3, t);
                            update(ex, ey);
                        }
                    }
                }
            }
        }
    }

    if has_any {
        Some([min_x, min_y, max_x, max_y])
    } else {
        None
    }
}

/// Packs a shape's local geometry block (`f32` coordinates and handles; y is negated when
/// `flip_y == 1`, or written as-is when `flip_y == 0`) into a newly allocated buffer returned via
/// `out_ptr` / `out_len`. Free with `cutline_core_free_buffer`.
///
/// # Safety
///
/// Input pointers must be valid for their respective lengths (or null when length is 0).
/// `out_ptr` and `out_len` must be valid for writes.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_studio3_doc_pack_local_geometry(
    n_subpaths: usize,
    sub_counts: *const u64,
    sub_closed: *const u8,
    n_vertices: usize,
    v_flags: *const u8,
    n_coords: usize,
    coords: *const f64,
    flip_y: u8,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(-STATUS_INTERNAL, || unsafe {
        if out_ptr.is_null() || out_len.is_null() {
            return -STATUS_NULL_PTR;
        }
        *out_ptr = ptr::null_mut();
        *out_len = 0;
        if flip_y > 1 {
            return -STATUS_INVALID_INPUT;
        }

        let shape = match validate_shape(
            n_subpaths, sub_counts, sub_closed, n_vertices, v_flags, n_coords, coords,
        ) {
            Ok(s) => s,
            Err(code) => return code,
        };
        let bytes = match pack_local_geometry_inner(&shape, flip_y != 0) {
            Ok(b) => b,
            Err(code) => return code,
        };
        *out_len = bytes.len();
        *out_ptr = Box::into_raw(bytes.into_boxed_slice()) as *mut u8;
        STATUS_OK
    })
}

/// Packs a shape's page-space path block (`encode_path` format) into a newly allocated buffer
/// returned via `out_ptr` / `out_len`. Free with `cutline_core_free_buffer`.
///
/// # Safety
///
/// Input pointers must be valid for their respective lengths (or null when length is 0).
/// `out_ptr` and `out_len` must be valid for writes.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_studio3_doc_pack_page_path(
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

        let shape = match validate_shape(
            n_subpaths, sub_counts, sub_closed, n_vertices, v_flags, n_coords, coords,
        ) {
            Ok(s) => s,
            Err(code) => return code,
        };
        let bytes = match pack_page_path_inner(&shape) {
            Ok(b) => b,
            Err(code) => return code,
        };
        *out_len = bytes.len();
        *out_ptr = Box::into_raw(bytes.into_boxed_slice()) as *mut u8;
        STATUS_OK
    })
}

/// Computes the tight curve-extrema bounding box `[min_x, min_y, max_x, max_y]` of a shape after
/// `f32` quantization, matching `studio3_derived.bounds`. Sets `*out_has_bounds` to 1 if any
/// geometry was present or 0 if empty.
///
/// # Safety
///
/// Input pointers must be valid for their respective lengths (or null when length is 0).
/// `out_box` must point to 4 writable `f64` elements and `out_has_bounds` to 1 writable `u8`.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_studio3_doc_bounds(
    n_subpaths: usize,
    sub_counts: *const u64,
    sub_closed: *const u8,
    n_vertices: usize,
    v_flags: *const u8,
    n_coords: usize,
    coords: *const f64,
    out_box: *mut f64,
    out_has_bounds: *mut u8,
) -> i32 {
    crate::ffi_guard(-STATUS_INTERNAL, || unsafe {
        if out_box.is_null() || out_has_bounds.is_null() {
            return -STATUS_NULL_PTR;
        }
        *out_has_bounds = 0;

        let shape = match validate_shape(
            n_subpaths, sub_counts, sub_closed, n_vertices, v_flags, n_coords, coords,
        ) {
            Ok(s) => s,
            Err(code) => return code,
        };
        let out = slice::from_raw_parts_mut(out_box, 4);
        match bounds_inner(&shape) {
            Some(b) => {
                out.copy_from_slice(&b);
                *out_has_bounds = 1;
            }
            None => {
                out.copy_from_slice(&[0.0; 4]);
                *out_has_bounds = 0;
            }
        }
        STATUS_OK
    })
}

/// Packs the 60-byte shape transform (3x3 y-flip matrix + center and transformed half-axes as
/// 15 little-endian `f32`s) into `out[0..60]`.
///
/// # Safety
///
/// `out` must point to at least `out_len` writable bytes (must be 60).
#[no_mangle]
pub unsafe extern "C" fn cutline_core_studio3_doc_pack_transform(
    x0: f64,
    y0: f64,
    x1: f64,
    y1: f64,
    out: *mut u8,
    out_len: usize,
) -> i32 {
    crate::ffi_guard(-STATUS_INTERNAL, || unsafe {
        if out.is_null() {
            return -STATUS_NULL_PTR;
        }
        if out_len != TRANSFORM_BYTES {
            return -STATUS_INVALID_INPUT;
        }
        if !x0.is_finite() || !y0.is_finite() || !x1.is_finite() || !y1.is_finite() {
            return -STATUS_NON_FINITE;
        }
        let cx = (x0 + x1) / 2.0;
        let cy = (y0 + y1) / 2.0;
        let hx = (x1 - x0) / 2.0;
        let hy = (y1 - y0) / 2.0;
        let vals = [
            1.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 1.0, cx, cy, hx, 0.0, 0.0, -hy,
        ];
        let dst = slice::from_raw_parts_mut(out, TRANSFORM_BYTES);
        for (i, &v) in vals.iter().enumerate() {
            let f = match to_finite_f32(v) {
                Ok(f) => f,
                Err(code) => return code,
            };
            dst[4 * i..4 * i + 4].copy_from_slice(&f.to_le_bytes());
        }
        STATUS_OK
    })
}

/// Packs the 60-byte root object bounding box (`studio3_derived.root_bbox` format) into
/// `out[0..60]`. When `has_bounds == 0`, writes the blank-document identity box.
///
/// # Safety
///
/// `out` must point to at least `out_len` writable bytes (must be 60).
#[no_mangle]
pub unsafe extern "C" fn cutline_core_studio3_doc_pack_root_bbox(
    has_bounds: u8,
    x0: f64,
    y0: f64,
    x1: f64,
    y1: f64,
    out: *mut u8,
    out_len: usize,
) -> i32 {
    crate::ffi_guard(-STATUS_INTERNAL, || unsafe {
        if out.is_null() {
            return -STATUS_NULL_PTR;
        }
        if out_len != TRANSFORM_BYTES || has_bounds > 1 {
            return -STATUS_INVALID_INPUT;
        }
        let dst = slice::from_raw_parts_mut(out, TRANSFORM_BYTES);
        let vals: [f64; 15] = if has_bounds == 0 {
            [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.5, 0.5, 0.5, 0.0, 0.0, 0.5]
        } else {
            if !x0.is_finite() || !y0.is_finite() || !x1.is_finite() || !y1.is_finite() {
                return -STATUS_NON_FINITE;
            }
            let hw = match to_finite_f32((x1 - x0) / 2.0) {
                Ok(f) => f as f64,
                Err(code) => return code,
            };
            let hh = match to_finite_f32((y1 - y0) / 2.0) {
                Ok(f) => f as f64,
                Err(code) => return code,
            };
            let cx = match to_finite_f32(x0 + hw) {
                Ok(f) => f as f64,
                Err(code) => return code,
            };
            let cy = match to_finite_f32(y0 + hh) {
                Ok(f) => f as f64,
                Err(code) => return code,
            };
            [
                x1 - x0, 0.0, cx - hw, 0.0, y1 - y0, cy - hh, 0.0, 0.0, 1.0, cx, cy, hw, 0.0, 0.0, hh,
            ]
        };
        for (i, &v) in vals.iter().enumerate() {
            let f = match to_finite_f32(v) {
                Ok(f) => f,
                Err(code) => return code,
            };
            dst[4 * i..4 * i + 4].copy_from_slice(&f.to_le_bytes());
        }
        STATUS_OK
    })
}

/// Validates and packs `n` `f64` values into `4 * n` little-endian `f32` bytes in `out`.
///
/// # Safety
///
/// When `n > 0`, `values` must point to `n` readable `f64`s and `out` to `out_len` writable bytes.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_studio3_doc_pack_f32s(
    values: *const f64,
    n: usize,
    out: *mut u8,
    out_len: usize,
) -> i32 {
    crate::ffi_guard(-STATUS_INTERNAL, || unsafe {
        let Some(need) = n.checked_mul(4) else {
            return -STATUS_OVERFLOW;
        };
        if out_len != need {
            return -STATUS_INVALID_INPUT;
        }
        if n == 0 {
            return STATUS_OK;
        }
        if values.is_null() || out.is_null() {
            return -STATUS_NULL_PTR;
        }
        if need > MAX_OUTPUT_BYTES {
            return -STATUS_OVERFLOW;
        }
        let src = slice::from_raw_parts(values, n);
        let dst = slice::from_raw_parts_mut(out, need);
        for (i, &v) in src.iter().enumerate() {
            let f = match to_finite_f32(v) {
                Ok(f) => f,
                Err(code) => return code,
            };
            dst[4 * i..4 * i + 4].copy_from_slice(&f.to_le_bytes());
        }
        STATUS_OK
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn free_buf(ptr: *mut u8, len: usize) {
        unsafe { crate::cutline_core_free_buffer(ptr, len) };
    }

    #[test]
    fn packs_local_geometry_with_handles_and_negated_y() {
        // Subpath 0 (closed, 2 verts): v0=(1.5, 2.5) in=(0.25, -1.0) out=None; v1=(3.0, 0.0) in=None out=(2.0, 1.0)
        // Subpath 1 (open, 2 verts): v2=(0.0, 0.0) none/none; v3=(9.0, 8.0) none/none
        let sub_counts = [2u64, 2u64];
        let sub_closed = [1u8, 0u8];
        let v_flags = [FLAG_HAS_IN, FLAG_HAS_OUT, 0u8, 0u8];
        let coords = [
            1.5, 2.5, 0.25, -1.0, // v0 + in
            3.0, 0.0, 2.0, 1.0, // v1 + out
            0.0, 0.0, // v2
            9.0, 8.0, // v3
        ];
        let mut p = ptr::null_mut();
        let mut n = 0usize;
        let rc = unsafe {
            cutline_core_studio3_doc_pack_local_geometry(
                sub_counts.len(),
                sub_counts.as_ptr(),
                sub_closed.as_ptr(),
                v_flags.len(),
                v_flags.as_ptr(),
                coords.len(),
                coords.as_ptr(),
                1,
                &mut p,
                &mut n,
            )
        };
        assert_eq!(rc, STATUS_OK);
        let got = unsafe { slice::from_raw_parts(p, n) }.to_vec();
        free_buf(p, n);

        // Verify outer block framing and y-negation of v0 and v1 (including -0.0)
        assert_eq!(got[0], 1);
        let outer_len = u32::from_le_bytes(got[1..5].try_into().unwrap()) as usize;
        assert_eq!(outer_len + 1, got.len());
        assert_eq!(i32::from_le_bytes(got[5..9].try_into().unwrap()), 1); // 2 subpaths - 1

        // Subpath 0 starts at offset 9: 01 [u32 len] [closed=1] [i32 1]
        assert_eq!(got[9], 1);
        assert_eq!(got[14], 1);
        assert_eq!(i32::from_le_bytes(got[15..19].try_into().unwrap()), 1);
        // Vertex 0 starts at offset 19: 01 [u32 25] [f32 1.5] [f32 -2.5] [01] [f32 0.25] [f32 1.0] [00] [00 00 00]
        assert_eq!(got[19], 1);
        assert_eq!(u32::from_le_bytes(got[20..24].try_into().unwrap()), 25);
        assert_eq!(f32::from_le_bytes(got[24..28].try_into().unwrap()), 1.5);
        assert_eq!(f32::from_le_bytes(got[28..32].try_into().unwrap()), -2.5);
        assert_eq!(got[32], 1);
        assert_eq!(f32::from_le_bytes(got[33..37].try_into().unwrap()), 0.25);
        assert_eq!(f32::from_le_bytes(got[37..41].try_into().unwrap()), 1.0);
        assert_eq!(got[41], 0);
        assert_eq!(&got[42..45], &[0, 0, 0]);
        // Vertex 1 y=0.0 must become -0.0 (0x80000000)
        assert_eq!(got[54..58], (-0.0_f32).to_le_bytes());
    }

    #[test]
    fn packs_page_path_exact_layout() {
        let sub_counts = [2u64];
        let sub_closed = [0u8];
        let v_flags = [0u8, FLAG_HAS_IN | FLAG_HAS_OUT];
        let coords = [10.0, 20.0, 30.0, 40.0, -5.0, 2.0, 5.0, -2.0];
        let mut p = ptr::null_mut();
        let mut n = 0usize;
        let rc = unsafe {
            cutline_core_studio3_doc_pack_page_path(
                1,
                sub_counts.as_ptr(),
                sub_closed.as_ptr(),
                2,
                v_flags.as_ptr(),
                coords.len(),
                coords.as_ptr(),
                &mut p,
                &mut n,
            )
        };
        assert_eq!(rc, STATUS_OK);
        let got = unsafe { slice::from_raw_parts(p, n) }.to_vec();
        free_buf(p, n);

        // Outer: 1 + 4 + 4 = 9; Subpath: 9 + (10 + 26) = 45 -> total 54
        assert_eq!(got.len(), 54);
        assert_eq!(got[0], 1);
        assert_eq!(u32::from_le_bytes(got[1..5].try_into().unwrap()), 53);
        assert_eq!(i32::from_le_bytes(got[5..9].try_into().unwrap()), 0);
        assert_eq!(u32::from_le_bytes(got[9..13].try_into().unwrap()), 45);
        assert_eq!(got[13], 0);
        assert_eq!(i32::from_le_bytes(got[14..18].try_into().unwrap()), 1);
        assert_eq!(f32::from_le_bytes(got[18..22].try_into().unwrap()), 10.0);
        assert_eq!(f32::from_le_bytes(got[22..26].try_into().unwrap()), 20.0);
        assert_eq!(&got[26..28], &[0, 0]);
        assert_eq!(f32::from_le_bytes(got[28..32].try_into().unwrap()), 30.0);
        assert_eq!(f32::from_le_bytes(got[32..36].try_into().unwrap()), 40.0);
        assert_eq!(got[36], 1);
        assert_eq!(f32::from_le_bytes(got[37..41].try_into().unwrap()), -5.0);
        assert_eq!(f32::from_le_bytes(got[41..45].try_into().unwrap()), 2.0);
        assert_eq!(got[45], 1);
        assert_eq!(f32::from_le_bytes(got[46..50].try_into().unwrap()), 5.0);
        assert_eq!(f32::from_le_bytes(got[50..54].try_into().unwrap()), -2.0);
    }

    #[test]
    fn bounds_computes_cubic_bezier_extrema() {
        // Horizontal segment from (0, 0) to (10, 0) with handles pulling upward to y=-10.
        // At t=0.5, cubic y = 3*(0.25)*(0.5)*(-10) + 3*(0.5)*(0.25)*(-10) = -7.5.
        let sub_counts = [2u64];
        let sub_closed = [0u8];
        let v_flags = [FLAG_HAS_OUT, FLAG_HAS_IN];
        let coords = [0.0, 0.0, 0.0, -10.0, 10.0, 0.0, 0.0, -10.0];
        let mut bbox = [0.0f64; 4];
        let mut has = 0u8;
        let rc = unsafe {
            cutline_core_studio3_doc_bounds(
                1,
                sub_counts.as_ptr(),
                sub_closed.as_ptr(),
                2,
                v_flags.as_ptr(),
                coords.len(),
                coords.as_ptr(),
                bbox.as_mut_ptr(),
                &mut has,
            )
        };
        assert_eq!(rc, STATUS_OK);
        assert_eq!(has, 1);
        assert_eq!(bbox[0], 0.0);
        assert!((bbox[1] - (-7.5)).abs() < 1e-9);
        assert_eq!(bbox[2], 10.0);
        assert_eq!(bbox[3], 0.0);
    }

    #[test]
    fn transform_and_root_bbox_match_expected_floats() {
        let mut xf = [0u8; TRANSFORM_BYTES];
        let rc = unsafe {
            cutline_core_studio3_doc_pack_transform(10.0, 20.0, 40.0, 60.0, xf.as_mut_ptr(), xf.len())
        };
        assert_eq!(rc, STATUS_OK);
        let floats: Vec<f32> = xf
            .chunks_exact(4)
            .map(|c| f32::from_le_bytes(c.try_into().unwrap()))
            .collect();
        assert_eq!(
            floats,
            vec![1.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 1.0, 25.0, 40.0, 15.0, 0.0, 0.0, -20.0]
        );

        let mut rb = [0u8; TRANSFORM_BYTES];
        let rc = unsafe {
            cutline_core_studio3_doc_pack_root_bbox(1, 10.0, 20.0, 40.0, 60.0, rb.as_mut_ptr(), rb.len())
        };
        assert_eq!(rc, STATUS_OK);
        let rfloats: Vec<f32> = rb
            .chunks_exact(4)
            .map(|c| f32::from_le_bytes(c.try_into().unwrap()))
            .collect();
        assert_eq!(
            rfloats,
            vec![30.0, 0.0, 10.0, 0.0, 40.0, 20.0, 0.0, 0.0, 1.0, 25.0, 40.0, 15.0, 0.0, 0.0, 20.0]
        );

        let rc_empty = unsafe {
            cutline_core_studio3_doc_pack_root_bbox(0, 0.0, 0.0, 0.0, 0.0, rb.as_mut_ptr(), rb.len())
        };
        assert_eq!(rc_empty, STATUS_OK);
        let efloats: Vec<f32> = rb
            .chunks_exact(4)
            .map(|c| f32::from_le_bytes(c.try_into().unwrap()))
            .collect();
        assert_eq!(
            efloats,
            vec![1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.5, 0.5, 0.5, 0.0, 0.0, 0.5]
        );
    }

    #[test]
    fn rejects_invalid_inputs_and_f32_overflow() {
        let sub_counts = [2u64];
        let sub_closed = [1u8];
        let v_flags = [0u8, 0u8];
        let overflow_coords = [1e39, 0.0, 1.0, 1.0];
        let mut p = ptr::null_mut();
        let mut n = 0usize;
        let rc = unsafe {
            cutline_core_studio3_doc_pack_local_geometry(
                1,
                sub_counts.as_ptr(),
                sub_closed.as_ptr(),
                2,
                v_flags.as_ptr(),
                overflow_coords.len(),
                overflow_coords.as_ptr(),
                1,
                &mut p,
                &mut n,
            )
        };
        assert_eq!(rc, -STATUS_NON_FINITE);
        assert!(p.is_null());

        // Bad vertex flag
        let bad_flags = [4u8, 0u8];
        let ok_coords = [0.0, 0.0, 1.0, 1.0];
        let rc = unsafe {
            cutline_core_studio3_doc_pack_local_geometry(
                1,
                sub_counts.as_ptr(),
                sub_closed.as_ptr(),
                2,
                bad_flags.as_ptr(),
                ok_coords.len(),
                ok_coords.as_ptr(),
                1,
                &mut p,
                &mut n,
            )
        };
        assert_eq!(rc, -STATUS_INVALID_INPUT);

        // pack_f32s rejects NaN and wrong output length
        let mut buf = [0u8; 8];
        let vals = [1.5, f64::NAN];
        let rc = unsafe { cutline_core_studio3_doc_pack_f32s(vals.as_ptr(), 2, buf.as_mut_ptr(), 8) };
        assert_eq!(rc, -STATUS_NON_FINITE);
        let ok_vals = [1.5, -2.25];
        let rc = unsafe { cutline_core_studio3_doc_pack_f32s(ok_vals.as_ptr(), 2, buf.as_mut_ptr(), 4) };
        assert_eq!(rc, -STATUS_INVALID_INPUT);
        let rc = unsafe { cutline_core_studio3_doc_pack_f32s(ok_vals.as_ptr(), 2, buf.as_mut_ptr(), 8) };
        assert_eq!(rc, STATUS_OK);
        assert_eq!(f32::from_le_bytes(buf[0..4].try_into().unwrap()), 1.5);
        assert_eq!(f32::from_le_bytes(buf[4..8].try_into().unwrap()), -2.25);
    }

    #[test]
    fn hostile_nulls_empty_and_mismatched_counts() {
        let mut p = ptr::null_mut();
        let mut n = 0usize;

        // Null output pointers
        let rc = unsafe {
            cutline_core_studio3_doc_pack_local_geometry(
                0, ptr::null(), ptr::null(), 0, ptr::null(), 0, ptr::null(), 1, ptr::null_mut(), &mut n,
            )
        };
        assert_eq!(rc, -STATUS_NULL_PTR);

        // Invalid flip_y flag
        let rc = unsafe {
            cutline_core_studio3_doc_pack_local_geometry(
                0, ptr::null(), ptr::null(), 0, ptr::null(), 0, ptr::null(), 2, &mut p, &mut n,
            )
        };
        assert_eq!(rc, -STATUS_INVALID_INPUT);

        // Empty shape produces valid 9-byte empty block
        let rc = unsafe {
            cutline_core_studio3_doc_pack_local_geometry(
                0, ptr::null(), ptr::null(), 0, ptr::null(), 0, ptr::null(), 1, &mut p, &mut n,
            )
        };
        assert_eq!(rc, STATUS_OK);
        let got = unsafe { slice::from_raw_parts(p, n) }.to_vec();
        free_buf(p, n);
        assert_eq!(got, vec![1, 8, 0, 0, 0, 0xff, 0xff, 0xff, 0xff]);

        // Empty shape bounds sets has_bounds = 0
        let mut bbox = [1.0f64; 4];
        let mut has = 9u8;
        let rc = unsafe {
            cutline_core_studio3_doc_bounds(
                0, ptr::null(), ptr::null(), 0, ptr::null(), 0, ptr::null(), bbox.as_mut_ptr(), &mut has,
            )
        };
        assert_eq!(rc, STATUS_OK);
        assert_eq!(has, 0);
        assert_eq!(bbox, [0.0; 4]);

        // Mismatched vertex count and invalid closed byte
        let sub_counts = [3u64];
        let sub_closed = [2u8];
        let v_flags = [0u8, 0u8];
        let coords = [0.0, 0.0, 1.0, 1.0];
        let rc = unsafe {
            cutline_core_studio3_doc_pack_page_path(
                1, sub_counts.as_ptr(), sub_closed.as_ptr(), 2, v_flags.as_ptr(), 4, coords.as_ptr(),
                &mut p, &mut n,
            )
        };
        assert_eq!(rc, -STATUS_INVALID_INPUT);

        // Overflowing subpath count rejected before allocation
        let rc = unsafe {
            cutline_core_studio3_doc_pack_local_geometry(
                MAX_SUBPATHS + 1, sub_counts.as_ptr(), sub_closed.as_ptr(), 0, ptr::null(), 0, ptr::null(),
                1, &mut p, &mut n,
            )
        };
        assert_eq!(rc, -STATUS_OVERFLOW);

        // Null output on transform / root_bbox
        assert_eq!(
            unsafe { cutline_core_studio3_doc_pack_transform(0.0, 0.0, 1.0, 1.0, ptr::null_mut(), 60) },
            -STATUS_NULL_PTR
        );
        assert_eq!(
            unsafe { cutline_core_studio3_doc_pack_root_bbox(2, 0.0, 0.0, 1.0, 1.0, [0u8; 60].as_mut_ptr(), 60) },
            -STATUS_INVALID_INPUT
        );
    }
}
