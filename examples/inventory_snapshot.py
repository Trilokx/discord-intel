"""Show the redacted inventory shape offline (--demo) or for a configured server.

The demo uses a mock HTTP transport and synthetic identifiers. Without
``--demo`` the client performs read-only GET requests against the configured
Discord API base URL using DISCORD_INTEL_BOT_TOKEN and DISCORD_INTEL_GUILD_ID.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable

import httpx

from discord_intel import InventoryClient, InventorySettings


def synthetic_id(number: int) -> str:
    return str(10**16 + number)


def synthetic_webhook_url(snowflake: str, token: str) -> str:
    return f"https://discord.test/api/webhooks/{snowflake}/{token}"


def demo_client() -> InventoryClient:
    guild_id = synthetic_id(1)
    channel_id = synthetic_id(2)
    webhook_id = synthetic_id(3)
    token = "demo-bot-token-not-a-real-credential"
    webhook_token = "demo-webhook-token-not-real"
    base_url = "https://discord.test/api/v10"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != f"Bot {token}":
            return httpx.Response(401, json={"message": "synthetic unauthorized"})
        path = request.url.path
        if path.endswith("/users/@me"):
            return httpx.Response(200, json={"id": synthetic_id(10), "username": "Example Bot"})
        if path.endswith(f"/guilds/{guild_id}"):
            return httpx.Response(
                200,
                json={
                    "id": guild_id,
                    "name": "Example Guild",
                    "owner_id": synthetic_id(11),
                },
            )
        if path.endswith(f"/guilds/{guild_id}/channels"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": synthetic_id(4),
                        "name": "category",
                        "type": 4,
                        "position": 0,
                    },
                    {
                        "id": channel_id,
                        "name": "releases",
                        "type": 0,
                        "position": 1,
                        "parent_id": synthetic_id(4),
                    },
                ],
            )
        if path.endswith(f"/guilds/{guild_id}/roles"):
            return httpx.Response(
                200,
                json=[{"id": synthetic_id(20), "name": "publishers", "position": 1, "managed": False}],
            )
        if path.endswith(f"/guilds/{guild_id}/webhooks"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": webhook_id,
                        "channel_id": channel_id,
                        "name": "Release notices",
                        "type": 1,
                        "url": synthetic_webhook_url(webhook_id, webhook_token),
                        "token": webhook_token,
                    }
                ],
            )
        return httpx.Response(404, json={"message": "synthetic not found"})

    transport = httpx.MockTransport(handler)
    http_client = httpx.Client(transport=transport, base_url=base_url)
    settings = InventorySettings(token=token, guild_id=guild_id, api_base_url=base_url)
    return InventoryClient(settings, http_client=http_client)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Use an offline mock transport with synthetic data.",
    )
    args = parser.parse_args(argv)
    client_factory: Callable[[], InventoryClient]
    if args.demo:
        client_factory = demo_client
        print("Offline demo using synthetic data.", file=sys.stderr)
    else:
        def client_factory() -> InventoryClient:
            return InventoryClient(InventorySettings.from_env())
    with client_factory() as client:
        report = client.collect()
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
