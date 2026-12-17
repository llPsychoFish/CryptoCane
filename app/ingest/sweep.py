"""Gap sweep — DB-only expected-bar grid, D-07 classification, bounded repair (D-05/D-06/D-08/D-09).

**D-05: clean sweep = DB query only.** ``GAP_SQL`` computes the expected bar grid
over the lookback window for every stored ``(exchange, instrument, timeframe)``
series with one parameter-bound ``generate_series`` anti-join. When nothing is
missing, no exchange is contacted: the sweep returns ``[]`` and the repair loop
never fetches. An exchange request happens only for a hole that actually exists.

**D-09: never interpolate or fill.** A missing slot is repaired only by fetching
the real bar from the venue and writing it through the Phase 1 write gate,
``public.upsert_closed``. There is no interpolation, synthesis or forward-fill
path in this module; an unrecoverable hole stays missing and visible.

**D-06: bounded retries, record once.** Each hole is attempted a bounded number
of times with growing delay. After the cap it is recorded once in
``public.repair_log`` through the ``record_repair`` SECURITY DEFINER writer and
skipped on later passes — never hammered every cycle. The retry seam reuses
``adapters.call_with_retry`` inside ``asyncio.to_thread`` (no blocking ccxt or
sleep on the event loop, no second retry helper).

**D-07: outage vs gap.** ``classify`` is pure: a missing slot shared by every
pair of one venue at one timeframe is a ``VenueWideOutage``; a slot missing on
only some pairs (or one venue while the others have it) is an ``ExchangeSideGap``.
Neither branch synthesizes a bar.

**D-08: read-only audit.** ``audit_gaps`` drives the same ``GAP_SQL`` over a
2-year window without fetching or writing anything. The CLI subcommand lands in
a later plan.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.domain import require_utc, timeframe_to_timedelta, to_decimal, to_utc
from app.ingest.adapters import call_with_retry
from app.ingest.poller import catch_up_limit

logger = logging.getLogger(__name__)

# D-05: the 30-day lookback deliberately exceeds the ~200-bar restart catch-up
# cap at the finest timeframe (1h): 30 * 24 = 720 bars > 200, so no hole falls
# between catch-up and sweep. At 4h/1d the 200-bar cap already spans longer than
# 30 days, so only the 1h case needs the assertion.
LOOKBACK_DAYS = 30
assert LOOKBACK_DAYS * 24 > catch_up_limit

# D-08: the on-demand/daily read-only audit covers two years.
AUDIT_LOOKBACK_DAYS = 730

# D-06: bounded attempts per unrepairable slot, with growing delay between
# attempts (exponential: backoff, 2*backoff, ...). Agent-discretion constants.
MAX_REPAIR_ATTEMPTS = 3
REPAIR_BACKOFF = 2.0

# D-06/D-07: the two repair_log kinds (mirrors the migration 0009 CHECK).
REPAIR_KINDS = ("venue_wide_outage", "exchange_side_gap")

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# One parameter-bound statement serves both the single-pair and all-pairs sweep
# (and the 2-year audit): a NULL bound filter disables that predicate. The grid
# is aligned to the epoch via date_bin and the still-forming newest slot is
# excluded before the anti-join — a partial candle is never an expected hole.
GAP_SQL = """
WITH series AS (
    SELECT DISTINCT exchange, instrument, timeframe
    FROM public.candles
    WHERE (CAST(:exchange AS text) IS NULL OR exchange = CAST(:exchange AS text))
      AND (CAST(:instrument AS text) IS NULL OR instrument = CAST(:instrument AS text))
      AND (CAST(:timeframe AS text) IS NULL OR timeframe = CAST(:timeframe AS text))
),
expected AS (
    SELECT s.exchange,
           s.instrument,
           s.timeframe,
           g.open_time
    FROM series s
    CROSS JOIN LATERAL generate_series(
        date_bin(
            public.timeframe_interval(s.timeframe),
            CAST(:window_start AS timestamptz),
            TIMESTAMPTZ '1970-01-01 00:00:00+00'
        ),
        CAST(:window_end AS timestamptz),
        public.timeframe_interval(s.timeframe)
    ) AS g(open_time)
    WHERE g.open_time + public.timeframe_interval(s.timeframe)
          <= CAST(:now AS timestamptz)
)
SELECT e.exchange, e.instrument, e.timeframe, e.open_time
FROM expected e
LEFT JOIN public.candles c
       ON c.exchange = e.exchange
      AND c.instrument = e.instrument
      AND c.timeframe = e.timeframe
      AND c.open_time = e.open_time
