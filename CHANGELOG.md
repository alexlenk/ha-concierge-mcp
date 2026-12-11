# Changelog

All notable changes to this project are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.0] - 2026-12-11

### Added

- `get_state` returns `last_changed` and `last_updated` as ISO 8601
  timestamps, so "since when is the door unlocked?" needs no extra
  `get_history` call (#54).
- New option "Allowed browser origins" for MCP clients that run in a web
  browser on another site (#51).
- Test that the pinned test packages match what the installed Home
  Assistant's `mcp_server`, `conversation` and `recorder` manifests
  require, and that the minimum CI job runs the minimum supported Home
  Assistant (#58).
- End-to-end test with the official MCP Python SDK 2.x client.

### Changed

- A request with an `Origin` header gets `403` unless the origin is Home
  Assistant's own internal or external URL or an allowed browser origin.
  Requests without `Origin` (server-side clients) are unaffected (#51).
- An `MCP-Protocol-Version` header naming an unsupported revision gets
  `400` with a JSON-RPC `-32022` error listing the supported ones, as the
  official MCP SDK server answers. `initialize` is exempt, and a missing
  header is still accepted. MCP 2026-07-28 clients probing
  `server/discover` now get this answer and fall back to `initialize`
  (#51).
- `get_history` for an entity excluded from the recorder returns a
  `history_unavailable` error instead of an empty history. If rows from
  before the exclusion exist, they are returned with a note that newer
  changes are missing (#53).

## [0.2.1] - 2026-12-11

### Changed

- Minimum supported Home Assistant raised to 2026.10.0 (was 2025.10.0). The
  project now follows an explicit policy: support the current stable release
  and the two prior minors (design document §12.3). Installs on older Home
  Assistant keep 0.2.0. The `mcp` requirement stays `mcp>=1.1.2`.
- CI runs the test suite against both ends of the supported range: the
  minimum (HA 2026.10.4, `mcp` 1.28.1, `pytest-homeassistant-custom-component`)
  and the latest (HA 2026.12.2, `mcp` 2.3.0, `pytest-homeassistant`, the
  harness Home Assistant core publishes itself) (#44, #55).
  `requirements_test.txt` is split into `requirements_test_minimum.txt` and
  `requirements_test_latest.txt`.

## [0.2.0] - 2026-12-10

### Added

- Per-client-IP backoff after repeated failed authentication (#5): after 10
  failures within 10 minutes, the endpoint answers `429` with `Retry-After`
  for 1 minute, doubling per repeat block up to 15 minutes. Scoped to this
  endpoint only; Home Assistant's own `ip_ban` list is never touched.
- `initialize` accepts and answers MCP protocol revision `2025-11-25`,
  which is now also the version offered to clients that request one this
  server doesn't support.

### Changed

- Minimum Home Assistant version raised to 2025.10.0, and the `mcp`
  requirement lowered to `mcp>=1.1.2`. Before, `mcp>=1.9.0` was above what
  core's `mcp_server` pins on HA 2025.2–2025.9 (`mcp==1.1.2`/`1.5.0`), so
  installing this integration there could upgrade `mcp` under core and
  break it (the opposite direction of #42).
- Cloudflare Access tokens must now carry an `iss` equal to
  `https://<team>.cloudflareaccess.com` and an `exp` claim, as Cloudflare's
  JWT validation guidance requires. Real Access tokens always have both.
- The `Bearer` scheme in the `Authorization` header is matched
  case-insensitively.

### Fixed

- **Disabling the integration did not disable the endpoint.** A disabled
  (or failed) config entry kept answering requests with its secret. Only a
  loaded entry is served now; otherwise the endpoint answers `503`.
- Malformed input crashed the handler with HTTP 500: a non-object `params`
  or tool `arguments` (e.g. a list) now gets a JSON-RPC "invalid params"
  error or an `invalid_arguments` tool error, and a non-string
  `protocolVersion` in `initialize` gets the server's own version back.
- A non-string `entity_id` is now rejected as `invalid_arguments` instead
  of being reported as "not allowed".
- Every JSON-RPC notification (any method, no `id`) and every response a
  client sends back now gets a bare `202`, as the Streamable HTTP transport
  requires. Before, only `notifications/*` did.
- `serverInfo.version` reported `0.1.1` in release 0.1.2; it now comes from
  a constant that a test keeps equal to `manifest.json`.

## [0.1.2] - 2026-11-22

### Fixed

- Setting up this integration no longer breaks Home Assistant's core
  `mcp_server` on HA 2026.11+ (#42). The `mcp<2.0.0` requirement made HA
  downgrade the `mcp==2.3.0` that core ships. The requirement is now
  `mcp>=1.9.0` with no upper bound.
- `tools/list` now emits the MCP-spec `inputSchema` field under `mcp` 2.x
  as well (2.x serializes it as `input_schema` unless dumped by alias).

### Changed

- Test harness bumped to `pytest-homeassistant-custom-component==0.13.375`
  (HA 2026.10.4), with test pins updated to match.
- `PyJWT[crypto]` is no longer listed in `manifest.json` requirements (#43).
  Home Assistant itself depends on PyJWT and `cryptography`, and hassfest
  rejects custom integrations that re-list core dependencies.

## [0.1.1] - 2026-08-20

### Added

- Real brand assets (`icon.png`, `icon@2x.png`, `logo.png`, `logo@2x.png`)
  replacing the text-only placeholder icon, and a logo banner at the top
  of the README.

## [0.1.0] - 2026-08-20

### Added

- Initial implementation: `/api/concierge_mcp` MCP Streamable HTTP
  endpoint, independent guest-secret authentication, UI-managed entity
  allowlist, and the `get_state` / `list_entities` read-only tools.
- `get_state` filters low-signal Home Assistant attributes out of its
  response; `list_entities` caps results at 50 with a truncation message.
- Optional second auth path for interactive use (e.g. testing via
  Claude.ai): a Cloudflare Access JWT, verified independently of the
  guest secret, off by default.
- `get_history(entity_id, hours=24)` tool: recent state transitions for an
  allowlisted entity, via Home Assistant's `recorder`. Same allowlist gate
  as `get_state`; capped at 7 days of lookback (larger requests are
  clamped, not rejected) and 100 returned transitions (oldest dropped
  first), both reported back to the caller when hit. Fails with an
  explicit `history_unavailable` error, not a crash, if `recorder` isn't
  running.

### Fixed

- MCP Streamable HTTP conformance, found and fixed during live testing
  against Claude.ai's connector (#22, #23, #28): JSON-RPC-level errors
  (unknown method, bad params) now return HTTP 200 instead of 400 — a 4xx
  on a well-formed request made the official MCP client's
  `raise_for_status()` tear down the whole session; `initialize` now
  negotiates the requested protocol version instead of always answering
  with its own; added the spec-mandatory `ping` handler and empty-list
  responses for `resources/list`, `resources/templates/list`, and
  `prompts/list`; any `notifications/*` method (not just
  `notifications/initialized`) now gets a bare 202; `GET`/`DELETE` on the
  endpoint now explicitly return 405 rather than falling through to
  aiohttp's default.
- `verify_secret`'s constant-time comparison no longer raises an unhandled
  `TypeError` (surfacing as HTTP 500) on a non-ASCII `Authorization`
  header — reachable in normal operation, since Cloudflare Access forwards
  its own opaque bearer token in this same header (#26).
- Cloudflare Access team-domain config now normalizes the hostname/URL
  forms Cloudflare itself displays (`myteam.cloudflareaccess.com`,
  `https://myteam.cloudflareaccess.com`) instead of only accepting the
  bare team name — pasting the displayed value used to silently double
  the suffix and break JWKS lookups with no operator-visible error (#24).
- A JWKS fetch failure that isn't a `PyJWTError` (e.g. `OSError` from a
  DNS or connection failure) is now caught explicitly so the Cloudflare
  Access auth check still fails closed instead of surfacing as an
  unhandled 500 (#27).
- Rejected Cloudflare Access JWTs are now logged at `warning`, naming the
  team domain and expected `aud`, instead of `debug` — the previous level
  made the most common misconfiguration (a mismatched `aud` tag)
  practically undiagnosable (#25).
