# Setup

This guide walks through a self-hosted installation from an empty environment
to a validated configuration. All commands are examples; substitute your own
paths and values. Never paste real secrets into committed files, issues, or
documentation.

## 1. Prerequisites

- Python 3.11 or newer (3.11, 3.12, and 3.13 are exercised in CI).
- `git`, `python3 -m venv`, and pip.
- Outbound HTTPS access to Discord endpoints.
- A Discord account that can manage webhooks in the server you operate.
- Optional for inventory and optional-command authorization: permission to
  create a bot application and invite it to your server.

The toolkit does not require Docker, Redis, a message broker, or an external
database. SQLite is used through Python's standard library.

## 2. Install in a virtual environment

```sh
git clone https://github.com/Trilokx/discord-intel.git discord-intel
cd discord-intel
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
```

For a runtime-only install, use `python -m pip install .` instead. The single
runtime dependency is `httpx`.

Verify the CLI:

```sh
discord-intel --version
discord-intel --help
```

## 3. Create webhooks for the channels you need

Create a separate webhook for each destination. Treat every webhook URL as a
password: anyone with the URL can post to that channel.

1. In Discord, open **Server Settings** -> **Integrations** -> **Webhooks**,
   or the channel's **Edit Channel** -> **Integrations** -> **Webhooks**.
2. Choose **New Webhook**.
3. Select the target channel and give the webhook a clear name.
4. Copy the webhook URL into your local secret configuration, not into source
   code or shell history files that are committed or shared.
5. Repeat for each channel you want to use.

Recommended channel layout for a first deployment:

| Channel key | Suggested use | Minimum access |
|---|---|---|
| `status` | Short operational notices | Dedicated channel readable by the intended audience |
| `releases` | Release notes | Read-only for most members |
| `audit` | Optional sensitive audit notices | Restricted channel and membership |

These names are only examples. Any lowercase name matching
`[a-z0-9][a-z0-9_-]{0,63}` works.

If a webhook URL is ever pasted into a ticket, log, screenshot, or commit,
delete or regenerate the webhook in Discord and replace the value. Rotating
the credential is the fix; deleting a message is not.

## 4. Configure channel mapping

Create a local environment file:

```sh
cp .env.example .env
chmod 600 .env
```

The conventional mapping lists channel names and stores each webhook in
`DISCORD_INTEL_WEBHOOK_<NORMALIZED_NAME>`:

```sh
DISCORD_INTEL_CHANNELS=status,releases
# Set DISCORD_INTEL_WEBHOOK_STATUS and DISCORD_INTEL_WEBHOOK_RELEASES in your
# local .env file to the matching webhook URLs.
```

Put the real webhook URLs directly in your local `.env` file. Never copy a
filled-in `.env` into the repository. `.gitignore` excludes `.env`, `.env.*`
(except `.env.example`), `var/`, and local databases.

If you already have environment variables with different names, map channels
to those variable names with JSON:

```sh
DISCORD_INTEL_CHANNEL_MAP={"status":"EXISTING_STATUS_WEBHOOK","releases":"EXISTING_RELEASES_WEBHOOK"}
```

`DISCORD_INTEL_CHANNEL_MAP` values are environment variable names, not inline
URLs. Explicit mappings merge with `DISCORD_INTEL_CHANNELS`. Conflicting
definitions or duplicate names fail closed.

### URL and host restrictions

Outbound webhook URLs must:

- use `https`,
- contain no embedded username/password and no URL fragment,
- use the standard HTTPS port,
- include a path, and
- target a hostname in `DISCORD_INTEL_ALLOWED_WEBHOOK_HOSTS`.

The default allowlist contains Discord's standard webhook hostnames. If you
use an approved HTTPS relay, add only that hostname. Do not widen the list to
generic hosts. Redirects are never followed, so a redirect cannot move a
secret request to another host.

## 5. Load the environment and validate

For an interactive shell, this loads `.env` without printing its values:

```sh
set -a
. ./.env
set +a
discord-intel channels
```

Expected output lists one line per channel:

```text
status    DISCORD_INTEL_WEBHOOK_STATUS    ok
releases  DISCORD_INTEL_WEBHOOK_RELEASES  ok
```

The command prints environment variable names, never URLs. Missing values show
`missing`; malformed URLs or disallowed hosts show `invalid` with an error
code. Fix those before sending.

