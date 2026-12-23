"""A screenshot without getting in a game's way: DXGI desktop duplication (12-22). Windows only.

The usual way (GDI, capture.py) makes Windows put the whole screen together once more and waits for the
graphics card to hand it over. A borderless game was reported to skip frames every time. Here the card copies
the finished picture on its own, and nothing waits for it: we sleep, and ask now and then if the copy is done.

    grab(point)    the monitor with this desktop point on it: (picture, its left, its top)

Everything is opened for one picture and closed after it. Raises Unavailable where this can't work (a turned
screen, a remote session, a laptop whose game runs on the other graphics card): the caller uses GDI then.
COM by hand, because the packages for it bring numpy and OpenCV along.
"""
from __future__ import annotations

import ctypes
import time
import uuid

from PIL import Image

U32, PTR = ctypes.c_uint32, ctypes.c_void_p
WAIT = .5                               # seconds, at most, for a new frame and for its copy
TIMEOUT, STILL_DRAWING = 0x887A0027, 0x887A000A
FACTORY1 = "770aae78-f26f-4dba-a829-253c83d1b387"
OUTPUT1 = "00cddea8-939b-4b83-a340-a685226666cc"
TEXTURE2D = "6f15aaf2-d208-4e89-9ab4-489535d34f9c"


class Unavailable(OSError):
    """No picture this way."""


class _Rect(ctypes.Structure):
    _fields_ = [(n, ctypes.c_int32) for n in ("left", "top", "right", "bottom")]


class _OutputDesc(ctypes.Structure):
    _fields_ = [("name", ctypes.c_uint16 * 32), ("rect", _Rect), ("attached", ctypes.c_int32),
                ("rotation", U32), ("monitor", PTR)]


class _FrameInfo(ctypes.Structure):
    _fields_ = [("presented", ctypes.c_int64), ("mouse", ctypes.c_int64), ("frames", U32), ("coalesced", U32),
                ("masked", U32), ("x", ctypes.c_int32), ("y", ctypes.c_int32), ("visible", U32),
                ("metadata", U32), ("shape", U32)]


class _TextureDesc(ctypes.Structure):
    _fields_ = [(n, U32) for n in ("width", "height", "mips", "array", "format", "samples", "quality",
                                   "usage", "bind", "cpu", "misc")]


class _Mapped(ctypes.Structure):
    _fields_ = [("data", PTR), ("row", U32), ("depth", U32)]


def _guid(text: str):
    return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)


class _Com:
    """One COM object: call(number of the method, its argument types, its arguments), let go at the end."""

    def __init__(self, at):
        self.at = at

    def call(self, index: int, types: tuple = (), *args, returns=ctypes.c_int32) -> int:
        table = ctypes.cast(self.at, ctypes.POINTER(ctypes.POINTER(PTR))).contents
        result = ctypes.WINFUNCTYPE(returns, PTR, *types)(table[index])(self.at, *args)
        return 0 if result is None else result & 0xffffffff

    def must(self, index: int, types: tuple = (), *args) -> None:
        code = self.call(index, types, *args)
        if code >> 31:
            raise Unavailable(f"DXGI 0x{code:08X}")

    def make(self, opened: list, index: int, types: tuple = (), *args) -> "_Com":
        """A method whose last argument is where the new object goes."""
        out = PTR()
        self.must(index, (*types, PTR), *args, ctypes.byref(out))
        return _keep(opened, out)

    def cast(self, opened: list, kind: str) -> "_Com":
        return self.make(opened, 0, (PTR,), _guid(kind))


def _keep(opened: list, out) -> _Com:
    if not out.value:
        raise Unavailable("DXGI gave nothing")
    opened.append(_Com(out))
    return opened[-1]


