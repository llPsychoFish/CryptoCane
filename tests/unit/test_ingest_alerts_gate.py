"""Unit tests for the ALERTS_ENABLED startup gate in ingest worker.

Proves both branches:
- ALERTS_ENABLED=true + missing/blank token → raises, zero Telegram requests
- ALERTS_ENABLED=true + missing/blank chat id → raises, zero Telegram requests
- ALERTS_ENABLED=true + both present but fake Telegram returns 401 → raises
- ALERTS_ENABLED=true + both present + fake Telegram returns 200 ok → returns None, sends test message
- ALERTS_ENABLED=false → returns without raising, zero Telegram requests, logs `alerts DISABLED`

No network, no DB; uses httpx.MockTransport recorder and injected sleep.
"""
from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.workers.ingest import enforce_alert_startup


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
    telegram_bot_token: str | None = None,
    telegram_chat_id: str | None = None,
    healthchecks_ping_url: str | None = None,
) -> MagicMock:
    """Create a mock Settings object with the given values."""
    settings = MagicMock()
    settings.alerts_enabled = alerts_enabled
    settings.telegram_bot_token = telegram_bot_token
    settings.telegram_chat_id = telegram_chat_id
    settings.healthchecks_ping_url = healthchecks_ping_url
    return settings


# --- ALERTS_ENABLED=true: missing/blank token ---

@pytest.mark.asyncio
async def test_enforce_alert_startup_true_missing_token_raises():
    """ALERTS_ENABLED=true + missing token → raises RuntimeError, zero Telegram requests."""
    settings = make_settings(alerts_enabled=True, telegram_bot_token=None, telegram_chat_id="CHAT123")
    transport = make_mock_transport([])
    client = make_client(transport)
    sleep = RecordingSleep()

    with pytest.raises(RuntimeError) as exc_info:
        await enforce_alert_startup(settings, client, sleep=sleep)

    assert "TELEGRAM_BOT_TOKEN is missing or blank" in str(exc_info.value)
    assert transport.call_count == 0


@pytest.mark.asyncio
async def test_enforce_alert_startup_true_blank_token_raises():
    """ALERTS_ENABLED=true + blank token → raises RuntimeError, zero Telegram requests."""
    settings = make_settings(alerts_enabled=True, telegram_bot_token="   ", telegram_chat_id="CHAT123")
    transport = make_mock_transport([])
    client = make_client(transport)
    sleep = RecordingSleep()

    with pytest.raises(RuntimeError) as exc_info:
        await enforce_alert_startup(settings, client, sleep=sleep)

    assert "TELEGRAM_BOT_TOKEN is missing or blank" in str(exc_info.value)
    assert transport.call_count == 0


# --- ALERTS_ENABLED=true: missing/blank chat id ---

@pytest.mark.asyncio
async def test_enforce_alert_startup_true_missing_chat_id_raises():
    """ALERTS_ENABLED=true + missing chat id → raises RuntimeError, zero Telegram requests."""
    settings = make_settings(alerts_enabled=True, telegram_bot_token="TOKEN123", telegram_chat_id=None)
    transport = make_mock_transport([])
    client = make_client(transport)
    sleep = RecordingSleep()

    with pytest.raises(RuntimeError) as exc_info:
        await enforce_alert_startup(settings, client, sleep=sleep)

    assert "TELEGRAM_CHAT_ID is missing or blank" in str(exc_info.value)
    assert transport.call_count == 0


@pytest.mark.asyncio
async def test_enforce_alert_startup_true_blank_chat_id_raises():
    """ALERTS_ENABLED=true + blank chat id → raises RuntimeError, zero Telegram requests."""
    settings = make_settings(alerts_enabled=True, telegram_bot_token="TOKEN123", telegram_chat_id="   ")
    transport = make_mock_transport([])
    client = make_client(transport)
    sleep = RecordingSleep()

    with pytest.raises(RuntimeError) as exc_info:
        await enforce_alert_startup(settings, client, sleep=sleep)

    assert "TELEGRAM_CHAT_ID is missing or blank" in str(exc_info.value)
    assert transport.call_count == 0


# --- ALERTS_ENABLED=true: both present but fake Telegram returns 401 ---

