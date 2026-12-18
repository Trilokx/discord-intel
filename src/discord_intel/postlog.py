"""SQLite post log for delivery outcomes, retention, and reporting."""

from __future__ import annotations

import math
import os
import sqlite3
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .errors import ErrorCode, StorageError

POST_STATUSES = ("posted", "failed", "duplicate", "rate_limited")
POST_LOG_SCHEMA_VERSION = 1


def utc_now(clock: Callable[[], datetime] | None = None) -> datetime:
    """Return the current timezone-aware UTC time or a clock validation result."""

    value = clock() if clock is not None else datetime.now(UTC)
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise StorageError(
            ErrorCode.STORAGE_ERROR,
            "Post-log clock must return a timezone-aware datetime.",
        )
    return value.astimezone(UTC)


def to_utc_iso(value: datetime) -> str:
    """Format a datetime as a fixed-width UTC ISO-8601 string."""

    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise StorageError(ErrorCode.STORAGE_ERROR, "Timestamp must be timezone-aware.")
    normalized = value.astimezone(UTC)
    return normalized.strftime("%Y-%m-%dT%H:%M:%S.") + f"{normalized.microsecond:06d}Z"


@dataclass(frozen=True)
class PostLogEntry:
    """A stored delivery outcome. Payload content is never stored."""

    id: int
    created_at: str
    channel: str
    status: str
    content_hash: str
    dedupe_key: str | None
    http_status: int | None
    attempts: int
    duration_ms: float | None
    error_code: str | None
    retry_after: float | None


class PostLog:
    """Append-only local post log with retention cleanup."""

    SCHEMA_VERSION = POST_LOG_SCHEMA_VERSION

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.path = str(path)
        self._clock = clock
        self._lock = threading.RLock()
        try:
            if self.path != ":memory:":
                Path(self.path).expanduser().parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(
                self.path,
                timeout=5.0,
                isolation_level=None,
                check_same_thread=False,
            )
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA busy_timeout = 5000")
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")
                self._conn.execute("PRAGMA synchronous = NORMAL")
            self._init_schema()
        except (OSError, sqlite3.Error):
            raise StorageError(
                ErrorCode.STORAGE_ERROR,
                "Could not initialize the post log.",
            ) from None

    def _init_schema(self) -> None:
        with self._lock:
            version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
            if version > self.SCHEMA_VERSION:
                raise sqlite3.DatabaseError("unsupported post-log schema version")
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS post_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        created_at TEXT NOT NULL,
                        channel TEXT NOT NULL,
                        status TEXT NOT NULL
                            CHECK (status IN ('posted', 'failed', 'duplicate', 'rate_limited')),
                        content_hash TEXT NOT NULL,
                        dedupe_key TEXT,
                        http_status INTEGER,
                        attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
                        duration_ms REAL,
                        error_code TEXT,
                        retry_after REAL
                    )
                    """
                )
                self._conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_post_log_created_at ON post_log(created_at)"
                )
                self._conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_post_log_channel_status "
                    "ON post_log(channel, status)"
                )
                if version == 0:
                    self._conn.execute(f"PRAGMA user_version = {self.SCHEMA_VERSION}")
                self._conn.execute("COMMIT")
            except sqlite3.Error:
                self._conn.execute("ROLLBACK")
                raise

    def record(
        self,
        *,
        channel: str,
        status: str,
        content_hash: str,
        dedupe_key: str | None = None,
        http_status: int | None = None,
        attempts: int = 0,
        duration_ms: float | None = None,
        error_code: str | None = None,
        retry_after: float | None = None,
        created_at: datetime | None = None,
    ) -> int:
        """Append a delivery outcome and return its row id."""

        if not isinstance(channel, str) or not channel.strip():
            raise StorageError(ErrorCode.STORAGE_ERROR, "Post-log channel must be a non-empty string.")
        if status not in POST_STATUSES:
            raise StorageError(ErrorCode.STORAGE_ERROR, "Post-log status is invalid.")
        if not isinstance(content_hash, str) or not content_hash:
            raise StorageError(ErrorCode.STORAGE_ERROR, "Post-log content hash is required.")
        if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
            raise StorageError(
                ErrorCode.STORAGE_ERROR,
                "Post-log attempts must be a non-negative integer.",
            )
        if duration_ms is not None and (
            isinstance(duration_ms, bool)
            or not isinstance(duration_ms, (int, float))
            or not math.isfinite(float(duration_ms))
        ):
            raise StorageError(ErrorCode.STORAGE_ERROR, "Post-log duration must be finite.")
        if retry_after is not None and (
            isinstance(retry_after, bool)
            or not isinstance(retry_after, (int, float))
            or not math.isfinite(float(retry_after))
        ):
            raise StorageError(ErrorCode.STORAGE_ERROR, "Post-log retry_after must be finite.")
        timestamp = to_utc_iso(utc_now(self._clock) if created_at is None else created_at)
        try:
            with self._lock:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    cursor = self._conn.execute(
                        """
                        INSERT INTO post_log (
                            created_at, channel, status, content_hash, dedupe_key,
                            http_status, attempts, duration_ms, error_code, retry_after
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            timestamp,
                            channel,
                            status,
                            content_hash,
                            dedupe_key,
                            http_status,
                            attempts,
                            duration_ms,
                            error_code,
                            retry_after,
                        ),
                    )
                    self._conn.execute("COMMIT")
                    return int(cursor.lastrowid)
                except BaseException:
                    self._conn.execute("ROLLBACK")
                    raise
        except sqlite3.Error:
            raise StorageError(
                ErrorCode.STORAGE_ERROR,
                "Post-log write failed.",
            ) from None

    def prune(
        self,
        retention_days: float,
        *,
        now: datetime | None = None,
    ) -> int:
        """Delete rows older than ``retention_days`` and return the row count."""

        if (
            isinstance(retention_days, bool)
            or not isinstance(retention_days, (int, float))
            or not math.isfinite(float(retention_days))
            or float(retention_days) < 0
        ):
            raise StorageError(
                ErrorCode.STORAGE_ERROR,
                "Retention days must be a non-negative finite number.",
            )
        current = utc_now(self._clock) if now is None else now
        cutoff = to_utc_iso(current - timedelta(days=float(retention_days)))
        try:
            with self._lock:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    cursor = self._conn.execute(
                        "DELETE FROM post_log WHERE created_at < ?",
                        (cutoff,),
                    )
                    self._conn.execute("COMMIT")
                    return max(0, cursor.rowcount)
                except BaseException:
                    self._conn.execute("ROLLBACK")
                    raise
        except sqlite3.Error:
            raise StorageError(
                ErrorCode.STORAGE_ERROR,
                "Post-log prune failed.",
            ) from None

    def count(self) -> int:
        """Return the total number of post-log rows (for maintenance checks)."""

        try:
            with self._lock:
                row = self._conn.execute("SELECT COUNT(*) AS n FROM post_log").fetchone()
                return int(row["n"])
        except sqlite3.Error:
            raise StorageError(ErrorCode.STORAGE_ERROR, "Post-log read failed.") from None

    def close(self) -> None:
        with self._lock, suppress(sqlite3.Error):
            self._conn.close()

    def __enter__(self) -> PostLog:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return "PostLog(path=<local>)" if self.path != ":memory:" else "PostLog(:memory:)"
