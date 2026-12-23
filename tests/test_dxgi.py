"""The screenshot that doesn't hold a game up. A made-up graphics card of COM tables stands in for the real one."""
import ctypes
import sys
import types

import pytest
from PIL import Image

from deskmemory import busy, capture, dxgi

PTR, U32 = ctypes.c_void_p, ctypes.c_uint32


class Card:
    """COM objects whose methods are Python functions: {number: (argument types, function)}."""
    W, H, ROW = 6, 4, 32                                  # a row is longer than its pixels, as on real cards

    def __init__(self, monkeypatch, rotation=1, busy_maps=2, fail=0):
        self.keep, self.released, self.made, self.maps, self.frames = [], 0, 0, busy_maps, 0
        self.log = []
        self.pixels = (ctypes.c_ubyte * (self.ROW * self.H))()
        for y in range(self.H):
            for x in range(self.W):
                self.pixels[y * self.ROW + 4 * x:y * self.ROW + 4 * x + 4] = [30, 20 + y, 10 + x, 0]      # B G R X
        monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
        frame = lambda: self.thing({0: ((PTR, PTR), lambda _, i, o: self.give(o, texture))})      # noqa: E731

        def describe(_, at):
            d = ctypes.cast(at, ctypes.POINTER(dxgi._TextureDesc)).contents
            d.width, d.height, d.format = self.W, self.H, 87
            return 0

        def acquire(_, ms, info, out):
            self.frames += 1
            ctypes.cast(info, ctypes.POINTER(dxgi._FrameInfo)).contents.presented = 0 if self.frames == 1 else 5
            return self.give(out, frame())

        def map_(_, res, sub, kind, flags, at):
            assert (kind, flags) == (1, 0x100000)
            self.maps -= 1
            if self.maps >= 0:
                return ctypes.c_int32(dxgi.STILL_DRAWING).value
            m = ctypes.cast(at, ctypes.POINTER(dxgi._Mapped)).contents
            m.data, m.row = ctypes.addressof(self.pixels), self.ROW
            return 0

        def new_texture(_, desc, data, out):
            d = ctypes.cast(desc, ctypes.POINTER(dxgi._TextureDesc)).contents
            assert (d.width, d.height, d.usage, d.cpu, d.bind) == (self.W, self.H, 3, 0x20000, 0)
            return self.give(out, self.thing({}))

        def output(_, at):
            d = ctypes.cast(at, ctypes.POINTER(dxgi._OutputDesc)).contents
            d.rect.left, d.rect.right, d.rect.top, d.rect.bottom = -6, 0, 0, 4
            d.attached, d.rotation = 1, rotation
            return 0
        texture = self.thing({10: ((PTR,), describe)})
        copies = self.thing({8: ((U32, PTR, PTR), acquire), 14: ((), lambda _: self.log.append("frame back") or 0)})
        first = lambda what: ((U32, PTR), lambda _, i, o: self.give(o, what) if i == 0 else fail_)             # noqa: E731
        fail_ = ctypes.c_int32(0x887A0002).value
        screen = self.thing({7: ((PTR,), output), 22: ((PTR, PTR), lambda _, d, o: fail or self.give(o, copies))})
        self.methods[screen.value][0] = ((PTR, PTR), lambda _, i, o: self.give(o, screen))
        self.build(screen, self.methods[screen.value])
        card = self.thing({7: first(screen)})
        factory = self.thing({12: first(card)})
        device = self.thing({5: ((PTR, PTR, PTR), new_texture)})
        context = self.thing({14: ((PTR, U32, U32, U32, PTR), map_), 15: ((PTR, U32), lambda *a: self.log.append("unmap") or 0),
                              47: ((PTR, PTR), lambda *a: self.log.append("copy") or 0), 111: ((), lambda _: 0)})
        lib = types.SimpleNamespace(
            dxgi=types.SimpleNamespace(CreateDXGIFactory1=lambda i, o: self.give(ctypes.addressof(o._obj), factory)),
            d3d11=types.SimpleNamespace(D3D11CreateDevice=lambda *a: self.give(ctypes.addressof(a[7]._obj), device)
                                        or self.give(ctypes.addressof(a[9]._obj), context)))
        monkeypatch.setattr(ctypes, "windll", lib, raising=False)

    methods: dict = {}

    def give(self, out, thing):
        self.made += 1
        ctypes.cast(out, ctypes.POINTER(PTR))[0] = thing.value
        return 0

    def let_go(self, _):
        self.released += 1
        return 0

    def build(self, thing, methods):
        table = (PTR * 112)()
        for i, (types_, work) in {2: ((), self.let_go), **methods}.items():
            f = ctypes.CFUNCTYPE(ctypes.c_int32, PTR, *types_)(work)
            self.keep.append(f)
            table[i] = ctypes.cast(f, PTR)
        self.keep.append(table)
        ctypes.cast(thing, ctypes.POINTER(PTR))[0] = ctypes.addressof(table)

    def thing(self, methods):
        body = (PTR * 1)()
        self.keep.append(body)
        at = PTR(ctypes.addressof(body))
        self.methods = {**self.methods, at.value: methods}
        self.build(at, methods)
        return at


