"""upsert_closed: reject open_time not aligned to the timeframe grid

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08

WR-04: the write gate validated closure but accepted any already-closed
``open_time``. A feed could therefore store the same logical bar at an offset
(e.g. 10:30 for '1h', or 03:00 for '4h') because ``open_time + tf`` was still in
the past. Since the PK is the exact ``open_time``, that silently duplicates bars
and corrupts counts and BarView/backtest assumptions.

This replaces ``upsert_closed`` with an alignment check: ``open_time`` must be an
exact multiple of the timeframe interval measured from the UTC epoch. The check
is placed after the NULL/unknown-timeframe gates (so the divisor is non-NULL) and
before the insert. ``CREATE OR REPLACE`` keeps the existing ownership and ACL, so
the ingest-only EXECUTE grant from 0003 survives.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FUNCTION = """
    CREATE OR REPLACE FUNCTION public.upsert_closed(
        p_exchange   text,
        p_instrument text,
        p_timeframe  text,
        p_open_time  timestamptz,
        p_open       numeric,
        p_high       numeric,
        p_low        numeric,
        p_close      numeric,
        p_volume     numeric
    ) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    DECLARE
        v_close        timestamptz;
        v_open         numeric;
        v_high         numeric;
        v_low          numeric;
        v_close_stored numeric;
        v_volume       numeric;
        v_diff         text;
    BEGIN
        -- Reject NULL inputs before any interval math: a NULL open_time or
        -- timeframe would make v_close NULL and masquerade as "unknown
        -- timeframe", while NULL numerics would produce a confusing downstream
        -- error. One explicit gate.
        IF p_exchange IS NULL OR p_instrument IS NULL OR p_timeframe IS NULL
           OR p_open_time IS NULL OR p_open IS NULL OR p_high IS NULL
           OR p_low IS NULL OR p_close IS NULL OR p_volume IS NULL THEN
            RAISE EXCEPTION
                'upsert_closed NULL input: exch=% instr=% tf=% open_time=%',
                p_exchange, p_instrument, p_timeframe, p_open_time
                USING ERRCODE = 'check_violation';
        END IF;

        v_close := p_open_time + public.timeframe_interval(p_timeframe);
        IF v_close IS NULL THEN
            RAISE EXCEPTION 'unknown timeframe %', p_timeframe
                USING ERRCODE = 'check_violation';
        END IF;

        -- Alignment: open_time must sit exactly on the timeframe grid measured
        -- from the UTC epoch, so a feed cannot store the same logical bar at a
        -- different offset (the PK is the exact open_time). Runs after the gate
        -- above, so the modulus divisor is non-NULL for a valid timeframe.
        IF mod(extract(epoch FROM p_open_time),
               extract(epoch FROM public.timeframe_interval(p_timeframe))) <> 0 THEN
            RAISE EXCEPTION 'unaligned open_time % for timeframe %',
                p_open_time, p_timeframe
                USING ERRCODE = 'check_violation';
        END IF;

        IF v_close > now() THEN
            RAISE EXCEPTION 'unclosed bar: % % % closes % (now %)',
                p_exchange, p_instrument, p_timeframe, v_close, now()
                USING ERRCODE = 'check_violation';
        END IF;

        -- Append-only: compare, warn on drift, never overwrite (T-01-12).
        SELECT c.open, c.high, c.low, c.close, c.volume
          INTO v_open, v_high, v_low, v_close_stored, v_volume
          FROM public.candles c
         WHERE c.exchange = p_exchange
           AND c.instrument = p_instrument
           AND c.timeframe = p_timeframe
           AND c.open_time = p_open_time;
        IF FOUND THEN
            v_diff := concat_ws(', ',
                CASE WHEN v_open         IS DISTINCT FROM p_open   THEN 'open'   END,
                CASE WHEN v_high         IS DISTINCT FROM p_high   THEN 'high'   END,
                CASE WHEN v_low          IS DISTINCT FROM p_low    THEN 'low'    END,
                CASE WHEN v_close_stored IS DISTINCT FROM p_close  THEN 'close'  END,
                CASE WHEN v_volume       IS DISTINCT FROM p_volume THEN 'volume' END);
            IF v_diff <> '' THEN
                RAISE WARNING
                    'upsert_closed mismatch for (%) % % @ %: differing column(s) [%]',
                    p_exchange, p_instrument, p_timeframe, p_open_time, v_diff;
            END IF;
        END IF;

        -- Race-safety unchanged: a concurrent insert between the SELECT and
        -- this INSERT may skip the mismatch warning; ON CONFLICT still
        -- prevents any overwrite. Accepted.
        INSERT INTO public.candles
            (exchange, instrument, timeframe, open_time, open, high, low, close, volume)
        VALUES
            (p_exchange, p_instrument, p_timeframe, p_open_time,
             p_open, p_high, p_low, p_close, p_volume)
        ON CONFLICT (exchange, instrument, timeframe, open_time) DO NOTHING;

        RETURN FOUND;  -- true ⇔ a new row landed
    END
    $$
