from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from discord_intel.errors import ErrorCode, ReportError, StorageError
from discord_intel.postlog import POST_LOG_SCHEMA_VERSION, PostLog
from discord_intel.reporting import (
    format_report_json,
    format_report_text,
    generate_report,
    parse_time_bound,
)

NOW = datetime(2026, 2, 1, 12, 0, tzinfo=UTC)


def _seed(db_path: Path) -> None:
    base = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)
    with PostLog(db_path) as log:
        log.record(
            channel="alerts",
            status="posted",
            content_hash="a" * 64,
            dedupe_key="k1",
            http_status=204,
            attempts=1,
            duration_ms=10.0,
            created_at=base,
        )
        log.record(
            channel="alerts",
            status="posted",
            content_hash="a" * 64,
            dedupe_key="k1",
            http_status=204,
            attempts=1,
            duration_ms=11.0,
            created_at=base + timedelta(minutes=1),
        )
        log.record(
            channel="reports",
            status="failed",
            content_hash="b" * 64,
            dedupe_key="k2",
            http_status=503,
            attempts=4,
            duration_ms=900.0,
            error_code="http_server_error",
            created_at=base + timedelta(minutes=2),
        )
        log.record(
            channel="reports",
            status="duplicate",
            content_hash="b" * 64,
            dedupe_key="k2",
            attempts=0,
            duration_ms=1.0,
            error_code="duplicate",
            created_at=base + timedelta(minutes=3),
        )
        log.record(
            channel="alerts",
            status="rate_limited",
            content_hash="c" * 64,
            attempts=0,
            duration_ms=0.5,
            error_code="rate_limited",
            retry_after=12.0,
            created_at=base + timedelta(days=1),
        )


def test_postlog_schema_and_record_validation(tmp_path: Path) -> None:
    path = tmp_path / "post_log.sqlite3"
    with PostLog(path) as log:
        assert log.count() == 0
        row_id = log.record(
            channel="alerts",
            status="posted",
            content_hash="a" * 64,
            dedupe_key="key",
            http_status=204,
            attempts=1,
            duration_ms=12.5,
            created_at=NOW,
        )
        assert row_id == 1
        assert log.count() == 1
        for kwargs, expected_code in (
            ({"channel": ""}, ErrorCode.STORAGE_ERROR),
            ({"status": "unknown"}, ErrorCode.STORAGE_ERROR),
            ({"attempts": -1}, ErrorCode.STORAGE_ERROR),
            ({"attempts": True}, ErrorCode.STORAGE_ERROR),
            ({"content_hash": ""}, ErrorCode.STORAGE_ERROR),
            ({"duration_ms": float("nan")}, ErrorCode.STORAGE_ERROR),
            ({"retry_after": float("inf")}, ErrorCode.STORAGE_ERROR),
        ):
            params = {
                "channel": "alerts",
                "status": "posted",
                "content_hash": "b" * 64,
                "created_at": NOW,
                **kwargs,
            }
            with pytest.raises(StorageError) as excinfo:
                log.record(**params)  # type: ignore[arg-type]
            assert excinfo.value.code is expected_code
            assert str(path) not in str(excinfo.value)
        with pytest.raises(StorageError):
            log.record(
                channel="alerts",
                status="posted",
                content_hash="c" * 64,
                created_at=datetime(2026, 1, 1),
            )

    conn = sqlite3.connect(path)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(post_log)")}
        assert columns == {
            "id",
            "created_at",
            "channel",
            "status",
            "content_hash",
            "dedupe_key",
            "http_status",
            "attempts",
            "duration_ms",
            "error_code",
            "retry_after",
        }
        assert conn.execute("PRAGMA user_version").fetchone()[0] == POST_LOG_SCHEMA_VERSION
        statuses = {
            row[0] for row in conn.execute("SELECT status FROM post_log")
        }
        assert statuses == {"posted"}
    finally:
        conn.close()


