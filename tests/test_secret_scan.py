from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from tests.helpers import discord_host, synthetic_id

ROOT = Path(__file__).resolve().parents[1]


def _load_scanner() -> ModuleType:
    path = ROOT / "scripts" / "secret_scan.py"
    spec = importlib.util.spec_from_file_location("discord_intel_secret_scan", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


SCANNER = _load_scanner()


def _rules(text: str) -> set[str]:
    return {rule for _line, rule in SCANNER.scan_text(text)}


def test_scan_text_detects_discord_webhook_without_values() -> None:
    url = (
        "https://"
        + discord_host()
        + "/api/v10/webhooks/"
        + synthetic_id(501)
        + "/"
        + "A" * 40
    )
    findings = SCANNER.scan_text(f"prefix\nsend to {url} now")
    assert (2, "discord-webhook-url") in findings
    assert {rule for _, rule in findings} == {
        "discord-webhook-url",
        "snowflake-id",
    }


def test_scan_text_detects_generic_webhook_and_token_shapes() -> None:
    generic = "https://" + "hooks.invalid" + "/api/webhooks/" + synthetic_id(502) + "/" + "B" * 30
    assert "generic-webhook-url" in _rules(generic)

    bot_token = "A" * 24 + "." + "B" * 8 + "." + "C" * 24
    assert "discord-bot-token" in _rules(f"token={bot_token}")
    assert "bot-authorization-header" in _rules("Authorization: " + "Bot " + "T" * 24)
    assert "bearer-token" in _rules("Authorization: " + "Bearer " + "Z" * 24)
    github_token = "ghp" + "_" + "a" * 36
    assert "github-token" in _rules(github_token)


def test_scan_text_detects_private_key_snowflake_and_personal_path() -> None:
    key_header = "-----BEGIN " + "RSA PRIVATE KEY" + "-----"
    assert "private-key-block" in _rules(key_header)
    assert "snowflake-id" in _rules(f"guild {synthetic_id(503)}")
    personal = "/" + "Users/" + "example/" + "project"
    assert "personal-path" in _rules(personal)
    assert SCANNER.scan_text("ordinary prose with 12345 and https://example.test/docs") == []


def test_scan_root_reports_paths_rules_and_never_echoes_values(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    secret_token = "C" * 40
    bad_url = "https://" + discord_host() + "/api/webhooks/" + synthetic_id(504) + "/" + secret_token
    (tmp_path / "clean.txt").write_text("A harmless line.\n", encoding="utf-8")
    (tmp_path / "bad.txt").write_text(f"line one\n{bad_url}\n", encoding="utf-8")

    findings, files_checked, notes = SCANNER.scan_root(tmp_path)
    assert files_checked == 2
    assert notes == []
    assert [(item.path, item.line, item.rule) for item in findings] == [
        ("bad.txt", 2, "discord-webhook-url"),
        ("bad.txt", 2, "generic-webhook-url"),
        ("bad.txt", 2, "snowflake-id"),
    ]
    assert "C" * 40 not in repr(findings)

    assert SCANNER.main(["--root", str(tmp_path), "--json"]) == 1
    captured = capsys.readouterr()
    parsed = json.loads(captured.out)
    assert parsed["findings"] == [
        {"path": "bad.txt", "line": 2, "rule": "discord-webhook-url"},
        {"path": "bad.txt", "line": 2, "rule": "generic-webhook-url"},
        {"path": "bad.txt", "line": 2, "rule": "snowflake-id"},
    ]
    assert bad_url not in captured.out + captured.err
    assert secret_token not in captured.out + captured.err

    (tmp_path / "bad.txt").write_text("clean now\n", encoding="utf-8")
    assert SCANNER.main(["--root", str(tmp_path)]) == 0
    captured = capsys.readouterr()
    assert "secret scan passed: 2 files checked, 0 findings" in captured.out
    assert captured.err == ""


def test_scan_root_respects_gitignore_in_git_checkout(tmp_path: Path) -> None:
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    (tmp_path / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    (tmp_path / "clean.txt").write_text("harmless\n", encoding="utf-8")
    ignored_url = (
        "https://"
        + discord_host()
        + "/api/webhooks/"
        + synthetic_id(505)
        + "/"
        + "D" * 40
    )
    (tmp_path / "ignored.txt").write_text(ignored_url + "\n", encoding="utf-8")
    findings, files_checked, _notes = SCANNER.scan_root(tmp_path)
    assert findings == []
    assert files_checked == 2


def test_scan_root_missing_directory_returns_usage_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    missing = tmp_path / "nope"
    assert SCANNER.main(["--root", str(missing)]) == 2
    captured = capsys.readouterr()
    assert "root directory does not exist" in captured.err
    assert captured.out == ""


def test_repository_tree_is_clean() -> None:
    findings, files_checked, notes = SCANNER.scan_root(ROOT)
    assert files_checked > 10
    assert notes == []
    assert findings == [], [finding.to_dict() for finding in findings]
