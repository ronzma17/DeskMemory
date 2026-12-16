<p align="center">
  <img src="site/img/brain.png" width="96" alt="" style="image-rendering: pixelated">
</p>

<h1 align="center">DeskMemory</h1>

<p align="center">
  <b>Can't recall it? Search it.</b><br>
  A private, searchable memory of what you saw on your computer.
</p>

<p align="center">
  <a href="https://mydeskmemory.com">Website</a> ·
  <a href="https://mydeskmemory.com/#download">Download for Windows</a> ·
  <a href="https://mydeskmemory.com/changelog.html">What's new</a> ·
  <a href="https://mydeskmemory.com/zh/">中文</a> ·
  <a href="mailto:support@mydeskmemory.com">Support</a>
</p>

---

Forgot which email had that number, which site you saw that hotel on, or where a
file went? DeskMemory keeps an encrypted record of your screen on your own PC.
Search a word you remember and you're back on the exact screen, with the time and
the app. Only remember the gist? Ask AI in plain words.

## What it does

- **Search what you saw.** Every app, every page, every document: type a word, a
  name or an order number and get the screen where it appeared. Search runs on your
  PC in milliseconds and works for English and Chinese.
- **Ask AI.** "How much was that power bill, and when's it due?" AI answers from
  your own screens and shows the screenshots it used.
- **Your day at a glance.** A timeline of what you did and for how long, daily
  summaries and weekly reports, and to-dos it can pick up for you.
- **One-key screenshots.** `Alt+Shift+S`: click a window to copy it, or drag an
  area and mark it up with a pen, highlighter, shapes, arrows, mosaic or text.
- **A clipboard that keeps multiple copies.** Turn it on in Settings and paste
  any of them again quickly.
- **Quick Search anywhere.** `Alt+Shift+M` opens a small search bar over any app.
- **Your library.** A gallery of screenshots by day, your own screenshots and
  uploads, files, favorites and notes, all searchable.

## Privacy

A tool that records your screen has to earn trust, so privacy is part of the design:

- **On your PC, encrypted.** The database is SQLCipher (AES-256) and every
  screenshot is AES-256-GCM encrypted before it touches the disk. The key is
  protected by Windows (DPAPI), so only your Windows account on this PC can open it.
- **You decide what's remembered.** Exclude apps, sites and folders, pause from the
  tray (`Ctrl+Alt+P`), and delete records by time, app or site.
- **Private windows stay private.** Private / InPrivate browser windows are skipped,
  and private windows and sensitive sites are kept out of AI summaries and reports.
- **Safe mode** masks card numbers, keys, passwords and one-time codes before the
  screen is saved (best effort, it works from the recognized text).
- **AI only sees what it needs.** Searching happens on your PC; when you ask AI,
  only the relevant text is sent, with sensitive items redacted. No AI? Search,
  timeline and screenshots work without it.
- **Backups are yours.** Optional, encrypted backups go to a hidden app folder in
  your own Google Drive. A recovery code lets you move your memory to a new PC.

More in the [privacy policy](https://mydeskmemory.com/privacy.html).

## Download

**Windows 10 (1809 or later) or Windows 11, 64-bit:**
[DeskMemory-Setup.exe](https://mydeskmemory.com/#download). The installer is in
English, 简体中文 and 繁體中文.

The installer isn't code-signed yet, so Windows may show "Windows protected your
PC" the first time. Click **More info → Run anyway**.

**macOS 14 or later:** in development. A preview runs from source (below).

Installed copies update themselves from the app (Settings → What's new).

## Plans

| | Free | Pro | Max |
|---|---|---|---|
| Recording, search, timeline, to-dos, screenshots, clipboard | ✓ | ✓ | ✓ |
| AI chat, daily summaries, weekly reports | | ✓ | ✓ |
| Credits each month | | 9,000 | 60,000 |
| Claude Opus 5.5 | | | ✓ |
| Price | $0 | $16.99/month ($8.99 first month) | $100/month |

New accounts get **1,000 free Credits** on sign-in. Yearly plans and extra Credits
are on the [website](https://mydeskmemory.com/#pricing).

## Quick start

To run from source instead of the installer.

**Windows** (Python 3.10+):

```powershell
git clone https://github.com/ronzma17/DeskMemory.git
cd DeskMemory
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

pythonw -m deskmemory tray     # records in the background, tray icon
python -m deskmemory app       # opens the DeskMemory window
```

Windows reads text with its built-in OCR and the language packs you have. To add
Chinese (PowerShell as Administrator):

```powershell
Add-WindowsCapability -Online -Name 'Language.OCR~~~zh-CN~0.0.1.0'
```

**macOS 14+ preview** (Python 3.12, `brew install sqlcipher`): the same
`pip install -r requirements.txt`, then `python -m deskmemory tray`. Grant Screen
Recording and Accessibility when macOS asks. Quick Search is `Option+Shift+M`.

### Command line

```powershell
python -m deskmemory search CMAU1234567   # search screen text
python -m deskmemory show 42              # open the screenshot for result #42
python -m deskmemory where Booking        # where did a file go (renames, moves)
python -m deskmemory web resume           # which site was it (browser history)
python -m deskmemory snip                 # take one screenshot (Windows)
python -m deskmemory stats
python -m deskmemory --help               # everything else
```

## How it works

```
screenshot ─► changed? (dHash) ─► OCR (Windows / Apple Vision) ─► encrypted JPEG + SQLCipher full-text index
                   │ no                                                       │
                   └─► skip                         search · timeline · AI answers (relevant text only)
```

- **Change detection:** a 256-bit perceptual hash; frames that barely changed are skipped.
- **Search:** SQLite FTS5 with the trigram tokenizer, so IDs like `CMAU1234567`
  and Chinese text without spaces both match.
- **AI:** the model calls local tools (search the screen text, read one screen,
  browser history, files). Requests go through a small relay (`server/`) that
  holds the API keys, counts usage and stores no questions or answers.

## Repository

| Folder | What's in it |
|---|---|
| `deskmemory/` | the app: recorder, OCR, encrypted store, tray, window (`web/index.html`), AI, backups, screenshot tool |
| `server/` | the relay (FastAPI on Cloud Run): sign-in, AI requests, plans and Stripe webhooks |
| `site/` | mydeskmemory.com (GitHub Pages) |
| `packaging/` | PyInstaller, the Inno Setup installer, MSIX |
| `tools/` | evaluation, migration and website build scripts |
| `tests/` | tests for the app and the server (`python -m pytest -q tests server/tests`) |

Releases are built by GitHub Actions when a version tag is pushed.

## License

[MIT](LICENSE). Questions or feedback: [support@mydeskmemory.com](mailto:support@mydeskmemory.com).
