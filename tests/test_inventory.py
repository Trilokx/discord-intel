from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from discord_intel.errors import ErrorCode, InventoryError
from discord_intel.inventory import InventoryClient, InventorySettings
from tests.helpers import (
    synthetic_bot_token,
    synthetic_id,
    synthetic_webhook_url,
)

NOW = datetime(2026, 2, 1, 12, 0, tzinfo=UTC)


def _make_client(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    guild_id: str | None = None,
    token: str | None = None,
    base_url: str = "https://discord.test/api/v10",
    **settings_kwargs: Any,
) -> tuple[InventoryClient, InventorySettings, str, str]:
    actual_guild = guild_id or synthetic_id(100)
    actual_token = token or synthetic_bot_token("inventory")
    settings = InventorySettings(
        token=actual_token,
        guild_id=actual_guild,
        api_base_url=base_url,
        **settings_kwargs,
    )
    http_client = httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url=base_url,
    )
    client = InventoryClient(settings, http_client=http_client, clock=lambda: NOW)
    return client, settings, actual_guild, actual_token


def _standard_handler(
    requests: list[httpx.Request],
    *,
    guild_id: str,
    bot_id: str,
    owner_id: str,
    category_id: str,
    channel_id: str,
    role_id: str,
    webhook_id: str,
    webhook_token: str,
    webhook_url: str,
    token: str,
    roles_status: int = 200,
    webhooks_status: int = 200,
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if request.headers.get("authorization") != f"Bot {token}":
            return httpx.Response(401, json={"message": "synthetic unauthorized"})
        if path.endswith("/users/@me"):
            return httpx.Response(200, json={"id": int(bot_id), "username": "Example Bot"})
        if path.endswith(f"/guilds/{guild_id}"):
            return httpx.Response(
                200,
                json={
                    "id": guild_id,
                    "name": "Example Guild",
                    "owner_id": owner_id,
                    "features": ["COMMUNITY"],
                },
            )
        if path.endswith(f"/guilds/{guild_id}/channels"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": category_id,
                        "name": "General",
                        "type": 4,
                        "position": 0,
                    },
                    {
                        "id": channel_id,
                        "name": "releases",
                        "type": 0,
                        "position": 1,
                        "parent_id": category_id,
                    },
                ],
            )
        if path.endswith(f"/guilds/{guild_id}/roles"):
            if roles_status != 200:
                return httpx.Response(roles_status, json={"message": "synthetic roles"})
            return httpx.Response(
                200,
                json=[
                    {
                        "id": role_id,
                        "name": "publishers",
                        "position": 1,
                        "managed": False,
                    }
                ],
            )
        if path.endswith(f"/guilds/{guild_id}/webhooks"):
            if webhooks_status != 200:
                return httpx.Response(webhooks_status, json={"message": "synthetic hooks"})
            return httpx.Response(
                200,
                json=[
                    {
                        "id": webhook_id,
                        "channel_id": channel_id,
                        "name": "Release hook",
                        "type": 1,
                        "url": webhook_url,
                        "token": webhook_token,
                    }
                ],
            )
        return httpx.Response(404, json={"message": "synthetic not found"})

    return handler


def _ids() -> dict[str, str]:
    return {
        "guild_id": synthetic_id(100),
        "bot_id": synthetic_id(105),
        "owner_id": synthetic_id(106),
        "category_id": synthetic_id(102),
        "channel_id": synthetic_id(101),
        "role_id": synthetic_id(103),
        "webhook_id": synthetic_id(104),
    }


