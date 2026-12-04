# DeskMemory

A local, private, searchable memory of everything shown on your screen (Windows).

Every few seconds DeskMemory takes a screenshot, skips it if nothing changed,
reads the text with the OCR engine built into Windows, and adds it to a
full-text index. Later you can search for a container number, a name, or a
phrase and jump back to the exact screen where you saw it.

> **Status:** prototype (weeks 1-3 of 6): screen text, file activity and browser
> history are recorded and searchable from the command line, with normal/safe
> modes and encrypted storage. Retention, a tray icon and a web UI are next.
> See the [roadmap](#roadmap).

## Privacy first

A tool that records your screen is sensitive software, so privacy is part of
the design, not an add-on:

- **Everything stays on your computer.** No network calls, no cloud, no telemetry.
- Data is stored in `%LOCALAPPDATA%\DeskMemory`, outside the code folder and
  outside OneDrive/Dropbox sync.
- **File activity is metadata only**: names, folders, times and sizes of files in
  Desktop, Documents and Downloads. File contents are never opened or read.
- **Browser history** (Chrome/Edge) is read from the browser's own local history
  file. Private/Incognito windows are never in it. URL query strings are dropped
  before saving (they can contain login tokens or reset links); only search
  words like `?q=` are kept, and one-time ids in URL paths become `:id` (both modes).
- **Delete everything** at any time: close DeskMemory and delete that folder.
- **Two modes.** People want different things, so you choose:

  | | Normal (default) | Safe |
  |---|---|---|
  | What's on screen | recorded as is | recorded, minus the items below |
  | Private / InPrivate browser windows, password managers | recorded | never captured (checked *before* the screenshot) |
  | Card numbers, keys and passwords, verification codes | recorded | replaced in the text, blacked out on the screenshot |
  | Your own exclusions (below) | apply | apply |

  ```powershell
  python -m deskmemory safe on     # a running `record` switches within one frame
  python -m deskmemory safe off
  python -m deskmemory safe        # which mode am I in?
  ```

  The lock screen and blank frames are skipped in both modes (nothing to read).
  Safe mode is best effort: it works from OCR text, and very small text can be
  misread (e.g. Chinese "验证码" in a tiny font), so a code next to it is then missed.
- **Your exclusions (optional, empty by default)**: no block-list of "bad sites"
  can ever be complete, so the main protection is redacting sensitive *content*
  and encryption. On top of that you choose what you never want remembered:

  ```powershell
  python -m deskmemory exclude app Code.exe        # VS Code is never captured
  python -m deskmemory exclude title "Bank of America"
  python -m deskmemory exclude site chase.com      # not imported from browser history
  python -m deskmemory exclude folder "D:\Private" # file activity there is ignored
  python -m deskmemory folders add "D:\Work"       # choose which folders are watched
  ```

  When an excluded window is in front, nothing is captured. When it is only
  *visible* (in a corner, behind another window), exactly the visible part is
  blacked out before OCR and saving, so its content never reaches disk.
  Adding an exclusion offers to delete what was already recorded. The lists live
  in `%LOCALAPPDATA%\DeskMemory\settings.json` (not in this repo).
- **Forget**: `python -m deskmemory forget --app X` / `--domain Y` deletes rows,
  index entries and image files, then compacts the database so the data is
  physically gone.
- **Safe mode: sensitive content is redacted on any site or app**, before indexing, and blacked
  out on the screenshot before it is saved: card numbers (network prefix + Luhn
  checksum), API keys and tokens (known formats, `password: ...` labels, and
  high-entropy random strings), and verification codes. Measured on fake data (`python tools/redact_eval.py`, 2,400 secrets and 3,200
  look-alikes): 99.5% caught, 0.1% false alarms (all from random 16-digit numbers
  that happen to pass the card checks). The look-alikes include shapes found on real
  recordings: Gmail ids in the address bar, words joined by dashes, sentences whose spaces OCR lost,
  and calendar rows.
- **Known limitation**: Chrome only puts "Incognito" in the window title on the
  New Incognito Tab page, so once a site is open, Chrome Incognito windows are NOT
  recognised (Edge InPrivate windows always are). Chrome never writes Incognito
  browsing into its history file, so browser history is unaffected.
- **Encrypted at rest (both modes)**: the database is a SQLCipher file (AES-256,
  full-text search still works) and every screenshot is AES-256-GCM encrypted
  (`.jpg.enc`) before it touches the disk. The random key is wrapped with Windows
  DPAPI, so only your Windows account on this PC can unlock it; there is no
  password to type. This protects a lost disk, a copied folder or a backup; it
  does not protect against a program running as you while you are logged in.
  `show` decrypts into a temporary copy that is deleted again after 15 seconds.
  Upgrading from an older version: stop `record`, then run
  `python tools/encrypt_existing.py` once.
- **Forgets on a schedule** (you choose; 0 = forever):

  | | default |
  |---|---|
  | full screenshots | 7 days |
  | key screenshots (first of each window, then one per 10 min, 640 px wide) | 1 year |
  | text, file activity, browser history (what search uses) | 5 years |

  ```powershell
  python -m deskmemory keep                     # show the rules
  python -m deskmemory keep screenshots 30      # change one
  python -m deskmemory cleanup                  # preview, then apply now
  ```

  Nothing is deleted automatically until you have run `cleanup` once yourself;
  after that `record` applies the rules every hour.
- **Recovery code and backups** (no account, no server): the key only works on
  this PC, so set up a recovery code once (20 characters, shown once, kept in your
  password manager or on paper). A second copy of the key is locked with it.

  ```powershell
  python -m deskmemory recovery            # make the code (or --check / --new)
  python -m deskmemory export              # one encrypted .smbak file with everything
  python -m deskmemory import backup.smbak # on a new PC: file + code = all back
  ```

  The export holds the database and screenshots (already encrypted), your settings
  (encrypted) and the code-locked key, never the PC-bound one.

  Automatic backups, so nobody has to remember: pick a folder on another disk or
  in OneDrive, and the recorder / tray writes one every 7 days and keeps the newest 3
  (it only ever deletes its own `DeskMemory-auto-*` files there). Backups work
  while recording: the database is copied with SQLite's online backup.

  ```powershell
  python -m deskmemory autobackup set "$HOME\OneDrive\DeskMemory backups"
  python -m deskmemory autobackup now      # or tray > Back up now
  ```

## How it works

```
screenshot (mss) ─► changed? (dHash) ─► OCR (Windows.Media.Ocr) ─► encrypted JPEG + SQLCipher FTS5
                         │ no
                         └─► skip
```

- **Change detection:** a 256-bit perceptual hash (dHash). If it differs from
  the last kept frame by only a few bits, the frame is skipped.
- **Search:** SQLite FTS5 with the `trigram` tokenizer, so substring search
  works for both IDs like `CMAU1234567` and Chinese text with no spaces.

## Quick start

Requires Windows 10/11 and Python 3.10+.

```powershell
git clone https://github.com/<your-username>/deskmemory.git
cd deskmemory
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

pythonw -m deskmemory tray                 # runs in the tray, no console window
python -m deskmemory record --minutes 10   # or in a terminal; Ctrl+C to stop early
python -m deskmemory search CMAU1234567
python -m deskmemory show 42               # open the screenshot for result #42
python -m deskmemory where Booking         # where did a file go? (renames, moves)
python -m deskmemory web resume            # which site was that on? (browser history)
python -m deskmemory stats
```

### The DeskMemory window

Tray > Open DeskMemory (also a left-click on the icon), or `python -m deskmemory app`,
opens DeskMemory in its own window (WebView2, the Edge engine built into Windows;
no browser tab, no disk cache). Closing the window keeps recording in the tray.
`python -m deskmemory ui` still opens the same page in your web browser. It is a local page: search with highlighted matches and thumbnails, browser
history and file trails next to them, a timeline of each day, and a viewer where
← / → step through time and T shows the text read from that screen.
It only listens on 127.0.0.1, every request needs a random token that changes on
each start, and screenshots are decrypted in memory and sent with `no-store`.

### Questions (optional, off by default)

```powershell
python -m deskmemory ai setup     # paste a Gemini API key (stored with DPAPI)
python -m deskmemory ai on        # shows exactly what will be sent, asks for "yes"
python -m deskmemory ask "which shipment was the oversized one?"
```

The AI doesn't see your memory: it calls local tools (search the screen text,
read one screen, search browser history, search files), our search runs on your
PC, and only those results go back, redacted (card numbers, keys, codes). Answers
cite the screens they came from (`[#4153]`, clickable in the ui), and every
answer lists everything that was sent. Try it safely on invented data first:
`python tools/make_demo_data.py`.

