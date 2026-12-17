# discord-intel

A small, generic, self-hostable toolkit for sending Discord webhook messages
and inspecting your own server in read-only mode. It is designed for people
who want reusable delivery primitives they can configure for their own
channels, roles, and webhooks without inheriting anyone else's private
automation, data, or server layout.

Version `0.1.0` is an intentionally narrow library and CLI. It is not a bot
framework, not an inbound event listener, and not a hosted service.

## What is included

- **Webhook client**: configurable channel-to-environment mapping, JSON
  delivery over HTTPS, timeouts, exponential backoff with jitter, `429` and
  `Retry-After` handling, stable error codes, and secret redaction.
- **Embed primitives**: neutral color palette, title, description, fields,
  footer, timezone-aware timestamp, deterministic truncation, and Discord's
  embed size limits.
- **Persistent local state**: SQLite-backed per-channel sliding-window rate
  limiting and atomic claim-before-post content-hash deduplication, with
  optional explicit idempotency keys.
- **Post log and reporting**: append-only SQLite delivery outcomes, retention
  pruning, and a read-only aggregate report in text or JSON.
- **Read-only inventory**: a Bot API health snapshot for one configured
  server, with tokens, webhook URLs, and guild/channel IDs redacted from the
  output.
- **Authorization primitives**: fail-closed role/user and command allowlists,
  initiator-bound single-use confirmations, hashed token storage, expiry,
  mismatch checks, and an audit log for optional commands you build yourself.
- **Examples and documentation**: runnable synthetic examples and operator
  guides for setup, security, data handling, and recovery.

## What is deliberately not included

- No inbound Discord Gateway listener, HTTP interactions endpoint, or
  slash-command registration. `docs/ROADMAP.md` describes how an optional
  listener could be added later using the authorization primitives.
- No built-in privileged commands or destructive actions. `authorization.py`
  is a pattern for your own optional commands, not a command suite.
- No message ingestion, archive, analytics, or user tracking.
- No email, chat, or social-network integrations beyond outbound Discord
  webhooks and read-only Discord REST inventory.
- No domain-specific workflows, private operations, proprietary datasets, or
  personal configuration. The repository is domain-neutral by design.

## Requirements

- Python 3.11 or newer.
- A Discord webhook for each channel you want to post to.
- Optionally, a Discord bot token and a server ID for read-only inventory.
- No Docker, external database, broker, or message queue is required.

## Quickstart

```sh
git clone <repository-url> discord-intel
cd discord-intel

python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"

cp .env.example .env
chmod 600 .env
# Edit .env and replace the placeholder channel URLs, bot token, and guild ID.
set -a; . ./.env; set +a
```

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

Inspect the post log read-only:

```sh
discord-intel report --db var/post_log.sqlite3 --format text
discord-intel report --db var/post_log.sqlite3 --format json
```

Prune old post-log rows (for scheduled maintenance):

```sh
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

## Library usage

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

## Authorization pattern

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
walkthrough.

## Architecture at a glance

```text
Environment / .env
        |
        v
ChannelRegistry  --->  WebhookClient  --->  HTTPS webhook endpoint
  channel -> env var       |  |
                           |  +---> RetryPolicy / 429 Retry-After
                           |
                           +---> SQLiteStateStore (dedupe claim, rate slot)
                           |
                           +---> PostLog (SQLite, retention)
                           |
                           +---> Redactor (logs, errors, exceptions)

PostLog SQLite  --->  reporting.py (read-only queries)  --->  CLI report

InventorySettings  --->  InventoryClient (GET only)  --->  redacted snapshot

AuthorizationPolicy / Authorizer  --->  ConfirmationService  --->  store
                                              (confirmations, audit_log)
