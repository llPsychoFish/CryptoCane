"""Backfill integration tests against the real roles (D-01, DATA-01, DATA-03).

Every test runs against the separate ``cryptocane_test`` database and the real
``cryptocane_ingest`` / ``cryptocane_app`` roles (see ``tests/conftest.py``).

The adapter here is a small in-process test double at the adapter seam: it
returns fixed, valid ascending rows and does not pretend to be a captured
exchange response (captured real fixtures are plan 02-03's job).
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import asyncpg
import ccxt
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine

from app.cli import EXIT_OTHER_ERROR, backfill_exit_code
from app.ingest.backfill import BackfillAborted, backfill, backfill_pair, checksums

pytestmark = pytest.mark.db

TF_MS = 3_600_000


def _hour_start(hours_ago: int) -> datetime:
    """Start of the hour ``hours_ago`` ago — safely closed."""
    now = datetime.now(UTC)
    return now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=hours_ago)


def _row(
    open_time: datetime,
    *,
    open_: str = "100000",
    high: str = "100500",
    low: str = "99500",
    close: str = "100200",
    volume: str = "12.345",
) -> list:
    return [
        int(open_time.timestamp()) * 1000,
        Decimal(open_),
        Decimal(high),
        Decimal(low),
        Decimal(close),
        Decimal(volume),
    ]


class StubAdapter:
    """Test double at the adapter seam: fixed rows, ascending, honouring ``since``."""

    venue = "binance"
    page_size = 500
    quote_volume_index = 7

    def __init__(self, rows: list[list]):
        self._rows = [list(row) for row in rows]

    def native_symbol(self, instrument: str) -> str:
        return instrument.replace("/", "")

    def fetch_page(
        self, native_symbol: str, timeframe: str, since_ms: int, limit: int
    ) -> list[list]:
        return [list(row) for row in self._rows if row[0] >= since_ms][:limit]


class AllRowsAdapter(StubAdapter):
    """Returns every row at/after ``since`` — as if a venue ignored ``limit``.

    REST includes the in-progress candle even when asked only for closed bars;
    this double reproduces that so the client-side forming-bar filter is
    actually exercised.
    """

    def fetch_page(
        self, native_symbol: str, timeframe: str, since_ms: int, limit: int
    ) -> list[list]:
        return [list(row) for row in self._rows if row[0] >= since_ms]


class EndlessAdapter:
    """Always returns a full page — used only to trip the page cap."""

    venue = "binance"
    page_size = 2
    quote_volume_index = 7

    def native_symbol(self, instrument: str) -> str:
        return instrument.replace("/", "")

    def fetch_page(
        self, native_symbol: str, timeframe: str, since_ms: int, limit: int
    ) -> list[list]:
        return [
            [
                since_ms + i * TF_MS,
                Decimal("100000"),
                Decimal("100500"),
                Decimal("99500"),
                Decimal("100200"),
                Decimal("12.345"),
            ]
            for i in range(limit)
        ]


@pytest_asyncio.fixture
async def ingest_engine(test_dsns: dict[str, str]):
    """Async engine bound to the ingest role on ``cryptocane_test``."""
    engine = create_async_engine(test_dsns["ingest"], pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def app_engine_fixture(test_dsns: dict[str, str]):
    """Async engine bound to the app role (SELECT) on ``cryptocane_test``."""
    engine = create_async_engine(test_dsns["app"], pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


class _Client:
    """Minimal ccxt-client stand-in exposing only ``markets``."""

    def __init__(self, markets: dict):
        self.markets = markets


class GridStubAdapter:
    """Full-sweep test double: generates rows aligned to the requested timeframe."""

    page_size = 500
    quote_volume_index = 7

    def __init__(
        self,
        venue: str,
        *,
        bars: int = 3,
        markets: dict | None = None,
        complete: bool = False,
    ):
        self.venue = venue
        self.bars = bars
        self.client = _Client(markets) if markets is not None else None
        # ``complete`` mirrors a real venue: return every bar from ``since`` up
        # to now (the newest row is the still-forming bar, which the caller
        # filters out), instead of a fixed short page. A finished window then
        # resumes past its last stored bar and fetches nothing.
        self.complete = complete

    def native_symbol(self, instrument: str) -> str:
        return instrument.replace("/", "")

    def fetch_page(self, native_symbol, timeframe, since_ms, limit):
        tf_ms = {"1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}[timeframe]
        count = min(limit, self.bars)
        if self.complete:
            now_ms = int(datetime.now(UTC).timestamp() * 1000)
            count = min(limit, max(0, (now_ms - since_ms) // tf_ms))
        return [
            [since_ms + i * tf_ms, Decimal("100000"), Decimal("100500"),
             Decimal("99500"), Decimal("100200"), Decimal("12.345")]
            for i in range(count)
        ]


class FailingAdapter:
    """Every fetch raises a transient transport error, even after retries."""

    venue = "bybit"
    page_size = 500
    quote_volume_index = 7

    def native_symbol(self, instrument: str) -> str:
        return instrument.replace("/", "")

    def fetch_page(self, native_symbol, timeframe, since_ms, limit):
        raise ccxt.NetworkError("simulated exchange outage")


def _day_start(days_ago: int) -> datetime:
    now = datetime.now(UTC)
    return now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days_ago)


_DIGEST_SQL = """
SELECT md5(string_agg(
    concat_ws('|', exchange, instrument, timeframe, open_time::text,
              open::text, high::text, low::text, close::text, volume::text),
    ',' ORDER BY exchange, instrument, timeframe, open_time))
