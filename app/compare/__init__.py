"""Pure cross-exchange comparison (D-09, DATA-05).

Reads stored rows only. Bars are joined on the exact ``open_time`` instant, each
field is compared in basis points of the reference price, and the odd venue out
is named via the third-exchange tiebreak. Nothing here blends or cross-fills
prices between venues, and a missing bar is always a gap flag rather than a
disagreement.
"""
from __future__ import annotations

from app.compare.align import (
    AlignedBar,
    BarRow,
    align_rows,
    classify_availability,
)
from app.compare.tolerances import FieldVerdict, bps_diff, classify_prices, compare_bar

__all__ = [
    "AlignedBar",
    "BarRow",
    "FieldVerdict",
    "align_rows",
    "bps_diff",
    "classify_availability",
    "classify_prices",
    "compare_bar",
]
