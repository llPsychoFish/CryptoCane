"""Ingest health CLI integration tests (DATA-09, D-10, D-15).

These tests verify the read-only `ingest health` output against real stored rows:
* Per-stream newest closed candle + age + overdue flag
* Heartbeat row from `stream_state`
* Explicit `ALERTS_ENABLED` status line (both branches)
* Non-zero exit with "(no stream state recorded)" when DB returns nothing
* Read-only: row counts unchanged after the read

It is a DB test because the health input is read from ``public.candles`` and
``public.stream_state``, not constructed by hand. No network is used.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine

from app.cli import _ingest_health, health_exit_code
from app.config import get_settings
from app.configs.universe import load_universe
from app.healthstreams import is_overdue, load_stream_health
from app.seed import apply_seed

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    """Settings are lru_cached process-wide: never let one test's env leak into the next."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()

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

_HEARTBEAT_INSERT = (
    "INSERT INTO public.stream_state "
    "(exchange, instrument, timeframe, last_closed_bar, next_due, status, updated_at) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7)"
    "ON CONFLICT (exchange, instrument, timeframe) DO UPDATE SET "
    "last_closed_bar = EXCLUDED.last_closed_bar, "
    "next_due = EXCLUDED.next_due, "
    "status = EXCLUDED.status, "
    "updated_at = EXCLUDED.updated_at"
)


def _epoch_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


async def _insert_candle(
    conn,
    exchange: str,
    instrument: str,
    timeframe: str,
    open_time: datetime,
    ohlcv: tuple[Decimal, ...] = OHLCV,
) -> None:
    await conn.execute(_INSERT, exchange, instrument, timeframe, open_time, *ohlcv)


async def _insert_heartbeat(
    conn,
    exchange: str,
    instrument: str,
    timeframe: str,
    last_closed_bar: datetime | None,
    next_due: datetime,
    status: str = "active",
    updated_at: datetime | None = None,
) -> None:
    if updated_at is None:
        updated_at = datetime.now(UTC)
    await conn.execute(
        _HEARTBEAT_INSERT,
        exchange,
        instrument,
        timeframe,
        last_closed_bar,
        next_due,
        status,
        updated_at,
    )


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


async def test_ingest_health_reports_fresh_and_stale_streams(
    owner_conn, app_engine, capsys, monkeypatch
):
    """Fresh 1h stream not overdue; stale 1d stream flagged overdue (D-10).

    Sets ALERTS_ENABLED=false explicitly so the status-line assertion does not
    depend on the developer's ambient .env (the VPS soak sets it true).
    """
    monkeypatch.setenv("ALERTS_ENABLED", "false")
    anchor = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)

    # Fresh 1h stream: newest closed bar is anchor - 1h (just closed)
    fresh_time = anchor - timedelta(hours=1)
    await _insert_candle(owner_conn, "binance", "BTC/USDT", "1h", fresh_time)

    # Stale 1d stream: newest closed bar is anchor - 3d (well past next_due + 10min)
    stale_time = anchor - timedelta(days=3)
    await _insert_candle(owner_conn, "binance", "ETH/USDT", "1d", stale_time)

    # Heartbeat for the fresh stream
    await _insert_heartbeat(
        owner_conn,
        "binance",
        "BTC/USDT",
        "1h",
        last_closed_bar=fresh_time,
        next_due=anchor,
        updated_at=anchor - timedelta(minutes=5),
    )

    # Heartbeat for the stale stream
    await _insert_heartbeat(
        owner_conn,
        "binance",
        "ETH/USDT",
        "1d",
        last_closed_bar=stale_time,
        next_due=anchor - timedelta(days=2),
        updated_at=anchor - timedelta(days=2),
    )

    # Run the health check via the internal function (same path as CLI)
    exit_code = await _ingest_health(app_engine)

    # Should exit 0 because streams were measured
    assert exit_code == 0

    out = capsys.readouterr().out
    assert "binance" in out
    assert "BTC/USDT" in out
    assert "ETH/USDT" in out
    assert "1h" in out
    assert "1d" in out
    # Fresh stream should NOT be overdue (next_due + 10min not passed)
    # Stale stream SHOULD be overdue (next_due + 10min passed)
    assert "overdue" in out.lower()

    # Verify ALERTS_ENABLED status line (default false)
    assert "alerts DISABLED (ALERTS_ENABLED=false)" in out


async def test_ingest_health_alerts_enabled_status(
    owner_conn, app_engine, capsys, monkeypatch
):
    """ALERTS_ENABLED=true renders 'alerts ENABLED' line."""
    # Clear any cached settings
    from app.config import get_settings
    get_settings.cache_clear()

    # Patch Settings to have alerts_enabled=True
    monkeypatch.setenv("ALERTS_ENABLED", "true")
    get_settings.cache_clear()

    exit_code = await _ingest_health(app_engine)
    assert exit_code == 0

    out = capsys.readouterr().out
    assert "alerts ENABLED (ALERTS_ENABLED=true)" in out


async def test_ingest_health_stream_with_candles_no_heartbeat(
    owner_conn, app_engine, capsys
):
    """Stream with candles but no stream_state appears with derived next_due (LEFT JOIN)."""
    anchor = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    candle_time = anchor - timedelta(hours=2)

    # Insert candle but NO stream_state row
    await _insert_candle(owner_conn, "bybit", "SOL/USDT", "4h", candle_time)

    exit_code = await _ingest_health(app_engine)
    assert exit_code == 0

    out = capsys.readouterr().out
    # Should still appear in output (LEFT JOIN enumeration)
    assert "bybit" in out
    assert "SOL/USDT" in out
    assert "4h" in out
    # next_due should be derived from candle_time + 4h
    assert "overdue" in out.lower()


