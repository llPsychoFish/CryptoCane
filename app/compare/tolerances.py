"""Per-field basis-point tolerances and the third-exchange tiebreak (D-09).

Every tolerance is expressed in **basis points of the reference price**, never
absolute currency — an absolute band breaks the moment BTC sits beside DOGE
(T-02-12). :func:`bps_diff` is the only difference helper.

The tiebreak is a full pairwise matrix, not a reference-only check: if exactly
one venue disagrees with the others (including when that venue *is* the
reference), it is named the suspect; if all three differ, the result is
``ambiguous`` with no blame (T-02-13). Gaps are never compared as prices.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.compare.align import AlignedBar
from app.configs.thresholds import ToleranceSet
from app.domain import to_decimal

__all__ = ["FieldVerdict", "bps_diff", "classify_prices", "compare_bar"]

_BPS_SCALE = Decimal("10000")
_FIELDS = ("open", "high", "low", "close")


@dataclass(frozen=True)
class FieldVerdict:
    """One field's comparison outcome; ``suspect`` is set only for a named venue."""

    field: str
    verdict: str  # "agree" | "suspect" | "ambiguous"
    suspect: str | None


def bps_diff(a: Decimal, b: Decimal) -> Decimal:
    """Relative difference between two prices in basis points.

    ``abs(a - b) / max(abs(a), abs(b)) * 10_000``. Two zeros are identical (0
    bps); a zero against a non-zero price is a full 10_000 bps disagreement —
    never a ``ZeroDivisionError``.
    """
    a_d = to_decimal(a)
    b_d = to_decimal(b)
    denominator = max(abs(a_d), abs(b_d))
    if denominator == 0:
        return Decimal(0)
    return abs(a_d - b_d) / denominator * _BPS_SCALE


def classify_prices(
    prices: dict[str, Decimal], reference: str, tol_bps: Decimal
) -> tuple[str, str | None]:
    """Classify one field across venues via the pairwise disagreement matrix.

    Returns ``("agree", None)`` when every pair is within tolerance (inclusive:
    ``bps_diff <= tol_bps``), ``("suspect", venue)`` when exactly one venue
    accounts for all disagreements and the others agree with each other, and
    ``("ambiguous", None)`` otherwise. Fewer than two prices is trivially agree.
    """
    if len(prices) < 2:
        return ("agree", None)

    venues = sorted(prices)
    tolerance = to_decimal(tol_bps)
    conflicts = {venue: 0 for venue in venues}
    for i, left in enumerate(venues):
        for right in venues[i + 1 :]:
            if bps_diff(prices[left], prices[right]) > tolerance:
                conflicts[left] += 1
                conflicts[right] += 1

    if not any(conflicts.values()):
        return ("agree", None)

    # Exactly one venue must disagree with *all* the others, and the others must
    # agree among themselves. This names the reference itself when it is the odd
    # one out, because the reference is not special-cased.
    odd = [venue for venue, count in conflicts.items() if count == len(venues) - 1]
    if len(odd) == 1:
        suspect = odd[0]
        others = [venue for venue in venues if venue != suspect]
        others_agree = all(
            bps_diff(prices[others[i]], prices[others[j]]) <= tolerance
            for i in range(len(others))
            for j in range(i + 1, len(others))
        )
        if others_agree:
            return ("suspect", suspect)

    return ("ambiguous", None)


def compare_bar(
    bar: AlignedBar,
    reference: str,
    tolerances: ToleranceSet,
    venues: tuple[str, ...],
) -> list[FieldVerdict]:
    """Compare every OHLC field of ``bar`` where all ``venues`` are present.

    If any venue's bar is missing the comparison returns ``[]`` — a gap is
    classified by :func:`app.compare.align.classify_availability`, never as a
    100% price disagreement (T-02-14). Volume is never compared (counted
    differently per exchange).
    """
    if any(venue not in bar.prices for venue in venues):
        return []

    verdicts: list[FieldVerdict] = []
    for index, field in enumerate(_FIELDS):
        field_prices = {venue: bar.prices[venue][index] for venue in venues}
        tolerance = getattr(tolerances, field)
        verdict, suspect = classify_prices(field_prices, reference, tolerance)
        verdicts.append(FieldVerdict(field=field, verdict=verdict, suspect=suspect))
    return verdicts
