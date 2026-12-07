"""seed reference data (exchanges, instruments, instrument_symbols)

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-07

Idempotent seed shared with `python -m app.cli seed` (D-10). Statements live in
app/seed.py so the migration and the CLI cannot drift.
"""
from collections.abc import Sequence

from alembic import op
from app.seed import apply_seed

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    apply_seed(op.get_bind())


def downgrade() -> None:
    # Only remove the symbol mapping here: exchanges/instruments may still be
    # referenced by candles, and dropping to base removes all tables anyway.
    op.execute("DELETE FROM public.instrument_symbols")
