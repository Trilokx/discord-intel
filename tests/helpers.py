"""Synthetic helpers for tests. No value here is a real credential or ID."""

from __future__ import annotations

from typing import Any


def synthetic_id(number: int) -> str:
    """Build a 17-digit identifier-shaped value at runtime."""

    return str(10**16 + number)


def synthetic_webhook_token(label: str = "default") -> str:
    return f"synthetic-webhook-token-{label}-ABCDEF0123456789"


def synthetic_bot_token(label: str = "tests") -> str:
    return f"synthetic-bot-token-{label}-not-a-real-credential"


def discord_host() -> str:
    return "discord" + ".com"


def synthetic_webhook_url(
    *,
    host: str = "hooks.invalid",
    webhook_id: str | None = None,
    token: str | None = None,
    versioned: bool = False,
    suffix: str = "",
) -> str:
    ident = webhook_id or synthetic_id(1)
    secret = token or synthetic_webhook_token()
    version = "v10/" if versioned else ""
    return f"https://{host}/api/{version}webhooks/{ident}/{secret}{suffix}"


def base_channel_env(
    *,
    url: str | None = None,
    host: str = "hooks.invalid",
) -> dict[str, str]:
    target = url or synthetic_webhook_url(host=host, webhook_id=synthetic_id(1))
    return {
        "DISCORD_INTEL_CHANNELS": "alerts,reports",
        "DISCORD_INTEL_WEBHOOK_ALERTS": target,
        "DISCORD_INTEL_WEBHOOK_REPORTS": synthetic_webhook_url(
            host=host,
            webhook_id=synthetic_id(2),
            token=synthetic_webhook_token("reports"),
        ),
        "DISCORD_INTEL_ALLOWED_WEBHOOK_HOSTS": host,
    }


def json_response(status: int = 204, payload: Any = None, **kwargs: Any) -> Any:
    import httpx

    if payload is None:
        return httpx.Response(status, **kwargs)
    return httpx.Response(status, json=payload, **kwargs)
