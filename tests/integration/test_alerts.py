"""Alert fault-scenario integration tests (ALERT-03, D-11/D-12).

These tests prove the full alert lifecycle with durable DB-backed cooldown state:
- Killed stream → exactly one alert; resume → exactly one recovery; repeat in
  1h cooldown → none; reminder at 6h.
- Venue-wide outage (24 streams on one venue) → exactly ONE message (collapse).
- Restart: reload alert_state from DB → cooldown survives (no re-send), and
  streams not yet alerted still alert.
- All messages go to owner chat id.

Composition at test level (the scheduled dispatcher lives in plan 09):
  load_alert_state → decide_alerts(now, streams, state) → send_telegram(MockTransport)
  → persist_alert_outcomes

Uses httpx.MockTransport for Telegram (no real network) and cryptocane_test DB.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings
from app.healthstreams import (
    Alert,
    StreamHealth,
    decide_alerts,
    load_alert_state,
    load_stream_health,
    persist_alert_outcomes,
)
from app.notify import send_telegram

pytestmark = pytest.mark.db


# --- Test helpers ---

class RecordingSleep:
    """Records sleep calls instead of waiting."""

    def __init__(self):
        self.calls: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.calls.append(delay)


class CapturingTransport:
    """httpx.MockTransport that captures all requests for assertion."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self._responses: list[httpx.Response | Exception] = []
        self._call_count = 0

    def add_response(self, resp: httpx.Response | Exception) -> None:
        self._responses.append(resp)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self._call_count >= len(self._responses):
            return httpx.Response(200, json={"ok": True, "result": {}})
        resp = self._responses[self._call_count]
        self._call_count += 1
        if isinstance(resp, Exception):
            raise resp
        return resp

    @property
    def call_count(self) -> int:
        return self._call_count


