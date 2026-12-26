"""Mac clipboard contracts using a synthetic pasteboard and no real desktop."""

import io
import os
import queue
import socket
import sys
import threading
from contextlib import nullcontext
from types import SimpleNamespace as NS
from unittest.mock import Mock, call

import pytest
from PIL import Image

from deskmemory import mac_clipboard as clips
from deskmemory.spare import Line


@pytest.mark.parametrize("pause", ["global", "clipboard"])
def test_pause_skips_reads_and_rebases_on_resume(monkeypatch, tmp_path, pause):
    board = NS(changeCount=lambda: panel.change)
    monkeypatch.setitem(sys.modules, "objc", NS(autorelease_pool=nullcontext))
    monkeypatch.setitem(sys.modules, "AppKit", NS(NSPasteboard=NS(generalPasteboard=lambda: board)))
    monkeypatch.setattr(clips, "Bindings", Mock())
    monkeypatch.setattr(clips, "front", lambda: (12, "test.notes", "Notes"))
    monkeypatch.setattr(clips.mac_native, "active_window", lambda: ("Notes", "Sample"))
    prefs = {"enabled": "1"}
    panel = NS(
        mu=threading.Lock(), seq=None, key="", clip_shortcuts="", clip_keys={"clipboard": "Alt+V"},
        opened=lambda: False, _maintain=lambda keys: None, history=NS(prefs=prefs, add=Mock()),
        api=NS(
            data_dir=tmp_path, lock=NS(valid=lambda _: True),
            recorder=NS(state=lambda: {"paused": panel.paused}),
        ),
    )
    # Baseline, normal copy, pause during decoding, copy while paused,
    # another copy before the first poll on resume, then a fresh copy.
    ticks = iter([1, 2, 3, 4, 5, 6])

    def set_pause(on):
        panel.paused = on and pause == "global"
        prefs["paused"] = "1" if on and pause == "clipboard" else "0"

    def wait(delay):
        assert delay < 0.5, "unexpected error in polling loop"
        panel.change = next(ticks, None)
        set_pause(panel.change == 4)
        return panel.change is None

    reads = []

    def read(_, *, excel):
        assert not excel  # Notes must keep the usual image preference.
        reads.append(panel.change)
        if panel.change == 3:
            set_pause(True)
        return "text", str(panel.change), b""

    panel.stop = NS(wait=wait)
    monkeypatch.setattr(clips, "read", read)
    clips.run(panel)
    assert reads == [2, 3, 6]
    assert panel.history.add.call_args_list == [
        call("Notes", "text", "2", b"", source_pid=12),
        call("Notes", "text", "6", b"", source_pid=12),
    ]


def _copy_source(monkeypatch, icon):
    source = Mock()
    source.processIdentifier.return_value = 12
    source.localizedName.return_value = "Microsoft Excel"
    source.icon.return_value = icon
    lookup = Mock(return_value=source)
    api = NS(runningApplicationWithProcessIdentifier_=lookup)
    monkeypatch.setitem(sys.modules, "AppKit", NS(NSRunningApplication=api))
    return source, lookup


def test_icon_only_reads_the_matching_source_and_tolerates_failure(monkeypatch):
    monkeypatch.setitem(sys.modules, "objc", NS(autorelease_pool=nullcontext))
    source, lookup = _copy_source(monkeypatch, None)
    assert not clips.icon_png(0, "Microsoft Excel")
    lookup.assert_not_called()
    assert not clips.icon_png(12, "Google Chrome")
    lookup.assert_called_once_with(12)
    assert not clips.icon_png(11, "Microsoft Excel")
    source.icon.assert_not_called()
    assert not clips.icon_png(12, "Microsoft Excel")
    source.icon.return_value = NS(TIFFRepresentation=lambda: b"bad image")
    assert not clips.icon_png(12, "Microsoft Excel")
    lookup.side_effect = RuntimeError("process exited")
    assert not clips.icon_png(12, "Microsoft Excel")