"""


def upgrade() -> None:
    op.execute(_FUNCTION)


def downgrade() -> None:
    # Restore the 0003 behaviour (closure-only) by replacing with the function
    # body from revision 0003 (without the alignment block).
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.upsert_closed(
            p_exchange   text,
            p_instrument text,
            p_timeframe  text,
            p_open_time  timestamptz,
            p_open       numeric,
            p_high       numeric,
            p_low        numeric,
            p_close      numeric,
            p_volume     numeric
        ) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE
            v_close        timestamptz;
            v_open         numeric;
            v_high         numeric;
            v_low          numeric;
            v_close_stored numeric;
            v_volume       numeric;
            v_diff         text;
        BEGIN
            IF p_exchange IS NULL OR p_instrument IS NULL OR p_timeframe IS NULL
               OR p_open_time IS NULL OR p_open IS NULL OR p_high IS NULL
               OR p_low IS NULL OR p_close IS NULL OR p_volume IS NULL THEN
                RAISE EXCEPTION
                    'upsert_closed NULL input: exch=% instr=% tf=% open_time=%',
                    p_exchange, p_instrument, p_timeframe, p_open_time
                    USING ERRCODE = 'check_violation';
            END IF;

            v_close := p_open_time + public.timeframe_interval(p_timeframe);
            IF v_close IS NULL THEN
                RAISE EXCEPTION 'unknown timeframe %', p_timeframe
                    USING ERRCODE = 'check_violation';
            END IF;

            IF v_close > now() THEN
                RAISE EXCEPTION 'unclosed bar: % % % closes % (now %)',
                    p_exchange, p_instrument, p_timeframe, v_close, now()
                    USING ERRCODE = 'check_violation';
            END IF;

            SELECT c.open, c.high, c.low, c.close, c.volume
              INTO v_open, v_high, v_low, v_close_stored, v_volume
              FROM public.candles c
             WHERE c.exchange = p_exchange
               AND c.instrument = p_instrument
               AND c.timeframe = p_timeframe
               AND c.open_time = p_open_time;
            IF FOUND THEN
                v_diff := concat_ws(', ',
                    CASE WHEN v_open         IS DISTINCT FROM p_open   THEN 'open'   END,
                    CASE WHEN v_high         IS DISTINCT FROM p_high   THEN 'high'   END,
                    CASE WHEN v_low          IS DISTINCT FROM p_low    THEN 'low'    END,
                    CASE WHEN v_close_stored IS DISTINCT FROM p_close  THEN 'close'  END,
                    CASE WHEN v_volume       IS DISTINCT FROM p_volume THEN 'volume' END);
                IF v_diff <> '' THEN
                    RAISE WARNING
                        'upsert_closed mismatch for (%) % % @ %: differing column(s) [%]',
                        p_exchange, p_instrument, p_timeframe, p_open_time, v_diff;
                END IF;
            END IF;

            INSERT INTO public.candles
                (exchange, instrument, timeframe, open_time, open, high, low, close, volume)
            VALUES
                (p_exchange, p_instrument, p_timeframe, p_open_time,
                 p_open, p_high, p_low, p_close, p_volume)
            ON CONFLICT (exchange, instrument, timeframe, open_time) DO NOTHING;

            RETURN FOUND;
        END
        $$
        """
    )