FROM public.candles
"""


async def _digest(conn: asyncpg.Connection) -> str | None:
    return await conn.fetchval(_DIGEST_SQL)


async def test_backfill_writes_only_via_upsert_closed(
    ingest_engine, ingest_conn: asyncpg.Connection, owner_conn: asyncpg.Connection
):
    rows = [_row(_hour_start(hours)) for hours in (6, 5, 4)]
    result = await backfill_pair(
        ingest_engine,
        StubAdapter(rows),
        "BTC/USDT",
        "1h",
        _hour_start(6),
        datetime.now(UTC),
    )

    assert result.rows_seen == 3
    assert result.rows_written == 3
    assert result.rows_rejected == 0
    assert result.first_bar == _hour_start(6)
    assert result.last_bar == _hour_start(4)

    stored = await owner_conn.fetch(
        "SELECT open, high, low, close, volume FROM public.candles "
        "WHERE exchange = 'binance' AND instrument = 'BTC/USDT' "
        "AND timeframe = '1h' ORDER BY open_time"
    )
    expected = (
        Decimal("100000"),
        Decimal("100500"),
        Decimal("99500"),
        Decimal("100200"),
        Decimal("12.345"),
    )
    assert [tuple(row) for row in stored] == [expected] * 3

    # The only write path: the ingest role cannot INSERT into candles directly.
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError) as excinfo:
        await ingest_conn.execute(
            "INSERT INTO public.candles "
            "(exchange, instrument, timeframe, open_time, open, high, low, close, volume) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
            "binance", "BTC/USDT", "1h", _hour_start(3),
            Decimal("100000"), Decimal("100500"), Decimal("99500"),
            Decimal("100200"), Decimal("12.345"),
        )
    assert excinfo.value.sqlstate == "42501"


async def test_backfill_drops_forming_bar(
    ingest_engine, owner_conn: asyncpg.Connection
):
    forming = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    rows = [
        _row(forming - timedelta(hours=2)),
        _row(forming - timedelta(hours=1)),
        _row(forming),  # still open at now -> must be dropped before the write
    ]
    result = await backfill_pair(
        ingest_engine,
        AllRowsAdapter(rows),
        "BTC/USDT",
        "1h",
        forming - timedelta(hours=2),
        forming + timedelta(hours=1),
    )

    assert result.rows_seen == 3
    assert result.rows_written == 2  # the closed rows landed; no page rollback
    assert result.rows_rejected == 0

    stored = [
        row["open_time"]
        for row in await owner_conn.fetch(
            "SELECT open_time FROM public.candles ORDER BY open_time"
        )
    ]
    assert stored == [forming - timedelta(hours=2), forming - timedelta(hours=1)]
    assert forming not in stored


async def test_backfill_rejected_row_falls_back(
    ingest_engine, owner_conn: asyncpg.Connection, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.WARNING, logger="app.ingest.backfill")
    bad_open = _hour_start(5)
    rows = [
        _row(_hour_start(6)),
        _row(bad_open, low="101000"),  # low > high -> candle_ohlc_sane 23514
        _row(_hour_start(4)),
    ]
    result = await backfill_pair(
        ingest_engine, StubAdapter(rows), "BTC/USDT", "1h", _hour_start(6), datetime.now(UTC)
    )

    assert result.rows_written == 2  # one bad bar did not discard the page
    assert result.rows_rejected == 1
    assert await owner_conn.fetchval("SELECT count(*) FROM public.candles") == 2

    messages = [record.getMessage() for record in caplog.records]
    assert any("sqlstate=23514" in message for message in messages)
    assert any(bad_open.isoformat() in message for message in messages)


async def test_backfill_idempotent_rerun(
    ingest_engine, app_conn: asyncpg.Connection
):
    rows = [_row(_hour_start(hours)) for hours in (6, 5, 4)]
    adapter = StubAdapter(rows)
    since, until = _hour_start(6), datetime.now(UTC)

    first = await backfill_pair(
        ingest_engine, adapter, "BTC/USDT", "1h", since, until, resume=False
    )
    count_before = await app_conn.fetchval("SELECT count(*) FROM public.candles")
    digest_before = await _digest(app_conn)

    second = await backfill_pair(
        ingest_engine, adapter, "BTC/USDT", "1h", since, until, resume=False
    )
    count_after = await app_conn.fetchval("SELECT count(*) FROM public.candles")
    digest_after = await _digest(app_conn)

    assert first.rows_written == 3
    assert second.rows_written == 0
    assert count_before == count_after == 3
    assert digest_before == digest_after


async def test_backfill_aborts_on_page_cap(ingest_engine):
    with pytest.raises(BackfillAborted):
        await backfill_pair(
            ingest_engine,
            EndlessAdapter(),
            "BTC/USDT",
            "1h",
            _hour_start(100),
            datetime.now(UTC),
            page_cap=3,
        )


async def test_full_sweep_two_coins_three_timeframes(
    ingest_engine, app_conn: asyncpg.Connection
):
    """A 2-coin x 3-timeframe sweep stores every row and reports not-listed."""
    adapters = {
        "binance": GridStubAdapter("binance"),
        "bybit": GridStubAdapter("bybit", markets={"BTC/USDT": {}}),
    }
    since, until = _day_start(4), datetime.now(UTC)

    results = await backfill(
        ingest_engine, adapters, ["BTC", "ETH"], ["1h", "4h", "1d"], since, until
    )

    written = sum(result.rows_written for result in results)
    stored = await app_conn.fetchval("SELECT count(*) FROM public.candles")
    # 9 written pairs (binance BTC+ETH, bybit BTC) x 3 bars each.
    assert written == 27
    assert stored == written

    not_listed = [result for result in results if result.note == "not listed"]
    assert {(r.exchange, r.instrument) for r in not_listed} == {("bybit", "ETH/USDT")}
    assert {r.timeframe for r in not_listed} == {"1h", "4h", "1d"}


async def test_idempotent_full_rerun(
    ingest_engine, app_engine_fixture, app_conn: asyncpg.Connection
):
    """DATA-03 / success criterion #1: an identical full sweep changes nothing."""
    adapters = {
        "binance": GridStubAdapter("binance", complete=True),
        "bybit": GridStubAdapter("bybit", complete=True),
        "okx": GridStubAdapter("okx", complete=True),
    }
    since, until = _day_start(4), datetime.now(UTC)
    timeframes = ["1h", "4h", "1d"]

    first = await backfill(ingest_engine, adapters, ["BTC"], timeframes, since, until)
    first_checksums = await checksums(app_engine_fixture)

    second = await backfill(ingest_engine, adapters, ["BTC"], timeframes, since, until)
    second_checksums = await checksums(app_engine_fixture)

    # One stored pair per (venue, timeframe), each with a real digest.
    assert len(first_checksums) == 9
    assert all(pair.digest for pair in first_checksums)

    # (a) the per-pair digest table is byte-identical after the re-run.
    assert first_checksums == second_checksums

    # (c) the first sweep filled the whole window; the identical second sweep
    # resumed past the last stored bar and wrote nothing.
    assert sum(result.rows_written for result in first) > 0
    assert sum(result.rows_written for result in second) == 0

    # (b) no duplicate (exchange, instrument, timeframe, open_time) rows.
    duplicates = await app_conn.fetchval(
        "SELECT count(*) FROM ("
        "  SELECT exchange, instrument, timeframe, open_time"
        "  FROM public.candles GROUP BY 1, 2, 3, 4 HAVING count(*) > 1"
        ") duplicates"
    )
    assert duplicates == 0


