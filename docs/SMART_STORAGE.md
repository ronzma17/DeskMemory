# Smart storage

Enable **Settings → Storage → Smart storage** on a desktop that has this feature. It starts off. It leaves recording consent, Safe mode, exclusions, existing favorites, uploaded pictures, explicitly kept screenshots and retention periods intact. It only changes the default cleanup schedule to daily when the user has not picked an interval. Disabled cleanup stays off. Turning smart storage off restores the normal default schedule if smart storage set it.

## What changes

- The recorder checks 128 × 64 pixel regions in addition to the whole-screen dHash. It ignores known repeating states, reduces work on sustained video and checks adjacent regions for edits. It only commits a new baseline after a successful write. A dialog between samples may still be missed.
- Text screens favor lossless WebP. If it is too large, the normal alternative is native-size AVIF with full 4:4:4 chroma at quality 58. A busy or battery-powered machine can use a fast lossless preset for simple screens or 4:4:4 JPEG at quality 80. AVIF and JPEG can lose fine detail. Switching on smart storage does not enlarge a lower-resolution source.
- On suitable mixed screens the recorder also tries a layered file. It protects flat parts of the interface, full-width bands and outward-rounded OCR rectangles with a one-pixel guard. Each protected pixel stays in a full-resolution binary-alpha lossless WebP. Only the background uses lower-resolution AVIF, up to 1920 × 1080 in landscape or 1080 × 1920 in portrait. This trial runs on AVIF candidates of at least 32 kB, up to 12 megapixels, when the machine is not busy or on battery. Missing positions for nonempty OCR text, excessive textured overlap or invalid geometry skip the trial. Text that OCR misses over a photograph may be softer.
- Every layered file must be at least 20% smaller than the original native-size candidate. DeskMemory decodes it and verifies the RGB values of all protected pixels before accepting it. If any check fails, the verified native-size file stays in use. No screenshot depends on another. Only approved, already masked pixels enter the encoders and permission is rechecked before saving.
- A layered screenshot uses a single encrypted `.dmr.enc` file. The DMR1 payload has a four-byte identifier, two big-endian 32-bit stream lengths, the foreground and the background. No separate word list or mask file is written. Key promotion preserves the encrypted bytes. Switching smart storage off leaves existing layers readable on this version. Export and full-image viewing use a flattened PNG. **Older releases cannot read DMR1.** Keep a compatible reader when moving or restoring these backups.
- The desktop viewer first shows a small preview. Choose **1:1** for one source pixel per device pixel, or double-click a location to zoom there. Opening a search hit can center and highlight the first matching text found with local OCR. Manual navigation cancels pending focus. Missing OCR or a mismatch leaves the original picture available.
- On cleanup the selector looks for new OCR lines, amounts, attachments, completed operations, edits, distinct windows and stable images with little text. It can collapse sequences of keystrokes and recognize recurring outcomes with different identifiers. Per capture day, up to 12% is reserved for stable images with little text and up to 20% for results with context. The remaining selection favors gaps of 30 and then 15 minutes when useful images fit, followed by additional content per byte. Unused reserves return to the same day. Existing keys count toward the day. The planner only changes eligible older pictures. Selected images keep their encoded bytes, including older JPEGs. Earlier detail loss cannot be reversed.
- The other eligible pictures are permanently removed. Their text is still searchable until the text retention limit. Use **Keep** or a favorite to protect an important screenshot before cleanup. Use **Delete memory** to explicitly remove a saved item. One-time picture cleanup leaves text and history alone.
- The UI, search viewer, CLI, exports, phone previews, local backups and Drive restore support mixed formats. Only legacy JPEG key images use the old smaller Drive copy. Native key images count toward cloud usage at their original compressed sizes. Keep an up-to-date desktop reader when restoring a new backup. Old installations may lack AVIF support.

## Budget model

| Setting | Choices | Initial value |
| --- | --- | --- |
| Daily automatic pictures | 400, 500, 600, 650 or 800 MB | 500 MB |
| Key images per capture date | 20, 25, 30, 35, 40 or 50 MB | 30 MB |
| First-year target | 15, 25, 50 GB or off | 25 GB |

Existing saved choices, including 650/40 MB, carry forward. The recorder estimates a daily pattern from active minutes in the preceding seven local dates using only timestamps already in the encrypted index. It does not create a new activity log. With no history, 12% is immediately available and another 70% accrues over eight active hours. The final eight hours of the calendar day progressively release unused reserves. A late start, a new schedule or a changed budget can alter the pacing. The first eligible picture, special results, files, amounts and periodic samples can use some capacity early. They cannot exceed the overall automatic-picture cap. High motion receives less priority. A paced record keeps searchable text where permitted. A still-visible page gets one fresh attempt after two minutes. No screen is queued on disk for a later retry.

