from __future__ import annotations

import hashlib
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest

from discord_intel.authorization import (
    Actor,
    AuthorizationPolicy,
    Authorizer,
    AuthReason,
    ConfirmationChallenge,
    ConfirmationService,
    SQLiteAuthorizationStore,
)
from discord_intel.errors import AuthorizationDenied, AuthorizationError, ErrorCode
from tests.helpers import synthetic_id

PUBLISHER_ROLE = synthetic_id(101)
OTHER_ROLE = synthetic_id(102)
INITIATOR = synthetic_id(201)
COLLEAGUE = synthetic_id(202)
OUTSIDER = synthetic_id(203)
TRUSTED_USER = synthetic_id(204)


def _policy() -> AuthorizationPolicy:
    return AuthorizationPolicy(
        allowed_role_ids=frozenset({PUBLISHER_ROLE}),
        allowed_user_ids=frozenset({TRUSTED_USER}),
        allowed_commands=frozenset({"announce", "notice"}),
    )


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _service(
    store: SQLiteAuthorizationStore,
    *,
    clock: list[float] | None = None,
    policy: AuthorizationPolicy | None = None,
    ttl_seconds: float = 60.0,
) -> ConfirmationService:
    current = clock if clock is not None else [1_800_000_000.0]
    return ConfirmationService(
        Authorizer(_policy() if policy is None else policy),
        store,
        ttl_seconds=ttl_seconds,
        clock=lambda: current[0],
    )


def _actor(role: str | None = PUBLISHER_ROLE) -> Actor:
    return Actor(
        user_id=INITIATOR,
        role_ids=(role,) if role is not None else (),
    )


def test_policy_from_env_and_validation() -> None:
    env = {
        "DISCORD_INTEL_AUTH_ROLE_IDS": f" {PUBLISHER_ROLE}, {OTHER_ROLE} ",
        "DISCORD_INTEL_AUTH_USER_IDS": TRUSTED_USER,
        "DISCORD_INTEL_AUTH_COMMANDS": "Announce, notice-publish",
    }
    policy = AuthorizationPolicy.from_env(env)
    assert policy.allowed_role_ids == frozenset({PUBLISHER_ROLE, OTHER_ROLE})
    assert policy.allowed_user_ids == frozenset({TRUSTED_USER})
    assert policy.allowed_commands == frozenset({"announce", "notice-publish"})
    assert PUBLISHER_ROLE not in repr(policy)
    assert TRUSTED_USER not in repr(policy)
    assert "announce" in repr(policy)

    empty = AuthorizationPolicy.from_env({})
    assert empty.allowed_role_ids == frozenset()
    assert empty.allowed_user_ids == frozenset()
    assert empty.allowed_commands == frozenset()

    direct = AuthorizationPolicy(
        allowed_role_ids=frozenset({PUBLISHER_ROLE}),
        allowed_commands=frozenset({"ANNOUNCE"}),
    )
    assert direct.allowed_commands == frozenset({"announce"})

    for bad_env in (
        {"DISCORD_INTEL_AUTH_ROLE_IDS": "not-an-id"},
        {"DISCORD_INTEL_AUTH_USER_IDS": "not-an-id"},
        {"DISCORD_INTEL_AUTH_COMMANDS": "Bad Command"},
        {"DISCORD_INTEL_AUTH_COMMANDS": "/announce"},
    ):
        with pytest.raises(AuthorizationError) as excinfo:
            AuthorizationPolicy.from_env(bad_env)
        assert excinfo.value.code is ErrorCode.AUTH_CONFIG_INVALID
        assert "not-an-id" not in str(excinfo.value)

    with pytest.raises(AuthorizationError) as excinfo:
        AuthorizationPolicy(allowed_role_ids=frozenset({"bad"}))
    assert excinfo.value.code is ErrorCode.AUTH_CONFIG_INVALID
    with pytest.raises(AuthorizationError) as excinfo:
        AuthorizationPolicy(allowed_commands=frozenset({"bad command"}))
    assert excinfo.value.code is ErrorCode.AUTH_CONFIG_INVALID


