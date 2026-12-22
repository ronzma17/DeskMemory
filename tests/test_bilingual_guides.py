import html
import json
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

from tools import build_site as web


def test_multilingual_guide_routes_and_visible_faq(tmp_path):
    site = tmp_path / "site"
    shutil.copytree(Path(__file__).resolve().parents[1] / "site", site)
    web.build(site)
    urls = {loc.text for loc in ET.parse(site / "sitemap.xml").iterfind(".//{*}loc")}
    assert web.PAGES["zht"][:3] == ("/zh-hant/", "zh-Hant", "zh_TW")
    for lang, (home, code, locale, _) in web.PAGES.items():
        page = (site / home.strip("/") / "index.html").read_text(encoding="utf8")
        blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', page)
        questions = next(d["mainEntity"] for d in map(json.loads, blocks) if d["@type"] == "FAQPage")
        assert len(questions) == page.count('<details class="faq">') >= 14
        body = html.unescape(page.split("<body")[1].split("<script")[0])
        for item in questions:
            assert item["name"] in body and item["acceptedAnswer"]["text"] in body
        for slug in ("", *web.GUIDES):
            route = web.guide_path(lang, slug)
            assert f'href="{route}"' in body
            assert web.ORIGIN + route in urls
            guide = (site / route.strip("/") / "index.html").read_text(encoding="utf8")
            assert f'<html lang="{code}"' in guide
            assert f'rel="canonical" href="{web.ORIGIN}{route}"' in guide
            assert f'href="{home}#download"' in guide
            assert f'<meta property="og:locale" content="{locale}">' in guide
            assert f'<h1>{web.esc((web.GUIDES[slug] if slug else web.GUIDE_LABELS)[lang]["title"])}</h1>' in guide
            for key, (_, alt, *_) in web.PAGES.items():
                assert f'hreflang="{alt}" href="{web.ORIGIN}{web.guide_path(key, slug)}"' in guide
                if key != lang:
                    assert f'href="{web.guide_path(key, slug)}" lang="{alt}">{web.GUIDE_LABELS[key]["language"]}</a>' in guide
            if slug:
                for heading, detail in web.GUIDES[slug][lang]["steps"]:
                    assert f'<h2>{web.esc(heading)}</h2><p>{web.esc(detail)}</p>' in guide
                image = re.search(r'<img src="/(img/guides/[^"]+)"', guide)
                assert image and (site / image[1]).is_file()
                assert guide.count("<li>") == 3
            else:
                assert all(f'href="{route}{key}/"' in guide for key in web.GUIDES)
