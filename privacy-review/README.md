# Privacy settings and data flow


- **Recording is your choice.** On first launch, choose recording with automatic
  AI summaries and to-dos, local recording only, or keep recording off. Updates
  preserve your choice. If you kept it off, you can turn it on in Settings → General.
  Closing the window leaves the tray running. Use Pause or Quit to stop recording.
- **What's recorded.** Screenshots, recognized text, app names and window titles
  may include open documents. File activity includes paths, times and sizes.
  The desktop app reads temporary copies of supported browser history databases.
- **Exclusions.** Site rules filter browser history and downloads. Folder and
  filename rules filter file activity and download destinations. These rules
  still allow screenshots of open content. Pause recording or exclude the app
  to keep that content off the record. Both modes skip recognized private
  windows by default. Safe mode also masks the card numbers, passwords, keys
  and one-time codes it recognizes before anything is saved.
- **Local storage.** DeskMemory encrypts the database with SQLCipher and screenshots with AES-256-GCM. Windows DPAPI or macOS Keychain protects the local key. Other programs running as you may have access.
- **Automatic AI summaries and tasks.** Choose **Record and organize with AI**
  during setup or turn it on in **Settings → General**. With an eligible plan or gift,
  DeskMemory sends relevant record text to the model provider to generate
  daily summaries, weekly reports and to-dos. You can turn it off in
  **Settings → General**. Spending Credits on suggested questions requires
  a separate opt-in there.
- **AI memory.** Short facts that you add, import or ask the AI to remember are
  kept encrypted on your PC. Only the ones that fit a question are sent with
  it. With Max, the AI also notes lasting facts from your chats and can look
  into earlier ones. See, change, delete or turn it off in
  **Settings → General → AI memory**.
- **Connections.** DeskMemory reads nothing from your email, calendar or other
  apps unless you connect them in **Settings → Connections**. After that, it looks
  there only when you ask something and the AI decides it needs to. Your computer
  asks the service directly, and the matching text goes with your question to the
  model provider. Daily summaries, to-dos and AI memory don't use these accounts.
  Sign-ins are encrypted on your computer and stay out of backups. The AI can only
  read. It can't send, change or delete anything there.
- **Optional online features.** Ask and Chats work independently of background
  AI access. A regular AI question can share its text, recent messages,
  relevant records and selected attachment text with the model provider.
  While **Web** is on next to the message box (the default), the AI searches
  the web or opens a page when a question needs it, without a separate
  confirmation. Search words that the AI writes, or a page's address and what
  to look for, go through our server to Anthropic Claude. Screen history,
  earlier messages, attachments and memories are not attached, but search
  words can include details from them. A page from your browsing history or an
  earlier chat is opened only after you agree. You can open the sources to
  check the answer.
  Google Drive backups and diagnostics are separate choices.
  Automatic diagnostics are off by default. They send error categories,
  counts and technical details such as version, OS and code location.
  Manual reports may be linked to your account or network address.
- **Backups and deletion.** Store your recovery code separately from backups.
  Deleting visits does not delete screenshots. Existing backups may retain
  copies of deleted information.

More in the [privacy policy](https://mydeskmemory.com/privacy.html).

## Check your installation

Use a blank document and invented text. Keep real emails and personal details out of the test.

1. Check the recording setting. With recording paused, type a new phrase into a blank document and leave it visible for longer than your capture interval. Check the screenshot timeline for that period.
2. With local recording enabled, use a different sample phrase. Check that a new screenshot appears, then pause recording again.
3. Review automatic AI organization, connected accounts, backups and diagnostic reporting separately.

These checks illustrate visible behavior. They do not verify every data path or audit the installed binary.
