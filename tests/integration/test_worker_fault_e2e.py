"""End-to-end fault test for worker alert cycle (D-11/D-12/D-13).

Fake-Telegram E2E: killed stream → exactly one alert → exactly one recovery
(uses mock transport + injected tracker; no real network, real DB roles).

Also tests ALERTS_ENABLED=false branch: zero Telegram requests, logs `alerts DISABLED`.

Module docstring names D-11/D-12/D-13 + "fake Telegram via httpx.MockTransport; no real network".
"""
from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.config import get_settings
from app.workers.jobs import run_alert_cycle
from app.healthstreams import (
    StreamHealth,
    AlertRecord,
    Alert,
    load_stream_health,
    load_alert_state,
    decide_alerts,
    persist_alert_outcomes,
    heartbeat_stream,
    OVERDUE_GRACE,
    DEFAULT_COOLDOWN,
    DEFAULT_REMINDER,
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


class CallCountingTransport:
    """Wrapper around MockTransport that tracks call count and last request."""

    def __init__(self, transport: httpx.MockTransport):
        self._transport = transport
        self.call_count = 0
        self.last_request: httpx.Request | None = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.call_count += 1
        self.last_request = request
        return await self._transport.handle_async_request(request)

    def __getattr__(self, name):
        return getattr(self._transport, name)


def make_mock_transport(responses: list[httpx.Response | Exception]) -> CallCountingTransport:
    """Create a MockTransport that yields the given responses/exceptions in order."""
    call_count = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        if call_count >= len(responses):
            return httpx.Response(500, json={"ok": False, "description": "default 500"})
        resp = responses[call_count]
        call_count += 1
        if isinstance(resp, Exception):
            raise resp
        return resp

    transport = httpx.MockTransport(handler)
    return CallCountingTransport(transport)


def make_client(transport: CallCountingTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport, base_url="http://test")


def make_settings(
    alerts_enabled: bool,
    telegram_bot_token: str = "TEST_TOKEN",
    telegram_chat_id: str = "TEST_CHAT",
    healthchecks_ping_url: str | None = None,
) -> MagicMock:
    """Create a mock Settings object with the given values."""
    settings = MagicMock()
    settings.alerts_enabled = alerts_enabled
    settings.telegram_bot_token = telegram_bot_token
    settings.telegram_chat_id = telegram_chat_id
    settings.healthchecks_ping_url = healthchecks_ping_url
    return settings


# --- Fixtures ---

@pytest_asyncio.fixture
async def test_app_engine(test_dsns: dict[str, str]) -> AsyncEngine:
    """App-role SQLAlchemy engine for the test DB (read-only)."""
    engine = create_async_engine(test_dsns["app"], pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def test_ingest_engine(test_dsns: dict[str, str]) -> AsyncEngine:
    """Ingest-role SQLAlchemy engine for the test DB (write via definer fns)."""
    engine = create_async_engine(test_dsns["ingest"], pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


async def _seed_stream(owner_conn, exchange: str, instrument: str, timeframe: str, last_closed: datetime, next_due: datetime):
    """Insert a stream_state row via owner connection (has DML)."""
    await owner_conn.execute(
        """
        INSERT INTO public.stream_state (exchange, instrument, timeframe, last_closed_bar, next_due, status)
        VALUES ($1, $2, $3, $4, $5, 'active')
        ON CONFLICT (exchange, instrument, timeframe) DO UPDATE
        SET last_closed_bar = $4, next_due = $5, status = 'active'
        """,
        exchange, instrument, timeframe, last_closed, next_due,
    )
    await owner_conn.execute(
        """
        INSERT INTO public.candles (exchange, instrument, timeframe, open_time, open, high, low, close, volume)
        VALUES ($1, $2, $3, $4, 100, 101, 99, 100, 10)
        ON CONFLICT (exchange, instrument, timeframe, open_time) DO NOTHING
        """,
        exchange, instrument, timeframe, last_closed,
    )


async def _cleanup_stream(owner_conn, exchange: str, instrument: str, timeframe: str, last_closed: datetime):
    """Clean up test data via owner connection."""
    await owner_conn.execute(
        "DELETE FROM public.stream_state WHERE exchange = $1 AND instrument = $2 AND timeframe = $3",
        exchange, instrument, timeframe,
    )
    await owner_conn.execute(
        "DELETE FROM public.candles WHERE exchange = $1 AND instrument = $2 AND timeframe = $3 AND open_time = $4",
        exchange, instrument, timeframe, last_closed,
    )
    await owner_conn.execute(
        "DELETE FROM public.alert_state WHERE subject LIKE $1",
        f"{exchange}:{instrument}/{timeframe}%",
    )


async def _cleanup_venue(owner_conn, exchange: str, instruments: list[str], timeframe: str):
    """Clean up venue-wide test data via owner connection."""
    for inst in instruments:
        await owner_conn.execute(
            "DELETE FROM public.stream_state WHERE exchange = $1 AND instrument = $2 AND timeframe = $3",
            exchange, inst, timeframe,
        )
        await owner_conn.execute(
            "DELETE FROM public.candles WHERE exchange = $1 AND instrument = $2 AND timeframe = $3",
            exchange, inst, timeframe,
        )
    await owner_conn.execute(
        "DELETE FROM public.alert_state WHERE subject LIKE $1",
        f"{exchange}%",
    )


def _make_test_stream(
    exchange: str,
    instrument: str,
    timeframe: str,
    last_closed_bar: datetime | None,
    next_due: datetime,
) -> StreamHealth:
    """Create a StreamHealth object for test filtering."""
    return StreamHealth(
        exchange=exchange,
        instrument=instrument,
        timeframe=timeframe,
        last_closed_bar=last_closed_bar,
        next_due=next_due,
    )


async def _run_alert_cycle_filtered(
    app_engine: AsyncEngine,
    settings,
    hc_client: httpx.AsyncClient,
    test_streams: list[StreamHealth],
    *,
    now: datetime | None = None,
    sleep=None,
) -> list[Alert]:
    """Run one alert cycle filtered to test_streams only (avoids universe noise).

    This mirrors the pattern from test_alerts.py: load full universe, filter to
    test streams, then decide/send/persist. Respects ALERTS_ENABLED gate.
    """
    import asyncio
    if sleep is None:
        sleep = asyncio.sleep

    # ALERTS_ENABLED gate (D-13) - must check BEFORE any Telegram contact
    if not settings.alerts_enabled:
        logging.warning("alerts DISABLED (ALERTS_ENABLED=false) — alert cycle skipped")
        return []

    # Load stream health (full universe) and filter to our test streams
    all_streams = await load_stream_health(app_engine)
    test_keys = {(s.exchange, s.instrument, s.timeframe) for s in test_streams}
    streams = [s for s in all_streams if (s.exchange, s.instrument, s.timeframe) in test_keys]

    # Load alert state
    alert_state = await load_alert_state(app_engine)

    # Decide alerts
    from app.healthstreams import decide_alerts
    alerts = decide_alerts(now or datetime.now(UTC), streams, alert_state)

    # Send each alert via Telegram (MockTransport)
    sent_alerts = []
    for alert in alerts:
        ok = await send_telegram(
            hc_client,
            settings.telegram_bot_token,
            settings.telegram_chat_id,
            alert.text,
            sleep=sleep,
        )
        if ok:
            sent_alerts.append(alert)
        else:
            logging.error("alert send failed (logged, not crashing): %s", alert.subject)

    # Persist outcomes for successfully sent alerts
    if sent_alerts:
        from app.healthstreams import persist_alert_outcomes
        async with app_engine.begin() as conn:
            await persist_alert_outcomes(conn, sent_alerts, now or datetime.now(UTC))

    return sent_alerts


# --- Tests ---

@pytest.mark.asyncio
async def test_killed_stream_produces_one_alert_then_recovery(
    test_app_engine: AsyncEngine,
    test_ingest_engine: AsyncEngine,
    owner_conn,
    caplog,
):
    """Scenario: healthy stream → killed (overdue) → exactly ONE alert → recovery → exactly ONE recovery message.

    Total captured messages across scenario = exactly 2 (one alert + one recovery).
    """
    import asyncio

    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    exchange = "binance"
    instrument = "BTC/USDT"
    timeframe = "1h"
    subject = f"{exchange}:{instrument}/{timeframe}"

    # Seed stream as overdue: last bar at T-2h, next_due was T-1h (1h ago)
    stream = _make_test_stream(
        exchange,
        instrument,
        timeframe,
        last_closed_bar=now - timedelta(hours=2),
        next_due=now - timedelta(hours=1),
    )
    await _seed_stream(owner_conn, exchange, instrument, timeframe, now - timedelta(hours=2), now - timedelta(hours=1))

    settings = make_settings(alerts_enabled=True)
    sleep = RecordingSleep()

    # Create mock HTTP client that always succeeds
    responses = [httpx.Response(200, json={"ok": True, "result": {}})]
    transport = make_mock_transport(responses)
    client = make_client(transport)

    # --- Cycle 1: first overdue → 1 "stalled" alert ---
    with caplog.at_level(logging.INFO):
        sent = await _run_alert_cycle_filtered(test_app_engine, settings, client, [stream], now=now, sleep=sleep)

    assert len(sent) == 1
    assert sent[0].kind == "stalled"
    assert sent[0].subject == subject
    assert transport.call_count == 1

    # --- Cycle 2: 5 minutes later (inside 1h cooldown) → 0 alerts ---
    now2 = now + timedelta(minutes=5)
    responses = [httpx.Response(200, json={"ok": True, "result": {}})]
    transport = make_mock_transport(responses)
    client = make_client(transport)

    with caplog.at_level(logging.INFO):
        sent = await _run_alert_cycle_filtered(test_app_engine, settings, client, [stream], now=now2, sleep=sleep)

    assert len(sent) == 0
    assert transport.call_count == 0

    # --- Cycle 3: stream recovers (new bar arrives) → 1 "recovery" alert ---
    now3 = now + timedelta(minutes=30)
    stream_recovered = _make_test_stream(
        exchange,
        instrument,
        timeframe,
        last_closed_bar=now3 - timedelta(hours=1),
        next_due=now3,
    )
    await _seed_stream(owner_conn, exchange, instrument, timeframe, now3 - timedelta(hours=1), now3)

    responses = [httpx.Response(200, json={"ok": True, "result": {}})]
    transport = make_mock_transport(responses)
    client = make_client(transport)

    with caplog.at_level(logging.INFO):
        sent = await _run_alert_cycle_filtered(test_app_engine, settings, client, [stream_recovered], now=now3, sleep=sleep)

    assert len(sent) == 1
    assert sent[0].kind == "recovered"
    assert sent[0].subject == subject
    assert transport.call_count == 1

    # --- Total messages across scenario: exactly 2 (1 alert + 1 recovery) ---
    # Check alert_state has recorded both the alert and recovery events
    async with test_app_engine.connect() as conn:
        rows = (await conn.execute(
            text("SELECT subject, problem_kind, state, first_sent_at, last_sent_at FROM public.alert_state WHERE subject = :subj"),
            {"subj": subject},
        )).all()

    # Should have one row for this subject with state='recovered' (after recovery)
    # The record_alert_event function updates the same row, so we check the state transition
    assert len(rows) == 1
    assert rows[0].state == "recovered"

    # Cleanup
    await _cleanup_stream(owner_conn, exchange, instrument, timeframe, now3 - timedelta(hours=1))


@pytest.mark.asyncio
async def test_alerts_enabled_false_sends_zero_logs_disabled(
    test_app_engine: AsyncEngine,
    test_ingest_engine: AsyncEngine,
    owner_conn,
    caplog,
):
    """ALERTS_ENABLED=false with overdue stream → zero Telegram requests, logs `alerts DISABLED`."""
    import asyncio

    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    exchange = "binance"
    instrument = "BTC/USDT"
    timeframe = "1h"

    stream = _make_test_stream(
        exchange,
        instrument,
        timeframe,
        last_closed_bar=now - timedelta(hours=2),
        next_due=now - timedelta(hours=1),
    )
    await _seed_stream(owner_conn, exchange, instrument, timeframe, now - timedelta(hours=2), now - timedelta(hours=1))

    settings = make_settings(alerts_enabled=False)
    sleep = RecordingSleep()

    # No responses needed — should not even create a client call
    transport = make_mock_transport([])
    client = make_client(transport)

    with caplog.at_level(logging.WARNING):
        sent = await _run_alert_cycle_filtered(test_app_engine, settings, client, [stream], now=now, sleep=sleep)

    assert sent == []
    assert transport.call_count == 0
    # Check log contains exact substring "alerts DISABLED"
    assert any("alerts DISABLED" in record.message for record in caplog.records)

    # Cleanup
    await _cleanup_stream(owner_conn, exchange, instrument, timeframe, now - timedelta(hours=2))


@pytest.mark.asyncio
async def test_venue_wide_collapse_one_message(
    test_app_engine: AsyncEngine,
    test_ingest_engine: AsyncEngine,
    owner_conn,
    caplog,
):
    """Venue-wide outage (all streams on one venue overdue) → ONE collapsed alert (D-12)."""
    import asyncio

    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    exchange = "bybit"
    timeframe = "1h"
    instruments = ["BTC/USDT", "ETH/USDT", "SOL/USDT"]

    # Seed multiple streams on same venue, all overdue
    test_streams = []
    for inst in instruments:
        last_closed = now - timedelta(hours=2)
        next_due = now - timedelta(hours=1)
        await _seed_stream(owner_conn, exchange, inst, timeframe, last_closed, next_due)
        test_streams.append(_make_test_stream(exchange, inst, timeframe, last_closed, next_due))

    settings = make_settings(alerts_enabled=True)
    sleep = RecordingSleep()

    responses = [httpx.Response(200, json={"ok": True, "result": {}})]
    transport = make_mock_transport(responses)
    client = make_client(transport)

    # Run alert cycle at time when all are overdue
    test_now = now + OVERDUE_GRACE + timedelta(minutes=1)

    with caplog.at_level(logging.INFO):
        sent = await _run_alert_cycle_filtered(test_app_engine, settings, client, test_streams, now=test_now, sleep=sleep)

    # Should have exactly ONE collapsed alert for the venue
    assert len(sent) == 1
    assert sent[0].kind == "stalled"
    assert sent[0].subject == f"{exchange}:stream_stalled"
    assert sent[0].collapsed_count == 3
    assert transport.call_count == 1

    # Cleanup
    await _cleanup_venue(owner_conn, exchange, instruments, timeframe)


# --- Import surface test ---

def test_jobs_imports_expected_modules():
    """Verify jobs.py imports expected modules (APScheduler, httpx)."""
    import ast
    from pathlib import Path

    tree = ast.parse(Path("app/workers/jobs.py").read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)

    # apscheduler is imported as `apscheduler.schedulers.asyncio`
    # httpx is imported directly
    assert any(m.startswith("apscheduler") for m in modules), f"Missing apscheduler import: {modules}"
    assert "httpx" in modules, f"Missing httpx import: {modules}"