# Smart storage v7 benchmark report

**At 350 MB, 3,989 of 10,800 independently charged screenshots kept their original dimensions in the 15-hour simulation (36.94%).** That is 588 more than [v6](../smart-storage-v6/README.md). The 40% goal still requires 331 more. At 400 MB the same replay reached 40.81%. The short-confirmation timer saw 1,153 of 1,200 brief sent states (96.08%).

These are controlled Linux experiments with synthetic content, Python 3.12 and Pillow 13.0.0. The baseline is [734b2c0](https://github.com/ronzma17/DeskMemory/commit/734b2c0de306b03aa5301f69c668206ceb450798). The long schedules simulate elapsed time. They do not model OS capture latency, actual typing, battery life, or missed deadlines during encoding. The mixed office experiment exercises the recording loop with scripted inputs. No production account or personal desktop was used.

**Compatibility.** Keep this test branch on disposable profiles. New encrypted DMB1 pictures and dependent DMD1 edits require a v7 reader. The previous reader cannot open them. Existing WebP, AVIF, JPEG, DMR1 and DMD1 files remain supported. Smart storage still starts disabled. No migration, automatic increase in daily budget or change in retention periods is required.

## Independent images and daily allocation

The [daily driver](../../tools/benchmark_smart_v5.py) cycles 32 fixed synthetic inputs every five seconds and counts all candidates, including previews and missing images, in the denominator. Every native and preview encoding is charged separately, with a 32-byte encryption envelope and 4 KiB allocation rounding. The driver excludes patches, duplicate links, partial-detail previews and timing gains. Native means original dimensions. Some native images include lossy content. We extended the shared archive verifier to check DMB1 pixels and report them separately from DMR1. Inputs, schedules, event labels and scoring are unchanged.

| Daily budget | v6 8 h | v7 8 h | v6 15 h | v7 15 h | Native 4K in 15 h, v6 → v7 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 300 MB | 40.02% | 46.75% | 27.43% | 31.06% | 504 → 721 |
| 350 MB | 46.15% | 55.02% | 31.49% | 36.94% | 745 → 836 |
| 400 MB | 52.59% | 60.40% | 35.40% | 40.81% | 864 → 1,074 |
| 500 MB | 64.03% | 73.56% | 42.39% | 48.47% | 1,059 → 1,179 |

All eight [8-hour](results/work-v7.json) and [15-hour](results/extended-v7.json) runs kept pictures for every candidate. Across these runs, 66,240 encrypted writes passed verification, all 66,240 records remained indexed, and the 2,494 retained pictures all decoded after cleanup. These counts include repeated inputs across settings. Every injected status had a native picture.

At 350 MB over 15 hours, allocation was 340,426,752 bytes, compared with 340,430,848 bytes in v6. The daily reserve still protects time after 23:00. There were 6,811 previews including 231 at 160 pixels on the long side. Native encode attempts increased from 4,337 to 4,558, native images in the final hour rose from 92 to 113, and all 60 quarter-hours were represented. After cleanup 279 pictures remained, including two protected pictures. At eight hours, native count rose from 2,658 to 3,169 and allocation grew from 261,607,424 to 269,406,208 bytes.

The [offline bound](results/bounds-v7.json) for 4,320 native pictures plus one block for every remaining preview fell from 367,697,920 to 315,179,008 bytes. This is the cheapest possible set selected with full future knowledge. It ignores event relevance, time distribution, high-resolution coverage and the cost of larger previews. A better encoder made the target mathematically possible in this model. The online policy still falls short.

The [five alternate orders](results/holdout-v7.json) reuse the corpus without archive writes. At 350 MB, native share averaged 36.32% (36.03–36.69%), up from 31.68%. At 400 MB the range was 40.32–41.19%. All 20 order/budget pairs had 100% picture coverage. In v6 two 300 MB orders yielded 35 text-only records in total. After an expensive event the scheduler may admit one 4 KiB context preview per record within a 640 KiB lead, with the same 96 KiB credit bucket and hard daily cap. Ordinary previews and small edits retain their previous limits.

## Exact text-row compression and its CPU cost

[The codec trial](codec.py) isolates the 18 inputs that use standard lossless WebP. It measures standard and smart encoding twice each, alternating order, and compares every selected image to the source. Short rows containing many horizontal transitions can be stored column-first, grouped by height. This brings repeated glyph shapes close together. A run table and a single lossless WebP are sufficient to restore every RGB sample. The encoder verifies all pixels before adoption and requires a saving of at least one allocated block. Tiny, busy and moving screens skip the extra trial.

- [15 of 18 trials](results/codec-v7.json) saved a block or more. Combined allocation fell from 2,027,520 to 1,540,096 bytes (24.04%). The other three kept the original WebP. This percentage covers the lossless subset only.
- Mean process CPU time for these 18 native encodes rose from 251.14 to 508.13 ms, including selection and round-trip verification. The extra work is a cost of testing a second layout. The tradeoff needs live hardware measurements before rollout.
- [Six 4K zoom checks](results/zoom-v7.json) used local English Tesseract positions. Grid, mail and paper used DMB1. All 2,456 detected boxes in those three scenes were exact. The code screen kept WebP, and the mixed scene protected all 295 detected boxes. The photo fell back to the existing lossy AVIF path. Its 214 boxes had pixel differences. Both source and encoded images had zero digit errors at 1× and 2× in each 240-digit panel. At 3× the photo produced five digit errors against three in the source. This test does not establish Windows or Mac OCR accuracy.

## Mixed office replay

[office.py](office.py) ran the recorder against the same 696-second scripted FHD session in both checkouts. The one-second clock, foreground app, input age, OCR text and positions and machine load were simulated. The recorder handled actual sampling, exclusions, dHash decisions, encrypted media, SQLCipher writes and later searches. Processing time does not advance this virtual clock.

| Measurement | [v6](results/office-v6.json) | [v7](results/office-v7.json) |
| --- | ---: | ---: |
| Eligible states recorded | 138 / 140 | 138 / 140 |
| Edits, switches, repeats and scroll states | 113 / 113 | 113 / 113 |
| Continuously changing states | 18 / 20 | 18 / 20 |
| Grabs during pause or exclusion | 0 | 0 |
| Native images decrypted after reopen | 138 | 138 |
| Incremental edits / duplicate links | 56 / 13 | 56 / 13 |
| Charged media bytes | 5,885,952 | 5,009,408 |

The 14.89% reduction in this short session came with the same 203 grabs, 120/120 non-motion states and four successful searches, including the two-second approval. All 119 lossless images matched every source pixel. The 12 mixed images passed the specified region checks. Seven AVIF files were checked for decryption and dimensions. The encrypted database passed its integrity check. The two missed states were both in sustained motion. This exercise cannot predict a user's 15-hour disk use.

[Three separate UHD edit sequences](results/switching-v7.json) used the [same v6 driver](../smart-storage-v6/switching.py). Allocations for rotating windows, scattered changes and a single surface fell from [983,040 / 393,216 / 417,792](../smart-storage-v6/results/switching-v6.json) to 786,432 / 344,064 / 294,912 bytes. All 90 frames were exact. The 81 surviving edits remained exact after deleting all nine bases and reopening. Detaching live edits can temporarily need more space. Full local archive, simulated Drive and phone image tests are in [test_band_archive.py](../../tests/test_band_archive.py).

## Timing

A short interaction following a loading label can arm a review. A distinct follow-on action can trigger an early check, charged according to the time advanced. The second ordinary check may move one tick later after uninterrupted idle. Navigation or input cancels that deferral. The timer uses aggregate idle time. No key or cursor data was added.

| Synthetic measurement | v6 | v7 |
| --- | ---: | ---: |
| [Main](results/timing-v7.json) useful phases | 11,632 / 12,000 (96.93%) | 11,689 / 12,000 (97.41%) |
| Probes / probes during transitions | 22,289 / 6,834 | 22,002 / 6,834 |
| Main sent / reading hits | 2,286 / 2,325 | 2,348 / 2,320 |
| [1–3 s confirmations](results/extra-timing-v7.json) | 1,103 / 1,200 (91.92%) | 1,153 / 1,200 (96.08%) |
| Same confirmations, randomized input age | 1,092 / 1,200 | 1,159 / 1,200 (96.58%) |
| All phases of short-confirmation tasks, fixed age | 5,637 / 6,000 | 5,696 / 6,000 (94.93%) |
| Repeated editing, fixed age | 7,937 / 8,400 | 7,984 / 8,400 |

Compare the main file's `current` field to [v6 current](../smart-storage-v6/results/timing-v6.json). The `previous` entry is the periodic control. A hit means at least one scheduled probe during the phase. Filtering, slow encodes and hardware delays may prevent a saved screenshot.

The main test gained 62 sent hits and lost five reading hits. Repeated editing took 26 more probes at fixed input age and four more with randomized ages. Scroll-only and no-review profiles matched [v6](../smart-storage-v6/results/extra-timing-v6.json). With [seeds 6201–6212](results/independent-timing.json), both short-confirmation variants reached 1,160/1,200. The totals of useful hits for all ten alternate profiles held or improved.

## Encrypted search

The [100-case search check](results/recall-v7.json) matched v6 in all fields except elapsed times. Exact top-three results covered 62/75 direct cases, increasing to 72/75 with suggestions. All 62 available covers matched. Ten absent cases produced no hits or suggestions.

[Six paired runs](results/dense.json) alternated checkout order using fresh processes, 8,000 synthetic captures, two warmups and ten measured SQLCipher queries per case and process. Each query retrieved 50 complete groups. Pooled warm medians over 60 calls per version were 8.111 → 8.206 ms for one recurring line, 20.574 → 21.294 ms for three and 21.578 → 21.876 ms for ten. This branch retains the v6 search code. The observed medians were slightly higher and the run ranges overlapped. These results do not demonstrate a search speedup.

## Verification and reproduction

A clean checkout of the code changes passed 2,034 tests with 12 platform-specific skips and four deprecation warnings on Linux. The skipped checks cover Windows resources and build dependencies, MSIX PowerShell checks, Windows file sharing and DPAPI, and Windows update installation. Native Windows and macOS capture, live Drive and physical iPhone viewing still require device testing.

Use two checkouts side by side with v6 at `../v6`. Run from the v7 root with [the v4 synthetic fixtures](../smart-storage-v4/README.md#reproduce) including the stress and sequence sets. Install the same dependencies in both checkouts, including SQLCipher, Pillow with lossless WebP and AVIF, and English Tesseract. Use a working test environment with assertions enabled. Only pass the generated samples.

```sh
export TZ=UTC OMP_THREAD_LIMIT=1
lab="$PWD/benchmarks/smart-storage-v4/lab"
bench="$PWD/benchmarks/smart-storage-v7"
(cd "$lab" && sha256sum -c fixtures-sha256.txt)
python "$bench/codec.py" "$lab"
python "$bench/office.py" "$lab"
(cd ../v6 && python "$bench/office.py" "$lab")
python benchmarks/smart-storage-v6/switching.py "$lab"
python tools/benchmark_smart_zoom.py "$lab"
python tools/benchmark_smart_v5.py --fixtures "$lab" --schedule work
python tools/benchmark_smart_v5.py --fixtures "$lab" --schedule extended
python tools/benchmark_smart_v5.py --fixtures "$lab" --orders
python tools/benchmark_smart_v5.py --fixtures "$lab" --bounds
python benchmarks/smart-storage-v4/lab/simulate_timing.py
python benchmarks/smart-storage-v5/validate_timing.py
python "$bench/compare.py" ../v6 timing
python tools/benchmark_recall.py --rounds 3
python "$bench/compare.py" ../v6 dense
python -m pytest -q -rs tests server/tests
```
