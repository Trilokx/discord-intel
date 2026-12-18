<p align="center">
  <img src="docs/assets/banner.png" alt="Discord Intel — outbound Discord webhook delivery and read-only server inspection" width="100%">
</p>

<h1 align="center">discord-intel</h1>

<p align="center"><strong>A self-hostable Python library and CLI for outbound Discord webhook delivery and read-only server inspection.</strong></p>

<p align="center">
  <a href="https://github.com/Trilokx/discord-intel/actions/workflows/ci.yml"><img src="https://github.com/Trilokx/discord-intel/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/Trilokx/discord-intel" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="Python 3.11+">
</p>

<p align="center">
  <a href="#demo">Demo</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="docs/">Docs</a> ·
  <a href="docs/ARCHITECTURE.md">Architecture</a> ·
  <a href="CONTRIBUTING.md">Contributing</a>
</p>

Posting operational notices to Discord usually means either running a full bot
gateway or scattering ad hoc webhook calls with no retries, rate limits, or
audit trail. `discord-intel` packages the reusable parts — validated HTTPS
delivery, `429` handling, persistent deduplication and rate limiting, a
queryable post log, redacted read-only inventory, and fail-closed authorization
primitives — as a small Python library and CLI. It is for developers and
operators who run their own Discord community and want safe, testable building
blocks without a daemon or hosted service.

## Why discord-intel

Ad hoc webhook scripts tend to fail silently on rate limits, repost the same
notice during retries, and leak webhook URLs or bot tokens into logs. A full
bot framework solves that by adding a gateway connection, command runtime, and
hosting requirements you may not need. `discord-intel` keeps delivery and
inspection separate from your scheduling and command layer: configure channels
through environment variables, call it from a job or your own code, and keep all
local state in SQLite.

| It does | It does not |
|---|---|
| Post messages and embeds through Discord webhooks over HTTPS | Run a Gateway connection or receive any inbound event |
| Retry with backoff and honour `429` / `Retry-After` | Expose an HTTP interactions endpoint |
| Rate-limit per channel and deduplicate, persisted in SQLite | Register or handle slash commands |
| Record every outcome in an append-only post log and report on it | Ship a bot, daemon, scheduler, or hosted service |
| Take a read-only, redacted inventory of one server (HTTP `GET` only) | Modify your server, roles, channels, or members |
| Provide a fail-closed allowlist and confirmation pattern for commands *you* build | Ship any built-in privileged or destructive commands |

## Features

- **Guarded webhook client** — resolves channel keys to HTTPS webhook URLs,
  enforces a host allowlist, refuses redirects, retries with exponential
  backoff and jitter, and honours `429` / `Retry-After`.
- **Persistent local controls** — SQLite-backed per-channel sliding-window rate
  limiting and atomic claim-before-post content-hash deduplication, with
  optional explicit idempotency keys.
- **Embed helpers** — a neutral palette, fields, footer, timezone-aware
  timestamps, and deterministic truncation within Discord's embed size limits.
- **Post log and reporting** — an append-only SQLite delivery log with
  retention pruning and read-only aggregate reports in text or JSON.
- **Read-only server inventory** — a `GET`-only Bot API snapshot for one
  configured server, with partial-health handling and redaction of tokens,
  webhook URLs, and guild/channel IDs.
- **Fail-closed authorization primitives** — role/user and command allowlists,
  initiator-bound single-use confirmations, hashed token storage, expiry and
  mismatch checks, and an audit log for optional commands you build yourself.
- **No daemon or hosted service** — one runtime dependency (`httpx`), SQLite
  from the standard library, and no network contact during import, tests, or
  `--dry-run`.
- **Runnable examples** — an offline mock delivery demo, synthetic
  authorization walkthrough, post-log report, inventory snapshot, and embed
  preview.

## Demo

<p align="center">
  <img src="docs/assets/workflow.png" alt="Illustrative workflow from code through webhook delivery, rate limiting, post log, and reporting (fictional data)" width="900">
