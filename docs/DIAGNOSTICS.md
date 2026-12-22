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

## Drive reports and recovery

With automatic reports enabled, a desktop can send a closed set of Drive fields inside the existing backup code. An example is `drive.upload.rate.429.recovered.d1_7`. Both ends check the vocabulary, and the client rechecks the queue before sending. A 400 from an older relay falls back to `backup.runtime` for failures and skips recovery events. Deploy the relay before shipping the desktop build.

- Stages cover quota checks, listing, uploads, downloads, cleanup and other Drive operations. Categories distinguish authentication, access, capacity, throttling, network, timeouts, server errors, missing items, invalid data and other errors. HTTP 0 means no status is available.
- The age is measured from the last successfully backed-up database snapshot's pack time, excluding picture-only passes. Buckets are under 24 hours, 1–7 days, over 7 days, no saved record or unknown. Exact times, Drive file IDs, names, URLs, account identifiers and error text stay out of the report.
- Each operation that succeeds after retry reports the first transient error once. A recovered operation contributes to the daily summary but never to burst alerts. A failure may be followed by a successful backup on a different run. Anonymous counters cannot establish that connection. Older `backup.runtime` counters do not reveal the cause or outcome.
- Reads and uploads have two short retries for transient errors. Downloads have a separate capped resume schedule. A lost upload response is checked against the same session before sending more data. Never automatically replay a deletion. A failed cleanup after a confirmed upload leaves its backup timestamp intact and defers pack collection if older snapshots could still need those packs.

## Read-only schedule check

Run `python3 tools/check_diagnostic_scheduler.py` from an authenticated Cloud Shell. This prints serving revisions, yesterday's UTC processing marker and the results of two independent checks for production and Beta. It checks visible Scheduler locations for a direct OAuth POST to the matching private Cloud Run job in us-west1, then checks its command, required settings, most recent trigger and execution. It does not run a job, enable APIs, edit IAM, change projects or send mail.

`REVIEW` or `UNKNOWN` requires investigation. Check permissions and any custom region, indirect trigger or command before creating another job. A processed day may have been handled by the relay's fallback, including days without any events. A successful run does not establish inbox delivery. Verify the subject in Resend when there were eligible events. Inspect bindings separately if a job was created from an older image.

## Create missing digest jobs from Cloud Shell

Use `python3 tools/setup_diagnostic_scheduler.py setup` only for the reviewed revisions listed in that file. The setup processes Beta before production. With no arguments the script only checks its configuration. For a general audit, use `tools/check_diagnostic_scheduler.py`.

- Setup enables Cloud Scheduler and IAM APIs. If Scheduler used to be enabled, re-enabling it can immediately run previously missed schedules. Review any known legacy schedules before proceeding.
- The tool creates a private `dm-diagnostics-daily` Cloud Run Job in each project using the serving revision's image digest and runtime identity. It passes only Firestore selection and the sender, recipient and mail key settings. It reuses Secret Manager references. If the mail key was a plain environment value, setup enables Secret Manager and creates a separate secret for the job with a secret-level access grant for its runtime identity. It leaves the relay untouched.
- The dedicated `dm-digest-trigger` caller gets Invoker on this job only. Scheduler uses an OAuth POST at 00:15 UTC. The five-minute retry applies to a failed trigger request. Once Cloud Run accepts the request the task has its own retry policy.
- The script does not run a job on demand. CONFIG_OK verifies configuration, not execution or mail delivery. Check after the scheduled time with `python3 tools/setup_diagnostic_scheduler.py check`. Read the execution status and processing marker separately. A day without eligible events does not generate mail.
- Setup refuses to replace conflicting jobs, schedules and identities. If a step fails, resources already created remain. Inspect the last step and retry after resolving the cause. The job image is pinned and will not change when the relay is deployed. Review it separately when digest code or mail configuration changes.
