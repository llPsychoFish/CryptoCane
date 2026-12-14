"""Cross-exchange disagreement aggregation and the dated report (D-09, D-10, D-13).

This module is read-only with respect to prices: it groups stored bars, asks the
pure comparator to classify each bar, counts outcomes, and renders the evidence.
It never blends or invents a price, and it never decides a tolerance —
every threshold comes from the committed :class:`~app.configs.thresholds.Thresholds`.

Two counters exist side by side on purpose:

* **bar level** — ``agreements`` / ``disagreements`` counts each aligned bar once,
  for the human-facing flag rate;
* **pair level** — ``field_pair_checks`` / ``field_pair_disagreements`` counts
  every venue pair per field, which is the same quantity the tolerance
  calibration measured. Comparing the pair-level rate with
  :func:`calibration_exceedance` answers "does the comparator flag at the rate
  the frozen tolerances imply?" without inventing an expected number.

A gap is classified before any price maths and is never a disagreement. A report
is written through the shared never-overwrite writer, so prior evidence survives.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from itertools import combinations

from sqlalchemy import text

from app.compare.align import AlignedBar, BarRow, align_rows, classify_availability
from app.compare.tolerances import bps_diff, compare_bar
from app.configs.thresholds import Thresholds, ToleranceSet
from app.screener.tables import format_table

__all__ = [
    "CALM_MARGIN_FACTOR",
    "CALM_MIN_COMPARED_BARS",
    "LEGACY_CALM_RATE_LIMIT",
    "CalibrationRate",
    "CalmGateRow",
    "CoinTimeframeSummary",
    "FieldFinding",
    "FlaggedBarDetail",
    "OctoberCheck",
    "btc_eth_aggregates",
    "calibration_exceedance",
    "calm_gates_pass",
    "evaluate_calm_gate",
    "flagged_bar_details",
    "format_calm_check",
    "load_comparison_rows",
    "october_binance_check",
    "render_disagreement_report",
    "summarize_comparisons",
    "timeframe_aggregates",
]

FIELDS: tuple[str, ...] = ("open", "high", "low", "close")
_FIELD_INDEX = {field: index for index, field in enumerate(FIELDS)}
_TIMEFRAMES: tuple[str, ...] = ("1h", "4h", "1d")

# --- D-10(b) calm-window acceptance constants (amended 2026-12-14) -----------
# These are acceptance constants for the calm-window gate only; they are NOT
# price tolerances (those come exclusively from the committed thresholds).
#
# LEGACY_CALM_RATE_LIMIT is the original D-10(b) bar: below 0.1% of compared
# bars flagged. It is retained for display ("shown for record") after the
# human amendment replaced it as the gate: a bar flags when ANY of the four
# fields exceeds its frozen tolerance, and the per-field tolerances were
# calibrated at different exceedance rates (high/low looser by design), so
# the bar-level union rate implied by the calibration itself is well above
# 0.1%. The amended gate therefore compares the observed calm-window rate
# with CALM_MARGIN_FACTOR x the calibration-implied bar rate (computed live
# from stored rows, never hard-coded). The factor 2 follows the 02-07
# tripwire-2 precedent (observed pairwise rate within a modest factor,
# default 2x either way, of the exact calibration benchmark).
LEGACY_CALM_RATE_LIMIT = 0.001  # 0.1% — original D-10(b) limit, record only
CALM_MARGIN_FACTOR = 2.0
# Armed-gate rule: a timeframe gates only where the observed compared-bar
# count reaches this many bars. Below it the smallest non-zero rate is one
# bar over a tiny denominator (at n=180 the 0.1% legacy limit allows 0.18
# bars), so the row is informational and never decides the exit code.
CALM_MIN_COMPARED_BARS = 1000


@dataclass(frozen=True)
class FieldFinding:
    """One non-agree field at one bar, with a named suspect when the tiebreak found one."""

    instrument: str
    timeframe: str
    open_time: datetime
    field: str
    verdict: str
    suspect: str | None


@dataclass(frozen=True)
class CoinTimeframeSummary:
    """One coin/timeframe's compared-bar and per-field tallies."""

    instrument: str
    timeframe: str
    compared_bars: int
    agreements: int
    disagreements: int
    gaps: dict[str, int]
    suspects: dict[str, int]
    field_disagreements: dict[str, int]
    field_pair_checks: dict[str, int]
    field_pair_disagreements: dict[str, int]


@dataclass(frozen=True)
class CalibrationRate:
    """The exact fraction of calibration samples that exceed a frozen tolerance."""

    timeframe: str
    field: str
    samples: int
    exceeded: int
    fraction: float


@dataclass(frozen=True)
class CalmGateRow:
    """One timeframe's expected-vs-observed calm-gate verdict.

    ``passed`` is ``True``/``False`` only when the gate is armed
    (``observed_compared >= CALM_MIN_COMPARED_BARS``); an unarmed row carries
    ``passed=None`` and never decides the exit code.
    """

    timeframe: str
    expected_flagged: int
    expected_compared: int
    expected_rate: float
    observed_flagged: int
    observed_compared: int
    observed_rate: float
    threshold_rate: float  # expected_rate * CALM_MARGIN_FACTOR
    armed: bool
    passed: bool | None


