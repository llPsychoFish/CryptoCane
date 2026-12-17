"""Exchange ingest package — all exchange I/O lives here.

This package talks to Binance, Bybit and OKX (via ccxt) and turns their raw
kline pages into canonical candles. It never writes a candle directly: every
row is stored per-row through ``public.upsert_closed`` on the ingest role, so
the Phase 1 single-write-path guarantee (EXECUTE only, no table DML) holds.

Layout:

* ``paginate`` — pure, I/O-free cursor planner (unit-testable without network)
* ``adapters`` — per-venue ccxt client + symbol/page-size knowledge
* ``backfill`` — the page loop that writes through ``upsert_closed``
* ``poller`` — pure close detection + due-boundary math, one polled write path
"""
from __future__ import annotations

__all__ = ["adapters", "backfill", "paginate", "poller"]
