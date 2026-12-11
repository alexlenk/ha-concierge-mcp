"""HTTP-layer tests for the Concierge MCP endpoint.

These are the tests that actually prove the design goal (see the design
document, section 10): the endpoint is reachable only with this
integration's own guest secret, never with a Home Assistant credential,
and two integrations set up in the same instance don't interfere.
"""
from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import patch

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.setup import async_setup_component

from custom_components.concierge_mcp.const import (
    API_URL,
    CONF_CF_ACCESS_AUD,
    CONF_CF_ACCESS_TEAM_DOMAIN,
    DOMAIN,
    HEADER_CF_ACCESS_JWT,
    MCP_PROTOCOL_VERSION,
    RATE_LIMIT_MAX_FAILURES,
)
from tests.harness import MockConfigEntry

# This module sets the domain up for real via hass.config_entries.async_setup,
# which requires the loader to be able to discover custom_components.
pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

ENTITIES = [{"entity_id": "lock.front_door", "read": True, "control": False}]


async def _setup_entry(
    hass,
    *,
    secret: str = "correct-secret",
    entities: list | None = None,
    cf_access: dict | None = None,
    allowed_origins: list[str] | None = None,
) -> MockConfigEntry:
    options = {"entities": entities if entities is not None else ENTITIES}
    if cf_access:
        options.update(cf_access)
    if allowed_origins is not None:
        options["allowed_origins"] = allowed_origins
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"secret": secret},
        options=options,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _rpc(method: str, params: dict | None = None, request_id: int = 1) -> dict:
    body = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        body["params"] = params
    return body


async def test_correct_secret_succeeds(hass, hass_client_no_auth) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL,
        json=_rpc("initialize", {"protocolVersion": "2025-06-18"}),
        headers={"Authorization": "Bearer correct-secret"},
    )

    assert resp.status == 200
    body = await resp.json()
    assert body["result"]["serverInfo"]["name"]


async def test_missing_authorization_header_rejected(hass, hass_client_no_auth) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(API_URL, json=_rpc("tools/list"))

    assert resp.status == 401


async def test_wrong_secret_rejected(hass, hass_client_no_auth) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL, json=_rpc("tools/list"), headers={"Authorization": "Bearer not-the-secret"}
    )

    assert resp.status == 401


async def test_valid_home_assistant_access_token_is_rejected(hass, hass_client) -> None:
    """The regression test: a real, currently-valid HA token must not work here.

    ``hass_client`` auto-attaches a genuine Long-Lived-Access-Token-style
    bearer token for an admin test user. If this ever passed, it would
    mean the endpoint silently fell back to ``hass.auth`` — exactly what
    this integration must never do.
    """
    await _setup_entry(hass)
    client = await hass_client()

    resp = await client.post(API_URL, json=_rpc("tools/list"))

    assert resp.status == 401


async def test_tools_list_reflects_current_allowlist(hass, hass_client_no_auth) -> None:
    await _setup_entry(hass, entities=[{"entity_id": "lock.front_door", "read": True, "control": False}])
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL, json=_rpc("tools/list"), headers={"Authorization": "Bearer correct-secret"}
    )

    body = await resp.json()
    tool_names = {t["name"] for t in body["result"]["tools"]}
    assert tool_names == {"get_state", "list_entities", "get_history"}


async def test_tools_list_uses_mcp_spec_field_names(hass, hass_client_no_auth) -> None:
    """Tool definitions must use the spec's camelCase ``inputSchema`` key.

    Regression guard for issue #42: under ``mcp`` 2.x a plain
    ``model_dump()`` emits snake_case ``input_schema``, which MCP clients
    don't recognize.
    """
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL, json=_rpc("tools/list"), headers={"Authorization": "Bearer correct-secret"}
    )

    body = await resp.json()
    for tool in body["result"]["tools"]:
        assert tool["inputSchema"]["type"] == "object"
        assert "input_schema" not in tool


