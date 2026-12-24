"""Mac clipboard contracts using a synthetic pasteboard and no real desktop."""

import io
import sys
import threading
from contextlib import nullcontext
from types import SimpleNamespace as NS
from unittest.mock import Mock, call

import pytest
from PIL import Image

from deskmemory import mac_clipboard as clips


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
        mu=threading.Lock(), seq=None, key="", clip_shortcuts="", opened=lambda: False,
        history=NS(prefs=prefs, add=Mock()),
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


@pytest.mark.parametrize("fallback_first", [False, True])
def test_show_once_when_ready_or_after_fallback(monkeypatch, tmp_path, fallback_first):
    panel, view, timer, app = Mock(), Mock(), Mock(), Mock()
    timer.isValid.return_value = True
    timer.invalidate.side_effect = lambda: setattr(timer.isValid, "return_value", False)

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
    f.NSTimer.scheduledTimerWithTimeInterval_repeats_block_.return_value = timer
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
    for name, module in [
        ("AppKit", ak), ("Foundation", f), ("WebKit", Mock(WKWebView=View)), ("objc", Mock())
    ]:
        monkeypatch.setitem(sys.modules, name, module)

    def run():
        view.loadRequest_.assert_called_once()
        panel.orderFrontRegardless.assert_not_called()
        if fallback_first:
            _, repeats, callback = f.NSTimer.scheduledTimerWithTimeInterval_repeats_block_.call_args.args
            assert not repeats
            callback(timer)
            timer.invalidate()
        message = Mock()
        origin = message.frameInfo.return_value.securityOrigin.return_value
        origin.host.return_value, origin.port.return_value = "127.0.0.1", 8000
        message.body.return_value = "ready"
        delegate = panel.setDelegate_.call_args.args[0]
        for _ in range(2):
            delegate.userContentController_didReceiveScriptMessage_(None, message)
        panel.orderFrontRegardless.assert_called_once()
        assert not timer.isValid()

    app.run.side_effect = run
    clips.show_panel("http://127.0.0.1:8000/clipboard", tmp_path)
    app.run.assert_called_once()
