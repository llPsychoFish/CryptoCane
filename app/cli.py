#!/usr/bin/env python3
"""CryptoCane database CLI.

Subcommands each use the least-privilege DSN for their job:

    inspect       app role  (APP_DATABASE_URL)     SELECT only
    write-sample  ingest role (INGEST_DATABASE_URL) EXECUTE upsert_closed only
    seed          owner role (DATABASE_URL)         idempotent reference data

Usage:
    python -m app.cli inspect
    python -m app.cli write-sample
    python -m app.cli seed
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import text

from app.db import app_engine, ingest_engine, owner_engine
from app.seed import apply_seed

INSPECT_SQL = """
SELECT exchange,
       instrument,
       timeframe,
       count(*) AS candle_count,
       max(open_time + public.timeframe_interval(timeframe)) AS newest_closed_bar
FROM public.candles
GROUP BY exchange, instrument, timeframe
ORDER BY exchange, instrument, timeframe
"""

UPSERT_SQL = """
SELECT public.upsert_closed(
    :exchange, :instrument, :timeframe, :open_time,
    :open, :high, :low, :close, :volume
)
"""

SEED_COUNT_SQL = """
SELECT (SELECT count(*) FROM public.exchanges)          AS exchanges,
       (SELECT count(*) FROM public.instruments)        AS instruments,
       (SELECT count(*) FROM public.instrument_symbols) AS instrument_symbols
"""


async def _inspect() -> int:
    engine = app_engine()
    try:
        async with engine.connect() as conn:
            rows = (await conn.execute(text(INSPECT_SQL))).all()
    finally:
        await engine.dispose()

    print(f"{'exchange':<10} {'instrument':<10} {'tf':<4} {'candles':>8}  newest_closed_bar")
    print("-" * 66)
    for exchange, instrument, timeframe, candle_count, newest in rows:
        newest_str = newest.isoformat() if newest is not None else "-"
        print(f"{exchange:<10} {instrument:<10} {timeframe:<4} {candle_count:>8}  {newest_str}")
    if not rows:
        print("(no candles stored)")
    return 0


async def _write_sample() -> int:
    engine = ingest_engine()
    now = datetime.now(UTC)
    # A bar that closed at least one full interval ago is guaranteed closed.
    open_time = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=2)
    params = {
        "exchange": "binance",
        "instrument": "BTC/USDT",
        "timeframe": "1h",
        "open_time": open_time,
        "open": Decimal("100000"),
        "high": Decimal("100500"),
        "low": Decimal("99500"),
        "close": Decimal("100200"),
        "volume": Decimal("12.345"),
    }
    try:
        async with engine.begin() as conn:
            inserted = (await conn.execute(text(UPSERT_SQL), params)).scalar_one()
    finally:
        await engine.dispose()

    print(
        f"write-sample: upsert_closed returned {inserted} "
        "(True = new row, False = already present)"
    )
    return 0


async def _seed() -> int:
    engine = owner_engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(apply_seed)
            counts = (await conn.execute(text(SEED_COUNT_SQL))).one()
    finally:
        await engine.dispose()

    exchanges, instruments, instrument_symbols = counts
    print(
        f"seed: exchanges={exchanges} instruments={instruments} "
        f"instrument_symbols={instrument_symbols}"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli", description="CryptoCane database CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("inspect", help="print candle counts + newest closed bar (app role, SELECT)")
    sub.add_parser(
        "write-sample", help="write one closed 1h candle via upsert_closed (ingest role)"
    )
    sub.add_parser("seed", help="idempotently seed reference data (owner role)")

    args = parser.parse_args(argv)

    if args.command == "inspect":
        return asyncio.run(_inspect())
    if args.command == "write-sample":
        return asyncio.run(_write_sample())
    if args.command == "seed":
        return asyncio.run(_seed())

    parser.error(f"unknown command: {args.command}")
    return 2  # unreachable; argparse.error exits


if __name__ == "__main__":
    raise SystemExit(main())
