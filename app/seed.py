"""Idempotent reference-data seed shared by migration 0004 and `app.cli seed`.

Every statement is parameterised SQL with an ON CONFLICT clause keyed on the
natural PK, so re-running is a no-op (D-10). `markets` is intentionally left
empty: tick/lot sizes are exchange metadata fetched in Phase 2.
"""
from __future__ import annotations

from sqlalchemy import text

# 8 launch coins + 5 Phase 2 candidates (D-04). The launch/candidate split is a
# screener concern (config/coin_universe.toml, plan 02-06), not a separate Python
# constant — one COINS list keeps a single canonical vocabulary.
COINS = [
    "BTC",
    "ETH",
    "SOL",
    "XRP",
    "BNB",
    "DOGE",
    "ADA",
    "TRX",
    "LINK",
    "LTC",
    "AVAX",
    "SUI",
    "TON",
]

# (exchange code, display name) — matches RESEARCH §Pattern 3 and the three
# exchanges exercised by scripts/connectivity_test.py.
EXCHANGES = [
    ("binance", "Binance"),
    ("bybit", "Bybit"),
    ("okx", "OKX"),
]

_EXCHANGE_SQL = """
INSERT INTO public.exchanges (code, name, taker_fee_bps, maker_fee_bps)
VALUES (:code, :name, 10.00, 10.00)
ON CONFLICT (code) DO UPDATE
   SET name = EXCLUDED.name,
       taker_fee_bps = EXCLUDED.taker_fee_bps,
       maker_fee_bps = EXCLUDED.maker_fee_bps
"""

# reference_exchange is deliberately left NULL (frozen in Phase 2); the upsert
# never touches it, so a later phase can set it without the seed clobbering it.
_INSTRUMENT_SQL = """
INSERT INTO public.instruments (symbol, base, quote, reference_exchange, active)
VALUES (:symbol, :base, :quote, NULL, true)
ON CONFLICT (symbol) DO UPDATE
   SET base = EXCLUDED.base,
       quote = EXCLUDED.quote,
       active = EXCLUDED.active
"""

_INSTRUMENT_SYMBOL_SQL = """
INSERT INTO public.instrument_symbols (exchange, instrument, native_symbol)
VALUES (:exchange, :instrument, :native_symbol)
ON CONFLICT (exchange, instrument) DO UPDATE
   SET native_symbol = EXCLUDED.native_symbol
"""


def _build_statements() -> list[tuple[str, dict]]:
    statements: list[tuple[str, dict]] = []

    for code, name in EXCHANGES:
        statements.append((_EXCHANGE_SQL, {"code": code, "name": name}))

    for coin in COINS:
        symbol = f"{coin}/USDT"
        statements.append(
            (_INSTRUMENT_SQL, {"symbol": symbol, "base": coin, "quote": "USDT"})
        )

    for code, _name in EXCHANGES:
        for coin in COINS:
            native = f"{coin}-USDT" if code == "okx" else f"{coin}USDT"
            statements.append(
                (
                    _INSTRUMENT_SYMBOL_SQL,
                    {
                        "exchange": code,
                        "instrument": f"{coin}/USDT",
                        "native_symbol": native,
                    },
                )
            )

    return statements


SEED_STATEMENTS: list[tuple[str, dict]] = _build_statements()


def apply_seed(conn) -> None:
    """Apply every seed statement on a synchronous SQLAlchemy connection.

    Called from migration 0004 via ``op.get_bind()`` and from ``app.cli seed``
    via ``AsyncConnection.run_sync(apply_seed)``.
    """
    for sql, params in SEED_STATEMENTS:
        conn.execute(text(sql), params)
