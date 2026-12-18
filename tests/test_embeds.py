from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from discord_intel.embeds import (
    MAX_DESCRIPTION_LENGTH,
    MAX_EMBED_TOTAL_LENGTH,
    MAX_FIELD_NAME_LENGTH,
    MAX_FIELD_VALUE_LENGTH,
    MAX_FIELDS,
    MAX_FOOTER_LENGTH,
    MAX_TITLE_LENGTH,
    Embed,
    EmbedColor,
    EmbedField,
    normalize_timestamp,
    truncate_text,
    validate_color,
)
from discord_intel.errors import EmbedError, ErrorCode


def test_basic_embed_rendering_and_timestamp_normalization() -> None:
    aware = datetime(2026, 12, 17, 14, 30, tzinfo=timezone(timedelta(hours=2)))
    embed = Embed(
        title="Release notice",
        description="A generic update.",
        color=EmbedColor.SUCCESS,
        fields=[
            EmbedField(name="Status", value="Ready", inline=True),
            EmbedField(name="Owner", value="Operations"),
        ],
        footer="Example footer",
        timestamp=aware,
    )
    rendered = embed.to_dict()
    assert rendered == {
        "title": "Release notice",
        "description": "A generic update.",
        "color": int(EmbedColor.SUCCESS),
        "fields": [
            {"name": "Status", "value": "Ready", "inline": True},
            {"name": "Owner", "value": "Operations", "inline": False},
        ],
        "footer": {"text": "Example footer"},
        "timestamp": "2026-12-17T12:30:00Z",
    }
    assert normalize_timestamp("2026-12-17T12:30:00+00:00") == "2026-12-17T12:30:00Z"
    assert normalize_timestamp("2026-12-17T12:30:00Z") == "2026-12-17T12:30:00Z"


def test_empty_embed_is_rejected() -> None:
    for embed in (
        Embed(),
        Embed(color=EmbedColor.INFO),
        Embed(timestamp=datetime.now(UTC)),
    ):
        with pytest.raises(EmbedError) as excinfo:
            embed.to_dict()
        assert excinfo.value.code is ErrorCode.EMBED_INVALID


def test_color_validation() -> None:
    assert validate_color(None) is None
    assert validate_color(0) == 0
    assert validate_color(0xFFFFFF) == 0xFFFFFF
    assert validate_color(EmbedColor.INFO) == int(EmbedColor.INFO)
    for bad in (-1, 0x1000000, True, "red", 1.5):
        with pytest.raises(EmbedError) as excinfo:
            validate_color(bad)  # type: ignore[arg-type]
        assert excinfo.value.code is ErrorCode.EMBED_INVALID_COLOR
    with pytest.raises(EmbedError):
        Embed(title="Title", color=-5).to_dict()


def test_invalid_timestamps_and_text_types() -> None:
    for timestamp in (
        datetime(2026, 1, 1, 12, 0),
        "2026-01-01T12:00:00",
        "not-a-date",
        "",
        123,
    ):
        with pytest.raises(EmbedError) as excinfo:
            normalize_timestamp(timestamp)  # type: ignore[arg-type]
        assert excinfo.value.code is ErrorCode.EMBED_INVALID_TIMESTAMP
    with pytest.raises(EmbedError) as excinfo:
        Embed(title="   ").to_dict()
    assert excinfo.value.code is ErrorCode.EMBED_INVALID
    with pytest.raises(EmbedError):
        Embed(title=123).to_dict()  # type: ignore[arg-type]
    with pytest.raises(EmbedError):
        Embed(description="").to_dict()
    with pytest.raises(EmbedError):
        Embed(footer="").to_dict()
    with pytest.raises(EmbedError):
        Embed(title="ok", fields=[EmbedField(name="", value="v")])
    with pytest.raises(EmbedError):
        Embed(title="ok", fields=[EmbedField(name="n", value="   ")])
    with pytest.raises(EmbedError):
        Embed(title="ok", fields="not-a-list")  # type: ignore[arg-type]
    with pytest.raises(EmbedError):
        Embed(title="ok", fields=[{"name": "n", "value": "v"}])  # type: ignore[list-item]


def test_truncate_text_limits_and_suffix() -> None:
    assert truncate_text("short", 10) == "short"
    assert len(truncate_text("x" * 100, 10)) == 10
    assert truncate_text("x" * 100, 10).endswith("…")
    assert truncate_text("abcdef", 3, suffix="..") == "a.."
    assert truncate_text("abcdef", 2, suffix="....") == ".."
    assert truncate_text("abcdef", 6) == "abcdef"
    with pytest.raises(EmbedError):
        truncate_text("abc", 0)
    with pytest.raises(EmbedError):
        truncate_text("abc", 5, suffix=3)  # type: ignore[arg-type]


