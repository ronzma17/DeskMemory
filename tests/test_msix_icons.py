import runpy
from pathlib import Path

from PIL import Image

from deskmemory.brainicon import desktop_icon, save_desktop_ico


def test_msix_icons(tmp_path):
    directory = Path(__file__).resolve().parents[1] / "packaging" / "msix"
    runpy.run_path(str(directory / "make_assets.py"))["main"](tmp_path)
    for size in (16, 20, 24, 30, 32, 36, 40, 44, 48, 60, 64, 72, 80, 96, 256):
        expected = desktop_icon(size)
        for suffix in ("", "_altform-unplated", "_altform-lightunplated"):
            with Image.open(tmp_path / f"Square44x44Logo.targetsize-{size}{suffix}.png") as im:
                assert im.size == (size, size)
                assert im.tobytes() == expected.tobytes()
    for base, width, height in (("StoreLogo", 50, 50), ("Square44x44Logo", 44, 44),
                                ("Square150x150Logo", 150, 150), ("Wide310x150Logo", 310, 150),
                                ("SplashScreen", 620, 300)):
        for scale in (100, 125, 150, 200, 400):
            suffix = "" if scale == 100 else f".scale-{scale}"
            with Image.open(tmp_path / f"{base}{suffix}.png") as im:
                assert im.size == ((width * scale + 50) // 100, (height * scale + 50) // 100)
                assert im.getpixel((im.width // 2, im.height // 2))[3] == 255

    # The shipping .ico uses the original tile from 24 px up. Check actual decoded
    # frames too, so a separate design cannot slip back into the Store package.
    ico_path = tmp_path / "desktop.ico"
    save_desktop_ico(ico_path)
    with Image.open(ico_path) as ico:
        for n in (24, 32, 40, 48, 64, 256):
            with Image.open(tmp_path / f"Square44x44Logo.targetsize-{n}.png") as logo:
                assert logo.tobytes() == ico.ico.getimage((n, n)).convert("RGBA").tobytes()
