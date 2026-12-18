"""Environment-driven configuration for webhook channels and delivery."""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .errors import ConfigError, ErrorCode
from .redaction import REDACTED_WEBHOOK_URL, Redactor

DEFAULT_WEBHOOK_HOSTS = frozenset(
    {"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"}
)
DEFAULT_STATE_DB = "var/state.sqlite3"
DEFAULT_POST_LOG_DB = "var/post_log.sqlite3"
DEFAULT_AUDIT_DB = "var/audit.sqlite3"
DEFAULT_POST_LOG_RETENTION_DAYS = 30.0

_CHANNEL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_ENV_VAR_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")
_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")


def normalize_channel_name(name: str) -> str:
    """Normalize and validate a channel key."""

    if not isinstance(name, str):
        raise ConfigError(ErrorCode.CONFIG_INVALID, "Channel name must be a string.")
    normalized = name.strip().lower()
    if not _CHANNEL_RE.fullmatch(normalized):
        raise ConfigError(
            ErrorCode.CONFIG_INVALID,
            "Channel names must match [a-z0-9][a-z0-9_-]{0,63}.",
        )
    return normalized


def convention_env_var(channel: str) -> str:
    """Return the conventional webhook environment variable for a channel."""

    normalized = normalize_channel_name(channel)
    suffix = re.sub(r"[^a-z0-9]+", "_", normalized).strip("_").upper()
    return f"DISCORD_INTEL_WEBHOOK_{suffix}"


def normalize_allowed_hosts(hosts: Iterable[str]) -> frozenset[str]:
    """Normalize allowed webhook hostnames, failing closed on empty input."""

    cleaned: set[str] = set()
    for raw in hosts:
        if not isinstance(raw, str):
            raise ConfigError(ErrorCode.CONFIG_INVALID, "Allowed hosts must be strings.")
        host = raw.strip().rstrip(".").lower()
        if not host or not _HOST_RE.fullmatch(host) or ".." in host:
            raise ConfigError(ErrorCode.CONFIG_INVALID, "Allowed hosts contain an invalid hostname.")
        cleaned.add(host)
    if not cleaned:
        raise ConfigError(ErrorCode.CONFIG_INVALID, "At least one allowed webhook host is required.")
    return frozenset(cleaned)


def parse_allowed_hosts(env: Mapping[str, str]) -> frozenset[str]:
    """Read allowed webhook hosts from the environment with a safe default."""

    raw = env.get("DISCORD_INTEL_ALLOWED_WEBHOOK_HOSTS")
    if raw is None or not raw.strip():
        return DEFAULT_WEBHOOK_HOSTS
    return normalize_allowed_hosts(raw.split(","))


def validate_webhook_url(url: str, *, allowed_hosts: Iterable[str] = DEFAULT_WEBHOOK_HOSTS) -> str:
    """Validate a webhook URL and return it stripped, without ever echoing it."""

    if not isinstance(url, str) or not url.strip():
        raise ConfigError(ErrorCode.WEBHOOK_INVALID, "Webhook URL is empty.")
    candidate = url.strip()
    if any(character.isspace() for character in candidate):
        raise ConfigError(ErrorCode.WEBHOOK_INVALID, "Webhook URL contains whitespace.")
    try:
        parsed = urlsplit(candidate)
        port = parsed.port
    except ValueError:
        raise ConfigError(ErrorCode.WEBHOOK_INVALID, "Webhook URL is malformed.") from None
    if parsed.scheme.lower() != "https":
        raise ConfigError(ErrorCode.WEBHOOK_INVALID, "Webhook URL must use HTTPS.")
    if not parsed.hostname:
        raise ConfigError(ErrorCode.WEBHOOK_INVALID, "Webhook URL has no hostname.")
    if parsed.username is not None or parsed.password is not None:
        raise ConfigError(ErrorCode.WEBHOOK_INVALID, "Webhook URL must not embed credentials.")
    if parsed.fragment:
        raise ConfigError(ErrorCode.WEBHOOK_INVALID, "Webhook URL must not contain a fragment.")
    if port not in (None, 443):
        raise ConfigError(ErrorCode.WEBHOOK_INVALID, "Webhook URL must use the standard HTTPS port.")
    host = parsed.hostname.rstrip(".").lower()
    if host not in normalize_allowed_hosts(allowed_hosts):
        raise ConfigError(
            ErrorCode.WEBHOOK_INVALID,
            "Webhook URL host is not in the allowed hosts list.",
        )
    if not parsed.path or parsed.path == "/":
        raise ConfigError(ErrorCode.WEBHOOK_INVALID, "Webhook URL must include a path.")
    return candidate


