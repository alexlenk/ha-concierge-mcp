"""Constants for the Concierge MCP integration."""

DOMAIN = "concierge_mcp"

CONF_SECRET = "secret"
CONF_ENTITIES = "entities"
CONF_ENTITY_ID = "entity_id"
CONF_READ = "read"
CONF_CONTROL = "control"

DEFAULT_NAME = "Concierge MCP Server"

API_URL = "/api/concierge_mcp"

HEADER_AUTHORIZATION = "Authorization"
HEADER_ORIGIN = "Origin"
HEADER_MCP_PROTOCOL_VERSION = "MCP-Protocol-Version"

# Extra browser origins allowed to call this endpoint, besides Home
# Assistant's own internal/external URL (issue #51, origin.py).
CONF_ALLOWED_ORIGINS = "allowed_origins"
AUTH_SCHEME = "Bearer"

SECRET_BYTES = 32

# Second, independent, opt-in auth path: a human operator testing this
# endpoint interactively (e.g. via Claude.ai) through a Cloudflare Access
# application, instead of the guest secret used by the headless guest
# chatbot backend. Off by default — both config values must be set.
CONF_CF_ACCESS_TEAM_DOMAIN = "cf_access_team_domain"
CONF_CF_ACCESS_AUD = "cf_access_aud"
HEADER_CF_ACCESS_JWT = "Cf-Access-Jwt-Assertion"
CF_ACCESS_JWT_ALGORITHM = "RS256"
CF_ACCESS_JWKS_LIFESPAN_SECONDS = 3600

MCP_SERVER_NAME = "concierge-mcp"
# Must match manifest.json's "version" (tests/test_manifest.py enforces this).
MCP_SERVER_VERSION = "0.3.0"
# Newest MCP revision this endpoint answers `initialize` with. Per the spec's
# version negotiation, an unsupported requested version gets this one back.
MCP_PROTOCOL_VERSION = "2025-11-25"
# Every revision `initialize` accepts and echoes back, and every value the
# MCP-Protocol-Version header may carry on later requests. All of them are
# handshake-era revisions; this endpoint has nothing to do differently between
# them for a stateless, tools-only server. A 2026-07-28 client probes
# `server/discover` with that version in the header and gets HTTP 400 with a
# -32022 error listing these versions, which the official SDK client treats
# as "fall back to `initialize`" (issue #51).
MCP_SUPPORTED_PROTOCOL_VERSIONS = frozenset(
    {"2024-11-05", "2025-03-26", "2025-06-18", MCP_PROTOCOL_VERSION}
)

TOOL_GET_STATE = "get_state"
TOOL_LIST_ENTITIES = "list_entities"
TOOL_GET_HISTORY = "get_history"

ERROR_NOT_ALLOWED = "entity_not_allowed"
ERROR_NOT_FOUND = "entity_not_found"
ERROR_HISTORY_UNAVAILABLE = "history_unavailable"

DEFAULT_HISTORY_HOURS = 24
MAX_HISTORY_HOURS = 168  # 7 days
MAX_HISTORY_STATES = 100

# Failed-authentication backoff, per client IP (issue #5). Values are
# deliberately conservative: the guest secret has 256 bits of entropy, so
# this exists to shed load and noise, not because guessing is realistic.
RATE_LIMIT_MAX_FAILURES = 10
RATE_LIMIT_WINDOW_SECONDS = 600
RATE_LIMIT_INITIAL_BLOCK_SECONDS = 60
RATE_LIMIT_MAX_BLOCK_SECONDS = 900
# An IP with no failures for this long starts again from the initial block.
RATE_LIMIT_FORGET_AFTER_SECONDS = 3600
# Upper bound on how many client IPs are tracked at once, so a spray from
# many addresses can't grow memory without limit.
RATE_LIMIT_MAX_TRACKED_CLIENTS = 10_000
