//! Registration-mark pixel thresholding, connected-component scanning, and
//! shape verification for `cutline.sheet`.

use std::ptr;
use std::slice;

const MM_PER_INCH: f64 = 25.4;

const OK: i32 = 0;
const ERR_INVALID_ARG: i32 = -1;
const ERR_OVERFLOW: i32 = -2;
/// A panic was caught at the C boundary.
const ERR_INTERNAL: i32 = -4;

const CHANNELS_GRAY: u8 = 1;
const CHANNELS_RGB: u8 = 3;
const CHANNELS_RGBA: u8 = 4;

const SQUARE_MIN_FILL: f64 = 0.8;
const ELL_ARM_MIN_FILL: f64 = 0.35;
const ELL_INTERIOR_MAX_FILL: f64 = 0.25;

#[inline]
fn rgb_to_luma(r: u8, g: u8, b: u8) -> u8 {
    // Matches Pillow's ITU-R 601-2 luma conversion (`Image.convert("L")`).
    (((r as u32) * 19595 + (g as u32) * 38470 + (b as u32) * 7471 + 32768) >> 16) as u8
}

#[inline]
fn pixel_luma(pixels: &[u8], pixel_index: usize, channels: u8) -> u8 {
    match channels {
        CHANNELS_GRAY => pixels[pixel_index],
        CHANNELS_RGB => {
            let base = pixel_index * 3;
            rgb_to_luma(pixels[base], pixels[base + 1], pixels[base + 2])
        }
        CHANNELS_RGBA => {
            let base = pixel_index * 4;
            rgb_to_luma(pixels[base], pixels[base + 1], pixels[base + 2])
        }
        _ => 255,
    }
}

/// Round to the nearest integer with ties to even, matching Python's `round()`.
#[inline]
fn round_ties_even(v: f64) -> i64 {
    let f = v.floor();
    let frac = v - f;
    let fi = f as i64;
    if frac < 0.5 {
        fi
    } else if frac > 0.5 {
        fi + 1
    } else if fi.rem_euclid(2) == 0 {
        fi
    } else {
        fi + 1
    }
}

fn validate_image_buffer(
    pixels_len: usize,
    img_w: u32,
    img_h: u32,
    channels: u8,
) -> Result<usize, i32> {
    if !matches!(channels, CHANNELS_GRAY | CHANNELS_RGB | CHANNELS_RGBA) {
        return Err(ERR_INVALID_ARG);
    }
    let pixel_count = (img_w as usize)
        .checked_mul(img_h as usize)
        .ok_or(ERR_OVERFLOW)?;
    let expected_bytes = pixel_count
        .checked_mul(channels as usize)
        .ok_or(ERR_OVERFLOW)?;
    if pixels_len != expected_bytes {
        return Err(ERR_INVALID_ARG);
    }
    Ok(expected_bytes)
}

