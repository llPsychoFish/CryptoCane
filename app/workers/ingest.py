#!/usr/bin/env python3
"""Ingest worker (Phase 1 stub).

Long-running asyncio process. Phase 1 does **not** fetch exchanges yet (that is
Phase 2/3); it periodically probes the database with the ingest role and logs a
heartbeat so the container stays up while its Compose healthcheck
(``python -m app.healthcheck`` against the ingest DSN) reflects DB reachability.
``SIGTERM``/``SIGINT`` trigger a clean shutdown.

Usage:
    python -m app.workers.ingest
"""
from __future__ import annotations

import asyncio
import signal

from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import ingest_engine
from app.healthcheck import probe

HEARTBEAT_SECONDS = 30


async def _run(engine: AsyncEngine) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # pragma: no cover - non-Unix platforms
            pass
    try:
        while not stop.is_set():
            ok = await probe(engine)
            print(f"ingest: heartbeat {'ok' if ok else 'db-unreachable'}", flush=True)
            try:
                await asyncio.wait_for(stop.wait(), timeout=HEARTBEAT_SECONDS)
            except TimeoutError:
                pass
    finally:
        await engine.dispose()


def main() -> None:
    """Refuse to start on invalid committed config, then run the heartbeat loop."""
    from app.configs import ConfigError
    from app.main import validate_startup_config

    try:
        fingerprint = validate_startup_config()
    except ConfigError as exc:
        print(f"ingest: refusing to start — {exc}", flush=True)
        raise SystemExit(2) from None
    print(f"config: {fingerprint}", flush=True)
    asyncio.run(_run(ingest_engine()))


if __name__ == "__main__":
    main()
