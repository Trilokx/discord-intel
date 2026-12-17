"""Read-only Discord Bot API inventory with strict output redaction."""

from __future__ import annotations

import math
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from ._version import __version__
from .errors import ErrorCode, InventoryError
from .postlog import to_utc_iso
from .redaction import (
    REDACTED_CHANNEL_ID,
    REDACTED_GUILD_ID,
    REDACTED_ID,
    REDACTED_ROLE_ID,
    REDACTED_TOKEN,
    REDACTED_USER_ID,
    REDACTED_WEBHOOK_ID,
    REDACTED_WEBHOOK_URL,
    Redactor,
)

DEFAULT_API_BASE_URL = "https://discord.com/api/v10"
_GUILD_ID_RE = re.compile(r"^[0-9]{17,20}$")
_USER_AGENT = f"discord-intel/{__version__}"

CHANNEL_TYPES: dict[int, str] = {
    0: "text",
    1: "direct_message",
    2: "voice",
    3: "group_direct_message",
    4: "category",
    5: "announcement",
    10: "announcement_thread",
    11: "public_thread",
    12: "private_thread",
    13: "stage",
    14: "directory",
    15: "forum",
    16: "media",
}
WEBHOOK_TYPES: dict[int, str] = {
    1: "incoming",
    2: "channel_follower",
    3: "application",
}


def _validate_api_base_url(url: str) -> str:
    if not isinstance(url, str) or not url.strip():
        raise InventoryError(
            ErrorCode.INVENTORY_CONFIG_INVALID,
            "Discord API base URL is empty.",
        )
    candidate = url.strip().rstrip("/")
    if any(character.isspace() for character in candidate):
        raise InventoryError(
            ErrorCode.INVENTORY_CONFIG_INVALID,
            "Discord API base URL contains whitespace.",
        )
    try:
        parsed = urlsplit(candidate)
        _ = parsed.port
    except ValueError:
        raise InventoryError(
            ErrorCode.INVENTORY_CONFIG_INVALID,
            "Discord API base URL is malformed.",
        ) from None
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise InventoryError(
            ErrorCode.INVENTORY_CONFIG_INVALID,
            "Discord API base URL must be an HTTPS URL with a hostname.",
        )
    if parsed.username is not None or parsed.password is not None:
        raise InventoryError(
            ErrorCode.INVENTORY_CONFIG_INVALID,
            "Discord API base URL must not embed credentials.",
        )
    if parsed.query or parsed.fragment:
        raise InventoryError(
            ErrorCode.INVENTORY_CONFIG_INVALID,
            "Discord API base URL must not contain a query or fragment.",
        )
    return candidate


@dataclass(frozen=True, repr=False)
class InventorySettings:
    """Configuration for the read-only inventory client."""

    token: str = field(repr=False)
    guild_id: str = field(repr=False)
    api_base_url: str = DEFAULT_API_BASE_URL
    timeout_seconds: float = 10.0

    def __post_init__(self) -> None:
        if not isinstance(self.token, str) or len(self.token) < 10 or any(
            not (33 <= ord(character) <= 126) for character in self.token
        ):
            raise InventoryError(
                ErrorCode.INVENTORY_CONFIG_INVALID,
                "Bot token is missing or malformed; it must be a single printable token value.",
            )
        if not isinstance(self.guild_id, str) or not _GUILD_ID_RE.fullmatch(self.guild_id):
            raise InventoryError(
                ErrorCode.INVENTORY_CONFIG_INVALID,
                "Guild ID is missing or malformed.",
            )
        normalized_base = _validate_api_base_url(self.api_base_url)
        object.__setattr__(self, "api_base_url", normalized_base)
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not math.isfinite(float(self.timeout_seconds))
            or float(self.timeout_seconds) <= 0
        ):
            raise InventoryError(
                ErrorCode.INVENTORY_CONFIG_INVALID,
                "Inventory timeout must be a positive finite number.",
            )
        object.__setattr__(self, "timeout_seconds", float(self.timeout_seconds))

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> InventorySettings:
        source = os.environ if env is None else env
        token = (source.get("DISCORD_INTEL_BOT_TOKEN") or "").strip()
        if not token:
            raise InventoryError(
                ErrorCode.INVENTORY_CONFIG_INVALID,
                "DISCORD_INTEL_BOT_TOKEN is not configured.",
            )
        guild_id = (source.get("DISCORD_INTEL_GUILD_ID") or "").strip()
        if not guild_id:
            raise InventoryError(
                ErrorCode.INVENTORY_CONFIG_INVALID,
                "DISCORD_INTEL_GUILD_ID is not configured.",
            )
        api_base = (
            source.get("DISCORD_INTEL_API_BASE_URL") or DEFAULT_API_BASE_URL
        ).strip()
        raw_timeout = (source.get("DISCORD_INTEL_ADMIN_TIMEOUT_SECONDS") or "").strip()
        timeout = 10.0
        if raw_timeout:
            try:
                timeout = float(raw_timeout)
            except ValueError:
                raise InventoryError(
                    ErrorCode.INVENTORY_CONFIG_INVALID,
                    "DISCORD_INTEL_ADMIN_TIMEOUT_SECONDS must be numeric.",
                ) from None
        return cls(
            token=token,
            guild_id=guild_id,
            api_base_url=api_base or DEFAULT_API_BASE_URL,
            timeout_seconds=timeout,
        )

    def __repr__(self) -> str:
        return (
            f"InventorySettings(token={REDACTED_TOKEN!r}, guild_id={REDACTED_GUILD_ID!r}, "
            f"api_base_url={self.api_base_url!r}, timeout_seconds={self.timeout_seconds!r})"
        )

    __str__ = __repr__


