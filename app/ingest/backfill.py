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
from app.ingest.adapters import VenueAdapter, call_with_retry, is_listed
from app.ingest.paginate import advance, is_done, plan_next

logger = logging.getLogger(__name__)

# D-02: default history depth is a fixed two years.
DEFAULT_HISTORY_DAYS = 730

# Runaway guards (RESEARCH Directive 3 / T-02-09). A correct pair needs at most
# 59 pages (OKX 1h); the cap is generous but finite, and the wall clock stops a
# slow-but-alive loop rather than letting it hammer the venue for hours.
MAX_PAGES_PER_PAIR = 400
MAX_WALL_CLOCK_SECONDS = 3600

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
    note: str | None = None


@dataclass(frozen=True)
class PairChecksum:
    """Deterministic digest of the stored rows for one ``(venue, instrument, tf)``."""

    exchange: str
    instrument: str
    timeframe: str
    bars: int
    first_bar: datetime | None
    last_bar: datetime | None
    digest: str | None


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


_BOUNDS_SQL = """
SELECT min(open_time), max(open_time)
FROM public.candles
WHERE exchange = :exchange
  AND instrument = :instrument
  AND timeframe = :timeframe
"""


async def _stored_bounds(
    engine: AsyncEngine, exchange: str, instrument: str, timeframe: str
) -> tuple[datetime | None, datetime | None]:
    """Read the true first/last stored bar for a pair (ingest role has SELECT)."""
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(_BOUNDS_SQL),
                {
                    "exchange": exchange,
                    "instrument": instrument,
                    "timeframe": timeframe,
                },
            )
        ).one()
    return row[0], row[1]


async def backfill_pair(
    engine: AsyncEngine,
    adapter: VenueAdapter,
    instrument: str,
    timeframe: str,
    since: datetime,
    until: datetime,
    *,
    page_cap: int = MAX_PAGES_PER_PAIR,
    wall_clock_seconds: int = MAX_WALL_CLOCK_SECONDS,
    resume: bool = True,
) -> PairResult:
    """Backfill one ``(venue, instrument, timeframe)`` pair page by page.

    Streams each page into the database inside its own transaction before the
    next fetch, so a pair's full history is never held in memory. Raises
    ``BackfillAborted`` when ``page_cap`` pages or ``wall_clock_seconds`` are
    exceeded, so a buggy loop cannot hammer an exchange.

    Resume: a pair whose stored history begins at the requested window start
    continues from its last stored bar (``last_bar + timeframe``), so a run that
    failed halfway re-fetches only the tail and keeps everything it already
    stored. A pair whose earliest stored bar is later than the window (a young
    listing, or stale tracer rows) is re-requested from ``since`` so the missing
    earlier history is actually fetched. Pass ``resume=False`` to always replay
    the whole window (used to prove the append-only write path).
    """
    tf_ms = timeframe_to_timedelta(timeframe) // timedelta(milliseconds=1)
    native = adapter.native_symbol(instrument)
    since_ms = _epoch_ms(since)
    until_ms = _epoch_ms(until)
    cursor_ms = since_ms
    started = time.monotonic()

    stored_first, stored_last = await _stored_bounds(
        engine, adapter.venue, instrument, timeframe
    )
    if (
        resume
        and stored_first is not None
        and stored_last is not None
        and _epoch_ms(stored_first) <= since_ms + tf_ms
    ):
        cursor_ms = max(since_ms, min(_epoch_ms(stored_last) + tf_ms, until_ms))

    rows_seen = 0
    rows_written = 0
    rows_rejected = 0
    pages = 0
    stop_reason: str | None = None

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

        page = call_with_retry(
            lambda since=cursor_ms, cap=limit: adapter.fetch_page(
                native, timeframe, since, cap
            )
        )
        pages += 1
        rows_seen += len(page)

        # Keep only closed bars inside the requested window: the newest REST row
        # is the still-forming candle (Pitfall 3), and nothing at/after until.
        rows = [
            row for row in page if row[0] + tf_ms <= now_ms and row[0] < until_ms
        ]
        if not rows:
            # Ending the pair is normal only when the venue returned nothing. A
            # page of bars that was entirely filtered means history is truncated
            # here, so it is reported: a silent break reads as "history complete".
            if page:
                stop_reason = (
                    f"stopped: page {pages} fully filtered "
                    f"({len(page)} row(s) returned, none writable)"
                )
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

        print(
            f"{adapter.venue} {instrument} {timeframe}: page {pages} "
            f"rows={len(rows)} written={page_written} rejected={page_rejected} "
            f"last={rows[-1][0]}",
            flush=True,
        )

        cursor_ms = advance(rows[-1][0], tf_ms)
        if is_done(len(page), adapter.page_size):
            break

    # Report the *stored* coverage, not the in-flight page: a resumed run that
    # wrote nothing this pass still reports the true first/last bar.
    first_bar, last_bar = await _stored_bounds(
        engine, adapter.venue, instrument, timeframe
    )
    return PairResult(
        exchange=adapter.venue,
        instrument=instrument,
        timeframe=timeframe,
        rows_seen=rows_seen,
        rows_written=rows_written,
        rows_rejected=rows_rejected,
        first_bar=first_bar,
        last_bar=last_bar,
        note=stop_reason,
    )