def test_truncates_individual_fields_to_limits() -> None:
    fields_only = Embed(
        fields=[EmbedField(name="N" * 500, value="V" * 3000)],
    ).to_dict()
    assert len(fields_only["fields"][0]["name"]) == MAX_FIELD_NAME_LENGTH
    assert len(fields_only["fields"][0]["value"]) == MAX_FIELD_VALUE_LENGTH

    text_only = Embed(
        title="T" * 500,
        description="D" * 6000,
        footer="F" * 5000,
    ).to_dict()
    assert len(text_only["title"]) == MAX_TITLE_LENGTH
    assert len(text_only["description"]) <= MAX_DESCRIPTION_LENGTH
    assert len(text_only["footer"]["text"]) == MAX_FOOTER_LENGTH
    total_text = (
        len(text_only["title"])
        + len(text_only["description"])
        + len(text_only["footer"]["text"])
    )
    assert total_text <= MAX_EMBED_TOTAL_LENGTH


def test_strict_mode_raises_instead_of_truncating() -> None:
    cases = [
        Embed(title="T" * (MAX_TITLE_LENGTH + 1)),
        Embed(description="D" * (MAX_DESCRIPTION_LENGTH + 1)),
        Embed(title="ok", footer="F" * (MAX_FOOTER_LENGTH + 1)),
        Embed(title="ok", fields=[EmbedField(name="N" * (MAX_FIELD_NAME_LENGTH + 1), value="v")]),
        Embed(title="ok", fields=[EmbedField(name="n", value="V" * (MAX_FIELD_VALUE_LENGTH + 1))]),
        Embed(description="D" * 4000, footer="F" * 2001),
    ]
    for embed in cases:
        with pytest.raises(EmbedError) as excinfo:
            embed.to_dict(truncate=False)
        assert excinfo.value.code is ErrorCode.EMBED_TOO_LARGE


def test_too_many_fields_raises_in_both_modes() -> None:
    fields = [EmbedField(name=f"f{i}", value="v") for i in range(MAX_FIELDS + 1)]
    embed = Embed(title="Too many", fields=fields)
    for truncate in (True, False):
        with pytest.raises(EmbedError) as excinfo:
            embed.to_dict(truncate=truncate)
        assert excinfo.value.code is ErrorCode.EMBED_TOO_MANY_FIELDS
    exact = Embed(title="Exact", fields=fields[:MAX_FIELDS]).to_dict()
    assert len(exact["fields"]) == MAX_FIELDS


def test_total_limit_trims_last_fields_then_other_text() -> None:
    big_fields = [EmbedField(name=f"F{i}", value="V" * 1024) for i in range(6)]
    embed = Embed(description="D" * 1000, footer="F" * 200, fields=big_fields)
    rendered = embed.to_dict()
    assert rendered["description"] == "D" * 1000
    assert rendered["footer"]["text"] == "F" * 200
    total = (
        len(rendered["description"])
        + len(rendered["footer"]["text"])
        + sum(len(f["name"]) + len(f["value"]) for f in rendered["fields"])
    )
    assert total <= MAX_EMBED_TOTAL_LENGTH
    # The last field is trimmed or dropped; the first field stays intact.
    assert rendered["fields"][0]["value"] == "V" * 1024
    assert len(rendered["fields"]) <= 6
    assert len(rendered["fields"][-1]["value"]) < 1024 or len(rendered["fields"]) < 6

    # Huge description with no fields gets trimmed directly.
    huge = Embed(description="D" * 10000, footer="F" * 2000).to_dict()
    assert len(huge["description"]) <= MAX_DESCRIPTION_LENGTH
    assert len(huge["description"]) + len(huge["footer"]["text"]) <= MAX_EMBED_TOTAL_LENGTH


def test_from_mapping_roundtrip() -> None:
    original = Embed(
        title="Title",
        description="Description",
        color=EmbedColor.WARNING,
        fields=[EmbedField(name="Name", value="Value", inline=True)],
        footer="Footer",
        timestamp="2026-01-01T00:00:00Z",
    ).to_dict()
    rebuilt = Embed.from_mapping({**original, "ignored": "x"})
    assert rebuilt.to_dict() == original
    with pytest.raises(EmbedError):
        Embed.from_mapping({"fields": "bad"})  # type: ignore[arg-type]
    with pytest.raises(EmbedError):
        Embed.from_mapping({"fields": ["bad"]})
