# Smart storage v4 benchmarks

This directory contains the synthetic inputs generator, reference outputs and two sample UI screenshots for the [desktop storage policy](../../docs/SMART_STORAGE.md). The v3 comparison uses [the baseline before adaptive previews](https://github.com/ronzma17/DeskMemory/commit/232d0ed1e83041dee63ac337ecfae85bcff14d45). The comparison measures the storage feature, independently of the app release number.

## Results

| Check | v3 | v4 |
| --- | ---: | ---: |
| Top 3 for 75 direct lookups, exact results only | 62 | 62 |
| Top 3 for those lookups, including labeled OCR suggestions | 62 | 72 |
| Matching image at any rank when one exists | 37/62 | 62/62 |
| Useful phases sampled across 2,400 simulated tasks | 10,351/12,000 | 11,243/12,000 |
| Records with a picture before cleanup, including previews | 8,587/10,800 | 10,783/10,800 |
| Native dimensions before cleanup | 2,539/10,800 | 2,969/10,800 |
| Pictures after cleanup, including two protected items | 228 | 233 |
| Injected outcomes retained after cleanup | 29/30 | 30/30 |
| Final-hour pictures after cleanup | 14 | 10 |

The last five rows use a 15-hour replay at 350 MB for recent pictures and 20 MB for key pictures per capture date. The replay cycles through 32 synthetic inputs every five seconds with mock OCR. It excludes delta reuse, duplicate reuse, smart timing and partial-detail savings. Previews can be too small for reading. Native dimensions do not guarantee pixel equality. See [v3](results/extended-v3.json) and [v4](results/extended-v4.json) for every budget and the archive checks.

In the [100-case suite](results/recall-v4.json), ten deliberately corrupted IDs account for the gain. The other 25 cases check 15 fixed evidence hints and 10 absent records. The suite makes no AI calls. In the [separate small-region test](results/detail-v4.json), all 18 amount rows with known coordinates survived pixel comparisons at 8, 16 and 32 KiB. Only context previews fit at 4 KiB. The [incremental test](results/edits-v4.json) compares independent and incremental encoding within v4, measuring 89.32% less allocated image space on 24 small edits to a 4K spreadsheet.

There are tradeoffs. The 350 MB replay required more full-image encoding attempts. Warm searches over 8,000 matching captures improved for ten matches per screen but slowed for one match per screen. See [v3](results/dense-v3.json) and [v4](results/dense-v4.json). Performance depends on hardware and software versions. Real desktop OCR, battery use and user task success still require device testing.

## Reproduce

Use a development environment with the desktop and test dependencies installed. Run these commands from the repository root. The first two checks need no generated images.

```sh
python tools/benchmark_recall.py --rounds 3
python benchmarks/smart-storage-v4/lab/simulate_timing.py
```

Compare the `current` field in the two timing reports. Each report also includes a fixed-interval control named `previous`.

The asset generators need Node.js, @napi-rs/canvas, scikit-learn with its sample photos, Liberation fonts and Noto Sans CJK SC. Run them in the lab directory. Use only synthetic fixtures. They overwrite generated files in that directory. Compare generated files with [the reference hashes](lab/fixtures-sha256.txt) if local font rendering differs.

```sh
cd benchmarks/smart-storage-v4/lab
node fixtures.cjs
node stress.cjs
cd ../../..
python tools/benchmark_smart_v4.py --fixtures benchmarks/smart-storage-v4/lab --schedule work --budget 300 350 400 500
python tools/benchmark_smart_v4.py --fixtures benchmarks/smart-storage-v4/lab --schedule extended --budget 300 350 400 500
python tools/benchmark_smart_edits.py --lab benchmarks/smart-storage-v4/lab
python benchmarks/smart-storage-v4/lab/detail_replay.py benchmarks/smart-storage-v4/lab
python benchmarks/smart-storage-v4/lab/holdout.py benchmarks/smart-storage-v4/lab
python benchmarks/smart-storage-v4/lab/dense.py
python -m pytest -q benchmarks/smart-storage-v4/lab/test_ledger_loop.py benchmarks/smart-storage-v4/lab/test_preview_visual.py
```

For the v3 comparison, run the lab scripts by absolute path from a separate v3 checkout, using the same generated fixtures. Use `lab/day_replay.py` in place of `tools/benchmark_smart_v4.py` and copy the v4 retrieval benchmark into the temporary v3 checkout under `tools/`. The five shuffled orders in each holdout report test budget decisions only. The main work and extended replays also write and verify encrypted images and exercise retention.