def test_to_wire_serializes_by_alias() -> None:
    """``_to_wire`` must emit aliases, whatever the installed ``mcp`` major.

    Uses a stand-in pydantic model shaped like ``mcp`` 2.x types (snake_case
    field, camelCase alias), so this guard also fails under ``mcp`` 1.x if
    ``by_alias`` is ever dropped.
    """
    from pydantic import BaseModel, ConfigDict, Field

    from custom_components.concierge_mcp.http import _to_wire

    class _Model(BaseModel):
        model_config = ConfigDict(populate_by_name=True)
        input_schema: dict = Field(alias="inputSchema")
        description: str | None = None

    assert _to_wire(_Model(inputSchema={"type": "object"})) == {"inputSchema": {"type": "object"}}


async def test_tools_call_rejects_entity_outside_allowlist(hass, hass_client_no_auth) -> None:
    hass.states.async_set("lock.back_door", "locked", {})
    await _setup_entry(hass, entities=[])
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL,
        json=_rpc("tools/call", {"name": "get_state", "arguments": {"entity_id": "lock.back_door"}}),
        headers={"Authorization": "Bearer correct-secret"},
    )

    assert resp.status == 200
    body = await resp.json()
    assert body["result"]["isError"] is True


async def test_malformed_json_body_returns_parse_error(hass, hass_client_no_auth) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL,
        data="not json",
        headers={"Authorization": "Bearer correct-secret", "Content-Type": "application/json"},
    )

    assert resp.status == 400
    body = await resp.json()
    assert body["error"]["code"] == -32700


async def test_non_jsonrpc_body_returns_invalid_request(hass, hass_client_no_auth) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL, json={"hello": "world"}, headers={"Authorization": "Bearer correct-secret"}
    )

    assert resp.status == 400
    body = await resp.json()
    assert body["error"]["code"] == -32600


async def test_unknown_method_returns_method_not_found(hass, hass_client_no_auth) -> None:
    """A JSON-RPC-level error (unknown method) is HTTP 200: the message was
    delivered successfully and happens to carry an error. A 4xx here would
    make the official MCP client's raise_for_status() tear down the whole
    session instead of surfacing the error (see http.py's module docstring
    and _jsonrpc_error's docstring)."""
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL, json=_rpc("not/a/real/method"), headers={"Authorization": "Bearer correct-secret"}
    )

    assert resp.status == 200
    body = await resp.json()
    assert body["error"]["code"] == -32601


async def test_initialized_notification_returns_202_with_no_body(hass, hass_client_no_auth) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL,
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers={"Authorization": "Bearer correct-secret"},
    )

    assert resp.status == 202


async def test_unrecognized_notification_returns_202_with_no_body(hass, hass_client_no_auth) -> None:
    """Any notification (id-less method under notifications/), not just
    notifications/initialized, must get a bare 202 per the JSON-RPC spec —
    a notification MUST NOT receive a response body."""
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL,
        json={"jsonrpc": "2.0", "method": "notifications/cancelled"},
        headers={"Authorization": "Bearer correct-secret"},
    )

    assert resp.status == 202


async def test_initialize_echoes_supported_requested_protocol_version(
    hass, hass_client_no_auth
) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL,
        json=_rpc("initialize", {"protocolVersion": "2024-11-05"}),
        headers={"Authorization": "Bearer correct-secret"},
    )

    body = await resp.json()
    assert body["result"]["protocolVersion"] == "2024-11-05"


async def test_initialize_falls_back_to_own_version_for_unsupported_request(
    hass, hass_client_no_auth
) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL,
        json=_rpc("initialize", {"protocolVersion": "1999-01-01"}),
        headers={"Authorization": "Bearer correct-secret"},
    )

    body = await resp.json()
    assert body["result"]["protocolVersion"] == MCP_PROTOCOL_VERSION == "2025-11-25"


async def test_ping_returns_empty_result(hass, hass_client_no_auth) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL, json=_rpc("ping"), headers={"Authorization": "Bearer correct-secret"}
    )

    assert resp.status == 200
    body = await resp.json()
    assert body["result"] == {}


async def test_resources_and_prompts_list_return_empty(hass, hass_client_no_auth) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()
    headers = {"Authorization": "Bearer correct-secret"}

    resources = await client.post(API_URL, json=_rpc("resources/list"), headers=headers)
    templates = await client.post(API_URL, json=_rpc("resources/templates/list"), headers=headers)
    prompts = await client.post(API_URL, json=_rpc("prompts/list"), headers=headers)

    assert (await resources.json())["result"] == {"resources": []}
    assert (await templates.json())["result"] == {"resources": []}
    assert (await prompts.json())["result"] == {"prompts": []}


