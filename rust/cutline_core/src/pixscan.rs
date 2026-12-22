//! Pixel-level marker detection and perspective resampling for `cutline.pixscan`.

use std::ptr;
use std::slice;

pub const RESAMPLE_BILINEAR: u8 = 0;
pub const RESAMPLE_BICUBIC: u8 = 1;

const ERR_INVALID_ARG: i32 = -1;
const ERR_OVERFLOW: i32 = -2;
/// A panic was caught at the C boundary.
const ERR_INTERNAL: i32 = -4;

const MAX_COMPONENT_PIXELS: usize = 60_000;
const MIN_COMPONENT_PIXELS: usize = 6;
const MAX_SEGMENT_THICKNESS: f64 = 25.0;
const MIN_ASPECT_RATIO: f64 = 4.0;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Segment {
    pub ax: f64,
    pub ay: f64,
    pub bx: f64,
    pub by: f64,
    pub width: f64,
}

/// Computes the dark-bar binary mask (`0` or `255`) from an 8-bit grayscale image.
///
/// Matches Pillow's 1-pass separable `ImageFilter.BoxBlur(radius)` followed by
/// `local - gray > threshold`.
pub fn dark_mask(
    gray: &[u8],
    width: usize,
    height: usize,
    radius: usize,
    threshold: u8,
    dst: &mut [u8],
) -> Result<(), i32> {
    if width == 0 || height == 0 {
        return Err(ERR_INVALID_ARG);
    }
    let pixel_count = width.checked_mul(height).ok_or(ERR_OVERFLOW)?;
    if gray.len() != pixel_count || dst.len() != pixel_count {
        return Err(ERR_INVALID_ARG);
    }
    if radius == 0 {
        dst.fill(0);
        return Ok(());
    }

    let r = radius as u64;
    let ww = 2 * r + 1;
    let max_x = width - 1;
    let max_y = height - 1;

    let mut horiz = vec![0_u8; pixel_count];
    for y in 0..height {
        let row = &gray[y * width..(y + 1) * width];
        let out = &mut horiz[y * width..(y + 1) * width];

        // Positions past the edge repeat the edge pixel, so a radius wider
        // than the row adds `radius - max_x` copies of it in one step. This
        // keeps the work O(width) for any radius.
        let full_x = radius.min(max_x);
        let mut window_sum: u64 = (r + 1) * (row[0] as u64);
        for &v in &row[1..=full_x] {
            window_sum += v as u64;
        }
        window_sum += ((radius - full_x) as u64) * (row[max_x] as u64);

        for x in 0..width {
            out[x] = ((window_sum + r) / ww) as u8;
            let leave = row[x.saturating_sub(radius)] as u64;
            let enter = row[x.saturating_add(radius).saturating_add(1).min(max_x)] as u64;
            window_sum = window_sum + enter - leave;
        }
    }

    let mut col_sums = vec![0_u64; width];
    for x in 0..width {
        col_sums[x] = (r + 1) * (horiz[x] as u64);
    }
    let full_y = radius.min(max_y);
    for d in 1..=full_y {
        let row = &horiz[d * width..(d + 1) * width];
        for x in 0..width {
            col_sums[x] += row[x] as u64;
        }
    }
    let extra_y = (radius - full_y) as u64;
    if extra_y > 0 {
        let row = &horiz[max_y * width..(max_y + 1) * width];
        for x in 0..width {
            col_sums[x] += extra_y * (row[x] as u64);
        }
    }

    let thresh = threshold as i32;
    for y in 0..height {
        let leave_idx = y.saturating_sub(radius);
        let enter_idx = y.saturating_add(radius).saturating_add(1).min(max_y);
        let leave_row = &horiz[leave_idx * width..(leave_idx + 1) * width];
        let enter_row = &horiz[enter_idx * width..(enter_idx + 1) * width];
        let gray_row = &gray[y * width..(y + 1) * width];
        let dst_row = &mut dst[y * width..(y + 1) * width];

        for x in 0..width {
            let local = ((col_sums[x] + r) / ww) as i32;
            dst_row[x] = if local - (gray_row[x] as i32) > thresh {
                255
            } else {
                0
            };
            col_sums[x] = col_sums[x] + (enter_row[x] as u64) - (leave_row[x] as u64);
        }
    }

    Ok(())
}

