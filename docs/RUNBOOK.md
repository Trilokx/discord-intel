# Runbook

This runbook covers installation checks, scheduled operation, health checks,
logging, credential rotation, maintenance, troubleshooting, and incident
response for `discord-intel`.

There is no long-running `discord-intel` daemon. "Start" means running the
CLI or library from a job, and "stop" means disabling that job or stopping the
process that imports the library. The Bot API inventory is read-only and makes
no persistent connection.

## 1. Start, stop, and upgrade

### Interactive use

```sh
cd /srv/discord-intel
. .venv/bin/activate
set -a; . ./.env; set +a
discord-intel channels
```

Change directories to your own deployment path; `/srv/discord-intel` is a
generic example. Close the shell when finished.

### Scheduled job example (systemd)

Use your normal scheduler or supervisor. The following generic example runs a
one-shot notice and uses a protected environment file outside the repository:

```ini
# /etc/systemd/system/discord-intel-notice.service
[Unit]
Description=discord-intel scheduled notice job
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=discord-intel
Group=discord-intel
WorkingDirectory=/srv/discord-intel
EnvironmentFile=/etc/discord-intel.env
ExecStart=/srv/discord-intel/.venv/bin/discord-intel send --channel status --title "Scheduled status" --description "The scheduled job completed."
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/srv/discord-intel/var
```

```ini
# /etc/systemd/system/discord-intel-notice.timer
[Unit]
Description=Run the discord-intel notice job

[Timer]
OnCalendar=daily
Persistent=true
Unit=discord-intel-notice.service

[Install]
WantedBy=timers.target
```

Protect the environment file and data directory:

```sh
chmod 600 /etc/discord-intel.env
install -d -m 700 -o discord-intel -g discord-intel /srv/discord-intel/var
```

Start, check, and stop the timer:

```sh
systemctl daemon-reload
systemctl enable --now discord-intel-notice.timer
systemctl status discord-intel-notice.timer
systemctl list-timers --all discord-intel-notice.timer

systemctl disable --now discord-intel-notice.timer
```

Run once immediately to test after configuration:

```sh
systemctl start discord-intel-notice.service
systemctl status discord-intel-notice.service
```

Prefer scheduling a report/prune job before enabling any real posting job,
and validate with `--dry-run` first. Never put real webhook URLs, tokens, or
IDs in unit files or a repository.

### Upgrade

```sh
cd /srv/discord-intel
. .venv/bin/activate
python -m pip install --upgrade -e .
python -m compileall -q src
discord-intel --version
```

If a scheduled job is running, let it finish or stop its timer first. After an
upgrade, run `discord-intel channels`, `pytest` (if using a development
checkout), and a read-only `discord-intel report`. There are no database
migrations in 0.1 beyond initial schema creation; newer schema versions refuse
to open in older tools and produce `report_schema_invalid`.

### Stop and decommission

1. Disable timers, services, or external job schedules that call the toolkit.
2. Revoke webhooks and reset the bot token in Discord if the deployment is
   ending (or if credentials are leaving your control).
3. Remove the environment file and any copies in secret managers or CI.
4. Back up `var/` if audit evidence must be retained; otherwise remove the
   local database files after confirming no job is writing to them.
5. Remove the virtual environment and checkout if no longer needed.

## 2. Health checks

Run these checks after deployment, after configuration changes, and
periodically as part of monitoring.

