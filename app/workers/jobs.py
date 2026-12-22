#!/usr/bin/env python3
"""Scheduled-jobs worker — APScheduler host with advisory lock (D-17/D-19).

Holds session-level pg_try_advisory_lock(SCHEDULER_LOCK_KEY) on a dedicated
connection for process lifetime. Runs AsyncIOScheduler(timezone=utc) with
misfire_grace_time/coalesce/max_instances=1. Jobs: gap_sweep (5min),
news_poll (>=15min), daily_audit (1/day), heartbeat (~hourly). Dispatches
testable run_alert_cycle gated by ALERTS_ENABLED (false logs `alerts DISABLED`,
send nothing; true loads → decides → owner-chat send → persists, failed send
never crashes). Phase-1 shell KEPT + config gate and enforce_alert_startup
mirrored.

Usage:
    python -m app.workers.jobs
"""
from __future__ import annotations

import asyncio
import logging
import signal
import time
from datetime import UTC, datetime, timedelta

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.config import get_settings
from app.db import app_engine, ingest_engine
from app.healthstreams import (
    OVERDUE_GRACE,
    load_alert_state,
    load_stream_health,
    persist_alert_outcomes,
)
from app.ingest import sweep
from app.ingest.news import NEWS_SOURCES, run_news_poll
from app.notify import ping_progress, send_telegram, verify_telegram_config

logger = logging.getLogger(__name__)

# D-17: stable advisory lock key (64-bit signed int) for the scheduler.
# Chosen arbitrarily; must be unique across all advisory lock uses in this DB.
SCHEDULER_LOCK_KEY = 0x435259505443414E  # "CRYPTCAN" as int64

# Job intervals (D-19: explicit misfire_grace_time + coalesce + max_instances=1)
GAP_SWEEP_INTERVAL_MINUTES = 5
NEWS_POLL_INTERVAL_MINUTES = 15
DAILY_AUDIT_HOUR = 3  # 03:00 UTC
HEARTBEAT_INTERVAL_MINUTES = 60

# Misfire grace time: small so a late run is skipped rather than queued
MISFIRE_GRACE_SECONDS = 90

HEARTBEAT_SECONDS = 30


async def _acquire_scheduler_lock(engine: AsyncEngine) -> AsyncConnection | None:
    """Acquire session-level advisory lock on a dedicated connection.

    Returns the connection holding the lock, or None if lock unavailable.
    The connection must be kept open for the process lifetime.
    """
    conn = await engine.connect()
    try:
        result = await conn.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": SCHEDULER_LOCK_KEY}
        )
        acquired = result.scalar_one()
        if acquired:
            logger.info("jobs: acquired scheduler advisory lock")
            return conn
        else:
            logger.warning("jobs: scheduler lock held by another instance — exiting")
            await conn.close()
            return None
    except Exception as exc:  # noqa: BLE001 - lock failure is fatal for startup
        logger.error("jobs: failed to acquire scheduler lock: %r", exc)
        await conn.close()
        return None


async def _release_scheduler_lock(conn: AsyncConnection | None) -> None:
    """Release the advisory lock by closing the dedicated connection."""
    if conn is not None:
        await conn.close()
        logger.info("jobs: released scheduler advisory lock")


