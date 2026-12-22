#!/usr/bin/env python3
"""Ingest worker — live REST poller host (D-16).

One container, three venue asyncio tasks over asyncio.to_thread (sync ccxt).
Each task: due-boundary + jitter schedule, ≤200-bar catch-up, heartbeat_stream
on progress, ping_progress (progress-only dead-man), fetch_time skew check
(SKEW_WARN_SECONDS / SKEW_HALT_SECONDS), enforce_alert_startup gate
(ALERTS_ENABLED: true requires token/chat + verify_telegram_config or refuses
to start; false logs `alerts DISABLED`), delisting skip (D-22).
Phase-1 signal/stop/config-exit-2 shell KEPT.

Usage:
    python -m app.workers.ingest
"""
from __future__ import annotations

import asyncio
import logging
import random
import signal
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import ccxt
import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import get_settings
from app.db import ingest_engine
from app.domain import require_utc
from app.healthcheck import probe
from app.healthstreams import heartbeat_stream
from app.ingest import poller
from app.ingest.adapters import get_adapter, make_client
from app.ingest.paginate import advance, plan_next
from app.notify import ping_progress, verify_telegram_config

logger = logging.getLogger(__name__)

# D-04: machine clock decides "closed". Skew measured against exchange fetch_time().
# Warn at ~5 s, halt writes + alert at ~60 s. The 2-bar close confirmation
# remains the clock-independent guard.
SKEW_WARN_SECONDS = 5.0
SKEW_HALT_SECONDS = 60.0

# Delisting: two consecutive empty OHLCV responses for a pair triggers skip.
DELISTING_EMPTY_THRESHOLD = 2

HEARTBEAT_SECONDS = 30


@dataclass(frozen=True)
class _VenueConfig:
    """Static configuration for one venue's poller task."""

    venue: str
    adapter: object  # VenueAdapter from adapters.get_adapter
    instruments: list[str]
    timeframes: list[str]


async def _check_clock_skew(client: ccxt.Exchange, venue: str, now: datetime) -> float | None:
    """Fetch exchange server time and return skew in seconds (local - remote).

    Returns None on failure (logged), otherwise the signed skew.
    """
    try:
        remote_ms = await asyncio.to_thread(client.fetch_time)
        remote = datetime.fromtimestamp(remote_ms / 1000.0, tz=UTC)
        local = require_utc(now)
        skew = (local - remote).total_seconds()
        return skew
    except Exception as exc:  # noqa: BLE001 - clock check failure is non-fatal
        logger.warning("clock skew check failed for %s: %r", venue, exc)
        return None


async def enforce_alert_startup(
    settings,
    client: httpx.AsyncClient,
    *,
    sleep=None,
) -> None:
    """Explicit alert-arming startup gate (D-13).

    Reads settings.alerts_enabled (never inferred from token presence):
    - False: log `alerts DISABLED` and return without contacting Telegram.
    - True: require non-blank telegram_bot_token and telegram_chat_id; if either
      missing/blank, raise RuntimeError. If present, call verify_telegram_config;
      a failed test raises RuntimeError so the process refuses to start non-zero.
    """
    if not settings.alerts_enabled:
        logger.warning("alerts DISABLED (ALERTS_ENABLED=false) — Telegram startup test skipped")
        print("alerts DISABLED (ALERTS_ENABLED=false) — Telegram startup test skipped", flush=True)
        return

    token = settings.telegram_bot_token
    chat_id = settings.telegram_chat_id

    if not token or not token.strip():
        raise RuntimeError("ALERTS_ENABLED=true but TELEGRAM_BOT_TOKEN is missing or blank")
    if not chat_id or not chat_id.strip():
        raise RuntimeError("ALERTS_ENABLED=true but TELEGRAM_CHAT_ID is missing or blank")

    await verify_telegram_config(client, token.strip(), chat_id.strip(), sleep=sleep)


