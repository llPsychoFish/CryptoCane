"""The admitted coin universe (``config/coin_universe.toml``, D-13).

Each coin carries a ``role``: ``launch`` coins were seeded in Phase 1 and are the
screener's baseline; ``candidate`` coins are being evaluated for admission. The
set of roles is validated here so a stray or missing coin fails loudly rather
than silently changing what the screener ranks.
"""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

from app.configs import load_toml_model

__all__ = ["CoinEntry", "CoinUniverse", "load_universe"]

# The frozen launch set (Phase 1 seed) and candidate set (Phase 2 research).
LAUNCH_COINS = frozenset({"BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "TRX"})
# 2026-12-14: TON retired from candidates — see reports/screener-2026-12-14.md.
# It was stored on Binance only (fails listed>=2of3), its series ended 2026-06-30
# after the rename to GRAM (fails fresh<=3d), and its order book returned no
# readable spread. The seeded TON/USDT instrument and its stored candles remain
# as the evidence; only universe membership is removed. The validator below is
# deliberately NOT relaxed — a coin outside these two sets still fails loudly.
CANDIDATE_COINS = frozenset({"LINK", "LTC", "AVAX", "SUI"})


class CoinEntry(BaseModel):
    """One coin and its role in the universe."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["launch", "candidate"]
    # Optional frozen metadata the report needs; never used for admission maths
    # (that comes from stored bars — RESEARCH §Directive 2 fail-safe).
    listed_since: date | None = None


class CoinUniverse(BaseModel):
    """The full coin set, keyed by ticker (``BTC``, ``ETH``, ...)."""

    model_config = ConfigDict(extra="forbid")

    coins: dict[str, CoinEntry]

    @model_validator(mode="after")
    def _check_membership(self) -> CoinUniverse:
        """Launch/candidate roles must be exactly the frozen sets, and disjoint."""
        launch = {coin for coin, entry in self.coins.items() if entry.role == "launch"}
        candidate = {
            coin for coin, entry in self.coins.items() if entry.role == "candidate"
        }

        if launch != LAUNCH_COINS:
            missing = sorted(LAUNCH_COINS - launch)
            extra = sorted(launch - LAUNCH_COINS)
            raise ValueError(
                f"launch coin set mismatch: missing={missing} unexpected={extra}; "
                f"expected exactly {sorted(LAUNCH_COINS)}"
            )
        if candidate != CANDIDATE_COINS:
            missing = sorted(CANDIDATE_COINS - candidate)
            extra = sorted(candidate - CANDIDATE_COINS)
            raise ValueError(
                f"candidate coin set mismatch: missing={missing} unexpected={extra}; "
                f"expected exactly {sorted(CANDIDATE_COINS)}"
            )
        return self


def load_universe(path) -> tuple[CoinUniverse, str]:
    """Load and validate ``coin_universe.toml``; return ``(universe, hash)``."""
    return load_toml_model(path, CoinUniverse)