/// Scan an axis-aligned pixel sub-window for 8-connected dark ink components
/// and return bounding rectangles `[x_mm, y_mm, w_mm, h_mm]`.
#[allow(clippy::too_many_arguments)]
pub fn scan_ink_blobs(
    pixels: &[u8],
    img_w: u32,
    img_h: u32,
    channels: u8,
    sub_left: u32,
    sub_top: u32,
    sub_right: u32,
    sub_bottom: u32,
    origin_x: u32,
    origin_y: u32,
    dpi: i32,
    threshold: i32,
) -> Result<Vec<[f64; 4]>, i32> {
    if dpi <= 0 {
        return Err(ERR_INVALID_ARG);
    }
    validate_image_buffer(pixels.len(), img_w, img_h, channels)?;
    if sub_left > sub_right
        || sub_right > img_w
        || sub_top > sub_bottom
        || sub_bottom > img_h
    {
        return Err(ERR_INVALID_ARG);
    }
    if sub_left == sub_right || sub_top == sub_bottom {
        return Ok(Vec::new());
    }

    let win_w = (sub_right - sub_left) as usize;
    let win_h = (sub_bottom - sub_top) as usize;
    let n_pixels = win_w.checked_mul(win_h).ok_or(ERR_OVERFLOW)?;

    // 0 = background, 1 = unvisited ink, 2 = visited ink.
    let mut state = vec![0_u8; n_pixels];
    let mut any_ink = false;
    let stride = img_w as usize;
    for wy in 0..win_h {
        let iy = (sub_top as usize) + wy;
        let img_row = iy * stride + (sub_left as usize);
        let win_row = wy * win_w;
        for wx in 0..win_w {
            let luma = pixel_luma(pixels, img_row + wx, channels);
            if (luma as i32) < threshold {
                state[win_row + wx] = 1;
                any_ink = true;
            }
        }
    }
    if !any_ink {
        return Ok(Vec::new());
    }

    let px = (dpi as f64) / MM_PER_INCH;
    let win_w_u32 = win_w as u32;
    let win_h_u32 = win_h as u32;
    let mut stack: Vec<(u32, u32)> = Vec::new();
    let mut blobs: Vec<[f64; 4]> = Vec::new();

    for start in 0..n_pixels {
        if state[start] != 1 {
            continue;
        }
        state[start] = 2;
        let sx = (start % win_w) as u32;
        let sy = (start / win_w) as u32;
        stack.push((sx, sy));

        let mut x0 = sx;
        let mut x1 = sx;
        let mut y0 = sy;
        let mut y1 = sy;

        while let Some((x, y)) = stack.pop() {
            if x < x0 {
                x0 = x;
            }
            if x > x1 {
                x1 = x;
            }
            if y < y0 {
                y0 = y;
            }
            if y > y1 {
                y1 = y;
            }
            // 8-connected: a 1 px diagonal join is still one mark.
            let ny_start = y.saturating_sub(1);
            let ny_end = (y + 1).min(win_h_u32 - 1);
            let nx_start = x.saturating_sub(1);
            let nx_end = (x + 1).min(win_w_u32 - 1);
            for ny in ny_start..=ny_end {
                let row_off = (ny as usize) * win_w;
                for nx in nx_start..=nx_end {
                    let j = row_off + (nx as usize);
                    if state[j] == 1 {
                        state[j] = 2;
                        stack.push((nx, ny));
                    }
                }
            }
        }

        let x_mm = ((origin_x as u64 + x0 as u64) as f64) / px;
        let y_mm = ((origin_y as u64 + y0 as u64) as f64) / px;
        let w_mm = ((x1 - x0 + 1) as f64) / px;
        let h_mm = ((y1 - y0 + 1) as f64) / px;
        blobs.push([x_mm, y_mm, w_mm, h_mm]);
    }

    Ok(blobs)
}

#[allow(clippy::too_many_arguments)]
fn region_filled_ratio(
    pixels: &[u8],
    buf_w: i32,
    buf_h: i32,
    channels: u8,
    base_x: i32,
    base_y: i32,
    rx0: i32,
    ry0: i32,
    rx1: i32,
    ry1: i32,
    threshold: i32,
) -> f64 {
    if rx1 <= rx0 || ry1 <= ry0 {
        return 0.0;
    }
    let rw = (rx1 as i64) - (rx0 as i64);
    let rh = (ry1 as i64) - (ry0 as i64);
    let total = rw * rh;
    if total <= 0 {
        return 0.0;
    }

    let px_start = (base_x as i64) + (rx0 as i64);
    let px_end = (base_x as i64) + (rx1 as i64);
    let py_start = (base_y as i64) + (ry0 as i64);
    let py_end = (base_y as i64) + (ry1 as i64);

    let bw = buf_w as i64;
    let bh = buf_h as i64;
    let stride = buf_w as usize;
    let oob_dark = 0 < threshold;

    let mut dark: i64 = 0;

    let in_x0 = px_start.max(0).min(bw);
    let in_x1 = px_end.max(0).min(bw);
    let in_y0 = py_start.max(0).min(bh);
    let in_y1 = py_end.max(0).min(bh);
    let in_w = (in_x1 - in_x0).max(0);
    let in_h = (in_y1 - in_y0).max(0);

    if oob_dark {
        dark += total - (in_w * in_h);
    }

    if in_w > 0 && in_h > 0 {
        for py in in_y0..in_y1 {
            let row_base = (py as usize) * stride;
            for px in in_x0..in_x1 {
                let luma = pixel_luma(pixels, row_base + (px as usize), channels);
                if (luma as i32) < threshold {
                    dark += 1;
                }
            }
        }
    }

    (dark as f64) / (total as f64)
}

