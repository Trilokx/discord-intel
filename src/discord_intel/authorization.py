"""Fail-closed authorization primitives for optional commands.

This module provides a role/user allowlist check, initiator-bound single-use
confirmations, and a persistent SQLite audit log. It intentionally contains no
built-in commands and no built-in side effects.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, TypeVar

from .errors import AuthorizationDenied, AuthorizationError, ErrorCode
from .postlog import to_utc_iso

_SNOWFLAKE_RE = re.compile(r"^[0-9]{17,20}$")
_COMMAND_RE = re.compile(r"^[a-z0-9][a-z0-9_.:-]{0,63}$")
_ACTION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
_AUDIT_DETAIL_LIMIT = 200
_T = TypeVar("_T")


class AuthReason(StrEnum):
    """Reason codes for authorization decisions."""

    ALLOWED_ROLE = "allowed_role"
    ALLOWED_USER = "allowed_user"
    NO_POLICY = "no_policy"
    NO_COMMANDS = "no_commands"
    COMMAND_NOT_ALLOWED = "command_not_allowed"
    ACTOR_MISSING = "actor_missing"
    BOT_ACTOR = "bot_actor"
    ACTOR_NOT_ALLOWED = "actor_not_allowed"


def _normalize_command(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    if not _COMMAND_RE.fullmatch(normalized):
        return None
    return normalized


def _normalize_action(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not _ACTION_RE.fullmatch(candidate):
        return None
    return candidate


def _is_snowflake(value: Any) -> bool:
    return isinstance(value, str) and bool(_SNOWFLAKE_RE.fullmatch(value))


def _parse_id_allowlist(raw: str, label: str) -> frozenset[str]:
    ids: set[str] = set()
    for piece in raw.split(","):
        candidate = piece.strip()
        if not candidate:
            continue
        if not _is_snowflake(candidate):
            raise AuthorizationError(
                ErrorCode.AUTH_CONFIG_INVALID,
                f"{label} contains an invalid ID.",
            )
        ids.add(candidate)
    return frozenset(ids)


def _parse_command_allowlist(raw: str) -> frozenset[str]:
    commands: set[str] = set()
    for piece in raw.split(","):
        candidate = piece.strip()
        if not candidate:
            continue
        normalized = _normalize_command(candidate)
        if normalized is None:
            raise AuthorizationError(
                ErrorCode.AUTH_CONFIG_INVALID,
                "Command allowlist contains an invalid command name.",
            )
        commands.add(normalized)
    return frozenset(commands)


@dataclass(frozen=True, repr=False)
class AuthorizationPolicy:
    """Explicit allowlists. Empty allowlists deny everything (fail-closed)."""

    allowed_role_ids: frozenset[str] = frozenset()
    allowed_user_ids: frozenset[str] = frozenset()
    allowed_commands: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        roles: set[str] = set()
        for value in self.allowed_role_ids:
            candidate = str(value) if isinstance(value, int) and not isinstance(value, bool) else value
            if not _is_snowflake(candidate):
                raise AuthorizationError(
                    ErrorCode.AUTH_CONFIG_INVALID,
                    "Authorization role allowlist contains an invalid ID.",
                )
            roles.add(candidate)
        users: set[str] = set()
        for value in self.allowed_user_ids:
            candidate = str(value) if isinstance(value, int) and not isinstance(value, bool) else value
            if not _is_snowflake(candidate):
                raise AuthorizationError(
                    ErrorCode.AUTH_CONFIG_INVALID,
                    "Authorization user allowlist contains an invalid ID.",
                )
            users.add(candidate)
        commands: set[str] = set()
        for value in self.allowed_commands:
            normalized = _normalize_command(value)
            if normalized is None:
                raise AuthorizationError(
                    ErrorCode.AUTH_CONFIG_INVALID,
                    "Authorization command allowlist contains an invalid command name.",
                )
            commands.add(normalized)
        object.__setattr__(self, "allowed_role_ids", frozenset(roles))
        object.__setattr__(self, "allowed_user_ids", frozenset(users))
        object.__setattr__(self, "allowed_commands", frozenset(commands))

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AuthorizationPolicy:
        """Load allowlists from the environment; malformed config raises."""

        source = os.environ if env is None else env
        roles = _parse_id_allowlist(
            source.get("DISCORD_INTEL_AUTH_ROLE_IDS") or "",
            "DISCORD_INTEL_AUTH_ROLE_IDS",
        )
        users = _parse_id_allowlist(
            source.get("DISCORD_INTEL_AUTH_USER_IDS") or "",
            "DISCORD_INTEL_AUTH_USER_IDS",
        )
        commands = _parse_command_allowlist(source.get("DISCORD_INTEL_AUTH_COMMANDS") or "")
        return cls(
            allowed_role_ids=roles,
            allowed_user_ids=users,
            allowed_commands=commands,
        )

    def __repr__(self) -> str:
        return (
            "AuthorizationPolicy("
            f"role_count={len(self.allowed_role_ids)}, "
            f"user_count={len(self.allowed_user_ids)}, "
            f"allowed_commands={tuple(sorted(self.allowed_commands))!r})"
        )


@dataclass(frozen=True)
class Actor:
    """The acting user and role IDs supplied by an integration layer."""

    user_id: str
    role_ids: tuple[str, ...] = ()
    is_bot: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "user_id",
            str(self.user_id) if self.user_id is not None else "",
        )
        raw_roles: Any = self.role_ids
        if raw_roles is None:
            roles: tuple[str, ...] = ()
        elif isinstance(raw_roles, (str, bytes)):
            roles = (str(raw_roles),)
        else:
            try:
                roles = tuple(str(role) for role in raw_roles if role is not None)
            except TypeError:
                roles = ()
        object.__setattr__(self, "role_ids", roles)
        object.__setattr__(self, "is_bot", bool(self.is_bot))


@dataclass(frozen=True)
class AuthorizationDecision:
    """A fail-closed authorization result."""

    allowed: bool
    reason: AuthReason

    def __bool__(self) -> bool:
        return self.allowed


class Authorizer:
    """Check an actor and command against an explicit policy."""

    def __init__(self, policy: AuthorizationPolicy | None = None) -> None:
        if policy is not None and not isinstance(policy, AuthorizationPolicy):
            raise AuthorizationError(
                ErrorCode.AUTH_CONFIG_INVALID,
                "policy must be an AuthorizationPolicy or None.",
            )
        self.policy = policy

    def authorize(self, actor: Actor | None, command: str) -> AuthorizationDecision:
        policy = self.policy
        if policy is None or (
            not policy.allowed_role_ids and not policy.allowed_user_ids
        ):
            return AuthorizationDecision(False, AuthReason.NO_POLICY)
        if not policy.allowed_commands:
            return AuthorizationDecision(False, AuthReason.NO_COMMANDS)
        normalized_command = _normalize_command(command)
        if normalized_command is None or normalized_command not in policy.allowed_commands:
            return AuthorizationDecision(False, AuthReason.COMMAND_NOT_ALLOWED)
        if not isinstance(actor, Actor):
            return AuthorizationDecision(False, AuthReason.ACTOR_MISSING)
        if actor.is_bot:
            return AuthorizationDecision(False, AuthReason.BOT_ACTOR)
        if not actor.user_id:
            return AuthorizationDecision(False, AuthReason.ACTOR_MISSING)
        if not _is_snowflake(actor.user_id):
            return AuthorizationDecision(False, AuthReason.ACTOR_NOT_ALLOWED)
        if actor.user_id in policy.allowed_user_ids:
            return AuthorizationDecision(True, AuthReason.ALLOWED_USER)
        if any(role in policy.allowed_role_ids for role in actor.role_ids):
            return AuthorizationDecision(True, AuthReason.ALLOWED_ROLE)
        return AuthorizationDecision(False, AuthReason.ACTOR_NOT_ALLOWED)

    def __repr__(self) -> str:
        return f"Authorizer(policy={self.policy!r})"


@dataclass(frozen=True)
class AuditRecord:
    """An audit event. Never contains confirmation tokens or payload bodies."""

    created_at: str
    event: str
    actor_id: str | None
    command: str | None
    action: str | None
    outcome: str
    reason_code: str | None = None
    confirmation_id: str | None = None
    detail: str | None = None
    id: int | None = None


@dataclass(frozen=True)
class PendingConfirmation:
    """Stored confirmation record containing only a token hash."""

    id: str
    token_hash: str
    initiator_id: str
    command: str
    action: str
    created_at: float
    expires_at: float
    used_at: float | None = None


@dataclass(frozen=True, repr=False)
class ConfirmationChallenge:
    """A single-use confirmation token returned to the initiating actor."""

    confirmation_id: str
    token: str = field(repr=False)
    command: str
    action: str
    expires_at: float
    summary: str | None = None

    def __repr__(self) -> str:
        return (
            f"ConfirmationChallenge(confirmation_id={self.confirmation_id!r}, "
            f"token='[REDACTED_TOKEN]', command={self.command!r}, action={self.action!r}, "
            f"expires_at={self.expires_at!r})"
        )

    __str__ = __repr__


@dataclass(frozen=True)
class ConfirmationReceipt:
    """Proof that a confirmation was consumed and bound to its initiator."""

    confirmation_id: str
    actor_id: str
    command: str
    action: str
    confirmed_at: float
    expires_at: float


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _audit_actor_id(actor: Actor | None) -> str | None:
    if isinstance(actor, Actor) and _is_snowflake(actor.user_id):
        return actor.user_id
    return None


def _audit_command(command: Any) -> str | None:
    return _normalize_command(command)


def _audit_action(action: Any) -> str | None:
    return _normalize_action(action)


class SQLiteAuthorizationStore:
    """SQLite store for pending confirmations and the audit log."""

    SCHEMA_VERSION = 1

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = str(path)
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
            raise AuthorizationError(
                ErrorCode.AUTH_STORE_ERROR,
                "Could not initialize the authorization store.",
            ) from None

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS confirmations (
                        id TEXT PRIMARY KEY,
                        token_hash TEXT NOT NULL UNIQUE,
                        initiator_id TEXT NOT NULL,
                        command TEXT NOT NULL,
                        action TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        expires_at REAL NOT NULL,
                        used_at REAL,
                        CHECK (used_at IS NULL OR used_at >= created_at)
                    )
                    """
                )
                self._conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_confirmations_expires "
                    "ON confirmations(expires_at)"
                )
                self._conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS audit_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        created_at TEXT NOT NULL,
                        event TEXT NOT NULL,
                        actor_id TEXT,
                        command TEXT,
                        action TEXT,
                        outcome TEXT NOT NULL,
                        reason_code TEXT,
                        confirmation_id TEXT,
                        detail TEXT
                    )
                    """
                )
                self._conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_audit_created_at ON audit_log(created_at)"
                )
                self._conn.execute("COMMIT")
            except sqlite3.Error:
                self._conn.execute("ROLLBACK")
                raise

    @staticmethod
    def _store_error(operation: str) -> AuthorizationError:
        return AuthorizationError(
            ErrorCode.AUTH_STORE_ERROR,
            f"Authorization store operation '{operation}' failed.",
        )

    @staticmethod
    def _insert_audit(conn: sqlite3.Connection, audit: AuditRecord) -> int:
        detail = audit.detail
        if isinstance(detail, str):
            detail = detail[:_AUDIT_DETAIL_LIMIT]
        cursor = conn.execute(
            """
            INSERT INTO audit_log (
                created_at, event, actor_id, command, action, outcome,
                reason_code, confirmation_id, detail
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                audit.created_at,
                audit.event,
                audit.actor_id,
                audit.command,
                audit.action,
                audit.outcome,
                audit.reason_code,
                audit.confirmation_id,
                detail,
            ),
        )
        return int(cursor.lastrowid)

    def create_confirmation(self, pending: PendingConfirmation, audit: AuditRecord) -> None:
        """Store a pending confirmation and its request audit atomically."""

        try:
            with self._lock:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    self._conn.execute(
                        """
                        INSERT INTO confirmations (
                            id, token_hash, initiator_id, command, action,
                            created_at, expires_at, used_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, NULL)
                        """,
                        (
                            pending.id,
                            pending.token_hash,
                            pending.initiator_id,
                            pending.command,
                            pending.action,
                            pending.created_at,
                            pending.expires_at,
                        ),
                    )
                    self._insert_audit(self._conn, audit)
                    self._conn.execute("COMMIT")
                except BaseException:
                    self._conn.execute("ROLLBACK")
                    raise
        except sqlite3.Error:
            raise self._store_error("create_confirmation") from None

    def get_confirmation(self, token_hash: str) -> PendingConfirmation | None:
        """Look up a confirmation by token hash."""

        try:
            with self._lock:
                row = self._conn.execute(
                    """
                    SELECT id, token_hash, initiator_id, command, action,
                           created_at, expires_at, used_at
                    FROM confirmations WHERE token_hash = ?
                    """,
                    (token_hash,),
                ).fetchone()
                if row is None:
                    return None
                return PendingConfirmation(
                    id=str(row["id"]),
                    token_hash=str(row["token_hash"]),
                    initiator_id=str(row["initiator_id"]),
                    command=str(row["command"]),
                    action=str(row["action"]),
                    created_at=float(row["created_at"]),
                    expires_at=float(row["expires_at"]),
                    used_at=float(row["used_at"]) if row["used_at"] is not None else None,
                )
        except sqlite3.Error:
            raise self._store_error("get_confirmation") from None

    def mark_confirmation_used(
        self,
        confirmation_id: str,
        *,
        actor_id: str,
        command: str,
        action: str,
        now: float,
        audit: AuditRecord,
    ) -> bool:
        """Atomically consume a confirmation and record its audit event."""

        try:
            with self._lock:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    cursor = self._conn.execute(
                        """
                        UPDATE confirmations
                        SET used_at = ?
                        WHERE id = ? AND initiator_id = ? AND command = ? AND action = ?
                          AND used_at IS NULL AND expires_at > ?
                        """,
                        (now, confirmation_id, actor_id, command, action, now),
                    )
                    if cursor.rowcount != 1:
                        self._conn.execute("ROLLBACK")
                        return False
                    self._insert_audit(self._conn, audit)
                    self._conn.execute("COMMIT")
                    return True
                except BaseException:
                    self._conn.execute("ROLLBACK")
                    raise
        except sqlite3.Error:
            raise self._store_error("mark_confirmation_used") from None

    def record_audit(self, audit: AuditRecord) -> int:
        """Append an audit event."""

        try:
            with self._lock:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    row_id = self._insert_audit(self._conn, audit)
                    self._conn.execute("COMMIT")
                    return row_id
                except BaseException:
                    self._conn.execute("ROLLBACK")
                    raise
        except sqlite3.Error:
            raise self._store_error("record_audit") from None

    def recent_audit(self, limit: int = 50) -> tuple[AuditRecord, ...]:
        """Return the newest audit events first."""

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise AuthorizationError(
                ErrorCode.AUTH_INVALID_REQUEST,
                "Audit limit must be between 1 and 1000.",
            )
        try:
            with self._lock:
                rows = self._conn.execute(
                    """
                    SELECT id, created_at, event, actor_id, command, action,
                           outcome, reason_code, confirmation_id, detail
                    FROM audit_log ORDER BY id DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                return tuple(
                    AuditRecord(
                        id=int(row["id"]),
                        created_at=str(row["created_at"]),
                        event=str(row["event"]),
                        actor_id=str(row["actor_id"]) if row["actor_id"] is not None else None,
                        command=str(row["command"]) if row["command"] is not None else None,
                        action=str(row["action"]) if row["action"] is not None else None,
                        outcome=str(row["outcome"]),
                        reason_code=(
                            str(row["reason_code"]) if row["reason_code"] is not None else None
                        ),
                        confirmation_id=(
                            str(row["confirmation_id"])
                            if row["confirmation_id"] is not None
                            else None
                        ),
                        detail=str(row["detail"]) if row["detail"] is not None else None,
                    )
                    for row in rows
                )
        except sqlite3.Error:
            raise self._store_error("recent_audit") from None

    def prune(
        self,
        now: float,
        *,
        confirmation_grace_seconds: float = 86400.0,
        audit_max_age_seconds: float | None = None,
    ) -> dict[str, int]:
        """Remove old confirmation records and optionally old audit rows."""

        if isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(now):
            raise AuthorizationError(
                ErrorCode.AUTH_INVALID_REQUEST,
                "Prune time must be finite.",
            )
        values = [confirmation_grace_seconds]
        if audit_max_age_seconds is not None:
            values.append(audit_max_age_seconds)
        for value in values:
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                or float(value) < 0
            ):
                raise AuthorizationError(
                    ErrorCode.AUTH_INVALID_REQUEST,
                    "Retention seconds must be non-negative finite numbers.",
                )
        confirmation_cutoff = float(now) - float(confirmation_grace_seconds)
        audit_cutoff: str | None = None
        if audit_max_age_seconds is not None:
            audit_cutoff = to_utc_iso(
                datetime.fromtimestamp(float(now) - float(audit_max_age_seconds), UTC)
            )
        try:
            with self._lock:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    confirmations_deleted = self._conn.execute(
                        "DELETE FROM confirmations WHERE expires_at < ?",
                        (confirmation_cutoff,),
                    ).rowcount
                    audit_deleted = 0
                    if audit_cutoff is not None:
                        audit_deleted = self._conn.execute(
                            "DELETE FROM audit_log WHERE created_at < ?",
                            (audit_cutoff,),
                        ).rowcount
                    self._conn.execute("COMMIT")
                    return {
                        "confirmations_deleted": max(0, confirmations_deleted),
                        "audit_events_deleted": max(0, audit_deleted),
                    }
                except BaseException:
                    self._conn.execute("ROLLBACK")
                    raise
        except sqlite3.Error:
            raise self._store_error("prune") from None

    def close(self) -> None:
        with self._lock, suppress(sqlite3.Error):
            self._conn.close()

    def __enter__(self) -> SQLiteAuthorizationStore:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return "SQLiteAuthorizationStore(path=<local>)"


class ConfirmationService:
    """Issue and consume initiator-bound, single-use confirmations.

    Callers may run generic actions through ``execute`` or call ``confirm``
    and perform their own work after receiving a receipt. No built-in commands
    or side effects are present.
    """

    def __init__(
        self,
        authorizer: Authorizer,
        store: SQLiteAuthorizationStore,
        *,
        ttl_seconds: float = 120.0,
        clock: Callable[[], float] | None = None,
        token_factory: Callable[[], str] | None = None,
        confirmation_id_factory: Callable[[], str] | None = None,
    ) -> None:
        if not isinstance(authorizer, Authorizer):
            raise AuthorizationError(
                ErrorCode.AUTH_CONFIG_INVALID,
                "An Authorizer is required.",
            )
        if not isinstance(store, SQLiteAuthorizationStore):
            raise AuthorizationError(
                ErrorCode.AUTH_STORE_ERROR,
                "A SQLiteAuthorizationStore is required.",
            )
        if (
            isinstance(ttl_seconds, bool)
            or not isinstance(ttl_seconds, (int, float))
            or not math.isfinite(float(ttl_seconds))
            or float(ttl_seconds) <= 0
        ):
            raise AuthorizationError(
                ErrorCode.AUTH_CONFIG_INVALID,
                "Confirmation TTL must be a positive finite number.",
            )
        self.authorizer = authorizer
        self.store = store
        self.ttl_seconds = float(ttl_seconds)
        self._clock = clock or time.time
        self._token_factory = token_factory or (lambda: secrets.token_urlsafe(32))
        self._confirmation_id_factory = confirmation_id_factory or (
            lambda: secrets.token_hex(8)
        )

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        *,
        store: SQLiteAuthorizationStore,
        authorizer: Authorizer | None = None,
        clock: Callable[[], float] | None = None,
    ) -> ConfirmationService:
        source = os.environ if env is None else env
        policy = AuthorizationPolicy.from_env(source)
        resolved_authorizer = authorizer or Authorizer(policy)
        raw_ttl = (source.get("DISCORD_INTEL_CONFIRMATION_TTL_SECONDS") or "").strip()
        ttl = 120.0
        if raw_ttl:
            try:
                ttl = float(raw_ttl)
            except ValueError:
                raise AuthorizationError(
                    ErrorCode.AUTH_CONFIG_INVALID,
                    "DISCORD_INTEL_CONFIRMATION_TTL_SECONDS must be numeric.",
                ) from None
        return cls(resolved_authorizer, store, ttl_seconds=ttl, clock=clock)

    def _now(self, now: float | None) -> float:
        value = self._clock() if now is None else now
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise AuthorizationError(
                ErrorCode.AUTH_INVALID_REQUEST,
                "Clock returned an invalid timestamp.",
            )
        return float(value)

    @staticmethod
    def _audit_record(
        *,
        now: float,
        event: str,
        actor: Actor | None,
        command: Any,
        action: Any,
        outcome: str,
        reason_code: str | None,
        confirmation_id: str | None = None,
        detail: str | None = None,
    ) -> AuditRecord:
        return AuditRecord(
            created_at=to_utc_iso(datetime.fromtimestamp(now, UTC)),
            event=event,
            actor_id=_audit_actor_id(actor),
            command=_audit_command(command),
            action=_audit_action(action),
            outcome=outcome,
            reason_code=reason_code,
            confirmation_id=confirmation_id,
            detail=detail,
        )

    def _record_audit(self, audit: AuditRecord) -> None:
        self.store.record_audit(audit)

    def request_confirmation(
        self,
        actor: Actor,
        *,
        command: str,
        action: str,
        summary: str | None = None,
    ) -> ConfirmationChallenge:
        """Authorize an actor and issue a random, single-use confirmation token."""

        now = self._now(None)
        decision = self.authorizer.authorize(actor, command)
        if not decision.allowed:
            self._record_audit(
                self._audit_record(
                    now=now,
                    event="authorization_denied",
                    actor=actor,
                    command=command,
                    action=action,
                    outcome="denied",
                    reason_code=decision.reason.value,
                )
            )
            raise AuthorizationDenied(decision.reason.value)
        normalized_command = _normalize_command(command)
        normalized_action = _normalize_action(action)
        assert normalized_command is not None
        if normalized_action is None:
            self._record_audit(
                self._audit_record(
                    now=now,
                    event="confirmation_rejected",
                    actor=actor,
                    command=normalized_command,
                    action=None,
                    outcome="rejected",
                    reason_code="invalid_action",
                )
            )
            raise AuthorizationError(
                ErrorCode.AUTH_INVALID_REQUEST,
                "Action name is invalid.",
                reason="invalid_action",
            )
        if summary is not None and (not isinstance(summary, str) or len(summary) > 500):
            raise AuthorizationError(
                ErrorCode.AUTH_INVALID_REQUEST,
                "Summary must be a string of at most 500 characters or None.",
                reason="invalid_summary",
            )
        confirmation_id = self._confirmation_id_factory()
        token = self._token_factory()
        if (
            not isinstance(confirmation_id, str)
            or not confirmation_id.strip()
            or not isinstance(token, str)
            or not token.strip()
        ):
            raise AuthorizationError(
                ErrorCode.AUTH_STORE_ERROR,
                "Confirmation factories returned invalid values.",
            )
        pending = PendingConfirmation(
            id=confirmation_id,
            token_hash=_token_hash(token),
            initiator_id=actor.user_id,
            command=normalized_command,
            action=normalized_action,
            created_at=now,
            expires_at=now + self.ttl_seconds,
        )
        request_audit = self._audit_record(
            now=now,
            event="confirmation_requested",
            actor=actor,
            command=normalized_command,
            action=normalized_action,
            outcome="requested",
            reason_code=decision.reason.value,
            confirmation_id=confirmation_id,
        )
        self.store.create_confirmation(pending, request_audit)
        return ConfirmationChallenge(
            confirmation_id=confirmation_id,
            token=token,
            command=normalized_command,
            action=normalized_action,
            expires_at=pending.expires_at,
            summary=summary,
        )

    def confirm(
        self,
        actor: Actor,
        token: str,
        *,
        command: str,
        action: str,
        now: float | None = None,
    ) -> ConfirmationReceipt:
        """Validate and atomically consume a confirmation for its initiator."""

        timestamp = self._now(now)
        decision = self.authorizer.authorize(actor, command)
        if not decision.allowed:
            self._record_audit(
                self._audit_record(
                    now=timestamp,
                    event="authorization_denied",
                    actor=actor,
                    command=command,
                    action=action,
                    outcome="denied",
                    reason_code=decision.reason.value,
                )
            )
            raise AuthorizationDenied(decision.reason.value)
        normalized_command = _normalize_command(command)
        normalized_action = _normalize_action(action)
        assert normalized_command is not None
        if normalized_action is None:
            self._record_audit(
                self._audit_record(
                    now=timestamp,
                    event="confirmation_rejected",
                    actor=actor,
                    command=normalized_command,
                    action=None,
                    outcome="rejected",
                    reason_code="invalid_action",
                )
            )
            raise AuthorizationError(
                ErrorCode.AUTH_INVALID_REQUEST,
                "Action name is invalid.",
                reason="invalid_action",
            )
        if not isinstance(token, str) or not token.strip():
            self._reject_without_row(
                actor,
                timestamp,
                normalized_command,
                normalized_action,
                reason="confirmation_unknown",
                error_code=ErrorCode.AUTH_CONFIRMATION_INVALID,
                message="Confirmation token is missing or unknown.",
            )
        row = self.store.get_confirmation(_token_hash(token))
        if row is None:
            self._reject_without_row(
                actor,
                timestamp,
                normalized_command,
                normalized_action,
                reason="confirmation_unknown",
                error_code=ErrorCode.AUTH_CONFIRMATION_INVALID,
                message="Confirmation token is missing or unknown.",
            )
        actor_id = actor.user_id
        if row.initiator_id != actor_id:
            self._reject_row(
                actor,
                row,
                timestamp,
                normalized_command,
                normalized_action,
                reason="wrong_initiator",
                error_code=ErrorCode.AUTH_CONFIRMATION_WRONG_INITIATOR,
                message="Confirmation does not belong to the initiating actor.",
            )
        if row.command != normalized_command or row.action != normalized_action:
            self._reject_row(
                actor,
                row,
                timestamp,
                normalized_command,
                normalized_action,
                reason="confirmation_mismatch",
                error_code=ErrorCode.AUTH_CONFIRMATION_MISMATCH,
                message="Confirmation does not match this command and action.",
            )
        if row.used_at is not None:
            self._reject_row(
                actor,
                row,
                timestamp,
                normalized_command,
                normalized_action,
                reason="confirmation_used",
                error_code=ErrorCode.AUTH_CONFIRMATION_USED,
                message="Confirmation has already been used.",
            )
        if timestamp >= row.expires_at:
            self._reject_row(
                actor,
                row,
                timestamp,
                normalized_command,
                normalized_action,
                reason="confirmation_expired",
                error_code=ErrorCode.AUTH_CONFIRMATION_EXPIRED,
                message="Confirmation has expired.",
            )
        confirmed_audit = self._audit_record(
            now=timestamp,
            event="confirmation_confirmed",
            actor=actor,
            command=normalized_command,
            action=normalized_action,
            outcome="confirmed",
            reason_code=decision.reason.value,
            confirmation_id=row.id,
        )
        consumed = self.store.mark_confirmation_used(
            row.id,
            actor_id=actor_id,
            command=normalized_command,
            action=normalized_action,
            now=timestamp,
            audit=confirmed_audit,
        )
        if not consumed:
            latest = self.store.get_confirmation(_token_hash(token))
            if latest is not None and latest.used_at is not None:
                reason = "confirmation_used"
                code = ErrorCode.AUTH_CONFIRMATION_USED
                message = "Confirmation has already been used."
            elif latest is not None and timestamp >= latest.expires_at:
                reason = "confirmation_expired"
                code = ErrorCode.AUTH_CONFIRMATION_EXPIRED
                message = "Confirmation has expired."
            else:
                reason = "confirmation_used"
                code = ErrorCode.AUTH_CONFIRMATION_USED
                message = "Confirmation could not be consumed."
            self._record_audit(
                self._audit_record(
                    now=timestamp,
                    event="confirmation_rejected",
                    actor=actor,
                    command=normalized_command,
                    action=normalized_action,
                    outcome="rejected",
                    reason_code=reason,
                    confirmation_id=row.id,
                )
            )
            raise AuthorizationError(code, message, reason=reason)
        return ConfirmationReceipt(
            confirmation_id=row.id,
            actor_id=actor_id,
            command=normalized_command,
            action=normalized_action,
            confirmed_at=timestamp,
            expires_at=row.expires_at,
        )

    def _reject_without_row(
        self,
        actor: Actor,
        now: float,
        command: str,
        action: str,
        *,
        reason: str,
        error_code: ErrorCode,
        message: str,
    ) -> None:
        self._record_audit(
            self._audit_record(
                now=now,
                event="confirmation_rejected",
                actor=actor,
                command=command,
                action=action,
                outcome="rejected",
                reason_code=reason,
            )
        )
        raise AuthorizationError(error_code, message, reason=reason)

    def _reject_row(
        self,
        actor: Actor,
        row: PendingConfirmation,
        now: float,
        command: str,
        action: str,
        *,
        reason: str,
        error_code: ErrorCode,
        message: str,
    ) -> None:
        self._record_audit(
            self._audit_record(
                now=now,
                event="confirmation_rejected",
                actor=actor,
                command=command,
                action=action,
                outcome="rejected",
                reason_code=reason,
                confirmation_id=row.id,
            )
        )
        raise AuthorizationError(error_code, message, reason=reason)

    def execute(
        self,
        actor: Actor,
        token: str,
        *,
        command: str,
        action: str,
        action_fn: Callable[[ConfirmationReceipt], _T],
        now: float | None = None,
    ) -> _T:
        """Consume a confirmation, then run a caller-supplied generic action.

        The callback runs only after authorization and atomic single-use
        consumption succeed. Failures before consumption never call it.
        """

        if not callable(action_fn):
            raise AuthorizationError(
                ErrorCode.AUTH_INVALID_REQUEST,
                "action_fn must be callable.",
                reason="invalid_callback",
            )
        timestamp = self._now(now)
        receipt = self.confirm(
            actor,
            token,
            command=command,
            action=action,
            now=timestamp,
        )
        try:
            result = action_fn(receipt)
        except Exception as error:
            self._record_audit(
                self._audit_record(
                    now=timestamp,
                    event="action_failed",
                    actor=actor,
                    command=receipt.command,
                    action=receipt.action,
                    outcome="failed",
                    reason_code="action_exception",
                    confirmation_id=receipt.confirmation_id,
                    detail=type(error).__name__,
                )
            )
            raise
        self._record_audit(
            self._audit_record(
                now=timestamp,
                event="action_executed",
                actor=actor,
                command=receipt.command,
                action=receipt.action,
                outcome="executed",
                reason_code=None,
                confirmation_id=receipt.confirmation_id,
            )
        )
        return result

    def __repr__(self) -> str:
        return (
            f"ConfirmationService(ttl_seconds={self.ttl_seconds!r}, "
            f"authorizer={self.authorizer!r})"
        )


__all__ = [
    "Actor",
    "AuditRecord",
    "AuthReason",
    "AuthorizationDecision",
    "AuthorizationPolicy",
    "Authorizer",
    "ConfirmationChallenge",
    "ConfirmationReceipt",
    "ConfirmationService",
    "PendingConfirmation",
    "SQLiteAuthorizationStore",
]
