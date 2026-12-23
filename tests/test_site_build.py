"""12-15: the website as search engines read it (tools/build_site.py)."""
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urljoin

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import build_site  # noqa: E402


def _built(tmp_path):
    site = tmp_path / "site"
    shutil.copytree(ROOT / "site", site)
    build_site.build(site)
    return site, build_site.strings((ROOT / "site" / "index.html").read_text(encoding="utf-8"))


def _image_url(site, name):
    digest = hashlib.sha256((site / "img" / name).read_bytes()).hexdigest()[:12]
    return f"img/{name}?v={digest}"


def test_mascot_urls_follow_the_artwork(tmp_path):
    site, _ = _built(tmp_path)
    for path in [*site.rglob("*.html"), site / "plans.js"]:
        page = path.read_text(encoding="utf-8")
        images = re.findall(r'img/([\w-]+\.png)([^"]*)"', page)
        assert images, path
        for name, query in images:
            assert f"img/{name}{query}" == _image_url(site, name), path
    plans = (site / "plans.js").read_text(encoding="utf-8")
    for asset in ("brain.png", "sunglasses.png"):
        assert f'"/{_image_url(site, asset)}"' in plans


def test_website_uses_desktop_sprite_with_white_eye_highlights():
    from PIL import Image
    from deskmemory import brainicon

    images = ROOT / "site" / "img"
    assert (images / "favicon-32.png").read_bytes() == (images / "brain.png").read_bytes()
    for name, state in (("brain", "recording"), ("brain-safe", "safe"), ("brain-paused", "paused")):
        with Image.open(images / (name + ".png")) as image:
            actual = image.convert("RGBA")
        assert actual.size == (32, 32)
        reference = brainicon.icon(state, 32)
        # Preserve a half-cell glint in the upper-right of each uncovered eye.
        for y in range(32):
            for x in range(32):
                expected = reference.getpixel((x, y))
                if (x, y) in ((9, 18), (21, 18)) and expected == (40, 20, 40, 255):
                    expected = (255, 255, 255, 255)
                assert actual.getpixel((x, y)) == expected, (name, x, y)
    with Image.open(images / "sunglasses.png") as glasses:
        rgba = glasses.convert("RGBA")
        for x, y in brainicon.GLINT:
            assert rgba.getpixel((2*x+1, 2*(brainicon.GLASSES_ROW+y))) == (255, 255, 255, 255)


def test_search_results_get_one_large_icon_at_a_fixed_address(tmp_path):
    """Google recommends a square icon larger than 48x48 and asks that its address stay the
    same, so this one has no ?v= after it. It is the website's brain, six times larger."""
    from PIL import Image

    site, _ = _built(tmp_path)
    for path in site.rglob("*.html"):
        links = re.findall(r'<link rel="icon"[^>]*>', path.read_text(encoding="utf-8"))
        assert len(links) == 1 and 'sizes="192x192"' in links[0], path
        page = f"{build_site.ORIGIN}/{path.relative_to(site).as_posix()}"
        href = re.search(r'href="([^"]*)"', links[0]).group(1)
        assert urljoin(page, href) == build_site.ORIGIN + "/favicon.png", path
    with Image.open(site / "img" / "brain.png") as image:
        brain = image.convert("RGBA")
    with Image.open(site / "favicon.png") as icon:
        assert icon.size == (192, 192)
        assert icon.convert("RGBA").tobytes() == brain.resize((192, 192), Image.Resampling.NEAREST).tobytes()
    # Asked for by name when nobody reads the page's own link.
    with Image.open(site / "favicon.ico") as icon:
        assert icon.info["sizes"] == {(16, 16), (32, 32), (48, 48)}
        assert icon.ico.getimage((32, 32)).convert("RGBA").tobytes() == brain.tobytes()