async def backfill(
    engine: AsyncEngine,
    adapters: dict[str, VenueAdapter],
    coins: list[str],
    timeframes: list[str],
    since: datetime,
    until: datetime,
    *,
    resume: bool = True,
) -> list[PairResult]:
    """Backfill every ``(coin, venue, timeframe)`` pair sequentially.

    Never runs pairs concurrently: one paced ccxt client per venue, one pair at
    a time, so the venue's rate limit is honoured by construction. A venue the
    coin is not listed on is recorded as ``not listed`` and skipped — never a
    missing-data error and never an aborted sweep.

    ``resume=False`` replays every pair from ``since`` (the ``--full`` repair
    path): it re-fetches stored history through the append-only write path, so a
    hole left in the middle of a pair's history is filled without rewriting it.
    """
    results: list[PairResult] = []
    for coin in coins:
        instrument = f"{coin}/USDT"
        for adapter in adapters.values():
            if not is_listed(adapter, instrument):
                print(
                    f"{adapter.venue} {instrument}: not listed on venue — skipped",
                    flush=True,
                )
                for timeframe in timeframes:
                    results.append(
                        PairResult(
                            exchange=adapter.venue,
                            instrument=instrument,
                            timeframe=timeframe,
                            rows_seen=0,
                            rows_written=0,
                            rows_rejected=0,
                            first_bar=None,
                            last_bar=None,
                            note="not listed",
                        )
                    )
                continue
            for timeframe in timeframes:
                try:
                    results.append(
                        await backfill_pair(
                            engine,
                            adapter,
                            instrument,
                            timeframe,
                            since,
                            until,
                            resume=resume,
                        )
                    )
                except BackfillAborted:
                    # A runaway guard means the loop is misbehaving: stop the
                    # whole sweep loudly rather than hiding it per pair.
                    raise
                except Exception as exc:  # noqa: BLE001 - isolate one pair
                    # One unreachable venue or exhausted retry budget must not
                    # throw away the pairs that already succeeded. Record what
                    # is stored, report the failure, and keep sweeping.
                    try:
                        stored_first, stored_last = await _stored_bounds(
                            engine, adapter.venue, instrument, timeframe
                        )
                    except Exception:  # noqa: BLE001 - reporting must not abort
                        stored_first, stored_last = None, None
                    print(
                        f"{adapter.venue} {instrument} {timeframe}: FAILED after "
                        f"retries: {exc!r}",
                        flush=True,
                    )
                    results.append(
                        PairResult(
                            exchange=adapter.venue,
                            instrument=instrument,
                            timeframe=timeframe,
                            rows_seen=0,
                            rows_written=0,
                            rows_rejected=0,
                            first_bar=stored_first,
                            last_bar=stored_last,
                            note=f"failed: {exc!r}",
                        )
                    )
    return results


# Deterministic digest over stored rows (RESEARCH E5). ``numeric::text`` is
# canonical in Postgres, so the digest is stable across runs and sessions; the
# ORDER BY inside string_agg makes it independent of physical row order.
CHECKSUMS_SQL = """
SELECT exchange,
       instrument,
       timeframe,
       count(*)                AS bars,
       min(open_time)          AS first_bar,
       max(open_time)          AS last_bar,
       md5(string_agg(
           concat_ws('|', open_time::text, open::text, high::text,
                          low::text, close::text, volume::text),
           ',' ORDER BY open_time)) AS digest
FROM public.candles
GROUP BY exchange, instrument, timeframe
ORDER BY exchange, instrument, timeframe
"""


async def checksums(engine: AsyncEngine) -> list[PairChecksum]:
    """Return the per-pair digest table computed from stored rows only.

    This is the idempotency proof (DATA-03): two runs over the same window must
    produce identical digests and zero duplicate rows. It is read-only and
    runs on the app role (SELECT + EXECUTE ``timeframe_interval``).
    """
    async with engine.connect() as conn:
        rows = (await conn.execute(text(CHECKSUMS_SQL))).all()
    return [
        PairChecksum(
            exchange=row[0],
            instrument=row[1],
            timeframe=row[2],
            bars=row[3],
            first_bar=row[4],
            last_bar=row[5],
            digest=row[6],
        )
        for row in rows
    ]