@dataclass(frozen=True)
class FlaggedBarDetail:
    """One flagged field at one bar, with measured divergence magnitudes.

    ``suspect_vs_reference_bps`` is ``bps_diff`` between the suspect venue and
    the committed reference for that field (``None`` when no suspect was
    named; ``0`` by construction when the suspect *is* the reference, in
    which case ``max_pairwise_bps`` is the operative magnitude).
    """

    instrument: str
    timeframe: str
    open_time: datetime
    field: str
    verdict: str
    suspect: str | None
    reference: str
    suspect_vs_reference_bps: Decimal | None
    max_pairwise_bps: Decimal


@dataclass(frozen=True)
class OctoberCheck:
    """What Binance's stored OHLC did in the documented October 2026 window."""

    window_start: datetime
    window_end: datetime
    compared_bars: int
    binance_suspect_bars: int
    exceeded_pairs: int
    max_bps: Decimal | None
    max_field: str | None
    max_open_time: datetime | None


async def load_comparison_rows(
    engine,
    instrument: str,
    timeframe: str,
    since: datetime | None = None,
    until: datetime | None = None,
) -> list[BarRow]:
    """Read one coin/timeframe's stored OHLC rows, parameter-bound, oldest first.

    ``since`` is inclusive and ``until`` is exclusive so a run window can be
    chained without double-counting a boundary bar. Volume is deliberately not
    selected: it is counted differently per exchange and is never compared.
    """
    sql = [
        "SELECT exchange, instrument, timeframe, open_time, open, high, low, close",
        "FROM public.candles",
        "WHERE instrument = :instrument AND timeframe = :timeframe",
    ]
    params: dict[str, object] = {"instrument": instrument, "timeframe": timeframe}
    if since is not None:
        sql.append("AND open_time >= :since")
        params["since"] = since
    if until is not None:
        sql.append("AND open_time < :until")
        params["until"] = until
    sql.append("ORDER BY open_time")

    async with engine.connect() as conn:
        result = await conn.execute(text("\n".join(sql)), params)
        return [BarRow(*row) for row in result.all()]


def _pairwise_field_counts(
    bar: AlignedBar, venues: tuple[str, ...], tolerances: ToleranceSet
) -> tuple[dict[str, int], dict[str, int]]:
    """Count checked and over-tolerance venue pairs per field for one bar."""
    checks = {field: 0 for field in FIELDS}
    disagreements = {field: 0 for field in FIELDS}
    present = sorted(venue for venue in venues if venue in bar.prices)
    for field in FIELDS:
        index = _FIELD_INDEX[field]
        tolerance = getattr(tolerances, field)
        for left, right in combinations(present, 2):
            checks[field] += 1
            if bps_diff(bar.prices[left][index], bar.prices[right][index]) > tolerance:
                disagreements[field] += 1
    return checks, disagreements


def summarize_comparisons(
    rows: list[BarRow],
    reference: str,
    venues: tuple[str, ...],
    tolerances: ToleranceSet,
) -> tuple[list[CoinTimeframeSummary], list[FieldFinding]]:
    """Aggregate stored rows into one summary per (instrument, timeframe) plus findings.

    Rows are grouped by ``(instrument, timeframe)`` and aligned on the exact
    ``open_time``. A bar missing any venue is a gap for that venue and is never
    compared; only fully present bars are classified. Findings are returned in a
    deterministic order (timeframe, open_time, instrument, field).
    """
    grouped: dict[tuple[str, str], list[BarRow]] = {}
    for row in rows:
        grouped.setdefault((row.instrument, row.timeframe), []).append(row)

    summaries: list[CoinTimeframeSummary] = []
    findings: list[FieldFinding] = []

    for instrument, timeframe in sorted(grouped):
        aligned = align_rows(grouped[(instrument, timeframe)], venues)
        compared = agreements = disagreements = 0
        gaps: Counter[str] = Counter()
        suspects: Counter[str] = Counter()
        field_disagreements: Counter[str] = Counter()
        pair_checks: Counter[str] = Counter()
        pair_disagreements: Counter[str] = Counter()

        for bar in aligned:
            missing = classify_availability(bar, venues)
            if missing:
                gaps.update(missing)
                continue

            compared += 1
            checks, pair_diff = _pairwise_field_counts(bar, venues, tolerances)
            for field in FIELDS:
                pair_checks[field] += checks[field]
                pair_disagreements[field] += pair_diff[field]

            flagged = False
            for verdict in compare_bar(bar, reference, tolerances, venues):
                if verdict.verdict == "agree":
                    continue
                flagged = True
                field_disagreements[verdict.field] += 1
                if verdict.suspect is not None:
                    suspects[verdict.suspect] += 1
                findings.append(
                    FieldFinding(
                        instrument=instrument,
                        timeframe=timeframe,
                        open_time=bar.open_time,
                        field=verdict.field,
                        verdict=verdict.verdict,
                        suspect=verdict.suspect,
                    )
                )
            if flagged:
                disagreements += 1
            else:
                agreements += 1

        summaries.append(
            CoinTimeframeSummary(
                instrument=instrument,
                timeframe=timeframe,
                compared_bars=compared,
                agreements=agreements,
                disagreements=disagreements,
                gaps={venue: gaps.get(venue, 0) for venue in venues},
                suspects={venue: suspects.get(venue, 0) for venue in venues},
                field_disagreements={field: field_disagreements[field] for field in FIELDS},
                field_pair_checks={field: pair_checks[field] for field in FIELDS},
                field_pair_disagreements={field: pair_disagreements[field] for field in FIELDS},
            )
        )

    findings.sort(key=lambda item: (item.timeframe, item.open_time, item.instrument, item.field))
    return summaries, findings


