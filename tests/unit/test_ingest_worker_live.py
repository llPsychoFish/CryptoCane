"""Live poll heartbeat must commit inside the same transaction as the bar.

Regression: ``heartbeat_stream(wconn, ...)`` was called after the
``async with ingest_eng.begin()`` block exited and closed the connection, so
the first new live bar would crash the venue task. This fake connection
enforces that ``record_heartbeat`` runs while the write transaction is open.
"""
from __future__ import annotations

import asyncio
import random
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.workers import ingest as ingest_mod
from app.workers.ingest import _run_venue_task, _VenueConfig

TIMEFRAME = "1h"


class _Scalar:
    def __init__(self, value):
        self._value = value

    def scalar_one(self):
        return self._value

    def scalar_one_or_none(self):
        return self._value


class _Connection:
    def __init__(self, last_open, upserts, heartbeats, stop):
        self._last_open = last_open
        self._upserts = upserts
        self._heartbeats = heartbeats
        self._stop = stop
        self.tx_open = False

    async def execute(self, statement, params=None):
        sql = str(statement)
        params = params or {}
        if "record_heartbeat" in sql:
            if not self.tx_open:
                raise RuntimeError(
                    "record_heartbeat executed outside the upsert transaction"
                )
            self._heartbeats.append(dict(params))
            self._stop.set()
            return _Scalar(None)
        if "upsert_closed" in sql:
            self._upserts.append(dict(params))
            return _Scalar(True)
        return _Scalar(self._last_open)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    def begin(self):
        conn = self

        class _Tx:
            async def __aenter__(self_inner):
                conn.tx_open = True
                return conn

            async def __aexit__(self_inner, *exc_info):
                conn.tx_open = False
                return False

        return _Tx()


class _Engine:
    def __init__(self, conn):
        self._conn = conn

    def connect(self):
        return self._conn

    def begin(self):
        return self._conn.begin()


class _StubAdapter:
    def __init__(self, rows):
        self._rows = rows
        self.client = SimpleNamespace(markets={"BTC/USDT": {"active": True}})
        self.requests: list[tuple[int, int]] = []

    def native_symbol(self, instrument: str) -> str:
        return instrument.replace("/", "")

    def fetch_page(self, native_symbol: str, timeframe: str, since_ms: int, limit: int):
        self.requests.append((since_ms, limit))
        return [list(row) for row in self._rows if row[0] >= since_ms][:limit]


def _epoch_ms(value: datetime) -> int:
    return int(value.timestamp() * 1000)


async def test_live_write_records_heartbeat_in_the_same_transaction(monkeypatch):
    now = datetime.now(UTC)
    anchor = now.replace(minute=0, second=0, microsecond=0)
    closed_open = anchor - timedelta(hours=1)
    forming_open = anchor
    rows = [
        [_epoch_ms(closed_open), 100.0, 101.0, 99.0, 100.5, 12.5],
        [_epoch_ms(forming_open), 100.5, 102.0, 100.0, 101.5, 13.5],
    ]

    upserts: list[dict] = []
    heartbeats: list[dict] = []
    stop = asyncio.Event()
    # A last_open within the current bar makes the catch-up resume point future,
    # so the worker enters the live poll loop without a catch-up fetch.
    conn = _Connection(
        last_open=now - timedelta(minutes=30),
        upserts=upserts,
        heartbeats=heartbeats,
        stop=stop,
    )
    adapter = _StubAdapter(rows)
    cfg = _VenueConfig(
        venue="binance",
        adapter=adapter,
        instruments=["BTC/USDT"],
        timeframes=[TIMEFRAME],
    )

    monkeypatch.setattr(
        ingest_mod.poller,
        "poll_tick",
        lambda now_dt, tf: now_dt - timedelta(seconds=1),
    )
    monkeypatch.setattr(ingest_mod.poller, "JITTER_MAX", 0.0)

    async def fake_probe(engine):
        return True

    monkeypatch.setattr(ingest_mod, "probe", fake_probe)

    await asyncio.wait_for(
        _run_venue_task(
            stop=stop,
            ingest_eng=_Engine(conn),
            hc_client=None,
            venue_cfg=cfg,
            settings=SimpleNamespace(healthchecks_ping_url=None),
            rng=random.Random(0),
            hc_throttle={"last": -1e18},
            skew_state={"last_check": now.timestamp()},
            empty_counts={},
            inactive_skipped=set(),
        ),
        timeout=2.0,
    )

    assert len(upserts) == 1
    assert upserts[0]["instrument"] == "BTC/USDT"
    assert upserts[0]["open_time"] == closed_open
    assert len(heartbeats) == 1, (
        f"expected one stream heartbeat for the new live bar, got {heartbeats!r}"
    )
    assert heartbeats[0] == {
        "exchange": "binance",
        "instrument": "BTC/USDT",
        "timeframe": TIMEFRAME,
        "last_closed_bar": closed_open,
        "next_due": anchor + timedelta(hours=1),
        "status": "active",
    }