def test_collect_read_only_inventory_redacts_all_sensitive_values() -> None:
    ids = _ids()
    bot_token = synthetic_bot_token("inventory-main")
    webhook_token = "synthetic-inventory-webhook-token-123456"
    webhook_url = synthetic_webhook_url(
        host="hooks.invalid",
        webhook_id=ids["webhook_id"],
        token=webhook_token,
    )
    token = bot_token
    requests: list[httpx.Request] = []
    handler = _standard_handler(
        requests,
        token=token,
        webhook_url=webhook_url,
        webhook_token=webhook_token,
        **ids,
    )
    client, settings, guild_id, actual_token = _make_client(
        handler,
        guild_id=ids["guild_id"],
        token=bot_token,
    )
    with client:
        report = client.collect()

    assert [request.method for request in requests] == ["GET"] * 5
    assert [request.url.path for request in requests] == [
        "/api/v10/users/@me",
        f"/api/v10/guilds/{ids['guild_id']}",
        f"/api/v10/guilds/{ids['guild_id']}/channels",
        f"/api/v10/guilds/{ids['guild_id']}/roles",
        f"/api/v10/guilds/{ids['guild_id']}/webhooks",
    ]
    for request in requests:
        assert request.headers["authorization"] == f"Bot {actual_token}"
        assert request.headers["user-agent"].startswith("discord-intel/")

    assert report["schema_version"] == 1
    assert report["generated_at"] == "2026-02-01T12:00:00.000000Z"
    assert report["bot"] == {"id": "[REDACTED_USER_ID]", "username": "Example Bot"}
    assert report["guild"] == {
        "id": "[REDACTED_GUILD_ID]",
        "name": "Example Guild",
        "owner_id": "[REDACTED_USER_ID]",
    }
    assert report["channels"] == [
        {
            "ref": "channel-001",
            "id": "[REDACTED_CHANNEL_ID]",
            "name": "General",
            "type": "category",
            "parent_ref": None,
            "parent_id": None,
            "position": 0,
        },
        {
            "ref": "channel-002",
            "id": "[REDACTED_CHANNEL_ID]",
            "name": "releases",
            "type": "text",
            "parent_ref": "channel-001",
            "parent_id": "[REDACTED_CHANNEL_ID]",
            "position": 1,
        },
    ]
    assert report["roles"] == {
        "status": "ok",
        "error_code": None,
        "items": [
            {
                "id": "[REDACTED_ROLE_ID]",
                "name": "publishers",
                "position": 1,
                "managed": False,
            }
        ],
    }
    assert report["webhooks"] == {
        "status": "ok",
        "error_code": None,
        "items": [
            {
                "ref": "webhook-001",
                "id": "[REDACTED_WEBHOOK_ID]",
                "channel_id": "[REDACTED_CHANNEL_ID]",
                "channel_ref": "channel-002",
                "name": "Release hook",
                "type": "incoming",
                "url": "[REDACTED_WEBHOOK_URL]",
                "has_token": True,
            }
        ],
    }
    assert report["health"] == {
        "status": "ok",
        "channel_count": 2,
        "text_channel_count": 1,
        "role_count": 1,
        "webhook_count": 1,
        "notes": [],
    }
    assert report["redaction"] == {
        "tokens": True,
        "webhook_urls": True,
        "guild_ids": True,
        "channel_ids": True,
    }

    serialized = json.dumps(report, sort_keys=True)
    for raw_value in (
        bot_token,
        webhook_token,
        webhook_url,
        ids["guild_id"],
        ids["bot_id"],
        ids["owner_id"],
        ids["category_id"],
        ids["channel_id"],
        ids["role_id"],
        ids["webhook_id"],
    ):
        assert raw_value not in serialized
    assert "Example Guild" in serialized
    assert "releases" in serialized

    assert bot_token not in repr(settings)
    assert ids["guild_id"] not in repr(settings)
    assert bot_token not in str(settings)
    assert bot_token not in repr(client)
    assert ids["guild_id"] not in repr(client)


def test_discovered_names_are_scrubbed_of_ids_tokens_and_urls() -> None:
    ids = _ids()
    bot_token = synthetic_bot_token("scrub")
    webhook_token = "synthetic-scrub-webhook-token-987654"
    webhook_url = synthetic_webhook_url(
        host="hooks.invalid",
        webhook_id=ids["webhook_id"],
        token=webhook_token,
    )
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path.endswith("/users/@me"):
            return httpx.Response(200, json={"id": ids["bot_id"], "username": "Example Bot"})
        if path.endswith(f"/guilds/{ids['guild_id']}"):
            return httpx.Response(
                200,
                json={"id": ids["guild_id"], "name": f"guild-{ids['guild_id']}"},
            )
        if path.endswith(f"/guilds/{ids['guild_id']}/channels"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": ids["channel_id"],
                        "name": f"leak {ids['channel_id']} {bot_token}",
                        "type": 0,
                        "position": 0,
                    }
                ],
            )
        if path.endswith(f"/guilds/{ids['guild_id']}/roles"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": ids["role_id"],
                        "name": f"role {ids['role_id']} {webhook_url}",
                        "position": 0,
                        "managed": False,
                    }
                ],
            )
        if path.endswith(f"/guilds/{ids['guild_id']}/webhooks"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": ids["webhook_id"],
                        "channel_id": ids["channel_id"],
                        "name": "hook",
                        "type": 1,
                        "url": webhook_url,
                        "token": webhook_token,
                    }
                ],
            )
        return httpx.Response(404, json={"message": "not found"})

    client, _, _, _ = _make_client(
        handler,
        guild_id=ids["guild_id"],
        token=bot_token,
    )
    report = client.collect()
    serialized = json.dumps(report, sort_keys=True)
    for raw in (bot_token, webhook_token, webhook_url, *ids.values()):
        assert raw not in serialized
    assert "[REDACTED_GUILD_ID]" in report["guild"]["name"]
    assert "[REDACTED_CHANNEL_ID]" in report["channels"][0]["name"]
    assert "[REDACTED_TOKEN]" in report["channels"][0]["name"]
    assert "[REDACTED_ID]" in report["roles"]["items"][0]["name"]
    assert "[REDACTED_WEBHOOK_URL]" in report["roles"]["items"][0]["name"]