WHERE c.open_time IS NULL
ORDER BY e.open_time, e.exchange, e.instrument, e.timeframe
"""

# The Phase 1 write gate, verbatim from app/ingest/backfill.py (same parameters).
# This is the only statement in this module that writes a candle (D-01/D-09).
UPSERT_SQL = """
SELECT public.upsert_closed(
    :exchange, :instrument, :timeframe, :open_time,
    :open, :high, :low, :close, :volume
)
"""

# D-06/D-08: the definer writer (migration 0009) — parameters only, never f-strings.
RECORD_REPAIR_SQL = """
SELECT public.record_repair(
    :exchange, :instrument, :timeframe,
    :from_time, :to_time,
    :bars_repaired, :bars_still_missing, :kind
)
"""

# Unrepairable slots already recorded (bars_still_missing > 0) are skipped on
# later passes so a dead slot is never hammered every 5-minute cycle (D-06).
_UNREPAIRABLE_SQL = """
SELECT instrument, timeframe, from_time, to_time
FROM public.repair_log
WHERE exchange = :exchange
  AND bars_still_missing > 0
"""


class RepairAdapter(Protocol):
    """Adapter seam ``repair_gaps`` needs — no ccxt import in this module."""

    venue: str

    def native_symbol(self, instrument: str) -> str:
        """Map the canonical instrument to the venue's native symbol."""
        ...

    def fetch_page(
        self, native_symbol: str, timeframe: str, since_ms: int, limit: int
    ) -> list[list]:
        """Return one page of raw OHLCV rows, ascending by ``open_time``."""
        ...


@dataclass(frozen=True)
class Gap:
    """Expected-but-missing closed bar slot for one series."""

    exchange: str
    instrument: str
    timeframe: str
    open_time: datetime


@dataclass(frozen=True)
class VenueWideOutage:
    """A contiguous range of slots missing on every pair of one venue (D-07)."""

    exchange: str
    timeframe: str
    from_time: datetime
    to_time: datetime
    instruments: tuple[str, ...]
    bars_missing: int


@dataclass(frozen=True)
class ExchangeSideGap:
    """A contiguous range of slots missing on one pair only (D-07)."""

    exchange: str
    instrument: str
    timeframe: str
    from_time: datetime
    to_time: datetime
    bars_missing: int


@dataclass(frozen=True)
class RepairSummary:
    """Aggregate outcome of one bounded repair pass over a hole list."""

    exchange: str
    kind: str
    holes_seen: int
    bars_repaired: int
    bars_already_present: int
    bars_still_missing: int
    slots_recorded: int
    slots_skipped: int


RepairWriter = Callable[[dict[str, object]], Awaitable[int]]


def _epoch_ms(dt: datetime) -> int:
    """Convert an aware UTC datetime to integer epoch milliseconds."""
    return (require_utc(dt) - _EPOCH) // timedelta(milliseconds=1)


def _sqlstate(exc: DBAPIError) -> str | None:
    return getattr(getattr(exc, "orig", None), "sqlstate", None)


async def find_gaps(
    engine: AsyncEngine,
    *,
    exchange: str | None = None,
    instrument: str | None = None,
    timeframe: str | None = None,
    window_start: datetime,
    window_end: datetime,
    now: datetime | None = None,
) -> list[Gap]:
    """Return expected-but-missing closed slots, ascending by ``open_time``.

    Read-only: one parameter-bound ``GAP_SQL`` query on the given engine (app
    role needs SELECT on ``candles`` and EXECUTE on ``timeframe_interval`` only).
    ``window_end`` is capped at ``now`` and the still-forming slot is excluded
    from the expected grid, so a partial newest bar is never reported as a hole.
    An empty or inverted window returns ``[]`` without querying.
    """
    if timeframe is not None:
        timeframe_to_timedelta(timeframe)  # unknown timeframe raises ValueError
    start = require_utc(window_start)
    end = require_utc(window_end)
    now_dt = require_utc(now) if now is not None else datetime.now(UTC)
    if end > now_dt:
        end = now_dt
    if end <= start:
        return []

    params = {
        "exchange": exchange,
        "instrument": instrument,
        "timeframe": timeframe,
        "window_start": start,
        "window_end": end,
        "now": now_dt,
    }
    async with engine.connect() as conn:
        rows = (await conn.execute(text(GAP_SQL), params)).all()

    return [
        Gap(
            exchange=row[0],
            instrument=row[1],
            timeframe=row[2],
            open_time=row[3],
        )
        for row in rows
    ]


