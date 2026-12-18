# Architecture

`discord-intel` is a synchronous Python library with a thin CLI. It provides
outbound webhook delivery, generic embed formatting, persistent local
delivery controls, read-only inventory, and authorization primitives. It does
not run a daemon, connect to the Discord Gateway, or expose an inbound
network endpoint.

```mermaid
flowchart LR
  env[Environment / .env] --> registry[ChannelRegistry]
  registry --> client[WebhookClient]
  client --> state[(SQLiteStateStore)]
  client --> log[(PostLog)]
  client --> webhook[Discord webhook HTTPS]
  log --> report[reporting.py read-only]
  inventorySettings[InventorySettings] --> inventory[InventoryClient]
  inventory --> api[Discord Bot API GET]
  policy[AuthorizationPolicy] --> service[ConfirmationService]
  service --> audit[(SQLiteAuthorizationStore)]
```

## Design goals

1. **Configurable and domain-neutral.** Channel names come from the operator's
   environment, not from source code. Nothing in the library assumes a
   particular organization, project, or content domain.
2. **Fail closed.** Missing or malformed safety configuration disables the
   protected operation instead of silently bypassing it.
3. **Secrets stay out of output.** Webhook URLs, bot tokens, auth headers, and
   known identifiers are never logged, stored in exceptions, or rendered in
   inventory output.
4. **Safe to adopt and operate.** One runtime dependency, local SQLite state,
   no host-specific paths, no bundled credentials or production data, and an
   MIT license.
5. **Testable without Discord.** HTTP is injected through `httpx` transports,
   clocks and sleep are injectable, and all tests use synthetic values.

## Non-goals for 0.1

- Inbound Gateway listeners, HTTP interactions endpoints, and command
  registration.
- Built-in commands or destructive operations.
- Message archival, ingestion, search, or analytics.
- Hosted services, dashboards, or an administrative web UI.
- Domain-specific workflows or personal operational tooling.

## Module map

| Module | Responsibility |
|---|---|
| `errors.py` | Stable `ErrorCode` enum and exception hierarchy with safe messages. |
| `redaction.py` | `Redactor` for known values and webhook/token/header patterns, plus recursive value scrubbing. |
| `config.py` | Environment parsing for channel bindings, allowed hosts, URL validation, retry policy, rate-limit policy, delivery settings, and DB path defaults. |
| `embeds.py` | Generic `Embed`, `EmbedField`, neutral `EmbedColor`, timestamps, truncation, and Discord limit validation. |
| `state.py` | `SQLiteStateStore`: atomic dedupe claims and per-channel sliding-window rate limiting. |
| `postlog.py` | `PostLog`: append-only SQLite delivery outcome log and retention pruning. |
| `reporting.py` | Read-only SQLite reporting (`mode=ro`, `query_only`) and text/JSON formatters. |
| `webhooks.py` | `WebhookClient`: payload validation, route resolution, dedupe/rate-limit integration, HTTP retry loop, `429` handling, redacted logging. |
| `inventory.py` | `InventorySettings`, `InventoryClient`: GET-only Bot API inventory with output redaction and partial health results. |
| `authorization.py` | `AuthorizationPolicy`, `Authorizer`, `ConfirmationService`, `SQLiteAuthorizationStore`, and audit records. |
| `cli.py` | `channels`, `send`, `report`, `prune`, and `inventory` subcommands. |

## Delivery pipeline

