from __future__ import annotations

import json
import logging
import random
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from discord_intel.config import ChannelRegistry, RateLimitPolicy, RetryPolicy
from discord_intel.embeds import Embed
from discord_intel.errors import (
    ConfigError,
    EmbedError,
    ErrorCode,
    LocalRateLimitError,
    PayloadError,
    StorageError,
    WebhookError,
)
from discord_intel.postlog import PostLog
from discord_intel.redaction import Redactor
from discord_intel.state import SQLiteStateStore
from discord_intel.webhooks import DeliveryOutcome, WebhookClient
from tests.helpers import (
    base_channel_env,
    synthetic_id,
    synthetic_webhook_token,
    synthetic_webhook_url,
)


def _registry(env: dict[str, str] | None = None) -> tuple[ChannelRegistry, dict[str, str]]:
    actual = base_channel_env() if env is None else env
    return ChannelRegistry.from_env(actual), actual


def _client(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    registry: ChannelRegistry | None = None,
    retry_policy: RetryPolicy | None = None,
    sleeps: list[float] | None = None,
    **kwargs: Any,
) -> WebhookClient:
    if registry is None:
        registry, _ = _registry()
    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    if retry_policy is None:
        retry_policy = RetryPolicy(
            max_attempts=3,
            timeout_seconds=2.0,
            base_delay_seconds=0.5,
            max_delay_seconds=30.0,
            jitter=0.0,
            max_retry_after_seconds=60.0,
        )
    if sleeps is None:
        sleeps = []
    return WebhookClient(
        registry,
        http_client=http_client,
        retry_policy=retry_policy,
        sleep=sleeps.append,
        rng=random.Random(7),
        **kwargs,
    )


def test_send_success_posts_expected_payload_and_headers() -> None:
    requests: list[httpx.Request] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(204)

    registry, env = _registry()
    client = _client(handler, registry=registry, sleeps=sleeps)
    embed = Embed(title="Generic title", description="Generic body", color=0x3498DB)
    with client:
        result = client.send("alerts", embeds=[embed])
    assert result.outcome is DeliveryOutcome.POSTED
    assert result.ok is True
    assert result.posted is True
    assert result.channel == "alerts"
    assert result.http_status == 204
    assert result.attempts == 1
    assert result.post_log_id is None
    assert result.dedupe_key is None
    assert len(result.content_hash) == 64
    assert result.duration_ms >= 0
    assert sleeps == []

    assert len(requests) == 1
    request = requests[0]
    assert request.method == "POST"
    assert str(request.url) == env["DISCORD_INTEL_WEBHOOK_ALERTS"]
    assert request.headers["content-type"] == "application/json"
    assert request.headers["user-agent"].startswith("discord-intel/")
    sent = json.loads(request.content)
    assert sent == {
        "embeds": [
            {
                "title": "Generic title",
                "description": "Generic body",
                "color": 0x3498DB,
            }
        ]
    }
    assert "allowed_mentions" not in sent

    client2 = _client(handler, registry=registry)
    result2 = client2.send("alerts", content="Hello @everyone")
    assert result2.outcome is DeliveryOutcome.POSTED
    sent2 = json.loads(requests[1].content)
    assert sent2 == {"allowed_mentions": {"parse": []}, "content": "Hello @everyone"}


def test_post_payload_preserves_custom_generic_payload() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"status": "ok"})

    client = _client(handler)
    result = client.post_payload("alerts", {"z": 1, "content": "Raw generic payload"})
    assert result.outcome is DeliveryOutcome.POSTED
    assert result.http_status == 200
    assert json.loads(requests[0].content) == {
        "content": "Raw generic payload",
        "z": 1,
    }
    assert requests[0].content == b'{"content":"Raw generic payload","z":1}'


