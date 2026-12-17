# Roadmap

This roadmap describes possible directions for `discord-intel`. It is not a
commitment to dates or a promise that every item will be built. The project
values a small, auditable, fail-closed core over feature count.

## 0.1.0 — foundation

Current scope:

- Generic outbound webhook client with configurable channel mapping, HTTPS
  host allowlist, redirect refusal, timeouts, bounded retries with jitter, and
  `429`/`Retry-After` handling.
- Generic embed primitives and deterministic limit handling.
- Persistent SQLite deduplication with atomic claim-before-post and explicit
  idempotency keys.
- Persistent per-channel sliding-window rate limiting.
- SQLite post log, retention pruning, and read-only text/JSON reporting.
- Read-only Bot API inventory with partial health handling and redaction of
  tokens, webhook URLs, and guild/channel IDs.
- Fail-closed role/user/command authorization, initiator-bound single-use
  confirmations, hashed token storage, and audit logging.
- CLI, examples, tests, secret scanning, CI, and operational documentation.

Explicitly not included in 0.1: inbound listeners, command registration,
hosted services, domain-specific workflows, and built-in privileged actions.

## Near-term candidates

### Optional inbound listener and command layer

The largest possible addition is an opt-in inbound layer for Discord
interactions. It should be a separate module or companion package, not enabled
by importing the core library.

Design constraints for any accepted implementation:

1. **Explicit opt-in and minimal intents.** Prefer HTTP interactions with
   signature verification, or a Gateway client with only the intents needed
   for declared features. Never request message content or presence intents
   by default.
2. **No built-in destructive commands.** The toolkit should ship a command
   router or adapter, not a suite of privileged operations. Any example
   commands must be harmless or operate on synthetic state.
3. **Authorization before work.** Convert authenticated platform identity into
   `Actor`; call `Authorizer` before parsing privileged intent or touching
   storage. Unauthorized requests should produce a generic denial and an audit
   event without leaking policy contents.
4. **Confirmation for privileged actions.** Use `ConfirmationService` or
   preserve its invariants: initiator binding, exact command/action match,
   short expiry, hashed tokens, single-use consumption, and audit records.
   Confirmation prompts must be ephemeral and scoped to the initiator.
5. **Replay and abuse protection.** Verify interaction signatures and
   timestamps, deduplicate interaction IDs, and rate-limit per actor in
   addition to outbound channel limits.
6. **Integration tests without Discord.** Use signed synthetic interaction
   fixtures and verify forged, replayed, expired, cross-user, and
   unauthorized cases.
7. **Documentation.** Threat model updates in `docs/SECURITY.md`, setup in
   `docs/SETUP.md`, and an ADR before a stable release.

Until such a layer exists, `authorization.py` remains a decision and
confirmation primitive for embedding applications.

### Audit viewer and maintenance CLI

- A read-only `discord-intel audit` viewer for `audit.sqlite3` that prints
  event counts, reason codes, and recent events without exposing tokens.
- CLI maintenance commands for state and authorization retention, wrapping
  `SQLiteStateStore.prune` and `SQLiteAuthorizationStore.prune`.
- Optional JSON-lines operational logging mode with enforced redaction at the
  formatter boundary.

### Operational improvements

- Optional structured logging adapter (for example JSON formatter) that keeps
  redaction in the logging path.
- Configurable per-channel rate-limit policies instead of one global sliding
  window policy.
- Disk-space and database-integrity health checks that remain read-only.
- Metrics export as an optional integration outside the core, without
  turning the package into a daemon.
- Secret-manager loading helpers that do not write secrets to disk.

### Supply chain and packaging

- Reproducible lockfile for development/CI with hashes, separate from the
  published runtime constraints.
- Automated dependency update checks.
- Build provenance/attestations once the release process is stable.
- Broader Python version coverage after dependencies support it.

## Longer-term ideas

- Pluggable state backend contract, with SQLite remaining the reference and
  default. Any backend must preserve atomic claim-before-post and single-use
  confirmation semantics.
- A minimal, separate read-only dashboard or report renderer that consumes
  aggregate post-log data.
- Webhook routing to multiple destinations per channel with per-destination
  dedupe and rate limits. This needs careful failure semantics and is not
  needed for the single-endpoint case.
- A typed event payload builder for common neutral message patterns. Avoid
  domain-specific formatter libraries.

## Non-goals

These are intentionally outside the project:

- Private or domain-specific automation, proprietary data pipelines, personal
  scripts, or organization-specific channel layouts.
- Standing up shared infrastructure, accounts, or webhooks for users.
- A full bot product with default privileged commands.
- Any design that makes missing or malformed authorization configuration
  permissive.
- Unauthenticated administration endpoints or an inbound listener that skips
  platform signature/session verification.
- Storing message archives or building analytics on server members.

## Compatibility and release practice

- Public API and CLI changes follow semantic versioning.
- Deprecations are documented in `CHANGELOG.md` and, where practical, emit a
  warning for at least one minor release.
- SQLite schemas are versioned. A newer schema is rejected by older read-only
  tools instead of being guessed at; migrations must be explicit and tested.
- Security-relevant changes include tests and documentation updates in the
  same change.
- No roadmap item is accepted without a clear threat model and offline tests.
