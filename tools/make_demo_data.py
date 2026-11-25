"""Make a FAKE memory to test questions and record the demo (no real data at all).

    python tools/make_demo_data.py                   # -> %TEMP%\\screenmemory-demo
    $env:SCREENMEMORY_HOME = "$env:TEMP\\screenmemory-demo"
    python -m screenmemory ui                        # now everything uses the fake memory

Three made-up working days at a made-up forwarder: Outlook, a carrier's tracking
page, Excel. Every company, person and number is invented. A few cases are hidden
in it for questions, e.g. one shipment is very large cargo but never uses the
word "big": it says FLAT RACK / OOG / over-width / 28,500 KG.
"""
from __future__ import annotations

import io
import os
import random
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

R = random.Random(7)
DAY0 = datetime(2026, 11, 17, 8, 30)

# (minutes from DAY0, program, window title, lines on screen)
SCREENS = [
    (0, "OUTLOOK.EXE", "Inbox - ops@northbay-demo.example - Outlook", [
        "From: Lena Park <lena@harborlinefoods.example>",
        "Subject: Booking request - 2x40HC Ningbo to Oakland",
        "Hi team, please book 2 x 40HC for PO 77120, cargo ready 11/24.",
        "Commodity: frozen seafood, reefer -18C. Consignee: Harborline Foods",
    ]),
    (25, "chrome.exe", "Track & Trace | Demo Ocean Line - Google Chrome", [
        "Container DMOU4471180  40HC  Ningbo -> Oakland",
        "Vessel MAERA BREEZE 512E   ETA Oakland 12/02/2026",
        "Status: Loaded on vessel   Weight 21,340 KG",
    ]),
    (70, "EXCEL.EXE", "Open shipments Nov.xlsx - Excel", [
        "File No   Customer            Container     Type   Weight(KG)  ETA",
        "NB2611-018 Harborline Foods   DMOU4471180   40HC   21,340      12/02",
        "NB2611-021 Cedar & Pine Home  DMOU5520917   20GP   9,880       11/29",
        "NB2611-024 Brightwave Audio   TCNU6631402   40HC   7,415       12/05",
        "NB2611-027 Ostrava Machinery  TGHU8841230   40FR   28,500      12/09",
    ]),
    (130, "OUTLOOK.EXE", "RE: Machine shipment - special equipment needed - Message", [
        "From: Tomas Novak <tomas@ostravamachinery.example>",
        "The press frame is 4.6 m wide, so it must go on a FLAT RACK, over-width both sides.",
        "Gross weight 28,500 KG. Please confirm OOG approval and lashing survey.",
        "Our ref NB2611-027, container TGHU8841230, POL Shanghai, POD Long Beach.",
    ]),
    (180, "chrome.exe", "OOG approval request - Demo Ocean Line - Google Chrome", [
        "Out of Gauge request  Ref NB2611-027  Equipment 40FR",
        "Over-width left 35 cm, right 35 cm   Over-height 0   Weight 28,500 KG",
        "Status: APPROVED 11/17 15:42 by DOL special cargo desk",
    ]),
    (300, "OUTLOOK.EXE", "Arrival Notice - DMOU5520917 - Message", [
        "Arrival Notice  Container DMOU5520917  20GP",
        "Consignee: Cedar & Pine Home LLC   Freight terms: Collect",
        "Last free day 12/03. Demurrage USD 150/day after LFD.",
    ]),
    (1440 + 15, "OUTLOOK.EXE", "Customs hold - TCNU6631402 - Message", [
        "From: broker@coastline-customs.example",
        "Container TCNU6631402 is on CBP exam hold (X-ray).",
        "Brightwave Audio: please send the commercial invoice and packing list again.",
    ]),
    (1440 + 60, "EXCEL.EXE", "Invoice INV-55821 Harborline.xlsx - Excel", [
        "Invoice INV-55821   Bill to: Harborline Foods",
        "Ocean freight 2x40HC  USD 4,200.00",
        "Reefer surcharge      USD   600.00     Total USD 4,800.00",
    ]),
    (1440 + 140, "chrome.exe", "Hazmat booking - DG declaration - Google Chrome", [
        "DG declaration  Ref NB2611-031  UN 3480 lithium-ion batteries, Class 9",
        "Shipper: Brightwave Audio   Container: TCNU7710055  20GP",
        "Packing group II   Net weight 3,120 KG",
    ]),
    (2880 + 30, "OUTLOOK.EXE", "Vessel delay - MAERA BREEZE 512E - Message", [
        "Advisory: MAERA BREEZE 512E delayed 3 days due to port congestion.",
        "New ETA Oakland 12/05/2026. Affects DMOU4471180 (Harborline Foods).",
    ]),
    (2880 + 95, "Teams.exe", "Chat | Dana Wu - Microsoft Teams", [
        "Dana Wu: did Ostrava's flat rack get the lashing survey booked?",
        "Me: yes, surveyor Thursday 10am at the CFS, ref NB2611-027",
    ]),
]

