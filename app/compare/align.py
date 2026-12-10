"""Exact-instant cross-exchange alignment (D-09, T-02-14).

Bars from different venues are joined on the exact ``open_time`` instant — never
a date string — because the Phase 1 guard already rejects unaligned rows, so an
instant join is safe. This module only *groups* bars and reports which venues
are missing; it never does price maths and never fills or blends across venues.
A missing bar is a gap flag, not a disagreement.
"""
from __future__ import annotations

from collections import namedtuple
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.domain import require_utc, to_decimal

__all__ = ["AlignedBar", "BarRow", "align_rows", "classify_availability"]

# A stored candle row: exchange, instrument, timeframe, open_time, open, high,
# low, close. Field indices mirror this order for plain-tuple rows.
BarRow = namedtuple(
    "BarRow",
    "exchange instrument timeframe open_time open high low close",
)

_FIELDS = ("exchange", "instrument", "timeframe", "open_time", "open", "high", "low", "close")


@dataclass(frozen=True)
class AlignedBar:
    """One ``(instrument, timeframe, open_time)`` with each present venue's OHLC."""

    instrument: str
    timeframe: str
    open_time: datetime
    prices: dict[str, tuple[Decimal, Decimal, Decimal, Decimal]]  # venue -> (o, h, l, c)


def _get(row: object, index: int, name: str) -> object:
    """Read a field from an attribute-style or plain-tuple row."""
    if hasattr(row, name):
        return getattr(row, name)
    return row[index]  # type: ignore[index]


def align_rows(rows: list[object], venues: tuple[str, ...]) -> list[AlignedBar]:
    """Pivot rows into :class:`AlignedBar`s keyed on the exact ``open_time``.

    Only the supplied ``venues`` are kept. Output is sorted ascending by
    ``(open_time, instrument, timeframe)`` so two calls with the same rows in a
    different insertion order return the identical alignment. Duplicate
    ``(venue, open_time)`` rows raise — the candle PK makes them impossible, so
    a duplicate signals a bad read rather than silently picking one.
    """
    expected = set(venues)
    buckets: dict[tuple[str, str, datetime], dict[str, tuple[Decimal, ...]]] = {}

    for row in rows:
        exchange = str(_get(row, 0, "exchange"))
        if exchange not in expected:
            continue
        instrument = str(_get(row, 1, "instrument"))
        timeframe = str(_get(row, 2, "timeframe"))
        open_time = require_utc(_get(row, 3, "open_time"))
        key = (instrument, timeframe, open_time)

        prices = (
            to_decimal(_get(row, 4, "open")),
            to_decimal(_get(row, 5, "high")),
            to_decimal(_get(row, 6, "low")),
            to_decimal(_get(row, 7, "close")),
        )
        bucket = buckets.setdefault(key, {})
        if exchange in bucket:
            raise ValueError(
                f"duplicate {exchange} bar at {open_time.isoformat()} "
                f"for {instrument} {timeframe}"
            )
        bucket[exchange] = prices

    aligned = [
        AlignedBar(instrument=instrument, timeframe=timeframe, open_time=open_time, prices=prices)
        for (instrument, timeframe, open_time), prices in buckets.items()
    ]
    aligned.sort(key=lambda bar: (bar.open_time, bar.instrument, bar.timeframe))
    return aligned


def classify_availability(
    aligned: AlignedBar, venues: tuple[str, ...]
) -> tuple[str, ...]:
    """Return the venues whose bar is missing (``gap:<exchange>`` material).

    Order follows ``venues`` so the result is deterministic. No price maths here.
    """
    return tuple(venue for venue in venues if venue not in aligned.prices)
