"""Optional browser regression tests, with synthetic, entirely local responses."""
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect
ASSETS = Path(__file__).resolve().parents[1] / "dashboard"
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'"
TODAY = "2026-12-21"
SUMMARY = dict(now=1797811200, expires=1797813000, adminId="test", users=[], events=[],
               stars=[], models={}, week=[dict(day=TODAY, new=0, active=0, gifts=0)])
DRIVE = dict(date=TODAY, module="backup", code="drive", os="Windows", version="1.0.1",
             site="drive.py:46", count=2, stage="upload", reason="rate", http=429,
             outcome="failed", last_success="lt24h")
ROWS = [DRIVE, dict(DRIVE, outcome="recovered", http=0, reason="timeout", count=3),
        dict(date="2026-12-20", module="capture", code="denied", os="macOS", version="1.0.0",
             site="mac_native.py:191", count=57)]


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as pw:
        executable = os.getenv("PHONE_CHROMIUM") or pw.chromium.executable_path
        if not Path(executable).is_file():
            pytest.skip("Install Playwright Chromium or set PHONE_CHROMIUM")
        instance = pw.chromium.launch(executable_path=executable)
        yield instance
        instance.close()


@pytest.fixture
def ui(browser):
    page = browser.new_page()
    page.set_default_timeout(4000)
    state = dict(rows=ROWS, calls=[], status=200, truncated=False)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def respond(route):
        request = route.request
        url = urlsplit(request.url)
        assert url.netloc == "dashboard.invalid" and request.method == "GET"
        if url.path == "/admin/":
            return route.fulfill(path=ASSETS / "index.html", headers={"Content-Security-Policy": CSP})
        if url.path.startswith("/admin/assets/"):
            return route.fulfill(path=ASSETS / Path(url.path).name)
        assert request.headers["x-dm-dashboard"] == "1"
        if url.path == "/admin/summary":
            return route.fulfill(json=SUMMARY)
        assert url.path == "/admin/diagnostics" and url.query in ("days=1", "days=7", "days=30")
        days = int(url.query.split("=")[1])
        state["calls"].append(days)
        rows = [r for r in state["rows"] if days > 1 or r["date"] == TODAY]
        route.fulfill(status=state["status"], json=dict(today=TODAY, days=days, rows=rows,
                                                       truncated=state["truncated"]))

    page.route("**/*", respond)
    page.goto("https://dashboard.invalid/admin/")
    expect(page.locator("#title")).to_have_text("运营概览")
    assert state["calls"] == []
    page.click('[data-page="diagnostics"]')
    expect(page.locator(".stats strong")).to_have_text(["62", "5", "2", "3"])
    yield page, state
    page.close()
    assert not errors


def test_filters_chart_and_mobile(ui):
    page, state = ui
    expect(page.locator(".diagRow")).to_have_count(3)
    expect(page.locator(".diagRow").first).to_contain_text("重试恢复")
    expect(page.locator(".diagRow").first).not_to_contain_text("HTTP")
    expect(page.locator(".diagRow").nth(1)).to_contain_text("HTTP 429")
    expect(page.locator(".diagRow").nth(1)).to_contain_text("不足 24 小时")
    page.click('[data-day="2026-12-20"]')
    expect(page.locator(".diagRow")).to_contain_text("mac_native.py:191")
    page.click('[data-day=""]')
    page.select_option("#diagOS", "Windows")
    page.select_option("#diagModule", "backup")
    page.select_option("#diagVersion", "1.0.1")
    expect(page.locator(".stats strong")).to_have_text(["5", "5", "2", "3"])
    page.select_option("#diagOutcome", "failed")
    expect(page.locator(".diagRow")).to_contain_text("限流")
    page.click("#diagReset")
    assert state["calls"] == [7]
    page.select_option("#diagDays", "1")
    expect(page.locator(".diagChart button")).to_have_count(1)
    page.select_option("#diagDays", "30")
    expect(page.locator(".diagChart button")).to_have_count(30)
    assert state["calls"] == [7, 1, 30]
    for width in (1280, 800, 390, 320):
        page.set_viewport_size({"width": width, "height": 800})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_legacy_backup_has_no_inferred_outcome_and_respects_paging(ui):
    page, state = ui
    state["rows"] = [dict(date="2026-12-20", module="backup", code="runtime", os="Windows",
                          version=f"1.0.{n}", site="drive.py:46", count=1) for n in range(16)]
    page.click("#refresh")
    expect(page.locator(".stats strong")).to_have_text(["16", "0", "0", "0"])
    expect(page.locator(".diagRow")).to_have_count(15)
    expect(page.locator(".diagRow .tag")).to_have_count(0)
    page.click("#next")
    expect(page.locator(".diagRow")).to_have_count(1)
    page.select_option("#diagVersion", "1.0.2")
    expect(page.locator(".diagRow")).to_contain_text("1.0.2")
    expect(page.locator("#paging")).to_be_hidden()
    state.update(rows=ROWS)
    page.click("#refresh")
    expect(page.locator("#diagVersion")).to_have_value("1.0.2")
    expect(page.locator(".stats strong")).to_have_text(["0"] * 4)


