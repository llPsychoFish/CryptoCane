"""Deterministic admission rules and reference selection (D-05, D-11, D-12).

Admission is a pure decision over measured :class:`CoinMetrics`: six documented
rules evaluated in a fixed order, each carrying the actual number against its
limit so a rejected coin can print *which* rule failed and by how much. Launch
coins that fail are marked ``watch`` and kept, never auto-dropped (D-11).

The sixth rule is **staleness** (``fresh<=3d``): a coin whose reference venue has
not produced a closed daily bar within three days of the volume window end is
dead, however healthy its venue count or order book looks. TON is the motivating
case — delisted in June 2026, still listed in Binance's market list, so the five
rules alone would not have caught it. The bound is a module constant on purpose:
it needs no calibration and must not perturb the frozen ``Thresholds``.

Reference selection is the D-05 pipeline: an eligibility gate (completeness >=
99%) first, then highest 30-day quote volume, then lowest spread, then the
stable documented ``binance, bybit, okx`` order. No dict iteration order ever
decides a reference (T-02-15), and no threshold is hard-coded in a rule body —
they all come from the validated :class:`~app.configs.thresholds.Thresholds`,
except the freshness bound, which is a fixed 3-day fact rather than a market
tuning.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.configs.thresholds import Thresholds
from app.domain import to_decimal

__all__ = [
    "ELIGIBILITY_PCT",
    "EXPLICIT_ORDER",
    "Admission",
    "CoinMetrics",
    "RuleResult",
    "admission",
    "concentration_warning",
    "evaluate",
    "is_narrow_miss",
    "select_reference",
]

RuleName = Literal[
    "history>=365d",
    "completeness>=99pct",
    "listed>=2of3",
    "volume>=floor",
    "spread<=cap",
    "fresh<=3d",
]
AdmissionStatus = Literal["admitted", "watch", "rejected"]

# The documented, stable tie-break order (D-05). This is the *only* place a
# venue name appears in this module; it is never used as a chosen reference.
EXPLICIT_ORDER: tuple[str, str, str] = ("binance", "bybit", "okx")

# The one runtime source of the 99% eligibility gate, shared by reference
# selection and threshold calibration. The two pydantic schema fields that keep a
# literal ``ge=99`` (``Thresholds.completeness_min_pct`` and
# ``ReferenceEntry.completeness_pct``) cannot import ``app.screener`` — ``app.configs``
# is the lower layer — so this constant is the runtime truth and those fields mirror it.
ELIGIBILITY_PCT = Decimal("99")
_NARROW_BAND = Decimal("0.10")
# Fixed fact, not a calibrated market parameter: a reference venue that has not
# closed a daily bar this recently is dead. Deliberately absent from Thresholds.
_FRESH_DAYS = 3


@dataclass(frozen=True)
class RuleResult:
    """One admission rule's outcome, carrying the miss magnitude for the report."""

    name: str
    passed: bool
    actual: Decimal | int | float | None
    limit: Decimal | int | float | None
    unit: str

    @property
    def narrow_miss(self) -> bool | None:
        """``True`` for a <=10% miss, ``False`` for a wide miss, ``None`` on pass."""
        if self.passed:
            return None
        if self.actual is None or self.limit is None:
            return False
        return is_narrow_miss(self.actual, self.limit)


@dataclass(frozen=True)
class CoinMetrics:
    """The measured inputs admission is evaluated against (all from stored rows).

    ``stale_days`` is the gap in calendar days between the volume window end and
    the newest closed daily bar on the coin's **reference** venue. ``None`` means
    there is no committed reference venue or no daily bar to age — reported as
    *unknown* and failed, never treated as fresh.
    """

    coin: str
    venues_listed: int
    history_days: int
    completeness_pct: Decimal
    quote_volume_30d: Decimal
    spread_bps: Decimal | None
    stale_days: int | None = None


@dataclass(frozen=True)
class Admission:
    """A coin's admission decision plus the rules that failed."""

    coin: str
    status: AdmissionStatus
    failing: tuple[RuleResult, ...]


def is_narrow_miss(actual: Decimal | int | float, limit: Decimal | int | float) -> bool:
    """Return whether ``actual`` misses ``limit`` by at most 10% of the limit.

    A zero limit has no relative scale; only an exactly-equal actual counts as
    "narrow", otherwise the miss is reported as wide.
    """
    a = to_decimal(actual)
    limit_d = to_decimal(limit)
    if limit_d == 0:
        return a == 0
    return abs(a - limit_d) / abs(limit_d) <= _NARROW_BAND