/// Check whether a candidate bounding box matches a filled square or oriented L
/// registration mark.
#[allow(clippy::too_many_arguments)]
pub fn mark_ink_matches(
    pixels: &[u8],
    buf_w: u32,
    buf_h: u32,
    channels: u8,
    box_x0: i32,
    box_y0: i32,
    box_x1: i32,
    box_y1: i32,
    dpi: i32,
    threshold: i32,
    is_ell: bool,
    ell_dx: i32,
    ell_dy: i32,
    ell_thickness_mm: f64,
) -> Result<bool, i32> {
    if dpi <= 0 {
        return Err(ERR_INVALID_ARG);
    }
    validate_image_buffer(pixels.len(), buf_w, buf_h, channels)?;
    if box_x1 < box_x0 || box_y1 < box_y0 {
        return Err(ERR_INVALID_ARG);
    }
    if buf_w > i32::MAX as u32 || buf_h > i32::MAX as u32 {
        return Err(ERR_OVERFLOW);
    }

    // A box from i32::MIN to i32::MAX does not fit in an i32 width.
    let width = box_x1.checked_sub(box_x0).ok_or(ERR_OVERFLOW)?;
    let height = box_y1.checked_sub(box_y0).ok_or(ERR_OVERFLOW)?;
    let bw = buf_w as i32;
    let bh = buf_h as i32;

    if !is_ell {
        let fill = region_filled_ratio(
            pixels, bw, bh, channels, box_x0, box_y0, 0, 0, width, height, threshold,
        );
        return Ok(fill >= SQUARE_MIN_FILL);
    }

    if !ell_thickness_mm.is_finite() || ell_thickness_mm < 0.0 {
        return Err(ERR_INVALID_ARG);
    }
    let pixels_per_mm = (dpi as f64) / MM_PER_INCH;
    let scaled = ell_thickness_mm * pixels_per_mm;
    if !scaled.is_finite() || scaled > (i32::MAX as f64 - 2.0) {
        return Err(ERR_OVERFLOW);
    }
    let band_i64 = (round_ties_even(scaled) + 2).max(1);
    let band = i32::try_from(band_i64).map_err(|_| ERR_OVERFLOW)?;

    // width, height and band are all >= 0 here, so `width - band` cannot overflow.
    let x = if ell_dx > 0 { 0 } else { width - band };
    let y = if ell_dy > 0 { 0 } else { height - band };
    let x_end = x.checked_add(band).ok_or(ERR_OVERFLOW)?;
    let y_end = y.checked_add(band).ok_or(ERR_OVERFLOW)?;
    let (inner_x0, inner_x1) = if ell_dx > 0 {
        (band, width)
    } else {
        (0, width - band)
    };
    let (inner_y0, inner_y1) = if ell_dy > 0 {
        (band, height)
    } else {
        (0, height - band)
    };
    if inner_x1 <= inner_x0 || inner_y1 <= inner_y0 {
        return Ok(false);
    }

    let horiz = region_filled_ratio(
        pixels,
        bw,
        bh,
        channels,
        box_x0,
        box_y0,
        0,
        y,
        width,
        y_end,
        threshold,
    );
    if horiz < ELL_ARM_MIN_FILL {
        return Ok(false);
    }

    let vert = region_filled_ratio(
        pixels,
        bw,
        bh,
        channels,
        box_x0,
        box_y0,
        x,
        0,
        x_end,
        height,
        threshold,
    );
    if vert < ELL_ARM_MIN_FILL {
        return Ok(false);
    }

    let inner = region_filled_ratio(
        pixels,
        bw,
        bh,
        channels,
        box_x0,
        box_y0,
        inner_x0,
        inner_y0,
        inner_x1,
        inner_y1,
        threshold,
    );
    Ok(inner <= ELL_INTERIOR_MAX_FILL)
}

fn serialize_blobs(blobs: &[[f64; 4]]) -> Result<Box<[u8]>, i32> {
    let byte_len = blobs.len().checked_mul(32).ok_or(ERR_OVERFLOW)?;
    let mut out = Vec::with_capacity(byte_len);
    for rect in blobs {
        for val in rect {
            out.extend_from_slice(&val.to_le_bytes());
        }
    }
    Ok(out.into_boxed_slice())
}

