"""Threshold calibration tests (D-09, D-11, T-02-17).

Pure and DB-free: synthetic :class:`CoinCalibrationInput` samples and hand-built
pairwise-difference lists pin the nearest-rank percentile, the launch-only
derivation of the floor/cap, the percentiles->tolerance transform, the thin-data
refusal, and the shared table formatter.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.configs.thresholds import Thresholds
from app.screener.calibrate import (
    ELIGIBILITY_PCT,
    LAUNCH_COINS,
    CoinCalibrationInput,
    _percentile,
    launch_eligibility_rows,
    propose_thresholds,
    render_proposal,
    series_by_coin_venue,
    venue_completeness,
    write_proposal_report,
)
from app.screener.metrics import Completeness, completeness_from_bounds
from app.screener.tables import format_table

_T0 = datetime(2024, 1, 1, tzinfo=UTC)
_VENUES = ("binance", "bybit", "okx")
_TIMEFRAMES = ("1h", "4h", "1d")

# A 100%-complete window per timeframe. ``expected_bars = span // interval + 1``,
# so 23h of 1h bars needs 24, 1 day of 4h bars needs 7 (6 bars = 85.71%), and 6
# days of 1d bars needs 7.
_WINDOWS = {
    "1h": (timedelta(hours=23), 24),
    "4h": (timedelta(days=1), 7),
    "1d": (timedelta(days=6), 7),
}


def _series(name: str, venue: str, timeframe: str, bars: int | None = None) -> Completeness:
    """One stored series for a (coin, venue, timeframe); default is 100% complete."""
    span, full_bars = _WINDOWS[timeframe]
    return completeness_from_bounds(
        full_bars if bars is None else bars,
        _T0,
        _T0 + span,
        timeframe,
        exchange=venue,
        instrument=f"{name}/USDT",
    )


def _row(name: str, venue: str, timeframe: str, pct: str, bars: int = 100) -> Completeness:
    """A literal Completeness so a percentage is exact rather than bar-derived."""
    return Completeness(
        exchange=venue,
        instrument=f"{name}/USDT",
        timeframe=timeframe,
        bars=bars,
        first_bar=_T0,
        last_bar=_T0,
        expected_bars=bars,
        completeness_pct=Decimal(pct),
        history_days=365,
    )


def _full_completeness(name: str, venue: str) -> list[Completeness]:
    """All three timeframes at 100% for one (coin, venue)."""
    return [_series(name, venue, timeframe) for timeframe in _TIMEFRAMES]


def _coin(
    name: str,
    role: str,
    volume: float,
    spread: float,
) -> CoinCalibrationInput:
    return CoinCalibrationInput(
        coin=name,
        role=role,
        venue_metrics={venue: _full_completeness(name, venue) for venue in _VENUES},
        quote_volume_30d={venue: Decimal(str(volume)) for venue in _VENUES},
        spread_bps={venue: Decimal(str(spread)) for venue in _VENUES},
    )


def _custom_coin(
    name: str,
    role: str,
    *,
    volumes: dict[str, str],
    spreads: dict[str, str],
    series: dict[str, list[Completeness]],
) -> CoinCalibrationInput:
    """A coin whose per-venue volumes, spreads and stored series are given outright."""
    return CoinCalibrationInput(
        coin=name,
        role=role,
        venue_metrics=series,
        quote_volume_30d={venue: Decimal(value) for venue, value in volumes.items()},
        spread_bps={venue: Decimal(value) for venue, value in spreads.items()},
    )


def _pairwise(**overrides: list[float]) -> dict[str, dict[str, list[float]]]:
    base = {
        "close": [10.0, 20.0],
        "open": [10.0, 20.0],
        "high": [20.0, 30.0],
        "low": [20.0, 30.0],
    }
    base.update(overrides)
    return {
        timeframe: {field: list(values) for field, values in base.items()}
        for timeframe in ("1h", "4h", "1d")
    }


def _launch_coins() -> list[CoinCalibrationInput]:
    # Volumes 100..800 -> p25 (rank 2 of 8) = 200; spreads 1..8 -> p75 = 6.
    return [
        _coin(name, "launch", volume=100 * (index + 1), spread=float(index + 1))
        for index, name in enumerate(LAUNCH_COINS)
    ]


# --- _percentile -------------------------------------------------------------


def test_percentile_nearest_rank_hand_values():
    assert _percentile([1, 2, 3, 4, 5], 50) == 3
    assert _percentile([1, 2, 3, 4, 5], 0) == 1
    assert _percentile([1, 2, 3, 4, 5], 100) == 5
    assert _percentile(list(range(1, 9)), 25) == 2
    assert _percentile(list(range(1, 1001)), 99.9) == 999


def test_percentile_of_empty_raises():
    with pytest.raises(ValueError):
        _percentile([], 50)


# --- propose_thresholds ------------------------------------------------------


def test_floor_and_cap_come_from_launch_coins_only():
    launch = _launch_coins()
    candidate = _coin("SUI", "candidate", volume=1e15, spread=999.0)

    with_candidate = propose_thresholds(
        [*launch, candidate], _pairwise(), date(2026, 12, 10), "abc1234"
    )
    without_candidate = propose_thresholds(launch, _pairwise(), date(2026, 12, 10), "abc1234")

    assert (
        with_candidate.thresholds.volume_floor_usdt
        == without_candidate.thresholds.volume_floor_usdt
    )
    assert with_candidate.thresholds.spread_cap_bps == without_candidate.thresholds.spread_cap_bps
    # p25 of 100..800 is 200; p75 of 1..8 is 6.
    assert with_candidate.thresholds.volume_floor_usdt == Decimal("200.00")
    assert with_candidate.thresholds.spread_cap_bps == Decimal("6.00")


def test_emitted_thresholds_validate_and_cover_all_timeframes():
    proposal = propose_thresholds(_launch_coins(), _pairwise(), date(2026, 12, 10), "abc1234")
    assert isinstance(proposal.thresholds, Thresholds)
    assert set(proposal.thresholds.tolerances) == {"1h", "4h", "1d"}
    assert proposal.thresholds.completeness_min_pct == Decimal("99")
    assert proposal.thresholds.history_min_days == 365


def test_high_low_tolerances_are_not_tighter_than_close():
    proposal = propose_thresholds(_launch_coins(), _pairwise(), date(2026, 12, 10), "abc1234")
    for tolerances in proposal.thresholds.tolerances.values():
        assert tolerances.high >= tolerances.close
        assert tolerances.low >= tolerances.close
        assert tolerances.close >= Decimal("5")


def test_missing_launch_coin_raises_naming_it():
    coins = _launch_coins()[:-1]  # drop TRX
    with pytest.raises(ValueError, match="missing launch coin"):
        propose_thresholds(coins, _pairwise(), date(2026, 12, 10), "abc1234")


def test_empty_comparison_sample_raises():
    with pytest.raises(ValueError, match="empty comparison sample"):
        propose_thresholds(_launch_coins(), _pairwise(close=[]), date(2026, 12, 10), "abc1234")


# --- CR-01: eligibility is the worst case across 1h/4h/1d --------------------


def test_shared_eligibility_constant_is_the_documented_99_percent():
    assert ELIGIBILITY_PCT == Decimal("99")


def _launch_coins_by_name() -> dict[str, CoinCalibrationInput]:
    return {coin.coin: coin for coin in _launch_coins()}


def _ordered(coins: dict[str, CoinCalibrationInput]) -> list[CoinCalibrationInput]:
    return [coins[name] for name in LAUNCH_COINS]


def test_gappy_timeframe_excludes_a_higher_volume_venue():
    """CR-01: 100% on 1h but gappy on 4h must not let a venue set the volume floor."""
    coins = _launch_coins_by_name()
    coins["BTC"] = _custom_coin(
        "BTC",
        "launch",
        volumes={"binance": "100", "bybit": "900"},
        spreads={"binance": "1", "bybit": "1"},
        series={
            "binance": _full_completeness("BTC", "binance"),
            # bybit has the highest volume but its 4h series is 6/7 bars = 85.71%.
            "bybit": [
                _series("BTC", "bybit", "1h"),
                _series("BTC", "bybit", "4h", bars=6),
                _series("BTC", "bybit", "1d"),
            ],
        },
    )

    proposal = propose_thresholds(_ordered(coins), _pairwise(), date(2026, 12, 10), "abc1234")

    assert dict(proposal.volume_distribution)["BTC"] == Decimal("100")
    assert venue_completeness(coins["BTC"]) == {
        "binance": Decimal("100"),
        "bybit": Decimal("85.71"),
    }


def test_missing_timeframe_excludes_a_higher_volume_venue():
    """A venue with no 4h series scores 0 and is ineligible, however healthy its 1h."""
    coins = _launch_coins_by_name()
    coins["BTC"] = _custom_coin(
        "BTC",
        "launch",
        volumes={"binance": "100", "bybit": "900"},
        spreads={"binance": "1", "bybit": "1"},
        series={
            "binance": _full_completeness("BTC", "binance"),
            "bybit": [_series("BTC", "bybit", "1h"), _series("BTC", "bybit", "1d")],
        },
    )

    proposal = propose_thresholds(_ordered(coins), _pairwise(), date(2026, 12, 10), "abc1234")

    assert dict(proposal.volume_distribution)["BTC"] == Decimal("100")
    assert venue_completeness(coins["BTC"])["bybit"] == Decimal("0")


def test_eligibility_gate_is_inclusive_at_exactly_99():
    """99.00 is eligible, 98.99 is not — pins both the value and the ``>=`` direction."""
    coins = _launch_coins_by_name()
    coins["BTC"] = _custom_coin(
        "BTC",
        "launch",
        volumes={"binance": "100", "bybit": "900"},
        spreads={"binance": "1", "bybit": "1"},
        series={
            "binance": [_row("BTC", "binance", tf, "99.00") for tf in _TIMEFRAMES],
            "bybit": [_row("BTC", "bybit", tf, "98.99") for tf in _TIMEFRAMES],
        },
    )

    proposal = propose_thresholds(_ordered(coins), _pairwise(), date(2026, 12, 10), "abc1234")

    assert dict(proposal.volume_distribution)["BTC"] == Decimal("100")
    assert venue_completeness(coins["BTC"]) == {
        "binance": Decimal("99.00"),
        "bybit": Decimal("98.99"),
    }


def test_all_complete_series_select_the_same_eligible_venues_as_before():
    """A fully complete series set must leave the frozen floor/cap numbers alone."""
    proposal = propose_thresholds(_launch_coins(), _pairwise(), date(2026, 12, 10), "abc1234")

    assert proposal.thresholds.volume_floor_usdt == Decimal("200.00")
    assert proposal.thresholds.spread_cap_bps == Decimal("6.00")


# --- series_by_coin_venue ----------------------------------------------------


def test_series_by_coin_venue_keeps_every_timeframe_and_drops_zero_bar_rows():
    series = [
        _series("BTC", "binance", "1h"),
        _series("BTC", "binance", "4h"),
        _series("BTC", "binance", "1d"),
        _series("BTC", "bybit", "1h", bars=0),
        _series("BTC", "bybit", "4h"),
        _series("ETH", "binance", "1h"),
    ]

    grouped = series_by_coin_venue(series)

    assert set(grouped) == {("BTC", "binance"), ("BTC", "bybit"), ("ETH", "binance")}
    # Every stored timeframe survives for a key — that is what closes CR-01.
    assert [row.timeframe for row in grouped[("BTC", "binance")]] == ["1h", "4h", "1d"]
    # A zero-bar series is indistinguishable from absent, so it is dropped.
    assert [row.timeframe for row in grouped[("BTC", "bybit")]] == ["4h"]


# --- launch_eligibility_rows -------------------------------------------------


def test_launch_eligibility_rows_covers_launch_venues_only_and_sorts():
    rows = launch_eligibility_rows(
        [
            _coin("BTC", "launch", volume=500, spread=1),
            _coin("SUI", "candidate", volume=500, spread=1),
        ]
    )

    assert rows == [
        ("BTC", "binance", Decimal("100"), True),
        ("BTC", "bybit", Decimal("100"), True),
        ("BTC", "okx", Decimal("100"), True),
    ]
    assert rows == sorted(rows)


def test_launch_eligibility_rows_flags_a_gappy_venue_ineligible():
    coins = _launch_coins_by_name()
    coins["BTC"] = _custom_coin(
        "BTC",
        "launch",
        volumes={"binance": "100", "bybit": "900"},
        spreads={"binance": "1", "bybit": "1"},
        series={
            "binance": _full_completeness("BTC", "binance"),
            "bybit": [
                _series("BTC", "bybit", "1h"),
                _series("BTC", "bybit", "4h", bars=6),
                _series("BTC", "bybit", "1d"),
            ],
        },
    )

    rows = launch_eligibility_rows(_ordered(coins))
    btc_rows = [row for row in rows if row[0] == "BTC"]

    assert ("BTC", "binance", Decimal("100"), True) in btc_rows
    assert ("BTC", "bybit", Decimal("85.71"), False) in btc_rows
    assert rows == sorted(rows)


# --- format_table ------------------------------------------------------------


def test_format_table_aligns_columns_and_ragged_cells():
    rendered = format_table(["a", "bb"], [["x", "y"], ["long", "zz"]], ["l", "r"])
    lines = rendered.splitlines()
    # Column widths: len("long")=4, len("bb")=2.
    assert lines[0] == "a     bb"
    assert lines[1] == "----  --"
    assert lines[2] == "x      y"
    assert lines[3] == "long  zz"


def test_format_table_rejects_ragged_rows():
    with pytest.raises(ValueError):
        format_table(["a", "b"], [["only-one-cell"]])


# --- dated report writer -----------------------------------------------------


def test_proposal_report_never_overwrites(tmp_path):
    first = write_proposal_report(tmp_path, date(2026, 12, 10), "first")
    second = write_proposal_report(tmp_path, date(2026, 12, 10), "second")

    assert first != second
    assert first.name == "thresholds-proposal-2026-12-10.md"
    assert second.name == "thresholds-proposal-2026-12-10-2.md"
    assert first.read_text(encoding="utf-8") == "first"
    assert second.read_text(encoding="utf-8") == "second"


def test_render_proposal_holds_stamp_fields():
    proposal = propose_thresholds(_launch_coins(), _pairwise(), date(2026, 12, 10), "abc1234")
    rendered = render_proposal(
        proposal,
        volume_window_end="2026-12-09T00:00:00+00:00",
        coin_rows=[
            {
                "coin": "TON",
                "role": "candidate",
                "venues": "1",
                "volume_30d": "n/a",
                "spread_bps": "n/a",
                "status": "EXCLUDED",
                "note": "single venue (binance only); market ended 2026-06-30; fails listed>=2of3",
            }
        ],
        spread_samples=5,
    )

    assert "2026-12-10" in rendered
    assert "abc1234" in rendered
    assert "2026-12-09T00:00:00+00:00" in rendered
    assert "volume_floor_usdt" in rendered
    assert "spread_cap_bps" in rendered
    assert "p99.9" in rendered
    assert "derived from stored data" in rendered.lower()
    assert "TON" in rendered and "EXCLUDED" in rendered
