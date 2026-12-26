"""Mac adapter contracts without requiring access to a user's desktop or clipboard."""

import contextlib
import os
import signal
import socket
import sys
import threading
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from PIL import Image

from deskmemory import mac_clipboard as clips
from deskmemory import mac_keys as keys
from deskmemory import mac_native as native
from deskmemory import (appwindow, busy, crash, diagnostics, display, hotkey, mac_snip, privacy, quicksearch,
                        sessionlog, spare, tray, tray_menu, updater, web)
from deskmemory.config import Config


@pytest.fixture
def cocoa(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "objc", NS(autorelease_pool=contextlib.nullcontext)
    )
    monkeypatch.setitem(
        sys.modules,
        "AppKit",
        NS(
            NSPasteboardTypePNG="png",
            NSPasteboardTypeTIFF="tiff",
            NSPasteboardTypeString="text",
        ),
    )
    monkeypatch.setitem(sys.modules, "Foundation", NS(NSURL=object))
    monkeypatch.setitem(sys.modules, "Quartz", NS())
    monkeypatch.setattr(native, "_frame", threading.local())


def test_register_only_intended_keys(monkeypatch):
    for k in ("V", "F", "Shift+S", "Ctrl+Ctrl+K", "Meta+Q", "F21", ""):
        assert keys.combo(k) is None
    assert keys.combo(hotkey.SNIP) == (50, 2048)  # Option + unshifted grave
    assert keys.combo(hotkey.QUICK) == (46, 2048)
    assert keys.combo(hotkey.DEFAULT) == (35, 2048)
    assert [keys.combo(v) for v in hotkey.CLIP_DEFAULTS.values()] == [
        (code, 2048) for code in (9, 18, 19, 20, 21, 23, 22, 26, 28, 25)
    ]
    assert keys.combo("Alt+Shift+S") == (1, 2560)  # still customizable
    assert keys.combo("Cmd+V") is None
    assert keys.combo("Cmd+K") == (40, 256)
    assert keys.combo("F12") == (111, 0)
    monkeypatch.setattr(native, "_on_main", lambda f: f())
    k = keys.Bindings("Test", lambda n: None)
    k.handler.value = 1
    k.target = 1
    calls = []
    k.lib = NS(
        RegisterEventHotKey=lambda code, *args: int(code == 50),
        UnregisterEventHotKey=lambda ref: calls.append(ref),
    )
    reports = []
    k.update({1: hotkey.SNIP, 2: hotkey.QUICK}, reports.append)
    k.update({}, reports.append)
    assert reports == [{2}, set()] and len(calls) == 1


@pytest.mark.parametrize("kind", sorted(clips.PRIVATE_TYPES))
def test_confidential_data_never_read(cocoa, kind):
    assert clips.read(NS(pasteboardItems=list, types=lambda: {"text", kind})) is None


def test_clipboard_classification(cocoa):
    assert clips.read(
        NS(
            pasteboardItems=list,
            types=lambda: {"text"},
            stringForType_=lambda t: "https://example.org",
        )
    ) == ("url", "https://example.org", b"")
    assert (
        clips.read(
            NS(
                pasteboardItems=list,
                types=lambda: {"text"},
                stringForType_=lambda t: "a" * 64001,
            )
        )
        is None
    )


