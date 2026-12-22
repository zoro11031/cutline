//! Raster thresholding, high-pass edge filtering, and marching-squares contour
//! extraction for `cutline.sticker_trace`.

use std::ptr;
use std::slice;

/// Source mode for `cutline_trace_rgba`.
pub const SOURCE_AUTOMATIC: u8 = 0;
pub const SOURCE_TRANSPARENCY: u8 = 1;
pub const SOURCE_DARK_ARTWORK: u8 = 2;
pub const SOURCE_LIGHT_ARTWORK: u8 = 3;

const ERR_INVALID_ARG: i32 = -1;
const ERR_OVERFLOW: i32 = -2;
/// `smoothing` is above `MAX_SMOOTHING_RADIUS`.
const ERR_LIMIT: i32 = -3;
/// A panic was caught at the C boundary.
const ERR_INTERNAL: i32 = -4;

/// Largest blur radius in pixels. The box passes cost O(radius) per row and
/// sum `radius * 255` in an `i32`; the interface offers up to 10.
pub const MAX_SMOOTHING_RADIUS: f64 = 1000.0;

// Marching squares, clockwise around foreground in image coordinates. At a
// diagonal contact, each foreground pixel keeps its own boundary.
// Matches `_SEGMENTS` in `cutline/sticker_trace.py`.
const SEGMENTS: [&[(u8, u8)]; 16] = [
    &[],
    &[(3, 2)],
    &[(2, 1)],
    &[(3, 1)],
    &[(1, 0)],
    &[(1, 0), (3, 2)],
    &[(2, 0)],
    &[(3, 0)],
    &[(0, 3)],
    &[(0, 2)],
    &[(0, 3), (2, 1)],
    &[(0, 1)],
    &[(1, 3)],
    &[(1, 2)],
    &[(2, 3)],
    &[],
];

#[inline]
fn rgb_to_luma(r: u8, g: u8, b: u8) -> u8 {
    // Matches Pillow's ITU-R 601-2 luma conversion (`ImageOps.grayscale`).
    (((r as u32) * 19595 + (g as u32) * 38470 + (b as u32) * 7471 + 32768) >> 16) as u8
}

#[inline]
fn composite_luma(fg: u8, bg: u8, alpha: u8) -> u8 {
    // Matches Pillow's `Image.composite` (`MULDIV255`).
    let a = alpha as u32;
    let val = (fg as u32) * a + (bg as u32) * (255 - a) + 128;
    ((val + (val >> 8)) >> 8) as u8
}

/// Computes the 0/255 foreground mask for `sticker_trace.trace`.
pub fn build_sticker_mask(
    rgba: &[u8],
    width: usize,
    height: usize,
    source_mode: u8,
    threshold: i32,
) -> Result<Vec<u8>, i32> {
    let pixel_count = width.checked_mul(height).ok_or(ERR_OVERFLOW)?;
    let expected_bytes = pixel_count.checked_mul(4).ok_or(ERR_OVERFLOW)?;
    if rgba.len() != expected_bytes {
        return Err(ERR_INVALID_ARG);
    }

    let use_transparency = match source_mode {
        SOURCE_TRANSPARENCY => true,
        SOURCE_AUTOMATIC => rgba.chunks_exact(4).any(|px| px[3] < 255),
        SOURCE_DARK_ARTWORK | SOURCE_LIGHT_ARTWORK => false,
        _ => return Err(ERR_INVALID_ARG),
    };

    let mut mask = vec![0_u8; pixel_count];
    if use_transparency {
        for (dst, px) in mask.iter_mut().zip(rgba.chunks_exact(4)) {
            if (px[3] as i32) >= threshold {
                *dst = 255;
            }
        }
    } else if source_mode == SOURCE_LIGHT_ARTWORK {
        for (dst, px) in mask.iter_mut().zip(rgba.chunks_exact(4)) {
            let luma = rgb_to_luma(px[0], px[1], px[2]);
            let cov = composite_luma(luma, 0, px[3]);
            if (cov as i32) >= threshold {
                *dst = 255;
            }
        }
    } else {
        for (dst, px) in mask.iter_mut().zip(rgba.chunks_exact(4)) {
            let luma = rgb_to_luma(px[0], px[1], px[2]);
            let gray = composite_luma(luma, 255, px[3]);
            let cov = 255 - gray;
            if (cov as i32) >= threshold {
                *dst = 255;
            }
        }
    }

    Ok(mask)
}