Preview a payload with no network or database access:

```sh
discord-intel send \
  --channel releases \
  --title "Release 2026.12" \
  --description "The documentation site is updated." \
  --color info \
  --dry-run
```

Only after validating channels and previewing the payload should you send a
real message:

```sh
discord-intel send \
  --channel releases \
  --title "Release 2026.12" \
  --description "The documentation site is updated." \
  --color info
```

## 6. Optional: create a least-privilege bot for read-only inventory

Inventory is optional and read-only. It uses the Discord Bot API over HTTPS
and does not open a Gateway connection.

1. Open the Discord Developer Portal and create a new application.
2. Under **Bot**, add a bot user if one does not exist, then reset and copy
   its token into your local `.env` as `DISCORD_INTEL_BOT_TOKEN`.
3. Leave all **Privileged Gateway Intents** disabled. This toolkit does not
   need Message Content, Server Members, or Presence intents, and no Gateway
   connection is opened.
4. Under **OAuth2** -> **URL Generator**, select the `bot` scope and the
   smallest permissions that fit:
   - **View Channels** so the bot can see the server's channel list;
   - **Manage Webhooks** so it can list webhooks in read-only inventory.
   Do not grant **Administrator**, **Manage Roles**, **Manage Channels**, or
   message-sending permissions unless another tool needs them. If the bot
   lacks Manage Webhooks, the inventory reports the webhooks section as
   `unavailable` and marks health as `partial` instead of failing the whole
   snapshot.
5. Invite the bot to your own server using the generated OAuth2 URL.
6. Enable Developer Mode in Discord's advanced settings if you need to copy
   IDs from the client. Copy your server ID into `DISCORD_INTEL_GUILD_ID`.
7. Leave `DISCORD_INTEL_API_BASE_URL` at its default unless you operate a
   trusted HTTPS proxy. The value must be an HTTPS base URL, and the admin
   timeout is controlled by `DISCORD_INTEL_ADMIN_TIMEOUT_SECONDS`.

Run the inventory:

```sh
discord-intel inventory
```

The output is redacted JSON on stdout. Review `health.status` (`ok` or
`partial`) and `health.notes`. Treat any redirect of that output as sensitive
operational material even though IDs and tokens are redacted, because it
contains channel and role names.

If inventory errors:

| Error code | Likely cause | Action |
|---|---|---|
| `inventory_config_invalid` | Missing/malformed token, guild ID, base URL, or timeout | Check the corresponding env variables; do not echo the token. |
| `inventory_unauthorized` | Token rejected | Reset the bot token in the Developer Portal and update `.env`. |
| `inventory_forbidden` | Bot lacks permission for the request | Review invite permissions; add only the missing read permission. |
| `inventory_not_found` | Wrong server ID or bot not in server | Re-check the server ID and invite the bot. |
| `inventory_rate_limited` | Discord asked to slow down | Wait for `retry_after` seconds before retrying. |
| `inventory_timeout` / `inventory_network` | Network or endpoint issue | Check host connectivity and proxy/DNS settings. |

## 7. Optional: configure authorization for optional commands

This repository does not register commands. If your own integration exposes
optional commands, configure explicit allowlists before using the
`authorization` module.

1. In Discord, create a dedicated role for people who may run the optional
   command(s), for example `notice-publishers`. Assign it only to intended
   people and keep the channel restricted.
2. Copy the role ID and any explicitly trusted user IDs.
3. Choose a short list of command names your integration implements. The
   example command name used in this repository is `announce`; the library
   attaches no behavior to that name.
4. Set the allowlists in `.env`:

```sh
DISCORD_INTEL_AUTH_ROLE_IDS=role-id-1,role-id-2
DISCORD_INTEL_AUTH_USER_IDS=user-id-1
DISCORD_INTEL_AUTH_COMMANDS=announce
DISCORD_INTEL_CONFIRMATION_TTL_SECONDS=120
DISCORD_INTEL_AUDIT_DB=var/audit.sqlite3
```

Replace the sample role and user labels with comma-separated numeric Discord
IDs from your own server.

Rules for safe configuration:

- Empty role and user allowlists deny every command.
- Empty command allowlist denies every command.
- Invalid IDs or command names raise `auth_config_invalid`; treat that as a
  deployment failure, not as an invitation to disable authorization.
