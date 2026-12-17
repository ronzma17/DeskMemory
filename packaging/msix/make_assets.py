"""Generate Windows shell, Store and launch assets from the desktop icon."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from PIL import Image  # noqa: E402

from deskmemory.brainicon import desktop_icon  # noqa: E402

OUT = Path(__file__).with_name("Assets")
TARGETS = (16, 20, 24, 30, 32, 36, 40, 44, 48, 60, 64, 72, 80, 96, 256)
FORMS = ("", "_altform-unplated", "_altform-lightunplated")


def main(out: Path = OUT) -> None:
    out.mkdir(exist_ok=True, parents=True)

    count = 0
    for n in TARGETS:
        pic = desktop_icon(n)
        for form in FORMS:
            pic.save(out / f"Square44x44Logo.targetsize-{n}{form}.png")
            count += 1

    for name, w, h, side in (
        ("StoreLogo", 50, 50, 50),
        ("Square44x44Logo", 44, 44, 44),
        ("Square150x150Logo", 150, 150, 150),
        ("Wide310x150Logo", 310, 150, 150),
        ("SplashScreen", 620, 300, 192),
    ):
        for scale in (100, 125, 150, 200, 400):
            width, height, size = ((x * scale + 50) // 100 for x in (w, h, side))
            canvas = Image.new("RGBA", (width, height))
            canvas.alpha_composite(desktop_icon(size), ((width - size) // 2, (height - size) // 2))
            suffix = "" if scale == 100 else f".scale-{scale}"
            canvas.save(out / f"{name}{suffix}.png")
            count += 1
    print(f"wrote {count} pictures to {out}")


if __name__ == "__main__":
    main()
