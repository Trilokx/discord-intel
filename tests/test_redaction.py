from __future__ import annotations

from discord_intel.redaction import (
    REDACTED,
    REDACTED_CHANNEL_ID,
    REDACTED_GUILD_ID,
    REDACTED_ID,
    REDACTED_TOKEN,
    REDACTED_WEBHOOK_URL,
    Redactor,
)
from tests.helpers import (
    discord_host,
    synthetic_id,
    synthetic_webhook_token,
    synthetic_webhook_url,
)


def test_redacts_known_literals_and_urls_with_longest_first() -> None:
    token = synthetic_webhook_token("literal")
    url = synthetic_webhook_url(
        host=discord_host(),
        webhook_id=synthetic_id(7),
        token=token,
    )
    redactor = Redactor(webhook_urls=[url], tokens=[token])
    assert redactor.redact(f"deliver to {url} failed") == "deliver to [REDACTED_WEBHOOK_URL] failed"
    assert redactor.redact(f"token={token}") == f"token={REDACTED_TOKEN}"
    assert token not in redactor.redact(f"{url} {token}")

    separate = Redactor(tokens=[token])
    assert separate.redact(f"token={token}") == f"token={REDACTED_TOKEN}"
    # A known token embedded in an unregistered webhook URL yields one URL placeholder.
    embedded = Redactor(tokens=[token]).redact(
        f"https://{discord_host()}/api/webhooks/{synthetic_id(8)}/{token}"
    )
    assert embedded == REDACTED_WEBHOOK_URL


def test_redacts_discord_and_generic_webhook_url_patterns() -> None:
    discord_url = synthetic_webhook_url(
        host=discord_host(),
        webhook_id=synthetic_id(11),
        token=synthetic_webhook_token("pattern"),
        versioned=True,
    )
    message_url = f"{discord_url}/messages/{synthetic_id(99)}"
    generic_url = synthetic_webhook_url(host="relay.invalid", webhook_id=synthetic_id(12))
    redactor = Redactor()
    text = f"first {discord_url} second {message_url} third {generic_url}."
    scrubbed = redactor.redact(text)
    assert "[REDACTED_WEBHOOK_URL]" in scrubbed
    assert "discord" not in scrubbed
    assert "relay.invalid" not in scrubbed
    assert "api/webhooks" not in scrubbed
    assert scrubbed.startswith("first [REDACTED_WEBHOOK_URL] second")


def test_redacts_discord_three_part_tokens_and_auth_headers() -> None:
    token = "A" * 24 + "." + "B" * 8 + "." + "C" * 24
    other = "Z" * 28
    redactor = Redactor()
    assert token not in redactor.redact(f"config token {token} end")
    assert REDACTED_TOKEN in redactor.redact(f"config token {token} end")
    assert redactor.redact(f"Authorization: Bot {token}") == (
        f"Authorization: Bot {REDACTED_TOKEN}"
    )
    assert redactor.redact(f"Authorization: Bearer {other}") == (
        f"Authorization: Bearer {REDACTED_TOKEN}"
    )
    # Short prose that merely starts with "Bot " must not be treated as a token.
    assert redactor.redact("Bot permissions are documented.") == (
        "Bot permissions are documented."
    )


def test_redacts_registered_ids_with_specific_placeholders() -> None:
    guild_id = synthetic_id(21)
    channel_id = synthetic_id(22)
    other_id = synthetic_id(23)
    redactor = Redactor(
        guild_ids=[guild_id],
        channel_ids=[channel_id],
        ids=[other_id],
        secrets=["example-secret-value"],
    )
    text = f"guild={guild_id} channel={channel_id} other={other_id} value=example-secret-value"
    assert redactor.redact(text) == (
        f"guild={REDACTED_GUILD_ID} channel={REDACTED_CHANNEL_ID} "
        f"other={REDACTED_ID} value={REDACTED}"
    )


def test_redact_value_recurses_and_extend_preserves_existing() -> None:
    token = synthetic_webhook_token("recursive")
    guild_id = synthetic_id(31)
    redactor = Redactor(tokens=[token]).extend(guild_ids=[guild_id])
    original = {
        "message": f"token {token} in guild {guild_id}",
        "items": [f"id {guild_id}", 5, None, ("raw", f"{token}")],
        "nested": {"url": f"https://{discord_host()}/api/webhooks/{synthetic_id(1)}/{token}"},
    }
    scrubbed = redactor.redact_value(original)
    assert token not in str(scrubbed)
    assert guild_id not in str(scrubbed)
    assert scrubbed["items"][1] == 5
    assert scrubbed["items"][2] is None
    assert isinstance(scrubbed["items"][3], tuple)
    assert scrubbed["nested"]["url"] == REDACTED_WEBHOOK_URL
    assert original["message"].startswith("token ")  # returns a new structure


def test_redactor_leaves_clean_text_and_ignores_short_literals() -> None:
    redactor = Redactor(tokens=["abc"], secrets=["123"])
    assert redactor.redact("normal log line channel=alerts attempts=2") == (
        "normal log line channel=alerts attempts=2"
    )