/// Gwosdek et al. (2011) extended box filter parameters matching Pillow's
/// 3-pass `ImageFilter.GaussianBlur`.
fn gaussian_box_params(radius: f64, passes: u32) -> (usize, f64) {
    let sigma2 = (radius * radius) / (passes as f64);
    let mut l = (12.0 * sigma2 + 1.0).sqrt().floor() as i64;
    if l < 1 {
        l = 1;
    }
    if l % 2 == 0 {
        l -= 1;
    }
    let r = ((l - 1) / 2) as usize;
    let rf = r as f64;
    let num = (2.0 * rf + 1.0) * (3.0 * sigma2 - rf * (rf + 1.0));
    let den = 6.0 * ((rf + 1.0) * (rf + 1.0) - sigma2);
    let alpha = if den > 0.0 && num > 0.0 {
        num / den
    } else {
        0.0
    };
    (r, alpha)
}

fn box_blur_horizontal(src: &[u8], dst: &mut [u8], width: usize, height: usize, r: usize, alpha: f64) {
    if width == 0 || height == 0 {
        return;
    }
    if r == 0 && alpha == 0.0 {
        dst.copy_from_slice(src);
        return;
    }
    let inv_ww = 1.0 / ((2 * r + 1) as f64 + 2.0 * alpha);
    let max_x = width - 1;
    for y in 0..height {
        let row = &src[y * width..(y + 1) * width];
        let out = &mut dst[y * width..(y + 1) * width];

        let mut window_sum: i32 = (r as i32 + 1) * (row[0] as i32);
        for d in 1..=r {
            window_sum += row[d.min(max_x)] as i32;
        }

        for x in 0..width {
            let left_edge = row[x.saturating_sub(r + 1)] as f64;
            let right_edge = row[(x + r + 1).min(max_x)] as f64;
            let val = (window_sum as f64 + alpha * (left_edge + right_edge)) * inv_ww + 0.5;
            out[x] = (val as i32).clamp(0, 255) as u8;

            let leave = row[x.saturating_sub(r)] as i32;
            let enter = row[(x + r + 1).min(max_x)] as i32;
            window_sum += enter - leave;
        }
    }
}

fn box_blur_vertical(
    src: &[u8],
    dst: &mut [u8],
    width: usize,
    height: usize,
    r: usize,
    alpha: f64,
    col_sums: &mut [i32],
) {
    if width == 0 || height == 0 {
        return;
    }
    if r == 0 && alpha == 0.0 {
        dst.copy_from_slice(src);
        return;
    }
    let inv_ww = 1.0 / ((2 * r + 1) as f64 + 2.0 * alpha);
    let max_y = height - 1;

    for x in 0..width {
        col_sums[x] = (r as i32 + 1) * (src[x] as i32);
    }
    for d in 1..=r {
        let row = &src[d.min(max_y) * width..(d.min(max_y) + 1) * width];
        for x in 0..width {
            col_sums[x] += row[x] as i32;
        }
    }

    for y in 0..height {
        let top_row = &src[y.saturating_sub(r + 1) * width..(y.saturating_sub(r + 1) + 1) * width];
        let bot_idx = (y + r + 1).min(max_y);
        let bot_row = &src[bot_idx * width..(bot_idx + 1) * width];
        let leave_idx = y.saturating_sub(r);
        let leave_row = &src[leave_idx * width..(leave_idx + 1) * width];
        let out_row = &mut dst[y * width..(y + 1) * width];

        for x in 0..width {
            let val = (col_sums[x] as f64 + alpha * (top_row[x] as f64 + bot_row[x] as f64)) * inv_ww
                + 0.5;
            out_row[x] = (val as i32).clamp(0, 255) as u8;
            col_sums[x] += (bot_row[x] as i32) - (leave_row[x] as i32);
        }
    }
}

/// 3-pass separable extended box blur approximating Gaussian blur.
pub fn gaussian_blur(input: &[u8], width: usize, height: usize, radius: f64) -> Vec<u8> {
    if !(radius > 0.0) || width == 0 || height == 0 {
        return input.to_vec();
    }
    let passes = 3;
    let (r, alpha) = gaussian_box_params(radius, passes);
    let mut cur = input.to_vec();
    let mut tmp = vec![0_u8; input.len()];
    for _ in 0..passes {
        box_blur_horizontal(&cur, &mut tmp, width, height, r, alpha);
        std::mem::swap(&mut cur, &mut tmp);
    }
    let mut col_sums = vec![0_i32; width];
    for _ in 0..passes {
        box_blur_vertical(&cur, &mut tmp, width, height, r, alpha, &mut col_sums);
        std::mem::swap(&mut cur, &mut tmp);
    }
    cur
}

