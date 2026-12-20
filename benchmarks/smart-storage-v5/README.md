# Smart storage v5 benchmark report

This experiment compares [v4 at 5f6e281](https://github.com/ronzma17/DeskMemory/commit/5f6e2818ee590c99b491d1ff1bd7a535733f93a3) and v5 on the same synthetic inputs. The app release number, opt-in default, daily caps and image formats are unchanged. The tests measure three separate paths. They do not measure end-to-end performance during a live shift.

## Daily storage

The 15-hour replay cycles through 32 synthetic inputs every five seconds from 08:00 to 23:00. It charges every candidate separately. Both versions use the same encoded bytes, 32-byte envelope and 4 KiB allocation rounding. Smart timing, exact reuse, incremental edits and partial-detail savings are excluded. Mock event labels have no OCR word positions. The estimator sees only a coarse profile of the current input and past observations. A full-size file still has to fit when its actual cost is known.

| 350 MB recent, 20 MB keys | v4 | v5 |
| --- | ---: | ---: |
| Native-size images out of 10,800 | 2,969 (27.49%) | 3,359 (31.10%) |
| Context previews | 7,814 | 7,441 |
| Text only | 17 | 0 |
| Native 4K images | 714 | 727 |
| Native images in the final hour | 67 | 90 |
| Full-image encoding attempts | 5,399 | 4,246 |
| Allocated bytes | 342,618,112 | 340,443,136 |
| Decoded after cleanup, including two protected images | 233 | 236 |
| Native 4K after cleanup | 37 | 48 |
| Quarter-hour intervals represented after cleanup | 60/60 | 60/60 |
| Injected outcomes retained after cleanup | 30/30 | 30/30 |

The **40% native target remains unmet** at 350 MB. Even with knowledge of future costs, the cheapest 4,320 native files require 341,155,840 bytes. At least 5,940 additional one-block previews would be needed for 95% picture coverage. That gives a lower bound of 365,486,080 bytes before reserving any additional space for expensive confirmations. The [optimistic maximum](results/bounds.json) for the present encoding and no reuse is 38.59% native at 95% coverage or 38.40% at 100% coverage. Other workloads, codecs or reuse patterns change those bounds.

| Recent / keys in MB | 15 h v4 | 15 h v5 | 8 h v4 | 8 h v5 |
| --- | ---: | ---: | ---: | ---: |
| 300 / 20 | 24.31% | 27.11% | 40.16% | 39.65% |
| 350 / 20 | 27.49% | 31.10% | 44.10% | 45.87% |
| 400 / 25 (default) | 34.06% | 35.02% | 53.44% | 52.47% |
| 500 / 30 | 40.94% | 41.78% | 64.53% | 63.70% |

All percentages in this table count native dimensions only. Native-size images can include a compressed background. Some previews are as small as 160 pixels on the long edge. The 8-hour replay ends at 15:00 and leaves evening capacity unused. Its native fraction fell by 0.51–0.97 percentage points at 300, 400 and 500 MB. At 350 MB the 8-hour native count rose but its 4K subset fell from 700 to 589. The key selector is unchanged. The set of available pictures changes, so the number saved after cleanup can rise or fall.

The [15-hour](results/extended-v5.json) and [8-hour](results/work-v5.json) tests also check encrypted writes, OCR indexing, retention and decoding. Compare the [v4 long](../smart-storage-v4/results/extended-v4.json) and [v4 workday](../smart-storage-v4/results/work-v4.json) results. Across the four v5 budgets both schedules retained every injected status and quarter-hour interval after cleanup. Two protected files are outside the automatic key cap in every run.

Five [alternate orders](results/holdout-v5.json) use the same pictures and labels. At 350 MB, native coverage rose in all five, averaging 27.58% in [v4](../smart-storage-v4/results/holdout-v4.json) and 31.32% in v5. Individual v5 results ranged from 30.40% to 31.93%, all with 100% picture coverage. These checks skip disk validation. The [separate 4K detail check](results/detail-v5.json) preserved all 18 marked amount rows pixel-for-pixel at 8, 16 and 32 KiB. At 4 KiB only context previews fit. [Profile CPU cost](results/profile.json) was 0.0964 ms median and 0.2124 ms p95 across 640 trials. Encoding attempts are counts from the replay. CPU use on a live desktop still needs measurement.

## Brief outcomes

Across 2,400 simulated tasks, [v4](../smart-storage-v4/results/timing-v4.json) sampled 11,243 of 12,000 useful phases (93.69%) and [v5](results/timing-v5.json) sampled 11,464 (95.53%). The sent phase accounted for 220 of 221 additional hits. The number of probes grew from 21,915 to 22,130 (+0.98%). Transient probes stayed at 6,834. Compare the `current` field in each file. A sampled phase counts once even if it received multiple probes. The simulation does not exercise OS capture, OCR or the storage policy.

[Additional v4](results/extra-timing-v4.json) and [v5](results/extra-timing-v5.json) replays use 12 different seeds. The standard case rose from 93.65% to 95.68%. Short confirmations rose from 88.65% to 90.97%. With random input ages the standard case reached 89.73%. Repeated edits with random input ages lost one hit out of 8,400. A brief outcome can still fall between polls.

## Encrypted search

The [paired comparison](results/dense.json) alternates which checkout runs first for six pairs of fresh processes. Each process builds the same 8,000-capture SQLCipher database per case, discards two warm-ups and measures ten searches for the newest 50 groups. Pooled medians use 60 warm queries per version and case. Each query checks snippets and group sizes.

| Matching lines per capture | v4 median | v5 median | Reduction |
| --- | ---: | ---: | ---: |
| 1 | 12.99 ms | 7.81 ms | 39.9% |
| 3 | 14.48 ms | 10.07 ms | 30.4% |
| 10 | 19.91 ms | 10.39 ms | 47.8% |

The earlier single-run medians were [9.01 ms for v3](../smart-storage-v4/results/dense-v3.json) and [16.84 ms for v4](../smart-storage-v4/results/dense-v4.json). The table uses a fresh baseline on the same Linux host. Latencies depend on hardware and concurrent work. The [100-case recall suite](results/recall-v5.json) matched v4 case by case. Exact top-three retrieval was 62/75 and suggestions raised it to 72/75. All 62 available matching images were correctly associated. The ten absent cases produced zero false matches or suggestions. Fifteen cases used fixed hints. The test calls no live AI provider or system OCR.

## Reproduce

Use Python 3.12 with project and test dependencies. The recorded run used Python 3.12.16 and Pillow 13.0.0. Follow the [v4 fixture instructions](../smart-storage-v4/README.md#reproduce) for the synthetic PNGs. Keep private screen data out of the lab. Run from the v5 repository root with a separate v4 checkout at ../v4. Each dense benchmark imports from its own working directory.

```sh
python tools/benchmark_smart_v5.py --fixtures benchmarks/smart-storage-v4/lab --schedule extended
python tools/benchmark_smart_v5.py --fixtures benchmarks/smart-storage-v4/lab --schedule work
python tools/benchmark_smart_v5.py --fixtures benchmarks/smart-storage-v4/lab --orders
python tools/benchmark_smart_v5.py --fixtures benchmarks/smart-storage-v4/lab --bounds
python benchmarks/smart-storage-v5/profile_cost.py benchmarks/smart-storage-v4/lab
python benchmarks/smart-storage-v4/lab/detail_replay.py benchmarks/smart-storage-v4/lab
python benchmarks/smart-storage-v4/lab/simulate_timing.py
python benchmarks/smart-storage-v5/validate_timing.py
python benchmarks/smart-storage-v5/compare_search.py ../v4
python tools/benchmark_recall.py --rounds 3
python -m pytest -q tests server/tests
```

For v4 timing controls run both timing scripts from the v4 root, referring to the v5 copy of validate_timing.py by path. For v4 storage controls use tools/benchmark_smart_v4.py in the v4 checkout. Use `--quick` on either daily runner to omit encrypted archive checks. The [rollout checklist](../../docs/SMART_STORAGE.md#local-checks-before-rollout) covers live Windows and macOS validation.
