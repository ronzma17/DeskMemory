"""The button under a to-do's reminder ("Turn on", "去打开") that opens Windows' page for notices, with a real mouse. Is that page in
front, or behind DeskMemory's window? First as it is in the package, then when the page asks first.
The app's window is open, maximised or not. One made-up to-do. Only on a disposable GitHub computer, when "notices" is asked
for (try_packages.py)."""
import subprocess
import time
from datetime import date

NEW_WAY = """() => document.addEventListener('click', async e => {
  if (!e.target.closest?.('[data-noticeson]')) return;
  e.stopImmediatePropagation();
  try { await window.pywebview.api.allow_window_switch(); } catch {}
  api('/api/system/open', {what: 'notices'}).catch(showErr);
}, true)"""
# The line under the times of a to-do says that Windows shows no notices, with the button. Only shown, nothing is switched off
SHOW = "() => { noticesOff = true; document.querySelectorAll('[data-bell]').forEach(el => { el.innerHTML = bellSays(el.dataset.bell); }); }"


def notices_really(p, call, shot, check, no_popup, say, screen, wait):
    import win32api
    import win32gui
    said = lambda: (win32gui.GetClassName(h), win32gui.GetWindowText(h)) if (h := win32gui.GetForegroundWindow()) else ("", "")
    ours = win32gui.FindWindow(None, "DeskMemory")

    def mouse(selector):
        b = p.query_selector(selector).bounding_box()
        left, top = win32gui.ClientToScreen(ours, (0, 0))
        scale = p.evaluate("() => devicePixelRatio")
        win32api.SetCursorPos((round(left + (b["x"] + b["width"] / 2) * scale), round(top + (b["y"] + b["height"] / 2) * scale)))
        time.sleep(.3)
        win32api.mouse_event(2, 0, 0)
        time.sleep(.06)
        win32api.mouse_event(4, 0, 0)

    call("/api/loops/update", {"action": "add", "text": "给 Lena 寄样品", "item": {"due": date.today().isoformat(), "time": "23:30"}})
    no_popup(p)
    win32gui.SetWindowPos(ours, 0, 0, 0, 0, 0, 0x0001 | 0x0004)
    for new in (False, True):
        if new:
            p.evaluate(NEW_WAY)
        for size in ("a normal window", "maximised"):
            what = ("new: " if new else "1.1.0: ") + size
            win32gui.ShowWindow(ours, 3 if size == "maximised" else 1)
            time.sleep(1.5)
            p.evaluate("() => goTodo('', false, 'all')")
            p.wait_for_selector("#todoList .rrow [data-a=info]", timeout=15000)
            p.evaluate("() => { if (!document.querySelector('#rPane [data-bell]')) document.querySelector('#todoList .rrow [data-a=info]').click(); }")
            p.wait_for_selector("#rPane [data-bell]", timeout=15000)
            p.evaluate(SHOW)
            p.query_selector("#rPane [data-noticeson]").scroll_into_view_if_needed()
            p.wait_for_timeout(500)
            say("   ", what, "before the click, in front:", said())
            mouse("#rPane [data-noticeson]")
            began, seen = time.monotonic(), []
            while time.monotonic() - began < 8:
                now = said()
                if not seen or seen[-1][1] != now:
                    seen.append((round(time.monotonic() - began, 1), now))
                time.sleep(.1)
            say("   ", what, "after the click, in front:", seen)
            screen("notices-" + what.replace(": ", "-").replace(" ", "-").replace("1.1.0", "110"))
            running = "SystemSettings.exe" in subprocess.run(["tasklist"], capture_output=True, text=True).stdout
            check(f"{what}: Windows' settings are open", running)
            if new:
                check(f"{what}: and in front", seen[-1][1][1] == "Settings", seen)
            subprocess.run(["taskkill", "/f", "/im", "SystemSettings.exe"], capture_output=True)
            time.sleep(1.5)