async def test_no_forming_bar_stored(
    ingest_engine, app_conn: asyncpg.Connection
):
    """Success criterion #5: no stored candle closes after now()."""
    forming = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    rows = [
        _row(forming - timedelta(hours=2)),
        _row(forming - timedelta(hours=1)),
        _row(forming),  # still open -> must not be stored
    ]
    await backfill_pair(
        ingest_engine,
        AllRowsAdapter(rows),
        "BTC/USDT",
        "1h",
        forming - timedelta(hours=2),
        forming + timedelta(hours=1),
    )

    violations = await app_conn.fetchval(
        "SELECT count(*) FROM public.candles "
        "WHERE open_time + public.timeframe_interval(timeframe) > now()"
    )
    assert violations == 0


async def test_failed_pair_is_isolated_and_run_exits_nonzero(
    ingest_engine, app_conn: asyncpg.Connection, monkeypatch
):
    """One venue that never recovers must not abort the pairs that can run.

    The good venue still stores its bars; the failing venue is recorded as a
    ``failed:`` pair and drives a non-zero exit code. Backoff sleeps are
    patched out so the test exercises the retry loop without waiting.
    """
    monkeypatch.setattr("time.sleep", lambda _delay: None)
    adapters = {
        "binance": GridStubAdapter("binance"),
        "bybit": FailingAdapter(),
    }

    results = await backfill(
        ingest_engine,
        adapters,
        ["BTC"],
        ["1h"],
        _day_start(2),
        datetime.now(UTC),
    )

    by_pair = {(result.exchange, result.timeframe): result for result in results}
    good = by_pair[("binance", "1h")]
    failed = by_pair[("bybit", "1h")]

    # The good pair finished and persisted its bars despite the other failing.
    assert good.rows_written == 3
    assert good.note is None
    stored = await app_conn.fetchval(
        "SELECT count(*) FROM public.candles WHERE exchange = 'binance'"
    )
    assert stored == 3

    # The failed pair is reported, writes nothing, and never aborts the sweep.
    assert failed.note is not None and failed.note.startswith("failed:")
    assert failed.rows_written == 0
    bybit_rows = await app_conn.fetchval(
        "SELECT count(*) FROM public.candles WHERE exchange = 'bybit'"
    )
    assert bybit_rows == 0

    # A failed pair makes the whole run exit non-zero.
    assert backfill_exit_code(results) == EXIT_OTHER_ERROR

    # ...and a clean run exits zero.
    clean = [result for result in results if result.exchange == "binance"]
    assert backfill_exit_code(clean) == 0


