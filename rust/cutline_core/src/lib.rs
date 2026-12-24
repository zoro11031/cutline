//! Native acceleration core for Cutline.

pub mod dxf;
pub mod dxf_write;
pub mod editor_geom;
pub mod encode;
pub mod geometry;
pub mod graphtec;
pub mod hatch;
pub mod kerf;
pub mod nest;
pub mod nest_outline;
pub mod path_edit;
pub mod pixscan;
pub mod preview;
pub mod raster;
pub mod regmarks;
pub mod sheet;
pub mod studio3_doc;
pub mod studio3_order;
pub mod studio3_scan;
pub mod svgpath;
pub mod toolpath;
pub mod trace;
pub mod verify_scan;

use std::panic::{self, AssertUnwindSafe};
use std::ptr;

pub const ABI_VERSION: u32 = 5;

/// Runs the body of an `extern "C"` function and returns `on_panic` if it panics.
///
/// A panic that unwinds out of an `extern "C"` function aborts the process,
/// so every exported function wraps its body in this guard:
///
/// ```ignore
/// pub unsafe extern "C" fn f(...) -> i32 {
///     crate::ffi_guard(ERR_INTERNAL, || unsafe { f_impl(...) })
/// }
/// ```
///
/// This needs `panic = "unwind"`, which Cargo.toml sets for every profile.
/// It does not catch stack overflow or allocation failure, which abort; callers
/// must bound recursion depth and allocation sizes before allocating.
#[inline(always)]
pub fn ffi_guard<T, F: FnOnce() -> T>(on_panic: T, body: F) -> T {
    match panic::catch_unwind(AssertUnwindSafe(body)) {
        Ok(value) => value,
        Err(_) => on_panic,
    }
}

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
    ffi_guard((), || {
        let slice_ptr = ptr::slice_from_raw_parts_mut(ptr, len);
        // Safety: caller guarantees `ptr` and `len` came from `Box<[u8]>::into_raw`.
        unsafe {
            drop(Box::from_raw(slice_ptr));
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn abi_version_matches_constant() {
        assert_eq!(cutline_core_abi_version(), ABI_VERSION);
    }

    #[test]
    fn ffi_guard_returns_default_on_panic() {
        let got = ffi_guard(-7_i32, || -> i32 { panic!("expected test panic") });
        assert_eq!(got, -7);
        assert_eq!(ffi_guard(-7_i32, || 3), 3);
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
