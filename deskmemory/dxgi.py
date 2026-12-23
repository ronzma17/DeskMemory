"""Screenshots of a game without getting in its way: DXGI desktop duplication (12-22, kept open 12-23). Windows only.

The usual way (GDI, capture.py) makes Windows draw the whole screen once more and wait until the graphics card
has handed it over. A borderless game was reported to skip frames every time. Here Windows keeps a copy of the
screen on the card, and the card brings it over in slices, after the game's own work. Nothing waits for that:
we sleep, and ask now and then if it is done.

    screen = Screen((x, y))     the monitor with this desktop point on it
    screen.picture()            (picture, its left, its top)
    screen.close()

Leave it open between pictures: opening it is the part that Windows has to do on the game's time. The last frame
is given back only when the next one is wanted, as Microsoft advises, because until then Windows copies nothing.
Raises Unavailable where this can't work (a turned screen, a remote session, some laptops with two graphics cards).
COM by hand, because the packages for it bring numpy and OpenCV along.
"""
from __future__ import annotations

import ctypes
import time
import uuid

from PIL import Image

U32, PTR = ctypes.c_uint32, ctypes.c_void_p
WAIT = .5                               # seconds, at most, for a new frame
COPY_WAIT = 3                           # ... for the card to bring it over: the game goes first
SLICES = 8
TIMEOUT, STILL_DRAWING = 0x887A0027, 0x887A000A
FACTORY1 = "770aae78-f26f-4dba-a829-253c83d1b387"
OUTPUT1 = "00cddea8-939b-4b83-a340-a685226666cc"
DEVICE = "54ec77fa-1377-44e6-8c32-88fd5f44c84c"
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


class _Box(ctypes.Structure):
    _fields_ = [(n, U32) for n in ("left", "top", "front", "right", "bottom", "back")]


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


def _let_go(opened: list) -> None:
    while opened:
        opened.pop().call(2, returns=U32)                                      # Release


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
            if desc.attached and _on(desc.rect, point):
                return card, screen, desc
    raise Unavailable("no such screen")


def _on(rect: _Rect, point: tuple[int, int]) -> bool:
    return rect.left <= point[0] < rect.right and rect.top <= point[1] < rect.bottom


class Screen:
    def __init__(self, point: tuple[int, int], sleep=time.sleep):
        self.sleep = sleep
        self.opened: list[_Com] = []
        self.copy: list[_Com] = []              # our own texture, which the processor may read
        self.shape = None                       # ... its description, once a picture is on it
        self.held = False                       # the last frame is still ours
        try:
            self._open(point)
        except BaseException:
            self.close()
            raise

    def _open(self, point) -> None:
        out = PTR()
        if ctypes.windll.dxgi.CreateDXGIFactory1(_guid(FACTORY1), ctypes.byref(out)):
            raise Unavailable("no DXGI")
        card, screen, desc = _output_at(self.opened, _keep(self.opened, out), point)
        if desc.rotation > 1:                   # the picture would lie on its side
            raise Unavailable("the screen is turned")
        self.rect = desc.rect
        made, context = PTR(), PTR()
        # driver type 0: this very card. 0x20: may show the format Windows composes in. 7: the SDK's version.
        if ctypes.windll.d3d11.D3D11CreateDevice(card.at, 0, None, 0x20, None, 0, 7, ctypes.byref(made), None,
                                                 ctypes.byref(context)):
            raise Unavailable("no Direct3D 11")
        self.device, self.context = _keep(self.opened, made), _keep(self.opened, context)
        self.device.cast(self.opened, DEVICE).call(10, (ctypes.c_int32,), -7)  # SetGPUThreadPriority: after everyone
        self.frames = screen.cast(self.opened, OUTPUT1).make(self.opened, 22, (PTR,), self.device.at)  # DuplicateOutput

    def shows(self, point: tuple[int, int]) -> bool:
        return _on(self.rect, point)

    def close(self) -> None:
        self._give_back()
        self.shape = None
        _let_go(self.copy)
        _let_go(self.opened)

    def _give_back(self) -> None:
        if self.held:
            self.held = False
            self.frames.call(14)                                               # ReleaseFrame

    def picture(self) -> tuple[Image.Image, int, int]:
        self._give_back()
        until = time.monotonic() + WAIT
        while not self._fetch():
            if time.monotonic() > until:
                if not self.shape:
                    raise Unavailable("no new frame")
                break                           # nothing moved since the last picture: it still is the screen
        return self._read()

    def _fetch(self) -> bool:
        """Wait a moment for a new frame. If there is one, the card starts to bring it over."""
        info, out, passing = _FrameInfo(), PTR(), []
        code = self.frames.call(8, (U32, PTR, PTR), 100, ctypes.byref(info), ctypes.byref(out))   # AcquireNextFrame
        if code == TIMEOUT:
            return False
        if code:
            raise Unavailable(f"DXGI 0x{code:08X}")
        self.held = True
        try:
            if info.presented:                  # 0: only the mouse moved, the picture may be empty
                self._bring(_keep(passing, out).cast(passing, TEXTURE2D))
                return True
            _keep(passing, out)
        finally:
            _let_go(passing)
        self._give_back()
        return False

    def _bring(self, texture: _Com) -> None:
        shape = _TextureDesc()
        texture.call(10, (PTR,), ctypes.byref(shape), returns=None)            # GetDesc
        if shape.format != 87:                  # BGRA, 8 bits each
            raise Unavailable(f"format {shape.format}")
        shape.usage, shape.bind, shape.cpu, shape.misc = 3, 0, 0x20000, 0      # a copy the processor may read
        shape.mips = shape.array = 1
        if not self.shape or (self.shape.width, self.shape.height) != (shape.width, shape.height):
            self.shape = None
            _let_go(self.copy)
            self.device.make(self.copy, 5, (PTR, PTR), ctypes.byref(shape), None)                 # CreateTexture2D
        step = -(-shape.height // SLICES)
        for top in range(0, shape.height, step):
            box = _Box(0, top, 0, shape.width, min(top + step, shape.height), 1)
            self.context.call(46, (PTR, U32, U32, U32, U32, PTR, U32, PTR), self.copy[0].at, 0, 0, top, 0,
                              texture.at, 0, ctypes.byref(box), returns=None)  # CopySubresourceRegion
            self.context.call(111, returns=None)                               # Flush: start now
            self.sleep(.001)                    # a gap for the game's own work
        self.shape = shape

    def _read(self) -> tuple[Image.Image, int, int]:
        copy, shape, mapped, until = self.copy[0], self.shape, _Mapped(), time.monotonic() + COPY_WAIT
        while True:
            code = self.context.call(14, (PTR, U32, U32, U32, PTR), copy.at, 0, 1, 0x100000,
                                     ctypes.byref(mapped))                     # Map, don't wait
            if code == 0:
                break
            if code != STILL_DRAWING or time.monotonic() > until:
                raise Unavailable(f"DXGI 0x{code:08X}")
            self.sleep(.004)
        try:
            img = Image.frombytes("RGB", (shape.width, shape.height),
                                  ctypes.string_at(mapped.data, mapped.row * shape.height), "raw",
                                  "BGRX", mapped.row, 1)
        finally:
            self.context.call(15, (PTR, U32), copy.at, 0, returns=None)        # Unmap
        return img, self.rect.left, self.rect.top