def test_authorizer_is_fail_closed() -> None:
    policy = _policy()
    actor = _actor()
    assert not Authorizer(None).authorize(actor, "announce").allowed
    assert Authorizer(None).authorize(actor, "announce").reason is AuthReason.NO_POLICY
    assert not Authorizer(policy).authorize(None, "announce").allowed
    assert Authorizer(policy).authorize(None, "announce").reason is AuthReason.ACTOR_MISSING

    no_allowlist = AuthorizationPolicy(allowed_commands=frozenset({"announce"}))
    assert Authorizer(no_allowlist).authorize(actor, "announce").reason is AuthReason.NO_POLICY

    no_commands = AuthorizationPolicy(allowed_role_ids=frozenset({PUBLISHER_ROLE}))
    assert Authorizer(no_commands).authorize(actor, "announce").reason is AuthReason.NO_COMMANDS

    authorizer = Authorizer(policy)
    for bad_command in ("other", "/announce", "", None, 123):
        decision = authorizer.authorize(actor, bad_command)  # type: ignore[arg-type]
        assert decision.allowed is False
        assert decision.reason is AuthReason.COMMAND_NOT_ALLOWED

    for bad_actor, expected in (
        (Actor(user_id=""), AuthReason.ACTOR_MISSING),
        (Actor(user_id="not-numeric"), AuthReason.ACTOR_NOT_ALLOWED),
        (Actor(user_id=INITIATOR, role_ids=(PUBLISHER_ROLE,), is_bot=True), AuthReason.BOT_ACTOR),
        (Actor(user_id=OUTSIDER), AuthReason.ACTOR_NOT_ALLOWED),
        (Actor(user_id=OUTSIDER, role_ids=(OTHER_ROLE,)), AuthReason.ACTOR_NOT_ALLOWED),
    ):
        decision = authorizer.authorize(bad_actor, "announce")
        assert decision.allowed is False
        assert decision.reason is expected
        assert bool(decision) is False

    role_decision = authorizer.authorize(actor, "ANNOUNCE")
    assert role_decision.allowed is True
    assert role_decision.reason is AuthReason.ALLOWED_ROLE
    assert bool(role_decision) is True
    assert authorizer.authorize(Actor(user_id=TRUSTED_USER), "notice").reason is (
        AuthReason.ALLOWED_USER
    )
    # Incoming role IDs as integers are normalized by Actor.
    int_role_actor = Actor(user_id=INITIATOR, role_ids=(int(PUBLISHER_ROLE),))  # type: ignore[arg-type]
    assert authorizer.authorize(int_role_actor, "announce").allowed is True
    with pytest.raises(AuthorizationError) as excinfo:
        Authorizer("not-a-policy")  # type: ignore[arg-type]
    assert excinfo.value.code is ErrorCode.AUTH_CONFIG_INVALID


def test_denied_confirmation_requests_are_audited(tmp_path: Path) -> None:
    with SQLiteAuthorizationStore(tmp_path / "audit.sqlite3") as store:
        service = _service(store)
        with pytest.raises(AuthorizationDenied) as excinfo:
            service.request_confirmation(
                Actor(user_id=OUTSIDER),
                command="announce",
                action="publish-notice",
            )
        assert excinfo.value.code is ErrorCode.AUTH_DENIED
        assert excinfo.value.reason == "actor_not_allowed"
        events = store.recent_audit()
        assert len(events) == 1
        denied = events[0]
        assert denied.event == "authorization_denied"
        assert denied.outcome == "denied"
        assert denied.reason_code == "actor_not_allowed"
        assert denied.command == "announce"
        assert denied.action == "publish-notice"
        assert denied.confirmation_id is None

        with pytest.raises(AuthorizationDenied) as excinfo:
            service.request_confirmation(
                _actor(),
                command="not-allowed",
                action="publish-notice",
            )
        assert excinfo.value.reason == "command_not_allowed"
        events = store.recent_audit()
        assert len(events) == 2
        assert events[0].reason_code == "command_not_allowed"

        with pytest.raises(AuthorizationDenied) as excinfo:
            service.request_confirmation(None, command="announce", action="publish-notice")  # type: ignore[arg-type]
        assert excinfo.value.reason == "actor_missing"
        assert store.recent_audit(limit=1)[0].actor_id is None


