# Smart storage

Enable **Settings → Storage → Smart storage** on a desktop that has this feature. It starts off. It leaves recording consent, Safe mode, exclusions, existing favorites, uploaded pictures, explicitly kept screenshots and retention periods intact. It only changes the default cleanup schedule to daily when the user has not picked an interval. Disabled cleanup stays off. Turning smart storage off restores the normal default schedule if smart storage set it.

## What changes

- The recorder checks 128 × 64 pixel regions in addition to the whole-screen dHash. It ignores known repeating states, reduces work on sustained video and checks adjacent regions for edits. It only commits a new baseline after a successful write. A dialog between samples may still be missed.
- Normal text and flat user interfaces favor lossless WebP. More complex screens can use AVIF with full chroma sampling at quality 58. A busy or battery-powered machine can use JPEG at quality 80 with full chroma sampling. Smart captures keep the input dimensions. AVIF and JPEG can lose fine detail.
- Only approved pixels pass to the encoder. The app checks decoding and rechecks recording rules before writing. Each image has its own encrypted file. A reader can open a single picture without any other frame.
- On cleanup, the selector looks for useful combinations of new OCR lines, numbers, statuses, edits, different windows, time periods and stable images with little text. It scores a local calendar day as a group, counts previously selected images against the day and only changes eligible older pictures. Selected images keep their encoded bytes, including older JPEGs. Smart cleanup cannot restore details that an older encoder discarded.
- The other eligible pictures are permanently removed. Their text is still searchable until the text retention limit. Use **Keep** or a favorite to protect an important screenshot before cleanup. Use **Delete memory** to explicitly remove a saved item. One-time picture cleanup leaves text and history alone.
- The UI, search viewer, CLI, exports, phone previews, local backups and Drive restore support mixed formats. Only legacy JPEG key images use the old smaller Drive copy. Native key images count toward cloud usage at their original compressed sizes. Keep an up-to-date desktop reader when restoring a new backup. Old installations may lack AVIF support.

## Budget model

| Setting | Choices | Initial value |
| --- | --- | --- |
| Daily automatic pictures | 500, 650 or 800 MB | 650 MB |
| Key images per capture date | 30, 40 or 50 MB | 40 MB |
| First-year target | 15, 25, 50 GB or off | 25 GB |

MB and GB are decimal. For budgeting the app rounds individual encrypted files up to 4 KiB blocks. The file system may use a different allocation unit. Recent use includes automatic pictures already on disk for the local day. A frame that does not fit is saved as text only where allowed. Smaller pictures can still fit. The budget resets at local midnight. User-initiated pictures and uploads remain available. Existing protection and age rules take precedence.

The initial estimate assumes daily cleanup and seven days of full pictures. The model allows eight days of intake, including one day of backlog. It counts key images for the remaining 357 days. The first-year estimate is 5.20 GB of recent pictures + 14.28 GB of key pictures + 2.16 GB for the database and WAL + 2 GB for other data, or **23.64 GB**. A larger observed database or other measured overhead replaces the corresponding allowance.

The effective key allowance can fall to 30 MB a day. A warning appears when the requested settings may still exceed the target. The app never shortens retention or deletes existing keys just to meet the target. If a day has no keys and no candidate fits, one picture can exceed the allowance. The estimate cannot bound existing history, protected data, uploads, delayed cleanup, backups or storage beyond year one. The standard retention periods are seven days for full screens, five years for key images and unlimited text. A one-year key retention option is available separately.

## Local checks before rollout

Use disposable profiles and synthetic screens for automated tests. In a source checkout with dependencies installed, run

```sh
python -m pytest -q tests/test_smart_*.py tests/test_shotcodec.py tests/test_storage_*.py tests/test_retention.py
python -m pytest -q tests server/tests
```

Browser tests use Playwright Chromium. Set PHONE_CHROMIUM to its executable if needed. Native Windows and macOS packaging checks are defined in the preflight workflows. Verify both installed builds with a mixed-format backup before widening rollout. Verify a user can still browse new formats after switching smart storage off. Also test missing viewers, pause or exclusion during a save, an interrupted cleanup, a full disk, concurrent favorites, deletion, merging and restoration from a separate test account.

For a 7–14 day pilot, keep a separate backup, use a test profile and review **Storage** before starting cleanup. Running `python -m deskmemory stats` in the correct profile shows up to 14 calendar days of smart-storage counters. P95 is the upper bound of a duration bucket across successful records. RSS samples occur at successful records. Image bytes are encrypted logical sizes. Database bytes include the WAL at the last sample. Budget-only records are a subset of text-only records. The counters contain no screen text, images, window titles or per-frame history. They live in the encrypted database, so database backups can include them. Forgetting everything clears them.

Before enabling smart storage, run `python -m deskmemory stats --storage-preview` to compare the two selection rules on the same available full pictures from the last 14 calendar days. It leaves pictures, history and cleanup choices alone. The comparison excludes protected images, uses the existing encoded sizes and includes today's partial data. It assumes daily cleanup unless a custom schedule was chosen. It cannot predict future encoder savings or recover earlier deletions.

Track missed edits separately on known tasks with a reference set. Compare the same user-selected questions under both policies, including small totals, short errors, scrolling and charts. Require zero lost protected pictures, zero privacy regressions, decodable retained pictures and no drop in task retrieval before enabling by default. The initial targets require observation on real workloads. Avoid saving source screens or OCR strings to diagnostics.