| Check | Command | Healthy signal | Failure action |
|---|---|---|---|
| Channel mapping | `discord-intel channels` | Exit `0`; every channel is `ok` | Fill missing env vars or fix URL/host config. |
| Configuration parse | `discord-intel send --channel status --title "Health check" --dry-run` | JSON preview printed | Fix `EmbedError` or channel mapping errors. |
| Post log | `discord-intel report --db var/post_log.sqlite3 --format json` | JSON report with expected counts | Check `var/` permissions and DB path. |
| Recent delivery health | `discord-intel report --since <ISO-8601>` | No unexpected `failed` or `rate_limited` rows | See troubleshooting table and delivery logs. |
| Inventory | `discord-intel inventory` | `health.status` `ok` (or understood `partial`) | Fix token, guild ID, or permissions. |
| Secret hygiene | `python scripts/secret_scan.py --root .` | Exit `0`, 0 findings | Remove the value from the working tree, rotate it, and investigate how it got there. |
| File permissions | `ls -la .env var/` | `.env` mode `600`; `var/` accessible only to service user | `chmod 600 .env` and restrict `var/`. |
| SQLite integrity (maintenance window) | `sqlite3 var/post_log.sqlite3 "PRAGMA quick_check;"` | `ok` | Restore from backup or investigate disk/storage. |

The `report` command is read-only: it opens the database with `mode=ro` and
`PRAGMA query_only=ON` and does not create a missing file. If the database has
not been created yet, `report` returns `report_db_missing`; that is expected
before the first delivery.

### Interpreting the report

- `posted`: successful webhook responses.
- `failed`: exhausted retries, non-retryable HTTP failures, timeouts, or key
  conflicts.
- `duplicate`: active content-hash or idempotency claim suppressed an HTTP
  request.
- `rate_limited`: local per-channel sliding window refused the call.
- `by_error_code`: shows which failure class or suppression code dominates.
- `recent_failures`: bounded list of failed and locally rate-limited rows
  without payloads or secrets.

## 3. Logging

The library uses Python's standard `logging` module. The webhook client logs
to the logger named `discord_intel.webhooks`. It emits:

- `INFO`: successful posts and duplicate suppressions, with channel name,
  status, and attempts.
- `WARNING`: retries, exhausted deliveries, and local rate limiting, with
  channel, status, error code, attempts, and wait/retry durations.
- `ERROR`: state finalize/release failures or post-log write failures, with a
  channel and stable error code.

Log messages never include webhook URLs, tokens, headers, payload bodies,
message content, or raw transport exception text. Messages are passed through
the configured `Redactor` before emission.

For CLI runs, set `DISCORD_INTEL_LOG_LEVEL` to `DEBUG`, `INFO`, `WARNING`,
`ERROR`, or `CRITICAL`. CLI logs go to stderr, so JSON output on stdout stays
clean:

```sh
DISCORD_INTEL_LOG_LEVEL=INFO discord-intel report --format json > report.json
```

In your own application, configure logging explicitly:

```python
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
```

Log retention and shipping are outside the toolkit. If you forward logs to a
central system, keep access restricted and include the redaction guarantees in
your own review. Do not enable HTTP client debug logging that writes full
request headers or URLs. If you see a webhook URL or token in any log, treat
it as a credential exposure and rotate immediately.

## 4. Credential rotation

Treat webhook URLs and bot tokens as passwords. Rotate on a schedule required
by your policy, when a person with access leaves, and immediately on any
suspected exposure (chat, screenshot, log, commit, backup leak, or issue).

### Webhook rotation

1. Identify the channel key and environment variable name with
   `discord-intel channels` (it prints names, not URLs).
2. In Discord, create a replacement webhook for the same channel, or use the
   webhook's regenerate/delete flow if available in your client. Copy the new
   URL into your protected `.env` or secret manager.
3. Restart processes or jobs that read the environment at start, or wait for
   the next scheduled process to load the new environment.
4. Verify with `discord-intel channels` and a controlled post to a dedicated
   test channel where possible.
5. Delete the old webhook in Discord. Confirm the old URL is no longer
   accepted if your incident policy requires active verification.
6. Check `discord-intel report` and delivery logs for unexpected failures
   after rotation.

If a webhook URL was exposed, revoke/delete the old webhook first. Rotating
after cleaning up a message or commit is too late. Deleting a commit from
GitHub's visible branch does not remove it from forks, clones, caches, or
provider history; the credential must be considered compromised.

### Bot token rotation

