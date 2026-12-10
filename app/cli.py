#!/usr/bin/env python3
"""CryptoCane database CLI.

Subcommands each use the least-privilege DSN for their job:

    inspect           app role  (APP_DATABASE_URL)     SELECT only
    write-sample      ingest role (INGEST_DATABASE_URL) EXECUTE upsert_closed only
    try-write-unclosed ingest role (INGEST_DATABASE_URL) deliberate guard rejection
    backfill          ingest role (INGEST_DATABASE_URL) EXECUTE upsert_closed only
    seed              owner role (DATABASE_URL)         idempotent reference data

`try-write-unclosed` drives the real database guard end-to-end and encodes the
exit contract (RESEARCH Open Question #1): a 23514 rejection exits 3, an
unexpected insert success (guard broken) exits 1, any other error exits 2, and
`--expect-reject` inverts only the rejection case to 0 for CI.

Usage:
    python -m app.cli inspect
    python -m app.cli write-sample
    python -m app.cli try-write-unclosed [--expect-reject]
    python -m app.cli backfill [--coins ...] [--exchanges ...] [--timeframes ...]
                               [--since ISO-8601] [--until ISO-8601] [--checksum-only]
    python -m app.cli seed
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import app_engine, ingest_engine, owner_engine
from app.seed import COINS, apply_seed

# Exit-code contract for `try-write-unclosed` (documented in the SUMMARY).
EXIT_OK = 0
EXIT_UNEXPECTED_SUCCESS = 1  # an unclosed bar landed — the guard is broken
EXIT_OTHER_ERROR = 2  # connection/config/unknown error
EXIT_REJECTED = 3  # the guard rejected the unclosed bar as required

# SQLSTATE raised by `upsert_closed`'s `USING ERRCODE = 'check_violation'`.
CHECK_VIOLATION = "23514"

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


def decide_exit_code(*, rejected: bool, succeeded: bool, expect_reject: bool) -> int:
    """Map a ``try-write-unclosed`` outcome to a CLI exit code (pure, testable).

    Contract (RESEARCH Open Question #1):

    * the guard rejected the bar with SQLSTATE 23514 -> 3 (0 with ``--expect-reject``)
    * the insert unexpectedly succeeded (guard broken) -> 1 (never inverted)
    * any other error -> 2
    """
    if rejected:
        return EXIT_OK if expect_reject else EXIT_REJECTED
    if succeeded:
        return EXIT_UNEXPECTED_SUCCESS
    return EXIT_OTHER_ERROR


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


async def _try_write_unclosed(expect_reject: bool) -> int:
    """Attempt to write a bar that is still open at ``now()`` via the real guard.

    The bar's ``open_time`` is the start of the current UTC hour, so its computed
    close (``open_time + 1h``) is strictly after ``now()`` and the SECURITY DEFINER
    guard must reject it with SQLSTATE 23514. The ingest role can only reach
    ``candles`` through ``upsert_closed``, so a successful insert would mean the
    guard is broken.
    """
    engine = ingest_engine()
    now = datetime.now(UTC)
    open_time = now.replace(minute=0, second=0, microsecond=0)  # closes at +1h > now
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
    except DBAPIError as exc:
        sqlstate = getattr(exc.orig, "sqlstate", None)
        if sqlstate == CHECK_VIOLATION:
            print("rejected as required")
        else:
            print(
                "try-write-unclosed: unexpected database error "
                f"(sqlstate={sqlstate}): {exc.orig}"
            )
        return decide_exit_code(
            rejected=(sqlstate == CHECK_VIOLATION),
            succeeded=False,
            expect_reject=expect_reject,
        )
    except Exception as exc:  # noqa: BLE001 - contract: any other error -> exit 2
        print(f"try-write-unclosed: unexpected error: {exc!r}")
        return EXIT_OTHER_ERROR
    finally:
        await engine.dispose()

    print(
        "try-write-unclosed: GUARD BROKEN — an unclosed bar was accepted "
        f"(upsert_closed returned {inserted}); "
        f"key=binance BTC/USDT 1h @ {open_time.isoformat()}"
    )
    return decide_exit_code(rejected=False, succeeded=True, expect_reject=expect_reject)


def _parse_iso_utc(value: str) -> datetime:
    """Parse an ISO-8601 value, rejecting a naive (timezone-less) datetime."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError(
            f"{value!r} is not timezone-aware; pass an ISO-8601 UTC value"
        )
    return dt.astimezone(UTC)


