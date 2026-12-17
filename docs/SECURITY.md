# Security

This document describes the threat model, controls, redaction scope, and
limitations of `discord-intel` 0.1. See `SECURITY.md` for how to report a
vulnerability privately.

## Assets and trust boundaries

Assets this toolkit handles:

1. **Webhook URLs**: bearer credentials that can post into a Discord channel.
2. **Bot token**: a bearer credential for the bot's Discord API permissions.
3. **Optional-command allowlists and confirmation tokens**: authorization
   decisions and single-use approvals.
4. **Local databases**: delivery metadata, content hashes, confirmation
   records, audit events, and possibly actor IDs.
5. **Integrity of optional actions**: the guarantee that a privileged action
   runs only after explicit authorization and confirmation.

Trusted:

- The host, operating-system user, Python runtime, installed dependencies, and
  local filesystem permissions.
- Environment variables or a secret manager that injects configuration.
- Caller code that supplies truthful `Actor` objects from the platform's
  authenticated interaction context.

Untrusted or external:

- Discord API and webhook responses (status codes, headers, JSON bodies).
- User-supplied arguments, payload content, commands, action names, tokens,
  and summaries.
- Logs, dashboards, issue trackers, backups, and shared file systems unless
  the operator restricts them.

Out of scope for 0.1:

- A compromised host or malicious process running as the same user (it can
  read `.env`, memory, and SQLite files).
- Discord's own service security or account compromise.
- Security of a future inbound listener, which is not implemented.
- Protecting secrets from libraries or frameworks the embedding application
  configures outside this toolkit.

## Threat model and controls

| Threat | Control | Residual risk |
|---|---|---|
| Webhook URL leaks via logs or exceptions | URLs are never interpolated into client logs or built-in error messages; `Redactor` replaces known URLs and Discord-shaped webhook URLs; webhook routes exclude URL from `repr`/`str`. | A caller can print the URL itself, enable HTTP debug logging, or pass payload content containing a URL; do not do so. |
| Bot token leaks via inventory output or errors | Inventory never outputs the token; token is registered with the redactor; HTTP errors use fixed messages and do not echo transport exception text or bodies. | A compromised host can read the token from the environment. |
| Webhook request redirected to attacker host | URL validation requires HTTPS and allowed host; client sets `follow_redirects=False` on every request. | An allowed host or its DNS/TLS could be compromised; keep the allowlist narrow. |
| Guild/channel IDs leaked from inventory | Inventory builds from allowlisted fields, replaces IDs with placeholders, uses synthetic channel refs, and runs a final recursive redaction pass with discovered IDs and URLs. | Channel and role names are retained for operability and may themselves be sensitive; treat redirected inventory output as sensitive. |
| Guild/channel IDs leaked from logs | Client logs contain channel keys configured by the operator, not snowflake IDs; inventory does not log raw responses. | Do not include raw API dumps in your own logs. |
| Unauthorized optional command | Fail-closed allowlists for roles/users and commands; bot actors denied; command checks happen before issuing or consuming confirmations. | Policy mistakes (for example allowing a broad role) remain the operator's responsibility. |
| Confirmation stolen or replayed | Token bound to initiator, command, and action; high-entropy random token; only SHA-256 hash stored; single-use atomic update; expiry; wrong-initiator, mismatch, expired, and replay attempts audit-logged and rejected. | A token presented to the wrong actor is still visible to that actor; the integration must show confirmations privately to the initiator. A compromised host can read a live token from memory. |
| Race causes double execution | Claim-before-post and confirmation consumption use SQLite `BEGIN IMMEDIATE` transactions; single-use update checks `used_at IS NULL`, expiry, initiator, command, and action. | SQLite is single-host; do not place its database on a network filesystem. |
| Duplicate or burst delivery | Persistent content-hash/idempotency claims and per-channel sliding-window rate limit before HTTP; `429` waits respected. | Local limits do not override Discord's limits; a caller that bypasses the client bypasses these controls. |
| Path traversal / arbitrary file write | Database paths come from trusted operator env config only; reporting uses read-only URI mode and does not create files. | An operator who can set env paths can point them at writable locations by design. |
| Destructive or hidden action | No commands or side effects are built in; `execute` only calls a caller-supplied callback after confirmed consumption. | Caller callbacks can still be dangerous if written poorly; review them and use confirmation for privileged work. |
| Supply-chain compromise | One runtime dependency (`httpx`), pinned version range, dev tools separated, private CI secret scan. | Dependencies are not vendored or hash-locked in 0.1; review lock/update policy for your deployment. |
| Secrets committed to git | `.gitignore` excludes `.env`/data; CI secret scanner checks Discord webhook patterns, bot token patterns, auth headers, and snowflake-like IDs; fresh history contains no legacy secrets. | Pattern scans can miss novel formats or encoded secrets; code review and operator discipline remain necessary. |