1. In the Discord Developer Portal, open the application's **Bot** page and
   reset the token.
2. Update `DISCORD_INTEL_BOT_TOKEN` in the protected environment. Do not
   paste either token into tickets or chat.
3. Restart any long-lived process that imported settings; one-shot jobs pick
   up the new environment on their next run.
4. Run `discord-intel inventory` and confirm `health.status` is `ok` or an
   understood `partial`.
5. Check that the old token is rejected. Reset invalidates it immediately.

### Authorization policy changes

Role/user IDs and allowed commands live in `DISCORD_INTEL_AUTH_*`. After
changing them:

1. Restart long-lived processes so their `AuthorizationPolicy` and
   `Authorizer` are rebuilt; a one-shot process reloads on next start.
2. Remove the Discord role from someone who should lose access at the same
   time you remove its ID from the allowlist.
3. Existing unused confirmation tokens expire after
   `DISCORD_INTEL_CONFIRMATION_TTL_SECONDS`. `confirm` re-checks the current
   authorizer, so a revoked actor is denied. For immediate invalidation of
   pending confirmations, stop the integration and remove the relevant rows
   from the `confirmations` table while jobs are stopped, then restart.
4. Review the `audit_log` table for `authorization_denied` and
   `confirmation_rejected` events.

### Rotation log

Keep a small operator-owned record outside this repository:

| Credential | Stored in | Rotated at | Reason | Verified by |
|---|---|---|---|---|
| Webhook (`channel` key) | `.env` / secret manager | UTC timestamp | Scheduled / exposure | `channels` + test delivery |
| Bot token | `.env` / secret manager | UTC timestamp | Scheduled / exposure | `inventory` |
| Authorization allowlists | `.env` / secret manager | UTC timestamp | Staffing change | audit review |

## 5. Data maintenance and backup

### Post-log retention

Default retention is 30 days. Run pruning on a schedule after backups:

```sh
discord-intel prune --db var/post_log.sqlite3 --days 30
```

`--days` must be greater than zero in the CLI. The library's
`PostLog.prune(retention_days)` deletes rows with `created_at` strictly before
the cutoff and returns the deleted count. If `--days` is omitted, the CLI uses
`DISCORD_INTEL_POST_LOG_RETENTION_DAYS` or 30 days.

### State store cleanup

Dedupe claims expire naturally, and active rate checks delete old events for
the channel being checked. Run a periodic cleanup for all channels:

```python
from discord_intel import SQLiteStateStore

with SQLiteStateStore("var/state.sqlite3") as store:
    print(store.prune())
```

This removes expired or old failed dedupe claims and rate events older than
the default retention windows. Stop writers or run it during a maintenance
window if you need a consistent backup.

### Authorization store cleanup

Expired confirmations and old audit rows are not deleted automatically.
Schedule a maintenance call if your policy requires bounded retention:

```python
import time

from discord_intel import SQLiteAuthorizationStore

with SQLiteAuthorizationStore("var/audit.sqlite3") as store:
    print(
        store.prune(
            time.time(),
            confirmation_grace_seconds=86400,
            audit_max_age_seconds=90 * 86400,
        )
    )
```

Do not prune audit data before satisfying your incident and record-keeping
obligations. See `docs/DATA.md` for schema details.

### Backup and restore

1. Back up the protected environment/secret references separately from the
   data directory; do not store them together in version control or a shared
   unencrypted archive.
2. Back up `var/` while jobs are stopped, or use a SQLite-aware online backup
   method. WAL sidecar files may contain recent data; include them in a file
   copy or checkpoint the database first.
3. Restrict backup access as strictly as live data; backups contain content
   hashes, delivery metadata, and possibly actor IDs in the audit database.
4. To restore, stop jobs, restore files and ownership/permissions, run a
   read-only `discord-intel report`, and then restart jobs.

## 6. Troubleshooting