def _split_csv(value: str) -> list[str]:
    """Split a comma list, dropping blanks and surrounding whitespace."""
    return [item.strip() for item in value.split(",") if item.strip()]


def _print_backfill_results(results: list) -> None:
    print(
        f"{'exchange':<10} {'instrument':<12} {'tf':<4} {'written':>8} {'rejected':>8}  "
        f"{'first_bar':<25} {'last_bar':<25} note"
    )
    print("-" * 120)
    for result in results:
        first = result.first_bar.isoformat() if result.first_bar else "-"
        last = result.last_bar.isoformat() if result.last_bar else "-"
        print(
            f"{result.exchange:<10} {result.instrument:<12} {result.timeframe:<4} "
            f"{result.rows_written:>8} {result.rows_rejected:>8}  {first:<25} {last:<25} "
            f"{result.note or ''}"
        )


def backfill_exit_code(results: list) -> int:
    """Non-zero when any pair failed after its retries (a partial sweep)."""
    return (
        EXIT_OTHER_ERROR
        if any((result.note or "").startswith("failed:") for result in results)
        else EXIT_OK
    )


def _print_checksums(rows: list) -> None:
    print(
        f"{'exchange':<10} {'instrument':<12} {'tf':<4} {'bars':>8}  "
        f"{'first_bar':<25} {'last_bar':<25} digest"
    )
    print("-" * 120)
    for row in rows:
        first = row.first_bar.isoformat() if row.first_bar else "-"
        last = row.last_bar.isoformat() if row.last_bar else "-"
        print(
            f"{row.exchange:<10} {row.instrument:<12} {row.timeframe:<4} "
            f"{row.bars:>8}  {first:<25} {last:<25} {row.digest or '-'}"
        )
    if not rows:
        print("(no candles stored)")


BACKFILL_COST_EXPECTATION = (
    "~1,924 fetch_ohlcv requests, ~883,000 rows, "
    "~20-30 min wall clock (up to ~45 with retries)"
)


