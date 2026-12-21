# Desktop diagnostic notifications

The recorder skips the whole frame whenever the Mac reports a protected desktop, including a protection change during capture. Missing screen recording permission delays automatic capture attempts for 30 seconds. After granting permission, reopen the app if macOS still denies access. The Today page links to System Settings. No diagnostic is queued for these two states. Other failures use the existing opt-in queue.

## Relay

Deploy the relay to Beta first. Clients keep the same request format. The relay also ignores the two exact expected Mac capture sites in versions 0.3.2, 0.3.3 and 1.0.0. Do not extend this exception to other versions without checking the source lines.

Counts are estimates by UTC receipt day, module, code, platform, version and code location. They are neither unique users nor incident timestamps. New Firestore counters in diagnostics use a date prefix and a signature field. Old rolling counters remain untouched and are excluded from digests. Previously overwritten dates cannot be recovered.

- The first report of a fatal error, database event or crypto.py error per signature per UTC day triggers an immediate notification attempt.
- Other issues trigger at most one early warning per signature per UTC day if 100 or more reports arrive in a ten-minute window starting with a report. Client batches count towards the window. Ten of the 50 immediate alert slots are reserved for serious issues.
- A single digest lists the top 100 signatures and totals for the previous UTC day, including alerts. Empty days produce no mail. The digest is separate from the immediate alert budget.

## Scheduled delivery

The first accepted diagnostic of the day also tries to send yesterday's digest. Without a scheduled job, days with no subsequent traffic may be missed. For daily coverage schedule a private Cloud Run Job at 00:15 UTC every day using the corresponding relay image, working directory /app, command python and two separate arguments:

1. `-c`
2. `import relay; relay.send_diagnostic_digest()`

Use the same Firestore project, USAGE_BACKEND=firestore, RELAY_DIAGNOSTICS_TO (defaults to RELAY_REPORT_TO) and mail secret bindings as the matching relay. Keep Beta and production separate. No public route is needed. Retry a failed job after five minutes. A shared claim suppresses concurrent sends and successful reruns. A crash after mail acceptance but before marking success may cause a duplicate. Verify in Beta with synthetic counts and a test inbox before deploying to production.

## Smoke checks

- Mac: deny recording, grant again and verify the next allowed capture. Check lock, unlock, screen saver and a system authentication prompt. Inspect the timeline for gaps on protected screens and resumed recording afterward.
- Windows: verify normal capture, pause/resume, exclusions and capture after unlock. Ordinary permission errors on Windows still follow the normal diagnostic path.