/// Computes the 0/255 mask for Studio's Trace panel (`sticker_trace.trace_mask`).
#[allow(clippy::too_many_arguments)]
pub fn build_panel_mask(
    rgba: &[u8],
    width: usize,
    height: usize,
    threshold: i32,
    high_pass: bool,
    smoothing: f64,
    area_box: Option<(i32, i32, i32, i32)>,
) -> Result<Vec<u8>, i32> {
    let pixel_count = width.checked_mul(height).ok_or(ERR_OVERFLOW)?;
    let expected_bytes = pixel_count.checked_mul(4).ok_or(ERR_OVERFLOW)?;
    if rgba.len() != expected_bytes {
        return Err(ERR_INVALID_ARG);
    }
    if smoothing.is_nan() || smoothing.is_infinite() {
        return Err(ERR_INVALID_ARG);
    }
    if smoothing > MAX_SMOOTHING_RADIUS {
        return Err(ERR_LIMIT);
    }
    if pixel_count == 0 {
        return Ok(Vec::new());
    }

    let mut gray = vec![0_u8; pixel_count];
    for (dst, px) in gray.iter_mut().zip(rgba.chunks_exact(4)) {
        let luma = rgb_to_luma(px[0], px[1], px[2]);
        *dst = composite_luma(luma, 255, px[3]);
    }

    if smoothing > 0.0 {
        gray = gaussian_blur(&gray, width, height, smoothing);
    }

    let coverage: Vec<u8> = if high_pass {
        let blurred = gaussian_blur(&gray, width, height, 4.0);
        let mut diff = vec![0_u8; pixel_count];
        let mut lo: u8 = 255;
        let mut hi: u8 = 0;
        for i in 0..pixel_count {
            let d = gray[i].abs_diff(blurred[i]);
            diff[i] = d;
            if d < lo {
                lo = d;
            }
            if d > hi {
                hi = d;
            }
        }
        if hi > lo {
            let scale = 255.0 / ((hi - lo) as f64);
            let offset = -(lo as f64) * scale;
            let mut lut = [0_u8; 256];
            for (ix, entry) in lut.iter_mut().enumerate() {
                let mapped = ((ix as f64) * scale + offset) as i32;
                *entry = mapped.clamp(0, 255) as u8;
            }
            for px in &mut diff {
                *px = lut[*px as usize];
            }
        }
        diff
    } else {
        gray.iter().map(|&v| 255 - v).collect()
    };

    // i64: `256 - i32::MIN` does not fit in an i32.
    let cutoff = 256 - i64::from(threshold);
    let mut mask = vec![0_u8; pixel_count];
    for (dst, &cov) in mask.iter_mut().zip(coverage.iter()) {
        if i64::from(cov) >= cutoff {
            *dst = 255;
        }
    }

    if let Some((box_left, box_top, box_right, box_bottom)) = area_box {
        let w_i64 = width as i64;
        let h_i64 = height as i64;
        let x0 = i64::from(box_left).clamp(0, w_i64) as usize;
        let y0 = i64::from(box_top).clamp(0, h_i64) as usize;
        let x1 = i64::from(box_right).clamp(0, w_i64) as usize;
        let y1 = i64::from(box_bottom).clamp(0, h_i64) as usize;

        for y in 0..height {
            let row = &mut mask[y * width..(y + 1) * width];
            if y < y0 || y >= y1 || x0 >= x1 {
                row.fill(0);
            } else {
                row[..x0].fill(0);
                row[x1..].fill(0);
            }
        }
    }

    Ok(mask)
}