/// Extracts thin straight bar segments from a mutable `0`/`255` mask buffer.
pub fn extract_segments_in_place(
    data: &mut [u8],
    width: usize,
    height: usize,
) -> Result<Vec<Segment>, i32> {
    if width == 0 || height == 0 {
        return Err(ERR_INVALID_ARG);
    }
    let pixel_count = width.checked_mul(height).ok_or(ERR_OVERFLOW)?;
    if data.len() != pixel_count {
        return Err(ERR_INVALID_ARG);
    }

    let mut out = Vec::new();
    let mut stack = Vec::new();
    let mut pixels = Vec::new();

    for start in 0..pixel_count {
        if data[start] != 255 {
            continue;
        }
        data[start] = 0;
        stack.clear();
        pixels.clear();
        stack.push(start);

        let mut oversized = false;
        while let Some(index) = stack.pop() {
            if !oversized {
                if pixels.len() >= MAX_COMPONENT_PIXELS {
                    oversized = true;
                } else {
                    pixels.push(index);
                }
            }
            let x = index % width;
            let y = index / width;
            if x + 1 < width {
                let other = index + 1;
                if data[other] == 255 {
                    data[other] = 0;
                    stack.push(other);
                }
            }
            if x > 0 {
                let other = index - 1;
                if data[other] == 255 {
                    data[other] = 0;
                    stack.push(other);
                }
            }
            if y + 1 < height {
                let other = index + width;
                if data[other] == 255 {
                    data[other] = 0;
                    stack.push(other);
                }
            }
            if y > 0 {
                let other = index - width;
                if data[other] == 255 {
                    data[other] = 0;
                    stack.push(other);
                }
            }
        }

        if oversized {
            continue;
        }
        let count = pixels.len();
        if !(MIN_COMPONENT_PIXELS..=MAX_COMPONENT_PIXELS).contains(&count) {
            continue;
        }

        let n = count as f64;
        let mut sum_x = 0.0;
        let mut sum_y = 0.0;
        for &p in &pixels {
            sum_x += (p % width) as f64 + 0.5;
            sum_y += (p / width) as f64 + 0.5;
        }
        let mx = sum_x / n;
        let my = sum_y / n;

        let mut sxx = 0.0;
        let mut syy = 0.0;
        let mut sxy = 0.0;
        for &p in &pixels {
            let dx = (p % width) as f64 + 0.5 - mx;
            let dy = (p / width) as f64 + 0.5 - my;
            sxx += dx * dx;
            syy += dy * dy;
            sxy += dx * dy;
        }
        sxx /= n;
        syy /= n;
        sxy /= n;

        let angle = 0.5 * (2.0 * sxy).atan2(sxx - syy);
        let (uy, ux) = angle.sin_cos();

        let mut min_along = f64::INFINITY;
        let mut max_along = f64::NEG_INFINITY;
        let mut min_across = f64::INFINITY;
        let mut max_across = f64::NEG_INFINITY;
        for &p in &pixels {
            let dx = (p % width) as f64 + 0.5 - mx;
            let dy = (p / width) as f64 + 0.5 - my;
            let along = dx * ux + dy * uy;
            let across = -dx * uy + dy * ux;
            if along < min_along {
                min_along = along;
            }
            if along > max_along {
                max_along = along;
            }
            if across < min_across {
                min_across = across;
            }
            if across > max_across {
                max_across = across;
            }
        }

        let length = max_along - min_along + 1.0;
        let thickness = max_across - min_across + 1.0;
        if length < MIN_ASPECT_RATIO * thickness || thickness > MAX_SEGMENT_THICKNESS {
            continue;
        }

        let lo = min_along - 0.5;
        let hi = max_along + 0.5;
        out.push(Segment {
            ax: mx + ux * lo,
            ay: my + uy * lo,
            bx: mx + ux * hi,
            by: my + uy * hi,
            width: thickness,
        });
    }

    Ok(out)
}

#[inline]
fn cubic_weights(t: f64) -> [f64; 4] {
    // Keys cubic filter with a = -1.0, matching Pillow's `Image.Transform.PERSPECTIVE` + `BICUBIC`.
    let t2 = t * t;
    let t3 = t2 * t;
    [
        -t3 + 2.0 * t2 - t,
        t3 - 2.0 * t2 + 1.0,
        -t3 + t2 + t,
        t3 - t2,
    ]
}

#[inline]
fn clamp_u8_trunc(val: f64) -> u8 {
    if val <= 0.0 {
        0
    } else if val >= 255.0 {
        255
    } else {
        val as u8
    }
}

/// Smallest output height that is split across threads. Shorter outputs run on the calling thread.
const WARP_PARALLEL_MIN_ROWS: usize = 64;
/// Upper bound on warp threads, whatever the machine reports.
const WARP_MAX_THREADS: usize = 8;

