"""Pure live-poll policy tests (Pitfall 3: the forming bar; D-01/D-03/D-04).

``select_closed_bar``, the due-boundary math, the jitter bound and the restart
catch-up cap are pure functions — no network, no database, no real clock — so
the entire close-detection policy is pinned here, fast and deterministically.
Each rule gets one assertion, including a "the wrong implementation fails here"
case, plus a catch-up simulation that covers a range exactly once.
"""
from __future__ import annotations

import ast
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.ingest import poller
from app.ingest.paginate import advance
from app.ingest.poller import (
    JITTER_MAX,
    POLL_GRACE_SECONDS,
    catch_up_limit,
    next_boundary_after,
    plan_catch_up_since,
    poll_delay_seconds,
    poll_tick,
    select_closed_bar,
    timeframe_ms,
)

TF_MS = 3_600_000
# 2026-12-17T10:00:00Z — an exact 1h boundary, 5 s after the hour (closed-bar poll).
BOUNDARY = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
BOUNDARY_MS = int(BOUNDARY.timestamp() * 1000)


def _bar(open_ms: int, close: str = "100.5") -> list:
    return [open_ms, "100", "101", "99", close, "12.5"]


# --------------------------------------------------------------------------- #
# select_closed_bar — the forming bar is never admitted
# --------------------------------------------------------------------------- #


def test_forming_bar_is_dropped_and_the_closed_bar_below_is_kept():
    closed = _bar(BOUNDARY_MS - TF_MS)  # 09:00, closed at 10:00
    forming = _bar(BOUNDARY_MS)  # 10:00, still open until 11:00
    now_ms = BOUNDARY_MS + 60_000  # 10:01

    selected = select_closed_bar([closed, forming], TF_MS, now_ms)

    assert selected == closed
    # A naive "newest row is closed" implementation returns the forming bar.
    assert selected != forming


def test_future_close_is_dropped_even_when_a_successor_is_present():
    # 10:00 and its 11:00 successor are both in the future at 10:01.
    rows = [_bar(BOUNDARY_MS), _bar(BOUNDARY_MS + TF_MS)]
    assert select_closed_bar(rows, TF_MS, BOUNDARY_MS + 60_000) is None

    # With the closed 09:00 bar below them, only 09:00 survives.
    rows = [_bar(BOUNDARY_MS - TF_MS), *rows]
    assert select_closed_bar(rows, TF_MS, BOUNDARY_MS + 60_000)[0] == BOUNDARY_MS - TF_MS


def test_successor_presence_keeps_a_bar_a_few_seconds_past_the_boundary():
    # The exchange has already published the 10:00 forming bar while the local
    # clock is only 5 s past the boundary — the successor is the exchange's own
    # confirmation (D-04), so 09:00 is selected.
    rows = [_bar(BOUNDARY_MS - TF_MS), _bar(BOUNDARY_MS)]
    selected = select_closed_bar(rows, TF_MS, BOUNDARY_MS + 5_000)
    assert selected[0] == BOUNDARY_MS - TF_MS


def test_quiet_bar_without_a_successor_is_still_closed():
    # No trades in the next interval: no successor row, but the bar is closed
    # by its own close time — the sweep owns verification.
    quiet = _bar(BOUNDARY_MS - 3 * TF_MS)
    assert select_closed_bar([quiet], TF_MS, BOUNDARY_MS + 60_000) == quiet


def test_newest_closed_bar_wins_when_several_are_closed():
    older = _bar(BOUNDARY_MS - 2 * TF_MS)
    newer = _bar(BOUNDARY_MS - TF_MS)
    forming = _bar(BOUNDARY_MS)
    selected = select_closed_bar([older, newer, forming], TF_MS, BOUNDARY_MS + 60_000)
    assert selected == newer


def test_empty_page_returns_none():
    # A single empty OHLCV response is a normal retry, never an alert (Directive 5).
    assert select_closed_bar([], TF_MS, BOUNDARY_MS + 60_000) is None


def test_page_of_only_forming_bars_returns_none():
    assert select_closed_bar([_bar(BOUNDARY_MS)], TF_MS, BOUNDARY_MS + 1_000) is None


def test_newest_first_and_duplicate_rows_select_the_same_bar():
    # T-03-01b: Bybit/OKX return newest-first and a duplicate must not change
    # which bar is selected.
    closed = _bar(BOUNDARY_MS - TF_MS)
    forming = _bar(BOUNDARY_MS)
    now_ms = BOUNDARY_MS + 60_000
    expected = select_closed_bar([closed, forming], TF_MS, now_ms)

    assert select_closed_bar([forming, closed], TF_MS, now_ms) == expected
    assert (
        select_closed_bar([forming, closed, list(closed), list(forming)], TF_MS, now_ms)
        == expected
    )


def test_select_closed_bar_rejects_a_non_positive_bar_length():
    with pytest.raises(ValueError):
        select_closed_bar([_bar(BOUNDARY_MS - TF_MS)], 0, BOUNDARY_MS)
    with pytest.raises(ValueError):
        select_closed_bar([_bar(BOUNDARY_MS - TF_MS)], -TF_MS, BOUNDARY_MS)


