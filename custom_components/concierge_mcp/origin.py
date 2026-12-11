"""Origin header validation for the MCP endpoint (issue #51).

The MCP Streamable HTTP transport requires servers to validate ``Origin``
and answer 403 when it is present and invalid, against DNS rebinding. The
guest secret already stops a rebinding page from authenticating, so this is
defence in depth and spec conformance rather than the primary control.

- No ``Origin`` header: allowed. Server-side clients (a chatbot backend,
  most MCP client libraries) don't send one.
- ``Origin`` present: allowed only if it equals the origin of Home
  Assistant's own internal or external URL, or an entry of the
  ``allowed_origins`` option. Anything else, including ``null`` and
  non-http(s) origins, is rejected.

Origins are compared in normalized form (lower-case host, default port
dropped, path ignored), so ``https://HA.example.com:443/`` and
``https://ha.example.com`` are the same origin.
"""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from yarl import URL

from .const import CONF_ALLOWED_ORIGINS


def normalize_origin(value: str) -> str | None:
    """Return the normalized ``scheme://host[:port]`` of an http(s) origin.

    ``None`` if ``value`` is not an absolute http(s) URL with a host.
    """
    try:
        url = URL(value.strip())
    except ValueError:
        return None
    if url.scheme not in ("http", "https") or not url.host:
        return None
    return str(url.origin())


def allowed_origins(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    """Every origin allowed to call the endpoint, normalized."""
    candidates = [hass.config.internal_url, hass.config.external_url]
    candidates.extend(entry.options.get(CONF_ALLOWED_ORIGINS, []))
    return {
        normalized
        for value in candidates
        if isinstance(value, str) and (normalized := normalize_origin(value)) is not None
    }


def is_allowed(hass: HomeAssistant, entry: ConfigEntry, origin: str | None) -> bool:
    """Whether a request carrying this ``Origin`` header may proceed."""
    if origin is None:
        return True
    normalized = normalize_origin(origin)
    return normalized is not None and normalized in allowed_origins(hass, entry)