async def test_get_returns_405(hass, hass_client_no_auth) -> None:
    """No SSE stream is offered; the spec sanctions 405 here."""
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.get(API_URL)

    assert resp.status == 405


async def test_delete_returns_405(hass, hass_client_no_auth) -> None:
    """Stateless endpoint: no Mcp-Session-Id is ever issued, so there is
    nothing for a client to explicitly tear down."""
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.delete(API_URL)

    assert resp.status == 405


async def test_removed_entry_returns_503_instead_of_crashing(hass, hass_client_no_auth) -> None:
    """The view stays registered for the life of the HA process, even if
    the config entry is later removed entirely. It must not crash."""
    entry = await _setup_entry(hass)
    client = await hass_client_no_auth()

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    resp = await client.post(
        API_URL, json=_rpc("tools/list"), headers={"Authorization": "Bearer correct-secret"}
    )

    assert resp.status == 503


async def test_cross_integration_isolation_with_official_mcp_server(
    hass, hass_client_no_auth, hass_client
) -> None:
    """FR-8: this integration and the official mcp_server must not interact.

    Set up both in the same hass instance and confirm neither's config,
    secret, or entity exposure leaks into the other.
    """
    concierge_entry = await _setup_entry(hass, secret="guest-secret")

    # The official mcp_server integration depends on conversation, which
    # (as of HA 2026.7) expects the core "homeassistant" component's
    # exposed-entities data to already exist once hass reaches the
    # "started" state — the pytest-homeassistant-custom-component hass
    # fixture doesn't set that up on its own.
    assert await async_setup_component(hass, "homeassistant", {})

    mcp_server_entry = MockConfigEntry(
        domain="mcp_server",
        data={"llm_hass_api": ["assist"]},
    )
    mcp_server_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mcp_server_entry.entry_id)
    await hass.async_block_till_done()

    # Our own domain storage only ever references our own entry.
    assert list(hass.data[DOMAIN].keys()) == [concierge_entry.entry_id]

    # Our secret still only unlocks our own endpoint.
    client = await hass_client_no_auth()
    ours = await client.post(
        API_URL, json=_rpc("tools/list"), headers={"Authorization": "Bearer guest-secret"}
    )
    assert ours.status == 200

    # A genuine HA access token still doesn't work on our endpoint, even
    # with the official integration configured alongside it.
    authed_client = await hass_client()
    still_rejected = await authed_client.post(API_URL, json=_rpc("tools/list"))
    assert still_rejected.status == 401

    # The official integration's own endpoint is unaffected by our secret.
    official_with_our_secret = await client.post(
        "/api/mcp", json=_rpc("tools/list"), headers={"Authorization": "Bearer guest-secret"}
    )
    assert official_with_our_secret.status in (401, 403)


def _sign_cf_access_jwt(private_pem: bytes, *, aud: str) -> str:
    return jwt.encode(
        {
            "aud": aud,
            "iss": "https://myteam.cloudflareaccess.com",
            "sub": "operator@example.com",
            "exp": int(time.time()) + 300,
        },
        private_pem,
        algorithm="RS256",
        headers={"kid": "test-key"},
    )


def _rsa_keypair() -> tuple[bytes, bytes]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private_pem, public_pem


async def test_valid_cloudflare_access_jwt_succeeds_when_configured(
    hass, hass_client_no_auth
) -> None:
    private_pem, public_pem = _rsa_keypair()
    await _setup_entry(
        hass, cf_access={CONF_CF_ACCESS_TEAM_DOMAIN: "myteam", CONF_CF_ACCESS_AUD: "test-aud"}
    )
    token = _sign_cf_access_jwt(private_pem, aud="test-aud")
    client = await hass_client_no_auth()

    with patch(
        "jwt.PyJWKClient.get_signing_key_from_jwt",
        return_value=SimpleNamespace(key=public_pem),
    ):
        resp = await client.post(
            API_URL, json=_rpc("tools/list"), headers={HEADER_CF_ACCESS_JWT: token}
        )

    assert resp.status == 200


