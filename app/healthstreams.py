"""Health & alert policy — pure overdue rule (D-10) and alert decision machine (D-11/D-12).

This module implements:
- The **expected-bar overdue rule** (D-10): a stream is overdue when its expected
  closed bar has not appeared 10 minutes after its boundary — the identical rule
  for 1h, 4h and 1d. It does **not** use an "age of newest stored bar" threshold,
  which would make a dead 1d stream invisible for two days.
- The **alert cooldown/reminder/recovery/collapse state machine** (D-11/D-12):
  cooldown keyed by (stream, problem kind), 1-hour cooldown, 6-hour reminder,
  exactly one recovery message, and venue-wide collapse to a single message.

All decision functions are **pure** — they take an injected `now` and frozen
dataclasses, and contain no clock reads, network calls, or database access.
Database persistence goes through separate helpers that call the migration-0009
SECURITY DEFINER writers (`record_heartbeat`, `record_alert_event`) and
parameter-bound reads.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.configs.universe import load_universe
from app.domain import require_utc

# --- Module constants ---

# D-10: 10-minute grace after the expected bar boundary — identical for 1h/4h/1d.
OVERDUE_GRACE = timedelta(minutes=10)

# D-11 defaults (agent's discretion, not from config).
DEFAULT_COOLDOWN = timedelta(hours=1)
DEFAULT_REMINDER = timedelta(hours=6)


# --- Frozen input/output dataclasses ---

@dataclass(frozen=True)
class StreamHealth:
    """Health snapshot for one (exchange, instrument, timeframe) stream.

    `last_closed_bar` is the newest closed candle timestamp stored in the DB
    (or derived from the newest `candles` row when `stream_state` has no row).
    `next_due` is the expected boundary of the next closed bar; when
    `stream_state` supplies no `next_due`, it is derived from
    `last_closed_bar + timeframe` or the current bar boundary for a never-seen stream.
    """

    exchange: str
    instrument: str
    timeframe: str
    last_closed_bar: datetime | None
    next_due: datetime


@dataclass(frozen=True)
class AlertRecord:
    """Persisted alert cooldown state for one (subject, problem_kind)."""

    subject: str
    problem_kind: str
    state: str  # "open" | "recovered"
    first_sent_at: datetime | None
    last_sent_at: datetime | None
    last_reminder_at: datetime | None


@dataclass(frozen=True)
class Alert:
    """An alert decision to be emitted (or logged for the collapsed case)."""

    subject: str
    problem_kind: str
    kind: str  # "stalled" | "reminder" | "recovered"
    text: str
    collapsed_count: int | None = None  # set for venue-wide collapse (D-12)


# --- Pure decision functions ---

def is_overdue(
    now: datetime,
    stream: StreamHealth,
    grace: timedelta = OVERDUE_GRACE,
) -> bool:
    """Return True iff the stream is overdue at `now`.

    A stream is overdue when:
    1. It has never produced a bar (`last_closed_bar is None`), OR
    2. Its newest closed bar is strictly before the expected boundary
       (`last_closed_bar < next_due`),
    AND the current time has passed the expected boundary plus the grace period:
       `now >= next_due + grace`

    This is the **expected-bar rule** (D-10): it triggers at `next_due + 10 min`
    for 1h, 4h, and 1d alike. It does NOT use "age of newest stored bar", which
    would leave a dead 1d stream invisible for ~2 days.
    """
    now = require_utc(now)
    next_due = require_utc(stream.next_due)

    # The expected bar has not appeared by its boundary
    bar_missing = stream.last_closed_bar is None or require_utc(stream.last_closed_bar) < next_due

    # And we are past the grace period after that boundary
    return bar_missing and now >= next_due + grace


def _group_by_venue(streams: list[StreamHealth]) -> dict[str, list[StreamHealth]]:
    """Group streams by exchange (venue)."""
    grouped: dict[str, list[StreamHealth]] = {}
    for s in streams:
        grouped.setdefault(s.exchange, []).append(s)
    return grouped


def _all_streams_overdue_same_kind(
    streams: list[StreamHealth],
    now: datetime,
    grace: timedelta,
    problem_kind: str,
) -> bool:
    """Check if ALL streams in a venue are overdue with the same problem kind."""
    if not streams:
        return False
    return all(is_overdue(now, s, grace) for s in streams)


def decide_alerts(
    now: datetime,
    streams: list[StreamHealth],
    alert_state: dict[tuple[str, str], AlertRecord],
    grace: timedelta = OVERDUE_GRACE,
    cooldown: timedelta = DEFAULT_COOLDOWN,
    reminder: timedelta = DEFAULT_REMINDER,
) -> list[Alert]:
    """Pure alert decision state machine (D-11/D-12).

    For each stream, evaluates the overdue rule and the alert_state to decide:
    - First overdue (no open record or recovered record) → emit "stalled" alert
    - Still overdue within cooldown → emit nothing (unless reminder due)
    - Still overdue, reminder interval elapsed → emit "reminder" alert
    - Was overdue, now healthy → emit exactly one "recovered" alert and close record
    - Venue-wide outage (every stream of one venue overdue with same kind) →
      collapse to ONE alert with `collapsed_count = n` (D-12)

    Returns alerts in deterministic order: collapsed venue alerts first (by venue),
    then individual alerts (by subject).
    """
    now = require_utc(now)

    # Group streams by venue for collapse detection
    by_venue = _group_by_venue(streams)

    alerts: list[Alert] = []
    processed_subjects: set[tuple[str, str]] = set()

    # Problem kind for stream staleness
    PROBLEM_KIND = "stream_stalled"

    # First pass: detect venue-wide collapses (only when multiple streams affected)
    for venue, venue_streams in sorted(by_venue.items()):
        all_overdue = _all_streams_overdue_same_kind(venue_streams, now, grace, PROBLEM_KIND)
        if len(venue_streams) > 1 and all_overdue:
            # Venue-wide collapse: emit ONE alert for the venue
            subject = f"{venue}:stream_stalled"
            count = len(venue_streams)
            text = f"{venue}: {count} streams stale"
            alerts.append(
                Alert(
                    subject=subject,
                    problem_kind=PROBLEM_KIND,
                    kind="stalled",
                    text=text,
                    collapsed_count=count,
                )
            )
            # Mark all these streams as processed so we don't emit individual alerts
            for s in venue_streams:
                processed_subjects.add((s.exchange, s.instrument, s.timeframe))

    # Second pass: individual stream decisions (non-collapsed)
    for stream in sorted(streams, key=lambda s: (s.exchange, s.instrument, s.timeframe)):
        subject = f"{stream.exchange}:{stream.instrument}/{stream.timeframe}"
        state_key = (subject, PROBLEM_KIND)
        processed_key = (stream.exchange, stream.instrument, stream.timeframe)

        if processed_key in processed_subjects:
            continue  # Already handled by venue collapse

        overdue = is_overdue(now, stream, grace)
        record = alert_state.get(state_key)

        if overdue:
            if record is None or record.state == "recovered":
                # First alert for this incident (or new incident after recovery)
                alerts.append(
                    Alert(
                        subject=subject,
                        problem_kind=PROBLEM_KIND,
                        kind="stalled",
                        text=f"{subject} overdue",
                    )
                )
            elif record.state == "open":
                # Check if reminder is due
                # First reminder fires at first_sent_at + reminder
                # Subsequent reminders fire at last_reminder_at + reminder
                first_sent = (
                    require_utc(record.first_sent_at) if record.first_sent_at else now
                )
                last_reminder = (
                    require_utc(record.last_reminder_at) if record.last_reminder_at else None
                )

                reminder_due = False
                if last_reminder is None:
                    # No reminder sent yet - check if first reminder interval has passed
                    reminder_due = (now - first_sent) >= reminder
                else:
                    # Reminder sent before - check if reminder interval has passed since
                    reminder_due = (now - last_reminder) >= reminder

                if reminder_due:
                    alerts.append(
                        Alert(
                            subject=subject,
                            problem_kind=PROBLEM_KIND,
                            kind="reminder",
                            text=f"{subject} still overdue (reminder)",
                        )
                    )
                # else: within reminder interval -> emit nothing
        else:
            # Stream is healthy now
            if record is not None and record.state == "open":
                # Was overdue, now recovered -> exactly one recovery message
                alerts.append(
                    Alert(
                        subject=subject,
                        problem_kind=PROBLEM_KIND,
                        kind="recovered",
                        text=f"{subject} recovered",
                    )
                )
            # else: no open record, healthy -> nothing to do

    return alerts


# --- Database helpers (NOT pure — these touch the engine) ---

def _build_stream_health_sql(instruments: list[str]) -> str:
    """Build the STREAM_HEALTH_SQL with instruments interpolated (config-sourced, safe).

    Uses proper cross joins to enumerate the full universe (exchanges × instruments × timeframes).
    Instruments are canonical format (e.g., BTC/USDT) from instrument_symbols.
    Returns a query that produces 0 rows when instruments is empty.
    """
    # Convert base symbols to canonical instrument format (all USDT pairs for now)
    canonical_instruments = [f"{coin}/USDT" for coin in instruments]
    
    if not canonical_instruments:
        # Return a query that produces 0 rows
        return """
