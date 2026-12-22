"""Chinese text recognition for GitHub's throw-away Windows machines, which come with English only.

    python tools/chinese_recognition.py

Most of what goes wrong in reading a screen goes wrong in Chinese, so the checks should read it too. Windows'
own way to add it (Add-WindowsCapability) takes twelve minutes there. The part that is needed is a file of 2 MB in
Microsoft's image with the optional features of Windows 11 24H2 and Server 2025 (6 GB). This reads only that file
out of it, from Microsoft's server, in about five seconds, and puts it where Windows looks for it.

It changes the Windows folder, so it refuses to run anywhere but on GitHub's machines.
"""
from __future__ import annotations

import io
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

IMAGE = ("https://software-static.download.prss.microsoft.com/dbazure/888969d5-f34g-4e03-ac9d-1f9786c66749/"
         "26100.1.240331-1435.ge_release_amd64fre_CLIENT_LOF_PACKAGES_OEM.iso")
PACKAGE = ("LanguagesAndOptionalFeatures", "Microsoft-Windows-LanguageFeatures-OCR-zh-cn-Package~31bf3856ad364e35~amd64~~.cab")
BLOCK, SECTOR = 2 << 20, 2048


class Remote(io.RawIOBase):
    """A file on a server, of which only the parts that are read are fetched."""
    def __init__(self, url: str):
        self.url, self.pos, self.blocks = url, 0, {}

    def seek(self, pos, whence=0):
        self.pos = pos
        return pos

    def read(self, n=-1):
        out = bytearray()
        while len(out) < n:
            number, start = divmod(self.pos, BLOCK)
            if number not in self.blocks:
                ask = urllib.request.Request(self.url, headers={"Range": f"bytes={number * BLOCK}-{(number + 1) * BLOCK - 1}"})
                with urllib.request.urlopen(ask, timeout=30) as r:
                    if r.status != 206:
                        raise OSError("the server sends whole files only")
                    self.blocks[number] = r.read()
            piece = self.blocks[number][start:start + n - len(out)]
            if not piece:
                break
            out += piece
            self.pos += len(piece)
        return bytes(out)


class Image:
    """Just enough of UDF (ECMA-167) to get one file out of a disc image."""
    def __init__(self, file):
        self.file = file
        anchor = self.sector(256)
        first, count = self.u32(anchor, 20), self.u32(anchor, 16) // SECTOR
        for n in range(first, first + count):
            d = self.sector(n)
            kind = d[0] | d[1] << 8
            if kind == 5:                              # where the partition begins
                self.base = self.u32(d, 188)
            elif kind == 6:                            # where its root folder is described
                files = self.u32(d, 252)
            elif kind == 8:
                break
        self.root = self.u32(self.sector(self.base + files), 404)

    @staticmethod
    def u32(b: bytes, at: int) -> int:
        return int.from_bytes(b[at:at + 4], "little")

    def sector(self, n: int) -> bytes:
        self.file.seek(n * SECTOR)
        return self.file.read(SECTOR)

    def data(self, entry: int) -> bytes:
        e = self.sector(self.base + entry)
        wide = (e[0] | e[1] << 8) == 266               # an extended file entry
        size, extra, places = int.from_bytes(e[56:64], "little"), self.u32(e, 208 if wide else 168), self.u32(e, 212 if wide else 172)
        at, kind = (216 if wide else 176) + extra, e[34] & 7
        if kind == 3:                                  # small ones are kept right there
            return e[at:at + size]
        out = bytearray()
        for o in range(at, at + places, 8 if kind == 0 else 16):
            if n := self.u32(e, o) & 0x3FFFFFFF:
                self.file.seek((self.base + self.u32(e, o + 4)) * SECTOR)
                out += self.file.read(n)
        return bytes(out[:size])

    def folder(self, entry: int) -> dict[str, int]:
        d, at, out = self.data(entry), 0, {}
        while at + 38 <= len(d):
            n, skip = d[at + 19], d[at + 36] | d[at + 37] << 8
            name = d[at + 38 + skip:at + 38 + skip + n]
            if name:
                out[name[1:].decode("utf-16-be" if name[0] == 16 else "latin-1")] = self.u32(d, at + 24)
            at += (38 + skip + n + 3) & ~3
        return out

    def get(self, *path: str) -> bytes:
        entry = self.root
        for name in path:
            entry = self.folder(entry)[name]
        return self.data(entry)


INSTALL = r'''$ErrorActionPreference = "Stop"
expand.exe -F:* "{cab}" "{folder}" | Out-Null
$file = Get-ChildItem -Recurse -File "{folder}" -Filter MsOcrRes.orp | Select-Object -First 1
takeown /f C:\Windows\OCR /r /d y | Out-Null; icacls C:\Windows\OCR /grant "administrators:(OI)(CI)F" /t | Out-Null
New-Item -ItemType Directory -Force C:\Windows\OCR\zh-cn | Out-Null; Copy-Item $file.FullName C:\Windows\OCR\zh-cn\ -Force
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null
"Text recognition now: " + (([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object {{ $_.LanguageTag }}) -join ", ")'''


def main() -> int:
    if sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true":
        print("Only for GitHub's machines. On your own: Settings > Time & language > Language.")
        return 1
    started, folder = time.time(), Path(os.environ["RUNNER_TEMP"]) / "chinese"
    folder.mkdir(exist_ok=True)
    cab = folder / "ocr.cab"
    cab.write_bytes(Image(Remote(IMAGE)).get(*PACKAGE))
    subprocess.run(["powershell", "-NoProfile", "-Command", INSTALL.format(cab=cab, folder=folder)], check=True)
    print(f"({time.time() - started:.0f} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