/// Extracts marching-squares contour rings from a 0/255 grayscale mask.
///
/// Returns `(offsets, coords)` where `offsets` has length `ring_count + 1`
/// (cumulative vertex counts) and `coords` contains interleaved `(x, y)` pairs
/// normalized to `[0, 1]` of `(width, height)`.
pub fn outline_mask(
    mask: &[u8],
    width: usize,
    height: usize,
    keep_holes: bool,
) -> Result<(Vec<u64>, Vec<f64>), i32> {
    let pixel_count = width.checked_mul(height).ok_or(ERR_OVERFLOW)?;
    if mask.len() != pixel_count {
        return Err(ERR_INVALID_ARG);
    }
    if width == 0 || height == 0 {
        return Ok((vec![0], Vec::new()));
    }

    // Bounding box of nonzero pixels, matching PIL `mask.getbbox()`.
    let mut left = width;
    let mut top = height;
    let mut right = 0_usize;
    let mut bottom = 0_usize;
    for y in 0..height {
        let row = &mask[y * width..(y + 1) * width];
        for (x, &val) in row.iter().enumerate() {
            if val != 0 {
                if x < left {
                    left = x;
                }
                if x + 1 > right {
                    right = x + 1;
                }
                if y < top {
                    top = y;
                }
                if y + 1 > bottom {
                    bottom = y + 1;
                }
            }
        }
    }
    if right == 0 {
        return Ok((vec![0], Vec::new()));
    }

    let cw = right - left;
    let ch = bottom - top;
    let stride = cw.checked_add(2).ok_or(ERR_OVERFLOW)?;
    let padded_h = ch.checked_add(2).ok_or(ERR_OVERFLOW)?;
    let padded_len = stride.checked_mul(padded_h).ok_or(ERR_OVERFLOW)?;

    // Flat edge table:
    // Vertical edges (edges 0 and 2): (cw + 1) * ch slots.
    // Horizontal edges (edges 1 and 3): cw * (ch + 1) slots.
    let v_stride = cw.checked_add(1).ok_or(ERR_OVERFLOW)?;
    let v_count = v_stride.checked_mul(ch).ok_or(ERR_OVERFLOW)?;
    let h_count = cw
        .checked_mul(ch.checked_add(1).ok_or(ERR_OVERFLOW)?)
        .ok_or(ERR_OVERFLOW)?;
    let total_edges = v_count.checked_add(h_count).ok_or(ERR_OVERFLOW)?;
    if total_edges >= u32::MAX as usize {
        return Err(ERR_OVERFLOW);
    }

    let mut padded = vec![0_u8; padded_len];
    for y in 0..ch {
        let src_start = (top + y) * width + left;
        let dst_start = (y + 1) * stride + 1;
        padded[dst_start..dst_start + cw].copy_from_slice(&mask[src_start..src_start + cw]);
    }

    let empty = u32::MAX;
    let mut next_edge = vec![empty; total_edges];
    let mut order: Vec<u32> = Vec::new();

    let edge_id = |x: usize, y: usize, dir: u8| -> u32 {
        match dir {
            0 => ((y - 1) * v_stride + x) as u32,
            1 => (v_count + y * cw + x) as u32,
            2 => (y * v_stride + x) as u32,
            3 => (v_count + y * cw + (x - 1)) as u32,
            _ => unreachable!(),
        }
    };

    for y in 0..(padded_h - 1) {
        let row = y * stride;
        for x in 0..(stride - 1) {
            let here = row + x;
            let case = ((padded[here] != 0) as usize) << 3
                | ((padded[here + 1] != 0) as usize) << 2
                | ((padded[here + stride + 1] != 0) as usize) << 1
                | ((padded[here + stride] != 0) as usize);
            let segs = SEGMENTS[case];
            if segs.is_empty() {
                continue;
            }
            for &(a, b) in segs {
                let a_id = edge_id(x, y, a);
                let b_id = edge_id(x, y, b);
                next_edge[a_id as usize] = b_id;
                order.push(a_id);
            }
        }
    }

    let edge_coord = |id: u32| -> (i64, i64) {
        let idx = id as usize;
        if idx < v_count {
            let ly = idx / v_stride;
            let lx = idx % v_stride;
            (((lx + left) * 2) as i64, ((ly + top) * 2 + 1) as i64)
        } else {
            let h_idx = idx - v_count;
            let ly = h_idx / cw;
            let lx = h_idx % cw;
            (((lx + left) * 2 + 1) as i64, ((ly + top) * 2) as i64)
        }
    };

    let denom_x = (2 * width) as f64;
    let denom_y = (2 * height) as f64;
    let mut points: Vec<(i64, i64)> = Vec::new();
    let mut offsets: Vec<u64> = vec![0];
    let mut coords: Vec<f64> = Vec::new();

    for &start in &order {
        if next_edge[start as usize] == empty {
            continue;
        }
        points.clear();
        let mut curr = start;
        loop {
            points.push(edge_coord(curr));
            let nxt = next_edge[curr as usize];
            next_edge[curr as usize] = empty;
            curr = nxt;
            if curr == start || curr == empty {
                break;
            }
        }

        let n = points.len();
        if n < 3 {
            continue;
        }
        let mut area: i64 = 0;
        for i in 0..n {
            let (x, y) = points[i];
            let (a, b) = points[(i + 1) % n];
            area += x * b - y * a;
        }
        if keep_holes || area > 0 {
            for i in 0..n {
                let prev = points[(i + n - 1) % n];
                let pt = points[i];
                let next = points[(i + 1) % n];
                if (pt.0 - prev.0) * (next.1 - pt.1) != (pt.1 - prev.1) * (next.0 - pt.0) {
                    coords.push((pt.0 as f64) / denom_x);
                    coords.push((pt.1 as f64) / denom_y);
                }
            }
            offsets.push((coords.len() / 2) as u64);
        }
    }

    Ok((offsets, coords))
}

