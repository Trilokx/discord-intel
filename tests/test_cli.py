from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from discord_intel import cli
from discord_intel.errors import ErrorCode, WebhookError
from discord_intel.postlog import PostLog
from discord_intel.webhooks import DeliveryOutcome, DeliveryResult
from tests.helpers import (
    base_channel_env,
    synthetic_bot_token,
    synthetic_id,
    synthetic_webhook_token,
    synthetic_webhook_url,
)


def _set_env(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def test_channels_reports_ok_without_printing_urls(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    env = base_channel_env()
    _set_env(monkeypatch, env)
    assert cli.main(["channels"]) == 0
    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        "alerts\tDISCORD_INTEL_WEBHOOK_ALERTS\tok",
        "reports\tDISCORD_INTEL_WEBHOOK_REPORTS\tok",
    ]
    assert captured.err == ""
    for value in env.values():
        if value.startswith("https://"):
            assert value not in captured.out
            assert value not in captured.err
    assert synthetic_webhook_token() not in captured.out


def test_channels_reports_missing_invalid_and_redacts_urls(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _set_env(
        monkeypatch,
        {
            "DISCORD_INTEL_CHANNELS": "alerts,reports",
            "DISCORD_INTEL_ALLOWED_WEBHOOK_HOSTS": "hooks.invalid",
        },
    )
    assert cli.main(["channels"]) == 1
    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        "alerts\tDISCORD_INTEL_WEBHOOK_ALERTS\tmissing (webhook_missing)",
        "reports\tDISCORD_INTEL_WEBHOOK_REPORTS\tmissing (webhook_missing)",
    ]
    assert captured.err == ""

    secret_token = synthetic_webhook_token("cli-invalid")
    invalid_url = f"http://hooks.invalid/api/webhooks/{synthetic_id(5)}/{secret_token}"
    _set_env(
        monkeypatch,
        {
            "DISCORD_INTEL_WEBHOOK_ALERTS": invalid_url,
        },
    )
    assert cli.main(["channels"]) == 1
    captured = capsys.readouterr()
    assert "alerts\tDISCORD_INTEL_WEBHOOK_ALERTS\tinvalid (webhook_invalid)" in captured.out
    assert "reports" in captured.out and "missing" in captured.out
    assert invalid_url not in captured.out
    assert invalid_url not in captured.err
    assert secret_token not in captured.out
    assert secret_token not in captured.err


def test_channels_config_error_is_reported_without_traceback(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["channels"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error [config_invalid]" in captured.err
    assert "No channels configured" in captured.err
    assert "Traceback" not in captured.err


def test_send_dry_run_builds_embed_without_touching_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    _set_env(monkeypatch, {"DISCORD_INTEL_CHANNELS": "releases,alerts"})
    assert (
        cli.main(
            [
                "send",
                "--channel",
                "Releases",
                "--title",
                "Release 2026.12",
                "--description",
                "Documentation updated.",
                "--field",
                "Status=Ready",
                "--field",
                "Notes=Two=parts",
                "--color",
                "success",
                "--footer",
                "Example footer",
                "--dry-run",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    preview = json.loads(captured.out)
    assert preview["channel"] == "releases"
    embed = preview["payload"]["embeds"][0]
    assert embed["title"] == "Release 2026.12"
    assert embed["description"] == "Documentation updated."
    assert embed["color"] == 0x2ECC71
    assert embed["fields"] == [
        {"name": "Status", "value": "Ready", "inline": False},
        {"name": "Notes", "value": "Two=parts", "inline": False},
    ]
    assert embed["footer"] == {"text": "Example footer"}
    assert not (tmp_path / "var").exists()

    assert (
        cli.main(
            [
                "send",
                "--channel",
                "releases",
                "--title",
                "Hex color",
                "--color",
                "#12AB34",
                "--dry-run",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["payload"]["embeds"][0]["color"] == 0x12AB34


@pytest.mark.parametrize(
    ("args", "expected_code"),
    [
        (
            ["send", "--channel", "unknown", "--title", "T", "--dry-run"],
            "channel_unknown",
        ),
        (
            ["send", "--channel", "releases", "--title", "T", "--color", "not-a-color", "--dry-run"],
            "embed_invalid_color",
        ),
        (
            ["send", "--channel", "releases", "--field", "no-equals", "--dry-run"],
            "embed_invalid",
        ),
        (
            ["send", "--channel", "releases", "--dry-run"],
            "embed_invalid",
        ),
    ],
)
def test_send_dry_run_errors(
    args: list[str],
    expected_code: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _set_env(
        monkeypatch,
        {
            "DISCORD_INTEL_CHANNELS": "releases",
            "DISCORD_INTEL_WEBHOOK_RELEASES": synthetic_webhook_url(host="hooks.invalid"),
            "DISCORD_INTEL_ALLOWED_WEBHOOK_HOSTS": "hooks.invalid",
        },
    )
    assert cli.main(args) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"error [{expected_code}]" in captured.err
    assert "Traceback" not in captured.err


def test_send_real_path_wires_components_and_closes_resources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    env = base_channel_env()
    env.update(
        {
            "DISCORD_INTEL_STATE_DB": str(tmp_path / "var" / "state.sqlite3"),
            "DISCORD_INTEL_POST_LOG_DB": str(tmp_path / "var" / "post.sqlite3"),
        }
    )
    _set_env(monkeypatch, env)

    class FakeClient:
        instances: list[FakeClient] = []

        def __init__(self, registry: Any, **kwargs: Any) -> None:
            self.registry = registry
            self.kwargs = kwargs
            self.closed = False
            self.sent: tuple[str, dict[str, Any]] | None = None
            FakeClient.instances.append(self)

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *args: object) -> None:
            self.closed = True

        def send(self, channel: str, **kwargs: Any) -> DeliveryResult:
            self.sent = (channel, kwargs)
            return DeliveryResult(
                channel=channel,
                outcome=DeliveryOutcome.POSTED,
                http_status=204,
                attempts=1,
                post_log_id=1,
                content_hash="a" * 64,
                dedupe_key="b" * 64,
                duration_ms=1.0,
            )

    monkeypatch.setattr(cli, "WebhookClient", FakeClient)
    assert (
        cli.main(
            [
                "send",
                "--channel",
                "alerts",
                "--title",
                "Real path test",
                "--description",
                "Wired with a fake client",
                "--idempotency-key",
                "release-1",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    summary = json.loads(captured.out)
    assert summary == {
        "attempts": 1,
        "channel": "alerts",
        "content_hash": "a" * 64,
        "dedupe_key": "b" * 64,
        "http_status": 204,
        "outcome": "posted",
        "post_log_id": 1,
    }
    assert len(FakeClient.instances) == 1
    instance = FakeClient.instances[0]
    assert instance.closed is True
    assert instance.kwargs["retry_policy"].max_attempts == 4
    assert instance.kwargs["rate_limit_policy"].max_posts == 5
    assert instance.kwargs["dedupe_ttl_seconds"] == 3600.0
    assert instance.sent is not None
    assert instance.sent[0] == "alerts"
    assert instance.sent[1]["idempotency_key"] == "release-1"
    assert (tmp_path / "var" / "state.sqlite3").exists()
    assert (tmp_path / "var" / "post.sqlite3").exists()


def test_send_real_path_error_exit_and_sanitized_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    env = base_channel_env()
    env["DISCORD_INTEL_STATE_DB"] = str(tmp_path / "state.sqlite3")
    env["DISCORD_INTEL_POST_LOG_DB"] = str(tmp_path / "post.sqlite3")
    _set_env(monkeypatch, env)

    class FailingClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> FailingClient:
            return self

        def __exit__(self, *args: object) -> None:
            pass

        def send(self, *args: Any, **kwargs: Any) -> DeliveryResult:
            raise WebhookError(
                ErrorCode.HTTP_SERVER_ERROR,
                "Webhook endpoint returned a retryable HTTP error.",
                http_status=503,
                attempts=4,
            )

    monkeypatch.setattr(cli, "WebhookClient", FailingClient)
    assert cli.main(["send", "--channel", "alerts", "--title", "Failure test"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error [http_server_error]" in captured.err
    assert "Traceback" not in captured.err
    assert synthetic_webhook_token() not in captured.err
    assert env["DISCORD_INTEL_WEBHOOK_ALERTS"] not in captured.err


def _seed_report_db(path: Path) -> None:
    now = datetime.now(UTC)
    with PostLog(path) as log:
        log.record(
            channel="alerts",
            status="posted",
            content_hash="a" * 64,
            http_status=204,
            attempts=1,
            duration_ms=2.0,
            created_at=now - timedelta(days=1),
        )
        log.record(
            channel="reports",
            status="failed",
            content_hash="b" * 64,
            http_status=503,
            attempts=4,
            error_code="http_server_error",
            created_at=now - timedelta(hours=1),
        )
        log.record(
            channel="alerts",
            status="posted",
            content_hash="c" * 64,
            http_status=204,
            attempts=1,
            created_at=now - timedelta(days=45),
        )


def test_report_cli_reads_without_writing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_path = tmp_path / "post.sqlite3"
    _seed_report_db(db_path)
    before = db_path.read_bytes()
    assert cli.main(["report", "--db", str(db_path), "--format", "json"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    report = json.loads(captured.out)
    assert report["total"] == 3
    assert report["by_status"] == {"failed": 1, "posted": 2}
    assert db_path.read_bytes() == before

    assert (
        cli.main(
            [
                "report",
                "--db",
                str(db_path),
                "--since",
                (datetime.now(UTC) - timedelta(days=2)).date().isoformat(),
                "--format",
                "text",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert "Post-log report generated at" in captured.out
    assert "Total rows: 2" in captured.out
    assert "http_server_error" in captured.out
    assert "payload" not in captured.out.lower()


def test_report_cli_missing_database_does_not_create_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    missing = tmp_path / "absent.sqlite3"
    assert cli.main(["report", "--db", str(missing)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error [report_db_missing]" in captured.err
    assert not missing.exists()


def test_prune_cli_deletes_old_rows_and_rejects_bad_inputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_path = tmp_path / "post.sqlite3"
    _seed_report_db(db_path)
    assert cli.main(["prune", "--db", str(db_path), "--days", "30"]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "Pruned 1 post-log rows older than 30 days."
    assert cli.main(["report", "--db", str(db_path), "--format", "json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["total"] == 2

    # Missing databases are not created by prune.
    missing = tmp_path / "missing.sqlite3"
    assert cli.main(["prune", "--db", str(missing), "--days", "30"]) == 1
    captured = capsys.readouterr()
    assert "error [report_db_missing]" in captured.err
    assert not missing.exists()

    # Environment retention is used when --days is omitted.
    monkeypatch.setenv("DISCORD_INTEL_POST_LOG_RETENTION_DAYS", "10")
    env_db = tmp_path / "env_retention.sqlite3"
    now = datetime.now(UTC)
    with PostLog(env_db) as log:
        log.record(
            channel="alerts",
            status="posted",
            content_hash="a" * 64,
            created_at=now - timedelta(days=20),
        )
        log.record(
            channel="alerts",
            status="posted",
            content_hash="b" * 64,
            created_at=now - timedelta(days=1),
        )
    assert cli.main(["prune", "--db", str(env_db)]) == 0
    captured = capsys.readouterr()
    assert "older than 10 days" in captured.out
    assert "Pruned 1" in captured.out

    for days in ("0", "-1", "nan"):
        assert cli.main(["prune", "--db", str(db_path), "--days", days]) == 1
        captured = capsys.readouterr()
        assert "error [report_invalid_range]" in captured.err


def test_inventory_cli_wiring_and_config_errors(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    token = synthetic_bot_token("cli-inventory")
    guild_id = synthetic_id(700)
    _set_env(
        monkeypatch,
        {
            "DISCORD_INTEL_BOT_TOKEN": token,
            "DISCORD_INTEL_GUILD_ID": guild_id,
            "DISCORD_INTEL_API_BASE_URL": "https://discord.test/api/v10",
        },
    )
    seen: dict[str, Any] = {}

    class FakeInventoryClient:
        def __init__(self, settings: Any) -> None:
            seen["settings"] = settings
            self.closed = False

        def __enter__(self) -> FakeInventoryClient:
            return self

        def __exit__(self, *args: object) -> None:
            self.closed = True

        def collect(self) -> dict[str, Any]:
            return {"health": {"status": "ok"}, "items": []}

    monkeypatch.setattr(cli, "InventoryClient", FakeInventoryClient)
    assert cli.main(["inventory"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {"health": {"status": "ok"}, "items": []}
    assert token not in captured.out
    assert guild_id not in captured.out
    assert seen["settings"].token == token
    assert seen["settings"].guild_id == guild_id

    monkeypatch.delenv("DISCORD_INTEL_BOT_TOKEN")
    assert cli.main(["inventory"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error [inventory_config_invalid]" in captured.err
    assert guild_id not in captured.err
    assert token not in captured.err


def test_cli_version_option(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--version"])
    assert excinfo.value.code == 0
    assert "discord-intel 0.1.0" in capsys.readouterr().out
