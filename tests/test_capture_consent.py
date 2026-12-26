"""Recording permission across startup, desktop settings and one-off history imports.

No native clipboard, recorder, network listener or real browser profile is used.
"""
import os
import signal
import sys
import threading
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from deskmemory import __main__ as cli
from deskmemory import browser, busy, clipboard, consent, display, privacy, recorder, restore, tray, web
from deskmemory.config import Config
from deskmemory.store import Store
from test_browser import T0, fake_chrome


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    """Connect the actual gate, pause event, settings API and clipboard lifecycle."""
    clock = NS(now=T0 + 3600)
    monkeypatch.setattr(consent, "time", NS(time=lambda: clock.now))
    store = Store(tmp_path / "screenmemory.db", key=os.urandom(32))
    worker = Mock()
    control = recorder.Control()
    gate = consent.RecordingGate(tmp_path, control, worker)
    gate.refresh()
    hooks = NS(consent_changed=gate.refresh, pause=gate.pause, state=lambda: {
        "paused": control.paused.is_set(), "generation": control.paused.generation})
    api = web.Api(store, tmp_path, hooks)
    monkeypatch.setattr(api, "_suits", lambda: {})
    panel = Mock(side_effect=lambda *_: Mock())
    monkeypatch.setattr(clipboard, "Clipboard", panel)
    ui = web.WebUI.__new__(web.WebUI)
    ui.api, ui.token, ui.port = api, "test", 8765
    api._sync_clips = ui._sync_clipboard
    ui._sync_clipboard()
    try:
        yield NS(api=api, worker=worker, panel=panel, gate=gate, control=control, clock=clock)
    finally:
        store.close()


@pytest.mark.parametrize("state", [
    "bad JSON", "[]", "{}", '{"enabled":true}', '{"enabled":1,"first":1,"since":1}',
    '{"enabled":"false","first":1,"since":1}', '{"enabled":true,"first":2,"since":1}',
    '{"enabled":true,"first":0,"since":1}', '{"enabled":true,"first":1,"since":1e999}',
    '{"enabled":true,"first":true,"since":10}', '{"enabled":true,"first":1,"since":"10"}',
])
def test_malformed_state_cannot_start_collectors(tmp_path, state):
    (tmp_path / consent.FILE).write_text(state, encoding="utf8")
    assert consent.choice(tmp_path) is None
    assert consent.since(tmp_path) == consent.first(tmp_path) == 0
    control = recorder.Control()
    start = Mock()
    gate = consent.RecordingGate(tmp_path, control, start)
    gate.refresh()
    gate.pause(False)
    assert control.paused.is_set()
    start.assert_not_called()


def test_query_and_unrelated_settings_do_not_consent(desktop, tmp_path):
    api = desktop.api
    assert api.settings()["capture_enabled"] is None
    assert api.settings()["capture_supported"] and not api.settings()["clipboard"]
    api.set_settings({"capture_enabled": True, "theme": "dark"})
    for value in (1, 0, "true", "false", None, {}, []):
        with pytest.raises(ValueError):
            api.set_capture({"enabled": value})
    assert not api.capture_allowed() and not (tmp_path / consent.FILE).exists()
    desktop.worker.assert_not_called()
    desktop.panel.assert_not_called()


def test_consent_write_failure_never_starts_worker(desktop, tmp_path, monkeypatch):
    with monkeypatch.context() as failure:
        failure.setattr(consent.os, "replace", Mock(side_effect=OSError("disk full")))
        with pytest.raises(OSError):
            desktop.api.set_capture({"enabled": True})
    assert not list(tmp_path.glob(".capture-*"))
    assert not desktop.api.capture_allowed() and consent.choice(tmp_path) is None
    desktop.worker.assert_not_called()
    desktop.panel.assert_not_called()