</p>

Illustrative workflow diagram with fictional demo data — not a screenshot of
the application. It shows the delivery path from your code through webhook
delivery, persistent rate limiting and deduplication, the append-only post log,
and read-only reporting or inventory.

<p align="center">
  <img src="docs/assets/demo.gif" alt="Animated illustrative workflow diagram stepping through the fictional delivery and reporting stages" width="800">
</p>

Stepped animation of the fictional workflow above; it is a diagram animation,
not a recorded terminal session. *Demo data is fictional.*

For a real, offline walkthrough you can run in under a minute, the repository
ships `examples/mock_delivery_demo.py`. It starts a fake webhook server on
`127.0.0.1`, uses temporary SQLite databases, and shows a `429` retry followed
by deduplication without contacting Discord. The exact output is shown in
[Quick start](#quick-start).

## Quick start

**Prerequisites:** Python 3.11 or newer (3.11, 3.12 and 3.13 are tested in CI),
`git`, and `pip`. The offline demo needs no Discord account, webhook, bot token,
or `.env` file. To post to Discord you need a webhook URL for each channel; for
read-only inventory you also need a bot token and a server ID.

```sh
git clone https://github.com/Trilokx/discord-intel.git
cd discord-intel
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -e ".[dev]"
python examples/mock_delivery_demo.py
```

Expected output (a `webhook_retry` log line also goes to stderr):

```text
Mock delivery demo (localhost only, no Discord contact)
1. First event: posted after 2 attempts
   Server said 429 Retry-After=0.2; client waited [0.2]
2. Identical event: duplicate_skipped (0 HTTP attempts)
3. Fake server received 2 requests (1x 429, 1x 204)
4. Post log by status: {"duplicate": 1, "posted": 1}
```

The fake server answers the first POST with `429` and `Retry-After`, then `204`.
The client waits for the advertised time, retries, and logs one successful
delivery. A second, identical event is suppressed by the dedupe claim and never
reaches the server; it is recorded as `duplicate` in the post log. The
configured webhook URL is a synthetic HTTPS URL on a reserved `.invalid` host,
and a test transport redirects it to the local server so the normal URL
validation stays enabled.

Use `--retry-after SECONDS` to change the wait and `--format json` for
machine-readable output. The behaviour is covered deterministically in
`tests/test_mock_delivery_demo.py` (the sleep function is injected, so tests do
not really wait).

Time to first result: about 1–2 minutes, mostly dependency installation.

## How it works

```mermaid
flowchart LR
  A[Channel config in env] --> B[ChannelRegistry]
  B --> C[WebhookClient]
  C --> D{Active dedupe claim?}
  D -- yes --> E[Duplicate skipped]
  D -- no --> F[Rate-limit slot]
  F -->|exhausted| G[Rate limited]
  F -->|allowed| H[HTTPS POST with retry and 429 handling]
  H --> I[PostLog SQLite]
  I --> J[Read-only report or prune]
  K[InventorySettings] --> L[InventoryClient GET only]
  L --> M[Redacted JSON snapshot]
```

`ChannelRegistry` resolves configured channel keys to env-backed HTTPS routes.
`WebhookClient` validates payloads, checks dedupe and rate-limit state in
`SQLiteStateStore` before any HTTP request, retries safe failures, and writes
metadata-only outcomes to `PostLog`. `reporting.py` opens the log read-only for
text or JSON summaries, while `InventoryClient` collects a `GET`-only snapshot
and scrubs tokens, URLs, and IDs through `Redactor`. Authorization and
confirmations are a separate decision layer for optional commands you build.
See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for module details and data
flow.

## Configuration

All configuration is environment-driven. Copy `.env.example` to `.env`, restrict
its permissions, and replace the safe placeholders with your own values:

```sh
cp .env.example .env
chmod 600 .env
set -a; . ./.env; set +a
```

| Variable | Required | Default | Description |
|---|---|---|---|
| `DISCORD_INTEL_CHANNELS` | yes for posting | — | Comma-separated channel keys; each maps to `DISCORD_INTEL_WEBHOOK_<NORMALIZED_NAME>`. |
| `DISCORD_INTEL_WEBHOOK_<CHANNEL>` | yes per channel | — | HTTPS webhook URL for a conventional channel key, for example `DISCORD_INTEL_WEBHOOK_RELEASES`. |
| `DISCORD_INTEL_CHANNEL_MAP` | no | — | JSON object mapping channel keys to existing environment variable names. Merged with `CHANNELS`; conflicts fail closed. |
| `DISCORD_INTEL_ALLOWED_WEBHOOK_HOSTS` | no | `discord.com,discordapp.com,ptb.discord.com,canary.discord.com` | Allowed webhook hostnames. HTTPS on the standard port is mandatory; redirects are never followed. |
| `DISCORD_INTEL_HTTP_TIMEOUT_SECONDS` | no | `10` | Per-request HTTP timeout in seconds. |
| `DISCORD_INTEL_MAX_ATTEMPTS` | no | `4` | Total delivery attempts, including the first. |
| `DISCORD_INTEL_BACKOFF_BASE_SECONDS` | no | `0.5` | Base delay for exponential backoff. |
| `DISCORD_INTEL_BACKOFF_MAX_SECONDS` | no | `30` | Maximum backoff delay in seconds. |
| `DISCORD_INTEL_BACKOFF_JITTER` | no | `0.25` | Jitter fraction applied to backoff delays. |
| `DISCORD_INTEL_MAX_RETRY_AFTER_SECONDS` | no | `60` | Maximum `Retry-After` wait to sleep; longer waits fail early with `retry_after`. |
| `DISCORD_INTEL_RETRY_STATUSES` | no | `429,500,502,503,504` | Retryable HTTP statuses; `429` is always handled specially. |
| `DISCORD_INTEL_RATE_LIMIT_MAX_POSTS` | no | `5` | Local per-channel sliding-window post limit. |
| `DISCORD_INTEL_RATE_LIMIT_WINDOW_SECONDS` | no | `60` | Sliding-window duration in seconds. |
| `DISCORD_INTEL_DEDUP_TTL_SECONDS` | no | `3600` | Content-hash dedupe window in seconds; `0` disables dedupe. |
| `DISCORD_INTEL_STATE_DB` | no | `var/state.sqlite3` | SQLite path for dedupe claims and rate-limit events. |
| `DISCORD_INTEL_POST_LOG_DB` | no | `var/post_log.sqlite3` | SQLite path for the append-only post log. |
| `DISCORD_INTEL_POST_LOG_RETENTION_DAYS` | no | `30` | Default retention window used by `discord-intel prune`. |
| `DISCORD_INTEL_BOT_TOKEN` | yes for inventory | — | Bot token for read-only inventory. Never logged or printed. |
| `DISCORD_INTEL_GUILD_ID` | yes for inventory | — | Server ID to inspect. Never printed raw. |
| `DISCORD_INTEL_API_BASE_URL` | no | `https://discord.com/api/v10` | HTTPS-only API base URL; change only for a trusted proxy or test transport. |
| `DISCORD_INTEL_ADMIN_TIMEOUT_SECONDS` | no | `10` | Timeout for inventory API requests in seconds. |
| `DISCORD_INTEL_AUTH_ROLE_IDS` | no | empty (denies) | Comma-separated role IDs allowed to run optional commands. |
| `DISCORD_INTEL_AUTH_USER_IDS` | no | empty | Comma-separated user IDs allowed to run optional commands. |
| `DISCORD_INTEL_AUTH_COMMANDS` | no | empty (denies) | Comma-separated optional command names that may be authorized. |
| `DISCORD_INTEL_AUDIT_DB` | no | `var/audit.sqlite3` | SQLite path for confirmations and audit events. |
| `DISCORD_INTEL_CONFIRMATION_TTL_SECONDS` | no | `120` | Lifetime of a single-use confirmation token in seconds. |
| `DISCORD_INTEL_LOG_LEVEL` | no | `WARNING` | CLI log level on stderr (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`). |

Channel names are never hardcoded. A conventional key such as `releases` uses
`DISCORD_INTEL_WEBHOOK_RELEASES`; use `DISCORD_INTEL_CHANNEL_MAP` when you want
to reuse an existing variable name.

Invalid configuration fails closed with an explicit error code. Webhook URLs
must use HTTPS, must not contain credentials or fragments, must use the standard
HTTPS port, must include a path, and must target an allowed host. Full setup
steps are in [docs/SETUP.md](docs/SETUP.md).

## Usage

### CLI

Check channel configuration without printing any URL:

```sh
discord-intel channels
```

Preview an embed without touching the network or databases:

```sh
discord-intel send \
  --channel releases \
  --title "Release 2026.12" \
  --description "The documentation site is updated." \
  --field "Status=Ready" \
  --color success \
  --dry-run
```

Send it when your webhook environment variables are configured:

```sh
discord-intel send \
  --channel releases \
  --title "Release 2026.12" \
  --description "The documentation site is updated." \
  --field "Status=Ready" \
  --color success
```

Inspect the post log read-only, and prune old rows from a scheduler:

```sh
discord-intel report --db var/post_log.sqlite3 --format text
discord-intel report --db var/post_log.sqlite3 --format json
discord-intel prune --db var/post_log.sqlite3 --days 30
```

Run a read-only, redacted server inventory (requires `DISCORD_INTEL_BOT_TOKEN`
and `DISCORD_INTEL_GUILD_ID`):

```sh
discord-intel inventory
```

The inventory output is JSON printed to stdout. It never prints the bot token,
raw webhook URLs, or raw guild/channel IDs. It issues only HTTP `GET` requests
and does not connect to the Discord Gateway.

### Library usage

```python
from discord_intel import (
    DeliverySettings,
    Embed,
    EmbedColor,
    EmbedField,
    PostLog,
    SQLiteStateStore,
    WebhookClient,
)

settings = DeliverySettings.from_env()
embed = Embed(
    title="Release 2026.12",
    description="The documentation site is updated.",
    color=EmbedColor.SUCCESS,
    fields=[EmbedField(name="Status", value="Ready", inline=True)],
    footer="Operations notice",
)

with (
    SQLiteStateStore(settings.state_db_path) as state_store,
    PostLog(settings.post_log_db_path) as post_log,
    WebhookClient(
        settings.channels,
        retry_policy=settings.retry,
        rate_limit_policy=settings.rate_limit,
        state_store=state_store,
        post_log=post_log,
        dedupe_ttl_seconds=settings.dedupe_ttl_seconds,
    ) as client,
):
    result = client.send("releases", embeds=[embed], idempotency_key="release-2026-12")

print(result.outcome.value, result.attempts, result.post_log_id)
```

Delivery failures raise `WebhookError` subclasses with a stable `.code`,
optional `.http_status`, `.attempts`, and `.retry_after`. Duplicate posts that
are already covered by an active dedupe claim return
`DeliveryOutcome.DUPLICATE_SKIPPED` without making an HTTP request.

### Authorization pattern

`AuthorizationPolicy`, `Authorizer`, `ConfirmationService`, and
`SQLiteAuthorizationStore` provide a small pattern for optional commands. They
do not register or execute any Discord commands by themselves.

```python
from discord_intel import (
    Actor,
    AuthorizationPolicy,
    Authorizer,
    ConfirmationService,
    SQLiteAuthorizationStore,
)

policy = AuthorizationPolicy.from_env()
store = SQLiteAuthorizationStore("var/audit.sqlite3")
service = ConfirmationService(Authorizer(policy), store, ttl_seconds=120)

challenge = service.request_confirmation(
    actor,
    command="announce",
    action="publish",
    summary="Publish the release notice",
)
receipt = service.confirm(
    actor,
    challenge.token,
    command="announce",
    action="publish",
)
```

Both allowlists and command lists are fail-closed: missing, empty, or malformed
configuration denies access. A confirmation token is bound to the initiating
actor, command, and action; it is single-use, expires, and is stored only as a
SHA-256 hash. See `examples/authorization_pattern.py` for a complete synthetic
walkthrough and `examples/README.md` for the other runnable examples.

## Testing & quality

Run the same checks from the repository root:

```sh
python -m compileall -q src tests examples scripts
ruff check .
pytest
python scripts/secret_scan.py --root .
python -m build
```

CI runs Python compilation, Ruff lint, pytest on Python 3.11, 3.12 and 3.13, a
tree secret scan, and an sdist/wheel build on every push and pull request.
Tests use synthetic values and injected transports; no test contacts Discord or
requires real credentials.

## Security & privacy

- Treat webhook URLs and bot tokens as passwords. Store them only in local
  environment files or a secret manager, restrict file permissions, and never
  commit `.env`.
- The repository contains no real credentials, server identifiers, or
  production data. Tests, examples and visuals use synthetic or fictional
  values.
- Logs, exception messages, error responses, and inventory output are designed
  not to include webhook URLs, tokens, or known IDs. See
  [docs/SECURITY.md](docs/SECURITY.md) for the exact scope and limitations.
- Local SQLite databases store delivery metadata, content hashes, and possibly
  actor IDs in the audit database; they do not store message bodies, payloads,
  tokens, or webhook URLs. They are not encrypted at rest, so do not expose
  them or their backups publicly. See [docs/DATA.md](docs/DATA.md).
- If a credential is exposed in a terminal, log, screenshot, commit, or issue,
  rotate it promptly. The rotation checklist is in
  [docs/RUNBOOK.md](docs/RUNBOOK.md).
- Report vulnerabilities privately through the repository's Security tab, not
  in a public issue. See [SECURITY.md](SECURITY.md).

## Limitations

- **No inbound listener.** There is no Gateway connection, HTTP interactions
  endpoint, slash-command registration, or built-in command suite; the
  authorization module is a decision layer for your own integration.
- **Local state is single-host.** SQLite is not encrypted at rest and must not
  be shared over a network filesystem across hosts. Protect `var/` and backups
  like credentials.
- **Local controls are not Discord's limits.** Rate limiting and deduplication
  apply only to calls that go through `WebhookClient`; Discord's own rate
  limits remain authoritative.
- **No built-in scheduler or daemon.** Posting jobs, post-log pruning, state
  cleanup, and audit retention must be scheduled with your own supervisor or
  process runner.
- **Redaction has boundaries.** Redaction covers known values and token/URL
  patterns in the toolkit's own output; it cannot protect payload content that
  your application logs separately or unknown future token formats.
- **Inventory depends on bot permissions.** Missing optional permissions such
  as Manage Webhooks produce a `partial` health snapshot instead of a complete
  one.

## Roadmap

No dated roadmap or release commitments are published. Candidate directions
such as an optional inbound listener, an audit viewer and maintenance CLI, and
logging and packaging improvements are described in
[docs/ROADMAP.md](docs/ROADMAP.md); they are ideas for future work, not
commitments.

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for setup,
checks, test-data rules, code style, and the pull-request process.

## License & credits

`discord-intel` is released under the [MIT License](LICENSE).

Third-party components and assets are listed in [NOTICE.md](NOTICE.md) and
[docs/assets/README.md](docs/assets/README.md). Documentation visuals are
illustrative designs with fictional demo data; see the asset attribution log
for font, icon and trademark details.

All product names, logos and brands are property of their respective owners.
Use of these names, logos and brands does not imply endorsement.
