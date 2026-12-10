"""Historical backfill — paginate an exchange and write per row via upsert_closed.

**D-01: the only candle write path.** Every bar is written with
``SELECT public.upsert_closed(...)`` on the ingest engine. There is no INSERT,
no COPY, no staging table and no bulk helper — the ingest role's EXECUTE-only
grant is the entire permission set this module relies on.

**Rejection fallback.** One transaction per page keeps the write fast; if that
transaction is rejected (a bad bar fails the closed / alignment / CHECK
guards), the same page is retried one-transaction-per-row so the good bars
still land. Every rejected bar is logged with its SQLSTATE and ``open_time``
and counted in ``PairResult.rows_rejected`` — a rejected row is never silently
skipped, and privileges are never widened to "fix" it.

**Pitfall 3: the forming bar.** REST always returns the still-open candle as
the newest row; it is dropped client-side (``open_time + tf_ms > now``) before
the write so a page of good bars is never rolled back by a 23514 rejection.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.domain import require_utc, timeframe_to_timedelta, to_decimal, to_utc
from app.ingest.adapters import VenueAdapter
from app.ingest.paginate import advance, is_done, plan_next

logger = logging.getLogger(__name__)

# D-02: default history depth is a fixed two years.
DEFAULT_HISTORY_DAYS = 730

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# The Phase 1 write gate, verbatim from app/cli.py (same bound parameters).
UPSERT_SQL = """
SELECT public.upsert_closed(
    :exchange, :instrument, :timeframe, :open_time,
    :open, :high, :low, :close, :volume
)
"""


class BackfillAborted(RuntimeError):
    """Raised when a runaway backfill trips the page cap or wall-clock ceiling."""


@dataclass(frozen=True)
class PairResult:
    """One pair's outcome: bars seen, new rows written, rejected and covered."""

    exchange: str
    instrument: str
    timeframe: str
    rows_seen: int
    rows_written: int
    rows_rejected: int
    first_bar: datetime | None
    last_bar: datetime | None


def _epoch_ms(dt: datetime) -> int:
    """Convert an aware UTC datetime to integer epoch milliseconds."""
    return (require_utc(dt) - _EPOCH) // timedelta(milliseconds=1)


def _now_ms() -> int:
    return _epoch_ms(datetime.now(UTC))


def _sqlstate(exc: DBAPIError) -> str | None:
    return getattr(getattr(exc, "orig", None), "sqlstate", None)


async def _write_page(engine: AsyncEngine, params: list[dict]) -> tuple[int, int]:
    """Write one page in a single transaction; fall back to one row per txn.

    Returns ``(rows_written, rows_rejected)``. A page-level rejection is retried
    row-by-row so one bad bar cannot discard the good bars around it.
    """
    written = 0
    try:
        async with engine.begin() as conn:
            for params_row in params:
                if (await conn.execute(text(UPSERT_SQL), params_row)).scalar_one():
                    written += 1
        return written, 0
    except DBAPIError as exc:
        logger.warning(
            "page write rejected (sqlstate=%s); retrying %d rows one-per-transaction: %s",
            _sqlstate(exc),
            len(params),
            getattr(exc, "orig", exc),
        )

    written = 0
    rejected = 0
    for params_row in params:
        try:
            async with engine.begin() as conn:
                if (await conn.execute(text(UPSERT_SQL), params_row)).scalar_one():
                    written += 1
        except DBAPIError as exc:
            rejected += 1
            logger.warning(
                "rejected candle exchange=%s instrument=%s timeframe=%s "
                "open_time=%s sqlstate=%s",
                params_row["exchange"],
                params_row["instrument"],
                params_row["timeframe"],
                params_row["open_time"].isoformat(),
                _sqlstate(exc),
            )
    return written, rejected


