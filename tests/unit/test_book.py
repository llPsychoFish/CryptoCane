"""Order-book spread snapshot tests (D-12, T-02-16).

Pure and DB-free: a fake client object supplies hand-built books, so no network
is touched. Pins the bps formula, the empty/crossed-book guard (``None`` never
``0``), the median-of-N aggregation, and that a failed reading is skipped rather
than faked.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from decimal import Decimal

import pytest

from app.ingest.book import SpreadSnapshot, fetch_spread_snapshot, spread_bps_from_book


@dataclass
class _FakeClient:
    """Returns queued books in order; raises a queued exception when present."""

    books: list

    def __post_init__(self) -> None:
        self.calls = 0

    def fetch_order_book(self, symbol: str, limit: int = 5):
        item = self.books[self.calls]
        self.calls += 1
        if isinstance(item, Exception):
            raise item
        return item


@dataclass
class _FakeAdapter:
    venue: str
    client: _FakeClient

    def native_symbol(self, instrument: str) -> str:
        base, _, quote = instrument.partition("/")
        return f"{base}-{quote}" if self.venue == "okx" else f"{base}{quote}"


def _book(bid: str, ask: str) -> dict:
    return {
        "bids": [[bid, "1.0"]],
        "asks": [[ask, "1.0"]],
    }


def _adapter(books: list, venue: str = "binance") -> _FakeAdapter:
    return _FakeAdapter(venue=venue, client=_FakeClient(books))


# --- spread_bps_from_book ---------------------------------------------------


def test_spread_bps_formula():
    # bid 100, ask 100.02 -> mid 100.01 -> (0.02/100.01)*10000.
    expected = (Decimal("0.02") / Decimal("100.01")) * Decimal("10000")
    assert spread_bps_from_book(Decimal("100"), Decimal("100.02")) == expected


def test_zero_width_book_is_zero_not_none():
    # bid == ask is a valid (if unrealistic) quote; bps is 0, not None.
    assert spread_bps_from_book(Decimal("100"), Decimal("100")) == Decimal("0")


@pytest.mark.parametrize(
    "bid,ask",
    [
        (Decimal("0"), Decimal("1")),
        (Decimal("1"), Decimal("0")),
        (Decimal("-1"), Decimal("1")),
        (Decimal("100"), Decimal("99.9")),  # crossed
    ],
)
def test_degraded_book_is_none(bid, ask):
    assert spread_bps_from_book(bid, ask) is None


# --- fetch_spread_snapshot --------------------------------------------------


async def test_median_of_five_readings_matches_statistics_median():
    books = [
        _book("100", "100.01"),  # ~1 bps
        _book("100", "100.03"),  # ~3 bps
        _book("100", "100.02"),  # ~2 bps
        _book("100", "100.05"),  # ~5 bps
        _book("100", "100.04"),  # ~4 bps
    ]
    spreads = [
        spread_bps_from_book(Decimal(b["bids"][0][0]), Decimal(b["asks"][0][0])) for b in books
    ]
    snap = await fetch_spread_snapshot(_adapter(books), "BTC/USDT", samples=5)

    assert isinstance(snap, SpreadSnapshot)
    assert snap.samples == 5
    assert snap.exchange == "binance"
    assert snap.instrument == "BTC/USDT"
    assert snap.spread_bps == statistics.median(spreads).quantize(Decimal("0.0001"))


async def test_empty_book_yields_none_never_zero():
    snap = await fetch_spread_snapshot(_adapter([{"bids": [], "asks": []}]), "BTC/USDT", samples=1)
    assert snap.spread_bps is None
    assert snap.samples == 0


async def test_crossed_book_yields_none():
    snap = await fetch_spread_snapshot(_adapter([_book("100", "99.9")]), "BTC/USDT", samples=1)
    assert snap.spread_bps is None
    assert snap.samples == 0


async def test_all_readings_fail_yields_none_never_zero():
    # RuntimeError is not a ccxt retryable error, so it propagates at once.
    books = [RuntimeError("boom") for _ in range(3)]
    snap = await fetch_spread_snapshot(_adapter(books), "BTC/USDT", samples=3)
    assert snap.spread_bps is None
    assert snap.samples == 0
    assert snap.spread_bps != 0


async def test_samples_counts_only_successful_readings():
    books = [
        _book("100", "100.02"),
        {"bids": [], "asks": []},  # failed reading
        _book("100", "100.04"),
        _book("100", "100.06"),
    ]
    snap = await fetch_spread_snapshot(_adapter(books), "BTC/USDT", samples=4)
    assert snap.samples == 3
    assert snap.spread_bps is not None


async def test_zero_samples_yields_none():
    snap = await fetch_spread_snapshot(_adapter([]), "BTC/USDT", samples=0)
    assert snap.spread_bps is None
    assert snap.samples == 0