fn contour_byte_len(offsets_len: usize, coords_len: usize) -> Result<usize, i32> {
    8usize
        .checked_add(offsets_len.checked_mul(8).ok_or(ERR_OVERFLOW)?)
        .and_then(|n| n.checked_add(coords_len.checked_mul(8)?))
        .ok_or(ERR_OVERFLOW)
}

fn pack_contours(offsets: &[u64], coords: &[f64]) -> Result<Box<[u8]>, i32> {
    let ring_count = offsets.len().saturating_sub(1) as u64;
    let total_bytes = contour_byte_len(offsets.len(), coords.len())?;
    let mut buf = Vec::with_capacity(total_bytes);
    buf.extend_from_slice(&ring_count.to_ne_bytes());
    for &off in offsets {
        buf.extend_from_slice(&off.to_ne_bytes());
    }
    for &c in coords {
        buf.extend_from_slice(&c.to_ne_bytes());
    }
    Ok(buf.into_boxed_slice())
}

unsafe fn write_out_buffer(
    data: Box<[u8]>,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) {
    let len = data.len();
    let raw = Box::into_raw(data) as *mut u8;
    unsafe {
        *out_ptr = raw;
        *out_len = len;
    }
}

/// Extracts marching-squares contours from a 0/255 grayscale mask.
///
/// The returned buffer is owned by the caller and must be freed with
/// `cutline_core_free_buffer(*out_ptr, *out_len)`.
///
/// Binary layout (native endianness):
/// - `[0..8]`: `ring_count: u64`
/// - `[8 .. 8 + (ring_count + 1) * 8]`: `offsets: [u64; ring_count + 1]`
/// - `[8 + (ring_count + 1) * 8 .. end]`: `coords: [f64; total_points * 2]`
///
/// # Safety
///
/// `mask_ptr` must be valid for `width * height` bytes (unless `width * height == 0`),
/// and `out_ptr` / `out_len` must be non-null writable pointers.
#[no_mangle]
pub unsafe extern "C" fn cutline_trace_outline_mask(
    mask_ptr: *const u8,
    width: u32,
    height: u32,
    keep_holes: u8,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(ERR_INTERNAL, || {
        if out_ptr.is_null() || out_len.is_null() {
            return ERR_INVALID_ARG;
        }
        unsafe {
            *out_ptr = ptr::null_mut();
            *out_len = 0;
        }
        let w = width as usize;
        let h = height as usize;
        let Some(pixel_count) = w.checked_mul(h) else {
            return ERR_OVERFLOW;
        };
        if pixel_count > 0 && mask_ptr.is_null() {
            return ERR_INVALID_ARG;
        }
        let mask = if pixel_count == 0 {
            &[]
        } else {
            unsafe { slice::from_raw_parts(mask_ptr, pixel_count) }
        };
        match outline_mask(mask, w, h, keep_holes != 0) {
            Ok((offsets, coords)) => match pack_contours(&offsets, &coords) {
                Ok(packed) => {
                    unsafe { write_out_buffer(packed, out_ptr, out_len) };
                    0
                }
                Err(code) => code,
            },
            Err(code) => code,
        }
    })
}

/// Builds a sticker threshold mask from RGBA pixels and extracts contours in one pass.
///
/// The returned buffer uses the same packed binary layout as `cutline_trace_outline_mask`
/// and must be freed with `cutline_core_free_buffer(*out_ptr, *out_len)`.
///
/// # Safety
///
/// `rgba_ptr` must be valid for `width * height * 4` bytes (unless `width * height == 0`),
/// and `out_ptr` / `out_len` must be non-null writable pointers.
#[no_mangle]
pub unsafe extern "C" fn cutline_trace_rgba(
    rgba_ptr: *const u8,
    width: u32,
    height: u32,
    source_mode: u8,
    threshold: i32,
    keep_holes: u8,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(ERR_INTERNAL, || {
        if out_ptr.is_null() || out_len.is_null() {
            return ERR_INVALID_ARG;
        }
        unsafe {
            *out_ptr = ptr::null_mut();
            *out_len = 0;
        }
        let w = width as usize;
        let h = height as usize;
        let Some(byte_len) = w.checked_mul(h).and_then(|n| n.checked_mul(4)) else {
            return ERR_OVERFLOW;
        };
        if byte_len > 0 && rgba_ptr.is_null() {
            return ERR_INVALID_ARG;
        }
        let rgba = if byte_len == 0 {
            &[]
        } else {
            unsafe { slice::from_raw_parts(rgba_ptr, byte_len) }
        };
        let mask = match build_sticker_mask(rgba, w, h, source_mode, threshold) {
            Ok(m) => m,
            Err(code) => return code,
        };
        match outline_mask(&mask, w, h, keep_holes != 0) {
            Ok((offsets, coords)) => match pack_contours(&offsets, &coords) {
                Ok(packed) => {
                    unsafe { write_out_buffer(packed, out_ptr, out_len) };
                    0
                }
                Err(code) => code,
            },
            Err(code) => code,
        }
    })
}

