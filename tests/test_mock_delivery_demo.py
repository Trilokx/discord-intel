from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEMO_PATH = ROOT / "examples" / "mock_delivery_demo.py"


@pytest.fixture(scope="module")
def demo() -> Iterator[ModuleType]:
    spec = importlib.util.spec_from_file_location("mock_delivery_demo", DEMO_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolve annotations through sys.modules on Python 3.11-3.13.
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(spec.name, None)


def test_dedup_and_429_retry_deliver_exactly_once(demo: ModuleType, tmp_path: Path) -> None:
    slept: list[float] = []
    result = demo.run_demo(tmp_path, retry_after=7.0, sleep=slept.append)

    # 429 first, then 204: one logical delivery after one retry.
    assert result.first_status == "posted"
    assert result.first_attempts == 2
    # The identical second event is suppressed locally with no HTTP attempt.
    assert result.second_status == "duplicate_skipped"
    assert result.second_attempts == 0
    assert result.server_requests == 2
    # The client honoured Retry-After exactly (no real sleeping happened).
    assert slept == [7.0]
    assert result.sleeps == [7.0]
    assert result.report["by_status"] == {"duplicate": 1, "posted": 1}
    assert result.report["total"] == 2


def test_demo_uses_temporary_databases_only(demo: ModuleType, tmp_path: Path) -> None:
    demo.run_demo(tmp_path, retry_after=0.0, sleep=lambda _s: None)
    assert (tmp_path / "state.sqlite3").exists()
    assert (tmp_path / "post_log.sqlite3").exists()


def test_fake_server_only_binds_loopback(demo: ModuleType) -> None:
    with demo.FakeWebhookServer([(204, {})]) as server:
        assert server._server.server_address[0] == "127.0.0.1"


def test_demo_cli_json_runs_offline(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("DISCORD_INTEL_")}
    completed = subprocess.run(
        [sys.executable, str(DEMO_PATH), "--format", "json", "--retry-after", "0"],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    summary = json.loads(completed.stdout)
    assert summary["first_event"] == {"outcome": "posted", "attempts": 2}
    assert summary["second_identical_event"]["outcome"] == "duplicate_skipped"
    assert summary["requests_received_by_fake_server"] == 2
    assert summary["post_log_by_status"] == {"duplicate": 1, "posted": 1}
    assert list(tmp_path.iterdir()) == []
