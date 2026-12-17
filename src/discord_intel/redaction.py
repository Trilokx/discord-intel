"""Redaction helpers for webhook URLs, tokens, and sensitive identifiers."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

REDACTED = "[REDACTED]"
REDACTED_TOKEN = "[REDACTED_TOKEN]"
REDACTED_WEBHOOK_URL = "[REDACTED_WEBHOOK_URL]"
REDACTED_GUILD_ID = "[REDACTED_GUILD_ID]"
REDACTED_CHANNEL_ID = "[REDACTED_CHANNEL_ID]"
REDACTED_ROLE_ID = "[REDACTED_ROLE_ID]"
REDACTED_USER_ID = "[REDACTED_USER_ID]"
REDACTED_WEBHOOK_ID = "[REDACTED_WEBHOOK_ID]"
REDACTED_ID = "[REDACTED_ID]"

_WEBHOOK_URL_RE = re.compile(
    r"https?://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/"
    r"\d+/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*(?:\?[^\s\"'<>]*)?",
    re.IGNORECASE,
)
_GENERIC_WEBHOOK_URL_RE = re.compile(
    r"https?://[A-Za-z0-9.-]+(?::\d+)?/api/webhooks/"
    r"\d+/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*(?:\?[^\s\"'<>]*)?",
    re.IGNORECASE,
)
_BOT_AUTH_RE = re.compile(r"(?i)\bBot\s+[A-Za-z0-9._~+/=-]{20,}")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{20,}")
_DISCORD_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{20,}"
    r"(?![A-Za-z0-9_-])"
)


def _clean_literals(values: Iterable[str], *, min_length: int = 4) -> tuple[str, ...]:
    cleaned = {value for value in values if isinstance(value, str) and len(value) >= min_length}
    return tuple(sorted(cleaned, key=len, reverse=True))


class Redactor:
    """Replace known secrets and secret-like patterns in text.

    Explicit values are replaced first (longest first), then generic patterns
    for Discord webhook URLs, Discord bot tokens, and HTTP auth headers.
    """

    def __init__(
        self,
        *,
        webhook_urls: Iterable[str] = (),
        tokens: Iterable[str] = (),
        guild_ids: Iterable[str] = (),
        channel_ids: Iterable[str] = (),
        ids: Iterable[str] = (),
        secrets: Iterable[str] = (),
    ) -> None:
        self._webhook_urls = _clean_literals(webhook_urls)
        self._tokens = _clean_literals(tokens)
        self._guild_ids = _clean_literals(guild_ids)
        self._channel_ids = _clean_literals(channel_ids)
        self._ids = _clean_literals(ids)
        self._secrets = _clean_literals(secrets)
        self._url_replacements = tuple((value, REDACTED_WEBHOOK_URL) for value in self._webhook_urls)
        self._token_replacements = tuple((value, REDACTED_TOKEN) for value in self._tokens)
        other: list[tuple[str, str]] = []
        other.extend((value, REDACTED) for value in self._secrets)
        other.extend((value, REDACTED_GUILD_ID) for value in self._guild_ids)
        other.extend((value, REDACTED_CHANNEL_ID) for value in self._channel_ids)
        other.extend((value, REDACTED_ID) for value in self._ids)
        self._other_replacements = tuple(
            sorted(other, key=lambda item: len(item[0]), reverse=True)
        )

    def extend(
        self,
        *,
        webhook_urls: Iterable[str] = (),
        tokens: Iterable[str] = (),
        guild_ids: Iterable[str] = (),
        channel_ids: Iterable[str] = (),
        ids: Iterable[str] = (),
        secrets: Iterable[str] = (),
    ) -> Redactor:
        """Return a new redactor with additional known values."""

        return Redactor(
            webhook_urls=(*self._webhook_urls, *webhook_urls),
            tokens=(*self._tokens, *tokens),
            guild_ids=(*self._guild_ids, *guild_ids),
            channel_ids=(*self._channel_ids, *channel_ids),
            ids=(*self._ids, *ids),
            secrets=(*self._secrets, *secrets),
        )

    def redact(self, text: str) -> str:
        """Return ``text`` with known secrets and secret-like patterns replaced."""

        if not isinstance(text, str):
            text = str(text)
        result = text
        # 1. Full known webhook URLs, so a URL is replaced as a unit.
        for value, replacement in self._url_replacements:
            result = result.replace(value, replacement)
        # 2. Any remaining webhook-shaped URL, even if it contains a known token.
        result = _WEBHOOK_URL_RE.sub(REDACTED_WEBHOOK_URL, result)
        result = _GENERIC_WEBHOOK_URL_RE.sub(REDACTED_WEBHOOK_URL, result)
        # 3. Known tokens and token-shaped auth headers/tokens.
        for value, replacement in self._token_replacements:
            result = result.replace(value, replacement)
        result = _BOT_AUTH_RE.sub(f"Bot {REDACTED_TOKEN}", result)
        result = _BEARER_RE.sub(f"Bearer {REDACTED_TOKEN}", result)
        result = _DISCORD_TOKEN_RE.sub(REDACTED_TOKEN, result)
        # 4. Other registered identifiers and generic secrets.
        for value, replacement in self._other_replacements:
            result = result.replace(value, replacement)
        return result

    # Alias commonly used by callers that treat redaction as scrubbing.
    scrub = redact

    def redact_value(self, value: Any) -> Any:
        """Recursively redact string values in mappings and sequences."""

        if isinstance(value, str):
            return self.redact(value)
        if isinstance(value, Mapping):
            return {key: self.redact_value(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.redact_value(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact_value(item) for item in value)
        return value
