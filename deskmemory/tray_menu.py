"""Antialiased glyphs for the native Windows tray menu."""
from __future__ import annotations

import ctypes
import struct
import sys

from PIL import Image, ImageDraw


def glyph(label: str, size: int = 16) -> Image.Image | None:
    # Draw on a 160-unit grid so curves and round caps survive at small DPI sizes.
    im = Image.new("RGBA", (160, 160))
    d = ImageDraw.Draw(im)
    ink = "#41405a"

    def stroke(points, color, width):
        d.line(points, color, width, joint="curve")
        r = width // 2
        for x, y in points:
            d.ellipse((x-r, y-r, x+r, y+r), color)

    label = label.removesuffix(" BETA")
    if label in ("Open DeskMemory", "打开 DeskMemory", "開啟 DeskMemory"):
        d.rounded_rectangle((10, 20, 149, 139), 24, "#faf8ff", ink, 13)
        d.rounded_rectangle((23, 33, 136, 58), 10, "#a08be7")
        d.rectangle((23, 45, 136, 58), "#a08be7")
        d.rectangle((22, 59, 137, 69), ink)
        d.ellipse((33, 40, 44, 51), "white")
        d.ellipse((53, 40, 64, 51), "white")
        d.rounded_rectangle((34, 81, 59, 114), 5, "#ac97ed")
        stroke([(76, 86), (119, 86)], ink, 10)
        stroke([(76, 108), (102, 108)], ink, 10)
    elif label in ("iPhone Transfer", "iPhone 快传", "iPhone 快傳"):
        d.rounded_rectangle((33, 8, 127, 152), 22, "#e3dafb", ink, 12)
        stroke([(80, 99), (80, 48)], ink, 13)
        stroke([(57, 66), (80, 43), (103, 66)], ink, 13)
        stroke([(65, 126), (95, 126)], ink, 10)
    elif label in ("Clipboard", "剪贴板", "剪貼簿"):
        d.rounded_rectangle((22,25,138,150),18,"#e3dafb",ink,12)
        d.rounded_rectangle((48,8,112,47),12,"#a889ed",ink,10)
        stroke([(49,78),(111,78)],ink,10)
        stroke([(49,107),(90,107)],ink,10)
    elif label in ("Take a screenshot", "截图", "截圖"):
        for x,dx in [(16,34),(144,-34)]:
            for y,dy in [(22,30),(138,-30)]:
                stroke([(x+dx,y),(x,y),(x,y+dy)],ink,14)
        d.ellipse((46,46,114,114),"#8fe0ce",ink,12)
    elif label in ("Quick Search", "快速搜索", "快速搜尋"):
        stroke([(103, 103), (139, 139)], ink, 21)
        d.ellipse((10, 10, 121, 121), "#b6e1ff", ink, 16)
        d.arc((38, 38, 93, 93), 185, 255, "white", 10)
    elif label in ("Pause recording", "暂停录制", "暫停錄製"):
        for x in (30, 91):
            d.rounded_rectangle((x, 22, x+38, 137), 14, "#ffca70", "#964f1e", 12)
    elif label in ("Resume recording", "继续录制", "繼續錄製"):
        points = [(42, 30), (42, 130), (131, 80)]
        d.polygon(points, "#69d8af")
        stroke(points + points[:1], "#216356", 15)
    elif label in ("Safe mode", "安全模式"):
        # Two quadratic arcs meet at the tip of the shield.
        side = [(139 - round(59*t*t), round(37 + 148*t - 42*t*t))
                for t in (i / 30 for i in range(31))]
        points = [(80, 16), *side, *((160-x, y) for x, y in reversed(side)), (80, 16)]
        d.polygon(points, "#94e4ce")
        stroke(points, "#205c54", 14)
        d.ellipse((63, 53, 97, 87), "#205c54")
        stroke([(80, 78), (80, 97)], "#205c54", 15)
    elif label in ("Quit DeskMemory", "退出 DeskMemory", "結束 DeskMemory"):
        red = "#bf4355"
        d.arc((16, 21, 144, 149), 305, 235, red, 17)
        for x in (48, 112):
            d.ellipse((x-8, 31, x+8, 47), red)
        stroke([(80, 17), (80, 77)], red, 17)
    else:
        return None
    return im.resize((size, size), Image.Resampling.LANCZOS)


