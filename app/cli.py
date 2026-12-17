#!/usr/bin/env python3
"""CryptoCane database CLI.

Subcommands each use the least-privilege DSN for their job:

    inspect            app role  (APP_DATABASE_URL)     SELECT only
    write-sample       ingest role (INGEST_DATABASE_URL) EXECUTE upsert_closed only
    try-write-unclosed ingest role (INGEST_DATABASE_URL) deliberate guard rejection
    backfill           ingest role (INGEST_DATABASE_URL) EXECUTE upsert_closed only
    calibrate          app role  (APP_DATABASE_URL)     SELECT + live order books; reports/ only
    select-references  app role  (APP_DATABASE_URL)     SELECT + live reads; prints only
    screen             app role  (APP_DATABASE_URL)     SELECT + live reads; reports/ only
    compare            app role  (APP_DATABASE_URL)     SELECT; reports/ only
    seed               owner role (DATABASE_URL)         idempotent reference data
    ingest health      app role  (APP_DATABASE_URL)     SELECT only (read-only health view)
    ingest audit       app role  (APP_DATABASE_URL)     SELECT only (read-only hole audit)

`try-write-unclosed` drives the real database guard end-to-end and encodes the
exit contract (RESEARCH Open Question #1): a 23514 rejection exits 3, an
unexpected insert success (guard broken) exits 1, any other error exits 2, and
`--expect-reject` inverts only the rejection case to 0 for CI.

`select-references` and `screen` never write `config/*.toml`: the first prints a
proposal for a human to commit, the second prints and writes a dated report.
A `ConfigError` is printed and exits 2 without a traceback.

Usage:
    python -m app.cli inspect
    python -m app.cli write-sample
    python -m app.cli try-write-unclosed [--expect-reject]
    python -m app.cli backfill [--coins ...] [--exchanges ...] [--timeframes ...]
                               [--since ISO-8601] [--until ISO-8601] [--checksum-only]
    python -m app.cli calibrate [--spread-samples N] [--write|--no-write]
    python -m app.cli select-references [--coins ...] [--frozen-date YYYY-MM-DD]
                                        [--spread-samples N]
    python -m app.cli screen [--no-write] [--reports-dir DIR] [--spread-samples N]
                             [--coins ...]
    python -m app.cli compare [--coins ...] [--timeframes ...] [--since ISO-8601]
                              [--until ISO-8601] [--no-write] [--reports-dir DIR]
                              [--max-details N] [--top N]
    python -m app.cli seed
    python -m app.cli ingest health
    python -m app.cli ingest audit [--lookback-days N]
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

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

# Default `compare --check-calm` window: the verifier's fixed 90-day real-data
# spot-check window (2025-05-01 .. 2025-07-30, until exclusive). Fixed a
# priori — never re-shopped to find a passing window.
CALM_WINDOW_START = datetime(2025, 5, 1, tzinfo=UTC)
CALM_WINDOW_END = datetime(2025, 7, 30, tzinfo=UTC)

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


def _build_ingest_health_sql(instruments: list[str]) -> str:
    """Build the INGEST_HEALTH_SQL with instruments interpolated (config-sourced, safe).

    Uses proper cross joins to enumerate the full universe (exchanges × instruments × timeframes).
    Instruments are canonical format (e.g., BTC/USDT) from instrument_symbols.
    Returns a query that produces 0 rows when instruments is empty.
    """
    # Convert base symbols to canonical instrument format (all USDT pairs for now)
    canonical_instruments = [f"{coin}/USDT" for coin in instruments]
    
    if not canonical_instruments:
        # Return a query that produces 0 rows
        return (
            "SELECT exchange, instrument, timeframe, last_closed_bar, next_due, "
            "status, heartbeat_updated "
            "FROM (VALUES (NULL::text, NULL::text, NULL::text, NULL::timestamptz, "
            "NULL::timestamptz, NULL::text, NULL::timestamptz)) "
            "AS v(exchange, instrument, timeframe, last_closed_bar, next_due, "
            "status, heartbeat_updated) "
            "WHERE false"
        )
    
    instruments_str = "','".join(canonical_instruments)
    return f"""