def test_send_and_post_payload_validation() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(204)

    client = _client(handler)
    for call in (
        lambda: client.send("alerts"),
        lambda: client.send("alerts", content=""),
        lambda: client.send("alerts", content="   "),
        lambda: client.send("alerts", content="x" * 2001),
        lambda: client.send("alerts", embeds=[]),
        lambda: client.send("alerts", embeds="not-an-iterable"),  # type: ignore[arg-type]
        lambda: client.send("alerts", embeds=[Embed(title="x")] * 11),
        lambda: client.send("alerts", embeds=[123]),  # type: ignore[list-item]
        lambda: client.send("alerts", embeds=[Embed()]),
        lambda: client.send("alerts", content="ok", username=""),
        lambda: client.send("alerts", content="ok", username="u" * 81),
        lambda: client.post_payload("alerts", {}),
        lambda: client.post_payload("alerts", []),  # type: ignore[arg-type]
        lambda: client.post_payload("alerts", {"bad": object()}),
        lambda: client.post_payload("alerts", {"bad": float("nan")}),
        lambda: client.post_payload("alerts", {}, idempotency_key=""),
        lambda: client.post_payload("alerts", {"a": 1}, idempotency_key="k" * 257),
    ):
        with pytest.raises((PayloadError, EmbedError)) as excinfo:
            call()
        assert excinfo.value.code in (
            ErrorCode.PAYLOAD_INVALID,
            ErrorCode.EMBED_INVALID,
        )
    assert requests == []

    with pytest.raises(ConfigError) as excinfo:
        client.post_payload("alerts", {"content": "x"}, idempotency_key="release-1")
    assert excinfo.value.code is ErrorCode.CONFIG_INVALID


def test_unknown_channel_and_bad_client_configuration(tmp_path: Path) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(204)

    registry, env = _registry()
    client = _client(handler, registry=registry)
    with pytest.raises(ConfigError) as excinfo:
        client.send("missing", content="hello")
    assert excinfo.value.code is ErrorCode.CHANNEL_UNKNOWN
    assert requests == []

    env_missing = dict(env)
    del env_missing["DISCORD_INTEL_WEBHOOK_ALERTS"]
    client_missing = _client(handler, registry=ChannelRegistry.from_env(env_missing))
    with pytest.raises(ConfigError) as excinfo:
        client_missing.send("alerts", content="hello")
    assert excinfo.value.code is ErrorCode.WEBHOOK_MISSING
    assert requests == []

    with pytest.raises(ConfigError):
        WebhookClient("not-a-registry")  # type: ignore[arg-type]
    with pytest.raises(ConfigError):
        _client(handler, retry_policy="not-a-policy")  # type: ignore[arg-type]
    with pytest.raises(ConfigError):
        _client(handler, rate_limit_policy="not-a-policy")  # type: ignore[arg-type]
    for bad_ttl in (-1, float("nan"), float("inf"), True):
        with pytest.raises(ConfigError):
            _client(handler, dedupe_ttl_seconds=bad_ttl)
    with pytest.raises(ConfigError):
        _client(handler, rate_limit_policy=RateLimitPolicy())
    with pytest.raises(ConfigError):
        _client(handler, dedupe_ttl_seconds=60)


def test_5xx_retries_with_exponential_backoff_then_succeeds(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="discord_intel.webhooks")
    responses = [503, 502, 204]
    requests: list[httpx.Request] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(responses[len(requests) - 1], json={"message": "synthetic"})

    registry, env = _registry()
    retry = RetryPolicy(
        max_attempts=4,
        timeout_seconds=1.0,
        base_delay_seconds=0.5,
        max_delay_seconds=10.0,
        jitter=0.0,
        max_retry_after_seconds=10.0,
    )
    client = _client(handler, registry=registry, retry_policy=retry, sleeps=sleeps)
    result = client.send("alerts", content="retry me")
    assert result.outcome is DeliveryOutcome.POSTED
    assert result.attempts == 3
    assert result.http_status == 204
    assert sleeps == [0.5, 1.0]
    assert len(requests) == 3
    assert "webhook_retry" in caplog.text
    assert "webhook_posted channel=alerts" in caplog.text
    assert env["DISCORD_INTEL_WEBHOOK_ALERTS"] not in caplog.text
    assert synthetic_webhook_token() not in caplog.text


def test_backoff_jitter_bounds_and_cap() -> None:
    class MaxRng:
        def uniform(self, _a: float, b: float) -> float:
            return b

    class MinRng:
        def uniform(self, a: float, _b: float) -> float:
            return a

    def run(rng: Any, base: float, maximum: float, jitter: float) -> list[float]:
        sleeps: list[float] = []
        responses = [500, 204]

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(responses[len(sleeps)])

        registry, _ = _registry()
        retry = RetryPolicy(
            max_attempts=2,
            timeout_seconds=1.0,
            base_delay_seconds=base,
            max_delay_seconds=maximum,
            jitter=jitter,
            max_retry_after_seconds=10.0,
        )
        client = WebhookClient(
            registry,
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
            retry_policy=retry,
            sleep=sleeps.append,
            rng=rng,
        )
        assert client.send("alerts", content="jitter").attempts == 2
        return sleeps

    assert run(MaxRng(), 0.8, 10.0, 0.25) == pytest.approx([1.0])
    assert run(MinRng(), 0.8, 10.0, 0.25) == pytest.approx([0.6])
    assert run(MaxRng(), 10.0, 10.0, 0.5) == pytest.approx([10.0])
    assert run(MinRng(), 0.0, 10.0, 0.5) == pytest.approx([0.0])


