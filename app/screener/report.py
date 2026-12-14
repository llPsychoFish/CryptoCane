"""The dated screener report (D-11, D-12, D-13).

A report is **evidence**. It opens with the stamps that make it reproducible
(date, git SHA, thresholds calibration date, reference hash, fingerprint), then
ranks every coin by measured 30-day quote volume, and prints each failure as
``name: FAIL <actual> <unit> vs <limit> <unit> (<narrow|wide> miss)`` so a
rejection can be audited without re-running anything.

Status vocabulary (D-11):

* ``admitted`` — passes all six rules;
* ``watch`` — a **launch** coin that fails. It stays in the universe and is
  revisited later; the floor and cap are the launch set's own p25/p75, so by
  construction two of the eight launch coins always fail each;
* ``rejected`` — a candidate that fails.

The file is written exclusively and never overwritten: a second run on the same
day gets a ``-2`` suffix, so yesterday's evidence is never destroyed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from app.screener.rules import RuleResult
from app.screener.tables import format_table

__all__ = [
    "ScreenerRow",
    "format_failure",
    "render_screener_report",
    "write_report",
]


@dataclass(frozen=True)
class ScreenerRow:
    """One coin's measured numbers and admission outcome."""

    coin: str
    role: str
    reference: str
    listed_venues: int
    history_days: int
    completeness_pct: Decimal
    quote_volume_30d: Decimal
    spread_bps: Decimal | None
    stale_days: int | None
    status: str
    failing: tuple[RuleResult, ...]
    narrow: bool


def _render_actual(rule: RuleResult) -> str:
    """Format a rule's actual value, printing ``n/a`` for an unknown."""
    if rule.actual is None:
        return "n/a"
    if rule.unit == "USDT":
        return f"{Decimal(str(rule.actual)):,.2f} {rule.unit}"
    if rule.unit == "%":
        return f"{Decimal(str(rule.actual)):.2f} {rule.unit}"
    if rule.unit == "bps":
        return f"{Decimal(str(rule.actual)):.4f} {rule.unit}"
    return f"{rule.actual} {rule.unit}"


def _render_limit(rule: RuleResult) -> str:
    if rule.limit is None:
        return "n/a"
    if rule.unit == "USDT":
        return f"{Decimal(str(rule.limit)):,.2f} {rule.unit}"
    if rule.unit == "bps":
        return f"{Decimal(str(rule.limit)):.4f} {rule.unit}"
    return f"{rule.limit} {rule.unit}"


def format_failure(rule: RuleResult) -> str:
    """``name: FAIL <actual> vs <limit> (<narrow|wide> miss)`` — one line."""
    label = "narrow" if rule.narrow_miss else "wide"
    return (
        f"{rule.name}: FAIL {_render_actual(rule)} vs "
        f"{_render_limit(rule)} ({label} miss)"
    )


def _fmt_volume(value: Decimal) -> str:
    return f"{value:,.0f}"


def _fmt_optional(value: Decimal | None, places: int = 4) -> str:
    return "n/a" if value is None else f"{value:.{places}f}"


def render_screener_report(
    *,
    generated_at: date,
    git_sha: str,
    fingerprint: str,
    calibration_date: date,
    reference_hash: str,
    rows: list[ScreenerRow],
    drift: list[str],
    notes: list[str],
) -> str:
    """Render the whole Markdown document, deterministically (stable sort)."""
    ordered = sorted(rows, key=lambda row: (-row.quote_volume_30d, row.coin))

    lines: list[str] = [
        f"# Screener report — {generated_at.isoformat()}",
        "",
        "> Every number below is derived from stored candles plus a labelled live",
        "> order-book snapshot. Admitted means eligible; it is not a signal.",
        "",
        "## Stamps",
        "",
        f"- generated_at: {generated_at.isoformat()}",
        f"- git_sha: {git_sha}",
        f"- thresholds_calibrated_at: {calibration_date.isoformat()}",
        f"- reference_hash: {reference_hash}",
        f"- config_fingerprint: {fingerprint}",
        "",
        "## Ranking (descending 30-day quote volume)",
        "",
        "```",
        format_table(
            [
                "coin",
                "role",
                "reference",
                "venues",
                "history",
                "completeness",
                "volume_30d",
                "spread_bps",
                "fresh_days",
                "status",
            ],
            [
                [
                    row.coin,
                    row.role,
                    row.reference,
                    str(row.listed_venues),
                    f"{row.history_days}d",
                    f"{row.completeness_pct:.2f}%",
                    _fmt_volume(row.quote_volume_30d),
                    _fmt_optional(row.spread_bps),
                    "n/a" if row.stale_days is None else str(row.stale_days),
                    row.status,
                ]
                for row in ordered
            ],
            ["l", "l", "l", "r", "r", "r", "r", "r", "r", "l"],
        ),
        "```",
        "",
        "## Failures",
        "",
    ]

    failures = [row for row in ordered if row.failing]
    if not failures:
        lines.append("No coin failed an admission rule.")
    else:
        for row in failures:
            lines.append(f"### {row.coin} — {row.status} ({row.reference})")
            lines.append("")
            for rule in row.failing:
                lines.append(f"- {format_failure(rule)}")
            lines.append("")

    lines += ["## Drift (measured winner vs committed map)", ""]
    if drift:
        lines += [f"- {item}" for item in drift]
    else:
        lines.append("No drift: every measured winner matches the committed map.")

    if notes:
        lines += ["", "## Notes", ""]
        lines += [f"- {note}" for note in notes]

    lines += [
        "",
        "## Caption",
        "",
        "- `admitted` = passes all six rules; it is a liquidity/quality label, not a trade signal.",
        "- `watch` = a launch coin that failed a rule. It stays in the universe: the volume floor",
        "  and spread cap are the launch set's own p25/p75, so two of the eight always fail each.",
        "- `rejected` = a candidate that failed.",
        "- spread is a labelled median-of-N order-book snapshot, never a candle field; `n/a`",
        "  means no readable book, never a zero spread.",
        "- `fresh_days` = days between the volume window end and the reference venue's newest",
        "  closed daily bar; above 3 the market is dead.",
        "",
    ]
    return "\n".join(lines)


def write_report(directory: Path, stem: str, text: str) -> Path:
    """Write ``stem.md`` under ``directory`` without ever overwriting (D-13).

    Opens with mode ``"x"``; on collision appends ``-2``, ``-3`` … until a free
    name is found. Prior reports are evidence and are never destroyed.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for suffix in [""] + [f"-{n}" for n in range(2, 1000)]:
        path = directory / f"{stem}{suffix}.md"
        try:
            with open(path, "x", encoding="utf-8") as handle:
                handle.write(text)
        except FileExistsError:
            continue
        return path
    raise FileExistsError(f"could not find a free report name for {stem}.md")  # pragma: no cover