/// C-ABI entry point for `cutline.sheet.ink_blobs`.
///
/// Writes packed little-endian `f64` quads `(x, y, w, h)` in mm to `out_ptr` /
/// `out_len`, which must be freed with `cutline_core_free_buffer`.
///
/// # Safety
///
/// `out_ptr` and `out_len` must be valid writable pointers. If `pixels_len > 0`,
/// `pixels_ptr` must point to at least `pixels_len` readable bytes.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn cutline_sheet_ink_blobs(
    pixels_ptr: *const u8,
    pixels_len: usize,
    img_w: u32,
    img_h: u32,
    channels: u8,
    sub_left: u32,
    sub_top: u32,
    sub_right: u32,
    sub_bottom: u32,
    origin_x: u32,
    origin_y: u32,
    dpi: i32,
    threshold: i32,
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

        let result = (|| {
            let pixels = if pixels_len == 0 {
                &[]
            } else {
                if pixels_ptr.is_null() {
                    return Err(ERR_INVALID_ARG);
                }
                // Safety: caller guarantees `pixels_ptr` is readable for `pixels_len` bytes.
                unsafe { slice::from_raw_parts(pixels_ptr, pixels_len) }
            };
            let blobs = scan_ink_blobs(
                pixels,
                img_w,
                img_h,
                channels,
                sub_left,
                sub_top,
                sub_right,
                sub_bottom,
                origin_x,
                origin_y,
                dpi,
                threshold,
            )?;
            if blobs.is_empty() {
                return Ok(None);
            }
            let boxed = serialize_blobs(&blobs)?;
            Ok(Some(boxed))
        })();

        match result {
            Ok(None) => OK,
            Ok(Some(boxed)) => {
                let len = boxed.len();
                let raw = Box::into_raw(boxed) as *mut u8;
                unsafe {
                    *out_ptr = raw;
                    *out_len = len;
                }
                OK
            }
            Err(code) => code,
        }
    })
}