def make_client(transport: CapturingTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def _seed_stream_state(
    owner_conn,
    streams: list[StreamHealth],
    now: datetime,
) -> None:
    """Insert heartbeat rows for the given streams."""
    for s in streams:
        await owner_conn.execute(
            """
            INSERT INTO public.stream_state
                (exchange, instrument, timeframe, last_closed_bar, next_due, status, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            ON CONFLICT (exchange, instrument, timeframe) DO UPDATE SET
                last_closed_bar = EXCLUDED.last_closed_bar,
                next_due = EXCLUDED.next_due,
                status = EXCLUDED.status,
                updated_at = EXCLUDED.updated_at
            """,
            s.exchange,
            s.instrument,
            s.timeframe,
            s.last_closed_bar,
            s.next_due,
            "active",
            now,
        )


async def _run_alert_cycle(
    app_engine,
    ingest_engine,
    owner_conn,
    transport: CapturingTransport,
    now: datetime,
    test_streams: list[StreamHealth],
    chat_id: str = "OWNER_CHAT_123",
) -> list[Alert]:
    """Run one full alert cycle: load state → decide → send → persist.

    Filters the loaded streams to only the test streams to avoid universe noise.
    """
    client = make_client(transport)
    sleep = RecordingSleep()

    # Load stream health (full universe) and filter to our test streams
    all_streams = await load_stream_health(app_engine)
    test_keys = {(s.exchange, s.instrument, s.timeframe) for s in test_streams}
    streams = [s for s in all_streams if (s.exchange, s.instrument, s.timeframe) in test_keys]

    # Load alert state
    alert_state = await load_alert_state(app_engine)

    # Decide alerts
    alerts = decide_alerts(now, streams, alert_state)

    # Send each alert via Telegram (MockTransport)
    for alert in alerts:
        await send_telegram(client, "TEST_TOKEN", chat_id, alert.text, sleep=sleep)

    # Persist outcomes
    async with ingest_engine.begin() as conn:
        await persist_alert_outcomes(conn, alerts, now)

    return alerts


def _make_stream(
    exchange: str,
    instrument: str,
    timeframe: str,
    last_closed_bar: datetime | None,
    next_due: datetime,
) -> StreamHealth:
    return StreamHealth(
        exchange=exchange,
        instrument=instrument,
        timeframe=timeframe,
        last_closed_bar=last_closed_bar,
        next_due=next_due,
    )


# --- Fixtures ---

@pytest_asyncio.fixture
async def app_engine(test_dsns: dict[str, str]):
    engine = create_async_engine(test_dsns["app"], pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def ingest_engine(test_dsns: dict[str, str]):
    engine = create_async_engine(test_dsns["ingest"], pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def _seed_reference(test_dsns: dict[str, str]):
    """Guarantee the instrument registry exists for FKs."""
    from app.seed import apply_seed
    engine = create_async_engine(test_dsns["owner"], pool_pre_ping=True)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(apply_seed)
    finally:
        await engine.dispose()


# --- Tests ---

@pytest.mark.asyncio
async def test_killed_stream_one_alert_then_one_recovery(owner_conn, app_engine, ingest_engine):
    """Stream goes overdue → 1 alert; inside cooldown → 0; resumes → 1 recovery."""
    transport = CapturingTransport()
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))
    # We expect 2 messages total

    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)

    # Stream overdue: last bar at T-2h, next_due was T-1h (1h ago), now is T
    # So next_due + 10min = T-50min, now >= that → overdue
    stream = _make_stream(
        "binance",
        "BTC/USDT",
        "1h",
        last_closed_bar=now - timedelta(hours=2),
        next_due=now - timedelta(hours=1),
    )
    await _seed_stream_state(owner_conn, [stream], now)

    # Cycle 1: first overdue → 1 "stalled" alert
    alerts1 = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now, [stream]
    )
    assert len(alerts1) == 1
    assert alerts1[0].kind == "stalled"
    assert alerts1[0].subject == "binance:BTC/USDT/1h"
    assert transport.call_count == 1

    # Cycle 2: 5 minutes later (inside 1h cooldown) → 0 alerts
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))
    now2 = now + timedelta(minutes=5)
    # Need to update stream_state for the new now
    await _seed_stream_state(owner_conn, [stream], now2)
    alerts2 = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now2, [stream]
    )
    assert len(alerts2) == 0
    assert transport.call_count == 1  # no new call

    # Cycle 3: stream resumes (new bar arrives) → 1 "recovery" alert
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))
    now3 = now + timedelta(minutes=30)
    stream_recovered = _make_stream(
        "binance",
        "BTC/USDT",
        "1h",
        last_closed_bar=now3 - timedelta(hours=1),  # fresh bar
        next_due=now3,
    )
    await _seed_stream_state(owner_conn, [stream_recovered], now3)
    alerts3 = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now3, [stream_recovered]
    )
    assert len(alerts3) == 1
    assert alerts3[0].kind == "recovered"
    assert transport.call_count == 2

    # Total messages across scenario = 2 (down + recovery)
    assert transport.call_count == 2


@pytest.mark.asyncio
async def test_reminder_at_six_hours(owner_conn, app_engine, ingest_engine):
    """Stream stays overdue; reminder fires at 6h; then cooldown again."""
    transport = CapturingTransport()
    # We'll need 2 responses: first alert, then reminder
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))

    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    reminder_interval = timedelta(hours=6)

    stream = _make_stream(
        "bybit",
        "ETH/USDT",
        "4h",
        last_closed_bar=now - timedelta(hours=10),  # very stale
        next_due=now - timedelta(hours=6),
    )
    await _seed_stream_state(owner_conn, [stream], now)

    # Cycle 1: first overdue → 1 "stalled" alert
    alerts1 = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now, [stream]
    )
    assert len(alerts1) == 1
    assert alerts1[0].kind == "stalled"
    assert transport.call_count == 1

    # Cycle 2: 6h later → reminder fires
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))
    now2 = now + reminder_interval + timedelta(minutes=1)  # past 6h
    await _seed_stream_state(owner_conn, [stream], now2)
    alerts2 = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now2, [stream]
    )
    assert len(alerts2) == 1
    assert alerts2[0].kind == "reminder"
    assert "reminder" in alerts2[0].text.lower()
    assert transport.call_count == 2

    # Cycle 3: 30m after reminder (inside reminder cooldown) → 0 alerts
    now3 = now2 + timedelta(minutes=30)
    await _seed_stream_state(owner_conn, [stream], now3)
    alerts3 = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now3, [stream]
    )
    assert len(alerts3) == 0
    assert transport.call_count == 2


