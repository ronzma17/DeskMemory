"""Cost-only checks. Hold fixture set and labels constant and vary screen order."""
import random
import sys
from pathlib import Path
import json
from day_replay import encode_bank, previews, replay

root = Path(sys.argv[1])
bank = encode_bank(root)
variants = previews(root, bank)
rows = []
for seed in (193, 641, 1093, 2221, 4093):
    pairs = list(zip(bank, variants))
    random.Random(seed).shuffle(pairs)
    images, options = zip(*pairs)
    for cap in (300, 350, 400, 500):
        rows.append(dict(seed=seed, **replay(images, options, "extended", cap)))
print(json.dumps(rows, indent=2))
