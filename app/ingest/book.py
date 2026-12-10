"""Labelled order-book spread snapshot (D-12, T-02-16).

The spread is **not** a candle field: no exchange publishes a bid/ask in its
OHLCV rows, so it can only be sampled live. This module takes several
``fetch_order_book(limit=5)`` readings, computes the top-of-book spread in basis
points for each, and reports the **median** with the reading count and capture
date — never a single instantaneous quote dressed up as a durable property.

Two guards are non-negotiable (D-12 / T-02-16):

* an empty, one-sided or crossed book has **no** meaningful spread and yields
  ``None`` — it is reported as ``n/a`` and can never masquerade as a ``0`` bps
  spread that would wrongly pass the spread cap;
* a reading that fails is simply skipped; if every reading fails the snapshot is
  ``None`` with ``samples == 0``. A number is never invented from a failed call.

The default run takes its readings in one burst, so the report labels it
honestly as ``median of N (same burst)``; a caller may space the readings across
the day with ``spacing_seconds`` to approximate D-12's "different times of day".
"""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.domain import to_decimal
from app.ingest.adapters import call_with_retry

__all__ = ["SpreadSnapshot", "fetch_spread_snapshot", "spread_bps_from_book"]

_BPS_SCALE = Decimal("10000")
_BPS_QUANTUM = Decimal("0.0001")


@dataclass(frozen=True)
class SpreadSnapshot:
    """A labelled, median-of-N order-book spread reading for one instrument.

    ``spread_bps`` is ``None`` when no valid reading succeeded; ``samples`` is
    the number of readings that *did* succeed (never the requested count), so a
    thin snapshot is visible in the report.
    """

    instrument: str
    exchange: str
    spread_bps: Decimal | None
    samples: int
    captured_at: date


def spread_bps_from_book(bid: Decimal, ask: Decimal) -> Decimal | None:
    """Top-of-book spread in basis points, or ``None`` for a degraded book.

    ``spread_bps = (ask - bid) / mid * 10_000`` with ``mid = (ask + bid) / 2``.
    Returns ``None`` (never ``0``) when the bid or ask is non-positive or the
    book is crossed (``ask < bid``) — a zero-width book cannot pass the spread
    cap by accident (D-12).
    """
    b = to_decimal(bid)
    a = to_decimal(ask)
    if b <= 0 or a <= 0 or a < b:
        return None
    mid = (a + b) / Decimal(2)
    if mid <= 0:  # pragma: no cover - unreachable while bid,ask > 0
        return None
    return (a - b) / mid * _BPS_SCALE


async def fetch_spread_snapshot(
    adapter,
    instrument: str,
    samples: int = 5,
    spacing_seconds: float = 0.0,
) -> SpreadSnapshot:
    """Read the order book ``samples`` times and return the median spread.

    Each reading is a ``fetch_order_book(native, limit=5)`` call wrapped in
    :func:`~app.ingest.adapters.call_with_retry` (transient transport errors and
    rate limits back off; other errors surface immediately and are treated as a
    single failed reading). The top-of-book ``(bid0, ask0)`` is converted with
    :func:`spread_bps_from_book`; an empty, crossed or failed book contributes no
    reading. The result is the ``statistics.median`` of the successful readings,
    or ``None`` when none succeeded. ``captured_at`` is today's UTC date.
    """
    native = adapter.native_symbol(instrument)
    readings: list[Decimal] = []
    attempts = max(int(samples), 0)

    for index in range(attempts):
        if index and spacing_seconds > 0:
            time.sleep(spacing_seconds)
        try:
            book = call_with_retry(lambda: adapter.client.fetch_order_book(native, limit=5))
        except Exception:  # noqa: BLE001 - a failed reading is skipped, never faked
            continue

        bids = (book or {}).get("bids") or []
        asks = (book or {}).get("asks") or []
        if not bids or not asks:
            continue  # empty or one-sided book -> no meaningful spread

        spread = spread_bps_from_book(bids[0][0], asks[0][0])
        if spread is not None:
            readings.append(spread)

    median = (
        statistics.median(readings).quantize(_BPS_QUANTUM, rounding=ROUND_HALF_UP)
        if readings
        else None
    )
    return SpreadSnapshot(
        instrument=instrument,
        exchange=getattr(adapter, "venue", ""),
        spread_bps=median,
        samples=len(readings),
        captured_at=date.today(),
    )