def _merge_contiguous_runs(
    slots: Iterable[datetime], timeframe: str
) -> list[tuple[datetime, datetime, int]]:
    """Merge sorted open times into contiguous ``(from, to, count)`` runs."""
    interval = timeframe_to_timedelta(timeframe)
    ordered = sorted(set(slots))
    if not ordered:
        return []
    runs: list[tuple[datetime, datetime, int]] = []
    run_start = run_prev = ordered[0]
    count = 1
    for open_time in ordered[1:]:
        if open_time == run_prev + interval:
            run_prev = open_time
            count += 1
            continue
        runs.append((run_start, run_prev, count))
        run_start = run_prev = open_time
        count = 1
    runs.append((run_start, run_prev, count))
    return runs


def classify(
    holes: Iterable[Gap], all_pairs_for_venue: Mapping[str, Iterable[str]]
) -> tuple[list[VenueWideOutage], list[ExchangeSideGap]]:
    """Classify missing slots per D-07 — pure, no I/O.

    A slot is a venue-wide outage when **every** pair tracked on the venue at
    that timeframe is missing it (the venue's ``all_pairs_for_venue`` set is
    non-empty and contained in the missing instruments). Any other hole is an
    exchange-side gap for its pair. Contiguous missing slots are merged into one
    range per ``(venue, [instrument,] timeframe)`` carrying the from–to range and
    the bar count. No branch creates or fills a candle.
    """
    missing_by_slot: dict[tuple[str, str, datetime], set[str]] = {}
    for hole in holes:
        timeframe_to_timedelta(hole.timeframe)
        key = (hole.exchange, hole.timeframe, require_utc(hole.open_time))
        missing_by_slot.setdefault(key, set()).add(hole.instrument)

    venue_wide_slots: dict[tuple[str, str], list[tuple[datetime, set[str]]]] = {}
    exchange_side_slots: dict[tuple[str, str, str], list[datetime]] = {}

    for (exchange, timeframe, open_time), missing in missing_by_slot.items():
        expected = set(all_pairs_for_venue.get(exchange, ()))
        if expected and expected.issubset(missing):
            venue_wide_slots.setdefault((exchange, timeframe), []).append(
                (open_time, missing | expected)
            )
        else:
            for instrument in missing:
                exchange_side_slots.setdefault(
                    (exchange, instrument, timeframe), []
                ).append(open_time)

    venue_wide: list[VenueWideOutage] = []
    for (exchange, timeframe), slots in sorted(venue_wide_slots.items()):
        instruments: set[str] = set()
        for _, slot_instruments in slots:
            instruments.update(slot_instruments)
        ordered_pair = tuple(sorted(instruments))
        for from_time, to_time, count in _merge_contiguous_runs(
            (open_time for open_time, _ in slots), timeframe
        ):
            venue_wide.append(
                VenueWideOutage(
                    exchange=exchange,
                    timeframe=timeframe,
                    from_time=from_time,
                    to_time=to_time,
                    instruments=ordered_pair,
                    bars_missing=count,
                )
            )

    exchange_side: list[ExchangeSideGap] = []
    for (exchange, instrument, timeframe), open_times in sorted(
        exchange_side_slots.items()
    ):
        for from_time, to_time, count in _merge_contiguous_runs(open_times, timeframe):
            exchange_side.append(
                ExchangeSideGap(
                    exchange=exchange,
                    instrument=instrument,
                    timeframe=timeframe,
                    from_time=from_time,
                    to_time=to_time,
                    bars_missing=count,
                )
            )

    venue_wide.sort(key=lambda item: (item.exchange, item.timeframe, item.from_time))
    exchange_side.sort(
        key=lambda item: (
            item.exchange,
            item.instrument,
            item.timeframe,
            item.from_time,
        )
    )
    return venue_wide, exchange_side


