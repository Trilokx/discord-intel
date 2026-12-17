from __future__ import annotations

import math
from pathlib import Path

import pytest

from discord_intel.config import (
    DEFAULT_WEBHOOK_HOSTS,
    ChannelRegistry,
    DeliverySettings,
    RateLimitPolicy,
    RetryPolicy,
    convention_env_var,
    normalize_allowed_hosts,
    normalize_channel_name,
    validate_webhook_url,
)
from discord_intel.errors import ConfigError, ErrorCode
from tests.helpers import (
    base_channel_env,
    discord_host,
    synthetic_id,
    synthetic_webhook_token,
    synthetic_webhook_url,
)


def test_channel_name_normalization_and_env_convention() -> None:
    assert normalize_channel_name("  Releases-2026 ") == "releases-2026"
    assert normalize_channel_name("ops_alerts") == "ops_alerts"
    assert convention_env_var("releases") == "DISCORD_INTEL_WEBHOOK_RELEASES"
    assert convention_env_var("ops-alerts") == "DISCORD_INTEL_WEBHOOK_OPS_ALERTS"
    assert convention_env_var("ops_alerts") == "DISCORD_INTEL_WEBHOOK_OPS_ALERTS"

    for invalid in ("", " ", "bad name", "-leading", "_leading", "a" * 65, "a/b"):
        with pytest.raises(ConfigError) as excinfo:
            normalize_channel_name(invalid)
        assert excinfo.value.code is ErrorCode.CONFIG_INVALID


def test_registry_convention_mapping_and_redacted_repr() -> None:
    env = base_channel_env()
    registry = ChannelRegistry.from_env(env)
    assert registry.channels == ("alerts", "reports")
    route = registry.resolve("ALERTS")
    assert route.channel == "alerts"
    assert route.env_var == "DISCORD_INTEL_WEBHOOK_ALERTS"
    assert route.url == env["DISCORD_INTEL_WEBHOOK_ALERTS"]
    assert env["DISCORD_INTEL_WEBHOOK_ALERTS"] not in repr(route)
    assert env["DISCORD_INTEL_WEBHOOK_ALERTS"] not in str(route)
    assert env["DISCORD_INTEL_WEBHOOK_ALERTS"] not in repr(registry)
    assert registry.has("alerts") is True
    assert registry.has("unknown") is False
    statuses = {row.channel: row for row in registry.status()}
    assert statuses["alerts"].state == "ok"
    assert statuses["reports"].state == "ok"
    assert synthetic_webhook_token() not in repr(statuses["alerts"])

    original = registry.redactor()
    assert original.redact(f"send failed for {env['DISCORD_INTEL_WEBHOOK_ALERTS']}") == (
        "send failed for [REDACTED_WEBHOOK_URL]"
    )
    assert registry.configured_urls() == (
        env["DISCORD_INTEL_WEBHOOK_ALERTS"],
        env["DISCORD_INTEL_WEBHOOK_REPORTS"],
    )


def test_registry_explicit_map_merges_and_uses_custom_env_var() -> None:
    custom_url = synthetic_webhook_url(
        host="hooks.invalid",
        webhook_id=synthetic_id(9),
        token=synthetic_webhook_token("custom"),
    )
    env = {
        "DISCORD_INTEL_CHANNELS": "status",
        "DISCORD_INTEL_CHANNEL_MAP": '{"ops-alerts":"CUSTOM_WEBHOOK_OPS"}',
        "DISCORD_INTEL_ALLOWED_WEBHOOK_HOSTS": "hooks.invalid",
        "CUSTOM_WEBHOOK_OPS": custom_url,
        "DISCORD_INTEL_WEBHOOK_STATUS": synthetic_webhook_url(host="hooks.invalid"),
    }
    registry = ChannelRegistry.from_env(env)
    assert registry.channels == ("status", "ops-alerts")
    assert registry.env_var_for("ops-alerts") == "CUSTOM_WEBHOOK_OPS"
    assert registry.resolve("ops-alerts").url == custom_url


def test_registry_rejects_missing_or_invalid_webhook_without_echoing_value() -> None:
    env = base_channel_env()
    del env["DISCORD_INTEL_WEBHOOK_ALERTS"]
    registry = ChannelRegistry.from_env(env)
    with pytest.raises(ConfigError) as excinfo:
        registry.resolve("alerts")
    assert excinfo.value.code is ErrorCode.WEBHOOK_MISSING
    assert "DISCORD_INTEL_WEBHOOK_ALERTS" in str(excinfo.value)
    assert registry.status()[0].state == "missing"

    secret_url = synthetic_webhook_url(host="evil.invalid")
    env = base_channel_env()
    env["DISCORD_INTEL_WEBHOOK_ALERTS"] = secret_url
    registry = ChannelRegistry.from_env(env)
    with pytest.raises(ConfigError) as excinfo:
        registry.resolve("alerts")
    assert excinfo.value.code is ErrorCode.WEBHOOK_INVALID
    assert secret_url not in str(excinfo.value)
    assert synthetic_webhook_token() not in str(excinfo.value)
    status = registry.status()[0]
    assert status.state == "invalid"
    assert status.error_code == ErrorCode.WEBHOOK_INVALID.value
    assert secret_url not in repr(status)