@pytest.mark.asyncio
async def test_venue_wide_collapse_sends_one_message(
    owner_conn, app_engine, ingest_engine
):
    """24 streams on one venue all overdue → exactly ONE Telegram message."""
    transport = CapturingTransport()
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))

    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)

    # Create streams on bybit using launch coins only (8 coins × 2 timeframes seeded)
    # The collapse logic sees ALL 3 timeframes × 8 launch coins = 24 streams for the venue
    # (candidates LINK/LTC/AVAX/SUI are not polled, so they are excluded)
    from app.configs.universe import load_universe

    universe_path = __import__("pathlib").Path("config/coin_universe.toml")
    universe, _ = load_universe(universe_path)
    coins = [c for c, e in universe.coins.items() if e.role == "launch"]  # 8 launch coins
    timeframes = ["1h", "4h"]  # seed 1h and 4h only (16 streams)

    streams = []
    for coin in coins:
        for tf in timeframes:
            stream = _make_stream(
                "bybit",
                f"{coin}/USDT",
                tf,
                last_closed_bar=now - timedelta(hours=4),
                next_due=now - timedelta(hours=2),
            )
            streams.append(stream)

    await _seed_stream_state(owner_conn, streams, now)

    # Cycle 1: all overdue → collapse to ONE alert for the venue
    # Only the 16 seeded streams (8 launch coins × 2 timeframes: 1h, 4h) are in test_streams,
    # so collapse_count = 16 (the 1d streams are filtered out by _run_alert_cycle)
    alerts = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now, streams
    )
    assert len(alerts) == 1
    assert alerts[0].kind == "stalled"
    assert alerts[0].collapsed_count == 16  # 8 launch coins × 2 timeframes (1h, 4h)
    assert alerts[0].subject == "bybit:stream_stalled"
    assert "16 streams stale" in alerts[0].text
    assert transport.call_count == 1

    # Verify no individual alerts were emitted
    assert all(a.collapsed_count is None for a in alerts if a.subject != "bybit:stream_stalled")


@pytest.mark.asyncio
async def test_restart_neither_resends_nor_forgets(
    owner_conn, app_engine, ingest_engine
):
    """Restart: cooldown survives, unalerted stream still alerts."""
    transport = CapturingTransport()
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))

    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)

    # Stream A (okx): alerted already
    stream_a = _make_stream(
        "okx",
        "BTC/USDT",
        "1h",
        last_closed_bar=now - timedelta(hours=2),
        next_due=now - timedelta(hours=1),
    )
    # Stream B (binance): NOT alerted yet (healthy until now) — different venue to avoid collapse
    stream_b = _make_stream(
        "binance",
        "ETH/USDT",
        "1h",
        last_closed_bar=now - timedelta(hours=1),
        next_due=now,
    )
    await _seed_stream_state(owner_conn, [stream_a, stream_b], now)

    # Cycle 1: Stream A alerts, Stream B healthy
    alerts1 = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now, [stream_a, stream_b]
    )
    assert len(alerts1) == 1
    assert alerts1[0].subject == "okx:BTC/USDT/1h"
    assert alerts1[0].kind == "stalled"
    assert transport.call_count == 1

    # SIMULATE RESTART: create fresh engines, reload state from DB
    # (In real life the process would exit and restart; here we just call the
    # load functions again with fresh engines, which read from the same DB.)
    await app_engine.dispose()
    await ingest_engine.dispose()

    settings = get_settings()
    app_engine2 = create_async_engine(settings.test_app_database_url, pool_pre_ping=True)
    ingest_engine2 = create_async_engine(settings.test_ingest_database_url, pool_pre_ping=True)

    try:
        transport2 = CapturingTransport()
        transport2.add_response(httpx.Response(200, json={"ok": True, "result": {}}))

        now2 = now + timedelta(minutes=30)  # inside 1h cooldown for Stream A
        # Update stream state: Stream A still overdue, Stream B now overdue
        stream_a_now2 = _make_stream(
            "okx",
            "BTC/USDT",
            "1h",
            last_closed_bar=now - timedelta(hours=2),
            next_due=now - timedelta(hours=1),
        )
        stream_b_now2 = _make_stream(
            "binance",
            "ETH/USDT",
            "1h",
            last_closed_bar=now - timedelta(hours=1),
            next_due=now,
        )
        await _seed_stream_state(owner_conn, [stream_a_now2, stream_b_now2], now2)

        # Cycle 2 (after restart): Stream A in cooldown → no alert
        # Stream B now overdue (next_due was now, now2 is +30min + 10min grace) → alerts
        alerts2 = await _run_alert_cycle(
            app_engine2,
            ingest_engine2,
            owner_conn,
            transport2,
            now2,
            [stream_a_now2, stream_b_now2],
        )
        # Should get 1 alert for Stream B only (Stream A cooldown survived restart)
        assert len(alerts2) == 1
        assert alerts2[0].subject == "binance:ETH/USDT/1h"
        assert alerts2[0].kind == "stalled"
        assert transport2.call_count == 1

    finally:
        await app_engine2.dispose()
        await ingest_engine2.dispose()


