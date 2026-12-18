"""Persistent SQLite state for deduplication and rate limiting."""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import RateLimitPolicy
from .errors import ErrorCode, StorageError


def canonical_payload(payload: Mapping[str, Any]) -> bytes:
    """Serialize a payload deterministically for hashing and requests."""

    if not isinstance(payload, Mapping):
        raise TypeError("payload must be a mapping")
    try:
        return json.dumps(
            dict(payload),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise TypeError("payload must be JSON-serializable") from exc


def content_hash(payload: Mapping[str, Any]) -> str:
    """Return the SHA-256 content hash of a canonical webhook payload."""

    return hashlib.sha256(canonical_payload(payload)).hexdigest()


def compute_dedupe_key(
    channel: str,
    payload_hash: str,
    *,
    idempotency_key: str | None = None,
) -> str:
    """Derive a channel-scoped dedupe key from an idempotency key or content."""

    if idempotency_key is not None:
        material = b"idem\x00" + channel.encode("utf-8") + b"\x00" + idempotency_key.encode("utf-8")
    else:
        material = b"auto\x00" + channel.encode("utf-8") + b"\x00" + payload_hash.encode("ascii")
    return hashlib.sha256(material).hexdigest()


@dataclass(frozen=True)
class DedupeClaim:
    """Result of an atomic claim-before-post operation."""

    acquired: bool
    channel: str
    dedupe_key: str
    content_hash: str
    reason: str  # "new" | "reclaimed" | "in_flight" | "already_posted" | "key_conflict"
    existing_status: str | None = None
    expires_at: float | None = None


@dataclass(frozen=True)
class RateLimitDecision:
    """Result of an atomic rate-limit slot acquisition."""

    allowed: bool
    channel: str
    limit: int
    window_seconds: float
    remaining: int
    used: int
    retry_after: float | None = None


class SQLiteStateStore:
    """SQLite-backed dedupe claims and per-channel sliding-window limiter.

    All mutating operations use ``BEGIN IMMEDIATE`` so claims and rate-limit
    slots are serialized across threads and processes. Database errors are
    converted to ``StorageError`` without exposing SQLite messages or paths.
    """

    SCHEMA_VERSION = 1

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.path = str(path)
        self._clock = clock or time.time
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
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._init_schema()
        except (OSError, sqlite3.Error):
            raise StorageError(
                ErrorCode.STORAGE_ERROR,
                "Could not initialize the state store.",
            ) from None

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS dedupe_claims (
                        channel TEXT NOT NULL,
                        dedupe_key TEXT NOT NULL,
                        content_hash TEXT NOT NULL,
                        status TEXT NOT NULL CHECK (status IN ('claimed', 'posted', 'failed')),
                        created_at REAL NOT NULL,
                        expires_at REAL NOT NULL,
                        posted_at REAL,
                        failure_code TEXT,
                        PRIMARY KEY (channel, dedupe_key)
                    )
                    """
                )
                self._conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_dedupe_expires ON dedupe_claims(expires_at)"
                )
                self._conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS rate_limit_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        channel TEXT NOT NULL,
                        ts REAL NOT NULL
                    )
                    """
                )
                self._conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_rate_channel_ts "
                    "ON rate_limit_events(channel, ts)"
                )
                self._conn.execute("COMMIT")
            except sqlite3.Error:
                self._conn.execute("ROLLBACK")
                raise

    @contextmanager
    def _write_transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    @staticmethod
    def _storage_error(operation: str) -> StorageError:
        return StorageError(
            ErrorCode.STORAGE_ERROR,
            f"State store operation '{operation}' failed.",
        )

    @staticmethod
    def _validate_ttl(ttl_seconds: float) -> float:
        if (
            isinstance(ttl_seconds, bool)
            or not isinstance(ttl_seconds, (int, float))
            or not math.isfinite(float(ttl_seconds))
            or float(ttl_seconds) <= 0
        ):
            raise StorageError(
                ErrorCode.STORAGE_ERROR,
                "Deduplication TTL must be a positive finite number.",
            )
        return float(ttl_seconds)

    def _now(self, now: float | None) -> float:
        value = self._clock() if now is None else now
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise StorageError(ErrorCode.STORAGE_ERROR, "Clock returned an invalid timestamp.")
        return float(value)

    def claim_dedupe(
        self,
        channel: str,
        *,
        dedupe_key: str,
        content_hash_value: str,
        ttl_seconds: float,
        now: float | None = None,
    ) -> DedupeClaim:
        """Atomically claim a dedupe key before a webhook post.

        An active claim (``claimed`` or ``posted`` and not expired) blocks a
        second post. Expired or failed claims can be reclaimed. Reusing an
        active explicit idempotency key with a different content hash is
        reported as ``key_conflict`` and is not posted.
        """

        ttl = self._validate_ttl(ttl_seconds)
        timestamp = self._now(now)
        try:
            with self._write_transaction() as conn:
                row = conn.execute(
                    """
                    SELECT content_hash, status, expires_at
                    FROM dedupe_claims
                    WHERE channel = ? AND dedupe_key = ?
                    """,
                    (channel, dedupe_key),
                ).fetchone()
                if row is not None and row["status"] in ("claimed", "posted"):
                    expires_at = float(row["expires_at"])
                    if expires_at > timestamp:
                        if row["content_hash"] != content_hash_value:
                            return DedupeClaim(
                                acquired=False,
                                channel=channel,
                                dedupe_key=dedupe_key,
                                content_hash=content_hash_value,
                                reason="key_conflict",
                                existing_status=str(row["status"]),
                                expires_at=expires_at,
                            )
                        reason = "already_posted" if row["status"] == "posted" else "in_flight"
                        return DedupeClaim(
                            acquired=False,
                            channel=channel,
                            dedupe_key=dedupe_key,
                            content_hash=content_hash_value,
                            reason=reason,
                            existing_status=str(row["status"]),
                            expires_at=expires_at,
                        )
                expires_at = timestamp + ttl
                conn.execute(
                    """
                    INSERT INTO dedupe_claims (
                        channel, dedupe_key, content_hash, status,
                        created_at, expires_at, posted_at, failure_code
                    )
                    VALUES (?, ?, ?, 'claimed', ?, ?, NULL, NULL)
                    ON CONFLICT(channel, dedupe_key) DO UPDATE SET
                        content_hash = excluded.content_hash,
                        status = 'claimed',
                        created_at = excluded.created_at,
                        expires_at = excluded.expires_at,
                        posted_at = NULL,
                        failure_code = NULL
                    """,
                    (channel, dedupe_key, content_hash_value, timestamp, expires_at),
                )
                return DedupeClaim(
                    acquired=True,
                    channel=channel,
                    dedupe_key=dedupe_key,
                    content_hash=content_hash_value,
                    reason="new" if row is None else "reclaimed",
                    existing_status=str(row["status"]) if row is not None else None,
                    expires_at=expires_at,
                )
        except sqlite3.Error:
            raise self._storage_error("claim_dedupe") from None

    def finalize_dedupe_posted(
        self,
        channel: str,
        *,
        dedupe_key: str,
        content_hash_value: str,
        ttl_seconds: float,
        now: float | None = None,
    ) -> bool:
        """Mark a claimed key as posted if the same content still owns it."""

        ttl = self._validate_ttl(ttl_seconds)
        timestamp = self._now(now)
        try:
            with self._write_transaction() as conn:
                cursor = conn.execute(
                    """
                    UPDATE dedupe_claims
                    SET status = 'posted', posted_at = ?, expires_at = ?, failure_code = NULL
                    WHERE channel = ? AND dedupe_key = ? AND content_hash = ?
                      AND status = 'claimed'
                    """,
                    (timestamp, timestamp + ttl, channel, dedupe_key, content_hash_value),
                )
                return cursor.rowcount == 1
        except sqlite3.Error:
            raise self._storage_error("finalize_dedupe_posted") from None

    def release_dedupe_claim(
        self,
        channel: str,
        *,
        dedupe_key: str,
        content_hash_value: str,
        failure_code: str | None = None,
    ) -> bool:
        """Release a claimed key after a failed or rate-limited delivery."""

        try:
            with self._write_transaction() as conn:
                cursor = conn.execute(
                    """
                    UPDATE dedupe_claims
                    SET status = 'failed', failure_code = ?
                    WHERE channel = ? AND dedupe_key = ? AND content_hash = ?
                      AND status = 'claimed'
                    """,
                    (failure_code, channel, dedupe_key, content_hash_value),
                )
                return cursor.rowcount == 1
        except sqlite3.Error:
            raise self._storage_error("release_dedupe_claim") from None

    def acquire_rate_slot(
        self,
        channel: str,
        policy: RateLimitPolicy,
        *,
        now: float | None = None,
    ) -> RateLimitDecision:
        """Atomically acquire one per-channel sliding-window rate slot."""

        if not isinstance(policy, RateLimitPolicy):
            raise StorageError(ErrorCode.STORAGE_ERROR, "A valid rate-limit policy is required.")
        timestamp = self._now(now)
        window = policy.window_seconds
        cutoff = timestamp - window
        try:
            with self._write_transaction() as conn:
                conn.execute(
                    "DELETE FROM rate_limit_events WHERE channel = ? AND ts <= ?",
                    (channel, cutoff),
                )
                rows = conn.execute(
                    """
                    SELECT ts FROM rate_limit_events
                    WHERE channel = ? AND ts > ?
                    ORDER BY ts ASC
                    """,
                    (channel, cutoff),
                ).fetchall()
                used = len(rows)
                if used >= policy.max_posts:
                    oldest = float(rows[0]["ts"])
                    retry_after = max(0.0, oldest + window - timestamp)
                    return RateLimitDecision(
                        allowed=False,
                        channel=channel,
                        limit=policy.max_posts,
                        window_seconds=window,
                        remaining=0,
                        used=used,
                        retry_after=retry_after,
                    )
                conn.execute(
                    "INSERT INTO rate_limit_events (channel, ts) VALUES (?, ?)",
                    (channel, timestamp),
                )
                used += 1
                return RateLimitDecision(
                    allowed=True,
                    channel=channel,
                    limit=policy.max_posts,
                    window_seconds=window,
                    remaining=max(0, policy.max_posts - used),
                    used=used,
                    retry_after=None,
                )
        except sqlite3.Error:
            raise self._storage_error("acquire_rate_slot") from None

    def prune(
        self,
        *,
        now: float | None = None,
        failed_retention_seconds: float = 3600.0,
        rate_retention_seconds: float = 86400.0,
    ) -> dict[str, int]:
        """Remove expired dedupe claims and old rate events."""

        timestamp = self._now(now)
        for label, value in (
            ("failed_retention_seconds", failed_retention_seconds),
            ("rate_retention_seconds", rate_retention_seconds),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                or float(value) < 0
            ):
                raise StorageError(
                    ErrorCode.STORAGE_ERROR,
                    f"{label} must be a non-negative finite number.",
                )
        try:
            with self._write_transaction() as conn:
                dedupe_cursor = conn.execute(
                    """
                    DELETE FROM dedupe_claims
                    WHERE expires_at <= ?
                       OR (status = 'failed' AND created_at <= ?)
                    """,
                    (timestamp, timestamp - float(failed_retention_seconds)),
                )
                rate_cursor = conn.execute(
                    "DELETE FROM rate_limit_events WHERE ts <= ?",
                    (timestamp - float(rate_retention_seconds),),
                )
                return {
                    "dedupe_claims_deleted": max(0, dedupe_cursor.rowcount),
                    "rate_limit_events_deleted": max(0, rate_cursor.rowcount),
                }
        except sqlite3.Error:
            raise self._storage_error("prune") from None

    def close(self) -> None:
        with self._lock, suppress(sqlite3.Error):
            self._conn.close()

    def __enter__(self) -> SQLiteStateStore:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return (
            "SQLiteStateStore(path=<local>)"
            if self.path != ":memory:"
            else "SQLiteStateStore(:memory:)"
        )