def test_request_confirmation_stores_only_hash_and_audits(tmp_path: Path) -> None:
    path = tmp_path / "audit.sqlite3"
    with SQLiteAuthorizationStore(path) as store:
        clock = [1_000.0]
        service = _service(store, clock=clock)
        challenge = service.request_confirmation(
            _actor(),
            command="ANNOUNCE",
            action="publish-notice",
            summary="Publish a synthetic notice",
        )
        assert isinstance(challenge, ConfirmationChallenge)
        assert challenge.command == "announce"
        assert challenge.action == "publish-notice"
        assert challenge.expires_at == 1060.0
        assert challenge.summary == "Publish a synthetic notice"
        assert challenge.token
        assert challenge.token != challenge.confirmation_id
        assert challenge.token not in repr(challenge)
        assert challenge.token not in str(challenge)
        assert "publish-notice" in repr(challenge)

        row = store.get_confirmation(_token_hash(challenge.token))
        assert row is not None
        assert row.id == challenge.confirmation_id
        assert row.token_hash == _token_hash(challenge.token)
        assert row.initiator_id == INITIATOR
        assert row.command == "announce"
        assert row.action == "publish-notice"
        assert row.created_at == 1000.0
        assert row.expires_at == 1060.0
        assert row.used_at is None
        assert challenge.token not in repr(row)

        events = store.recent_audit()
        assert len(events) == 1
        requested = events[0]
        assert requested.event == "confirmation_requested"
        assert requested.outcome == "requested"
        assert requested.reason_code == "allowed_role"
        assert requested.confirmation_id == challenge.confirmation_id
        assert requested.command == "announce"
        assert requested.action == "publish-notice"
        assert challenge.token not in str(events)
        raw_token = challenge.token

    for candidate in (
        path,
        Path(str(path) + "-wal"),
        Path(str(path) + "-shm"),
    ):
        if candidate.exists():
            assert raw_token.encode("utf-8") not in candidate.read_bytes()


def test_happy_path_execute_and_replay_rejected(tmp_path: Path) -> None:
    with SQLiteAuthorizationStore(tmp_path / "audit.sqlite3") as store:
        service = _service(store)
        challenge = service.request_confirmation(
            _actor(),
            command="announce",
            action="publish-notice",
        )
        seen: list[str] = []

        def action(receipt: Any) -> str:
            seen.append(receipt.confirmation_id)
            return "synthetic action done"

        result = service.execute(
            _actor(),
            challenge.token,
            command="announce",
            action="publish-notice",
            action_fn=action,
        )
        assert result == "synthetic action done"
        assert seen == [challenge.confirmation_id]

        with pytest.raises(AuthorizationError) as excinfo:
            service.execute(
                _actor(),
                challenge.token,
                command="announce",
                action="publish-notice",
                action_fn=action,
            )
        assert excinfo.value.code is ErrorCode.AUTH_CONFIRMATION_USED
        assert excinfo.value.reason == "confirmation_used"
        assert len(seen) == 1

        events = store.recent_audit()
        assert [event.event for event in events] == [
            "confirmation_rejected",
            "action_executed",
            "confirmation_confirmed",
            "confirmation_requested",
        ]
        assert events[0].reason_code == "confirmation_used"
        assert events[1].outcome == "executed"
        assert events[2].outcome == "confirmed"
        assert challenge.token not in str(events)
        row = store.get_confirmation(_token_hash(challenge.token))
        assert row is not None
        assert row.used_at is not None