def timeframe_aggregates(
    summaries: Sequence[CoinTimeframeSummary],
) -> dict[str, tuple[int, int]]:
    """Sum ``(flagged, compared)`` per timeframe — pooling is sum over sum.

    Pooling must never be a mean of per-coin rates: a coin with 90 daily bars
    and a coin with 2160 hourly bars would otherwise weigh equally, and one
    flagged daily bar would read as 1.1% for its coin while vanishing in the
    pooled denominator. Counts are summed first, rates derived after.
    """
    aggregates: dict[str, tuple[int, int]] = {}
    for item in summaries:
        flagged, compared = aggregates.get(item.timeframe, (0, 0))
        aggregates[item.timeframe] = (
            flagged + item.disagreements,
            compared + item.compared_bars,
        )
    return aggregates


def btc_eth_aggregates(
    summaries: Sequence[CoinTimeframeSummary],
) -> dict[str, tuple[int, int]]:
    """BTC+ETH subset aggregates per timeframe, only where both are in scope.

    Derived from the observed summaries already computed for the run scope —
    no extra reads. A timeframe appears only when both ``BTC/USDT`` and
    ``ETH/USDT`` summaries are present for it.
    """
    aggregates: dict[str, tuple[int, int]] = {}
    present: dict[str, set[str]] = {}
    for item in summaries:
        if item.instrument not in ("BTC/USDT", "ETH/USDT"):
            continue
        present.setdefault(item.timeframe, set()).add(item.instrument)
        flagged, compared = aggregates.get(item.timeframe, (0, 0))
        aggregates[item.timeframe] = (
            flagged + item.disagreements,
            compared + item.compared_bars,
        )
    return {
        timeframe: totals
        for timeframe, totals in aggregates.items()
        if present.get(timeframe) == {"BTC/USDT", "ETH/USDT"}
    }


def evaluate_calm_gate(
    expected: Mapping[str, tuple[int, int]],
    observed: Mapping[str, tuple[int, int]],
    *,
    timeframes: Sequence[str] | None = None,
) -> list[CalmGateRow]:
    """Decide the amended D-10(b) gate per timeframe from pooled counts.

    ``expected`` and ``observed`` map timeframe -> ``(flagged, compared)``
    pooled sum/sum counts (see :func:`timeframe_aggregates`). The threshold
    is ``expected_rate * CALM_MARGIN_FACTOR``; an armed timeframe passes when
    ``observed_rate <= threshold``. A timeframe is armed only where the
    observed compared count reaches ``CALM_MIN_COMPARED_BARS`` — unarmed rows
    are informational (``passed=None``) and never gate.
    """
    if timeframes is None:
        ordered = [tf for tf in _TIMEFRAMES if tf in observed]
        ordered += sorted(set(observed) - set(_TIMEFRAMES))
    else:
        ordered = list(timeframes)

    rows: list[CalmGateRow] = []
    for timeframe in ordered:
        exp_flagged, exp_compared = expected.get(timeframe, (0, 0))
        obs_flagged, obs_compared = observed.get(timeframe, (0, 0))
        expected_rate = exp_flagged / exp_compared if exp_compared else 0.0
        observed_rate = obs_flagged / obs_compared if obs_compared else 0.0
        threshold = expected_rate * CALM_MARGIN_FACTOR
        armed = obs_compared >= CALM_MIN_COMPARED_BARS
        rows.append(
            CalmGateRow(
                timeframe=timeframe,
                expected_flagged=exp_flagged,
                expected_compared=exp_compared,
                expected_rate=expected_rate,
                observed_flagged=obs_flagged,
                observed_compared=obs_compared,
                observed_rate=observed_rate,
                threshold_rate=threshold,
                armed=armed,
                passed=(observed_rate <= threshold) if armed else None,
            )
        )
    return rows


def calm_gates_pass(rows: Sequence[CalmGateRow]) -> bool:
    """True when no armed timeframe failed (informational rows never fail)."""
    return all(row.passed is not False for row in rows)


