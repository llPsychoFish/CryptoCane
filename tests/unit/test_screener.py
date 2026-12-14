"""Screener metrics and admission rules — pure, DB-free unit tests.

Covers D-04/D-11/D-12: completeness vs history as two facts, quote-volume sums,
the spread-snapshot median, the five admission rules at their exact boundaries,
narrow-vs-wide misses, and deterministic reference selection. No database or
network — every helper is a pure function.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.configs.reference import ReferenceEntry
from app.configs.thresholds import Thresholds, ToleranceSet
from app.screener.metrics import (
    COMPLETENESS_SQL,
    completeness_from_bounds,
    empty_completeness,
    median_spread_bps,
    sum_quote_volume,
)
from app.screener.rules import (
    CoinMetrics,
    admission,
    concentration_warning,
    evaluate,
    is_narrow_miss,
    select_reference,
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


# --- admission rules --------------------------------------------------------


def _thresholds(**overrides: object) -> Thresholds:
    tolerances = {
        tf: ToleranceSet(
            close=Decimal("5"), open=Decimal("5"), high=Decimal("10"), low=Decimal("10")
        )
        for tf in ("1h", "4h", "1d")
    }
    base: dict[str, object] = {
        "calibrated_at": date(2026, 1, 1),
        "git_sha": "abcdef1",
        "completeness_min_pct": Decimal("99"),
        "history_min_days": 365,
        "volume_floor_usdt": Decimal("1000000"),
        "spread_cap_bps": Decimal("10"),
        "tolerances": tolerances,
    }
    base.update(overrides)
    return Thresholds(**base)  # type: ignore[arg-type]


def _metrics(
    coin: str = "BTC",
    venues: int = 3,
    history: int = 800,
    completeness: str = "99.50",
    volume: str = "5000000",
    spread: str | None = "2.0",
    stale: int | None = 0,
) -> CoinMetrics:
    return CoinMetrics(
        coin=coin,
        venues_listed=venues,
        history_days=history,
        completeness_pct=Decimal(completeness),
        quote_volume_30d=Decimal(volume),
        spread_bps=None if spread is None else Decimal(spread),
        stale_days=stale,
    )


def _rule(results, name):
    return next(rule for rule in results if rule.name == name)


def test_six_rule_names_in_fixed_order():
    names = [rule.name for rule in evaluate(_metrics(), _thresholds())]
    assert names == [
        "history>=365d",
        "completeness>=99pct",
        "listed>=2of3",
        "volume>=floor",
        "spread<=cap",
        "fresh<=3d",
    ]


def test_history_boundary_364_fails_365_passes():
    assert not _rule(evaluate(_metrics(history=364), _thresholds()), "history>=365d").passed
    assert _rule(evaluate(_metrics(history=365), _thresholds()), "history>=365d").passed


def test_completeness_boundary_98_99_fails_99_passes():
    fail = _rule(evaluate(_metrics(completeness="98.99"), _thresholds()), "completeness>=99pct")
    ok = _rule(evaluate(_metrics(completeness="99.00"), _thresholds()), "completeness>=99pct")
    assert not fail.passed
    assert ok.passed


def test_listed_boundary_one_fails_two_passes():
    assert not _rule(evaluate(_metrics(venues=1), _thresholds()), "listed>=2of3").passed
    assert _rule(evaluate(_metrics(venues=2), _thresholds()), "listed>=2of3").passed


def test_volume_boundary_exactly_at_floor_passes():
    at = _rule(evaluate(_metrics(volume="1000000"), _thresholds()), "volume>=floor")
    below = _rule(evaluate(_metrics(volume="999999"), _thresholds()), "volume>=floor")
    assert at.passed
    assert not below.passed


def test_spread_boundary_exactly_at_cap_passes():
    at = _rule(evaluate(_metrics(spread="10"), _thresholds()), "spread<=cap")
    above = _rule(evaluate(_metrics(spread="10.0001"), _thresholds()), "spread<=cap")
    assert at.passed
    assert not above.passed


def test_none_spread_fails_as_unknown_not_pass():
    rule = _rule(evaluate(_metrics(spread=None), _thresholds()), "spread<=cap")
    assert rule.passed is False
    assert rule.actual is None
    assert rule.narrow_miss is False


def test_staleness_boundary_3_days_passes_4_fails():
    at = _rule(evaluate(_metrics(stale=3), _thresholds()), "fresh<=3d")
    over = _rule(evaluate(_metrics(stale=4), _thresholds()), "fresh<=3d")
    assert at.passed and at.limit == 3 and at.unit == "days"
    assert not over.passed
    assert over.narrow_miss is False  # 4 vs 3 is a 33% miss -> wide


def test_staleness_none_fails_as_unknown_not_pass():
    """No reference venue or no daily bar is dead, never fresh."""
    rule = _rule(evaluate(_metrics(stale=None), _thresholds()), "fresh<=3d")
    assert rule.passed is False
    assert rule.actual is None


def test_fresh_bound_is_not_a_calibrated_threshold():
    """The 3-day bound lives in the module, so no config fingerprint moves."""
    assert "fresh" not in Thresholds.model_fields
    assert "staleness" not in Thresholds.model_fields


def test_all_rules_pass_is_admitted():
    result = admission(_metrics(), _thresholds())
    assert result.status == "admitted"
    assert result.failing == ()


def test_failing_candidate_is_rejected_with_failing_rule():
    result = admission(_metrics(history=100), _thresholds(), role="candidate")
    assert result.status == "rejected"
    assert [rule.name for rule in result.failing] == ["history>=365d"]


def test_failing_launch_coin_is_watch_not_dropped():
    result = admission(_metrics(coin="BTC", history=100), _thresholds(), role="launch")
    assert result.status == "watch"
    assert result.failing


def test_dead_market_launch_coin_is_watch():
    """A launch coin whose reference venue stopped printing daily bars."""
    result = admission(
        _metrics(coin="ADA", stale=162), _thresholds(), role="launch"
    )
    assert result.status == "watch"
    assert [rule.name for rule in result.failing] == ["fresh<=3d"]


def test_narrow_vs_wide_miss_distinguished():
    assert is_narrow_miss(105, 100) is True  # 5% over -> narrow
    assert is_narrow_miss(150, 100) is False  # 50% over -> wide
    assert is_narrow_miss(100, 100) is True  # exact


def test_narrow_miss_guards_zero_limit():
    assert is_narrow_miss(0, 0) is True
    assert is_narrow_miss(1, 0) is False


# --- reference selection ----------------------------------------------------


def _candidate(
    exchange: str, completeness: str = "99.5", volume: str = "100", spread: str = "1"
) -> dict[str, str]:
    return {
        "exchange": exchange,
        "completeness_pct": completeness,
        "quote_volume_30d": volume,
        "spread_snapshot_bps": spread,
    }


def test_select_reference_excludes_ineligible_venue_despite_top_volume():
    candidates = [
        _candidate("binance", completeness="98.50", volume="9999999"),
        _candidate("bybit", completeness="99.50", volume="100"),
    ]
    assert select_reference(candidates) == "bybit"


def test_select_reference_picks_highest_volume():
    candidates = [
        _candidate("binance", volume="100"),
        _candidate("bybit", volume="300"),
        _candidate("okx", volume="200"),
    ]
    assert select_reference(candidates) == "bybit"


def test_select_reference_breaks_volume_tie_by_spread():
    candidates = [
        _candidate("binance", volume="100", spread="2.0"),
        _candidate("bybit", volume="100", spread="0.5"),
    ]
    assert select_reference(candidates) == "bybit"


def test_select_reference_full_tie_uses_documented_order():
    candidates = [
        _candidate("okx", volume="100", spread="1.0"),
        _candidate("bybit", volume="100", spread="1.0"),
        _candidate("binance", volume="100", spread="1.0"),
    ]
    assert select_reference(candidates) == "binance"


def test_select_reference_none_when_no_venue_eligible():
    candidates = [
        _candidate("binance", completeness="90"),
        _candidate("bybit", completeness="98.99"),
    ]
    assert select_reference(candidates) is None
    assert select_reference([]) is None


def test_select_reference_is_deterministic_and_order_independent():
    forward = [
        _candidate("binance", volume="100", spread="1.0"),
        _candidate("bybit", volume="100", spread="1.0"),
        _candidate("okx", volume="100", spread="1.0"),
    ]
    backward = list(reversed(forward))
    assert select_reference(forward) == select_reference(backward)
    assert select_reference(forward) == select_reference(forward)


def test_select_reference_accepts_reference_entry_objects():
    entries = [
        ReferenceEntry(
            exchange="binance",
            frozen_date=date(2026, 1, 1),
            quote_volume_30d="100",
            completeness_pct="99.5",
            spread_snapshot_bps="2.0",
        ),
        ReferenceEntry(
            exchange="okx",
            frozen_date=date(2026, 1, 1),
            quote_volume_30d="500",
            completeness_pct="99.5",
            spread_snapshot_bps="2.0",
        ),
    ]
    assert select_reference(entries) == "okx"


# --- concentration warning --------------------------------------------------


def test_concentration_warning_above_threshold():
    choices = {"BTC": "binance", "ETH": "binance", "SOL": "binance", "XRP": "okx"}
    warning = concentration_warning(choices, threshold=0.70)
    assert warning is not None
    assert "binance" in warning


def test_concentration_warning_none_when_balanced():
    choices = {"BTC": "binance", "ETH": "bybit", "SOL": "okx"}
    assert concentration_warning(choices, threshold=0.70) is None
    assert concentration_warning({}) is None
