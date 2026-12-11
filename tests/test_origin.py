"""Unit tests for Origin normalization and the allow decision (issue #51)."""
from __future__ import annotations

import pytest

from custom_components.concierge_mcp import origin
from custom_components.concierge_mcp.const import CONF_ALLOWED_ORIGINS, DOMAIN
from tests.harness import MockConfigEntry


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://ha.example.com", "https://ha.example.com"),
        ("https://HA.Example.com:443/", "https://ha.example.com"),
        ("https://ha.example.com/some/path?q=1", "https://ha.example.com"),
        ("http://homeassistant.local:8123", "http://homeassistant.local:8123"),
        ("  http://localhost:6274  ", "http://localhost:6274"),
        ("http://[::1]:8123", "http://[::1]:8123"),
    ],
)
def test_normalize_origin(value: str, expected: str) -> None:
    assert origin.normalize_origin(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "null",
        "file://",
        "ftp://files.example.com",
        "chrome-extension://abcdef",
        "ha.example.com",
        "http://[invalid",  # yarl raises ValueError
        "https://ha.example.com:99999",  # port out of range: ValueError
    ],
)
def test_normalize_origin_rejects_non_http_origins(value: str) -> None:
    assert origin.normalize_origin(value) is None


def _entry(hass, allowed: list[str] | None = None) -> MockConfigEntry:
    options: dict = {"entities": []}
    if allowed is not None:
        options[CONF_ALLOWED_ORIGINS] = allowed
    entry = MockConfigEntry(domain=DOMAIN, data={"secret": "s"}, options=options)
    entry.add_to_hass(hass)
    return entry


async def test_missing_origin_is_allowed(hass) -> None:
    assert origin.is_allowed(hass, _entry(hass), None) is True


async def test_home_assistant_urls_are_allowed(hass) -> None:
    hass.config.internal_url = "http://homeassistant.local:8123"
    hass.config.external_url = "https://ha.example.com"
    entry = _entry(hass)

    assert origin.is_allowed(hass, entry, "http://homeassistant.local:8123")
    assert origin.is_allowed(hass, entry, "https://HA.example.com:443")
    assert not origin.is_allowed(hass, entry, "https://evil.example.com")


async def test_configured_origins_are_allowed(hass) -> None:
    entry = _entry(hass, ["http://localhost:6274", "not an origin"])

    assert origin.is_allowed(hass, entry, "http://localhost:6274")
    assert not origin.is_allowed(hass, entry, "http://localhost:6275")
    assert origin.allowed_origins(hass, entry) == {"http://localhost:6274"}


async def test_unparseable_and_null_origins_are_rejected(hass) -> None:
    entry = _entry(hass, ["http://localhost:6274"])

    assert not origin.is_allowed(hass, entry, "null")
    assert not origin.is_allowed(hass, entry, "")