/// Thread count for an output `dst_h` rows tall on a machine with `available` hardware threads.
fn warp_thread_count(dst_h: usize, available: usize) -> usize {
    if dst_h < WARP_PARALLEL_MIN_ROWS {
        1
    } else {
        available.clamp(1, WARP_MAX_THREADS)
    }
}

/// Applies a perspective warp to a packed RGB24 image buffer.
///
/// `coeffs` maps output pixel centers `(x + 0.5, y + 0.5)` to input coordinates:
/// `u = (a*px + b*py + c) / (g*px + h*py + 1)`, `v = (d*px + e*py + f) / (g*px + h*py + 1)`.
/// Pixels outside `[0, src_w) x [0, src_h)` receive `fill`.
///
/// Output rows are split into bands and warped on scoped threads. Each output
/// pixel depends only on its own coordinates, so the bytes do not depend on
/// the thread count.
#[allow(clippy::too_many_arguments)]
pub fn warp_perspective_rgb(
    src: &[u8],
    src_w: usize,
    src_h: usize,
    dst: &mut [u8],
    dst_w: usize,
    dst_h: usize,
    coeffs: &[f64; 8],
    resample: u8,
    fill: [u8; 3],
) -> Result<(), i32> {
    let available = std::thread::available_parallelism().map_or(1, |n| n.get());
    let threads = warp_thread_count(dst_h, available);
    warp_perspective_rgb_with_threads(
        src, src_w, src_h, dst, dst_w, dst_h, coeffs, resample, fill, threads,
    )
}

/// `warp_perspective_rgb` with an explicit thread count. Values above `dst_h` are clamped.
#[allow(clippy::too_many_arguments)]
fn warp_perspective_rgb_with_threads(
    src: &[u8],
    src_w: usize,
    src_h: usize,
    dst: &mut [u8],
    dst_w: usize,
    dst_h: usize,
    coeffs: &[f64; 8],
    resample: u8,
    fill: [u8; 3],
    threads: usize,
) -> Result<(), i32> {
    if src_w == 0 || src_h == 0 || dst_w == 0 || dst_h == 0 {
        return Err(ERR_INVALID_ARG);
    }
    if resample != RESAMPLE_BILINEAR && resample != RESAMPLE_BICUBIC {
        return Err(ERR_INVALID_ARG);
    }
    let src_bytes = src_w
        .checked_mul(src_h)
        .and_then(|n| n.checked_mul(3))
        .ok_or(ERR_OVERFLOW)?;
    let dst_bytes = dst_w
        .checked_mul(dst_h)
        .and_then(|n| n.checked_mul(3))
        .ok_or(ERR_OVERFLOW)?;
    if src.len() != src_bytes || dst.len() != dst_bytes {
        return Err(ERR_INVALID_ARG);
    }

    let dst_stride = dst_w * 3;
    let threads = threads.clamp(1, dst_h);
    if threads == 1 {
        warp_rows(src, src_w, src_h, dst, 0, dst_w, coeffs, resample, fill);
        return Ok(());
    }

    let band_rows = dst_h.div_ceil(threads);
    std::thread::scope(|scope| {
        for (index, band) in dst.chunks_mut(band_rows * dst_stride).enumerate() {
            let first_row = index * band_rows;
            scope.spawn(move || {
                warp_rows(
                    src, src_w, src_h, band, first_row, dst_w, coeffs, resample, fill,
                );
            });
        }
    });
    Ok(())
}

