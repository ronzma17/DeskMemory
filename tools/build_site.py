"""Make the website readable by search engines (12-15). Run when the site is published
(.github/workflows/pages.yml), after export_changelog.py:

* The home page's words are filled in by JavaScript (site/index.html, `const T`), so a search
  engine reading the page itself sees empty tags. This writes the words into the HTML.
* One address per language, so each can be found in its own language's searches:
  site/index.html (English), site/zh/index.html (简体中文) and site/zh-hant/index.html (繁體中文).
* The page's description, sharing picture, canonical address, and "structured data" telling
  search engines this is a Windows app (with its price) and listing the FAQ.
* site/sitemap.xml (robots.txt points to it).

It changes the files in place, on the build machine; the files in the repository stay as they are.
    python tools/build_site.py [site_dir]
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

ORIGIN = "https://mydeskmemory.com"
PAGES = {
    "en": ("/", "en", "en_US", "img/og-en.png"),
    "zhs": ("/zh/", "zh-Hans", "zh_CN", "img/og-zh.png"),
    "zht": ("/zh-hant/", "zh-Hant", "zh_TW", "img/og-zh.png"),
}
OTHER_PAGES = ("changelog.html", "privacy.html", "terms.html")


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


def structured(t: dict, lang: str, version: str, faq_ids: list[str]) -> str:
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
                       for i in faq_ids],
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
    faq_ids = re.findall(r'<summary\b[^>]*\bdata-t="faq(\d+)q"', page)
    extra = (f'<meta name="dm-lang" content="{lang}">\n'
             f'<link rel="canonical" href="{ORIGIN}{path}">\n'
             f'{alts}<link rel="alternate" hreflang="x-default" href="{ORIGIN}/">\n'
             f'<meta property="og:type" content="website">\n<meta property="og:url" content="{ORIGIN}{path}">\n'
             f'<meta property="og:site_name" content="DeskMemory">\n<meta property="og:locale" content="{locale}">\n'
             f'<meta property="og:image:width" content="1200">\n<meta property="og:image:height" content="630">\n'
             f'<meta name="twitter:card" content="summary_large_image">\n'
             + structured(t, lang, version, faq_ids))
    return page.replace("</head>", extra + "</head>", 1)


def one_folder_down(page: str) -> str:
    """Localized home pages: relative links ("style.css", "img/x.png", "privacy.html") gain "../"."""
    def fix(m):
        url = m.group(2)
        if re.match(r"(?:[a-z]+:|//|/|#|\.\./|\$\{)", url, re.I) or not url:
            return m.group(0)
        return f'{m.group(1)}../{url}"'
    return re.sub(r'(\b(?:src|href)=")([^"]*)"', fix, page)


def version_of(site: Path) -> str:
    m = re.search(r'^\s*version:\s*"([^"]+)"', (site / "config.js").read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else ""


GUIDES = json.loads(Path(__file__).with_name("guides.json").read_text(encoding="utf-8"))
SOURCES = {
    "chrome": ("Google Chrome", "https://support.google.com/chrome/answer/157179?hl="),
    "files": ("Microsoft", "https://support.microsoft.com/en-gb/windows/experience/storage-filemanagement/find-your-files-and-apps-in-windows"),
    "clip": ("Microsoft", "https://support.microsoft.com/en-us/windows/apps/using-the-clipboard"),
}


def guide_path(lang, slug=""):
    return PAGES[lang][0] + "guides/" + (slug + "/" if slug else "")


GUIDE_LABELS = {
    "en": {
        "language": "English", "switch": "Language", "title": "Guides to finding your computer history",
        "intro": "Find a closed tab, a missing file or the work you did this week. Start with the detail you still remember.",
        "caption": "Sample data · Click to enlarge. Features vary by version.",
        "example": "Example", "reference": "Reference", "next": "Read next",
    },
    "zhs": {
        "language": "中文", "switch": "语言", "title": "电脑使用记录与工作回顾指南",
        "intro": "找回刚关掉的网页、昨天的文件，或这一周做过的事。从你还记得的那一点开始。",
        "caption": "示例数据 · 点击放大，界面以安装版本为准。",
        "example": "举个例子", "reference": "参考资料", "next": "接着读",
    },
    "zht": {
        "switch": "語言", "title": "電腦使用記錄與工作回顧指南",
        "intro": "想找回剛關掉的網頁、昨天的檔案，或回顧這週做了什麼？從還記得的線索開始找。",
        "caption": "簡體中文介面範例 · 點選放大，畫面依安裝版本而異。",
        "example": "舉個例子", "reference": "參考資料", "next": "接著讀",
    },
}


def guide_page(lang, slug, t):
    home, code, locale, cover = PAGES[lang]
    labels = GUIDE_LABELS[lang]
    hub = guide_path(lang)
    path = guide_path(lang, slug)
    url = ORIGIN + path
    title, intro = labels["title"], labels["intro"]
    if slug:
        guide = GUIDES[slug]
        data = guide[lang]
        title, intro = data["title"], data["intro"]
        cover = "img/guides/" + guide["image"] + ("-en.jpg" if lang == "en" else "-zh.jpg")
        content = '<ol class="steps">'
        for heading, body in data["steps"]:
            content += f'<li><h2>{esc(heading)}</h2><p>{esc(body)}</p></li>'
        content += '</ol>'
        content += f"""<figure><a href="/{cover}"><img src="/{cover}" alt="{esc(data['caption'])}"></a>
