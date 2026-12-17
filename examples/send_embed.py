"""Build a generic embed and preview or send it.

Preview is the default and performs no network or database access. Use
``--send`` only after configuring real channels in your environment.
"""

from __future__ import annotations

import argparse
import json

from discord_intel import (
    DeliverySettings,
    Embed,
    EmbedColor,
    EmbedField,
    PostLog,
    SQLiteStateStore,
    WebhookClient,
)


def build_embed() -> Embed:
    return Embed(
        title="Release 2026.12",
        description="The documentation site is updated and available.",
        color=EmbedColor.INFO,
        fields=[
            EmbedField(name="Status", value="Ready", inline=True),
            EmbedField(name="Notes", value="Synthetic example payload", inline=False),
        ],
        footer="discord-intel example",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--channel",
        default="releases",
        help="Configured channel key used with --send.",
    )
    parser.add_argument(
        "--send",
        action="store_true",
        help="Actually deliver using DISCORD_INTEL_* environment configuration.",
    )
    args = parser.parse_args(argv)
    embed = build_embed()
    if not args.send:
        print("Preview only. Pass --send with a configured environment to deliver.")
        print(
            json.dumps(
                {"channel": args.channel, "payload": {"embeds": [embed.to_dict()]}},
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    settings = DeliverySettings.from_env()
    with (
        SQLiteStateStore(settings.state_db_path) as state_store,
        PostLog(settings.post_log_db_path) as post_log,
        WebhookClient(
            settings.channels,
            retry_policy=settings.retry,
            rate_limit_policy=settings.rate_limit,
            state_store=state_store,
            post_log=post_log,
            dedupe_ttl_seconds=settings.dedupe_ttl_seconds,
        ) as client,
    ):
        result = client.send(
            args.channel,
            embeds=[embed],
            idempotency_key="example-release-2026-12",
        )
    print(
        json.dumps(
            {
                "channel": result.channel,
                "outcome": result.outcome.value,
                "http_status": result.http_status,
                "attempts": result.attempts,
                "post_log_id": result.post_log_id,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