/// Warps the output rows held in `band`, which start at output row `first_row`.
#[allow(clippy::too_many_arguments)]
fn warp_rows(
    src: &[u8],
    src_w: usize,
    src_h: usize,
    band: &mut [u8],
    first_row: usize,
    dst_w: usize,
    coeffs: &[f64; 8],
    resample: u8,
    fill: [u8; 3],
) {
    let [a, b, c, d, e, f, g, h] = *coeffs;
    let src_w_f = src_w as f64;
    let src_h_f = src_h as f64;
    let max_x = (src_w - 1) as isize;
    let max_y = (src_h - 1) as isize;
    let src_stride = src_w * 3;
    let dst_stride = dst_w * 3;

    for (local_y, dst_row) in band.chunks_exact_mut(dst_stride).enumerate() {
        let py = (first_row + local_y) as f64 + 0.5;
        let row_u = b * py + c;
        let row_v = e * py + f;
        let row_w = h * py + 1.0;

        for x in 0..dst_w {
            let px = x as f64 + 0.5;
            let w = g * px + row_w;
            let out_px = &mut dst_row[x * 3..x * 3 + 3];
            if w.abs() < 1e-12 {
                out_px.copy_from_slice(&fill);
                continue;
            }
            let u = (a * px + row_u) / w;
            let v = (d * px + row_v) / w;
            if !(u >= 0.0 && u < src_w_f && v >= 0.0 && v < src_h_f) {
                out_px.copy_from_slice(&fill);
                continue;
            }

            let fx = u - 0.5;
            let fy = v - 0.5;
            let ix = fx.floor() as isize;
            let iy = fy.floor() as isize;

            if resample == RESAMPLE_BILINEAR {
                let tx = fx - ix as f64;
                let ty = fy - iy as f64;
                let omt_x = 1.0 - tx;
                let omt_y = 1.0 - ty;

                let x0 = ix.clamp(0, max_x) as usize;
                let x1 = (ix + 1).clamp(0, max_x) as usize;
                let y0 = iy.clamp(0, max_y) as usize;
                let y1 = (iy + 1).clamp(0, max_y) as usize;

                let i00 = y0 * src_stride + x0 * 3;
                let i10 = y0 * src_stride + x1 * 3;
                let i01 = y1 * src_stride + x0 * 3;
                let i11 = y1 * src_stride + x1 * 3;

                for ch in 0..3 {
                    let top = omt_x * (src[i00 + ch] as f64) + tx * (src[i10 + ch] as f64);
                    let bot = omt_x * (src[i01 + ch] as f64) + tx * (src[i11 + ch] as f64);
                    out_px[ch] = clamp_u8_trunc(omt_y * top + ty * bot);
                }
            } else {
                let wx = cubic_weights(fx - ix as f64);
                let wy = cubic_weights(fy - iy as f64);

                let mut acc0 = 0.0;
                let mut acc1 = 0.0;
                let mut acc2 = 0.0;

                if ix >= 1 && ix + 2 <= max_x && iy >= 1 && iy + 2 <= max_y {
                    let base_x = (ix - 1) as usize * 3;
                    let base_y = (iy - 1) as usize;
                    for j in 0..4 {
                        let row_off = (base_y + j) * src_stride + base_x;
                        let r = &src[row_off..row_off + 12];
                        let wj = wy[j];
                        let r0 = (r[0] as f64) * wx[0]
                            + (r[3] as f64) * wx[1]
                            + (r[6] as f64) * wx[2]
                            + (r[9] as f64) * wx[3];
                        let r1 = (r[1] as f64) * wx[0]
                            + (r[4] as f64) * wx[1]
                            + (r[7] as f64) * wx[2]
                            + (r[10] as f64) * wx[3];
                        let r2 = (r[2] as f64) * wx[0]
                            + (r[5] as f64) * wx[1]
                            + (r[8] as f64) * wx[2]
                            + (r[11] as f64) * wx[3];
                        acc0 += r0 * wj;
                        acc1 += r1 * wj;
                        acc2 += r2 * wj;
                    }
                } else {
                    let sx0 = (ix - 1).clamp(0, max_x) as usize * 3;
                    let sx1 = ix.clamp(0, max_x) as usize * 3;
                    let sx2 = (ix + 1).clamp(0, max_x) as usize * 3;
                    let sx3 = (ix + 2).clamp(0, max_x) as usize * 3;
                    for j in 0..4 {
                        let sy = (iy - 1 + j as isize).clamp(0, max_y) as usize;
                        let row_off = sy * src_stride;
                        let wj = wy[j];
                        let r0 = (src[row_off + sx0] as f64) * wx[0]
                            + (src[row_off + sx1] as f64) * wx[1]
                            + (src[row_off + sx2] as f64) * wx[2]
                            + (src[row_off + sx3] as f64) * wx[3];
                        let r1 = (src[row_off + sx0 + 1] as f64) * wx[0]
                            + (src[row_off + sx1 + 1] as f64) * wx[1]
                            + (src[row_off + sx2 + 1] as f64) * wx[2]
                            + (src[row_off + sx3 + 1] as f64) * wx[3];
                        let r2 = (src[row_off + sx0 + 2] as f64) * wx[0]
                            + (src[row_off + sx1 + 2] as f64) * wx[1]
                            + (src[row_off + sx2 + 2] as f64) * wx[2]
                            + (src[row_off + sx3 + 2] as f64) * wx[3];
                        acc0 += r0 * wj;
                        acc1 += r1 * wj;
                        acc2 += r2 * wj;
                    }
                }

                out_px[0] = clamp_u8_trunc(acc0);
                out_px[1] = clamp_u8_trunc(acc1);
                out_px[2] = clamp_u8_trunc(acc2);
            }
        }
    }
}

