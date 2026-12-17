"""discord-intel: generic, self-hostable Discord toolkit."""

from ._version import __version__
from .authorization import (
    Actor,
    AuditRecord,
    AuthorizationDecision,
    AuthorizationPolicy,
    Authorizer,
    AuthReason,
    ConfirmationChallenge,
    ConfirmationReceipt,
    ConfirmationService,
    PendingConfirmation,
    SQLiteAuthorizationStore,
)
from .config import (
    ChannelRegistry,
    ChannelStatus,
    DeliverySettings,
    RateLimitPolicy,
    RetryPolicy,
    WebhookRoute,
)
from .embeds import Embed, EmbedColor, EmbedField
from .errors import (
    AuthorizationDenied,
    AuthorizationError,
    ConfigError,
    DiscordIntelError,
    EmbedError,
    ErrorCode,
    InventoryError,
    LocalRateLimitError,
    PayloadError,
    ReportError,
    StorageError,
    WebhookError,
)
from .inventory import InventoryClient, InventorySettings
from .postlog import PostLog
from .redaction import Redactor
from .reporting import PostLogReport, format_report_json, format_report_text, generate_report
from .state import DedupeClaim, RateLimitDecision, SQLiteStateStore, content_hash
from .webhooks import DeliveryOutcome, DeliveryResult, WebhookClient

__all__ = [
    "Actor",
    "AuditRecord",
    "AuthReason",
    "AuthorizationDecision",
    "AuthorizationDenied",
    "AuthorizationError",
    "AuthorizationPolicy",
    "Authorizer",
    "ChannelRegistry",
    "ChannelStatus",
    "ConfigError",
    "ConfirmationChallenge",
    "ConfirmationReceipt",
    "ConfirmationService",
    "DedupeClaim",
    "DeliveryOutcome",
    "DeliveryResult",
    "DeliverySettings",
    "DiscordIntelError",
    "Embed",
    "EmbedColor",
    "EmbedError",
    "EmbedField",
    "ErrorCode",
    "InventoryClient",
    "InventoryError",
    "InventorySettings",
    "LocalRateLimitError",
    "PayloadError",
    "PendingConfirmation",
    "PostLog",
    "PostLogReport",
    "RateLimitDecision",
    "RateLimitPolicy",
    "Redactor",
    "ReportError",
    "RetryPolicy",
    "SQLiteAuthorizationStore",
    "SQLiteStateStore",
    "StorageError",
    "WebhookClient",
    "WebhookError",
    "WebhookRoute",
    "__version__",
    "content_hash",
    "format_report_json",
    "format_report_text",
    "generate_report",
]
