# Smart storage v6 benchmark report

The baseline is [v5 at 9a0ab7d](https://github.com/ronzma17/DeskMemory/commit/9a0ab7de4addd9b0a02ee4d1c2574ec77b3bb925). These are separate synthetic experiments on Linux with Python 3.12 and Pillow 13.0.0. No live screen, OS input, OCR engine or AI service supplied the measurements. The default opt-in setting, daily storage choices, database schema and file formats are unchanged.

## Editing in multiple windows

The [same script](switching.py) wrote approved RGB frames through the recorder into temporary encrypted archives in each checkout. Each revision changed actual pixels. It used a five-second input interval and 3840 × 2160 synthetic grid, email and editor screens. It bypassed timing, OCR and initial change detection. All frames had to retain native dimensions and exact pixels. No duplicate links or previews were allowed.

| Input sequence | v5 allocated bytes | v6 allocated bytes | Reduction | v6 independent / patch |
| --- | ---: | ---: | ---: | ---: |
| Three windows in rotation, 54 frames | 7,102,464 | 983,040 | 86.16% | 6 / 48 |
| 36 scattered cell edits per revision, 12 frames | 2,015,232 | 393,216 | 80.49% | 1 / 11 |
| Localized edits in one window, 24 frames | 417,792 | 417,792 | 0% | 2 / 22 |

[Raw v5](results/switching-v5.json) and [raw v6](results/switching-v6.json) count screenshot files rounded to 4 KiB before deletion. All 90 v6 frames matched their inputs. After deleting all 9 independent originals and reopening the database, all 81 surviving revisions still matched every RGB pixel. Deletion can take extra disk space because surviving revisions become self-contained. The CPU fields are individual process measurements and exclude verification. Storage savings depend on small changes to the same surfaces.

The recorder retains one reference per surface for up to eight recent surfaces. It checks at most one additional candidate against the current image. Thin sample strips help find a matching table after an entire column changes. Scattered edits can share disjoint rectangles. Limits remain 600 seconds on the same local day, 16 children, one hop, 24 rectangles, 25% of the screen area and at least 25% space savings. A failed pixel comparison rejects the patch.

## Daily storage with independent images

The original replay cycles through 32 synthetic screens every five seconds and charges each separately. It excludes cross-frame savings, exact links, timing changes and partial-detail previews. The archived fixture checksums and the v5 results for all 28 storage cases were reproduced before changes. Keeping transparent RGB at zero changed one layered file by 200 bytes. Its decoded pixels and rounded allocation stayed identical. The other 31 native encodings were byte-identical. A burst now has a smaller per-frame allowance when the available balance is large. The daily ceiling and special-result exemptions remain in place.

| Daily budget | v5 8 h | v6 8 h | v5 15 h | v6 15 h |
| --- | ---: | ---: | ---: | ---: |
| 300 MB | 39.65% | 40.02% | 27.11% | 27.43% |
| 350 MB | 45.87% | 46.15% | 31.10% | 31.49% |
| 400 MB | 52.47% | 52.59% | 35.02% | 35.40% |
| 500 MB | 63.70% | 64.03% | 41.78% | 42.39% |

Percentages count native dimensions out of all candidates. Native images may have a lossy background. The [8-hour](results/work-v6.json) and [15-hour](results/extended-v6.json) archives checked every write and all remaining images after cleanup. All eight runs had 100% picture coverage. At 300 MB over eight hours native 4K count slipped from 477 to 475.

At 350 MB over 15 hours, 3,401 of 10,800 images were native (+42), including 745 in 4K (+18). The remaining 7,399 were previews, sometimes only 160 pixels wide. All 30 injected status changes had a native picture. The final hour had 92 native captures. Full encoding attempts grew from 4,246 to 4,337. Allocation was 340,430,848 bytes. All 10,800 index entries survived cleanup, which retained 236 decodable pictures including two protected files. Each quarter-hour was represented.

**The 40% target remains unmet at 350 MB.** For these encodings, the cheapest 4,320 native files and 6,480 one-block previews need at least 367,697,920 bytes. With 95% picture coverage they still need 365,486,080 bytes. The [offline bounds](../smart-storage-v5/results/bounds.json) were recomputed and matched v5. They apply only to this independent-image cost model. A different encoding or real reuse can change them.

The [five alternative orders](results/holdout-v6.json) reuse the same pictures and skip physical archives. At 350 MB the mean native share rose from 31.32% to 31.68%, with 100% picture coverage in all five. At 300 MB two orders had 17 and 18 text-only records respectively. [v5](../smart-storage-v5/results/holdout-v5.json) had just the latter case.

## Sampling brief outcomes

The timer sees an aggregate input age, application transitions and synthetic loading labels. Each phase counts at most once. A scheduled probe can still be filtered or delayed during actual capture. The [primary replay](results/timing-v6.json) covers 2,400 tasks. The [additional profiles](results/extra-timing-v6.json) each cover 1,200 tasks. Compare the primary file's `current` field with [v5 current](../smart-storage-v5/results/timing-v5.json). Its `previous` field is the simple periodic control.

| Measurement | v5 | v6 |
| --- | ---: | ---: |
| Main useful phases out of 12,000 | 11,464 (95.53%) | 11,632 (96.93%) |
| Main probes | 22,130 | 22,289 (+0.72%) |
| Main probes during transitions | 6,834 | 6,834 |
| All useful phases in short-confirmation tasks | 5,458 / 6,000 (90.97%) | 5,637 / 6,000 (93.95%) |
| Actual 1–3 second confirmations | 926 / 1,200 (77.17%) | 1,103 / 1,200 (91.92%) |
| Actual 1–3 second confirmations with randomized input age | 876 / 1,200 | 1,092 / 1,200 |
| Repeated editing, useful phases | 7,857 / 8,400 | 7,937 / 8,400 |

Repeated editing required 16,679 probes versus 16,176 previously. Third-draft hits fell from 1,179 to 1,158 while sent-state hits rose from 912 to 994. In a [second set of seeds](results/independent-timing.json) all ten profile totals matched or improved. Short-confirmation hits rose from 917 to 1,107, or 876 to 1,113 with randomized input ages. A result can still disappear between ticks.

## Encrypted repeated-line search

For one verified recurring line, SQLCipher can count a complete group on a single local date and app. A mixed group, uncertain image ranking, a day boundary or a group outside 16–512 rows sends the whole remaining range through the regular scan. Both paths share a read snapshot and select snippets using the same line IDs.

The [paired benchmark](results/dense.json) alternated which checkout ran first for six pairs of new processes. Each case used 8,000 synthetic captures, two warm-ups and ten measured searches for 50 complete groups per run. The table reports pooled medians of 60 warm calls per version. Compare within this run because absolute latency varies with machine and load.

| Matching lines per capture | v5 | v6 |
| --- | ---: | ---: |
| 1 | 15.909 ms | 7.986 ms |
| 3 | 21.783 ms | 20.961 ms |
| 10 | 22.322 ms | 22.081 ms |

The one-line case improved by 49.8%. The other two use the existing multi-line approach. The [100-case recall suite](results/recall-v6.json) matched v5 in every field except timing. Exact top-three retrieval remained 62/75, rising to 72/75 with suggestions. All 62 available pictures matched. Ten absent cases produced zero false matches or suggestions.

Additional [development comparisons](results/search-parity.json) on identical SQLCipher histories in UTC and America/Los_Angeles found no field differences in 124,836 returned hits over 1,452 queries, including 9,968 alternate images. This count includes overlapping queries. Only aggregate counts were retained for these exploratory runs. The checked-in [regression tests](../../tests/test_search_repeated.py) compare full objects with the per-row implementation, including mixed and missing images, time limits and tied timestamps.

## Reproduce

Use the [v4 synthetic fixture instructions](../smart-storage-v4/README.md#reproduce) and the same dependencies in both checkouts. Use a v6 checkout named `v6` with v5 checked out separately at `../base5`. Use UTC for the timing and storage runs. Keep generated screens outside your own recording profile. Do not disable Python assertions.

```sh
python benchmarks/smart-storage-v6/switching.py benchmarks/smart-storage-v4/lab
(cd ../base5 && python ../v6/benchmarks/smart-storage-v6/switching.py ../v6/benchmarks/smart-storage-v4/lab)
python tools/benchmark_smart_v5.py --fixtures benchmarks/smart-storage-v4/lab --schedule work
python tools/benchmark_smart_v5.py --fixtures benchmarks/smart-storage-v4/lab --schedule extended
python tools/benchmark_smart_v5.py --fixtures benchmarks/smart-storage-v4/lab --orders
python tools/benchmark_smart_v5.py --fixtures benchmarks/smart-storage-v4/lab --bounds
python benchmarks/smart-storage-v4/lab/simulate_timing.py
python benchmarks/smart-storage-v5/validate_timing.py
python benchmarks/smart-storage-v6/compare.py ../base5 timing
python benchmarks/smart-storage-v6/compare.py ../base5 dense
python tools/benchmark_recall.py --rounds 3
python -m pytest -q tests server/tests
```

For live verification follow the [desktop pilot checklist](../../docs/SMART_STORAGE.md#local-checks-before-rollout). Check Windows multi-display scaling, real OCR delays, brief confirmations and sleep/resume with a disposable profile before rollout.