def test_optional_endpoint_permission_failures_are_partial_health() -> None:
    ids = _ids()
    bot_token = synthetic_bot_token("partial")
    webhook_token = "synthetic-partial-webhook-token-123"
    webhook_url = synthetic_webhook_url(
        host="hooks.invalid",
        webhook_id=ids["webhook_id"],
        token=webhook_token,
    )
    requests: list[httpx.Request] = []
    handler = _standard_handler(
        requests,
        token=bot_token,
        webhook_url=webhook_url,
        webhook_token=webhook_token,
        roles_status=403,
        webhooks_status=404,
        **ids,
    )
    client, _, _, _ = _make_client(handler, guild_id=ids["guild_id"], token=bot_token)
    report = client.collect()
    assert report["roles"] == {
        "status": "unavailable",
        "error_code": "inventory_forbidden",
        "items": [],
    }
    assert report["webhooks"] == {
        "status": "unavailable",
        "error_code": "inventory_not_found",
        "items": [],
    }
    assert report["health"]["status"] == "partial"
    assert report["health"]["role_count"] is None
    assert report["health"]["webhook_count"] is None
    assert report["health"]["channel_count"] == 2
    assert report["health"]["notes"] == [
        "roles_unavailable:inventory_forbidden",
        "webhooks_unavailable:inventory_not_found",
    ]
    assert all(request.method == "GET" for request in requests)


