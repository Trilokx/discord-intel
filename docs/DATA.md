# Data handling, retention, and privacy

`discord-intel` keeps local state minimal. Message bodies, embed text, payload
JSON, webhook URLs, bot tokens, and authorization headers are never written
to its databases. This document describes exactly what is stored, where,
why, how long it is kept by default, and how to delete it.

All paths below are defaults under `var/` relative to the process working
directory. They are configurable through environment variables. The
directories and files are excluded from version control by `.gitignore`.

## Summary of local data

| Store | Default path | Purpose | Contains secrets? |
|---|---|---|---|
| State | `var/state.sqlite3` | Dedupe claims and rate-limit events | No raw URLs/tokens; contains channel keys and hashes |
| Post log | `var/post_log.sqlite3` | Delivery outcomes and reporting | No payload text or secrets; contains content/dedupe hashes |
| Authorization | `var/audit.sqlite3` | Pending confirmations and audit trail | No raw confirmation tokens; contains actor IDs and token hashes |

SQLite WAL sidecar files (`*.sqlite3-wal`, `*.sqlite3-shm`) can contain recent
records until checkpointed. Treat them as part of the database.

## State database

### `dedupe_claims`

| Column | Type | Meaning |
|---|---|---|
| `channel` | TEXT | Configured channel key (part of primary key). |
| `dedupe_key` | TEXT | SHA-256-derived key from `(channel, content_hash)` or `(channel, idempotency_key)`. |
| `content_hash` | TEXT | SHA-256 of canonical payload bytes. |
| `status` | TEXT | `claimed`, `posted`, or `failed`. |
| `created_at` | REAL | UTC epoch seconds when this claim was created/reclaimed. |
| `expires_at` | REAL | UTC epoch seconds when the claim no longer blocks a repost. |
| `posted_at` | REAL / NULL | UTC epoch seconds when delivery succeeded. |
| `failure_code` | TEXT / NULL | Stable error code or suppression reason for a released claim. |

The raw payload and raw idempotency key are not stored. The dedupe key is a
one-way hash scoped by channel.

### `rate_limit_events`

| Column | Type | Meaning |
|---|---|---|
| `id` | INTEGER | Local row identifier. |
| `channel` | TEXT | Channel key the slot belongs to. |
| `ts` | REAL | UTC epoch seconds of an accepted local send. |

Events have no user identifiers or payload data. Old events are removed when
that channel is evaluated or when `SQLiteStateStore.prune()` runs.

### Retention

- Dedupe claims stop blocking at `expires_at` and are deleted by
  `SQLiteStateStore.prune()` (or overwritten when reclaimed).
- `prune()` defaults: delete failed claims older than 3600 seconds and rate
  events older than 86400 seconds; expired claims are always deleted.
- No automatic background pruning runs because there is no daemon. Call
  `prune()` from the same scheduler that runs your jobs.

Deleting `state.sqlite3` resets local dedupe/rate history. It does not delete
post-log or audit records. This can allow immediate reposting and is an
operator action that should be intentional.

## Post-log database

SQLite schema version is stored in `PRAGMA user_version` (current version 1).

### `post_log`

| Column | Type | Meaning |
|---|---|---|
| `id` | INTEGER PRIMARY KEY | Append-only row identifier. |
| `created_at` | TEXT | Fixed-width UTC ISO-8601 timestamp. |
| `channel` | TEXT | Configured channel key. |
| `status` | TEXT | `posted`, `failed`, `duplicate`, or `rate_limited`. |
| `content_hash` | TEXT | SHA-256 of canonical payload bytes. |
| `dedupe_key` | TEXT / NULL | Derived dedupe key when deduplication was enabled. |
| `http_status` | INTEGER / NULL | Final HTTP status, if an HTTP request was made. |
| `attempts` | INTEGER | HTTP attempts made (0 for duplicate/local suppression). |
| `duration_ms` | REAL / NULL | Client-call duration including waits/retries. |
| `error_code` | TEXT / NULL | Stable error code or `duplicate` for suppressed rows. |
| `retry_after` | REAL / NULL | Retry hint in seconds for rate limits. |

Indexes support reporting by timestamp and by `(channel, status)`.

Not stored: message content, embeds, field values, webhook URLs, response
bodies, bot tokens, actor IDs, or source file paths.

### Content hashes and privacy

`content_hash` is a deterministic SHA-256 over the canonical payload JSON.
It is a pseudonymous fingerprint:

- It cannot be reversed directly for high-entropy payloads.
- A low-entropy payload can be guessed by hashing candidate payloads.
- Identical payloads produce identical hashes across rows and channels.

Therefore the post-log database and backups should be treated as internal
operational data, not public datasets. Do not publish hashes or the database.

### Read-only reporting

`discord-intel report` opens the post-log only when the file already exists,
using a SQLite read-only URI plus `PRAGMA query_only=ON`. It validates the
required table and columns. Report output contains aggregate counts, time
range, channel keys, error codes, HTTP status, attempts, and retry hints. It
does not include payload content, webhook URLs, tokens, or paths.

### Retention and cleanup

- Default CLI retention variable: `DISCORD_INTEL_POST_LOG_RETENTION_DAYS=30`.
- `discord-intel prune --db var/post_log.sqlite3 --days 30` deletes rows whose
  `created_at` is strictly before `now - 30 days` and prints the count.
- `PostLog.prune(retention_days)` is the library API. It requires a non-negative
  finite number of days.
- There is no automatic retention job; schedule the CLI or API call in your
  environment and back up only within your policy.
- Deleting the post-log file removes reporting history. Recreate it by
  allowing the client to write a new one on the next delivery.

## Authorization database

### `confirmations`

