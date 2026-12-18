"""Command-line interface for validation, delivery, inventory, and reporting."""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from ._version import __version__
from .config import (
    ChannelRegistry,
    DeliverySettings,
    default_post_log_path,
    default_post_log_retention_days,
    normalize_channel_name,
)
from .embeds import Embed, EmbedColor, EmbedField, validate_color
from .errors import (
    DiscordIntelError,
    EmbedError,
    ErrorCode,
    ReportError,
)
from .inventory import InventoryClient, InventorySettings
from .postlog import PostLog
from .reporting import format_report_json, format_report_text, generate_report
from .state import SQLiteStateStore
from .webhooks import WebhookClient

EXIT_OK = 0
EXIT_ERROR = 1


def _parse_color(raw: str | None) -> int | None:
    if raw is None:
        return None
    named = {
        "info": EmbedColor.INFO,
        "success": EmbedColor.SUCCESS,
        "warning": EmbedColor.WARNING,
        "error": EmbedColor.ERROR,
        "neutral": EmbedColor.NEUTRAL,
    }
    key = raw.strip().lower()
    if key in named:
        return validate_color(named[key])
    candidate = key
    try:
        if candidate.startswith("#"):
            value = int(candidate[1:], 16)
        elif candidate.startswith("0x"):
            value = int(candidate, 16)
        else:
            value = int(candidate, 10)
    except ValueError:
        raise EmbedError(
            ErrorCode.EMBED_INVALID_COLOR,
            "Color must be a palette name (info, success, warning, error, neutral), "
            "a decimal value, or a hex value such as #3498DB.",
        ) from None
    return validate_color(value)


def _parse_fields(raw_fields: Sequence[str]) -> list[EmbedField]:
    fields: list[EmbedField] = []
    for raw in raw_fields:
        if "=" not in raw:
            raise EmbedError(
                ErrorCode.EMBED_INVALID,
                "Each --field must use NAME=VALUE syntax.",
            )
        name, value = raw.split("=", 1)
        if not name.strip() or not value.strip():
            raise EmbedError(
                ErrorCode.EMBED_INVALID,
                "Each --field must have a non-empty name and value.",
            )
        fields.append(EmbedField(name=name, value=value))
    return fields


def _build_embed(args: argparse.Namespace) -> Embed:
    return Embed(
        title=args.title,
        description=args.description,
        color=_parse_color(args.color),
        fields=_parse_fields(args.field),
        footer=args.footer,
    )


def _cmd_channels(_args: argparse.Namespace) -> int:
    registry = ChannelRegistry.from_env()
    rows = registry.status()
    all_ok = True
    for row in rows:
        suffix = f" ({row.error_code})" if row.error_code else ""
        print(f"{row.channel}\t{row.env_var}\t{row.state}{suffix}")
        if row.state != "ok":
            all_ok = False
    return EXIT_OK if all_ok else EXIT_ERROR


