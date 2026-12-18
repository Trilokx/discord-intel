"""Error types and stable error codes for discord_intel."""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    """Stable machine-readable error codes used in exceptions and logs."""

    CONFIG_INVALID = "config_invalid"
    CHANNEL_UNKNOWN = "channel_unknown"
    WEBHOOK_MISSING = "webhook_missing"
    WEBHOOK_INVALID = "webhook_invalid"

    PAYLOAD_INVALID = "payload_invalid"

    HTTP_TIMEOUT = "http_timeout"
    HTTP_NETWORK = "http_network"
    HTTP_CLIENT_ERROR = "http_client_error"
    HTTP_SERVER_ERROR = "http_server_error"
    HTTP_RATE_LIMITED = "http_rate_limited"
    HTTP_UNEXPECTED_STATUS = "http_unexpected_status"

    RATE_LIMITED = "rate_limited"
    DUPLICATE = "duplicate"
    STORAGE_ERROR = "storage_error"
    STATE_CLAIM_CONFLICT = "state_claim_conflict"

    EMBED_INVALID = "embed_invalid"
    EMBED_INVALID_COLOR = "embed_invalid_color"
    EMBED_INVALID_TIMESTAMP = "embed_invalid_timestamp"
    EMBED_TOO_MANY_FIELDS = "embed_too_many_fields"
    EMBED_TOO_LARGE = "embed_too_large"

    REPORT_DB_MISSING = "report_db_missing"
    REPORT_SCHEMA_INVALID = "report_schema_invalid"
    REPORT_QUERY_FAILED = "report_query_failed"
    REPORT_INVALID_RANGE = "report_invalid_range"

    INVENTORY_CONFIG_INVALID = "inventory_config_invalid"
    INVENTORY_TIMEOUT = "inventory_timeout"
    INVENTORY_NETWORK = "inventory_network"
    INVENTORY_UNAUTHORIZED = "inventory_unauthorized"
    INVENTORY_FORBIDDEN = "inventory_forbidden"
    INVENTORY_NOT_FOUND = "inventory_not_found"
    INVENTORY_RATE_LIMITED = "inventory_rate_limited"
    INVENTORY_HTTP_CLIENT_ERROR = "inventory_http_client_error"
    INVENTORY_HTTP_SERVER_ERROR = "inventory_http_server_error"
    INVENTORY_UNEXPECTED_STATUS = "inventory_unexpected_status"
    INVENTORY_BAD_RESPONSE = "inventory_bad_response"

    AUTH_CONFIG_INVALID = "auth_config_invalid"
    AUTH_DENIED = "auth_denied"
    AUTH_INVALID_REQUEST = "auth_invalid_request"
    AUTH_CONFIRMATION_INVALID = "auth_confirmation_invalid"
    AUTH_CONFIRMATION_EXPIRED = "auth_confirmation_expired"
    AUTH_CONFIRMATION_WRONG_INITIATOR = "auth_confirmation_wrong_initiator"
    AUTH_CONFIRMATION_MISMATCH = "auth_confirmation_mismatch"
    AUTH_CONFIRMATION_USED = "auth_confirmation_used"
    AUTH_STORE_ERROR = "auth_store_error"


class DiscordIntelError(Exception):
    """Base exception with a stable error code and safe, redactable message."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        retry_after: float | None = None,
        http_status: int | None = None,
        attempts: int | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.retry_after = retry_after
        self.http_status = http_status
        self.attempts = attempts
        super().__init__(message)

    def __str__(self) -> str:
        text = f"[{self.code.value}] {self.message}"
        if self.retry_after is not None:
            text += f" (retry_after={self.retry_after:.3f}s)"
        return text

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(code={self.code.value!r}, "
            f"http_status={self.http_status!r}, attempts={self.attempts!r})"
        )


class ConfigError(DiscordIntelError):
    """Invalid or incomplete configuration."""


class PayloadError(DiscordIntelError):
    """Invalid outgoing webhook payload."""


class WebhookError(DiscordIntelError):
    """Webhook delivery failed."""


class LocalRateLimitError(WebhookError):
    """The local persistent rate limiter refused a delivery attempt."""


class StorageError(DiscordIntelError):
    """A local SQLite store failed."""


class EmbedError(DiscordIntelError):
    """Invalid embed data or limits exceeded."""


class ReportError(DiscordIntelError):
    """Read-only post-log reporting failed."""


class InventoryError(DiscordIntelError):
    """Read-only Discord inventory failed."""


class AuthorizationError(DiscordIntelError):
    """Authorization or confirmation failed closed."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        reason: str | None = None,
    ) -> None:
        self.reason = reason
        super().__init__(code, message)


class AuthorizationDenied(AuthorizationError):
    """The actor is not authorized for the requested optional command."""

    def __init__(self, reason: str, *, message: str | None = None) -> None:
        super().__init__(
            ErrorCode.AUTH_DENIED,
            message or f"Authorization denied ({reason}).",
            reason=reason,
        )
