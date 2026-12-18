"""Generic Discord webhook client with retries, dedupe, rate limits, and logging."""

from __future__ import annotations

import hashlib
import logging
import math
import random
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum
from typing import Any

import httpx

from ._version import __version__
from .config import (
    ChannelRegistry,
    RateLimitPolicy,
    RetryPolicy,
)
from .embeds import Embed
from .errors import (
    ConfigError,
    ErrorCode,
    LocalRateLimitError,
    PayloadError,
    StorageError,
    WebhookError,
)
from .postlog import PostLog
from .redaction import Redactor
from .state import (
    DedupeClaim,
    SQLiteStateStore,
    canonical_payload,
    compute_dedupe_key,
)

MAX_CONTENT_LENGTH = 2000
MAX_EMBEDS_PER_MESSAGE = 10
_USER_AGENT = f"discord-intel/{__version__}"
_REQUEST_HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": _USER_AGENT,
}


class DeliveryOutcome(StrEnum):
    """Outcome for a completed client call."""

    POSTED = "posted"
    DUPLICATE_SKIPPED = "duplicate_skipped"


@dataclass(frozen=True)
class DeliveryResult:
    """Result of a successful or idempotently skipped webhook call.

    Delivery failures raise ``WebhookError`` (or ``LocalRateLimitError``).
    """

    channel: str
    outcome: DeliveryOutcome
    http_status: int | None
    attempts: int
    post_log_id: int | None
    content_hash: str
    dedupe_key: str | None
    duration_ms: float

    @property
    def ok(self) -> bool:
        """True when the message was posted or was already handled."""

        return self.outcome in (DeliveryOutcome.POSTED, DeliveryOutcome.DUPLICATE_SKIPPED)

    @property
    def posted(self) -> bool:
        return self.outcome is DeliveryOutcome.POSTED


