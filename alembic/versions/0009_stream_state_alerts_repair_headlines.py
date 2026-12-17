"""stream_state, alert_state, repair_log and headlines + their definer writers

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-17

Phase 3 durable state (D-06/D-07/D-08/D-11/D-20/D-22, DATA-08/DATA-09/OPS-03).
Phase 1 gives every future owner table SELECT-only for the runtime roles, so —
exactly as with ``upsert_closed`` (migration 0003) — writes go through small
SECURITY DEFINER functions with a fixed ``search_path = public, pg_temp``,
schema-qualified ``public.<table>`` references, ``REVOKE ALL … FROM PUBLIC`` and
EXECUTE granted to ``cryptocane_ingest`` and ``cryptocane_app``. Privileges, not
convention.

Additive only: ``public.candles`` and ``public.upsert_closed`` are untouched —
no grant is added or removed here, so the single candle write path (plan check
#1) is preserved bit-for-bit. No explicit BEGIN/COMMIT — Alembic runs the whole
revision in one transaction, so CREATE + REVOKE/GRANT are atomic.

``public.headlines`` is text + timestamps only: no sentiment, score or price
column (OPS-03; sentiment is deferred to v2).
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HEARTBEAT_SIG = (
    "public.record_heartbeat(text,text,text,timestamptz,timestamptz,text)"
)
REPAIR_SIG = (
    "public.record_repair(text,text,text,timestamptz,timestamptz,"
    "integer,integer,text)"
)
ALERT_SIG = "public.record_alert_event(text,text,text,timestamptz)"
HEADLINE_SIG = (
    "public.insert_headline(text,text,text,timestamptz,timestamptz)"
)

_NEW_FUNCTIONS = (HEARTBEAT_SIG, REPAIR_SIG, ALERT_SIG, HEADLINE_SIG)


def upgrade() -> None:
    # --- state tables (SELECT-only for runtime roles via default privileges) ---

    # D-22: heartbeat + last closed bar per stream; status marks a delisted /
    # vanished pair inactive_skipped instead of crashing the loop.
    op.execute(
        """
        CREATE TABLE public.stream_state (
            exchange        text NOT NULL,
            instrument      text NOT NULL,
            timeframe       text NOT NULL
                            CHECK (timeframe IN ('1h','4h','1d')),
            last_closed_bar timestamptz,
            next_due        timestamptz,
            status          text NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active','inactive_skipped')),
            updated_at      timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (exchange, instrument, timeframe)
        )
        """
    )

    # D-11: cooldown keyed by (subject, problem_kind); survives restarts so a
    # restart neither re-sends an alert nor forgets a cooldown.
    op.execute(
        """
        CREATE TABLE public.alert_state (
            subject          text NOT NULL,
            problem_kind     text NOT NULL,
            first_sent_at    timestamptz,
            last_sent_at     timestamptz,
            last_reminder_at timestamptz,
            state            text NOT NULL DEFAULT 'open'
                             CHECK (state IN ('open','recovered')),
            PRIMARY KEY (subject, problem_kind)
        )
        """
    )

    # D-06/D-07/D-08: repair and outage records — exchange, pair, timeframe,
    # from–to range, bars repaired, bars still missing, classification.
    op.execute(
        """
        CREATE TABLE public.repair_log (
            id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            exchange            text NOT NULL,
            instrument          text NOT NULL,
            timeframe           text NOT NULL
                                CHECK (timeframe IN ('1h','4h','1d')),
            from_time           timestamptz NOT NULL,
            to_time             timestamptz NOT NULL,
            bars_repaired       integer NOT NULL DEFAULT 0
                                CHECK (bars_repaired >= 0),
            bars_still_missing  integer NOT NULL DEFAULT 0
                                CHECK (bars_still_missing >= 0),
            kind                text NOT NULL
                                CHECK (kind IN ('venue_wide_outage','exchange_side_gap')),
            repaired_at         timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT repair_log_range_sane CHECK (from_time <= to_time)
        )
        """
    )

    # D-20/OPS-03: text + timestamps only — deliberately no sentiment, score or
    # price columns. Dedupe by canonical URL hash.
    op.execute(
        """
        CREATE TABLE public.headlines (
            url_hash     text PRIMARY KEY,
            url          text NOT NULL,
            title        text NOT NULL,
            published_at timestamptz,
            fetched_at   timestamptz NOT NULL DEFAULT now()
        )
        """
    )

    # --- SECURITY DEFINER writers (the only write path into the new tables) ---

    op.execute(
        """
        CREATE FUNCTION public.record_heartbeat(
            p_exchange        text,
            p_instrument      text,
            p_timeframe       text,
            p_last_closed_bar timestamptz,
            p_next_due        timestamptz,
            p_status          text
        ) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
            IF p_exchange IS NULL OR p_instrument IS NULL OR p_timeframe IS NULL
               OR p_status IS NULL THEN
                RAISE EXCEPTION
                    'record_heartbeat NULL input: exch=% instr=% tf=% status=%',
                    p_exchange, p_instrument, p_timeframe, p_status
                    USING ERRCODE = 'check_violation';
            END IF;

            INSERT INTO public.stream_state
                (exchange, instrument, timeframe,
                 last_closed_bar, next_due, status, updated_at)
            VALUES
                (p_exchange, p_instrument, p_timeframe,
                 p_last_closed_bar, p_next_due, p_status, now())
            ON CONFLICT (exchange, instrument, timeframe) DO UPDATE
               SET last_closed_bar = EXCLUDED.last_closed_bar,
                   next_due        = EXCLUDED.next_due,
                   status          = EXCLUDED.status,
                   updated_at      = now();
        END
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION public.record_repair(
            p_exchange            text,
            p_instrument          text,
            p_timeframe           text,
            p_from                timestamptz,
            p_to                  timestamptz,
            p_bars_repaired       integer,
            p_bars_still_missing  integer,
            p_kind                text
        ) RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE
            v_id bigint;
        BEGIN
            IF p_exchange IS NULL OR p_instrument IS NULL OR p_timeframe IS NULL
               OR p_from IS NULL OR p_to IS NULL OR p_kind IS NULL THEN
                RAISE EXCEPTION
                    'record_repair NULL input: exch=% instr=% tf=% from=% to=% kind=%',
                    p_exchange, p_instrument, p_timeframe, p_from, p_to, p_kind
                    USING ERRCODE = 'check_violation';
            END IF;

            INSERT INTO public.repair_log
                (exchange, instrument, timeframe, from_time, to_time,
                 bars_repaired, bars_still_missing, kind, repaired_at)
            VALUES
                (p_exchange, p_instrument, p_timeframe, p_from, p_to,
                 coalesce(p_bars_repaired, 0), coalesce(p_bars_still_missing, 0),
                 p_kind, now())
            RETURNING id INTO v_id;

            RETURN v_id;
        END
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION public.record_alert_event(
            p_subject      text,
            p_problem_kind text,
            p_event        text,
            p_now          timestamptz
        ) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
            IF p_subject IS NULL OR p_problem_kind IS NULL OR p_event IS NULL
               OR p_now IS NULL THEN
                RAISE EXCEPTION
                    'record_alert_event NULL input: subject=% kind=% event=% now=%',
                    p_subject, p_problem_kind, p_event, p_now
                    USING ERRCODE = 'check_violation';
            END IF;
            IF p_event NOT IN ('alerted', 'reminded', 'recovered') THEN
                RAISE EXCEPTION 'unknown alert event %', p_event
                    USING ERRCODE = 'check_violation';
            END IF;

            INSERT INTO public.alert_state AS a
                (subject, problem_kind, first_sent_at, last_sent_at,
                 last_reminder_at, state)
            VALUES
                (p_subject, p_problem_kind,
                 CASE WHEN p_event IN ('alerted', 'reminded') THEN p_now END,
                 CASE WHEN p_event IN ('alerted', 'reminded') THEN p_now END,
                 CASE WHEN p_event = 'reminded' THEN p_now END,
                 CASE WHEN p_event = 'recovered' THEN 'recovered' ELSE 'open' END)
            ON CONFLICT (subject, problem_kind) DO UPDATE
               SET first_sent_at = CASE
                       WHEN p_event = 'alerted' THEN p_now
                       WHEN p_event = 'recovered' THEN a.first_sent_at
                       ELSE coalesce(a.first_sent_at, p_now) END,
                   last_sent_at = CASE
                       WHEN p_event IN ('alerted', 'reminded') THEN p_now
                       ELSE a.last_sent_at END,
                   last_reminder_at = CASE
                       WHEN p_event = 'reminded' THEN p_now
                       ELSE a.last_reminder_at END,
                   state = CASE
                       WHEN p_event = 'recovered' THEN 'recovered'
                       ELSE 'open' END;
        END
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION public.insert_headline(
            p_url_hash     text,
            p_url          text,
            p_title        text,
            p_published_at timestamptz,
            p_fetched_at   timestamptz
        ) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
            IF p_url_hash IS NULL OR p_url IS NULL OR p_title IS NULL
               OR p_fetched_at IS NULL THEN
                RAISE EXCEPTION
                    'insert_headline NULL input: hash=% url=% title=% fetched_at=%',
                    p_url_hash, p_url, p_title, p_fetched_at
                    USING ERRCODE = 'check_violation';
            END IF;

            INSERT INTO public.headlines
                (url_hash, url, title, published_at, fetched_at)
            VALUES
                (p_url_hash, p_url, p_title, p_published_at, p_fetched_at)
            ON CONFLICT (url_hash) DO NOTHING;

            RETURN FOUND;  -- true ⇔ a new headline landed
        END
        $$
        """
    )

    # Function EXECUTE is granted to PUBLIC by default; revoke it and grant only
    # to the two runtime roles (T-03-03). Tables stay SELECT-only through the
    # Phase 1 default privileges — no table DML is granted anywhere.
    for signature in _NEW_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(
            f"GRANT EXECUTE ON FUNCTION {signature} "
            "TO cryptocane_ingest, cryptocane_app"
        )


def downgrade() -> None:
    # Narrow: drop exactly what this revision added.
    for signature in _NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
    op.execute("DROP TABLE public.headlines")
    op.execute("DROP TABLE public.repair_log")
    op.execute("DROP TABLE public.alert_state")
    op.execute("DROP TABLE public.stream_state")
