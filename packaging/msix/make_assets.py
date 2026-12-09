"""Draw the Start-menu / Store pictures for the MSIX package from the pixel brain (12-08).

Every picture is drawn on its own whole-number pixel grid (no blurry resizing), the same
way the .ico is. Output: packaging/msix/Assets/ (made at build time, not kept in git).
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from PIL import Image  # noqa: E402

from deskmemory.brainicon import icon  # noqa: E402

OUT = Path(__file__).with_name("Assets")


def brain_on(w: int, h: int, brain: int) -> Image.Image:
    """A canvas w x h (transparent) with the brain drawn at `brain` px, centred."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    b = icon("recording", brain)
    img.alpha_composite(b, ((w - brain) // 2, (h - brain) // 2))
    return img


def main() -> None:
    OUT.mkdir(exist_ok=True)
    pics = {
        "StoreLogo.png": brain_on(50, 50, 48),
        "Square44x44Logo.png": brain_on(44, 44, 32),
        "Square150x150Logo.png": brain_on(150, 150, 96),
        "Wide310x150Logo.png": brain_on(310, 150, 96),
        "SplashScreen.png": brain_on(620, 300, 192),
    }
    # taskbar / Start list sizes: Windows picks the exact size, no scaling
    for n in (16, 24, 32, 48, 256):
        pic = brain_on(n, n, n if n % 16 == 0 else 16)
        pics[f"Square44x44Logo.targetsize-{n}.png"] = pic
        pics[f"Square44x44Logo.targetsize-{n}_altform-unplated.png"] = pic   # no coloured plate behind it
    for name, img in pics.items():
        img.save(OUT / name)
    print(f"wrote {len(pics)} pictures to {OUT}")


if __name__ == "__main__":
    main()