Errors carry a stable code in `[code]` form. The CLI prints
`error [code]: message` to stderr and exits `1`; successful commands exit `0`.
Argparse usage errors exit `2`.

| Error code | Meaning | What to do |
|---|---|---|
| `config_invalid` | Invalid env value, empty channel list, conflicting mapping, or bad limit/retry policy | Re-read `.env.example`; fix the named setting. Do not bypass validation. |
| `channel_unknown` | Channel name is not in the configured mapping | Add it to `CHANNELS` or `CHANNEL_MAP` with the correct env variable. |
| `webhook_missing` | Channel is known but its env variable is unset/empty | Populate the variable named in the error with a real webhook URL from your server. |
| `webhook_invalid` | URL is not HTTPS, contains credentials/fragment, uses a non-standard port, or host is not allowed | Replace the webhook URL or explicitly add a trusted host. Never log the URL while debugging. |
| `payload_invalid` | Empty/non-JSON payload, empty or oversized content, invalid embed list, invalid username, or idempotency key without dedupe | Fix the caller. Embed text overflow is normally truncated automatically; inspect custom mappings and arguments. |
| `http_timeout` | All attempts timed out | Check network/proxy connectivity and `HTTP_TIMEOUT_SECONDS`. |
| `http_network` | Transport failure after retries | Check DNS, firewall, TLS interception, and connectivity. |
| `http_rate_limited` | Discord returned `429` and the client either exhausted attempts or the requested wait exceeded `MAX_RETRY_AFTER_SECONDS` | Wait `.retry_after` seconds or let the next scheduled run retry. Raise the cap only if blocking is acceptable. |
| `http_client_error` | Non-retryable `4xx` response | Check that the webhook still exists and the URL is correct; a deleted/regenerated webhook makes the old URL fail. Do not print the URL. |
| `http_server_error` | Retryable `5xx` response exhausted attempts | Check Discord status and retry later. |
| `http_unexpected_status` | Unexpected non-2xx status (including redirects, which are not followed) | Verify endpoint/proxy configuration; a redirect is a configuration problem, not something to follow. |
| `rate_limited` | Local sliding window denied the send | Wait `retry_after` seconds or increase the window/limit after reviewing Discord limits. |
| `duplicate` | Not an exception: returned as `duplicate_skipped` outcome and logged as `duplicate` | Expected idempotent behavior; do not resend manually unless you intentionally change content or wait for TTL expiry. |
| `state_claim_conflict` | Same explicit idempotency key was reused with different content while its claim was active | Use a new idempotency key for different content. Never reuse a key for a changed message. |
| `storage_error` | SQLite state, post-log, or config store operation failed | Check permissions, disk space, file locks, and path. Read-only `report` never creates a missing DB. |
| `report_db_missing` | Post-log file does not exist | Confirm `--db` or `DISCORD_INTEL_POST_LOG_DB`. Create it by performing a delivery, not by touching an empty file. |
| `report_schema_invalid` | Database is not a post-log or schema is incompatible/newer | Point at the correct DB; do not edit schema by hand. Upgrade the tool if the schema is newer. |
| `report_query_failed` | SQLite could not be opened/queried read-only | Check file permissions, WAL sidecar access, and corruption. |
| `report_invalid_range` | Invalid date/time filter or limit | Use ISO-8601 dates/times or `YYYY-MM-DD`; keep `failure_limit` between 0 and 1000. |
| `embed_invalid` / `embed_invalid_color` / `embed_invalid_timestamp` / `embed_too_many_fields` / `embed_too_large` | Embed input violates a limit or shape | Fix color (0x000000-0xFFFFFF), use timezone-aware datetime/ISO-8601, reduce fields to 25 or fewer, or shorten content. |
| `inventory_config_invalid` | Missing/malformed bot token, guild ID, base URL, or timeout | Fix the env var named in the message; never echo the token. |
| `inventory_unauthorized` / `inventory_forbidden` | Bot token rejected or lacking permission | Reset token or adjust minimal invite permissions; see `docs/SETUP.md`. |
| `inventory_not_found` | Wrong guild/user resource, or bot not in server | Check server ID and bot membership. |
| `inventory_rate_limited` | Discord API rate limited inventory | Retry after `.retry_after` seconds. |
| `inventory_timeout` / `inventory_network` | Inventory transport failure | Check connectivity/DNS/proxy. |
| `inventory_bad_response` | Unexpected JSON shape or invalid JSON | Re-run; if persistent, check whether a proxy is altering responses. Never rely on raw body output. |
| `inventory_http_client_error` / `inventory_http_server_error` / `inventory_unexpected_status` | Other HTTP failure or unexpected status | Check Discord status, API base URL, and proxy behavior. |
| `auth_config_invalid` | Malformed allowlist ID, command name, or TTL | Fix env config; never silently fall back to an open policy. |
| `auth_denied` | Actor, command, or policy is not allowed | Verify role/user membership and command allowlist, and check the audit log reason code. |
| `auth_confirmation_invalid` | Unknown/missing token | Request a fresh confirmation; do not log the token. Tokens are shown only to the initiating actor. |
| `auth_confirmation_expired` | Confirmation TTL elapsed | Request a new confirmation. |
| `auth_confirmation_wrong_initiator` | Another actor presented someone else's token | Deny; this is not a transferable approval. Review audit events. |
| `auth_confirmation_mismatch` | Command or action differs from what was confirmed | Request a confirmation for the exact command and action. |
| `auth_confirmation_used` | Token already consumed, including a replay or lost race | Request a new confirmation; never allow reuse. |
| `auth_store_error` | Authorization SQLite failure | Check permissions, disk, and locks; fail closed until fixed. |

