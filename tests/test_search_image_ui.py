"""Open the image that was shown and focus the text that actually matched."""
import pytest
from test_phone_ui import browser, playwright  # noqa: F401
from test_smart_storage import OLD, api  # noqa: F401
from test_smart_viewer import viewer  # noqa: F401


def test_sighting_opens_real_image_but_latest_text_remains_accessible(viewer, api):
    page, image_id, _ = viewer
    latest = api.store.add(ts=OLD.timestamp() + 8, image_path="", app="Calc", window_title="Budget",
                           size=(3840, 2160), dhash="0", text="Total 123 revised")
    response = api.search("Total 123")
    page.evaluate("response => search('Total 123', null, response)", response)
    assert page.locator(".hit").get_attribute("data-id") == str(latest)
    for selector in (".hit .thumb", "#spv .pic"):
        assert f"/api/image/{image_id}?" in page.locator(selector).get_attribute("src")
    assert not page.locator(".nearpic").count()
    label = page.locator("#spv").inner_text()
    assert "匹配画面 · 12:00:00" in label and "最新文字 · 12:00:08" in label and "revised" in label
    page.locator("#spvOpen").click()
    page.locator("#vImg .vMatch").wait_for()
    assert page.evaluate("cur.id") == image_id and "revised" not in page.locator("#vPre").text_content()
    page.locator("#vClose").click()
    page.locator("#spvLatest").click()
    page.locator("#nearOpen").wait_for()
    assert page.evaluate("cur.id") == latest and "revised" in page.locator("#vPre").text_content()


@pytest.mark.parametrize("lang,label", [
    ("en", "Possible match"), ("zh-Hans", "可能匹配"), ("zh-Hant", "可能符合"),
])
def test_suggestion_displays_and_highlights_the_actual_text(viewer, lang, label):
    page, cid, _ = viewer
    page.evaluate("""([id, lang]) => {
        LANG = lang;
        return search("T0tal 123", null, {hits: [], suggestions: [{
            id, ts: 1700000000, title: "Budget", app: "Calc", image: "full",
            snippet: "[Total 123]", suggestion: "Total 123"
        }], web: [], files: [], ms: 1});
    }""", [cid, lang])
    assert label + " · Total 123" in page.locator(".hit .meta").inner_text()
    assert label + " · Total 123" in page.locator("#spv .meta").inner_text()
    page.locator(".hit").dblclick()
    page.locator("#vImg .vMatch").wait_for()
    assert page.evaluate("cur.id") == cid


def test_quick_search_preserves_exact_priority_then_opens_suggested_photo(viewer):
    page, cid, _ = viewer
    page.evaluate("""id => {
        const local = window.fetch;
        window.fetch = (url, opts) => String(url).startsWith('/api/search?')
            ? Response.json({hits: [], files: [{name: "Report", events: []}], suggestions: [{
                id: id + 1, ts: 1700000000, last_ts: 1700000008, title: "Budget", app: "Calc",
                image: "", near: {id, matched: true, ts: 1700000000, image: "full"},
                snippet: "[Total 123]", suggestion: "Total 123"
            }]}) : local(url, opts);
        mini.resume(); mini.mode("mini");
    }""", cid)
    page.locator("#miniQuery").fill("T0tal 123")
    page.locator("#miniQuery").press("Enter")
    assert "Report" in page.locator("#miniRow0").inner_text()
    assert "可能匹配 · Total 123" in page.locator("#miniRow1").inner_text()
    assert "匹配画面" in page.locator("#miniRow1").inner_text()
    page.locator("#miniRow1").click()
    page.locator("#vImg .vMatch").wait_for()
    assert page.evaluate("cur.id") == cid


def test_selected_detail_badge_for_earlier_matching_picture(viewer, api):
    from deskmemory import detail, recorder
    from deskmemory.config import Config
    from test_smart_detail import LINES, sample
    page, native, _ = viewer
    ts = OLD.timestamp() + 120
    pic = sample()
    data = detail.encode(pic, LINES, 16352)
    rel = recorder._write_shot(data, ".detail.preview.dmr", Config(api.data_dir), ts, api.store.key)
    for offset, path in ((0, rel), (5, "")):
        api.store.add(ts=ts + offset, image_path=path, app="Calc", window_title="Invoice",
                      size=pic.size, dhash="0", text="Settlement AB-123456")
    response = api.search("Settlement")
    assert response["hits"][0]["near"]["detail"]
    page.evaluate("response => search('Settlement', null, response)", response)
    assert page.locator(".hit .previewOnly").inner_text() == "局部高清预览"
    page.locator("#spvOpen").click()
    badge = page.locator("#vPreviewOnly")
    badge.wait_for()
    assert badge.inner_text() == "局部高清预览"
    page.evaluate("() => { LANG = 'zh-Hant'; applyLang(); }")
    assert badge.inner_text() == "局部高畫質預覽"
    page.evaluate("() => { LANG = 'en'; applyLang(); }")
    assert badge.inner_text() == "Partial detail" and "original pixels" in badge.get_attribute("title")
    page.evaluate("id => openViewer(id)", native)
    assert badge.is_hidden()