class RecordingGridAdapter(GridStubAdapter):
    """Grid stub that records the ``since`` of every page it is asked for."""

    def __init__(self, venue: str = "binance", **kwargs):
        super().__init__(venue, **kwargs)
        self.requests: list[int] = []

    def fetch_page(self, native_symbol, timeframe, since_ms, limit):
        self.requests.append(since_ms)
        return super().fetch_page(native_symbol, timeframe, since_ms, limit)


async def test_backfill_resumes_from_last_stored_bar(
    ingest_engine, app_conn: asyncpg.Connection
):
    """A half-finished pair continues at ``last_bar + timeframe``, not ``since``."""
    since, until = _day_start(4), datetime.now(UTC)

    first_adapter = RecordingGridAdapter()
    await backfill_pair(ingest_engine, first_adapter, "BTC/USDT", "1h", since, until)
    stored_first = await app_conn.fetchval(
        "SELECT min(open_time) FROM public.candles"
    )
    stored_last = await app_conn.fetchval("SELECT max(open_time) FROM public.candles")

    second_adapter = RecordingGridAdapter()
    result = await backfill_pair(
        ingest_engine, second_adapter, "BTC/USDT", "1h", since, until
    )

    expected_resume_ms = int(stored_last.timestamp() * 1000) + TF_MS
    assert second_adapter.requests[0] == expected_resume_ms
    assert stored_first == since  # already-stored history is never re-requested

    # The three bars written by the first pass are untouched.
    assert await app_conn.fetchval("SELECT count(*) FROM public.candles") == 3 + (
        result.rows_written
    )