@pytest.mark.parametrize(
    "condition", ["denied", "lost_focus", "locked", "changed", "stale_sample", "ok"]
)
@pytest.mark.parametrize("direct", [False, True])
def test_paste_requires_current_target_and_permission(cocoa, monkeypatch, condition, direct):
    app = (123, "test", "TextEdit")
    other = (456, "other", "Other")
    seq = iter([app, app, other if condition == "lost_focus" else app, app])
    monkeypatch.setattr(clips, "front", lambda: next(seq))
    monkeypatch.setattr(clips, "copy", lambda *a: True)
    monkeypatch.setattr(native, "accessibility_trusted", lambda: condition != "denied")
    board = NS(changeCount=lambda: 2 if condition == "changed" else 1)
    sys.modules["AppKit"].NSPasteboard = NS(generalPasteboard=lambda: board)
    events = []
    monkeypatch.setitem(
        sys.modules,
        "Quartz",
        NS(
            CGEventSourceFlagsState=lambda s: 0,
            CGEventCreateKeyboardEvent=lambda s, k, down: (k, down),
            kCGEventFlagMaskCommand=1,
            CGEventSetFlags=lambda *a: None,
            CGEventPostToPid=lambda pid, ev: events.append((pid, ev)),
        ),
    )
    panel = NS(
        mu=threading.RLock(),
        seq=1,
        opened=lambda: False,
        key="",
        api=NS(lock=NS(valid=lambda _: condition != "locked")),
    )
    if not direct:
        panel.opened = lambda: True
        panel.target = other if condition == "stale_sample" else app
        panel.window = NS(proc=NS(pid=999))
        seq = iter([app, app, other if condition == "lost_focus" else app, app])
    result = clips.paste(panel, 1, direct=direct)
    assert result["ok"] == (condition != "locked")
    assert events == (
        [(123, (9, True)), (123, (9, False))] if condition in ("ok", "stale_sample") else []
    )


def test_display_scale_and_fullscreen(cocoa, monkeypatch):
    screens = {1: (0, 0, 10, 8), 2: (-12, 0, 12, 8)}
    bounds = {"X": -12, "Y": 0, "Width": 12, "Height": 8}
    monkeypatch.setattr(native, "screen_map", lambda: screens)
    monkeypatch.setattr(native, "_window_list", lambda: [{"kCGWindowBounds": bounds}])
    monkeypatch.setattr(native, "display_scale", lambda d: 2 if d == 1 else 1)
    monkeypatch.setattr(
        native,
        "_capture",
        lambda fresh, d: (
            Image.new("RGB", (20, 16), "red")
            if d == 1
            else Image.new("RGB", (12, 8), "blue")
        ),
    )
    assert native.fullscreen()
    bounds["Height"] = 7
    assert not native.fullscreen()
    img, x, y = native.grab_display(-1)
    assert (img.size, x, y, native.recording_scale()) == ((12, 8), -12, 0, 1)
    img, x, y = native.grab_display(0)
    assert (img.size, x, y, native.recording_scale()) == ((44, 16), -24, 0, 2)
    assert img.getpixel((23, 0)) == (0, 0, 255)
    assert img.getpixel((24, 0)) == (255, 0, 0)
    assert native.visible_windows()[0][2] == (-24, 0, 0, 14)
    assert native.choose_screen(screens, 3, []) == 1


def test_hot_unplug_discards_capture(cocoa, monkeypatch):
    maps = iter([{1: (0, 0, 10, 8)}, {1: (0, 0, 8, 8)}])
    monkeypatch.setattr(native, "screen_map", lambda: next(maps))
    monkeypatch.setattr(native, "_window_list", list)
    monkeypatch.setattr(native, "_capture", lambda *a: Image.new("RGB", (10, 8)))
    with pytest.raises(RuntimeError):
        native.grab_display(1)


def test_retina_crop_and_drawing():
    img = Image.new("RGB", (100, 80), "white")
    ops = [dict(t="pen", pts=[(10, 10), (20, 10)], c="#000000", w=2)]
    out = mac_snip.render(img, (50, 40), (5, 5, 25, 15), ops)
    assert out.size == (40, 20) and out.getpixel((20, 10)) == (0, 0, 0)
    assert img.getpixel((30, 20)) == (255, 255, 255)


def test_recording_does_not_prompt_in_loop(cocoa, monkeypatch):
    sys.modules["Quartz"].CGPreflightScreenCaptureAccess = lambda: False
    monkeypatch.setitem(sys.modules, "ScreenCaptureKit", NS())
    with pytest.raises(PermissionError):
        native._capture(False)


def test_mac_privacy():
    s = privacy.Settings()
    assert privacy.skip_reason("Safari", "", s)
    assert privacy.skip_reason("Safari", "私人瀏覽", s)
    assert privacy.skip_reason("loginwindow", "", s)
    assert not privacy.skip_reason("Safari", "Manual", s)
    assert privacy.skip_reason("Passwords", "", privacy.Settings(safe_mode=True))


