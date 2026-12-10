"""Unit tests for the per-client failed-authentication backoff (issue #5)."""
from __future__ import annotations

import logging

import pytest

from custom_components.concierge_mcp.rate_limit import AuthRateLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def _limiter(clock: FakeClock, **kwargs) -> AuthRateLimiter:
    defaults = {
        "max_failures": 3,
        "window": 60,
        "initial_block": 10,
        "max_block": 35,
        "forget_after": 600,
        "max_tracked": 100,
    }
    return AuthRateLimiter(clock=clock, **{**defaults, **kwargs})


def _fail(limiter: AuthRateLimiter, client: str, times: int) -> None:
    for _ in range(times):
        limiter.record_failure(client)


def test_unknown_client_is_not_blocked(clock) -> None:
    assert _limiter(clock).retry_after("10.0.0.1") is None


def test_blocks_only_after_threshold(clock) -> None:
    limiter = _limiter(clock)
    _fail(limiter, "10.0.0.1", 2)
    assert limiter.retry_after("10.0.0.1") is None

    limiter.record_failure("10.0.0.1")
    assert limiter.retry_after("10.0.0.1") == 10


def test_block_is_per_client(clock) -> None:
    limiter = _limiter(clock)
    _fail(limiter, "10.0.0.1", 3)
    assert limiter.retry_after("10.0.0.2") is None


def test_retry_after_counts_down_and_rounds_up(clock) -> None:
    limiter = _limiter(clock)
    _fail(limiter, "10.0.0.1", 3)
    clock.now += 9.2
    assert limiter.retry_after("10.0.0.1") == 1
    clock.now += 0.8
    assert limiter.retry_after("10.0.0.1") is None


def test_repeated_blocks_double_up_to_the_cap(clock) -> None:
    limiter = _limiter(clock)
    durations = []
    for _ in range(4):
        _fail(limiter, "10.0.0.1", 3)
        durations.append(limiter.retry_after("10.0.0.1"))
        clock.now += durations[-1]
    assert durations == [10, 20, 35, 35]


def test_failures_outside_window_do_not_count(clock) -> None:
    limiter = _limiter(clock)
    _fail(limiter, "10.0.0.1", 2)
    clock.now += 61
    limiter.record_failure("10.0.0.1")
    assert limiter.retry_after("10.0.0.1") is None


def test_success_clears_failures_and_escalation(clock) -> None:
    limiter = _limiter(clock)
    _fail(limiter, "10.0.0.1", 3)
    clock.now += 10
    limiter.record_success("10.0.0.1")
    _fail(limiter, "10.0.0.1", 2)
    assert limiter.retry_after("10.0.0.1") is None
    limiter.record_failure("10.0.0.1")
    assert limiter.retry_after("10.0.0.1") == 10  # back to the initial block


def test_long_quiet_period_resets_escalation(clock) -> None:
    limiter = _limiter(clock)
    _fail(limiter, "10.0.0.1", 3)
    clock.now += 601
    _fail(limiter, "10.0.0.1", 3)
    assert limiter.retry_after("10.0.0.1") == 10


def test_tracked_clients_are_bounded(clock) -> None:
    limiter = _limiter(clock, max_tracked=5)
    for i in range(50):
        limiter.record_failure(f"10.0.0.{i}")
    assert len(limiter._clients) <= 5


def test_bounding_prefers_dropping_idle_clients(clock) -> None:
    limiter = _limiter(clock, max_tracked=3, initial_block=100, max_block=200)
    _fail(limiter, "blocked", 3)
    limiter.record_failure("idle")
    clock.now += 61  # "idle" is now outside the window; "blocked" still blocked
    limiter.record_failure("new-1")
    limiter.record_failure("new-2")
    assert limiter.retry_after("blocked") is not None
    assert "idle" not in limiter._clients


def test_block_is_logged_without_secrets(clock, caplog) -> None:
    limiter = _limiter(clock)
    with caplog.at_level(logging.WARNING):
        _fail(limiter, "10.0.0.1", 3)
    assert any("10.0.0.1" in r.message for r in caplog.records)


def test_default_construction_uses_real_clock() -> None:
    limiter = AuthRateLimiter()
    _fail(limiter, "10.0.0.1", 10)
    assert limiter.retry_after("10.0.0.1") is not None
