"""candles

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07

Candle identity key is (exchange, instrument, timeframe, open_time) (D-03).
All prices/volume are NUMERIC — never float (D-06). No close_time column: the
close time is derived everywhere from open_time + timeframe_interval(timeframe)
(RESEARCH §Pattern 3).
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.candles (
            exchange    text NOT NULL REFERENCES public.exchanges(code),
            instrument  text NOT NULL REFERENCES public.instruments(symbol),
            timeframe   text NOT NULL CHECK (timeframe IN ('1h','4h','1d')),
            open_time   timestamptz NOT NULL,
            open        numeric(28,12) NOT NULL,
            high        numeric(28,12) NOT NULL,
            low         numeric(28,12) NOT NULL,
            close       numeric(28,12) NOT NULL,
            volume      numeric(38,12) NOT NULL,
            ingested_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (exchange, instrument, timeframe, open_time),
            CONSTRAINT candle_ohlc_sane CHECK (
                high >= low AND high >= open AND high >= close
                AND low <= open AND low <= close AND open > 0
            )
        )
        """
    )
    op.execute(
        """
        CREATE INDEX candles_lookup_idx
            ON public.candles (instrument, timeframe, open_time DESC)
        """
    )
    # Belt-and-braces: a newly created role holds no table privileges, but make
    # the intent explicit that PUBLIC has nothing on candles.
    op.execute("REVOKE ALL ON TABLE public.candles FROM PUBLIC")


def downgrade() -> None:
    op.execute("DROP TABLE public.candles")
