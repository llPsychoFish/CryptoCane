"""Money precision (D-06).

Apply ``Decimal(str(x))`` exactly once at the ingestion boundary. ``Decimal(float)``
bakes the float's binary rounding error into the result: ``Decimal(0.1)`` is
``0.1000000000000000055511151231257827...`` while ``Decimal(str(0.1))`` is
``Decimal('0.1')``. Prices, fees and P&L must never be floats.
"""
from __future__ import annotations

from decimal import Decimal


def to_decimal(value: object) -> Decimal:
    """Convert ``value`` to ``Decimal`` without importing float error.

    Already-``Decimal`` values pass through unchanged; everything else is routed
    through its text form (``Decimal(str(value))``), never ``Decimal(float)``.
    """
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))
