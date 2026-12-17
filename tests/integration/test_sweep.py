"""Gap sweep integration tests against the real roles (DATA-08, D-05..D-09).

DB-backed because gap input is read from ``public.candles``; the adapter seam
is a stub; no real network. Tests seed closed bars as the owner (the ingest
role has EXECUTE-only on ``upsert_closed``) and drive the sweep through the
real ingest/app roles on ``cryptocane_test``:

* D-05: a clean sweep is a DB query only — adapter fetch count is zero;
* D-06: an unrepairable slot is attempted a bounded number of times, recorded
  once in ``repair_log`` and skipped on the next pass;
* D-07: venue-wide outage vs exchange-side gap classification;
* D-08: the 2-year audit reports holes and repairs nothing;
* D-09: an empty fetch leaves the hole missing — no interpolation or fill.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import asyncpg
import ccxt
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine

from app.ingest.sweep import (
    MAX_REPAIR_ATTEMPTS,
    ExchangeSideGap,
    Gap,
    VenueWideOutage,
    audit_gaps,
    classify,
    find_gaps,
    repair_gaps,
)
from app.seed import apply_seed

pytestmark = pytest.mark.db

OHLCV = (
    Decimal("100000"),
    Decimal("100500"),
    Decimal("99500"),
    Decimal("100200"),
    Decimal("12.345"),
)

_INSERT = (
    "INSERT INTO public.candles "
    "(exchange, instrument, timeframe, open_time, open, high, low, close, volume) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)"
)


def _hour_anchor() -> datetime:
    """Open time of the current (still-forming) hour, UTC-aligned."""
    return datetime.now(UTC).replace(minute=0, second=0, microsecond=0)


def _epoch_ms(dt: datetime) -> int:
    """Epoch milliseconds for an hour/day-aligned aware UTC datetime."""
    return int(dt.timestamp()) * 1000


def _bar(open_time: datetime, ohlcv: tuple[Decimal, ...] = OHLCV) -> list:
    return [_epoch_ms(open_time), *ohlcv]


async def _insert_bar(
    conn: asyncpg.Connection,
    exchange: str,
    instrument: str,
    timeframe: str,
    open_time: datetime,
    ohlcv: tuple[Decimal, ...] = OHLCV,
) -> None:
    await conn.execute(
        _INSERT, exchange, instrument, timeframe, open_time, *ohlcv
    )


class StubAdapter:
    """Test double at the adapter seam: fixed rows, ascending, honouring ``since``."""

    def __init__(self, venue: str, rows: list[list] | None = None):
        self.venue = venue
        self._rows = [list(row) for row in (rows or [])]
        self.requests: list[tuple[str, str, int, int]] = []

    def native_symbol(self, instrument: str) -> str:
        return instrument.replace("/", "")

    def fetch_page(
        self, native_symbol: str, timeframe: str, since_ms: int, limit: int
    ) -> list[list]:
        self.requests.append((native_symbol, timeframe, since_ms, limit))
        return [list(row) for row in self._rows if row[0] >= since_ms][:limit]


class FailingAdapter:
    """Every fetch raises a transient transport error, even after retries."""

    venue = "binance"

    def __init__(self):
        self.requests: list[tuple[str, str, int, int]] = []

    def native_symbol(self, instrument: str) -> str:
        return instrument.replace("/", "")

    def fetch_page(
        self, native_symbol: str, timeframe: str, since_ms: int, limit: int
    ) -> list[list]:
        self.requests.append((native_symbol, timeframe, since_ms, limit))
        raise ccxt.NetworkError("simulated exchange outage")


async def _noop_sleep(_delay: float) -> None:
    return None


def _noop_retry_sleep(_delay: float) -> None:
    return None


@pytest_asyncio.fixture
async def ingest_engine(test_dsns: dict[str, str]):
    """Async engine bound to the ingest role on ``cryptocane_test``."""
    engine = create_async_engine(test_dsns["ingest"], pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def app_engine(test_dsns: dict[str, str]):
    """Async engine bound to the app role (read-only) on ``cryptocane_test``."""
    engine = create_async_engine(test_dsns["app"], pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def _seed_reference(test_dsns: dict[str, str]):
    """Guarantee the instrument registry exists for the candles foreign keys."""
    engine = create_async_engine(test_dsns["owner"], pool_pre_ping=True)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(apply_seed)
    finally:
        await engine.dispose()


async def test_sweep_finds_seeded_holes(
    owner_conn: asyncpg.Connection, app_engine
):
    anchor = _hour_anchor()
    # Slots -6h..-1h are closed; -4h and -2h are deliberately absent.
    for hours in (6, 5, 3, 1):
        await _insert_bar(
            owner_conn, "binance", "BTC/USDT", "1h", anchor - timedelta(hours=hours)
        )

    window_start = anchor - timedelta(hours=6)
    holes = await find_gaps(app_engine, window_start=window_start, window_end=anchor)

    assert holes == [
        Gap("binance", "BTC/USDT", "1h", anchor - timedelta(hours=4)),
        Gap("binance", "BTC/USDT", "1h", anchor - timedelta(hours=2)),
    ]
    # The bound filter serves the single-pair query too.
    assert (
        await find_gaps(
            app_engine,
            exchange="bybit",
            window_start=window_start,
            window_end=anchor,
        )
        == []
    )


async def test_clean_sweep_is_db_only(
    owner_conn: asyncpg.Connection, ingest_engine, app_engine
):
    """D-05: a contiguous fixture yields no holes and no exchange request."""
    anchor = _hour_anchor()
    for hours in (4, 3, 2, 1):
        await _insert_bar(
            owner_conn, "binance", "BTC/USDT", "1h", anchor - timedelta(hours=hours)
        )

    holes = await find_gaps(
        app_engine,
        window_start=anchor - timedelta(hours=4),
        window_end=anchor,  # current hour is still forming -> never a hole
    )
    assert holes == []

    adapter = StubAdapter("binance")
    summary = await repair_gaps(
        ingest_engine,
        adapter,
        holes,
        sleep=_noop_sleep,
        retry_sleep=_noop_retry_sleep,
    )

    assert adapter.requests == []
    assert summary.holes_seen == 0
    assert summary.bars_repaired == 0
    assert summary.bars_still_missing == 0
    assert await owner_conn.fetchval("SELECT count(*) FROM public.candles") == 4


async def test_repair_writes_only_real_bars_through_upsert_closed(
    owner_conn: asyncpg.Connection,
    ingest_engine,
    ingest_conn: asyncpg.Connection,
    app_engine,
):
    anchor = _hour_anchor()
    hole_time = anchor - timedelta(hours=2)
    for hours in (4, 3, 1):
        await _insert_bar(
            owner_conn, "binance", "BTC/USDT", "1h", anchor - timedelta(hours=hours)
        )

    holes = await find_gaps(
        app_engine,
        window_start=anchor - timedelta(hours=4),
        window_end=anchor,
    )
    assert holes == [Gap("binance", "BTC/USDT", "1h", hole_time)]

    repaired_ohlcv = (
        Decimal("123456"),
        Decimal("124000"),
        Decimal("123000"),
        Decimal("123500"),
        Decimal("42.5"),
    )
    adapter = StubAdapter("binance", [_bar(hole_time, repaired_ohlcv)])
    summary = await repair_gaps(
        ingest_engine,
        adapter,
        holes,
        sleep=_noop_sleep,
        retry_sleep=_noop_retry_sleep,
    )

    assert summary.holes_seen == 1
    assert summary.bars_repaired == 1
    assert summary.bars_still_missing == 0
    assert adapter.requests == [("BTCUSDT", "1h", _epoch_ms(hole_time), 1)]

    stored = await owner_conn.fetchrow(
        "SELECT open, high, low, close, volume FROM public.candles "
        "WHERE exchange = $1 AND instrument = $2 AND timeframe = $3 "
        "AND open_time = $4",
        "binance",
        "BTC/USDT",
        "1h",
        hole_time,
    )
    assert tuple(stored) == repaired_ohlcv
    assert await owner_conn.fetchval("SELECT count(*) FROM public.candles") == 4

    log_rows = await owner_conn.fetch(
        "SELECT exchange, instrument, timeframe, from_time, to_time, "
        "bars_repaired, bars_still_missing, kind FROM public.repair_log"
    )
    assert len(log_rows) == 1
    log = log_rows[0]
    assert (
        log["exchange"],
        log["instrument"],
        log["timeframe"],
    ) == ("binance", "BTC/USDT", "1h")
    assert log["from_time"] == hole_time == log["to_time"]
    assert log["bars_repaired"] == 1
    assert log["bars_still_missing"] == 0
    assert log["kind"] == "exchange_side_gap"

    # Re-running the repair is idempotent: upsert_closed stores no duplicate.
    second = await repair_gaps(
        ingest_engine,
        adapter,
        holes,
        sleep=_noop_sleep,
        retry_sleep=_noop_retry_sleep,
    )
    assert second.bars_repaired == 0
    assert second.bars_already_present == 1
    assert await owner_conn.fetchval("SELECT count(*) FROM public.candles") == 4

    # The repair reached the table only through upsert_closed: the ingest role
    # still cannot INSERT into candles directly (42501).
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError) as excinfo:
        await ingest_conn.execute(
            _INSERT,
            "binance",
            "BTC/USDT",
            "1h",
            anchor - timedelta(hours=5),
            *OHLCV,
        )
    assert excinfo.value.sqlstate == "42501"


async def test_hole_never_filled(
    owner_conn: asyncpg.Connection, ingest_engine, app_engine
):
    """D-09 + D-06: an empty fetch leaves the hole missing and records it once."""
    anchor = _hour_anchor()
    hole_time = anchor - timedelta(hours=2)
    for hours in (3, 1):
        await _insert_bar(
            owner_conn, "binance", "BTC/USDT", "1h", anchor - timedelta(hours=hours)
        )

    holes = await find_gaps(
        app_engine,
        window_start=anchor - timedelta(hours=3),
        window_end=anchor,
    )
    assert holes == [Gap("binance", "BTC/USDT", "1h", hole_time)]

    adapter = StubAdapter("binance", [])  # exchange returns nothing for the slot
    summary = await repair_gaps(
        ingest_engine,
        adapter,
        holes,
        sleep=_noop_sleep,
        retry_sleep=_noop_retry_sleep,
    )

    assert summary.bars_repaired == 0
    assert summary.bars_still_missing == 1
    assert summary.slots_recorded == 1
    assert len(adapter.requests) == MAX_REPAIR_ATTEMPTS

    # The missing slot stays missing — no interpolation, synthesis or fill.
    assert (
        await owner_conn.fetchval(
            "SELECT count(*) FROM public.candles WHERE open_time = $1", hole_time
        )
        == 0
    )
    stored_times = [
        row["open_time"]
        for row in await owner_conn.fetch(
            "SELECT open_time FROM public.candles ORDER BY open_time"
        )
    ]
    assert stored_times == [anchor - timedelta(hours=3), anchor - timedelta(hours=1)]
    assert hole_time not in stored_times

    log_rows = await owner_conn.fetch(
        "SELECT exchange, instrument, timeframe, from_time, to_time, "
        "bars_repaired, bars_still_missing, kind FROM public.repair_log"
    )
    assert len(log_rows) == 1
    log = log_rows[0]
    assert (
        log["exchange"],
        log["instrument"],
        log["timeframe"],
    ) == ("binance", "BTC/USDT", "1h")
    assert log["from_time"] == hole_time == log["to_time"]
    assert log["bars_repaired"] == 0
    assert log["bars_still_missing"] > 0
    assert log["kind"] == "exchange_side_gap"


async def test_venue_wide_vs_exchange_side(
    owner_conn: asyncpg.Connection, app_engine
):
    anchor = _hour_anchor()
    slots = [anchor - timedelta(hours=hours) for hours in (4, 3, 2, 1)]

    async def seed(exchange: str, instrument: str, present: tuple[int, ...]):
        for hours in present:
            await _insert_bar(
                owner_conn,
                exchange,
                instrument,
                "1h",
                anchor - timedelta(hours=hours),
            )

    # Binance BTC misses -3h (venue-wide) and -2h (exchange-side).
    await seed("binance", "BTC/USDT", (4, 1))
    # Binance ETH misses only -3h -> -3h is missing on every Binance pair.
    await seed("binance", "ETH/USDT", (4, 2, 1))
    # Bybit has every slot on both pairs.
    await seed("bybit", "BTC/USDT", (4, 3, 2, 1))
    await seed("bybit", "ETH/USDT", (4, 3, 2, 1))
    assert slots  # keep the intended window explicit

    holes = await find_gaps(
        app_engine,
        window_start=anchor - timedelta(hours=4),
        window_end=anchor,
    )
    assert holes == [
        Gap("binance", "BTC/USDT", "1h", anchor - timedelta(hours=3)),
        Gap("binance", "ETH/USDT", "1h", anchor - timedelta(hours=3)),
        Gap("binance", "BTC/USDT", "1h", anchor - timedelta(hours=2)),
    ]

    venue_wide, exchange_side = classify(
        holes,
        {
            "binance": ["BTC/USDT", "ETH/USDT"],
            "bybit": ["BTC/USDT", "ETH/USDT"],
        },
    )

    assert venue_wide == [
        VenueWideOutage(
            exchange="binance",
            timeframe="1h",
            from_time=anchor - timedelta(hours=3),
            to_time=anchor - timedelta(hours=3),
            instruments=("BTC/USDT", "ETH/USDT"),
            bars_missing=1,
        )
    ]
    assert exchange_side == [
        ExchangeSideGap(
            exchange="binance",
            instrument="BTC/USDT",
            timeframe="1h",
            from_time=anchor - timedelta(hours=2),
            to_time=anchor - timedelta(hours=2),
            bars_missing=1,
        )
    ]


async def test_unrepairable_not_retried_every_cycle(
    owner_conn: asyncpg.Connection, ingest_engine, app_engine
):
    """D-06: bounded retries, record once, skip the slot on the next pass."""
    anchor = _hour_anchor()
    hole_time = anchor - timedelta(hours=2)
    for hours in (3, 1):
        await _insert_bar(
            owner_conn, "binance", "BTC/USDT", "1h", anchor - timedelta(hours=hours)
        )

    holes = await find_gaps(
        app_engine,
        window_start=anchor - timedelta(hours=3),
        window_end=anchor,
    )
    assert holes == [Gap("binance", "BTC/USDT", "1h", hole_time)]

    adapter = FailingAdapter()
    first = await repair_gaps(
        ingest_engine,
        adapter,
        holes,
        sleep=_noop_sleep,
        retry_sleep=_noop_retry_sleep,
    )

    assert first.slots_recorded == 1
    assert first.bars_repaired == 0
    assert first.bars_still_missing == 1
    # Bounded: max_attempts outer tries x (retries=1 + initial attempt) inner.
    assert len(adapter.requests) == MAX_REPAIR_ATTEMPTS * 2

    log_rows = await owner_conn.fetch(
        "SELECT bars_still_missing, kind FROM public.repair_log"
    )
    assert len(log_rows) == 1
    assert log_rows[0]["bars_still_missing"] > 0
    assert log_rows[0]["kind"] == "exchange_side_gap"

    calls_after_first = len(adapter.requests)
    second = await repair_gaps(
        ingest_engine,
        adapter,
        holes,
        sleep=_noop_sleep,
        retry_sleep=_noop_retry_sleep,
    )

    assert second.slots_skipped == 1
    assert second.slots_recorded == 0
    assert second.bars_repaired == 0
    assert second.bars_still_missing == 1
    assert len(adapter.requests) == calls_after_first  # zero new fetches
    assert await owner_conn.fetchval("SELECT count(*) FROM public.repair_log") == 1
    assert (
        await owner_conn.fetchval(
            "SELECT count(*) FROM public.candles WHERE open_time = $1", hole_time
        )
        == 0
    )


async def test_audit_reports_repairs_nothing(
    owner_conn: asyncpg.Connection, app_engine
):
    """D-08: the 2-year read-only audit reports a hole and writes nothing."""
    anchor_day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    hole_day = anchor_day - timedelta(days=2)
    for days in (1, 3):
        await _insert_bar(
            owner_conn,
            "binance",
            "BTC/USDT",
            "1d",
            anchor_day - timedelta(days=days),
        )

    gaps = await audit_gaps(app_engine)  # default 730-day lookback

    assert Gap("binance", "BTC/USDT", "1d", hole_day) in gaps
    assert gaps == sorted(
        gaps, key=lambda g: (g.open_time, g.exchange, g.instrument, g.timeframe)
    )
    assert len(gaps) > 100  # wide full-history window, not just the seeded block
    assert await owner_conn.fetchval("SELECT count(*) FROM public.candles") == 2
    assert await owner_conn.fetchval("SELECT count(*) FROM public.repair_log") == 0