async def _run_venue_task(
    stop: asyncio.Event,
    ingest_eng: AsyncEngine,
    hc_client: httpx.AsyncClient,
    venue_cfg: _VenueConfig,
    settings,
    rng: random.Random,
    hc_throttle: dict[str, float],
    skew_state: dict[str, float],
    empty_counts: dict[str, int],
    inactive_skipped: set[str],
) -> None:
    """One venue's polling loop — exception-isolated (D-16)."""
    venue = venue_cfg.venue
    adapter = venue_cfg.adapter
    instruments = venue_cfg.instruments
    timeframes = venue_cfg.timeframes

    # Per-pair state: next due boundary per (instrument, timeframe)
    next_due: dict[tuple[str, str], datetime] = {}
    now = datetime.now(UTC)
    for inst in instruments:
        for tf in timeframes:
            next_due[(inst, tf)] = poller.poll_tick(now, tf)

    # Initial catch-up per pair (≤200 bars)
    async with ingest_eng.connect() as conn:
        for inst in instruments:
            for tf in timeframes:
                native = adapter.native_symbol(inst)
                tf_ms = poller.timeframe_ms(tf)
                rows = await conn.execute(
                    text("""
                        SELECT max(open_time) FROM public.candles
                        WHERE exchange = :ex AND instrument = :inst AND timeframe = :tf
                    """),
                    {"ex": venue, "inst": inst, "tf": tf},
                )
                last_open = rows.scalar_one_or_none()
                if last_open is None:
                    continue
                # Simple catch-up loop: bounded ≤200-bar window, paged so one
                # request returns the whole catch-up page instead of one bar.
                cursor = poller.plan_catch_up_since(
                    int(last_open.timestamp() * 1000),
                    tf_ms,
                    poller.catch_up_limit,
                    now_ms=int(datetime.now(UTC).timestamp() * 1000),
                )
                while True:
                    if stop.is_set():
                        return
                    now_ms = int(datetime.now(UTC).timestamp() * 1000)
                    if cursor >= now_ms:
                        break
                    _since, limit = plan_next(
                        cursor, tf_ms, poller.catch_up_limit, now_ms
                    )
                    if limit <= 0:
                        break
                    try:
                        rows_page = await asyncio.to_thread(
                            adapter.fetch_page, native, tf, cursor, limit
                        )
                    except Exception as exc:  # noqa: BLE001 - catch-up failure logs, continues
                        logger.warning(
                            "catch-up fetch failed %s %s %s: %r",
                            venue,
                            inst,
                            tf,
                            exc,
                        )
                        break
                    if not rows_page:
                        break
                    # Write every closed bar in the page. The newest row is
                    # typically still forming (D-03); drop only that row.
                    for bar in sorted(rows_page, key=lambda row: int(row[0])):
                        bar_ms = int(bar[0])
                        if bar_ms + tf_ms > now_ms:
                            continue
                        bar_open = poller.to_utc(bar_ms)
                        params = {
                            "exchange": venue,
                            "instrument": inst,
                            "timeframe": tf,
                            "open_time": bar_open,
                            "open": poller.to_decimal(bar[1]),
                            "high": poller.to_decimal(bar[2]),
                            "low": poller.to_decimal(bar[3]),
                            "close": poller.to_decimal(bar[4]),
                            "volume": poller.to_decimal(bar[5]),
                        }
                        try:
                            async with ingest_eng.begin() as wconn:
                                written = bool(
                                    (
                                        await wconn.execute(
                                            text(poller.UPSERT_SQL), params
                                        )
                                    ).scalar_one()
                                )
                                if written:
                                    tf_delta = poller.timeframe_to_timedelta(tf)
                                    next_boundary = poller.next_boundary_after(
                                        bar_open + tf_delta, tf
                                    )
                                    await heartbeat_stream(
                                        wconn,
                                        exchange=venue,
                                        instrument=inst,
                                        timeframe=tf,
                                        last_closed_bar=bar_open,
                                        next_due=next_boundary,
                                        status="active",
                                    )
                            if written:
                                next_due_val = bar_open + poller.timeframe_to_timedelta(tf)
                                next_due[(inst, tf)] = next_due_val
                        except Exception as exc:  # noqa: BLE001 - write failure logs, continues
                            logger.warning(
                                "catch-up write failed %s %s %s: %r",
                                venue,
                                inst,
                                tf,
                                exc,
                            )
                    last_row_ms = max(int(row[0]) for row in rows_page)
                    next_cursor = advance(last_row_ms, tf_ms)
                    cursor = next_cursor if next_cursor > cursor else advance(cursor, tf_ms)

    logger.info("venue %s: catch-up complete, starting live poll", venue)

    # Main live poll loop
    while not stop.is_set():
        now = datetime.now(UTC)
        now_ms = int(now.timestamp() * 1000)

        # Periodic clock-skew check (every ~5 minutes)
        if now.timestamp() - skew_state.get("last_check", 0) > 300:
            skew = await _check_clock_skew(adapter.client, venue, now)
            skew_state["last_check"] = now.timestamp()
            if skew is not None:
                if abs(skew) > SKEW_HALT_SECONDS:
                    logger.error(
                        "clock skew HALT: %s skew=%.1fs > %ss — refusing writes",
                        venue,
                        skew,
                        SKEW_HALT_SECONDS,
                    )
                    # TODO: fire skew alert via healthstreams/alert_state
                    # For now, skip this venue's polls until skew recovers
                    await asyncio.sleep(60)
                    continue
                elif abs(skew) > SKEW_WARN_SECONDS:
                    logger.warning(
                        "clock skew WARN: %s skew=%.1fs > %ss",
                        venue,
                        skew,
                        SKEW_WARN_SECONDS,
                    )

        # Find the earliest due poll across all pairs
        due_pairs = [(k, v) for k, v in next_due.items() if v <= now]
        if not due_pairs:
            # Sleep until the next due boundary
            next_wake = min(next_due.values())
            sleep_s = (next_wake - now).total_seconds()
            sleep_s = max(1.0, min(sleep_s, HEARTBEAT_SECONDS))
            try:
                await asyncio.wait_for(stop.wait(), timeout=sleep_s)
            except TimeoutError:
                pass
            continue

        # Process each due pair (with jitter between them)
        for (inst, tf), due_time in sorted(due_pairs, key=lambda x: x[1]):
            if stop.is_set():
                break

            # Apply per-pair jitter (D-01)
            jitter = rng.uniform(0.0, poller.JITTER_MAX)
            actual_wake = due_time + timedelta(seconds=jitter)
            if actual_wake > now:
                sleep_s = (actual_wake - now).total_seconds()
                try:
                    await asyncio.wait_for(stop.wait(), timeout=sleep_s)
                except TimeoutError:
                    pass
                if stop.is_set():
                    break

            now = datetime.now(UTC)
            now_ms = int(now.timestamp() * 1000)

            native = adapter.native_symbol(inst)
            pair_key = f"{venue}:{inst}/{tf}"

            # Delisting check: inactive market
            markets = getattr(adapter.client, "markets", {}) or {}
            market_key = inst if inst in markets else native
            if market_key in markets and markets[market_key].get("active") is False:
                if pair_key not in inactive_skipped:
                    logger.warning("delisting: %s market inactive — skipping", pair_key)
                    inactive_skipped.add(pair_key)
                    # TODO: fire delisting alert
                continue
            elif market_key not in markets:
                # Market not in loaded markets - could be delisted
                if pair_key not in inactive_skipped:
                    logger.warning("delisting: %s not in markets — skipping", pair_key)
                    inactive_skipped.add(pair_key)
                continue

            # Fetch with asyncio.to_thread (D-16: never block the loop)
            try:
                since_ms = now_ms - poller.timeframe_ms(tf) * 2
                rows_page = await asyncio.to_thread(
                    adapter.fetch_page, native, tf, since_ms, poller.FETCH_BARS
                )
            except ccxt.BadSymbol:
                if pair_key not in inactive_skipped:
                    logger.warning("delisting: %s BadSymbol — skipping", pair_key)
                    inactive_skipped.add(pair_key)
                    # TODO: fire delisting alert
                continue
            except Exception as exc:  # noqa: BLE001 - one venue failure must not touch the others
                logger.warning("fetch failed %s: %r", pair_key, exc)
                # Back off before next attempt for this pair
                next_due[(inst, tf)] = now + timedelta(seconds=60)
                continue

            # Empty response tracking (D-22: two consecutive empties)
            if not rows_page:
                empty_counts[pair_key] = empty_counts.get(pair_key, 0) + 1
                if empty_counts[pair_key] >= DELISTING_EMPTY_THRESHOLD:
                    if pair_key not in inactive_skipped:
                        logger.warning(
                            "delisting: %s %d consecutive empty responses — skipping",
                            pair_key,
                            DELISTING_EMPTY_THRESHOLD,
                        )
                        inactive_skipped.add(pair_key)
                        # TODO: fire delisting alert
                next_due[(inst, tf)] = now + timedelta(seconds=30)
                continue
            else:
                empty_counts[pair_key] = 0

            # Select closed bar and write
            tf_ms = poller.timeframe_ms(tf)
            bar = poller.select_closed_bar(rows_page, tf_ms, now_ms)
            if bar is None:
                # No closed bar yet; schedule retry soon
                next_due[(inst, tf)] = now + timedelta(seconds=30)
                continue

            # Write via upsert_closed; when a new bar lands, update stream_state
            # in the same transaction so heartbeat and bar are atomic.
            params = {
                "exchange": venue,
                "instrument": inst,
                "timeframe": tf,
                "open_time": poller.to_utc(bar[0]),
                "open": poller.to_decimal(bar[1]),
                "high": poller.to_decimal(bar[2]),
                "low": poller.to_decimal(bar[3]),
                "close": poller.to_decimal(bar[4]),
                "volume": poller.to_decimal(bar[5]),
            }
            closed_time = poller.to_utc(bar[0])
            tf_delta = poller.timeframe_to_timedelta(tf)
            next_boundary = poller.next_boundary_after(closed_time + tf_delta, tf)
            written = False
            try:
                async with ingest_eng.begin() as wconn:
                    result = await wconn.execute(text(poller.UPSERT_SQL), params)
                    written = bool(result.scalar_one())
                    if written:
                        await heartbeat_stream(
                            wconn,
                            exchange=venue,
                            instrument=inst,
                            timeframe=tf,
                            last_closed_bar=closed_time,
                            next_due=next_boundary,
                            status="active",
                        )
            except Exception as exc:  # noqa: BLE001 - write failure logs, continues
                logger.warning("write failed %s: %r", pair_key, exc)
                next_due[(inst, tf)] = now + timedelta(seconds=60)
                continue

            if written:
                # Progress: ping Healthchecks after bar + heartbeat commit (D-14)
                await ping_progress(
                    hc_client,
                    settings.healthchecks_ping_url,
                    hc_throttle,
                    time.time(),
                )

            # Advance to next boundary for this pair
            next_due[(inst, tf)] = poller.poll_tick(now, tf)

        # Heartbeat log (kept from Phase 1)
        ok = await probe(ingest_eng)
        logger.info("ingest: heartbeat %s", "ok" if ok else "db-unreachable")

    logger.info("venue %s: stopping", venue)