async def enforce_alert_startup(
    settings,
    client: httpx.AsyncClient,
    *,
    sleep=None,
) -> None:
    """Explicit alert-arming startup gate (D-13) — mirrored from ingest worker.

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


async def run_alert_cycle(
    app_eng: AsyncEngine,
    settings,
    hc_client: httpx.AsyncClient,
    *,
    now: datetime | None = None,
    sleep=None,
) -> list:
    """Testable alert cycle gated by ALERTS_ENABLED (D-13/D-11/D-12).

    False: log `alerts DISABLED` and return [] without contacting Telegram or
    writing alert_state (no silent half-send, no cooldown consumed while disabled).
    True: load_alert_state → decide_alerts → send_telegram (owner chat) →
    persist_alert_outcomes. A failed send_telegram returns False and is logged,
    never aborting the cycle.
    """
    if not settings.alerts_enabled:
        logger.warning("alerts DISABLED (ALERTS_ENABLED=false) — alert cycle skipped")
        return []

    now_dt = now if now is not None else datetime.now(UTC)

    # Load stream health and alert state
    streams = await load_stream_health(app_eng)
    alert_state = await load_alert_state(app_eng)

    # Decide alerts
    from app.healthstreams import decide_alerts
    alerts = decide_alerts(now_dt, streams, alert_state)

    if not alerts:
        return []

    # Send each alert via Telegram to owner chat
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
            logger.info("alert sent: %s", alert.subject)
        else:
            logger.error("alert send failed (logged, not crashing): %s", alert.subject)
            # Failed send does NOT add to sent_alerts, so it won't be persisted
            # and cooldown is not consumed — will retry next cycle

    # Persist outcomes for successfully sent alerts
    if sent_alerts:
        async with app_eng.begin() as conn:
            await persist_alert_outcomes(conn, sent_alerts, now_dt)

    return sent_alerts


async def _gap_sweep_job(
    app_eng: AsyncEngine,
    ingest_eng: AsyncEngine,
    settings,
    hc_client: httpx.AsyncClient,
    hc_throttle: dict[str, float],
) -> None:
    """Gap sweep: find_gaps -> classify -> repair_gaps -> alert cycle (D-05/D-06/D-07/D-11/D-12)."""
    try:
        now = datetime.now(UTC)
        # Leave bars still inside the D-10 settle/overdue grace to live ingest:
        # its poll runs at boundary + 60 s with up to 120 s per-pair jitter.
        # Sweeping fresher slots races that poll, fills normal bars as "venue
        # outages" in repair_log, and makes ingest see written=false so it never
        # records stream_state heartbeats. After the grace, a missing bar is a
        # real sweep/alert candidate.
        settle_now = now - OVERDUE_GRACE
        window_start = settle_now - timedelta(days=sweep.LOOKBACK_DAYS)
        window_end = settle_now

        # Find gaps across all venues/instruments/timeframes
        all_holes = await sweep.find_gaps(
            app_eng,
            window_start=window_start,
            window_end=window_end,
            now=settle_now,
        )

        # The sweep covers supported streams only: the committed universe
        # (base tickers) expanded to canonical BASE/USDT. Retired series keep
        # their stored evidence candles but are not active streams — without
        # this filter TON/USDT's 30-day window looks like ~930 phantom holes
        # hammered at Binance on every sweep.
        from app.configs.universe import load_universe

        universe, _ = load_universe("config/coin_universe.toml")
        # Sweep covers the admitted launch universe only — rejected candidates
        # are not polled, so their gaps are not repaired or alerted.
        instruments = [
            f"{coin}/USDT"
            for coin, entry in universe.coins.items()
            if entry.role == "launch"
        ]
        active_instruments = set(instruments)
        all_holes = [h for h in all_holes if h.instrument in active_instruments]

        if not all_holes:
            # Clean sweep — DB query only, no exchange contact (D-05)
            logger.info("gap sweep: clean (no holes)")
            # Ping dead-man on clean sweep progress (D-14)
            await ping_progress(
                hc_client,
                settings.healthchecks_ping_url,
                hc_throttle,
                time.time(),
            )
            # Still run alert cycle for stalled streams
            await run_alert_cycle(app_eng, settings, hc_client, now=now)
            return

        # Classify: venue-wide outage vs exchange-side gap (D-07)
        all_pairs_for_venue = {
            "binance": instruments,
            "bybit": instruments,
            "okx": instruments,
        }
        venue_wide, exchange_side = sweep.classify(all_holes, all_pairs_for_venue)

        # Repair each venue's holes
        from app.ingest.adapters import get_adapter, make_client

        for venue in ("binance", "bybit", "okx"):
            venue_holes = [h for h in all_holes if h.exchange == venue]
            if not venue_holes:
                continue

            # Exchange-side holes: covered by a per-pair classified range
            ex_gaps = [
                h
                for h in venue_holes
                if any(
                    eg.instrument == h.instrument
                    and eg.timeframe == h.timeframe
                    and eg.from_time <= h.open_time <= eg.to_time
                    for eg in exchange_side
                    if eg.exchange == venue
                )
            ]
            # Venue-wide holes: covered by a venue-wide classified range
            vw_gaps = [
                h
                for h in venue_holes
                if any(
                    vw.timeframe == h.timeframe
                    and h.instrument in vw.instruments
                    and vw.from_time <= h.open_time <= vw.to_time
                    for vw in venue_wide
                    if vw.exchange == venue
                )
            ]

            if not ex_gaps and not vw_gaps:
                continue

            adapter = get_adapter(venue, make_client(venue))

            if ex_gaps:
                await sweep.repair_gaps(
                    ingest_eng,
                    adapter,
                    ex_gaps,
                    kind="exchange_side_gap",
                    now=now,
                )

            if vw_gaps:
                await sweep.repair_gaps(
                    ingest_eng,
                    adapter,
                    vw_gaps,
                    kind="venue_wide_outage",
                    now=now,
                )

        # Ping dead-man on progress (D-14)
        await ping_progress(
            hc_client,
            settings.healthchecks_ping_url,
            hc_throttle,
            time.time(),
        )

        # Alert cycle (D-11/D-12/D-13)
        await run_alert_cycle(app_eng, settings, hc_client, now=now)

    except Exception as exc:  # noqa: BLE001 - one job failure must not stop the others
        logger.error("gap_sweep job failed: %r", exc)


async def _news_poll_job(
    app_eng: AsyncEngine,
    settings,
    hc_client: httpx.AsyncClient,
    hc_throttle: dict[str, float],
) -> None:
    """News poller job (OPS-03/D-20/D-21)."""
    try:
        from app.ingest.news import DEFAULT_SOURCE_HEALTH

        def client_factory() -> httpx.AsyncClient:
            # run_news_poll opens the factory result with ``async with`` —
            # httpx.AsyncClient itself is the async context manager.
            return httpx.AsyncClient(timeout=30.0, headers={"User-Agent": "CryptoCane/0.1"})

        results = await run_news_poll(app_eng, client_factory, NEWS_SOURCES, DEFAULT_SOURCE_HEALTH)

        for result in results:
            if result.status == "ok":
                logger.info(
                    "news: %s fetched=%d inserted=%d",
                    result.source,
                    result.fetched,
                    result.inserted,
                )
            elif result.status == "empty":
                logger.warning("news: %s returned empty (stream-health)", result.source)
            elif result.status == "dropped":
                logger.error("news: %s dropped — %s", result.source, result.reason)

        # Ping dead-man on progress (D-14)
        await ping_progress(
            hc_client,
            settings.healthchecks_ping_url,
            hc_throttle,
            time.time(),
        )

    except Exception as exc:  # noqa: BLE001 - one job failure must not stop the others
        logger.error("news_poll job failed: %r", exc)


async def _daily_audit_job(app_eng: AsyncEngine) -> None:
    """Daily 2-year read-only audit (D-08)."""
    try:
        now = datetime.now(UTC)
        holes = await sweep.audit_gaps(app_eng, lookback_days=sweep.AUDIT_LOOKBACK_DAYS, now=now)
        if holes:
            logger.warning(
                "daily audit: %d holes found over %d days",
                len(holes),
                sweep.AUDIT_LOOKBACK_DAYS,
            )
            # Log first few for visibility
            for hole in holes[:10]:
                logger.warning(
                    "  hole: %s %s %s %s",
                    hole.exchange,
                    hole.instrument,
                    hole.timeframe,
                    hole.open_time.isoformat(),
                )
            if len(holes) > 10:
                logger.warning("  ... and %d more", len(holes) - 10)
        else:
            logger.info("daily audit: clean (no holes over %d days)", sweep.AUDIT_LOOKBACK_DAYS)
    except Exception as exc:  # noqa: BLE001 - one job failure must not stop the others
        logger.error("daily_audit job failed: %r", exc)


async def _heartbeat_job(
    app_eng: AsyncEngine,
    settings,
    hc_client: httpx.AsyncClient,
    hc_throttle: dict[str, float],
) -> None:
    """Dead-man heartbeat job — ping on real progress, not liveness (D-14)."""
    try:
        # Ping Healthchecks — only if we've made real progress (tracked via throttle)
        # This job runs ~hourly; ping_progress is throttled to <=1/min
        await ping_progress(
            hc_client,
            settings.healthchecks_ping_url,
            hc_throttle,
            time.time(),
        )
        logger.info("jobs: heartbeat ping")
    except Exception as exc:  # noqa: BLE001 - heartbeat failure is non-fatal
        logger.warning("heartbeat job failed: %r", exc)


async def _run(engine: AsyncEngine) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # pragma: no cover - non-Unix platforms
            pass

    settings = get_settings()

    # Refuse to start on invalid committed config (mirror ingest)
    try:
        from app.configs import ConfigError
        from app.main import validate_startup_config
        fingerprint = validate_startup_config()
    except ConfigError as exc:
        print(f"jobs: refusing to start — {exc}", flush=True)
        raise SystemExit(2) from None
    print(f"config: {fingerprint}", flush=True)

    # Acquire scheduler advisory lock on dedicated connection
    lock_conn = await _acquire_scheduler_lock(engine)
    if lock_conn is None:
        raise SystemExit(1)

    # Build ingest engine for repair writes (upsert_closed)
    ingest_eng = ingest_engine()

    # HTTP client for Telegram/Healthchecks
    async with httpx.AsyncClient(timeout=30.0) as hc_client:
        # Enforce alert startup gate (mirrored from ingest)
        await enforce_alert_startup(settings, hc_client)

        # Build scheduler with explicit UTC and misfire/coalesce policy (D-19)
        scheduler = AsyncIOScheduler(
            timezone=UTC,
            job_defaults={
                "misfire_grace_time": MISFIRE_GRACE_SECONDS,
                "coalesce": True,
                "max_instances": 1,
            },
        )

        hc_throttle: dict[str, float] = {"last": -1e18}

        # Register jobs with replace_existing=True
        scheduler.add_job(
            _gap_sweep_job,
            "interval",
            minutes=GAP_SWEEP_INTERVAL_MINUTES,
            id="gap_sweep",
            args=[engine, ingest_eng, settings, hc_client, hc_throttle],
            replace_existing=True,
        )
        scheduler.add_job(
            _news_poll_job,
            "interval",
            minutes=NEWS_POLL_INTERVAL_MINUTES,
            id="news_poll",
            args=[engine, settings, hc_client, hc_throttle],
            replace_existing=True,
        )
        scheduler.add_job(
            _daily_audit_job,
            "cron",
            hour=DAILY_AUDIT_HOUR,
            minute=0,
            id="daily_audit",
            args=[engine],
            replace_existing=True,
        )
        scheduler.add_job(
            _heartbeat_job,
            "interval",
            minutes=HEARTBEAT_INTERVAL_MINUTES,
            id="heartbeat",
            args=[engine, settings, hc_client, hc_throttle],
            replace_existing=True,
        )

        scheduler.start()
        logger.info(
                "jobs: scheduler started with gap_sweep(%dmin), news_poll(%dmin), "
                "daily_audit(%d:00), heartbeat(%dmin)",
                GAP_SWEEP_INTERVAL_MINUTES,
                NEWS_POLL_INTERVAL_MINUTES,
                DAILY_AUDIT_HOUR,
                HEARTBEAT_INTERVAL_MINUTES,
            )

        try:
            await stop.wait()
        finally:
            scheduler.shutdown(wait=False)
            await _release_scheduler_lock(lock_conn)
            await ingest_eng.dispose()

    await engine.dispose()


def main() -> None:
    asyncio.run(_run(app_engine()))


if __name__ == "__main__":
    main()