"""Which part of a screenshot makes a game stutter? Windows only, run it while you play.

    python tools/game_check.py              # all parts, about 4 minutes
    python tools/game_check.py --parts 2,5  # some again

Each part does one thing every 5 seconds for 30 seconds: today's screenshot (GDI), two newer ways to take
one, today's text recognition, and a gentler one. Beeps say which part begins. The pictures stay in memory;
only times and the state of the screen are written, to game_check.txt. Needs `pip install "dxcam[cv2,winrt]"`.
"""
from __future__ import annotations

import argparse
import ctypes
import platform
import sys
import time
from pathlib import Path

sys.coinit_flags = 0       # comtypes (in dxcam): the same threading as the text recognition, or it refuses
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deskmemory.display import make_dpi_aware

EVERY, LASTS, FIRST = 5, 30, 20        # seconds: between two looks, of a part, before the first part
OUT = Path("game_check.txt")


def say(text: str) -> None:
    print(text, flush=True)
    with OUT.open("a", encoding="utf-8") as f:
        f.write(text + "\n")


def screen_state() -> str:
    from deskmemory import busy
    q = ctypes.c_int(0)
    ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(q))
    return f"占满全屏={busy.fullscreen_in_front()} 独占全屏={q.value == 3} 识别为游戏={busy.game_in_front()}"


def newer(backend: str):
    """One picture through DXGI duplication or Windows.Graphics.Capture, opened and closed each time."""
    import dxcam

    def take():
        from PIL import Image
        cam = dxcam.create(backend=backend, output_color="RGB")
        try:
            end = time.monotonic() + 2
            while (frame := cam.grab()) is None:
                if time.monotonic() > end:
                    raise TimeoutError("no picture in 2 s")
                time.sleep(.01)
            return Image.fromarray(frame)
        finally:
            cam.release()
    return take


def gentle(work, cores: int = 2):
    """The same work on a few processor cores, at the lowest priority."""
    import psutil
    me = psutil.Process()

    def run():
        nice, where = me.nice(), me.cpu_affinity()
        me.cpu_affinity(where[-cores:])
        me.nice(psutil.IDLE_PRIORITY_CLASS)
        try:
            return work()
        finally:
            me.nice(nice)
            me.cpu_affinity(where)
    return run


def dark(img) -> bool:
    return img.convert("L").getextrema()[1] < 8


def part(number: int, name: str, work) -> None:
    for _ in range(number):
        ctypes.windll.kernel32.Beep(900, 120)
        time.sleep(.12)
    say(f"\n[{time.strftime('%H:%M:%S')}] 第 {number} 段：{name}")
    took, black, end = [], 0, time.monotonic() + LASTS
    try:
        while (began := time.monotonic()) < end:
            result = work()
            took.append((time.monotonic() - began) * 1000)
            black += hasattr(result, "convert") and dark(result)
            time.sleep(max(0.0, EVERY - (time.monotonic() - began)))
    except Exception as e:                             # the other parts still say something
        say(f"  没跑成：{type(e).__name__}: {e}")
        time.sleep(max(0.0, end - time.monotonic()))
    say(f"  每次用时（毫秒）：{', '.join(f'{x:.0f}' for x in took) or '-'}")
    if black:
        say(f"  其中 {black} 张是全黑的")
    say(f"  {screen_state()}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--parts", default="1,2,3,4,5,6")
    wanted = {int(x) for x in parser.parse_args().parts.split(",")}
    if sys.platform != "win32":
        print("Windows only")
        return 1
    make_dpi_aware()
    import psutil
    from deskmemory.capture import grab_screen
    from deskmemory.ocr import MultiOcr
    if any((p.info["name"] or "").lower() == "deskmemory.exe" for p in psutil.process_iter(["name"])):
        print("请先退出 DeskMemory（右键托盘图标，选 Quit / 退出），再运行一次。")
        return 1
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)      # as in recorder.py
    ocr, seen = MultiOcr(), []

    def shot():
        return grab_screen()[0]

    def read():
        if not seen:
            seen.append(shot())
        ocr.forget()                                   # a new frame of a game has no known lines either
        ocr.recognize_full(seen[0])

    parts = {1: ("什么都不做", lambda: None), 2: ("现在的截图方式（GDI）", shot),
             3: ("新方式 A（DXGI）", lambda: newer("dxgi")()), 4: ("新方式 B（Windows Graphics Capture）", lambda: newer("winrt")()),
             5: ("现在的文字识别", read), 6: ("轻一点的文字识别（2 个核心，最低优先级）", gentle(read))}
    say(f"Windows {platform.version()}，{psutil.cpu_count()} 个逻辑核心，识别语言 {', '.join(ocr.languages)}")
    input("先进入游戏（训练模式就行）。准备好后切回这里按回车，再马上切回游戏。")
    print(f"{FIRST} 秒后开始。响几声就是第几段，请记住哪几段会一顿一顿。", flush=True)
    time.sleep(FIRST)
    for number, (name, work) in parts.items():
        if number in wanted:
            part(number, name, work)
    ctypes.windll.kernel32.Beep(500, 800)              # one long, low beep: done
    say(f"\n测完了。结果也存在 {OUT.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