async def backfill_pair(
    engine: AsyncEngine,
    adapter: VenueAdapter,
    instrument: str,
    timeframe: str,
    since: datetime,
    until: datetime,
    *,
    page_cap: int = 400,
    wall_clock_seconds: int = 3600,
) -> PairResult:
    """Backfill one ``(venue, instrument, timeframe)`` pair page by page.

    Streams each page into the database inside its own transaction before the
    next fetch, so a pair's full history is never held in memory. Raises
    ``BackfillAborted`` when ``page_cap`` pages or ``wall_clock_seconds`` are
    exceeded, so a buggy loop cannot hammer an exchange.
    """
    tf_ms = timeframe_to_timedelta(timeframe) // timedelta(milliseconds=1)
    native = adapter.native_symbol(instrument)
    cursor_ms = _epoch_ms(since)
    until_ms = _epoch_ms(until)
    started = time.monotonic()

    rows_seen = 0
    rows_written = 0
    rows_rejected = 0
    first_bar: datetime | None = None
    last_bar: datetime | None = None
    pages = 0

    while cursor_ms < until_ms:
        if pages >= page_cap:
            raise BackfillAborted(
                f"{adapter.venue} {instrument} {timeframe}: page cap {page_cap} exceeded"
            )
        if time.monotonic() - started > wall_clock_seconds:
            raise BackfillAborted(
                f"{adapter.venue} {instrument} {timeframe}: wall clock "
                f"{wall_clock_seconds}s exceeded"
            )

        now_ms = _now_ms()
        _, limit = plan_next(cursor_ms, tf_ms, adapter.page_size, min(now_ms, until_ms))
        if limit == 0:
            break

        page = adapter.fetch_page(native, timeframe, cursor_ms, limit)
        pages += 1
        rows_seen += len(page)

        # Keep only closed bars inside the requested window: the newest REST row
        # is the still-forming candle (Pitfall 3), and nothing at/after until.
        rows = [
            row for row in page if row[0] + tf_ms <= now_ms and row[0] < until_ms
        ]
        if not rows:
            break

        params = [
            {
                "exchange": adapter.venue,
                "instrument": instrument,
                "timeframe": timeframe,
                "open_time": to_utc(row[0]),
                "open": to_decimal(row[1]),
                "high": to_decimal(row[2]),
                "low": to_decimal(row[3]),
                "close": to_decimal(row[4]),
                "volume": to_decimal(row[5]),
            }
            for row in rows
        ]

        page_written, page_rejected = await _write_page(engine, params)
        rows_written += page_written
        rows_rejected += page_rejected
        if first_bar is None:
            first_bar = params[0]["open_time"]
        last_bar = params[-1]["open_time"]

        print(
            f"{adapter.venue} {instrument} {timeframe}: page {pages} "
            f"rows={len(rows)} written={page_written} rejected={page_rejected} "
            f"last={last_bar.isoformat()}",
            flush=True,
        )

        cursor_ms = advance(rows[-1][0], tf_ms)
        if is_done(len(page), adapter.page_size):
            break

    return PairResult(
        exchange=adapter.venue,
        instrument=instrument,
        timeframe=timeframe,
        rows_seen=rows_seen,
        rows_written=rows_written,
        rows_rejected=rows_rejected,
        first_bar=first_bar,
        last_bar=last_bar,
    )


async def backfill(
    engine: AsyncEngine,
    adapters: dict[str, VenueAdapter],
    coins: list[str],
    timeframes: list[str],
    since: datetime,
    until: datetime,
) -> list[PairResult]:
    """Backfill every ``(coin, venue, timeframe)`` pair sequentially.

    Never runs pairs concurrently: one paced ccxt client per venue, one pair at
    a time, so the venue's rate limit is honoured by construction.
    """
    results: list[PairResult] = []
    for coin in coins:
        instrument = f"{coin}/USDT"
        for adapter in adapters.values():
            for timeframe in timeframes:
                results.append(
                    await backfill_pair(
                        engine, adapter, instrument, timeframe, since, until
                    )
                )
    return results