def _premultiplied_bgra(image):
    # Win32 blends a 32-bit menu bitmap with premultiplied alpha.
    r, g, b, a = image.convert("RGBa").split()
    return Image.merge("RGBA", (b, g, r, a)).tobytes()


def _bitmap(image):
    """Top-down 32-bit DIB. The caller owns the handle until menu teardown."""
    gdi = ctypes.WinDLL("gdi32")
    create = gdi.CreateDIBSection
    ptr = ctypes.c_void_p
    create.restype = ptr
    create.argtypes = [ptr, ptr, ctypes.c_uint, ctypes.POINTER(ptr), ptr, ctypes.c_ulong]
    bits = ptr()
    pixels = _premultiplied_bgra(image)
    header = struct.pack("<IiiHH6I", 40, image.width, -image.height, 1, 32, 0, len(pixels), 0, 0, 0, 0)
    handle = create(None, header, 0, ctypes.byref(bits), None, 0)
    if handle:
        ctypes.memmove(bits, pixels, len(pixels))
    return handle


def icon_class(base):
    """Preserve native shortcuts, check marks and callbacks. Other backends stay native."""
    if sys.platform == "darwin" and hasattr(base, "_assert_image"):
        return mac_icon_class(base)
    if sys.platform != "win32" or not hasattr(base, "_create_menu_item"):
        return base

    class MenuIcon(base):
        def __init__(self, *args, **kwargs):
            self._glyphs = {}
            super().__init__(*args, **kwargs)

        def _create_menu_item(self, descriptor, callbacks):
            item = super()._create_menu_item(descriptor, callbacks)
            if not getattr(item, "dwTypeData", None) or not hasattr(item, "hbmpItem"):
                return item
            try:
                label = item.dwTypeData
                if label not in self._glyphs:
                    size = max(16, ctypes.windll.user32.GetSystemMetrics(49))  # SM_CXSMICON
                    image = glyph(label, size)
                    if image is not None:
                        self._glyphs[label] = _bitmap(image)
                if self._glyphs.get(label):
                    item.hbmpItem = self._glyphs[label]
                    item.fMask |= 0x80  # MIIM_BITMAP
            except (AttributeError, OSError, TypeError, ValueError, ctypes.ArgumentError):
                pass  # A text-only menu is still usable on an unsupported backend.
            return item

        def run(self, *args, **kwargs):
            try:
                return super().run(*args, **kwargs)
            finally:
                for handle in self._glyphs.values():
                    if handle:
                        ctypes.windll.gdi32.DeleteObject(ctypes.c_void_p(handle))
                self._glyphs.clear()

    return MenuIcon


def mac_icon_class(base):
    """12-13: pystray on the Mac shrinks the icon to the menu bar's height in POINTS (22) as
    PIXELS, so on a Retina screen the 22 px picture is stretched to 44: blurry next to other
    apps. Here the 44 px picture is kept and only told to be 22 points tall: every real
    pixel is drawn as is."""
    class MacIcon(base):
        def _assert_image(self):
            if getattr(self, "_icon_image", None) is not None:
                return
            import io
            import AppKit
            import Foundation
            points = float(self._status_bar.thickness())
            b = io.BytesIO()
            self._icon.save(b, "png")
            image = AppKit.NSImage.alloc().initWithData_(Foundation.NSData(b.getvalue()))
            image.setSize_((points, points))
            self._icon_image = image
            self._status_item.button().setImage_(image)
    return MacIcon
