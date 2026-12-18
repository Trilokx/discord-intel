from __future__ import annotations

import os
from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def clean_intel_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep host DISCORD_INTEL_* variables from affecting tests."""

    for key in list(os.environ):
        if key.startswith("DISCORD_INTEL_"):
            monkeypatch.delenv(key, raising=False)
    yield
