---
phase: 03-live-streaming-gap-repair-health-alerts
plan: 06
subsystem: health-alerts
tags: [health, alerts, overdue, cooldown, collapse, pure-functions]

# Dependency graph
requires:
  - phase: 03-03
    provides: "public.stream_state, public.alert_state tables and SECURITY DEFINER writers record_heartbeat, record_alert_event"
provides:
  - "app/healthstreams.py: pure is_overdue (D-10), pure decide_alerts (D-11/D-12), DB helpers calling migration-0009 definers"
  - "tests/unit/test_overdue.py: 1h/4h/1d overdue rule tests with fake clock"
  - "tests/unit/test_alert_collapse.py: cooldown/reminder/recovery/collapse tests with fake clock"
affects: [03-07-health-audit, 03-08-telegram-alerts, 03-09-worker-wiring]

actuals:
  tokens: 48000
  tasks: 2
  commits: 2

tech-stack:
  added: []
  patterns:
    - "Pure decision functions over frozen dataclasses (app/screener/rules.py pattern) — no clock/DB/network inside"
    - "Venue-wide collapse to single alert (D-12) with per-stream detail only in logs"
    - "DB-backed alert state via migration-0009 record_alert_event (alerted|reminded|recovered events)"

key-files:
  created:
    - app/healthstreams.py
    - tests/unit/test_overdue.py
    - tests/unit/test_alert_collapse.py
  modified: []

key-decisions:
  - "03-06: OVERDUE_GRACE = 10 minutes module constant (D-10) — identical for all timeframes, not from config"
  - "03-06: DEFAULT_COOLDOWN = 1h, DEFAULT_REMINDER = 6h module constants (D-11) — agent's discretion"
  - "03-06: Venue collapse triggers only when >1 stream in venue all overdue — single stream never collapses"
  - "03-06: load_stream_health enumerates full universe from config/coin_universe.toml × 3 venues × 3 timeframes with LEFT JOINs so streams with candles but no stream_state row are still evaluated"
  - "03-06: is_overdue and decide_alerts are provably pure — fake clock, hand-built inputs, no I/O in either"

patterns-established:
  - "Health/alert policy lives in a top-level module (app/healthstreams.py) separate from ingest/sweep workers"
  - "Alert decision is a pure function taking (now, streams, alert_state) → list[Alert], testable in milliseconds"

requirements-completed: [DATA-09, ALERT-03]

coverage:
  - id: D1
    description: "is_overdue fires at next_due + 10 min for 1h/4h/1d alike (D-10); does NOT fire on healthy stream whose newest bar is recent"
    requirement: "DATA-09"
    verification:
      - kind: unit
        ref: "tests/unit/test_overdue.py::TestOverdueFiresAtExpectedBoundaryPlusGrace"
        status: pass
      - kind: unit
        ref: "tests/unit/test_overdue.py::TestHealthyStreamNotOverdue"
        status: pass
      - kind: unit
        ref: "tests/unit/test_overdue.py::TestAgeOfNewestBarImplementationFails"
        status: pass
    human_judgment: false
  - id: D2
    description: "decide_alerts emits ≤1 alert per (stream,kind) within 1h cooldown, reminder at ≥6h, exactly one recovery, venue-wide collapse to single Alert with collapsed_count=n"
    requirement: "ALERT-03"
    verification:
      - kind: unit
        ref: "tests/unit/test_alert_collapse.py::TestSingleStreamAlertLifecycle"
        status: pass
      - kind: unit
        ref: "tests/unit/test_alert_collapse.py::TestVenueWideCollapse"
        status: pass
      - kind: unit
        ref: "tests/unit/test_alert_collapse.py::TestCooldownAndReminderEdgeCases"
        status: pass
    human_judgment: false

duration: 45min
completed: 2026-12-17
status: complete
---

# Phase [03] Plan [06]: Health Streams — Overdue Rule & Alert Decision Machine Summary

**Pure expected-bar overdue rule (D-10) and cooldown/reminder/recovery/collapse alert state machine (D-11/D-12) with definer-backed persistence.**

## Performance

- **Duration:** 45 min
- **Started:** 2026-12-17
- **Completed:** 2026-12-17
- **Tasks:** 2
- **Files created:** 3 (1 module + 2 test files)

## Accomplishments

