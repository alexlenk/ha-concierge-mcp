"""Release metadata must agree across manifest.json, hacs.json and code."""
from __future__ import annotations

import json
from pathlib import Path

from custom_components.concierge_mcp.const import MCP_SERVER_VERSION

ROOT = Path(__file__).parent.parent
MANIFEST = json.loads((ROOT / "custom_components/concierge_mcp/manifest.json").read_text())
HACS = json.loads((ROOT / "hacs.json").read_text())


def test_server_version_matches_manifest() -> None:
    """serverInfo.version (sent to MCP clients) must follow manifest bumps."""
    assert MCP_SERVER_VERSION == MANIFEST["version"]


def test_mcp_requirement_is_a_floor_only() -> None:
    """The mcp package belongs to HA core's own mcp_server. Any upper bound
    or exact pin can make HA reinstall a different version and break it
    (issue #42)."""
    (requirement,) = [r for r in MANIFEST["requirements"] if r.startswith("mcp")]
    assert requirement.startswith("mcp>=")
    assert "," not in requirement and "<" not in requirement and "==" not in requirement


def _version_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in value.split("."))


def test_mcp_floor_does_not_exceed_core_pin_of_minimum_ha() -> None:
    """The oldest supported HA must already satisfy the mcp floor.

    HA 2025.10.0's core mcp_server pins mcp==1.14.1. If the floor were above
    the pin of the minimum supported HA version, installing this integration
    there would upgrade mcp under core's mcp_server — the failure mode of
    issue #42 in the other direction. Update this table when raising
    hacs.json's minimum.
    """
    core_mcp_pin = {"2025.10.0": "1.14.1"}
    floor = MANIFEST["requirements"][0].removeprefix("mcp>=")
    pinned = core_mcp_pin[HACS["homeassistant"]]
    assert _version_tuple(floor) <= _version_tuple(pinned)