async def _run(engine: AsyncEngine) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # pragma: no cover - non-Unix platforms
            pass

    settings = get_settings()
    rng = random.Random()
    hc_throttle: dict[str, float] = {"last": -1e18}
    skew_state: dict[str, float] = {"last_check": 0}
    empty_counts: dict[str, int] = {}
    inactive_skipped: set[str] = set()

    # Build venue adapters (D-16: one client per venue)
    venues = ["binance", "bybit", "okx"]
    universe_path = "config/coin_universe.toml"
    from app.configs.universe import load_universe
    universe, _ = load_universe(universe_path)
    # The universe is keyed by base ticker (BTC, ETH, ...); the venue adapters
    # and stream_state/candles rows use the canonical "BTC/USDT" form.
    # Poll only the admitted launch universe — rejected candidates (LINK, LTC,
    # AVAX, SUI) are not polled, so they cannot produce noise alerts.
    instruments = [
        f"{coin}/USDT"
        for coin, entry in universe.coins.items()
        if entry.role == "launch"
    ]
    timeframes = ["1h", "4h", "1d"]

    venue_adapters = [get_adapter(v, make_client(v)) for v in venues]

    # HTTP client for Telegram/Healthchecks
    async with httpx.AsyncClient(timeout=30.0) as hc_client:
        # Enforce alert startup gate BEFORE any venue task starts (D-13)
        await enforce_alert_startup(settings, hc_client)

        # Launch one asyncio task per venue
        tasks = []
        for venue, adapter in zip(venues, venue_adapters, strict=True):
            cfg = _VenueConfig(
                venue=venue,
                adapter=adapter,
                instruments=instruments,
                timeframes=timeframes,
            )
            task = asyncio.create_task(
                _run_venue_task(
                    stop,
                    engine,
                    hc_client,
                    cfg,
                    settings,
                    rng,
                    hc_throttle,
                    skew_state,
                    empty_counts,
                    inactive_skipped,
                )
            )
            tasks.append(task)

        # Wait for stop signal — or for a venue task to die. A crashed venue
        # task must exit the worker (Compose restarts it) instead of leaving the
        # container "healthy" while writing nothing.
        stop_task = asyncio.create_task(stop.wait())
        failed: list[BaseException] = []
        try:
            await asyncio.wait(
                [stop_task, *tasks], return_when=asyncio.FIRST_COMPLETED
            )
            for task in tasks:
                if task.done() and not task.cancelled():
                    exc = task.exception()
                    if exc is not None:
                        failed.append(exc)
        finally:
            # Cancel all venue tasks
            stop_task.cancel()
            for task in tasks:
                task.cancel()
            await asyncio.gather(stop_task, *tasks, return_exceptions=True)

        if failed:
            for exc in failed:
                logger.error("ingest venue task crashed: %r", exc)
            raise RuntimeError(f"ingest venue task crashed: {failed[0]!r}")

    await engine.dispose()


def main() -> None:
    """Refuse to start on invalid committed config, then run the poller host."""
    from app.configs import ConfigError
    from app.main import validate_startup_config

    try:
        fingerprint = validate_startup_config()
    except ConfigError as exc:
        print(f"ingest: refusing to start — {exc}", flush=True)
        raise SystemExit(2) from None
    print(f"config: {fingerprint}", flush=True)

    # Lazily import ccxt so `python -m app.workers.ingest --help` doesn't need it
    import ccxt  # noqa: F401
    asyncio.run(_run(ingest_engine()))


if __name__ == "__main__":
    main()