- Do not include the default `@everyone` role ID in the role allowlist unless
  you truly intend every member to exercise the command.
- Do not let an integration choose the role list from message content or
  caller-supplied data. Build `Actor` from trusted platform metadata.
- Bot actors are denied.

Use `ConfirmationService.request_confirmation` to issue a short-lived token,
show the summary to the initiating actor, and call `confirm` or `execute` only
with a token presented by that same actor. See
`examples/authorization_pattern.py` and `docs/SECURITY.md`.

## 8. Environment reference

All variables use the `DISCORD_INTEL_` prefix. `.env.example` contains safe
placeholders and comments.

| Group | Variables | Default / behavior |
|---|---|---|
| Channels | `CHANNELS`, `CHANNEL_MAP`, `WEBHOOK_*`, `ALLOWED_WEBHOOK_HOSTS` | No default channel list; at least one channel must be configured for delivery. Host allowlist defaults to Discord hostnames. |
| Retry | `HTTP_TIMEOUT_SECONDS`, `MAX_ATTEMPTS`, `BACKOFF_BASE_SECONDS`, `BACKOFF_MAX_SECONDS`, `BACKOFF_JITTER`, `MAX_RETRY_AFTER_SECONDS`, `RETRY_STATUSES` | 10s timeout, 4 attempts, 0.5s base, 30s max, 0.25 jitter, 60s Retry-After cap. |
| Local limits | `RATE_LIMIT_MAX_POSTS`, `RATE_LIMIT_WINDOW_SECONDS`, `DEDUP_TTL_SECONDS` | 5 posts per 60s per channel; 3600s dedupe window. `DEDUP_TTL_SECONDS=0` disables dedupe. |
| Storage | `STATE_DB`, `POST_LOG_DB`, `AUDIT_DB`, `POST_LOG_RETENTION_DAYS` | `var/state.sqlite3`, `var/post_log.sqlite3`, `var/audit.sqlite3`, 30 days. |
| Inventory | `BOT_TOKEN`, `GUILD_ID`, `API_BASE_URL`, `ADMIN_TIMEOUT_SECONDS` | No token/guild default; base defaults to Discord API v10; 10s timeout. |
| Authorization | `AUTH_ROLE_IDS`, `AUTH_USER_IDS`, `AUTH_COMMANDS`, `CONFIRMATION_TTL_SECONDS` | Empty allowlists deny; 120s confirmation TTL. |
| Logging | `LOG_LEVEL` | Optional CLI stderr logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`). Library logging is configured by the embedding application. |

Invalid numeric values, empty channel lists, conflicting mappings, invalid
URLs, unsupported schemes, and disallowed hosts fail with explicit error
codes. Do not work around a validation error by loosening the allowlist
without understanding why it fired.

## 9. Local runtime layout and permissions

Run the tool as a dedicated operating-system user when used in production and
keep configuration and data readable only by that user:

```sh
install -d -m 700 /srv/discord-intel/var
chmod 600 /srv/discord-intel/.env
```

The default SQLite files live under `var/` relative to the working directory.
Set absolute paths in the environment file if the process working directory
is not the repository root. Backups of `var/` must receive the same protection
as the live database.

## 10. Scheduling (optional)

There is no bundled daemon. If you run a scheduled job, use your normal
supervisor (systemd timer, cron, container scheduler, or application code).
The runbook includes a generic systemd example using `/srv/discord-intel` and
`/etc/discord-intel.env`.

When running non-interactively, do not rely on `source .env` in a shell
profile. Pass the environment through your supervisor's protected environment
file or a secret manager.

## 11. Post-setup checklist

- [ ] `.env` has mode `600` and is not tracked by git.
- [ ] `discord-intel channels` reports `ok` for every channel you plan to use.
- [ ] `--dry-run` renders the expected embed.
- [ ] `discord-intel report` opens the post log read-only and shows expected
      outcomes after a test delivery.
- [ ] `discord-intel inventory` returns `health.status` `ok` or an understood
      `partial` reason.
- [ ] The bot has no Administrator permission and no privileged intents.
- [ ] Optional command allowlists contain only intended roles/users/commands,
      and audit retention is understood.
- [ ] `python scripts/secret_scan.py --root .` passes on your checkout.
- [ ] `pytest` passes in your local virtual environment.

Next: read `docs/RUNBOOK.md` for operations and `docs/SECURITY.md` for the
threat model.