async def test_cloudflare_access_jwt_ignored_when_not_configured(
    hass, hass_client_no_auth
) -> None:
    """The critical regression test: this header must not grant access on
    an entry that never opted into the Cloudflare Access auth path."""
    private_pem, public_pem = _rsa_keypair()
    await _setup_entry(hass)  # no cf_access configured
    token = _sign_cf_access_jwt(private_pem, aud="test-aud")
    client = await hass_client_no_auth()

    with patch(
        "jwt.PyJWKClient.get_signing_key_from_jwt",
        return_value=SimpleNamespace(key=public_pem),
    ):
        resp = await client.post(
            API_URL, json=_rpc("tools/list"), headers={HEADER_CF_ACCESS_JWT: token}
        )

    assert resp.status == 401


AUTH = {"Authorization": "Bearer correct-secret"}


async def test_disabled_entry_returns_503(hass, hass_client_no_auth) -> None:
    """Disabling the integration in the UI must turn the endpoint off.

    The view can't be unregistered, so it has to check that the entry is
    actually loaded — a disabled entry used to keep answering 200.
    """
    entry = await _setup_entry(hass)
    await hass.config_entries.async_set_disabled_by(entry.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()
    client = await hass_client_no_auth()

    resp = await client.post(API_URL, json=_rpc("tools/list"), headers=AUTH)

    assert resp.status == 503


async def test_initialize_echoes_newest_supported_protocol_version(
    hass, hass_client_no_auth
) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL, json=_rpc("initialize", {"protocolVersion": "2025-11-25"}), headers=AUTH
    )

    assert (await resp.json())["result"]["protocolVersion"] == "2025-11-25"


async def test_initialize_reports_manifest_version(hass, hass_client_no_auth) -> None:
    import json
    from pathlib import Path

    manifest = json.loads(
        (Path(__file__).parent.parent / "custom_components/concierge_mcp/manifest.json").read_text()
    )
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(API_URL, json=_rpc("initialize", {}), headers=AUTH)

    assert (await resp.json())["result"]["serverInfo"]["version"] == manifest["version"]


@pytest.mark.parametrize("requested", [{"v": 1}, ["2025-06-18"], 20250618])
async def test_initialize_with_non_string_protocol_version_falls_back(
    hass, hass_client_no_auth, requested
) -> None:
    """An unhashable protocolVersion used to raise TypeError (HTTP 500)."""
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL, json=_rpc("initialize", {"protocolVersion": requested}), headers=AUTH
    )

    assert resp.status == 200
    assert (await resp.json())["result"]["protocolVersion"] == MCP_PROTOCOL_VERSION


async def test_server_discover_without_version_header_gets_method_not_found(
    hass, hass_client_no_auth
) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(API_URL, json=_rpc("server/discover", {}), headers=AUTH)

    assert resp.status == 200
    assert (await resp.json())["error"]["code"] == -32601


async def test_modern_discover_probe_gets_unsupported_protocol_version(
    hass, hass_client_no_auth
) -> None:
    """MCP 2026-07-28 clients probe ``server/discover`` with that version in
    MCP-Protocol-Version. The spec requires 400 for an unsupported version;
    the body is the -32022 error the official SDK server sends, whose
    ``supported`` list makes the official client fall back to ``initialize``
    (issue #51)."""
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL,
        json=_rpc("server/discover", {}, request_id=7),
        headers={**AUTH, "MCP-Protocol-Version": "2026-07-28"},
    )

    assert resp.status == 400
    body = await resp.json()
    assert body["id"] == 7
    assert body["error"]["code"] == -32022
    assert body["error"]["data"] == {
        "supported": ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"],
        "requested": "2026-07-28",
    }


@pytest.mark.parametrize("version", ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"])
async def test_supported_protocol_version_header_is_accepted(
    hass, hass_client_no_auth, version
) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL, json=_rpc("tools/list"), headers={**AUTH, "MCP-Protocol-Version": version}
    )

    assert resp.status == 200
    assert "result" in await resp.json()