<figcaption>{esc(data['caption'])} {esc(labels['caption'])}</figcaption></figure>
<aside><b>{esc(labels['example'])}</b><p>{esc(data['example'])}</p></aside>"""
        if guide.get("source"):
            name, link = SOURCES[guide["source"]]
            if guide["source"] == "chrome":
                link += code
            content += f'<p class="ref">{esc(labels["reference"])} · <a href="{link}">{name}</a></p>'
        nxt = guide["related"]
        content += f'<a class="next" href="{hub}{nxt}/">{esc(labels["next"])} · {esc(GUIDES[nxt][lang]["title"])} →</a>'
    else:
        content = '<div class="guideGrid">'
        for i, (key, guide) in enumerate(GUIDES.items(), 1):
            data = guide[lang]
            content += f"""<a href="{hub}{key}/"><span aria-hidden="true">0{i}</span>
<h2>{esc(data['title'])}</h2><p>{esc(data['intro'])}</p><strong>{esc(t['guideRead'])}</strong></a>"""
        content += '</div>'
    alternates = ''.join(f'<link rel="alternate" hreflang="{v[1]}" href="{ORIGIN}{guide_path(k, slug)}">\n'
                         for k, v in PAGES.items())
    other = "zhs" if lang == "en" else "en"
    crumbs = [("DeskMemory", home), (t["navGuides"], hub)]
    if slug:
        crumbs.append((title, path))
    graph = {"@context": "https://schema.org", "@graph": [
        {"@type": "Article" if slug else "CollectionPage", "url": url, "headline": title,
         "description": intro, "image": ORIGIN + "/" + cover, "inLanguage": code,
         "author": {"@type": "Organization", "name": "DeskMemory", "url": ORIGIN + "/"}},
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": i, "name": name, "item": ORIGIN + href}
            for i, (name, href) in enumerate(crumbs, 1)]}]}
    ld = json.dumps(graph, ensure_ascii=False).replace("</", "<\\/")
    back = hub if slug else home + "#faq"
    label = t["navGuides" if slug else "navFaq"]
    return f"""<!doctype html>
