"""Catch-up write path in the ingest worker must pass an aware UTC datetime.

The adapter seam returns OHLCV rows as ``[open_time_ms, o, h, l, c, v]`` — an
integer epoch-ms timestamp. ``public.upsert_closed`` takes ``p_open_time
timestamptz``, so the worker has to convert at the boundary with
``poller.to_utc``; handing asyncpg the raw int raises and the bar is never
written. The same value feeds ``next_due``, where ``int + timedelta`` is a
``TypeError``.

This test drives ``_run_venue_task`` through its catch-up branch with a fake
engine (no DB, no network) and asserts the upsert parameters carry a timezone-
aware ``datetime`` and that the catch-up loop advances without logging a write
failure. It fails on the pre-fix code: the recorded ``open_time`` is an ``int``
and the next-due update logs ``catch-up write failed``.
"""
from __future__ import annotations

import asyncio
import logging
import random
from datetime import UTC, datetime, timedelta

from app.ingest import poller
from app.workers.ingest import _run_venue_task, _VenueConfig

TIMEFRAME = "1h"


class _Scalar:
    """Minimal stand-in for a SQLAlchemy ``Result`` on a single row/column."""

    def __init__(self, value):
        self._value = value

    def scalar_one(self):
        return self._value

    def scalar_one_or_none(self):
        return self._value


class _RecordingConnection:
    """Async connection double: answers the max(open_time) probe, records upserts.

    The ``SELECT max(open_time)`` probe carries ``ex``/``inst``/``tf`` params and
    enables the catch-up branch; the upsert carries ``open_time``. Each upsert's
    parameters are recorded and the stop event is set so the live loop is skipped
    once the catch-up write has been observed.
    """

    def __init__(self, last_open: datetime, recorded: list[dict], stop, stop_after: int = 1):
        self._last_open = last_open
        self._recorded = recorded
        self._stop = stop
        self._stop_after = stop_after
        self.heartbeats: list[dict] = []

    async def execute(self, statement, params=None):
        if "record_heartbeat" in str(statement):
            self.heartbeats.append(dict(params or {}))
            return _Scalar(None)
        if not params or "open_time" not in params:
            return _Scalar(self._last_open)
        self._recorded.append(dict(params))
        if len(self._recorded) >= self._stop_after:
            self._stop.set()
        return _Scalar(True)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


class _FakeEngine:
    """Engine double: ``connect()`` and ``begin()`` both yield the same connection."""

    def __init__(self, conn: _RecordingConnection):
        self._conn = conn

    def connect(self):
        return self._conn

    def begin(self):
        return self._conn


class _StubAdapter:
    """Adapter seam double: fixed ascending rows, honouring ``since_ms``."""

    def __init__(self, rows: list[list]):
        self._rows = rows
        self.client = object()
        self.requests: list[tuple[int, int]] = []

    def native_symbol(self, instrument: str) -> str:
        return instrument.replace("/", "")

    def fetch_page(self, native_symbol: str, timeframe: str, since_ms: int, limit: int):
        self.requests.append((since_ms, limit))
        return [list(row) for row in self._rows if row[0] >= since_ms][:limit]


def _epoch_ms(value: datetime) -> int:
    return int(value.timestamp() * 1000)


async def test_catch_up_upsert_passes_aware_utc_open_time(caplog):
    now = datetime.now(UTC)
    last_open = (now - timedelta(hours=2)).replace(microsecond=0)
    closed_open = last_open + timedelta(hours=1)
    tf_ms = poller.timeframe_ms(TIMEFRAME)

    rows = [
        [_epoch_ms(closed_open), 100.0, 101.0, 99.0, 100.5, 12.5],
        [_epoch_ms(now), 100.5, 102.0, 100.0, 101.5, 13.5],  # still forming
    ]

    recorded: list[dict] = []
    stop = asyncio.Event()
    conn = _RecordingConnection(last_open=last_open, recorded=recorded, stop=stop)
    venue_cfg = _VenueConfig(
        venue="binance",
        adapter=_StubAdapter(rows),
        instruments=["BTC/USDT"],
        timeframes=[TIMEFRAME],
    )

    with caplog.at_level(logging.WARNING):
        await _run_venue_task(
            stop=stop,
            ingest_eng=_FakeEngine(conn),
            hc_client=None,
            venue_cfg=venue_cfg,
            settings=None,
            rng=random.Random(0),
            hc_throttle={"last": -1e18},
            skew_state={"last_check": 0.0},
            empty_counts={},
            inactive_skipped=set(),
        )

    assert len(recorded) == 1, f"expected exactly one catch-up upsert, got {recorded!r}"
    params = recorded[0]

    open_time = params["open_time"]
    assert isinstance(open_time, datetime), (
        f"upsert_closed takes timestamptz; got {type(open_time).__name__} "
        f"({open_time!r}) — the worker must convert epoch-ms with poller.to_utc"
    )
    assert open_time.tzinfo is not None, "open_time must be timezone-aware (UTC)"
    assert open_time == datetime.fromtimestamp(_epoch_ms(closed_open) / 1000, tz=UTC)
    assert tf_ms == 3_600_000

    assert "catch-up write failed" not in caplog.text, (
        "catch-up loop raised after the write — next_due update must use a "
        "datetime, not the raw epoch-ms int"
    )


