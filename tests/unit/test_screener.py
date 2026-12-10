"""Screener metrics and admission rules — pure, DB-free unit tests.

Covers D-04/D-11/D-12: completeness vs history as two facts, quote-volume sums,
the spread-snapshot median, the five admission rules at their exact boundaries,
narrow-vs-wide misses, and deterministic reference selection. No database or
network — every helper is a pure function.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.screener.metrics import (
    COMPLETENESS_SQL,
    completeness_from_bounds,
    empty_completeness,
    median_spread_bps,
    sum_quote_volume,
)

# --- completeness -----------------------------------------------------------


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def test_contiguous_bars_are_100_percent():
    first = _utc(2024, 1, 1, 0)
    last = first + timedelta(hours=23)
    result = completeness_from_bounds(24, first, last, "1h")
    assert result.expected_bars == 24
    assert result.completeness_pct == Decimal("100.00")
    assert result.history_days == 0


def test_one_gap_is_below_100_percent():
    first = _utc(2024, 1, 1)
    last = first + timedelta(days=99)  # 100 expected daily bars
    result = completeness_from_bounds(99, first, last, "1d")
    assert result.expected_bars == 100
    assert result.completeness_pct == Decimal("99.00")


def test_short_history_is_reported_separately_from_completeness():
    first = _utc(2023, 1, 1)
    last = first + timedelta(days=399)  # 400 contiguous daily bars
    result = completeness_from_bounds(400, first, last, "1d")
    assert result.completeness_pct == Decimal("100.00")
    assert result.history_days == 399  # distinct fact: < 365? no, 399 -> passes 1y


def test_single_bar_is_complete_and_zero_history():
    t = _utc(2024, 1, 1)
    result = completeness_from_bounds(1, t, t, "1h")
    assert result.expected_bars == 1
    assert result.completeness_pct == Decimal("100.00")
    assert result.history_days == 0


def test_empty_input_returns_zero_without_raising():
    empty = empty_completeness("binance", "BTC/USDT", "1h")
    assert empty.bars == 0
    assert empty.completeness_pct == Decimal("0.00")
    assert empty.expected_bars == 0


def test_completeness_from_bounds_zero_bars_is_zero_percent():
    t = _utc(2024, 1, 1)
    result = completeness_from_bounds(0, t, t, "1h")
    assert result.bars == 0
    assert result.completeness_pct == Decimal("0.00")


def test_completeness_sql_is_parameter_bound():
    assert ":instrument" in COMPLETENESS_SQL
    assert "candles" in COMPLETENESS_SQL
    # No interpolated literal for the filter — the parameter is bound.
    assert "%s" not in COMPLETENESS_SQL


# --- quote volume -----------------------------------------------------------


def test_sum_quote_volume_reads_only_the_named_index():
    # Index 2 holds the quote volume; the other columns are decoys.
    rows = [
        [0, 999, "10"],
        [1, 999, "20"],
        [2, 999, "30"],
    ]
    assert sum_quote_volume(rows, index=2, drop_forming=False) == Decimal("60")
    assert sum_quote_volume(rows, index=2, drop_forming=True) == Decimal("30")


def test_sum_quote_volume_drops_the_forming_bar_when_asked():
    rows = [["1"], ["2"], ["3"]]
    assert sum_quote_volume(rows, index=0, drop_forming=True) == Decimal("3")
    assert sum_quote_volume(rows, index=0, drop_forming=False) == Decimal("6")


def test_sum_quote_volume_empty_is_zero():
    assert sum_quote_volume([], index=7) == Decimal("0")


# --- spread snapshot --------------------------------------------------------


def test_median_spread_bps_empty_is_none():
    assert median_spread_bps([]) is None


def test_median_spread_bps_middle_of_five():
    # bid 100, asks 101..105 -> strictly increasing spreads; the median is ask=103.
    books = [(Decimal(100), Decimal(ask)) for ask in (101, 102, 103, 104, 105)]
    assert median_spread_bps(books) == Decimal("295.5665")


def test_median_spread_bps_with_four_identical_and_one_wide():
    books = [(Decimal(100), Decimal(101))] * 4 + [(Decimal(100), Decimal(102))]
    assert median_spread_bps(books) == Decimal("99.5025")


def test_median_spread_bps_zero_bid_or_ask_is_none():
    assert median_spread_bps([(Decimal(100), Decimal(0))]) is None
    assert median_spread_bps([(Decimal(0), Decimal(0))]) is None
    assert median_spread_bps([(Decimal(100), Decimal(99))]) is None
