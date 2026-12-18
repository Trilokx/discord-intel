from __future__ import annotations

import math
import threading
from pathlib import Path

import pytest

from discord_intel.config import RateLimitPolicy
from discord_intel.errors import ErrorCode, StorageError
from discord_intel.state import (
    SQLiteStateStore,
    canonical_payload,
    compute_dedupe_key,
    content_hash,
)


def test_canonical_payload_and_content_hash() -> None:
    first = {"b": [2, 1], "a": {"z": "é", "y": True}}
    second = {"a": {"y": True, "z": "é"}, "b": [2, 1]}
    assert canonical_payload(first) == canonical_payload(second)
    assert content_hash(first) == content_hash(second)
    assert len(content_hash(first)) == 64
    assert content_hash({"a": 1}) != content_hash({"a": 2})
    with pytest.raises(TypeError):
        content_hash({"bad": object()})
    with pytest.raises(TypeError):
        content_hash({"bad": math.nan})
    with pytest.raises(TypeError):
        canonical_payload(["not", "a", "mapping"])  # type: ignore[arg-type]


def test_state_store_wraps_filesystem_errors_without_paths(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    bad_path = blocker / "state.sqlite3"
    with pytest.raises(StorageError) as excinfo:
        SQLiteStateStore(bad_path)
    assert excinfo.value.code is ErrorCode.STORAGE_ERROR
    assert str(tmp_path) not in str(excinfo.value)


def test_compute_dedupe_key_scopes_channel_and_idempotency_key() -> None:
    digest = content_hash({"content": "hello"})
    base = compute_dedupe_key("alerts", digest)
    assert base == compute_dedupe_key("alerts", digest)
    assert base != compute_dedupe_key("reports", digest)
    assert compute_dedupe_key("alerts", digest, idempotency_key="release-1") != base
    assert compute_dedupe_key("alerts", digest, idempotency_key="release-1") == (
        compute_dedupe_key("alerts", digest, idempotency_key="release-1")
    )
    assert compute_dedupe_key("alerts", digest, idempotency_key="release-1") != (
        compute_dedupe_key("alerts", digest, idempotency_key="release-2")
    )
    assert base not in ("release-1", digest)


def test_dedupe_claim_lifecycle_and_reclaim(tmp_path: Path) -> None:
    clock = [1000.0]
    store = SQLiteStateStore(tmp_path / "state.sqlite3", clock=lambda: clock[0])
    with store:
        first = store.claim_dedupe(
            "alerts",
            dedupe_key="key",
            content_hash_value="hash-a",
            ttl_seconds=10,
        )
        assert first.acquired is True
        assert first.reason == "new"
        assert first.expires_at == 1010.0

        blocked = store.claim_dedupe(
            "alerts",
            dedupe_key="key",
            content_hash_value="hash-a",
            ttl_seconds=10,
        )
        assert blocked.acquired is False
        assert blocked.reason == "in_flight"
        assert blocked.existing_status == "claimed"

        assert (
            store.finalize_dedupe_posted(
                "alerts",
                dedupe_key="key",
                content_hash_value="hash-a",
                ttl_seconds=10,
            )
            is True
        )
        posted = store.claim_dedupe(
            "alerts",
            dedupe_key="key",
            content_hash_value="hash-a",
            ttl_seconds=10,
        )
        assert posted.acquired is False
        assert posted.reason == "already_posted"
        assert posted.existing_status == "posted"

        clock[0] = 1010.0
        # At the expiry boundary the previous claim no longer blocks.
        reclaimed = store.claim_dedupe(
            "alerts",
            dedupe_key="key",
            content_hash_value="hash-a",
            ttl_seconds=10,
        )
        assert reclaimed.acquired is True
        assert reclaimed.reason == "reclaimed"
        assert reclaimed.existing_status == "posted"
        assert reclaimed.expires_at == 1020.0


def test_dedupe_key_conflict_blocks_different_content(tmp_path: Path) -> None:
    clock = [2000.0]
    with SQLiteStateStore(tmp_path / "state.sqlite3", clock=lambda: clock[0]) as store:
        assert store.claim_dedupe(
            "alerts",
            dedupe_key="idem",
            content_hash_value="hash-one",
            ttl_seconds=60,
        ).acquired
        conflict = store.claim_dedupe(
            "alerts",
            dedupe_key="idem",
            content_hash_value="hash-two",
            ttl_seconds=60,
        )
        assert conflict.acquired is False
        assert conflict.reason == "key_conflict"
        assert conflict.existing_status == "claimed"
        assert conflict.content_hash == "hash-two"
        # Different channels do not collide.
        other_channel = store.claim_dedupe(
            "reports",
            dedupe_key="idem",
            content_hash_value="hash-two",
            ttl_seconds=60,
        )
        assert other_channel.acquired is True
        assert other_channel.reason == "new"


def test_release_and_finalize_guard_hash_and_status(tmp_path: Path) -> None:
    clock = [3000.0]
    with SQLiteStateStore(tmp_path / "state.sqlite3", clock=lambda: clock[0]) as store:
        claim = store.claim_dedupe(
            "alerts",
            dedupe_key="k",
            content_hash_value="h",
            ttl_seconds=30,
        )
        assert claim.acquired
        assert not store.release_dedupe_claim(
            "alerts",
            dedupe_key="k",
            content_hash_value="wrong",
        )
        assert store.release_dedupe_claim(
            "alerts",
            dedupe_key="k",
            content_hash_value="h",
            failure_code="http_server_error",
        )
        assert not store.finalize_dedupe_posted(
            "alerts",
            dedupe_key="k",
            content_hash_value="h",
            ttl_seconds=30,
        )
        retry = store.claim_dedupe(
            "alerts",
            dedupe_key="k",
            content_hash_value="h",
            ttl_seconds=30,
        )
        assert retry.acquired is True
        assert retry.reason == "reclaimed"
        assert retry.existing_status == "failed"
        assert store.finalize_dedupe_posted(
            "alerts",
            dedupe_key="k",
            content_hash_value="h",
            ttl_seconds=30,
        )
        # A posted claim cannot be released.
        assert not store.release_dedupe_claim(
            "alerts",
            dedupe_key="k",
            content_hash_value="h",
        )


def test_dedupe_claim_is_atomic_across_connections(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite3"
    store_one = SQLiteStateStore(path)
    store_two = SQLiteStateStore(path)
    barrier = threading.Barrier(2)
    results: list[object] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker(store: SQLiteStateStore) -> None:
        try:
            barrier.wait(timeout=5)
            claim = store.claim_dedupe(
                "alerts",
                dedupe_key="same-key",
                content_hash_value="same-hash",
                ttl_seconds=60,
                now=5000.0,
            )
            with lock:
                results.append(claim)
        except BaseException as error:  # pragma: no cover - assertion reports it
            with lock:
                errors.append(error)

    threads = [
        threading.Thread(target=worker, args=(store_one,)),
        threading.Thread(target=worker, args=(store_two,)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    store_one.close()
    store_two.close()
    assert not errors
    assert len(results) == 2
    acquired = [claim for claim in results if claim.acquired]  # type: ignore[attr-defined]
    blocked = [claim for claim in results if not claim.acquired]  # type: ignore[attr-defined]
    assert len(acquired) == 1
    assert len(blocked) == 1
    assert acquired[0].reason == "new"  # type: ignore[attr-defined]
    assert blocked[0].reason == "in_flight"  # type: ignore[attr-defined]


def test_rate_limit_sliding_window_and_channel_isolation(tmp_path: Path) -> None:
    clock = [100.0]
    policy = RateLimitPolicy(max_posts=2, window_seconds=10.0)
    with SQLiteStateStore(tmp_path / "state.sqlite3", clock=lambda: clock[0]) as store:
        first = store.acquire_rate_slot("alerts", policy)
        assert first.allowed is True
        assert (first.used, first.remaining, first.retry_after) == (1, 1, None)
        clock[0] = 101.0
        second = store.acquire_rate_slot("alerts", policy)
        assert second.allowed is True
        assert (second.used, second.remaining) == (2, 0)
        clock[0] = 102.0
        denied = store.acquire_rate_slot("alerts", policy)
        assert denied.allowed is False
        assert denied.used == 2
        assert denied.remaining == 0
        # Oldest event at t=100 leaves the window at t=110.
        assert denied.retry_after == pytest.approx(8.0)
        other = store.acquire_rate_slot("reports", policy)
        assert other.allowed is True
        assert other.channel == "reports"
        clock[0] = 110.0
        after_window = store.acquire_rate_slot("alerts", policy)
        assert after_window.allowed is True
        assert after_window.used == 2
        assert after_window.remaining == 0


def test_rate_limit_persists_across_store_instances(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite3"
    policy = RateLimitPolicy(max_posts=2, window_seconds=10.0)
    store_one = SQLiteStateStore(path, clock=lambda: 500.0)
    assert store_one.acquire_rate_slot("alerts", policy).allowed
    assert store_one.acquire_rate_slot("alerts", policy).allowed
    store_one.close()

    store_two = SQLiteStateStore(path, clock=lambda: 509.0)
    blocked = store_two.acquire_rate_slot("alerts", policy)
    assert blocked.allowed is False
    assert blocked.retry_after == pytest.approx(1.0)
    store_two.close()

    store_three = SQLiteStateStore(path, clock=lambda: 510.0)
    assert store_three.acquire_rate_slot("alerts", policy).allowed
    store_three.close()


def test_rate_limit_slots_are_atomic_across_connections(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite3"
    policy = RateLimitPolicy(max_posts=2, window_seconds=60.0)
    stores = [SQLiteStateStore(path) for _ in range(4)]
    barrier = threading.Barrier(4)
    results: list[bool] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker(store: SQLiteStateStore) -> None:
        try:
            barrier.wait(timeout=5)
            decision = store.acquire_rate_slot("alerts", policy, now=7000.0)
            with lock:
                results.append(decision.allowed)
        except BaseException as error:  # pragma: no cover - assertion reports it
            with lock:
                errors.append(error)

    threads = [threading.Thread(target=worker, args=(store,)) for store in stores]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    for store in stores:
        store.close()
    assert not errors
    assert results.count(True) == 2
    assert results.count(False) == 2


def test_state_prune_and_validation(tmp_path: Path) -> None:
    clock = [5000.0]
    policy = RateLimitPolicy(max_posts=5, window_seconds=5.0)
    with SQLiteStateStore(tmp_path / "state.sqlite3", clock=lambda: clock[0]) as store:
        clock[0] = 500.0
        assert store.acquire_rate_slot("old-channel", policy).allowed
        clock[0] = 5000.0
        assert store.claim_dedupe(
            "alerts",
            dedupe_key="old-failed",
            content_hash_value="h1",
            ttl_seconds=10000,
        ).acquired
        assert store.release_dedupe_claim(
            "alerts",
            dedupe_key="old-failed",
            content_hash_value="h1",
        )
        clock[0] = 9000.0
        assert store.claim_dedupe(
            "alerts",
            dedupe_key="expired",
            content_hash_value="h2",
            ttl_seconds=10,
        ).acquired
        clock[0] = 9999.0
        assert store.acquire_rate_slot("alerts", policy).allowed
        assert store.claim_dedupe(
            "alerts",
            dedupe_key="active",
            content_hash_value="h3",
            ttl_seconds=100,
        ).acquired
        clock[0] = 10000.0
        removed = store.prune(
            now=10000.0,
            failed_retention_seconds=3600.0,
            rate_retention_seconds=100.0,
        )
        assert removed == {
            "dedupe_claims_deleted": 2,
            "rate_limit_events_deleted": 1,
        }
        # The active claim remains and still blocks.
        still_active = store.claim_dedupe(
            "alerts",
            dedupe_key="active",
            content_hash_value="h3",
            ttl_seconds=100,
        )
        assert still_active.acquired is False
        with pytest.raises(StorageError):
            store.prune(failed_retention_seconds=-1)
        with pytest.raises(StorageError):
            store.acquire_rate_slot("alerts", "not-a-policy")  # type: ignore[arg-type]
        with pytest.raises(StorageError):
            store.claim_dedupe(
                "alerts",
                dedupe_key="bad-ttl",
                content_hash_value="h",
                ttl_seconds=0,
            )
        with pytest.raises(StorageError):
            store.claim_dedupe(
                "alerts",
                dedupe_key="bad-ttl",
                content_hash_value="h",
                ttl_seconds=float("nan"),
            )
        with pytest.raises(StorageError):
            store.acquire_rate_slot(
                "alerts",
                policy,
                now=float("inf"),
            )