```text
client.send(channel, ...) / client.post_payload(channel, payload, ...)
        |
        v
1. Validate payload and serialize canonical JSON (sorted keys)
   - compute SHA-256 content hash from the canonical bytes
        |
        v
2. Resolve channel via ChannelRegistry
   - channel key -> configured env variable -> HTTPS URL check
   - host must be in the allowed-hosts set
        |
        v
3. Optional dedupe claim (SQLiteStateStore.claim_dedupe)
   - atomic INSERT/claim before any HTTP request
   - active duplicate -> log "duplicate", return DUPLICATE_SKIPPED
   - active key with different content -> state_claim_conflict error
        |
        v
4. Optional per-channel rate slot (SQLiteStateStore.acquire_rate_slot)
   - denied -> release claim, log "rate_limited", raise LocalRateLimitError
        |
        v
5. HTTP POST with retry loop
   - 2xx -> success
   - 429 -> honor Retry-After / JSON retry_after / reset-after,
            or use backoff if absent; fail early if wait exceeds cap
   - retryable 5xx/transport errors -> exponential backoff + jitter
   - other 4xx -> fail immediately without retrying
        |
        +--> success: finalize claim as "posted"; log "posted"; return result
        |
        +--> failure: release claim as "failed"; log "failed"; raise WebhookError
```

### Canonical payload and content hash

`state.canonical_payload` serializes payload mappings with sorted keys,
compact separators, UTF-8, and `allow_nan=False`. The SHA-256 over those bytes
is the content hash used for deduplication and stored in the post log.

The default dedupe key is derived from `(channel, content_hash)`. If an
explicit idempotency key is supplied, the key is derived from
`(channel, idempotency_key)` and the content hash is checked for conflicts.
Raw idempotency keys are not stored; only the derived key is persisted.

Deduplication is enabled only when a `SQLiteStateStore` is supplied and
`dedupe_ttl_seconds > 0`. Supplying an idempotency key while dedupe is
disabled raises a configuration error rather than quietly ignoring the key.

### Atomic dedupe claim before post

Claims live in the `dedupe_claims` table keyed by `(channel, dedupe_key)`.
The claim is committed in a `BEGIN IMMEDIATE` transaction before the HTTP
request:

- `claimed` and `posted` rows block another post until `expires_at`.
- Failed or expired rows can be reclaimed.
- Reusing an active idempotency key with different content returns
  `key_conflict` and does not post.

On successful delivery the claim becomes `posted` and its expiry is refreshed.
On delivery failure or local rate limiting it becomes `failed`, allowing a
later retry. If finalizing the claim fails after a successful HTTP post, the
client logs a redacted error and still returns the successful delivery result;
the stale claim expires normally rather than causing a false delivery failure.

### Rate limiting

The limiter is a per-channel sliding window over timestamps in
`rate_limit_events`. `acquire_rate_slot` deletes events at or before
`now - window`, counts remaining events, denies if the count reached
`max_posts`, and otherwise inserts the current timestamp in the same
`BEGIN IMMEDIATE` transaction. Denials return a computed `retry_after` until
the oldest event leaves the window.

The local limiter protects against bursts from this toolkit. It does not
replace Discord's own rate limits, which remain authoritative and are handled
by the `429` retry logic.

### Retry behavior

`RetryPolicy` controls:

- `max_attempts` (total attempts, including the first),
- per-request timeout,
- exponential backoff base and cap,
- jitter fraction in `[0, 1]`,
- maximum `Retry-After` wait the client will sleep for,
- retryable status codes (`429` is always handled specially).

For retryable failures, the nominal delay is
`min(max_delay, base_delay * 2^(attempt - 1))`, adjusted by a random factor
within `1 ± jitter` and clamped to `[0, max_delay]`. A `429` with a known wait
sleeps exactly that wait (no jitter). If the wait exceeds
`max_retry_after_seconds`, the client stops immediately and raises
`WebhookError` with `.retry_after` so the caller can schedule a later retry
instead of blocking.

Non-retryable responses finish immediately. No response body is included in
errors or logs.

### Logging and redaction

The webhook client logs only channel names, attempt counts, HTTP status codes,
wait durations, and error codes through the `discord_intel.webhooks` logger.
Log messages are passed through the configured `Redactor`.

`WebhookError` messages are static and never interpolate transport exception
text, response bodies, or URLs. Transport exceptions are converted into
`http_timeout` or `http_network` codes with fixed messages.

