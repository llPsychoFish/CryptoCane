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
    LAUNCH_COINS,
    CoinCalibrationInput,
    _percentile,
    propose_thresholds,
    render_proposal,
    write_proposal_report,
)
from app.screener.metrics import completeness_from_bounds
from app.screener.tables import format_table

_T0 = datetime(2024, 1, 1, tzinfo=UTC)
_VENUES = ("binance", "bybit", "okx")


def _full_completeness(name: str, venue: str):
    return completeness_from_bounds(
        24,
        _T0,
        _T0 + timedelta(hours=23),
        "1h",
        exchange=venue,
        instrument=f"{name}/USDT",
    )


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
