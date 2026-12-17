"""Live closed-candle polling — close detection, due-boundary math, one write path.

**Pitfall 3 (the forming bar).** Every venue's REST OHLCV endpoint returns the
still-open candle as the newest row (verified live 2026-12-16: Binance, Bybit and
OKX all include it; OKX flags it ``confirm=0``). Writing that row is what
``public.upsert_closed`` rejects with 23514 — and a naive "the newest row is
closed" poll would either fail loudly on every tick or, with a fast local clock,
admit a bar whose close time is still in the future (D-04).

**D-03/D-04: two independent gates.** A bar is written only when its close time
(``open_time + tf``) is at or before the local clock — the client-side
future-close drop — and, wherever a successor row is already published, that
successor is the exchange's own confirmation the boundary passed, independent of
this machine's clock. ``public.upsert_closed`` stays the loud backstop beneath
both.

**D-01: REST polling, not WebSockets.** A poll fetches only the last two bars of
the one timeframe that just closed. ``poll_delay_seconds`` adds a per-pair
delay so the 72 requests that share the 00:00 UTC boundary (3 venues × 8 coins ×
3 timeframes) spread over at least two minutes instead of arriving as a burst.

Nothing in the pure half touches ccxt, httpx, APScheduler, the database engine
or the wall clock, so close detection, due-boundary math, jitter and the
catch-up cap are unit-testable without a network. The I/O half takes an adapter
object and a bound ``AsyncConnection``, so its integration test needs no
exchange either.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.domain import require_utc, timeframe_to_timedelta, to_decimal, to_utc

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# D-01: wake this long after a bar boundary before asking for the closed bar.
# Measured publication latency is <= ~5 s on all three venues (Directive 1), so
# 60 s is a ~20x margin; D-02's retry-with-backoff covers anything slower.
POLL_GRACE_SECONDS = 60.0

# D-01 / plan check #4: per-pair jitter on top of the grace period. At 00:00 UTC
# all three timeframes close together; 120 s of spread turns the 72 simultaneous
# requests into ~0.6 req/s aggregate — trivial for every venue.
JITTER_MAX = 120.0

# D-03: restart catch-up is capped at ~200 bars (~8 days of 1h). The 30-day gap
# sweep deliberately looks further back (D-05), so the handoff has no blind spot.
catch_up_limit = 200

# D-01: fetch exactly the last two bars — the closed bar plus the still-forming
# successor that proves the boundary has passed on the exchange's own clock.
FETCH_BARS = 2

# The Phase 1 write gate, verbatim from app/ingest/backfill.py (same parameters).
# This is the only statement in this module that writes a candle.
UPSERT_SQL = """
SELECT public.upsert_closed(
    :exchange, :instrument, :timeframe, :open_time,
    :open, :high, :low, :close, :volume
)
"""


class PollAdapter(Protocol):
    """The adapter seam ``poll_one_pair`` needs — no ccxt import in this module."""

    def fetch_page(
        self, native_symbol: str, timeframe: str, since_ms: int, limit: int
    ) -> list[list]:
        """Return one page of raw OHLCV rows, ascending by ``open_time``."""
        ...


@dataclass(frozen=True)
class PollResult:
    """One pair's poll outcome; ``open_time`` is ``None`` when nothing was closed."""

    exchange: str
    instrument: str
    timeframe: str
    open_time: datetime | None
    written: bool


def timeframe_ms(timeframe: str) -> int:
    """Bar duration in integer milliseconds; an unknown timeframe raises ``ValueError``.

    Delegates to ``app.domain.timeframe_to_timedelta`` so the bar length can never
    silently default (the SQL NULL-interval trap, Pitfall 1).
    """
    return timeframe_to_timedelta(timeframe) // timedelta(milliseconds=1)


def _epoch_ms(dt: datetime) -> int:
    """Convert an aware UTC datetime to integer epoch milliseconds (no float math)."""
    return (require_utc(dt) - _EPOCH) // timedelta(milliseconds=1)


def _ascending_unique(rows: list[list]) -> list[list]:
    """Sort rows ascending by ``open_time`` and drop duplicate timestamps.

    ``adapters.normalize_rows`` already normalises every page, but a newest-first
    or duplicated row must never be able to change which bar is selected
    (T-03-01b). For a duplicated timestamp the last row wins — the venue's latest
    answer for that slot.
    """
    by_open = {row[0]: row for row in rows}
    return [by_open[key] for key in sorted(by_open)]


def select_closed_bar(rows: list[list], tf_ms: int, now_ms: int) -> list | None:
    """Return the newest *closed* bar in ``rows``, or ``None`` when there is none.

    ``rows`` are ``[open_time_ms, open, high, low, close, volume]``. Walking from
    the newest row:

    * a bar whose ``open_time + tf_ms > now_ms`` is still forming — dropped before
      it can reach ``upsert_closed`` (D-03, the client-side backstop);
    * the newest bar that survives is returned. When its successor is present at
      ``open_time + tf_ms`` that row is the exchange's own clock confirmation
      (D-04); a *quiet* bar has no successor (no trades in the next interval) and
      is still legitimately closed — the sweep owns verification.

    An empty page, or a page of only forming bars, returns ``None``: a single
    empty OHLCV response is a normal retry, never an alert (Directive 5).
    """
    if tf_ms <= 0:
        raise ValueError(f"tf_ms must be positive, got {tf_ms!r}")
    for bar in reversed(_ascending_unique(rows)):
        if bar[0] + tf_ms > now_ms:
            continue  # still forming: its close is in the future
        return bar
    return None


