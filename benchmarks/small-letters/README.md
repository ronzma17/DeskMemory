# Small Chinese letters

Windows' text recognition wants Chinese letters 20 to 30 pixels high. At 100% display scaling most of them are 11
to 15, and of the two-character words people search for (合同, 发票, 上海) more than a third could not be found, because
they were read wrong. Since 2026-12-22 the lines of text are found from the pixels alone, and each one is read once, enlarged,
black on white, packed onto a sheet with the others ([textlines.py](../../deskmemory/textlines.py)).

18 made-up screens ([pages.py](pages.py): news, search results, sheets, a document, code, files, an order form,
settings, a calendar, chats, a slide, a video ...), drawn in Edge and read with Microsoft's Chinese recognition on
GitHub's Windows Server. None of their sentences was used while the code was written.

| Screen and display scaling | Two-character words found, whole screenshot at once | Line by line | English words and numbers |
|---|---:|---:|---:|
| 1920 x 1080, 100% | 65.6% | **93.0%** | 95.7% → 99.6% |
| 2560 x 1440, 100% | 65.5% | **93.2%** | 95.0% → 99.7% |
| 1920 x 1080, 125% | 85.5% | **96.4%** | 99.2% → 99.6% |
| 3840 x 2160, 150% | 94.9% | **99.0%** | 99.1% → 99.9% |
| 3840 x 2160, 200% | 98.0% | **99.7%** | 99.8% → 99.2% |

The words are where they stand on the screen: 1 to 2 pixels off, 95% within 3. The black box over a password relies on
that.

## What it costs

The engine's time goes into the letters, about 0.3 ms for each one, so a completely new screen costs more than before: at
1080p 950 instead of 530 ms of processor time. But nine of ten lines were on one of the last screenshots already, and
those are known by their pixels. An hour of the made-up office day ([day.py](day.py)), one after the other on the same
machine:

| | At once | Line by line |
|---|---:|---:|
| Processor time per screenshot | 633 ms | **232 ms** |
| ... in an hour | 4.1 min | **1.5 min** |
| Two-character words that can be found afterwards | 66.7% | **86.7%** |
| Database | 3.3 MB | 3.4 MB |
| Screens up for 2 s or more that were recorded, of 237 | 233 | 233 |

* English screens cost less too. Icons used to pass for Chinese characters there, and four of them switched the Chinese
  recognition on for three days. Now it takes common characters in words that look like Chinese.
* Lines with Chinese are shown a second time, larger and bolder. It adds 2 to 3 points at 100% and 125%. Only what the
  second reading says differently is kept.
* English is still read from the whole screenshot at once. On sheets the English engine was worse (87 to 90%
  instead of 93%).
* What is written over a photo or a video has no plain background to cut letters from. It is read as it is: on the page
  with a video 84% are found at 100%, 92 to 99% from 125% on.

## What this does not tell

The screens are web pages. Fonts and sizes are those of the real programs, but nobody's real windows were looked at. Old
screenshots keep the text they have. Nothing changed on macOS, which has another recognition.

```
python benchmarks/small-letters/measure.py 1920x1080@1 3840x2160@1.5     # Windows with Chinese recognition, playwright
python benchmarks/small-letters/day.py --hours 1 --at-once               # and without --at-once
```

Numbers of each page: [results/2026-12-22.json](results/2026-12-22.json).
