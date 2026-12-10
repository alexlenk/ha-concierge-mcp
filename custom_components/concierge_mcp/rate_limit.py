"""Per-client-IP backoff after repeated failed authentication (issue #5).

Scope is deliberately narrow: this only ever affects requests to this
integration's own endpoint. It does not use Home Assistant's ``ip_ban``
machinery, which bans an address from *all* of Home Assistant and persists
the ban to ``ip_bans.yaml`` — behind a Cloudflare tunnel without forwarded-IP
configuration that would ban the tunnel itself and cut off every remote
user, not just this endpoint.

How it works: after ``RATE_LIMIT_MAX_FAILURES`` failed attempts from one
client IP within ``RATE_LIMIT_WINDOW_SECONDS``, that IP is blocked from this
endpoint for ``RATE_LIMIT_INITIAL_BLOCK_SECONDS``; each further block for the
same IP doubles, up to ``RATE_LIMIT_MAX_BLOCK_SECONDS``. While blocked, the
endpoint answers 429 without evaluating any credential, so blocked requests
can't be used to keep guessing. A successful authentication clears the IP's
record; so does ``RATE_LIMIT_FORGET_AFTER_SECONDS`` without a failure.
State is in memory only and resets when Home Assistant restarts.

The client IP is ``request.remote``, which Home Assistant rewrites to the
real client address only when ``http: use_x_forwarded_for`` and
``trusted_proxies`` are configured. Without that, every request through a
tunnel shares the tunnel's address, and someone sending wrong secrets can
block the legitimate client too — for at most ``RATE_LIMIT_MAX_BLOCK_SECONDS``
at a time. The README documents this trade-off.
"""
from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .const import (
    RATE_LIMIT_FORGET_AFTER_SECONDS,
    RATE_LIMIT_INITIAL_BLOCK_SECONDS,
    RATE_LIMIT_MAX_BLOCK_SECONDS,
    RATE_LIMIT_MAX_FAILURES,
    RATE_LIMIT_MAX_TRACKED_CLIENTS,
    RATE_LIMIT_WINDOW_SECONDS,
)

_LOGGER = logging.getLogger(__name__)


def _monotonic() -> float:
    """Clock used when none is injected (a seam for tests)."""
    return time.monotonic()


@dataclass
class _ClientState:
    failures: list[float] = field(default_factory=list)
    blocked_until: float = 0.0
    blocks: int = 0
    last_failure: float = 0.0


class AuthRateLimiter:
    """Track failed authentication attempts per client IP."""

    def __init__(
        self,
        *,
        max_failures: int = RATE_LIMIT_MAX_FAILURES,
        window: float = RATE_LIMIT_WINDOW_SECONDS,
        initial_block: float = RATE_LIMIT_INITIAL_BLOCK_SECONDS,
        max_block: float = RATE_LIMIT_MAX_BLOCK_SECONDS,
        forget_after: float = RATE_LIMIT_FORGET_AFTER_SECONDS,
        max_tracked: int = RATE_LIMIT_MAX_TRACKED_CLIENTS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._max_failures = max_failures
        self._window = window
        self._initial_block = initial_block
        self._max_block = max_block
        self._forget_after = forget_after
        self._max_tracked = max_tracked
        self._clock = clock
        self._clients: dict[str, _ClientState] = {}

    def _now(self) -> float:
        return self._clock() if self._clock is not None else _monotonic()

    def retry_after(self, client: str) -> int | None:
        """Return seconds until ``client`` may try again, or None if not blocked."""
        state = self._clients.get(client)
        if state is None:
            return None
        remaining = state.blocked_until - self._now()
        if remaining <= 0:
            return None
        return max(1, math.ceil(remaining))

    def record_failure(self, client: str) -> None:
        """Record a failed attempt; block ``client`` once it has too many."""
        now = self._now()
        state = self._clients.get(client)
        if state is not None and now - state.last_failure > self._forget_after:
            state = None  # long quiet period: start over from the initial block
        if state is None:
            self._make_room(now)
            state = self._clients[client] = _ClientState()

        state.last_failure = now
        state.failures = [t for t in state.failures if now - t < self._window]
        state.failures.append(now)
        if len(state.failures) < self._max_failures:
            return

        duration = min(self._initial_block * 2**state.blocks, self._max_block)
        state.blocks += 1
        state.blocked_until = now + duration
        state.failures.clear()
        _LOGGER.warning(
            "Blocking %s from the Concierge MCP endpoint for %d seconds after "
            "%d failed authentication attempts",
            client,
            duration,
            self._max_failures,
        )

    def record_success(self, client: str) -> None:
        """Forget ``client``'s failures after it authenticated successfully."""
        self._clients.pop(client, None)

    def _make_room(self, now: float) -> None:
        """Keep the number of tracked clients bounded."""
        if len(self._clients) < self._max_tracked:
            return
        for client, state in list(self._clients.items()):
            if state.blocked_until <= now and now - state.last_failure > self._window:
                del self._clients[client]
        while len(self._clients) >= self._max_tracked:
            # Oldest-inserted first. Dropping a client only ever forgets
            # failures; it never blocks anyone.
            del self._clients[next(iter(self._clients))]
