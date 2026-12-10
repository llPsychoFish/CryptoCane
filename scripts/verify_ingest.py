#!/usr/bin/env python3
"""Repeatable proof that stored candles are faithful and comparably measured.

Three checks, all read-only, meant to be re-run whenever the dataset changes
(new coins, new venue, VPS move):

1. Source fidelity — the stored Binance bar is compared to Binance's own
   monthly archive (``data.binance.vision``), with ``ccxt`` out of the loop.
   The archive is the feed the exchange's chart is drawn from.
2. Quote-volume units — every venue's quote column is checked against
   ``base_volume x close`` so a coins-vs-USDT mix can never skew the volume
   rule that picks a reference exchange.
3. OKX daily boundary — no daily bar is off midnight UTC, and the daily bar
   equals its own 24 hourly bars (checked on the EU DST transition dates).

Usage (needs the project venv for asyncpg + app settings):

    .venv/bin/python scripts/verify_ingest.py
    .venv/bin/python scripts/verify_ingest.py --at 2026-06-15T12:00Z --month 2026-06
    .venv/bin/python scripts/verify_ingest.py --okx-days 2026-03-29,2026-10-25

Exit code 0 only when every check passes; 1 otherwise.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import urllib.request
import zipfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import asyncio  # noqa: E402

import asyncpg  # noqa: E402

from app.config import get_settings  # noqa: E402

UA = "CryptoCane-verify-ingest/1.0"
BINANCE_HOSTS = ("https://api.binance.com", "https://data-api.binance.vision")
QUOTE_INDEX = {"binance": 7, "bybit": 6, "okx": 7}
CHECK = {True: "PASS", False: "FAIL"}
RESULTS: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, detail: str) -> None:
    RESULTS.append((name, ok, detail))
    print(f"[{CHECK[ok]}] {name}: {detail}")


def http_json(url: str) -> object:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.loads(response.read())


def http_bytes(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as response:
        return response.read()


def binance_json(path: str) -> object:
    last_error: Exception | None = None
    for host in BINANCE_HOSTS:
        try:
            return http_json(host + path)
        except Exception as exc:  # noqa: BLE001 - try the fallback host
            last_error = exc
    raise RuntimeError(f"all Binance hosts failed for {path}: {last_error!r}")


def raw_daily(venue: str, symbol: str, limit: int = 32) -> list[list]:
    """Fetch raw 1d klines straight from the venue (never through ccxt)."""
    if venue == "binance":
        native = symbol.replace("/", "")
        rows = binance_json(f"/api/v3/klines?symbol={native}&interval=1d&limit={limit}")
    elif venue == "bybit":
        native = symbol.replace("/", "")
        payload = http_json(
            f"https://api.bybit.com/v5/market/kline?category=spot&symbol={native}"
            f"&interval=D&limit={limit}"
        )
        rows = payload["result"]["list"]
    elif venue == "okx":
        native = symbol.replace("/", "-")
        payload = http_json(
            f"https://www.okx.com/api/v5/market/candles?instId={native}&bar=1Dutc&limit={limit}"
        )
        rows = payload["data"]
    else:  # pragma: no cover
        raise ValueError(f"unknown venue {venue!r}")
    return rows


def to_decimal(value) -> Decimal:
    return Decimal(str(value))


async def check_source_fidelity(conn, symbol: str, at: datetime, month: str) -> None:
    base, _, quote = symbol.partition("/")
    native = f"{base}{quote}"
    url = (
        f"https://data.binance.vision/data/spot/monthly/klines/{native}/1h/{native}-1h-{month}.zip"
    )
    try:
        blob = http_bytes(url)
    except Exception as exc:  # noqa: BLE001 - archive may not be published yet
        record("source-fidelity", False, f"archive download failed: {exc!r}")
        return
    name = url.rsplit("/", 1)[-1].removesuffix(".zip") + ".csv"
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        text = archive.read(name).decode("utf-8")
    target_ms = int(at.timestamp() * 1000)
    match = None
    for line in text.splitlines():
        if not line or line.startswith("open_time"):
            continue
        stamp = int(line.split(",", 1)[0])
        # Binance's archive now writes microseconds; older dumps used millis.
        stamp_ms = stamp // 1000 if len(str(stamp)) >= 16 else stamp
        if stamp_ms == target_ms:
            match = line.split(",")
            break
    if match is None:
        record("source-fidelity", False, f"{native} 1h {at.isoformat()} not in {month} archive")
        return

    stored = await _stored_bar(conn, "binance", symbol, "1h", at)
    if stored is None:
        record("source-fidelity", False, f"no stored binance {symbol} 1h bar at {at.isoformat()}")
        return

    fields = ("open", "high", "low", "close", "volume")
    archive_values = [to_decimal(match[i]) for i in range(1, 6)]
    mismatched = [
        field
        for field, archived, kept in zip(fields, archive_values, stored, strict=True)
        if archived != kept
    ]
    detail = f"{native} 1h {at.isoformat()} vs data.binance.vision {month}: " + (
        "all five fields identical" if not mismatched else f"mismatch on {mismatched}"
    )
    record("source-fidelity", not mismatched, detail)


async def _stored_bar(conn, exchange: str, symbol: str, timeframe: str, at: datetime):
    row = await conn.fetchrow(
        """
        SELECT open, high, low, close, volume
        FROM public.candles
        WHERE exchange = $1 AND instrument = $2 AND timeframe = $3 AND open_time = $4
        """,
        exchange,
        symbol,
        timeframe,
        at,
    )
    return (
        None
        if row is None
        else tuple(to_decimal(row[c]) for c in ("open", "high", "low", "close", "volume"))
    )


def check_quote_volume_units(symbol: str) -> None:
    for venue, index in QUOTE_INDEX.items():
        try:
            rows = raw_daily(venue, symbol, limit=32)
        except Exception as exc:  # noqa: BLE001 - report per venue
            record(f"quote-units-{venue}", False, f"fetch failed: {exc!r}")
            continue
        if len(rows) < 3:
            record(f"quote-units-{venue}", False, f"only {len(rows)} daily rows returned")
            continue
        # binance is oldest-first; bybit/okx are newest-first.
        sample = rows[-2] if venue == "binance" else rows[1]
        base_vol, close, quote_vol = (
            to_decimal(sample[5]),
            to_decimal(sample[4]),
            to_decimal(sample[index]),
        )
        implied = base_vol * close
        ratio = quote_vol / implied if implied else Decimal(0)
        ok = Decimal("0.5") <= ratio <= Decimal("1.5")
        total = sum((to_decimal(row[index]) for row in rows[:30]), Decimal(0))
        record(
            f"quote-units-{venue}",
            ok,
            f"idx {index} / (base x close) = {ratio:.4f} "
            f"(quote-denominated if ~1); 30d sum {total:,.0f} USDT",
        )


async def check_okx_daily(conn, symbol: str, days: list[datetime]) -> None:
    step = timedelta(days=1)
    misaligned = await conn.fetchval(
        """
        SELECT count(*) FROM public.candles
        WHERE timeframe = '1d'
          AND mod(extract(epoch FROM open_time)::bigint, 86400) <> 0
        """
    )
    record(
        "okx-daily-alignment",
        misaligned == 0,
        f"{misaligned} daily bars stored off midnight UTC (all venues)",
    )

    for day in days:
        daily = await conn.fetchrow(
            """
            SELECT open, high, low, close, volume FROM public.candles
            WHERE exchange = 'okx' AND instrument = $1 AND timeframe = '1d'
              AND open_time = $2
            """,
            symbol,
            day,
        )
        hourly = await conn.fetch(
            """
            SELECT open, high, low, close, volume FROM public.candles
            WHERE exchange = 'okx' AND instrument = $1 AND timeframe = '1h'
              AND open_time >= $2 AND open_time < $3
            ORDER BY open_time
            """,
            symbol,
            day,
            day + step,
        )
        if daily is None or len(hourly) != 24:
            record(
                f"okx-daily-rebuild-{day.date()}",
                False,
                f"need 1 daily + 24 hourly bars, have daily={daily is not None} "
                f"hourly={len(hourly)}",
            )
            continue
        rebuilt = {
            "open": to_decimal(hourly[0]["open"]),
            "high": max(to_decimal(row["high"]) for row in hourly),
            "low": min(to_decimal(row["low"]) for row in hourly),
            "close": to_decimal(hourly[-1]["close"]),
            "volume": sum((to_decimal(row["volume"]) for row in hourly), Decimal(0)),
        }
        mismatched = [key for key, value in rebuilt.items() if to_decimal(daily[key]) != value]
        record(
            f"okx-daily-rebuild-{day.date()}",
            not mismatched,
            "daily == aggregate of its 24 hourly bars"
            if not mismatched
            else f"mismatch on {mismatched}",
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="BTC/USDT")
    parser.add_argument(
        "--at",
        default="2026-06-15T12:00Z",
        help="bar to compare against the Binance archive (default: 2026-06-15T12:00Z)",
    )
    parser.add_argument(
        "--month",
        default=None,
        help="archive month YYYY-MM (default: the month of --at)",
    )
    parser.add_argument(
        "--okx-days",
        default="2026-03-29,2026-10-25",
        help="comma list of UTC days to rebuild from 24 hourly bars (DST dates)",
    )
    args = parser.parse_args()

    at = datetime.fromisoformat(args.at.replace("Z", "+00:00")).astimezone(UTC)
    month = args.month or at.strftime("%Y-%m")
    days = [
        datetime.fromisoformat(day).replace(tzinfo=UTC)
        for day in args.okx_days.split(",")
        if day.strip()
    ]

    dsn = get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://", 1)

    async def run_db_checks(conn) -> None:
        await check_okx_daily(conn, args.symbol, days)

    async def run() -> None:
        conn = await asyncpg.connect(dsn)
        try:
            await check_source_fidelity(conn, args.symbol, at, month)
            await run_db_checks(conn)
        finally:
            await conn.close()

    check_quote_volume_units(args.symbol)
    asyncio.run(run())

    failed = [name for name, ok, _ in RESULTS if not ok]
    print(
        f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed"
        + (f" | failed: {', '.join(failed)}" if failed else "")
    )
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