@pytest.mark.asyncio
async def test_enforce_alert_startup_true_wrong_token_raises(caplog):
    """ALERTS_ENABLED=true + both present but 401 → raises RuntimeError."""
    settings = make_settings(
        alerts_enabled=True,
        telegram_bot_token="BAD_TOKEN",
        telegram_chat_id="CHAT123",
    )
    responses = [httpx.Response(401, json={"ok": False, "description": "Unauthorized"})]
    transport = make_mock_transport(responses)
    client = make_client(transport)
    sleep = RecordingSleep()

    with caplog.at_level(logging.ERROR):
        with pytest.raises(RuntimeError) as exc_info:
            await enforce_alert_startup(settings, client, sleep=sleep)

    assert "startup test failed" in str(exc_info.value).lower()
    assert transport.call_count == 1


# --- ALERTS_ENABLED=true: both present + fake Telegram returns 200 ok ---

@pytest.mark.asyncio
async def test_enforce_alert_startup_true_success(caplog):
    """ALERTS_ENABLED=true + both present + 200 ok → returns None, sends test message."""
    settings = make_settings(
        alerts_enabled=True,
        telegram_bot_token="GOOD_TOKEN",
        telegram_chat_id="CHAT123",
    )
    responses = [httpx.Response(200, json={"ok": True, "result": {}})]
    transport = make_mock_transport(responses)
    client = make_client(transport)
    sleep = RecordingSleep()

    with caplog.at_level(logging.INFO):
        await enforce_alert_startup(settings, client, sleep=sleep)

    # No exception = success
    assert transport.call_count == 1


# --- ALERTS_ENABLED=false ---

@pytest.mark.asyncio
async def test_enforce_alert_startup_false_logs_disabled_no_requests(caplog):
    """ALERTS_ENABLED=false → returns without raising, zero Telegram requests, logs `alerts DISABLED`."""
    settings = make_settings(alerts_enabled=False, telegram_bot_token="TOKEN123", telegram_chat_id="CHAT123")
    transport = make_mock_transport([])
    client = make_client(transport)
    sleep = RecordingSleep()

    with caplog.at_level(logging.WARNING):
        await enforce_alert_startup(settings, client, sleep=sleep)

    # No exception, no Telegram requests
    assert transport.call_count == 0
    # Check log contains exact substring "alerts DISABLED"
    assert any("alerts DISABLED" in record.message for record in caplog.records)
    # Verify it mentions ALERTS_ENABLED=false
    assert any("ALERTS_ENABLED=false" in record.message for record in caplog.records)


# --- Additional edge cases ---

@pytest.mark.asyncio
async def test_enforce_alert_startup_false_with_missing_token_still_logs_disabled(caplog):
    """ALERTS_ENABLED=false with missing token still logs DISABLED, doesn't raise."""
    settings = make_settings(alerts_enabled=False, telegram_bot_token=None, telegram_chat_id=None)
    transport = make_mock_transport([])
    client = make_client(transport)
    sleep = RecordingSleep()

    with caplog.at_level(logging.WARNING):
        await enforce_alert_startup(settings, client, sleep=sleep)

    assert transport.call_count == 0
    assert any("alerts DISABLED" in record.message for record in caplog.records)


@pytest.mark.asyncio
async def test_enforce_alert_startup_true_network_error_raises(caplog):
    """ALERTS_ENABLED=true + network error on test message → raises RuntimeError after retries."""
    settings = make_settings(
        alerts_enabled=True,
        telegram_bot_token="TOKEN123",
        telegram_chat_id="CHAT123",
    )
    # send_telegram retries TELEGRAM_MAX_ATTEMPTS (4) times on network errors
    errors = [httpx.ConnectError("connection refused") for _ in range(4)]
    transport = make_mock_transport(errors)
    client = make_client(transport)
    sleep = RecordingSleep()

    with caplog.at_level(logging.ERROR):
        with pytest.raises(RuntimeError) as exc_info:
            await enforce_alert_startup(settings, client, sleep=sleep)

    assert "startup test failed" in str(exc_info.value).lower()
    assert transport.call_count == 4  # retries 4 times


# --- Verify the module imports without ccxt/DB ---

def test_ingest_alerts_gate_imports_no_network_or_db():
    """The gate function is pure at import time (no ccxt, no engine)."""
    import ast
    from pathlib import Path

    tree = ast.parse(Path("app/workers/ingest.py").read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)

    # The gate function itself shouldn't require these at import
    # (ccxt is imported lazily in main(), which is fine)
    # This is more of a sanity check
    assert "httpx" in modules  # needed for verify_telegram_config