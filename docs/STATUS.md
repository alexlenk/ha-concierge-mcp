# Implementation Status

This tracks where the project actually is against `docs/DESIGN.md`'s
phased plan (§16), so a future session — human or agent — can pick up
without re-deriving context from scratch. Update this file whenever a
milestone's status changes; don't let it go stale.

## Done

**M1 — Local MVP** (design doc §16)

- Full `custom_components/concierge_mcp` integration: config flow (secret
  generation + one-time display), options flow (entity-picker allowlist +
  secret regeneration), the `ConciergeMCPView` HTTP endpoint at
  `/api/concierge_mcp` with its own `hmac.compare_digest` secret check,
  `get_state`/`list_entities`/`get_history` MCP tools, diagnostics
  redaction.
- `get_history(entity_id, hours=24)`: recent state transitions for one
  allowlisted entity via Home Assistant's `recorder` (`after_dependencies`,
  not a hard dependency — an operator can legitimately run without it).
  Same `CONF_READ` allowlist gate as `get_state`. Follows the same
  tool-design guidance as the other two tools: a natural-language `hours`
  duration instead of requiring the caller to compute ISO-8601
  start/end timestamps; out-of-range `hours` is clamped (not rejected)
  with the effective window reported back; results capped at 100
  transitions (`MAX_HISTORY_STATES`), keeping the most recent when
  truncating, with a truncation message mirroring `list_entities`'s.
  Returns an explicit `history_unavailable` error rather than crashing if
  `recorder` isn't set up.
- Tool responses were checked against Anthropic's tool-design guidance
  (namespacing, high-signal responses, natural-language identifiers,
  truncation for large results): `get_state` strips low-signal HA
  internals (`icon`, `supported_features`, etc.) from `attributes` rather
  than passing the raw dict through, and `list_entities` caps at 50
  results with a truncation message rather than being unbounded.
- Added a second, independent, opt-in auth path
  (`cloudflare_access.py`) for a human operator to use the endpoint
  interactively — e.g. adding it to Claude.ai for testing — via a
  Cloudflare Access JWT (`Cf-Access-Jwt-Assertion` header), verified
  against Cloudflare's own public keys with `aud` checked against a
  specific Access Application. Entirely additive: inert unless both
  `cf_access_team_domain` and `cf_access_aud` are explicitly configured
  in options, never a fallback that weakens the guest-secret path. Found
  and fixed a latent bug while adding this: each options-flow step was
  overwriting `entry.options` wholesale instead of merging, which would
  have let saving the allowlist silently wipe out Cloudflare Access
  config (or vice versa) — all steps now merge into the existing options.
- Full local pytest suite (51 tests at the time) using
  `pytest-homeassistant-custom-component`, run against a real installed
  `homeassistant` (2026.2.3 at the time this was written) — not just
  written and assumed correct. 100% line coverage, `ruff` clean.
- Explicitly includes the two tests the design doc calls load-bearing
  (§10): the regression test proving a genuine HA access token is
  rejected at this endpoint (`tests/test_http.py::test_valid_home_assistant_access_token_is_rejected`),
  and the cross-integration isolation test running the real official
  `mcp_server` integration alongside this one in the same `hass` fixture
  (`tests/test_http.py::test_cross_integration_isolation_with_official_mcp_server`).
