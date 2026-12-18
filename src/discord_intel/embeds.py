"""Generic Discord embed primitives with deterministic size limits."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import IntEnum
from typing import Any

from .errors import EmbedError, ErrorCode

MAX_TITLE_LENGTH = 256
MAX_DESCRIPTION_LENGTH = 4096
MAX_FIELDS = 25
MAX_FIELD_NAME_LENGTH = 256
MAX_FIELD_VALUE_LENGTH = 1024
MAX_FOOTER_LENGTH = 2048
MAX_EMBED_TOTAL_LENGTH = 6000
DEFAULT_TRUNCATION_SUFFIX = "…"


class EmbedColor(IntEnum):
    """Small domain-neutral palette for common information states."""

    INFO = 0x3498DB
    SUCCESS = 0x2ECC71
    WARNING = 0xF39C12
    ERROR = 0xE74C3C
    NEUTRAL = 0x95A5A6


def validate_color(color: int | EmbedColor | None) -> int | None:
    """Validate a 24-bit RGB integer color."""

    if color is None:
        return None
    if isinstance(color, bool) or not isinstance(color, int):
        raise EmbedError(ErrorCode.EMBED_INVALID_COLOR, "Embed color must be an integer or None.")
    if not 0 <= int(color) <= 0xFFFFFF:
        raise EmbedError(
            ErrorCode.EMBED_INVALID_COLOR,
            "Embed color must be between 0x000000 and 0xFFFFFF.",
        )
    return int(color)


def truncate_text(text: str, limit: int, *, suffix: str = DEFAULT_TRUNCATION_SUFFIX) -> str:
    """Truncate ``text`` to at most ``limit`` characters."""

    if not isinstance(text, str):
        raise EmbedError(ErrorCode.EMBED_INVALID, "Embed text values must be strings.")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise EmbedError(ErrorCode.EMBED_INVALID, "Truncation limit must be a positive integer.")
    if not isinstance(suffix, str):
        raise EmbedError(ErrorCode.EMBED_INVALID, "Truncation suffix must be a string.")
    if len(text) <= limit:
        return text
    if len(suffix) >= limit:
        return suffix[:limit]
    return text[: limit - len(suffix)] + suffix


def normalize_timestamp(value: datetime | str | None) -> str | None:
    """Normalize a timezone-aware datetime or ISO-8601 string to UTC ISO-8601."""

    if value is None:
        return None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise EmbedError(ErrorCode.EMBED_INVALID_TIMESTAMP, "Embed timestamp is empty.")
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            raise EmbedError(
                ErrorCode.EMBED_INVALID_TIMESTAMP,
                "Embed timestamp must be a valid ISO-8601 datetime.",
            ) from None
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise EmbedError(
            ErrorCode.EMBED_INVALID_TIMESTAMP,
            "Embed timestamp must be a datetime, ISO-8601 string, or None.",
        )
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise EmbedError(
            ErrorCode.EMBED_INVALID_TIMESTAMP,
            "Embed timestamp must include timezone information.",
        )
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _require_text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise EmbedError(ErrorCode.EMBED_INVALID, f"{label} must be a string.")
    if not value.strip():
        raise EmbedError(ErrorCode.EMBED_INVALID, f"{label} must not be empty.")
    return value


@dataclass(frozen=True)
class EmbedField:
    """A single embed field."""

    name: str
    value: str
    inline: bool = False


@dataclass(frozen=True)
class Embed:
    """A generic embed.

    ``to_dict(truncate=True)`` applies Discord's per-field limits and enforces
    the 6000-character total limit deterministically. ``truncate=False``
    validates the same limits and raises ``EmbedError`` instead of modifying
    content.
    """

    title: str | None = None
    description: str | None = None
    color: int | EmbedColor | None = None
    fields: tuple[EmbedField, ...] | list[EmbedField] = ()
    footer: str | None = None
    timestamp: datetime | str | None = None

    def __post_init__(self) -> None:
        raw_fields = self.fields
        if isinstance(raw_fields, (str, bytes)) or not isinstance(raw_fields, (list, tuple)):
            raise EmbedError(ErrorCode.EMBED_INVALID, "Embed fields must be a sequence.")
        converted = tuple(raw_fields)
        for field in converted:
            if not isinstance(field, EmbedField):
                raise EmbedError(ErrorCode.EMBED_INVALID, "Embed fields must be EmbedField objects.")
            if not isinstance(field.name, str) or not isinstance(field.value, str):
                raise EmbedError(ErrorCode.EMBED_INVALID, "Embed field names and values must be strings.")
            if not isinstance(field.inline, bool):
                raise EmbedError(ErrorCode.EMBED_INVALID, "Embed field inline flags must be booleans.")
            if not field.name.strip() or not field.value.strip():
                raise EmbedError(
                    ErrorCode.EMBED_INVALID,
                    "Embed field names and values must not be empty.",
                )
        object.__setattr__(self, "fields", converted)

    def to_dict(self, *, truncate: bool = True) -> dict[str, Any]:
        """Render the Discord embed object."""

        if not isinstance(truncate, bool):
            raise EmbedError(ErrorCode.EMBED_INVALID, "truncate must be a boolean.")
        title = _require_text(self.title, "Embed title") if self.title is not None else None
        description = (
            _require_text(self.description, "Embed description")
            if self.description is not None
            else None
        )
        footer = _require_text(self.footer, "Embed footer") if self.footer is not None else None
        fields = list(self.fields)
        color = validate_color(self.color)
        timestamp = normalize_timestamp(self.timestamp)

        if len(fields) > MAX_FIELDS:
            raise EmbedError(
                ErrorCode.EMBED_TOO_MANY_FIELDS,
                f"An embed can contain at most {MAX_FIELDS} fields.",
            )
        if title is None and description is None and not fields and footer is None:
            raise EmbedError(
                ErrorCode.EMBED_INVALID,
                "Embed must contain a title, description, field, or footer.",
            )
        if not truncate:
            self._validate_limits(title, description, fields, footer)
        else:
            title = truncate_text(title, MAX_TITLE_LENGTH) if title is not None else None
            description = (
                truncate_text(description, MAX_DESCRIPTION_LENGTH)
                if description is not None
                else None
            )
            footer = truncate_text(footer, MAX_FOOTER_LENGTH) if footer is not None else None
            fields = [
                EmbedField(
                    name=truncate_text(field.name, MAX_FIELD_NAME_LENGTH),
                    value=truncate_text(field.value, MAX_FIELD_VALUE_LENGTH),
                    inline=field.inline,
                )
                for field in fields
            ]
            title, description, fields = self._fit_total(
                title,
                description,
                fields,
                footer,
            )

        result: dict[str, Any] = {}
        if title is not None:
            result["title"] = title
        if description is not None:
            result["description"] = description
        if color is not None:
            result["color"] = color
        if fields:
            result["fields"] = [
                {"name": field.name, "value": field.value, "inline": field.inline}
                for field in fields
            ]
        if footer is not None:
            result["footer"] = {"text": footer}
        if timestamp is not None:
            result["timestamp"] = timestamp
        return result

    @staticmethod
    def _total_length(
        title: str | None,
        description: str | None,
        fields: list[EmbedField],
        footer: str | None,
    ) -> int:
        total = len(title or "") + len(description or "") + len(footer or "")
        total += sum(len(field.name) + len(field.value) for field in fields)
        return total

    @classmethod
    def _validate_limits(
        cls,
        title: str | None,
        description: str | None,
        fields: list[EmbedField],
        footer: str | None,
    ) -> None:
        if title is not None and len(title) > MAX_TITLE_LENGTH:
            raise EmbedError(ErrorCode.EMBED_TOO_LARGE, "Embed title exceeds its character limit.")
        if description is not None and len(description) > MAX_DESCRIPTION_LENGTH:
            raise EmbedError(
                ErrorCode.EMBED_TOO_LARGE,
                "Embed description exceeds its character limit.",
            )
        if footer is not None and len(footer) > MAX_FOOTER_LENGTH:
            raise EmbedError(ErrorCode.EMBED_TOO_LARGE, "Embed footer exceeds its character limit.")
        for field in fields:
            if len(field.name) > MAX_FIELD_NAME_LENGTH:
                raise EmbedError(
                    ErrorCode.EMBED_TOO_LARGE,
                    "Embed field name exceeds its character limit.",
                )
            if len(field.value) > MAX_FIELD_VALUE_LENGTH:
                raise EmbedError(
                    ErrorCode.EMBED_TOO_LARGE,
                    "Embed field value exceeds its character limit.",
                )
        if cls._total_length(title, description, fields, footer) > MAX_EMBED_TOTAL_LENGTH:
            raise EmbedError(
                ErrorCode.EMBED_TOO_LARGE,
                f"Embed exceeds the {MAX_EMBED_TOTAL_LENGTH}-character total limit.",
            )

    @classmethod
    def _fit_total(
        cls,
        title: str | None,
        description: str | None,
        fields: list[EmbedField],
        footer: str | None,
    ) -> tuple[str | None, str | None, list[EmbedField]]:
        """Trim the last fields, then description, then title, to fit 6000 chars."""

        total = cls._total_length(title, description, fields, footer)
        while total > MAX_EMBED_TOTAL_LENGTH and fields:
            excess = total - MAX_EMBED_TOTAL_LENGTH
            last = fields[-1]
            remaining_value = len(last.value) - excess
            if remaining_value >= 8:
                fields[-1] = replace(last, value=truncate_text(last.value, remaining_value))
            else:
                fields.pop()
            total = cls._total_length(title, description, fields, footer)

        if total > MAX_EMBED_TOTAL_LENGTH and description is not None:
            excess = total - MAX_EMBED_TOTAL_LENGTH
            description = truncate_text(description, max(1, len(description) - excess))
            total = cls._total_length(title, description, fields, footer)

        if total > MAX_EMBED_TOTAL_LENGTH and title is not None:
            excess = total - MAX_EMBED_TOTAL_LENGTH
            title = truncate_text(title, max(1, len(title) - excess))
            total = cls._total_length(title, description, fields, footer)

        if total > MAX_EMBED_TOTAL_LENGTH and footer is not None:
            excess = total - MAX_EMBED_TOTAL_LENGTH
            footer = truncate_text(footer, max(1, len(footer) - excess))
            total = cls._total_length(title, description, fields, footer)

        if total > MAX_EMBED_TOTAL_LENGTH:
            raise EmbedError(
                ErrorCode.EMBED_TOO_LARGE,
                f"Embed cannot fit within the {MAX_EMBED_TOTAL_LENGTH}-character total limit.",
            )
        return title, description, fields

    @classmethod
    def from_mapping(cls, mapping: Mapping[str, Any]) -> Embed:
        """Build an Embed from a mapping using the output shape of ``to_dict``.

        This is a convenience for callers that persist or load generic embed
        data. Unknown keys are ignored.
        """

        if not isinstance(mapping, Mapping):
            raise EmbedError(ErrorCode.EMBED_INVALID, "Embed mapping must be a mapping.")
        raw_fields = mapping.get("fields", [])
        if not isinstance(raw_fields, (list, tuple)):
            raise EmbedError(ErrorCode.EMBED_INVALID, "Embed fields must be a sequence.")
        fields: list[EmbedField] = []
        for raw in raw_fields:
            if not isinstance(raw, Mapping):
                raise EmbedError(ErrorCode.EMBED_INVALID, "Embed field must be a mapping.")
            fields.append(
                EmbedField(
                    name=raw.get("name", ""),
                    value=raw.get("value", ""),
                    inline=bool(raw.get("inline", False)),
                )
            )
        footer_raw = mapping.get("footer")
        footer: str | None = None
        if isinstance(footer_raw, Mapping):
            footer_value = footer_raw.get("text")
            footer = footer_value if isinstance(footer_value, str) else None
        elif isinstance(footer_raw, str):
            footer = footer_raw
        return cls(
            title=mapping.get("title"),
            description=mapping.get("description"),
            color=mapping.get("color"),
            fields=fields,
            footer=footer,
            timestamp=mapping.get("timestamp"),
        )


__all__ = [
    "DEFAULT_TRUNCATION_SUFFIX",
    "Embed",
    "EmbedColor",
    "EmbedField",
    "MAX_DESCRIPTION_LENGTH",
    "MAX_EMBED_TOTAL_LENGTH",
    "MAX_FIELDS",
    "MAX_FIELD_NAME_LENGTH",
    "MAX_FIELD_VALUE_LENGTH",
    "MAX_FOOTER_LENGTH",
    "MAX_TITLE_LENGTH",
    "normalize_timestamp",
    "truncate_text",
    "validate_color",
]