def flagged_bar_details(
    rows: Sequence[BarRow],
    findings: Sequence[FieldFinding],
    reference: str,
    venues: tuple[str, ...],
) -> list[FlaggedBarDetail]:
    """Attach measured bps magnitudes to findings via the aligned bars.

    ``suspect_vs_reference_bps`` is ``bps_diff`` between the suspect venue and
    the committed reference for the finding's field (``None`` when no suspect
    was named; ``0`` by construction when the suspect is the reference).
    ``max_pairwise_bps`` is the largest pairwise ``bps_diff`` for that field
    at that bar — the operative magnitude in the suspect-is-reference case.
    """
    bars = {
        (bar.instrument, bar.timeframe, bar.open_time): bar
        for bar in align_rows(list(rows), venues)
    }
    details: list[FlaggedBarDetail] = []
    for finding in findings:
        bar = bars.get((finding.instrument, finding.timeframe, finding.open_time))
        if bar is None:
            continue
        index = _FIELD_INDEX[finding.field]
        present = sorted(venue for venue in venues if venue in bar.prices)
        max_pairwise = Decimal(0)
        for left, right in combinations(present, 2):
            diff = bps_diff(bar.prices[left][index], bar.prices[right][index])
            if diff > max_pairwise:
                max_pairwise = diff
        if (
            finding.suspect is not None
            and finding.suspect in bar.prices
            and reference in bar.prices
        ):
            suspect_vs_reference: Decimal | None = bps_diff(
                bar.prices[finding.suspect][index], bar.prices[reference][index]
            )
        else:
            suspect_vs_reference = None
        details.append(
            FlaggedBarDetail(
                instrument=finding.instrument,
                timeframe=finding.timeframe,
                open_time=finding.open_time,
                field=finding.field,
                verdict=finding.verdict,
                suspect=finding.suspect,
                reference=reference,
                suspect_vs_reference_bps=suspect_vs_reference,
                max_pairwise_bps=max_pairwise,
            )
        )
    details.sort(key=lambda d: (d.open_time, d.instrument, d.timeframe, d.field))
    return details