def next_boundary_after(now: datetime, timeframe: str) -> datetime:
    """First bar boundary strictly after ``now`` (UTC-aligned, D-01).

    Boundaries are epoch-aligned multiples of the bar length; because the epoch
    is a UTC midnight and 1h/4h/1d all divide a day, every boundary lands on a
    UTC instant on all three venues (Directive 1). ``now`` exactly on a boundary
    returns the *next* one, so a tick always targets a boundary not yet closed.
    """
    tf_us = timeframe_to_timedelta(timeframe) // timedelta(microseconds=1)
    elapsed_us = (require_utc(now) - _EPOCH) // timedelta(microseconds=1)
    return _EPOCH + timedelta(microseconds=(elapsed_us // tf_us + 1) * tf_us)


def poll_tick(now: datetime, timeframe: str) -> datetime:
    """The instant to wake and poll ``timeframe``: next boundary + grace (D-01)."""
    return next_boundary_after(now, timeframe) + timedelta(seconds=POLL_GRACE_SECONDS)


def poll_delay_seconds(rng: random.Random) -> float:
    """Per-pair delay before a poll: ``60 + uniform(0, JITTER_MAX)`` seconds.

    The floor guarantees the exchange has published the closed bar; the jitter
    spreads the requests that share a boundary so the 00:00 UTC spike is not a
    burst (D-01, plan check #4). ``rng`` is injected so the distribution is
    testable without a real clock.
    """
    return POLL_GRACE_SECONDS + rng.uniform(0.0, JITTER_MAX)


def plan_catch_up_since(
    last_stored_open_ms: int,
    tf_ms: int,
    cap: int = catch_up_limit,
    *,
    now_ms: int | None = None,
) -> int:
    """First ``open_time`` a restarted pair should request (D-03).

    Resume one full interval past the last stored bar — never ``+1``, which would
    re-fetch the stored bar on every catch-up pass (the pagination Pitfall 2).

    ``cap`` bounds the window to ``cap`` bars. When ``now_ms`` is supplied and the
    pair is further behind than that, the resume point is clamped to the first
    boundary ``cap`` bars before now, and the older hole is left to the 30-day gap
    sweep (D-05) rather than becoming a multi-week re-fetch after every restart.
    Without ``now_ms`` the caller can only resume from the stored bar and must
    pass ``cap`` as the fetch limit.
    """
    if tf_ms <= 0:
        raise ValueError(f"tf_ms must be positive, got {tf_ms!r}")
    if cap <= 0:
        raise ValueError(f"cap must be positive, got {cap!r}")
    resume = int(last_stored_open_ms) + int(tf_ms)
    if now_ms is None:
        return resume
    floor = (int(now_ms) // int(tf_ms) - int(cap)) * int(tf_ms)
    return max(resume, floor)


async def poll_one_pair(
    adapter: PollAdapter,
    conn: AsyncConnection,
    *,
    exchange: str,
    instrument: str,
    timeframe: str,
    native_symbol: str,
    now: datetime,
) -> PollResult:
    """Fetch the last two bars of ``timeframe``, keep the closed one, write it.

    The write is the Phase 1 gate and nothing else: ``SELECT public.upsert_closed
    (...)`` on the caller's ingest-role connection. The caller owns the
    transaction (``async with engine.begin() as conn``), so one poll tick is one
    atomic write; ``upsert_closed`` returns ``False`` for an already-stored bar,
    which keeps a re-poll idempotent (D-03).

    No retry here: exchange backoff lives in ``adapters.call_with_retry`` and is
    applied by the host loop around this call (plan 09), so a transient failure
    is retried with the venue's own pacing rather than twice.
    """
    tf_ms = timeframe_ms(timeframe)
    now_ms = _epoch_ms(now)
    # The window is the forming bar and its predecessor: the newest REST row is
    # still open, so the closed bar is the one just before it (D-01).
    forming_open_ms = (now_ms // tf_ms) * tf_ms
    since_ms = forming_open_ms - tf_ms

    rows = adapter.fetch_page(native_symbol, timeframe, since_ms, FETCH_BARS)
    bar = select_closed_bar(rows, tf_ms, now_ms)
    if bar is None:
        return PollResult(exchange, instrument, timeframe, None, False)

    params = {
        "exchange": exchange,
        "instrument": instrument,
        "timeframe": timeframe,
        "open_time": to_utc(bar[0]),
        "open": to_decimal(bar[1]),
        "high": to_decimal(bar[2]),
        "low": to_decimal(bar[3]),
        "close": to_decimal(bar[4]),
        "volume": to_decimal(bar[5]),
    }
    written = bool((await conn.execute(text(UPSERT_SQL), params)).scalar_one())
    return PollResult(exchange, instrument, timeframe, to_utc(bar[0]), written)
