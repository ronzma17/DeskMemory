"""AppKit host for the shared screenshot editor. Runs in the snip child only."""
from functools import lru_cache
from io import BytesIO
from types import SimpleNamespace

import AppKit as ak
import objc
from Foundation import NSData, NSString

from . import snip, snipdraw as sd


def image(pil):
    out = BytesIO()
    pil.save(out, "TIFF")
    raw = out.getvalue()
    return ak.NSImage.alloc().initWithData_(NSData.dataWithBytes_length_(raw, len(raw)))


@lru_cache(maxsize=96)
def icon(name, size, color, kind):
    return image(snip.icon_bitmap(name, size, color, kind))


@lru_cache(maxsize=64)
def ink(color):
    return ak.NSColor.colorWithSRGBRed_green_blue_alpha_(*(n / 255 for n in sd._rgb(color)), 1)


def blit(photo, rect):
    photo.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
        rect, ak.NSZeroRect, ak.NSCompositingOperationSourceOver, 1, True, None)


class Font:
    def __init__(self, size):
        self.style = {ak.NSFontAttributeName: ak.NSFont.boldSystemFontOfSize_(size)}

    def measure(self, text):
        return round(NSString.stringWithString_(text).sizeWithAttributes_(self.style).width)


class Canvas:
    """Retain vector commands by layer so mouse movement never re-encodes the screen."""
    def __init__(self):
        self.items = []

    def delete(self, tag):
        self.items = [i for i in self.items if i[2].get("tags") != tag]

    def configure(self, cursor):
        cursors = {"hand2": "pointingHand", "fleur": "openHand", "xterm": "IBeam",
                   "sb_v_double_arrow": "resizeUpDown", "sb_h_double_arrow": "resizeLeftRight",
                   "arrow": "arrow"}
        getattr(ak.NSCursor, cursors.get(cursor, "crosshair") + "Cursor")().set()

    def native_icon(self, name, x, y, s, color, kind, tags):
        n = round(20 * s)
        self.items.append(("icon", ((x-n/2, y-n/2), (n, n)),
                           dict(tags=tags, photo=icon(name, n*2, color, kind))))

    def create_text(self, *pts, **options):
        self.items.append(("text", pts, options))

    def create_rectangle(self, *pts, **options):
        self.items.append(("rectangle", pts, options))

    def create_oval(self, *pts, **options):
        self.items.append(("oval", pts, options))

    def create_polygon(self, *pts, **options):
        self.items.append(("polygon", pts[0] if len(pts) == 1 else pts, options))

    def create_line(self, *pts, **options):
        self.items.append(("line", pts, options))

    def draw(self):
        for kind, p, opts in self.items:
            if kind == "icon":
                blit(opts["photo"], p)
                continue
            if kind == "text":
                text = NSString.stringWithString_(opts["text"])
                style = dict(opts["font"].style)
                style[ak.NSForegroundColorAttributeName] = ink(opts["fill"])
                size = text.sizeWithAttributes_(style)
                x = p[0] if opts.get("anchor") == "w" else p[0] - size.width/2
                text.drawAtPoint_withAttributes_((x, p[1] - size.height/2), style)
                continue
            if kind in ("rectangle", "oval") or opts.get("smooth"):
                xs, ys = p[::2], p[1::2]
                rect = ((min(xs), min(ys)), (max(xs)-min(xs), max(ys)-min(ys)))
                rad = p[0]-min(xs) if opts.get("smooth") else 0
                path = (ak.NSBezierPath.bezierPathWithOvalInRect_(rect) if kind == "oval" else
                        ak.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, rad, rad))
            else:
                path = ak.NSBezierPath.bezierPath()
                path.moveToPoint_(p[:2])
                for pt in zip(p[2::2], p[3::2]):
                    path.lineToPoint_(pt)
                if kind == "polygon":
                    path.closePath()
            if opts.get("fill") and kind != "line":
                ink(opts["fill"]).setFill()
                path.fill()
            stroke = opts.get("fill" if kind == "line" else "outline")
            if stroke:
                ink(stroke).setStroke()
                path.setLineWidth_(opts.get("width", 1))
                path.setLineCapStyle_(1)
                path.stroke()


class DMSnipWindow(ak.NSWindow):
    def canBecomeKeyWindow(self):
        return True