def _require_positive_number(value: object, label: str, *, allow_zero: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(ErrorCode.CONFIG_INVALID, f"{label} must be a number.")
    number = float(value)
    if not math.isfinite(number):
        raise ConfigError(ErrorCode.CONFIG_INVALID, f"{label} must be finite.")
    if number < 0 or (number == 0 and not allow_zero):
        comparator = "zero or greater" if allow_zero else "greater than zero"
        raise ConfigError(ErrorCode.CONFIG_INVALID, f"{label} must be {comparator}.")
    return number


def _require_positive_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ConfigError(ErrorCode.CONFIG_INVALID, f"{label} must be a positive integer.")
    return value


def _env_number(
    env: Mapping[str, str],
    name: str,
    default: float,
    *,
    allow_zero: bool = False,
    integer: bool = False,
) -> float | int:
    raw = env.get(name)
    if raw is None or not str(raw).strip():
        return default
    text = str(raw).strip()
    try:
        if integer:
            value: int | float = int(text)
        else:
            value = float(text)
    except ValueError:
        raise ConfigError(ErrorCode.CONFIG_INVALID, f"{name} must be numeric.") from None
    if integer:
        return _require_positive_int(int(value), name)
    return _require_positive_number(value, name, allow_zero=allow_zero)


@dataclass(frozen=True, repr=False)
class WebhookRoute:
    """Resolved channel route. The URL is omitted from repr and str."""

    channel: str
    env_var: str
    url: str = field(repr=False)

    def __repr__(self) -> str:
        return (
            f"WebhookRoute(channel={self.channel!r}, env_var={self.env_var!r}, "
            f"url={REDACTED_WEBHOOK_URL!r})"
        )

    __str__ = __repr__


@dataclass(frozen=True)
class ChannelStatus:
    """Redacted configuration status for one channel."""

    channel: str
    env_var: str
    state: str  # "ok" | "missing" | "invalid"
    error_code: str | None = None


class ChannelRegistry:
    """Map generic channel names to webhook environment variables."""

    def __init__(
        self,
        bindings: Mapping[str, str],
        *,
        env: Mapping[str, str] | None = None,
        allowed_hosts: Iterable[str] = DEFAULT_WEBHOOK_HOSTS,
    ) -> None:
        parsed: dict[str, str] = {}
        for raw_channel, raw_env in bindings.items():
            channel = normalize_channel_name(raw_channel)
            if not isinstance(raw_env, str) or not _ENV_VAR_RE.fullmatch(raw_env):
                raise ConfigError(
                    ErrorCode.CONFIG_INVALID,
                    "Webhook env variable names must be uppercase identifiers.",
                )
            if channel in parsed:
                raise ConfigError(ErrorCode.CONFIG_INVALID, "Duplicate channel mapping.")
            parsed[channel] = raw_env
        self._bindings = parsed
        self._env = dict(os.environ if env is None else env)
        self._allowed_hosts = normalize_allowed_hosts(allowed_hosts)

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        *,
        allowed_hosts: Iterable[str] | None = None,
    ) -> ChannelRegistry:
        """Build a registry from ``DISCORD_INTEL_CHANNELS`` and optional JSON map."""

        source = os.environ if env is None else env
        bindings: dict[str, str] = {}
        channels_raw = source.get("DISCORD_INTEL_CHANNELS", "")
        if channels_raw.strip():
            for piece in channels_raw.split(","):
                if not piece.strip():
                    raise ConfigError(
                        ErrorCode.CONFIG_INVALID,
                        "DISCORD_INTEL_CHANNELS contains an empty entry.",
                    )
                channel = normalize_channel_name(piece)
                env_var = convention_env_var(channel)
                if channel in bindings and bindings[channel] != env_var:
                    raise ConfigError(ErrorCode.CONFIG_INVALID, "Duplicate channel mapping.")
                bindings[channel] = env_var

        mapping_raw = source.get("DISCORD_INTEL_CHANNEL_MAP", "")
        if mapping_raw.strip():
            try:
                mapping = json.loads(mapping_raw)
            except json.JSONDecodeError:
                raise ConfigError(
                    ErrorCode.CONFIG_INVALID,
                    "DISCORD_INTEL_CHANNEL_MAP must be a JSON object.",
                ) from None
            if not isinstance(mapping, dict):
                raise ConfigError(
                    ErrorCode.CONFIG_INVALID,
                    "DISCORD_INTEL_CHANNEL_MAP must be a JSON object.",
                )
            for raw_channel, raw_env in mapping.items():
                if not isinstance(raw_channel, str) or not isinstance(raw_env, str):
                    raise ConfigError(
                        ErrorCode.CONFIG_INVALID,
                        "DISCORD_INTEL_CHANNEL_MAP keys and values must be strings.",
                    )
                channel = normalize_channel_name(raw_channel)
                env_var = raw_env.strip()
                if not _ENV_VAR_RE.fullmatch(env_var):
                    raise ConfigError(
                        ErrorCode.CONFIG_INVALID,
                        "DISCORD_INTEL_CHANNEL_MAP values must be environment variable names.",
                    )
                if channel in bindings and bindings[channel] != env_var:
                    raise ConfigError(
                        ErrorCode.CONFIG_INVALID,
                        "Channel mapping conflicts between DISCORD_INTEL_CHANNELS and CHANNEL_MAP.",
                    )
                bindings[channel] = env_var

        if not bindings:
            raise ConfigError(
                ErrorCode.CONFIG_INVALID,
                "No channels configured; set DISCORD_INTEL_CHANNELS or DISCORD_INTEL_CHANNEL_MAP.",
            )
        hosts = parse_allowed_hosts(source) if allowed_hosts is None else allowed_hosts
        return cls(bindings, env=source, allowed_hosts=hosts)

    @property
    def channels(self) -> tuple[str, ...]:
        return tuple(self._bindings.keys())

    @property
    def bindings(self) -> dict[str, str]:
        return dict(self._bindings)

    def env_var_for(self, channel: str) -> str:
        try:
            normalized = normalize_channel_name(channel)
        except ConfigError:
            raise ConfigError(
                ErrorCode.CHANNEL_UNKNOWN,
                "Channel is invalid or not configured.",
            ) from None
        if normalized not in self._bindings:
            raise ConfigError(
                ErrorCode.CHANNEL_UNKNOWN,
                f"Channel '{normalized}' is not configured.",
            )
        return self._bindings[normalized]

    def has(self, channel: str) -> bool:
        try:
            normalized = normalize_channel_name(channel)
        except ConfigError:
            return False
        return normalized in self._bindings

    def resolve(self, channel: str) -> WebhookRoute:
        """Resolve a channel to a validated webhook route."""

        env_var = self.env_var_for(channel)
        normalized = normalize_channel_name(channel)
        raw_url = self._env.get(env_var)
        if raw_url is None or not raw_url.strip():
            raise ConfigError(
                ErrorCode.WEBHOOK_MISSING,
                f"No webhook configured for channel '{normalized}' ({env_var}).",
            )
        url = validate_webhook_url(raw_url, allowed_hosts=self._allowed_hosts)
        return WebhookRoute(channel=normalized, env_var=env_var, url=url)

    def status(self) -> tuple[ChannelStatus, ...]:
        """Return redacted per-channel configuration status without URLs."""

        rows: list[ChannelStatus] = []
        for channel, env_var in self._bindings.items():
            raw_url = self._env.get(env_var)
            if raw_url is None or not raw_url.strip():
                rows.append(ChannelStatus(channel, env_var, "missing", ErrorCode.WEBHOOK_MISSING.value))
                continue
            try:
                validate_webhook_url(raw_url, allowed_hosts=self._allowed_hosts)
            except ConfigError as exc:
                rows.append(ChannelStatus(channel, env_var, "invalid", exc.code.value))
                continue
            rows.append(ChannelStatus(channel, env_var, "ok"))
        return tuple(rows)

    def configured_urls(self) -> tuple[str, ...]:
        """Return raw configured URLs for redactor construction only.

        Callers must never log or serialize the return value.
        """

        urls: list[str] = []
        for env_var in self._bindings.values():
            raw_url = self._env.get(env_var)
            if raw_url is not None and raw_url.strip():
                urls.append(raw_url.strip())
        return tuple(urls)

    def redactor(self, extra: Redactor | None = None) -> Redactor:
        base = extra or Redactor()
        return base.extend(webhook_urls=self.configured_urls())

    def __repr__(self) -> str:
        return f"ChannelRegistry(channels={self.channels!r})"