@pytest.mark.parametrize("native", [False, True] if sys.platform == "darwin" else [False])
def test_source_icon_is_small_transparent_png(monkeypatch, native):
    image = Image.new("RGBA", (64, 64))
    image.paste((40, 160, 80, 255), (12, 12, 52, 52))
    buf = io.BytesIO()
    image.save(buf, "PNG" if native else "TIFF")
    if native:
        from AppKit import NSImage
        from Foundation import NSData

        raw = buf.getvalue()
        icon = NSImage.alloc().initWithData_(NSData.dataWithBytes_length_(raw, len(raw)))
    else:
        monkeypatch.setitem(sys.modules, "objc", NS(autorelease_pool=nullcontext))
        icon = NS(TIFFRepresentation=buf.getvalue)
    _, lookup = _copy_source(monkeypatch, icon)
    png = clips.icon_png(12, "microsoft excel")
    lookup.assert_called_once_with(12)
    with Image.open(io.BytesIO(png)) as result:
        assert (result.format, result.size, result.mode) == ("PNG", (32, 32), "RGBA")
        assert result.getpixel((0, 0))[3] == 0
        assert result.getpixel((16, 16))[3] == 255


def test_the_trays_end_knows_when_the_panel_closed_itself():
    ends = []

    def run(name, pass_fds):
        assert pass_fds == [int(name)]
        ends.append(Line(str(socket.dup(int(name)))))       # Popen gives the program its own copy
        return "the program"
    tray = clips.PanelLine(run)
    program = ends[0]
    assert tray.proc == "the program" and not tray.wanted()
    tray.request(True)
    assert tray.wanted() and program.hear(5) == "show 1"
    program.tell("closed 1")
    assert not tray.wanted()
    tray.request(True)
    program.tell("closed 1")                                # it was closed before it heard of the second press
    assert tray.wanted() and program.hear(5) == "show 2"
    tray.request(False)
    assert not tray.wanted() and program.hear(5) == "hide 3"
    program.end.close()
    assert not tray.wanted()
    tray.request(True)                                      # no error. That the program has ended, the tray sees itself
    tray.line.end.close()


@pytest.fixture
def shown(monkeypatch, tmp_path):
    """The panel's program with a stand-in for Cocoa. `shown(steps)`: steps run where its event loop would."""
    panel, view, app, timers, ended = Mock(), Mock(), Mock(), [], threading.Event()
    panel.editing = False

    class Delegate:
        def __init_subclass__(cls, **kwargs):
            pass  # Cocoa protocol declarations

        @classmethod
        def alloc(cls):
            return cls()

        def init(self):
            return self

    class Panel:
        alloc = staticmethod(lambda: NS(initWithContentRect_styleMask_backing_defer_=lambda *a: panel))

    class View:
        alloc = staticmethod(lambda: NS(initWithFrame_configuration_=lambda *a: view))

    f = Mock(NSObject=Delegate)
    f.NSTimer.scheduledTimerWithTimeInterval_repeats_block_ = lambda seconds, repeats, work: timers.append((seconds, work))
    f.NSURL.URLWithString_.return_value.port.return_value = 8000
    ak = Mock(NSPanel=Panel, NSWindowStyleMaskNonactivatingPanel=1, NSWindowStyleMaskResizable=2,
              NSWindowStyleMaskBorderless=0, NSWindowCollectionBehaviorMoveToActiveSpace=1,
              NSWindowCollectionBehaviorFullScreenAuxiliary=2)
    ak.NSApplication.sharedApplication.return_value = app
    ak.NSEvent.mouseLocation.return_value = NS(x=60, y=500)
    ak.NSScreen.screens.return_value = []
    ak.NSScreen.mainScreen.return_value.visibleFrame.return_value = NS(
        origin=NS(x=0, y=0), size=NS(width=1024, height=768)
    )
    ak.NSMakeRect = lambda *rect: rect
    todo = queue.Queue()
    for name, module in [
        ("AppKit", ak), ("Foundation", f), ("WebKit", Mock(WKWebView=View)), ("objc", Mock()),
        ("PyObjCTools", NS(AppHelper=NS(callAfter=lambda *work: todo.put(work)))),
    ]:
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(clips.os, "_exit", lambda code: ended.set())
    ours, theirs = socket.socketpair()
    monkeypatch.setenv(clips.PANEL_ENV, str(theirs.detach()))
    now = NS(panel=panel, view=view, timers=timers, ended=ended, tray=Line(ours))

    def says(body, host="127.0.0.1"):
        message = Mock()
        origin = message.frameInfo.return_value.securityOrigin.return_value
        origin.host.return_value, origin.port.return_value = host, 8000
        message.body.return_value = body
        panel.setDelegate_.call_args.args[0].userContentController_didReceiveScriptMessage_(None, message)
    now.says = says

    def asks(what):
        now.tray.tell(what)
        work, *args = todo.get(timeout=5)
        work(*args)
        return view.evaluateJavaScript_completionHandler_.call_args.args[0].split("clipVisibility")[1]
    now.asks = asks
    now.later = lambda seconds: [work(None) for s, work in timers if s == seconds]

    def go(steps):
        def run():
            view.loadRequest_.assert_called_once()
            assert clips.PANEL_ENV not in os.environ
            steps(now)
        app.run.side_effect = run
        clips.show_panel("http://127.0.0.1:8000/clipboard", tmp_path)
        app.run.assert_called_once()
    yield go
    ended.clear()
    ours.close()                                            # the tray is gone: so the panel's program ends
    for listener in [t for t in threading.enumerate() if t.name == "clipboard-show"]:
        listener.join(5)
        assert ended.is_set()