# --------------------------------------------------------------------------- #
# Due-boundary math + jitter
# --------------------------------------------------------------------------- #


def test_next_boundary_is_strictly_after_now():
    assert next_boundary_after(BOUNDARY, "1h") == BOUNDARY + timedelta(hours=1)
    assert next_boundary_after(BOUNDARY + timedelta(minutes=5), "1h") == (
        BOUNDARY + timedelta(hours=1)
    )
    assert next_boundary_after(BOUNDARY, "4h") == BOUNDARY + timedelta(hours=2)
    assert next_boundary_after(BOUNDARY, "1d") == BOUNDARY + timedelta(hours=14)


def test_poll_tick_is_next_boundary_plus_grace():
    assert poll_tick(BOUNDARY, "1h") == BOUNDARY + timedelta(hours=1, seconds=60)
    assert poll_tick(BOUNDARY + timedelta(minutes=5), "1h") == (
        BOUNDARY + timedelta(hours=1, seconds=60)
    )
    # 4h boundary at 12:00, wake at 12:01.
    assert poll_tick(BOUNDARY, "4h") == BOUNDARY + timedelta(hours=2, seconds=60)


def test_poll_delay_is_bounded_and_spread():
    rng = random.Random(1234)
    draws = [poll_delay_seconds(rng) for _ in range(500)]

    # The floor guarantees the exchange has published the closed bar.
    assert min(draws) >= POLL_GRACE_SECONDS == 60.0
    assert max(draws) <= POLL_GRACE_SECONDS + JITTER_MAX
    # Not a constant: consecutive draws differ, and the spread is real (the
    # 00:00 UTC burst is spread, plan check #4).
    assert poll_delay_seconds(rng) != poll_delay_seconds(rng)
    assert max(draws) - min(draws) > JITTER_MAX / 2


def test_agent_discretion_constants_are_pinned():
    # Plans 04 and 09 rely on these exact values (the sweep lookback must exceed
    # the catch-up cap by design).
    assert catch_up_limit == 200
    assert JITTER_MAX == 120.0


def test_unknown_timeframe_never_becomes_a_silent_bar_length():
    with pytest.raises(ValueError):
        timeframe_ms("2h")
    with pytest.raises(ValueError):
        next_boundary_after(BOUNDARY, "30m")
    with pytest.raises(ValueError):
        poll_tick(BOUNDARY, "1w")


# --------------------------------------------------------------------------- #
# Restart catch-up cap (D-03/D-05)
# --------------------------------------------------------------------------- #


def test_catch_up_resumes_one_interval_past_the_last_stored_bar():
    since = plan_catch_up_since(BOUNDARY_MS, TF_MS, catch_up_limit)
    assert since - BOUNDARY_MS == TF_MS
    # A `last + 1` implementation re-fetches the stored bar on every pass.
    assert since != BOUNDARY_MS + 1


def test_catch_up_never_reaches_further_back_than_the_cap():
    since = plan_catch_up_since(BOUNDARY_MS, TF_MS, catch_up_limit)
    assert BOUNDARY_MS - since <= catch_up_limit * TF_MS


def test_catch_up_cap_bounds_a_long_outage():
    now_ms = BOUNDARY_MS + 1000 * TF_MS
    since = plan_catch_up_since(BOUNDARY_MS, TF_MS, catch_up_limit, now_ms=now_ms)

    assert since == (now_ms // TF_MS - catch_up_limit) * TF_MS
    assert now_ms - since == catch_up_limit * TF_MS  # exactly 200 bars of work
    assert since > BOUNDARY_MS + TF_MS  # the older hole is the sweep's job


def test_catch_up_simulation_covers_every_bar_exactly_once():
    cap = 5
    now_ms = BOUNDARY_MS + 10 * TF_MS
    cursor = plan_catch_up_since(BOUNDARY_MS, TF_MS, cap, now_ms=now_ms)

    seen: list[int] = []
    while cursor < now_ms:
        seen.append(cursor)
        cursor = advance(cursor, TF_MS)

    assert seen == [BOUNDARY_MS + i * TF_MS for i in range(5, 10)]
    assert len(seen) == len(set(seen))  # no repeats
    assert all(b - a == TF_MS for a, b in zip(seen, seen[1:], strict=False))  # no skips


def test_catch_up_rejects_bad_arguments():
    with pytest.raises(ValueError):
        plan_catch_up_since(BOUNDARY_MS, 0, catch_up_limit)
    with pytest.raises(ValueError):
        plan_catch_up_since(BOUNDARY_MS, TF_MS, 0)


# --------------------------------------------------------------------------- #
# Import surface — the pure module never pulls in network or an engine factory
# --------------------------------------------------------------------------- #


def test_poller_imports_no_network_or_engine_factory():
    tree = ast.parse(Path(poller.__file__).read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)

    banned = {
        "ccxt",
        "httpx",
        "apscheduler",
        "app.db",
        "app.ingest.adapters",
        "app.ingest.backfill",
    }
    assert modules.isdisjoint(banned), modules & banned