MB and GB are decimal. For budgeting the app rounds individual encrypted files up to 4 KiB blocks. The file system may use a different allocation unit. Recent use includes automatic pictures already on disk for the local day. A frame that does not fit is saved as text only where allowed. Smaller pictures can still fit. The budget resets at local midnight. User-initiated pictures and uploads remain available. Existing protection and age rules take precedence.

The initial estimate assumes daily cleanup and seven days of full pictures. The model allows eight days of intake, including one day of backlog. It counts key images for the remaining 357 days. The first-year estimate is 4.00 GB of recent pictures + 10.71 GB of key pictures + 2.16 GB for the database and WAL + 2 GB for other data, or **18.87 GB**. A larger observed database or other measured overhead replaces the corresponding allowance.

The target may reduce higher key allowances to 30 MB a day. Smaller 20 and 25 MB allowances require an explicit selection. A warning appears when the requested settings may still exceed the target. The app never shortens retention or deletes existing keys just to meet the target. If a day has no keys and no candidate fits, one picture can exceed the allowance. The estimate cannot bound existing history, protected data, uploads, delayed cleanup, backups or storage beyond year one. The standard retention periods are seven days for full screens, five years for key images and unlimited text. A one-year key retention option is available separately.

## Local checks before rollout

Use disposable profiles and synthetic screens for automated tests. In a source checkout with dependencies installed, run

```sh
python -m pytest -q tests/test_smart_*.py tests/test_shotcodec.py tests/test_storage_*.py tests/test_retention.py
python -m pytest -q tests server/tests
```

Browser tests use Playwright Chromium. Set PHONE_CHROMIUM to its executable if needed. Native Windows and macOS packaging checks are defined in the preflight workflows. Verify both installed builds with a mixed-format backup before widening rollout. Verify a user can still browse new formats after switching smart storage off. Also test missing viewers, pause or exclusion during a save, an interrupted cleanup, a full disk, concurrent favorites, deletion, merging and restoration from a separate test account.

For a 7–14 day pilot, keep a separate backup, use a test profile and review **Storage** before starting cleanup. Running `python -m deskmemory stats` in the correct profile shows up to 14 calendar days of smart-storage counters. P95 is the upper bound of a duration bucket across successful records. RSS samples occur at successful records. Image bytes are encrypted logical sizes. Database bytes include the WAL at the last sample. Budget-only records are a subset of text-only records. Paced counts records held back to reserve space and is included in Budget-only. DMR counts layered screenshots. The counters contain no screen text, images, window titles or per-frame history. They live in the encrypted database, so database backups can include them. Forgetting everything clears them.

Before enabling smart storage, run `python -m deskmemory stats --storage-preview` to compare the two selection rules on the same available full pictures from the last 14 calendar days. It leaves pictures, history and cleanup choices alone. The comparison excludes protected images, uses the existing encoded sizes and includes today's partial data. It assumes daily cleanup unless a custom schedule was chosen. It cannot predict future encoder savings or recover earlier deletions.

Track missed edits separately on known tasks with a reference set. Compare the same user-selected questions under both policies, including small totals, short errors, scrolling and charts. Require zero lost protected pictures, zero privacy regressions, decodable retained pictures and no drop in task retrieval before enabling by default. The initial targets require observation on real workloads. Avoid saving source screens or OCR strings to diagnostics.

## Synthetic benchmarks

`python tools/benchmark_smart_day.py --budget 650 500` tests two daily schedules with built-in synthetic screens. Supply `--fixtures PATH` to use a generated lab directory with fixtures and stress subdirectories. The script encodes once per fixture, replays simulated OCR and timestamps, writes temporary encrypted profiles, applies retention and decodes the survivors. Use `--quick` to skip disk checks. The test does not record your screen. Do not point it at a private photo directory.

`python tools/benchmark_smart_zoom.py PATH` requires the six synthetic 4K screens and tokens.txt generated by the storage lab. It uses local Tesseract with its English data to obtain word positions. It compares RGB differences in the detected boxes and fixed test panels, then scores the same 240 digits before and after encoding at three scales. Recognition accuracy after software resampling can differ from both native OCR and visual reading. Neither benchmark measures a live desktop's power draw or day-long capture rate.