def test_the_panel_waits_hidden_and_shows_when_its_list_is_drawn(shown):
    def steps(now):
        now.says("loaded")
        now.panel.orderFrontRegardless.assert_not_called()
        assert now.asks("show 1") == "(1, 1)"
        # beside the pointer, every time anew
        now.panel.setFrame_display_.assert_called_once_with((72, 46, 293, 486), False)
        now.says("ready 0")                                 # a late answer to something earlier
        now.says("ready 1", host="example.com")
        now.panel.orderFrontRegardless.assert_not_called()
        now.says("ready 1")
        now.panel.orderFrontRegardless.assert_called_once()
        now.later(clips.DRAWN_IN), now.later(clips.ANSWERS_IN), now.later(clips.LOADED_IN)
        now.panel.orderFrontRegardless.assert_called_once()  # not pulled over other windows again
        now.says("close")
        now.panel.orderOut_.assert_called_once()
        assert now.tray.hear(5) == "closed 1"
        now.says("ready 1")                                 # closed meanwhile
        now.panel.orderFrontRegardless.assert_called_once()
        assert now.asks("show 2") == "(2, 1)"
        now.says("ready 2")
        assert now.asks("hide 3") == "(3, 0)"
        assert now.panel.orderFrontRegardless.call_count == now.panel.orderOut_.call_count == 2
        assert now.tray.hear(0) is None and not now.ended.is_set()
    shown(steps)


def test_a_field_that_was_typed_in_lets_go_of_the_keyboard(shown):
    def steps(now):
        now.says("loaded")
        now.asks("show 1")
        now.says("ready 1")
        now.says("edit")
        assert now.panel.editing and now.panel.makeKeyWindow.called
        now.says("close")
        assert not now.panel.editing and now.panel.resignKeyWindow.called
    shown(steps)


@pytest.mark.parametrize("why", ["draws late", "never draws", "never loads", "breaks down"])
def test_a_panel_that_does_not_answer(shown, why):
    def steps(now):
        if why == "never loads":
            now.later(clips.LOADED_IN)
            assert now.ended.is_set()
            return
        now.says("loaded")
        now.asks("show 1")
        if why == "breaks down":
            now.panel.setDelegate_.call_args.args[0].webViewWebContentProcessDidTerminate_(now.view)
        else:
            now.later(clips.DRAWN_IN)
            now.panel.orderFrontRegardless.assert_called_once()     # better than nothing
            if why == "draws late":
                now.says("ready 1")
            now.later(clips.ANSWERS_IN)
        assert now.ended.is_set() is (why != "draws late")          # the next press starts a new one
    shown(steps)
