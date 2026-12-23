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

## iPhone preview

[Set up offline search, read-only history and file transfer on iPhone · 内测与安装指南](docs/iphone.md)

## What it does

- **Search what you saw.** Type a word, a
  name or an order number and get the screen where it appeared. Search runs on your
  PC and works for English and Chinese.
- **Ask AI.** "How much was that power bill, and when's it due?" AI answers from
  your own screens and shows the screenshots it used.
- **Your day at a glance.** A timeline of what you did and for how long, daily
  summaries and weekly reports, and to-dos it can pick up for you.
- **Screenshots.** Press <kbd>Alt</kbd> + <kbd>&#96;</kbd>, then click a window to copy it, or drag an
  area and mark it up with a pen, highlighter, shapes, arrows, mosaic or text.
- **Clipboard.** Press `Alt+V` to open history and `Alt+1` through `Alt+9` to
  paste a numbered item.
- **Quick Search anywhere.** `Alt+M` opens a small search bar over any app.
  `Alt+P` pauses or resumes recording. Use Option instead of Alt on Mac.
- **Your library.** A gallery of screenshots by day, your own screenshots and
  uploads, files, favorites and notes, all searchable.

## Privacy

- **Recording is your choice.** On first launch, choose recording with automatic
  AI summaries and to-dos, local recording only, or keep recording off. Updates
  preserve your choice. Change it in Settings → Privacy. Closing the window leaves the tray
  running. Use Pause or Quit to stop recording. Running
  `python -m deskmemory record` starts a session directly.
- **What's recorded.** Screenshots, recognized text, app names and window titles
  may include open documents. File activity includes paths, times and sizes.
  The desktop app reads temporary copies of supported browser history databases.
  Importing earlier visits and downloads is a separate action.
- **Exclusions.** Site rules filter browser history and downloads. Folder and
  filename rules filter file activity and download destinations. These rules
  still allow screenshots of open content. Pause recording or exclude the app
  to keep that content off the record. Both modes skip recognized private
  windows by default. Safe mode also tries to mask sensitive information.
  Window detection and text recognition can miss sensitive content.
- **Local storage.** DeskMemory encrypts the database with SQLCipher and
  screenshots with AES-256-GCM. Windows DPAPI or macOS Keychain protects the
  local key. Other programs running as you may have access. The defaults are
  `%LOCALAPPDATA%\DeskMemory` on Windows and
  `~/Library/Application Support/DeskMemory` on macOS. `DESKMEMORY_HOME`
  overrides the location. Clipboard history uses a separate encrypted database
  and stays out of DeskMemory backups. Opening Clipboard for the first time
  enables history and AI lookup. If you ask AI about copied items, matching
  text may be sent to the model. You can turn off lookup or history in Clipboard settings.
- **Smart storage** is built in. Use Settings → Storage to choose the
  capture interval, cleanup schedule and retention periods. Native screenshots
  keep their input dimensions, including 4K. Text screens favor lossless
  WebP. Mixed images can protect text while compressing photos separately.
  Small edits can share a lossless base. The gallery reconstructs each
  screen before showing it. The app budgets 400 MB per day for automatic pictures and 25 MB per day for selected keys. Busy days
  may include small previews, previews with selected text kept at original
  detail, or text-only records. The 25 GB
  first-year target is an estimate. Older versions may lack support for
  layered pictures or incremental screenshots.
  [See the retention and testing notes](docs/SMART_STORAGE.md).
- **Background AI.** With your permission and an eligible plan or gift,
  DeskMemory sends relevant record text to the model provider to generate
  daily summaries, weekly reports and to-dos. You can change this in Settings →
  General → Automatic AI summaries and tasks or Settings → Privacy →
  Background AI access. Spending Credits on suggested questions requires
  a separate opt-in in Settings → General.
- **Optional online features.** Ask and Chats work independently of background
  AI access. A regular AI question can share its text, recent messages,
  relevant records and selected attachment text with the model provider.
  Ask and Chat share and remember the **Online** setting. With Online on,
  edit your question before pressing **Send**. This starts a web search
  immediately, without a separate preview or confirmation. Only your typed
  question goes through our server to Gemini for the search. Screen history,
  earlier messages and attachments are excluded. Gemini may generate several
  queries for Google Search. You can open the sources to check the answer.
  Google Drive backups and diagnostics are separate choices.
  Automatic diagnostics are off by default. They send error categories,
  counts and technical details such as version, OS and code location.
  Manual reports may be linked to your account or network address.
- **Backups and deletion.** Store your recovery code separately from backups.
  Deleting visits does not delete screenshots. Existing backups may retain
  copies of deleted information.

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

After 10 minutes of total use, new users can claim **1,000 free Credits** in the
app while signed in. Time before sign-in counts too. The gift includes AI summaries,
weekly reports and to-do checks. All benefits last 30 days from the time you claim.
See the [website](https://mydeskmemory.com/#pricing) for yearly plans and extra Credits.

## Quick start

To run from source instead of the installer.

**Windows** (Python 3.10+):

```powershell
git clone https://github.com/ronzma17/DeskMemory.git
cd DeskMemory
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

pythonw -m deskmemory tray     # opens the tray and asks before first recording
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
screenshot ─► changed? (dHash) ─► OCR (Windows / Apple Vision) ─► encrypted image + SQLCipher full-text index
                   │ no                                                       │
                   └─► skip                         search · timeline · AI answers (relevant text only)
```

- **Change detection** uses a 256-bit perceptual hash. Smart storage also checks
  local changes such as a single new digit.
- **Small letters:** Windows' OCR wants Chinese letters about twice as large as they are at
  100% display scaling. Each line of text is found from its pixels and read once, enlarged:
  93% of two-character words can be found instead of 66% ([measured](benchmarks/small-letters)).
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
