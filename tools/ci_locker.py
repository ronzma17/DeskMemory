"""Temporary, on this branch only: a program that has just started and makes a window ahead of time, as DeskMemory's tray does.
Usage: python tools/ci_locker.py nothing|lock|takes|dies EVENT"""
import ctypes
import os
import sys
import time

import win32event
import win32gui

way, name = sys.argv[1:]
u = ctypes.windll.user32
event = win32event.OpenEvent(2, False, name)
time.sleep(.5)
said = None
if way in ("lock", "dies"):
    said = u.LockSetForegroundWindow(1)
if way == "takes":
    h = win32gui.CreateWindow("STATIC", "A window that waits", 0x80000000, 0, 0, 90, 90, 0, 0, 0, None)
    win32gui.SetWindowPos(h, -2, 0, 0, 0, 0, 3)
    said = u.GetForegroundWindow() == h
print(way, said, flush=True)
win32event.SetEvent(event)
if way == "dies":
    os._exit(0)
time.sleep(.3)
if way == "lock":
    u.LockSetForegroundWindow(2)
if way == "takes":
    win32gui.DestroyWindow(h)
time.sleep(.5)
