# Notice and attributions

Copyright (c) 2026 discord-intel contributors. The project is released under
the MIT License; see `LICENSE`.

## Original work

All source code, tests, examples, documentation and original illustrations in
this repository were written for this project. The design follows common,
well-known patterns for HTTP webhook delivery, persistent local state, embed
formatting, and capability-based authorization. No third-party source code is
vendored or copied into this repository. Third-party fonts and marks used in
documentation visuals are listed below and in `docs/assets/README.md`.

## Documentation assets

| Item | Use | License | Source |
|---|---|---|---|
| Geist variable font | Display text in the HTML/CSS renders of the banner, social preview, icon and workflow visuals | SIL Open Font License 1.1 (`docs/assets/src/fonts/LICENSE-Geist.txt`) | [Geist](https://vercel.com/font) by Vercel and contributors |
| Simple Icons `discord.svg` v16.41.0 | Unmodified Discord glyph used nominatively as the main mark in `docs/assets/icon.png`, `docs/assets/banner.png` and `docs/assets/social-preview.png`, and in the header mark and webhook-delivery node of `docs/assets/workflow.png` and `docs/assets/demo.gif` | Icon path data: CC0 1.0; Discord name and logo are trademarks of Discord Inc. | [Simple Icons](https://simpleicons.org) |
| Project icon tile, banner, social preview, workflow diagram and animation | Documentation visuals with fictional demo data; original layout and artwork incorporating the Simple Icons Discord glyph rendered in `#5865F2` | Same as repository (MIT) for original work; glyph path data CC0 1.0 | Original work for `discord-intel` |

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

All product names, logos and brands are property of their respective owners.
Use of these names, logos and brands does not imply endorsement.

Discord is a trademark of Discord Inc. This project is an independent toolkit
and is not affiliated with, endorsed by, or sponsored by Discord Inc.