def test_429_honors_header_json_and_reset_after(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="discord_intel.webhooks")
    cases = [
        (
            {"status_code": 429, "headers": {"Retry-After": "1.5"}},
            [1.5],
        ),
        (
            {"status_code": 429, "json": {"retry_after": 2.0}},
            [2.0],
        ),
        (
            {"status_code": 429, "headers": {"X-RateLimit-Reset-After": "0.75"}},
            [0.75],
        ),
        (
            {
                "status_code": 429,
                "headers": {"Retry-After": "1.0"},
                "json": {"retry_after": 9.0},
            },
            [1.0],
        ),
        (
            {"status_code": 429, "headers": {"Retry-After": "0"}},
            [0.0],
        ),
    ]

    def make_handler(
        response_kwargs: dict[str, Any],
        calls: list[int],
    ) -> Callable[[httpx.Request], httpx.Response]:
        def handler(request: httpx.Request) -> httpx.Response:
            calls[0] += 1
            if calls[0] == 1:
                return httpx.Response(**response_kwargs)
            return httpx.Response(204)

        return handler

    for response_kwargs, expected_sleeps in cases:
        sleeps: list[float] = []
        calls = [0]
        handler = make_handler(response_kwargs, calls)

        registry, env = _registry()
        retry = RetryPolicy(
            max_attempts=3,
            timeout_seconds=1.0,
            base_delay_seconds=5.0,
            max_delay_seconds=30.0,
            jitter=0.75,
            max_retry_after_seconds=10.0,
        )
        client = _client(handler, registry=registry, retry_policy=retry, sleeps=sleeps)
        result = client.send("alerts", content="rate limited")
        assert result.outcome is DeliveryOutcome.POSTED
        assert result.attempts == 2
        assert sleeps == pytest.approx(expected_sleeps)
        assert env["DISCORD_INTEL_WEBHOOK_ALERTS"] not in caplog.text
    assert "webhook_retry channel=alerts attempt=1 http_status=429" in caplog.text


def test_429_without_retry_after_uses_backoff(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="discord_intel.webhooks")
    sleeps: list[float] = []
    calls = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        if calls[0] <= 2:
            return httpx.Response(429)
        return httpx.Response(204)

    retry = RetryPolicy(
        max_attempts=3,
        timeout_seconds=1.0,
        base_delay_seconds=0.25,
        max_delay_seconds=5.0,
        jitter=0.0,
        max_retry_after_seconds=10.0,
    )
    client = _client(handler, retry_policy=retry, sleeps=sleeps)
    result = client.send("alerts", content="no retry-after")
    assert result.attempts == 3
    assert sleeps == pytest.approx([0.25, 0.5])
    assert "http_status=429" in caplog.text