def evaluate(metrics: CoinMetrics, thresholds: Thresholds) -> list[RuleResult]:
    """Evaluate the six documented rules in a fixed order (D-11).

    ``spread<=cap`` fails — recorded as *unknown*, never as a pass — when the
    spread snapshot is ``None`` (D-12: a missing spread is not a zero spread).
    ``fresh<=3d`` fails the same way when there is no reference venue or no
    daily bar to age, so a dead or unmeasurable market cannot pass by omission.
    """
    spread_passed = (
        metrics.spread_bps is not None
        and metrics.spread_bps <= thresholds.spread_cap_bps
    )
    fresh_passed = metrics.stale_days is not None and metrics.stale_days <= _FRESH_DAYS
    return [
        RuleResult(
            "history>=365d",
            metrics.history_days >= thresholds.history_min_days,
            metrics.history_days,
            thresholds.history_min_days,
            "days",
        ),
        RuleResult(
            "completeness>=99pct",
            metrics.completeness_pct >= thresholds.completeness_min_pct,
            metrics.completeness_pct,
            thresholds.completeness_min_pct,
            "%",
        ),
        RuleResult(
            "listed>=2of3",
            metrics.venues_listed >= 2,
            metrics.venues_listed,
            2,
            "exchanges",
        ),
        RuleResult(
            "volume>=floor",
            metrics.quote_volume_30d >= thresholds.volume_floor_usdt,
            metrics.quote_volume_30d,
            thresholds.volume_floor_usdt,
            "USDT",
        ),
        RuleResult(
            "spread<=cap",
            spread_passed,
            metrics.spread_bps,
            thresholds.spread_cap_bps,
            "bps",
        ),
        RuleResult(
            "fresh<=3d",
            fresh_passed,
            metrics.stale_days,
            _FRESH_DAYS,
            "days",
        ),
    ]


def admission(
    metrics: CoinMetrics,
    thresholds: Thresholds,
    role: Literal["launch", "candidate"] = "candidate",
) -> Admission:
    """Return the admission decision for ``metrics`` (D-11).

    * all rules pass -> ``admitted``
    * a failing ``launch`` coin -> ``watch`` (kept, never dropped: the volume
      floor and spread cap are the launch set's own p25/p75, so two of the eight
      launch coins fail by construction — that is a ranking, not a verdict)
    * a failing ``candidate`` coin -> ``rejected``
    """
    results = evaluate(metrics, thresholds)
    failing = tuple(rule for rule in results if not rule.passed)
    if not failing:
        status: AdmissionStatus = "admitted"
    elif role == "launch":
        status = "watch"
    else:
        status = "rejected"
    return Admission(coin=metrics.coin, status=status, failing=failing)


def _field(candidate: object, name: str) -> object:
    """Read ``name`` from a dict-like or attribute-style candidate."""
    if isinstance(candidate, dict):
        return candidate[name]
    return getattr(candidate, name)


def select_reference(
    candidates: list[object],
    explicit_order: tuple[str, str, str] = EXPLICIT_ORDER,
) -> str | None:
    """Pick one reference exchange from a coin's candidates (D-05).

    Eligibility gate first (completeness >= 99%), then highest 30-day quote
    volume, then lowest spread, then the documented ``explicit_order``. Returns
    ``None`` when no candidate is eligible — the caller reports it, never
    inventing a reference.
    """
    if not candidates:
        return None

    order_rank = {name: rank for rank, name in enumerate(explicit_order)}
    eligible = [
        candidate
        for candidate in candidates
        if to_decimal(_field(candidate, "completeness_pct")) >= ELIGIBILITY_PCT
    ]
    if not eligible:
        return None

    def sort_key(candidate: object) -> tuple[Decimal, Decimal, int, str]:
        exchange = str(_field(candidate, "exchange"))
        return (
            -to_decimal(_field(candidate, "quote_volume_30d")),
            to_decimal(_field(candidate, "spread_snapshot_bps")),
            order_rank.get(exchange, len(explicit_order)),
            exchange,
        )

    eligible.sort(key=sort_key)
    return str(_field(eligible[0], "exchange"))


def concentration_warning(
    choices: dict[str, str], threshold: float = 0.70
) -> str | None:
    """Warn when one venue wins more than ``threshold`` of coins (D-05).

    Warn only — the rule is never auto-diversified. ``None`` when no venue
    exceeds the threshold (or there are no choices).
    """
    if not choices:
        return None
    counts: dict[str, int] = {}
    for venue in choices.values():
        counts[venue] = counts.get(venue, 0) + 1
    venue, count = max(counts.items(), key=lambda item: (item[1], item[0]))
    total = len(choices)
    share = count / total
    if share > threshold:
        return (
            f"reference concentration: {venue} wins {count}/{total} coins "
            f"({share:.0%} > {threshold:.0%}) — review for venue correlation"
        )
    return None
