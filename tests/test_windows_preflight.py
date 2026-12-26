"""Offline tests for the disposable Windows checks and the Beta launch boundary."""
import io
import json
import os
from pathlib import Path
from unittest.mock import Mock

import pytest

from tools import beta_desktop as beta, check_windows as preflight


def test_disposable_preflight(tmp_path, monkeypatch):
    monkeypatch.setenv("DESKMEMORY_HOME", "normal")
    monkeypatch.setenv("SCREENMEMORY_HOME", "legacy")
    monkeypatch.setenv("DESKMEMORY_TEST_EMAIL", "qa@example.invalid")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k nonexistent")
    env = preflight.test_environment(tmp_path)
    assert Path(env["DESKMEMORY_HOME"]) == tmp_path / "profile"
    assert not set(env).intersection({"DESKMEMORY_TEST_EMAIL", "SCREENMEMORY_HOME", "PYTEST_ADDOPTS"})
    assert os.environ["DESKMEMORY_HOME"] == "normal"


@pytest.mark.parametrize("element", ["<skipped/>", "<error/>", "<failure/>", None])
def test_incomplete_report_stops_beta(tmp_path, monkeypatch, element):
    calls = []

    def execute(cmd, **kwargs):
        calls.append(cmd)
        body = f"<testcase>{element}</testcase>" if element else ""
        (tmp_path / "tests.xml").write_text(f"<testsuites><testsuite>{body}</testsuite></testsuites>")

    monkeypatch.setattr(preflight.subprocess, "run", execute)
    with pytest.raises(RuntimeError, match="Incomplete"):
        preflight.run(tmp_path, current=True, beta=True)
    assert len(calls) == 1 and "pytest" in calls[0]


def test_passed_report_and_sdk_checks(tmp_path, monkeypatch):
    calls = []

    def execute(cmd, **kwargs):
        calls.append(cmd)
        (tmp_path / "tests.xml").write_text("<testsuites><testsuite><testcase/></testsuite></testsuites>")

    monkeypatch.setattr(preflight.subprocess, "run", execute)
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path))
    preflight.run(tmp_path)
    assert [cmd[4] for cmd in calls] == ["venv", "pip", "pytest"]
    assert not any("AppxPackage" in str(c) or ".ps1" in str(c) for c in calls)
    assert calls[1][0] == calls[2][0] == str(tmp_path / "venv/Scripts/python.exe")


def test_official_beta_requests_only():
    from deskmemory import calendars, config, connect, microsoft, notion

    for url in (beta.READY, beta.GOOGLE_TOKEN, beta.BETA + "/v1/me", notion.server(), *(x["at"] for x in connect.TOOLS.values()),
                calendars.GOOGLE + "mia%40example.com/private-0a/basic.ics", calendars.ICLOUD, "https://p42-caldav.icloud.com:443/1/calendars/",
                "https://api.dida365.com/oauth/token", "https://ticktick.com/.well-known/oauth-authorization-server",
                "https://todoist.com/oauth/access_token", "https://airtable.com/oauth2/v1/token", microsoft.AUTH + "token", microsoft.GRAPH + "/me"):
        beta.restrict_requests("urllib.Request", (url,))
    for url in (config.DEFAULT_RELAY + "/v1/diagnostics", beta.BETA + ".example.org/v1/me",
                beta.BETA + "@example.org/v1/me", beta.BETA.replace("https:", "http:") + "/v1/me",
                notion.HERE + ".example.org/mcp", "https://graph.microsoft.com.example.org/v1.0/me", "https://p42-caldav.icloud.com.example.org/", "https://example.org/https://docs.qq.com/",
                "http://docs.qq.com/", "https://calendar.google.com/calendar/u/0/r",
                "https://www.googleapis.com/drive/v3/files", "https://api.stripe.com/v1/charges"):
        with pytest.raises(PermissionError):
            beta.restrict_requests("urllib.Request", (url,))


@pytest.mark.parametrize("reject", ["stripe_test", "billing_ready", "beta", "redirect", None])
def test_beta_readiness_strict(monkeypatch, reject):
    flags = dict(beta=True, stripe_test=True, billing_ready=True, full_checkout_ready=True)
    if reject in flags:
        flags[reject] = "true"
    response = io.BytesIO(json.dumps(flags).encode())
    response.status = 200
    response.geturl = lambda: "https://example.org" if reject == "redirect" else beta.READY
    opener = Mock()
    opener.open.return_value = response
    monkeypatch.setattr(beta.urllib.request, "build_opener", lambda handler: opener)
    if reject:
        with pytest.raises(RuntimeError):
            beta.check_beta()
    else:
        assert beta.check_beta() is True
    opener.open.assert_called_once_with(beta.READY, timeout=15)


