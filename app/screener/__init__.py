"""Pure, read-only screener metrics and rules (D-04, D-11).

Nothing in this package writes to the database or talks to an exchange. Every
number it reports is derived from stored ``public.candles`` rows and the frozen
committed config, so the screener is reproducible and auditable.
"""
from __future__ import annotations

from app.screener.metrics import (
    Completeness,
    completeness_from_bounds,
    empty_completeness,
    load_completeness,
    median_spread_bps,
    sum_quote_volume,
)
from app.screener.rules import (
    Admission,
    CoinMetrics,
    RuleResult,
    admission,
    concentration_warning,
    evaluate,
    is_narrow_miss,
    select_reference,
)

__all__ = [
    "Admission",
    "CoinMetrics",
    "Completeness",
    "RuleResult",
    "admission",
    "completeness_from_bounds",
    "concentration_warning",
    "empty_completeness",
    "evaluate",
    "is_narrow_miss",
    "load_completeness",
    "median_spread_bps",
    "select_reference",
    "sum_quote_volume",
]