def test_repeated_grants_preserve_pause_and_reactivation_skips_gap(desktop, tmp_path):
    api, gate, control = desktop.api, desktop.gate, desktop.control
    choices = []
    desktop.worker.side_effect = lambda: choices.append(consent.choice(tmp_path))
    api.set_capture({"enabled": False})
    gate.pause(False)
    assert control.paused.is_set() and consent.choice(tmp_path) is False
    desktop.worker.assert_not_called()
    desktop.panel.assert_not_called()

    first = desktop.clock.now
    assert api.set_capture({"enabled": True}) == {"capture_enabled": True, "clipboard": True}
    panel = api.clips
    assert choices == [True] and not control.paused.is_set()
    gate.pause(True)
    desktop.clock.now += 60
    api.set_capture({"enabled": True})
    assert control.paused.is_set() and consent.since(tmp_path) == first
    assert api.clips is panel and desktop.panel.call_count == 1

    api.set_capture({"enabled": False})
    api.set_capture({"enabled": False})
    panel.close.assert_called_once()
    assert api.clips is None and not api.capture_allowed()
    assert not consent.since(tmp_path) and not consent.first(tmp_path)
    gate.pause(False)
    assert control.paused.is_set()
    desktop.clock.now += 60
    api.set_capture({"enabled": True})
    assert consent.first(tmp_path) == first and consent.since(tmp_path) == desktop.clock.now
    assert not control.paused.is_set() and api.clips is not panel
    assert desktop.panel.call_count == 2
    desktop.worker.assert_called_once()


@pytest.mark.parametrize("manual", [False, True])
@pytest.mark.parametrize("resolution", ["takeover", "heartbeat", "logout", "remote_logout"])
def test_resolving_a_device_conflict_releases_only_its_own_pause(desktop, monkeypatch, manual, resolution):
    from deskmemory import ask, cloud

    api, gate, paused = desktop.api, desktop.gate, desktop.control.paused
    privacy.save_settings(api.data_dir, privacy.Settings(ai_provider="relay"))
    monkeypatch.setattr(ask, "load_ai_key", lambda *_: "synthetic")
    monkeypatch.setattr(cloud, "device", lambda *_: ("local", "current"))
    monkeypatch.setattr(api, "_my_email", lambda: "test@example.invalid")
    response = {"status": 409, "by": {"name": "other"}}
    monkeypatch.setattr(api, "_relay_post", lambda *_: response)
    api.set_capture({"enabled": True})
    if manual:
        gate.pause(True)
    assert api.account_beat(background=True) == {"active": False, "by": "other"}
    assert paused.is_set()
    generation = paused.generation
    assert api.account_beat(background=True)["active"] is False
    assert api.account_takeover().get("error") and paused.is_set()
    response.clear()
    response["ok"] = True
    if resolution == "takeover":
        assert api.account_takeover()["active"]
    elif resolution == "heartbeat":
        assert api.account_beat(background=True)["active"]
    elif resolution == "logout":
        api.logout()
    else:
        response.clear()
        response.update(status=401, error="device_switched")
        assert api.account_beat(background=True)["switched"]
    assert paused.is_set() is manual
    assert paused.generation == generation + int(not manual)
    gate.pause(False)
    assert not paused.is_set()


def test_independent_pauses_never_override_recording_permission(desktop):
    api, gate, paused = desktop.api, desktop.gate, desktop.control.paused
    gate.pause(True, reason="device")
    desktop.worker.assert_not_called()
    api.set_capture({"enabled": True})
    assert paused.is_set()
    generation = paused.generation
    gate.pause(True, reason="merge")
    gate.pause(True)
    gate.pause(False, reason="device")
    gate.pause(False)
    assert paused.is_set() and paused.generation == generation
    api.set_capture({"enabled": False})
    gate.pause(False, reason="merge")
    assert paused.is_set() and paused.generation == generation
    api.set_capture({"enabled": True})
    assert not paused.is_set() and paused.generation == generation + 1
    desktop.worker.assert_called_once()