def test_wrong_initiator_cannot_consume_confirmation(tmp_path: Path) -> None:
    with SQLiteAuthorizationStore(tmp_path / "audit.sqlite3") as store:
        service = _service(store)
        challenge = service.request_confirmation(
            _actor(),
            command="announce",
            action="publish-notice",
        )
        colleague = Actor(user_id=COLLEAGUE, role_ids=(PUBLISHER_ROLE,))
        calls: list[Any] = []

        with pytest.raises(AuthorizationError) as excinfo:
            service.execute(
                colleague,
                challenge.token,
                command="announce",
                action="publish-notice",
                action_fn=calls.append,
            )
        assert excinfo.value.code is ErrorCode.AUTH_CONFIRMATION_WRONG_INITIATOR
        assert excinfo.value.reason == "wrong_initiator"
        assert calls == []
        rejected = store.recent_audit()[0]
        assert rejected.event == "confirmation_rejected"
        assert rejected.reason_code == "wrong_initiator"
        assert rejected.actor_id == COLLEAGUE
        assert rejected.confirmation_id == challenge.confirmation_id

        # A colleague's attempt must not consume the legitimate actor's token.
        assert service.execute(
            _actor(),
            challenge.token,
            command="announce",
            action="publish-notice",
            action_fn=lambda receipt: receipt.action,
        ) == "publish-notice"
        assert store.get_confirmation(_token_hash(challenge.token)).used_at is not None  # type: ignore[union-attr]


def test_mismatched_command_or_action_is_rejected(tmp_path: Path) -> None:
    with SQLiteAuthorizationStore(tmp_path / "audit.sqlite3") as store:
        service = _service(store)
        challenge = service.request_confirmation(
            _actor(),
            command="announce",
            action="publish-notice",
        )
        with pytest.raises(AuthorizationError) as excinfo:
            service.confirm(
                _actor(),
                challenge.token,
                command="notice",
                action="publish-notice",
            )
        assert excinfo.value.code is ErrorCode.AUTH_CONFIRMATION_MISMATCH
        assert excinfo.value.reason == "confirmation_mismatch"

        calls: list[Any] = []
        with pytest.raises(AuthorizationError) as excinfo:
            service.execute(
                _actor(),
                challenge.token,
                command="announce",
                action="different-action",
                action_fn=calls.append,
            )
        assert excinfo.value.code is ErrorCode.AUTH_CONFIRMATION_MISMATCH
        assert calls == []
        assert store.recent_audit()[0].reason_code == "confirmation_mismatch"
        assert store.get_confirmation(_token_hash(challenge.token)).used_at is None  # type: ignore[union-attr]

        receipt = service.confirm(
            _actor(),
            challenge.token,
            command="announce",
            action="publish-notice",
        )
        assert receipt.confirmation_id == challenge.confirmation_id
        assert receipt.actor_id == INITIATOR


def test_expired_confirmation_is_rejected_without_callback(tmp_path: Path) -> None:
    with SQLiteAuthorizationStore(tmp_path / "audit.sqlite3") as store:
        clock = [2_000.0]
        service = _service(store, clock=clock, ttl_seconds=30.0)
        challenge = service.request_confirmation(
            _actor(),
            command="announce",
            action="publish-notice",
        )
        calls: list[Any] = []
        clock[0] = 2_030.0
        with pytest.raises(AuthorizationError) as excinfo:
            service.execute(
                _actor(),
                challenge.token,
                command="announce",
                action="publish-notice",
                action_fn=calls.append,
            )
        assert excinfo.value.code is ErrorCode.AUTH_CONFIRMATION_EXPIRED
        assert excinfo.value.reason == "confirmation_expired"
        assert calls == []
        assert store.recent_audit()[0].reason_code == "confirmation_expired"
        assert store.get_confirmation(_token_hash(challenge.token)).used_at is None  # type: ignore[union-attr]