def test_429_exhaustion_and_retry_after_cap() -> None:
    sleeps: list[float] = []
    calls = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        if calls[0] == 1:
            return httpx.Response(429, headers={"Retry-After": "2.5"})
        return httpx.Response(204)

    retry = RetryPolicy(
        max_attempts=2,
        timeout_seconds=1.0,
        base_delay_seconds=0.5,
        max_delay_seconds=5.0,
        jitter=0.0,
        max_retry_after_seconds=10.0,
    )
    client = _client(handler, retry_policy=retry, sleeps=sleeps)
    assert client.send("alerts", content="ok").attempts == 2
    assert sleeps == [2.5]

    sleeps.clear()

    def always_429(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "1.25"})

    client2 = _client(always_429, retry_policy=retry, sleeps=sleeps)
    with pytest.raises(WebhookError) as excinfo:
        client2.send("alerts", content="exhausted")
    error = excinfo.value
    assert error.code is ErrorCode.HTTP_RATE_LIMITED
    assert error.http_status == 429
    assert error.attempts == 2
    assert error.retry_after == 1.25
    assert sleeps == [1.25]

    sleeps.clear()
    requests: list[httpx.Request] = []

    def too_long(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(429, headers={"Retry-After": "120"})

    retry_cap = RetryPolicy(
        max_attempts=4,
        timeout_seconds=1.0,
        base_delay_seconds=0.5,
        max_delay_seconds=5.0,
        jitter=0.0,
        max_retry_after_seconds=5.0,
    )
    client3 = _client(too_long, retry_policy=retry_cap, sleeps=sleeps)
    with pytest.raises(WebhookError) as excinfo:
        client3.send("alerts", content="long wait")
    assert excinfo.value.code is ErrorCode.HTTP_RATE_LIMITED
    assert excinfo.value.retry_after == 120.0
    assert excinfo.value.attempts == 1
    assert sleeps == []
    assert len(requests) == 1


def test_429_single_attempt_reports_retry_after_without_sleeping() -> None:
    sleeps: list[float] = []
    calls = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        return httpx.Response(429, json={"retry_after": 3.0})

    retry = RetryPolicy(max_attempts=1, jitter=0.0, max_retry_after_seconds=10.0)
    client = _client(handler, retry_policy=retry, sleeps=sleeps)
    with pytest.raises(WebhookError) as excinfo:
        client.send("alerts", content="one attempt")
    assert excinfo.value.code is ErrorCode.HTTP_RATE_LIMITED
    assert excinfo.value.retry_after == 3.0
    assert excinfo.value.attempts == 1
    assert sleeps == []
    assert calls[0] == 1


def test_429_retry_after_http_date_header_is_parsed() -> None:
    sleeps: list[float] = []
    calls = [0]
    retry_at = format_datetime(datetime.now(UTC) + timedelta(seconds=5), usegmt=True)

    def handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        if calls[0] == 1:
            return httpx.Response(429, headers={"Retry-After": retry_at})
        return httpx.Response(204)

    retry = RetryPolicy(
        max_attempts=2,
        timeout_seconds=1.0,
        base_delay_seconds=5.0,
        max_delay_seconds=30.0,
        jitter=0.75,
        max_retry_after_seconds=10.0,
    )
    client = _client(handler, retry_policy=retry, sleeps=sleeps)
    result = client.send("alerts", content="http date retry")
    assert result.outcome is DeliveryOutcome.POSTED
    assert result.attempts == 2
    assert len(sleeps) == 1
    assert 0.0 < sleeps[0] <= 7.0


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
def test_non_retryable_4xx_does_not_retry_or_leak_body(
    status: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="discord_intel.webhooks")
    requests: list[httpx.Request] = []
    sleeps: list[float] = []
    _, env = _registry()
    secret_url = env["DISCORD_INTEL_WEBHOOK_ALERTS"]
    token = synthetic_webhook_token()

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            status,
            json={"message": f"echo {secret_url}", "token": token},
        )

    client = _client(handler, sleeps=sleeps)
    with pytest.raises(WebhookError) as excinfo:
        client.send("alerts", content="bad request")
    error = excinfo.value
    assert error.code is ErrorCode.HTTP_CLIENT_ERROR
    assert error.http_status == status
    assert error.attempts == 1
    assert len(requests) == 1
    assert sleeps == []
    assert secret_url not in str(error)
    assert token not in str(error)
    assert secret_url not in repr(error)
    assert token not in caplog.text
    assert secret_url not in caplog.text


def test_redirect_response_is_not_followed_or_leaked() -> None:
    requests: list[httpx.Request] = []
    other_url = synthetic_webhook_url(host="hooks.invalid", webhook_id=synthetic_id(44))

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(302, headers={"Location": other_url})

    client = _client(handler)
    with pytest.raises(WebhookError) as excinfo:
        client.send("alerts", content="redirect")
    assert excinfo.value.code is ErrorCode.HTTP_UNEXPECTED_STATUS
    assert excinfo.value.http_status == 302
    assert excinfo.value.attempts == 1
    assert len(requests) == 1
    assert other_url not in str(excinfo.value)
    assert synthetic_webhook_token() not in str(excinfo.value)