def test_beta_real_loopback_ui(tmp_path, monkeypatch):
    from deskmemory import config, diagnostics, web, tray, __main__ as cli
    from deskmemory.privacy import load_settings

    folder = tmp_path / "test profile"
    folder.mkdir()
    original = config.DEFAULT_RELAY
    original_start = tray.set_autostart
    login = Mock()
    monkeypatch.setattr(cli, "google_login", login)
    monkeypatch.setenv("DESKMEMORY_HOME", str(folder))
    with beta.isolated_ui(folder) as ui:
        assert ui.api.data_dir == folder and ui.api.recorder is None and ui.api.clips is None
        assert config.DEFAULT_RELAY == diagnostics.DEFAULT_RELAY == beta.BETA
        assert load_settings(folder).ai_relay_url == beta.BETA
        assert diagnostics.choice(folder) is False
        assert tray.autostart_enabled() is None
        with pytest.raises(ValueError):
            tray.set_autostart(True)
        cli.google_login(None, beta.BETA, drive=True)
        login.assert_called_once_with(None, beta.BETA, drive=False, progress=None)
        assert b"DeskMemory BETA / TEST ONLY" in web.page_html(folder)
        assert b"<html data-beta-window " in web.page_html(folder)
        assert ui.thread.is_alive()
    assert b"<html data-beta-window " not in web.page_html(folder)
    assert config.DEFAULT_RELAY == diagnostics.DEFAULT_RELAY == original
    assert tray.set_autostart is original_start and not ui.thread.is_alive()
    with pytest.raises(RuntimeError, match="empty"):
        with beta.isolated_ui(folder):
            pytest.fail("must not reuse a populated profile")


def test_package_check_before_success():
    script = (preflight.ROOT / "packaging/msix/make_msix.ps1").read_text(encoding="utf8")
    assert script.index("$tool.FullName pack") < script.index("verify_msix.py $out")
    assert script.index("verify_msix.py $out") < script.index("MSIX verification failed") < script.index("Verified $out")


def test_full_suite_requires_desktop_and_relay(tmp_path, monkeypatch):
    report = tmp_path / "tests.xml"
    app = '<testcase classname="tests.test_appwindow" name="test_launch"/>'
    relay = '<testcase classname="server.tests.test_billing" name="test_payment"/>'
    skipped = '<testcase classname="tests.test_mac_tools" name="test_mac_tray_reopen"><skipped/></testcase>'
    for body in (app, relay, app + relay + skipped.replace("test_mac_tray_reopen", "test_other"),
                 app + relay + '<testcase classname="server.tests.test_relay"><skipped/></testcase>'):
        report.write_text(f"<testsuite>{body}</testsuite>")
        with pytest.raises(RuntimeError, match="Incomplete"):
            preflight.passed_count(report, full=True)
    report.write_text(f"<testsuite>{app}{relay}{skipped}</testsuite>")
    assert preflight.passed_count(report, full=True) == 2
    with pytest.raises(RuntimeError, match="Unexpected skip"):
        preflight.passed_count(report)
    staging = '<testcase classname="tests.test_update_staging" name="{}"><skipped/></testcase>'
    report.write_text(f"<testsuite>{app}{relay}{staging.format('test_mac_private_volume_and_cleanup')}</testsuite>")
    assert preflight.passed_count(report, full=True) == 2
    report.write_text(f"<testsuite>{app}{relay}{staging.format('test_windows_cross_disk_private_stage[ready]')}</testsuite>")
    with pytest.raises(RuntimeError, match="Unexpected skip"):
        preflight.passed_count(report, full=True)
    mac = '<testcase classname="tests.test_phone_mac_packaging" name="{}"><skipped/></testcase>'
    for name in (
        "test_pair_build_runs_without_developer_credentials[args0]",
        "test_launch_only_applies_to_pairing[args2]",
        "test_default_preview_never_loads_pair_hook",
    ):
        report.write_text(f"<testsuite>{app}{relay}{mac.format(name)}</testsuite>")
        assert preflight.passed_count(report, full=True) == 2
    portable = mac.format("test_local_build_isolates_data_and_preserves_login_item")
    report.write_text(f"<testsuite>{app}{relay}{portable}</testsuite>")
    with pytest.raises(RuntimeError, match="Unexpected skip"):
        preflight.passed_count(report, full=True)
    report.write_text(f"<testsuite>{app}{relay}</testsuite>")
    run = Mock()
    monkeypatch.setattr(preflight.subprocess, "run", run)
    monkeypatch.delenv("PHONE_CHROMIUM", raising=False)
    preflight.run(tmp_path, full=True)
    assert {"httpx", "server/requirements.txt", "playwright", "zxing-cpp"} <= set(run.call_args_list[1].args[0])
    assert run.call_args_list[2].args[0][-4:] == ["playwright", "install", "chromium", "--no-shell"]
    assert run.call_args.kwargs["env"]["PLAYWRIGHT_BROWSERS_PATH"] == str(tmp_path / "browsers")
    assert run.call_args.args[0][-2:] == ["tests", "server/tests"]
