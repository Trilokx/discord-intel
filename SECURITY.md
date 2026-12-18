# Security policy

## Reporting a vulnerability

Do not disclose security issues in a public issue, discussion, or pull request.
Use the repository's **Security** tab and choose **Report a vulnerability** to
start a private GitHub security advisory. Include the affected version or
commit, a minimal reproduction, impact, and any suggested mitigation.

Never include real webhook URLs, bot tokens, guild/channel IDs, message
content, or database files in a report unless the maintainers explicitly ask
for a private, time-limited transfer. Redact or replace them with synthetic
values first.

The maintainers aim to acknowledge reports promptly, agree on a disclosure
timeline, and credit reporters who want credit. This is a volunteer project,
so timelines are best-effort rather than contractual.

## Supported versions

| Version | Supported |
|---|---|
| `0.1.x` | yes |

Security fixes are made on `main` and released as a new patch version.

## Security model in brief

- The toolkit is a library and CLI, not a network daemon. It has no inbound
  listener, no Gateway connection, and no built-in privileged commands.
- Outbound webhook delivery uses HTTPS only, refuses URL credentials,
  restricts hosts to an explicit allowlist, and does not follow redirects.
- Webhook URLs, bot tokens, authorization headers, and known IDs are redacted
  from operational logs and rendered snapshots.
- Optional command authorization fails closed when policy is missing, empty,
  or malformed. Confirmations are initiator-bound, single-use, short-lived,
  stored only as hashes, and accompanied by an audit log.
- The Bot API inventory is read-only, issues only `GET` requests, and redacts
  tokens, webhook URLs, and guild/channel IDs from its output.
- Tests and CI never contact Discord and never require real credentials.

See `docs/SECURITY.md` for the threat model, controls, and limitations, and
`docs/RUNBOOK.md` for key rotation.

## Safe harbor

Good-faith research that avoids privacy violations, service disruption, and
destructive testing is welcome. Do not test against Discord accounts,
servers, or webhooks you do not own or lack explicit permission to test.