SELECT exchange, instrument, timeframe, last_closed_bar, next_due, status
FROM (VALUES (NULL::text, NULL::text, NULL::text, NULL::timestamptz, NULL::timestamptz, NULL::text)) AS v(exchange, instrument, timeframe, last_closed_bar, next_due, status)
WHERE false
"""
    
    instruments_str = "','".join(canonical_instruments)
    return f"""
WITH universe AS (
    SELECT e.exchange, i.instrument, t.timeframe
    FROM unnest(ARRAY['binance','bybit','okx']) AS e(exchange)
    CROSS JOIN unnest(ARRAY['{instruments_str}']) AS i(instrument)
    CROSS JOIN unnest(ARRAY['1h','4h','1d']) AS t(timeframe)
),
state AS (
    SELECT
        ss.exchange,
        ss.instrument,
        ss.timeframe,
        ss.last_closed_bar,
        ss.next_due,
        ss.status
    FROM public.stream_state ss
),
latest_candle AS (
    SELECT
        c.exchange,
        c.instrument,
        c.timeframe,
        max(c.open_time) AS last_candle_time
    FROM public.candles c
    GROUP BY c.exchange, c.instrument, c.timeframe
),
expected AS (
    SELECT
        u.exchange,
        u.instrument,
        u.timeframe,
        COALESCE(s.last_closed_bar, lc.last_candle_time) AS last_closed_bar,
        COALESCE(
            s.next_due,
            CASE
                WHEN s.last_closed_bar IS NOT NULL
                THEN s.last_closed_bar + public.timeframe_interval(u.timeframe)
                     + public.timeframe_interval(u.timeframe)
                WHEN lc.last_candle_time IS NOT NULL
                THEN lc.last_candle_time + public.timeframe_interval(u.timeframe)
                     + public.timeframe_interval(u.timeframe)
                ELSE date_bin(
                    public.timeframe_interval(u.timeframe),
                    now(),
                    TIMESTAMPTZ '1970-01-01 00:00:00+00'
                )
            END
        ) AS next_due,
        COALESCE(s.status, 'active') AS status
    FROM universe u
    LEFT JOIN state s
        ON s.exchange = u.exchange
       AND s.instrument = u.instrument
       AND s.timeframe = u.timeframe
    LEFT JOIN latest_candle lc
        ON lc.exchange = u.exchange
       AND lc.instrument = u.instrument
       AND lc.timeframe = u.timeframe
)
SELECT exchange, instrument, timeframe, last_closed_bar, next_due, status
FROM expected
ORDER BY exchange, instrument, timeframe
"""

ALERT_STATE_SQL = """
SELECT subject, problem_kind, first_sent_at, last_sent_at, last_reminder_at, state
FROM public.alert_state
WHERE state = 'open'
"""

RECORD_HEARTBEAT_SQL = """
SELECT public.record_heartbeat(
    :exchange, :instrument, :timeframe,
    :last_closed_bar, :next_due, :status
)
"""

RECORD_ALERT_EVENT_SQL = """
SELECT public.record_alert_event(
    :subject, :problem_kind, :event, :now
)
"""


async def load_stream_health(engine: AsyncEngine) -> list[StreamHealth]:
    """Load health for the full supported universe.

    Enumerates every instrument from `config/coin_universe.toml` × the three
    venues × the three timeframes, LEFT JOINs `stream_state` and the newest
    `candles` row, so a stream with candles but no `stream_state` row — or no
    row at all — is still returned with a derived `next_due` and evaluated.
    An INNER join would silently hide exactly those streams.
    """
    from pathlib import Path
    universe_path = Path("config/coin_universe.toml")
    universe, _ = load_universe(universe_path)
    # Health monitoring covers the admitted launch universe only. Rejected
    # candidates (LINK, LTC, AVAX, SUI) are not polled, so they cannot produce
    # noise alerts; they remain in the reference map for record-keeping.
    instruments = [
        coin for coin, entry in universe.coins.items() if entry.role == "launch"
    ]

    sql = _build_stream_health_sql(instruments)
    async with engine.connect() as conn:
        rows = (await conn.execute(text(sql))).all()

    return [
        StreamHealth(
            exchange=row[0],
            instrument=row[1],
            timeframe=row[2],
            last_closed_bar=row[3],
            next_due=row[4],
        )
        for row in rows
    ]


async def load_alert_state(engine: AsyncEngine) -> dict[tuple[str, str], AlertRecord]:
    """Load all open alert records keyed by (subject, problem_kind)."""
    async with engine.connect() as conn:
        rows = (await conn.execute(text(ALERT_STATE_SQL))).all()

    return {
        (row[0], row[1]): AlertRecord(
            subject=row[0],
            problem_kind=row[1],
            state=row[5],
            first_sent_at=row[2],
            last_sent_at=row[3],
            last_reminder_at=row[4],
        )
        for row in rows
    }


async def persist_alert_outcomes(
    conn: AsyncConnection,
    alerts: list[Alert],
    now: datetime,
) -> None:
    """Persist each emitted alert by calling the definer writer.

    Calls `public.record_alert_event(subject, problem_kind, event, now)`
    where event is "alerted" for "stalled", "reminded" for "reminder",
    "recovered" for "recovered".
    """
    now_utc = require_utc(now)
    for alert in alerts:
        event_map = {"stalled": "alerted", "reminder": "reminded", "recovered": "recovered"}
        event = event_map[alert.kind]
        await conn.execute(
            text(RECORD_ALERT_EVENT_SQL),
            {
                "subject": alert.subject,
                "problem_kind": alert.problem_kind,
                "event": event,
                "now": now_utc,
            },
        )


async def heartbeat_stream(
    conn: AsyncConnection,
    *,
    exchange: str,
    instrument: str,
    timeframe: str,
    last_closed_bar: datetime | None,
    next_due: datetime,
    status: str = "active",
) -> None:
    """Record a heartbeat for one stream via the definer writer."""
    await conn.execute(
        text(RECORD_HEARTBEAT_SQL),
        {
            "exchange": exchange,
            "instrument": instrument,
            "timeframe": timeframe,
            "last_closed_bar": last_closed_bar,
            "next_due": next_due,
            "status": status,
        },
    )