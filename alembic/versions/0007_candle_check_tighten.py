"""candles: tighten candle_ohlc_sane (positive close/low, non-negative volume)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-08

WR-05: the original CHECK only required ``open > 0`` plus high/low ordering, so a
candle with a negative ``close``/``low`` or negative ``volume`` passed the single
write gate and could silently poison indicators and P&L. The schema is declared
final, so this is the last place to catch it. Drop and re-add the constraint with
``close > 0``, ``low > 0`` and ``volume >= 0`` (``high >= open/close/low`` and
``low <= open/close`` already imply ``high >= max(open, close, low)``).
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TIGHT = """
    ALTER TABLE public.candles ADD CONSTRAINT candle_ohlc_sane CHECK (
        high >= low AND high >= open AND high >= close
        AND low <= open AND low <= close
        AND open > 0 AND close > 0 AND low > 0 AND volume >= 0
    )
"""

_ORIGINAL = """
    ALTER TABLE public.candles ADD CONSTRAINT candle_ohlc_sane CHECK (
        high >= low AND high >= open AND high >= close
        AND low <= open AND low <= close AND open > 0
    )
"""


def upgrade() -> None:
    op.execute("ALTER TABLE public.candles DROP CONSTRAINT candle_ohlc_sane")
    op.execute(_TIGHT)


def downgrade() -> None:
    op.execute("ALTER TABLE public.candles DROP CONSTRAINT candle_ohlc_sane")
    op.execute(_ORIGINAL)
