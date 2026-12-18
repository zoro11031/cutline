//! Shape-record scan of a .studio3 document section.
//!
//! Mirrors `studio3_paths._shape_outline` and `_image_key` up to the parts that need Python text
//! rules (the name's `isprintable` check and the style colors), which the caller still applies.

use std::slice;

pub const STATUS_OK: i32 = 0;
pub const STATUS_NULL_PTR: i32 = 1;
pub const STATUS_INVALID_INPUT: i32 = 2;
pub const STATUS_INTERNAL: i32 = 3;

/// u64 words written per record.
pub const FIELDS: usize = 9;
const TRANSFORM: u64 = 65;
const IMAGE_MARKER: &[u8; 8] = b"rounded\x05";
/// Longest shape name read; the samples' longest is 12. A longer one is not a record.
pub const MAX_NAME_BYTES: u64 = 4096;

/// The first image marker at or after a position, for positions that only increase.
/// Each byte is searched once, so the scan stays linear when records overlap.
struct NextMarker {
    from: u64,
    found: Option<u64>,
}

impl NextMarker {
    fn at(&mut self, data: &[u8], start: u64, limit: u64) -> Option<u64> {
        let stale = match self.found {
            Some(found) => found < start,
            None => self.from == u64::MAX,
        };
        if start < self.from && self.from != u64::MAX {
            return find(data, start, limit);
        }
        if stale {
            self.found = find(data, start, limit);
        }
        self.from = start;
        self.found
    }
}

fn find(data: &[u8], start: u64, limit: u64) -> Option<u64> {
    if start >= limit {
        return None;
    }
    data[start as usize..limit as usize]
        .windows(IMAGE_MARKER.len())
        .position(|w| w == IMAGE_MARKER)
        .map(|rel| start + rel as u64)
}

fn u32_at(data: &[u8], at: u64) -> u64 {
    let at = at as usize;
    u32::from_le_bytes([data[at], data[at + 1], data[at + 2], data[at + 3]]) as u64
}

/// `_block`: (content start, end) of a `01 <u32 length>` block that fits in `limit`.
fn block(data: &[u8], offset: u64, limit: u64) -> Option<(u64, u64)> {
    if offset + 5 > limit || data[offset as usize] != 1 {
        return None;
    }
    let end = offset + 1 + u32_at(data, offset + 1);
    if offset + 5 <= end && end <= limit {
        Some((offset + 5, end))
    } else {
        None
    }
}

/// The image table key position and length of the record at `marker`, or (0, 0).
fn image_key(data: &[u8], marker: u64, props_end: u64, markers: &mut NextMarker, root_end: u64) -> (u64, u64) {
    let Some(found) = markers.at(data, marker, root_end) else {
        return (0, 0);
    };
    // Same as searching marker..props_end: the first marker at or after `marker` must fit in the block.
    if found + 12 > props_end {
        return (0, 0);
    }
    let size = u32_at(data, found + 8);
    let start = found + 12;
    if size == 0 || size > 1024 || start + size > props_end {
        return (0, 0);
    }
    if std::str::from_utf8(&data[start as usize..(start + size) as usize]).is_err() {
        return (0, 0);
    }
    (start, size)
}

/// Candidate record starting at `marker`: the nine words
/// [marker, props_end, outline_start, outline_end, name_start, name_size, key_start, key_size, 0].
fn record(data: &[u8], marker: u64, root_end: u64, markers: &mut NextMarker) -> Option<[u64; FIELDS]> {
    if data[marker as usize - 1] != 0 {
        return None;
    }
    let (_, props_end) = block(data, marker, root_end)?;
    let (outline_start, outline_end) = block(data, props_end + TRANSFORM, root_end)?;
    if outline_end + 9 >= root_end || data[outline_end as usize] != 1 {
        return None;
    }
    let (_, tail_end) = block(data, outline_end + 9, root_end)?;
    if tail_end + 4 > root_end {
        return None;
    }
    let size = u32_at(data, tail_end);
    let name_start = tail_end + 4;
    if name_start + size > root_end || size > MAX_NAME_BYTES {
        return None;
    }
    let (key_start, key_size) = image_key(data, marker, props_end, markers, root_end);
    Some([marker, props_end, outline_start, outline_end, name_start, size, key_start, key_size, 0])
}

