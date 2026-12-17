# Examples

All examples use synthetic data and placeholders. None contains a real webhook
URL, bot token, server identifier, or personal value.

| Example | What it shows | Network access |
|---|---|---|
| `send_embed.py` | Building a generic embed and previewing or sending it | Preview only by default; `--send` requires your environment configuration |
| `postlog_report.py` | Writing synthetic outcomes to a temporary post log and reading a read-only report | None |
| `inventory_snapshot.py` | Redacted inventory shape using a mock transport (`--demo`) or your configured server | `--demo`: none; default: read-only GET requests to Discord |
| `mock_delivery_demo.py` | Dedup plus a `429` with `Retry-After` then `204`, against a fake server on `127.0.0.1` with temporary SQLite databases | Loopback only; never contacts Discord |
| `authorization_pattern.py` | Fail-closed allowlists, initiator-bound confirmation, single-use consumption, and audit events | None |

From an installed development checkout:

```sh
python examples/send_embed.py
python examples/postlog_report.py
python examples/inventory_snapshot.py --demo
python examples/authorization_pattern.py
python examples/mock_delivery_demo.py
```

Do not add real credentials to these scripts. If you adapt one for your own
deployment, put values in a protected environment file and follow
`docs/SECURITY.md`.
