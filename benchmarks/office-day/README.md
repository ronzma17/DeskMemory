# A whole office day with smart storage

Smart storage is on by default, so the question is what a real working day looks like with it: nine hours,
**955 changes of window**, spreadsheets, mail triage, copying values between two windows, reading, writing, code,
chats, two video meetings, breaks and a locked lunch. [day.py](day.py) replays such a day through the real recording
loop. Timing, change detection, privacy checks, budget, encoders, encryption and database are the real ones, and the
CPU time they need here moves the simulated clock, so a slow picture makes the next look late, as on a desk. The
desktop, the keyboard timer and the text recognition (450 ms a screenshot) are scripted. All content is made up.

Before: `f6e441d`. After: `e719d26`, with the search, encoding and change detection work of 2026-12-21. Same day,
same seed, Linux, 2 cores, Python 3.13.

| | 1440p before | 1440p after | 4K before | 4K after |
|---|---:|---:|---:|---:|
| Screens up for 2 s or more that were recorded, of 2,046 | 2,037 | 2,035 | 1,978 | **2,034** |
| The longest one that was missed | 2 s | 2 s | **15 s** | 2 s |
| Pictures in original size | 99.6% | 99.6% | 99.1% | 98.2% |
| ... in the last hour | 331 / 333 | 331 / 333 | 294 / 303 | 313 / 334 |
| Fallbacks to an ordinary JPEG because encoding took too long | 0 | 0 | 113 | **0** |
| Recent pictures (limit 400 MB, the default) | 154 MB | 153 MB | 253 MB | 225 MB |
| CPU time for pictures | 1,631 s | **816 s** | 2,500 s | **1,635 s** |
| CPU time to notice changes | 209 s | **86 s** | 458 s | **174 s** |
| One picture, 95% within / longest | 1.8 / 2.1 s | **0.9 / 1.1 s** | 2.7 / 4.7 s | **2.1 / 2.5 s** |
| Search for a typed number, 95% within | 3 ms | 4 ms | 3 ms | 4 ms |
| Database | 16 MB | 16 MB | 15 MB | 15 MB |

* At 4K the old encoder fell behind when windows changed quickly. It missed 68 screens, 53 of them up for 3 to 15
  seconds. Now all 12 missed ones were up for 2 seconds.
* Of 1,035 numbers typed that day, 1,009 to 1,011 are found, each with a picture in original size. Those that were
  looked at among the others had been cut in two by a line break of the drawing, so no line contains them.
* The limit was never reached, so raising it to 500 MB would not have kept more of these days.
* After the automatic cleanup nine days later 25 MB of pictures are left. All numbers are still found, 45 to 49%
  of them with a picture.
* Search does not get slower from frequent changes of window. Ten rebuilt histories gave -2.5% to +7.5% between the
  two versions, half of them around zero. The 29.5% in an earlier report did not come back.

Files: [before 1440p](results/before-1440p.json), [after 1440p](results/after-1440p.json),
[before 4K](results/before-4k.json), [after 4K](results/after-4k.json).

```
python benchmarks/office-day/day.py --size QHD --hours 9      # or FHD, UHD; about 40 minutes
```

## What this does not tell

It is a simulation on Linux. Battery, heat, real text recognition and real programs are not in it. For that, work a
normal day on Windows or a Mac and run `python tools/day_report.py 2026-12-22`: it prints counts, sizes and times,
never text from the screen.
