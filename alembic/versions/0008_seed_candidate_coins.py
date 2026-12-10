"""seed the 5 Phase 2 candidate coins via the shared idempotent seed

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-10

The candidates LINK, LTC, AVAX, SUI and TON must resolve to canonical
instruments before they can be backfilled (RESEARCH finding #4). Rather than a
second constant or table, this migration extends ``app.seed.COINS`` and delegates
to the same ``apply_seed`` used by revision 0004 and ``python -m app.cli seed``,
so the two cannot drift (PATTERNS §`app/seed.py` + `alembic/versions/0008_*.py`).

The switch is idempotent: re-running the seed leaves 13 instruments and 39
``instrument_symbols`` rows. No grant is added and no table is created
(Pitfall 11) — ``scripts/verify_roles.sql`` stays exactly as Phase 1 left it.
"""
from collections.abc import Sequence

from alembic import op
from app.seed import COINS, apply_seed

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The five coins this revision introduces (everything added after the original 8).
_LAUNCH_COINS = {"BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "TRX"}
_CANDIDATES = [coin for coin in COINS if coin not in _LAUNCH_COINS]
_EXCHANGES = ("binance", "bybit", "okx")


def upgrade() -> None:
    apply_seed(op.get_bind())


def downgrade() -> None:
    # Narrow: remove only the 15 candidate symbol mappings and the 5 candidate
    # instruments. Exchanges and the 8 launch coins are untouched.
    symbols = ", ".join(f"'{coin}/USDT'" for coin in _CANDIDATES)
    exchanges = ", ".join(f"'{exchange}'" for exchange in _EXCHANGES)
    op.execute(
        "DELETE FROM public.instrument_symbols "
        f"WHERE instrument IN ({symbols}) AND exchange IN ({exchanges})"
    )
    op.execute(f"DELETE FROM public.instruments WHERE symbol IN ({symbols})")
