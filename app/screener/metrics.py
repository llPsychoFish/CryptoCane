"""Screener metrics derived only from stored rows (D-04, D-11, P4).

Every number in this module is computed from ``public.candles`` — never from an
in-flight fetch buffer. Completeness and history are deliberately reported as
two separate facts so a short history (e.g. 400 days at 100%) is never confused
with a gappy one: ``expected_bars`` is derived from the *observed* first/last
bar, not from the requested window.

The arithmetic is pure and unit-testable without a database. The only I/O is
:func:`load_completeness`, a single parameter-bound aggregate read through an
app-role engine (``SELECT`` + ``timeframe_interval`` only).
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.domain import require_utc, timeframe_to_timedelta, to_decimal

__all__ = [
    "COMPLETENESS_SQL",
    "Completeness",
    "completeness_from_bounds",
    "empty_completeness",
    "load_completeness",
    "median_spread_bps",
    "sum_quote_volume",
]

_PCT_QUANTUM = Decimal("0.01")
_BPS_QUANTUM = Decimal("0.0001")
_BPS_SCALE = Decimal("10000")

# One parameter-bound aggregate: group by the natural candle key. ``:instrument``
# is a bound parameter and a NULL value disables the filter, so the same
# statement serves "all coins" and "one coin" without string building.
COMPLETENESS_SQL = """
SELECT exchange,
       instrument,
       timeframe,
       count(*)       AS bars,
       min(open_time) AS first_bar,
       max(open_time) AS last_bar
FROM public.candles
WHERE (CAST(:instrument AS text) IS NULL OR instrument = CAST(:instrument AS text))
GROUP BY exchange, instrument, timeframe
ORDER BY exchange, instrument, timeframe
"""


@dataclass(frozen=True)
class Completeness:
    """Per ``(exchange, instrument, timeframe)`` completeness and history.

    ``history_days`` and ``completeness_pct`` are independent facts: a coin can
    be 100% complete over a 400-day span and still fail the >=1-year rule.
    """

    exchange: str
    instrument: str
    timeframe: str
    bars: int
    first_bar: datetime
    last_bar: datetime
    expected_bars: int
    completeness_pct: Decimal
    history_days: int


def completeness_from_bounds(
    bars: int,
    first_bar: datetime,
    last_bar: datetime,
    timeframe: str,
    *,
    exchange: str = "",
    instrument: str = "",
) -> Completeness:
    """Build a :class:`Completeness` from observed bar bounds.

    ``expected_bars = floor((last_bar - first_bar) / tf) + 1`` using integer
    ``timedelta`` floor division (never float division). A single bar is 100%
    complete (span 0 -> one expected bar). ``history_days`` is reported
    separately from ``completeness_pct`` so a short history never masquerades as
    a gappy one.
    """
    interval = timeframe_to_timedelta(timeframe)  # raises on unknown timeframe
    first = require_utc(first_bar)
    last = require_utc(last_bar)
    safe_bars = max(int(bars), 0)

    span = last - first
    if span <= timedelta(0):
        expected_bars = 1
    else:
        expected_bars = int(span // interval) + 1

    completeness_pct = (Decimal(safe_bars) / Decimal(expected_bars) * Decimal(100)).quantize(
        _PCT_QUANTUM, rounding=ROUND_HALF_UP
    )
    history_days = max(span.days, 0)

    return Completeness(
        exchange=exchange,
        instrument=instrument,
        timeframe=timeframe,
        bars=safe_bars,
        first_bar=first,
        last_bar=last,
        expected_bars=expected_bars,
        completeness_pct=completeness_pct,
        history_days=history_days,
    )


def empty_completeness(exchange: str, instrument: str, timeframe: str) -> Completeness:
    """A defined zero-bar result for an empty input — never raises."""
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    return Completeness(
        exchange=exchange,
        instrument=instrument,
        timeframe=timeframe,
        bars=0,
        first_bar=epoch,
        last_bar=epoch,
        expected_bars=0,
        completeness_pct=Decimal("0.00"),
        history_days=0,
    )


async def load_completeness(
    engine: AsyncEngine, instrument: str | None = None
) -> list[Completeness]:
    """Read completeness for every stored series (optionally one instrument).

    Runs one parameter-bound aggregate over ``public.candles``. An empty table
    returns ``[]`` — never an exception.
    """
    params = {"instrument": instrument}
    async with engine.connect() as conn:
        rows = (await conn.execute(text(COMPLETENESS_SQL), params)).all()

    return [
        completeness_from_bounds(
            int(bars),
            first_bar,
            last_bar,
            timeframe,
            exchange=exchange,
            instrument=instrument_name,
        )
        for exchange, instrument_name, timeframe, bars, first_bar, last_bar in rows
    ]


def sum_quote_volume(raw_rows: list[list], index: int, drop_forming: bool = True) -> Decimal:
    """Sum the quote-volume column at ``index`` across raw kline rows.

    The forming (newest) bar is dropped by default: it is still changing and
    would make the total non-reproducible. ``index`` is supplied per venue by the
    adapter (ccxt's unified rows discard it), so this reads exactly that column.
    """
    rows = raw_rows[:-1] if drop_forming else raw_rows
    total = Decimal(0)
    for row in rows:
        total += to_decimal(row[index])
    return total


def median_spread_bps(books: list[tuple[Decimal, Decimal]]) -> Decimal | None:
    """Median order-book spread in basis points, or ``None`` for bad input.

    Each entry is ``(bid, ask)``; the spread is ``(ask - bid) / mid * 10_000``.
    An empty list, or any book with a non-positive bid/ask or ``ask < bid``,
    yields ``None`` — never ``0`` (a zero spread would wrongly pass the cap,
    D-12).
    """
    if not books:
        return None

    spreads: list[Decimal] = []
    for bid, ask in books:
        b = to_decimal(bid)
        a = to_decimal(ask)
        if b <= 0 or a <= 0 or a < b:
            return None
        mid = (a + b) / Decimal(2)
        if mid <= 0:
            return None
        spreads.append((a - b) / mid * _BPS_SCALE)

    return statistics.median(spreads).quantize(_BPS_QUANTUM, rounding=ROUND_HALF_UP)