WEB = [("https://www.demo-ocean.example/track?q=DMOU4471180", "Track & Trace | Demo Ocean Line", 25),
       ("https://www.demo-ocean.example/oog/request/NB2611-027", "OOG approval request - Demo Ocean Line", 180),
       ("https://www.cbp.gov/trade/cargo-security", "Cargo exams | U.S. Customs and Border Protection", 1440 + 20)]
FILES = [("downloaded", r"C:\Users\demo\Downloads\OOG_drawing_NB2611-027.pdf", None, 182),
         ("moved", r"C:\Users\demo\Documents\Shipments\Ostrava\OOG_drawing_NB2611-027.pdf",
          r"C:\Users\demo\Downloads\OOG_drawing_NB2611-027.pdf", 190),
         ("created", r"C:\Users\demo\Documents\Invoices\INV-55821.xlsx", None, 1440 + 55)]


def font(size: int):
    try:
        return ImageFont.load_default(size=size)  # Pillow 10.1+
    except TypeError:
        return ImageFont.load_default()


def render(title: str, lines: list[str]) -> bytes:
    img = Image.new("RGB", (1600, 900), (248, 248, 246))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 1600, 44), fill=(38, 78, 140))
    d.text((18, 12), title, fill="white", font=font(20))
    for i, line in enumerate(lines):
        d.text((48, 90 + i * 40), line, fill=(25, 25, 25), font=font(24))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return buf.getvalue()


def main() -> int:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.gettempdir()) / "screenmemory-demo"
    if (target / "screenmemory.db").exists():
        print(f"{target} already exists; delete it first to make a fresh one.")
        return 1
    os.environ["SCREENMEMORY_HOME"] = str(target)
    from screenmemory.crypto import load_key, write_encrypted
    from screenmemory.store import Store
    key = load_key(target)
    store = Store(target / "screenmemory.db")
    n = 0
    for minutes, app, title, lines in SCREENS:
        # each screen is looked at for a few frames (like real recording)
        for k in range(R.randint(2, 4)):
            ts = (DAY0 + timedelta(minutes=minutes, seconds=5 * k)).timestamp()
            folder = target / "shots" / datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
            folder.mkdir(parents=True, exist_ok=True)
            rel = f"shots/{folder.name}/{datetime.fromtimestamp(ts):%H%M%S}_000.jpg.enc"
            write_encrypted(key, target / rel, render(title, lines))
            store.add(ts=ts, image_path=rel, dhash=str(n), app=app, window_title=title,
                      size=(1600, 900), text="\n".join([title] + lines))
            n += 1
    store.add_web_visits([SimpleNamespace(
        ts=(DAY0 + timedelta(minutes=m)).timestamp(), browser="chrome", url=u, title=t,
        domain=u.split("/")[2], duration=60) for u, t, m in WEB])
    store.add_file_events([SimpleNamespace(
        ts=(DAY0 + timedelta(minutes=m)).timestamp(), kind=k, path=p, src_path=src,
        is_dir=False, size=120_000, mtime=None) for k, p, src, m in FILES])
    store.close()
    print(f"Made {n} fake screens over 3 days in {target}")
    print("Use it in THIS PowerShell window:")
    print(f'  $env:SCREENMEMORY_HOME = "{target}"')
    print("  python -m screenmemory ui")
    print("Back to your real memory:  Remove-Item Env:SCREENMEMORY_HOME")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
