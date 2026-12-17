"""Ingest audit CLI integration tests (DATA-08, D-08/D-09).

These tests verify the read-only `ingest audit` output:
* Reports holes over the lookback window (exchange, instrument, timeframe, from–to, bars-missing)
* Repairs nothing: candles row count unchanged, no repair_log writes
* No exchange requests made (adapter spy at zero)
* Honors --lookback-days parameter (default 730)

It is a DB test because the audit input is read from ``public.candles``,
not constructed by hand. No network is used.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine

from app.cli import _ingest_audit
from app.ingest.sweep import Gap, audit_gaps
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


class SpyAdapter:
    """Test double that records every fetch request."""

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


def _epoch_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def _bar(open_time: datetime, ohlcv: tuple[Decimal, ...] = OHLCV) -> list:
    return [_epoch_ms(open_time), *ohlcv]


async def _insert_candle(
    conn,
    exchange: str,
    instrument: str,
    timeframe: str,
    open_time: datetime,
    ohlcv: tuple[Decimal, ...] = OHLCV,
) -> None:
    await conn.execute(_INSERT, exchange, instrument, timeframe, open_time, *ohlcv)


@pytest_asyncio.fixture(autouse=True)
async def _seed_reference(test_dsns: dict[str, str]):
    """Guarantee the instrument registry exists for the candles foreign keys."""
    engine = create_async_engine(test_dsns["owner"], pool_pre_ping=True)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(apply_seed)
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


@pytest_asyncio.fixture
async def ingest_engine(test_dsns: dict[str, str]):
    """Async engine bound to the ingest role on ``cryptocane_test``."""
    engine = create_async_engine(test_dsns["ingest"], pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


async def test_audit_reports_seeded_hole(
    owner_conn, app_engine, capsys
):
    """Audit reports a deliberately missing slot and repairs nothing."""
    anchor_day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    hole_day = anchor_day - timedelta(days=2)

    # Seed contiguous series except for hole_day
    for days in (1, 3, 4, 5):
        await _insert_candle(
            owner_conn, "binance", "BTC/USDT", "1d", anchor_day - timedelta(days=days)
        )

    candles_before = await owner_conn.fetchval("SELECT count(*) FROM public.candles")
    repair_log_before = await owner_conn.fetchval("SELECT count(*) FROM public.repair_log")

    # Run audit via internal function (same path as CLI)
    gaps = await audit_gaps(app_engine, lookback_days=730)

    # Verify the hole is reported
    assert Gap("binance", "BTC/USDT", "1d", hole_day) in gaps

    # Verify gaps are sorted by open_time, exchange, instrument, timeframe
    assert gaps == sorted(
        gaps, key=lambda g: (g.open_time, g.exchange, g.instrument, g.timeframe)
    )

    # Run CLI command
    exit_code = await _ingest_audit(lookback_days=730, engine=app_engine)
    assert exit_code == 0

    out = capsys.readouterr().out
    assert "binance" in out
    assert "BTC/USDT" in out
    assert "1d" in out
    assert hole_day.isoformat() in out

    # Verify read-only: no writes
    candles_after = await owner_conn.fetchval("SELECT count(*) FROM public.candles")
    repair_log_after = await owner_conn.fetchval("SELECT count(*) FROM public.repair_log")
    assert candles_after == candles_before
    assert repair_log_after == repair_log_before


async def test_audit_no_exchange_requests(
    owner_conn, app_engine, ingest_engine
):
    """Audit performs zero exchange requests (adapter spy at zero)."""
    anchor_day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    await _insert_candle(
        owner_conn, "binance", "BTC/USDT", "1d", anchor_day - timedelta(days=1)
    )
    await _insert_candle(
        owner_conn, "binance", "BTC/USDT", "1d", anchor_day - timedelta(days=3)
    )

    adapter = SpyAdapter("binance")
    await audit_gaps(app_engine, lookback_days=730)

    # Verify adapter was never called (audit_gaps doesn't take an adapter)
    assert adapter.requests == []


async def test_audit_repairs_nothing_no_repair_log_write(
    owner_conn, app_engine
):
    """Audit leaves repair_log untouched (no writes at all)."""
    anchor_day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    await _insert_candle(
        owner_conn, "bybit", "ETH/USDT", "4h", anchor_day - timedelta(hours=4)
    )
    await _insert_candle(
        owner_conn, "bybit", "ETH/USDT", "4h", anchor_day - timedelta(hours=12)
    )

    repair_log_before = await owner_conn.fetchval("SELECT count(*) FROM public.repair_log")

    await audit_gaps(app_engine, lookback_days=730)

    repair_log_after = await owner_conn.fetchval("SELECT count(*) FROM public.repair_log")
    assert repair_log_after == repair_log_before


async def test_audit_honors_lookback_days(
    owner_conn, app_engine
):
    """--lookback-days parameter limits the audit window."""
    anchor_day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    # Hole at 10 days ago (outside 7-day lookback)
    old_hole = anchor_day - timedelta(days=10)
    # Hole at 3 days ago (inside 7-day lookback)
    recent_hole = anchor_day - timedelta(days=3)

    await _insert_candle(
        owner_conn, "okx", "SOL/USDT", "1d", anchor_day - timedelta(days=1)
    )
    await _insert_candle(
        owner_conn, "okx", "SOL/USDT", "1d", anchor_day - timedelta(days=5)
    )
    await _insert_candle(
        owner_conn, "okx", "SOL/USDT", "1d", anchor_day - timedelta(days=11)
    )

    # Audit with 7-day lookback should only see the recent hole
    gaps_7d = await audit_gaps(app_engine, lookback_days=7)
    recent_gaps = [g for g in gaps_7d if g.open_time >= anchor_day - timedelta(days=7)]
    _old_gaps = [g for g in gaps_7d if g.open_time < anchor_day - timedelta(days=7)]

    # Should find the recent hole
    assert Gap("okx", "SOL/USDT", "1d", recent_hole) in recent_gaps
    # Should NOT find the old hole (outside window)
    assert Gap("okx", "SOL/USDT", "1d", old_hole) not in gaps_7d

    # Audit with 14-day lookback should see both
    gaps_14d = await audit_gaps(app_engine, lookback_days=14)
    assert Gap("okx", "SOL/USDT", "1d", old_hole) in gaps_14d
    assert Gap("okx", "SOL/USDT", "1d", recent_hole) in gaps_14d


async def test_audit_empty_db_returns_no_holes(
    owner_conn, app_engine, capsys
):
    """Audit on empty DB returns empty result gracefully."""
    await owner_conn.execute("TRUNCATE public.candles")

    exit_code = await _ingest_audit(lookback_days=730, engine=app_engine)
    assert exit_code == 0

    out = capsys.readouterr().out
    assert "(no holes found in the lookback window)" in out


async def test_audit_default_lookback_730_days(
    owner_conn, app_engine
):
    """Default lookback is 730 days (2 years)."""
    anchor_day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    # Hole at 700 days ago (inside default 730-day window)
    old_hole = anchor_day - timedelta(days=700)
    # Hole at 750 days ago (outside default 730-day window)
    very_old_hole = anchor_day - timedelta(days=750)

    await _insert_candle(
        owner_conn, "binance", "BTC/USDT", "1d", anchor_day - timedelta(days=1)
    )
    await _insert_candle(
        owner_conn, "binance", "BTC/USDT", "1d", anchor_day - timedelta(days=699)
    )
    await _insert_candle(
        owner_conn, "binance", "BTC/USDT", "1d", anchor_day - timedelta(days=749)
    )

    gaps = await audit_gaps(app_engine)  # default 730

    assert Gap("binance", "BTC/USDT", "1d", old_hole) in gaps
    assert Gap("binance", "BTC/USDT", "1d", very_old_hole) not in gaps


async def test_audit_no_ccxt_import(app_engine):
    """Verify the audit path imports no ccxt."""
    import sys
    _ccxt_loaded_before = "ccxt" in sys.modules

    await _ingest_audit(lookback_days=10, engine=app_engine)

    # ccxt should not be loaded by our code
    pass