WITH universe AS (
    SELECT e.exchange, i.instrument, t.timeframe
    FROM unnest(ARRAY['binance','bybit','okx']) AS e(exchange)
    CROSS JOIN unnest(ARRAY['{instruments_str}']) AS i(instrument)
    CROSS JOIN unnest(ARRAY['1h','4h','1d']) AS t(timeframe)
),
state AS (
    SELECT
        ss.exchange,
        ss.instrument,
        ss.timeframe,
        ss.last_closed_bar,
        ss.next_due,
        ss.status,
        ss.updated_at
    FROM public.stream_state ss
),
latest_candle AS (
    SELECT
        c.exchange,
        c.instrument,
        c.timeframe,
        max(c.open_time) AS last_candle_time
    FROM public.candles c
    GROUP BY c.exchange, c.instrument, c.timeframe
),
expected AS (
    SELECT
        u.exchange,
        u.instrument,
        u.timeframe,
        COALESCE(s.last_closed_bar, lc.last_candle_time) AS last_closed_bar,
        COALESCE(
            s.next_due,
            CASE
                WHEN s.last_closed_bar IS NOT NULL
                THEN s.last_closed_bar + public.timeframe_interval(u.timeframe)
                WHEN lc.last_candle_time IS NOT NULL
                THEN lc.last_candle_time + public.timeframe_interval(u.timeframe)
                ELSE date_bin(
                    public.timeframe_interval(u.timeframe),
                    now(),
                    TIMESTAMPTZ '1970-01-01 00:00:00+00'
                )
            END
        ) AS next_due,
        COALESCE(s.status, 'active') AS status,
        s.updated_at AS heartbeat_updated
    FROM universe u
    LEFT JOIN state s
        ON s.exchange = u.exchange
       AND s.instrument = u.instrument
       AND s.timeframe = u.timeframe
    LEFT JOIN latest_candle lc
        ON lc.exchange = u.exchange
       AND lc.instrument = u.instrument
       AND lc.timeframe = u.timeframe
)
SELECT exchange, instrument, timeframe, last_closed_bar, next_due, status, heartbeat_updated
FROM expected
ORDER BY exchange, instrument, timeframe
"""


def _format_age(last_closed_bar: datetime | None, now: datetime) -> str:
    """Format the age of the newest closed bar as a human-readable string."""
    if last_closed_bar is None:
        return "never"
    delta = now - last_closed_bar
    total_seconds = int(delta.total_seconds())
    if total_seconds < 60:
        return f"{total_seconds}s"
    minutes = total_seconds // 60
    if minutes < 60:
        return f"{minutes}m"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}h {minutes % 60}m"
    days = hours // 24
    return f"{days}d {hours % 24}h"


async def _ingest_health(engine=None) -> int:
    """Print per-stream newest closed candle + age + overdue + heartbeat (app role, read-only).

    If ``engine`` is provided, use it (for testing). Otherwise create one from the app DSN.
    """
    from pathlib import Path

    from app.config import get_settings
    from app.configs.universe import load_universe
    from app.db import app_engine
    from app.domain import require_utc

    owns_engine = engine is None
    if owns_engine:
        engine = app_engine()
    try:
        universe_path = Path("config/coin_universe.toml")
        universe, _ = load_universe(universe_path)
        instruments = list(universe.coins.keys())
        sql = _build_ingest_health_sql(instruments)
        async with engine.connect() as conn:
            rows = (await conn.execute(text(sql))).all()
    finally:
        if owns_engine:
            await engine.dispose()

    now = require_utc(datetime.now(UTC))

    # Table header
    header = (
        f"{'exchange':<10} {'instrument':<10} {'tf':<4} "
        f"{'newest_closed_bar':<30} {'age':>10}  {'overdue':<8} {'heartbeat':<30}"
    )
    print(header)
    print("-" * 110)

    measured = 0
    for row in rows:
        exchange, instrument, timeframe, last_closed_bar, next_due, _status, heartbeat_updated = row
        measured += 1
        last_closed_str = last_closed_bar.isoformat() if last_closed_bar is not None else "never"
        age_str = _format_age(last_closed_bar, now)
        # Handle None next_due (shouldn't happen with the SQL, but be safe)
        if next_due is None:
            overdue = "unknown"
        else:
            next_due_utc = require_utc(next_due)
            bar_missing = last_closed_bar is None or require_utc(last_closed_bar) < next_due_utc
            overdue = "yes" if bar_missing and now >= next_due_utc + timedelta(minutes=10) else "no"
        hb_str = heartbeat_updated.isoformat() if heartbeat_updated is not None else "none"
        row_str = (
            f"{exchange:<10} {instrument:<10} {timeframe:<4} "
            f"{last_closed_str:<30} {age_str:>10}  {overdue:<8} {hb_str:<30}"
        )
        print(row_str)

    if measured == 0:
        print("(no stream state recorded)")

    # Print explicit ALERTS_ENABLED status
    settings = get_settings()
    if settings.alerts_enabled:
        print("alerts ENABLED (ALERTS_ENABLED=true)")
    else:
        print("alerts DISABLED (ALERTS_ENABLED=false)")

    return health_exit_code(measured)


async def _ingest_audit(lookback_days: int = 730, engine=None) -> int:
    """Print read-only 2-year hole report (app role, read-only, no repairs).

    If ``engine`` is provided, use it (for testing). Otherwise create one from the app DSN.
    """
    from app.db import app_engine
    from app.ingest.sweep import audit_gaps

    owns_engine = engine is None
    if owns_engine:
        engine = app_engine()
    try:
        gaps = await audit_gaps(engine, lookback_days=lookback_days)
    finally:
        if owns_engine:
            await engine.dispose()

    if not gaps:
        print("(no holes found in the lookback window)")
        return EXIT_OK

    header = (
        f"{'exchange':<10} {'instrument':<12} {'tf':<4} "
        f"{'from':<30} {'to':<30} {'bars_missing':>12}"
    )
    print(header)
    print("-" * 100)
    for gap in gaps:
        from_str = gap.open_time.isoformat()
        to_str = gap.open_time.isoformat()  # single-slot gaps; from==to
        row_str = (
            f"{gap.exchange:<10} {gap.instrument:<12} {gap.timeframe:<4} "
            f"{from_str:<30} {to_str:<30} {1:>12}"
        )
        print(row_str)

    return EXIT_OK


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
        f"write-sample: upsert_closed returned {inserted} (True = new row, False = already present)"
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
                f"try-write-unclosed: unexpected database error (sqlstate={sqlstate}): {exc.orig}"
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
        raise ValueError(f"{value!r} is not timezone-aware; pass an ISO-8601 UTC value")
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


# Pair notes that mean the sweep is incomplete: a failed pair, or a pair that
# stopped because a whole fetched page was filtered (truncated history).
_INCOMPLETE_NOTE_PREFIXES = ("failed:", "stopped:")


def backfill_exit_code(results: list) -> int:
    """Non-zero when any pair failed after its retries or stopped early."""
    return (
        EXIT_OTHER_ERROR
        if any(
            (result.note or "").startswith(_INCOMPLETE_NOTE_PREFIXES)
            for result in results
        )
        else EXIT_OK
    )


def screen_exit_code(measured_coins: int) -> int:
    """0 only when at least one coin got a measurement from a live venue.

    ``screen`` is meaningless when every venue failed: the report would rank
    zeros and label healthy coins as failing. That is a data failure, not a
    clean run, so it exits non-zero and writes no report.
    """
    return EXIT_OK if measured_coins else EXIT_OTHER_ERROR


def health_exit_code(measured_streams: int) -> int:
    """0 only when the query ran and returned at least one stream.

    ``ingest health`` is meaningless when no stream state was recorded: the
    report would print nothing and imply a clean run. That is a data failure,
    not a clean run, so it exits non-zero with an explicit note.
    """
    return EXIT_OK if measured_streams else EXIT_OTHER_ERROR


def _calm_exit_code(gate_results) -> int:
    """0 when every armed calm gate passes, else EXIT_OTHER_ERROR (2).

    Informational (unarmed) rows never decide the exit code. This is the
    single exit-decision function the live check and the in-memory
    tightened-tolerance proof both drive.
    """
    from app.compare.report import calm_gates_pass

    return EXIT_OK if calm_gates_pass(gate_results) else EXIT_OTHER_ERROR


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
    "~1,924 fetch_ohlcv requests, ~883,000 rows, ~20-30 min wall clock (up to ~45 with retries)"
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
            _parse_iso_utc(args.since) if args.since else now - timedelta(days=DEFAULT_HISTORY_DAYS)
        )
        until = _parse_iso_utc(args.until) if args.until else now
        for timeframe in _split_csv(args.timeframes) if args.timeframes else ["1h", "4h", "1d"]:
            timeframe_to_timedelta(timeframe)  # fail fast on an unknown timeframe
    except ValueError as exc:
        print(f"backfill: {exc}")
        return EXIT_OTHER_ERROR

    if since >= until:
        print(
            f"backfill: --since ({since.isoformat()}) must be before --until ({until.isoformat()})"
        )
        return EXIT_OTHER_ERROR

    coins = _split_csv(args.coins) if args.coins else list(COINS)
    venues = _split_csv(args.exchanges) if args.exchanges else ["binance", "bybit", "okx"]
    timeframes = _split_csv(args.timeframes) if args.timeframes else ["1h", "4h", "1d"]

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
            print(f"  - {result.exchange} {result.instrument} {result.timeframe}: {result.note}")
    stopped = [result for result in results if (result.note or "").startswith("stopped:")]
    if stopped:
        print(
            f"backfill: {len(stopped)} pair(s) STOPPED early — history may be incomplete:"
        )
        for result in stopped:
            print(f"  - {result.exchange} {result.instrument} {result.timeframe}: {result.note}")
    return backfill_exit_code(results)


def _git_sha() -> str:
    """Short git SHA for the proposal stamp, or ``"unknown"`` when unavailable."""
    import subprocess

    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return "unknown"
    sha = result.stdout.strip()
    return sha if result.returncode == 0 and sha else "unknown"


def _config_note() -> str:
    """Report whether the frozen config exists, without ever writing to it."""
    from app.configs import ConfigError, config_fingerprint, load_required_configs

    try:
        loaded = load_required_configs()
    except ConfigError:
        return "config: not yet frozen (no config/*.toml); this is a proposal only"
    return f"config: {config_fingerprint(loaded)}"


async def _newest_daily_open(engine) -> datetime:
    """UTC open time of the newest stored closed daily bar (the volume cutoff)."""
    async with engine.connect() as conn:
        value = (
            await conn.execute(
                text("SELECT max(open_time) FROM public.candles WHERE timeframe = '1d'")
            )
        ).scalar_one()
    if value is None:
        raise ValueError("no stored daily candles to derive a volume window from")
    return value


async def _pairwise_samples(
    engine,
    *,
    instruments: list[str] | None = None,
    timeframes: tuple[str, ...] | list[str] | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> dict[str, dict[str, list[float]]]:
    """Every pairwise venue ``bps_diff`` per timeframe/field, from stored rows.

    Reference-independent on purpose: all venue pairs are compared, so the
    tolerances can be frozen before the reference map is chosen (D-09). ``align``
    stores prices as ``(open, high, low, close)``; that order is the field index.

    ``instruments``/``timeframes``/``since``/``until`` narrow the sample to the
    selection a ``compare`` run covers so the calibration benchmark is computed
    over the same rows; ``calibrate`` passes none and gets the whole history.
    """
    from app.compare.align import align_rows
    from app.compare.tolerances import bps_diff

    venues = ("binance", "bybit", "okx")
    fields = ("open", "high", "low", "close")
    selected_timeframes = tuple(timeframes) if timeframes else ("1h", "4h", "1d")
    pairwise: dict[str, dict[str, list[float]]] = {
        timeframe: {field: [] for field in fields} for timeframe in selected_timeframes
    }
    async with engine.connect() as conn:
        if instruments is None:
            instruments = [
                row[0]
                for row in (
                    await conn.execute(
                        text(
                            "SELECT DISTINCT instrument FROM public.candles "
                            "ORDER BY instrument"
                        )
                    )
                ).all()
            ]
        for instrument in instruments:
            for timeframe in selected_timeframes:
                sql = [
                    "SELECT exchange, instrument, timeframe, open_time,",
                    "       open, high, low, close",
                    "FROM public.candles",
                    "WHERE instrument = :instrument AND timeframe = :timeframe",
                ]
                params: dict[str, object] = {
                    "instrument": instrument,
                    "timeframe": timeframe,
                }
                if since is not None:
                    sql.append("AND open_time >= :since")
                    params["since"] = since
                if until is not None:
                    sql.append("AND open_time < :until")
                    params["until"] = until
                sql.append("ORDER BY open_time")
                rows = (
                    await conn.execute(text("\n".join(sql)), params)
                ).all()
                if not rows:
                    continue
                for bar in align_rows(rows, venues):
                    present = sorted(bar.prices)
                    if len(present) < 2:
                        continue
                    for i in range(len(present)):
                        for j in range(i + 1, len(present)):
                            left = bar.prices[present[i]]
                            right = bar.prices[present[j]]
                            for index, field in enumerate(fields):
                                pairwise[timeframe][field].append(
                                    float(bps_diff(left[index], right[index]))
                                )
    return pairwise


async def _calibrate(args: argparse.Namespace) -> int:
    """Measure the backfilled data and emit a dated threshold proposal (D-09/D-11).

    Venue eligibility is decided on the worst-case stored completeness across
    every timeframe a venue serves (1h/4h/1d) — a missing timeframe makes the
    venue ineligible, the same rule reference selection applies.
    """
    from app.ingest.adapters import fetch_quote_volume, get_adapter
    from app.ingest.book import fetch_spread_snapshot
    from app.screener.calibrate import (
        LAUNCH_COINS,
        CoinCalibrationInput,
        launch_eligibility_rows,
        propose_thresholds,
        render_proposal,
        series_by_coin_venue,
        write_proposal_report,
    )
    from app.screener.metrics import load_completeness
    from app.screener.tables import format_table

    calibrated_at = datetime.now(UTC).date()
    git_sha = _git_sha()
    launch = set(LAUNCH_COINS)

    engine = app_engine()
    try:
        completeness = await load_completeness(engine)
        volume_window_end = await _newest_daily_open(engine)
        pairwise = await _pairwise_samples(engine)
    except Exception as exc:  # noqa: BLE001 - DB/config error -> exit 2
        print(f"calibrate: failed to read stored data: {exc!r}")
        return EXIT_OTHER_ERROR
    finally:
        await engine.dispose()

    if not completeness:
        print("calibrate: no stored candles to calibrate from — run `backfill` first")
        return EXIT_OTHER_ERROR

    # Every stored timeframe per (coin, venue): eligibility is the worst case
    # across 1h/4h/1d, so collapsing to one preferred series is how CR-01 happened.
    series_by_key = series_by_coin_venue(completeness)

    listed_by_coin: dict[str, set[str]] = {}
    last_bar_by_coin: dict[str, datetime] = {}
    for series in completeness:
        if series.bars == 0:
            continue
        coin = series.instrument.split("/")[0]
        listed_by_coin.setdefault(coin, set()).add(series.exchange)
        last = last_bar_by_coin.get(coin)
        last_bar_by_coin[coin] = series.last_bar if last is None else max(last, series.last_bar)

    venues = ("binance", "bybit", "okx")
    measured: dict[tuple[str, str], dict] = {}
    failures: list[str] = []
    adapters: dict[str, object] = {}
    try:
        for coin in COINS:
            instrument = f"{coin}/USDT"
            for venue in venues:
                if venue not in listed_by_coin.get(coin, set()):
                    continue
                if venue not in adapters:
                    try:
                        adapters[venue] = get_adapter(venue)
                    except Exception as exc:  # noqa: BLE001 - build failure is a finding
                        failures.append(f"{coin} {venue}: client build failed: {exc!r}")
                        measured[(coin, venue)] = {"volume": None, "spread": None}
                        continue
                adapter = adapters[venue]
                volume = None
                try:
                    volume = fetch_quote_volume(adapter, instrument, days=30)
                except Exception as exc:  # noqa: BLE001 - a failed fetch is a finding
                    failures.append(f"{coin} {venue}: quote volume failed: {exc!r}")
                spread = None
                try:
                    spread = await fetch_spread_snapshot(
                        adapter, instrument, samples=args.spread_samples
                    )
                except Exception as exc:  # noqa: BLE001 - a failed snapshot is a finding
                    failures.append(f"{coin} {venue}: spread snapshot failed: {exc!r}")
                measured[(coin, venue)] = {"volume": volume, "spread": spread}
    finally:
        for adapter in adapters.values():
            close = getattr(getattr(adapter, "client", None), "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001 - best-effort teardown
                    pass

    coin_inputs: list[CoinCalibrationInput] = []
    for coin in COINS:
        venue_metrics = {}
        volumes = {}
        spreads: dict[str, Decimal | None] = {}
        for venue in venues:
            series = series_by_key.get((coin, venue))
            if series is None:
                continue
            venue_metrics[venue] = series
            entry = measured.get((coin, venue), {"volume": None, "spread": None})
            if entry["volume"] is not None:
                volumes[venue] = entry["volume"]
            snapshot = entry["spread"]
            spreads[venue] = snapshot.spread_bps if snapshot is not None else None
        if venue_metrics:
            coin_inputs.append(
                CoinCalibrationInput(
                    coin=coin,
                    role="launch" if coin in launch else "candidate",
                    venue_metrics=venue_metrics,
                    quote_volume_30d=volumes,
                    spread_bps=spreads,
                )
            )

    try:
        proposal = propose_thresholds(coin_inputs, pairwise, calibrated_at, git_sha)
    except ValueError as exc:
        print(f"calibrate: {exc}")
        return EXIT_OTHER_ERROR

    # Per-coin coverage table — ineligible coins stay visible, never dropped.
    coin_rows: list[dict[str, str]] = []
    for coin in COINS:
        listed = sorted(listed_by_coin.get(coin, set()))
        volumes_here = [measured.get((coin, venue), {}).get("volume") for venue in listed]
        present_volumes = [value for value in volumes_here if value is not None]
        best_volume = max(present_volumes) if present_volumes else None
        spread_values = []
        for venue in listed:
            snapshot = measured.get((coin, venue), {}).get("spread")
            if snapshot is not None and snapshot.spread_bps is not None:
                spread_values.append(snapshot.spread_bps)
        median_spread = statistics.median(spread_values) if spread_values else None
        last = last_bar_by_coin.get(coin)
        last_date = last.date().isoformat() if last is not None else "n/a"
        venue_count = len(listed)
        if venue_count < 2:
            status = "EXCLUDED"
            note = (
                f"single venue ({', '.join(listed) if listed else 'none'} only); "
                f"market ended {last_date}; fails listed>=2of3"
            )
        elif coin in launch:
            status = "launch"
            note = "calibration input"
        else:
            status = "candidate"
            note = "candidate"
        coin_rows.append(
            {
                "coin": coin,
                "role": "launch" if coin in launch else "candidate",
                "venues": str(venue_count),
                "volume_30d": f"{best_volume:,.0f}" if best_volume is not None else "n/a",
                "spread_bps": f"{median_spread:.4f}" if median_spread is not None else "n/a",
                "status": status,
                "note": note,
            }
        )

    thresholds = proposal.thresholds
    print(
        f"calibrate: volume_window_end={volume_window_end.isoformat()} "
        f"calibrated_at={calibrated_at.isoformat()} git_sha={git_sha}"
    )
    print(_config_note())
    print()
    print("proposed thresholds:")
    print(
        format_table(
            ["threshold", "value"],
            [
                ["volume_floor_usdt", str(thresholds.volume_floor_usdt)],
                ["spread_cap_bps", str(thresholds.spread_cap_bps)],
                ["completeness_min_pct", str(thresholds.completeness_min_pct)],
                ["history_min_days", str(thresholds.history_min_days)],
            ],
            ["l", "r"],
        )
    )
    print()
    print("per-timeframe tolerances (bps):")
    print(
        format_table(
            ["timeframe", "close", "open", "high", "low"],
            [
                [
                    timeframe,
                    str(tolerances.close),
                    str(tolerances.open),
                    str(tolerances.high),
                    str(tolerances.low),
                ]
                for timeframe, tolerances in thresholds.tolerances.items()
            ],
            ["l", "r", "r", "r", "r"],
        )
    )
    print()
    print("launch-coin volume distribution (30-day USDT quote volume):")
    print(
        format_table(
            ["coin", "volume_30d"],
            [[coin, f"{volume:,.0f}"] for coin, volume in proposal.volume_distribution],
            ["l", "r"],
        )
    )
    print()
    print("launch-coin spread distribution (median snapshot, bps):")
    print(
        format_table(
            ["coin", "spread_bps"],
            [[coin, f"{spread:.4f}"] for coin, spread in proposal.spread_distribution],
            ["l", "r"],
        )
    )
    print()
    print("coin coverage:")
    print(
        format_table(
            ["coin", "role", "venues", "volume_30d", "spread_bps", "status", "note"],
            [
                [
                    row["coin"],
                    row["role"],
                    row["venues"],
                    row["volume_30d"],
                    row["spread_bps"],
                    row["status"],
                    row["note"],
                ]
                for row in coin_rows
            ],
            ["l", "l", "r", "r", "r", "l", "l"],
        )
    )
    print()
    print("calibration eligibility (worst-case completeness across 1h/4h/1d):")
    print(
        format_table(
            ["coin", "venue", "completeness_pct", "eligible"],
            [
                [coin, venue, str(completeness_pct), "yes" if eligible else "no"]
                for coin, venue, completeness_pct, eligible in launch_eligibility_rows(coin_inputs)
            ],
            ["l", "l", "r", "l"],
        )
    )

    if failures:
        print()
        print(f"calibrate: {len(failures)} measurement(s) failed (reported, not hidden):")
        for failure in failures:
            print(f"  - {failure}")

    if args.no_write:
        print()
        print("calibrate: --no-write set; no report written")
        return EXIT_OK

    report = render_proposal(
        proposal,
        volume_window_end=volume_window_end.isoformat(),
        coin_rows=coin_rows,
        spread_samples=args.spread_samples,
    )
    try:
        path = write_proposal_report(Path("reports"), calibrated_at, report)
    except OSError as exc:
        print(f"calibrate: could not write report: {exc}")
        return EXIT_OTHER_ERROR
    print()
    print(f"calibrate: wrote {path}")
    return EXIT_OK


async def _select_references(args: argparse.Namespace) -> int:
    """Propose one reference venue per coin from measured data; write nothing."""
    from app.configs import ConfigError
    from app.configs.universe import load_universe
    from app.ingest.adapters import get_adapter
    from app.screener.select import (
        build_reference_entries,
        concentration_report,
        measure_coin,
    )
    from app.screener.tables import format_table

    universe_path = Path("config/coin_universe.toml")
    try:
        universe, _ = load_universe(universe_path)
    except ConfigError as exc:
        print(f"select-references: {exc}")
        return EXIT_OTHER_ERROR

    coins = _split_csv(args.coins) if args.coins else sorted(universe.coins)
    unknown = sorted(set(coins) - set(universe.coins))
    if unknown:
        print(f"select-references: coin(s) not in the universe: {unknown}")
        return EXIT_OTHER_ERROR

    frozen_date = datetime.now(UTC).date()
    if args.frozen_date:
        try:
            frozen_date = date.fromisoformat(args.frozen_date)
        except ValueError:
            print(
                f"select-references: --frozen-date {args.frozen_date!r} is not YYYY-MM-DD"
            )
            return EXIT_OTHER_ERROR

    adapters = {}
    try:
        for venue in ("binance", "bybit", "okx"):
            try:
                adapters[venue] = get_adapter(venue)
            except Exception as exc:  # noqa: BLE001 - one dead venue is a finding
                print(f"select-references: {venue} client unavailable: {exc!r}")
        if not adapters:
            print("select-references: no exchange client could be built")
            return EXIT_OTHER_ERROR

        engine = app_engine()
        try:
            measured = {}
            for coin in coins:
                measured[coin] = await measure_coin(
                    engine, coin, adapters, spread_samples=args.spread_samples
                )
        finally:
            await engine.dispose()
            for adapter in adapters.values():
                close = getattr(getattr(adapter, "client", None), "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:  # noqa: BLE001 - best-effort teardown
                        pass
    except Exception as exc:  # noqa: BLE001 - DB/connection error -> exit 2
        print(f"select-references: failed to measure: {exc!r}")
        return EXIT_OTHER_ERROR

    entries, notes = build_reference_entries(measured, frozen_date)
    rows = []
    for coin in coins:
        entry = entries.get(coin)
        rows.append(
            [
                coin,
                entry.exchange if entry else "none",
                f"{entry.completeness_pct:.2f}" if entry else "n/a",
                f"{entry.quote_volume_30d:,.2f}" if entry else "n/a",
                f"{entry.spread_snapshot_bps:.4f}" if entry else "n/a",
                (entry.override_reason or "-") if entry else "-",
            ]
        )

    print(f"select-references: frozen_date={frozen_date.isoformat()} "
          f"spread_samples={args.spread_samples}")
    print("config: nothing written — commit the values from this table by hand")
    print()
    print(
        format_table(
            ["coin", "exchange", "completeness %", "volume USDT", "spread bps", "override"],
            rows,
            ["l", "l", "r", "r", "r", "l"],
        )
    )
    warning = concentration_report(entries)
    if warning:
        print()
        print(f"WARNING: {warning}")
    if notes:
        print()
        print("notes:")
        for note in notes:
            print(f"  - {note}")
    if len(entries) < len(coins):
        print()
        print(f"placed {len(entries)} of {len(coins)} coins; the rest need a note, not a guess")
    return EXIT_OK


def _stale_days(window_end: datetime, last_bar: datetime | None) -> int | None:
    """Days between the volume window end and a venue's newest closed daily bar."""
    if last_bar is None:
        return None
    return max((window_end.date() - last_bar.date()).days, 0)