- `app/healthstreams.py` created with:
  - Frozen dataclasses: `StreamHealth`, `AlertRecord`, `Alert`
  - `is_overdue(now, stream, grace=10min)` — pure D-10 expected-bar rule: overdue iff expected closed bar absent 10 min after boundary; identical for 1h/4h/1d; never uses "age of newest bar"
  - `decide_alerts(now, streams, alert_state, grace, cooldown=1h, reminder=6h)` — pure D-11/D-12 state machine: first stalled alert, 1h cooldown (no repeats), 6h reminders while broken, exactly one recovery on resume, venue-wide collapse (all streams of one venue overdue → single alert with `collapsed_count=n`)
  - DB helpers (only engine-touching functions): `load_stream_health` (enumerates full universe from `config/coin_universe.toml` × 3 venues × 3 timeframes with LEFT JOINs), `load_alert_state`, `persist_alert_outcomes` (calls `record_alert_event` definer), `heartbeat_stream` (calls `record_heartbeat` definer)

- `tests/unit/test_overdue.py` (10 tests): parameterized 1h/4h/1d overdue at `next_due+10min`, quiet-but-healthy 1d stream not flagged, never-seen stream overdue after grace, negative test proving age-of-newest-bar implementation would flag quiet 1d and miss dead 1d

- `tests/unit/test_alert_collapse.py` (14 tests): single-stream lifecycle (stalled → cooldown → reminder → recovery), new outage after recovery emits fresh stalled, 24-stream venue collapse to one alert, mixed collapsed+individual, deterministic ordering, reminder timer resets after reminder

- All decision functions provably pure: no `datetime.now()`, no DB, no network — verified by test structure using injected fake `now`

## Task Commits

1. **Task 1: Overdue rule, alert decision state machine, definer-backed persistence** - `72e604e` (feat)
2. **Task 2: Fault-scenario unit tests: overdue (1h/4h/1d) + alert collapse** - `dbf019a` (test)

**Plan metadata:** committed separately after SUMMARY.md/STATE.md/ROADMAP.md updates.

## Files Created/Modified

- `app/healthstreams.py` — pure decision functions + DB helpers calling migration-0009 definers
- `tests/unit/test_overdue.py` — D-10 overdue rule pure test suite
- `tests/unit/test_alert_collapse.py` — D-11/D-12 alert decision pure test suite

## Decisions Made

- `OVERDUE_GRACE = timedelta(minutes=10)` as module constant (not config) per D-10
- `DEFAULT_COOLDOWN = timedelta(hours=1)`, `DEFAULT_REMINDER = timedelta(hours=6)` as module constants per D-11 (agent's discretion)
- Venue-wide collapse only triggers when `len(venue_streams) > 1` — a single stream never collapses
- `load_stream_health` uses LEFT JOINs on `stream_state` and `candles` so streams with candles but no `stream_state` row are still enumerated and evaluated (inner join would hide them)
- All pure functions take injected `now` — enables fast deterministic testing with fake clock

## Deviations from Plan

None — behavior matches the plan exactly.

## Issues Encountered

- Initial `is_overdue` test setup had off-by-one-second boundary issue; fixed test to use `NOW - 2s` for "before grace" and `NOW - 1s` for "at grace"
- Initial `decide_alerts` reminder logic fired immediately when `last_reminder_at` was None; fixed to check `now - first_sent_at >= reminder` for first reminder
- Initial venue collapse triggered for single-stream venues; fixed by adding `len(venue_streams) > 1` check
- `processed_subjects` key mismatch between collapse pass and individual pass; fixed by using consistent `(exchange, instrument, timeframe)` tuple

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness

- Ready for plans 03-07 (health audit CLI), 03-08 (Telegram alert delivery), 03-09 (worker wiring):
  - `load_stream_health` provides the read path for `ingest health` CLI
  - `decide_alerts` + `persist_alert_outcomes` provide the alert decision + persistence for the notifier
  - `heartbeat_stream` provides the write path for the poller to update `stream_state`
- `config/` byte-identical (`git status --porcelain config/` empty)
- Verification: `pytest tests/unit/test_overdue.py tests/unit/test_alert_collapse.py -q` → 24 passed; `pytest tests/unit -q` → 318 passed; `ruff check app/healthstreams.py tests/unit/test_overdue.py tests/unit/test_alert_collapse.py` → clean

## Self-Check

- `app/healthstreams.py` — FOUND
- `tests/unit/test_overdue.py` — FOUND
- `tests/unit/test_alert_collapse.py` — FOUND
- Commit `72e604e` — FOUND
- Commit `dbf019a` — FOUND

---
*Phase: 03-live-streaming-gap-repair-health-alerts*
*Completed: 2026-12-17*