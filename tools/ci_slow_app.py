"""Temporary, on this branch only: a program somebody has just opened. Its window comes when the event says so.
Usage: python tools/ci_slow_app.py EVENT polite|pushy SECONDS"""
import sys
import time

import win32con
import win32event
import win32gui

name, kind, wait = sys.argv[1], sys.argv[2], float(sys.argv[3])
looks = win32gui.WNDCLASS()
looks.lpszClassName, looks.hbrBackground = "SomebodysProgram", 6
looks.lpfnWndProc = {win32con.WM_DESTROY: lambda *a: win32gui.PostQuitMessage(0)}
win32gui.RegisterClass(looks)
h = win32gui.CreateWindow("SomebodysProgram", "Somebody's program", win32con.WS_OVERLAPPEDWINDOW, 300, 150, 700, 500, 0, 0, 0, None)
now = win32event.CreateEvent(None, True, False, name)
win32event.SetEvent(win32event.CreateEvent(None, True, False, name + "-there"))
win32event.WaitForSingleObject(now, 30000)
time.sleep(wait)
win32gui.ShowWindow(h, win32con.SW_SHOWNORMAL)
if kind == "pushy":
    try:
        win32gui.SetForegroundWindow(h)
    except win32gui.error:
        pass
win32gui.PumpMessages()
