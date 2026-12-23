"""Pack game_test.py for somebody who has no Python: one ZIP, unpack it and double-click.

    python tools/make_game_test.py OUT.zip

Works on any computer. Python for Windows comes from nuget.org (python.org's own package, signed by the Python
Software Foundation) and is checked against the hash below; the packages are the ones the app uses, from PyPI.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ("https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg",
          "0eb85c2dfccccf1b17352de4c397f69194035b7d37149eacc16f1147d93de3b8")
PACKAGES = ("mss", "Pillow", "psutil", "opencc-python-reimplemented", "sqlcipher3", "cryptography", "pywin32", "winrt-runtime",
            "winrt-Windows.Foundation", "winrt-Windows.Foundation.Collections", "winrt-Windows.Globalization",
            "winrt-Windows.Graphics.Imaging", "winrt-Windows.Media.Ocr", "winrt-Windows.Storage.Streams",
            "winrt-Windows.Graphics", "winrt-Windows.Graphics.Capture", "winrt-Windows.Graphics.Capture.Interop", "winrt-Windows.Graphics.DirectX",
            "winrt-Windows.Graphics.DirectX.Direct3D11", "winrt-Windows.Graphics.DirectX.Direct3D11.Interop")
SPARE = ("include", "libs", "Lib/site-packages/*", "Lib/ensurepip", "Lib/idlelib", "Lib/lib2to3", "Lib/msilib", "Lib/pydoc_data",
         "Lib/tkinter", "Lib/turtledemo", "Lib/venv", "Lib/test")
SPARE_PACKAGES = ("pythonwin", "win32comext", "win32com", "adodbapi", "isapi", "PyWin32.chm", "win32/Demos", "win32/test",
                  "pycparser", "bin")
NAME = "DeskMemory游戏测试"
START = r"""@echo off
chcp 65001 >nul
if not exist "%~dp0app\python.exe" (
  echo 请先把压缩包解压出来（右键压缩包，选「全部解压缩」），再双击解压出来的「开始测试」。
  pause
  exit /b
)
start "" "%~dp0app\python.exe" -X utf8 "%~dp0app\game_test.py" %*
"""


def build(folder: Path) -> None:
    app = folder / "app"
    data = urllib.request.urlopen(PYTHON[0], timeout=120).read()
    if hashlib.sha256(data).hexdigest() != PYTHON[1]:
        raise SystemExit("Python isn't the expected file")
    with tempfile.TemporaryDirectory() as t:
        package = Path(t) / "python.zip"
        package.write_bytes(data)
        with zipfile.ZipFile(package) as z:
            z.extractall(t, [n for n in z.namelist() if n.startswith("tools/")])
        shutil.move(Path(t) / "tools", app)
    for pattern in SPARE:
        for old in app.glob(pattern):
            shutil.rmtree(old) if old.is_dir() else old.unlink()
    site = app / "Lib/site-packages"
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--no-compile", "--target", site,
                    "--platform", "win_amd64", "--python-version", "3.12", "--implementation", "cp", "--only-binary=:all:", *PACKAGES],
                   check=True)
    for name in SPARE_PACKAGES:
        old = site / name
        if old.exists():
            shutil.rmtree(old) if old.is_dir() else old.unlink()
    for old in list(app.rglob("__pycache__")):
        shutil.rmtree(old, ignore_errors=True)
    shutil.copytree(ROOT / "deskmemory", app / "deskmemory", ignore=shutil.ignore_patterns("web", "__pycache__", "*.pyc"))
    shutil.copy(ROOT / "tools/game_test.py", app)
    (folder / "开始测试.cmd").write_text(START, encoding="utf-8", newline="\r\n")


def main() -> int:
    out = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory() as t:
        folder = Path(t) / NAME
        folder.mkdir()
        build(folder)
        files = sorted((p for p in folder.rglob("*") if p.is_file()), key=lambda p: p.relative_to(folder).as_posix())
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for file in files:
                z.write(file, file.relative_to(folder.parent).as_posix())
        inside = hashlib.sha256()                       # the same wherever it was packed: to know that a tested one is this one
        for file in files:
            if file.name != "RECORD":                   # pip's list of files, a little different on each system
                inside.update(f"{file.relative_to(folder).as_posix()} ".encode()
                              + hashlib.sha256(file.read_bytes().replace(b"\r\n", b"\n")).digest())
    print(f"{out}: {len(files)} files, {out.stat().st_size / 1e6:.0f} MB, content {inside.hexdigest()[:16]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
