"""12-15: the website as search engines read it (tools/build_site.py)."""
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import build_site  # noqa: E402


def _built(tmp_path):
    site = tmp_path / "site"
    shutil.copytree(ROOT / "site", site)
    build_site.build(site)
    return site, build_site.strings((ROOT / "site" / "index.html").read_text(encoding="utf-8"))


def test_every_language_has_its_own_page_with_the_words_in_it(tmp_path):
    site, T = _built(tmp_path)
    en = (site / "index.html").read_text(encoding="utf-8")
    zh = (site / "zh" / "index.html").read_text(encoding="utf-8")
    body = lambda p: p[:p.index("<script src=")]
    assert not re.search(r'data-t="\w+"[^>]*>\s*</', body(en)), "an empty tag was left"
    for page, t, code in ((en, T["en"], "en"), (zh, T["zhs"], "zh-Hans")):
        assert f'<html lang="{code}"' in page
        assert page.index('id="demo"') < page.index('id="recallTitle"') < page.index('id="download"') < page.index('id="privacy"')
        assert 'href="#iphone"' in body(page) and 'id="iphone"' in body(page)
        for field in ("phoneName", "phoneTitle", "phoneSend", "phoneSearch", "phoneRelease"):
            assert build_site.esc(t[field]) in body(page)
        assert "Google Drive" in t["phoneSend"]
        assert "App Store" in t["phoneRelease"]
        downloads = body(page).split('id="download"', 1)[1].split("</section>", 1)[0]
        ios = downloads.split('<h3>iOS</h3>', 1)[1].split("</div>", 1)[0]
        assert build_site.esc(t["iosHint"]) in ios and "App Store" in t["iosHint"]
        assert "DeskMemory: Personal AI" in ios
        assert not re.search(r"<(?:a|button)\b", ios)
        for k in ("h1", "lead", "recallTitle", "recallBody", "recallExample", "room", "classMail", "faq1q", "faq9a", "p3"):
            assert build_site.esc(t[k]) in body(page), k
        assert 'hreflang="zh-Hans" href="https://mydeskmemory.com/zh/"' in page and 'hreflang="x-default"' in page
    assert '<link rel="canonical" href="https://mydeskmemory.com/zh/">' in zh
    # one folder down: its own files are reached with ../ ; in-page and full links are left alone
    for asset in ("style.css", "plans.css", "plans.js", "lang.js", "config.js"):
        digest = hashlib.sha256((site / asset).read_bytes()).hexdigest()[:12]
        assert f'"{asset}?v={digest}"' in en and f'"../{asset}?v={digest}"' in zh
    assert 'src="../img/brain.png"' in zh and 'href="../changelog.html"' in zh
    assert 'href="#faq"' in zh and 'href="https://fonts.googleapis.com' in zh
    assert not re.search(r'(?:src|href)="(?:img|style|plans|lang|config)\b', zh)


def test_structured_data_matches_the_page(tmp_path):
    site, T = _built(tmp_path)
    page = (site / "zh" / "index.html").read_text(encoding="utf-8")
    blocks = [json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)]
    app = next(b for b in blocks if b["@type"] == "SoftwareApplication")
    faq = next(b for b in blocks if b["@type"] == "FAQPage")
    assert app["offers"]["price"] == "0" and "Windows" in app["operatingSystem"]
    assert app["image"] == "https://mydeskmemory.com/img/og-zh.png"
    assert (ROOT / "site" / "img" / "og-zh.png").is_file() and (ROOT / "site" / "img" / "og-en.png").is_file()
    # Use the visible questions as the source of truth, so adding one cannot
    # leave either the rendered answers or search metadata out of sync.
    faq_ids = re.findall(r'<summary data-t="faq(\d+)q">', page)
    assert len(faq_ids) >= 12 and len(faq_ids) == len(set(faq_ids))
    expected = [(T["zhs"][f"faq{i}q"], T["zhs"][f"faq{i}a"]) for i in faq_ids]
    assert [(q["name"], q["acceptedAnswer"]["text"]) for q in faq["mainEntity"]] == expected
    for i, (question, answer) in zip(faq_ids, expected):
        assert f'<summary data-t="faq{i}q">{build_site.esc(question)}</summary>' in page
        assert f'<p data-t="faq{i}a">{build_site.esc(answer)}</p>' in page
    sitemap = (site / "sitemap.xml").read_text(encoding="utf-8")
    assert "<loc>https://mydeskmemory.com/zh/</loc>" in sitemap and "privacy.html" in sitemap
    assert "Sitemap: https://mydeskmemory.com/sitemap.xml" in (ROOT / "site" / "robots.txt").read_text()


def test_public_changelog_follows_the_download(tmp_path, monkeypatch):
    from tools import export_changelog
    import pytest

    entries = [{"version": v} for v in ("1.0.0", "1.0.0-beta.3", "0.9.0")]
    monkeypatch.setattr(export_changelog, "CHANGES", entries)
    output = tmp_path / "changelog.json"
    config = tmp_path / "config.js"
    for index, entry in enumerate(entries):
        version = entry["version"]
        config.write_text(f'// version: "9.9.9"\n  version: "{version}",\n')
        export_changelog.export(tmp_path)
        assert json.loads(output.read_text()) == {"version": version, "entries": entries[index:]}
    previous = output.read_bytes()
    config.write_text('  version: "9.9.9",\n')
    with pytest.raises(ValueError, match="Missing website changelog"):
        export_changelog.export(tmp_path)
    assert output.read_bytes() == previous
