"""HTTP transport for the Concierge MCP integration.

This view intentionally sets ``requires_auth = False``. That is not an
oversight: Home Assistant's default ``requires_auth = True`` path
validates the request against ``hass.auth`` (a Long-Lived Access Token,
session cookie, or similar), and any of those would grant this endpoint
the same blast radius as the rest of the Home Assistant API — exactly
what this integration exists to avoid (see the design document, section
3.2). There is no admin bypass and no loopback exemption.

Two independent auth paths are accepted — either is sufficient:
``auth.verify_secret`` (the guest secret, for the headless guest chatbot
backend) or ``cloudflare_access.verify_jwt`` (a Cloudflare Access JWT, for
a human operator testing interactively; inert unless explicitly
configured). Neither path can weaken the other; both are checked
independently against this integration's own state, never against
``hass.auth``.

On status codes: a JSON-RPC-level error (unknown method, bad params) is
returned with HTTP **200**, not 4xx. The two layers are distinct — the
JSON-RPC message was delivered successfully, and it happens to carry an
error. This matters in practice because the official MCP client calls
``raise_for_status()`` on each POST, so a 4xx for a well-formed request
raises a transport exception that tears down the entire session; the user
sees "couldn't connect to the server" and never sees the actual error.
Home Assistant's own ``mcp_server`` behaves the same way. Only genuinely
malformed input (unparseable body, not a JSON-RPC envelope) gets a 4xx.

Repeated failed authentication from one client IP is answered with 429 for
a growing period (``rate_limit.py``, issue #5).

Two transport-level checks the MCP Streamable HTTP spec requires (issue
#51): a present but unknown ``Origin`` gets 403 (``origin.py``), and an
``MCP-Protocol-Version`` header naming a revision this server doesn't speak
gets 400 with a JSON-RPC -32022 error listing the supported ones, as the
official MCP SDK server answers. ``initialize`` is exempt from the header
check, and a missing header is accepted (the spec then assumes 2025-03-26).
"""
from __future__ import annotations

import logging
from typing import Any

from aiohttp import web
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import KEY_HASS, HomeAssistantView

from . import auth, cloudflare_access, mcp_protocol, origin
from .const import (
    API_URL,
    DOMAIN,
    HEADER_AUTHORIZATION,
    HEADER_CF_ACCESS_JWT,
    HEADER_MCP_PROTOCOL_VERSION,
    HEADER_ORIGIN,
    MCP_PROTOCOL_VERSION,
    MCP_SERVER_NAME,
    MCP_SERVER_VERSION,
    MCP_SUPPORTED_PROTOCOL_VERSIONS,
)
from .rate_limit import AuthRateLimiter

_LOGGER = logging.getLogger(__name__)

_JSONRPC_PARSE_ERROR = -32700
_JSONRPC_INVALID_REQUEST = -32600
_JSONRPC_METHOD_NOT_FOUND = -32601
_JSONRPC_INVALID_PARAMS = -32602
# MCP 2026-07-28's "unsupported protocol version" code. The official SDK
# server (mcp 2.x) answers an unknown MCP-Protocol-Version header with it, at
# HTTP 400, and its client then falls back to `initialize`.
_JSONRPC_UNSUPPORTED_PROTOCOL_VERSION = -32022

# Rejected origins are logged once each, up to this many, so a misconfigured
# browser client is easy to diagnose without letting a caller flood the log.
_MAX_LOGGED_ORIGINS = 100


def _get_config_entry(hass: HomeAssistant) -> ConfigEntry | None:
    """Return this integration's config entry, only while it is loaded.

    ``async_loaded_entries`` (as upstream ``mcp_server`` uses) excludes
    disabled, ignored, failed and unloaded entries. ``async_entries`` does
    not: with it, disabling the integration in the UI left this endpoint —
    which stays registered for the life of the process — fully working.
    """
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0] if entries else None


