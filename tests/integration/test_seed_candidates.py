"""Candidate-coin seed migration (plan 02-03, task 1).

Runs as the owner role against ``cryptocane_test``. It applies the shared
``app.seed.apply_seed`` twice to prove the new 5 candidates are idempotent, then
asserts every candidate resolves to the correct native symbol on all three
exchanges (PATTERNS conflict #3: the candidate coins must exist before they can
be backfilled through the same code path).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.seed import COINS, apply_seed

pytestmark = pytest.mark.db

CANDIDATES = ["LINK", "LTC", "AVAX", "SUI", "TON"]
NATIVE = {
    "binance": "{coin}USDT",
    "bybit": "{coin}USDT",
    "okx": "{coin}-USDT",
}
MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "alembic"
    / "versions"
    / "0008_seed_candidate_coins.py"
)


async def _apply_seed_twice(owner_dsn: str) -> None:
    engine = create_async_engine(owner_dsn)
    try:
        for _ in range(2):
            async with engine.begin() as conn:
                await conn.run_sync(apply_seed)
    finally:
        await engine.dispose()


async def test_seed_is_idempotent_and_candidates_resolve(test_dsns, owner_conn):
    await _apply_seed_twice(test_dsns["owner"])

    instruments = await owner_conn.fetchval("SELECT count(*) FROM public.instruments")
    symbols = await owner_conn.fetchval("SELECT count(*) FROM public.instrument_symbols")
    assert instruments == 13
    assert symbols == 39

    # COINS is the single source of truth and now includes all five candidates.
    assert sorted(COINS) == sorted(
        ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "TRX", *CANDIDATES]
    )

    for coin in CANDIDATES:
        instrument = f"{coin}/USDT"
        rows = await owner_conn.fetch(
            "SELECT exchange, native_symbol FROM public.instrument_symbols "
            "WHERE instrument = $1 ORDER BY exchange",
            instrument,
        )
        mapping = {row["exchange"]: row["native_symbol"] for row in rows}
        assert set(mapping) == {"binance", "bybit", "okx"}
        for exchange, template in NATIVE.items():
            assert mapping[exchange] == template.format(coin=coin)


def test_migration_revises_0007_and_has_narrow_downgrade():
    text = MIGRATION.read_text(encoding="utf-8")
    assert re.search(r'down_revision:\s*[^=]+=\s*"0007"', text)
    assert re.search(r'revision:\s*str\s*=\s*"0008"', text)
    # The downgrade only touches candidate rows — never a blanket delete.
    assert "DELETE FROM public.instrument_symbols" in text
    assert "DELETE FROM public.instruments" in text
    assert "WHERE instrument IN (" in text