def test_unknown_or_missing_token_is_rejected_fail_closed(tmp_path: Path) -> None:
    with SQLiteAuthorizationStore(tmp_path / "audit.sqlite3") as store:
        service = _service(store)
        calls: list[Any] = []
        for bad_token in ("", "   ", "unknown-confirmation-token-value", None, 123):
            with pytest.raises(AuthorizationError) as excinfo:
                service.execute(
                    _actor(),
                    bad_token,  # type: ignore[arg-type]
                    command="announce",
                    action="publish-notice",
                    action_fn=calls.append,
                )
            assert excinfo.value.code is ErrorCode.AUTH_CONFIRMATION_INVALID
            assert excinfo.value.reason == "confirmation_unknown"
            assert calls == []
        assert all(
            event.event == "confirmation_rejected"
            and event.reason_code == "confirmation_unknown"
            for event in store.recent_audit(limit=5)
        )
        assert "unknown-confirmation-token-value" not in str(store.recent_audit())


def test_authorization_is_rechecked_at_confirmation(tmp_path: Path) -> None:
    store = SQLiteAuthorizationStore(tmp_path / "audit.sqlite3")
    with store:
        service = _service(store)
        challenge = service.request_confirmation(
            _actor(),
            command="announce",
            action="publish-notice",
        )
        revoked_service = _service(store, policy=AuthorizationPolicy())
        calls: list[Any] = []
        with pytest.raises(AuthorizationDenied) as excinfo:
            revoked_service.execute(
                _actor(),
                challenge.token,
                command="announce",
                action="publish-notice",
                action_fn=calls.append,
            )
        assert excinfo.value.reason == "no_policy"
        assert calls == []
        assert store.recent_audit()[0].event == "authorization_denied"
        assert store.get_confirmation(_token_hash(challenge.token)).used_at is None  # type: ignore[union-attr]
        # Still valid for an authorized service because consumption did not happen.
        assert service.confirm(
            _actor(),
            challenge.token,
            command="announce",
            action="publish-notice",
        ).confirmation_id == challenge.confirmation_id


def test_callback_exception_is_audited_without_message_leak(tmp_path: Path) -> None:
    with SQLiteAuthorizationStore(tmp_path / "audit.sqlite3") as store:
        service = _service(store)
        challenge = service.request_confirmation(
            _actor(),
            command="announce",
            action="publish-notice",
        )
        secret_message = "callback failed with synthetic-sensitive-value"

        def failing(receipt: Any) -> str:
            raise RuntimeError(secret_message)

        with pytest.raises(RuntimeError, match="synthetic-sensitive-value"):
            service.execute(
                _actor(),
                challenge.token,
                command="announce",
                action="publish-notice",
                action_fn=failing,
            )
        events = store.recent_audit()
        assert events[0].event == "action_failed"
        assert events[0].outcome == "failed"
        assert events[0].reason_code == "action_exception"
        assert events[0].detail == "RuntimeError"
        assert events[0].confirmation_id == challenge.confirmation_id
        assert secret_message not in str(events)
        assert challenge.token not in str(events)
        with pytest.raises(AuthorizationError) as excinfo:
            service.confirm(
                _actor(),
                challenge.token,
                command="announce",
                action="publish-notice",
            )
        assert excinfo.value.code is ErrorCode.AUTH_CONFIRMATION_USED


def test_invalid_callback_does_not_consume_confirmation(tmp_path: Path) -> None:
    with SQLiteAuthorizationStore(tmp_path / "audit.sqlite3") as store:
        service = _service(store)
        challenge = service.request_confirmation(
            _actor(),
            command="announce",
            action="publish-notice",
        )
        with pytest.raises(AuthorizationError) as excinfo:
            service.execute(
                _actor(),
                challenge.token,
                command="announce",
                action="publish-notice",
                action_fn=None,  # type: ignore[arg-type]
            )
        assert excinfo.value.code is ErrorCode.AUTH_INVALID_REQUEST
        assert store.get_confirmation(_token_hash(challenge.token)).used_at is None  # type: ignore[union-attr]
        assert service.confirm(
            _actor(),
            challenge.token,
            command="announce",
            action="publish-notice",
        ).confirmation_id == challenge.confirmation_id


