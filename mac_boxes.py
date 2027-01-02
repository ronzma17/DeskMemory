"""Which boxes of braini get a second scroll bar below them on a Mac that always shows scroll bars, and whether one style takes
it away. In Playwright's WebKit, and in the Mac's own (the kind of view the app's window uses). Measures and pictures only.
Only on a disposable GitHub Mac, with the public package, when "boxes" is asked for (try_packages.py). Invented data."""
import json
import subprocess
import sys
import time

FIX = "#modalBody:has(.bwTools) { overflow-x:hidden; }"
# bar: how high the second scroll bar is (0 = there is none). wider: how much the content is wider than the room for it.
# free: the room between the tools and the scroll bar on the right (less than 0 = they are cut off)
MEASURE = """(() => { const m = document.querySelector('#modalBody'), s = getComputedStyle(m);
  return JSON.stringify({bar: m.offsetHeight - m.clientHeight - parseFloat(s.borderTopWidth) - parseFloat(s.borderBottomWidth),
    wider: m.scrollWidth - m.clientWidth, width: m.offsetWidth, room: m.clientWidth, down: m.scrollHeight - m.clientHeight,
    free: Math.round(m.getBoundingClientRect().left + m.clientLeft + m.clientWidth - Math.max(0, ...[...m.querySelectorAll('.bwTools button')].map(b => b.getBoundingClientRect().right)))}); })()"""
CLOSE = "(() => { document.querySelector('#modal').classList.remove('on', 'top'); document.querySelectorAll('dialog[open]').forEach(d => d.close()); return 1; })()"
CHATS = "(() => { me.gift_fresh = false; document.querySelector('#nChats').click(); return 1; })()"
STYLE = "(() => { const s = new CSSStyleSheet(); s.replaceSync(" + json.dumps(FIX) + "); document.adoptedStyleSheets = [...document.adoptedStyleSheets, s]; return 1; })()"
click = lambda what: f"(() => {{ document.querySelector('{what}').click(); return 1; }})()"

OWN = r'''
import json, subprocess, sys, time
from AppKit import NSApplication, NSApplicationActivationPolicyRegular, NSBackingStoreBuffered, NSEventMaskAny, NSStatusWindowLevel, NSWindow
from Foundation import NSDate, NSDefaultRunLoopMode, NSMakeRect, NSURL, NSURLRequest
from WebKit import WKWebView, WKWebViewConfiguration
url, steps, folder = sys.argv[1], json.loads(sys.argv[2]), sys.argv[3]
app = NSApplication.sharedApplication()
app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(20, 20, 1200, 820), 15, NSBackingStoreBuffered, False)
view = WKWebView.alloc().initWithFrame_configuration_(NSMakeRect(0, 0, 1200, 820), WKWebViewConfiguration.alloc().init())
win.setContentView_(view)
win.setLevel_(NSStatusWindowLevel)        # above the app's own window: a page that nobody sees opens no box
win.makeKeyAndOrderFront_(None)
win.orderFrontRegardless()
app.activateIgnoringOtherApps_(True)
app.finishLaunching()
def spin(seconds):
    until = time.monotonic() + seconds
    while time.monotonic() < until:       # like an app: this is how it hears that its window can be seen
        event = app.nextEventMatchingMask_untilDate_inMode_dequeue_(NSEventMaskAny, NSDate.dateWithTimeIntervalSinceNow_(.05), NSDefaultRunLoopMode, True)
        if event:
            app.sendEvent_(event)
def js(code):
    got = []
    view.evaluateJavaScript_completionHandler_(code, lambda value, error: got.append((value, error)))
    until = time.monotonic() + 15
    while not got and time.monotonic() < until:
        spin(.05)
    return got[0] if got else (None, "no answer")
view.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(url)))
spin(7)
print('   the window is active:', bool(win.isKeyWindow()), '| can be seen:', bool(win.occlusionState() & 2), flush=True)
for name, code, rest in steps:
    if code.startswith("zoom "):          # this screen is small: a smaller page is like a larger window
        view.setPageZoom_(float(code[5:]))
        spin(rest)
        continue
    value, error = js(code)
    spin(rest)
    if name.startswith("shot"):
        subprocess.run(["screencapture", "-x", "-o", "-l", str(win.windowNumber()), f"{folder}-{name}.png"])
    elif name or error:
        print("  ", name, value, error or "", flush=True)
'''


def measure(p, name, say):
    got = json.loads(p.evaluate(MEASURE))
    say(f"   {name:28}", got)
    return got