class DMSnipView(ak.NSView):
    def isFlipped(self):
        return True

    def acceptsFirstResponder(self):
        return True

    def drawRect_(self, rect):
        ed = self.editor
        blit(ed.photo, self.bounds())
        x, y, r, b = ed.region or (0, 0, 0, 0)
        ink(snip.INK).colorWithAlphaComponent_(0.55).setFill()
        for strip in [((0, 0), (ed.W, y)), ((0, b), (ed.W, ed.H-b)),
                      ((0, y), (x, b-y)), ((r, y), (ed.W-r, b-y))]:
            ak.NSRectFillUsingOperation(strip, ak.NSCompositingOperationSourceOver)
        ed.c.draw()

    @objc.python_method
    def dispatch(self, event, action):
        p = self.convertPoint_fromView_(event.locationInWindow(), None)
        point = SimpleNamespace(x=round(p.x), y=round(p.y))
        if action == "press" and self.editor.mode == "pick":
            self.editor.on_move(point)
        getattr(self.editor, "on_" + action)(point)
        self.setNeedsDisplay_(True)

    def mouseDown_(self, e):
        self.dispatch(e, "double" if e.clickCount() == 2 and not self.editor.hit(
            e.locationInWindow().x, self.editor.H-e.locationInWindow().y) else "press")

    def mouseDragged_(self, e):
        self.dispatch(e, "drag")

    def mouseUp_(self, e):
        self.dispatch(e, "release")

    def mouseMoved_(self, e):
        self.dispatch(e, "move")

    def rightMouseDown_(self, e):
        self.dispatch(e, "right")

    def keyDown_(self, e):
        if e.keyCode() == 53:
            self.editor.close()
        elif e.keyCode() in (36, 76):
            self.editor.finish()

    def performKeyEquivalent_(self, e):
        ed = self.editor
        if ed.entry is None and e.modifierFlags() & ak.NSEventModifierFlagCommand:
            action = {"c": ed.finish, "s": lambda: ed.finish(to_file=True), "z": ed.undo}.get(
                e.charactersIgnoringModifiers().lower())
            if action:
                action()
                self.setNeedsDisplay_(True)
                return True
        return objc.super(DMSnipView, self).performKeyEquivalent_(e)

    @objc.IBAction
    def commit_(self, sender):
        self.editor.commit_text()
        self.setNeedsDisplay_(True)


class Editor(snip.Overlay):
    def __init__(self, cfg, lang, library, frame):
        self.app = ak.NSApplication.sharedApplication()
        self._prepare(cfg, lang, library, frame)
        self.c = Canvas()
        self.f_ui, self.f_done = Font(12), Font(13)
        self.photo = self.original_photo = image(self.original)
        self.region = None
        height = ak.NSScreen.screens()[0].frame().size.height
        rect = ((self.left, height-self.top-self.H), (self.W, self.H))
        win = self.win = DMSnipWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, ak.NSWindowStyleMaskBorderless, ak.NSBackingStoreBuffered, False)
        win.setTitle_("DeskMemory")
        win.setCollectionBehavior_(ak.NSWindowCollectionBehaviorMoveToActiveSpace |
                                   ak.NSWindowCollectionBehaviorFullScreenAuxiliary)
        win.setLevel_(ak.NSStatusWindowLevel)
        win.setAcceptsMouseMovedEvents_(True)
        self.view = DMSnipView.alloc().initWithFrame_(((0, 0), (self.W, self.H)))
        self.view.editor = self
        win.setContentView_(self.view)
        pos = ak.NSEvent.mouseLocation()
        self.on_move(SimpleNamespace(x=round(pos.x-self.left), y=round(height-pos.y-self.top)))

    def run(self):
        self.win.makeKeyAndOrderFront_(None)
        self.win.makeFirstResponder_(self.view)
        self.app.activateIgnoringOtherApps_(True)
        self.app.run()

    def show_region(self, r):
        self.region = r

    def push(self, box):
        if box:
            self.photo = image(self.work)

    def reset_marks(self):
        self.ops.clear()
        self.work = self.base.copy()
        self.photo = self.original_photo

    def start_text(self, x, y):
        self.text_at = x, y
        size = sd.size_of(self.prefs, "text")
        field = ak.NSTextField.alloc().initWithFrame_(((min(x, self.W-220), min(y, self.H-size-12)),
                                                     (220, size+12)))
        field.setFont_(ak.NSFont.systemFontOfSize_(size))
        field.setTarget_(self.view)
        field.setAction_("commit:")
        self.view.addSubview_(field)
        self.entry = SimpleNamespace(get=field.stringValue, field=field)
        self.win.makeFirstResponder_(field)

    def cancel_text(self):
        if self.entry:
            field, self.entry = self.entry.field, None
            field.removeFromSuperview()
            self.win.makeFirstResponder_(self.view)

    def close(self):
        if not self.closed:
            self.closed = True
            self.win.orderOut_(None)
            self.app.stop_(None)

    def feedback(self, img, sel, message):
        from Foundation import NSDate, NSRunLoop
        import time
        from .mac_snip import work_area
        start = ((sel[0]+sel[2])/2, (sel[1]+sel[3])/2)
        wa = work_area(start)
        end = (wa[2]-64, wa[3]-44)
        preview = img.copy()
        preview.thumbnail((360, 240))
        height = ak.NSScreen.screens()[0].frame().size.height
        view = ak.NSImageView.alloc().initWithFrame_(((0, 0), preview.size))
        view.setImage_(image(preview))
        self.win.setContentView_(view)
        self.win.setIgnoresMouseEvents_(True)
        self.win.setOpaque_(False)
        self.win.setBackgroundColor_(ak.NSColor.clearColor())
        begin = time.monotonic()
        while (t := (time.monotonic()-begin)/0.45) < 1:
            x, y, w, h = snip.flight(t, start, end, preview.size, wa)
            self.win.setFrame_display_(((x, height-y-h), (w, h)), True)
            self.win.setAlphaValue_(min(1, (1-t)*4))
            self.win.orderFrontRegardless()
            NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(1/60))
        self.win.orderOut_(None)