def test_invalid_request_action_and_summary(tmp_path: Path) -> None:
    with SQLiteAuthorizationStore(tmp_path / "audit.sqlite3") as store:
        service = _service(store)
        with pytest.raises(AuthorizationError) as excinfo:
            service.request_confirmation(
                _actor(),
                command="announce",
                action="bad action!",
            )
        assert excinfo.value.code is ErrorCode.AUTH_INVALID_REQUEST
        assert store.recent_audit()[0].reason_code == "invalid_action"
        with pytest.raises(AuthorizationError) as excinfo:
            service.request_confirmation(
                _actor(),
                command="announce",
                action="publish-notice",
                summary="x" * 501,
            )
        assert excinfo.value.code is ErrorCode.AUTH_INVALID_REQUEST
        with pytest.raises(AuthorizationError) as excinfo:
            service.request_confirmation(
                _actor(),
                command="announce",
                action="publish-notice",
                summary=123,  # type: ignore[arg-type]
            )
        assert excinfo.value.code is ErrorCode.AUTH_INVALID_REQUEST
        challenge = service.request_confirmation(
            _actor(),
            command="announce",
            action="publish-notice",
        )
        with pytest.raises(AuthorizationError) as excinfo:
            service.confirm(
                _actor(),
                challenge.token,
                command="announce",
                action="bad action!",
            )
        assert excinfo.value.code is ErrorCode.AUTH_INVALID_REQUEST
        assert store.recent_audit()[0].reason_code == "invalid_action"


