"""Read-only post-log reporting for operators."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .errors import ErrorCode, ReportError
from .postlog import POST_LOG_SCHEMA_VERSION, to_utc_iso

_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REQUIRED_COLUMNS = frozenset(
    {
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
)


def parse_time_bound(raw: str | datetime, *, end_of_day: bool = False) -> datetime:
    """Parse an ISO-8601 time bound or date-only value into UTC."""

    if isinstance(raw, datetime):
        parsed = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise ReportError(ErrorCode.REPORT_INVALID_RANGE, "Time bound is empty.")
        if _DATE_ONLY_RE.fullmatch(text):
            suffix = "T23:59:59.999999+00:00" if end_of_day else "T00:00:00+00:00"
            try:
                parsed = datetime.fromisoformat(text + suffix)
            except ValueError:
                raise ReportError(
                    ErrorCode.REPORT_INVALID_RANGE,
                    "Time bound is not a valid date.",
                ) from None
        else:
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                raise ReportError(
                    ErrorCode.REPORT_INVALID_RANGE,
                    "Time bound is not a valid ISO-8601 datetime.",
                ) from None
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
    else:
        raise ReportError(ErrorCode.REPORT_INVALID_RANGE, "Time bound must be a string or datetime.")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


@dataclass(frozen=True)
class FailureSample:
    """A compact failure or local-suppression record for reporting."""

    created_at: str
    channel: str
    status: str
    error_code: str | None
    http_status: int | None
    attempts: int
    retry_after: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "created_at": self.created_at,
            "channel": self.channel,
            "status": self.status,
            "error_code": self.error_code,
            "http_status": self.http_status,
            "attempts": self.attempts,
            "retry_after": self.retry_after,
        }


@dataclass(frozen=True)
class PostLogReport:
    """Aggregated read-only report. It contains metadata only, never payloads."""

    generated_at: str
    schema_version: int
    since: str | None
    until: str | None
    total: int
    by_status: dict[str, int]
    by_channel: dict[str, int]
    by_error_code: dict[str, int]
    oldest: str | None
    newest: str | None
    recent_failures: tuple[FailureSample, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "schema_version": self.schema_version,
            "filters": {"since": self.since, "until": self.until},
            "total": self.total,
            "by_status": dict(self.by_status),
            "by_channel": dict(self.by_channel),
            "by_error_code": dict(self.by_error_code),
            "oldest": self.oldest,
            "newest": self.newest,
            "recent_failures": [item.to_dict() for item in self.recent_failures],
        }


def _validate_readonly_schema(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'post_log'"
        ).fetchone()
        if row is None:
            raise ReportError(
                ErrorCode.REPORT_SCHEMA_INVALID,
                "Database does not contain a post_log table.",
            )
        columns = {
            str(info[1]) for info in conn.execute("PRAGMA table_info(post_log)").fetchall()
        }
        if not _REQUIRED_COLUMNS.issubset(columns):
            raise ReportError(
                ErrorCode.REPORT_SCHEMA_INVALID,
                "Database post_log table has an incompatible schema.",
            )
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version > POST_LOG_SCHEMA_VERSION:
            raise ReportError(
                ErrorCode.REPORT_SCHEMA_INVALID,
                "Database post_log schema version is newer than this tool supports.",
            )
        return version if version > 0 else POST_LOG_SCHEMA_VERSION
    except sqlite3.Error:
        raise ReportError(
            ErrorCode.REPORT_QUERY_FAILED,
            "Could not inspect the post-log database schema.",
        ) from None


def _open_readonly(path: Path) -> sqlite3.Connection:
    if not path.exists():
        raise ReportError(
            ErrorCode.REPORT_DB_MISSING,
            "Post-log database not found.",
        )
    if not path.is_file():
        raise ReportError(
            ErrorCode.REPORT_SCHEMA_INVALID,
            "Post-log database path is not a file.",
        )
    uri = "file:" + quote(str(path.resolve()), safe="/") + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn
    except sqlite3.Error:
        raise ReportError(
            ErrorCode.REPORT_QUERY_FAILED,
            "Could not open the post-log database read-only.",
        ) from None


def _query_report(
    conn: sqlite3.Connection,
    *,
    since: datetime | None,
    until: datetime | None,
    failure_limit: int,
) -> tuple[
    int,
    int,
    str | None,
    str | None,
    dict[str, int],
    dict[str, int],
    dict[str, int],
    list[FailureSample],
]:
    clauses: list[str] = []
    params: list[Any] = []
    if since is not None:
        clauses.append("created_at >= ?")
        params.append(to_utc_iso(since))
    if until is not None:
        clauses.append("created_at <= ?")
        params.append(to_utc_iso(until))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""

    schema_version = _validate_readonly_schema(conn)
    summary = conn.execute(
        f"SELECT COUNT(*) AS total, MIN(created_at) AS oldest, MAX(created_at) AS newest "
        f"FROM post_log{where}",
        params,
    ).fetchone()
    total = int(summary["total"])
    oldest = summary["oldest"]
    newest = summary["newest"]

    by_status = {
        str(row["status"]): int(row["n"])
        for row in conn.execute(
            f"SELECT status, COUNT(*) AS n FROM post_log{where} GROUP BY status ORDER BY status",
            params,
        ).fetchall()
    }
    by_channel = {
        str(row["channel"]): int(row["n"])
        for row in conn.execute(
            f"SELECT channel, COUNT(*) AS n FROM post_log{where} "
            f"GROUP BY channel ORDER BY channel",
            params,
        ).fetchall()
    }
    error_clauses = [*clauses, "error_code IS NOT NULL"]
    error_where = " WHERE " + " AND ".join(error_clauses)
    by_error_code = {
        str(row["error_code"]): int(row["n"])
        for row in conn.execute(
            f"SELECT error_code, COUNT(*) AS n FROM post_log{error_where} "
            f"GROUP BY error_code ORDER BY error_code",
            params,
        ).fetchall()
    }
    failure_clauses = [*clauses, "status IN ('failed', 'rate_limited')"]
    failure_where = " WHERE " + " AND ".join(failure_clauses)
    failures = [
        FailureSample(
            created_at=str(row["created_at"]),
            channel=str(row["channel"]),
            status=str(row["status"]),
            error_code=str(row["error_code"]) if row["error_code"] is not None else None,
            http_status=int(row["http_status"]) if row["http_status"] is not None else None,
            attempts=int(row["attempts"]),
            retry_after=float(row["retry_after"]) if row["retry_after"] is not None else None,
        )
        for row in conn.execute(
            f"SELECT created_at, channel, status, error_code, http_status, attempts, retry_after "
            f"FROM post_log{failure_where} "
            f"ORDER BY created_at DESC, id DESC LIMIT ?",
            [*params, failure_limit],
        ).fetchall()
    ]
    return schema_version, total, oldest, newest, by_status, by_channel, by_error_code, failures


def generate_report(
    db_path: str | Path,
    *,
    since: str | datetime | None = None,
    until: str | datetime | None = None,
    failure_limit: int = 10,
    now: datetime | None = None,
) -> PostLogReport:
    """Open a post log read-only and return aggregate reporting data."""

    if isinstance(failure_limit, bool) or not isinstance(failure_limit, int) or failure_limit < 0:
        raise ReportError(
            ErrorCode.REPORT_INVALID_RANGE,
            "failure_limit must be a non-negative integer.",
        )
    if failure_limit > 1000:
        raise ReportError(ErrorCode.REPORT_INVALID_RANGE, "failure_limit must be <= 1000.")
    since_dt = parse_time_bound(since, end_of_day=False) if since is not None else None
    until_dt = parse_time_bound(until, end_of_day=True) if until is not None else None
    if since_dt is not None and until_dt is not None and since_dt > until_dt:
        raise ReportError(
            ErrorCode.REPORT_INVALID_RANGE,
            "The since bound must not be after the until bound.",
        )
    generated_at = now if now is not None else datetime.now(UTC)
    if generated_at.tzinfo is None or generated_at.utcoffset() is None:
        generated_at = generated_at.replace(tzinfo=UTC)
    generated_at = generated_at.astimezone(UTC)
    conn = _open_readonly(Path(db_path))
    try:
        (
            schema_version,
            total,
            oldest,
            newest,
            by_status,
            by_channel,
            by_error_code,
            failures,
        ) = _query_report(
            conn,
            since=since_dt,
            until=until_dt,
            failure_limit=failure_limit,
        )
        return PostLogReport(
            generated_at=to_utc_iso(generated_at),
            schema_version=schema_version,
            since=to_utc_iso(since_dt) if since_dt is not None else None,
            until=to_utc_iso(until_dt) if until_dt is not None else None,
            total=total,
            by_status=by_status,
            by_channel=by_channel,
            by_error_code=by_error_code,
            oldest=str(oldest) if oldest is not None else None,
            newest=str(newest) if newest is not None else None,
            recent_failures=tuple(failures),
        )
    except sqlite3.Error:
        raise ReportError(
            ErrorCode.REPORT_QUERY_FAILED,
            "Read-only post-log report query failed.",
        ) from None
    finally:
        conn.close()


def format_report_text(report: PostLogReport) -> str:
    """Render a concise human-readable report."""

    lines = [
        f"Post-log report generated at {report.generated_at}",
        f"Schema version: {report.schema_version}",
        f"Filters: since={report.since or 'none'} until={report.until or 'none'}",
        f"Total rows: {report.total}",
        f"Oldest: {report.oldest or 'n/a'}  Newest: {report.newest or 'n/a'}",
        "",
        "By status:",
    ]
    if report.by_status:
        lines.extend(f"  {key}: {value}" for key, value in report.by_status.items())
    else:
        lines.append("  (none)")
    lines.append("By channel:")
    if report.by_channel:
        lines.extend(f"  {key}: {value}" for key, value in report.by_channel.items())
    else:
        lines.append("  (none)")
    lines.append("By error code:")
    if report.by_error_code:
        lines.extend(f"  {key}: {value}" for key, value in report.by_error_code.items())
    else:
        lines.append("  (none)")
    lines.append("Recent failures and local suppressions:")
    if report.recent_failures:
        for failure in report.recent_failures:
            lines.append(
                f"  {failure.created_at}  channel={failure.channel}  status={failure.status}  "
                f"error_code={failure.error_code or 'none'}  http_status={failure.http_status}  "
                f"attempts={failure.attempts}"
            )
    else:
        lines.append("  (none)")
    return "\n".join(lines)


def format_report_json(report: PostLogReport) -> str:
    """Render a deterministic JSON report without payload content."""

    return json.dumps(report.to_dict(), indent=2, sort_keys=True) + "\n"


__all__ = [
    "FailureSample",
    "PostLogReport",
    "format_report_json",
    "format_report_text",
    "generate_report",
    "parse_time_bound",
]