def format_calm_check(
    *,
    window_start: datetime,
    window_end: datetime,
    coins: Sequence[str],
    scope_label: str,
    timeframes: Sequence[str],
    expected_universe: str,
    gate_rows: Sequence[CalmGateRow],
    summaries: Sequence[CoinTimeframeSummary],
    flagged_1d: Sequence[FlaggedBarDetail] = (),
    skipped: Sequence[str] = (),
    fingerprint: str = "",
) -> str:
    """Render the read-only calm-check output.

    Every percentage is printed with its flagged and compared counts beside
    it — never a percentage alone — because at small denominators one bar
    moves the rate by more than the legacy limit (2/2160 passes the legacy
    0.1% bar; 3/2160 fails it).
    """
    lines: list[str] = [
        "compare --check-calm (D-10(b) amended calm-window gate, read-only)",
        f"window: {window_start.isoformat()} .. {window_end.isoformat()}"
        " (until exclusive)",
        f"coins (observed scope): {','.join(coins)} [{scope_label}]",
        f"timeframes: {','.join(timeframes)}",
        f"expected (calibration) universe: {expected_universe}",
    ]
    if fingerprint:
        lines.append(f"config_fingerprint: {fingerprint}")
    lines += [
        f"legacy_limit=<{_pct(LEGACY_CALM_RATE_LIMIT)}"
        f" (original D-10(b) 0.1% bar, shown for record; amended gate below)",
        f"amended_gate: observed_rate <= expected_rate x {CALM_MARGIN_FACTOR:g},"
        f" armed only where compared >= {CALM_MIN_COMPARED_BARS}",
        "",
        "gate by timeframe:",
    ]
    for row in gate_rows:
        if row.armed:
            verdict = "PASS" if row.passed else "FAIL"
            status = f"armed verdict={verdict}"
        else:
            status = (
                f"INFORMATIONAL gate not armed: compared={row.observed_compared}"
                f" < {CALM_MIN_COMPARED_BARS}"
            )
        lines.append(
            f"{row.timeframe} {status}"
            f" flagged={row.observed_flagged} compared={row.observed_compared}"
            f" rate={_pct(row.observed_rate)}"
            f" threshold={_pct(row.threshold_rate)}"
            f" (expected flagged={row.expected_flagged}"
            f" compared={row.expected_compared} rate={_pct(row.expected_rate)}"
            f" x{CALM_MARGIN_FACTOR:g})"
            f" legacy_limit=<{_pct(LEGACY_CALM_RATE_LIMIT)}"
        )
    lines.append(
        "overall: PASS (all armed gates pass)"
        if calm_gates_pass(gate_rows)
        else "overall: FAIL (an armed gate exceeded its amended threshold)"
    )
    lines += ["", "observed by coin:"]
    for item in sorted(summaries, key=lambda s: (s.instrument, s.timeframe)):
        coin = item.instrument.split("/")[0]
        rate = item.disagreements / item.compared_bars if item.compared_bars else 0.0
        suspect_text = ",".join(
            f"{venue}:{count}" for venue, count in item.suspects.items() if count
        ) or "-"
        field_text = ",".join(
            f"{field}:{count}" for field, count in item.field_disagreements.items() if count
        ) or "-"
        gap_total = sum(item.gaps.values())
        lines.append(
            f"{coin} {item.instrument} {item.timeframe}"
            f" flagged={item.disagreements} compared={item.compared_bars}"
            f" rate={_pct(rate)} gaps={gap_total}"
            f" suspects={suspect_text} fields={field_text}"
        )

    lines += [
        "",
        "BTC+ETH informational (subset of the observed scope; printed only"
        " where both BTC and ETH are in scope):",
    ]
    subset = btc_eth_aggregates(summaries)
    subset_lines = [
        f"BTC+ETH {timeframe} flagged={subset[timeframe][0]}"
        f" compared={subset[timeframe][1]}"
        f" rate={_pct(subset[timeframe][0] / subset[timeframe][1] if subset[timeframe][1] else 0.0)}"
        f" legacy_limit=<{_pct(LEGACY_CALM_RATE_LIMIT)}"
        for timeframe in timeframes
        if timeframe in subset
    ]
    lines += subset_lines or [
        "BTC+ETH informational: skipped (BTC and ETH not both in scope)"
    ]

    grouped: dict[tuple[str, datetime], list[FlaggedBarDetail]] = {}
    for detail in flagged_1d:
        grouped.setdefault((detail.instrument, detail.open_time), []).append(detail)
    lines += [
        "",
        f"flagged 1d bars in observed scope ({len(grouped)} bars):",
        "magnitude: suspect_vs_reference is bps_diff(suspect, reference) for"
        " the field; max_pairwise is the largest pairwise bps_diff for that"
        " field at that bar (operative when suspect is the reference).",
    ]
    if not grouped:
        lines.append("none")
    else:
        for (instrument, open_time), items in sorted(grouped.items()):
            suspects = sorted({item.suspect for item in items if item.suspect is not None})
            references = sorted({item.reference for item in items})
            field_parts = []
            for item in items:
                vs_ref = (
                    f"{item.suspect_vs_reference_bps:.4f}"
                    if item.suspect_vs_reference_bps is not None
                    else "n/a"
                )
                field_parts.append(
                    f"{item.field}(suspect_vs_reference={vs_ref} bps,"
                    f" max_pairwise={item.max_pairwise_bps:.4f} bps)"
                )
            lines.append(
                f"- {instrument} {open_time.isoformat()}"
                f" suspect={','.join(suspects) if suspects else 'no-blame'}"
                f" reference={','.join(references)}"
                f" fields: {', '.join(field_parts)}"
            )

    for note in skipped:
        lines.append(f"skipped — {note}")
    lines += [
        "",
        "check-calm: read-only check; no report file written"
        " (check mode never writes, with or without --no-write)",
    ]
    return "\n".join(lines)


def calibration_exceedance(
    pairwise_bps: Mapping[str, Mapping[str, Sequence[float]]],
    thresholds: Thresholds,
) -> list[CalibrationRate]:
    """Count, per timeframe/field, calibration samples strictly above tolerance.

    The comparison is the exact one :func:`~app.compare.tolerances.classify_prices`
    uses — ``bps_diff > tolerance`` — so a sample exactly at the frozen
    tolerance does **not** exceed it. The returned fraction is the benchmark the
    observed pair-level disagreement rate is checked against; nothing here
    assumes an expected percentage.
    """
    rates: list[CalibrationRate] = []
    for timeframe in _TIMEFRAMES:
        tolerances = thresholds.tolerances[timeframe]
        samples_by_field = pairwise_bps.get(timeframe) or {}
        for field in FIELDS:
            samples = samples_by_field.get(field) or []
            tolerance = float(getattr(tolerances, field))
            exceeded = sum(1 for sample in samples if float(sample) > tolerance)
            fraction = exceeded / len(samples) if samples else 0.0
            rates.append(
                CalibrationRate(
                    timeframe=timeframe,
                    field=field,
                    samples=len(samples),
                    exceeded=exceeded,
                    fraction=fraction,
                )
            )
    return rates


