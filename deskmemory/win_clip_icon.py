"""Read one clipboard owner's embedded Windows icon without launching its program."""

import ctypes
import io
import ntpath
import struct
from contextlib import ExitStack

import psutil
from PIL import Image, ImageChops


def icon_png(pid: int, app: str) -> bytes:
    """Only use a local executable whose process still matches the captured name."""
    if not isinstance(pid, int) or pid <= 0 or not app:
        return b""
    try:
        process = psutil.Process(pid)
        if process.name().casefold() != app.casefold():
            return b""
        path = process.exe()
        drive, tail = ntpath.splitdrive(path)
        if (len(drive) != 2 or drive[1] != ":" or not tail.startswith("\\")
                or not path.lower().endswith(".exe") or ntpath.basename(path).casefold() != app.casefold()
                or ctypes.WinDLL("kernel32").GetDriveTypeW(drive + "\\") != 3):  # DRIVE_FIXED
            return b""
        return _extract(path)
    except Exception:
        # The owner can exit, deny access, or have no readable icon.
        return b""


def _extract(path: str) -> bytes:
    user, gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    ptr = ctypes.c_void_p
    gdi.CreateCompatibleDC.restype = gdi.CreateDIBSection.restype = gdi.SelectObject.restype = ptr
    size = 32
    with ExitStack() as cleanup:
        icon = ptr()
        if ctypes.WinDLL("shell32").ExtractIconExW(path, 0, ctypes.byref(icon), None, 1) != 1 or not icon:
            return b""
        cleanup.callback(user.DestroyIcon, icon)
        dc = ptr(gdi.CreateCompatibleDC(None))
        if not dc:
            return b""
        cleanup.callback(gdi.DeleteDC, dc)
        # Top-down 32-bit DIB. Restore the DC's previous bitmap before releasing ours.
        header = struct.pack("<IiiHH6I", 40, size, -size, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ptr()
        bitmap = ptr(gdi.CreateDIBSection(dc, header, 0, ctypes.byref(bits), None, 0))
        if not bitmap:
            return b""
        cleanup.callback(gdi.DeleteObject, bitmap)
        if not bits:
            return b""
        previous = ptr(gdi.SelectObject(dc, bitmap))
        if not previous:
            return b""
        cleanup.callback(gdi.SelectObject, dc, previous)

        # Rendering on both backgrounds also recovers transparency for legacy mask icons.
        def render(background):
            length = size * size * 4
            ctypes.memset(bits, background, length)
            if not user.DrawIconEx(dc, 0, 0, icon, size, size, 0, None, 3) or not gdi.GdiFlush():
                raise OSError("DrawIconEx failed")
            return Image.frombytes("RGB", (size, size), ctypes.string_at(bits, length), "raw", "BGRX")

        black, white = render(0), render(255)
    alpha = ImageChops.invert(ImageChops.subtract(white, black).convert("L"))
    image = Image.merge("RGBa", (*black.split(), alpha)).convert("RGBA")
    output = io.BytesIO()
    image.save(output, "PNG")
    return output.getvalue()
