"""Money precision tests (D-06): Decimal(str(x)) never imports float error."""
from __future__ import annotations

from decimal import Decimal

from app.domain.money import to_decimal


def test_decimal_str_differs_from_decimal_float():
    assert Decimal(str(0.1)) == Decimal("0.1")
    assert Decimal(str(0.1)) != Decimal(0.1)


def test_to_decimal_routes_float_through_text():
    assert to_decimal(0.1) == Decimal("0.1")


def test_to_decimal_passes_decimal_through():
    value = Decimal("1.234567890123")
    assert to_decimal(value) is value


def test_to_decimal_accepts_str_and_int():
    assert to_decimal("100200") == Decimal("100200")
    assert to_decimal(5) == Decimal("5")