`ChannelRegistry.redactor()` registers every configured webhook URL so they
are redacted even when they are sent to a non-Discord-shaped proxy path.

### Post log

Every client call outcome is eligible for logging:

| Status | When | HTTP attempts |
|---|---|---:|
| `posted` | 2xx webhook response | 1..`max_attempts` |
| `failed` | Transport/HTTP failure, key conflict | 0..`max_attempts` |
| `duplicate` | Active dedupe claim skipped the post | 0 |
| `rate_limited` | Local rate limiter denied the post | 0 |

Post-log writes are best-effort after a delivery decision: a SQLite write
failure is logged in redacted form and does not change the HTTP result or
raise a second exception. The schema and privacy properties are documented in
`docs/DATA.md`.

### Read-only reporting

`reporting.generate_report` checks that the path exists without creating it,
opens SQLite with a `file:...?mode=ro` URI, sets `PRAGMA query_only = ON`, and
validates the `post_log` table and required columns before querying. It
aggregates counts by status, channel, and error code, plus a bounded list of
recent failures and local suppressions. Reports contain metadata only, never
message bodies or payloads.

## Embeds

`Embed.to_dict(truncate=True)` applies these limits:

- title: 256 characters,
- description: 4096 characters,
- fields: at most 25; name 256 and value 1024 characters each,
- footer text: 2048 characters,
- total text across title, description, field names/values, and footer: 6000
  characters.

Text truncation uses an ellipsis. To fit the 6000-character total, the
algorithm trims the last field value, drops fields that would be reduced below
eight characters, then trims description, title, and footer if still needed.
The result is deterministic and always within the limit or raises
`EmbedError`.

With `truncate=False`, the same limits raise `EmbedError` instead of modifying
content. More than 25 fields raises in both modes because silently dropping
fields would hide structural mistakes. Colors must be integers from
`0x000000` to `0xFFFFFF`; timestamps must include a timezone and are normalized
to UTC `Z` form.

## Read-only inventory

`InventoryClient` issues only HTTP `GET` requests with an `Authorization: Bot`
header and no redirects:

1. `/users/@me`
2. `/guilds/{guild_id}`
3. `/guilds/{guild_id}/channels`
4. `/guilds/{guild_id}/roles` (optional)
5. `/guilds/{guild_id}/webhooks` (optional)

The token and guild ID come from `InventorySettings.from_env`. The API base
URL is HTTPS-only and configurable for a trusted proxy or test transport.

The inventory is built from an allowlisted set of fields. Raw API objects are
not echoed. Channel references are synthetic (`channel-001`, ...), and all ID
fields use placeholders such as `[REDACTED_GUILD_ID]` or
`[REDACTED_CHANNEL_ID]`. Webhook URLs are replaced by
`[REDACTED_WEBHOOK_URL]`, and raw webhook tokens and the bot token are never
included. Channel and role names are retained for operability, limited in
length and passed through the final redactor along with every discovered
identifier and webhook URL.

HTTP 401, 403, 404, 429, 5xx, malformed JSON, timeout, and transport failures
map to stable `inventory_*` error codes. Response bodies and transport
exception text are never included. A permission failure (`403`) or `404` on
the optional roles or webhooks endpoints produces a `partial` health status
with the endpoint's error code in `notes`; core failures abort the snapshot.

## Authorization and confirmations

The optional-command pattern is split into three layers:

1. **Policy**: `AuthorizationPolicy` holds explicit snowflake allowlists for
   roles and users, plus an explicit command allowlist.
2. **Decision**: `Authorizer.authorize(actor, command)` returns an
   `AuthorizationDecision`. A missing policy, empty allowlists, empty command
   list, bot actor, missing/malformed actor, or unlisted command/role/user all
   deny.
3. **Confirmation**: `ConfirmationService` combines authorization with a
   single-use confirmation bound to the initiating actor, command, and action.
   `SQLiteAuthorizationStore` persists pending confirmations, token hashes,
   and the audit log.

