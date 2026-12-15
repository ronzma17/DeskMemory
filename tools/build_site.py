"""Make the website readable by search engines (12-15). Run when the site is published
(.github/workflows/pages.yml), after export_changelog.py:

* The home page's words are filled in by JavaScript (site/index.html, `const T`), so a search
  engine reading the page itself sees empty tags. This writes the words into the HTML.
* One address per language, so each can be found in its own language's searches:
  site/index.html (English) and site/zh/index.html (简体中文), linked to each other (hreflang).
* The page's description, sharing picture, canonical address, and "structured data" telling
  search engines this is a Windows app (with its price) and listing the FAQ.
* site/sitemap.xml (robots.txt points to it).

It changes the files in place, on the build machine; the files in the repository stay as they are.
    python tools/build_site.py [site_dir]
"""
from __future__ import annotations

import html
import json
import re
import sys
from datetime import date
from pathlib import Path

ORIGIN = "https://mydeskmemory.com"
PAGES = {"en": ("/", "en", "en_US", "img/og-en.png"), "zhs": ("/zh/", "zh-Hans", "zh_CN", "img/og-zh.png")}
OTHER_PAGES = ("changelog.html", "privacy.html", "terms.html")
FAQ_COUNT = 9


def strings(page: str) -> dict:
    i = page.index("const T = ") + len("const T = ")
    return json.JSONDecoder().raw_decode(page, i)[0]


def esc(s: str) -> str:
    return html.escape(s, quote=True)


def fill(page: str, t: dict) -> str:
    """Put each string into its empty data-t element (and data-alt into alt), only in the body
    before the scripts: the same thing lang.js does in the browser."""
    cut = page.index("<script src=")
    body, rest = page[:cut], page[cut:]

    def one(m):
        v = t.get(m.group(3))
        return m.group(0) if not isinstance(v, str) else f"{m.group(1)}{esc(v)}</{m.group(2)}>"

    body = re.sub(r'(<(\w+)\b[^>]*\bdata-t="(\w+)"[^>]*>)\s*</\2>', one, body)
    body = re.sub(r'(<img\b[^>]*\bdata-alt="(\w+)"[^>]*\balt=")[^"]*"',
                  lambda m: f'{m.group(1)}{esc(t.get(m.group(2), ""))}"', body)
    return body + rest


def structured(t: dict, lang: str, version: str) -> str:
    path, code, _, img = PAGES[lang]
    app = {
        "@context": "https://schema.org", "@type": "SoftwareApplication", "name": "DeskMemory",
        "url": ORIGIN + path, "description": t["desc"], "inLanguage": code,
        "applicationCategory": "UtilitiesApplication", "operatingSystem": "Windows 10, Windows 11",
        "image": f"{ORIGIN}/{img}", "downloadUrl": ORIGIN + path + "#download",
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
    }
    if version:
        app["softwareVersion"] = version
    faq = {
        "@context": "https://schema.org", "@type": "FAQPage", "inLanguage": code,
        "mainEntity": [{"@type": "Question", "name": t[f"faq{i}q"],
                        "acceptedAnswer": {"@type": "Answer", "text": t[f"faq{i}a"]}}
                       for i in range(1, FAQ_COUNT + 1) if t.get(f"faq{i}q")],
    }
    out = ""
    for block in (app, faq):
        # "</" can't end the script early: JSON allows "\/" for "/"
        out += '<script type="application/ld+json">' + json.dumps(block, ensure_ascii=False).replace("</", "<\\/") + "</script>\n"
    return out


def head(page: str, t: dict, lang: str, version: str) -> str:
    path, code, locale, img = PAGES[lang]
    title, desc = esc(t["title"]), esc(t["desc"])
    page = re.sub(r'<html lang="[^"]*">', f'<html lang="{code}" data-lang="{lang}">', page, count=1)
    page = re.sub(r"<title>.*?</title>", f"<title>{title}</title>", page, count=1, flags=re.S)
    page = re.sub(r'<meta name="description" content="[^"]*">', f'<meta name="description" content="{desc}">', page, count=1)
    page = re.sub(r'<meta property="og:title" content="[^"]*">', f'<meta property="og:title" content="{title}">', page, count=1)
    page = re.sub(r'<meta property="og:description" content="[^"]*">', f'<meta property="og:description" content="{desc}">', page, count=1)
    page = re.sub(r'<meta property="og:image" content="[^"]*">', f'<meta property="og:image" content="{ORIGIN}/{img}">', page, count=1)
    alts = "".join(f'<link rel="alternate" hreflang="{c}" href="{ORIGIN}{p}">\n' for p, c, _, _ in PAGES.values())
    extra = (f'<meta name="dm-lang" content="{lang}">\n'
             f'<link rel="canonical" href="{ORIGIN}{path}">\n'
             f'{alts}<link rel="alternate" hreflang="x-default" href="{ORIGIN}/">\n'
             f'<meta property="og:type" content="website">\n<meta property="og:url" content="{ORIGIN}{path}">\n'
             f'<meta property="og:site_name" content="DeskMemory">\n<meta property="og:locale" content="{locale}">\n'
             f'<meta property="og:image:width" content="1200">\n<meta property="og:image:height" content="630">\n'
             f'<meta name="twitter:card" content="summary_large_image">\n'
             + structured(t, lang, version))
    return page.replace("</head>", extra + "</head>", 1)


def one_folder_down(page: str) -> str:
    """site/zh/index.html: relative links ("style.css", "img/x.png", "privacy.html") gain "../"."""
    def fix(m):
        url = m.group(2)
        if re.match(r"(?:[a-z]+:|//|/|#|\.\./|\$\{)", url, re.I) or not url:
            return m.group(0)
        return f'{m.group(1)}../{url}"'
    return re.sub(r'(\b(?:src|href)=")([^"]*)"', fix, page)


def version_of(site: Path) -> str:
    m = re.search(r'version:\s*"([^"]+)"', (site / "config.js").read_text(encoding="utf-8"))
    return m.group(1) if m else ""


def sitemap(site: Path) -> str:
    today = date.today().isoformat()
    alts = "".join(f'<xhtml:link rel="alternate" hreflang="{c}" href="{ORIGIN}{p}"/>' for p, c, _, _ in PAGES.values())
    urls = [f"<url><loc>{ORIGIN}{p}</loc><lastmod>{today}</lastmod>{alts}</url>" for p, _, _, _ in PAGES.values()]
    urls += [f"<url><loc>{ORIGIN}/{name}</loc><lastmod>{today}</lastmod></url>" for name in OTHER_PAGES if (site / name).exists()]
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">\n'
            + "\n".join(urls) + "\n</urlset>\n")


def build(site: Path) -> None:
    src = (site / "index.html").read_text(encoding="utf-8")
    T = strings(src)
    version = version_of(site)
    for lang, (path, *_rest) in PAGES.items():
        page = head(fill(src, T[lang]), T[lang], lang, version)
        if path == "/":
            (site / "index.html").write_text(page, encoding="utf-8")
        else:
            out = site / path.strip("/") / "index.html"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(one_folder_down(page), encoding="utf-8")
    (site / "sitemap.xml").write_text(sitemap(site), encoding="utf-8")
    print(f"site: {', '.join(p for p, *_ in PAGES.values())} + sitemap.xml")


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "site")
