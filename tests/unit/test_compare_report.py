"""Cross-exchange report aggregation, clustering and calibration benchmark.

Pure and DB-free. Pins the bar/pair counters, the gap-vs-disagreement split, the
deterministic renderer, the clustering views, the sum-over-sum rate, and the
exact ``bps_diff > tolerance`` benchmark (a sample exactly at the tolerance does
not exceed it).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from app.compare.report import (
    CalibrationRate,
    CoinTimeframeSummary,
    FieldFinding,
    btc_eth_aggregates,
    calibration_exceedance,
    calm_gates_pass,
    evaluate_calm_gate,
    flagged_bar_details,
    format_calm_check,
    october_binance_check,
    render_disagreement_report,
    summarize_comparisons,
    timeframe_aggregates,
)
from app.configs.thresholds import Thresholds, ToleranceSet

VENUES = ("binance", "bybit", "okx")
T0 = datetime(2024, 1, 1, tzinfo=UTC)


def _row(
    exchange: str,
    open_time: datetime,
    o: str = "100",
    h: str = "105",
    low: str = "95",
    c: str = "100",
    instrument: str = "BTC/USDT",
    timeframe: str = "1h",
):
    from app.compare.align import BarRow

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


def _tolerances(close: str = "10", open_: str = "10", high: str = "20", low: str = "20"):
    return ToleranceSet(close=close, open=open_, high=high, low=low)


def _thresholds() -> Thresholds:
    return Thresholds(
        calibrated_at=date(2026, 12, 10),
        git_sha="abc1234",
        completeness_min_pct=Decimal("99"),
        history_min_days=365,
        volume_floor_usdt=Decimal("809257563.72"),
        spread_cap_bps=Decimal("2.07"),
        tolerances={timeframe: _tolerances() for timeframe in ("1h", "4h", "1d")},
    )


def _clean_rows(count: int = 2) -> list:
    rows = []
    for index in range(count):
        open_time = T0.replace(hour=index)
        rows.extend(_row(venue, open_time) for venue in VENUES)
    return rows


def _summary(
    *,
    timeframe: str = "1h",
    compared: int = 1,
    disagreements: int = 0,
    gaps: dict[str, int] | None = None,
    field_pair_checks: dict[str, int] | None = None,
    field_pair_disagreements: dict[str, int] | None = None,
) -> CoinTimeframeSummary:
    return CoinTimeframeSummary(
        instrument="BTC/USDT",
        timeframe=timeframe,
        compared_bars=compared,
        agreements=compared - disagreements,
        disagreements=disagreements,
        gaps=gaps or {venue: 0 for venue in VENUES},
        suspects={venue: 0 for venue in VENUES},
        field_disagreements={field: 0 for field in ("open", "high", "low", "close")},
        field_pair_checks=field_pair_checks
        or {field: 0 for field in ("open", "high", "low", "close")},
        field_pair_disagreements=field_pair_disagreements
        or {field: 0 for field in ("open", "high", "low", "close")},
    )


def _finding(
    field: str = "close",
    suspect: str | None = "okx",
    open_time: datetime = T0,
    timeframe: str = "1h",
):
    return FieldFinding(
        instrument="BTC/USDT",
        timeframe=timeframe,
        open_time=open_time,
        field=field,
        verdict="suspect" if suspect else "ambiguous",
        suspect=suspect,
    )


def _render(**overrides) -> str:
    base = dict(
        generated_at=date(2026, 12, 14),
        git_sha="abc1234",
        fingerprint="reference=aaaaaaaaaaaa universe=bbbbbbbbbbbb thresholds=cccccccccccc",
        calibration_date=date(2026, 12, 10),
        reference_hash="aaaaaaaaaaaa",
        thresholds_hash="cccccccccccc",
        summaries=[_summary()],
        findings=[],
    )
    base.update(overrides)
    return render_disagreement_report(**base)


# --- aggregation ------------------------------------------------------------


def test_clean_window_has_zero_findings_and_agreements_counted():
    summary, findings = summarize_comparisons(_clean_rows(2), "binance", VENUES, _tolerances())
    summary = summary[0]
    assert findings == []
    assert summary.compared_bars == 2
    assert summary.agreements == 2
    assert summary.disagreements == 0


def test_single_shifted_close_flags_exactly_that_venue_and_field():
    rows = _clean_rows(2)
    rows = [
        row._replace(close=Decimal("101.5"))
        if row.exchange == "okx" and row.open_time == T0
        else row
        for row in rows
    ]
    summary, findings = summarize_comparisons(rows, "binance", VENUES, _tolerances())
    summary = summary[0]

    assert len(findings) == 1
    assert findings[0].field == "close"
    assert findings[0].suspect == "okx"
    assert summary.disagreements == 1
    assert summary.agreements == 1


def test_reference_odd_one_out_names_reference_as_suspect():
    rows = _clean_rows(1)
    rows = [row._replace(close=Decimal("98")) if row.exchange == "binance" else row for row in rows]
    _, findings = summarize_comparisons(rows, "binance", VENUES, _tolerances())

    assert len(findings) == 1
    assert findings[0].suspect == "binance"


def test_missing_venue_is_a_gap_not_a_disagreement():
    rows = [row for row in _clean_rows(2) if not (row.exchange == "okx" and row.open_time == T0)]
    summary, findings = summarize_comparisons(rows, "binance", VENUES, _tolerances())
    summary = summary[0]

    assert summary.gaps["okx"] == 1
    assert summary.compared_bars == 1
    assert summary.disagreements == 0
    assert findings == []


def test_two_bad_fields_flag_the_bar_once():
    rows = _clean_rows(1)
    rows = [
        row._replace(high=Decimal("120"), close=Decimal("110")) if row.exchange == "okx" else row
        for row in rows
    ]
    summary, findings = summarize_comparisons(rows, "binance", VENUES, _tolerances())
    summary = summary[0]

    assert {finding.field for finding in findings} == {"high", "close"}
    assert summary.disagreements == 1
    assert summary.field_disagreements["high"] == 1
    assert summary.field_disagreements["close"] == 1


def test_pairwise_counts_cover_every_venue_pair():
    clean_summary, _ = summarize_comparisons(_clean_rows(1), "binance", VENUES, _tolerances())
    clean_summary = clean_summary[0]
    assert clean_summary.field_pair_checks["close"] == 3
    assert clean_summary.field_pair_disagreements["close"] == 0

    rows = [
        row._replace(close=Decimal("110")) if row.exchange == "okx" else row
        for row in _clean_rows(1)
    ]
    shifted, _ = summarize_comparisons(rows, "binance", VENUES, _tolerances())
    shifted = shifted[0]
    # binance-okx and bybit-okx both exceed; binance-bybit agrees.
    assert shifted.field_pair_checks["close"] == 3
    assert shifted.field_pair_disagreements["close"] == 2


# --- calibration benchmark --------------------------------------------------


def test_calibration_exceedance_is_strictly_above_tolerance():
    pairwise = {
        "1h": {"close": [5.0, 10.0, 11.0]},
        "4h": {},
        "1d": {},
    }
    rates = calibration_exceedance(pairwise, _thresholds())
    by_key = {(rate.timeframe, rate.field): rate for rate in rates}

    close = by_key[("1h", "close")]
    assert close.samples == 3
    assert close.exceeded == 1  # 10.0 is exactly at tolerance and does not count
    assert close.fraction == 1 / 3

    empty = by_key[("1h", "high")]
    assert empty.samples == 0
    assert empty.fraction == 0.0


def test_october_check_measures_divergence_without_inventing_a_suspect():
    october_time = datetime(2026, 10, 15, tzinfo=UTC)
    rows = [
        _row("binance", october_time),
        _row("bybit", october_time),
        _row("okx", october_time, c="101"),
        _row("binance", datetime(2026, 11, 1, tzinfo=UTC)),
        _row("bybit", datetime(2026, 11, 1, tzinfo=UTC)),
        _row("okx", datetime(2026, 11, 1, tzinfo=UTC), c="200"),
    ]
    _, findings = summarize_comparisons(rows, "binance", VENUES, _tolerances())
    check = october_binance_check(
        rows,
        findings,
        VENUES,
        {"1h": _tolerances()},
        datetime(2026, 10, 1, tzinfo=UTC),
        datetime(2026, 11, 1, tzinfo=UTC),
    )

    assert check.compared_bars == 1
    assert check.binance_suspect_bars == 0
    assert check.exceeded_pairs == 1  # binance-okx close is over tolerance
    assert check.max_field == "close"
    assert check.max_bps == Decimal("99.00990099009900990099009901")

    text = _render(october=check)
    assert "no single Binance suspect was named" in text
    assert "99.0099 bps" in text


# --- renderer ---------------------------------------------------------------


def test_renderer_contains_stamps_and_keeps_gaps_separate():
    text = _render(summaries=[_summary(gaps={"binance": 2, "bybit": 0, "okx": 0})])
    assert "2026-12-14" in text
    assert "abc1234" in text
    assert "2026-12-10" in text
    assert "aaaaaaaaaaaa" in text
    assert "thresholds_hash: cccccccccccc" in text
    gap_section = text.split("## Gaps (not disagreements)")[1]
    assert "binance" in gap_section
    assert "gap" in gap_section.lower()


def test_renderer_truncates_details_with_an_omission_note():
    findings = [_finding(field=field) for field in ("open", "high", "low", "close")]
    text = _render(findings=findings, max_details=2)
    assert "2 more finding(s) omitted by --max-details 2" in text


def test_empty_input_renders_without_raising():
    text = _render(summaries=[], findings=[])
    assert "Cross-exchange disagreement report — 2026-12-14" in text
    assert "No disagreement was found." in text
    assert "No gaps: every compared bar had all venues present." in text


def test_renderer_is_byte_identical_for_the_same_input():
    assert _render(findings=[_finding()]) == _render(findings=[_finding()])


def test_clustering_lists_the_top_bar_and_day():
    later = T0.replace(hour=1)
    findings = [
        _finding(field="high", open_time=T0),
        _finding(field="close", open_time=T0),
        _finding(field="open", open_time=later),
    ]
    text = _render(findings=findings)
    bars = text.split("### Most-flagged bars")[1].split("### Most-flagged calendar days")[0]
    assert bars.index(T0.isoformat()) < bars.index(later.isoformat())
    days = text.split("### Most-flagged calendar days")[1].split("### Flagged bars by hour")[0]
    assert "2024-01-01" in days
    day_line = next(line for line in days.splitlines() if "2024-01-01" in line)
    assert day_line.strip().endswith("3")


def test_hour_histogram_counts_midnight_separately():
    findings = [
        _finding(open_time=T0),
        _finding(open_time=T0.replace(hour=5)),
        _finding(open_time=T0.replace(hour=5)),
    ]
    text = _render(findings=findings)
    histogram = text.split("### Flagged bars by hour (UTC)")[1].split(
        "### Findings by named venue"
    )[0]
    lines = {
        parts[0]: parts[1]
        for parts in (line.split() for line in histogram.splitlines() if ":" in line)
    }
    assert lines["00:00"] == "1"
    assert lines["05:00"] == "1"


def test_hour_histogram_keeps_timeframes_in_their_own_columns():
    findings = [_finding(open_time=T0), _finding(open_time=T0, timeframe="1d")]
    text = _render(findings=findings)
    histogram = text.split("### Flagged bars by hour (UTC)")[1].split(
        "### Findings by named venue"
    )[0]
    midnight = next(line for line in histogram.splitlines() if line.startswith("00:00")).split()
    assert midnight[1:] == ["1", "0", "1"]  # 1h, 4h, 1d


def test_rate_table_is_sum_over_sum_not_an_average_of_coin_rates():
    first = _summary(compared=100, disagreements=1)
    second = _summary(compared=10, disagreements=10)
    text = _render(summaries=[first, second])
    # 1 + 10 flagged over 100 + 10 compared = 10%, not (1% + 100%) / 2.
    assert "10.0000%" in text


def test_benchmark_table_renders_observed_beside_exact_fraction():
    summary = _summary(
        compared=100,
        field_pair_checks={"open": 300, "high": 300, "low": 300, "close": 300},
        field_pair_disagreements={"open": 0, "high": 0, "low": 0, "close": 3},
    )
    calibration = [
        CalibrationRate(
            timeframe="1h",
            field="close",
            samples=1000,
            exceeded=1,
            fraction=0.001,
        )
    ]
    text = _render(summaries=[summary], calibration=calibration)
    assert "1.0000%" in text  # 3 / 300 observed
    assert "0.1000%" in text  # 1 / 1000 benchmark
    assert "10.00x" in text


# --- D-10(b) amended calm gate (pure, synthetic) ------------------------------
#
# Gate: observed pooled bar rate <= CALM_MARGIN_FACTOR (2) x the
# calibration-implied expected rate, armed only where compared >= 1000.
# The 2x boundary itself passes (only strictly greater fails), matching the
# "observed > 2x expected fails" formulation of the amendment.


def _summary_inst(instrument: str, timeframe: str, compared: int, disagreements: int):
    return CoinTimeframeSummary(
        instrument=instrument,
        timeframe=timeframe,
        compared_bars=compared,
        agreements=compared - disagreements,
        disagreements=disagreements,
        gaps={venue: 0 for venue in VENUES},
        suspects={venue: 0 for venue in VENUES},
        field_disagreements={field: 0 for field in ("open", "high", "low", "close")},
        field_pair_checks={field: 0 for field in ("open", "high", "low", "close")},
        field_pair_disagreements={field: 0 for field in ("open", "high", "low", "close")},
    )


def test_calm_aggregate_is_sum_over_sum_not_mean_of_coin_rates():
    summaries = [
        _summary_inst("BTC/USDT", "1h", 100, 1),
        _summary_inst("ETH/USDT", "1h", 10, 10),
    ]
    # Pooled: 11/110 = 10%. A mean of the per-coin rates would read 50.5%.
    assert timeframe_aggregates(summaries) == {"1h": (11, 110)}


def test_calm_gate_observed_equal_to_expected_passes():
    rows = evaluate_calm_gate(
        {"1h": (860, 100000)},  # expected 0.86%
        {"1h": (860, 100000)},  # observed 0.86%
        timeframes=("1h",),
    )
    assert rows[0].armed is True
    assert rows[0].passed is True
    assert rows[0].threshold_rate == 0.0172
    assert calm_gates_pass(rows) is True


def test_calm_gate_above_double_expected_fails():
    rows = evaluate_calm_gate(
        {"1h": (860, 100000)},
        {"1h": (2000, 100000)},  # 2.0% > 1.72% threshold
        timeframes=("1h",),
    )
    assert rows[0].passed is False
    assert calm_gates_pass(rows) is False


def test_calm_gate_exactly_double_expected_passes():
    rows = evaluate_calm_gate(
        {"1h": (860, 100000)},
        {"1h": (1720, 100000)},  # exactly 2x expected
        timeframes=("1h",),
    )
    assert rows[0].passed is True


def test_calm_gate_unarmed_timeframe_never_gates():
    # 1d over 90 days for 8 coins: 720 compared < 1000, so even a 10% rate is
    # informational only and cannot fail the gate.
    rows = evaluate_calm_gate(
        {"1d": (97, 8748)},
        {"1d": (72, 720)},
        timeframes=("1d",),
    )
    assert rows[0].armed is False
    assert rows[0].passed is None
    assert calm_gates_pass(rows) is True


def test_calm_gate_armed_at_exactly_1000_compared():
    rows = evaluate_calm_gate(
        {"1d": (10, 1000)},
        {"1d": (15, 1000)},  # 1.5% <= 2% threshold, and compared == 1000 arms it
        timeframes=("1d",),
    )
    assert rows[0].armed is True
    assert rows[0].passed is True


def test_btc_eth_aggregates_require_both_coins_in_scope():
    summaries = [
        _summary_inst("BTC/USDT", "1h", 2160, 1),
        _summary_inst("ETH/USDT", "1h", 2160, 2),
        _summary_inst("BTC/USDT", "1d", 90, 1),
    ]
    # 1d has BTC only in these summaries, so it is omitted, not half-pooled.
    assert btc_eth_aggregates(summaries) == {"1h": (3, 4320)}


def test_calm_format_prints_counts_beside_every_percentage():
    summaries = [
        _summary_inst("BTC/USDT", "1h", 2160, 1),
        _summary_inst("ETH/USDT", "1h", 2160, 2),
        _summary_inst("BTC/USDT", "1d", 90, 1),
        _summary_inst("ETH/USDT", "1d", 90, 0),
    ]
    gate_rows = evaluate_calm_gate(
        {"1h": (1808, 210228), "1d": (97, 8748)},
        timeframe_aggregates(summaries),
        timeframes=("1h", "1d"),
    )
    text = format_calm_check(
        window_start=T0,
        window_end=T0.replace(day=2),
        coins=["BTC", "ETH"],
        scope_label="explicit --coins",
        timeframes=("1h", "1d"),
        expected_universe="synthetic test universe",
        gate_rows=gate_rows,
        summaries=summaries,
    )
    # Counts always beside percentages; legacy limit and armed status shown.
    assert "flagged=3 compared=4320 rate=0.0694%" in text
    assert "expected flagged=1808 compared=210228 rate=0.8600%" in text
    assert "legacy_limit=<0.1000%" in text
    assert "ETH ETH/USDT 1h flagged=2 compared=2160 rate=0.0926%" in text
    assert "BTC+ETH 1h flagged=3 compared=4320 rate=0.0694%" in text
    assert "INFORMATIONAL gate not armed: compared=180 < 1000" in text


def test_flagged_bar_details_suspect_vs_reference_and_max_pairwise():
    rows = [
        _row("binance", T0, instrument="BTC/USDT", timeframe="1d"),
        _row("bybit", T0, instrument="BTC/USDT", timeframe="1d"),
        _row("okx", T0, c="101.5", instrument="BTC/USDT", timeframe="1d"),
    ]
    _, findings = summarize_comparisons(rows, "binance", VENUES, _tolerances())
    details = flagged_bar_details(rows, findings, "binance", VENUES)
    assert len(details) == 1
    detail = details[0]
    assert detail.field == "close"
    assert detail.suspect == "okx"
    # |101.5 - 100| / 101.5 * 10000, and the same pair is the max pair.
    assert detail.suspect_vs_reference_bps == Decimal("147.7832512315270935960591133")
    assert detail.max_pairwise_bps == detail.suspect_vs_reference_bps


def test_flagged_bar_details_suspect_is_reference_uses_max_pairwise():
    rows = [
        _row("binance", T0, c="98", instrument="BTC/USDT", timeframe="1d"),
        _row("bybit", T0, instrument="BTC/USDT", timeframe="1d"),
        _row("okx", T0, instrument="BTC/USDT", timeframe="1d"),
    ]
    _, findings = summarize_comparisons(rows, "binance", VENUES, _tolerances())
    details = flagged_bar_details(rows, findings, "binance", VENUES)
    assert len(details) == 1
    detail = details[0]
    assert detail.suspect == "binance"  # the reference itself is odd one out
    assert detail.suspect_vs_reference_bps == Decimal(0)  # self-comparison
    assert detail.max_pairwise_bps == Decimal("200")  # |98-100|/100*10000
