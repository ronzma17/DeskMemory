"""The screenshot that doesn't hold a game up. A made-up graphics card of COM tables stands in for the real one."""
import ctypes
import sys
import types

import pytest

from deskmemory import busy, capture, dxgi

PTR, U32 = ctypes.c_void_p, ctypes.c_uint32


class Card:
    """COM objects whose methods are Python functions: {number: (argument types, function)}."""
    W, H, ROW = 6, 4, 32                                  # a row is longer than its pixels, as on real cards

    def __init__(self, monkeypatch, rotation=1, busy_maps=2, fail=0, answers=("mouse", "new")):
        self.keep, self.released, self.made, self.maps, self.answers = [], 0, 0, busy_maps, list(answers)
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
            answer = self.answers.pop(0) if self.answers else dxgi.TIMEOUT
            if isinstance(answer, int):
                return ctypes.c_int32(answer).value
            self.log.append(answer)
            ctypes.cast(info, ctypes.POINTER(dxgi._FrameInfo)).contents.presented = 5 if answer == "new" else 0
            return self.give(out, frame())

        def slice_(_, to, sub, x, y, z, texture, sub2, box):
            b = ctypes.cast(box, ctypes.POINTER(dxgi._Box)).contents
            assert (x, y, b.left, b.right) == (0, b.top, 0, self.W)
            self.log.append((b.top, b.bottom))
            return 0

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
        device = self.thing({5: ((PTR, PTR, PTR), new_texture), 10: ((ctypes.c_int32,), lambda _, n: self.log.append(n) or 0)})
        self.methods[device.value][0] = ((PTR, PTR), lambda _, i, o: self.give(o, device))
        self.build(device, self.methods[device.value])
        context = self.thing({14: ((PTR, U32, U32, U32, PTR), map_), 15: ((PTR, U32), lambda *a: self.log.append("unmap") or 0),
                              46: ((PTR, U32, U32, U32, U32, PTR, U32, PTR), slice_), 111: ((), lambda _: 0)})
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


def test_the_picture_its_place_and_nothing_left_open(monkeypatch):
    card, naps = Card(monkeypatch), []
    screen = dxgi.Screen((-3, 2), sleep=naps.append)
    img, left, top = screen.picture()
    assert (img.size, img.mode, left, top) == ((6, 4), "RGB", -6, 0)
    assert img.getpixel((0, 0)) == (10, 20, 30) and img.getpixel((5, 3)) == (15, 23, 30)
    assert card.log[0] == -7                              # after everyone else's work
    assert card.log[1:] == ["mouse", "frame back", "new", (0, 1), (1, 2), (2, 3), (3, 4), "unmap"]
    assert naps.count(.004) == 2                          # asked again instead of waiting for the card
    screen.close()
    assert card.log[-1] == "frame back" and card.released == card.made


def test_it_stays_open_and_keeps_the_frame_until_the_next_picture(monkeypatch):
    card = Card(monkeypatch, busy_maps=0, answers=["new"])
    monkeypatch.setattr(dxgi, "WAIT", 0)
    screen = dxgi.Screen((-3, 2), sleep=lambda s: None)
    first = screen.picture()[0]
    assert "frame back" not in card.log                   # Windows copies nothing while it is ours
    made = card.made
    assert screen.picture()[0].tobytes() == first.tobytes() and card.made == made      # nothing moved: the same picture
    card.answers.append("new")
    screen.picture()
    assert card.made == made + 2                          # the frame and its texture, not our own copy again
    screen.close()
    screen.close()
    assert card.released == card.made


def test_where_it_cannot_work_everything_is_let_go(monkeypatch):
    denied = ctypes.c_int32(0x887A0004).value
    for options, point in (({"rotation": 2}, (-3, 2)), ({"fail": denied}, (-3, 2)), ({}, (50, 50))):
        card = Card(monkeypatch, **options)
        with pytest.raises(dxgi.Unavailable):
            dxgi.Screen(point)
        assert card.released == card.made


def test_a_new_screen_size_opens_it_again_once(monkeypatch):
    from deskmemory import display
    lost, at = 0x887A0026, [(-3, 2)]
    monkeypatch.setattr(display, "front_window_center", lambda: at[0])
    monkeypatch.setattr(sys, "platform", "win32")
    card = Card(monkeypatch, busy_maps=0, answers=["new", lost, "new", lost, lost])
    game = capture.GameScreen()
    game.grab()
    first = game.screen
    game.grab()
    assert game.screen is not first                       # the game changed the resolution
    for _ in range(2):                                    # lost for good: asked again a minute later, not every time
        with pytest.raises(OSError):
            game.grab()
    assert game.screen is None and not card.answers and card.released == card.made
    game.retry_at = 0
    card.answers.append("new")
    game.grab()
    at[0] = (50, 50)                                      # the window went to a screen that isn't there
    with pytest.raises(OSError):
        game.grab()
    game.close()
    assert card.released == card.made


@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
def test_the_real_one_shows_what_the_usual_way_shows():
    usual, left, top = capture.grab_screen()
    screen = dxgi.Screen((left + 1, top + 1))
    try:
        for _ in range(3):
            img, x, y = screen.picture()
            assert (img.size, x, y) == (usual.size, left, top)
    finally:
        screen.close()


def test_the_program_keeps_to_two_cores_and_gets_the_others_back(monkeypatch):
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
    quiet = busy.Quiet()
    for _ in range(2):
        quiet.set(True)
        assert state == {"cores": [6, 7], "nice": 64}
    for _ in range(2):
        quiet.set(False)
        assert state == {"cores": list(range(8)), "nice": 16384}