class ConciergeMCPView(HomeAssistantView):
    """Streamable-HTTP (stateless, single request/response) MCP endpoint."""

    url = API_URL
    name = "api:concierge_mcp"
    requires_auth = False

    def __init__(self) -> None:
        # One limiter for the life of the process (the view is registered
        # once, in async_setup), so an entry reload doesn't reset it.
        self.rate_limiter = AuthRateLimiter()
        self._logged_origins: set[str] = set()

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app[KEY_HASS]
        entry = _get_config_entry(hass)

        if entry is None:
            return web.json_response({"error": "not_configured"}, status=503)

        request_origin = request.headers.get(HEADER_ORIGIN)
        if not origin.is_allowed(hass, entry, request_origin):
            self._log_rejected_origin(request_origin)
            return web.json_response(
                {
                    "error": "forbidden_origin",
                    "message": "This Origin is not allowed to call this endpoint",
                },
                status=403,
            )

        client = request.remote or "unknown"
        retry_after = self.rate_limiter.retry_after(client)
        if retry_after is not None:
            # No credential is evaluated while blocked, so a blocked client
            # can't keep guessing.
            return web.json_response(
                {"error": "too_many_requests", "retry_after": retry_after},
                status=429,
                headers={"Retry-After": str(retry_after)},
            )

        authenticated = auth.verify_secret(
            entry, request.headers.get(HEADER_AUTHORIZATION)
        ) or await cloudflare_access.verify_jwt(
            hass, entry, request.headers.get(HEADER_CF_ACCESS_JWT)
        )
        if not authenticated:
            self.rate_limiter.record_failure(client)
            return web.json_response({"error": "unauthorized"}, status=401)
        self.rate_limiter.record_success(client)

        try:
            body = await request.json()
        except ValueError:
            return _jsonrpc_error(None, _JSONRPC_PARSE_ERROR, "Parse error", status=400)

        if not isinstance(body, dict) or body.get("jsonrpc") != "2.0":
            return _jsonrpc_error(
                body.get("id") if isinstance(body, dict) else None,
                _JSONRPC_INVALID_REQUEST,
                "Invalid Request",
                status=400,
            )

        request_id = body.get("id")
        method = body.get("method")

        header_version = request.headers.get(HEADER_MCP_PROTOCOL_VERSION)
        if (
            header_version is not None
            and method != "initialize"
            and header_version not in MCP_SUPPORTED_PROTOCOL_VERSIONS
        ):
            return _unsupported_protocol_version(request_id, header_version)

        # Only a JSON-RPC *request* (a method and an id) gets a response body.
        # A notification (a method, no id) and a response the client sends
        # back (result or error, no method) MUST get a bare 202, whatever the
        # method — upstream mcp_server does the same. MCP forbids a null id on
        # requests, so a null id counts as no id.
        if "method" not in body:
            if "result" in body or "error" in body:
                return web.Response(status=202)
            return _jsonrpc_error(request_id, _JSONRPC_INVALID_REQUEST, "Invalid Request", status=400)
        if request_id is None:
            return web.Response(status=202)

        if not isinstance(method, str):
            return _jsonrpc_error(request_id, _JSONRPC_INVALID_REQUEST, "Invalid Request")

        params = body.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _jsonrpc_error(
                request_id, _JSONRPC_INVALID_PARAMS, "Invalid params: params must be an object"
            )

        if method == "initialize":
            requested = params.get("protocolVersion")
            negotiated = (
                requested
                if isinstance(requested, str) and requested in MCP_SUPPORTED_PROTOCOL_VERSIONS
                else MCP_PROTOCOL_VERSION
            )
            return _jsonrpc_result(
                request_id,
                {
                    "protocolVersion": negotiated,
                    # Only advertise what's actually implemented. Declaring
                    # e.g. "resources" here would invite resources/list calls
                    # this server can't answer.
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": MCP_SERVER_NAME, "version": MCP_SERVER_VERSION},
                },
            )

        # Required by the spec for any receiver: respond promptly with an
        # empty result. A client that pings to check liveness otherwise
        # treats this endpoint as stale and drops the connection.
        if method == "ping":
            return _jsonrpc_result(request_id, {})

        if method == "tools/list":
            tools = mcp_protocol.list_tools()
            return _jsonrpc_result(
                request_id, {"tools": [_to_wire(t) for t in tools]}
            )

        if method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str):
                return _jsonrpc_error(
                    request_id, _JSONRPC_INVALID_PARAMS, "Invalid params: name must be a string"
                )
            arguments = params.get("arguments")
            if arguments is not None and not isinstance(arguments, dict):
                # Reported as a tool execution error, not a protocol error,
                # so the model sees it and can correct itself (MCP 2025-11-25).
                content, is_error = mcp_protocol.invalid_arguments(
                    "arguments must be a JSON object"
                )
            else:
                content, is_error = await mcp_protocol.call_tool(hass, entry, name, arguments)
            return _jsonrpc_result(
                request_id,
                {
                    "content": [_to_wire(c) for c in content],
                    "isError": is_error,
                },
            )

        # Clients probe these during connector setup even when `initialize`
        # didn't advertise the capability. Answering with an empty list is
        # both cheaper and friendlier than a method-not-found error, which
        # some clients surface as a hard connection failure.
        if method in ("resources/list", "resources/templates/list"):
            return _jsonrpc_result(request_id, {"resources": []})

        if method == "prompts/list":
            return _jsonrpc_result(request_id, {"prompts": []})

        return _jsonrpc_error(request_id, _JSONRPC_METHOD_NOT_FOUND, f"Method not found: {method}")

    def _log_rejected_origin(self, request_origin: str | None) -> None:
        key = str(request_origin)
        if key in self._logged_origins or len(self._logged_origins) >= _MAX_LOGGED_ORIGINS:
            return
        self._logged_origins.add(key)
        _LOGGER.warning(
            "Rejected a request from Origin %r with 403. If this is a client you "
            "use, add its origin under the integration's options, "
            "\"Allowed browser origins\"",
            request_origin,
        )

    async def get(self, request: web.Request) -> web.Response:
        """Reject the optional server-initiated SSE stream with 405.

        The spec explicitly allows a server that doesn't offer a GET stream to
        answer 405, which tells the client to stop trying. This endpoint is
        stateless request/response, so there is nothing to stream. Declaring
        the handler (rather than leaving aiohttp to 405 for an unknown method)
        keeps the response shape ours and documents the choice.
        """
        return web.json_response(
            {"error": "method_not_allowed", "message": "This endpoint does not offer an SSE stream"},
            status=405,
        )

    async def delete(self, request: web.Request) -> web.Response:
        """Reject explicit session termination with 405.

        No session state is kept (no ``Mcp-Session-Id`` is ever issued), so
        there is nothing for a client to tear down. 405 is the spec's
        sanctioned answer for a server that doesn't allow this.
        """
        return web.json_response(
            {"error": "method_not_allowed", "message": "This endpoint is stateless; no session to delete"},
            status=405,
        )


