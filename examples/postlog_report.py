"""Create a temporary synthetic post log and print a read-only report."""

from __future__ import annotations

import argparse
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from discord_intel import (
    PostLog,
    content_hash,
    format_report_json,
    format_report_text,
    generate_report,
)


def seed_database(db_path: Path) -> None:
    base_time = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)
    hash_a = content_hash({"content": "Synthetic status notice"})
    hash_b = content_hash({"embeds": [{"title": "Synthetic report", "color": 3447003}]})
    hash_c = content_hash({"content": "Synthetic retry example"})
    with PostLog(db_path) as post_log:
        post_log.record(
            channel="status",
            status="posted",
            content_hash=hash_a,
            attempts=1,
            duration_ms=42.5,
            http_status=204,
            created_at=base_time,
        )
        post_log.record(
            channel="releases",
            status="posted",
            content_hash=hash_b,
            attempts=2,
            duration_ms=810.0,
            http_status=204,
            created_at=base_time + timedelta(minutes=5),
        )
        post_log.record(
            channel="status",
            status="duplicate",
            content_hash=hash_a,
            error_code="duplicate",
            attempts=0,
            duration_ms=1.2,
            created_at=base_time + timedelta(minutes=6),
        )
        post_log.record(
            channel="status",
            status="failed",
            content_hash=hash_c,
            attempts=4,
            duration_ms=3200.0,
            http_status=503,
            error_code="http_server_error",
            created_at=base_time + timedelta(minutes=10),
        )
        post_log.record(
            channel="releases",
            status="rate_limited",
            content_hash=hash_c,
            error_code="rate_limited",
            attempts=0,
            retry_after=12.5,
            duration_ms=0.8,
            created_at=base_time + timedelta(minutes=11),
        )
        post_log.record(
            channel="status",
            status="posted",
            content_hash=hash_a,
            attempts=1,
            duration_ms=38.0,
            http_status=204,
            created_at=base_time - timedelta(days=45),
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="discord-intel-example-") as temp_dir:
        db_path = Path(temp_dir) / "post_log.sqlite3"
        seed_database(db_path)
        with PostLog(db_path) as post_log:
            removed = post_log.prune(
                retention_days=30,
                now=datetime(2026, 2, 1, 0, 0, tzinfo=UTC),
            )
        report = generate_report(
            db_path,
            since="2026-01-01",
            until="2026-01-31",
            now=datetime(2026, 2, 1, 0, 0, tzinfo=UTC),
        )
        if args.format == "json":
            print(format_report_json(report), end="")
        else:
            print(f"Synthetic demo: pruned {removed} row(s) outside the 30-day window.")
            print(format_report_text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