def test_concurrent_confirmation_consumption_is_single_use(tmp_path: Path) -> None:
    path = tmp_path / "audit.sqlite3"
    store_one = SQLiteAuthorizationStore(path)
    store_two = SQLiteAuthorizationStore(path)
    clock = [5_000.0]
    service_one = _service(store_one, clock=clock)
    service_two = _service(store_two, clock=clock)
    challenge = service_one.request_confirmation(
        _actor(),
        command="announce",
        action="publish-notice",
    )
    barrier = threading.Barrier(2)
    results: list[object] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker(service: ConfirmationService) -> None:
        try:
            barrier.wait(timeout=5)
            receipt = service.confirm(
                _actor(),
                challenge.token,
                command="announce",
                action="publish-notice",
            )
            with lock:
                results.append(receipt)
        except BaseException as error:
            with lock:
                errors.append(error)

    threads = [
        threading.Thread(target=worker, args=(service_one,)),
        threading.Thread(target=worker, args=(service_two,)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    store_one.close()
    store_two.close()

    assert len(results) == 1
    assert len(errors) == 1
    assert isinstance(errors[0], AuthorizationError)
    assert errors[0].code is ErrorCode.AUTH_CONFIRMATION_USED

    conn = sqlite3.connect(path)
    confirmed_audit = conn.execute(
        "SELECT COUNT(*) FROM audit_log WHERE event = 'confirmation_confirmed'"
    ).fetchone()[0]
    rejected_audit = conn.execute(
        "SELECT COUNT(*) FROM audit_log WHERE event = 'confirmation_rejected' "
        "AND reason_code = 'confirmation_used'"
    ).fetchone()[0]
    used_rows = conn.execute(
        "SELECT COUNT(*) FROM confirmations WHERE used_at IS NOT NULL"
    ).fetchone()[0]
    conn.close()
    assert confirmed_audit == 1
    assert rejected_audit == 1
    assert used_rows == 1


def test_authorization_store_prune_and_limits(tmp_path: Path) -> None:
    path = tmp_path / "audit.sqlite3"
    with SQLiteAuthorizationStore(path) as store:
        clock = [1_000.0]
        service = _service(store, clock=clock, ttl_seconds=10.0)
        service.request_confirmation(
            _actor(),
            command="announce",
            action="publish-notice",
        )
        clock[0] = 1_020.0
        second = service.request_confirmation(
            _actor(),
            command="announce",
            action="publish-notice",
        )
        assert service.execute(
            _actor(),
            second.token,
            command="announce",
            action="publish-notice",
            action_fn=lambda receipt: "done",
        ) == "done"
        events = store.recent_audit(limit=10)
        assert len(events) == 4

        removed = store.prune(
            1_100.0,
            confirmation_grace_seconds=30.0,
            audit_max_age_seconds=50.0,
        )
        assert removed == {
            "confirmations_deleted": 2,
            "audit_events_deleted": 4,
        }
        assert store.recent_audit() == ()

        for bad_limit in (0, -1, 1001, True):
            with pytest.raises(AuthorizationError) as excinfo:
                store.recent_audit(bad_limit)  # type: ignore[arg-type]
            assert excinfo.value.code is ErrorCode.AUTH_INVALID_REQUEST
        with pytest.raises(AuthorizationError):
            store.prune(float("nan"))
        with pytest.raises(AuthorizationError):
            store.prune(1_100.0, confirmation_grace_seconds=-1)
        with pytest.raises(AuthorizationError):
            store.prune(1_100.0, audit_max_age_seconds=-1)
        with pytest.raises(AuthorizationError):
            store.prune(1_100.0, audit_max_age_seconds=float("inf"))


def test_confirmation_service_from_env_and_validation(tmp_path: Path) -> None:
    env = {
        "DISCORD_INTEL_AUTH_ROLE_IDS": PUBLISHER_ROLE,
        "DISCORD_INTEL_AUTH_USER_IDS": "",
        "DISCORD_INTEL_AUTH_COMMANDS": "announce",
        "DISCORD_INTEL_CONFIRMATION_TTL_SECONDS": "45",
    }
    with SQLiteAuthorizationStore(tmp_path / "audit.sqlite3") as store:
        service = ConfirmationService.from_env(env, store=store, clock=lambda: 100.0)
        assert service.ttl_seconds == 45.0
        assert isinstance(service, ConfirmationService)
        assert service.authorizer.authorize(_actor(), "announce").allowed is True
        assert PUBLISHER_ROLE not in repr(service)

        default_ttl = ConfirmationService.from_env(
            {key: value for key, value in env.items() if key != "DISCORD_INTEL_CONFIRMATION_TTL_SECONDS"},
            store=store,
        )
        assert default_ttl.ttl_seconds == 120.0

        for bad_ttl in ("0", "-5", "nan", "not-a-number"):
            with pytest.raises(AuthorizationError) as excinfo:
                ConfirmationService.from_env(
                    {**env, "DISCORD_INTEL_CONFIRMATION_TTL_SECONDS": bad_ttl},
                    store=store,
                )
            assert excinfo.value.code is ErrorCode.AUTH_CONFIG_INVALID

        with pytest.raises(AuthorizationError) as excinfo:
            ConfirmationService.from_env(
                {**env, "DISCORD_INTEL_AUTH_ROLE_IDS": "bad"},
                store=store,
            )
        assert excinfo.value.code is ErrorCode.AUTH_CONFIG_INVALID

        empty_policy_service = ConfirmationService.from_env({}, store=store)
        assert empty_policy_service.authorizer.authorize(_actor(), "announce").allowed is False

        with pytest.raises(AuthorizationError) as excinfo:
            ConfirmationService(Authorizer(_policy()), "not-a-store")  # type: ignore[arg-type]
        assert excinfo.value.code is ErrorCode.AUTH_STORE_ERROR
        with pytest.raises(AuthorizationError) as excinfo:
            ConfirmationService(Authorizer(_policy()), store, ttl_seconds=0)
        assert excinfo.value.code is ErrorCode.AUTH_CONFIG_INVALID
        with pytest.raises(AuthorizationError) as excinfo:
            ConfirmationService("not-authorizer", store)  # type: ignore[arg-type]
        assert excinfo.value.code is ErrorCode.AUTH_CONFIG_INVALID


def test_authorization_store_wraps_filesystem_errors_without_paths(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    with pytest.raises(AuthorizationError) as excinfo:
        SQLiteAuthorizationStore(blocker / "audit.sqlite3")
    assert excinfo.value.code is ErrorCode.AUTH_STORE_ERROR
    assert str(tmp_path) not in str(excinfo.value)