def _to_wire(model: Any) -> dict[str, Any]:
    """Serialize an ``mcp.types`` model to its MCP wire (camelCase) form.

    ``by_alias=True`` is required: since ``mcp`` 2.x the Python field names
    are snake_case (``input_schema``) with the spec's camelCase names
    (``inputSchema``) only as aliases. Under 1.x both are the same, so this
    is correct for either major version.
    """
    return model.model_dump(by_alias=True, exclude_none=True)


def _jsonrpc_result(request_id: Any, result: dict[str, Any]) -> web.Response:
    return web.json_response({"jsonrpc": "2.0", "id": request_id, "result": result})


def _unsupported_protocol_version(request_id: Any, requested: str) -> web.Response:
    """HTTP 400 with the -32022 error the official MCP SDK server sends.

    The spec requires 400 for an unsupported MCP-Protocol-Version. The
    official client reads the JSON-RPC error out of a 4xx body, sees that
    ``supported`` lists only handshake-era revisions, and falls back to
    ``initialize`` instead of failing the connection.
    """
    return web.json_response(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {
                "code": _JSONRPC_UNSUPPORTED_PROTOCOL_VERSION,
                "message": "Unsupported protocol version",
                "data": {
                    "supported": sorted(MCP_SUPPORTED_PROTOCOL_VERSIONS),
                    "requested": requested,
                },
            },
        },
        status=400,
    )


def _jsonrpc_error(
    request_id: Any, code: int, message: str, *, status: int = 200
) -> web.Response:
    """Return a JSON-RPC error.

    Defaults to HTTP 200: a JSON-RPC-level error is a *successfully
    delivered* JSON-RPC message, not a transport failure, and the two layers
    must not be conflated. The official MCP client calls
    ``response.raise_for_status()`` on the POST, so answering a well-formed
    request with a 4xx turns an ordinary "method not found" into an
    ``HTTPStatusError`` that tears down the whole session — the client then
    reports the server as unreachable rather than surfacing the error. Home
    Assistant's own ``mcp_server`` also answers these with 200. Genuinely
    malformed input (unparseable body, not a JSON-RPC envelope) still gets a
    4xx via an explicit ``status``.
    """
    return web.json_response(
        {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}},
        status=status,
    )