@pytest.mark.parametrize("choice", [None, False, True])
@pytest.mark.parametrize("desktop_mode", [False, True])
def test_web_start_after_restart_requires_desktop_and_device_consent(
        tmp_path, monkeypatch, choice, desktop_mode):
    if choice is not None:
        consent.configure(tmp_path, choice)
    (tmp_path / "clipboard.enabled").touch()
    store = Store(tmp_path / "screenmemory.db", key=os.urandom(32))
    try:
        ui = web.WebUI.__new__(web.WebUI)
        ui.api, ui.desktop = web.Api(store, tmp_path), desktop_mode
        ui.port, ui.token, ui.thread = 8765, "fixture", Mock()
        panel = Mock()
        monkeypatch.setattr(clipboard, "Clipboard", panel)
        monkeypatch.setattr(web, "sys", NS(platform="win32"))
        monkeypatch.setattr(web.diagnostics, "start", Mock())
        ui.start()
        assert ui.api.capture_allowed() is (choice is True)
        assert bool(ui.api.clips) is (desktop_mode and choice is True)
        assert panel.call_count == int(desktop_mode and choice is True)
    finally:
        store.close()


@pytest.mark.parametrize("choice", [None, False, True])
def test_login_tray_starts_recorder_only_after_consent(tmp_path, monkeypatch, choice):
    from deskmemory import crash, diagnostics, quicksearch, sessionlog, tray_menu

    if choice is not None:
        consent.configure(tmp_path, choice)
    control = recorder.Control()
    started = []

    def thread(*, name, **kwargs):
        def start():
            started.append(name)
            if name == "hotkey":
                control.stop.set()  # leave the fake tray after one setup pass
        return NS(start=start)

    icon = NS(run=lambda setup: setup(icon))
    monkeypatch.setitem(sys.modules, "pystray", Mock())
    monkeypatch.setattr(tray_menu, "icon_class", lambda _: lambda *args: icon)
    monkeypatch.setattr(quicksearch, "WindowModes", Mock())
    monkeypatch.setattr(tray, "sys", NS(platform="test"))
    monkeypatch.setattr(tray, "threading", NS(Thread=thread, Event=threading.Event, Lock=threading.Lock))
    monkeypatch.setattr(busy, "start_up_ends", 0.0)
    monkeypatch.setattr(tray, "first_tray", lambda _: True)
    monkeypatch.setattr(tray, "installer_language", lambda: "en")
    monkeypatch.setattr(tray, "autostart_enabled", Mock())
    monkeypatch.setattr(tray, "autostart_by_default", Mock())
    monkeypatch.setattr(tray, "brainicon_size", lambda: 16)
    monkeypatch.setattr(recorder, "Control", lambda: control)
    monkeypatch.setattr(signal, "signal", Mock())
    monkeypatch.setattr(display, "make_dpi_aware", Mock())
    monkeypatch.setattr(sessionlog, "install", Mock())
    monkeypatch.setattr(crash, "install", Mock())
    monkeypatch.setattr(diagnostics, "start", Mock())
    assert tray.run_tray(Config(data_dir=tmp_path), login=True) == 0
    assert started.count("recorder") == int(choice is True)
    assert tray.autostart_by_default.called is (choice is True)
    assert control.paused.is_set() is (choice is not True)


def test_history_import_needs_separate_confirmation_and_unpaused_recorder(desktop, monkeypatch):
    api, gate = desktop.api, desktop.gate
    discover = Mock(return_value=[])
    monkeypatch.setattr(browser, "find_profiles", discover)
    confirmed = {"confirmed": True}
    assert api.import_past(confirmed) == {"error": "consent"}
    api.set_capture({"enabled": True})
    for request in ({}, {"confirmed": False}, {"confirmed": 1}, {"confirmed": "true"}):
        assert api.import_past(request) == {"error": "consent"}
    gate.pause(True)
    assert api.import_past(confirmed) == {"error": "paused"}
    gate.pause(False)
    with api._history_import:
        assert api.import_past(confirmed) == {"error": "busy"}
    api.set_capture({"enabled": False})
    assert api.import_past(confirmed) == {"error": "consent"}
    discover.assert_not_called()


