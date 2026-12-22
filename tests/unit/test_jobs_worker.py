"""Unit tests for the jobs worker's gap-sweep and news-poll jobs.

Both jobs previously failed on every tick while the container stayed "healthy":
* gap sweep classified with bare tickers and compared holes against classified
  ranges' missing ``open_time`` (``ExchangeSideGap`` has ``from_time``/``to_time``);
* news poll's client factory was an ``async def``, so ``async with factory()``
  got a coroutine.

These tests drive the jobs with fakes and assert the wiring (no network, no DB).
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx

from app.configs.universe import load_universe
from app.healthstreams import OVERDUE_GRACE
from app.ingest.sweep import Gap
from app.workers import jobs as jobs_mod


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, list[Gap]]] = []

    async def __call__(self, engine, adapter, holes, *, kind, now=None):
        self.calls.append((kind, adapter.venue, list(holes)))


def _settings() -> SimpleNamespace:
    return SimpleNamespace(healthchecks_ping_url="http://example.invalid/ping")


async def test_gap_sweep_repairs_venue_wide_and_exchange_side_holes(monkeypatch):
    universe, _ = load_universe("config/coin_universe.toml")
    instruments = [
        f"{coin}/USDT"
        for coin, entry in universe.coins.items()
        if entry.role == "launch"
    ]
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    slot = now - timedelta(hours=3)

    # Venue-wide outage on binance 1h: every tracked instrument missing the slot.
    holes = [
        Gap("binance", instrument, "1h", slot) for instrument in instruments
    ]
    # Exchange-side gap on binance 4h: only BTC/USDT is missing that slot.
    holes.append(Gap("binance", "BTC/USDT", "4h", slot))
    # Exchange-side gap on bybit 1h: only SOL/USDT is missing that slot.
    holes.append(Gap("bybit", "SOL/USDT", "1h", slot))

    async def fake_find_gaps(engine, *, window_start, window_end, now=None):
        return holes

    async def fake_alert_cycle(*args, **kwargs):
        return []

    async def fake_ping(*args, **kwargs):
        return None

    repair = _Recorder()
    monkeypatch.setattr(jobs_mod.sweep, "find_gaps", fake_find_gaps)
    monkeypatch.setattr(jobs_mod.sweep, "repair_gaps", repair)
    monkeypatch.setattr(jobs_mod, "run_alert_cycle", fake_alert_cycle)
    monkeypatch.setattr(jobs_mod, "ping_progress", fake_ping)
    # get_adapter/make_client are imported inside the job from app.ingest.adapters.
    from app.ingest import adapters as adapters_mod

    monkeypatch.setattr(
        adapters_mod,
        "make_client",
        lambda venue: object(),
    )
    monkeypatch.setattr(
        adapters_mod,
        "get_adapter",
        lambda venue, client: SimpleNamespace(venue=venue),
    )

    await jobs_mod._gap_sweep_job(object(), object(), _settings(), object(), {"last": 0.0})

    calls = {(kind, venue): len(hs) for kind, venue, hs in repair.calls}
    assert calls == {
        ("venue_wide_outage", "binance"): len(instruments),
        ("exchange_side_gap", "binance"): 1,
        ("exchange_side_gap", "bybit"): 1,
    }


async def test_news_poll_job_opens_client_factory_as_async_context_manager(monkeypatch):
    opened: list[httpx.AsyncClient] = []

    async def fake_run_news_poll(engine, client_factory, sources, health=None):
        async with client_factory() as client:
            opened.append(client)
        return []

    async def fake_ping(*args, **kwargs):
        return None

    monkeypatch.setattr(jobs_mod, "run_news_poll", fake_run_news_poll)
    monkeypatch.setattr(jobs_mod, "ping_progress", fake_ping)

    await jobs_mod._news_poll_job(object(), _settings(), object(), {"last": 0.0})

    assert len(opened) == 1
    assert isinstance(opened[0], httpx.AsyncClient)
    assert opened[0].is_closed


async def test_gap_sweep_ignores_retired_series_outside_active_universe(monkeypatch):
    """TON/USDT is retired: its stored evidence candles are not swept as holes.

    Regression: without the universe filter, the retired series' whole 30-day
    window is handed to ``repair_gaps``, which hammers the exchange for ~930
    unrepairable slots (and blocks the alert cycle behind it).
    """
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    slot = now - timedelta(hours=3)
    holes = [Gap("binance", "TON/USDT", "1h", slot)]

    async def fake_find_gaps(engine, *, window_start, window_end, now=None):
        return holes

    async def fake_alert_cycle(*args, **kwargs):
        return []

    async def fake_ping(*args, **kwargs):
        return None

    repair = _Recorder()
    monkeypatch.setattr(jobs_mod.sweep, "find_gaps", fake_find_gaps)
    monkeypatch.setattr(jobs_mod.sweep, "repair_gaps", repair)
    monkeypatch.setattr(jobs_mod, "run_alert_cycle", fake_alert_cycle)
    monkeypatch.setattr(jobs_mod, "ping_progress", fake_ping)

    await jobs_mod._gap_sweep_job(object(), object(), _settings(), object(), {"last": 0.0})

    assert repair.calls == [], (
        f"retired TON/USDT holes must not be repaired or recorded: {repair.calls!r}"
    )


async def test_gap_sweep_excludes_bars_inside_live_poll_settle_window(monkeypatch):
    """Freshly closed bars belong to live ingest until the overdue grace passes.

    Regression: the 12:00:18 sweep repaired all 72 bars that closed at 12:00,
    before ingest's 12:01+jitter poll. It recorded normal live bars as
    venue-wide outage repairs, and ingest then saw ``written=false`` and never
    recorded stream_state heartbeats.
    """
    captured: dict[str, object] = {}

    async def fake_find_gaps(engine, *, window_start, window_end, now=None):
        captured.update(window_start=window_start, window_end=window_end, now=now)
        return []

    async def fake_alert_cycle(*args, **kwargs):
        return []

    async def fake_ping(*args, **kwargs):
        return None

    monkeypatch.setattr(jobs_mod.sweep, "find_gaps", fake_find_gaps)
    monkeypatch.setattr(jobs_mod, "run_alert_cycle", fake_alert_cycle)
    monkeypatch.setattr(jobs_mod, "ping_progress", fake_ping)

    before = datetime.now(UTC)
    await jobs_mod._gap_sweep_job(object(), object(), _settings(), object(), {"last": 0.0})
    after = datetime.now(UTC)

    cutoff = captured["now"]
    assert isinstance(cutoff, datetime)
    assert before - OVERDUE_GRACE <= cutoff <= after - OVERDUE_GRACE, (
        f"gap sweep must treat bars newer than {OVERDUE_GRACE} as not "
        f"yet missing; got cutoff={cutoff!r} (now ~{before!r})"
    )
    assert captured["window_end"] == cutoff
    assert captured["window_start"] == cutoff - timedelta(
        days=jobs_mod.sweep.LOOKBACK_DAYS
    )
