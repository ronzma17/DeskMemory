"""Temporary: another program with a text box, like a mail somebody is writing. Notes every key and every loss of the keyboard."""
import json
import sys
import time
import tkinter as tk

out, began = open(sys.argv[1], "w", encoding="utf-8", buffering=1), time.time
root = tk.Tk()
root.title("Somebody's letter")
root.geometry("900x600+500+200")
if len(sys.argv) > 2:                    # a button that opens another program, like an icon on the desktop
    import subprocess
    button = tk.Button(root, text="Open", command=lambda: subprocess.Popen(json.loads(sys.argv[2])))
    button.pack(fill="x")
box = tk.Text(root)
box.pack(fill="both", expand=True)


def note(what):
    def write(e):
        out.write(json.dumps([round(began(), 3), what, getattr(e, "char", "")]) + "\n")
    return write


box.bind("<KeyPress>", note("key"))
root.bind("<FocusOut>", lambda e: e.widget is box and note("lost")(e))
root.bind("<FocusIn>", lambda e: e.widget is box and note("back")(e))
root.after(100, lambda: (root.lift(), root.focus_force(), box.focus_set()))
root.mainloop()
