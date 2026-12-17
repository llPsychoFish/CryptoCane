"""Threshold calibration engine — measured numbers, never invented (D-09, D-11).

The screener's volume floor and spread cap, and the comparator's per-field
tolerances, are **derived from the real backfilled data** and then frozen by a
human commit. This module is the derivation: a pure function
(:func:`propose_thresholds`) over measured samples, plus a renderer that turns a
proposal into a dated Markdown artifact.

The derivations, stated once so the code can be audited against D-11/D-09:

* **venue eligibility** = the worst-case stored completeness across 1h/4h/1d (a
  missing timeframe scores 0) — the same rule the reference map uses, so the
  volume floor and spread cap are only ever set by venues that can serve all
  three timeframes;
* **volume floor** = the 25th percentile of the launch coins' 30-day USDT quote
  volume on each coin's volume-rule-winning eligible venue (so a typical launch
  coin clears it with headroom, and a structurally illiquid candidate fails);
* **spread cap** = the 75th percentile of the launch coins' median order-book
  spread snapshot (or ``2 x median`` when the distribution is tight);
* **completeness / history** are fixed at 99% / 365 days by D-05/D-11 and are
  never calibrated;
* **per-field tolerances** are percentiles of **all pairwise** venue price
  differences (reference-independent, so tolerances can be frozen before the
  reference map is chosen): ``close``/``open`` = p99.9, ``high``/``low`` =
  p99.5 x 1.5, each floored at 5 bps with ``high``/``low`` no tighter than
  ``close``.

Thin data is refused, never guessed: fewer than the eight launch coins, or an
empty comparison sample, raises :class:`ValueError` naming the missing input.
Nothing here reads or writes ``config/*.toml`` — the proposal is written to
``reports/`` and frozen later by a human commit.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from pathlib import Path

from app.configs.thresholds import Thresholds, ToleranceSet
from app.screener.metrics import Completeness
from app.screener.rules import ELIGIBILITY_PCT
from app.screener.select import reference_completeness
from app.screener.tables import format_table

__all__ = [
    "LAUNCH_COINS",
    "CoinCalibrationInput",
    "ThresholdProposal",
    "launch_eligibility_rows",
    "propose_thresholds",
    "render_proposal",
    "series_by_coin_venue",
    "venue_completeness",
    "write_proposal_report",
]

# The eight launch coins (D-04). Every one must be present before a proposal is
# emitted; a missing one is a rejected calibration, not a zero contribution.
LAUNCH_COINS: tuple[str, ...] = ("BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "TRX")

_FIELDS = ("close", "open", "high", "low")
_TIMEFRAMES = ("1h", "4h", "1d")
_FIELD_PERCENTILE = {"close": 99.9, "open": 99.9, "high": 99.5, "low": 99.5}
_EXTREME_MULTIPLIER = 1.5
_FLOOR_BPS = 5.0
_COMPLETENESS_MIN = Decimal("99")
_HISTORY_MIN_DAYS = 365
_BPS_QUANTUM = Decimal("0.01")
_USDT_QUANTUM = Decimal("0.01")


@dataclass(frozen=True)
class CoinCalibrationInput:
    """One coin's measured inputs to calibration (all from stored/live data).

    ``venue_metrics`` carries **every** stored timeframe series for a venue, not
    one preferred series: eligibility is the *worst* case across 1h/4h/1d (a
    missing timeframe is ineligible, not ignored), matching reference selection.
    Keeping the full list is what lets the report state which completeness the
    gate actually used. ``quote_volume_30d`` and ``spread_bps`` are keyed by
    venue. A ``None`` spread means the snapshot failed and never counts as a zero
    spread.
    """

    coin: str
    role: str  # "launch" | "candidate"
    venue_metrics: dict[str, list[Completeness]]
    quote_volume_30d: dict[str, Decimal]
    spread_bps: dict[str, Decimal | None]


@dataclass(frozen=True)
class ThresholdProposal:
    """A calibrated proposal plus the distributions/tolerances behind it.

    ``tolerance_samples`` maps ``timeframe -> field -> [raw_percentile,
    final_tolerance]`` so the report can show both the observed percentile and
    the frozen (floored/raised) value without re-deriving anything.
    """

    thresholds: Thresholds
    volume_distribution: list[tuple[str, Decimal]]
    spread_distribution: list[tuple[str, Decimal]]
    tolerance_samples: dict[str, dict[str, list[float]]]
    notes: list[str]


def _percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile of ``values`` (no interpolation).

    Sort a copy ascending, ``rank = ceil(p/100 * n)`` clamped to ``[1, n]``, and
    return the value at ``rank - 1``. Nearest-rank is chosen deliberately: it
    always returns an **observed** sample, so a tolerance can never be a
    synthesized number between two real observations. Raises on empty input.
    """
    if not values:
        raise ValueError("cannot take a percentile of an empty sample")
    if p < 0 or p > 100:
        raise ValueError(f"percentile must be in [0, 100], got {p}")
    ordered = sorted(values)
    # Decimal arithmetic for the rank so 99.9% of 1000 is exactly 999, not
    # 1000 from binary-float drift. ceil(p/100 * n) then clamp to [1, n].
    rank = int(
        (Decimal(str(p)) * Decimal(len(ordered)) / Decimal(100)).to_integral_value(
            rounding=ROUND_CEILING
        )
    )
    rank = min(max(rank, 1), len(ordered))
    return float(ordered[rank - 1])