def october_binance_check(
    rows: Sequence[BarRow],
    findings: Sequence[FieldFinding],
    venues: tuple[str, ...],
    tolerances_by_timeframe: Mapping[str, ToleranceSet],
    window_start: datetime,
    window_end: datetime,
) -> OctoberCheck:
    """Measure Binance's divergence in a window and count bars blaming it.

    ``window_start`` is inclusive and ``window_end`` exclusive. The maximum is a
    real measured ``bps_diff`` against another venue (never an assumption); an
    ``exceeded_pairs`` count is reported separately so "no suspect named" is not
    confused with "stayed within tolerance".
    """
    in_window = [row for row in rows if window_start <= row.open_time < window_end]
    blamed = {
        (finding.instrument, finding.timeframe, finding.open_time)
        for finding in findings
        if finding.suspect == "binance" and window_start <= finding.open_time < window_end
    }

    compared = 0
    exceeded_pairs = 0
    max_bps: Decimal | None = None
    max_field: str | None = None
    max_open_time: datetime | None = None

    for bar in align_rows(list(in_window), venues):
        if "binance" not in bar.prices or len(bar.prices) < 2:
            continue
        compared += 1
        tolerances = tolerances_by_timeframe[bar.timeframe]
        others = sorted(venue for venue in bar.prices if venue != "binance")
        for field in FIELDS:
            index = _FIELD_INDEX[field]
            tolerance = getattr(tolerances, field)
            for other in others:
                diff = bps_diff(bar.prices["binance"][index], bar.prices[other][index])
                if max_bps is None or diff > max_bps:
                    max_bps = diff
                    max_field = field
                    max_open_time = bar.open_time
                if diff > tolerance:
                    exceeded_pairs += 1

    return OctoberCheck(
        window_start=window_start,
        window_end=window_end,
        compared_bars=compared,
        binance_suspect_bars=len(blamed),
        exceeded_pairs=exceeded_pairs,
        max_bps=max_bps,
        max_field=max_field,
        max_open_time=max_open_time,
    )


def _pct(value: float) -> str:
    return f"{value * 100:.4f}%"


def _ratio(observed: float, benchmark: float) -> str:
    if benchmark == 0:
        return "n/a"
    return f"{observed / benchmark:.2f}x"


def _rate_rows(
    summaries: Sequence[CoinTimeframeSummary],
    calibration: Sequence[CalibrationRate] | None,
) -> list[list[str]]:
    benchmark_totals: dict[str, tuple[int, int]] = {}
    if calibration is not None:
        for rate in calibration:
            exceeded, samples = benchmark_totals.get(rate.timeframe, (0, 0))
            benchmark_totals[rate.timeframe] = (
                exceeded + rate.exceeded,
                samples + rate.samples,
            )

    rows: list[list[str]] = []
    for timeframe in _TIMEFRAMES:
        selected = [item for item in summaries if item.timeframe == timeframe]
        flagged = sum(item.disagreements for item in selected)
        compared = sum(item.compared_bars for item in selected)
        checks = sum(item.field_pair_checks[field] for item in selected for field in FIELDS)
        over = sum(item.field_pair_disagreements[field] for item in selected for field in FIELDS)
        bar_rate = flagged / compared if compared else 0.0
        pair_rate = over / checks if checks else 0.0
        exceeded, samples = benchmark_totals.get(timeframe, (0, 0))
        benchmark = exceeded / samples if samples else 0.0
        rows.append(
            [
                timeframe,
                str(flagged),
                str(compared),
                _pct(bar_rate),
                _pct(pair_rate),
                _pct(benchmark) if calibration is not None else "n/a",
                _ratio(pair_rate, benchmark) if calibration is not None else "n/a",
            ]
        )
    return rows


def _benchmark_rows(
    summaries: Sequence[CoinTimeframeSummary],
    calibration: Sequence[CalibrationRate] | None,
) -> list[list[str]]:
    lookup = (
        {(rate.timeframe, rate.field): rate for rate in calibration}
        if calibration is not None
        else {}
    )
    rows: list[list[str]] = []
    for timeframe in _TIMEFRAMES:
        selected = [item for item in summaries if item.timeframe == timeframe]
        for field in FIELDS:
            checks = sum(item.field_pair_checks[field] for item in selected)
            disagreements = sum(item.field_pair_disagreements[field] for item in selected)
            observed = disagreements / checks if checks else 0.0
            benchmark = lookup.get((timeframe, field))
            rows.append(
                [
                    timeframe,
                    field,
                    str(checks),
                    str(disagreements),
                    _pct(observed),
                    _pct(benchmark.fraction) if benchmark is not None else "n/a",
                    _ratio(observed, benchmark.fraction) if benchmark is not None else "n/a",
                ]
            )
    return rows


def _bar_rows(findings: Sequence[FieldFinding], top: int) -> list[list[str]]:
    grouped: dict[tuple[str, str, datetime], list[FieldFinding]] = {}
    for finding in findings:
        key = (finding.instrument, finding.timeframe, finding.open_time)
        grouped.setdefault(key, []).append(finding)

    ordered = sorted(
        grouped.items(),
        key=lambda item: (-len(item[1]), item[0][2], item[0][0], item[0][1]),
    )
    rows: list[list[str]] = []
    for rank, ((instrument, timeframe, open_time), items) in enumerate(ordered[:top], start=1):
        suspects = sorted({item.suspect for item in items if item.suspect is not None})
        fields = sorted({item.field for item in items})
        rows.append(
            [
                str(rank),
                open_time.isoformat(),
                instrument,
                timeframe,
                str(len(items)),
                ",".join(suspects) if suspects else "no-blame",
                ",".join(fields),
            ]
        )
    return rows