async def test_backfill_replays_from_since_when_stored_history_is_stale(
    ingest_engine, app_conn: asyncpg.Connection
):
    """Stale tracer rows (history starts long after ``since``) do not skip history."""
    recent = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    rows = [_row(recent - timedelta(hours=h)) for h in (1, 2, 3)]
    await backfill_pair(
        ingest_engine,
        AllRowsAdapter(rows),
        "BTC/USDT",
        "1h",
        recent - timedelta(hours=3),
        datetime.now(UTC),
    )

    long_since = recent - timedelta(days=730)
    adapter = RecordingGridAdapter(bars=0)
    await backfill_pair(
        ingest_engine, adapter, "BTC/USDT", "1h", long_since, datetime.now(UTC)
    )

    # Stored history begins 2 years after the requested window, so the pair must
    # be re-requested from ``since`` — otherwise the gap is silently skipped.
    assert adapter.requests[0] == int(long_since.timestamp() * 1000)


async def test_backfill_full_replays_the_window(ingest_engine, app_conn: asyncpg.Connection):
    """``resume=False`` (CLI ``--full``) re-requests from ``since`` to repair gaps.

    The append-only write path means the replay cannot duplicate or rewrite the
    already-stored bars: it only fills what is missing.
    """
    since, until = _day_start(4), datetime.now(UTC)

    await backfill_pair(
        ingest_engine, RecordingGridAdapter(), "BTC/USDT", "1h", since, until
    )
    count_before = await app_conn.fetchval("SELECT count(*) FROM public.candles")

    adapter = RecordingGridAdapter()
    results = await backfill(
        ingest_engine, {"binance": adapter}, ["BTC"], ["1h"], since, until, resume=False
    )

    assert adapter.requests[0] == int(since.timestamp() * 1000)
    assert sum(result.rows_written for result in results) == 0
    assert await app_conn.fetchval("SELECT count(*) FROM public.candles") == count_before


async def test_fully_filtered_page_is_reported_and_exits_nonzero(
    ingest_engine, app_conn: asyncpg.Connection
):
    """A page with no writable row must not end the pair silently.

    Every returned bar is still forming, so the client-side filter drops the
    whole page. The loop used to break here with ``rows_written=0`` and a zero
    exit code, which reads as "history complete". The pair must carry a
    ``stopped:`` note and the sweep must exit non-zero.
    """
    forming = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    rows = [_row(forming), _row(forming + timedelta(hours=1))]

    result = await backfill_pair(
        ingest_engine,
        AllRowsAdapter(rows),
        "BTC/USDT",
        "1h",
        forming - timedelta(hours=2),
        forming + timedelta(hours=2),
    )

    assert result.rows_written == 0
    assert await app_conn.fetchval("SELECT count(*) FROM public.candles") == 0
    assert result.note is not None and result.note.startswith("stopped:")
    assert backfill_exit_code([result]) == EXIT_OTHER_ERROR
