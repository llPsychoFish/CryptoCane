"""The frozen screening thresholds (``config/screening_thresholds.toml``).

The numbers in this file are **calibrated from the real backfilled data** (plan
02-05) and then frozen by commit (D-09, D-11) — they are never invented at
planning time. This loader only enforces their *shape and floor rules*:

* ``completeness_min_pct`` cannot drop below 99 (D-11's eligibility gate),
* ``history_min_days`` cannot drop below 365 (the >=1-year rule),
* ``volume_floor_usdt`` must be positive and ``spread_cap_bps`` non-negative,
* each of the three timeframes has its own per-field bps tolerance with a
  non-zero floor (a 0 bps tolerance would flag floating-point noise), and
* ``calibrated_at`` / ``git_sha`` must be present so the provenance of the frozen
  numbers is auditable.

There is no default for any field: an omitted threshold is a rejected config, not
a silently-guessed one.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.configs import load_toml_model

__all__ = ["Thresholds", "ToleranceSet", "load_thresholds"]

_TIMEFRAMES = {"1h", "4h", "1d"}
_CLOSE_FLOOR_BPS = Decimal("5")


class ToleranceSet(BaseModel):
    """Per-field cross-exchange tolerance, in basis points of the reference price."""

    model_config = ConfigDict(extra="forbid")

    close: Decimal = Field(gt=0)
    open: Decimal = Field(gt=0)
    high: Decimal = Field(gt=0)
    low: Decimal = Field(gt=0)

    @model_validator(mode="after")
    def _floors(self) -> ToleranceSet:
        """Reject a degenerate set: close floored, extremes no tighter than close."""
        if self.close < _CLOSE_FLOOR_BPS:
            raise ValueError(
                f"close tolerance {self.close} bps is below the {_CLOSE_FLOOR_BPS} bps floor"
            )
        if self.high < self.close:
            raise ValueError(
                f"high tolerance ({self.high}) must be >= close tolerance ({self.close})"
            )
        if self.low < self.close:
            raise ValueError(
                f"low tolerance ({self.low}) must be >= close tolerance ({self.close})"
            )
        return self


class Thresholds(BaseModel):
    """The frozen admission floors/caps and per-timeframe tolerances."""

    model_config = ConfigDict(extra="forbid")

    calibrated_at: date
    git_sha: str = Field(min_length=7, description="commit the numbers were frozen at")
    completeness_min_pct: Decimal = Field(ge=99)
    history_min_days: int = Field(ge=365)
    volume_floor_usdt: Decimal = Field(gt=0)
    spread_cap_bps: Decimal = Field(ge=0)
    tolerances: dict[str, ToleranceSet]

    @model_validator(mode="after")
    def _all_timeframes(self) -> Thresholds:
        """All three timeframes must be present — a missing one is never defaulted."""
        if set(self.tolerances) != _TIMEFRAMES:
            raise ValueError(
                f"tolerances must define exactly {sorted(_TIMEFRAMES)}; "
                f"got {sorted(self.tolerances)}"
            )
        return self


def load_thresholds(path) -> tuple[Thresholds, str]:
    """Load and validate ``screening_thresholds.toml``; return ``(thresholds, hash)``."""
    return load_toml_model(path, Thresholds)
