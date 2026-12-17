# Notice and attributions

Copyright (c) 2026 discord-intel contributors. The project is released under
the MIT License; see `LICENSE`.

## Original work

All source code, tests, examples, and documentation in this repository were
written for this project. The design follows common, well-known patterns for
HTTP webhook delivery, persistent local state, embed formatting, and
capability-based authorization. No third-party source code is vendored or
copied into this repository, and no data or assets from another project are
included.

## Runtime and development dependencies

Third-party Python packages are installed separately through `pyproject.toml`
and are not redistributed in this repository:

| Package | Role | License |
|---|---|---|
| `httpx` | HTTP client for webhook delivery and read-only API requests | BSD-3-Clause |
| `pytest` | Development/test framework | MIT |
| `ruff` | Development/lint tool | MIT |
| `build` | Development/package build frontend | MIT |
| `setuptools` | Build backend | MIT |

The Python standard library, including `sqlite3`, `hashlib`, `secrets`, and
`urllib`, is used under the Python Software Foundation License. Refer to each
dependency's own distribution for exact license texts and notices.

## Trademarks

Discord is a trademark of Discord Inc. This project is an independent toolkit
and is not affiliated with, endorsed by, or sponsored by Discord Inc.