def _bps(value: float) -> Decimal:
    """Convert a float bps value to Decimal rounded to 2 dp."""
    return Decimal(str(round(float(value), 4))).quantize(_BPS_QUANTUM, rounding=ROUND_HALF_UP)


def _usdt(value: float | Decimal) -> Decimal:
    """Quantize a USDT amount to 2 dp for a stable frozen value."""
    return Decimal(str(round(float(value), 4))).quantize(_USDT_QUANTUM, rounding=ROUND_HALF_UP)


def _eligible_venues(coin: CoinCalibrationInput) -> list[str]:
    """Venues whose worst-case 1h/4h/1d completeness clears the shared 99% gate."""
    return [
        venue
        for venue, worst in venue_completeness(coin).items()
        if worst >= ELIGIBILITY_PCT
    ]


def venue_completeness(coin: CoinCalibrationInput) -> dict[str, Decimal]:
    """Each venue's worst-case completeness — the exact number the gate reads.

    Exposed so the printed report cannot describe a different value than the
    gate applied: both call :func:`reference_completeness`, the same rule
    reference selection uses (a missing timeframe scores 0).
    """
    return {
        venue: reference_completeness(series) for venue, series in coin.venue_metrics.items()
    }


def series_by_coin_venue(
    series: Iterable[Completeness],
) -> dict[tuple[str, str], list[Completeness]]:
    """Group stored series by ``(coin, venue)``, keeping every timeframe.

    The CLI used to collapse each (coin, venue) to one preferred timeframe — that
    collapse is precisely how CR-01 let a perfect 1h series mask a missing 4h/1d.
    Zero-bar rows are dropped: they are indistinguishable from an absent series,
    and :func:`reference_completeness` already scores an absent one 0.
    """
    grouped: dict[tuple[str, str], list[Completeness]] = {}
    for row in series:
        if row.bars == 0:
            continue
        key = (row.instrument.split("/")[0], row.exchange)
        grouped.setdefault(key, []).append(row)
    return grouped


def launch_eligibility_rows(
    coins: Iterable[CoinCalibrationInput],
) -> list[tuple[str, str, Decimal, bool]]:
    """One ``(coin, venue, worst_case_pct, eligible)`` row per launch-coin venue.

    The gate reads launch coins only, so candidates are excluded here too. This
    builder exists so the CLI's printed table cannot be written against a
    different rule than the gate applies; it is unit-tested. Formatting-free —
    the CLI renders the strings.
    """
    rows: list[tuple[str, str, Decimal, bool]] = []
    for coin in coins:
        if coin.role != "launch":
            continue
        for venue, worst in venue_completeness(coin).items():
            rows.append((coin.coin, venue, worst, worst >= ELIGIBILITY_PCT))
    rows.sort(key=lambda row: (row[0], row[1]))
    return rows


