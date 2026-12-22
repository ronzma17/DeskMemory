"""The card "Found on screen": what kind of loose end, their own words, where and when."""
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from threading import Thread

import pytest

from deskmemory import web
from deskmemory.store import Store
from test_phone_ui import browser  # noqa: F401


@pytest.fixture
def page(browser, tmp_path):  # noqa: F811
    store = Store(tmp_path / "ui.db", bytes(range(32)), threads=True)
    with ThreadingHTTPServer(("127.0.0.1", 0), None) as server:
        server.RequestHandlerClass = web.make_handler(web.Api(store, tmp_path), "test-only", server.server_port)
        thread = Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        page = browser.new_page(reduced_motion="reduce", viewport={"width": 420, "height": 900})
        page.add_init_script("window.fetch = () => new Promise(() => {});")
        page.goto(f"http://127.0.0.1:{server.server_port}/?t=test-only")
        yield page
        page.close()
        server.shutdown()
        thread.join(timeout=5)
    store.close()


def show(page, lang, items):
    return page.evaluate("""([lang, items]) => { LANG = lang; document.body.innerHTML = '<div style="width:394px">' + foundSection(items, true) + '</div>';
        return [...document.querySelectorAll('.foundRow')].map(r => ({text: r.querySelector('.foundText').innerText, kind: r.querySelector('.foundKind')?.innerText || '',
            quote: r.querySelector('.foundQuote')?.innerText || '', from: r.querySelector('[data-found-src]')?.innerText.trim() || '',
            oneLine: r.querySelector('.foundActions').getBoundingClientRect().height < 45})); }""", [lang, items])


def item(**kw):
    return {"id": "a", "day": "2026-12-21", "who": "", "text": "", "quote": "", "screen_id": 1, "key": "", "kind": "", "asked": 0, **kw}


def test_what_the_card_says(page):
    now = datetime.now().replace(hour=9, minute=5, second=0, microsecond=0)
    reply = item(who="王经理", text="回复王经理：40HQ 报价", quote="40HQ 的报价今天能给吗？<b>", key="wechat|王经理", kind="reply", asked=now.timestamp())
    promise = item(who="Lily Zhang", text="Send Lily the packing list", quote="I'll send it tomorrow", key="whatsapp|lilyzhang", kind="promise", asked=(now - timedelta(days=1)).timestamp())
    a, b = show(page, "zh-Hans", [reply, promise])
    assert a == {"text": "等你回复回复王经理：40HQ 报价", "kind": "等你回复", "quote": "“40HQ 的报价今天能给吗？<b>”", "from": "微信 · 今天 09:05", "oneLine": True}
    assert b["kind"] == "你答应的" and b["from"] == "WhatsApp · 昨天" and not b["text"].startswith("Lily Zhang")
    a, b = show(page, "en", [reply, promise])
    assert (a["kind"], a["from"], b["kind"], b["from"]) == ("Needs a reply", "WeChat · Today 09:05", "You promised", "WhatsApp · Yesterday") and b["oneLine"]
    assert show(page, "zh-Hant", [reply])[0]["kind"] == "等你回覆"


def test_one_from_an_older_version_looks_as_before(page):
    a, = show(page, "en", [item(who="Tom", text="Pay the invoice", quote="raw line")])
    assert a == {"text": "Tom · Pay the invoice", "kind": "", "quote": "", "from": "Source", "oneLine": True}
