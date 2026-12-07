#!/usr/bin/env python3
"""Scheduled-jobs worker (Phase 1 stub).

Long-running asyncio process that will host the APScheduler jobs in a later
phase. Phase 1 keeps an idle heartbeat loop using the app role (``app_engine``)
and exits cleanly on ``SIGTERM``/``SIGINT`` so its Compose healthcheck can judge
DB reachability.

Usage:
    python -m app.workers.jobs
"""
from __future__ import annotations

import asyncio
import signal

from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import app_engine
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
            print(f"jobs: heartbeat {'ok' if ok else 'db-unreachable'}", flush=True)
            try:
                await asyncio.wait_for(stop.wait(), timeout=HEARTBEAT_SECONDS)
            except TimeoutError:
                pass
    finally:
        await engine.dispose()


def main() -> None:
    asyncio.run(_run(app_engine()))


if __name__ == "__main__":
    main()