def propose_thresholds(
    coins: list[CoinCalibrationInput],
    pairwise_bps: dict[str, dict[str, list[float]]],
    calibrated_at: date,
    git_sha: str,
) -> ThresholdProposal:
    """Derive a :class:`~app.configs.thresholds.Thresholds` from measured samples.

    Raises :class:`ValueError` (never emits a guessed number) when a launch coin
    is missing, a launch coin has no eligible venue with a volume/spread sample,
    or any ``(timeframe, field)`` comparison sample is empty.
    """
    by_coin = {coin.coin: coin for coin in coins}
    missing = [name for name in LAUNCH_COINS if name not in by_coin]
    if missing:
        raise ValueError(f"missing launch coin(s): {', '.join(missing)}")

    volumes: list[tuple[str, Decimal]] = []
    spreads: list[tuple[str, Decimal]] = []
    for name in LAUNCH_COINS:
        coin = by_coin[name]
        eligible = _eligible_venues(coin)
        if not eligible:
            worst = venue_completeness(coin)
            observed = ", ".join(f"{venue}={worst[venue]}" for venue in sorted(worst))
            raise ValueError(
                f"{name}: no venue with completeness >= {ELIGIBILITY_PCT}% "
                f"(worst-case by venue: {observed})"
            )

        with_volume = [venue for venue in eligible if coin.quote_volume_30d.get(venue) is not None]
        if not with_volume:
            raise ValueError(f"{name}: no 30-day quote volume from an eligible venue")
        # The volume-rule-winning eligible venue is the highest-volume one.
        winner = max(with_volume, key=lambda venue: coin.quote_volume_30d[venue])
        volumes.append((name, coin.quote_volume_30d[winner]))

        spread_values = [
            spread for venue in eligible if (spread := coin.spread_bps.get(venue)) is not None
        ]
        if not spread_values:
            raise ValueError(f"{name}: no spread snapshot from an eligible venue")
        spreads.append((name, statistics.median(spread_values)))

    volume_floor = _usdt(_percentile([float(v) for _, v in volumes], 25.0))
    if volume_floor <= 0:
        raise ValueError("calibrated volume floor is not positive")

    spread_floats = [float(s) for _, s in spreads]
    spread_median = _percentile(spread_floats, 50.0)
    spread_p75 = _percentile(spread_floats, 75.0)
    if spread_p75 <= spread_median * 1.10:
        spread_cap_raw = 2.0 * spread_median
        spread_rule = "2 x median (tight distribution)"
    else:
        spread_cap_raw = spread_p75
        spread_rule = "p75"
    spread_cap = max(_bps(spread_cap_raw), Decimal("0"))
    if spread_cap == 0:
        spread_cap = _bps(_FLOOR_BPS)

    tolerances: dict[str, ToleranceSet] = {}
    tolerance_samples: dict[str, dict[str, list[float]]] = {}
    for timeframe in _TIMEFRAMES:
        tf_samples = pairwise_bps.get(timeframe) or {}
        per_field_raw: dict[str, float] = {}
        per_field_final: dict[str, float] = {}
        for field in _FIELDS:
            samples = tf_samples.get(field) or []
            if not samples:
                raise ValueError(f"empty comparison sample: {timeframe} {field}")
            raw = _percentile(samples, _FIELD_PERCENTILE[field])
            if field in ("high", "low"):
                raw *= _EXTREME_MULTIPLIER
            per_field_raw[field] = raw
            per_field_final[field] = max(raw, _FLOOR_BPS)

        # Extremes must never be tighter than close (ToleranceSet's rule).
        per_field_final["high"] = max(per_field_final["high"], per_field_final["close"])
        per_field_final["low"] = max(per_field_final["low"], per_field_final["close"])

        tolerance_samples[timeframe] = {
            field: [per_field_raw[field], per_field_final[field]] for field in _FIELDS
        }
        tolerances[timeframe] = ToleranceSet(
            close=_bps(per_field_final["close"]),
            open=_bps(per_field_final["open"]),
            high=_bps(per_field_final["high"]),
            low=_bps(per_field_final["low"]),
        )

    thresholds = Thresholds(
        calibrated_at=calibrated_at,
        git_sha=git_sha,
        completeness_min_pct=_COMPLETENESS_MIN,
        history_min_days=_HISTORY_MIN_DAYS,
        volume_floor_usdt=volume_floor,
        spread_cap_bps=spread_cap,
        tolerances=tolerances,
    )

    notes = [
        "derived from stored data (public.candles) and live order-book snapshots; "
        "no value is invented",
        f"volume floor = p25 of {len(volumes)} launch coins' 30-day USDT quote volume "
        "on the volume-rule-winning eligible venue",
        f"spread cap = {spread_rule} of the launch coins' median order-book spread snapshot",
        "tolerances = per-field percentiles of all pairwise venue price differences "
        "(reference-independent)",
        f"close/open = p99.9; high/low = p99.5 x {_EXTREME_MULTIPLIER}; "
        f"floored at {_FLOOR_BPS:.0f} bps with high/low no tighter than close",
        "eligibility is the worst-case completeness across 1h/4h/1d per venue "
        "(a missing timeframe scores 0), the same rule the reference map uses",
    ]

    return ThresholdProposal(
        thresholds=thresholds,
        volume_distribution=sorted(volumes, key=lambda item: item[1]),
        spread_distribution=sorted(spreads, key=lambda item: item[1]),
        tolerance_samples=tolerance_samples,
        notes=notes,
    )


