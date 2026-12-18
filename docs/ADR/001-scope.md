# ADR 001: Scope and isolation

- Status: Accepted
- Date: 2026-12-17
- Decision owners: `discord-intel` maintainers

## Context

Operators who send notices to Discord and inspect their own server often end up
with a mix of webhook calls, one-off scripts, and bot commands with broad
permissions. Reusing that code across deployments is difficult: delivery logic
becomes coupled to one server layout, retries and rate limits are inconsistent,
and sensitive values such as webhook URLs or tokens can leak into logs or
source files.

The goal is a small, self-hostable toolkit that can be configured for any
Discord server, audited as a unit, and extended without pulling in a full bot
framework. Delivery and inspection should be reusable building blocks that a
job or application calls explicitly.

## Decision

1. **Keep a small, generic core.** The toolkit ships configurable webhook
   delivery with safe retries and `429` handling, generic embed primitives,
   persistent local rate limiting and atomic deduplication, a post log with
   retention and read-only reporting, read-only Bot API inventory with
   redaction, and fail-closed authorization primitives for optional commands.
2. **Stay domain-neutral.** Source code, tests, examples and documentation
   avoid proprietary workflows, organization-specific names, real credentials,
   real server identifiers and domain-specific logic. Configuration comes from
   environment variables owned by the operator.
3. **Do not ship an inbound listener or built-in commands in 0.1.** The
   authorization module is a decision and confirmation layer only. An inbound
   listener requires its own design, signature or session verification, tests
   and documentation; it must not become an implicit dependency of the delivery
   library.
4. **Make safety defaults explicit and fail closed.** Missing channel mappings
   fail; missing, empty or malformed allowlists deny; invalid URLs or
   disallowed hosts fail; redirects are not followed; optional state cannot be
   silently disabled when a safety policy is requested; redaction is applied to
   logs, exceptions and inventory output.
5. **Use a permissive license and document handover.** The project uses the MIT
   License under a generic copyright holder, includes notices for dependencies
   and documentation assets, and documents setup, operations, security, data
   handling and roadmap so another operator can adopt it.

## Alternatives considered

### Reuse a full bot framework

Rejected for the core. Bot frameworks bring a gateway connection, command
registry, hosting model and privilege surface that many delivery and inspection
jobs do not need. Keeping the core small makes the safety properties easier to
inspect and test.

### Publish a broader platform with commands and a listener

Rejected for 0.1. An inbound listener adds signature verification, intent
management, command registration, abuse controls and a much larger attack
surface. Shipping it before those pieces are designed and tested would turn a
small toolkit into a risky bot. Authorization primitives are useful now and
leave room for a deliberate listener design later.

### Add domain-specific formatters and workflows

Rejected. Those components are tightly coupled to a particular server layout
and data policy. They are not needed to send generic embeds or run a webhook
safely, and they make the toolkit harder to adopt elsewhere.

### Delay release until more features exist

Rejected. The generic core already covers the high-value, testable techniques:
retry and `429` behavior, embeds, atomic dedupe, persistent rate limiting,
reporting, redacted read-only inventory, and fail-closed authorization. A
narrow, well-documented release is easier to trust and extend than a large
unverified platform.

## Consequences

### Positive

- The toolkit ships without bundled credentials, server identifiers or
  production data.
- Tests and CI can enforce secret and identifier hygiene from the start.
- Another operator can configure their own channels, roles, IDs and webhooks
  without editing source.
- Security properties are small enough to inspect and test directly.
- Optional inbound features can be designed against a stable core without
  breaking delivery users.

### Negative and trade-offs

- Users who want a ready-made bot with commands are not served by 0.1; they
  must embed the primitives or wait for an opt-in listener layer.
- Multiple small SQLite files and a CLI instead of a hosted dashboard mean
  operators must configure their own scheduling and monitoring.
- The toolkit does not provide automatic secret rotation, encryption at rest,
  or a remote state backend.
- SQLite is a single-host design and is unsuitable for sharing a database file
  across hosts.

## Security invariants

These must hold in subsequent changes unless a new ADR explicitly supersedes
them:

1. No real webhook URL, bot token, guild/channel ID, personal path or
   organization-specific secret is committed to the repository; CI scans for
   common forms and identifiers.
2. Missing or malformed authorization configuration denies access; there is no
   implicit administrator, role or "everyone" fallback.
3. Confirmation tokens are initiator-bound, single-use, expiring, stored only
   as hashes, and audited without recording the raw token.
4. Inventory is read-only (`GET` only) and redacts tokens, webhook URLs and
   guild/channel IDs from output.
5. Webhook traffic uses HTTPS, an explicit host allowlist, and no redirects.
6. Tests, examples and documentation use synthetic data only and never require
   a live Discord connection.
7. Any future inbound listener is opt-in, verifies platform authenticity, uses
   least-privilege intents, and applies the authorization pattern before
   privileged work.

## Follow-up work

- Track optional listener design, audit viewer, maintenance CLI and supply
  chain pinning in `docs/ROADMAP.md`.
- Keep `docs/SECURITY.md`, `docs/DATA.md` and `CHANGELOG.md` synchronized with
  any new stored field, endpoint or authorization behavior.