def test_postlog_clock_and_invalid_paths(tmp_path: Path) -> None:
    path = tmp_path / "post_log.sqlite3"
    clock_value = [datetime(2026, 3, 1, tzinfo=UTC)]
    with PostLog(path, clock=lambda: clock_value[0]) as log:
        inserted = log.record(
            channel="alerts",
            status="posted",
            content_hash="a" * 64,
        )
        assert inserted == 1
    with PostLog(path, clock=lambda: datetime(2026, 1, 1)) as log, pytest.raises(StorageError):
        log.record(channel="alerts", status="posted", content_hash="a" * 64)
    with pytest.raises(StorageError):
        PostLog(tmp_path)  # directory path is not a database
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    with pytest.raises(StorageError) as excinfo:
        PostLog(blocker / "post_log.sqlite3")
    assert str(tmp_path) not in str(excinfo.value)


def test_postlog_prune_retention(tmp_path: Path) -> None:
    path = tmp_path / "post_log.sqlite3"
    with PostLog(path) as log:
        for days_ago, channel in ((45, "old"), (31, "old"), (30, "boundary"), (10, "recent")):
            log.record(
                channel=channel,
                status="posted",
                content_hash="a" * 64,
                created_at=NOW - timedelta(days=days_ago),
            )
        removed = log.prune(retention_days=30, now=NOW)
        assert removed == 2
        assert log.count() == 2
        removed_again = log.prune(retention_days=30, now=NOW)
        assert removed_again == 0
        for bad in (-1, float("nan"), float("inf"), True):
            with pytest.raises(StorageError):
                log.prune(retention_days=bad)  # type: ignore[arg-type]
        with pytest.raises(StorageError):
            log.prune(retention_days=1, now=datetime(2026, 1, 1))


def test_readonly_report_aggregates_and_filters(tmp_path: Path) -> None:
    path = tmp_path / "post_log.sqlite3"
    _seed(path)
    before = path.read_bytes()
    report = generate_report(path, now=NOW)
    assert path.read_bytes() == before
    assert report.total == 5
    assert report.by_status == {
        "duplicate": 1,
        "failed": 1,
        "posted": 2,
        "rate_limited": 1,
    }
    assert report.by_channel == {"alerts": 3, "reports": 2}
    assert report.by_error_code == {
        "duplicate": 1,
        "http_server_error": 1,
        "rate_limited": 1,
    }
    assert report.oldest is not None and report.oldest.startswith("2026-01-15T09:00:00")
    assert report.newest is not None and report.newest.startswith("2026-01-16T09:00:00")
    assert {item.status for item in report.recent_failures} == {"failed", "rate_limited"}
    assert [item.channel for item in report.recent_failures] == ["alerts", "reports"]
    assert report.recent_failures[0].retry_after == 12.0
    assert report.recent_failures[1].http_status == 503
    assert report.recent_failures[1].error_code == "http_server_error"

    filtered = generate_report(
        path,
        since="2026-01-15",
        until="2026-01-15",
        failure_limit=1,
        now=NOW,
    )
    assert filtered.total == 4
    assert filtered.by_status == {"duplicate": 1, "failed": 1, "posted": 2}
    assert len(filtered.recent_failures) == 1
    assert filtered.recent_failures[0].status == "failed"

    narrowed = generate_report(
        path,
        since="2026-01-15T09:02:00Z",
        until="2026-01-15T09:04:00+00:00",
        now=NOW,
    )
    assert narrowed.total == 2
    assert narrowed.by_channel == {"reports": 2}
    assert narrowed.recent_failures[0].status == "failed"

    empty = generate_report(path, since="2030-01-01", failure_limit=0, now=NOW)
    assert empty.total == 0
    assert empty.oldest is None
    assert empty.newest is None
    assert empty.recent_failures == ()


def test_report_formatters_contain_no_payloads(tmp_path: Path) -> None:
    path = tmp_path / "post_log.sqlite3"
    _seed(path)
    report = generate_report(path, now=NOW)
    as_dict = report.to_dict()
    assert as_dict["schema_version"] == POST_LOG_SCHEMA_VERSION
    assert as_dict["filters"] == {"since": None, "until": None}
    assert "payload" not in json.dumps(as_dict)
    as_json = format_report_json(report)
    parsed = json.loads(as_json)
    assert parsed == as_dict
    assert as_json.endswith("\n")
    text = format_report_text(report)
    assert "Post-log report generated at 2026-02-01T12:00:00.000000Z" in text
    assert "posted: 2" in text
    assert "channel=alerts" in text
    assert "http_server_error" in text
    empty_text = format_report_text(
        generate_report(path, since="2030-01-01", now=NOW)
    )
    assert "(none)" in empty_text