def test_no_windows_installer_on_mac(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "darwin")
    u = updater.Updater(tmp_path)
    assert not u.can_self_update()
    assert u.start(dict(zip_url="win", sums_url="sum"))["error"] == "no-asset"
    u._set(phase="ready")
    assert u.install(None)["phase"] == "ready"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX tray lock")
def test_mac_tray_reopen(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    lock, bell = tray.first_tray(tmp_path)
    try:
        assert not bell.exists()
        assert tray.first_tray(tmp_path) is None
        assert bell.exists()
    finally:
        lock.close()


def test_a_double_click_on_the_running_app_opens_its_window(monkeypatch, tmp_path):
    """macOS starts no second copy, it only tells the first one. With the window closed that is just the
    icon in the menu bar, and nothing opened (12-24). The tray is real here, on a Mac its app object too."""
    if sys.platform != "darwin":
        app = NS(setActivationPolicy_=lambda policy: setattr(app, "activationPolicy", lambda: policy))
        app.setDelegate_ = lambda delegate: setattr(app, "delegate", lambda: delegate)
        base = type("NSObject", (), {"alloc": classmethod(lambda cls: cls()), "init": lambda self: self})
        monkeypatch.setitem(sys.modules, "AppKit", NS(
            NSObject=base, NSApplication=NS(sharedApplication=lambda: app), NSApplicationActivationPolicyAccessory=1))
    window, page, shown_as = Mock(proc=None), Mock(), []

    def double_click():
        from AppKit import NSApplication
        ours = NSApplication.sharedApplication()
        # macOS makes a normal app of it first, with its own brain in the Dock, and only lets the menu bring
        # the window to the front again once it is just an icon in the menu bar (12-25)
        ours.setActivationPolicy_(0)
        window.show.side_effect = lambda url, **how: shown_as.append(ours.activationPolicy())
        answer = ours.delegate().applicationShouldHandleReopen_hasVisibleWindows_
        if sys.platform == "darwin":
            assert answer.signature == b"Z@:@Z"         # a plain yes or no, not objects
        assert answer(None, False) is False
        assert ours.activationPolicy() == 1

    def run(setup):
        window.show.assert_not_called()
        double_click()
        window.show.assert_called_once()
        page.call_args.kwargs["recorder"].quit()
        double_click()                                  # closing: no new window any more
        window.show.assert_called_once()

    def thread(*, name, target, args=(), **kwargs):
        return NS(start=lambda: name == "reopen" and target(*args))

    monkeypatch.setitem(sys.modules, "pystray", Mock())
    monkeypatch.setitem(sys.modules, "webview", NS(__spec__=Mock()))      # it's there
    monkeypatch.setattr(tray, "sys", NS(platform="darwin"))
    monkeypatch.setattr(busy, "start_up_ends", 0.0)
    monkeypatch.setattr(tray, "threading", NS(Thread=thread, Event=threading.Event, Lock=threading.Lock))
    monkeypatch.setattr(tray_menu, "icon_class", lambda base: lambda *a: NS(run=run))
    monkeypatch.setattr(appwindow, "AppWindow", lambda: window)
    monkeypatch.setattr(web, "WebUI", page)
    for module, name in ((tray, "first_tray"), (tray, "autostart_enabled"), (tray, "installer_language"),
                         (tray.os, "_exit"), (display, "make_dpi_aware"), (sessionlog, "install"), (crash, "install"),
                         (diagnostics, "start"), (signal, "signal"), (quicksearch, "WindowModes")):
        monkeypatch.setattr(module, name, Mock())
    assert tray.run_tray(Config(data_dir=tmp_path), login=True) == 0
    page.assert_called_once()
    assert shown_as == [1]


def test_a_waiting_window_comes_to_the_front_only_when_it_is_wanted(monkeypatch):
    did = []

    class Application:
        ours = None

        @classmethod
        def sharedApplication(cls):
            Application.ours = Application.ours or cls()          # one for each program, the first one asked for
            return Application.ours

        def setActivationPolicy_(self, policy):
            did.append(policy)
            return True

        def activateIgnoringOtherApps_(self, others):
            did.append("front")

    monkeypatch.setitem(sys.modules, "objc", NS(super=super))
    monkeypatch.setitem(sys.modules, "AppKit", NS(NSApplication=Application, NSApplicationActivationPolicyRegular="in the Dock",
                                                  NSApplicationActivationPolicyAccessory="out of the Dock"))
    monkeypatch.setattr(native, "_waits", False)

    def like_pywebview():
        app = Application.sharedApplication()
        assert app.setActivationPolicy_("in the Dock")
        app.activateIgnoringOtherApps_(True)

    native.wait_quietly()
    like_pywebview()
    assert did == ["out of the Dock"]
    window = Mock()
    window.makeKeyAndOrderFront_.side_effect = lambda _: did.append("shown")
    native.come_forward(window)
    assert did[1:] == ["in the Dock", "shown", "front"]
    like_pywebview()                                              # an ordinary window from now on
    assert did[4:] == ["in the Dock", "front"]


def test_clipboard_checks_all_items(cocoa):
    child = NS(types=lambda: ["org.nspasteboard.ConcealedType"])
    assert (
        clips.read(NS(types=lambda: {"text"}, pasteboardItems=lambda: [child])) is None
    )


def test_mac_mini_removes_titlebar_then_restores_original_window(monkeypatch):
    monkeypatch.setitem(
        sys.modules,
        "AppKit",
        NS(NSWindowStyleMaskBorderless=0, NSFloatingWindowLevel=3, NSColor=NS(clearColor=lambda: 'clear')),
    )

    def rect(x, y, w, h):
        return NS(origin=NS(x=x, y=y), size=NS(width=w, height=h))

    initial = rect(20, 20, 1000, 650)
    state = dict(
        frame=initial,
        mask=15,
        minimum=(420, 520),
        level=0,
        transparent=True,
        visibility=1,
    )
    state.update(radius=0, clip=False, layered=False, opaque=True, shadow=False, bg="paper")
    layer = NS(cornerRadius=lambda: state["radius"], masksToBounds=lambda: state["clip"],
               setCornerRadius_=lambda r: state.update(radius=r), setMasksToBounds_=lambda c: state.update(clip=c))
    view = NS(layer=lambda: layer, wantsLayer=lambda: state["layered"],
              setWantsLayer_=lambda v: state.update(layered=v))
    ns = NS(
        isOpaque=lambda: state["opaque"], hasShadow=lambda: state["shadow"], backgroundColor=lambda: state["bg"],
        setOpaque_=lambda v: state.update(opaque=v), setHasShadow_=lambda v: state.update(shadow=v),
        setBackgroundColor_=lambda v: state.update(bg=v), invalidateShadow=lambda: None,
        frame=lambda: state["frame"],
        minSize=lambda: state["minimum"],
        level=lambda: state["level"],
        styleMask=lambda: state["mask"],
        titlebarAppearsTransparent=lambda: state["transparent"],
        titleVisibility=lambda: state["visibility"],
        setLevel_=lambda n: state.update(level=n),
        setStyleMask_=lambda n: state.update(mask=n),
        setMinSize_=lambda n: state.update(minimum=n),
        setTitlebarAppearsTransparent_=lambda n: state.update(transparent=n),
        setTitleVisibility_=lambda n: state.update(visibility=n),
        setFrame_display_animate_=lambda f, *args: state.update(
            frame=f if f is initial else rect(*f[0], *f[1])
        ),
        screen=lambda: NS(visibleFrame=lambda: rect(0, 0, 1440, 900)),
        contentView=lambda: view,
        makeKeyAndOrderFront_=lambda _: None,
        makeFirstResponder_=lambda v: state.update(focus=v),
    )
    mini = native.MacMini()
    mini.apply(ns, 66)
    assert (
        state["mask"] == 0
        and state["frame"].size.height == 66
        and state["focus"] is view
    )
    assert state["clip"] and state["radius"] == 20 and state["shadow"]
    assert not state["opaque"] and state["bg"] == "clear"
    monkeypatch.setattr(native, "_on_main", lambda f: f())
    monkeypatch.setattr(native, "_colour", lambda v: v)
    native.set_title_colour(None, "#121212", mini)
    assert state["bg"] == "clear"
    top = state["frame"].origin.y + 66
    mini.apply(ns, 275)
    assert state["frame"].origin.y + 275 == top and state["mask"] == 0
    assert state["radius"] == 20 and state["clip"]
    mini.apply(ns, 0)
    assert state["opaque"] and state["bg"] == "#121212"
    assert not state["layered"] and not state["clip"] and not state["shadow"] and not state["radius"]
    assert (
        state["frame"] is initial
        and state["mask"] == 15
        and state["minimum"] == (420, 520)
    )
    assert state["level"] == 0 and mini.saved is None


@pytest.mark.parametrize(
    "code,allowed,expected",
    [
        (0, True, ""),
        (77, False, "permission"),
        (1, False, "permission"),
        (1, True, "clipboard"),
        (-6, True, "clipboard"),
    ],
)
def test_mac_editor_exit_and_native_fallback(monkeypatch, code, allowed, expected):
    calls = []
    changes = iter([4, 5])
    board = NS(changeCount=lambda: next(changes), availableTypeFromArray_=lambda types: "public.png")
    monkeypatch.setitem(sys.modules, "AppKit", NS(NSPasteboard=NS(generalPasteboard=lambda: board)))
    monkeypatch.setattr(sys, "platform", "darwin")

    def run(args, **kwargs):
        calls.append(args)
        return 0

    monkeypatch.setattr(mac_snip, "_program", lambda: NS(wait=lambda: calls.append("editor") or code))
    monkeypatch.setattr(mac_snip.subprocess, "call", run)
    monkeypatch.setattr(native, "screen_access", lambda: allowed)
    assert mac_snip.launch() == expected
    assert calls == ["editor"] + [["/usr/sbin/screencapture", "-i", "-c"]] * (expected == "clipboard")


@pytest.fixture
def editors(monkeypatch):
    """The programs that mac_snip starts. `does(line, program)`: what one that was made ahead of time does once its tray
    has asked for it; without an answer it goes on waiting."""
    now = NS(programs=[], does=lambda line, program: None, allowed=True)

    class Program:
        def __init__(self, more={}, **options):
            now.programs.append(self)
            self.code, self.over = None, threading.Event()
            if spare.SPARE_ENV in more:
                assert options["pass_fds"] == [int(more[spare.SPARE_ENV])]
                line = spare.Line(str(socket.dup(int(more[spare.SPARE_ENV]))))
                line.tell("ready")
                threading.Thread(target=lambda: line.click() and now.does(line, self), daemon=True).start()
            else:
                self.end(0)

        def end(self, code):
            if self.code is None:
                self.code = code
                self.over.set()

        def poll(self):
            return self.code

        def wait(self):
            assert self.over.wait(5)
            return self.code

        def kill(self):
            self.end(-9)

    monkeypatch.setattr(mac_snip, "_program", Program)
    monkeypatch.setattr(mac_snip, "_next", None)
    monkeypatch.setattr(spare, "sys", NS(platform="darwin"))
    monkeypatch.setattr(spare, "LATEST", .3)
    monkeypatch.setattr(native, "screen_access", lambda: now.allowed)
    return now


def test_the_next_screenshot_is_made_ahead_of_time(editors):
    def does(line, program):
        line.tell("shown")
        threading.Timer(.7, program.end, (0,)).start()           # the user takes longer than any patience here
    editors.does = does
    mac_snip.prepare()
    mac_snip.prepare()                                           # one is enough
    assert len(editors.programs) == 1
    assert mac_snip.edit() == 0 and len(editors.programs) == 1
    assert mac_snip.edit() == 0 and len(editors.programs) == 2   # nothing was prepared: the ordinary way
    mac_snip.prepare()
    editors.programs[2].kill()                                   # ended while it waited
    mac_snip.prepare()
    assert mac_snip.edit() == 0 and len(editors.programs) == 4
    editors.allowed = False                                      # it would only ask for the permission
    mac_snip.prepare()
    assert len(editors.programs) == 4 and mac_snip._next is None


@pytest.mark.parametrize("why, code, programs", [("hangs", 0, 2), ("breaks down", 0, 2), ("no permission", 77, 1)])
def test_a_waiting_screenshot_that_does_not_come(editors, why, code, programs):
    if why != "hangs":
        editors.does = lambda line, program: program.end({"breaks down": 1, "no permission": 77}[why])
    mac_snip.prepare()
    assert mac_snip.edit() == code and len(editors.programs) == programs
    assert editors.programs[0].poll() == {"hangs": -9, "breaks down": 1, "no permission": 77}[why]


@pytest.mark.parametrize("wanted", [True, False])
def test_a_waiting_screenshot_looks_at_nothing(monkeypatch, tmp_path, wanted):
    from deskmemory import snip

    events, ours = [], []

    def capture():
        events.append("capture")
        return "the screen"

    def editor(cfg, lang, lib, frame):
        events.append((lang, frame))
        return NS(run=lambda: events.append(ours[0].told("shown", 5)))

    for name in ("Quartz", "ScreenCaptureKit"):
        monkeypatch.setitem(sys.modules, name, NS())
    monkeypatch.setitem(sys.modules, "deskmemory.mac_overlay", NS(Editor=editor))
    monkeypatch.setattr(native, "screen_access", lambda **kw: events.append("access") or True)
    monkeypatch.setattr(mac_snip, "acquire", capture)
    monkeypatch.setattr(snip, "Library", lambda cfg: NS(wait=lambda: events.append("saved")))
    code = []

    def program(name, pass_fds):
        monkeypatch.setenv(spare.SPARE_ENV, str(socket.dup(int(name))))
        t = threading.Thread(target=lambda: code.append(mac_snip.run(NS(data_dir=tmp_path), "en")))
        t.start()
        return t
    line, waiting = spare.Line.start(program)
    ours.append(line)
    assert line.told("ready", 5) and events == [] and spare.SPARE_ENV not in os.environ
    if wanted:
        settings = privacy.load_settings(tmp_path)
        settings.ui_lang = "zh-Hant"                             # changed since
        privacy.save_settings(tmp_path, settings)
        line.tell("full")
    else:
        line.end.close()                                         # the tray has ended
    waiting.join(5)
    assert code == [0]
    assert events == (["access", "capture", ("zh-Hant", "the screen"), True, "saved"] if wanted else [])


def test_after_a_screenshot_the_next_one_gets_ready(monkeypatch):
    from deskmemory import snip

    monkeypatch.setattr(sys, "platform", "darwin")
    prepared, closed, going = Mock(), threading.Event(), threading.Event()
    monkeypatch.setattr(mac_snip, "prepare", prepared)
    monkeypatch.setattr(mac_snip, "launch", lambda: going.wait(5) and "")
    service = snip.SnipService(None, None).start()
    service.closed = closed.set
    assert service.trigger()
    service.get_ready()
    prepared.assert_not_called()                                 # not while one is open
    going.set()
    assert closed.wait(5)
    service.get_ready()
    prepared.assert_called_once_with()


def test_screenshot_service_handles_busy_and_delivers_error_once(monkeypatch):
    from deskmemory import snip

    monkeypatch.setattr(sys, "platform", "darwin")
    gate = threading.Event()
    done = threading.Event()

    def fail():
        gate.wait(2)
        raise OSError()

    monkeypatch.setattr(mac_snip, "launch", fail)
    service = snip.SnipService(None, None).start()
    assert service.trigger()
    try:
        assert service.trigger() is False
    finally:
        gate.set()
    for _ in range(100):
        if not service.busy:
            break
        done.wait(0.01)
    assert not service.busy
    assert service.take_notice() == "failed"
    assert service.take_notice() == ""


def test_mac_editor_shared_window_selection_without_tk(cocoa, monkeypatch, tmp_path):
    import importlib.util
    from pathlib import Path
    ak = sys.modules["AppKit"]
    ak.NSWindow = ak.NSView = object
    sys.modules["objc"].IBAction = sys.modules["objc"].python_method = lambda f: f
    sys.modules["Foundation"].NSData = sys.modules["Foundation"].NSString = object
    spec = importlib.util.spec_from_file_location("deskmemory._overlay_test",
                                                  Path(mac_snip.__file__).with_name("mac_overlay.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    editor = module.Editor.__new__(module.Editor)
    area = (100, 100, 800, 650)
    frame = (Image.new("RGB", (1800, 1400)), (0, 0), (900, 700), [(area, "Editor")])
    editor._prepare(NS(data_dir=tmp_path), "zh-Hans", None, frame)
    editor.c = module.Canvas()
    editor.f_done = editor.f_ui = NS(measure=lambda text: len(text)*10)
    monkeypatch.setattr(module, "icon", lambda *a: object())
    monkeypatch.setattr(editor.c, "configure", lambda **kw: None)
    e = NS(x=300, y=300)
    editor.on_move(e)
    editor.on_press(e)
    editor.on_release(e)
    assert editor.mode == "edit" and editor.sel == area
    assert any(kind == "icon" for kind, _, _ in editor.c.items)
    done = []
    monkeypatch.setattr(editor, "finish", lambda **kw: done.append(kw))
    editor.on_press(e)
    editor.on_release(e)
    assert done == [{"title": "Editor"}]


def test_mac_screens_log_uses_native_coordinates(monkeypatch):
    from deskmemory import appwindow

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(native, "screen_map", lambda: {5: (-1440, 0, 1440, 900)})
    monkeypatch.setattr(native, "display_scale", lambda display: 2)
    assert appwindow.screens_line() == "1440x900 pt @2x at (-1440,0)"


@pytest.mark.parametrize("native_ready", [True, False])
def test_mac_snip_without_tk(monkeypatch, native_ready, capsys):
    from deskmemory import snip

    events = []

    def editor(*args):
        if not native_ready:
            raise RuntimeError("No AppKit")
        return NS(run=lambda: events.append("run"))

    monkeypatch.setitem(sys.modules, "deskmemory.mac_overlay", NS(Editor=editor))
    monkeypatch.setitem(sys.modules, "tkinter", None)
    monkeypatch.setattr(native, "screen_access", lambda: True)
    monkeypatch.setattr(mac_snip, "acquire", lambda: object())
    monkeypatch.setattr(snip, "Library", lambda cfg: NS(wait=lambda: events.append("wait")))
    assert mac_snip.run(None, "en") == (0 if native_ready else 78)
    assert events == (["run", "wait"] if native_ready else [])
    assert not capsys.readouterr().err


def test_system_capture_cancel_does_not_report_old_clipboard(monkeypatch):
    board = NS(changeCount=lambda: 4, availableTypeFromArray_=lambda types: "public.png")
    monkeypatch.setitem(sys.modules, "AppKit", NS(NSPasteboard=NS(generalPasteboard=lambda: board)))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(native, "screen_access", lambda: True)
    monkeypatch.setattr(mac_snip, "edit", lambda: 78)
    monkeypatch.setattr(mac_snip.subprocess, "call", lambda args: 0)
    assert mac_snip.launch() == "cancelled"
    changes = iter([4, 5])
    board.changeCount = lambda: next(changes)
    assert mac_snip.launch() == "clipboard"


@pytest.mark.parametrize("fmt", ["text", "public.tab-separated-values-text"])
def test_excel_pasteboard_prefers_text_to_cell_bitmap(cocoa, fmt):
    board = NS(types=lambda: {fmt, "tiff", "png"}, pasteboardItems=list,
               stringForType_=lambda _: "AB0123C456789\t001\n")
    assert clips.read(board, excel=True) == ("text", "AB0123C456789\t001", b"")
    board.pasteboardItems = lambda: [NS(types=lambda: ["org.nspasteboard.ConcealedType"])]
    assert clips.read(board, excel=True) is None
