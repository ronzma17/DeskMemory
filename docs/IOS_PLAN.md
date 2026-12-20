# DeskMemory for iPhone — early design notes

The [working preview and setup guide](iphone.md) describes the current feature set. Google Drive delivers encrypted copies and files. Search works offline. Ask AI uses the DeskMemory account and credits, and defaults to the last synced desktop model. Items below are future options unless documented in the guide.

The first release should make it possible to send a file from a computer with one action and open it on an iPhone. Desktop memories remain read-only. The phone never records the screen or changes desktop records.

## First priority — Send to iPhone

- Pair trusted devices once and let the user pick a default destination. Keep the desktop session active when the phone signs in. Allow revocation.
- Add Send to iPhone to screenshot, file and clipboard menus in DeskMemory, then to Windows Explorer and macOS Finder. Accept any file type, multiple files, images and text. Send the original bytes, even when a screenshot is absent from the cloud backup.
- One click starts delivery. Show queued, transferring, delivered, opened and retry states. Confirm delivery only after the phone verifies the file. Show progress for large files and allow cancel.
- Keep remote delivery independent of a shared Wi-Fi network. Consider a short-lived end-to-end encrypted relay for transfers. No Drive backup required for transfer. Send only an opaque transfer ID in push notifications. Enforce expiry, size and rate limits and clean up on completion.
- On iPhone, open the Inbox from the notification. Provide preview when supported, Save to Files, copy and the share sheet. Never auto-open incoming files. Resume interrupted transfers and avoid duplicates. Queue if the device is offline or iOS restricts background work.
- Measure tap-to-preview time on Wi-Fi and cellular with real devices. Test offline delivery, locked phone, notifications denied, device revocation, multiple desktops, duplicate names, long filenames, large files and interrupted transfers.

## Today and Ask AI

- Show today's uploaded activity, summaries, timeline, available screenshots, file records and read-only tasks. Label the source computer and last sync time. Separate offline, missing backup, partial upload and genuinely empty days.
- Read encrypted snapshots with device-local keys. Fetch images on demand. Respect key-screenshot-only backups. Keep the transfer inbox separate from long-term memory.
- Provide search and Ask AI with links back to evidence, using the existing account, credits and privacy controls. Only send relevant content after consent.
- Validate SwiftUI, Keychain, Drive access, encrypted snapshot compatibility and notification delivery in TestFlight before an iOS App Store submission. No Mac App Store dependency.