def test_unknown_channel_errors() -> None:
    registry = ChannelRegistry.from_env(base_channel_env())
    with pytest.raises(ConfigError) as excinfo:
        registry.resolve("missing")
    assert excinfo.value.code is ErrorCode.CHANNEL_UNKNOWN
    with pytest.raises(ConfigError) as excinfo:
        registry.resolve("bad channel")
    assert excinfo.value.code is ErrorCode.CHANNEL_UNKNOWN
    leaked_url = synthetic_webhook_url(host=discord_host())
    with pytest.raises(ConfigError) as excinfo:
        registry.resolve(leaked_url)
    assert excinfo.value.code is ErrorCode.CHANNEL_UNKNOWN
    assert leaked_url not in str(excinfo.value)
    assert synthetic_webhook_token() not in str(excinfo.value)


_CREDENTIAL_URL = "https://" + "user" + ":" + "pass" + "@" + discord_host() + "/hook"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "http://discord.com/api/webhooks/placeholder/path",
        "https://",
        "ftp://discord.com/hook",
        _CREDENTIAL_URL,
        "https://discord.com/hook#fragment",
        "https://discord.com:8443/hook",
        "https://discord.com/",
        "https://discord.com/hook with space",
        "not a url",
    ],
)
def test_validate_webhook_url_rejects_unsafe_urls(bad_url: str) -> None:
    with pytest.raises(ConfigError) as excinfo:
        validate_webhook_url(
            bad_url,
            allowed_hosts={discord_host()},
        )
    assert excinfo.value.code is ErrorCode.WEBHOOK_INVALID
    if len(bad_url) > 10:
        assert bad_url not in str(excinfo.value)


def test_validate_webhook_url_default_hosts_and_https_443() -> None:
    assert "discord.com" in DEFAULT_WEBHOOK_HOSTS
    valid = f"https://{discord_host()}:443/api/webhooks/{synthetic_id(3)}/token-not-real"
    assert validate_webhook_url(valid) == valid
    versioned = validate_webhook_url(
        synthetic_webhook_url(host="hooks.invalid", versioned=True),
        allowed_hosts={"hooks.invalid"},
    )
    assert "/api/v10/webhooks/" in versioned
    with pytest.raises(ConfigError) as excinfo:
        validate_webhook_url("https://example.invalid/hook")
    assert excinfo.value.code is ErrorCode.WEBHOOK_INVALID
    assert "example.invalid/hook" not in str(excinfo.value)


def test_allowed_hosts_normalization_and_env_override() -> None:
    assert normalize_allowed_hosts(["Example.COM.", "hooks.invalid"]) == frozenset(
        {"example.com", "hooks.invalid"}
    )
    with pytest.raises(ConfigError):
        normalize_allowed_hosts([])
    for invalid in ("", "bad host", "a..b", "-bad.com", "http://example.com"):
        with pytest.raises(ConfigError):
            normalize_allowed_hosts([invalid])
    env = base_channel_env()
    env["DISCORD_INTEL_ALLOWED_WEBHOOK_HOSTS"] = "hooks.invalid,example.test"
    registry = ChannelRegistry.from_env(env)
    assert registry.resolve("alerts").url.startswith("https://hooks.invalid/")
    env["DISCORD_INTEL_ALLOWED_WEBHOOK_HOSTS"] = "example.test"
    with pytest.raises(ConfigError) as excinfo:
        ChannelRegistry.from_env(env).resolve("alerts")
    assert excinfo.value.code is ErrorCode.WEBHOOK_INVALID


@pytest.mark.parametrize(
    "mapping",
    [
        "not json",
        "[]",
        '"string"',
        '{"alerts": "bad env"}',
        '{"alerts": "lowercase_env"}',
        '{"alerts": 123}',
        '{"alerts": "DISCORD_INTEL_WEBHOOK_REPORTS"}',
        '{"bad channel": "CUSTOM_WEBHOOK"}',
    ],
)
def test_registry_rejects_bad_channel_map(mapping: str) -> None:
    env = base_channel_env()
    env["DISCORD_INTEL_CHANNEL_MAP"] = mapping
    with pytest.raises(ConfigError) as excinfo:
        ChannelRegistry.from_env(env)
    assert excinfo.value.code is ErrorCode.CONFIG_INVALID


