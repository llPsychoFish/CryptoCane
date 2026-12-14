"""Cross-exchange disagreement aggregation and the dated report (D-09, D-10, D-13).

This module is read-only with respect to prices: it groups stored bars, asks the
pure comparator to classify each bar, counts outcomes, and renders the evidence.
It never averages, blends or invents a price, and it never decides a tolerance —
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
    "CalibrationRate",
    "CoinTimeframeSummary",
    "FieldFinding",
    "OctoberCheck",
    "calibration_exceedance",
    "load_comparison_rows",
    "october_binance_check",
    "render_disagreement_report",
    "summarize_comparisons",
]

FIELDS: tuple[str, ...] = ("open", "high", "low", "close")
_FIELD_INDEX = {field: index for index, field in enumerate(FIELDS)}
_TIMEFRAMES: tuple[str, ...] = ("1h", "4h", "1d")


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