#### Without your own key: the relay

`server/relay.py` is a small FastAPI service that holds ONE Gemini key on the
server: users sign in (a signed token; Google sign-in is next), get a daily
allowance, and the relay forwards their requests. It stores no questions or
answers, only a count per user per day, and passes through only the fields Gemini
needs. The app side is the same question loop with a different provider:
`python -m deskmemory ai relay https://...`.

### Two modes for your data across PCs

* **Convenient (default for most people)**: sign in with Google once (`login URL`,
  then `cloud on`). Every day an encrypted backup (database + key screenshots,
  a few hundred MB) goes to a hidden app folder in *your* Google Drive, and the key is
  kept by the relay, encrypted with Cloud KMS and bound to your account. On a new
  PC: `python -m deskmemory restore URL`, sign in, everything is back. Trade-off,
  stated before you turn it on: the server could open your data.
* **Private**: `cloud off`. The server forgets the key; only your recovery code
  (`recovery`, `export`, `import`) can move your memory to another PC.

### Tray icon

`pythonw -m deskmemory tray` puts a dot in the notification area. Colour shows the
state: green recording, blue recording in safe mode, orange not capturing right
now (private window, lock screen, an excluded app), grey paused. Right-click:
pause / resume (also left-click), safe mode, open a search terminal, open the data
folder or log, start with Windows, quit. While paused, file activity and browser
history from that time are not saved either. Only one recorder runs at a time.

### OCR languages

Windows OCR uses the language packs installed on your system. To check and add
Chinese (run PowerShell as Administrator):

```powershell
Get-WindowsCapability -Online | Where-Object Name -like 'Language.OCR*'
Add-WindowsCapability -Online -Name 'Language.OCR~~~zh-CN~0.0.1.0'
```

## Tests

```powershell
python -m pytest
```

## Roadmap

- [x] Week 1: capture, dHash de-duplication, Windows OCR, FTS5 search (CLI)
- [x] Week 2: line de-duplication, file activity (`where`), browser history (`web`)
- [x] Week 3: privacy layer: normal/safe mode, exclusions, redaction of secrets,
      encryption (SQLCipher + DPAPI)
- [ ] Week 4: faster encrypted search (page cache), auto-expiry with key screenshots,
      tray icon with pause, key backup
- [ ] Week 5: local web UI (127.0.0.1 only) ✓, questions with sources (Gemini) ✓,
      then a small server so users don't need a key
- [ ] Week 6: measurements, demo video
- [ ] Later: semantic search, natural-language questions

## License

MIT