/// Builds the 0/255 mask for Studio's Trace panel (`sticker_trace.trace_mask`).
///
/// The returned buffer has length `width * height` bytes (each 0 or 255) and must
/// be freed with `cutline_core_free_buffer(*out_ptr, *out_len)`.
///
/// # Safety
///
/// `rgba_ptr` must be valid for `width * height * 4` bytes (unless `width * height == 0`),
/// and `out_ptr` / `out_len` must be non-null writable pointers.
#[no_mangle]
pub unsafe extern "C" fn cutline_trace_panel_mask(
    rgba_ptr: *const u8,
    width: u32,
    height: u32,
    threshold: i32,
    high_pass: u8,
    smoothing: f64,
    has_area: u8,
    box_left: i32,
    box_top: i32,
    box_right: i32,
    box_bottom: i32,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(ERR_INTERNAL, || {
        if out_ptr.is_null() || out_len.is_null() {
            return ERR_INVALID_ARG;
        }
        unsafe {
            *out_ptr = ptr::null_mut();
            *out_len = 0;
        }
        let w = width as usize;
        let h = height as usize;
        let Some(byte_len) = w.checked_mul(h).and_then(|n| n.checked_mul(4)) else {
            return ERR_OVERFLOW;
        };
        if byte_len > 0 && rgba_ptr.is_null() {
            return ERR_INVALID_ARG;
        }
        let rgba = if byte_len == 0 {
            &[]
        } else {
            unsafe { slice::from_raw_parts(rgba_ptr, byte_len) }
        };
        let area = if has_area != 0 {
            Some((box_left, box_top, box_right, box_bottom))
        } else {
            None
        };
        match build_panel_mask(rgba, w, h, threshold, high_pass != 0, smoothing, area) {
            Ok(mask) => {
                unsafe { write_out_buffer(mask.into_boxed_slice(), out_ptr, out_len) };
                0
            }
            Err(code) => code,
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cutline_core_free_buffer;

    fn unpack_rings(buf: &[u8]) -> Vec<Vec<(f64, f64)>> {
        let ring_count = u64::from_ne_bytes(buf[0..8].try_into().unwrap()) as usize;
        let mut offsets = Vec::with_capacity(ring_count + 1);
        for i in 0..=ring_count {
            let start = 8 + i * 8;
            offsets.push(u64::from_ne_bytes(buf[start..start + 8].try_into().unwrap()) as usize);
        }
        let coords_start = 8 + (ring_count + 1) * 8;
        let total_pts = *offsets.last().unwrap();
        let mut coords = Vec::with_capacity(total_pts);
        for i in 0..total_pts {
            let s = coords_start + i * 16;
            let x = f64::from_ne_bytes(buf[s..s + 8].try_into().unwrap());
            let y = f64::from_ne_bytes(buf[s + 8..s + 16].try_into().unwrap());
            coords.push((x, y));
        }
        let mut rings = Vec::with_capacity(ring_count);
        for i in 0..ring_count {
            rings.push(coords[offsets[i]..offsets[i + 1]].to_vec());
        }
        rings
    }

    #[test]
    fn outline_single_square_has_eight_chamfered_corners() {
        let mut mask = vec![0_u8; 10 * 10];
        for y in 2..6 {
            for x in 3..8 {
                mask[y * 10 + x] = 255;
            }
        }
        let (offsets, coords) = outline_mask(&mask, 10, 10, true).unwrap();
        assert_eq!(offsets, vec![0, 8]);
        assert_eq!(
            coords,
            vec![
                0.3, 0.25, 0.35, 0.2, 0.75, 0.2, 0.8, 0.25, 0.8, 0.55, 0.75, 0.6, 0.35, 0.6, 0.3,
                0.55,
            ]
        );
    }

    #[test]
    fn outline_ring_filters_hole_when_requested() {
        let mut mask = vec![0_u8; 20 * 20];
        for y in 2..18 {
            for x in 2..18 {
                mask[y * 20 + x] = 255;
            }
        }
        for y in 7..13 {
            for x in 7..13 {
                mask[y * 20 + x] = 0;
            }
        }
        let (off_with, _) = outline_mask(&mask, 20, 20, true).unwrap();
        let (off_without, _) = outline_mask(&mask, 20, 20, false).unwrap();
        assert_eq!(off_with.len() - 1, 2);
        assert_eq!(off_without.len() - 1, 1);
    }

    #[test]
    fn outline_empty_mask_returns_zero_rings() {
        let mask = vec![0_u8; 8 * 8];
        let (offsets, coords) = outline_mask(&mask, 8, 8, true).unwrap();
        assert_eq!(offsets, vec![0]);
        assert!(coords.is_empty());
    }

    #[test]
    fn sticker_mask_modes_match_expected_foreground() {
        // 4x4 opaque light background with a 2x2 dark square in the center.
        let mut rgba = vec![0_u8; 4 * 4 * 4];
        for y in 0..4 {
            for x in 0..4 {
                let idx = (y * 4 + x) * 4;
                let dark = (1..3).contains(&x) && (1..3).contains(&y);
                let v = if dark { 20 } else { 240 };
                rgba[idx] = v;
                rgba[idx + 1] = v;
                rgba[idx + 2] = v;
                rgba[idx + 3] = 255;
            }
        }
        let dark_mask = build_sticker_mask(&rgba, 4, 4, SOURCE_DARK_ARTWORK, 128).unwrap();
        let light_mask = build_sticker_mask(&rgba, 4, 4, SOURCE_LIGHT_ARTWORK, 128).unwrap();
        let auto_mask = build_sticker_mask(&rgba, 4, 4, SOURCE_AUTOMATIC, 128).unwrap();
        assert_eq!(dark_mask.iter().filter(|&&v| v == 255).count(), 4);
        assert_eq!(light_mask.iter().filter(|&&v| v == 255).count(), 12);
        assert_eq!(auto_mask, dark_mask);
    }

    #[test]
    fn high_pass_highlights_edges_of_solid_square() {
        let w = 40;
        let h = 40;
        let mut rgba = vec![255_u8; w * h * 4];
        for y in 10..30 {
            for x in 10..30 {
                let idx = (y * w + x) * 4;
                rgba[idx] = 0;
                rgba[idx + 1] = 0;
                rgba[idx + 2] = 0;
                rgba[idx + 3] = 255;
            }
        }
        let mask = build_panel_mask(&rgba, w, h, 128, true, 0.0, None).unwrap();
        // Edge pixels should be active; far background and deep interior should not.
        assert_eq!(mask[0], 0);
        assert_eq!(mask[10 * w + 10], 255);
        assert_eq!(mask[20 * w + 20], 0);
    }

    #[test]
    fn ffi_roundtrip_and_free() {
        let w = 16_u32;
        let h = 16_u32;
        let mut rgba = vec![0_u8; (w * h * 4) as usize];
        for y in 4..12 {
            for x in 4..12 {
                let idx = ((y * w + x) * 4) as usize;
                rgba[idx] = 100;
                rgba[idx + 1] = 50;
                rgba[idx + 2] = 200;
                rgba[idx + 3] = 255;
            }
        }
        let mut ptr: *mut u8 = ptr::null_mut();
        let mut len: usize = 0;
        let rc = unsafe {
            cutline_trace_rgba(
                rgba.as_ptr(),
                w,
                h,
                SOURCE_AUTOMATIC,
                128,
                1,
                &mut ptr,
                &mut len,
            )
        };
        assert_eq!(rc, 0);
        assert!(!ptr.is_null());
        assert!(len >= 16);
        let buf = unsafe { slice::from_raw_parts(ptr, len) };
        let rings = unpack_rings(buf);
        assert_eq!(rings.len(), 1);
        assert_eq!(rings[0].len(), 8);
        unsafe { cutline_core_free_buffer(ptr, len) };

        // Also test cutline_trace_panel_mask + cutline_trace_outline_mask FFI roundtrip.
        let mut mask_ptr: *mut u8 = ptr::null_mut();
        let mut mask_len: usize = 0;
        let rc_mask = unsafe {
            cutline_trace_panel_mask(
                rgba.as_ptr(),
                w,
                h,
                128,
                0,
                0.0,
                0,
                0,
                0,
                0,
                0,
                &mut mask_ptr,
                &mut mask_len,
            )
        };
        assert_eq!(rc_mask, 0);
        assert_eq!(mask_len, (w * h) as usize);

        let mut out_ptr: *mut u8 = ptr::null_mut();
        let mut out_len: usize = 0;
        let rc_out = unsafe {
            cutline_trace_outline_mask(mask_ptr, w, h, 1, &mut out_ptr, &mut out_len)
        };
        assert_eq!(rc_out, 0);
        let out_buf = unsafe { slice::from_raw_parts(out_ptr, out_len) };
        let out_rings = unpack_rings(out_buf);
        assert_eq!(out_rings, rings);
        unsafe {
            cutline_core_free_buffer(mask_ptr, mask_len);
            cutline_core_free_buffer(out_ptr, out_len);
        }
    }
}

#[cfg(test)]
mod hostile_tests {
    use super::*;
    use crate::cutline_core_free_buffer;
    use std::ptr;

    unsafe fn panel(rgba: &[u8], w: u32, h: u32, threshold: i32, smoothing: f64) -> i32 {
        let mut out: *mut u8 = ptr::null_mut();
        let mut len = 0usize;
        let rc = cutline_trace_panel_mask(
            rgba.as_ptr(), w, h, threshold, 1, smoothing, 1, i32::MIN, i32::MIN, i32::MAX, i32::MAX,
            &mut out, &mut len,
        );
        if rc == 0 {
            cutline_core_free_buffer(out, len);
        }
        rc
    }

    #[test]
    fn panel_mask_limits_smoothing_and_survives_extreme_thresholds() {
        let rgba = vec![128_u8; 6 * 5 * 4];
        unsafe {
            // A 1e10 px blur radius used to loop about 1e10 times per row.
            assert_eq!(panel(&rgba, 6, 5, 128, 1e10), ERR_LIMIT);
            assert_eq!(panel(&rgba, 6, 5, 128, f64::NAN), ERR_INVALID_ARG);
            assert_eq!(panel(&rgba, 6, 5, 128, MAX_SMOOTHING_RADIUS), 0);
            // 256 - i32::MIN overflows an i32.
            assert_eq!(panel(&rgba, 6, 5, i32::MIN, 0.0), 0);
            assert_eq!(panel(&rgba, 6, 5, i32::MAX, -5.0), 0);
        }
    }

    #[test]
    fn null_pointers_and_bad_modes_return_errors() {
        let mut out: *mut u8 = ptr::null_mut();
        let mut len = 0usize;
        let rgba = vec![0_u8; 4 * 4 * 4];
        unsafe {
            assert_eq!(cutline_trace_outline_mask(ptr::null(), 4, 4, 1, &mut out, &mut len), ERR_INVALID_ARG);
            assert_eq!(cutline_trace_outline_mask(rgba.as_ptr(), 4, 4, 1, ptr::null_mut(), &mut len), ERR_INVALID_ARG);
            assert_eq!(cutline_trace_rgba(ptr::null(), 4, 4, 0, 128, 1, &mut out, &mut len), ERR_INVALID_ARG);
            assert_eq!(cutline_trace_rgba(rgba.as_ptr(), 4, 4, 9, 128, 1, &mut out, &mut len), ERR_INVALID_ARG);
            assert!(out.is_null());
            assert_eq!(cutline_trace_rgba(rgba.as_ptr(), 4, 4, 0, i32::MIN, 1, &mut out, &mut len), 0);
            cutline_core_free_buffer(out, len);
        }
    }

    #[test]
    fn panel_mask_zero_height_with_huge_width_and_area_box_does_not_panic() {
        let mask = build_panel_mask(&[], u32::MAX as usize, 0, 128, false, 0.0, Some((0, 0, 10, 10)))
            .unwrap();
        assert!(mask.is_empty());
        let mut out: *mut u8 = ptr::null_mut();
        let mut len = 0usize;
        let rc = unsafe {
            cutline_trace_panel_mask(
                ptr::null(),
                u32::MAX,
                0,
                128,
                0,
                0.0,
                1,
                0,
                0,
                10,
                10,
                &mut out,
                &mut len,
            )
        };
        assert_eq!(rc, 0);
        assert_eq!(len, 0);
        unsafe { cutline_core_free_buffer(out, len) };
    }

    #[test]
    fn contour_byte_len_rejects_overflow() {
        assert_eq!(contour_byte_len(usize::MAX, 0), Err(ERR_OVERFLOW));
        assert_eq!(contour_byte_len(0, usize::MAX / 8 + 1), Err(ERR_OVERFLOW));
        assert_eq!(contour_byte_len(2, 4), Ok(8 + 16 + 32));
    }
}
