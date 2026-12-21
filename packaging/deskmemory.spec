# PyInstaller recipe for DeskMemory. Build with:  .\packaging\build.ps1
#
# One-FOLDER build (dist\DeskMemory\): starts fast, and the installer can update single
# files. (One-FILE builds unpack themselves to %TEMP% on every start: slow, and
# antivirus programs often flag them.)
#
# Two programs share the same files:
#   DeskMemory.exe      no console window: tray + app window
#   deskmemory-cli.exe  with a console: the commands (stats, recovery, ask ...)
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = SPECPATH + "\\.."

datas = [(ROOT + "\\deskmemory\\web\\index.html", "deskmemory\\web")]
datas += [(ROOT + "\\site\\plans." + ext, "site") for ext in ("js", "css")]
datas += [(ROOT + "\\deskmemory\\web\\clipboard.html", "deskmemory\\web")]
binaries = []
hidden = ["pystray._win32", "server.memory_scope", "PIL.WebPImagePlugin", "PIL.AvifImagePlugin"]

# Packages that load parts of themselves by name at run time; PyInstaller can't see
# those imports by reading the code, so we list everything in them.
for pkg in ("webview", "clr_loader", "pythonnet", "winrt"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hidden += h
datas += collect_data_files("opencc")              # the Simplified <-> Traditional tables
hidden += collect_submodules("watchdog.observers")
hidden += collect_submodules("deskmemory")         # e.g. `from .appwindow import ...` inside functions

a = Analysis(
    [ROOT + "\\packaging\\launcher.py"],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    # not needed on the PC; numpy/scipy/pywt came only from the old imagehash package.
    # 12-15: tkinter IS needed now: the screenshot tool's window (snip.py)
    excludes=["pytest", "server.relay", "server.auth", "server.mail", "server.anthropic",
              "server.dashboard", "server.tests", "server.tools",
              "fastapi", "uvicorn", "numpy", "scipy", "pywt"],
    noarchive=False,
)
# The desktop and relay share one pure Python module. Keep the build receipt in sync.
shared = {name for name, *_ in a.pure if name == "server" or name.startswith("server.")}
if shared != {"server", "server.memory_scope"}:
    raise RuntimeError(f"Unexpected server modules in desktop bundle: {sorted(shared)}")
pyz = PYZ(a.pure)

icon = ROOT + "\\packaging\\deskmemory.ico"
app = EXE(pyz, a.scripts, [], exclude_binaries=True, name="DeskMemory",
          console=False, icon=icon, upx=False)
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="deskmemory-cli",
          console=True, icon=icon, upx=False)
# upx=False: UPX-compressed .exe files are a classic antivirus false alarm.

coll = COLLECT(app, cli, a.binaries, a.datas, name="DeskMemory", upx=False)
