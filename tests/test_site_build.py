"""12-15: the website as search engines read it (tools/build_site.py)."""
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
        for k in ("h1", "lead", "faq1q", "faq9a", "p3"):
            assert build_site.esc(t[k]) in body(page), k
        assert 'hreflang="zh-Hans" href="https://mydeskmemory.com/zh/"' in page and 'hreflang="x-default"' in page
    assert '<link rel="canonical" href="https://mydeskmemory.com/zh/">' in zh
    # one folder down: its own files are reached with ../ ; in-page and full links are left alone
    assert 'href="../style.css"' in zh and 'src="../img/brain.png"' in zh and 'href="../changelog.html"' in zh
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
    assert [q["name"] for q in faq["mainEntity"]] == [T["zhs"][f"faq{i}q"] for i in range(1, 10)]
    sitemap = (site / "sitemap.xml").read_text(encoding="utf-8")
    assert "<loc>https://mydeskmemory.com/zh/</loc>" in sitemap and "privacy.html" in sitemap
    assert "Sitemap: https://mydeskmemory.com/sitemap.xml" in (ROOT / "site" / "robots.txt").read_text()
