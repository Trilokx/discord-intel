# Contributing

Thanks for helping improve `discord-intel`. The project is deliberately
small, generic, and self-hostable. Contributions should keep it that way.

## Scope

In scope:

- Generic outbound webhook delivery, retry, redaction, embed rendering, and
  configuration handling.
- Persistent SQLite rate limiting, deduplication, post logging, retention, and
  read-only reporting.
- Read-only Discord Bot API inventory and redaction.
- Fail-closed authorization primitives for optional commands.
- Tests, documentation, examples, hardening, accessibility of configuration,
  and packaging.

Out of scope:

- Domain-specific workflows, private operational automation, or personal
  scripts.
- Built-in destructive commands, privileged side effects, or any full inbound
  listener without an accepted design and thorough tests.
- Real credentials, real server identifiers, real message content, or
  production data of any kind.
- Changing the project's MIT license to a more restrictive license.

Open an issue to discuss a larger design change before investing in a large
pull request.

## Development setup

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
```

Python 3.11 or newer is required. CI runs Python 3.11, 3.12, and 3.13.

## Project layout

| Path | Contents |
|---|---|
| `src/discord_intel/` | Library modules and the `discord-intel` CLI |
| `tests/` | Pytest suite covering delivery, state, reporting, inventory, authorization and CLI behavior |
| `examples/` | Runnable synthetic examples, including the offline mock delivery demo |
| `scripts/secret_scan.py` | Tree secret scanner run locally and in CI |
| `docs/` | Architecture, setup, runbook, security, data handling, roadmap and ADRs |
| `docs/assets/` | Illustrative documentation visuals, attribution log and reproducible sources |
| `.github/workflows/ci.yml` | CI workflow for tests, lint, secret scan and package build |

## Checks before opening a pull request

Run all of the following from the repository root:

```sh
python -m compileall -q src tests examples scripts
ruff check .
pytest
python scripts/secret_scan.py --root .
python -m build
```

`build` is optional for documentation-only changes, but CI runs it for code
changes. Tests must pass without network access and without any real Discord
credentials.

## Test data rules

- Use synthetic values only. Generate long numeric IDs in code at runtime
  rather than pasting identifier-shaped literals into fixtures.
- Use reserved or clearly fake hostnames for webhook transport tests. Build
  Discord-shaped URLs dynamically when testing redaction patterns so the
  secret scanner can distinguish source patterns from real-looking values.
- Never copy a real payload, log line, database row, or export into a test,
  issue, PR, or example.
- Use `httpx.MockTransport` or injected fakes; no test may open a real socket.
- Keep tests deterministic: inject clocks, sleep functions, and seeded random
  generators where behavior depends on time or jitter.

## Code style and review expectations

- Type hints are expected for public functions and dataclasses.
- Keep error messages safe and stable: use `ErrorCode` values and never echo
  raw URLs, tokens, headers, or external exception strings that may contain
  them.
- Any state transition that can race must be atomic in SQLite and covered by
  concurrent or sequential tests.
- Configuration must fail closed. Do not add implicit permissive defaults,
  fallback allowlists, or hidden channel mappings.
- Update documentation and `CHANGELOG.md` when behavior, configuration, or the
  public API changes. Architecture decisions belong in `docs/ADR/`.
- Prefer focused, readable changes over broad rewrites. Preserve existing
  tests unless the behavior they assert is intentionally changed.

## Security reports

Do not open a public issue for a vulnerability. Follow `SECURITY.md` and use
the repository's private vulnerability reporting flow.

## License

By contributing, you agree that your contributions are licensed under the MIT
License in `LICENSE`.