- Manual end-to-end test against a real local HA instance now **has**
  happened — the maintainer connected Claude.ai's custom connector against
  a live deployment behind Cloudflare Access. This surfaced real
  MCP-transport conformance gaps no unit test caught, since they only
  matter against a real client: JSON-RPC errors returning HTTP 400 (killed
  the client's session on any error at all), no protocol-version
  negotiation, and missing `ping`/`resources/list`/`prompts/list` handlers
  (issues #22, #23, #28 — fixed, tests backfilled). Also surfaced a
  Cloudflare-side gotcha unrelated to this integration's code: Cloudflare's
  "Block AI bots" setting 403s Claude.ai's backend before Access's OAuth
  challenge is even issued (#29, documented in README).
- That same round of live testing found four more real bugs in the
  Cloudflare Access auth path, now fixed with regression tests: a
  non-ASCII `Authorization` header crashed the guest-secret check with an
  unhandled 500 (#26); a JWKS fetch failure that isn't a `PyJWTError`
  (e.g. DNS failure) could do the same on the Cloudflare Access path
  (#27); the team-domain field didn't accept the hostname/URL forms
  Cloudflare itself displays, silently breaking JWKS lookups (#24); and
  rejected JWTs logged at `debug`, making the most common
  misconfiguration undiagnosable (#25).

**M2 — CI hardening** (§16)

- `.github/workflows/validate.yml` (hassfest + hacs/action), `test.yml`
  (pytest), `auto-tag.yml` (tags and releases every manifest version bump
  that lands on `main`), `release.yml` (manual tag push / re-publish) and
  `.github/dependabot.yml` all run on every PR and on `main`.
- Tagged releases exist (v0.1.0 onward); HACS installs from them.
- Dependabot ignores the test pins that must equal the manifests of the
  HA version under test (`mcp`, `aiohttp_sse`, `anyio`, the `conversation`
  and `recorder` requirements). Those move together with the harness, by
  hand. `pytest-homeassistant-custom-component` (minimum job) is frozen
  until the minimum HA is raised.
- `test.yml` runs the suite twice (#44, #55): **minimum** — HA 2026.10.4,
  `mcp` 1.28.1, `pytest-homeassistant-custom-component` — and **latest** —
  HA 2026.12.2, `mcp` 2.3.0, HA core's own `pytest-homeassistant`.

**0.3.0 — transport conformance and richer state** (2026-12-11)

- `Origin` validation with an "Allowed browser origins" option, and 400 +
  JSON-RPC -32022 for unsupported `MCP-Protocol-Version` headers (#51).
  Verified end to end with the real mcp 2.3.0 client: its
  `server/discover` probe gets the 400, it falls back to `initialize`, and
  tool calls work (`tests/test_sdk_client.py`).
- `get_state` returns `last_changed` / `last_updated` (#54).
- `get_history` reports entities excluded from the recorder instead of an
  empty history (#53).
- CI checks that test pins match the installed HA's manifests (#58).

**0.2.1 — minimum HA 2026.10.0, CI on both ends** (2026-12-11)

- Minimum HA raised to 2026.10.0 under an explicit policy (current stable
  plus the two prior minors, design document §12.3).
- CI tests the minimum (HA 2026.10.4, `mcp` 1.28.1) and the latest
  (HA 2026.12.2, `mcp` 2.3.0) release; 133 tests, 100% coverage on both.

**0.2.0 — review and hardening** (2026-12-10)

- Per-client-IP backoff after repeated failed authentication (#5,
  `rate_limit.py`).
- Disabled config entries no longer serve the endpoint; malformed
  `params`/`arguments` no longer cause HTTP 500; notifications and client
  responses get a bare 202; MCP `2025-11-25` is supported; Cloudflare
  Access tokens are checked for `iss` and `exp`; `serverInfo.version` is
  tied to `manifest.json` by a test. See `CHANGELOG.md`.
- Minimum HA raised to 2025.10.0 and the `mcp` floor lowered to 1.1.2, so
  the floor never exceeds what core's `mcp_server` pins on a supported HA
  version.
- 130 tests, 100% line coverage, `ruff` clean, run against HA 2026.10.4
  with `mcp==1.28.1`. The integration's own tests were also run by hand
  against `mcp` 1.1.2 and 2.3.0: everything passes except the FR-8
  cross-integration test, which needs the `mcp` version that HA's own
  `mcp_server` pins (#44).

## Outstanding (tracked as GitHub issues)

| # | Title | Design doc ref |
|---|---|---|
| [#1](https://github.com/alexlenk/ha-concierge-mcp/issues/1) | M3: Validate against the real Bedrock AgentCore MCP client; decide on SSE transport | §8.6, §16 (M3), §17.3 |
| [#2](https://github.com/alexlenk/ha-concierge-mcp/issues/2) | M4: Automate upstream mcp_server drift detection | §12.1, §12.3, §13, §16 (M4) |
| [#3](https://github.com/alexlenk/ha-concierge-mcp/issues/3) | v2: Add call_service (control) tool support | §8.4, §8.8 |
| [#4](https://github.com/alexlenk/ha-concierge-mcp/issues/4) | v2: Multiple guest profiles | §8.2, §8.8, §17.2 |
| [#6](https://github.com/alexlenk/ha-concierge-mcp/issues/6) | Optional: domain-wildcard allowlist entries | §8.3, §17.1 |

Plus the follow-ups filed during the 0.2.0 review (see the issue tracker).
None of these block using the integration for its v1 scope (read-only,
single guest profile). The design doc is explicit that several should
*not* be built speculatively (see §17).

## Things worth knowing if you pick this up

- **Test dependency pinning was fiddlier than expected.** `pip`'s default
  resolution kept landing on ancient, mutually-incompatible versions
  (`homeassistant==0.31.1`!) when `mcp` was added to an unpinned install
  alongside `pytest-homeassistant-custom-component`. What worked: install
  `pytest-homeassistant-custom-component` pinned to an exact version
  first (its own `requires_dist` pins an exact `homeassistant==` version —
  check that pin via PyPI's JSON API, not `pip index versions`, which
  returned a stale/truncated list in this environment), then add `mcp`
  separately. The `requirements_test_*.txt` files reflect a known-good, verified
  combination as of this write-up; don't assume it'll resolve cleanly
  forever without re-checking.
- **The cross-integration isolation test needs upstream `mcp_server`'s own
  transitive deps** (`aiohttp_sse`, `hassil`, `home-assistant-intents`),
  pinned to whatever `homeassistant.components.conversation`'s
  `manifest.json` declares for the installed HA version — these are
  *not* implied by `mcp_server`'s own `manifest.json` requirements in an
  obvious way; check `conversation`'s manifest directly if this breaks.
- **Two real API-drift issues surfaced during implementation** (exactly
  the kind of thing §12.2 warns about) and are already fixed in the
  committed code, not just noted here:
  - `OptionsFlow.config_entry` is a read-only property on current HA
    (resolved from `self.hass`/`self.handler` after construction) — it
    must not be assigned in `__init__`. Older HA required assigning it
    manually. `options_flow.py` has a comment explaining this; re-check
    it before bumping the minimum supported HA version.
  - `manifest.json`'s `"single_config_entry": true` makes HA's flow
    framework itself abort a second setup attempt with reason
    `"single_instance_allowed"`, before `async_step_user` ever runs — a
    manual `_async_current_entries()` check in the config flow was dead
    code and has been removed.
- `hacs.json`'s `"homeassistant"` minimum (2026.10.0; policy: current
  stable plus the two prior minors, §12.3) is also bounded by the `mcp`
  floor: core's `mcp_server` pins an exact `mcp` per HA release, and the
  floor in `manifest.json` must not exceed the pin of the oldest supported
  HA (§13). Revisit both together during each upstream sync review
  (issue #2), and move `requirements_test_minimum.txt` with the minimum.