def _day_rows(findings: Sequence[FieldFinding], top: int) -> list[list[str]]:
    counts: Counter[date] = Counter(finding.open_time.date() for finding in findings)
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [
        [str(rank), day.isoformat(), str(count)]
        for rank, (day, count) in enumerate(ordered[:top], start=1)
    ]


def _hour_rows(findings: Sequence[FieldFinding]) -> list[list[str]]:
    bars_by_hour: dict[str, dict[int, set[tuple[str, datetime]]]] = {
        timeframe: {hour: set() for hour in range(24)} for timeframe in _TIMEFRAMES
    }
    for finding in findings:
        if finding.timeframe not in bars_by_hour:
            continue
        bars_by_hour[finding.timeframe][finding.open_time.hour].add(
            (finding.instrument, finding.open_time)
        )
    return [
        [
            f"{hour:02d}:00",
            *[str(len(bars_by_hour[timeframe][hour])) for timeframe in _TIMEFRAMES],
        ]
        for hour in range(24)
    ]


def _venue_rows(findings: Sequence[FieldFinding]) -> list[list[str]]:
    counts: Counter[tuple[str, str]] = Counter(
        (finding.suspect or "no-blame", finding.timeframe) for finding in findings
    )
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [[venue, timeframe, str(count)] for (venue, timeframe), count in ordered]


def _summary_rows(summaries: Sequence[CoinTimeframeSummary]) -> list[list[str]]:
    rows: list[list[str]] = []
    for item in sorted(summaries, key=lambda s: (s.instrument, s.timeframe)):
        gap_total = sum(item.gaps.values())
        suspect_text = ",".join(
            f"{venue}:{count}" for venue, count in item.suspects.items() if count
        )
        field_text = ",".join(
            f"{field}:{count}" for field, count in item.field_disagreements.items() if count
        )
        rows.append(
            [
                item.instrument,
                item.timeframe,
                str(item.compared_bars),
                str(item.agreements),
                str(item.disagreements),
                str(gap_total),
                suspect_text or "-",
                field_text or "-",
            ]
        )
    return rows


def _detail_order(findings: Sequence[FieldFinding]) -> list[FieldFinding]:
    """Order details by how many fields a bar flags, then chronologically."""
    counts = Counter(
        (finding.instrument, finding.timeframe, finding.open_time) for finding in findings
    )
    return sorted(
        findings,
        key=lambda finding: (
            -counts[(finding.instrument, finding.timeframe, finding.open_time)],
            finding.open_time,
            finding.instrument,
            finding.timeframe,
            finding.field,
        ),
    )


def _gap_rows(summaries: Sequence[CoinTimeframeSummary]) -> list[list[str]]:
    rows: list[list[str]] = []
    for item in sorted(summaries, key=lambda s: (s.instrument, s.timeframe)):
        for venue, count in item.gaps.items():
            if count:
                rows.append([item.instrument, item.timeframe, venue, str(count)])
    return rows


def _october_lines(october: OctoberCheck | None) -> list[str]:
    if october is None:
        return ["October 2026 window: not computed for this run."]
    lines = [
        f"- window: {october.window_start.isoformat()} .. {october.window_end.isoformat()}"
        " (end exclusive)",
        f"- compared bars (Binance + at least one other venue): {october.compared_bars}",
        f"- bars naming Binance as suspect: {october.binance_suspect_bars}",
        f"- Binance venue pairs over tolerance: {october.exceeded_pairs}",
    ]
    if october.max_bps is None:
        lines.append("- maximum Binance divergence: n/a (no Binance bar with another venue)")
    else:
        lines.append(
            f"- maximum Binance divergence: {october.max_bps:.4f} bps on "
            f"`{october.max_field}` at {october.max_open_time.isoformat()}"
        )
    if october.binance_suspect_bars:
        lines.append("- finding: Binance is named as the odd venue out in this window.")
    elif october.exceeded_pairs == 0:
        lines.append(
            "- finding: no Binance suspect; the measured divergence stayed within the "
            "frozen tolerance, so the stored data shows no divergence here."
        )
    else:
        lines.append(
            "- finding: no single Binance suspect was named, but at least one Binance "
            "pair exceeded tolerance without a unique blame; the divergence is real "
            "and is reported as measured."
        )
    return lines


