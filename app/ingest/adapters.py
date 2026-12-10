"""Per-venue ccxt adapters — the only place exchange REST is spoken.

ccxt returns OHLCV rows as ``[open_time_ms, open, high, low, close, volume]``
with float prices. This module never writes to the database; it fetches raw
rows in ascending ``open_time`` order so ``app.ingest.backfill`` can convert
them once at the boundary (``to_utc`` / ``to_decimal``) and write each row
through ``public.upsert_closed``.

Page sizes are the venues' own hard caps (RESEARCH §Directive 3). Requesting
more is silently clamped, which would make ``is_done`` lie and hammer the
endpoint until it rate-limits (Pitfall 4).
"""
from __future__ import annotations

from dataclasses import dataclass

import ccxt

# Per-venue page sizes. Binance is held at 500 even though the hard cap is
# 1000: ccxt's own adapter comment warns that ranges wider than 500 bars
# "won't work right". Bybit caps at 1000, OKX at 300 on both candle endpoints.
PAGE_SIZE: dict[str, int] = {"binance": 500, "bybit": 1000, "okx": 300}

# Index of the quote-volume field in the *raw* (non-unified) kline payload.
# ccxt's unified fetch_ohlcv discards it, so the screener reads it from raw
# responses later; keeping the index per venue puts that knowledge in one
# place. Binance: [openTime, o, h, l, c, vol, closeTime, quoteVol, ...] -> 7.
# Bybit: [start, o, h, l, c, vol, turnover] -> 6. OKX: [ts, o, h, l, c, vol,
# volCcy, volCcyQuote, confirm] -> 7.
QUOTE_VOLUME_INDEX: dict[str, int] = {"binance": 7, "bybit": 6, "okx": 7}


def make_client(venue: str) -> ccxt.Exchange:
    """Build a rate-limited ccxt client for ``venue`` and load its markets once."""
    if venue not in PAGE_SIZE:
        raise ValueError(
            f"unknown venue {venue!r}; expected one of {sorted(PAGE_SIZE)}"
        )
    client = getattr(ccxt, venue)({"enableRateLimit": True})
    if venue == "okx":
        # D-07: set the fetchOHLCV timezone explicitly instead of trusting the
        # default, and pin ccxt — the "1d" -> "1Dutc" rewrite is adapter
        # behaviour, not something this code controls.
        client.options["fetchOHLCV"] = {"timezone": "UTC"}
    client.load_markets()  # once per process, never per pair
    return client


@dataclass(frozen=True)
class VenueAdapter:
    """A venue plus its page size, quote-volume index and live client."""

    venue: str
    page_size: int
    quote_volume_index: int
    client: ccxt.Exchange

    def native_symbol(self, instrument: str) -> str:
        """Map the canonical ``BTC/USDT`` symbol to the venue's native form."""
        base, sep, quote = instrument.partition("/")
        if not sep or not base or not quote:
            raise ValueError(f"instrument must look like 'BTC/USDT', got {instrument!r}")
        return f"{base}-{quote}" if self.venue == "okx" else f"{base}{quote}"

    def fetch_page(
        self, native_symbol: str, timeframe: str, since_ms: int, limit: int
    ) -> list[list]:
        """Fetch one page of raw OHLCV rows, normalised to ascending time."""
        rows = self.client.fetch_ohlcv(native_symbol, timeframe, since_ms, limit)
        # Bybit/OKX return newest-first; sort so ``rows[-1]`` is really the
        # newest bar and the cursor never moves backwards.
        return sorted(rows, key=lambda row: row[0])


def get_adapter(venue: str, client: ccxt.Exchange | None = None) -> VenueAdapter:
    """Build the adapter for ``venue``, creating a client unless one is supplied."""
    if venue not in PAGE_SIZE:
        raise ValueError(
            f"unknown venue {venue!r}; expected one of {sorted(PAGE_SIZE)}"
        )
    return VenueAdapter(
        venue=venue,
        page_size=PAGE_SIZE[venue],
        quote_volume_index=QUOTE_VOLUME_INDEX[venue],
        client=client if client is not None else make_client(venue),
    )