fn pack_segments(segments: &[Segment]) -> Box<[u8]> {
    let count = segments.len() as u64;
    let total_bytes = 8 + segments.len() * 40;
    let mut buf = Vec::with_capacity(total_bytes);
    buf.extend_from_slice(&count.to_ne_bytes());
    for seg in segments {
        buf.extend_from_slice(&seg.ax.to_ne_bytes());
        buf.extend_from_slice(&seg.ay.to_ne_bytes());
        buf.extend_from_slice(&seg.bx.to_ne_bytes());
        buf.extend_from_slice(&seg.by.to_ne_bytes());
        buf.extend_from_slice(&seg.width.to_ne_bytes());
    }
    buf.into_boxed_slice()
}

unsafe fn write_out_buffer(data: Box<[u8]>, out_ptr: *mut *mut u8, out_len: *mut usize) {
    let len = data.len();
    let raw = Box::into_raw(data) as *mut u8;
    unsafe {
        *out_ptr = raw;
        *out_len = len;
    }
}

/// Computes the `0`/`255` dark-bar mask into a caller-allocated `dst_ptr` buffer.
///
/// # Safety
///
/// `gray_ptr` and `dst_ptr` must be valid for `width * height` bytes.
#[no_mangle]
pub unsafe extern "C" fn cutline_pixscan_dark_mask(
    gray_ptr: *const u8,
    width: u32,
    height: u32,
    radius: u32,
    threshold: u8,
    dst_ptr: *mut u8,
) -> i32 {
    crate::ffi_guard(ERR_INTERNAL, || {
        if gray_ptr.is_null() || dst_ptr.is_null() {
            return ERR_INVALID_ARG;
        }
        let w = width as usize;
        let h = height as usize;
        let Some(pixel_count) = w.checked_mul(h) else {
            return ERR_OVERFLOW;
        };
        if pixel_count == 0 {
            return ERR_INVALID_ARG;
        }
        let gray = unsafe { slice::from_raw_parts(gray_ptr, pixel_count) };
        let dst = unsafe { slice::from_raw_parts_mut(dst_ptr, pixel_count) };
        match dark_mask(gray, w, h, radius as usize, threshold, dst) {
            Ok(()) => 0,
            Err(code) => code,
        }
    })
}

/// Extracts candidate bar segments from a `0`/`255` mask buffer.
///
/// Binary layout (native endianness), freed via `cutline_core_free_buffer`:
/// - `[0..8]`: `count: u64`
/// - `[8..]`: `count * 5` `f64` values (`ax, ay, bx, by, width`)
///
/// # Safety
///
/// `mask_ptr` must be valid for `width * height` bytes, and `out_ptr` / `out_len`
/// must be non-null writable pointers.
#[no_mangle]
pub unsafe extern "C" fn cutline_pixscan_segments(
    mask_ptr: *const u8,
    width: u32,
    height: u32,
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
        if mask_ptr.is_null() {
            return ERR_INVALID_ARG;
        }
        let w = width as usize;
        let h = height as usize;
        let Some(pixel_count) = w.checked_mul(h) else {
            return ERR_OVERFLOW;
        };
        if pixel_count == 0 {
            return ERR_INVALID_ARG;
        }
        let mut work = unsafe { slice::from_raw_parts(mask_ptr, pixel_count) }.to_vec();
        match extract_segments_in_place(&mut work, w, h) {
            Ok(segments) => {
                let packed = pack_segments(&segments);
                unsafe { write_out_buffer(packed, out_ptr, out_len) };
                0
            }
            Err(code) => code,
        }
    })
}

/// Runs dark-bar masking and segment extraction in one pass over a grayscale buffer.
///
/// Returns the same packed layout as `cutline_pixscan_segments`, freed via
/// `cutline_core_free_buffer`.
///
/// # Safety
///
/// `gray_ptr` must be valid for `width * height` bytes, and `out_ptr` / `out_len`
/// must be non-null writable pointers.
#[no_mangle]
pub unsafe extern "C" fn cutline_pixscan_detect_segments(
    gray_ptr: *const u8,
    width: u32,
    height: u32,
    radius: u32,
    threshold: u8,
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
        if gray_ptr.is_null() {
            return ERR_INVALID_ARG;
        }
        let w = width as usize;
        let h = height as usize;
        let Some(pixel_count) = w.checked_mul(h) else {
            return ERR_OVERFLOW;
        };
        if pixel_count == 0 {
            return ERR_INVALID_ARG;
        }
        let gray = unsafe { slice::from_raw_parts(gray_ptr, pixel_count) };
        let mut mask = vec![0_u8; pixel_count];
        if let Err(code) = dark_mask(gray, w, h, radius as usize, threshold, &mut mask) {
            return code;
        }
        match extract_segments_in_place(&mut mask, w, h) {
            Ok(segments) => {
                let packed = pack_segments(&segments);
                unsafe { write_out_buffer(packed, out_ptr, out_len) };
                0
            }
            Err(code) => code,
        }
    })
}