<html lang="{code}" data-lang="{lang}"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} · DeskMemory</title>
<meta name="description" content="{esc(intro)}">
<link rel="canonical" href="{url}">
{alternates}<link rel="alternate" hreflang="x-default" href="{ORIGIN}{guide_path('en', slug)}">
<meta property="og:url" content="{url}"><meta property="og:locale" content="{locale}">
<meta property="og:type" content="{'article' if slug else 'website'}">
<meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(intro)}">
<meta property="og:image" content="{ORIGIN}/{cover}"><meta name="twitter:card" content="summary_large_image">
<link rel="icon" type="image/png" sizes="192x192" href="/favicon.png"><link rel="stylesheet" href="/style.css">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Pixelify+Sans:wght@700&amp;display=swap">
<script type="application/ld+json">{ld}</script></head>
<body class="reading">
<header><div class="wrap">
<a class="brand" href="{home}"><img class="px" src="/img/brain.png" alt=""><span>DeskMemory</span></a>
<nav>
<a href="{home}#demo">{esc(t['navDemo'])}</a>
<a href="{home}#privacy">{esc(t['navPrivacy'])}</a>
<a href="{home}#pricing">{esc(t['navPricing'])}</a>
<a href="{hub}" aria-current="location">{esc(t['navGuides'])}</a>
<a href="{home}#faq">{esc(t['navFaq'])}</a>
</nav>
<div id="langs" role="group" aria-label="{esc(labels['switch'])}">
<a href="{guide_path(other, slug)}" lang="{PAGES[other][1]}">{esc(GUIDE_LABELS[other]["language"])}</a></div>
<a class="btn-dark" href="{home}#download">{esc(t['download'])}</a></div></header>
<main class="wrap{' article' if slug else ''}">
<a href="{back}">← {esc(label)}</a>
<h1>{esc(title)}</h1><p class="lead">{esc(intro)}</p>
{content}
</main>
<footer><div class="wrap"><span>DeskMemory</span><a href="{hub}">{esc(t['navGuides'])}</a>
<a href="{home}#faq">{esc(t['navFaq'])}</a><a href="{home}#download">{esc(t['download'])}</a></div></footer>
<script>
try {{
  localStorage.setItem("deskmemory-lang", "{lang}");
}} catch (e) {{
  for (const link of document.links) {{
    if (link.origin === location.origin && link.pathname === "{home}") link.search = "?lang={lang}";
  }}
}}
</script></body></html>
"""


def sitemap(site: Path) -> str:
    today = date.today().isoformat()
    alts = "".join(f'<xhtml:link rel="alternate" hreflang="{c}" href="{ORIGIN}{p}"/>' for p, c, _, _ in PAGES.values())
    urls = [f"<url><loc>{ORIGIN}{p}</loc><lastmod>{today}</lastmod>{alts}</url>" for p, _, _, _ in PAGES.values()]
    for slug in ("", *GUIDES):
        links = "".join(f'<xhtml:link rel="alternate" hreflang="{v[1]}" href="{ORIGIN}{guide_path(k, slug)}"/>'
                        for k, v in PAGES.items())
        urls.extend(f"<url><loc>{ORIGIN}{guide_path(k, slug)}</loc>{links}</url>" for k in PAGES)
    urls += [f"<url><loc>{ORIGIN}/{name}</loc><lastmod>{today}</lastmod></url>" for name in OTHER_PAGES if (site / name).exists()]
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">\n'
            + "\n".join(urls) + "\n</urlset>\n")


def build(site: Path) -> None:
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()[:12]

    assets = {f"img/{p.name}": digest(p) for p in (site / "img").glob("*.png")}

    def version_assets(page):
        for asset, version in assets.items():
            for prefix in ("", "/", ORIGIN + "/"):
                url = prefix + asset
                page = page.replace(f'"{url}"', f'"{url}?v={version}"')
        return page

    # Pricing cards create their mascot images at runtime. Hash the script after
    # updating its image URLs, leaving the desktop app's source copy unchanged.
    plans = site / "plans.js"
    plans.write_text(version_assets(plans.read_text(encoding="utf-8")), encoding="utf-8")
    for name in ("style.css", "plans.css", "plans.js", "lang.js", "config.js"):
        assets[name] = digest(site / name)

    for name in (*OTHER_PAGES, "thanks.html", "404.html"):
        document = site / name
        if document.is_file():
            document.write_text(version_assets(document.read_text(encoding="utf-8")), encoding="utf-8")
    src = (site / "index.html").read_text(encoding="utf-8")
    T = strings(src)
    version = version_of(site)
    for lang, (path, *_rest) in PAGES.items():
        page = version_assets(head(fill(src, T[lang]), T[lang], lang, version))
        for slug in ("", *GUIDES):
            target = site / guide_path(lang, slug).strip("/") / "index.html"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(version_assets(guide_page(lang, slug, T[lang])), encoding="utf-8")
        page = page.replace('href="/guides/', f'href="{guide_path(lang)}')
        if path == "/":
            (site / "index.html").write_text(page, encoding="utf-8")
        else:
            out = site / path.strip("/") / "index.html"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(one_folder_down(page), encoding="utf-8")
    (site / "sitemap.xml").write_text(sitemap(site), encoding="utf-8")
    print(f"site: {', '.join(p for p, *_ in PAGES.values())} + sitemap.xml")


def verify_public_download(site: Path):
    config = (site / "config.js").read_text(encoding="utf-8")
    if not re.search(r"^  beta: false,", config, re.M):
        return
    if __package__:
        from .verify_download import verify
    else:
        from verify_download import verify
    version = version_of(site)
    for field, platform in (("download", "windows"), ("macDownload", "arm64"),
                            ("macIntelDownload", "x86_64")):
        # A notarized Mac release can ship independently of the Windows installer.
        pinned = version
        if platform != "windows":
            if re.search(rf'^  {field}: "",', config, re.M):
                continue
            tag = re.search(rf'^  {field}: "[^"]+/releases/download/v([0-9]+[.][0-9]+[.][0-9]+)/', config, re.M)
            if not tag:
                raise ValueError(f"Missing release tag for {field}")
            pinned = tag.group(1)
        url = verify(platform, pinned)
        if not re.search(rf'^  {field}: "{re.escape(url)}",', config, re.M):
            raise ValueError(f"{field} does not match the verified release")


if __name__ == "__main__":
    site = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "site"
    # Keep offline previews local. Verify public files before Pages replaces the live site.
    if os.environ.get("GITHUB_WORKFLOW") == "website":
        verify_public_download(site)
    build(site)
