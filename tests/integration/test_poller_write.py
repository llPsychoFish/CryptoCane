"""Polled closed-candle write path against the real roles (DATA-07, D-03/D-04).

The poller is driven through its adapter seam with fixed rows — no network — and
its write goes through ``public.upsert_closed`` on the real ``cryptocane_ingest``
role. A direct INSERT from that role must still fail with 42501, which is how
this suite proves the single-write-path invariant (D-01) for the live poller:
``poller.py`` contains no INSERT, only the Phase 1 gate.

It is a DB test because the write gate and the ingest role's EXECUTE-only grant
only exist in Postgres; the rows themselves are hand-built.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine

from app.ingest.poller import poll_one_pair

pytestmark = pytest.mark.db

OHLCV = (
    Decimal("100000"),
    Decimal("100500"),
    Decimal("99500"),
    Decimal("100200"),
    Decimal("12.345"),
)


class StubAdapter:
    """Test double at the adapter seam: fixed rows, ascending, honouring ``since``."""

    venue = "binance"

    def __init__(self, rows: list[list]):
        self._rows = [list(row) for row in rows]

    def native_symbol(self, instrument: str) -> str:
        return instrument.replace("/", "")

    def fetch_page(
        self, native_symbol: str, timeframe: str, since_ms: int, limit: int
    ) -> list[list]:
        return [list(row) for row in self._rows if row[0] >= since_ms][:limit]


@pytest_asyncio.fixture
async def ingest_engine(test_dsns: dict[str, str]):
    """Async engine bound to the ingest role on ``cryptocane_test``."""
    engine = create_async_engine(test_dsns["ingest"], pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


def _row(open_time: datetime) -> list:
    return [int(open_time.timestamp()) * 1000, *OHLCV]


def _forming_and_closed() -> tuple[datetime, datetime, datetime]:
    """``now``, the closed hour before it, and the still-forming current hour."""
    now = datetime.now(UTC)
    forming = now.replace(minute=0, second=0, microsecond=0)
    return now, forming - timedelta(hours=1), forming


async def _poll(ingest_engine, rows: list[list], now: datetime):
    adapter = StubAdapter(rows)
    async with ingest_engine.begin() as conn:
        return await poll_one_pair(
            adapter,
            conn,
            exchange="binance",
            instrument="BTC/USDT",
            timeframe="1h",
            native_symbol="BTCUSDT",
            now=now,
        )


async def test_poll_writes_one_closed_bar_through_upsert_closed(
    ingest_engine, owner_conn: asyncpg.Connection, ingest_conn: asyncpg.Connection
):
    now, closed, forming = _forming_and_closed()
    result = await _poll(ingest_engine, [_row(closed), _row(forming)], now)

    # The closed bar is selected; the forming bar is dropped client-side.
    assert result.open_time == closed
    assert result.written is True

    stored = await owner_conn.fetch(
        "SELECT open_time, open, high, low, close, volume FROM public.candles "
        "ORDER BY open_time"
    )
    assert len(stored) == 1
    assert stored[0]["open_time"] == closed
    assert (
        stored[0]["open"],
        stored[0]["high"],
        stored[0]["low"],
        stored[0]["close"],
        stored[0]["volume"],
    ) == OHLCV

    # The write reached the table only through upsert_closed: the ingest role
    # holds EXECUTE-only, so a direct INSERT is rejected with 42501.
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError) as excinfo:
        await ingest_conn.execute(
            "INSERT INTO public.candles "
            "(exchange, instrument, timeframe, open_time, open, high, low, close, volume) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
            "binance",
            "BTC/USDT",
            "1h",
            forming,
            *OHLCV,
        )
    assert excinfo.value.sqlstate == "42501"


async def test_repeat_poll_is_idempotent_and_changes_no_row(
    ingest_engine, owner_conn: asyncpg.Connection
):
    now, closed, forming = _forming_and_closed()
    rows = [_row(closed), _row(forming)]

    first = await _poll(ingest_engine, rows, now)
    before = await owner_conn.fetch(
        "SELECT open_time, open, high, low, close, volume FROM public.candles"
    )

    second = await _poll(ingest_engine, rows, now)
    after = await owner_conn.fetch(
        "SELECT open_time, open, high, low, close, volume FROM public.candles"
    )

    assert first.written is True
    # ON CONFLICT DO NOTHING: the second poll stores no duplicate and the stored
    # OHLCV is byte-identical.
    assert second.written is False
    assert second.open_time == closed
    assert len(before) == len(after) == 1
    assert [tuple(row) for row in before] == [tuple(row) for row in after]


async def test_forming_bar_is_never_written(
    ingest_engine, owner_conn: asyncpg.Connection
):
    now, _, forming = _forming_and_closed()

    # A page containing only the still-forming bar: nothing is selected, nothing
    # is written, and no 23514 rejection is provoked.
    result = await _poll(ingest_engine, [_row(forming)], now)

    assert result.open_time is None
    assert result.written is False
    assert await owner_conn.fetchval("SELECT count(*) FROM public.candles") == 0

    # And no stored candle closes after now() (success criterion #5).
    assert (
        await owner_conn.fetchval(
            "SELECT count(*) FROM public.candles "
            "WHERE open_time + public.timeframe_interval(timeframe) > now()"
        )
        == 0
    )
