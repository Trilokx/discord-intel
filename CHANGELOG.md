# Changelog

All notable changes to this project are documented in this file. The format
follows the spirit of Keep a Changelog and the project uses semantic versioning
for its public Python API and CLI.

## [Unreleased]

### Added

- `examples/mock_delivery_demo.py`: an offline, reproducible demo that runs a
  fake webhook server on loopback and shows deduplication of two identical
  events plus a `429`/`Retry-After` retry ending in one logged delivery.
- `tests/test_mock_delivery_demo.py`: deterministic tests for the demo
  (injected sleep, temporary SQLite databases, no external network).
- Documentation visuals under `docs/assets/`: hero banner, social preview,
  project icon, illustrative workflow diagram, stepped workflow animation,
  attribution log and reproducible sources.

### Changed

- README: clearer scope (what the toolkit does and does not do, including no
  Gateway listener, interactions endpoint, or slash-command registration),
  delivery pipeline overview, and a local demo section.
- README: restructured with a hero visual, live badges, quick links, features,
  demo, quick start, Mermaid architecture overview, full configuration table,
  testing, security, limitations, roadmap and credits.
- Setup guide and scope ADR: public clone URL, neutral configuration examples,
  and product-focused scope wording.

## [0.1.0] - 2026-12-17

### Added

- Generic synchronous webhook client with configurable channel-to-environment
  mappings, HTTPS host allowlisting, redirect refusal, timeouts, exponential
  backoff with jitter, and `429`/`Retry-After` handling.
- Stable error codes plus redaction of webhook URLs, bot tokens, auth headers,
  and known identifiers in logs, exceptions, and rendered snapshots.
- Generic embed primitives with a small neutral palette, timezone-aware
  timestamps, field limits, deterministic per-field truncation, and the
  6000-character total embed limit.
- Persistent SQLite state with atomic claim-before-post content-hash
  deduplication, optional explicit idempotency keys, and per-channel sliding
  window rate limiting.
- SQLite post log with schema versioning, retention pruning, and a read-only
  aggregate reporting tool in text and JSON formats.
- Read-only Discord Bot API inventory for a configured guild, with partial
  health status for optional endpoints and redaction of tokens, webhook URLs,
  and guild/channel/role/user identifiers.
- Fail-closed authorization primitives: role/user allowlists, command
  allowlists, initiator-bound single-use confirmations with hashed token
  storage, expiry, mismatch detection, and a persistent audit log.
- CLI commands: `channels`, `send`, `report`, `prune`, and `inventory`.
- Examples using synthetic data and placeholders only.
- Pytest suite covering retries, `429` handling, redaction, embeds, config,
  state, post log, reporting, inventory, authorization, CLI, and the secret
  scanner.
- GitHub Actions CI for compile checks, lint, tests on Python 3.11-3.13,
  secret scanning, and package build.
- Documentation set: architecture, setup, runbook, security, data handling,
  roadmap, and an architecture decision record on scope.