def test_readonly_report_does_not_create_or_modify(tmp_path: Path) -> None:
    missing = tmp_path / "missing.sqlite3"
    with pytest.raises(ReportError) as excinfo:
        generate_report(missing)
    assert excinfo.value.code is ErrorCode.REPORT_DB_MISSING
    assert not missing.exists()
    assert list(tmp_path.iterdir()) == []

    path = tmp_path / "post_log.sqlite3"
    _seed(path)
    before_bytes = path.read_bytes()
    before_mtime = path.stat().st_mtime_ns
    generate_report(path, now=NOW)
    assert path.read_bytes() == before_bytes
    assert path.stat().st_mtime_ns == before_mtime

    with pytest.raises(ReportError) as excinfo:
        generate_report(tmp_path)
    assert excinfo.value.code is ErrorCode.REPORT_SCHEMA_INVALID


def test_report_schema_validation(tmp_path: Path) -> None:
    empty_db = tmp_path / "empty.sqlite3"
    sqlite3.connect(empty_db).close()
    with pytest.raises(ReportError) as excinfo:
        generate_report(empty_db)
    assert excinfo.value.code is ErrorCode.REPORT_SCHEMA_INVALID

    wrong_columns = tmp_path / "wrong.sqlite3"
    conn = sqlite3.connect(wrong_columns)
    conn.execute("CREATE TABLE post_log (id INTEGER, channel TEXT)")
    conn.commit()
    conn.close()
    with pytest.raises(ReportError) as excinfo:
        generate_report(wrong_columns)
    assert excinfo.value.code is ErrorCode.REPORT_SCHEMA_INVALID

    future = tmp_path / "future.sqlite3"
    _seed(future)
    conn = sqlite3.connect(future)
    conn.execute("PRAGMA user_version = 99")
    conn.commit()
    conn.close()
    with pytest.raises(ReportError) as excinfo:
        generate_report(future)
    assert excinfo.value.code is ErrorCode.REPORT_SCHEMA_INVALID

    junk = tmp_path / "junk.sqlite3"
    junk.write_bytes(b"this is not a sqlite database at all")
    with pytest.raises(ReportError) as excinfo:
        generate_report(junk)
    assert excinfo.value.code in (
        ErrorCode.REPORT_QUERY_FAILED,
        ErrorCode.REPORT_SCHEMA_INVALID,
    )
    assert str(junk) not in str(excinfo.value)


def test_report_validation_errors(tmp_path: Path) -> None:
    path = tmp_path / "post_log.sqlite3"
    _seed(path)
    with pytest.raises(ReportError) as excinfo:
        generate_report(path, since="2026-02-01", until="2026-01-01")
    assert excinfo.value.code is ErrorCode.REPORT_INVALID_RANGE
    for bad_args in (
        {"since": "not-a-date"},
        {"until": ""},
        {"failure_limit": -1},
        {"failure_limit": 1001},
        {"failure_limit": True},
    ):
        with pytest.raises(ReportError) as excinfo:
            generate_report(path, **bad_args)  # type: ignore[arg-type]
        assert excinfo.value.code is ErrorCode.REPORT_INVALID_RANGE
    assert parse_time_bound("2026-01-15").hour == 0
    assert parse_time_bound("2026-01-15", end_of_day=True).hour == 23
    naive = parse_time_bound(datetime(2026, 1, 15, 10, 0))
    assert naive.tzinfo is not None


def test_report_works_while_postlog_connection_is_open(tmp_path: Path) -> None:
    path = tmp_path / "post_log.sqlite3"
    with PostLog(path) as log:
        log.record(
            channel="alerts",
            status="posted",
            content_hash="a" * 64,
            created_at=NOW - timedelta(hours=1),
        )
        report = generate_report(path, now=NOW)
        assert report.total == 1