def test_every_language_has_its_own_page_with_the_words_in_it(tmp_path):
    site, T = _built(tmp_path)
    assert set(T) == set(build_site.PAGES) == {"en", "zhs", "zht"}
    assert T["en"].keys() == T["zhs"].keys() == T["zht"].keys()
    body = lambda p: p[:p.index("<script src=")]
    for lang, (route, code, locale, _) in build_site.PAGES.items():
        page = (site / route.strip("/") / "index.html").read_text(encoding="utf-8")
        t = T[lang]
        assert not re.search(r'data-t="\w+"[^>]*>\s*</', body(page)), "an empty tag was left"
        assert f'<meta name="dm-lang" content="{lang}">' in page
        assert f'<meta property="og:locale" content="{locale}">' in page
        assert f'<link rel="canonical" href="{build_site.ORIGIN}{route}">' in page
        assert f'<html lang="{code}"' in page
        assert page.index('id="demo"') < page.index('id="recallTitle"') < page.index('id="download"') < page.index('id="privacy"')
        assert not re.search(r'<section\b[^>]*class="[^"]*\bonline\b', body(page))
        assert 'id="onlineTitle"' not in body(page)
        assert 'id="online-cost"' in body(page)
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
        assert 'hreflang="zh-Hant" href="https://mydeskmemory.com/zh-hant/"' in page
        prefix = "" if route == "/" else "../"
        for asset in ("style.css", "plans.css", "plans.js", "lang.js", "config.js"):
            digest = hashlib.sha256((site / asset).read_bytes()).hexdigest()[:12]
            assert f'"{prefix}{asset}?v={digest}"' in page
        brain = _image_url(site, "brain.png")
        assert f'src="{prefix}{brain}"' in page and f'href="{prefix}changelog.html"' in page
        assert 'href="#faq"' in page and 'href="https://fonts.googleapis.com' in page
        if prefix:
            assert not re.search(r'(?:src|href)="(?:img|style|plans|lang|config)\b', page)
    for path in (*build_site.OTHER_PAGES, "thanks.html"):
        document = (site / path).read_text(encoding="utf-8")
        for asset in ("style.css", "lang.js", "config.js"):
            digest = hashlib.sha256((site / asset).read_bytes()).hexdigest()[:12]
            assert f'"{asset}?v={digest}"' in document


@pytest.mark.parametrize("lang", ("en", "zhs", "zht"))
def test_structured_data_matches_the_page(tmp_path, lang):
    site, T = _built(tmp_path)
    route, code, *_ = build_site.PAGES[lang]
    page = (site / route.strip("/") / "index.html").read_text(encoding="utf-8")
    blocks = [json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)]
    app = next(b for b in blocks if b["@type"] == "SoftwareApplication")
    faq = next(b for b in blocks if b["@type"] == "FAQPage")
    assert app["offers"]["price"] == "0" and "Windows" in app["operatingSystem"]
    assert app["inLanguage"] == faq["inLanguage"] == code
    cover = "og-en.png" if lang == "en" else "og-zh.png"
    assert app["image"] == "https://mydeskmemory.com/" + _image_url(site, cover)
    assert f'<meta property="og:image" content="{app["image"]}">' in page
    assert (ROOT / "site" / "img" / "og-zh.png").is_file() and (ROOT / "site" / "img" / "og-en.png").is_file()
    # Use the visible questions as the source of truth, so adding one cannot
    # leave either the rendered answers or search metadata out of sync.
    faq_ids = re.findall(r'data-t="faq(\d+)q"', page)
    assert len(faq_ids) >= 14 and len(faq_ids) == len(set(faq_ids))
    expected = [(T[lang][f"faq{i}q"], T[lang][f"faq{i}a"]) for i in faq_ids]
    assert [(q["name"], q["acceptedAnswer"]["text"]) for q in faq["mainEntity"]] == expected
    for i, (question, answer) in zip(faq_ids, expected):
        assert f'data-t="faq{i}q">{build_site.esc(question)}</summary>' in page
        assert f'<p data-t="faq{i}a">{build_site.esc(answer)}</p>' in page
    sitemap = (site / "sitemap.xml").read_text(encoding="utf-8")
    assert f"<loc>{build_site.ORIGIN}{route}</loc>" in sitemap and "privacy.html" in sitemap
    assert 'hreflang="zh-Hant" href="https://mydeskmemory.com/zh-hant/"' in sitemap
    assert "Sitemap: https://mydeskmemory.com/sitemap.xml" in (ROOT / "site" / "robots.txt").read_text()


def test_public_changelog_follows_the_download(tmp_path, monkeypatch):
    from tools import export_changelog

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
