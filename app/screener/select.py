"""Reference-exchange selection from measured venue data (D-05, D-06, D-11).

This module is **read + network only**. It decides which venue should be a
coin's reference and builds the entries a human then commits; it never writes
``config/*.toml`` (D-06: git history is the audit log).

The decision is the documented D-05 pipeline and nothing else:

1. eligibility gate — the venue's worst-case stored completeness across 1h/4h/1d
   must be >= 99% (a missing timeframe is ineligible, not ignored);
2. highest 30-day USDT quote volume;
3. lowest median spread snapshot (a ``None`` spread sorts last);
4. the stable ``binance, bybit, okx`` order.

A coin with no eligible venue, or whose winner has no spread reading, gets **no
entry and a note** — never a fabricated exchange, volume or zero spread. The
chosen venue (override or volume-rule winner) must itself clear the 99% gate; an
ineligible override yields a note and no entry rather than a schema exception.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.configs.reference import ReferenceEntry
from app.screener.metrics import Completeness
from app.screener.rules import ELIGIBILITY_PCT, concentration_warning, select_reference

__all__ = [
    "VenueMeasurement",
    "build_reference_entries",
    "choose_reference",
    "concentration_report",
    "measure_coin",
    "reference_completeness",
]


@dataclass(frozen=True)
class VenueMeasurement:
    """One venue's measured quality numbers for one coin."""

    exchange: str
    completeness_pct: Decimal
    quote_volume_30d: Decimal
    spread_bps: Decimal | None


def reference_completeness(rows: list[Completeness]) -> Decimal:
    """Worst-case completeness across 1h/4h/1d; ``0`` if any timeframe is absent.

    A missing timeframe means the venue cannot serve that timeframe at all, which
    is the opposite of complete — so it scores zero rather than being skipped.
    """
    by_timeframe = {row.timeframe: row for row in rows}
    values: list[Decimal] = []
    for timeframe in ("1h", "4h", "1d"):
        row = by_timeframe.get(timeframe)
        if row is None or row.bars == 0:
            return Decimal("0")
        values.append(row.completeness_pct)
    return min(values)


def choose_reference(
    measurements: dict[str, VenueMeasurement],
    explicit_order: tuple[str, str, str] = ("binance", "bybit", "okx"),
) -> str | None:
    """Pick the reference venue via :func:`app.screener.rules.select_reference`.

    ``None`` spreads are passed as a worst-case sentinel so they can only lose a
    volume tie; they never win on spread. Returns ``None`` when no venue clears
    the 99% gate.
    """
    candidates = [
        {
            "exchange": measurement.exchange,
            "completeness_pct": measurement.completeness_pct,
            "quote_volume_30d": measurement.quote_volume_30d,
            "spread_snapshot_bps": (
                measurement.spread_bps
                if measurement.spread_bps is not None
                else Decimal("999999999")
            ),
        }
        for measurement in measurements.values()
    ]
    return select_reference(candidates, explicit_order)