async def test_initialize_is_exempt_from_protocol_version_header(
    hass, hass_client_no_auth
) -> None:
    """The header only means something after negotiation, so ``initialize``
    is answered whatever it says (as the official SDK server does)."""
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL,
        json=_rpc("initialize", {"protocolVersion": "2025-11-25"}),
        headers={**AUTH, "MCP-Protocol-Version": "2026-07-28"},
    )

    assert resp.status == 200
    assert (await resp.json())["result"]["protocolVersion"] == "2025-11-25"


async def test_notification_with_unsupported_protocol_version_gets_400(
    hass, hass_client_no_auth
) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL,
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers={**AUTH, "MCP-Protocol-Version": "1999-01-01"},
    )

    assert resp.status == 400
    body = await resp.json()
    assert body["id"] is None
    assert body["error"]["code"] == -32022


@pytest.mark.parametrize("params", [[1], "x", 5, True])
async def test_non_object_params_return_invalid_params(
    hass, hass_client_no_auth, params
) -> None:
    """Used to raise AttributeError and answer HTTP 500."""
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    for method in ("initialize", "tools/call"):
        resp = await client.post(
            API_URL,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            headers=AUTH,
        )
        assert resp.status == 200
        assert (await resp.json())["error"]["code"] == -32602


async def test_null_params_are_treated_as_empty(hass, hass_client_no_auth) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL, json={"jsonrpc": "2.0", "id": 1, "method": "ping", "params": None}, headers=AUTH
    )

    assert (await resp.json())["result"] == {}


@pytest.mark.parametrize("arguments", [[1], "entity_id=lock.front_door", 3])
async def test_non_object_tool_arguments_return_tool_error(
    hass, hass_client_no_auth, arguments
) -> None:
    """Used to raise AttributeError and answer HTTP 500. Reported as a tool
    execution error so the model can see it and retry correctly."""
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL,
        json=_rpc("tools/call", {"name": "get_state", "arguments": arguments}),
        headers=AUTH,
    )

    assert resp.status == 200
    result = (await resp.json())["result"]
    assert result["isError"] is True
    assert "invalid_arguments" in result["content"][0]["text"]


@pytest.mark.parametrize("name", [None, 5, ["get_state"]])
async def test_tools_call_without_string_name_returns_invalid_params(
    hass, hass_client_no_auth, name
) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()
    params = {"arguments": {}}
    if name is not None:
        params["name"] = name

    resp = await client.post(API_URL, json=_rpc("tools/call", params), headers=AUTH)

    assert resp.status == 200
    assert (await resp.json())["error"]["code"] == -32602


async def test_non_string_method_returns_invalid_request(hass, hass_client_no_auth) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL, json={"jsonrpc": "2.0", "id": 1, "method": 5}, headers=AUTH
    )

    assert resp.status == 200
    assert (await resp.json())["error"]["code"] == -32600


@pytest.mark.parametrize(
    "message",
    [
        # A notification outside the notifications/ namespace.
        {"jsonrpc": "2.0", "method": "ping"},
        # MCP forbids null request ids; treat it like no id.
        {"jsonrpc": "2.0", "id": None, "method": "tools/list"},
        # Responses the client sends back to the server.
        {"jsonrpc": "2.0", "id": 7, "result": {}},
        {"jsonrpc": "2.0", "id": 7, "error": {"code": -1, "message": "no"}},
    ],
)
async def test_notifications_and_client_responses_get_bare_202(
    hass, hass_client_no_auth, message
) -> None:
    """Streamable HTTP: a notification or response MUST get 202, no body."""
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(API_URL, json=message, headers=AUTH)

    assert resp.status == 202
    assert await resp.text() == ""


async def test_envelope_without_method_or_result_is_invalid_request(
    hass, hass_client_no_auth
) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(API_URL, json={"jsonrpc": "2.0", "id": 1}, headers=AUTH)

    assert resp.status == 400
    assert (await resp.json())["error"]["code"] == -32600


async def _fail_until_blocked(client) -> None:
    for _ in range(RATE_LIMIT_MAX_FAILURES):
        resp = await client.post(
            API_URL, json=_rpc("tools/list"), headers={"Authorization": "Bearer wrong"}
        )
        assert resp.status == 401