def walk(p, say, shot, check):
    """Every box behind "Tools", then the tools with the style."""
    p.evaluate(CLOSE)
    p.evaluate(CHATS)
    p.wait_for_selector("#brainyEntry", state="visible", timeout=20000)
    p.click("#brainyEntry")
    p.wait_for_selector("#brainyTools", state="visible", timeout=20000)
    p.wait_for_timeout(800)
    p.click("#brainyTools")
    p.wait_for_timeout(700)
    before = measure(p, "Tools", say)
    shot(p, "boxes-tools-before")
    names = p.evaluate("[...document.querySelectorAll('.bwTools button')].map(b => [b.id, b.querySelector('b').innerText])")
    for key, name in names:
        try:
            p.evaluate(CLOSE)
            p.click("#brainyTools", timeout=5000)
            p.click("#" + key, timeout=5000)
            p.wait_for_timeout(900)
            if measure(p, name, say)["bar"] > 0:
                shot(p, "boxes-" + key)
        except Exception as e:
            say(f"   {name:28} not measured: {type(e).__name__}")
    p.evaluate(CLOSE)
    p.evaluate(STYLE)
    p.click("#brainyTools")
    p.wait_for_timeout(700)
    after = measure(p, "Tools, with the style", say)
    shot(p, "boxes-tools-after")
    say("   the second scroll bar was there before:", before["bar"] > 0)
    check("with the style there is no second scroll bar", after["bar"] == 0, after)
    check("and the tools still scroll down", after["down"] > 0, after)


def boxes(_):
    import mac_kit as kit
    from common import NEW, check, picture_file, say
    subprocess.run(["defaults", "write", "-g", "AppleShowScrollBars", "-string", "Always"])      # like a Mac with a mouse
    kit.put(NEW)
    where = kit.start("double-click")
    for name, value in (("welcomed", "1"), ("cloud_ask", "1"), ("week_told", "9999-01-01"), ("boot_ask", "off"), ("signin_ask", "1"),
                        ("nudge", f"{int(time.time())}:signin"), ("upd_download", "0"), ("seen", NEW)):
        kit.ask(where, "/api/flag", {"name": name, "value": value})
    kit.ask(where, "/api/settings", {"skip_login": True})
    kit.ask(where, "/api/capture/consent", {"enabled": False})
    url = f"{where[0]}/?t={where[1]}"
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "playwright", "pyobjc-framework-WebKit"], check=True)
    subprocess.run([sys.executable, "-m", "playwright", "install", "webkit"], check=True, stdout=subprocess.DEVNULL)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.webkit.launch()
        say("   Playwright's WebKit", browser.version)
        p = browser.new_page(viewport={"width": 1200, "height": 820})
        p.goto(url)
        p.wait_for_function("() => !document.body.matches('.boot,.prewel,.auth,.fading,.arriving') && !!document.querySelector('#gearBtn')", timeout=60000)
        p.wait_for_timeout(2500)
        walk(p, say, lambda q, name: q.screenshot(path=picture_file(name)), check)
        browser.close()
    say("   The Mac's own view:", kit.run("sw_vers", "-productVersion"), kit.run("defaults", "read", "/Applications/Safari.app/Contents/Info", "CFBundleShortVersionString"))
    size = "`${innerWidth} x ${innerHeight}`"
    tools = lambda name, shot: [("", click("#brainyTools"), 1), (name, MEASURE, .2), ("size", size, .1), ("shot-" + shot, "1", .3), ("", CLOSE, .3)]
    steps = [("nobody sees the page:", "String(document.hidden)", .1), ("", CLOSE, .3), ("", CHATS, 2), ("", click("#brainyEntry"), 2),
             *tools("Tools", "before"), ("", "zoom .8", 1.5), *tools("Tools, a larger window", "larger-before"), ("", STYLE, .2),
             *tools("Tools, a larger window, with the style", "larger-after"), ("", "zoom 1", 1.5), *tools("Tools, with the style", "after")]
    say(kit.run(sys.executable, "-c", OWN, url, json.dumps(steps), str(picture_file("boxes-own")).removesuffix(".png"), seconds=60))


if __name__ == "__main__":                                                      # here in the cloud, with Chromium: mac_boxes.py <url.txt> <folder>
    from pathlib import Path
    from playwright.sync_api import sync_playwright
    bad = []
    with sync_playwright() as pw:
        b = pw.chromium.launch(ignore_default_args=["--hide-scrollbars"])
        p = b.new_page(viewport={"width": 1200, "height": 820})
        p.goto(Path(sys.argv[1]).read_text().strip())
        p.wait_for_timeout(3000)
        walk(p, print, lambda q, name: q.screenshot(path=f"{sys.argv[2]}/{name}.png"), lambda what, ok, more="": print("PASS" if ok else "FAIL", what, "" if ok else more))
        b.close()