def render_disagreement_report(
    *,
    generated_at: date,
    git_sha: str,
    fingerprint: str,
    calibration_date: date,
    reference_hash: str,
    thresholds_hash: str,
    summaries: Sequence[CoinTimeframeSummary],
    findings: Sequence[FieldFinding],
    calibration: Sequence[CalibrationRate] | None = None,
    october: OctoberCheck | None = None,
    max_details: int = 100,
    top: int = 10,
) -> str:
    """Render the deterministic, stamped disagreement report (Markdown).

    No wall clock beyond ``generated_at``; every table is stably sorted. The gap
    section never mixes with the disagreement section, and the details list is
    capped at ``max_details`` with an explicit omission note.
    """
    lines: list[str] = [
        f"# Cross-exchange disagreement report — {generated_at.isoformat()}",
        "",
        "> Every number below is derived from stored candles (`public.candles`) and the",
        "> committed config. Volume is never compared; a gap is missing data, never a",
        "> price disagreement.",
        "",
        "## Stamps",
        "",
        f"- generated_at: {generated_at.isoformat()}",
        f"- git_sha: {git_sha}",
        f"- thresholds_calibrated_at: {calibration_date.isoformat()}",
        f"- reference_hash: {reference_hash}",
        f"- thresholds_hash: {thresholds_hash}",
        f"- config_fingerprint: {fingerprint}",
        "",
        "## Summary (per coin and timeframe)",
        "",
        "```",
        format_table(
            [
                "coin",
                "tf",
                "compared",
                "agree",
                "flagged",
                "gaps",
                "suspects",
                "fields",
            ],
            _summary_rows(summaries),
            ["l", "l", "r", "r", "r", "r", "l", "l"],
        ),
        "```",
        "",
        "## Flag rate per timeframe",
        "",
        "```",
        format_table(
            [
                "timeframe",
                "flagged",
                "compared",
                "bar rate",
                "pair rate",
                "pair benchmark",
                "ratio",
            ],
            _rate_rows(summaries, calibration),
            ["l", "r", "r", "r", "r", "r", "r"],
        ),
        "```",
        "",
        "Rough per-pair band: ~0.1%-0.5% (secondary). `pair rate` is the exact",
        "like-for-like observed fraction, `pair benchmark` is the calibration",
        "exceedance fraction, and `ratio` is observed/benchmark.",
        "",
        "A bar is flagged when **any** field's venue pair disagrees, so the bar-level",
        "rate is a union over four fields and up to three venue pairs and is expected",
        "to be higher than the per-pair benchmark. The benchmark test is the pairwise",
        "table below, where like is compared with like.",
        "",
        "```",
        format_table(
            [
                "timeframe",
                "field",
                "pairs",
                "over",
                "observed",
                "benchmark",
                "ratio",
            ],
            _benchmark_rows(summaries, calibration),
            ["l", "l", "r", "r", "r", "r", "r"],
        ),
        "```",
        "",
        "## Clustering",
        "",
        "### Most-flagged bars",
        "",
        "```",
        format_table(
            ["rank", "open_time", "coin", "tf", "findings", "suspects", "fields"],
            _bar_rows(findings, top),
            ["r", "l", "l", "l", "r", "l", "l"],
        ),
        "```",
        "",
        "### Most-flagged calendar days",
        "",
        "```",
        format_table(["rank", "day", "findings"], _day_rows(findings, top), ["r", "l", "r"]),
        "```",
        "",
        "### Flagged bars by hour (UTC)",
        "",
        "1d bars open at 00:00 and 4h bars at 00/04/08/12/16/20 by construction; read",
        "the 1h column for alignment bugs.",
        "",
        "```",
        format_table(
            ["hour", "1h", "4h", "1d"],
            _hour_rows(findings),
            ["l", "r", "r", "r"],
        ),
        "```",
        "",
        "### Findings by named venue and timeframe",
        "",
        "```",
        format_table(
            ["suspect", "timeframe", "findings"],
            _venue_rows(findings),
            ["l", "l", "r"],
        ),
        "```",
        "",
        "## October 2026 check (Binance)",
        "",
    ]
    lines += _october_lines(october)
    lines += [
        "",
        "## Named suspects (details)",
        "",
    ]
    if not findings:
        lines.append("No disagreement was found.")
    else:
        ordered = _detail_order(findings)
        shown = ordered[:max_details]
        for finding in shown:
            blame = finding.suspect if finding.suspect is not None else "no-blame"
            lines.append(
                f"- {finding.open_time.isoformat()} "
                f"{finding.instrument} {finding.timeframe} "
                f"{finding.field}: {finding.verdict} ({blame})"
            )
        if len(findings) > len(shown):
            lines.append(
                f"- … {len(findings) - len(shown)} more finding(s) omitted by "
                f"--max-details {max_details}"
            )

    lines += ["", "## Gaps (not disagreements)", ""]
    gap_rows = _gap_rows(summaries)
    if gap_rows:
        lines += [
            "```",
            format_table(
                ["coin", "tf", "missing_venue", "gaps"],
                gap_rows,
                ["l", "l", "l", "r"],
            ),
            "```",
        ]
    else:
        lines.append("No gaps: every compared bar had all venues present.")

    lines += [
        "",
        "## Caption",
        "",
        "- `flagged` counts each compared bar once when at least one field is non-agree.",
        "- `observed` is `disagreeing venue pairs / checked venue pairs`, the same",
        "  pairwise quantity the tolerances were calibrated from; `benchmark` is the",
        "  exact calibration exceedance fraction for that timeframe/field.",
        "- Tolerances are read from the committed config; this report never changes one.",
        "- Gaps are missing bars, listed separately and never counted as disagreements.",
        "",
    ]
    return "\n".join(lines)