/// C-ABI entry point for `cutline.sheet.mark_ink_matches`.
///
/// Returns `1` if the mark matches, `0` if not, or `< 0` on invalid input.
///
/// # Safety
///
/// If `pixels_len > 0`, `pixels_ptr` must point to at least `pixels_len`
/// readable bytes.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn cutline_sheet_mark_ink_matches(
    pixels_ptr: *const u8,
    pixels_len: usize,
    buf_w: u32,
    buf_h: u32,
    channels: u8,
    box_x0: i32,
    box_y0: i32,
    box_x1: i32,
    box_y1: i32,
    dpi: i32,
    threshold: i32,
    is_ell: u8,
    ell_dx: i32,
    ell_dy: i32,
    ell_thickness_mm: f64,
) -> i32 {
    crate::ffi_guard(ERR_INTERNAL, || {
        let result = (|| {
            let pixels = if pixels_len == 0 {
                &[]
            } else {
                if pixels_ptr.is_null() {
                    return Err(ERR_INVALID_ARG);
                }
                // Safety: caller guarantees `pixels_ptr` is readable for `pixels_len` bytes.
                unsafe { slice::from_raw_parts(pixels_ptr, pixels_len) }
            };
            mark_ink_matches(
                pixels,
                buf_w,
                buf_h,
                channels,
                box_x0,
                box_y0,
                box_x1,
                box_y1,
                dpi,
                threshold,
                is_ell != 0,
                ell_dx,
                ell_dy,
                ell_thickness_mm,
            )
        })();

        match result {
            Ok(true) => 1,
            Ok(false) => 0,
            Err(code) => code,
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cutline_core_free_buffer;

    fn fill_rect_gray(buf: &mut [u8], w: u32, x0: u32, y0: u32, x1: u32, y1: u32, val: u8) {
        for y in y0..y1 {
            for x in x0..x1 {
                buf[(y * w + x) as usize] = val;
            }
        }
    }

    #[test]
    fn scan_ink_blobs_separates_components_and_joins_diagonals() {
        let w = 100_u32;
        let h = 100_u32;
        let mut gray = vec![255_u8; (w * h) as usize];
        // Component 1: filled 10x10 block at (10, 10)..(20, 20).
        fill_rect_gray(&mut gray, w, 10, 10, 20, 20, 0);
        // Component 2: two 4x4 blocks joined only at one diagonal corner.
        fill_rect_gray(&mut gray, w, 40, 40, 44, 44, 60);
        fill_rect_gray(&mut gray, w, 44, 44, 48, 48, 60);

        let blobs = scan_ink_blobs(&gray, w, h, 1, 0, 0, w, h, 0, 0, 200, 128).unwrap();
        assert_eq!(blobs.len(), 2);

        let px = 200.0 / MM_PER_INCH;
        assert!((blobs[0][0] - 10.0 / px).abs() < 1e-12);
        assert!((blobs[0][1] - 10.0 / px).abs() < 1e-12);
        assert!((blobs[0][2] - 10.0 / px).abs() < 1e-12);
        assert!((blobs[0][3] - 10.0 / px).abs() < 1e-12);

        assert!((blobs[1][0] - 40.0 / px).abs() < 1e-12);
        assert!((blobs[1][1] - 40.0 / px).abs() < 1e-12);
        assert!((blobs[1][2] - 8.0 / px).abs() < 1e-12);
        assert!((blobs[1][3] - 8.0 / px).abs() < 1e-12);
    }

    #[test]
    fn scan_ink_blobs_handles_rgba_luma_and_subwindow_origin() {
        let w = 40_u32;
        let h = 40_u32;
        let mut rgba = vec![255_u8; (w * h * 4) as usize];
        // Place dark blue-ish ink inside sub-window (10, 12)..(30, 32).
        for y in 15..25 {
            for x in 14..22 {
                let base = ((y * w + x) * 4) as usize;
                rgba[base] = 20;
                rgba[base + 1] = 30;
                rgba[base + 2] = 40;
                rgba[base + 3] = 0; // alpha ignored, matching PIL RGBA -> L
            }
        }
        let blobs =
            scan_ink_blobs(&rgba, w, h, 4, 10, 12, 30, 32, 100, 200, 200, 128).unwrap();
        assert_eq!(blobs.len(), 1);
        let px = 200.0 / MM_PER_INCH;
        assert!((blobs[0][0] - (100.0 + 4.0) / px).abs() < 1e-12);
        assert!((blobs[0][1] - (200.0 + 3.0) / px).abs() < 1e-12);
        assert!((blobs[0][2] - 8.0 / px).abs() < 1e-12);
        assert!((blobs[0][3] - 10.0 / px).abs() < 1e-12);
    }

    #[test]
    fn mark_ink_matches_distinguishes_square_and_oriented_ell() {
        let size = 64_u32;
        let mut square = vec![255_u8; (size * size) as usize];
        fill_rect_gray(&mut square, size, 0, 0, size, size, 0);
        assert!(mark_ink_matches(&square, size, size, 1, 0, 0, 64, 64, 200, 128, false, 0, 0, 0.0).unwrap());
        // A filled square must fail the oriented L interior check.
        assert!(!mark_ink_matches(&square, size, size, 1, 0, 0, 64, 64, 200, 128, true, 1, 1, 1.0).unwrap());

        // Top-right L: dx = -1, dy = 1 (right arm + top arm).
        let mut tr_ell = vec![255_u8; (size * size) as usize];
        fill_rect_gray(&mut tr_ell, size, 0, 0, size, 8, 0);
        fill_rect_gray(&mut tr_ell, size, size - 8, 0, size, size, 0);
        assert!(mark_ink_matches(&tr_ell, size, size, 1, 0, 0, 64, 64, 200, 128, true, -1, 1, 1.0).unwrap());
        // Wrong orientation (dx = 1) must fail.
        assert!(!mark_ink_matches(&tr_ell, size, size, 1, 0, 0, 64, 64, 200, 128, true, 1, 1, 1.0).unwrap());
    }

    #[test]
    fn round_ties_even_matches_python_round() {
        assert_eq!(round_ties_even(0.5), 0);
        assert_eq!(round_ties_even(1.5), 2);
        assert_eq!(round_ties_even(2.5), 2);
        assert_eq!(round_ties_even(-0.5), 0);
        assert_eq!(round_ties_even(-1.5), -2);
    }

    #[test]
    fn ffi_roundtrip_free_and_invalid_arg_guards() {
        let mut gray = vec![255_u8; 20 * 20];
        fill_rect_gray(&mut gray, 20, 2, 3, 12, 13, 10);

        let mut out_ptr: *mut u8 = ptr::null_mut();
        let mut out_len: usize = 0;
        let rc = unsafe {
            cutline_sheet_ink_blobs(
                gray.as_ptr(),
                gray.len(),
                20,
                20,
                1,
                0,
                0,
                20,
                20,
                0,
                0,
                200,
                128,
                &mut out_ptr,
                &mut out_len,
            )
        };
        assert_eq!(rc, OK);
        assert!(!out_ptr.is_null());
        assert_eq!(out_len, 32);
        unsafe {
            cutline_core_free_buffer(out_ptr, out_len);
        }

        // Empty window produces null/0.
        gray.fill(255);
        let rc_empty = unsafe {
            cutline_sheet_ink_blobs(
                gray.as_ptr(),
                gray.len(),
                20,
                20,
                1,
                0,
                0,
                20,
                20,
                0,
                0,
                200,
                128,
                &mut out_ptr,
                &mut out_len,
            )
        };
        assert_eq!(rc_empty, OK);
        assert!(out_ptr.is_null());
        assert_eq!(out_len, 0);

        // Invalid arguments rejected cleanly.
        let rc_bad = unsafe {
            cutline_sheet_ink_blobs(
                ptr::null(),
                10,
                20,
                20,
                1,
                0,
                0,
                20,
                20,
                0,
                0,
                200,
                128,
                &mut out_ptr,
                &mut out_len,
            )
        };
        assert_eq!(rc_bad, ERR_INVALID_ARG);

        let rc_bad_match = unsafe {
            cutline_sheet_mark_ink_matches(
                gray.as_ptr(),
                gray.len(),
                20,
                20,
                2, // invalid channels
                0,
                0,
                20,
                20,
                200,
                128,
                0,
                0,
                0,
                0.0,
            )
        };
        assert_eq!(rc_bad_match, ERR_INVALID_ARG);
    }
}

#[cfg(test)]
mod hostile_tests {
    use super::*;
    use std::ptr;

    #[test]
    fn extreme_boxes_and_thickness_return_errors() {
        let gray = vec![0_u8; 8 * 8];
        unsafe {
            let call = |x0: i32, x1: i32, ell: u8, thickness: f64, channels: u8, dpi: i32| {
                cutline_sheet_mark_ink_matches(
                    gray.as_ptr(), gray.len(), 8, 8, channels, x0, 0, x1, 8, dpi, 128, ell, 1, 1, thickness,
                )
            };
            // i32::MAX - i32::MIN does not fit in an i32 width.
            assert_eq!(call(i32::MIN, i32::MAX, 0, 0.0, 1, 200), ERR_OVERFLOW);
            assert_eq!(call(i32::MIN, i32::MAX, 1, 1.0, 1, 200), ERR_OVERFLOW);
            assert_eq!(call(0, 8, 1, 1e300, 1, 200), ERR_OVERFLOW);
            assert_eq!(call(0, 8, 1, f64::NAN, 1, 200), ERR_INVALID_ARG);
            assert_eq!(call(0, 8, 0, 0.0, 2, 200), ERR_INVALID_ARG);
            assert_eq!(call(0, 8, 0, 0.0, 1, 0), ERR_INVALID_ARG);
            assert_eq!(call(i32::MIN, i32::MIN + 8, 0, 0.0, 1, 200), 1);
            assert_eq!(call(0, i32::MAX, 1, 0.5, 1, i32::MAX), 0);
            assert_eq!(
                cutline_sheet_mark_ink_matches(ptr::null(), 64, 8, 8, 1, 0, 0, 8, 8, 200, 128, 0, 0, 0, 0.0),
                ERR_INVALID_ARG
            );
        }
    }

    #[test]
    fn ink_blobs_reject_bad_windows_and_nulls() {
        let gray = vec![0_u8; 8 * 8];
        let mut out: *mut u8 = ptr::null_mut();
        let mut len = 0usize;
        unsafe {
            assert_eq!(
                cutline_sheet_ink_blobs(gray.as_ptr(), 64, 8, 8, 1, 0, 0, 9, 8, 0, 0, 200, 128, &mut out, &mut len),
                ERR_INVALID_ARG
            );
            assert_eq!(
                cutline_sheet_ink_blobs(gray.as_ptr(), 64, u32::MAX, u32::MAX, 4, 0, 0, 8, 8, 0, 0, 200, 128, &mut out, &mut len),
                ERR_OVERFLOW
            );
            assert_eq!(
                cutline_sheet_ink_blobs(gray.as_ptr(), 64, 8, 8, 1, 0, 0, 8, 8, 0, 0, 200, 128, ptr::null_mut(), &mut len),
                ERR_INVALID_ARG
            );
            assert!(out.is_null());
            assert_eq!(
                cutline_sheet_ink_blobs(gray.as_ptr(), 64, 8, 8, 1, 0, 0, 8, 8, u32::MAX, u32::MAX, 200, i32::MAX, &mut out, &mut len),
                OK
            );
            crate::cutline_core_free_buffer(out, len);
        }
    }
}
