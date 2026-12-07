"""exchanges, instruments, instrument_symbols, markets

Revision ID: 0001
Revises:
Create Date: 2026-12-07

Canonical instruments keyed by the ccxt unified symbol (D-01) plus the
per-exchange native-symbol mapping (D-02). Markets is created empty; tick/lot
sizes are exchange metadata fetched in Phase 2.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.exchanges (
            code          text PRIMARY KEY,
            name          text NOT NULL,
            taker_fee_bps numeric(6,2) NOT NULL DEFAULT 10.00,
            maker_fee_bps numeric(6,2) NOT NULL DEFAULT 10.00
        )
        """
    )
    op.execute(
        """
        CREATE TABLE public.instruments (
            symbol             text PRIMARY KEY,
            base               text NOT NULL,
            quote              text NOT NULL,
            reference_exchange text REFERENCES public.exchanges(code),
            active             boolean NOT NULL DEFAULT true
        )
        """
    )
    op.execute(
        """
        CREATE TABLE public.instrument_symbols (
            exchange      text NOT NULL REFERENCES public.exchanges(code),
            instrument    text NOT NULL REFERENCES public.instruments(symbol),
            native_symbol text NOT NULL,
            PRIMARY KEY (exchange, instrument),
            UNIQUE (exchange, native_symbol)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE public.markets (
            exchange   text NOT NULL REFERENCES public.exchanges(code),
            instrument text NOT NULL REFERENCES public.instruments(symbol),
            tick_size  numeric(28,12) NOT NULL,
            lot_size   numeric(28,12),
            active     boolean NOT NULL DEFAULT true,
            PRIMARY KEY (exchange, instrument)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE public.markets")
    op.execute("DROP TABLE public.instrument_symbols")
    op.execute("DROP TABLE public.instruments")
    op.execute("DROP TABLE public.exchanges")
