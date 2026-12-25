"""Stands in for a game where there is none (GitHub's Windows): a borderless window that fills the screen and shows
a new picture for every refresh, the way games do it (Direct3D 11, flip model).

    python tools/pretend_game.py SECONDS [--free]        --free: 120 pictures a second without waiting for the screen
"""
from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageDraw, ImageFont

from deskmemory.display import make_dpi_aware
from deskmemory.dxgi import FACTORY1, PTR, TEXTURE2D, U32, _Com, _guid, _keep

FACTORY2, TARGET = "50c83a1c-e072-4c48-87b0-3630fa36a6d0", 0x20


def pictures(size: tuple[int, int], n: int = 12) -> list[bytes]:
    """Something like a game: a noisy ground that moves, and a few words."""
    w, h = size
    ground = Image.merge("RGB", [Image.effect_noise((w // 4 + 64, h // 4), 60).point(lambda v, k=k: v * k // 100) for k in (60, 90, 50)])
    found = []
    for i in range(n):
        img = ground.crop((i * 5, 0, i * 5 + w // 4, h // 4)).resize(size, Image.Resampling.BILINEAR)
        draw = ImageDraw.Draw(img)
        font = ImageFont.load_default(30)
        for k, words in enumerate(("Tower 3  gold 1250", "Mira Chen has slain Leo Park", "Health 640 / 812", "Level 9")):
            draw.rectangle((20 + 90 * k, 30 + k * (h // 5), 520 + 90 * k, 90 + k * (h // 5)), (20, 24, 30))
            draw.text((30 + 90 * k, 40 + k * (h // 5)), words, (255, 255, 255), font)
        found.append(img.convert("RGBA").tobytes("raw", "BGRA"))
    return found


def main() -> None:
    import win32api
    import win32con
    import win32gui
    make_dpi_aware()
    lasts, free = float(sys.argv[1]), "--free" in sys.argv
    w, h = win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1)
    kind = win32gui.WNDCLASS()
    kind.lpszClassName, kind.lpfnWndProc = "PretendGame", {win32con.WM_CLOSE: lambda *_: win32gui.PostQuitMessage(0)}
    kind.hInstance = win32api.GetModuleHandle(None)
    win32gui.RegisterClass(kind)
    style, x, y = win32con.WS_POPUP, 0, 0
    if "--window" in sys.argv:                  # a game that doesn't fill the screen, with a title bar
        style, x, y, w, h = win32con.WS_OVERLAPPEDWINDOW, 250, 120, 1280, 760
    lobby = "--lobby" in sys.argv               # League of Legends' client: no title bar, not the whole screen, a new page now and then
    if lobby:
        x, y, w, h = 200, 90, *map(int, sys.argv[sys.argv.index("--lobby") + 1].split("x"))
    window = win32gui.CreateWindowEx(0, "PretendGame", "Pretend client" if lobby else "Pretend game", style | win32con.WS_VISIBLE, x, y, w, h, 0, 0,
                                     kind.hInstance, None)
    win32gui.SetForegroundWindow(window)
    opened, made, context, factory = [], PTR(), PTR(), PTR()
    for driver in (1, 5):                       # the graphics card, or Windows' own drawing without one
        if not ctypes.windll.d3d11.D3D11CreateDevice(None, driver, None, 0x20, None, 0, 7, ctypes.byref(made), None, ctypes.byref(context)):
            break
    device, context = _keep(opened, made), _keep(opened, context)
    ctypes.windll.dxgi.CreateDXGIFactory1(_guid(FACTORY1), ctypes.byref(factory))
    #               width, height, BGRA, stereo, samples, for drawing, 3 pictures, stretch, FLIP_DISCARD
    about = (U32 * 12)(w, h, 87, 0, 1, 0, TARGET, 3, 0, 4, 0, 0)
    chain = _keep(opened, factory).cast(opened, FACTORY2).make(opened, 15, (PTR, PTR, PTR, PTR, PTR), device.at, window, about, None, None)
    back = chain.make(opened, 9, (U32, PTR), 0, _guid(TEXTURE2D))                                       # GetBuffer
    shots, i, end, due, times = pictures((w, h)), 0, time.monotonic() + lasts, time.perf_counter(), []
    print(f"pretend game {w}x{h}, driver type {driver}", flush=True)
    while time.monotonic() < end and not win32gui.PumpWaitingMessages():
        if lobby and i:
            time.sleep(1.5)
        context.call(48, (PTR, U32, PTR, PTR, U32, U32), back.at, 0, None, shots[i % len(shots)], w * 4, 0, returns=None)   # UpdateSubresource
        chain.call(8, (U32, U32), 0 if free else 1, 0)                                                  # Present
        times.append(time.perf_counter())
        i += 1
        if free:
            due = max(due + 1 / 120, time.perf_counter() - .02)
            while time.perf_counter() < due:
                time.sleep(max(0, due - time.perf_counter() - .001))
    print(f"pretend game: {i} pictures", flush=True)
    if "--times" in sys.argv:
        import json
        zero = time.time() - time.perf_counter()
        Path(sys.argv[sys.argv.index("--times") + 1]).write_text(json.dumps([zero + t for t in times]))


if __name__ == "__main__":
    main()
