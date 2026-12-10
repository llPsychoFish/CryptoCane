"""The frozen reference-map schema and loader (``config/reference_exchanges.toml``).

D-06 freezes **one reference exchange per coin**, chosen by a data-quality gate
(completeness >= 99%) then highest 30-day USDT quote volume (spread as tie-break).
The committed file records the chosen exchange plus the numbers behind the choice
and, when a human overrode the volume rule, a written ``override_reason``.

This module is the single schema that every entry point validates against, so
"the app refuses to boot on a bad map" is one code path. It is deliberately
strict: ``extra="forbid"`` turns a typo'd key (``exchnage``) into a load failure
instead of silently ignoring it (T-02-05).
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.configs import ConfigError, load_toml_model

if TYPE_CHECKING:  # avoid an import cycle: universe does not need reference
    from app.configs.universe import CoinUniverse

__all__ = [
    "ReferenceEntry",
    "ReferenceMap",
    "load_reference_map",
    "volume_rule_winner",
]

_EXCHANGES = ("binance", "bybit", "okx")
_EXCHANGE_ORDER = {name: rank for rank, name in enumerate(_EXCHANGES)}


class ReferenceEntry(BaseModel):
    """One coin's frozen reference exchange and the metrics behind it."""

    model_config = ConfigDict(extra="forbid")

    exchange: Literal["binance", "bybit", "okx"]
    frozen_date: date
    quote_volume_30d: Decimal = Field(gt=0, description="30-day USDT quote volume")
    completeness_pct: Decimal = Field(ge=99, description="eligible only above 99%")
    spread_snapshot_bps: Decimal = Field(ge=0, description="median order-book spread")
    override_reason: str | None = None
    # The exchange the *volume rule* would have selected, recorded so a human
    # override is auditable within the file: if it differs from ``exchange`` an
    # ``override_reason`` is mandatory. Optional because the rule's pick is not
    # always stored; when present the rule is enforced.
    volume_rule_exchange: Literal["binance", "bybit", "okx"] | None = None

    @model_validator(mode="after")
    def _not_future(self) -> ReferenceEntry:
        if self.frozen_date > date.today():
            raise ValueError(
                f"frozen_date {self.frozen_date.isoformat()} is in the future"
            )
        return self


def volume_rule_winner(entries: dict[str, ReferenceEntry]) -> dict[str, str]:
    """Return the volume-rule winner exchange per coin.

    ``entries`` maps ``"<COIN>"`` (a single known winner) or ``"<COIN>@<exchange>"``
    (competing candidates) to an :class:`ReferenceEntry`. When a coin has several
    candidates the highest ``quote_volume_30d`` wins, tie-broken by the lower
    ``spread_snapshot_bps`` and finally by the stable ``binance, bybit, okx``
    order — never by dict iteration order (determinism, D-11).
    """
    groups: dict[str, list[tuple[str, ReferenceEntry]]] = {}
    for key, entry in entries.items():
        coin, _, suffix = key.partition("@")
        exchange = suffix or entry.exchange
        groups.setdefault(coin, []).append((exchange, entry))

    winners: dict[str, str] = {}
    for coin, candidates in groups.items():
        candidates.sort(
            key=lambda pair: (
                -pair[1].quote_volume_30d,
                pair[1].spread_snapshot_bps,
                _EXCHANGE_ORDER.get(pair[0], len(_EXCHANGES)),
            )
        )
        winners[coin] = candidates[0][0]
    return winners


class ReferenceMap(BaseModel):
    """The whole frozen map: one entry per coin, keyed by ticker."""

    model_config = ConfigDict(extra="forbid")

    frozen_at: date
    coins: dict[str, ReferenceEntry]

    @model_validator(mode="after")
    def _check_overrides(self) -> ReferenceMap:
        """A deliberate override away from the volume rule must carry a reason."""
        for coin, entry in self.coins.items():
            rule_winner = entry.volume_rule_exchange
            if (
                rule_winner is not None
                and entry.exchange != rule_winner
                and not (entry.override_reason and entry.override_reason.strip())
            ):
                raise ValueError(
                    f"coin {coin}: exchange {entry.exchange!r} differs from the "
                    f"volume-rule winner {rule_winner!r} but has no override_reason"
                )
        return self

    def cross_validate(self, universe: CoinUniverse) -> None:
        """Enforce the cross-file rules against the admitted universe (D-13).

        Every ``role = "launch"`` coin must have exactly one reference entry, and
        every reference entry must name a coin present in the universe. Raises
        :class:`ConfigError` naming the offending coin(s).
        """
        launch = {coin for coin, entry in universe.coins.items() if entry.role == "launch"}
        missing = sorted(launch - set(self.coins))
        if missing:
            raise ConfigError(
                f"reference map missing an entry for launch coin(s): {missing}"
            )

        unknown = sorted(set(self.coins) - set(universe.coins))
        if unknown:
            raise ConfigError(
                f"reference map names coin(s) absent from the universe: {unknown}"
            )


def load_reference_map(path) -> tuple[ReferenceMap, str]:
    """Load and validate ``reference_exchanges.toml``; return ``(map, hash)``."""
    return load_toml_model(path, ReferenceMap)