off_windows = pytest.mark.skipif(sys.platform == "win32", reason="there the real one is tested")


@off_windows
def test_the_picture_its_place_and_nothing_left_open(monkeypatch):
    card, naps = Card(monkeypatch), []
    img, left, top = dxgi.grab((-3, 2), sleep=naps.append)
    assert (img.size, img.mode, left, top) == ((6, 4), "RGB", -6, 0)
    assert img.getpixel((0, 0)) == (10, 20, 30) and img.getpixel((5, 3)) == (15, 23, 30)
    assert len(naps) == 2                                 # asked again instead of waiting for the card
    assert card.log == ["frame back", "copy", "frame back", "unmap"]
    assert card.released == card.made


@off_windows
def test_where_it_cannot_work_everything_is_let_go(monkeypatch):
    for options, point in (({"rotation": 2}, (-3, 2)), ({"fail": ctypes.c_int32(0x887A0004).value}, (-3, 2)), ({}, (50, 50))):
        card = Card(monkeypatch, **options)
        with pytest.raises(dxgi.Unavailable):
            dxgi.grab(point)
        assert card.released == card.made


@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
def test_the_real_one_shows_what_the_usual_way_shows():
    usual, left, top = capture.grab_screen()
    try:
        img, x, y = dxgi.grab((left + 1, top + 1))
    except dxgi.Unavailable as e:
        pytest.skip(str(e))
    assert (img.size, x, y) == (usual.size, left, top)


def test_only_a_game_takes_the_new_way_and_the_old_one_catches_it(monkeypatch):
    from deskmemory import display
    calls = []

    class Mss:
        monitors = [{}, {"left": 0, "top": 0, "width": 2, "height": 2}]
        __enter__ = lambda self: self                     # noqa: E731
        __exit__ = lambda self, *exc: False               # noqa: E731

        def grab(self, monitor):
            calls.append("gdi")
            return types.SimpleNamespace(size=(2, 2), bgra=bytes(16))

    def new(point):
        calls.append("dxgi")
        if len(calls) > 2:
            raise dxgi.Unavailable("no")
        return Image.new("RGB", (2, 2)), 0, 0
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(display, "front_window_center", lambda: (1, 1))
    monkeypatch.setattr(capture, "new_mss", Mss)
    monkeypatch.setattr(dxgi, "grab", new)
    capture.grab_screen()
    capture.grab_screen(game=True)
    capture.grab_screen(game=True)
    assert calls == ["gdi", "dxgi", "dxgi", "gdi"]


def test_few_cores_are_given_back(monkeypatch):
    import psutil
    state = {"cores": list(range(8)), "nice": 16384}

    class Me:
        def cpu_affinity(self, to=None):
            if to is None:
                return state["cores"]
            state["cores"] = to

        def nice(self, to=None):
            if to is None:
                return state["nice"]
            state["nice"] = to
    monkeypatch.setattr(busy, "IS_WIN", True)
    monkeypatch.setattr(psutil, "Process", Me)
    monkeypatch.setattr(psutil, "IDLE_PRIORITY_CLASS", 64, raising=False)
    with pytest.raises(ValueError), busy.few_cores():
        assert state == {"cores": [6, 7], "nice": 64}
        raise ValueError
    assert state == {"cores": list(range(8)), "nice": 16384}