Confirmation flow:

```text
request_confirmation(actor, command, action, summary)
  -> authorize
  -> generate random token + confirmation id
  -> store SHA-256(token), initiator, command, action, expiry
  -> audit "confirmation_requested"
  -> return token to caller

confirm(actor, token, command, action)
  -> authorize again
  -> look up by SHA-256(token)
  -> check initiator, command/action, expiry, and unused state
  -> atomic UPDATE ... WHERE used_at IS NULL AND expires_at > now
     + insert "confirmation_confirmed" audit row in one transaction
  -> return receipt

execute(actor, token, command, action, action_fn)
  -> confirm, then invoke caller-supplied callback
  -> audit "action_executed" or "action_failed" (exception class name only)
```

Rejected attempts (unknown token, wrong initiator, mismatch, expiry, replay,
revoked authorization) are audited with reason codes and never invoke the
callback. Tokens are never written to SQLite or logs. `execute` exists to make
the ordering safe; callers using `confirm` directly must run their action only
after receiving a `ConfirmationReceipt`.

### Optional inbound listener

No listener is included in 0.1. A future opt-in listener would translate
Discord interactions into `Actor` objects and call this service. It must add
its own transport-level verification, minimal intents, explicit command
registration, and tests. The authorization primitives here are the reusable
decision layer, not a transport or command registry.

## Persistence and concurrency

Three SQLite databases are used by default:

- `var/state.sqlite3`: dedupe claims and rate-limit events,
- `var/post_log.sqlite3`: delivery outcomes,
- `var/audit.sqlite3`: confirmations and audit events.

Each store creates parent directories when opened for writing, enables a
busy timeout, and uses WAL mode for file-backed databases. Mutating operations
use `BEGIN IMMEDIATE`, so concurrent threads or processes serialize claims,
rate slots, confirmation consumption, and audit writes. Each store wraps a
connection with an internal reentrant lock for thread safety within one
process; cross-process safety relies on SQLite locking.

SQLite error messages are replaced with stable `StorageError` or
`AuthorizationError` messages so database paths do not leak through
exceptions. Read-only reporting never creates a database file.

## Trust boundaries

```text
Operator / secret manager
  | environment variables (webhook URLs, bot token, allowlists)
  v
discord-intel process
  | HTTPS POST (webhook URLs)         -> Discord webhook endpoints
  | HTTPS GET (bot token, guild ID)   -> Discord API (inventory only)
  | local filesystem                  -> SQLite state/log/audit databases
```

- Environment variables are trusted configuration. Anyone who can modify them
  can redirect webhook traffic within the configured host allowlist.
- The local filesystem and SQLite files are trusted storage. Protect them with
  filesystem permissions and backups.
- Webhook endpoints and the Discord API are external systems. Responses are
  untrusted input: status codes are interpreted, bodies are not echoed, and
  inventory JSON is validated for type before fields are read.
- Caller-supplied `Actor`, `command`, `action`, tokens, and payloads are
  untrusted input. Authorization validates shapes, denies unknown values, and
  the client refuses non-JSON payloads.
- The optional command callback passed to `execute` is arbitrary caller code;
  the toolkit only guarantees it runs after authorization and consumption.

## Extension points

- **New delivery destinations** should implement the same channel registry,
  host allowlist, redaction, and fail-closed config pattern rather than adding
  hardcoded destinations.
- **A new storage backend** must preserve atomic claim-before-post and
  single-use confirmation semantics. The SQLite implementations are the
  reference behavior and are covered by concurrency tests.
- **Inbound commands** should be added as an explicit opt-in layer with
  transport verification, generated command registration, authorization
  checks before any work, and confirmation for privileged actions.
- **More inventory endpoints** must remain GET-only unless a separate,
  explicitly reviewed admin capability is designed; read-only is a core
  property of 0.1.
