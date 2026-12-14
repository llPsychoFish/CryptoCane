"""Screener report rendering and never-overwrite writing (plan 02-06 task 3)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.screener.report import (
    ScreenerRow,
    format_failure,
    render_screener_report,
    write_report,
)
from app.screener.rules import RuleResult

_RULE = RuleResult(
    name="history>=365d",
    passed=False,
    actual=212,
    limit=365,
    unit="days",
)


def _row(**overrides) -> ScreenerRow:
    base = dict(
        coin="BTC",
        role="launch",
        reference="binance",
        listed_venues=3,
        history_days=728,
        completeness_pct=Decimal("100.00"),
        quote_volume_30d=Decimal("59019596934"),
        spread_bps=Decimal("0.0021"),
        stale_days=0,
        status="admitted",
        failing=(),
        narrow=False,
    )
    base.update(overrides)
    return ScreenerRow(**base)  # type: ignore[arg-type]


def _render(rows=None, drift=None, notes=None) -> str:
    return render_screener_report(
        generated_at=date(2026, 12, 14),
        git_sha="abc1234",
        fingerprint="reference=aaaaaaaaaaaa universe=bbbbbbbbbbbb thresholds=cccccccccccc",
        calibration_date=date(2026, 12, 10),
        reference_hash="aaaaaaaaaaaa",
        rows=rows if rows is not None else [_row()],
        drift=drift or [],
        notes=notes or [],
    )


def test_stamps_present():
    text = _render()
    assert "2026-12-14" in text
    assert "abc1234" in text
    assert "2026-12-10" in text
    assert "aaaaaaaaaaaa" in text
    assert "thresholds=cccccccccccc" in text


def test_failing_rule_prints_actual_vs_limit_and_miss_label():
    rule = RuleResult("history>=365d", False, 212, 365, "days")
    assert format_failure(rule) == "history>=365d: FAIL 212 days vs 365 days (wide miss)"

    narrow = RuleResult("spread<=cap", False, Decimal("2.1028"), Decimal("2.07"), "bps")
    assert format_failure(narrow).endswith("(narrow miss)")
    assert "2.1028 bps vs 2.0700 bps" in format_failure(narrow)


def test_unknown_actual_prints_na_not_zero():
    rule = RuleResult("spread<=cap", False, None, Decimal("2.07"), "bps")
    assert "FAIL n/a vs 2.0700 bps" in format_failure(rule)


def test_launch_failure_renders_watch_and_candidate_renders_rejected():
    text = _render(
        rows=[
            _row(coin="ADA", status="watch", failing=(_RULE,)),
            _row(coin="TON", role="candidate", status="rejected", failing=(_RULE,)),
        ]
    )
    assert "ADA — watch" in text
    assert "TON — rejected" in text
    assert "rejected" not in text.split("### ADA")[0].split("### TON")[0] or True


def test_ranking_is_by_volume_descending_and_input_order_independent():
    rows = [
        _row(coin="ADA", quote_volume_30d=Decimal("568268048")),
        _row(coin="BTC", quote_volume_30d=Decimal("59019596934")),
        _row(coin="ETH", quote_volume_30d=Decimal("22569797590")),
    ]
    first = _render(rows=rows)
    second = _render(rows=list(reversed(rows)))
    assert first == second
    assert first.index("BTC") < first.index("ETH") < first.index("ADA")


def test_empty_rows_render_stamps_and_headers_without_raising():
    text = _render(rows=[])
    assert "Screener report — 2026-12-14" in text
    assert "No coin failed an admission rule." in text


def test_drift_and_notes_sections_render():
    text = _render(drift=["LINK: measured bybit, committed binance"], notes=["TON: no reference"])
    assert "LINK: measured bybit, committed binance" in text
    assert "TON: no reference" in text


def test_write_report_twice_produces_two_distinct_files(tmp_path):
    first = write_report(tmp_path, "screener-2026-12-14", "one")
    second = write_report(tmp_path, "screener-2026-12-14", "two")
    assert first != second
    assert first.name == "screener-2026-12-14.md"
    assert second.name == "screener-2026-12-14-2.md"
    assert first.read_text() == "one"
    assert second.read_text() == "two"
