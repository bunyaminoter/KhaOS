"""Pure-stdlib Windows GDI32 primary screen capture returning resized base64 PNG."""

from __future__ import annotations

import base64
import ctypes
import struct
import zlib
from ctypes import wintypes
from typing import Any

_SRCCOPY = 0x00CC0020
_HALFTONE = 4
_BI_RGB = 0
_DIB_RGB_COLORS = 0
_SM_CXSCREEN = 0
_SM_CYSCREEN = 1


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


def encode_rgb_to_png(rgb_bytes: bytes, width: int, height: int) -> bytes:
    """Encode raw top-down 24-bit RGB bytes (width * height * 3) into a valid PNG."""
    stride = width * 3
    if len(rgb_bytes) != stride * height:
        raise ValueError(f"Expected {stride * height} RGB bytes, got {len(rgb_bytes)}")

    raw_rows = bytearray()
    for y in range(height):
        raw_rows.append(0)  # Filter type 0 (None)
        offset = y * stride
        raw_rows.extend(rgb_bytes[offset : offset + stride])

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", crc)

    ihdr = struct.pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def capture_primary_screen_png(*, max_width: int = 1280) -> dict[str, Any]:
    """Capture primary desktop monitor as base64 PNG scaled down to max_width."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    src_w = int(user32.GetSystemMetrics(_SM_CXSCREEN))
    src_h = int(user32.GetSystemMetrics(_SM_CYSCREEN))
    if src_w <= 0 or src_h <= 0:
        raise RuntimeError("Ekran çözünürlüğü okunamadı.")

    if src_w > max_width:
        dst_w = int(max_width)
        dst_h = max(1, round(src_h * (dst_w / src_w)))
    else:
        dst_w = src_w
        dst_h = src_h

    hdc_screen = user32.GetDC(None)
    if not hdc_screen:
        raise RuntimeError("Ekran bağlamı (GetDC) alınamadı.")

    hdc_mem = None
    hbm = None
    old_obj = None
    try:
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        if not hdc_mem:
            raise RuntimeError("CreateCompatibleDC başarısız.")
        hbm = gdi32.CreateCompatibleBitmap(hdc_screen, dst_w, dst_h)
        if not hbm:
            raise RuntimeError("CreateCompatibleBitmap başarısız.")
        old_obj = gdi32.SelectObject(hdc_mem, hbm)

        if dst_w != src_w or dst_h != src_h:
            gdi32.SetStretchBltMode(hdc_mem, _HALFTONE)
            gdi32.SetBrushOrgEx(hdc_mem, 0, 0, None)
            ok = gdi32.StretchBlt(
                hdc_mem, 0, 0, dst_w, dst_h,
                hdc_screen, 0, 0, src_w, src_h,
                _SRCCOPY,
            )
        else:
            ok = gdi32.BitBlt(hdc_mem, 0, 0, dst_w, dst_h, hdc_screen, 0, 0, _SRCCOPY)

        if not ok:
            err = ctypes.get_last_error()
            raise RuntimeError(f"Ekran görüntüsü kopyalanamadı (win32 error={err}).")

        row_stride = ((dst_w * 3 + 3) // 4) * 4
        buf_size = row_stride * dst_h
        pixel_buf = (ctypes.c_ubyte * buf_size)()

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = dst_w
        bmi.bmiHeader.biHeight = -dst_h  # Top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 24
        bmi.bmiHeader.biCompression = _BI_RGB
        bmi.bmiHeader.biSizeImage = buf_size

        lines = gdi32.GetDIBits(hdc_mem, hbm, 0, dst_h, pixel_buf, ctypes.byref(bmi), _DIB_RGB_COLORS)
        if lines != dst_h:
            raise RuntimeError("GetDIBits ekran piksel verisini okuyamadı.")

        raw_bgr = bytes(pixel_buf)
        rgb = bytearray(dst_w * dst_h * 3)
        for y in range(dst_h):
            src_row = raw_bgr[y * row_stride : y * row_stride + dst_w * 3]
            dst_off = y * dst_w * 3
            rgb[dst_off : dst_off + dst_w * 3 : 3] = src_row[2::3]
            rgb[dst_off + 1 : dst_off + dst_w * 3 : 3] = src_row[1::3]
            rgb[dst_off + 2 : dst_off + dst_w * 3 : 3] = src_row[0::3]

        png_bytes = encode_rgb_to_png(bytes(rgb), dst_w, dst_h)
        return {
            "mime_type": "image/png",
            "width": dst_w,
            "height": dst_h,
            "image_b64": base64.b64encode(png_bytes).decode("ascii"),
        }
    finally:
        if old_obj and hdc_mem:
            gdi32.SelectObject(hdc_mem, old_obj)
        if hbm:
            gdi32.DeleteObject(hbm)
        if hdc_mem:
            gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(None, hdc_screen)
