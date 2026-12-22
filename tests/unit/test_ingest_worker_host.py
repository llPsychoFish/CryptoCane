"""Host wiring: the ingest worker must hand canonical instruments to each venue.

``config/coin_universe.toml`` is keyed by base ticker (``BTC``, ``ETH``, ...),
but the venue adapters and the ``candles``/``stream_state`` rows use the
canonical ``BTC/USDT`` form. A host that passes the bare tickers makes every
venue task raise ``ValueError`` inside ``adapter.native_symbol`` before its first
query; the exception is held in the ``tasks`` list and never surfaced, so the
container looks alive while writing nothing.

Drives ``_run`` with all I/O faked (no network, no DB, no signals leak) and
asserts the ``_VenueConfig`` handed to each venue task carries canonical
instruments. Fails on the pre-fix host, which passed ``["BTC", "ETH", ...]``.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.configs.universe import load_universe
from app.workers import ingest as ingest_mod


class _ImmediateStop:
    """Stop event that returns from ``wait()`` at once so ``_run`` can finish."""

    def set(self) -> None:
        pass

    async def wait(self) -> bool:
        return True


class _FakeAsyncClient:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


class _FakeEngine:
    async def dispose(self) -> None:
        pass


async def _async_noop(*args, **kwargs) -> None:
    return None


async def test_run_hands_canonical_instruments_to_every_venue(monkeypatch):
    captured: list = []

    def fake_venue_task(
        stop,
        engine,
        hc_client,
        venue_cfg,
        settings,
        rng,
        hc_throttle,
        skew_state,
        empty_counts,
        inactive_skipped,
    ):
        captured.append(venue_cfg)

        async def _noop() -> None:
            return None

        return _noop()

    monkeypatch.setattr(ingest_mod, "_run_venue_task", fake_venue_task)
    monkeypatch.setattr(ingest_mod, "get_settings", lambda: object())
    monkeypatch.setattr(ingest_mod, "make_client", lambda venue: object())
    monkeypatch.setattr(
        ingest_mod,
        "get_adapter",
        lambda venue, client: SimpleNamespace(venue=venue),
    )
    monkeypatch.setattr(ingest_mod, "enforce_alert_startup", _async_noop)
    monkeypatch.setattr(
        ingest_mod, "httpx", SimpleNamespace(AsyncClient=_FakeAsyncClient)
    )
    monkeypatch.setattr(ingest_mod.asyncio, "Event", lambda: _ImmediateStop())

    await ingest_mod._run(_FakeEngine())

    universe, _ = load_universe("config/coin_universe.toml")
    expected = [
        f"{coin}/USDT"
        for coin, entry in universe.coins.items()
        if entry.role == "launch"
    ]

    assert [cfg.venue for cfg in captured] == ["binance", "bybit", "okx"]
    for cfg in captured:
        assert cfg.instruments == expected
        assert all("/" in instrument for instrument in cfg.instruments)


class _NeverStop:
    """Stop event that never fires — supervision must react to the crash."""

    def set(self) -> None:
        pass

    async def wait(self) -> bool:
        await asyncio.get_running_loop().create_future()
        return False


async def test_run_exits_with_error_when_a_venue_task_crashes(monkeypatch):
    """A crashed venue task must fail the worker so Compose restarts it.

    Regression: the pre-fix ``_run`` awaited only ``stop.wait()`` and gathered
    task exceptions with ``return_exceptions=True`` at shutdown, so a venue
    task could die while the container stayed "healthy" and wrote nothing.
    """

    async def crashing_task(*args, **kwargs):
        raise RuntimeError("venue task boom")

    monkeypatch.setattr(ingest_mod, "_run_venue_task", crashing_task)
    monkeypatch.setattr(ingest_mod, "get_settings", lambda: object())
    monkeypatch.setattr(ingest_mod, "make_client", lambda venue: object())
    monkeypatch.setattr(
        ingest_mod,
        "get_adapter",
        lambda venue, client: SimpleNamespace(venue=venue),
    )
    monkeypatch.setattr(ingest_mod, "enforce_alert_startup", _async_noop)
    monkeypatch.setattr(
        ingest_mod, "httpx", SimpleNamespace(AsyncClient=_FakeAsyncClient)
    )
    monkeypatch.setattr(ingest_mod.asyncio, "Event", _NeverStop)

    with pytest.raises(RuntimeError, match="venue task boom"):
        try:
            await asyncio.wait_for(ingest_mod._run(_FakeEngine()), timeout=1.0)
        except TimeoutError:
            pytest.fail(
                "_run kept running after a venue task crashed — worker would "
                "stay healthy while writing nothing"
            )