def test_timeout_retries_then_succeeds_and_redacts_exception(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="discord_intel.webhooks")
    sleeps: list[float] = []
    calls = [0]
    _, env = _registry()
    url = env["DISCORD_INTEL_WEBHOOK_ALERTS"]
    token = synthetic_webhook_token()

    def handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        if calls[0] == 1:
            raise httpx.ReadTimeout(f"timeout at {url} token {token}")
        return httpx.Response(204)

    retry = RetryPolicy(
        max_attempts=2,
        timeout_seconds=1.0,
        base_delay_seconds=0.1,
        max_delay_seconds=1.0,
        jitter=0.0,
        max_retry_after_seconds=5.0,
    )
    client = _client(handler, retry_policy=retry, sleeps=sleeps)
    result = client.send("alerts", content="timeout then ok")
    assert result.attempts == 2
    assert sleeps == [0.1]
    assert url not in caplog.text
    assert token not in caplog.text
    assert "error_code=http_timeout" in caplog.text

    caplog.clear()
    sleeps.clear()

    def always_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"timeout at {url} token {token}")

    retry3 = RetryPolicy(
        max_attempts=3,
        timeout_seconds=1.0,
        base_delay_seconds=0.1,
        max_delay_seconds=1.0,
        jitter=0.0,
        max_retry_after_seconds=5.0,
    )
    client2 = _client(always_timeout, retry_policy=retry3, sleeps=sleeps)
    with pytest.raises(WebhookError) as excinfo:
        client2.send("alerts", content="timeout exhausted")
    error = excinfo.value
    assert error.code is ErrorCode.HTTP_TIMEOUT
    assert error.attempts == 3
    assert sleeps == pytest.approx([0.1, 0.2])
    for text in (str(error), repr(error), caplog.text):
        assert url not in text
        assert token not in text