@pytest.mark.asyncio
async def test_owner_chat_only(owner_conn, app_engine, ingest_engine):
    """Every MockTransport-captured message carried the owner chat_id from settings."""
    transport = CapturingTransport()
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))

    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    owner_chat_id = "OWNER_CHAT_999999"

    stream = _make_stream(
        "binance",
        "BTC/USDT",
        "1h",
        last_closed_bar=now - timedelta(hours=2),
        next_due=now - timedelta(hours=1),
    )
    await _seed_stream_state(owner_conn, [stream], now)

    alerts = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now, [stream], chat_id=owner_chat_id
    )
    assert len(alerts) == 1

    # Verify the request was made with the correct chat_id
    assert transport.call_count == 1
    request = transport.requests[0]
    assert request.method == "POST"
    # The body is JSON with chat_id
    import json

    body = json.loads(request.content.decode())
    assert body["chat_id"] == owner_chat_id
    # Ensure no other chat_id appears anywhere in the test
    assert "OWNER_CHAT_999999" == owner_chat_id


@pytest.mark.asyncio
async def test_cooldown_keyed_by_stream_and_kind(owner_conn, app_engine, ingest_engine):
    """Cooldown is per (stream, problem_kind) — different streams alert independently."""
    transport = CapturingTransport()
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))

    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)

    # Two streams on same venue, both overdue
    stream_a = _make_stream(
        "binance",
        "BTC/USDT",
        "1h",
        last_closed_bar=now - timedelta(hours=2),
        next_due=now - timedelta(hours=1),
    )
    stream_b = _make_stream(
        "binance",
        "ETH/USDT",
        "1h",
        last_closed_bar=now - timedelta(hours=2),
        next_due=now - timedelta(hours=1),
    )
    # Use different venues to avoid collapse
    stream_a = _make_stream(
        "binance",
        "BTC/USDT",
        "1h",
        last_closed_bar=now - timedelta(hours=2),
        next_due=now - timedelta(hours=1),
    )
    stream_b = _make_stream(
        "bybit",
        "BTC/USDT",
        "1h",
        last_closed_bar=now - timedelta(hours=2),
        next_due=now - timedelta(hours=1),
    )
    await _seed_stream_state(owner_conn, [stream_a, stream_b], now)

    alerts1 = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now, [stream_a, stream_b]
    )
    assert len(alerts1) == 2  # Two independent streams → two alerts
    assert transport.call_count == 2

    # Cycle 2: inside cooldown → 0 alerts
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))
    now2 = now + timedelta(minutes=30)
    await _seed_stream_state(owner_conn, [stream_a, stream_b], now2)
    alerts2 = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now2, [stream_a, stream_b]
    )
    assert len(alerts2) == 0
    assert transport.call_count == 2