def render_proposal(
    proposal: ThresholdProposal,
    *,
    volume_window_end: str,
    coin_rows: list[dict[str, str]] | None = None,
    spread_samples: int | None = None,
) -> str:
    """Render a proposal as a dated, stamped Markdown report.

    The text records ``calibrated_at``, ``git_sha`` and ``volume_window_end`` (the
    UTC open time of the newest closed daily bar the 30-day sums cover), the
    proposed thresholds and per-timeframe tolerances, the observed launch-coin
    distributions and — when supplied — a per-coin coverage table that keeps an
    ineligible coin (e.g. TON, single venue) visible rather than silently dropped.
    """
    thresholds = proposal.thresholds
    lines: list[str] = [
        f"# Screening thresholds proposal — {thresholds.calibrated_at.isoformat()}",
        "",
        "> Derived from stored data (`public.candles`) and live order-book snapshots.",
        "> This is a **proposal**: nothing under `config/` was written. Freeze it by",
        "> copying the values into `config/screening_thresholds.toml` in a human commit.",
        "",
        "## Provenance",
        "",
        f"- calibrated_at: {thresholds.calibrated_at.isoformat()}",
        f"- git_sha: {thresholds.git_sha}",
        f"- volume_window_end: {volume_window_end}",
    ]
    if spread_samples is not None:
        lines.append(f"- spread_samples: {spread_samples} (median of N, same burst)")
    lines += [
        f"- completeness_min_pct: {thresholds.completeness_min_pct}",
        f"- history_min_days: {thresholds.history_min_days}",
        f"- volume_floor_usdt: {thresholds.volume_floor_usdt}",
        f"- spread_cap_bps: {thresholds.spread_cap_bps}",
        "",
        "## Proposed thresholds",
        "",
        "```",
        format_table(
            ["threshold", "value"],
            [
                ["volume_floor_usdt", str(thresholds.volume_floor_usdt)],
                ["spread_cap_bps", str(thresholds.spread_cap_bps)],
                ["completeness_min_pct", str(thresholds.completeness_min_pct)],
                ["history_min_days", str(thresholds.history_min_days)],
            ],
            ["l", "r"],
        ),
        "```",
        "",
        "## Per-timeframe tolerances (bps)",
        "",
        "```",
        format_table(
            ["timeframe", "close", "open", "high", "low"],
            [
                [
                    timeframe,
                    str(tolerances_set.close),
                    str(tolerances_set.open),
                    str(tolerances_set.high),
                    str(tolerances_set.low),
                ]
                for timeframe, tolerances_set in thresholds.tolerances.items()
            ],
            ["l", "r", "r", "r", "r"],
        ),
        "```",
        "",
        "## Observed sample statistics (derived bps -> frozen bps)",
        "",
        "```",
        format_table(
            ["timeframe", "field", "derived_bps", "frozen_bps"],
            [
                [
                    timeframe,
                    field,
                    f"{values[0]:.4f}",
                    f"{values[1]:.4f}",
                ]
                for timeframe, fields in proposal.tolerance_samples.items()
                for field, values in fields.items()
            ],
            ["l", "l", "r", "r"],
        ),
        "```",
        "",
        "## Launch-coin volume distribution (30-day USDT quote volume)",
        "",
        "```",
        format_table(
            ["coin", "volume_30d"],
            [[coin, f"{volume:,.0f}"] for coin, volume in proposal.volume_distribution],
            ["l", "r"],
        ),
        "```",
        "",
        "## Launch-coin spread distribution (median snapshot, bps)",
        "",
        "```",
        format_table(
            ["coin", "spread_bps"],
            [[coin, f"{spread:.4f}"] for coin, spread in proposal.spread_distribution],
            ["l", "r"],
        ),
        "```",
    ]

    if coin_rows:
        lines += [
            "",
            "## Coin coverage (all measured coins, ineligible ones kept visible)",
            "",
            "```",
            format_table(
                ["coin", "role", "venues", "volume_30d", "spread_bps", "status", "note"],
                [
                    [
                        row.get("coin", ""),
                        row.get("role", ""),
                        row.get("venues", ""),
                        row.get("volume_30d", ""),
                        row.get("spread_bps", ""),
                        row.get("status", ""),
                        row.get("note", ""),
                    ]
                    for row in coin_rows
                ],
                ["l", "l", "r", "r", "r", "l", "l"],
            ),
            "```",
        ]

    lines += ["", "## Notes", ""]
    lines += [f"- {note}" for note in proposal.notes]
    lines.append("")
    return "\n".join(lines)


def write_proposal_report(directory: Path | str, calibrated_at: date, text: str) -> Path:
    """Write ``text`` to ``thresholds-proposal-YYYY-MM-DD.md`` without overwriting.

    Opens with mode ``"x"``; on collision appends ``-2``, ``-3`` … until a free
    name is found. Prior proposals are never destroyed (D-13).
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    base = f"thresholds-proposal-{calibrated_at.isoformat()}"
    suffixes = [""] + [f"-{n}" for n in range(2, 1000)]
    for suffix in suffixes:
        path = directory / f"{base}{suffix}.md"
        try:
            with open(path, "x", encoding="utf-8") as handle:
                handle.write(text)
        except FileExistsError:
            continue
        return path
    raise FileExistsError(  # pragma: no cover - 1000 collisions is absurd
        f"could not find a free report name for {base}.md in {directory}"
    )
