from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run_example(script: str, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("DISCORD_INTEL_")
    }
    return subprocess.run(
        [sys.executable, str(ROOT / "examples" / script), *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_send_embed_example_preview_only(tmp_path: Path) -> None:
    completed = _run_example("send_embed.py", cwd=tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert "Preview only." in completed.stdout
    payload = json.loads(completed.stdout.split("\n", 1)[1])
    assert payload["channel"] == "releases"
    embed = payload["payload"]["embeds"][0]
    assert embed["title"] == "Release 2026.12"
    assert embed["color"] == 0x3498DB
    assert not (tmp_path / "var").exists()


def test_postlog_report_example_text_and_json(tmp_path: Path) -> None:
    text = _run_example("postlog_report.py", cwd=tmp_path)
    assert text.returncode == 0, text.stderr
    assert "pruned 1 row(s)" in text.stdout
    assert "Total rows: 5" in text.stdout
    assert "failed: 1" in text.stdout
    assert "payload" not in text.stdout.lower()

    as_json = _run_example("postlog_report.py", "--format", "json", cwd=tmp_path)
    assert as_json.returncode == 0, as_json.stderr
    report = json.loads(as_json.stdout)
    assert report["total"] == 5
    assert report["by_status"] == {
        "duplicate": 1,
        "failed": 1,
        "posted": 2,
        "rate_limited": 1,
    }
    assert "payload" not in as_json.stdout.lower()


def test_inventory_snapshot_example_offline_demo(tmp_path: Path) -> None:
    completed = _run_example("inventory_snapshot.py", "--demo", cwd=tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert "Offline demo using synthetic data." in completed.stderr
    report = json.loads(completed.stdout)
    assert report["health"]["status"] == "ok"
    assert report["guild"]["id"] == "[REDACTED_GUILD_ID]"
    assert report["channels"][1]["parent_ref"] == "channel-001"
    assert report["webhooks"]["items"][0]["url"] == "[REDACTED_WEBHOOK_URL]"
    assert "demo-bot-token-not-a-real-credential" not in completed.stdout
    assert "demo-webhook-token-not-real" not in completed.stdout
    assert "discord.test" not in completed.stdout
    assert "api/webhooks" not in completed.stdout
    assert "100000000000000" not in completed.stdout


def test_authorization_pattern_example(tmp_path: Path) -> None:
    completed = _run_example("authorization_pattern.py", cwd=tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert "Unconfigured authorizer denies: True" in completed.stdout
    assert "Outsider denied: True" in completed.stdout
    assert "Colleague rejected: auth_confirmation_wrong_initiator wrong_initiator" in (
        completed.stdout
    )
    assert "Initiator executed: synthetic action for publish-notice" in completed.stdout
    assert "Replay rejected: auth_confirmation_used confirmation_used" in completed.stdout
    assert "Expired rejected: auth_confirmation_expired confirmation_expired" in completed.stdout
    assert "Audit events (newest first):" in completed.stdout
    assert "Traceback" not in completed.stdout + completed.stderr