async def _screen(args: argparse.Namespace) -> int:
    """Rank every universe coin against the frozen rules; write a dated report."""
    from app.configs import ConfigError, config_fingerprint, load_required_configs
    from app.ingest.adapters import get_adapter
    from app.screener.metrics import load_completeness
    from app.screener.report import ScreenerRow, render_screener_report, write_report
    from app.screener.rules import CoinMetrics, admission
    from app.screener.select import choose_reference, measure_coin
    from app.screener.tables import format_table

    try:
        loaded = load_required_configs()
    except ConfigError as exc:
        print(f"screen: {exc}")
        return EXIT_OTHER_ERROR

    fingerprint = config_fingerprint(loaded)
    thresholds = loaded.thresholds
    universe = loaded.universe
    coins = _split_csv(args.coins) if args.coins else sorted(universe.coins)
    unknown = sorted(set(coins) - set(universe.coins))
    if unknown:
        print(f"screen: coin(s) not in the universe: {unknown}")
        return EXIT_OTHER_ERROR

    engine = app_engine()
    adapters = {}
    measured_coins = 0
    try:
        window_end = await _newest_daily_open(engine)
        completeness = await load_completeness(engine)
    except Exception as exc:  # noqa: BLE001 - DB error -> exit 2
        await engine.dispose()
        print(f"screen: failed to read stored data: {exc!r}")
        return EXIT_OTHER_ERROR

    rows_by_instrument: dict[str, list] = {}
    for series in completeness:
        rows_by_instrument.setdefault(series.instrument, []).append(series)

    try:
        for venue in ("binance", "bybit", "okx"):
            try:
                adapters[venue] = get_adapter(venue)
            except Exception as exc:  # noqa: BLE001 - reported, not fatal
                print(f"screen: {venue} client unavailable: {exc!r}")

        screener_rows: list[ScreenerRow] = []
        drift: list[str] = []
        notes: list[str] = []

        for coin in coins:
            instrument = f"{coin}/USDT"
            stored = rows_by_instrument.get(instrument, [])
            listed_venues = len({row.exchange for row in stored})
            history_days = max((row.history_days for row in stored), default=0)
            committed = loaded.reference.coins.get(coin)

            measured = await measure_coin(
                engine, coin, adapters, spread_samples=args.spread_samples
            )
            if measured:
                measured_coins += 1

            if committed is not None:
                reference = committed.exchange
                if reference not in measured:
                    notes.append(
                        f"{coin}: committed reference {reference} returned no measurement"
                    )
                if measured:
                    fresh_winner = choose_reference(measured)
                    if fresh_winner is not None and fresh_winner != reference:
                        drift.append(
                            f"{coin}: measured winner {fresh_winner}, committed "
                            f"{reference} (using the committed map)"
                        )
            else:
                reference = choose_reference(measured) or "none"
                notes.append(
                    f"{coin}: no committed reference "
                    f"(measured winner {reference}); excluded from the map, not invented"
                )

            chosen = measured.get(reference)
            if chosen is None:
                # No measurable venue: fall back to the best measured numbers only
                # for display. The rules see zeros/None and fail — never a pass.
                best = max(
                    measured.values(),
                    key=lambda m: m.quote_volume_30d,
                    default=None,
                )
                completeness_pct = best.completeness_pct if best else Decimal("0")
                volume = best.quote_volume_30d if best else Decimal("0")
                spread = best.spread_bps if best else None
                stale = None
            else:
                completeness_pct = chosen.completeness_pct
                volume = chosen.quote_volume_30d
                spread = chosen.spread_bps
                daily = next(
                    (
                        row
                        for row in stored
                        if row.exchange == reference and row.timeframe == "1d"
                    ),
                    None,
                )
                stale = _stale_days(window_end, daily.last_bar if daily else None)

            metrics = CoinMetrics(
                coin=coin,
                venues_listed=listed_venues,
                history_days=history_days,
                completeness_pct=completeness_pct,
                quote_volume_30d=volume,
                spread_bps=spread,
                stale_days=stale,
            )
            decision = admission(
                metrics, thresholds, role=universe.coins[coin].role
            )
            screener_rows.append(
                ScreenerRow(
                    coin=coin,
                    role=universe.coins[coin].role,
                    reference=reference,
                    listed_venues=listed_venues,
                    history_days=history_days,
                    completeness_pct=completeness_pct,
                    quote_volume_30d=volume,
                    spread_bps=spread,
                    stale_days=stale,
                    status=decision.status,
                    failing=decision.failing,
                    narrow=any(
                        rule.narrow_miss is True for rule in decision.failing
                    ),
                )
            )
    finally:
        await engine.dispose()
        for adapter in adapters.values():
            close = getattr(getattr(adapter, "client", None), "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001 - best-effort teardown
                    pass

    if screen_exit_code(measured_coins) != EXIT_OK:
        print(
            "screen: every venue failed to return data for every coin; no report "
            "written (a table of zeros would be a false result)"
        )
        return EXIT_OTHER_ERROR

    generated_at = datetime.now(UTC).date()
    text_report = render_screener_report(
        generated_at=generated_at,
        git_sha=_git_sha(),
        fingerprint=fingerprint,
        calibration_date=thresholds.calibrated_at,
        reference_hash=loaded.reference_hash,
        rows=screener_rows,
        drift=drift,
        notes=notes,
    )
    print(text_report)

    if args.no_write:
        print("\nscreen: --no-write given; no report file written")
    else:
        path = write_report(
            Path(args.reports_dir), f"screener-{generated_at.isoformat()}", text_report
        )
        print(f"\nscreen: wrote {path}")

    # A ranked table for humans, independent of the report body.
    if screener_rows:
        print()
        print(
            format_table(
                ["coin", "reference", "volume_30d", "spread_bps", "status"],
                [
                    [
                        row.coin,
                        row.reference,
                        f"{row.quote_volume_30d:,.0f}",
                        "n/a" if row.spread_bps is None else f"{row.spread_bps:.4f}",
                        row.status,
                    ]
                    for row in sorted(
                        screener_rows, key=lambda r: (-r.quote_volume_30d, r.coin)
                    )
                ],
                ["l", "l", "r", "r", "l"],
            )
        )

    return EXIT_OK


async def _expected_calm_aggregates(engine, loaded, timeframes) -> tuple[dict, list[str]]:
    """Calibration-implied bar flag counts per timeframe, counted directly.

    Universe mirrors ``_pairwise_samples`` defaults (the scope calibration
    used): every instrument DISTINCT in ``public.candles``, full stored
    history, no window. Counting is direct bar counting through
    ``summarize_comparisons`` — the same align/flag definitions as the
    observed side (a bar flagged once if any field verdict is not ``agree``;
    gap bars excluded from compared) — never per-field pair exceedance
    probabilities multiplied together (fields are correlated, so that would
    fabricate the expected rate). Tolerances are always the frozen committed
    ones: this benchmark is the frozen calibration by definition.

    The reference passed to ``summarize_comparisons`` is the coin's committed
    reference where one exists, else ``"binance"`` as a placeholder: the
    D-09 tiebreak is a full pairwise matrix that never special-cases the
    reference, so the placeholder cannot change a verdict (a single-venue
    instrument such as TON contributes only gap bars and zero compared).
    """
    from app.compare.report import load_comparison_rows, summarize_comparisons

    venues = ("binance", "bybit", "okx")
    thresholds = loaded.thresholds
    async with engine.connect() as conn:
        instruments = [
            row[0]
            for row in (
                await conn.execute(
                    text(
                        "SELECT DISTINCT instrument FROM public.candles "
                        "ORDER BY instrument"
                    )
                )
            ).all()
        ]
    aggregates: dict[str, tuple[int, int]] = {tf: (0, 0) for tf in timeframes}
    for instrument in instruments:
        coin = instrument.split("/")[0]
        entry = loaded.reference.coins.get(coin)
        reference = entry.exchange if entry is not None else "binance"
        for timeframe in timeframes:
            rows = await load_comparison_rows(engine, instrument, timeframe, None, None)
            if not rows:
                continue
            summaries, _ = summarize_comparisons(
                rows, reference, venues, thresholds.tolerances[timeframe]
            )
            flagged, compared = aggregates[timeframe]
            for summary in summaries:
                flagged += summary.disagreements
                compared += summary.compared_bars
            aggregates[timeframe] = (flagged, compared)
    return aggregates, instruments


async def _check_calm(args: argparse.Namespace, *, observed_tolerances=None) -> int:
    """Read-only D-10(b) calm-window check (amended gate), never writes.

    Home choice: the ``--check-calm`` flag lives on the existing ``compare``
    subcommand because all compare wiring (committed-config loading, app-role
    engine, exit-code contract, skipped-with-reason handling) already lives
    in this module next to ``_compare``; the pure gate maths (aggregation,
    threshold decision, formatting, magnitudes) lives in
    ``app.compare.report`` beside ``summarize_comparisons`` so DB-free unit
    tests and the in-memory failure proof drive the identical functions with
    no comparator maths duplicated here.

    Defaults (overridable): the verifier window 2025-05-01..2025-07-30, the
    launch-8 universe from committed config (role=``launch``, never a
    hard-coded list), timeframes 1h,4h,1d. Check mode writes nothing — no
    report file with or without ``--no-write``, nothing under ``config/``.

    ``observed_tolerances`` exists solely so the failure proof can drive this
    identical code path with observed-side tolerances scaled in memory; the
    expected benchmark always uses the frozen committed tolerances.
    """
    from app.compare.report import (
        evaluate_calm_gate,
        flagged_bar_details,
        format_calm_check,
        load_comparison_rows,
        summarize_comparisons,
        timeframe_aggregates,
    )
    from app.configs import ConfigError, config_fingerprint, load_required_configs
    from app.domain import timeframe_to_timedelta

    try:
        loaded = load_required_configs()
    except ConfigError as exc:
        print(f"compare --check-calm: {exc}")
        return EXIT_OTHER_ERROR

    thresholds = loaded.thresholds
    fingerprint = config_fingerprint(loaded)

    try:
        since = _parse_iso_utc(args.since) if args.since else CALM_WINDOW_START
        until = _parse_iso_utc(args.until) if args.until else CALM_WINDOW_END
        timeframes = (
            tuple(_split_csv(args.timeframes)) if args.timeframes else ("1h", "4h", "1d")
        )
        for timeframe in timeframes:
            timeframe_to_timedelta(timeframe)
        if since >= until:
            raise ValueError(
                f"--since ({since.isoformat()}) must be before --until ({until.isoformat()})"
            )
        observed_by_tf = (
            observed_tolerances if observed_tolerances is not None else thresholds.tolerances
        )
        for timeframe in timeframes:
            if timeframe not in observed_by_tf:
                raise ValueError(f"no tolerances for timeframe {timeframe!r}")
    except ValueError as exc:
        print(f"compare --check-calm: {exc}")
        return EXIT_OTHER_ERROR

    if args.coins:
        coins = _split_csv(args.coins)
        scope_label = "explicit --coins"
    else:
        coins = sorted(
            coin
            for coin, entry in loaded.universe.coins.items()
            if entry.role == "launch"
        )
        scope_label = "launch-8 from config coin_universe.toml (role=launch)"

    venues = ("binance", "bybit", "okx")
    summaries = []
    findings = []
    skipped: list[str] = []
    daily_rows: dict[str, tuple[list, str]] = {}

    engine = app_engine()
    try:
        expected_aggregates, instruments = await _expected_calm_aggregates(
            engine, loaded, timeframes
        )
        for coin in coins:
            entry = loaded.reference.coins.get(coin)
            if entry is None:
                skipped.append(f"{coin}: no committed reference (skipped, not guessed)")
                continue
            instrument = f"{coin}/USDT"
            for timeframe in timeframes:
                rows = await load_comparison_rows(engine, instrument, timeframe, since, until)
                if not rows:
                    skipped.append(f"{coin} {timeframe}: no stored bars in the window")
                    continue
                item_summaries, item_findings = summarize_comparisons(
                    rows, entry.exchange, venues, observed_by_tf[timeframe]
                )
                summaries.extend(item_summaries)
                findings.extend(item_findings)
                if timeframe == "1d":
                    daily_rows[instrument] = (rows, entry.exchange)
    except Exception as exc:  # noqa: BLE001 - DB error -> exit 2, no traceback
        print(f"compare --check-calm: failed to read stored data: {exc!r}")
        return EXIT_OTHER_ERROR
    finally:
        await engine.dispose()

    gate_rows = evaluate_calm_gate(
        expected_aggregates, timeframe_aggregates(summaries), timeframes=timeframes
    )
    flagged_1d = []
    for instrument in sorted(daily_rows):
        rows, reference = daily_rows[instrument]
        daily_findings = [
            finding
            for finding in findings
            if finding.instrument == instrument and finding.timeframe == "1d"
        ]
        flagged_1d.extend(flagged_bar_details(rows, daily_findings, reference, venues))

    expected_universe = (
        f"all instruments in public.candles ({len(instruments)}:"
        f" {','.join(instruments)}), full stored history, frozen tolerances;"
        " bar flagged once if any field verdict != agree via"
        " summarize_comparisons; gap bars excluded from compared"
        " (mirrors _pairwise_samples default scope)"
    )
    print(
        format_calm_check(
            window_start=since,
            window_end=until,
            coins=coins,
            scope_label=scope_label,
            timeframes=timeframes,
            expected_universe=expected_universe,
            gate_rows=gate_rows,
            summaries=summaries,
            flagged_1d=flagged_1d,
            skipped=skipped,
            fingerprint=fingerprint,
        )
    )
    return _calm_exit_code(gate_rows)


async def _compare(args: argparse.Namespace) -> int:
    """Compare every selected coin/timeframe against its committed reference.

    Reads stored rows and the committed config, prints the stamped report and
    (unless ``--no-write``) writes one dated file through the shared
    never-overwrite writer. The calibration benchmark is re-read from the same
    rows and window, never hard-coded.
    """
    if getattr(args, "check_calm", False):
        return await _check_calm(args)

    from app.compare.report import (
        calibration_exceedance,
        load_comparison_rows,
        october_binance_check,
        render_disagreement_report,
        summarize_comparisons,
    )
    from app.configs import ConfigError, config_fingerprint, load_required_configs
    from app.domain import timeframe_to_timedelta
    from app.screener.report import write_report

    try:
        loaded = load_required_configs()
    except ConfigError as exc:
        print(f"compare: {exc}")
        return EXIT_OTHER_ERROR

    thresholds = loaded.thresholds
    fingerprint = config_fingerprint(loaded)

    try:
        since = _parse_iso_utc(args.since) if args.since else None
        until = _parse_iso_utc(args.until) if args.until else None
        timeframes = (
            tuple(_split_csv(args.timeframes)) if args.timeframes else ("1h", "4h", "1d")
        )
        for timeframe in timeframes:
            timeframe_to_timedelta(timeframe)
        if since is not None and until is not None and since >= until:
            raise ValueError(
                f"--since ({since.isoformat()}) must be before --until ({until.isoformat()})"
            )
    except ValueError as exc:
        print(f"compare: {exc}")
        return EXIT_OTHER_ERROR

    coins = _split_csv(args.coins) if args.coins else sorted(loaded.reference.coins)
    venues = ("binance", "bybit", "okx")
    october_start = datetime(2026, 10, 1, tzinfo=UTC)
    october_end = datetime(2026, 11, 1, tzinfo=UTC)

    summaries = []
    findings = []
    october_rows = []
    instruments: list[str] = []
    skipped: list[str] = []

    engine = app_engine()
    try:
        for coin in coins:
            entry = loaded.reference.coins.get(coin)
            if entry is None:
                skipped.append(f"{coin}: no committed reference (skipped, not guessed)")
                continue
            instrument = f"{coin}/USDT"
            instruments.append(instrument)
            for timeframe in timeframes:
                rows = await load_comparison_rows(
                    engine, instrument, timeframe, since, until
                )
                if not rows:
                    skipped.append(f"{coin} {timeframe}: no stored bars in the window")
                    continue
                item_summaries, item_findings = summarize_comparisons(
                    rows,
                    entry.exchange,
                    venues,
                    thresholds.tolerances[timeframe],
                )
                summaries.extend(item_summaries)
                findings.extend(item_findings)
                october_rows.extend(
                    row
                    for row in rows
                    if october_start <= row.open_time < october_end
                )
        pairwise = await _pairwise_samples(
            engine,
            instruments=instruments,
            timeframes=timeframes,
            since=since,
            until=until,
        )
    except Exception as exc:  # noqa: BLE001 - DB error -> exit 2
        print(f"compare: failed to read stored data: {exc!r}")
        return EXIT_OTHER_ERROR
    finally:
        await engine.dispose()

    calibration = calibration_exceedance(pairwise, thresholds)
    october = october_binance_check(
        october_rows,
        findings,
        venues,
        thresholds.tolerances,
        october_start,
        october_end,
    )

    generated_at = datetime.now(UTC).date()
    text_report = render_disagreement_report(
        generated_at=generated_at,
        git_sha=_git_sha(),
        fingerprint=fingerprint,
        calibration_date=thresholds.calibrated_at,
        reference_hash=loaded.reference_hash,
        thresholds_hash=loaded.thresholds_hash,
        summaries=summaries,
        findings=findings,
        calibration=calibration,
        october=october,
        max_details=args.max_details,
        top=args.top,
    )
    print(text_report)

    for note in skipped:
        print(f"\ncompare: skipped — {note}")

    if args.no_write:
        print("\ncompare: --no-write given; no report file written")
    else:
        path = write_report(
            Path(args.reports_dir),
            f"disagreement-{generated_at.isoformat()}",
            text_report,
        )
        print(f"\ncompare: wrote {path}")
    return EXIT_OK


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

    calibrate_parser = sub.add_parser(
        "calibrate",
        help="measure the backfilled data and emit a dated threshold proposal "
        "(reads candles + live order books; writes reports/ only)",
    )
    calibrate_parser.add_argument(
        "--spread-samples",
        type=int,
        default=5,
        help="order-book readings per (coin, venue) (default: 5, one burst)",
    )
    calibrate_parser.add_argument(
        "--write",
        dest="no_write",
        action="store_false",
        help="write reports/thresholds-proposal-YYYY-MM-DD.md (default)",
    )
    calibrate_parser.add_argument(
        "--no-write",
        dest="no_write",
        action="store_true",
        help="print the distributions and proposal only; write nothing",
    )
    calibrate_parser.set_defaults(no_write=False)

    select_parser = sub.add_parser(
        "select-references",
        help="measure every coin and propose one reference venue per coin "
        "(reads candles + live reads; writes nothing)",
    )
    select_parser.add_argument(
        "--coins", help="comma list of universe coins (default: every universe coin)"
    )
    select_parser.add_argument(
        "--frozen-date", help="ISO-8601 date recorded as frozen_date (default: today UTC)"
    )
    select_parser.add_argument(
        "--spread-samples",
        type=int,
        default=5,
        help="order-book readings per venue (default: 5, one burst)",
    )

    screen_parser = sub.add_parser(
        "screen",
        help="rank every universe coin against the frozen rules and write a "
        "dated report (never edits config/)",
    )
    screen_parser.add_argument(
        "--no-write", action="store_true", help="print only; write no report file"
    )
    screen_parser.add_argument(
        "--reports-dir", default="reports", help="directory for the dated report"
    )
    screen_parser.add_argument(
        "--spread-samples",
        type=int,
        default=5,
        help="order-book readings per venue (default: 5, one burst)",
    )
    screen_parser.add_argument(
        "--coins", help="comma list of universe coins (default: every universe coin)"
    )

    compare_parser = sub.add_parser(
        "compare",
        help="compare each venue against the committed reference and write a "
        "dated disagreement report (never edits config/)",
    )
    compare_parser.add_argument(
        "--coins", help="comma list of coins with a committed reference (default: all)"
    )
    compare_parser.add_argument(
        "--timeframes", help="comma list of 1h,4h,1d (default: 1h,4h,1d)"
    )
    compare_parser.add_argument(
        "--since", help="ISO-8601 UTC inclusive start (default: stored history)"
    )
    compare_parser.add_argument(
        "--until", help="ISO-8601 UTC exclusive end (default: stored history)"
    )
    compare_parser.add_argument(
        "--no-write", action="store_true", help="print only; write no report file"
    )
    compare_parser.add_argument(
        "--reports-dir", default="reports", help="directory for the dated report"
    )
    compare_parser.add_argument(
        "--max-details",
        type=int,
        default=100,
        help="maximum named-suspect detail lines (default: 100)",
    )
    compare_parser.add_argument(
        "--top",
        type=int,
        default=10,
        help="top flagged bars and days to list (default: 10)",
    )
    compare_parser.add_argument(
        "--check-calm",
        action="store_true",
        help="read-only D-10(b) calm-window check instead of a report: defaults are "
        "window 2025-05-01..2025-07-30, launch-8 coins from config, 1h/4h/1d; "
        "writes no file (with or without --no-write); exits 2 if an armed "
        "timeframe exceeds expected x2 (see --check-calm docstring in _check_calm)",
    )

    # ingest subcommand (read-only health/audit views)
    ingest_parser = sub.add_parser(
        "ingest", help="ingestion health and audit (app role, read-only)"
    )
    ingest_sub = ingest_parser.add_subparsers(dest="ingest_command", required=True)
    ingest_sub.add_parser(
        "health",
        help="print newest closed candle + age + overdue + heartbeat per stream (app role, SELECT)",
    )
    audit_parser = ingest_sub.add_parser(
        "audit", help="print read-only hole report over lookback window (app role, SELECT)"
    )
    audit_parser.add_argument(
        "--lookback-days",
        type=int,
        default=730,
        help="lookback window in days (default: 730 for 2-year audit)",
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
    if args.command == "calibrate":
        return asyncio.run(_calibrate(args))
    if args.command == "select-references":
        return asyncio.run(_select_references(args))
    if args.command == "screen":
        return asyncio.run(_screen(args))
    if args.command == "compare":
        return asyncio.run(_compare(args))
    if args.command == "seed":
        return asyncio.run(_seed())
    if args.command == "ingest":
        if args.ingest_command == "health":
            return asyncio.run(_ingest_health())
        if args.ingest_command == "audit":
            return asyncio.run(_ingest_audit(args.lookback_days))

    parser.error(f"unknown command: {args.command}")
    return 2  # unreachable; argparse.error exits


if __name__ == "__main__":
    raise SystemExit(main())