@dataclass(frozen=True)
class RetryPolicy:
    """HTTP retry, timeout, backoff, and jitter settings."""

    max_attempts: int = 4
    timeout_seconds: float = 10.0
    base_delay_seconds: float = 0.5
    max_delay_seconds: float = 30.0
    jitter: float = 0.25
    max_retry_after_seconds: float = 60.0
    retry_statuses: frozenset[int] = field(
        default_factory=lambda: frozenset({429, 500, 502, 503, 504})
    )

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "max_attempts",
            _require_positive_int(self.max_attempts, "max_attempts"),
        )
        object.__setattr__(
            self,
            "timeout_seconds",
            _require_positive_number(self.timeout_seconds, "timeout_seconds"),
        )
        base = _require_positive_number(
            self.base_delay_seconds, "base_delay_seconds", allow_zero=True
        )
        maximum = _require_positive_number(
            self.max_delay_seconds, "max_delay_seconds", allow_zero=True
        )
        if maximum < base:
            raise ConfigError(ErrorCode.CONFIG_INVALID, "max_delay_seconds must be >= base_delay.")
        object.__setattr__(self, "base_delay_seconds", base)
        object.__setattr__(self, "max_delay_seconds", maximum)
        jitter = _require_positive_number(self.jitter, "jitter", allow_zero=True)
        if jitter > 1.0:
            raise ConfigError(ErrorCode.CONFIG_INVALID, "jitter must be between 0 and 1.")
        object.__setattr__(self, "jitter", jitter)
        object.__setattr__(
            self,
            "max_retry_after_seconds",
            _require_positive_number(
                self.max_retry_after_seconds, "max_retry_after_seconds", allow_zero=True
            ),
        )
        statuses = frozenset(self.retry_statuses)
        if not statuses or any(
            isinstance(status, bool) or not isinstance(status, int) or not 400 <= status <= 599
            for status in statuses
        ):
            raise ConfigError(
                ErrorCode.CONFIG_INVALID,
                "retry_statuses must contain HTTP status codes between 400 and 599.",
            )
        object.__setattr__(self, "retry_statuses", statuses | {429})

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> RetryPolicy:
        source = os.environ if env is None else env
        raw_statuses = source.get("DISCORD_INTEL_RETRY_STATUSES")
        if raw_statuses is not None and raw_statuses.strip():
            try:
                statuses = frozenset(
                    int(piece.strip()) for piece in raw_statuses.split(",") if piece.strip()
                )
            except ValueError:
                raise ConfigError(
                    ErrorCode.CONFIG_INVALID,
                    "DISCORD_INTEL_RETRY_STATUSES must be comma-separated status codes.",
                ) from None
        else:
            statuses = frozenset({429, 500, 502, 503, 504})
        return cls(
            max_attempts=int(_env_number(source, "DISCORD_INTEL_MAX_ATTEMPTS", 4, integer=True)),
            timeout_seconds=float(_env_number(source, "DISCORD_INTEL_HTTP_TIMEOUT_SECONDS", 10.0)),
            base_delay_seconds=float(
                _env_number(source, "DISCORD_INTEL_BACKOFF_BASE_SECONDS", 0.5, allow_zero=True)
            ),
            max_delay_seconds=float(
                _env_number(source, "DISCORD_INTEL_BACKOFF_MAX_SECONDS", 30.0, allow_zero=True)
            ),
            jitter=float(_env_number(source, "DISCORD_INTEL_BACKOFF_JITTER", 0.25, allow_zero=True)),
            max_retry_after_seconds=float(
                _env_number(
                    source,
                    "DISCORD_INTEL_MAX_RETRY_AFTER_SECONDS",
                    60.0,
                    allow_zero=True,
                )
            ),
            retry_statuses=statuses,
        )


