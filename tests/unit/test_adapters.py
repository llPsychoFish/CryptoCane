"""Per-venue adapter unit tests on captured real responses (no network).

Fixtures under ``tests/fixtures/`` are captured verbatim from the live APIs on
2026-12-10 (capture command recorded in 02-03-SUMMARY.md). They are never
hand-written or edited (Pitfall 13); nothing here reaches the network.
"""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import ccxt

from app.ingest.adapters import (
    QUOTE_VOLUME_INDEX,
    make_client,
    normalize_rows,
    sum_quote_volume,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _load(pattern: str):
    path = sorted(FIXTURES.glob(pattern))[-1]
    return json.loads(path.read_text(encoding="utf-8"))


def _bybit_rows() -> list[list]:
    return _load("bybit/bybit_1d_*.json")["result"]["list"]


def _okx_rows(name: str) -> list[list]:
    return _load(f"okx/{name}.json")["data"]


def _binance_rows() -> list[list]:
    return _load("binance/binance_1d_*.json")


def test_quote_volume_indices_are_per_venue():
    assert QUOTE_VOLUME_INDEX == {"binance": 7, "bybit": 6, "okx": 7}


def test_binance_is_oldest_first_bybit_okx_newest_first():
    binance = _binance_rows()
    assert [row[0] for row in binance] == sorted(row[0] for row in binance)

    for rows in (_bybit_rows(), _okx_rows("okx_1d_1Dutc_*")):
        # Raw payloads arrive newest-first...
        assert rows[0][0] > rows[-1][0]
        # ...and normalise to ascending.
        ascending = normalize_rows(rows)
        assert [row[0] for row in ascending] == sorted(row[0] for row in rows)


def test_quote_volume_reads_raw_field_and_drops_forming_bar():
    days = 30
    for venue, rows in (
        ("binance", _binance_rows()),
        ("bybit", _bybit_rows()),
        ("okx", _okx_rows("okx_1d_1Dutc_*")),
    ):
        index = QUOTE_VOLUME_INDEX[venue]
        if venue == "binance":
            completed = rows[:-1]
            recent = completed[-days:]
        else:
            completed = rows[1:]
            recent = completed[:days]
        expected = sum((Decimal(str(row[index])) for row in recent), Decimal("0"))
        assert sum_quote_volume(venue, rows, days) == expected

        # close × volume would not equal the published quote-volume sum.
        approx = sum(
            (Decimal(str(row[4])) * Decimal(str(row[5])) for row in recent),
            Decimal("0"),
        )
        assert sum_quote_volume(venue, rows, days) != approx


def test_forming_bar_is_excluded_from_quote_volume():
    # With days=1, only the most recent *closed* bar counts.
    rows = _bybit_rows()
    idx = QUOTE_VOLUME_INDEX["bybit"]
    assert sum_quote_volume("bybit", rows, 1) == Decimal(str(rows[1][idx]))
    # The forming first row is deliberately not what we summed.
    assert Decimal(str(rows[0][idx])) != Decimal(str(rows[1][idx]))


def test_make_client_okx_sets_utc_timezone(monkeypatch):
    # No network: make_markets is only there to prime symbol metadata.
    monkeypatch.setattr(ccxt.okx, "load_markets", lambda self, *a, **k: None)
    client = make_client("okx")
    assert client.options["fetchOHLCV"]["timezone"] == "UTC"
