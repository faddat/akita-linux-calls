// SPDX-License-Identifier: GPL-2.0-only
//! Local QR recognition for Apple hosts without a functioning Vision detector.
use std::{
    ffi::{CString, c_char},
    panic::catch_unwind,
    ptr,
};

fn scan(pixels: &[u8], width: usize, height: usize) -> Option<CString> {
    let mut image =
        rqrr::PreparedImage::prepare_from_greyscale(width, height, |x, y| pixels[y * width + x]);
    let grids = image.detect_grids();
    let [grid] = grids.as_slice() else {
        return None;
    };
    let (_, text) = grid.decode().ok()?;
    if !(1..=256).contains(&text.len()) || !text.bytes().all(|b| b.is_ascii_graphic()) {
        return None;
    }
    // The UI still validates the mode, address and peer before filling the field.
    CString::new(text).ok()
}

/// Decode one QR code without touching the network or conversation state.
/// The caller owns the result until passed to mm_free. Null means no single code.
///
/// # Safety
/// A non-null pixels pointer must refer to count readable bytes of tightly packed
/// grayscale data, held immutable for the duration of this call.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mm_qr_decode(
    pixels: *const u8,
    count: u32,
    width: u32,
    height: u32,
) -> *mut c_char {
    if pixels.is_null()
        || !(64..=2048).contains(&width)
        || !(64..=2048).contains(&height)
        || width * height != count
    {
        return ptr::null_mut();
    }
    // SAFETY: count is bounded above and the caller provides the immutable slice.
    let data = unsafe { std::slice::from_raw_parts(pixels, count as usize) };
    catch_unwind(|| scan(data, width as usize, height as usize))
        .ok()
        .flatten()
        .map_or(ptr::null_mut(), CString::into_raw)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reject_bad_dimensions_null_pointer_and_blank_image() {
        let blank = [255u8; 4096];
        // SAFETY: each non-null buffer holds at least count bytes.
        unsafe {
            assert!(mm_qr_decode(ptr::null(), 4096, 64, 64).is_null());
            for (count, w, h) in [
                (4096, 64, 64),
                (4095, 64, 64),
                (0, 0, 0),
                (4096, 32, 128),
                (4096, 2049, 64),
                (4096, u32::MAX, u32::MAX),
            ] {
                assert!(mm_qr_decode(blank.as_ptr(), count, w, h).is_null());
            }
        }
    }
}