def test_registry_requires_nonempty_configuration_and_clean_lists() -> None:
    with pytest.raises(ConfigError) as excinfo:
        ChannelRegistry.from_env({})
    assert excinfo.value.code is ErrorCode.CONFIG_INVALID

    env = {"DISCORD_INTEL_CHANNELS": "status,,reports"}
    with pytest.raises(ConfigError) as excinfo:
        ChannelRegistry.from_env(env)
    assert excinfo.value.code is ErrorCode.CONFIG_INVALID

    with pytest.raises(ConfigError):
        ChannelRegistry({"alerts": "not-an-env-var"})
    with pytest.raises(ConfigError):
        ChannelRegistry({"alerts": "A", "ALERTS": "B"})


def test_retry_policy_validation_and_env_parsing() -> None:
    policy = RetryPolicy()
    assert policy.max_attempts == 4
    assert 429 in policy.retry_statuses
    assert RetryPolicy(retry_statuses=frozenset({503})).retry_statuses == frozenset({429, 503})

    env = {
        "DISCORD_INTEL_MAX_ATTEMPTS": "5",
        "DISCORD_INTEL_HTTP_TIMEOUT_SECONDS": "2.5",
        "DISCORD_INTEL_BACKOFF_BASE_SECONDS": "0",
        "DISCORD_INTEL_BACKOFF_MAX_SECONDS": "4",
        "DISCORD_INTEL_BACKOFF_JITTER": "0.5",
        "DISCORD_INTEL_MAX_RETRY_AFTER_SECONDS": "12",
        "DISCORD_INTEL_RETRY_STATUSES": "500,502",
    }
    parsed = RetryPolicy.from_env(env)
    assert parsed.max_attempts == 5
    assert parsed.timeout_seconds == 2.5
    assert parsed.base_delay_seconds == 0.0
    assert parsed.max_retry_after_seconds == 12.0
    assert parsed.retry_statuses == frozenset({429, 500, 502})

    for bad in (
        {"max_attempts": 0},
        {"max_attempts": True},
        {"timeout_seconds": 0},
        {"timeout_seconds": math.nan},
        {"base_delay_seconds": -1},
        {"max_delay_seconds": 0.1, "base_delay_seconds": 1.0},
        {"jitter": 1.1},
        {"jitter": -0.1},
        {"max_retry_after_seconds": math.inf},
        {"retry_statuses": frozenset()},
        {"retry_statuses": frozenset({200})},
    ):
        with pytest.raises(ConfigError):
            RetryPolicy(**bad)

    for bad_env in (
        {"DISCORD_INTEL_MAX_ATTEMPTS": "0"},
        {"DISCORD_INTEL_MAX_ATTEMPTS": "many"},
        {"DISCORD_INTEL_BACKOFF_JITTER": "nan"},
        {"DISCORD_INTEL_RETRY_STATUSES": "500,bad"},
        {"DISCORD_INTEL_RETRY_STATUSES": "200"},
        {"DISCORD_INTEL_BACKOFF_BASE_SECONDS": "5", "DISCORD_INTEL_BACKOFF_MAX_SECONDS": "2"},
    ):
        with pytest.raises(ConfigError):
            RetryPolicy.from_env(bad_env)


def test_rate_limit_policy_validation_and_env() -> None:
    assert RateLimitPolicy().max_posts == 5
    policy = RateLimitPolicy.from_env(
        {
            "DISCORD_INTEL_RATE_LIMIT_MAX_POSTS": "3",
            "DISCORD_INTEL_RATE_LIMIT_WINDOW_SECONDS": "15.5",
        }
    )
    assert (policy.max_posts, policy.window_seconds) == (3, 15.5)
    for bad in (
        {"max_posts": 0},
        {"max_posts": 1.5},
        {"window_seconds": 0},
        {"window_seconds": math.inf},
    ):
        with pytest.raises(ConfigError):
            RateLimitPolicy(**bad)
    with pytest.raises(ConfigError):
        RateLimitPolicy.from_env({"DISCORD_INTEL_RATE_LIMIT_MAX_POSTS": "0"})


def test_delivery_settings_from_env(tmp_path: Path) -> None:
    env = base_channel_env()
    env.update(
        {
            "DISCORD_INTEL_STATE_DB": str(tmp_path / "state.sqlite3"),
            "DISCORD_INTEL_POST_LOG_DB": str(tmp_path / "post.sqlite3"),
            "DISCORD_INTEL_DEDUP_TTL_SECONDS": "0",
            "DISCORD_INTEL_RATE_LIMIT_MAX_POSTS": "2",
        }
    )
    settings = DeliverySettings.from_env(env)
    assert settings.state_db_path == tmp_path / "state.sqlite3"
    assert settings.post_log_db_path == tmp_path / "post.sqlite3"
    assert settings.dedupe_ttl_seconds == 0.0
    assert settings.rate_limit.max_posts == 2
    assert settings.channels.channels == ("alerts", "reports")
    with pytest.raises(ConfigError):
        DeliverySettings.from_env({**env, "DISCORD_INTEL_DEDUP_TTL_SECONDS": "-1"})
    with pytest.raises(ConfigError):
        DeliverySettings.from_env({"DISCORD_INTEL_API_BASE_URL": "https://example.invalid"})