def test_network_error_retries_and_redacts_exception(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="discord_intel.webhooks")
    sleeps: list[float] = []
    calls = [0]
    _, env = _registry()
    url = env["DISCORD_INTEL_WEBHOOK_ALERTS"]
    token = synthetic_webhook_token()

    def handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        if calls[0] == 1:
            raise httpx.ConnectError(f"cannot connect to {url} with {token}")
        return httpx.Response(204)

    retry = RetryPolicy(
        max_attempts=2,
        timeout_seconds=1.0,
        base_delay_seconds=0.2,
        max_delay_seconds=1.0,
        jitter=0.0,
        max_retry_after_seconds=5.0,
    )
    client = _client(handler, retry_policy=retry, sleeps=sleeps)
    assert client.send("alerts", content="network then ok").attempts == 2
    assert sleeps == [0.2]
    assert "error_code=http_network" in caplog.text
    assert url not in caplog.text
    assert token not in caplog.text

    caplog.clear()
    sleeps.clear()
    requests: list[httpx.Request] = []

    def always_fail(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raise httpx.ConnectError(f"cannot connect to {url} with {token}")

    retry3 = RetryPolicy(
        max_attempts=3,
        timeout_seconds=1.0,
        base_delay_seconds=0.1,
        max_delay_seconds=1.0,
        jitter=0.0,
        max_retry_after_seconds=5.0,
    )
    client2 = _client(always_fail, retry_policy=retry3, sleeps=sleeps)
    with pytest.raises(WebhookError) as excinfo:
        client2.send("alerts", content="network exhausted")
    error = excinfo.value
    assert error.code is ErrorCode.HTTP_NETWORK
    assert error.attempts == 3
    assert error.http_status is None
    assert len(requests) == 3
    assert sleeps == pytest.approx([0.1, 0.2])
    for text in (str(error), repr(error), caplog.text):
        assert url not in text
        assert token not in text


def test_webhook_client_redactor_includes_external_and_registry_secrets() -> None:
    custom_secret = "custom-redactor-secret-value"
    registry, env = _registry()
    client = _client(
        lambda request: httpx.Response(204),
        registry=registry,
        redactor=Redactor(tokens=[custom_secret]),
    )
    combined = client.redactor.redact(
        f"{env['DISCORD_INTEL_WEBHOOK_ALERTS']} and {custom_secret}"
    )
    assert combined == "[REDACTED_WEBHOOK_URL] and [REDACTED_TOKEN]"
    assert "alerts" in repr(client)
    assert env["DISCORD_INTEL_WEBHOOK_ALERTS"] not in repr(client)


def test_dedupe_postlog_and_key_conflict_integration(tmp_path: Path) -> None:
    clock = [1_000.0]
    state = SQLiteStateStore(tmp_path / "state.sqlite3", clock=lambda: clock[0])
    post_log = PostLog(tmp_path / "post.sqlite3")
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(204)

    registry, _ = _registry()
    client = _client(
        handler,
        registry=registry,
        retry_policy=RetryPolicy(max_attempts=1, jitter=0.0),
        rate_limit_policy=RateLimitPolicy(max_posts=10, window_seconds=60.0),
        state_store=state,
        post_log=post_log,
        dedupe_ttl_seconds=60.0,
        clock=lambda: clock[0],
    )
    try:
        first = client.send("alerts", content="hello")
        assert first.outcome is DeliveryOutcome.POSTED
        assert first.http_status == 204
        assert first.post_log_id is not None
        duplicate = client.send("alerts", content="hello")
        assert duplicate.outcome is DeliveryOutcome.DUPLICATE_SKIPPED
        assert duplicate.attempts == 0
        assert duplicate.http_status is None
        assert duplicate.content_hash == first.content_hash
        assert duplicate.dedupe_key == first.dedupe_key
        assert duplicate.post_log_id is not None
        assert len(requests) == 1

        different = client.send("alerts", content="different")
        assert different.outcome is DeliveryOutcome.POSTED
        assert len(requests) == 2

        keyed = client.post_payload(
            "alerts",
            {"content": "keyed payload"},
            idempotency_key="release-1",
        )
        assert keyed.outcome is DeliveryOutcome.POSTED
        assert len(requests) == 3
        keyed_duplicate = client.post_payload(
            "alerts",
            {"content": "keyed payload"},
            idempotency_key="release-1",
        )
        assert keyed_duplicate.outcome is DeliveryOutcome.DUPLICATE_SKIPPED
        assert keyed_duplicate.dedupe_key == keyed.dedupe_key
        assert len(requests) == 3

        with pytest.raises(StorageError) as excinfo:
            client.post_payload(
                "alerts",
                {"content": "changed payload"},
                idempotency_key="release-1",
            )
        assert excinfo.value.code is ErrorCode.STATE_CLAIM_CONFLICT
        assert len(requests) == 3

        clock[0] += 61.0
        after_expiry = client.send("alerts", content="hello")
        assert after_expiry.outcome is DeliveryOutcome.POSTED
        assert len(requests) == 4
    finally:
        client.close()
        state.close()
        post_log.close()

    conn = sqlite3.connect(tmp_path / "post.sqlite3")
    rows = conn.execute(
        "SELECT status, error_code, attempts FROM post_log ORDER BY id"
    ).fetchall()
    conn.close()
    assert rows == [
        ("posted", None, 1),
        ("duplicate", "duplicate", 0),
        ("posted", None, 1),
        ("posted", None, 1),
        ("duplicate", "duplicate", 0),
        ("failed", "state_claim_conflict", 0),
        ("posted", None, 1),
    ]


def test_failed_delivery_releases_claim_for_retry(tmp_path: Path) -> None:
    state = SQLiteStateStore(tmp_path / "state.sqlite3")
    post_log = PostLog(tmp_path / "post.sqlite3")
    calls = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        if calls[0] == 1:
            return httpx.Response(500, json={"message": "synthetic"})
        return httpx.Response(204)

    registry, _ = _registry()
    client = _client(
        handler,
        registry=registry,
        retry_policy=RetryPolicy(
            max_attempts=1,
            base_delay_seconds=0.0,
            max_delay_seconds=0.0,
            jitter=0.0,
        ),
        rate_limit_policy=RateLimitPolicy(max_posts=10, window_seconds=60.0),
        state_store=state,
        post_log=post_log,
        dedupe_ttl_seconds=60.0,
    )
    try:
        with pytest.raises(WebhookError) as excinfo:
            client.send("alerts", content="retry after failure")
        assert excinfo.value.code is ErrorCode.HTTP_SERVER_ERROR
        assert excinfo.value.attempts == 1
        assert getattr(excinfo.value, "post_log_id", None) is not None
        result = client.send("alerts", content="retry after failure")
        assert result.outcome is DeliveryOutcome.POSTED
        assert result.http_status == 204
        assert calls[0] == 2
    finally:
        client.close()
        state.close()
        post_log.close()

    conn = sqlite3.connect(tmp_path / "post.sqlite3")
    rows = conn.execute("SELECT status, error_code FROM post_log ORDER BY id").fetchall()
    conn.close()
    assert rows == [("failed", "http_server_error"), ("posted", None)]


def test_local_rate_limit_dedupe_and_retry_after(tmp_path: Path) -> None:
    clock = [1_000.0]
    state = SQLiteStateStore(tmp_path / "state.sqlite3", clock=lambda: clock[0])
    post_log = PostLog(tmp_path / "post.sqlite3")
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(204)

    registry, _ = _registry()
    client = _client(
        handler,
        registry=registry,
        retry_policy=RetryPolicy(max_attempts=1, jitter=0.0),
        rate_limit_policy=RateLimitPolicy(max_posts=2, window_seconds=60.0),
        state_store=state,
        post_log=post_log,
        dedupe_ttl_seconds=60.0,
        clock=lambda: clock[0],
    )
    try:
        assert client.send("alerts", content="one").outcome is DeliveryOutcome.POSTED
        assert client.send("alerts", content="two").outcome is DeliveryOutcome.POSTED
        duplicate = client.send("alerts", content="one")
        assert duplicate.outcome is DeliveryOutcome.DUPLICATE_SKIPPED
        assert len(requests) == 2

        with pytest.raises(LocalRateLimitError) as excinfo:
            client.send("alerts", content="three")
        assert excinfo.value.code is ErrorCode.RATE_LIMITED
        assert excinfo.value.retry_after == pytest.approx(60.0)
        assert excinfo.value.attempts == 0
        assert getattr(excinfo.value, "post_log_id", None) is not None
        assert len(requests) == 2

        clock[0] += 60.0
        after = client.send("alerts", content="three")
        assert after.outcome is DeliveryOutcome.POSTED
        assert len(requests) == 3
    finally:
        client.close()
        state.close()
        post_log.close()

    conn = sqlite3.connect(tmp_path / "post.sqlite3")
    rows = conn.execute(
        "SELECT status, error_code, retry_after FROM post_log ORDER BY id"
    ).fetchall()
    conn.close()
    assert rows[:4] == [
        ("posted", None, None),
        ("posted", None, None),
        ("duplicate", "duplicate", None),
        ("rate_limited", "rate_limited", 60.0),
    ]
    assert rows[4] == ("posted", None, None)


def test_postlog_failure_does_not_fail_delivery(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="discord_intel.webhooks")

    class FailingPostLog:
        def record(self, **kwargs: Any) -> int:
            raise StorageError(ErrorCode.STORAGE_ERROR, "synthetic post-log failure")

    client = _client(
        lambda request: httpx.Response(204),
        post_log=FailingPostLog(),  # type: ignore[arg-type]
    )
    result = client.send("alerts", content="still delivered")
    assert result.outcome is DeliveryOutcome.POSTED
    assert result.post_log_id is None
    assert "post_log_write_failed" in caplog.text
    assert "error_code=storage_error" in caplog.text


def test_finalize_failure_does_not_fail_delivery(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="discord_intel.webhooks")

    class FinalizeFailStore(SQLiteStateStore):
        def finalize_dedupe_posted(self, *args: Any, **kwargs: Any) -> bool:
            raise StorageError(ErrorCode.STORAGE_ERROR, "synthetic finalize failure")

    state = FinalizeFailStore(tmp_path / "state.sqlite3")
    try:
        client = _client(
            lambda request: httpx.Response(204),
            state_store=state,
            dedupe_ttl_seconds=60.0,
        )
        result = client.send("alerts", content="posted despite finalize")
        assert result.outcome is DeliveryOutcome.POSTED
        assert "state_finalize_failed" in caplog.text
        assert "error_code=storage_error" in caplog.text
    finally:
        state.close()


def test_rate_limit_storage_error_releases_claim(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="discord_intel.webhooks")

    class RateFailStore(SQLiteStateStore):
        def acquire_rate_slot(self, *args: Any, **kwargs: Any) -> Any:
            raise StorageError(ErrorCode.STORAGE_ERROR, "synthetic rate failure")

        def release_dedupe_claim(self, *args: Any, **kwargs: Any) -> bool:
            raise StorageError(ErrorCode.STORAGE_ERROR, "synthetic release failure")

    state = RateFailStore(tmp_path / "state.sqlite3")
    try:
        client = _client(
            lambda request: httpx.Response(204),
            state_store=state,
            dedupe_ttl_seconds=60.0,
            rate_limit_policy=RateLimitPolicy(max_posts=2, window_seconds=60.0),
        )
        with pytest.raises(StorageError) as excinfo:
            client.send("alerts", content="cannot acquire rate slot")
        assert excinfo.value.code is ErrorCode.STORAGE_ERROR
        assert "state_release_failed" in caplog.text
    finally:
        state.close()
