#!/usr/bin/env python3
"""CryptoCane database health probe (Compose healthcheck + ``GET /health``).

A process is healthy only when Postgres is reachable **and** the Phase 1 schema
artifacts exist — ``public.candles`` and ``public.upsert_closed``. A bare
``SELECT 1`` would report healthy against a database that is up but has not been
migrated, which is exactly the false-green this probe exists to prevent (D-09,
T-01-09).

The same :func:`probe` backs ``GET /health`` in ``app.main`` so the HTTP surface
and the container healthcheck cannot disagree.

This module also provides a separate stream-state read for the ``ingest health``
CLI view (D-15) — it reads the newest ``stream_state`` heartbeat row without
ever poking the running worker.

Usage:
    python -m app.healthcheck
    HEALTHCHECK_DATABASE_URL=... python -m app.healthcheck
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import get_settings
from app.db import engine_for

# Reachable AND the phase artifacts exist. ``to_regclass`` is NULL when the table
# is absent; the pg_proc/pg_namespace lookup finds ``upsert_closed`` in public.
SCHEMA_PROBE_SQL = """
SELECT to_regclass('public.candles') IS NOT NULL AS candles_ok,
       EXISTS (
           SELECT 1
           FROM pg_proc p
           JOIN pg_namespace n ON n.oid = p.pronamespace
           WHERE n.nspname = 'public' AND p.proname = 'upsert_closed'
       ) AS upsert_ok
"""

# Stream-state heartbeat read for ``ingest health`` (D-15): newest heartbeat row.
STREAM_HEARTBEAT_SQL = """
SELECT exchange, instrument, timeframe, last_closed_bar, next_due, status, updated_at
FROM public.stream_state
ORDER BY updated_at DESC
LIMIT 1
"""

PROBE_TIMEOUT_SECONDS = 3.0
HEARTBEAT_TIMEOUT_SECONDS = 3.0


@dataclass(frozen=True)
class StreamHeartbeat:
    """Newest stream_state heartbeat row for the ``ingest health`` view."""
    exchange: str
    instrument: str
    timeframe: str
    last_closed_bar: datetime | None
    next_due: datetime
    status: str
    updated_at: datetime


async def probe(engine: AsyncEngine, timeout: float = PROBE_TIMEOUT_SECONDS) -> bool:
    """Return True only when the DB is reachable and both phase objects exist.

    Never raises: any connection/schema/timeout failure is a ``False`` (the
    caller turns that into 503 / exit 1). ``CancelledError`` is a ``BaseException``
    and is deliberately *not* caught, so an outer cancellation still propagates.
    """

    async def _run() -> bool:
        async with engine.connect() as conn:
            row = (await conn.execute(text(SCHEMA_PROBE_SQL))).one()
            return bool(row.candles_ok) and bool(row.upsert_ok)

    try:
        return await asyncio.wait_for(_run(), timeout=timeout)
    except Exception:  # noqa: BLE001 - a health probe must never crash its caller
        return False


async def read_stream_heartbeat(
    engine: AsyncEngine, timeout: float = HEARTBEAT_TIMEOUT_SECONDS
) -> StreamHeartbeat | None:
    """Read the newest stream_state heartbeat row (D-15).

    Separate from :func:`probe` so the Compose healthcheck and ``GET /health``
    remain unchanged. Never raises: any failure returns ``None``.
    """

    async def _run() -> StreamHeartbeat | None:
        async with engine.connect() as conn:
            row = (await conn.execute(text(STREAM_HEARTBEAT_SQL))).first()
            if row is None:
                return None
            return StreamHeartbeat(
                exchange=row[0],
                instrument=row[1],
                timeframe=row[2],
                last_closed_bar=row[3],
                next_due=row[4],
                status=row[5],
                updated_at=row[6],
            )

    try:
        return await asyncio.wait_for(_run(), timeout=timeout)
    except Exception:  # noqa: BLE001 - a health probe must never crash its caller
        return None


def _resolve_dsn() -> str | None:
    """Prefer the per-service healthcheck DSN, else the app-role DSN."""
    settings = get_settings()
    return settings.healthcheck_database_url or settings.app_database_url


async def _run_probe() -> bool:
    dsn = _resolve_dsn()
    if not dsn:
        return False
    engine = engine_for(dsn)
    try:
        return await probe(engine)
    finally:
        await engine.dispose()


def main() -> int:
    ok = asyncio.run(_run_probe())
    # Generic message only — never echo the DSN or a password (T-01-10).
    message = (
        "healthcheck: database ok"
        if ok
        else "healthcheck: database unavailable or schema missing"
    )
    print(message)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
