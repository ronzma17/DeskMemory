"""Temporary, never in main: another app, with a text somebody is writing. Notes every key that arrives, every loss of the
keyboard, and the whole text after every change."""
import json
import sys
import time

import AppKit as ak
import objc
from Foundation import NSObject
from PyObjCTools import AppHelper

out = open(sys.argv[1], "w", encoding="utf-8", buffering=1)


def note(what, extra=""):
    out.write(json.dumps([round(time.time(), 3), what, extra]) + "\n")


class DMLetterText(ak.NSTextView):
    def keyDown_(self, e):
        note("key", str(e.characters() or ""))
        objc.super(DMLetterText, self).keyDown_(e)


class DMLetter(NSObject):
    def applicationDidBecomeActive_(self, _):
        note("active")

    def applicationDidResignActive_(self, _):
        note("not active")

    def windowDidBecomeKey_(self, _):
        note("keyboard")

    def windowDidResignKey_(self, _):
        note("no keyboard")

    def textDidChange_(self, _):
        note("text", str(text.string()))


app = ak.NSApplication.sharedApplication()
app.setActivationPolicy_(ak.NSApplicationActivationPolicyRegular)
bar, item, edit = ak.NSMenu.alloc().init(), ak.NSMenuItem.alloc().init(), ak.NSMenu.alloc().initWithTitle_("Edit")
edit.addItemWithTitle_action_keyEquivalent_("Paste", "paste:", "v")
edit.addItemWithTitle_action_keyEquivalent_("Copy", "copy:", "c")
item.setSubmenu_(edit)
bar.addItem_(item)
app.setMainMenu_(bar)
keep = DMLetter.alloc().init()
app.setDelegate_(keep)
area = ak.NSScreen.mainScreen().visibleFrame()
frame = ak.NSMakeRect(area.origin.x + area.size.width - 420, area.origin.y + 40, 400, 300)      # bottom right
window = ak.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
    frame, ak.NSWindowStyleMaskTitled | ak.NSWindowStyleMaskClosable | ak.NSWindowStyleMaskResizable, ak.NSBackingStoreBuffered, False)
window.setTitle_("Somebody's letter")
window.setReleasedWhenClosed_(False)
window.setDelegate_(keep)
text = DMLetterText.alloc().initWithFrame_(ak.NSMakeRect(0, 0, 400, 300))
text.setRichText_(False)
for off in ("setAutomaticSpellingCorrectionEnabled_", "setContinuousSpellCheckingEnabled_", "setAutomaticQuoteSubstitutionEnabled_",
            "setAutomaticDashSubstitutionEnabled_", "setAutomaticTextReplacementEnabled_", "setGrammarCheckingEnabled_", "setAutomaticTextCompletionEnabled_"):
    getattr(text, off)(False)
text.setDelegate_(keep)
window.setContentView_(text)
window.makeKeyAndOrderFront_(None)
window.makeFirstResponder_(text)
app.activateIgnoringOtherApps_(True)
note("open", [round(x) for x in (frame.origin.x, ak.NSScreen.screens()[0].frame().size.height - frame.origin.y - 300, 400, 300)])
AppHelper.runEventLoop()
