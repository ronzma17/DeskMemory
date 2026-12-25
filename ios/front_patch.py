"""Temporary, never merged: puts a switch between the ways into the app's code, in a checkout that is thrown away.
/tmp/dm-way says which one: P (what is in the code now: after a double-click only an icon in the menu bar again), L (the same, but only
when the window has to come forward), W (the window's own program brings itself forward), or none of them (now)."""
p = "deskmemory/mac_native.py"
s = open(p, encoding="utf-8").read()


def change(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a)
    s = s.replace(a, b)


change('''            app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
            show()
''', '''            was = f"policy {app.activationPolicy()}, active {bool(app.isActive())}"
            if "P" in way():
                app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
            note(f"double-click: {was}, then policy {app.activationPolicy()}, active {bool(app.isActive())}")
            show()
''')
change('''        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is None:
            return False
        return bool(app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps))
    except Exception:
        return False
''', '''        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is None:
            return False
        me = AppKit.NSApplication.sharedApplication()
        if "L" in way() and me.activationPolicy() != AppKit.NSApplicationActivationPolicyAccessory:
            me.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
        was = f"policy {me.activationPolicy()}, active {bool(me.isActive())}"
        done = bool(app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps))
        note(f"menu bar: {was}, asked {done}")
        return done
    except Exception as e:
        note(repr(e))
        return False


def way() -> str:
    try:
        with open("/tmp/dm-way") as f:
            return f.read().strip()
    except OSError:
        return "P"


def note(text) -> None:
    import time
    with open("/tmp/dm-front.log", "a") as f:
        f.write(f"{time.time() % 100:.2f} {text}\\n")
''')
open(p, "w", encoding="utf-8").write(s)
p = "deskmemory/quicksearch.py"
s = open(p, encoding="utf-8").read()
a = "                        window.restore()        # in front now, but if it was minimized it is still in the Dock\n"
change(a, a + '''                        from .mac_native import way
                        if "W" in way():
                            window.show()
''')
open(p, "w", encoding="utf-8").write(s)