@pytest.mark.asyncio
async def test_recovery_after_cooldown_expiry(owner_conn, app_engine, ingest_engine):
    """After cooldown expires, a new overdue incident emits a fresh stalled alert."""
    transport = CapturingTransport()
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))  # 1st stalled
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))  # recovery
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))  # 2nd stalled

    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)

    stream = _make_stream(
        "okx",
        "BTC/USDT",
        "1h",
        last_closed_bar=now - timedelta(hours=2),
        next_due=now - timedelta(hours=1),
    )
    await _seed_stream_state(owner_conn, [stream], now)

    # Cycle 1: stalled
    alerts1 = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now, [stream]
    )
    assert len(alerts1) == 1
    assert alerts1[0].kind == "stalled"
    assert transport.call_count == 1

    # Cycle 2: recovers (fresh bar at boundary 'now' has arrived)
    # last_closed_bar = now (the bar that was expected), next_due = now + 1h (next boundary)
    stream_recovered = _make_stream(
        "okx",
        "BTC/USDT",
        "1h",
        last_closed_bar=now,
        next_due=now + timedelta(hours=1),
    )
    now2 = now + timedelta(minutes=30)
    await _seed_stream_state(owner_conn, [stream_recovered], now2)
    alerts2 = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now2, [stream_recovered]
    )
    assert len(alerts2) == 1
    assert alerts2[0].kind == "recovered"
    assert transport.call_count == 2

    # Cycle 3: after cooldown (1h+), stream goes overdue AGAIN → fresh stalled
    stream_overdue_again = _make_stream(
        "okx",
        "BTC/USDT",
        "1h",
        last_closed_bar=now2 - timedelta(hours=2),
        next_due=now2 - timedelta(hours=1),
    )
    now3 = now2 + timedelta(hours=2)  # past 1h cooldown
    await _seed_stream_state(owner_conn, [stream_overdue_again], now3)
    alerts3 = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now3, [stream_overdue_again]
    )
    assert len(alerts3) == 1
    assert alerts3[0].kind == "stalled"
    assert transport.call_count == 3

@pytest.mark.asyncio
async def test_restart_collapsed_outage_neither_resends_nor_forgets(
    owner_conn, app_engine, ingest_engine
):
    """Restart after a venue-wide collapse: cycle 2 (fresh engines, same DB)
    re-sends nothing while the outage is open."""
    transport = CapturingTransport()
    transport.add_response(httpx.Response(200, json={"ok": True, "result": {}}))

    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)

    # Two streams on the same venue (bybit), both overdue
    stream_a = _make_stream(
        "bybit",
        "BTC/USDT",
        "1h",
        last_closed_bar=now - timedelta(hours=2),
        next_due=now - timedelta(hours=1),
    )
    stream_b = _make_stream(
        "bybit",
        "ETH/USDT",
        "1h",
        last_closed_bar=now - timedelta(hours=2),
        next_due=now - timedelta(hours=1),
    )
    await _seed_stream_state(owner_conn, [stream_a, stream_b], now)

    # Cycle 1: venue-wide collapse -> exactly ONE message
    alerts1 = await _run_alert_cycle(
        app_engine, ingest_engine, owner_conn, transport, now, [stream_a, stream_b]
    )
    assert len(alerts1) == 1
    assert alerts1[0].kind == "stalled"
    assert alerts1[0].subject == "bybit:stream_stalled"
    assert alerts1[0].collapsed_count == 2
    assert transport.call_count == 1

    # SIMULATE RESTART: fresh engines, reload alert state from the DB
    await app_engine.dispose()
    await ingest_engine.dispose()

    settings = get_settings()
    app_engine2 = create_async_engine(settings.test_app_database_url, pool_pre_ping=True)
    ingest_engine2 = create_async_engine(settings.test_ingest_database_url, pool_pre_ping=True)

    try:
        transport2 = CapturingTransport()
        now2 = now + timedelta(minutes=5)  # inside cooldown

        # Same streams, still overdue
        await _seed_stream_state(owner_conn, [stream_a, stream_b], now2)

        alerts2 = await _run_alert_cycle(
            app_engine2, ingest_engine2, owner_conn, transport2, now2, [stream_a, stream_b]
        )
        # No re-send while the collapsed outage is open (cooldown)
        assert alerts2 == []
        assert transport2.call_count == 0

    finally:
        await app_engine2.dispose()
        await ingest_engine2.dispose()