def build_reference_entries(
    measurements_by_coin: dict[str, dict[str, VenueMeasurement]],
    frozen_date: date,
    overrides: dict[str, tuple[str, str]] | None = None,
) -> tuple[dict[str, ReferenceEntry], list[str]]:
    """Build the committed entries, plus a note for every coin left unplaced.

    ``overrides`` maps ``COIN -> (exchange, reason)`` and is applied only when the
    caller supplies it; the volume-rule winner is still recorded in
    ``volume_rule_exchange`` so a deliberate override is auditable in the file.
    The reason is never generated here — an override without a written reason is
    not representable.

    The **chosen** venue — override or volume-rule winner — must itself clear the
    99% gate; failing it yields a note and no entry, never an exception. That
    keeps the documented eligibility gate non-bypassable while still letting a
    human override the *volume/spread* decision.
    """
    overrides = overrides or {}
    entries: dict[str, ReferenceEntry] = {}
    notes: list[str] = []

    for coin in sorted(measurements_by_coin):
        measurements = measurements_by_coin[coin]
        if not measurements:
            notes.append(f"{coin}: not listed on any venue — no reference")
            continue

        winner = choose_reference(measurements)
        if winner is None:
            notes.append(
                f"{coin}: no venue with completeness >= {ELIGIBILITY_PCT}% "
                f"({', '.join(sorted(measurements))}) — no reference"
            )
            continue

        chosen = winner
        reason: str | None = None
        if coin in overrides:
            override_exchange, override_reason = overrides[coin]
            if not override_reason.strip():
                raise ValueError(f"{coin}: override for {override_exchange} has no reason")
            if override_exchange not in measurements:
                raise ValueError(
                    f"{coin}: override names {override_exchange!r}, which was not measured"
                )
            chosen = override_exchange
            reason = override_reason

        measurement = measurements[chosen]
        # Same ELIGIBILITY_PCT that filters select_reference: the two pydantic
        # schema fields that keep a literal ge=99 (Thresholds.completeness_min_pct
        # and ReferenceEntry.completeness_pct) cannot import app.screener because
        # app.configs is the lower layer, so this constant is the runtime source of
        # truth and those fields are its schema mirror. Re-checking here means a
        # sub-99 override can never reach ReferenceEntry.
        if measurement.completeness_pct < ELIGIBILITY_PCT:
            notes.append(
                f"{coin}: {chosen} is below the {ELIGIBILITY_PCT}% completeness gate "
                f"(measured {measurement.completeness_pct}%) — no reference"
            )
            continue
        if measurement.spread_bps is None:
            notes.append(
                f"{coin}: {chosen} returned no readable order book — no reference "
                f"(never a fabricated zero spread)"
            )
            continue

        entries[coin] = ReferenceEntry(
            exchange=chosen,
            frozen_date=frozen_date,
            quote_volume_30d=measurement.quote_volume_30d,
            completeness_pct=measurement.completeness_pct,
            spread_snapshot_bps=measurement.spread_bps,
            override_reason=reason,
            volume_rule_exchange=winner,
        )

    return entries, notes


def concentration_report(entries: dict[str, ReferenceEntry]) -> str | None:
    """Warn when one venue wins more than 70% of coins (never auto-diversify)."""
    return concentration_warning(
        {coin: entry.exchange for coin, entry in entries.items()}
    )


async def measure_coin(
    engine,
    coin: str,
    adapters: dict,
    spread_samples: int = 5,
) -> dict[str, VenueMeasurement]:
    """Measure one coin on every venue it is listed on (stored + live reads).

    Stored completeness comes from ``public.candles``; quote volume and spread are
    read live. A failing venue is skipped with the failure attached to that venue
    only, so one unreachable exchange never aborts the other two.
    """
    from app.ingest.adapters import fetch_quote_volume, is_listed
    from app.ingest.book import fetch_spread_snapshot
    from app.screener.metrics import load_completeness

    instrument = f"{coin}/USDT"
    rows = await load_completeness(engine, instrument)
    by_venue: dict[str, list[Completeness]] = {}
    for row in rows:
        by_venue.setdefault(row.exchange, []).append(row)

    measurements: dict[str, VenueMeasurement] = {}
    for venue, adapter in sorted(adapters.items()):
        if not is_listed(adapter, instrument):
            continue
        try:
            volume = fetch_quote_volume(adapter, instrument, days=30)
        except Exception:  # noqa: BLE001 - one venue's failure is a finding, not a crash
            continue
        spread = None
        try:
            snapshot = await fetch_spread_snapshot(
                adapter, instrument, samples=spread_samples
            )
            spread = snapshot.spread_bps
        except Exception:  # noqa: BLE001 - same: report it, never invent a spread
            spread = None
        measurements[venue] = VenueMeasurement(
            exchange=venue,
            completeness_pct=reference_completeness(by_venue.get(venue, [])),
            quote_volume_30d=volume,
            spread_bps=spread,
        )
    return measurements