| Column | Type | Meaning |
|---|---|---|
| `id` | TEXT PRIMARY KEY | Random confirmation identifier (not the token). |
| `token_hash` | TEXT UNIQUE | SHA-256 hash of the raw confirmation token. |
| `initiator_id` | TEXT | Discord actor ID that requested the confirmation. |
| `command` | TEXT | Normalized allowed command name. |
| `action` | TEXT | Caller-defined action label. |
| `created_at` | REAL | UTC epoch seconds. |
| `expires_at` | REAL | UTC epoch seconds; confirmation is invalid at/after this point. |
| `used_at` | REAL / NULL | UTC epoch seconds when consumed; NULL means unused. |

The raw token is returned once to the caller and is never stored. A database
reader cannot replay a confirmation from the hash alone.

### `audit_log`

| Column | Type | Meaning |
|---|---|---|
| `id` | INTEGER PRIMARY KEY | Event row identifier. |
| `created_at` | TEXT | Fixed-width UTC ISO-8601 timestamp. |
| `event` | TEXT | See list below. |
| `actor_id` | TEXT / NULL | Discord actor ID when valid and available. |
| `command` | TEXT / NULL | Normalized command label, or NULL if invalid. |
| `action` | TEXT / NULL | Normalized action label, or NULL if invalid. |
| `outcome` | TEXT | `denied`, `requested`, `confirmed`, `rejected`, `executed`, `failed`. |
| `reason_code` | TEXT / NULL | Authorization or confirmation reason code. |
| `confirmation_id` | TEXT / NULL | References the confirmation identifier, never the token. |
| `detail` | TEXT / NULL | Short diagnostic detail (for example an exception class name), capped at 200 characters. |

Events: `authorization_denied`, `confirmation_requested`,
`confirmation_confirmed`, `confirmation_rejected`, `action_executed`,
`action_failed`.

What is not stored: raw confirmation tokens, message/action payloads, command
arguments, webhook URLs, bot tokens, summaries, or exception messages. The
audit log is a local accountability record, not a payload archive.

Audit rows contain raw actor IDs locally so operators can investigate denied
or replayed attempts. Treat the audit database as personal/operational data
even though tokens are absent.

### Retention and cleanup

Confirmations expire by TTL but are not deleted automatically. Audit rows are
also kept until an operator prunes them. There is no automatic daemon task.

`SQLiteAuthorizationStore.prune(now, confirmation_grace_seconds=86400,
audit_max_age_seconds=None)`:

- deletes confirmations with `expires_at < now - confirmation_grace_seconds`;
- leaves audit rows untouched unless `audit_max_age_seconds` is provided;
- when provided, deletes audit rows older than `now - audit_max_age_seconds`.

Example values: 86400 seconds confirmation grace and 90 days audit retention
are illustrative only; choose retention that satisfies your legal,
security, and incident-response obligations. Deleting `audit.sqlite3`
removes both pending confirmations and audit history.

## Inventory output

`discord-intel inventory` prints a redacted snapshot to stdout and writes
nothing to disk. It contains:

- synthetic bot/user/guild placeholders and redacted ID fields,
- channel references (`channel-001`, ...), channel types, positions, names,
  and parent references,
- role names, positions, and managed flags,
- webhook references, channel references, names, types, `has_token`, and
  redacted URL placeholders,
- aggregate health counts and partial-failure notes,
- generation timestamp and a redaction summary.

Raw tokens, raw webhook URLs, raw webhook tokens, and raw guild/channel/role/
user IDs are not emitted. Channel, role, guild, and webhook names are emitted
for operability and may be sensitive. If you redirect inventory output to a
file, its lifecycle and access controls are your responsibility.

## Network egress and telemetry

The toolkit sends data only:

- to configured webhook URLs when you call `WebhookClient` or a posting CLI
  command, and
- to the configured Discord API base URL using `GET` when you run inventory.

There is no telemetry, analytics, crash reporting, update check, or call to
any other service. Tests never contact Discord. `httpx` is used only as a
transport client.

## Deletion checklist

To delete all data associated with a deployment:

1. Stop schedulers/services that call the toolkit.
2. Revoke associated webhooks and bot tokens in Discord if the deployment is
   ending or credentials may have been exposed.
3. Remove local database files and sidecars (after backing up any records
   you are required to keep):

   ```sh
   rm -f var/state.sqlite3 var/state.sqlite3-wal var/state.sqlite3-shm
   rm -f var/post_log.sqlite3 var/post_log.sqlite3-wal var/post_log.sqlite3-shm
   rm -f var/audit.sqlite3 var/audit.sqlite3-wal var/audit.sqlite3-shm
   ```

4. Delete backups, copied CSV/JSON reports, redirected inventory output, and
   logs containing operational metadata according to your policy.
5. Remove `.env` or the secret-manager entries and any CI copies.
6. Confirm no scheduled job or service will recreate the files later.

## Data-subject requests

The toolkit does not maintain user profiles, message archives, or contact
information. If an operator receives a request to delete an individual's
data, the relevant local locations are:

- `confirmations.initiator_id` and `audit_log.actor_id` for the person's actor
  ID in the authorization database;
- operational logs or backups outside the toolkit that the operator created.

No payload archive exists to search. Content hashes are not keyed to users.
Coordinate with your organization's privacy process; this document is not
legal advice.

## Backups and security

Protect live databases, WAL sidecars, and backups with the same controls as
`.env` secrets: restrictive filesystem permissions, dedicated service user,
and access-controlled backup storage. Although raw credentials and message
content are not stored in these databases, delivery metadata, hashes, actor
IDs, and confirmation state can reveal operational patterns or support
targeted guessing. See `docs/SECURITY.md` and `docs/RUNBOOK.md`.