def _parse_numeric(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _parse_retry_after(response: httpx.Response) -> float | None:
    """Parse Retry-After, Discord's retry_after JSON field, or reset-after."""

    header = response.headers.get("retry-after")
    if header:
        numeric = _parse_numeric(header.strip())
        if numeric is not None:
            return numeric
        try:
            parsed = parsedate_to_datetime(header)
        except (TypeError, ValueError, IndexError):
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                parsed = parsed.replace(tzinfo=UTC)
            delta = (parsed - datetime.now(UTC)).total_seconds()
            return max(0.0, delta)
    try:
        data = response.json()
    except Exception:
        data = None
    if isinstance(data, Mapping):
        numeric = _parse_numeric(data.get("retry_after"))
        if numeric is not None:
            return numeric
    reset_after = response.headers.get("x-ratelimit-reset-after")
    if reset_after:
        return _parse_numeric(reset_after.strip())
    return None


class WebhookClient:
    """Synchronous webhook delivery client.

    Optional persistent protections are enabled by supplying a
    ``SQLiteStateStore`` and the corresponding policies. Invalid combinations
    fail closed with ``ConfigError`` instead of silently disabling safety.
    """

    def __init__(
        self,
        registry: ChannelRegistry,
        *,
        http_client: httpx.Client | None = None,
        retry_policy: RetryPolicy | None = None,
        rate_limit_policy: RateLimitPolicy | None = None,
        state_store: SQLiteStateStore | None = None,
        post_log: PostLog | None = None,
        dedupe_ttl_seconds: float = 0.0,
        redactor: Redactor | None = None,
        sleep: Callable[[float], None] | None = None,
        rng: Any = None,
        clock: Callable[[], float] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        if not isinstance(registry, ChannelRegistry):
            raise ConfigError(ErrorCode.CONFIG_INVALID, "A ChannelRegistry is required.")
        self.retry_policy = retry_policy or RetryPolicy()
        if not isinstance(self.retry_policy, RetryPolicy):
            raise ConfigError(ErrorCode.CONFIG_INVALID, "retry_policy must be a RetryPolicy.")
        if rate_limit_policy is not None and not isinstance(rate_limit_policy, RateLimitPolicy):
            raise ConfigError(ErrorCode.CONFIG_INVALID, "rate_limit_policy must be a RateLimitPolicy.")
        if (
            isinstance(dedupe_ttl_seconds, bool)
            or not isinstance(dedupe_ttl_seconds, (int, float))
            or not math.isfinite(float(dedupe_ttl_seconds))
            or float(dedupe_ttl_seconds) < 0
        ):
            raise ConfigError(
                ErrorCode.CONFIG_INVALID,
                "dedupe_ttl_seconds must be a non-negative finite number.",
            )
        self.dedupe_ttl_seconds = float(dedupe_ttl_seconds)
        self.rate_limit_policy = rate_limit_policy
        self.state_store = state_store
        self.post_log = post_log
        if (self.dedupe_ttl_seconds > 0 or self.rate_limit_policy is not None) and state_store is None:
            raise ConfigError(
                ErrorCode.CONFIG_INVALID,
                "A state_store is required when deduplication or rate limiting is enabled.",
            )
        self.registry = registry
        self.redactor = registry.redactor(extra=redactor)
        self._logger = logger or logging.getLogger("discord_intel.webhooks")
        self._sleep = sleep or time.sleep
        self._rng = rng if rng is not None else random.Random()
        self._clock = clock or time.time
        self._owns_http = http_client is None
        if http_client is None:
            self.http_client = httpx.Client(
                timeout=self.retry_policy.timeout_seconds,
                follow_redirects=False,
                headers={"User-Agent": _USER_AGENT},
            )
        else:
            self.http_client = http_client

    def __repr__(self) -> str:
        return f"WebhookClient(channels={self.registry.channels!r})"

    def close(self) -> None:
        if self._owns_http:
            self.http_client.close()

    def __enter__(self) -> WebhookClient:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _emit(self, level: int, message: str) -> None:
        self._logger.log(level, "%s", self.redactor.redact(message))

    def _error_message(self, message: str) -> str:
        return self.redactor.redact(message)

    def send(
        self,
        channel: str,
        *,
        content: str | None = None,
        embeds: Iterable[Embed | Mapping[str, Any]] | None = None,
        username: str | None = None,
        idempotency_key: str | None = None,
    ) -> DeliveryResult:
        """Build a generic message payload and deliver it to ``channel``."""

        payload: dict[str, Any] = {}
        if content is not None:
            if not isinstance(content, str) or not content.strip():
                raise PayloadError(ErrorCode.PAYLOAD_INVALID, "Message content must be non-empty.")
            if len(content) > MAX_CONTENT_LENGTH:
                raise PayloadError(
                    ErrorCode.PAYLOAD_INVALID,
                    f"Message content exceeds {MAX_CONTENT_LENGTH} characters.",
                )
            payload["content"] = content
            payload["allowed_mentions"] = {"parse": []}
        if embeds is not None:
            if isinstance(embeds, (str, bytes)):
                raise PayloadError(ErrorCode.PAYLOAD_INVALID, "embeds must be an iterable of embeds.")
            try:
                embed_items = list(embeds)
            except TypeError:
                raise PayloadError(
                    ErrorCode.PAYLOAD_INVALID,
                    "embeds must be an iterable of embeds.",
                ) from None
            if len(embed_items) > MAX_EMBEDS_PER_MESSAGE:
                raise PayloadError(
                    ErrorCode.PAYLOAD_INVALID,
                    f"A message can include at most {MAX_EMBEDS_PER_MESSAGE} embeds.",
                )
            rendered: list[dict[str, Any]] = []
            for item in embed_items:
                if isinstance(item, Embed):
                    rendered.append(item.to_dict(truncate=True))
                elif isinstance(item, Mapping):
                    rendered.append(dict(item))
                else:
                    raise PayloadError(
                        ErrorCode.PAYLOAD_INVALID,
                        "Each embed must be an Embed or a mapping.",
                    )
            if rendered:
                payload["embeds"] = rendered
        if username is not None:
            if not isinstance(username, str) or not username.strip() or len(username) > 80:
                raise PayloadError(
                    ErrorCode.PAYLOAD_INVALID,
                    "Webhook username must be a non-empty string of at most 80 characters.",
                )
            payload["username"] = username
        if not payload or ("content" not in payload and "embeds" not in payload):
            raise PayloadError(
                ErrorCode.PAYLOAD_INVALID,
                "A webhook message needs non-empty content or at least one embed.",
            )
        return self.post_payload(channel, payload, idempotency_key=idempotency_key)

    def post_payload(
        self,
        channel: str,
        payload: Mapping[str, Any],
        *,
        idempotency_key: str | None = None,
    ) -> DeliveryResult:
        """Deliver an arbitrary JSON webhook payload with optional local controls."""

        if not isinstance(payload, Mapping) or not payload:
            raise PayloadError(ErrorCode.PAYLOAD_INVALID, "Webhook payload must be a non-empty mapping.")
        payload_dict = dict(payload)
        try:
            body = canonical_payload(payload_dict)
        except TypeError:
            raise PayloadError(
                ErrorCode.PAYLOAD_INVALID,
                "Webhook payload must be JSON-serializable.",
            ) from None
        payload_hash = hashlib.sha256(body).hexdigest()

        if idempotency_key is not None:
            if (
                not isinstance(idempotency_key, str)
                or not idempotency_key.strip()
                or len(idempotency_key) > 256
            ):
                raise PayloadError(
                    ErrorCode.PAYLOAD_INVALID,
                    "idempotency_key must be a non-empty string of at most 256 characters.",
                )
            if self.state_store is None or self.dedupe_ttl_seconds <= 0:
                raise ConfigError(
                    ErrorCode.CONFIG_INVALID,
                    "idempotency_key requires deduplication to be enabled.",
                )

        route = self.registry.resolve(channel)
        channel_name = route.channel
        dedupe_active = self.state_store is not None and self.dedupe_ttl_seconds > 0
        dedupe_key = (
            compute_dedupe_key(channel_name, payload_hash, idempotency_key=idempotency_key)
            if dedupe_active
            else None
        )
        started = time.perf_counter()

        claim: DedupeClaim | None = None
        if dedupe_active:
            assert self.state_store is not None  # narrowed by dedupe_active
            claim = self.state_store.claim_dedupe(
                channel_name,
                dedupe_key=dedupe_key or "",
                content_hash_value=payload_hash,
                ttl_seconds=self.dedupe_ttl_seconds,
                now=self._clock(),
            )
            if not claim.acquired:
                if claim.reason == "key_conflict":
                    duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
                    self._safe_post_log(
                        channel=channel_name,
                        status="failed",
                        content_hash_value=payload_hash,
                        dedupe_key=dedupe_key,
                        attempts=0,
                        duration_ms=duration_ms,
                        error_code=ErrorCode.STATE_CLAIM_CONFLICT.value,
                    )
                    raise StorageError(
                        ErrorCode.STATE_CLAIM_CONFLICT,
                        "Idempotency key was already used for different content.",
                    )
                duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
                post_log_id = self._safe_post_log(
                    channel=channel_name,
                    status="duplicate",
                    content_hash_value=payload_hash,
                    dedupe_key=dedupe_key,
                    attempts=0,
                    duration_ms=duration_ms,
                    error_code=ErrorCode.DUPLICATE.value,
                )
                self._emit(
                    logging.INFO,
                    f"webhook_duplicate_suppressed channel={channel_name} reason={claim.reason}",
                )
                return DeliveryResult(
                    channel=channel_name,
                    outcome=DeliveryOutcome.DUPLICATE_SKIPPED,
                    http_status=None,
                    attempts=0,
                    post_log_id=post_log_id,
                    content_hash=payload_hash,
                    dedupe_key=dedupe_key,
                    duration_ms=duration_ms,
                )

        if self.state_store is not None and self.rate_limit_policy is not None:
            try:
                decision = self.state_store.acquire_rate_slot(
                    channel_name,
                    self.rate_limit_policy,
                    now=self._clock(),
                )
            except StorageError:
                if claim is not None:
                    self._safe_release_claim(claim, ErrorCode.STORAGE_ERROR.value)
                raise
            if not decision.allowed:
                if claim is not None:
                    self._safe_release_claim(claim, ErrorCode.RATE_LIMITED.value)
                duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
                post_log_id = self._safe_post_log(
                    channel=channel_name,
                    status="rate_limited",
                    content_hash_value=payload_hash,
                    dedupe_key=dedupe_key,
                    attempts=0,
                    duration_ms=duration_ms,
                    error_code=ErrorCode.RATE_LIMITED.value,
                    retry_after=decision.retry_after,
                )
                self._emit(
                    logging.WARNING,
                    f"webhook_rate_limited channel={channel_name} "
                    f"retry_after={decision.retry_after or 0.0:.3f}",
                )
                error = LocalRateLimitError(
                    ErrorCode.RATE_LIMITED,
                    "Local rate limit reached for channel.",
                    retry_after=decision.retry_after,
                    attempts=0,
                )
                error.post_log_id = post_log_id  # type: ignore[attr-defined]
                raise error from None

        try:
            http_status, attempts = self._deliver(channel_name, route.url, body)
        except WebhookError as error:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
            if claim is not None:
                self._safe_release_claim(claim, error.code.value)
            post_log_id = self._safe_post_log(
                channel=channel_name,
                status="failed",
                content_hash_value=payload_hash,
                dedupe_key=dedupe_key,
                attempts=error.attempts or 0,
                duration_ms=duration_ms,
                error_code=error.code.value,
                http_status=error.http_status,
                retry_after=error.retry_after,
            )
            error.post_log_id = post_log_id  # type: ignore[attr-defined]
            self._emit(
                logging.WARNING,
                f"webhook_failed channel={channel_name} error_code={error.code.value} "
                f"http_status={error.http_status} attempts={error.attempts}",
            )
            raise

        duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
        if claim is not None:
            assert self.state_store is not None
            try:
                self.state_store.finalize_dedupe_posted(
                    channel_name,
                    dedupe_key=dedupe_key or "",
                    content_hash_value=payload_hash,
                    ttl_seconds=self.dedupe_ttl_seconds,
                    now=self._clock(),
                )
            except StorageError as error:
                self._emit(
                    logging.ERROR,
                    f"state_finalize_failed channel={channel_name} error_code={error.code.value}",
                )
        post_log_id = self._safe_post_log(
            channel=channel_name,
            status="posted",
            content_hash_value=payload_hash,
            dedupe_key=dedupe_key,
            attempts=attempts,
            duration_ms=duration_ms,
            http_status=http_status,
        )
        self._emit(
            logging.INFO,
            f"webhook_posted channel={channel_name} http_status={http_status} attempts={attempts}",
        )
        return DeliveryResult(
            channel=channel_name,
            outcome=DeliveryOutcome.POSTED,
            http_status=http_status,
            attempts=attempts,
            post_log_id=post_log_id,
            content_hash=payload_hash,
            dedupe_key=dedupe_key,
            duration_ms=duration_ms,
        )

    def _backoff_delay(self, failed_attempt: int) -> float:
        policy = self.retry_policy
        raw = min(
            policy.max_delay_seconds,
            policy.base_delay_seconds * (2.0 ** min(failed_attempt - 1, 60)),
        )
        if raw <= 0:
            return 0.0
        factor = 1.0
        if policy.jitter > 0:
            factor += self._rng.uniform(-policy.jitter, policy.jitter)
        return max(0.0, min(policy.max_delay_seconds, raw * factor))

    def _deliver(self, channel_name: str, url: str, body: bytes) -> tuple[int, int]:
        policy = self.retry_policy
        attempt = 0
        while attempt < policy.max_attempts:
            attempt += 1
            try:
                response = self.http_client.post(
                    url,
                    content=body,
                    headers=_REQUEST_HEADERS,
                    timeout=policy.timeout_seconds,
                    follow_redirects=False,
                )
            except httpx.TimeoutException:
                error = WebhookError(
                    ErrorCode.HTTP_TIMEOUT,
                    self._error_message("Webhook request timed out."),
                    attempts=attempt,
                )
                if attempt < policy.max_attempts:
                    wait = self._backoff_delay(attempt)
                    self._emit(
                        logging.WARNING,
                        f"webhook_retry channel={channel_name} attempt={attempt} "
                        f"http_status=none wait_seconds={wait:.3f} error_code={error.code.value}",
                    )
                    self._sleep(wait)
                    continue
                raise error from None
            except httpx.HTTPError:
                error = WebhookError(
                    ErrorCode.HTTP_NETWORK,
                    self._error_message("Webhook transport request failed."),
                    attempts=attempt,
                )
                if attempt < policy.max_attempts:
                    wait = self._backoff_delay(attempt)
                    self._emit(
                        logging.WARNING,
                        f"webhook_retry channel={channel_name} attempt={attempt} "
                        f"http_status=none wait_seconds={wait:.3f} error_code={error.code.value}",
                    )
                    self._sleep(wait)
                    continue
                raise error from None

            status = int(response.status_code)
            if 200 <= status < 300:
                return status, attempt
            if status == 429:
                retry_after = _parse_retry_after(response)
                error = WebhookError(
                    ErrorCode.HTTP_RATE_LIMITED,
                    self._error_message("Webhook endpoint rate limited the request."),
                    retry_after=retry_after,
                    http_status=status,
                    attempts=attempt,
                )
                if retry_after is not None and retry_after > policy.max_retry_after_seconds:
                    self._emit(
                        logging.WARNING,
                        f"webhook_rate_limited channel={channel_name} http_status=429 "
                        f"retry_after={retry_after:.3f} attempts={attempt} "
                        f"error_code={error.code.value}",
                    )
                    raise error
                if attempt >= policy.max_attempts:
                    raise error
                wait = retry_after if retry_after is not None else self._backoff_delay(attempt)
                self._emit(
                    logging.WARNING,
                    f"webhook_retry channel={channel_name} attempt={attempt} http_status=429 "
                    f"wait_seconds={wait:.3f} error_code={error.code.value}",
                )
                self._sleep(wait)
                continue
            if status in policy.retry_statuses:
                code = (
                    ErrorCode.HTTP_SERVER_ERROR
                    if status >= 500
                    else ErrorCode.HTTP_CLIENT_ERROR
                )
                error = WebhookError(
                    code,
                    self._error_message("Webhook endpoint returned a retryable HTTP error."),
                    http_status=status,
                    attempts=attempt,
                )
                if attempt < policy.max_attempts:
                    wait = self._backoff_delay(attempt)
                    self._emit(
                        logging.WARNING,
                        f"webhook_retry channel={channel_name} attempt={attempt} "
                        f"http_status={status} wait_seconds={wait:.3f} "
                        f"error_code={error.code.value}",
                    )
                    self._sleep(wait)
                    continue
                raise error
            if 400 <= status < 500:
                raise WebhookError(
                    ErrorCode.HTTP_CLIENT_ERROR,
                    self._error_message("Webhook endpoint rejected the request."),
                    http_status=status,
                    attempts=attempt,
                )
            raise WebhookError(
                ErrorCode.HTTP_UNEXPECTED_STATUS,
                self._error_message("Webhook endpoint returned an unexpected HTTP status."),
                http_status=status,
                attempts=attempt,
            )
        raise WebhookError(
            ErrorCode.HTTP_NETWORK,
            self._error_message("Webhook delivery failed."),
            attempts=attempt,
        )

    def _safe_release_claim(self, claim: DedupeClaim, failure_code: str) -> None:
        assert self.state_store is not None
        try:
            self.state_store.release_dedupe_claim(
                claim.channel,
                dedupe_key=claim.dedupe_key,
                content_hash_value=claim.content_hash,
                failure_code=failure_code,
            )
        except StorageError as error:
            self._emit(
                logging.ERROR,
                f"state_release_failed channel={claim.channel} error_code={error.code.value}",
            )

    def _safe_post_log(
        self,
        *,
        channel: str,
        status: str,
        content_hash_value: str,
        dedupe_key: str | None,
        attempts: int,
        duration_ms: float,
        http_status: int | None = None,
        error_code: str | None = None,
        retry_after: float | None = None,
    ) -> int | None:
        if self.post_log is None:
            return None
        try:
            return self.post_log.record(
                channel=channel,
                status=status,
                content_hash=content_hash_value,
                dedupe_key=dedupe_key,
                http_status=http_status,
                attempts=attempts,
                duration_ms=duration_ms,
                error_code=error_code,
                retry_after=retry_after,
            )
        except StorageError as error:
            self._emit(
                logging.ERROR,
                f"post_log_write_failed channel={channel} error_code={error.code.value}",
            )
            return None


__all__ = [
    "DeliveryOutcome",
    "DeliveryResult",
    "MAX_CONTENT_LENGTH",
    "MAX_EMBEDS_PER_MESSAGE",
    "WebhookClient",
]
