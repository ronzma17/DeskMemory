"""Temporary, never merged. A pytest plugin: the page tests run in WebKit, like the window of the Mac app, not in Chromium."""
from playwright.sync_api import Playwright

Playwright.chromium = property(lambda self: self.webkit)