@dataclass(frozen=True)
class RateLimitPolicy:
    """Persistent per-channel sliding-window rate limit."""

    max_posts: int = 5
    window_seconds: float = 60.0

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "max_posts",
            _require_positive_int(self.max_posts, "max_posts"),
        )
        object.__setattr__(
            self,
            "window_seconds",
            _require_positive_number(self.window_seconds, "window_seconds"),
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> RateLimitPolicy:
        source = os.environ if env is None else env
        return cls(
            max_posts=int(
                _env_number(source, "DISCORD_INTEL_RATE_LIMIT_MAX_POSTS", 5, integer=True)
            ),
            window_seconds=float(
                _env_number(source, "DISCORD_INTEL_RATE_LIMIT_WINDOW_SECONDS", 60.0)
            ),
        )


def default_post_log_path(env: Mapping[str, str] | None = None) -> Path:
    source = os.environ if env is None else env
    raw = source.get("DISCORD_INTEL_POST_LOG_DB", DEFAULT_POST_LOG_DB)
    return Path(raw.strip() if raw and raw.strip() else DEFAULT_POST_LOG_DB)


def default_state_path(env: Mapping[str, str] | None = None) -> Path:
    source = os.environ if env is None else env
    raw = source.get("DISCORD_INTEL_STATE_DB", DEFAULT_STATE_DB)
    return Path(raw.strip() if raw and raw.strip() else DEFAULT_STATE_DB)


def default_audit_path(env: Mapping[str, str] | None = None) -> Path:
    source = os.environ if env is None else env
    raw = source.get("DISCORD_INTEL_AUDIT_DB", DEFAULT_AUDIT_DB)
    return Path(raw.strip() if raw and raw.strip() else DEFAULT_AUDIT_DB)


def default_post_log_retention_days(env: Mapping[str, str] | None = None) -> float:
    source = os.environ if env is None else env
    return float(
        _env_number(
            source,
            "DISCORD_INTEL_POST_LOG_RETENTION_DAYS",
            DEFAULT_POST_LOG_RETENTION_DAYS,
        )
    )


@dataclass(frozen=True)
class DeliverySettings:
    """Complete environment configuration for outbound webhook delivery."""

    channels: ChannelRegistry
    retry: RetryPolicy
    rate_limit: RateLimitPolicy
    dedupe_ttl_seconds: float
    state_db_path: Path
    post_log_db_path: Path

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> DeliverySettings:
        source = os.environ if env is None else env
        channels = ChannelRegistry.from_env(source)
        retry = RetryPolicy.from_env(source)
        rate_limit = RateLimitPolicy.from_env(source)
        dedupe_ttl = float(
            _env_number(source, "DISCORD_INTEL_DEDUP_TTL_SECONDS", 3600.0, allow_zero=True)
        )
        return cls(
            channels=channels,
            retry=retry,
            rate_limit=rate_limit,
            dedupe_ttl_seconds=dedupe_ttl,
            state_db_path=default_state_path(source),
            post_log_db_path=default_post_log_path(source),
        )
