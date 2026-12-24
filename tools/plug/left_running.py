"""Temporary: what is still running in the test process when a new test file starts, how much of the processor it takes,
and how long every page of the website test takes to load, with what was still missing when it gave up."""
import collections
import os
import sys
import threading
import time

import pytest

last = [None]
out = open(os.environ["LEFT_LOG"], "w", encoding="utf-8")
began = time.perf_counter()


def say(*words):
    out.write(f"[left {time.perf_counter() - began:7.1f}] " + " ".join(str(w) for w in words) + "\n")
    out.flush()


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    name = item.nodeid.split("::")[0].split("/")[-1]
    watch = "test_site_languages" in name
    if name == last[0] and not watch:
        return
    last[0] = name
    c, t = time.process_time(), time.perf_counter()
    time.sleep(.2)
    used = (time.process_time() - c) / (time.perf_counter() - t)
    names = collections.Counter(th.name.split("-")[0].split(" ")[0] + ":" + getattr(getattr(th, "_target", None), "__qualname__", type(th).__name__)
                                for th in threading.enumerate() if th is not threading.main_thread())
    say(f"{item.nodeid.split('tests/')[-1][:100]}: {used:.0%} of a core, {sum(names.values())} threads", dict(names.most_common(6)) if watch or used > .05 else "")
    if used > .05:
        for ident, frame in sys._current_frames().items():
            th = next((x for x in threading.enumerate() if x.ident == ident), None)
            if th and th is not threading.main_thread():
                f, where = frame, []
                while f and len(where) < 4:
                    where.append(f"{f.f_code.co_filename.replace(chr(92), '/').split('/')[-1]}:{f.f_lineno}")
                    f = f.f_back
                say("    ", th.name[:40], " < ".join(where))


def watch_pages():
    from playwright.sync_api import Page, TimeoutError
    real = Page.goto

    def goto(page, url, **kw):
        if "preview.invalid" not in url:
            return real(page, url, **kw)
        t, open_, log = time.perf_counter(), {}, []
        now = lambda: round(time.perf_counter() - t, 2)          # noqa: E731

        def asked(r):
            open_[r] = now()

        def over(how):
            return lambda r: log.append((how, r.url.split("?")[0][-40:], open_.pop(r, None), now()))
        handlers = {"request": asked, "requestfinished": over("ok"), "requestfailed": over("failed")}
        for event, f in handlers.items():
            page.on(event, f)
        try:
            answer = real(page, url, **kw)
            say(f"     goto {url[23:]}: {now()} s, {len(log)} requests, the slowest", sorted(log, key=lambda x: (x[2] or 0) - x[3])[:2])
            return answer
        except TimeoutError:
            say(f"     GAVE UP on {url[23:]} after {now()} s. Finished:", log, "Still open:", [(r.url[-60:], at) for r, at in open_.items()])
            try:
                say("     it is", page.evaluate("[document.readyState, location.href, performance.now()]"), now())
                page.wait_for_load_state("load", timeout=30000)
                say(f"     loaded after all, after {now()} s", log[-5:])
            except Exception as e:
                say(f"     still not after {now()} s: {type(e).__name__}", "Still open:", [(r.url[-60:], at) for r, at in open_.items()])
            raise
        finally:
            for event, f in handlers.items():
                page.remove_listener(event, f)
    Page.goto = goto


watch_pages()
