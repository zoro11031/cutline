//! Native acceleration core for Cutline.

pub mod encode;
pub mod geometry;
pub mod graphtec;
pub mod nest;
pub mod pixscan;
pub mod raster;
pub mod sheet;
pub mod svgpath;
pub mod toolpath;
pub mod trace;
pub mod verify_scan;

use std::ptr;

pub const ABI_VERSION: u32 = 1;

/// Returns the C-ABI version implemented by this library.
#[no_mangle]
pub extern "C" fn cutline_core_abi_version() -> u32 {
    ABI_VERSION
}

/// Frees a byte buffer previously allocated by `cutline_core` as a boxed slice.
///
/// # Safety
///
/// `ptr` must be null or a pointer obtained from `Box::into_raw` on a `Box<[u8]>`
/// of exact length `len` allocated by this library. Must not be called twice for
/// the same buffer.
#[no_mangle]
pub unsafe extern "C" fn cutline_core_free_buffer(ptr: *mut u8, len: usize) {
    if ptr.is_null() {
        return;
    }
    let slice_ptr = ptr::slice_from_raw_parts_mut(ptr, len);
    // Safety: caller guarantees `ptr` and `len` came from `Box<[u8]>::into_raw`.
    unsafe {
        drop(Box::from_raw(slice_ptr));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn abi_version_is_one() {
        assert_eq!(cutline_core_abi_version(), 1);
    }

    #[test]
    fn free_buffer_handles_null_and_boxed_slice() {
        unsafe {
            cutline_core_free_buffer(ptr::null_mut(), 0);
        }

        let data: Box<[u8]> = vec![1_u8, 2, 3, 4].into_boxed_slice();
        let len = data.len();
        let raw = Box::into_raw(data) as *mut u8;
        unsafe {
            cutline_core_free_buffer(raw, len);
        }
    }
}
