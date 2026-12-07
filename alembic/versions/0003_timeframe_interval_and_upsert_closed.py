"""timeframe_interval + upsert_closed guard (the only candle write path)

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-07

D-07/D-08: the closed-candle rule is enforced by PostgreSQL privileges, not by
application convention. Runtime roles get no table DML; the ingest role gets
EXECUTE on upsert_closed only. SECURITY DEFINER + fixed search_path (pg_temp
last) + schema-qualified public.candles. No explicit BEGIN/COMMIT — Alembic runs
the whole revision in one transaction, so CREATE + REVOKE/GRANT are atomic.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPSERT_SIG = (
    "public.upsert_closed(text,text,text,timestamptz,"
    "numeric,numeric,numeric,numeric,numeric)"
)


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION public.timeframe_interval(tf text) RETURNS interval
        LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
            SELECT CASE tf WHEN '1h' THEN interval '1 hour'
                           WHEN '4h' THEN interval '4 hours'
                           WHEN '1d' THEN interval '1 day' END
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION public.upsert_closed(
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
    )

    # Function EXECUTE is granted to PUBLIC by default; revoke it and grant only
    # to the ingest role (T-01-03). App needs timeframe_interval for inspect.
    op.execute(f"REVOKE ALL ON FUNCTION {UPSERT_SIG} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {UPSERT_SIG} TO cryptocane_ingest")
    op.execute(
        "REVOKE EXECUTE ON FUNCTION public.timeframe_interval(text) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.timeframe_interval(text) "
        "TO cryptocane_ingest, cryptocane_app"
    )
    # Runtime read access (inspect). Write access is intentionally absent.
    op.execute(
        "GRANT SELECT ON public.candles TO cryptocane_ingest, cryptocane_app"
    )


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {UPSERT_SIG}")
    op.execute("DROP FUNCTION public.timeframe_interval(text)")