## Fail-closed authorization

The authorization pattern is intentionally small. It is a decision layer, not
a command framework.

### Policy checks

`Authorizer.authorize(actor, command)` denies when any of these is true:

- no policy is configured;
- role and user allowlists are both empty;
- command allowlist is empty;
- command is malformed or not in the command allowlist;
- actor is missing, is a bot, has a missing/malformed ID, or matches neither
  allowlist.

`AuthorizationPolicy.from_env` rejects malformed IDs and command names with
`auth_config_invalid` rather than dropping bad entries silently.
`AuthorizationPolicy(...)` validates direct construction the same way.

Integration guidance:

- Build `Actor` from trusted platform metadata, never from command text.
- Grant optional commands through a dedicated role or an explicit user
  allowlist. Do not add `@everyone` unless every member is truly permitted.
- Keep `allowed_commands` explicit; adding a command to your integration does
  not authorize it until it is listed.
- Restart long-lived processes after changing policy environment variables.

### Initiator-bound confirmation

`ConfirmationService` issues a random token from `secrets.token_urlsafe(32)`
and keeps only its SHA-256 hash in SQLite. The raw token is returned to the
caller once and is never stored or logged.

At confirmation time:

1. Authorization is checked again against the current authorizer.
2. The token hash is looked up.
3. The initiating actor ID, command, and action must match the stored record.
4. The record must be unused and unexpired.
5. An atomic SQLite transaction marks it used and writes the
   `confirmation_confirmed` audit event.

Any failure before consumption does not execute a callback. `execute` calls
`confirm` first and invokes the caller's `action_fn` only after receiving a
receipt. `action_fn` failure is audited as `action_failed` with only the
exception class name; the exception is re-raised to the caller.

The confirmation token is a bearer secret while valid. The integration must
deliver it only to the initiating actor and must treat confirmation messages
as ephemeral. The TTL should be short; the default is 120 seconds and is
configurable. Do not log challenge objects without using their redacted
`repr`/`str`.

Audit events include:

- `authorization_denied`,
- `confirmation_requested`,
- `confirmation_confirmed`,
- `confirmation_rejected` (unknown token, wrong initiator, mismatch, expired,
  used, or invalid action),
- `action_executed`,
- `action_failed`.

Reason codes are stable strings, and no audit field stores the raw token or
the action payload.

## Secret handling and rotation

- Put webhook URLs and bot tokens only in a protected environment file or a
  secret manager. Do not bake them into images, unit files, source, tests,
  examples, docs, or shell scripts in the repository.
- Set `.env` mode `600`, run as a dedicated user, and restrict `var/`.
- Never echo a secret while validating configuration. Use
  `discord-intel channels` (names and redacted status) and
  `discord-intel inventory` (redacted JSON).
- Use separate webhooks per channel and a bot with only the permissions
  needed for read-only inventory. Avoid Administrator and privileged Gateway
  intents.
- Rotate webhooks and bot tokens on compromise, on personnel changes, and on a
  schedule required by your policy. The detailed steps are in
  `docs/RUNBOOK.md`.
- If a secret reaches version control, treat it as compromised immediately:
  revoke/rotate first. Removing it from a later commit or rewriting history
  does not invalidate copies already fetched.

## Redaction: coverage and limits

`Redactor` combines two mechanisms:

1. **Explicit values** registered by configuration or inventory discovery:
   webhook URLs, tokens, guild IDs, channel IDs, and other IDs. Literal
   replacements are applied longest first so a full URL is replaced before
   any contained token.
2. **Patterns** for Discord and generic webhook URLs, `Bot` and `Bearer`
   authorization headers, Discord three-part tokens, and other known
   webhook/token shapes.

`WebhookClient` builds its redactor from the registry's configured webhook
URLs and an optional supplied redactor. All webhook logs and error messages
pass through it. `InventoryClient` extends the redactor with the bot token,
configured guild ID, discovered role/user/application IDs, channel IDs,
webhook IDs, webhook URLs, and webhook token values, then recursively scrubs
the entire final report.

Limits to understand:

- Patterns cover known formats, not every possible future token format.
- Redaction is not applied to message payloads or embed content because the
  toolkit never logs them. If your application logs payloads, protect them
  yourself.
- `Redactor` works on text and nested mapping/sequence values. It does not
  redact arbitrary binary data, encoded variants, hashes, or images.
- Channel and role names are not treated as secrets by default, though the
  final inventory scrub will remove any registered token/URL/ID embedded in
  them. Names can still be operationally sensitive.
- Database files are not encrypted. Filesystem and backup access controls are
  required.

## Read-only inventory security

- Only `GET` requests are issued by `InventoryClient`.
- Allowed endpoints are fixed paths for the configured guild; the caller
  cannot supply arbitrary paths through the report API.
- `DISCORD_INTEL_API_BASE_URL` must be HTTPS with no credentials, query, or
  fragment. Changing it to a proxy means the proxy receives the bot token;
  use only a trusted proxy you control.
- Redirects are not followed (`follow_redirects=False`).
- Response `Content-Type` is not trusted for parsing; JSON type is validated
  after parsing, and required list items must be mappings.
- HTTP error mappings include status and, for `429`, parsed `retry_after`; they
  do not include response bodies, URLs, or raw transport errors.
- Tokens, webhook URLs, and snowflake-like IDs are omitted or replaced in the
  returned JSON and are also scrubbed from names.

## Local storage security

- SQLite files contain delivery metadata, hashes, actor IDs in audit records,
  and confirmation state. They do not contain webhook URLs, bot tokens,
  message bodies, or raw confirmation tokens.
- WAL mode creates sidecar files (`-wal`, `-shm`) with similar data; protect
  them and include them in backups.
- SQLite does not authenticate records or encrypt at rest. Anyone who can
  write the files can tamper with them. Run under a dedicated low-privilege
  user and restrict filesystem access.
- Read-only reports open with `mode=ro` and `PRAGMA query_only=ON`. This is a
  guard against accidental writes, not a defense against a malicious local
  database crafted to exploit SQLite.
- Dedupe and rate state are safety controls, not authorization controls.
  Deleting the state database removes local suppression history and should be
  an explicit operator action.

## Transport and rate-limit security

- Webhook delivery allows only HTTPS URLs with allowed hostnames, no embedded
  credentials, no fragments, and the standard HTTPS port.
- `follow_redirects=False` is passed on every webhook and inventory request.
- 4xx responses other than 429 are not retried, avoiding repeated invalid
  requests.
- 5xx and transport errors retry with bounded exponential backoff and jitter.
- `429` waits honor Discord's `Retry-After` header first, then JSON
  `retry_after`, then `X-RateLimit-Reset-After`, with exponential backoff if
  none is present. Waits above `max_retry_after_seconds` fail early and expose
  `retry_after` to the caller.
- No response body is logged or included in exceptions.

## Optional inbound listener and future work

No inbound listener, HTTP interactions endpoint, or Gateway client exists in
0.1. Adding one later is a security-relevant design change. An accepted
implementation should include at minimum:

- Discord interaction signature verification or an authenticated Gateway
  session with minimal intents;
- explicit command registration and allowlisting;
- conversion of authenticated platform identities into `Actor` objects;
- authorization before any work, and initiator-bound confirmation before
  privileged operations;
- per-user/per-command abuse controls in addition to delivery rate limits;
- tests for forged, replayed, expired, and cross-user interactions;
- no built-in destructive command names or implicit administrator bypasses.

## Secret scanning and CI

`scripts/secret_scan.py` scans tracked and untracked non-ignored files (or
walks the tree when Git is unavailable) and reports only path, line, and rule
name. It checks:

- Discord webhook URLs and generic `/api/webhooks/` URLs,
- Discord bot token shapes and `Bot`/`Bearer` authorization headers,
- GitHub token shapes, private-key block headers,
- standalone 17-20 digit snowflake-like IDs,
- personal home-directory-style paths under user directories.

CI runs this scan, Python compilation, Ruff lint, pytest on supported Python
versions, and a package build. The scanner is a guardrail, not a proof of
absence: use code review, least privilege, and rotation.

## Dependency and reporting security

- Runtime dependency: `httpx>=0.28,<0.30`.
- Development dependencies are isolated in the `dev` extra.
- Review dependency updates before merging. 0.1 does not include a lockfile
  with hashes; adapt your deployment's pinning policy as needed.
- Report vulnerabilities privately through the repository's Security tab.
  Never include live credentials or production data in a report.