/// Warps an RGB24 buffer by perspective coefficients into a caller-allocated RGB24 buffer.
///
/// # Safety
///
/// `src_ptr` must be valid for `src_w * src_h * 3` bytes, `dst_ptr` must be valid
/// for `dst_w * dst_h * 3` bytes, and `coeffs_ptr` must point to 8 `f64` values.
#[no_mangle]
pub unsafe extern "C" fn cutline_pixscan_warp_perspective(
    src_ptr: *const u8,
    src_w: u32,
    src_h: u32,
    dst_ptr: *mut u8,
    dst_w: u32,
    dst_h: u32,
    coeffs_ptr: *const f64,
    resample: u8,
    fill_r: u8,
    fill_g: u8,
    fill_b: u8,
) -> i32 {
    crate::ffi_guard(ERR_INTERNAL, || {
        if src_ptr.is_null() || dst_ptr.is_null() || coeffs_ptr.is_null() {
            return ERR_INVALID_ARG;
        }
        let sw = src_w as usize;
        let sh = src_h as usize;
        let dw = dst_w as usize;
        let dh = dst_h as usize;
        let Some(src_len) = sw.checked_mul(sh).and_then(|n| n.checked_mul(3)) else {
            return ERR_OVERFLOW;
        };
        let Some(dst_len) = dw.checked_mul(dh).and_then(|n| n.checked_mul(3)) else {
            return ERR_OVERFLOW;
        };
        if src_len == 0 || dst_len == 0 {
            return ERR_INVALID_ARG;
        }
        let src = unsafe { slice::from_raw_parts(src_ptr, src_len) };
        let dst = unsafe { slice::from_raw_parts_mut(dst_ptr, dst_len) };
        let coeffs_slice = unsafe { slice::from_raw_parts(coeffs_ptr, 8) };
        let coeffs: [f64; 8] = match coeffs_slice.try_into() {
            Ok(arr) => arr,
            Err(_) => return ERR_INVALID_ARG,
        };
        match warp_perspective_rgb(
            src,
            sw,
            sh,
            dst,
            dw,
            dh,
            &coeffs,
            resample,
            [fill_r, fill_g, fill_b],
        ) {
            Ok(()) => 0,
            Err(code) => code,
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dark_mask_detects_dark_bar_on_gradient_background() {
        let w = 80;
        let h = 40;
        let mut gray = vec![0_u8; w * h];
        for y in 0..h {
            for x in 0..w {
                gray[y * w + x] = (180 + (x / 2)) as u8;
            }
        }
        for y in 18..22 {
            for x in 10..70 {
                gray[y * w + x] = 20;
            }
        }
        let mut mask = vec![0_u8; w * h];
        dark_mask(&gray, w, h, 4, 28, &mut mask).unwrap();
        assert_eq!(mask[20 * w + 30], 255);
        assert_eq!(mask[5 * w + 30], 0);
    }

    #[test]
    fn extract_segments_recovers_horizontal_bar_and_filters_square_blob() {
        let w = 80;
        let h = 60;
        let mut mask = vec![0_u8; w * h];
        for y in 10..13 {
            for x in 8..60 {
                mask[y * w + x] = 255;
            }
        }
        for y in 35..45 {
            for x in 20..30 {
                mask[y * w + x] = 255;
            }
        }
        let segs = extract_segments_in_place(&mut mask, w, h).unwrap();
        assert_eq!(segs.len(), 1);
        let seg = segs[0];
        assert!((seg.ax - 8.0).abs() < 1e-6);
        assert!((seg.bx - 60.0).abs() < 1e-6);
        assert!((seg.ay - 11.5).abs() < 1e-6);
        assert!((seg.by - 11.5).abs() < 1e-6);
        assert!((seg.width - 3.0).abs() < 1e-6);
    }

    #[test]
    fn oversized_component_is_fully_cleared_without_emitting_slivers() {
        let w = 250;
        let h = 260;
        let mut mask = vec![0_u8; w * h];
        // Solid 250x245 block (61,250 pixels > MAX_COMPONENT_PIXELS = 60,000).
        for y in 0..245 {
            for x in 0..250 {
                mask[y * w + x] = 255;
            }
        }
        // Thin bar attached to the bottom-right corner of the oversized block.
        for y in 245..247 {
            for x in 200..250 {
                mask[y * w + x] = 255;
            }
        }
        let segs = extract_segments_in_place(&mut mask, w, h).unwrap();
        assert!(segs.is_empty());
        assert!(mask.iter().all(|&v| v == 0));
    }

    #[test]
    fn warp_perspective_handles_identity_shift_and_out_of_bounds_fill() {
        let sw = 4;
        let sh = 4;
        let mut src = vec![0_u8; sw * sh * 3];
        for y in 0..sh {
            for x in 0..sw {
                let idx = (y * sw + x) * 3;
                src[idx] = (x * 60) as u8;
                src[idx + 1] = (y * 60) as u8;
                src[idx + 2] = 10;
            }
        }

        let mut dst = vec![0_u8; sw * sh * 3];
        let coeffs = [1.0, 0.0, 0.5, 0.0, 1.0, 0.5, 0.0, 0.0];
        warp_perspective_rgb(
            &src,
            sw,
            sh,
            &mut dst,
            sw,
            sh,
            &coeffs,
            RESAMPLE_BILINEAR,
            [255, 255, 255],
        )
        .unwrap();
        assert_eq!(&dst[0..3], &[30, 30, 10]);
        assert_eq!(&dst[3..6], &[90, 30, 10]);
        assert_eq!(&dst[6..9], &[150, 30, 10]);
        assert_eq!(&dst[9..12], &[255, 255, 255]);

        let mut dst_bicubic = vec![0_u8; sw * sh * 3];
        let identity = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0];
        warp_perspective_rgb(
            &src,
            sw,
            sh,
            &mut dst_bicubic,
            sw,
            sh,
            &identity,
            RESAMPLE_BICUBIC,
            [255, 255, 255],
        )
        .unwrap();
        assert_eq!(dst_bicubic, src);
    }

    #[test]
    fn warp_thread_count_stays_single_below_threshold_and_caps_at_eight() {
        assert_eq!(warp_thread_count(WARP_PARALLEL_MIN_ROWS - 1, 12), 1);
        assert_eq!(
            warp_thread_count(WARP_PARALLEL_MIN_ROWS, 12),
            WARP_MAX_THREADS
        );
        assert_eq!(warp_thread_count(WARP_PARALLEL_MIN_ROWS, 2), 2);
        assert_eq!(warp_thread_count(WARP_PARALLEL_MIN_ROWS, 0), 1);
    }

    #[test]
    fn warp_threads_match_single_thread_output() {
        let sw = 97;
        let sh = 83;
        // Deterministic pseudo-random source (LCG), so the test needs no RNG crate.
        let mut seed: u32 = 0x1234_5678;
        let src: Vec<u8> = (0..sw * sh * 3)
            .map(|_| {
                seed = seed.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
                (seed >> 24) as u8
            })
            .collect();
        // A tilted mapping that sends some output pixels outside the source.
        let coeffs = [1.2, 0.03, -5.0, -0.02, 0.9, 3.0, 0.00008, -0.00005];
        let fill = [255, 0, 255];

        for &(dst_w, dst_h) in &[(73_usize, 131_usize), (41, 67), (30, 1)] {
            for resample in [RESAMPLE_BILINEAR, RESAMPLE_BICUBIC] {
                let mut single = vec![0_u8; dst_w * dst_h * 3];
                warp_perspective_rgb_with_threads(
                    &src,
                    sw,
                    sh,
                    &mut single,
                    dst_w,
                    dst_h,
                    &coeffs,
                    resample,
                    fill,
                    1,
                )
                .unwrap();
                assert!(single.chunks_exact(3).any(|px| px != fill));

                for threads in [2, 3, 5, 8, dst_h + 4] {
                    let mut multi = vec![0_u8; dst_w * dst_h * 3];
                    warp_perspective_rgb_with_threads(
                        &src, sw, sh, &mut multi, dst_w, dst_h, &coeffs, resample, fill, threads,
                    )
                    .unwrap();
                    assert!(
                        single == multi,
                        "output differs: {dst_w}x{dst_h} resample {resample} threads {threads}"
                    );
                }
            }
        }
    }

    #[test]
    fn ffi_detect_and_warp_reject_invalid_inputs_and_free_buffers() {
        unsafe {
            let mut ptr = ptr::null_mut();
            let mut len = 0_usize;
            assert_eq!(
                cutline_pixscan_detect_segments(ptr::null(), 10, 10, 4, 28, &mut ptr, &mut len),
                ERR_INVALID_ARG
            );
            let gray = vec![200_u8; 400];
            assert_eq!(
                cutline_pixscan_detect_segments(gray.as_ptr(), 20, 20, 4, 28, &mut ptr, &mut len),
                0
            );
            assert!(!ptr.is_null());
            assert_eq!(len, 8);
            crate::cutline_core_free_buffer(ptr, len);

            let coeffs = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0];
            let mut dst = vec![0_u8; 12];
            assert_eq!(
                cutline_pixscan_warp_perspective(
                    ptr::null(),
                    2,
                    2,
                    dst.as_mut_ptr(),
                    2,
                    2,
                    coeffs.as_ptr(),
                    RESAMPLE_BICUBIC,
                    255,
                    255,
                    255,
                ),
                ERR_INVALID_ARG
            );
        }
    }
}

#[cfg(test)]
mod hostile_tests {
    use super::*;
    use crate::cutline_core_free_buffer;
    use std::ptr;

    /// Box blur by direct summation with edge clamping, the definition the
    /// running sums in `dark_mask` implement.
    fn reference_mask(gray: &[u8], w: usize, h: usize, r: usize, threshold: u8) -> Vec<u8> {
        let ww = (2 * r + 1) as u64;
        let clamp = |v: isize, max: usize| v.clamp(0, max as isize) as usize;
        let mut horiz = vec![0_u8; w * h];
        for y in 0..h {
            for x in 0..w {
                let s: u64 = (-(r as isize)..=r as isize)
                    .map(|d| gray[y * w + clamp(x as isize + d, w - 1)] as u64)
                    .sum();
                horiz[y * w + x] = ((s + r as u64) / ww) as u8;
            }
        }
        let mut out = vec![0_u8; w * h];
        for y in 0..h {
            for x in 0..w {
                let s: u64 = (-(r as isize)..=r as isize)
                    .map(|d| horiz[clamp(y as isize + d, h - 1) * w + x] as u64)
                    .sum();
                let local = ((s + r as u64) / ww) as i32;
                out[y * w + x] = if local - gray[y * w + x] as i32 > threshold as i32 { 255 } else { 0 };
            }
        }
        out
    }

    #[test]
    fn dark_mask_radius_wider_than_the_image_matches_the_reference() {
        let (w, h) = (7, 5);
        let gray: Vec<u8> = (0..w * h).map(|i| ((i * 53) % 251) as u8).collect();
        for r in [1, 3, 6, 7, 25, 400] {
            let mut dst = vec![0_u8; w * h];
            dark_mask(&gray, w, h, r, 10, &mut dst).unwrap();
            assert_eq!(dst, reference_mask(&gray, w, h, r, 10), "radius {r}");
        }
    }

    #[test]
    fn huge_radius_and_nan_coefficients_finish() {
        let gray = vec![200_u8; 16 * 9];
        let mut dst = vec![0_u8; 16 * 9];
        let mut out: *mut u8 = ptr::null_mut();
        let mut len = 0usize;
        unsafe {
            // u32::MAX used to loop 4e9 times per row.
            assert_eq!(cutline_pixscan_dark_mask(gray.as_ptr(), 16, 9, u32::MAX, 28, dst.as_mut_ptr()), 0);
            assert_eq!(
                cutline_pixscan_detect_segments(gray.as_ptr(), 16, 9, u32::MAX, 28, &mut out, &mut len),
                0
            );
            cutline_core_free_buffer(out, len);
            assert_eq!(cutline_pixscan_dark_mask(ptr::null(), 16, 9, 4, 28, dst.as_mut_ptr()), ERR_INVALID_ARG);
            assert_eq!(cutline_pixscan_dark_mask(gray.as_ptr(), 0, 9, 4, 28, dst.as_mut_ptr()), ERR_INVALID_ARG);
            assert_eq!(cutline_pixscan_segments(gray.as_ptr(), 16, 9, ptr::null_mut(), &mut len), ERR_INVALID_ARG);

            let src = vec![10_u8; 4 * 4 * 3];
            let mut warped = vec![0_u8; 5 * 5 * 3];
            for coeffs in [[f64::NAN; 8], [f64::INFINITY; 8], [1e308, 0.0, 0.0, 0.0, 1e308, 0.0, 0.0, 0.0]] {
                for resample in [RESAMPLE_BILINEAR, RESAMPLE_BICUBIC] {
                    assert_eq!(
                        cutline_pixscan_warp_perspective(
                            src.as_ptr(), 4, 4, warped.as_mut_ptr(), 5, 5, coeffs.as_ptr(), resample, 1, 2, 3,
                        ),
                        0
                    );
                }
            }
            let coeffs = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0];
            assert_eq!(
                cutline_pixscan_warp_perspective(src.as_ptr(), 4, 4, warped.as_mut_ptr(), 5, 5, coeffs.as_ptr(), 7, 0, 0, 0),
                ERR_INVALID_ARG
            );
        }
    }
}
