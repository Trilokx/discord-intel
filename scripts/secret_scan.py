#!/usr/bin/env python3
"""Scan repository text for Discord secrets, snowflake-like IDs, and private paths.

The scanner only reports file, line number, and rule name. It never prints a
matched value. Findings are truncated to rule names so CI logs stay safe.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_FILE_BYTES = 5_000_000
_SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        "dist",
        "build",
        ".eggs",
        "node_modules",
        "var",
    }
)
_BINARY_SUFFIXES = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".zip",
        ".gz",
        ".tar",
        ".whl",
        ".pyc",
        ".pyo",
        ".sqlite",
        ".sqlite3",
        ".db",
    }
)


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: re.Pattern[str]


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "line": self.line, "rule": self.rule}


def build_rules() -> tuple[Rule, ...]:
    """Build secret patterns without embedding any matching value in this file."""

    rules = [
        Rule(
            "discord-webhook-url",
            re.compile(
                r"https?://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?"
                r"webhooks/[0-9]{5,}/[A-Za-z0-9._-]{10,}(?:/[A-Za-z0-9._-]+)*",
                re.IGNORECASE,
            ),
        ),
        Rule(
            "generic-webhook-url",
            re.compile(
                r"https?://[A-Za-z0-9.-]+(?::\d+)?/api/webhooks/"
                r"[0-9]{5,}/[A-Za-z0-9._-]{10,}(?:/[A-Za-z0-9._-]+)*",
                re.IGNORECASE,
            ),
        ),
        Rule(
            "discord-bot-token",
            re.compile(
                r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{20,}\."
                r"[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_-])"
            ),
        ),
        Rule(
            "bot-authorization-header",
            re.compile(r"\bBot\s+[A-Za-z0-9._-]{20,}"),
        ),
        Rule(
            "bearer-token",
            re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{24,}=*"),
        ),
        Rule(
            "github-token",
            re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"),
        ),
        Rule(
            "private-key-block",
            re.compile("-----BEGIN " + r"[A-Z ]*" + "PRIVATE KEY-----"),
        ),
        Rule(
            "snowflake-id",
            re.compile(r"(?<![0-9A-Za-z])[0-9]{17,20}(?![0-9A-Za-z])"),
        ),
        Rule(
            "personal-path",
            re.compile("(?:/" + "Users/|/" + "home/)" + r"[A-Za-z0-9._-]+/"),
        ),
    ]
    return tuple(rules)


RULES = build_rules()


def scan_text(text: str) -> list[tuple[int, str]]:
    """Return (line_number, rule_name) pairs for suspicious text."""

    matches: list[tuple[int, str]] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        for rule in RULES:
            for _ in rule.pattern.finditer(line):
                matches.append((line_number, rule.name))
                break
    return matches


def _git_files(root: Path) -> list[Path] | None:
    try:
        completed = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
            ],
            check=False,
            capture_output=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    paths: list[Path] = []
    for entry in completed.stdout.split(b"\x00"):
        if not entry:
            continue
        relative = entry.decode("utf-8", "surrogateescape")
        path = root / relative
        if path.is_file() and not path.is_symlink():
            paths.append(path)
    return sorted(set(paths))


def _walk_files(root: Path) -> Iterator[Path]:
    for current_dir, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if name not in _SKIP_DIRS)
        for filename in sorted(filenames):
            path = Path(current_dir) / filename
            if not path.is_file() or path.is_symlink():
                continue
            yield path


def collect_files(root: Path) -> list[Path]:
    """List tracked and untracked non-ignored files, or walk when not a git repo."""

    git_files = _git_files(root)
    if git_files is not None:
        return git_files
    return sorted(_walk_files(root))


def scan_root(root: Path) -> tuple[list[Finding], int, list[str]]:
    """Scan a root directory. Returns findings, files checked, and scan notes."""

    root = root.resolve()
    findings: list[Finding] = []
    notes: list[str] = []
    files = collect_files(root)
    for path in files:
        relative = path.relative_to(root).as_posix()
        if path.suffix.lower() in _BINARY_SUFFIXES:
            continue
        try:
            size = path.stat().st_size
        except OSError:
            notes.append(f"{relative}: unreadable")
            continue
        if size > MAX_FILE_BYTES:
            findings.append(Finding(relative, 1, "file-too-large"))
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            notes.append(f"{relative}: unreadable")
            continue
        if b"\x00" in raw[:8192]:
            continue
        text = raw.decode("utf-8", "replace")
        seen: set[tuple[int, str]] = set()
        for line_number, rule_name in scan_text(text):
            if (line_number, rule_name) in seen:
                continue
            seen.add((line_number, rule_name))
            findings.append(Finding(relative, line_number, rule_name))
    return findings, len(files), notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Scan repository text for Discord secrets, snowflake-like IDs, and private paths."
    )
    parser.add_argument("--root", default=".", help="Repository root to scan.")
    parser.add_argument("--json", action="store_true", help="Emit findings as JSON.")
    args = parser.parse_args(argv)
    root = Path(args.root)
    if not root.is_dir():
        print("secret scan failed: root directory does not exist", file=sys.stderr)
        return 2
    findings, files_checked, notes = scan_root(root)
    for note in notes:
        print(f"note: {note}", file=sys.stderr)
    if args.json:
        print(
            json.dumps(
                {
                    "files_checked": files_checked,
                    "findings": [finding.to_dict() for finding in findings],
                },
                indent=2,
                sort_keys=True,
            )
        )
    else:
        for finding in findings:
            print(f"{finding.path}:{finding.line}: {finding.rule}")
        if findings:
            print(
                f"secret scan failed: {len(findings)} finding(s) in {files_checked} files",
                file=sys.stderr,
            )
        else:
            print(f"secret scan passed: {files_checked} files checked, 0 findings")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
