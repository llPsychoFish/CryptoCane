"""Reference-selection unit tests (no DB, no network) — plan 02-06 task 1."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.screener.metrics import Completeness
from app.screener.select import (
    VenueMeasurement,
    build_reference_entries,
    choose_reference,
    concentration_report,
    reference_completeness,
)


def _row(timeframe: str, pct: str, bars: int = 100) -> Completeness:
    return Completeness(
        exchange="binance",
        instrument="BTC/USDT",
        timeframe=timeframe,
        bars=bars,
        first_bar=None,  # type: ignore[arg-type] - not used by reference_completeness
        last_bar=None,  # type: ignore[arg-type]
        expected_bars=bars,
        completeness_pct=Decimal(pct),
        history_days=365,
    )


def _m(exchange: str, pct: str = "100", volume: str = "100", spread: str | None = "1.0"):
    return VenueMeasurement(
        exchange=exchange,
        completeness_pct=Decimal(pct),
        quote_volume_30d=Decimal(volume),
        spread_bps=None if spread is None else Decimal(spread),
    )


# --- reference_completeness -------------------------------------------------


def test_reference_completeness_takes_the_worst_timeframe():
    rows = [_row("1h", "100"), _row("4h", "99.5"), _row("1d", "99.9")]
    assert reference_completeness(rows) == Decimal("99.5")


def test_reference_completeness_is_zero_when_a_timeframe_is_missing():
    rows = [_row("1h", "100"), _row("4h", "100")]
    assert reference_completeness(rows) == Decimal("0")


def test_reference_completeness_empty_is_zero():
    assert reference_completeness([]) == Decimal("0")


# --- choose_reference -------------------------------------------------------


def test_choose_reference_excludes_sub_99_venue_even_with_highest_volume():
    measurements = {
        "binance": _m("binance", pct="98.99", volume="999999"),
        "bybit": _m("bybit", pct="99.0", volume="10"),
    }
    assert choose_reference(measurements) == "bybit"


def test_choose_reference_picks_highest_volume():
    measurements = {
        "binance": _m("binance", volume="100"),
        "bybit": _m("bybit", volume="200"),
        "okx": _m("okx", volume="50"),
    }
    assert choose_reference(measurements) == "bybit"


def test_choose_reference_breaks_volume_tie_by_spread_then_documented_order():
    tied = {
        "binance": _m("binance", volume="100", spread="5"),
        "bybit": _m("bybit", volume="100", spread="1"),
    }
    assert choose_reference(tied) == "bybit"

    fully_tied = {
        "okx": _m("okx", volume="100", spread="1"),
        "binance": _m("binance", volume="100", spread="1"),
    }
    assert choose_reference(fully_tied) == "binance"


def test_choose_reference_none_spread_is_worst_but_can_still_win_on_volume():
    measurements = {
        "binance": _m("binance", volume="100", spread=None),
        "bybit": _m("bybit", volume="100", spread="1"),
    }
    assert choose_reference(measurements) == "bybit"

    bigger = {
        "binance": _m("binance", volume="500", spread=None),
        "bybit": _m("bybit", volume="100", spread="1"),
    }
    assert choose_reference(bigger) == "binance"


def test_choose_reference_returns_none_when_nothing_is_eligible():
    measurements = {
        "binance": _m("binance", pct="98", volume="100"),
        "bybit": _m("bybit", pct="50", volume="100"),
    }
    assert choose_reference(measurements) is None
    assert choose_reference({}) is None


# --- build_reference_entries ------------------------------------------------


def _measured() -> dict[str, dict[str, VenueMeasurement]]:
    return {
        "BTC": {
            "binance": _m("binance", volume="500", spread="0.5"),
            "bybit": _m("bybit", volume="100", spread="0.1"),
        },
        "ETH": {
            "binance": _m("binance", volume="200", spread=None),
        },
    }


def test_build_reference_entries_is_deterministic_and_records_the_rule_winner():
    first = build_reference_entries(_measured(), date(2026, 12, 14))
    second = build_reference_entries(_measured(), date(2026, 12, 14))
    assert first == second

    entries, notes = first
    assert entries["BTC"].exchange == "binance"
    assert entries["BTC"].volume_rule_exchange == "binance"
    assert entries["BTC"].quote_volume_30d == Decimal("500")
    assert entries["BTC"].frozen_date == date(2026, 12, 14)
    assert [note for note in notes if note.startswith("BTC")] == []


def test_build_reference_entries_omits_none_spread_winner_with_a_note():
    entries, notes = build_reference_entries(_measured(), date(2026, 12, 14))
    assert "ETH" not in entries
    assert any("ETH" in note and "no readable order book" in note for note in notes)


def test_build_reference_entries_omits_no_eligible_venue_with_a_note():
    measurements = {"TON": {"binance": _m("binance", pct="100", volume="10", spread=None)}}
    entries, notes = build_reference_entries(measurements, date(2026, 12, 14))
    assert entries == {}
    assert any("TON" in note for note in notes)


def test_build_reference_entries_honours_an_override_only_when_supplied():
    entries, _ = build_reference_entries(
        _measured(),
        date(2026, 12, 14),
        overrides={"BTC": ("bybit", "human chose the tighter book")},
    )
    assert entries["BTC"].exchange == "bybit"
    assert entries["BTC"].volume_rule_exchange == "binance"
    assert entries["BTC"].override_reason == "human chose the tighter book"


def test_build_reference_entries_rejects_an_override_without_a_reason():
    with pytest.raises(ValueError, match="has no reason"):
        build_reference_entries(
            _measured(), date(2026, 12, 14), overrides={"BTC": ("bybit", "  ")}
        )


def test_build_reference_entries_rejects_an_unmeasured_override_venue():
    with pytest.raises(ValueError, match="not measured"):
        build_reference_entries(
            _measured(), date(2026, 12, 14), overrides={"BTC": ("okx", "why not")}
        )


def test_build_reference_entries_notes_an_ineligible_override_instead_of_raising():
    """CR-02: an override to a measured-but-sub-99 venue yields a note, no entry."""
    measurements = {
        "BTC": {
            "binance": _m("binance", pct="100", volume="500", spread="0.5"),
            "bybit": _m("bybit", pct="98", volume="1000", spread="0.1"),
        }
    }

    entries, notes = build_reference_entries(
        measurements,
        date(2026, 12, 14),
        overrides={"BTC": ("bybit", "human prefers bybit")},
    )

    assert entries == {}
    assert any("BTC" in note and "bybit" in note and "99" in note for note in notes)


def test_build_reference_entries_accepts_an_eligible_override_and_records_the_rule_winner():
    """An override that clears the gate still widens nothing: the winner is recorded."""
    measurements = {
        "BTC": {
            "binance": _m("binance", pct="100", volume="500", spread="0.5"),
            "bybit": _m("bybit", pct="99.5", volume="100", spread="0.1"),
        }
    }

    entries, _ = build_reference_entries(
        measurements,
        date(2026, 12, 14),
        overrides={"BTC": ("bybit", "human prefers bybit")},
    )

    assert entries["BTC"].exchange == "bybit"
    assert entries["BTC"].volume_rule_exchange == "binance"
    assert entries["BTC"].override_reason == "human prefers bybit"


# --- concentration_report ---------------------------------------------------


def test_concentration_report_warns_past_seventy_percent():
    entries, _ = build_reference_entries(
        {
            f"C{i}": {"binance": _m("binance", volume=str(1000 - i), spread="1")}
            for i in range(10)
        },
        date(2026, 12, 14),
    )
    warning = concentration_report(entries)
    assert warning is not None and "binance" in warning and "100%" in warning


def test_concentration_report_is_silent_when_spread_out():
    entries, _ = build_reference_entries(
        {
            "A": {"binance": _m("binance", volume="100", spread="1")},
            "B": {"binance": _m("binance", volume="100", spread="1")},
            "C": {"bybit": _m("bybit", volume="100", spread="1")},
        },
        date(2026, 12, 14),
    )
    assert concentration_report(entries) is None
    assert concentration_report({}) is None