async def _write_page(engine: AsyncEngine, params: list[dict]) -> tuple[int, int]:
    """Write one page through ``upsert_closed``; fall back to one row per txn.

    Same page-transaction + per-row-fallback semantics and rejected-row
    counting as ``app.ingest.backfill._write_page``: a page rejection is retried
    row by row so one bad bar cannot discard good bars around it. Returns
    ``(rows_written, rows_rejected)``.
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


async def _record_repair(engine: AsyncEngine, params: dict[str, object]) -> int:
    """Call the migration 0009 SECURITY DEFINER ``record_repair`` writer."""
    async with engine.begin() as conn:
        return int((await conn.execute(text(RECORD_REPAIR_SQL), params)).scalar_one())


async def _load_unrepairable(
    engine: AsyncEngine, exchange: str
) -> list[tuple[str, str, datetime, datetime]]:
    """Load slots already recorded as unrepairable for this venue (D-06)."""
    async with engine.connect() as conn:
        rows = (
            await conn.execute(text(_UNREPAIRABLE_SQL), {"exchange": exchange})
        ).all()
    return [(row[0], row[1], row[2], row[3]) for row in rows]


def _already_recorded(
    hole: Gap, recorded: list[tuple[str, str, datetime, datetime]]
) -> bool:
    open_time = require_utc(hole.open_time)
    return any(
        instrument == hole.instrument
        and timeframe == hole.timeframe
        and from_time <= open_time <= to_time
        for instrument, timeframe, from_time, to_time in recorded
    )


def _log_repair(
    hole: Gap,
    *,
    bars_repaired: int,
    bars_still_missing: int,
    kind: str,
) -> None:
    """D-08 log shape: exchange, pair, timeframe, from–to, repaired/still missing."""
    logger.warning(
        "gap sweep exchange=%s instrument=%s timeframe=%s from=%s to=%s "
        "bars_repaired=%d bars_still_missing=%d kind=%s",
        hole.exchange,
        hole.instrument,
        hole.timeframe,
        hole.open_time.isoformat(),
        hole.open_time.isoformat(),
        bars_repaired,
        bars_still_missing,
        kind,
    )


async def repair_gaps(
    engine: AsyncEngine,
    adapter: RepairAdapter,
    holes: list[Gap],
    *,
    kind: str = "exchange_side_gap",
    writer: RepairWriter | None = None,
    now: datetime | None = None,
    max_attempts: int = MAX_REPAIR_ATTEMPTS,
    backoff: float = REPAIR_BACKOFF,
    retry_sleep: Callable[[float], None] | None = None,
    sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
) -> RepairSummary:
    """Repair each hole by fetching its real bar and writing via ``upsert_closed``.

    A clean hole list performs zero exchange requests. Each hole is attempted at
    most ``max_attempts`` times (each fetch itself runs
    ``adapters.call_with_retry`` inside ``asyncio.to_thread`` so neither ccxt nor
    its blocking backoff touches the event loop) with growing delay. A slot
    already recorded in ``repair_log`` with ``bars_still_missing > 0`` is skipped
    without fetching. If the exchange returns nothing usable after the cap, the
    hole is recorded once via ``record_repair`` and remains missing — never
    interpolated or synthesized (D-09).

    ``writer`` and ``sleep``/``retry_sleep`` are injectable seams for tests; the
    default writer calls ``public.record_repair`` on ``engine``.
    """
    if kind not in REPAIR_KINDS:
        raise ValueError(f"unknown repair kind {kind!r}; expected one of {REPAIR_KINDS}")
    if max_attempts <= 0:
        raise ValueError(f"max_attempts must be positive, got {max_attempts!r}")
    if backoff < 0:
        raise ValueError(f"backoff must be non-negative, got {backoff!r}")

    now_dt = require_utc(now) if now is not None else datetime.now(UTC)
    now_ms = _epoch_ms(now_dt)
    recorded = await _load_unrepairable(engine, adapter.venue)

    bars_repaired = 0
    bars_already_present = 0
    bars_still_missing = 0
    slots_recorded = 0
    slots_skipped = 0

    async def record(params: dict[str, object]) -> int:
        if writer is not None:
            return int(await writer(params))
        return await _record_repair(engine, params)

    for hole in holes:
        if hole.exchange != adapter.venue:
            logger.warning(
                "gap sweep skipped exchange=%s instrument=%s timeframe=%s from=%s: "
                "adapter venue is %s",
                hole.exchange,
                hole.instrument,
                hole.timeframe,
                hole.open_time.isoformat(),
                adapter.venue,
            )
            slots_skipped += 1
            bars_still_missing += 1
            continue
        if _already_recorded(hole, recorded):
            slots_skipped += 1
            bars_still_missing += 1
            continue

        open_time = require_utc(hole.open_time)
        open_ms = _epoch_ms(open_time)
        tf_ms = timeframe_to_timedelta(hole.timeframe) // timedelta(milliseconds=1)
        if open_ms + tf_ms > now_ms:
            # The still-forming bar is never a hole and must never be fetched.
            logger.warning(
                "gap sweep skipped forming slot exchange=%s instrument=%s "
                "timeframe=%s open_time=%s",
                hole.exchange,
                hole.instrument,
                hole.timeframe,
                open_time.isoformat(),
            )
            slots_skipped += 1
            bars_still_missing += 1
            continue

        native = adapter.native_symbol(hole.instrument)
        repaired = False
        already_present = False
        last_error: str | None = None

        for attempt in range(max_attempts):
            rows: list[list] | None = None
            try:
                rows = await asyncio.to_thread(
                    call_with_retry,
                    lambda native=native, timeframe=hole.timeframe, since_ms=open_ms: (
                        adapter.fetch_page(native, timeframe, since_ms, 1)
                    ),
                    retries=1,
                    sleep=retry_sleep,
                )
            except Exception as exc:  # noqa: BLE001 - record after cap, never crash sweep
                last_error = repr(exc)
                logger.warning(
                    "gap repair fetch failed exchange=%s instrument=%s timeframe=%s "
                    "open_time=%s attempt=%d/%d: %s",
                    hole.exchange,
                    hole.instrument,
                    hole.timeframe,
                    open_time.isoformat(),
                    attempt + 1,
                    max_attempts,
                    last_error,
                )

            if rows is not None:
                matching = [
                    row
                    for row in rows
                    if row
                    and int(row[0]) == open_ms
                    and open_ms + tf_ms <= now_ms
                ]
                if not matching:
                    last_error = "exchange returned no bar for slot"
                else:
                    bar = matching[0]
                    params = {
                        "exchange": hole.exchange,
                        "instrument": hole.instrument,
                        "timeframe": hole.timeframe,
                        "open_time": to_utc(int(bar[0])),
                        "open": to_decimal(bar[1]),
                        "high": to_decimal(bar[2]),
                        "low": to_decimal(bar[3]),
                        "close": to_decimal(bar[4]),
                        "volume": to_decimal(bar[5]),
                    }
                    written, rejected = await _write_page(engine, [params])
                    if written:
                        repaired = True
                        break
                    if not rejected:
                        already_present = True
                        break
                    last_error = "bar rejected by upsert_closed"

            if attempt + 1 < max_attempts:
                await sleep(backoff * (2**attempt))

        if repaired:
            bars_repaired += 1
            _log_repair(
                hole, bars_repaired=1, bars_still_missing=0, kind=kind
            )
            await record(
                {
                    "exchange": hole.exchange,
                    "instrument": hole.instrument,
                    "timeframe": hole.timeframe,
                    "from_time": open_time,
                    "to_time": open_time,
                    "bars_repaired": 1,
                    "bars_still_missing": 0,
                    "kind": kind,
                }
            )
            continue

        if already_present:
            bars_already_present += 1
            continue

        bars_still_missing += 1
        slots_recorded += 1
        _log_repair(hole, bars_repaired=0, bars_still_missing=1, kind=kind)
        await record(
            {
                "exchange": hole.exchange,
                "instrument": hole.instrument,
                "timeframe": hole.timeframe,
                "from_time": open_time,
                "to_time": open_time,
                "bars_repaired": 0,
                "bars_still_missing": 1,
                "kind": kind,
            }
        )
        recorded.append(
            (hole.instrument, hole.timeframe, open_time, open_time)
        )

    return RepairSummary(
        exchange=adapter.venue,
        kind=kind,
        holes_seen=len(holes),
        bars_repaired=bars_repaired,
        bars_already_present=bars_already_present,
        bars_still_missing=bars_still_missing,
        slots_recorded=slots_recorded,
        slots_skipped=slots_skipped,
    )


async def audit_gaps(
    engine: AsyncEngine,
    *,
    lookback_days: int = AUDIT_LOOKBACK_DAYS,
    now: datetime | None = None,
) -> list[Gap]:
    """Read-only 2-year full-history audit — reports holes, repairs nothing (D-08).

    Same parameter-bound ``GAP_SQL`` as the sweep, driven over a wider window on
    a read-only engine. Never fetches from an exchange and never writes.
    """
    now_dt = require_utc(now) if now is not None else datetime.now(UTC)
    if lookback_days <= 0:
        return []
    return await find_gaps(
        engine,
        window_start=now_dt - timedelta(days=lookback_days),
        window_end=now_dt,
        now=now_dt,
    )
