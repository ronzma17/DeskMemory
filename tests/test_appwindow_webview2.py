"""12-14: the window needs WebView2; without it we open the browser instead of IE."""
import sys
import types

from deskmemory import appwindow


def fake_winreg(values):
    """values: {(root, key): pv or None}"""
    m = types.SimpleNamespace(HKEY_LOCAL_MACHINE="HKLM", HKEY_CURRENT_USER="HKCU",
                              KEY_READ=1, KEY_WOW64_32KEY=2)

    class Key:
        def __init__(self, root, key):
            self.root, self.key = root, key

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def OpenKey(root, key, res, access):
        if values.get((root, key)) is None:
            raise OSError("no key")
        return Key(root, key)

    m.OpenKey = OpenKey
    m.QueryValueEx = lambda k, name: (values[(k.root, k.key)], 1)
    return m


def test_webview2_found_for_all_users(monkeypatch):
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg({("HKLM", appwindow.WEBVIEW2_KEY): "131.0.2903.70"}))
    assert appwindow.webview2_version() == "131.0.2903.70"


def test_webview2_found_for_this_user(monkeypatch):
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg({("HKLM", appwindow.WEBVIEW2_KEY): "0.0.0.0",
                                                            ("HKCU", appwindow.WEBVIEW2_KEY): "131.0"}))
    assert appwindow.webview2_version() == "131.0"


def test_webview2_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg({}))
    assert appwindow.webview2_version() == ""