async def test_repeated_failures_block_client_with_429(hass, hass_client_no_auth) -> None:
    """Issue #5: after too many wrong secrets, the client IP gets 429 and a
    Retry-After header — even when it then sends the correct secret, so a
    blocked client can't keep guessing."""
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    await _fail_until_blocked(client)
    resp = await client.post(API_URL, json=_rpc("tools/list"), headers=AUTH)

    assert resp.status == 429
    assert int(resp.headers["Retry-After"]) >= 1
    assert (await resp.json())["error"] == "too_many_requests"


async def test_success_before_threshold_resets_failure_count(
    hass, hass_client_no_auth
) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()
    wrong = {"Authorization": "Bearer wrong"}

    for _ in range(RATE_LIMIT_MAX_FAILURES - 1):
        assert (await client.post(API_URL, json=_rpc("ping"), headers=wrong)).status == 401
    assert (await client.post(API_URL, json=_rpc("ping"), headers=AUTH)).status == 200
    for _ in range(RATE_LIMIT_MAX_FAILURES - 1):
        assert (await client.post(API_URL, json=_rpc("ping"), headers=wrong)).status == 401

    assert (await client.post(API_URL, json=_rpc("ping"), headers=AUTH)).status == 200


async def test_block_expires(hass, hass_client_no_auth) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()
    await _fail_until_blocked(client)

    with patch(
        "custom_components.concierge_mcp.rate_limit._monotonic",
        return_value=time.monotonic() + 3600,
    ):
        resp = await client.post(API_URL, json=_rpc("ping"), headers=AUTH)

    assert resp.status == 200


async def test_request_without_origin_is_allowed(hass, hass_client_no_auth) -> None:
    """Server-side clients send no Origin; nothing changes for them."""
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(API_URL, json=_rpc("ping"), headers=AUTH)

    assert resp.status == 200


async def test_unknown_origin_gets_403_before_authentication(
    hass, hass_client_no_auth, caplog
) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()
    evil = {"Origin": "https://evil.example.com"}

    resp = await client.post(API_URL, json=_rpc("ping"), headers={**AUTH, **evil})
    assert resp.status == 403
    assert (await resp.json())["error"] == "forbidden_origin"

    # Rejected before credentials are looked at: a wrong secret from a
    # forbidden origin is not a failed login and can't trip the 429 block.
    for _ in range(RATE_LIMIT_MAX_FAILURES + 1):
        resp = await client.post(
            API_URL, json=_rpc("ping"), headers={"Authorization": "Bearer nope", **evil}
        )
        assert resp.status == 403
    assert (await client.post(API_URL, json=_rpc("ping"), headers=AUTH)).status == 200

    # Logged once, naming the origin, not once per request.
    rejected = [r for r in caplog.records if "evil.example.com" in r.getMessage()]
    assert len(rejected) == 1


async def test_null_origin_gets_403(hass, hass_client_no_auth) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(API_URL, json=_rpc("ping"), headers={**AUTH, "Origin": "null"})

    assert resp.status == 403


async def test_home_assistant_external_url_origin_is_allowed(hass, hass_client_no_auth) -> None:
    hass.config.external_url = "https://ha.example.com"
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL, json=_rpc("ping"), headers={**AUTH, "Origin": "https://ha.example.com"}
    )

    assert resp.status == 200


async def test_configured_origin_is_allowed(hass, hass_client_no_auth) -> None:
    await _setup_entry(hass, allowed_origins=["http://localhost:6274"])
    client = await hass_client_no_auth()

    resp = await client.post(
        API_URL, json=_rpc("ping"), headers={**AUTH, "Origin": "http://localhost:6274"}
    )

    assert resp.status == 200


async def test_rejected_origin_logging_is_bounded(hass, hass_client_no_auth, caplog) -> None:
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    with patch("custom_components.concierge_mcp.http._MAX_LOGGED_ORIGINS", 1):
        for host in ("one", "two"):
            resp = await client.post(
                API_URL, json=_rpc("ping"), headers={**AUTH, "Origin": f"https://{host}.example"}
            )
            assert resp.status == 403

    messages = [r.getMessage() for r in caplog.records]
    assert any("one.example" in m for m in messages)
    assert not any("two.example" in m for m in messages)
