"""Cross-exchange alignment and tolerance tests (D-09, T-02-12/13/14).

Pure and DB-free. Pins the four-outcome classification, the inclusive
``bps_diff <= tol`` boundary, the third-exchange tiebreak (including
reference-is-odd-one-out), and that a missing bar is a gap, never a
disagreement.
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from app.compare.align import BarRow, align_rows, classify_availability
from app.compare.tolerances import FieldVerdict, bps_diff, classify_prices, compare_bar
from app.configs.thresholds import ToleranceSet

VENUES = ("binance", "bybit", "okx")


def _utc(hour: int = 0) -> datetime:
    return datetime(2024, 1, 1, hour, tzinfo=UTC)


def _row(
    exchange: str,
    open_time: datetime,
    o: str = "100",
    h: str = "105",
    low: str = "95",
    c: str = "100",
    instrument: str = "BTC/USDT",
    timeframe: str = "1h",
) -> BarRow:
    return BarRow(
        exchange,
        instrument,
        timeframe,
        open_time,
        Decimal(o),
        Decimal(h),
        Decimal(low),
        Decimal(c),
    )


def _tolerances(close: str = "5", open_: str = "5", high: str = "10", low: str = "10"):
    return ToleranceSet(close=close, open=open_, high=high, low=low)


# --- bps_diff ---------------------------------------------------------------


def test_bps_diff_identical_is_zero():
    assert bps_diff(Decimal("100"), Decimal("100")) == Decimal("0")


def test_bps_diff_is_relative_to_price():
    # 100 -> 101 is ~99.01 bps (1/101 * 10000).
    assert bps_diff(Decimal("100"), Decimal("101")) == Decimal("99.00990099009900990099009901")


def test_bps_diff_zero_price_is_explicit():
    assert bps_diff(Decimal("0"), Decimal("0")) == Decimal("0")
    assert bps_diff(Decimal("0"), Decimal("100")) == Decimal("10000")


# --- classify_prices: four outcomes ----------------------------------------


def test_three_venues_agree():
    prices = {"binance": Decimal("100"), "bybit": Decimal("100"), "okx": Decimal("100")}
    assert classify_prices(prices, "binance", Decimal("10")) == ("agree", None)


def test_difference_exactly_at_tolerance_agrees():
    # 9990 vs 10000 is exactly 10 bps; inclusive comparison -> agree.
    prices = {"binance": Decimal("9990"), "bybit": Decimal("10000"), "okx": Decimal("10000")}
    assert classify_prices(prices, "binance", Decimal("10")) == ("agree", None)


def test_tolerance_plus_one_bp_disagrees():
    prices = {"binance": Decimal("9990"), "bybit": Decimal("10000"), "okx": Decimal("10000")}
    assert classify_prices(prices, "binance", Decimal("9")) == ("suspect", "binance")


def test_reference_odd_one_out_is_named_suspect():
    # Reference is binance, but bybit and okx agree with each other -> blame binance.
    prices = {"binance": Decimal("10000"), "bybit": Decimal("9989"), "okx": Decimal("9989")}
    assert classify_prices(prices, "binance", Decimal("10")) == ("suspect", "binance")


def test_non_reference_odd_one_out_is_named_suspect():
    prices = {"binance": Decimal("10000"), "bybit": Decimal("10000"), "okx": Decimal("9989")}
    assert classify_prices(prices, "binance", Decimal("10")) == ("suspect", "okx")


def test_all_three_differ_is_ambiguous_with_no_blame():
    prices = {"binance": Decimal("10000"), "bybit": Decimal("9000"), "okx": Decimal("11000")}
    assert classify_prices(prices, "binance", Decimal("10")) == ("ambiguous", None)


def test_empty_prices_agree_without_raising():
    assert classify_prices({}, "binance", Decimal("10")) == ("agree", None)


def test_single_venue_agrees_without_raising():
    assert classify_prices({"binance": Decimal("100")}, "binance", Decimal("10")) == (
        "agree",
        None,
    )


# --- align_rows -------------------------------------------------------------


def test_align_joins_on_exact_open_time_and_sorts():
    t0 = _utc(0)
    t1 = _utc(1)
    rows = [
        _row("okx", t1),
        _row("binance", t0),
        _row("bybit", t0),
    ]
    aligned = align_rows(rows, VENUES)
    assert [bar.open_time for bar in aligned] == [t0, t1]
    assert aligned[0].prices.keys() == {"binance", "bybit"}
    assert aligned[1].prices.keys() == {"okx"}


def test_align_is_order_independent():
    t0 = _utc(0)
    forward = [_row("binance", t0), _row("bybit", t0, c="100.1"), _row("okx", t0)]
    backward = list(reversed(forward))
    assert align_rows(forward, VENUES) == align_rows(backward, VENUES)


def test_align_drops_rows_from_unlisted_venue():
    t0 = _utc(0)
    aligned = align_rows([_row("kraken", t0), _row("binance", t0)], VENUES)
    assert aligned[0].prices.keys() == {"binance"}


# --- gaps are gaps, never disagreements ------------------------------------


def test_missing_venue_is_gap_and_yields_no_field_verdicts():
    t0 = _utc(0)
    aligned = align_rows([_row("binance", t0), _row("bybit", t0)], VENUES)
    bar = aligned[0]

    assert classify_availability(bar, VENUES) == ("okx",)
    # Missing bar -> no per-field verdicts (a gap, not a 100% disagreement).
    assert compare_bar(bar, "binance", _tolerances(), VENUES) == []


def test_no_gap_when_all_venues_present():
    t0 = _utc(0)
    bar = align_rows([_row(v, t0) for v in VENUES], VENUES)[0]
    assert classify_availability(bar, VENUES) == ()


# --- compare_bar per-field --------------------------------------------------


def test_compare_bar_flags_only_the_offending_field():
    t0 = _utc(0)
    rows = [
        _row("binance", t0, c="100"),
        _row("bybit", t0, c="100"),
        _row("okx", t0, c="110"),  # close differs well beyond 5 bps
    ]
    bar = align_rows(rows, VENUES)[0]
    verdicts = compare_bar(bar, "binance", _tolerances(), VENUES)

    assert [v.field for v in verdicts] == ["open", "high", "low", "close"]
    by_field = {v.field: v for v in verdicts}
    assert by_field["close"] == FieldVerdict(field="close", verdict="suspect", suspect="okx")
    for field in ("open", "high", "low"):
        assert by_field[field].verdict == "agree"


def test_compare_bar_reference_odd_close_blames_reference():
    t0 = _utc(0)
    rows = [
        _row("binance", t0, c="110"),  # reference is the odd one out
        _row("bybit", t0, c="100"),
        _row("okx", t0, c="100"),
    ]
    bar = align_rows(rows, VENUES)[0]
    verdicts = compare_bar(bar, "binance", _tolerances(), VENUES)
    close = next(v for v in verdicts if v.field == "close")
    assert close.verdict == "suspect"
    assert close.suspect == "binance"