def test_to_utc_is_reachable_through_the_poller_module():
    """``poller.to_utc`` is the conversion the worker relies on (re-exported name)."""
    assert poller.to_utc(0) == datetime(1970, 1, 1, tzinfo=UTC)


async def test_catch_up_writes_every_closed_bar_in_one_bounded_page(caplog):
    """Catch-up fetches the bounded page once and writes each closed bar in it.

    Regression: the pre-fix loop requested ``FETCH_BARS`` (2) rows, wrote only
    the newest closed bar, then advanced the cursor by one interval — so the
    resume-point bar was skipped and a multi-day catch-up issued one exchange
    request per bar (Bybit rate-limited it at retCode 10006).
    """
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    last_open = now - timedelta(hours=4)
    closed_opens = [last_open + timedelta(hours=i) for i in range(1, 4)]
    forming_open = now

    rows = [
        [_epoch_ms(open_time), 100.0 + i, 101.0, 99.0, 100.5, 12.5]
        for i, open_time in enumerate([*closed_opens, forming_open])
    ]

    recorded: list[dict] = []
    stop = asyncio.Event()
    conn = _RecordingConnection(
        last_open=last_open, recorded=recorded, stop=stop, stop_after=3
    )
    adapter = _StubAdapter(rows)
    venue_cfg = _VenueConfig(
        venue="binance",
        adapter=adapter,
        instruments=["BTC/USDT"],
        timeframes=[TIMEFRAME],
    )

    with caplog.at_level(logging.WARNING):
        await _run_venue_task(
            stop=stop,
            ingest_eng=_FakeEngine(conn),
            hc_client=None,
            venue_cfg=venue_cfg,
            settings=None,
            rng=random.Random(0),
            hc_throttle={"last": -1e18},
            skew_state={"last_check": 0.0},
            empty_counts={},
            inactive_skipped=set(),
        )

    assert len(recorded) == 3, (
        f"expected all three closed catch-up bars to be written, got "
        f"{[p['open_time'] for p in recorded]!r}"
    )
    assert [p["open_time"] for p in recorded] == closed_opens
    assert adapter.requests, "catch-up never called the adapter"
    assert len(adapter.requests) == 1, (
        f"catch-up should fetch the whole remaining window in one bounded page, "
        f"not one request per bar: {adapter.requests!r}"
    )
    assert adapter.requests[0][1] == 3, (
        "catch-up must request the remaining bounded window (3 bars here), "
        f"not FETCH_BARS: {adapter.requests!r}"
    )
    assert all(p["open"].__class__.__name__ == "Decimal" for p in recorded), (
        "catch-up OHLCV parameters must be Decimal like the live poll path"
    )
    assert "catch-up write failed" not in caplog.text


async def test_catch_up_records_stream_heartbeat_for_each_written_bar():
    """Catch-up must refresh stream_state, not only append candles.

    Regression: catch-up upserted closed bars without calling heartbeat_stream,
    leaving any existing stream_state row with a stale last_closed_bar/next_due
    after a worker restart — load_stream_health could then report the stream
    overdue even though catch-up had just stored its newer bars.
    """
    now = datetime.now(UTC)
    anchor = now.replace(minute=0, second=0, microsecond=0)
    last_open = anchor - timedelta(hours=4)
    closed_opens = [anchor - timedelta(hours=3), anchor - timedelta(hours=2)]
    rows = [
        [_epoch_ms(open_time), 100.0 + i, 101.0, 99.0, 100.5, 12.5]
        for i, open_time in enumerate(closed_opens)
    ]

    recorded: list[dict] = []
    stop = asyncio.Event()
    conn = _RecordingConnection(
        last_open=last_open, recorded=recorded, stop=stop, stop_after=2
    )
    venue_cfg = _VenueConfig(
        venue="binance",
        adapter=_StubAdapter(rows),
        instruments=["BTC/USDT"],
        timeframes=[TIMEFRAME],
    )

    await _run_venue_task(
        stop=stop,
        ingest_eng=_FakeEngine(conn),
        hc_client=None,
        venue_cfg=venue_cfg,
        settings=None,
        rng=random.Random(0),
        hc_throttle={"last": -1e18},
        skew_state={"last_check": 0.0},
        empty_counts={},
        inactive_skipped=set(),
    )

    assert len(recorded) == 2
    assert len(conn.heartbeats) == 2, (
        "catch-up must record one stream_state heartbeat per written bar; "
        f"got {conn.heartbeats!r}"
    )
    assert [hb["last_closed_bar"] for hb in conn.heartbeats] == closed_opens
    assert [hb["next_due"] for hb in conn.heartbeats] == [
        open_time + timedelta(hours=2) for open_time in closed_opens
    ]
    assert all(
        hb["exchange"] == "binance"
        and hb["instrument"] == "BTC/USDT"
        and hb["timeframe"] == TIMEFRAME
        and hb["status"] == "active"
        for hb in conn.heartbeats
    )
