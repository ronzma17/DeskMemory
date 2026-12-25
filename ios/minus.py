"""Temporary, never merged: takes DeskMemory off the list of a page in System Settings: selects its row, then clicks the - below the list."""
import sys
import time

import hand

found = hand.find("=DeskMemory", ["front", "last", "wait=10"])
if not found:
    sys.exit("no such row")
_, x, y = found
hand.click(x + 150, y)          # the empty part of the row selects it
time.sleep(1.5)
# The bar with + and - is below the last row. macOS calls it a group, not a button. Below it is the next heading.
bar = []
for down in range(16, 400, 3):
    role = hand.element(x - 46, y + down).get("Role")
    if role == "AXGroup":
        bar.append(down)
    elif bar:
        break
print("the bar is", bar[:1], "to", bar[-1:], "below the row")
if not bar:
    sys.exit("no bar")
hand.click(x - 46, y + (bar[0] + bar[-1]) // 2)
time.sleep(2)
