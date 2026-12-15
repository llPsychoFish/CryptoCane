# Phase 3: Live Streaming, Gap Repair & Health Alerts - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-12-15
**Phase:** 3-Live Streaming, Gap Repair & Health Alerts
**Areas discussed:** Close detection & catch-up, Gap sweep scope, Health & alert state machine, Worker topology & locking

---

## Close detection & catch-up

| Option | Description | Selected |
|--------|-------------|----------|
| Due-timeframe scheduler | At boundary + 60s, poll only the timeframe that closed; last 2 bars; restart catch-up capped at ~200 bars | ✓ |
| Uniform 60s loop | Poll all three timeframes every minute; ~3x requests for mostly identical bars | |
| Catch-up inline, no cap | Fetch everything since the last stored bar each cycle; long outages become one large burst | |

**User's choice:** Due-timeframe scheduler, with four additions.
**Notes:** Retry with backoff for a few minutes if the closed bar is published late (alert only after the grace period); jitter per pair because 00:00 UTC makes 72 requests due at once; the 200-bar cap (~8 days of 1h) must hand off to a sweep whose lookback is longer; keep the machine clock accurate because "closed" is a clock comparison. Future-close bars are dropped before writing; `upsert_closed` stays the backstop.

---

## Gap sweep scope

| Option | Description | Selected |
|--------|-------------|----------|
| 7 days, all venues, 5-min | Cheap sweep; older gaps left visible but not rescanned | |
| 30 days, all venues, hourly | Wider lookback; freshness guarantee drops to hourly | |
| Whole history, daily | Full rescan daily; a deletion is not repaired until tomorrow | |
| Type your own | Option 1's 5-minute cadence with a 30-day lookback | ✓ |

**User's choice:** 5-minute sweep, 30-day lookback, all pairs on all three venues.
**Notes:** The 7-day window could miss the oldest bars after an outage longer than the 200-bar cap, leaving a hole nobody owns; a clean sweep is only a query, so 30 days costs almost nothing. Unrepairable gaps get bounded retries then one alert; venue-wide outages are classified separately from per-pair exchange-side gaps; a daily/on-demand read-only full-history audit reports holes without repairing; the log names exchange, pair, timeframe, range, repaired and still-missing counts.

---

## Health & alert state machine

| Option | Description | Selected |
|--------|-------------|----------|
| 2x interval + 5m, 30m cooldown, recovery note | Alert when newest bar is 2x stale | |
| 1x interval + 10m, 1h cooldown | More sensitive, quieter | |
| 3x interval, 6h cooldown, no recovery | Fewest messages; slow to notice a dead stream | |
| Type your own | Overdue measured from the expected bar, 10-minute grace | ✓ |

**User's choice:** Expected-bar rule with a 10-minute grace, 1h per-stream cooldown, 6h reminders, one recovery message.
**Notes:** Measuring "age of newest bar" would leave a dead 1d stream unnoticed for two days; measuring from the expected bar gives the same sensitivity on every timeframe. Venue-wide failures collapse into one message; alert state lives in the database; Telegram failures are logged and never fatal; a startup test message catches a bad token early; the Healthchecks.io ping fires only on real progress, not process liveness.

---

## Worker topology & locking

| Option | Description | Selected |
|--------|-------------|----------|
| One ingest process, jobs owns sweeps | Single ingest container with a task per venue; APScheduler + advisory lock in jobs | ✓ |
| One ingest container per exchange | Isolates exchanges at 3x container/health overhead | |
| One ingest + jobs, no advisory locks | Simplest; duplicate alerts and repairs on restart overlap | |

**User's choice:** One ingest container, `jobs` owns the sweeps.
**Notes:** One asyncio task per venue, each wrapped so one exchange's failure cannot stop the others; a session-level Postgres advisory lock releases automatically if the process dies; jobs stay safe without the lock because repairs are idempotent and alerts are DB-deduped; APScheduler runs in UTC with explicit misfire/coalesce so a restart does not fire a backlog; `ingest health` reads the database only.

---

## the agent's Discretion

- Retry counts, backoff constants and jitter distribution.
- Names/shape of the new tables (`stream_state`, alert state, headlines), as additive migrations.
- APScheduler job IDs, interval alignment, log wording.
- Final headline source pick within the terms/robots constraints.
- Telegram message formatting within the 4096-character limit.

## Deferred Ideas

- WebSocket push for live dashboard ticks — Phase 6.
- News sentiment scoring / price linkage — v2+; excluded by OPS-03.
- One ingest container per exchange — only if isolation proves necessary.
- Additional alert channels (email, SMS, Discord) — later.
- Automatic pair re-enable after delisting — human decision via config with a reason.