def _id_text(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _clean_name(value: Any, *, limit: int = 200) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split())
    return cleaned[:limit]


def _parse_retry_after(response: httpx.Response) -> float | None:
    header = response.headers.get("retry-after")
    if header:
        try:
            value = float(header.strip())
        except ValueError:
            value = None
        if value is not None and math.isfinite(value) and value >= 0:
            return value
    try:
        payload = response.json()
    except Exception:
        payload = None
    if isinstance(payload, Mapping):
        raw = payload.get("retry_after")
        if isinstance(raw, (int, float, str)) and not isinstance(raw, bool):
            try:
                value = float(raw)
            except ValueError:
                value = None
            if value is not None and math.isfinite(value) and value >= 0:
                return value
    return None


class InventoryClient:
    """Read-only Bot API inventory client.

    Only HTTP GET requests are issued. Token, webhook URLs, guild IDs, and
    channel IDs are redacted from the returned report.
    """

    def __init__(
        self,
        settings: InventorySettings,
        *,
        http_client: httpx.Client | None = None,
        redactor: Redactor | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not isinstance(settings, InventorySettings):
            raise InventoryError(
                ErrorCode.INVENTORY_CONFIG_INVALID,
                "InventorySettings are required.",
            )
        self.settings = settings
        self.redactor = (redactor or Redactor()).extend(
            tokens=(settings.token,),
            guild_ids=(settings.guild_id,),
        )
        self._headers = {
            "Authorization": f"Bot {settings.token}",
            "Accept": "application/json",
            "User-Agent": _USER_AGENT,
        }
        self._clock = clock or (lambda: datetime.now(UTC))
        self._owns_http = http_client is None
        self.http_client = http_client or httpx.Client(
            timeout=settings.timeout_seconds,
            follow_redirects=False,
            headers={"User-Agent": _USER_AGENT},
        )

    def __repr__(self) -> str:
        return "InventoryClient(token=<redacted>, guild_id=<redacted>)"

    def close(self) -> None:
        if self._owns_http:
            self.http_client.close()

    def __enter__(self) -> InventoryClient:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _request_json(self, path: str, expected_type: type[Any]) -> Any:
        url = self.settings.api_base_url + path
        try:
            response = self.http_client.get(
                url,
                headers=self._headers,
                timeout=self.settings.timeout_seconds,
                follow_redirects=False,
            )
        except httpx.TimeoutException:
            raise InventoryError(
                ErrorCode.INVENTORY_TIMEOUT,
                "Discord API request timed out.",
            ) from None
        except httpx.HTTPError:
            raise InventoryError(
                ErrorCode.INVENTORY_NETWORK,
                "Discord API request failed.",
            ) from None

        status = int(response.status_code)
        if not 200 <= status < 300:
            if status == 401:
                raise InventoryError(
                    ErrorCode.INVENTORY_UNAUTHORIZED,
                    "Discord rejected the bot credentials.",
                    http_status=status,
                )
            if status == 403:
                raise InventoryError(
                    ErrorCode.INVENTORY_FORBIDDEN,
                    "The bot lacks permission for this read-only request.",
                    http_status=status,
                )
            if status == 404:
                raise InventoryError(
                    ErrorCode.INVENTORY_NOT_FOUND,
                    "The requested Discord resource was not found.",
                    http_status=status,
                )
            if status == 429:
                raise InventoryError(
                    ErrorCode.INVENTORY_RATE_LIMITED,
                    "Discord rate limited the read-only request.",
                    http_status=status,
                    retry_after=_parse_retry_after(response),
                )
            if 400 <= status < 500:
                raise InventoryError(
                    ErrorCode.INVENTORY_HTTP_CLIENT_ERROR,
                    "Discord rejected the read-only request.",
                    http_status=status,
                )
            if 500 <= status < 600:
                raise InventoryError(
                    ErrorCode.INVENTORY_HTTP_SERVER_ERROR,
                    "Discord returned a server error.",
                    http_status=status,
                )
            raise InventoryError(
                ErrorCode.INVENTORY_UNEXPECTED_STATUS,
                "Discord returned an unexpected HTTP status.",
                http_status=status,
            )
        try:
            payload = response.json()
        except Exception:
            raise InventoryError(
                ErrorCode.INVENTORY_BAD_RESPONSE,
                "Discord API returned invalid JSON.",
                http_status=status,
            ) from None
        if not isinstance(payload, expected_type):
            raise InventoryError(
                ErrorCode.INVENTORY_BAD_RESPONSE,
                "Discord API returned an unexpected response shape.",
                http_status=status,
            )
        return payload

    @staticmethod
    def _require_items(raw: list[Any], label: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                raise InventoryError(
                    ErrorCode.INVENTORY_BAD_RESPONSE,
                    f"Discord API returned a malformed {label} list.",
                )
            items.append(item)
        return items

    def _optional_list(self, path: str, label: str) -> tuple[list[dict[str, Any]], str | None]:
        try:
            raw = self._request_json(path, list)
            return self._require_items(raw, label), None
        except InventoryError as error:
            if error.code in (ErrorCode.INVENTORY_FORBIDDEN, ErrorCode.INVENTORY_NOT_FOUND):
                return [], error.code.value
            raise

    def collect(self) -> dict[str, Any]:
        """Collect a redacted, read-only health and admin inventory snapshot."""

        guild_id = self.settings.guild_id
        bot_raw = self._request_json("/users/@me", dict)
        guild_raw = self._request_json(f"/guilds/{guild_id}", dict)
        channels = self._require_items(
            self._request_json(f"/guilds/{guild_id}/channels", list),
            "channel",
        )
        roles, roles_error = self._optional_list(
            f"/guilds/{guild_id}/roles",
            "role",
        )
        webhooks, webhooks_error = self._optional_list(
            f"/guilds/{guild_id}/webhooks",
            "webhook",
        )

        channel_refs: dict[str, str] = {}
        channel_ids: set[str] = set()
        all_ids: set[str] = set()
        for index, raw_channel in enumerate(channels, start=1):
            raw_id = _id_text(raw_channel.get("id"))
            if raw_id is None:
                raise InventoryError(
                    ErrorCode.INVENTORY_BAD_RESPONSE,
                    "Discord API returned a channel without an ID.",
                )
            channel_refs[raw_id] = f"channel-{index:03d}"
            channel_ids.add(raw_id)
            for key in ("guild_id", "parent_id"):
                extra = _id_text(raw_channel.get(key))
                if extra is not None:
                    all_ids.add(extra)

        rendered_channels: list[dict[str, Any]] = []
        for raw_channel in channels:
            raw_id = _id_text(raw_channel.get("id")) or ""
            parent_id = _id_text(raw_channel.get("parent_id"))
            type_code = raw_channel.get("type")
            if isinstance(type_code, bool) or not isinstance(type_code, int):
                type_code = None
            position = raw_channel.get("position")
            if isinstance(position, bool) or not isinstance(position, int):
                position = None
            rendered_channels.append(
                {
                    "ref": channel_refs[raw_id],
                    "id": REDACTED_CHANNEL_ID,
                    "name": _clean_name(raw_channel.get("name")),
                    "type": CHANNEL_TYPES.get(type_code, "unknown") if type_code is not None else "unknown",
                    "parent_ref": channel_refs.get(parent_id) if parent_id else None,
                    "parent_id": REDACTED_CHANNEL_ID if parent_id else None,
                    "position": position,
                }
            )

        rendered_roles: list[dict[str, Any]] = []
        for raw_role in roles:
            raw_id = _id_text(raw_role.get("id"))
            if raw_id is None:
                raise InventoryError(
                    ErrorCode.INVENTORY_BAD_RESPONSE,
                    "Discord API returned a role without an ID.",
                )
            all_ids.add(raw_id)
            role_position = raw_role.get("position")
            if isinstance(role_position, bool) or not isinstance(role_position, int):
                role_position = None
            rendered_roles.append(
                {
                    "id": REDACTED_ROLE_ID,
                    "name": _clean_name(raw_role.get("name")),
                    "position": role_position,
                    "managed": bool(raw_role.get("managed", False)),
                }
            )

        rendered_webhooks: list[dict[str, Any]] = []
        webhook_urls: list[str] = []
        webhook_tokens: list[str] = []
        for index, raw_webhook in enumerate(webhooks, start=1):
            raw_id = _id_text(raw_webhook.get("id"))
            if raw_id is None:
                raise InventoryError(
                    ErrorCode.INVENTORY_BAD_RESPONSE,
                    "Discord API returned a webhook without an ID.",
                )
            all_ids.add(raw_id)
            raw_channel_id = _id_text(raw_webhook.get("channel_id"))
            if raw_channel_id is not None:
                channel_ids.add(raw_channel_id)
                all_ids.add(raw_channel_id)
            raw_url = raw_webhook.get("url")
            url_value: str | None = None
            if isinstance(raw_url, str) and raw_url.strip():
                webhook_urls.append(raw_url.strip())
                url_value = REDACTED_WEBHOOK_URL
            raw_token = raw_webhook.get("token")
            if isinstance(raw_token, str) and len(raw_token) >= 4:
                webhook_tokens.append(raw_token)
            webhook_type = raw_webhook.get("type")
            if isinstance(webhook_type, bool) or not isinstance(webhook_type, int):
                webhook_type = None
            rendered_webhooks.append(
                {
                    "ref": f"webhook-{index:03d}",
                    "id": REDACTED_WEBHOOK_ID,
                    "channel_id": REDACTED_CHANNEL_ID if raw_channel_id else None,
                    "channel_ref": channel_refs.get(raw_channel_id) if raw_channel_id else None,
                    "name": _clean_name(raw_webhook.get("name")),
                    "type": WEBHOOK_TYPES.get(webhook_type, "unknown") if webhook_type is not None else "unknown",
                    "url": url_value,
                    "has_token": bool(raw_token),
                }
            )

        for key in ("id", "owner_id", "application_id"):
            extra = _id_text(guild_raw.get(key))
            if extra is not None:
                all_ids.add(extra)
        for key in ("id",):
            extra = _id_text(bot_raw.get(key))
            if extra is not None:
                all_ids.add(extra)

        owner_present = _id_text(guild_raw.get("owner_id")) is not None
        bot_id_present = _id_text(bot_raw.get("id")) is not None
        now = self._clock()
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            now = datetime.now(UTC)

        notes: list[str] = []
        if roles_error is not None:
            notes.append(f"roles_unavailable:{roles_error}")
        if webhooks_error is not None:
            notes.append(f"webhooks_unavailable:{webhooks_error}")
        partial = bool(notes)
        report: dict[str, Any] = {
            "schema_version": 1,
            "generated_at": to_utc_iso(now),
            "bot": {
                "id": REDACTED_USER_ID if bot_id_present else REDACTED_ID,
                "username": _clean_name(bot_raw.get("username")),
            },
            "guild": {
                "id": REDACTED_GUILD_ID,
                "name": _clean_name(guild_raw.get("name")),
                "owner_id": REDACTED_USER_ID if owner_present else None,
            },
            "channels": rendered_channels,
            "roles": {
                "status": "ok" if roles_error is None else "unavailable",
                "error_code": roles_error,
                "items": rendered_roles,
            },
            "webhooks": {
                "status": "ok" if webhooks_error is None else "unavailable",
                "error_code": webhooks_error,
                "items": rendered_webhooks,
            },
            "health": {
                "status": "partial" if partial else "ok",
                "channel_count": len(rendered_channels),
                "text_channel_count": sum(
                    1 for item in rendered_channels if item["type"] == "text"
                ),
                "role_count": len(rendered_roles) if roles_error is None else None,
                "webhook_count": len(rendered_webhooks) if webhooks_error is None else None,
                "notes": notes,
            },
            "redaction": {
                "tokens": True,
                "webhook_urls": True,
                "guild_ids": True,
                "channel_ids": True,
            },
        }

        other_ids = all_ids - channel_ids - {guild_id}
        final_redactor = self.redactor.extend(
            webhook_urls=webhook_urls,
            tokens=webhook_tokens,
            channel_ids=channel_ids,
            ids=other_ids,
        )
        scrubbed = final_redactor.redact_value(report)
        assert isinstance(scrubbed, dict)
        return scrubbed


__all__ = [
    "CHANNEL_TYPES",
    "DEFAULT_API_BASE_URL",
    "InventoryClient",
    "InventorySettings",
    "WEBHOOK_TYPES",
]
