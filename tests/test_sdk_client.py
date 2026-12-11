"""The official MCP Python SDK client connects to this endpoint end to end.

mcp 2.x clients connect in "auto" mode: they probe ``server/discover`` with
MCP-Protocol-Version 2026-07-28, and this server answers that with HTTP 400
and a -32022 error (issue #51). This test runs the real client over HTTP
against the real view, so a change to the status codes or error bodies that
would break client setup (as 4xx answers once did, #22) fails here.

mcp 1.x clients never send that probe, so the test only runs where the
installed SDK has the 2.x ``Client``.
"""
from __future__ import annotations

import json

import pytest

from custom_components.concierge_mcp.const import API_URL, DOMAIN, MCP_PROTOCOL_VERSION
from tests.harness import MockConfigEntry

mcp = pytest.importorskip("mcp")
if not hasattr(mcp, "Client"):
    pytest.skip("needs the mcp 2.x Client (auto-mode negotiation)", allow_module_level=True)

# Imported after the skip: httpx2 only exists alongside mcp 2.x (HA 2026.11+).
import httpx2
from mcp.client.streamable_http import streamable_http_client

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


async def test_official_client_falls_back_to_initialize_and_calls_a_tool(
    hass, hass_client_no_auth
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"secret": "sdk-secret"},
        options={"entities": [{"entity_id": "lock.front_door", "read": True, "control": False}]},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set("lock.front_door", "locked", {})

    test_client = await hass_client_no_auth()
    url = str(test_client.make_url(API_URL))
    exchanges: list[tuple[str | None, int]] = []

    async def record(response: httpx2.Response) -> None:
        await response.aread()
        method = json.loads(response.request.content or b"{}").get("method")
        exchanges.append((method, response.status_code))

    http_client = httpx2.AsyncClient(
        headers={"Authorization": "Bearer sdk-secret"}, event_hooks={"response": [record]}
    )
    async with (
        http_client,
        mcp.Client(
            streamable_http_client(url, http_client=http_client, terminate_on_close=False)
        ) as client,
    ):
        result = await client.call_tool("get_state", {"entity_id": "lock.front_door"})
        protocol_version = client.session.protocol_version

    assert json.loads(result.content[0].text)["state"] == "locked"
    assert protocol_version == MCP_PROTOCOL_VERSION
    assert exchanges[:2] == [("server/discover", 400), ("initialize", 200)]