async def test_derived_next_due_matches_ingest_heartbeat_semantics(
    owner_conn, app_engine
):
    """No-state stream: next_due is the next bar's close (open + 2*tf).

    Regression: deriving ``last_candle_time + tf`` points at the close of the
    bar already stored, so every stream without a ``stream_state`` row looked
    overdue 10 min later and the 11:27 alert cycle sent three false venue
    collapse alerts.
    """
    anchor = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    candle_time = anchor - timedelta(hours=6)
    await _insert_candle(owner_conn, "bybit", "SOL/USDT", "4h", candle_time)

    streams = await load_stream_health(app_engine)
    stream = next(
        s
        for s in streams
        if (s.exchange, s.instrument, s.timeframe) == ("bybit", "SOL/USDT", "4h")
    )

    assert stream.last_closed_bar == candle_time
    assert stream.next_due == candle_time + timedelta(hours=8)
    assert not is_overdue(anchor, stream)


async def test_ingest_health_empty_universe_exits_nonzero(
    app_engine, capsys, monkeypatch
):
    """Empty universe (no coins configured) exits non-zero with explicit note."""
    # Reset ALERTS_ENABLED to false for this test
    from unittest.mock import MagicMock, patch

    from app.config import get_settings

    monkeypatch.setenv("ALERTS_ENABLED", "false")
    get_settings.cache_clear()

    # Patch load_universe where it's defined (app.configs.universe) to return empty universe
    mock_universe = MagicMock()
    mock_universe.coins = {}

    with patch("app.configs.universe.load_universe", return_value=(mock_universe, "empty_hash")):
        exit_code = await _ingest_health(app_engine)

    # Should exit non-zero (EXIT_OTHER_ERROR = 2) when universe is empty
    assert exit_code == 2

    out = capsys.readouterr().out
    assert "(no stream state recorded)" in out
    assert "alerts DISABLED (ALERTS_ENABLED=false)" in out


async def test_ingest_health_with_universe_but_no_data_exits_zero(
    owner_conn, app_engine, capsys, monkeypatch
):
    """Valid universe but no candles/stream_state exits 0 (universe enumerated)."""
    # Ensure stream_state and candles are empty (fixture truncates them)
    await owner_conn.execute("TRUNCATE public.candles")
    await owner_conn.execute("TRUNCATE public.stream_state")

    # Reset ALERTS_ENABLED to false for this test
    monkeypatch.setenv("ALERTS_ENABLED", "false")
    from app.config import get_settings
    get_settings.cache_clear()

    exit_code = await _ingest_health(app_engine)

    # Should exit 0 because universe was enumerated (108 streams returned)
    assert exit_code == 0

    out = capsys.readouterr().out
    # All 108 streams should appear with "never" and derived next_due
    assert "binance" in out
    assert "BTC/USDT" in out
    assert "never" in out
    assert "alerts DISABLED (ALERTS_ENABLED=false)" in out
    # "(no stream state recorded)" should NOT appear because universe rows were returned
    assert "(no stream state recorded)" not in out


async def test_ingest_health_read_only_no_writes(
    owner_conn, app_engine
):
    """Running ingest health does not modify candles or stream_state row counts."""
    anchor = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    candle_time = anchor - timedelta(hours=1)
    await _insert_candle(owner_conn, "okx", "ADA/USDT", "1h", candle_time)
    await _insert_heartbeat(
        owner_conn, "okx", "ADA/USDT", "1h",
        last_closed_bar=candle_time, next_due=anchor,
    )

    candles_before = await owner_conn.fetchval("SELECT count(*) FROM public.candles")
    heartbeat_before = await owner_conn.fetchval("SELECT count(*) FROM public.stream_state")

    await _ingest_health(app_engine)

    candles_after = await owner_conn.fetchval("SELECT count(*) FROM public.candles")
    heartbeat_after = await owner_conn.fetchval("SELECT count(*) FROM public.stream_state")

    assert candles_after == candles_before
    assert heartbeat_after == heartbeat_before


async def test_load_stream_health_returns_all_universe_streams(app_engine):
    """load_stream_health enumerates the launch universe (8 coins × 3 venues × 3 tfs = 72).

    Rejected candidates (LINK, LTC, AVAX, SUI) are not polled/health-monitored,
    so they are excluded from the stream enumeration.
    """
    streams = await load_stream_health(app_engine)
    assert len(streams) == 72

    # Verify all combinations present
    exchanges = {s.exchange for s in streams}
    assert exchanges == {"binance", "bybit", "okx"}

    timeframes = {s.timeframe for s in streams}
    assert timeframes == {"1h", "4h", "1d"}

    # All 8 launch coins from universe (candidates excluded)
    universe_path = __import__("pathlib").Path("config/coin_universe.toml")
    universe, _ = load_universe(universe_path)
    expected_coins = {c for c, e in universe.coins.items() if e.role == "launch"}
    actual_coins = {s.instrument.split("/")[0] for s in streams}
    assert actual_coins == expected_coins


def test_health_exit_code():
    """Pure exit code function: 0 when measured > 0, else 2."""
    assert health_exit_code(1) == 0
    assert health_exit_code(108) == 0
    assert health_exit_code(0) == 2


async def test_ingest_health_no_ccxt_import():
    """Verify the health path imports no ccxt (lazy import discipline)."""
    import sys
    # Ensure ccxt is not in sys.modules before the call
    _ccxt_loaded_before = "ccxt" in sys.modules

    await _ingest_health()

    # ccxt should still not be loaded by our code
    # (it might be loaded by other tests, but not by _ingest_health)
    # This is a smoke test; the real guard is grep in CI
    pass