def test_refresh_empty_error_and_expired_session(ui):
    page, state = ui
    state.update(rows=[], truncated=True)
    page.click("#refresh")
    expect(page.locator(".diagWarning")).to_contain_text("部分上报")
    expect(page.locator(".stats strong")).to_have_text(["0"] * 4)
    expect(page.locator(".diagRow")).to_have_count(0)
    state.update(status=503)
    page.click("#refresh")
    expect(page.locator("#view")).to_contain_text("无法读取")
    state.update(status=403)
    page.click("#refresh")
    expect(page.locator("#shell")).to_be_hidden()
    expect(page.locator("#view")).to_be_empty()
    assert state["calls"] == [7] * 4


def test_diagnostics_sqlite_to_browser(browser, monkeypatch):
    """Route browser requests into the real ASGI app, without opening a socket."""
    import time

    pytest.importorskip("fastapi")
    pytest.importorskip("itsdangerous")
    from fastapi.testclient import TestClient
    from server import auth, relay

    email, password = "owner@example.com", "test-password"
    monkeypatch.setenv("RELAY_SECRET", "isolated-browser-test-secret")
    monkeypatch.setenv("RELAY_ADMINS", email)
    monkeypatch.setenv("RELAY_ALLOWED_EMAILS", email)
    monkeypatch.setenv("RELAY_MAIL_KEY", "")
    monkeypatch.setattr(relay, "usage", relay.Usage(":memory:"))
    monkeypatch.setattr(relay, "_auth", None)
    monkeypatch.setattr(relay, "_diag_budget", {})
    relay.usage.set_account(email, dict(created=time.time() - 5, plan="free",
                                        auth=dict(pw=auth.hash_password(password))))
    client = TestClient(relay.app, base_url="https://dashboard.invalid")
    event = dict(module="backup", site="drive.py:46", os="Windows", version="1.0.1")
    for code, n in [("drive.cleanup.permission.403.failed.lt24h", 1),
                    ("drive.upload.rate.429.recovered.d1_7", 2), ("runtime", 4)]:
        assert client.post("/v1/diagnostics", json=dict(event, code=code, count=n)).status_code == 200

    def forward(route):
        req = route.request
        assert urlsplit(req.url).netloc == "dashboard.invalid"
        client.cookies.clear()  # The browser must supply its own session.
        response = client.request(req.method, req.url, headers=req.all_headers(), content=req.post_data_buffer)
        route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

    page = browser.new_page()
    try:
        page.set_default_timeout(5000)
        page.route("**/*", forward)
        page.goto("https://dashboard.invalid/admin/")
        expect(page.locator("#login button")).to_be_visible()
        page.fill("#login [name=email]", email)
        page.fill("#login [name=password]", password)
        page.click("#login button")
        page.click('[data-page="diagnostics"]')
        expect(page.locator(".stats strong")).to_have_text(["7", "7", "1", "2"])
        expect(page.locator(".diagRow")).to_have_count(3)
        page.select_option("#diagOutcome", "failed")
        expect(page.locator(".diagRow")).to_contain_text("清理失败")
        expect(page.locator(".diagRow")).to_contain_text("距上次已备份的数据库快照 · 不足 24 小时")
        page.select_option("#diagOutcome", "recovered")
        expect(page.locator(".diagRow")).to_contain_text("上传重试恢复")
        expect(page.locator(".diagRow")).to_contain_text("距上次已备份的数据库快照 · 1–7 天")
        page.context.clear_cookies()
        page.click("#refresh")
        expect(page.locator("#shell")).to_be_hidden()
        expect(page.locator("#view")).to_be_empty()
    finally:
        page.close()
        client.close()
        relay.usage.db.close()