async def _backfill(args: argparse.Namespace) -> int:
    """Backfill candles through the single write path (see ``app.ingest.backfill``)."""
    # Imported lazily so `inspect`/`seed` never import ccxt.
    from app.domain import timeframe_to_timedelta
    from app.ingest.adapters import get_adapter
    from app.ingest.backfill import (
        DEFAULT_HISTORY_DAYS,
        BackfillAborted,
        backfill,
        checksums,
    )

    # --checksum-only is a pure read: never construct a ccxt client.
    if args.checksum_only:
        engine = app_engine()
        try:
            rows = await checksums(engine)
        finally:
            await engine.dispose()
        _print_checksums(rows)
        return EXIT_OK

    now = datetime.now(UTC)
    try:
        since = (
            _parse_iso_utc(args.since)
            if args.since
            else now - timedelta(days=DEFAULT_HISTORY_DAYS)
        )
        until = _parse_iso_utc(args.until) if args.until else now
        for timeframe in _split_csv(args.timeframes) if args.timeframes else ["1h", "4h", "1d"]:
            timeframe_to_timedelta(timeframe)  # fail fast on an unknown timeframe
    except ValueError as exc:
        print(f"backfill: {exc}")
        return EXIT_OTHER_ERROR

    if since >= until:
        print(
            f"backfill: --since ({since.isoformat()}) must be before "
            f"--until ({until.isoformat()})"
        )
        return EXIT_OTHER_ERROR

    coins = _split_csv(args.coins) if args.coins else list(COINS)
    venues = (
        _split_csv(args.exchanges) if args.exchanges else ["binance", "bybit", "okx"]
    )
    timeframes = (
        _split_csv(args.timeframes) if args.timeframes else ["1h", "4h", "1d"]
    )

    print(
        f"backfill: window {since.isoformat()} .. {until.isoformat()} | "
        f"venues {','.join(venues)} | coins {len(coins)} | timeframes "
        f"{','.join(timeframes)}",
        flush=True,
    )
    print(f"backfill: expected cost {BACKFILL_COST_EXPECTATION}", flush=True)

    engine = ingest_engine()
    try:
        adapters = {venue: get_adapter(venue) for venue in venues}
        results = await backfill(
            engine,
            adapters,
            coins,
            timeframes,
            since,
            until,
            resume=not args.full,
        )
    except BackfillAborted as exc:
        reason = "wall clock" if "wall clock" in str(exc) else "page cap"
        print(f"backfill: aborted ({reason}): {exc}")
        return EXIT_OTHER_ERROR
    except Exception as exc:  # noqa: BLE001 - HTTP/ccxt/config error -> exit 2
        print(f"backfill: failed: {exc!r}")
        return EXIT_OTHER_ERROR
    finally:
        await engine.dispose()

    _print_backfill_results(results)
    failed = [result for result in results if (result.note or "").startswith("failed:")]
    if failed:
        print(f"backfill: {len(failed)} pair(s) FAILED after retries:")
        for result in failed:
            print(
                f"  - {result.exchange} {result.instrument} {result.timeframe}: "
                f"{result.note}"
            )
    return backfill_exit_code(results)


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
    try_write = sub.add_parser(
        "try-write-unclosed",
        help="attempt an unclosed candle write; exits 3 when rejected (ingest role)",
    )
    try_write.add_argument(
        "--expect-reject",
        action="store_true",
        help="exit 0 on the expected 23514 rejection (for CI)",
    )
    sub.add_parser("seed", help="idempotently seed reference data (owner role)")

    backfill_parser = sub.add_parser(
        "backfill",
        help="paginate exchanges and store closed candles via upsert_closed (ingest role)",
    )
    backfill_parser.add_argument(
        "--coins",
        help="comma list of base symbols (default: every seeded coin)",
    )
    backfill_parser.add_argument(
        "--exchanges",
        help="comma list of venues (default: binance,bybit,okx)",
    )
    backfill_parser.add_argument(
        "--timeframes",
        help="comma list of 1h,4h,1d (default: 1h,4h,1d)",
    )
    backfill_parser.add_argument(
        "--since",
        help="ISO-8601 timezone-aware start (default: now - 730 days)",
    )
    backfill_parser.add_argument(
        "--until",
        help="ISO-8601 timezone-aware end (default: now)",
    )
    backfill_parser.add_argument(
        "--checksum-only",
        action="store_true",
        help="print per-pair digests from stored rows and exit (no network)",
    )
    backfill_parser.add_argument(
        "--full",
        action="store_true",
        help="ignore stored progress and replay the whole window (repairs a "
        "gap left in the middle of a pair's history)",
    )

    args = parser.parse_args(argv)

    if args.command == "inspect":
        return asyncio.run(_inspect())
    if args.command == "write-sample":
        return asyncio.run(_write_sample())
    if args.command == "try-write-unclosed":
        return asyncio.run(_try_write_unclosed(args.expect_reject))
    if args.command == "backfill":
        return asyncio.run(_backfill(args))
    if args.command == "seed":
        return asyncio.run(_seed())

    parser.error(f"unknown command: {args.command}")
    return 2  # unreachable; argparse.error exits


if __name__ == "__main__":
    raise SystemExit(main())