def _output_at(opened: list, factory: _Com, point: tuple[int, int]):
    """(graphics card, screen, its description) for the monitor with this point on it."""
    for a in range(16):
        try:
            card = factory.make(opened, 12, (U32,), a)                         # EnumAdapters1
        except Unavailable:
            break
        for o in range(16):
            try:
                screen = card.make(opened, 7, (U32,), o)                       # EnumOutputs
            except Unavailable:
                break
            desc = _OutputDesc()
            screen.must(7, (PTR,), ctypes.byref(desc))                         # GetDesc
            r = desc.rect
            if desc.attached and r.left <= point[0] < r.right and r.top <= point[1] < r.bottom:
                return card, screen, desc
    raise Unavailable("no such screen")


def grab(point: tuple[int, int], sleep=time.sleep) -> tuple[Image.Image, int, int]:
    opened: list[_Com] = []
    try:
        return _grab(opened, point, sleep)
    finally:
        for thing in reversed(opened):
            thing.call(2, returns=U32)                                         # Release


def _grab(opened, point, sleep):
    out = PTR()
    if ctypes.windll.dxgi.CreateDXGIFactory1(_guid(FACTORY1), ctypes.byref(out)):
        raise Unavailable("no DXGI")
    card, screen, desc = _output_at(opened, _keep(opened, out), point)
    if desc.rotation > 1:                       # the picture would lie on its side
        raise Unavailable("the screen is turned")
    made, context = PTR(), PTR()
    # driver type 0: this very card. 0x20: may show the format Windows composes in. 7: the SDK's version.
    if ctypes.windll.d3d11.D3D11CreateDevice(card.at, 0, None, 0x20, None, 0, 7, ctypes.byref(made), None,
                                             ctypes.byref(context)):
        raise Unavailable("no Direct3D 11")
    device, context = _keep(opened, made), _keep(opened, context)
    copies = screen.cast(opened, OUTPUT1).make(opened, 22, (PTR,), device.at)  # DuplicateOutput
    until, held = time.monotonic() + WAIT, False
    try:
        while True:
            info, out = _FrameInfo(), PTR()
            code = copies.call(8, (U32, PTR, PTR), 100, ctypes.byref(info), ctypes.byref(out))     # AcquireNextFrame
            if code == 0:
                held = True
                frame = _keep(opened, out)
                if info.presented:              # 0: only the mouse moved, the picture may be empty
                    break
                copies.must(14)                 # ReleaseFrame
                held = False
            elif code != TIMEOUT:
                raise Unavailable(f"DXGI 0x{code:08X}")
            if time.monotonic() > until:
                raise Unavailable("no new frame")
        texture = frame.cast(opened, TEXTURE2D)
        shape = _TextureDesc()
        texture.call(10, (PTR,), ctypes.byref(shape), returns=None)            # GetDesc
        if shape.format != 87:                  # BGRA, 8 bits each
            raise Unavailable(f"format {shape.format}")
        shape.usage, shape.bind, shape.cpu, shape.misc = 3, 0, 0x20000, 0      # a copy the processor may read
        shape.mips = shape.array = 1
        ours = device.make(opened, 5, (PTR, PTR), ctypes.byref(shape), None)   # CreateTexture2D
        context.call(47, (PTR, PTR), ours.at, texture.at, returns=None)        # CopyResource
        context.call(111, returns=None)                                        # Flush: start now
    finally:
        if held:
            copies.call(14)
    mapped, until = _Mapped(), time.monotonic() + WAIT
    while True:
        code = context.call(14, (PTR, U32, U32, U32, PTR), ours.at, 0, 1, 0x100000, ctypes.byref(mapped))    # Map, don't wait
        if code == 0:
            break
        if code != STILL_DRAWING or time.monotonic() > until:
            raise Unavailable(f"DXGI 0x{code:08X}")
        sleep(.004)
    try:
        size = shape.width, shape.height
        img = Image.frombuffer("RGB", size, ctypes.string_at(mapped.data, mapped.row * shape.height), "raw",
                               "BGRX", mapped.row, 1)
    finally:
        context.call(15, (PTR, U32), ours.at, 0, returns=None)                 # Unmap
    return img.copy(), desc.rect.left, desc.rect.top
