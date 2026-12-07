"""Pure domain types and helpers (no database, no I/O).

Every later phase hands strategies a ``BarView`` (never a session) and converts
prices/fees with ``to_decimal`` at the ingestion boundary. Keeping these modules
pure makes the look-ahead and money-precision rules unit-testable in isolation.
"""
from __future__ import annotations

from app.domain.money import to_decimal
from app.domain.time import require_utc, timeframe_to_timedelta, to_utc
from app.domain.types import BarView

__all__ = [
    "BarView",
    "require_utc",
    "timeframe_to_timedelta",
    "to_decimal",
    "to_utc",
]
