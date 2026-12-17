# ADR 001: Scope, isolation, and clean history

- Status: Accepted
- Date: 2026-12-17
- Decision owners: `discord-intel` maintainers

## Context

A previous internal messaging setup mixed reusable delivery code with private
operational automation, real server identifiers, credentials in source and
history, and domain-specific formatters. It was not suitable for another
operator to adopt, audit, or safely publish. Reusing that repository directly
would carry its history, secrets, personal paths, and private workflows into
any successor.

The desired outcome is a small, self-hostable toolkit that another person can
take over, configure for their own Discord server, and audit without inheriting
anyone else's private context. The new repository was empty and private.

## Decision

1. **Build a new repository with fresh history.** No commits, blobs, tags,
   reports, archives, data, or configuration from the previous setup are
   imported. The new history starts from a clean root commit. The new
   repository stays private by default; making it public is a separate,
   deliberate operator decision.
2. **Keep only generic building blocks.** The initial release contains:
   configurable webhook delivery with safe retries and `429` handling;
   generic embed primitives; persistent local rate limiting and atomic
   deduplication; a post log with retention and read-only reporting;
   read-only Bot API inventory with redaction; and fail-closed authorization
   primitives for optional commands.
3. **Stay domain-neutral.** The code, tests, examples, and documentation avoid
   proprietary workflows, organization-specific names, real credentials, real
   server identifiers, and private operational logic. Domain-specific systems
   remain outside this repository and outside this project's support scope.
4. **Do not ship an inbound listener or built-in commands in 0.1.** The
   authorization module is a decision and confirmation layer only. A future
   opt-in inbound listener requires its own design, signature/session
   verification, tests, and documentation; it must not be smuggled in as an
   implicit dependency of the delivery library.
5. **Make safety defaults explicit and fail closed.** Missing channel mappings
   fail; missing/empty/malformed allowlists deny; invalid URLs or disallowed
   hosts fail; redirects are not followed; optional state cannot be silently
   disabled when a safety policy is requested; redaction is applied to logs,
   exceptions, and inventory output.
6. **Use a permissive license and documented handover.** The project uses the
   MIT License under a generic copyright holder, includes attribution notices
   for dependencies, and documents setup, operations, security, data handling,
   and roadmap so another operator can take over.

## Alternatives considered

### Extract selected files from the previous history

Rejected. Git history carries old objects even after later deletion, and
selective copying risks retaining hidden identifiers, paths, or domain logic.
A fresh repository with synthetic tests and rewritten generic modules is
easier to audit and provides a credible clean baseline.

### Publish a broader platform with commands and a listener

Rejected for 0.1. An inbound listener adds signature verification, intent
management, command registration, abuse controls, and a much larger attack
surface. Shipping it before those pieces are designed and tested would turn a
small reusable toolkit into a risky bot. Authorization primitives are useful
now and leave room for a deliberate listener design later.

### Keep domain-specific formatters and private operations

Rejected. Those components are tightly coupled to private data, organization
names, and personal workflows. They are not needed to send generic embeds or
run a webhook safely, and they obstruct takeover by another operator.

### Delay release until more features exist

Rejected. The generic core already covers the high-value, testable techniques:
retry/`429` behavior, embeds, atomic dedupe, persistent rate limiting,
reporting, redacted read-only inventory, and fail-closed authorization. A
narrow, well-documented release is easier to trust and extend than a large
unverified platform.

## Consequences

### Positive

- The repository has no legacy secret history to clean or explain.
- Tests and CI can enforce secret and identifier hygiene from the first commit.
- Another operator can configure their own channels, roles, IDs, and webhooks
  without editing source.
- Security properties are small enough to inspect and test directly.
- Optional inbound features can be designed against a stable, generic core
  without breaking delivery users.

### Negative and trade-offs

- Users who want a ready-made bot with commands are not served by 0.1; they
  must embed the primitives or wait for an opt-in listener layer.
- Multiple small SQLite files and a CLI instead of a hosted dashboard mean
  operators must configure their own scheduling and monitoring.
- The tool does not provide automatic secret rotation, encryption at rest, or
  a remote state backend.
- SQLite is a single-host design and unsuitable for sharing a database file
  across hosts.

## Security invariants

These must hold in subsequent changes unless a new ADR explicitly supersedes
them:

1. No real webhook URL, bot token, guild/channel ID, personal path, or
   organization-specific secret is committed to the repository or its
   history; CI scans for common forms and identifiers.
2. No legacy history or data from the previous setup is merged into this
   repository.
3. Missing or malformed authorization configuration denies access; there is
   no implicit administrator, role, or "everyone" fallback.
4. Confirmation tokens are initiator-bound, single-use, expiring, stored only
   as hashes, and audited without recording the raw token.
5. Inventory is read-only (GET only) and redacts tokens, webhook URLs, and
   guild/channel IDs from output.
6. Webhook traffic uses HTTPS, an explicit host allowlist, and no redirects.
7. Tests, examples, and documentation use synthetic data only and never
   require a live Discord connection.
8. Any future inbound listener is opt-in, verifies platform authenticity,
   uses least-privilege intents, and applies the authorization pattern before
   privileged work.

## Follow-up work

- Track optional listener design, audit viewer, maintenance CLI, and supply
  chain pinning in `docs/ROADMAP.md`.
- Revisit repository visibility only as a deliberate maintainer decision
  after reviewing the current tree and history.
- Keep `docs/SECURITY.md`, `docs/DATA.md`, and `CHANGELOG.md` synchronized
  with any new stored field, endpoint, or authorization behavior.