### Debugging without leaking secrets

- Use `discord-intel channels` to inspect mapping state instead of printing
  environment variables.
- Use `--dry-run` to inspect payloads. Payloads do not contain webhook URLs or
  bot tokens.
- Use `discord-intel report --format json` and audit reason codes for delivery
  and authorization evidence.
- Do not enable verbose HTTP debug logging from `httpx` or lower-level
  libraries; it may contain request URLs and headers.
- When sharing an error with a maintainer, share the error code, HTTP status
  if present, and a minimal synthetic reproduction. Redact names and paths as
  needed.

## 7. Incident response

If a webhook URL, bot token, or other credential is suspected exposed:

1. **Contain and rotate.** Revoke/delete the webhook or reset the bot token in
   Discord immediately. Update the protected environment; restart jobs that
   loaded it. Do not wait to determine whether the leak was real.
2. **Preserve evidence safely.** Keep relevant `post_log` and `audit_log`
   records and non-sensitive logs; do not copy secrets into tickets.
3. **Review.** Check `discord-intel report` for unexpected deliveries, channels,
   or error patterns, and review audit events for denied or wrong-initiator
   attempts.
4. **Check exposure paths.** Inspect commits, CI logs, screenshots, shell
   history, backups, and shared chat for the credential. If it reached git
   history, rotate first and then coordinate history cleanup per your
   organization's policy; assume forks/clones retain old objects.
5. **Fix the cause.** Add the missing secret scan, permission, or process
   control and verify `python scripts/secret_scan.py --root .` passes.
6. **Disclose appropriately.** For a vulnerability in this project, follow
   `SECURITY.md`. For a live incident, use your organization's process.

## 8. Known operational limits

- No built-in daemon, metrics server, or alerting loop; use your scheduler.
- No automatic audit retention; schedule `SQLiteAuthorizationStore.prune`.
- No automatic dedupe/rate-state pruning except lazy expiry; schedule
  `SQLiteStateStore.prune`.
- No automatic webhook rotation or secret-manager client; environment
  injection is the integration point.
- SQLite is a single-host store. Do not share the same database file over a
  network filesystem across hosts.
- Redaction is defense in depth for this toolkit's own output; it cannot
  protect payloads you write to your own logs or files.
