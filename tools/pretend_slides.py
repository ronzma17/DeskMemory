"""Slides: a window that fills the screen and stands still until the next page.  python tools/pretend_slides.py SECONDS_PER_PAGE"""
import json
import sys
import time
import tkinter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deskmemory.display import make_dpi_aware

PAGES = ("Page one\n\nBudget for the school garden\nSeeds 40, tools 120", "Page two\n\nNight train to Lisbon\nLeaves at nine from platform four",
         "Page three\n\nThe lighthouse needs new paint\nAsk Mira about the ladder")
make_dpi_aware()
root, shown = tkinter.Tk(), []
root.title("Slides")
root.attributes("-fullscreen", True)
label = tkinter.Label(root, font=("Segoe UI", 60), bg="white", fg="black")
label.pack(fill="both", expand=True)


def turn(i=0):
    if i == len(PAGES):
        Path(sys.argv[2]).write_text(json.dumps(shown))
        return root.destroy()
    label.config(text=PAGES[i], bg=("white", "#fff3c4", "#d8ecff")[i])
    root.update()
    shown.append(time.time())
    root.after(int(float(sys.argv[1]) * 1000), turn, i + 1)


root.after(200, turn)
root.after(100, root.focus_force)
root.mainloop()
