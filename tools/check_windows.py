"""TEMPORARY (branch lab/windows-ocr only, never on main): the experiments in lab/ with Chinese text recognition."""
import os, subprocess, sys, time
t = time.time()
def run(*a): print(f"\n===== {' '.join(a)}  ({time.time() - t:.0f} s)", flush=True); return subprocess.run([sys.executable, "-X", "utf8", *a]).returncode
run("-m", "pip", "install", "-q", "-r", "requirements.txt", "playwright")
if run("tools/chinese_recognition.py"): sys.exit(1)
os.environ["DESKMEMORY_HOME"] = os.path.abspath("lab-profile")
for a in open("lab/todo.txt", encoding="utf8").read().splitlines():
    if a.strip(): run(*a.split())
