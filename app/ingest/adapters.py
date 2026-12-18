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

import random
import time
from dataclasses import dataclass
from decimal import Decimal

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

# ccxt raises these three when a shared per-IP budget is exhausted. Any other
# ``ccxt.BaseError`` is a real problem and must surface without a retry.
_RATE_LIMIT_ERRORS = (
    ccxt.RateLimitExceeded,
    ccxt.DDoSProtection,
    ccxt.ExchangeNotAvailable,
)

# Transient transport failures worth retrying: a dropped connection, DNS blip
# or read timeout can succeed on the next attempt. Everything else (bad symbol,
# bad parameters, auth, a banned IP) must fail immediately — retrying it cannot
# succeed and only deepens a block.
_RETRYABLE_ERRORS = tuple(
    exc
    for exc in (
        getattr(ccxt, "NetworkError", None),
        getattr(ccxt, "RequestTimeout", None),
    )
    if exc is not None
)


def normalize_rows(rows: list[list]) -> list[list]:
    """Return ``rows`` sorted ascending by timestamp (oldest first).

    Row direction differs per venue and is a classic source of silent data loss:

    * **Binance** returns oldest-first, so the still-forming bar is the *last*
      element.
    * **Bybit** returns newest-first, so the forming bar is the *first* element.
    * **OKX** returns newest-first, same as Bybit.

    Every adapter normalises to ascending before the caller sees a row, so
    ``rows[-1]`` is always the newest bar and the pagination cursor never moves
    backwards.
    """
    return sorted(rows, key=lambda row: row[0])


def call_with_retry(fn, *, retries: int = 4, base_delay: float = 1.0, sleep=None):
    """Call ``fn()`` with bounded exponential backoff + jitter.

    Retries transient transport errors (``NetworkError``/``RequestTimeout``)
    and the three ccxt rate-limit exceptions (RESEARCH Pitfall 12). A rate-limit
    response backs off four times longer than a transport error, so the run can
    slow down but never speed up. Any other ``ccxt.BaseError`` (bad symbol,
    malformed request, auth) propagates immediately — retrying it cannot
    succeed and risks a longer block.

    ``retries=4`` means at most five attempts per request. ``sleep`` is
    injectable so tests do not wait for real backoff.
    """
    if sleep is None:
        sleep = time.sleep
    for attempt in range(retries + 1):
        try:
            return fn()
        except _RATE_LIMIT_ERRORS:
            if attempt >= retries:
                raise
            delay = (base_delay * 4) * (2**attempt) + random.uniform(0, base_delay)
            sleep(delay)
        except _RETRYABLE_ERRORS:
            if attempt >= retries:
                raise
            delay = base_delay * (2**attempt) + random.uniform(0, base_delay)
            sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover


def is_listed(adapter: VenueAdapter, instrument: str) -> bool:
    """Whether ``instrument`` is listed on the adapter's venue.

    A venue the coin is not listed on must be reported as "not listed" — never
    as missing data and never as an error that aborts the whole sweep. Test
    doubles without market metadata are treated as listed.
    """
    checker = getattr(adapter, "is_listed", None)
    if callable(checker):
        return bool(checker(instrument))
    client = getattr(adapter, "client", None)
    if client is not None:
        markets = getattr(client, "markets", None) or {}
        if markets:
            native = adapter.native_symbol(instrument)
            return instrument in markets or native in markets
    return True


def sum_quote_volume(venue: str, rows: list[list], days: int = 30) -> Decimal:
    """Sum the venue's own quote-volume column over the last ``days`` closed bars.

    ``close × volume`` is **never** used: the raw payload carries the exchange's
    published quote volume at ``QUOTE_VOLUME_INDEX[venue]`` (7 for Binance/OKX,
    6 for Bybit). The still-forming bar is dropped before summing.
    """
    index = QUOTE_VOLUME_INDEX[venue]
    if venue == "binance":
        completed = rows[:-1]  # oldest-first: forming bar is last
        recent = completed[-days:]
    elif venue in ("bybit", "okx"):
        completed = rows[1:]  # newest-first: forming bar is first
        recent = completed[:days]
    else:  # pragma: no cover - guarded by PAGE_SIZE elsewhere
        raise ValueError(f"unknown venue {venue!r}")
    return sum((Decimal(str(row[index])) for row in recent), Decimal("0"))


def fetch_quote_volume(adapter: VenueAdapter, instrument: str, days: int = 30) -> Decimal:
    """Fetch the venue's raw daily klines and sum quote volume over ``days`` bars.

    Uses the raw endpoint because ``fetch_ohlcv``'s unified row discards the
    quote-volume column entirely (RESEARCH §Screener Design).
    """
    native = adapter.native_symbol(instrument)
    limit = days + 2
    if adapter.venue == "binance":
        rows = adapter.client.publicGetKlines(
            {"symbol": native, "interval": "1d", "limit": limit}
        )
    elif adapter.venue == "bybit":
        raw = adapter.client.publicGetV5MarketKline(
            {"category": "spot", "symbol": native, "interval": "D", "limit": limit}
        )
        rows = raw["result"]["list"]
    elif adapter.venue == "okx":
        raw = adapter.client.publicGetMarketCandles(
            {"instId": native, "bar": "1Dutc", "limit": limit}
        )
        rows = raw["data"]
    else:  # pragma: no cover
        raise ValueError(f"unknown venue {adapter.venue!r}")
    return sum_quote_volume(adapter.venue, rows, days)



def make_client(venue: str) -> ccxt.Exchange:
    """Build a rate-limited ccxt client for ``venue`` and load its markets once.

    ``load_markets`` is a startup network call. Transient transport failures
    (read timeout, dropped connection, rate limit) are retried through the
    shared bounded-backoff helper so one boot-time blip does not crash the
    ingest worker.
    """
    if venue not in PAGE_SIZE:
        raise ValueError(
            f"unknown venue {venue!r}; expected one of {sorted(PAGE_SIZE)}"
        )

    def build() -> ccxt.Exchange:
        client = getattr(ccxt, venue)({"enableRateLimit": True})
        if venue == "okx":
            # D-07: set the fetchOHLCV timezone explicitly instead of trusting the
            # default, and pin ccxt — the "1d" -> "1Dutc" rewrite is adapter
            # behaviour, not something this code controls.
            client.options["fetchOHLCV"] = {"timezone": "UTC"}
        client.load_markets()  # once per process, never per pair
        return client

    return call_with_retry(build)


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
        return normalize_rows(rows)

    def is_listed(self, instrument: str) -> bool:
        """Whether ``instrument`` appears in the venue's loaded market list."""
        markets = self.client.markets or {}
        if not markets:
            # Markets were not loaded; do not claim a coin is missing.
            return True
        return instrument in markets or self.native_symbol(instrument) in markets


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