def _cmd_send(args: argparse.Namespace) -> int:
    registry = ChannelRegistry.from_env()
    channel = normalize_channel_name(args.channel)
    registry.env_var_for(channel)  # raises CHANNEL_UNKNOWN before any work
    embed = _build_embed(args)
    rendered = embed.to_dict(truncate=True)
    if args.dry_run:
        preview = {"channel": channel, "payload": {"embeds": [rendered]}}
        print(json.dumps(preview, indent=2, sort_keys=True))
        return EXIT_OK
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
        result = client.send(channel, embeds=[embed], idempotency_key=args.idempotency_key)
    summary = {
        "channel": result.channel,
        "outcome": result.outcome.value,
        "http_status": result.http_status,
        "attempts": result.attempts,
        "post_log_id": result.post_log_id,
        "content_hash": result.content_hash,
        "dedupe_key": result.dedupe_key,
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return EXIT_OK


def _cmd_report(args: argparse.Namespace) -> int:
    db_path = args.db or default_post_log_path()
    report = generate_report(
        db_path,
        since=args.since,
        until=args.until,
        failure_limit=args.failure_limit,
    )
    if args.format == "json":
        sys.stdout.write(format_report_json(report))
    else:
        print(format_report_text(report))
    return EXIT_OK


def _cmd_prune(args: argparse.Namespace) -> int:
    db_path = Path(args.db) if args.db else default_post_log_path()
    if not db_path.exists():
        raise ReportError(ErrorCode.REPORT_DB_MISSING, "Post-log database not found.")
    days = args.days if args.days is not None else default_post_log_retention_days()
    if not math.isfinite(days) or days <= 0:
        raise ReportError(
            ErrorCode.REPORT_INVALID_RANGE,
            "Retention days must be greater than zero.",
        )
    with PostLog(db_path) as post_log:
        removed = post_log.prune(days)
    print(f"Pruned {removed} post-log rows older than {days:g} days.")
    return EXIT_OK


def _cmd_inventory(_args: argparse.Namespace) -> int:
    settings = InventorySettings.from_env()
    with InventoryClient(settings) as client:
        report = client.collect()
    print(json.dumps(report, indent=2, sort_keys=True))
    return EXIT_OK


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="discord-intel",
        description="Generic, self-hostable Discord delivery and inventory toolkit.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"discord-intel {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    channels_parser = subparsers.add_parser(
        "channels",
        help="Validate configured channel mappings without printing webhook URLs.",
    )
    channels_parser.set_defaults(func=_cmd_channels)

    send_parser = subparsers.add_parser(
        "send",
        help="Build an embed and deliver it to a configured channel.",
    )
    send_parser.add_argument("--channel", required=True, help="Configured channel name.")
    send_parser.add_argument("--title", default=None, help="Embed title.")
    send_parser.add_argument("--description", default=None, help="Embed description.")
    send_parser.add_argument(
        "--field",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="Repeatable embed field.",
    )
    send_parser.add_argument(
        "--color",
        default=None,
        help="Palette name (info, success, warning, error, neutral) or hex/dec color.",
    )
    send_parser.add_argument("--footer", default=None, help="Embed footer text.")
    send_parser.add_argument(
        "--idempotency-key",
        default=None,
        help="Optional explicit idempotency key; requires deduplication enabled.",
    )
    send_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the rendered payload without opening databases or posting.",
    )
    send_parser.set_defaults(func=_cmd_send)

    report_parser = subparsers.add_parser(
        "report",
        help="Read the post log in read-only mode and print an aggregate report.",
    )
    report_parser.add_argument(
        "--db",
        default=None,
        help="Post-log SQLite path (default: DISCORD_INTEL_POST_LOG_DB).",
    )
    report_parser.add_argument("--since", default=None, help="Inclusive ISO-8601 lower bound.")
    report_parser.add_argument("--until", default=None, help="Inclusive ISO-8601 upper bound.")
    report_parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Report format.",
    )
    report_parser.add_argument(
        "--failure-limit",
        type=int,
        default=10,
        help="Maximum recent failure samples (0-1000).",
    )
    report_parser.set_defaults(func=_cmd_report)

    prune_parser = subparsers.add_parser(
        "prune",
        help="Delete post-log rows older than the retention window.",
    )
    prune_parser.add_argument(
        "--db",
        default=None,
        help="Post-log SQLite path (default: DISCORD_INTEL_POST_LOG_DB).",
    )
    prune_parser.add_argument(
        "--days",
        type=float,
        default=None,
        help="Retention window in days (default: DISCORD_INTEL_POST_LOG_RETENTION_DAYS or 30).",
    )
    prune_parser.set_defaults(func=_cmd_prune)

    inventory_parser = subparsers.add_parser(
        "inventory",
        help="Read-only Discord guild/channel/webhook health inventory with redaction.",
    )
    inventory_parser.set_defaults(func=_cmd_inventory)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point. Returns a process exit code."""

    raw_level = (os.environ.get("DISCORD_INTEL_LOG_LEVEL") or "").strip().upper()
    if raw_level:
        level = getattr(logging, raw_level, None)
        if isinstance(level, int):
            logging.basicConfig(
                level=level,
                format="%(asctime)s %(levelname)s %(name)s %(message)s",
                stream=sys.stderr,
            )
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except DiscordIntelError as error:
        print(f"error [{error.code.value}]: {error.message}", file=sys.stderr)
        return EXIT_ERROR
    except BrokenPipeError:
        return EXIT_OK


__all__ = ["EXIT_ERROR", "EXIT_OK", "main"]
