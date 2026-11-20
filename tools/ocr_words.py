"""Debug: how did each OCR engine split one line into words, and did redaction see it?

    python tools/ocr_words.py 1234            # capture id from `search`; lines with 验证码
    python tools/ocr_words.py 1234 password   # or any other word

Prints, per engine: the raw words OCR returned, the line rebuilt from them (what
the black-box step looks at), and what redaction found in it. Then the text
that was actually stored for that capture. Use it on FAKE test data only.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from screenmemory.config import Config  # noqa: E402
from screenmemory.crypto import open_image  # noqa: E402
from screenmemory.ocr import WindowsOcr, encode_for_ocr  # noqa: E402
from screenmemory.redact import find_sensitive, join_words  # noqa: E402
from screenmemory.store import Store  # noqa: E402
from screenmemory.textnorm import normalize  # noqa: E402


def main() -> int:
    capture_id = int(sys.argv[1])
    needle = sys.argv[2] if len(sys.argv) > 2 else "验证码"
    cfg = Config()
    store = Store(cfg.db_path)
    row = store.get(capture_id)
    if not row:
        print("No such id.")
        return 1
    img = open_image(store.key, cfg.data_dir / row[1]).convert("RGB")

    for lang in ("en-US", "zh-Hans-CN", "zh-Hant-TW"):
        engine = WindowsOcr(lang)
        text, lines = asyncio.run(engine.read_bytes_async(encode_for_ocr(engine.fit(img))))
        print(f"=== engine {engine.language}")
        for words in lines:
            joined, _ = join_words(words)
            squashed = normalize("".join(w for w, _ in words)).lower()  # spaces gone, 驗->验
            if needle.lower() not in normalize(joined).lower() and needle.lower() not in squashed:
                continue
            print("  words :", [w for w, _ in words])
            print("  joined:", repr(joined))
            print("  found :", [(joined[f.start:f.end], f.kind) for f in find_sensitive(joined)] or "nothing")
        print("  text line:", [ln for ln in text.splitlines()
                               if needle.lower() in ln.replace(" ", "").lower()] or "(none)")

    print("=== stored text for this capture")
    for ln in store.capture_text(capture_id).splitlines():
        if needle.lower() in ln.replace(" ", "").lower():
            print("  ", repr(ln))
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