def test_history_import_excludes_disabled_gap_and_uses_independent_connection(
        desktop, tmp_path, monkeypatch):
    api = desktop.api
    history = fake_chrome(tmp_path)
    monkeypatch.setattr(browser, "find_profiles", lambda *_: [("Chrome", "Default", history)])
    api.set_capture({"enabled": True})
    api.set_capture({"enabled": False})
    desktop.clock.now = T0 + 8000
    api.set_capture({"enabled": True})
    original = browser.import_past

    def load(store, **kwargs):
        assert store.conn is not api.store.conn
        assert store.db_path == api.store.db_path and store.key == api.store.key
        assert kwargs["since"] == T0 + 3600
        return original(store, **kwargs)

    monkeypatch.setattr(browser, "import_past", load)
    assert api.import_past({"confirmed": True}) == {"visits": 2, "downloads": 1}
    assert api.import_past({"confirmed": True}) == {"visits": 0, "downloads": 0}
    assert api.store.conn.execute("SELECT max(ts) FROM web_visits").fetchone()[0] < T0 + 3600
    assert not api.store.get_meta("browser:Chrome:Default:visit")


@pytest.mark.parametrize("change", ["revoke", "pause_resume", "exclusion"])
def test_import_cancels_after_permission_or_rule_change(desktop, monkeypatch, change):
    api = desktop.api
    api.set_capture({"enabled": True})

    def interrupted(store, *, active, **kwargs):
        assert active()
        if change == "revoke":
            api.set_capture({"enabled": False})
        elif change == "pause_resume":
            desktop.gate.pause(True)
            desktop.gate.pause(False)
        else:
            privacy.save_settings(api.data_dir, privacy.Settings(exclude_domains=["example.org"]))
        assert not active()
        return 0, 0

    monkeypatch.setattr(browser, "import_past", interrupted)
    assert api.import_past({"confirmed": True}) == {"error": "paused"}
    assert not api._history_import.locked()


def test_standalone_import_cannot_resume_after_revoke_and_regrant(desktop, monkeypatch):
    api = desktop.api
    api.recorder = None
    api.set_capture({"enabled": True})

    def interrupted(store, *, active, **kwargs):
        assert active()
        api.set_capture({"enabled": False})
        desktop.clock.now += 60
        api.set_capture({"enabled": True})
        assert not active()
        return 0, 0

    monkeypatch.setattr(browser, "import_past", interrupted)
    assert api.import_past({"confirmed": True}) == {"error": "paused"}


@pytest.mark.parametrize("local", [None, False, True])
def test_restore_uses_only_current_device_choice(tmp_path, local):
    folder = tmp_path / "device"
    folder.mkdir()
    target = restore.start_fresh(folder)
    consent.configure(target, local is not True)
    if local is not None:
        consent.configure(folder, local)
    restore.finish_prepare(folder, target, {"from": "fixture"})
    assert consent.choice(target) is local
    if local is True:
        consent.configure(folder, False)  # revoked between preparation and restart
    assert restore.apply_pending(folder)
    assert consent.choice(folder) is (None if local is None else False)


@pytest.mark.parametrize("choice", [None, False])
def test_one_off_cli_and_search_never_grant_desktop_collection(tmp_path, monkeypatch, choice):
    if choice is not None:
        consent.configure(tmp_path, choice)
    monkeypatch.setenv("DESKMEMORY_HOME", str(tmp_path))
    monkeypatch.setattr(display, "make_dpi_aware", Mock())
    monkeypatch.setattr(recorder, "record", Mock())
    monkeypatch.setattr(browser, "find_profiles", Mock(return_value=[]))
    monkeypatch.setattr(browser, "import_all", Mock(return_value=(0, 0)))
    key = os.urandom(32)
    monkeypatch.setattr(cli, "Store", lambda path: Store(path, key=key))
    assert cli.main(["web", "example"]) == 0
    browser.find_profiles.assert_not_called()
    recorder.record.assert_not_called()
    assert cli.main(["record", "--minutes", "1"]) == 0
    recorder.record.assert_called_once()
    assert cli.main(["import-browser"]) == 0
    browser.import_all.assert_called_once()
    assert consent.choice(tmp_path) is choice