def test_optional_endpoint_server_error_aborts_snapshot() -> None:
    ids = _ids()
    bot_token = synthetic_bot_token("optional500")
    requests: list[httpx.Request] = []
    handler = _standard_handler(
        requests,
        token=bot_token,
        webhook_url=synthetic_webhook_url(host="hooks.invalid"),
        webhook_token="synthetic-token-value",
        webhooks_status=500,
        **ids,
    )
    client, _, _, _ = _make_client(handler, guild_id=ids["guild_id"], token=bot_token)
    with pytest.raises(InventoryError) as excinfo:
        client.collect()
    assert excinfo.value.code is ErrorCode.INVENTORY_HTTP_SERVER_ERROR
    assert excinfo.value.http_status == 500


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, ErrorCode.INVENTORY_UNAUTHORIZED),
        (403, ErrorCode.INVENTORY_FORBIDDEN),
        (404, ErrorCode.INVENTORY_NOT_FOUND),
        (400, ErrorCode.INVENTORY_HTTP_CLIENT_ERROR),
        (418, ErrorCode.INVENTORY_HTTP_CLIENT_ERROR),
        (500, ErrorCode.INVENTORY_HTTP_SERVER_ERROR),
        (302, ErrorCode.INVENTORY_UNEXPECTED_STATUS),
    ],
)
def test_channel_endpoint_http_errors_are_safe(
    status: int,
    expected: ErrorCode,
) -> None:
    ids = _ids()
    bot_token = synthetic_bot_token("http-error")
    requests: list[httpx.Request] = []
    secret_body = {
        "message": f"body {bot_token} {ids['guild_id']} {ids['channel_id']}",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path.endswith("/users/@me"):
            return httpx.Response(200, json={"id": ids["bot_id"], "username": "Example Bot"})
        if path.endswith(f"/guilds/{ids['guild_id']}"):
            return httpx.Response(200, json={"id": ids["guild_id"], "name": "Guild"})
        return httpx.Response(status, json=secret_body)

    client, _, _, _ = _make_client(handler, guild_id=ids["guild_id"], token=bot_token)
    with pytest.raises(InventoryError) as excinfo:
        client.collect()
    error = excinfo.value
    assert error.code is expected
    assert error.http_status == status
    for text in (str(error), repr(error)):
        for raw in (bot_token, ids["guild_id"], ids["channel_id"], str(requests[-1].url)):
            assert raw not in text
    assert len(requests) == 3


def test_inventory_429_retry_after_is_safe_and_parsed() -> None:
    ids = _ids()
    bot_token = synthetic_bot_token("429")

    def make_handler(
        response_factory: Callable[[], httpx.Response],
        requests: list[httpx.Request],
    ) -> Callable[[httpx.Request], httpx.Response]:
        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.url.path.endswith("/users/@me"):
                return httpx.Response(200, json={"id": ids["bot_id"], "username": "Bot"})
            if request.url.path.endswith(f"/guilds/{ids['guild_id']}"):
                return httpx.Response(200, json={"id": ids["guild_id"], "name": "Guild"})
            return response_factory()

        return handler

    for response_factory in (
        lambda: httpx.Response(429, headers={"Retry-After": "1.5"}, json={"retry_after": 9}),
        lambda: httpx.Response(429, json={"retry_after": 2.25}),
    ):
        requests: list[httpx.Request] = []
        handler = make_handler(response_factory, requests)
        client, _, _, _ = _make_client(handler, guild_id=ids["guild_id"], token=bot_token)
        with pytest.raises(InventoryError) as excinfo:
            client.collect()
        assert excinfo.value.code is ErrorCode.INVENTORY_RATE_LIMITED
        assert excinfo.value.retry_after in (1.5, 2.25)
        assert bot_token not in str(excinfo.value)
        assert all(request.method == "GET" for request in requests)


def test_inventory_bad_json_and_shape_errors() -> None:
    ids = _ids()
    token = synthetic_bot_token("bad-response")

    def make_handler(channels_response: Callable[[], httpx.Response]) -> Any:
        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/users/@me"):
                return httpx.Response(200, json={"id": ids["bot_id"], "username": "Bot"})
            if path.endswith(f"/guilds/{ids['guild_id']}"):
                return httpx.Response(200, json={"id": ids["guild_id"], "name": "Guild"})
            if path.endswith(f"/guilds/{ids['guild_id']}/channels"):
                return channels_response()
            return httpx.Response(404)

        return handler

    good_payload = [
        {"id": ids["channel_id"], "name": "general", "type": 0, "position": 0}
    ]

    def bad_json() -> httpx.Response:
        return httpx.Response(
            200,
            content=b"not json",
            headers={"content-type": "application/json"},
        )

    def wrong_shape() -> httpx.Response:
        return httpx.Response(200, json={"channels": good_payload})

    def bad_item() -> httpx.Response:
        return httpx.Response(200, json=["not-a-mapping"])

    def missing_id() -> httpx.Response:
        return httpx.Response(200, json=[{"name": "no id"}])

    for response_factory in (bad_json, wrong_shape, bad_item, missing_id):
        client, _, _, _ = _make_client(
            make_handler(response_factory),
            guild_id=ids["guild_id"],
            token=token,
        )
        with pytest.raises(InventoryError) as excinfo:
            client.collect()
        assert excinfo.value.code is ErrorCode.INVENTORY_BAD_RESPONSE
        for text in (str(excinfo.value), repr(excinfo.value)):
            assert token not in text
            assert ids["guild_id"] not in text

    roles_fail = _standard_handler(
        [],
        token=token,
        webhook_url=synthetic_webhook_url(host="hooks.invalid"),
        webhook_token="synthetic-token",
        **ids,
    )

    # A role without an ID is malformed even though it has a name field.
    def missing_role_id(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/roles"):
            return httpx.Response(200, json=[{"name": "no id"}])
        return roles_fail(request)

    client, _, _, _ = _make_client(
        missing_role_id,
        guild_id=ids["guild_id"],
        token=token,
    )
    with pytest.raises(InventoryError) as excinfo:
        client.collect()
    assert excinfo.value.code is ErrorCode.INVENTORY_BAD_RESPONSE

    def missing_webhook_id(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/webhooks"):
            return httpx.Response(200, json=[{"name": "no id"}])
        return roles_fail(request)

    client, _, _, _ = _make_client(
        missing_webhook_id,
        guild_id=ids["guild_id"],
        token=token,
    )
    with pytest.raises(InventoryError) as excinfo:
        client.collect()
    assert excinfo.value.code is ErrorCode.INVENTORY_BAD_RESPONSE


def test_inventory_settings_validation_and_env_parsing() -> None:
    token = synthetic_bot_token("settings")
    guild_id = synthetic_id(200)
    settings = InventorySettings.from_env(
        {
            "DISCORD_INTEL_BOT_TOKEN": token,
            "DISCORD_INTEL_GUILD_ID": guild_id,
            "DISCORD_INTEL_API_BASE_URL": "https://discord.test/api/v10/",
            "DISCORD_INTEL_ADMIN_TIMEOUT_SECONDS": "5.5",
        }
    )
    assert settings.token == token
    assert settings.guild_id == guild_id
    assert settings.api_base_url == "https://discord.test/api/v10"
    assert settings.timeout_seconds == 5.5
    assert token not in repr(settings)
    assert token not in str(settings)
    assert guild_id not in repr(settings)
    assert guild_id not in str(settings)

    defaults = InventorySettings.from_env(
        {"DISCORD_INTEL_BOT_TOKEN": token, "DISCORD_INTEL_GUILD_ID": guild_id}
    )
    assert defaults.api_base_url == "https://discord.com/api/v10"
    assert defaults.timeout_seconds == 10.0

    for env in (
        {},
        {"DISCORD_INTEL_GUILD_ID": guild_id},
        {"DISCORD_INTEL_BOT_TOKEN": token},
        {"DISCORD_INTEL_BOT_TOKEN": "", "DISCORD_INTEL_GUILD_ID": guild_id},
        {"DISCORD_INTEL_BOT_TOKEN": token, "DISCORD_INTEL_GUILD_ID": ""},
    ):
        with pytest.raises(InventoryError) as excinfo:
            InventorySettings.from_env(env)
        assert excinfo.value.code is ErrorCode.INVENTORY_CONFIG_INVALID

    for bad_token in ("short", "has space in token value", "line\nbreak-token-value"):
        with pytest.raises(InventoryError) as excinfo:
            InventorySettings(token=bad_token, guild_id=guild_id)
        assert excinfo.value.code is ErrorCode.INVENTORY_CONFIG_INVALID
        assert bad_token not in str(excinfo.value)

    for bad_guild in (
        "not-a-snowflake",
        synthetic_id(1)[:-1],
        "1" * 21,
        " " + guild_id,
    ):
        with pytest.raises(InventoryError) as excinfo:
            InventorySettings(token=token, guild_id=bad_guild)
        assert excinfo.value.code is ErrorCode.INVENTORY_CONFIG_INVALID
        assert bad_guild not in str(excinfo.value)

    for bad_base in (
        "http://discord.test/api/v10",
        "https://" + "user" + ":" + "pass" + "@" + "discord.test/api/v10",
        "https://discord.test/api/v10?x=1",
        "https://discord.test/api/v10#fragment",
        "not a url",
        "",
    ):
        with pytest.raises(InventoryError) as excinfo:
            InventorySettings(token=token, guild_id=guild_id, api_base_url=bad_base)
        assert excinfo.value.code is ErrorCode.INVENTORY_CONFIG_INVALID
    with pytest.raises(InventoryError):
        InventorySettings(token=token, guild_id=guild_id, api_base_url="https:///missing-host")

    for bad_timeout in (0, -1, float("nan"), float("inf"), True):
        with pytest.raises(InventoryError) as excinfo:
            InventorySettings(
                token=token,
                guild_id=guild_id,
                timeout_seconds=bad_timeout,  # type: ignore[arg-type]
            )
        assert excinfo.value.code is ErrorCode.INVENTORY_CONFIG_INVALID
    with pytest.raises(InventoryError) as excinfo:
        InventorySettings.from_env(
            {
                "DISCORD_INTEL_BOT_TOKEN": token,
                "DISCORD_INTEL_GUILD_ID": guild_id,
                "DISCORD_INTEL_ADMIN_TIMEOUT_SECONDS": "not-a-number",
            }
        )
    assert excinfo.value.code is ErrorCode.INVENTORY_CONFIG_INVALID


def test_inventory_timeout_and_network_errors_do_not_leak_secrets() -> None:
    guild_id = synthetic_id(300)
    token = synthetic_bot_token("transport")
    base_url = "https://discord.test/api/v10"

    def make_handler(
        requests: list[httpx.Request],
        error: Exception,
    ) -> Callable[[httpx.Request], httpx.Response]:
        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            raise error

        return handler

    for exception, expected in (
        (
            httpx.ReadTimeout(f"timeout requesting {base_url}/guilds/{guild_id} with {token}"),
            ErrorCode.INVENTORY_TIMEOUT,
        ),
        (
            httpx.ConnectError(f"cannot connect {base_url}/guilds/{guild_id} with {token}"),
            ErrorCode.INVENTORY_NETWORK,
        ),
    ):
        requests: list[httpx.Request] = []
        handler = make_handler(requests, exception)
        client, _, _, _ = _make_client(handler, guild_id=guild_id, token=token)
        with pytest.raises(InventoryError) as excinfo:
            client.collect()
        error = excinfo.value
        assert error.code is expected
        assert len(requests) == 1
        assert requests[0].method == "GET"
        for text in (str(error), repr(error)):
            assert token not in text
            assert guild_id not in text
            assert base_url not in text
