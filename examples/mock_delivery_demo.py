"""Offline demo: dedup, a 429 with Retry-After, and the post log, against a fake server.

Everything runs on localhost with a throwaway SQLite directory. No real Discord
endpoint, token, or webhook is contacted. The configured webhook URL is a
synthetic HTTPS URL on a reserved ``.invalid`` host; a small httpx transport
redirects the request to the local fake server, so the production URL
validation (HTTPS only, host allowlist) stays fully enabled.

Scenario:

1. The fake server answers the first POST with ``429`` + ``Retry-After`` and
   every later POST with ``204``.
2. Two identical events are sent. The first waits out the Retry-After, retries,
   and is delivered once. The second is suppressed by the dedupe claim and
   never reaches the server.
"""

from __future__ import annotations

import argparse
import json
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx

from discord_intel import (
    ChannelRegistry,
    Embed,
    EmbedColor,
    EmbedField,
    PostLog,
    RateLimitPolicy,
    RetryPolicy,
    SQLiteStateStore,
    WebhookClient,
    generate_report,
)

DEMO_HOST = "hooks.invalid"
DEMO_URL = f"https://{DEMO_HOST}/api/webhooks/demo-id/synthetic-demo-token"
CHANNEL = "releases"


class FakeWebhookServer:
    """Localhost HTTP server that scripts a sequence of responses.

    ``script`` is a list of ``(status, headers)``. Once exhausted, the last
    entry repeats. Every received request body is recorded.
    """

    def __init__(self, script: list[tuple[int, dict[str, str]]]) -> None:
        if not script:
            raise ValueError("script must not be empty")
        self.script = list(script)
        self.requests: list[bytes] = []
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 (stdlib naming)
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                with outer._lock:
                    index = min(len(outer.requests), len(outer.script) - 1)
                    outer.requests.append(body)
                    status, headers = outer.script[index]
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def __enter__(self) -> FakeWebhookServer:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


class LocalRedirectTransport(httpx.BaseTransport):
    """Send requests for the synthetic HTTPS URL to ``127.0.0.1:port`` over HTTP."""

    def __init__(self, port: int) -> None:
        self._port = port
        self._inner = httpx.HTTPTransport()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        target = request.url.copy_with(scheme="http", host="127.0.0.1", port=self._port)
        redirected = httpx.Request(
            request.method, target, headers=request.headers, content=request.content
        )
        return self._inner.handle_request(redirected)

    def close(self) -> None:
        self._inner.close()


@dataclass
class DemoResult:
    first_status: str
    first_attempts: int
    second_status: str
    second_attempts: int
    server_requests: int
    sleeps: list[float] = field(default_factory=list)
    report: dict[str, Any] = field(default_factory=dict)


def build_embed() -> Embed:
    return Embed(
        title="Release 2026.12",
        description="Synthetic demo event.",
        color=EmbedColor.INFO,
        fields=[EmbedField(name="Status", value="Ready", inline=True)],
        footer="discord-intel mock demo",
    )


def run_demo(
    work_dir: Path,
    *,
    retry_after: float = 0.2,
    sleep: Callable[[float], None] | None = None,
) -> DemoResult:
    """Run the scenario. ``sleep`` is injectable so tests never really wait."""

    sleeps: list[float] = []
    real_sleep = sleep or time.sleep

    def recording_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        real_sleep(seconds)

    registry = ChannelRegistry(
        {CHANNEL: "DEMO_WEBHOOK_URL"},
        env={"DEMO_WEBHOOK_URL": DEMO_URL},
        allowed_hosts=[DEMO_HOST],
    )
    script = [(429, {"Retry-After": str(retry_after)}), (204, {})]
    embed = build_embed()
    with FakeWebhookServer(script) as server:
        http_client = httpx.Client(transport=LocalRedirectTransport(server.port))
        with (
            SQLiteStateStore(work_dir / "state.sqlite3") as state_store,
            PostLog(work_dir / "post_log.sqlite3") as post_log,
            WebhookClient(
                registry,
                http_client=http_client,
                retry_policy=RetryPolicy(max_attempts=3, jitter=0.0),
                rate_limit_policy=RateLimitPolicy(max_posts=5, window_seconds=60.0),
                state_store=state_store,
                post_log=post_log,
                dedupe_ttl_seconds=300.0,
                sleep=recording_sleep,
            ) as client,
        ):
            first = client.send(CHANNEL, embeds=[embed])
            second = client.send(CHANNEL, embeds=[embed])
        http_client.close()
        server_requests = len(server.requests)
    report = generate_report(work_dir / "post_log.sqlite3").to_dict()
    return DemoResult(
        first_status=first.outcome.value,
        first_attempts=first.attempts,
        second_status=second.outcome.value,
        second_attempts=second.attempts,
        server_requests=server_requests,
        sleeps=sleeps,
        report=report,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--retry-after",
        type=float,
        default=0.2,
        help="Seconds the fake server asks the client to wait after the 429 (default: 0.2).",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="discord-intel-demo-") as temp_dir:
        result = run_demo(Path(temp_dir), retry_after=args.retry_after)
    summary = {
        "first_event": {"outcome": result.first_status, "attempts": result.first_attempts},
        "second_identical_event": {
            "outcome": result.second_status,
            "attempts": result.second_attempts,
        },
        "waited_seconds": result.sleeps,
        "requests_received_by_fake_server": result.server_requests,
        "post_log_by_status": result.report["by_status"],
    }
    if args.format == "json":
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    print("Mock delivery demo (localhost only, no Discord contact)")
    print(f"1. First event: {result.first_status} after {result.first_attempts} attempts")
    print(f"   Server said 429 Retry-After={args.retry_after}; client waited {result.sleeps}")
    print(f"2. Identical event: {result.second_status} ({result.second_attempts} HTTP attempts)")
    print(f"3. Fake server received {result.server_requests} requests (1x 429, 1x 204)")
    print(f"4. Post log by status: {json.dumps(result.report['by_status'], sort_keys=True)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