```

No component contacts Discord during import, tests, or `--dry-run`. Outbound
traffic happens only when you call the client or run a posting/inventory
command with real configuration.

See `docs/ARCHITECTURE.md` for module details and data flow.

## Configuration summary

All configuration is environment-driven. `.env.example` documents every
variable with safe placeholders. The most important groups are:

| Variable | Purpose |
|---|---|
| `DISCORD_INTEL_CHANNELS` | Comma-separated generic channel names. |
| `DISCORD_INTEL_WEBHOOK_<CHANNEL>` | Webhook URL for a conventional channel name. |
| `DISCORD_INTEL_CHANNEL_MAP` | Optional JSON map from channel to custom env var name. |
| `DISCORD_INTEL_ALLOWED_WEBHOOK_HOSTS` | Host allowlist for outbound webhook URLs. |
| `DISCORD_INTEL_RATE_LIMIT_MAX_POSTS` / `_WINDOW_SECONDS` | Local per-channel sliding window. |
| `DISCORD_INTEL_DEDUP_TTL_SECONDS` | Content-hash dedupe window (`0` disables). |
| `DISCORD_INTEL_STATE_DB` / `DISCORD_INTEL_POST_LOG_DB` | Local SQLite paths. |
| `DISCORD_INTEL_BOT_TOKEN` / `DISCORD_INTEL_GUILD_ID` | Read-only inventory credentials. |
| `DISCORD_INTEL_AUTH_ROLE_IDS` / `DISCORD_INTEL_AUTH_USER_IDS` | Optional-command allowlists. |
| `DISCORD_INTEL_AUTH_COMMANDS` | Explicit optional-command allowlist. |

Channel names are never hardcoded. A conventional name such as `releases` uses
`DISCORD_INTEL_WEBHOOK_RELEASES`; use `DISCORD_INTEL_CHANNEL_MAP` when you want
to reuse an existing variable name.

Invalid configuration fails closed with an explicit error code. Webhook URLs
must use HTTPS, must not contain credentials or fragments, and must target an
allowed host. Redirects are never followed.

Full setup steps are in `docs/SETUP.md`.

## Security notes

- Treat webhook URLs and bot tokens as passwords. Store them only in local
  environment files or a secret manager, restrict file permissions, and never
  commit `.env`.
- The project does not ship real credentials, real server identifiers, or
  production data. Tests use synthetic, runtime-constructed values.
- Logs, exception messages, error responses, and inventory output are designed
  not to include webhook URLs, tokens, or known IDs. See `docs/SECURITY.md`
  for the exact scope and limitations.
- Do not expose SQLite files or backups publicly: they contain delivery
  metadata, content hashes, and possibly actor IDs in the audit database.
- If a credential is exposed in a terminal, log, screenshot, commit, or issue,
  rotate it promptly. The rotation checklist is in `docs/RUNBOOK.md`.
- Report vulnerabilities privately through the repository's Security tab, not
  in a public issue. See `SECURITY.md`.

## Self-hosting and takeover

`discord-intel` is a plain Python package with one runtime dependency
(`httpx`) and SQLite from the standard library. It can run on any host or
container image with Python 3.11+ and outbound HTTPS access to Discord.

To adopt it:

1. Clone or fork the repository and review `LICENSE` and `NOTICE.md`.
2. Follow `docs/SETUP.md` to create your own webhooks, minimal bot permissions,
   channels, roles, and environment configuration.
3. Keep `var/` and `.env` outside version control; back up only what you need.
4. Run the checks in `CONTRIBUTING.md` before changes.
5. Use your own scheduling or process supervision for jobs that call the CLI
   or library. There is no bundled daemon.

## Documentation

- [`docs/SETUP.md`](docs/SETUP.md): step-by-step Discord and environment setup.
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): modules, data flow, trust boundaries.
- [`docs/RUNBOOK.md`](docs/RUNBOOK.md): operation, health checks, key rotation, troubleshooting.
- [`docs/SECURITY.md`](docs/SECURITY.md): threat model, fail-closed authorization, redaction.
- [`docs/DATA.md`](docs/DATA.md): stored fields, retention, privacy, deletion.
- [`docs/ROADMAP.md`](docs/ROADMAP.md): optional inbound listener and future work.
- [`docs/ADR/001-scope.md`](docs/ADR/001-scope.md): why the toolkit is generic and isolated.
- [`SECURITY.md`](SECURITY.md), [`CONTRIBUTING.md`](CONTRIBUTING.md),
  [`CHANGELOG.md`](CHANGELOG.md), [`NOTICE.md`](NOTICE.md).

## License

MIT. See `LICENSE`. Third-party dependency roles and licenses are listed in
`NOTICE.md`.