pub fn scan(data: &[u8], page_end: u64, root_end: u64) -> Vec<u64> {
    let mut out = Vec::new();
    let mut from = page_end as usize;
    let stop = root_end as usize;
    let mut markers = NextMarker { from: u64::MAX, found: None };
    while from < stop {
        let Some(rel) = data[from..stop].iter().position(|&b| b == 1) else {
            break;
        };
        let marker = from + rel;
        if let Some(rec) = record(data, marker as u64, root_end, &mut markers) {
            out.extend_from_slice(&rec);
        }
        from = marker + 1;
    }
    out
}

/// Scans `data[page_end..root_end]` for shape records. On success writes a buffer of
/// `n * 9` little-endian u64 words to `out_ptr`/`out_len` (the length counts bytes) and returns 0;
/// release it with `cutline_core_free_buffer`.
///
/// # Safety
///
/// `data` must point to `len` readable bytes; `out_ptr` and `out_len` must be valid for writes.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_studio3_scan(
    data: *const u8,
    len: usize,
    page_end: u64,
    root_end: u64,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(-STATUS_INTERNAL, || unsafe {
        if data.is_null() || out_ptr.is_null() || out_len.is_null() {
            return -STATUS_NULL_PTR;
        }
        *out_ptr = std::ptr::null_mut();
        *out_len = 0;
        if page_end < 1 || page_end > root_end || root_end > len as u64 {
            return -STATUS_INVALID_INPUT;
        }
        let words = scan(slice::from_raw_parts(data, len), page_end, root_end);
        let bytes: Vec<u8> = words.iter().flat_map(|w| w.to_le_bytes()).collect();
        *out_len = bytes.len();
        *out_ptr = Box::into_raw(bytes.into_boxed_slice()) as *mut u8;
        STATUS_OK
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn document() -> Vec<u8> {
        // properties block, 65-byte transform, empty outline, a marker byte and 8 more, tail, name
        let mut d = vec![0u8; 8];
        let marker = d.len();
        d.extend([1, 4, 0, 0, 0]); // properties: 01 + u32 length 4 (covers its own length)
        d.extend(vec![0u8; 65]); // transform
        let outline = d.len();
        d.extend([1, 4, 0, 0, 0]); // outline block, empty
        d.push(1); // the byte after the outline, then 8 more before the tail
        d.extend(vec![0u8; 8]);
        d.extend([1, 4, 0, 0, 0]);
        d.extend([2, 0, 0, 0, b'a', b'b']);
        d.extend(vec![0u8; 16]);
        let _ = (marker, outline);
        d
    }

    #[test]
    fn finds_a_record_and_ignores_stray_markers() {
        let d = document();
        let got = scan(&d, 1, d.len() as u64);
        assert_eq!(got.len() % FIELDS, 0);
        assert_eq!(got[0], 8);
        assert_eq!(got[5], 2);
        assert_eq!(got[7], 0);
    }

    #[test]
    fn skips_names_past_the_limit() {
        let mut d = document();
        let at = d.len() - 22; // the name's u32 size
        d[at..at + 4].copy_from_slice(&((MAX_NAME_BYTES + 1) as u32).to_le_bytes());
        d.extend(vec![0u8; 5000]);
        assert!(scan(&d, 1, d.len() as u64).is_empty());
        d[at..at + 4].copy_from_slice(&(MAX_NAME_BYTES as u32).to_le_bytes());
        assert_eq!(scan(&d, 1, d.len() as u64).len(), FIELDS);
    }

    #[test]
    fn rejects_bad_ranges() {
        let d = document();
        let mut p = std::ptr::null_mut();
        let mut n = 0usize;
        let status = unsafe { cutline_core_studio3_scan(d.as_ptr(), d.len(), 5, d.len() as u64 + 1, &mut p, &mut n) };
        assert_eq!(status, -STATUS_INVALID_INPUT);
    }
}
