---
phase: 03-live-streaming-gap-repair-health-alerts
plan: 03
subsystem: database
tags: [postgres, alembic, security-definer, privileges, stream-state, alert-state, repair-log, headlines]

# Dependency graph
requires:
  - phase: 01-03
    provides: "cryptocane_owner non-superuser, cryptocane_ingest/cryptocane_app SELECT-only defaults, SECURITY DEFINER + search_path=public,pg_temp + EXECUTE-only pattern (migration 0003), scripts/verify_roles.sql"
  - phase: 02-07
    provides: "migration 0008 head; configured cryptocane_test DB at 0008"
provides:
  - "migration 0009: tables public.stream_state, public.alert_state, public.repair_log, public.headlines (SELECT-only for runtime roles via Phase 1 defaults)"
  - "SECURITY DEFINER writers public.record_heartbeat / record_repair / record_alert_event / insert_headline with search_path=public,pg_temp, REVOKE ALL FROM PUBLIC, GRANT EXECUTE to cryptocane_ingest and cryptocane_app"
  - "verify_roles.sql + test_guard.py extended additively: per-writer EXECUTE/PUBLIC/search_path checks, per-table SELECT-only and 42501 DML-denial checks, PUBLIC=none on the passive ACL"
  - "tests/conftest.py _db_isolation TRUNCATEs the four new tables alongside candles (Pitfall 13)"
affects: [03-04-gap-sweep, 03-05-headlines, 03-06-health-streams, 03-07-health-audit, 03-08-telegram-alerts, 03-09-worker-wiring]

actuals:
  tokens: 4839
  tasks: 3
  commits: 3

tech-stack:
  added: []
  patterns:
    - "Phase 3 state tables are written only through small SECURITY DEFINER functions mirroring upsert_closed; runtime roles hold EXECUTE, never table DML"
    - "Alert cooldown state is an upsert keyed (subject, problem_kind) via record_alert_event(subject, kind, event, now) with event in alerted|reminded|recovered"
    - "Public API of the state store is the four writer signatures; tables stay reachable read-only for health/audit"

key-files:
  created:
    - alembic/versions/0009_stream_state_alerts_repair_headlines.py
  modified:
    - scripts/verify_roles.sql
    - tests/integration/test_guard.py
    - tests/conftest.py

key-decisions:
  - "03-03: repair_log gets an identity PK (id bigint GENERATED ALWAYS AS IDENTITY) so repair records are individually addressable; no other table has an extra id"
  - "03-03: record_alert_event semantics — alerted sets first_sent_at+last_sent_at and state=open; reminded sets last_sent_at+last_reminder_at and keeps first_sent_at; recovered sets state=recovered and preserves all timestamps"
  - "03-03: verify_roles.sql also asserts search_path=public,pg_temp on all four new writers (T-03-03b mitigation), beyond the plan's EXECUTE/PUBLIC checks"
  - "03-03: DATA-08 and DATA-09 left pending (requirements-completed: []) — this plan only lands the durable substrate; the repair sweep and health surface/alerting that satisfy them land in 03-04/03-06/03-07/03-09, following the 03-02 ALERT-02 precedent"
  - "03-03: headlines column set is exactly url_hash (PK), url, title, published_at (nullable), fetched_at — the absence of sentiment/score/price columns is the OPS-03 invariant"

patterns-established:
  - "Pattern: every new Phase 3 table is created by the additive migration and inherits SELECT-only from Phase 1 default privileges; writes go through a definer function whose full-signature constant is reused for REVOKE+GRANT"
  - "Pattern: verify_roles.sql and test_guard.py grow additively per function and per table; existing assertions are never weakened"

requirements-completed: []

coverage:
  - id: D1
    description: "Additive migration 0009 creates stream_state, alert_state, repair_log and headlines plus four SECURITY DEFINER writers; candles/upsert_closed privileges untouched; headlines has no sentiment/score/price column; downgrade drops exactly the added objects"
    requirement: "DATA-09"
    verification:
      - kind: integration
        ref: "uv run alembic upgrade head (0008 -> 0009) + uv run python -m app.healthcheck -> healthcheck: database ok"
        status: pass
      - kind: integration
        ref: "alembic downgrade 0008 && alembic upgrade head on cryptocane_test (clean) + direct writer/denial smoke test as ingest/app roles"
        status: pass
    human_judgment: false
  - id: D2
    description: "verify_roles.sql and test_guard.py prove the four new tables are SELECT-only (DML 42501 for both roles) and the four writers are EXECUTE-only (no PUBLIC, search_path fixed)"
    requirement: "DATA-08"
    verification:
      - kind: integration
        ref: "docker compose exec -T postgres psql -U cryptocane_owner -d cryptocane_test -v ON_ERROR_STOP=1 -f - < scripts/verify_roles.sql -> ALL CHECKS PASSED (exit 0); same on cryptocane dev DB"
        status: pass
      - kind: integration
        ref: "uv run pytest tests/integration/test_guard.py -q -> 21 passed (13 existing + 4 per-table + 4 per-writer)"
        status: pass
      - kind: integration
        ref: "negative verify_roles runs: GRANT INSERT ON stream_state -> exit 3; GRANT EXECUTE ... TO PUBLIC -> exit 3; both reverted"
        status: pass
    human_judgment: false
  - id: D3
    description: "tests/conftest.py _db_isolation truncates the four new tables additively while keeping the cryptocane_test DSN guard and per-connection current_database() assertion"
    verification:
      - kind: integration
        ref: "seeded alert_state row in cryptocane_test then ran test_guard.py -> row count 0 afterwards (fixture truncated the new tables)"
        status: pass
      - kind: integration
        ref: "uv run pytest -q -> 322 passed"
        status: pass
    human_judgment: false

metrics:
  duration: 8min
  completed: 2026-12-17
  status: complete
---

# Phase 3 Plan 03: Live Streaming, Gap Repair & Health Alerts — State Store Migration Summary

**One additive migration (0009) lands `stream_state`, `alert_state`, `repair_log` and `headlines` plus four EXECUTE-only SECURITY DEFINER writers — runtime roles get no table DML and `candles`/`upsert_closed` privileges stay bit-for-bit unchanged.**

## Performance

- **Duration:** ~8 min
- **Started:** 2026-12-17 ~10:28 UTC
- **Completed:** 2026-12-17 10:33 UTC
- **Tasks:** 3
- **Files modified:** 4 (`alembic/versions/0009_stream_state_alerts_repair_headlines.py` created; `scripts/verify_roles.sql`, `tests/integration/test_guard.py`, `tests/conftest.py` modified)

## Accomplishments

- Migration 0009 (`down_revision = "0008"`, no explicit BEGIN/COMMIT) creates four tables:
  - `public.stream_state` PK `(exchange, instrument, timeframe)` with `last_closed_bar`, `next_due`, `status` (`active`/`inactive_skipped`, D-22), `updated_at`;
  - `public.alert_state` PK `(subject, problem_kind)` with `first_sent_at`, `last_sent_at`, `last_reminder_at`, `state` (`open`/`recovered`) (D-11);
  - `public.repair_log` (identity PK) with exchange, instrument, timeframe, `from_time`, `to_time`, `bars_repaired`, `bars_still_missing`, `kind` (`venue_wide_outage`/`exchange_side_gap`), `repaired_at` (D-06/07/08);
  - `public.headlines` PK `url_hash` with `url`, `title`, `published_at` (nullable), `fetched_at` — no sentiment/score/price columns (OPS-03/D-20).
- Four SECURITY DEFINER writers, each `SET search_path = public, pg_temp` with schema-qualified `public.<table>` refs, full-signature constants reused for `REVOKE ALL ON FUNCTION … FROM PUBLIC` + `GRANT EXECUTE … TO cryptocane_ingest, cryptocane_app`:
  - `public.record_heartbeat(text,text,text,timestamptz,timestamptz,text)` — upsert into `stream_state`;
  - `public.record_repair(text,text,text,timestamptz,timestamptz,integer,integer,text)` — insert into `repair_log`, returns new id;
  - `public.record_alert_event(text,text,text,timestamptz)` — upsert into `alert_state` (`p_event` in alerted|reminded|recovered);
  - `public.insert_headline(text,text,text,timestamptz,timestamptz)` — `INSERT … ON CONFLICT (url_hash) DO NOTHING`, returns inserted boolean.
- Downgrade drops exactly the four functions and four tables; verified by downgrade 0008 → upgrade head on `cryptocane_test`.
- `scripts/verify_roles.sql` gained two additive blocks: one asserting each writer has EXECUTE for ingest+app, no PUBLIC EXECUTE, and `search_path=public,pg_temp`; one asserting the four new tables are SELECT-only for both runtime roles with no DML and no PUBLIC privileges.
- `tests/integration/test_guard.py` gained 8 tests (4 parametrized table tests × ingest/app 42501 for INSERT/UPDATE/DELETE/TRUNCATE + SELECT ok; 4 parametrized writer tests × EXECUTE held by both roles + PUBLIC EXECUTE rows = 0).
- `tests/conftest.py` `_db_isolation` TRUNCATEs `public.candles, public.stream_state, public.alert_state, public.repair_log, public.headlines`; both `cryptocane_test` guards untouched.
- Live smoke test on `cryptocane_test`: heartbeat upsert (active → inactive_skipped), repair insert returned id 1, alert event sequence alerted→reminded→recovered produced the expected timestamps/state, headline insert returned true then false on the duplicate hash; direct INSERT/UPDATE/DELETE/TRUNCATE on all four tables raised SQLSTATE 42501 for both runtime roles.

## Task Commits

Each task was committed atomically:

1. **Task 1: Additive migration 0009 — four state tables + four definer writers** — `062915e` (feat)
2. **Task 2: Extend verify_roles.sql and test_guard.py additively** — `e2034a9` (feat)
3. **Task 3: Extend test isolation truncation list additively (Pitfall 13)** — `d2097e4` (test)

**Plan metadata:** committed separately after SUMMARY.md/STATE.md/ROADMAP.md updates (docs: complete 03-03 plan).

## Files Created/Modified

- `alembic/versions/0009_stream_state_alerts_repair_headlines.py` — new migration: 4 tables + 4 SECURITY DEFINER writers + REVOKE/GRANT; narrow downgrade.
- `scripts/verify_roles.sql` — additive Phase 3 writer-EXECUTE/search_path block and Phase 3 table SELECT-only block; existing blocks untouched.
- `tests/integration/test_guard.py` — additive `PHASE3_TABLES` / `PHASE3_WRITER_SIGS` parametrized tests; existing tests untouched.
- `tests/conftest.py` — `_db_isolation` truncation list now covers the four new tables.

## Decisions Made

- `repair_log` uses an identity PK (`bigint GENERATED ALWAYS AS IDENTITY`) so individual repair rows are addressable; other tables use their natural keys.
- `record_alert_event` semantics: `alerted` sets `first_sent_at` + `last_sent_at`, state open; `reminded` sets `last_sent_at` + `last_reminder_at`, preserves `first_sent_at`; `recovered` sets state `recovered`, preserves timestamps.
- Added a `search_path=public,pg_temp` assertion for the four writers to `verify_roles.sql` (threat T-03-03b mitigation, Rule 2) on top of the plan's EXECUTE/PUBLIC checks.
- DATA-08 / DATA-09 are NOT marked complete here — this plan only builds the durable substrate; their feature plans (03-04 repair sweep, 03-06/03-07 health view, 03-09 wiring) list the same IDs, mirroring the 03-02 ALERT-02 precedent.

## Deviations from Plan

None - plan executed exactly as written. (The two verification extensions — `search_path` assertion in `verify_roles.sql` and the writer smoke test — are additive checks aligned with the plan's T-03-03b mitigation and were not separate tracked code changes.)

## Issues Encountered

- Dev database was at revision 0007 and `cryptocane_test` at 0008; `uv run alembic upgrade head` applied both 0008 and 0009 to dev, and `DATABASE_URL=<test owner DSN> uv run alembic upgrade head` applied 0009 to `cryptocane_test`. No blockers.
- `verify_roles.sql` was run through the postgres container's `psql` as `cryptocane_owner` (`docker compose exec -T postgres psql -U cryptocane_owner -d cryptocane_test -v ON_ERROR_STOP=1 -f - < scripts/verify_roles.sql`), matching the Phase 1 runbook; exit 0 with `ALL CHECKS PASSED` on both `cryptocane_test` and `cryptocane`.
- Pre-existing untracked `.planning/research/.cache/` left untouched.

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness

- Ready for plans 03-04 through 03-09: writers are callable by ingest (heartbeat/repair/alert/headline) and app roles; health/audit reads work via SELECT on the new tables.
- Phase 1 invariant re-proved: `candles` ACL unchanged (`cryptocane_owner=arwdDxtm/…`, ingest/app `r`, PUBLIC none), `verify_roles.sql` candle + upsert_closed blocks still pass, no second candle write path introduced.
- `config/` byte-identical (`git status --porcelain config/` empty).
- Full suite: 322 passed.

---

*Phase: 03-live-streaming-gap-repair-health-alerts*
*Completed: 2026-12-17*

## Self-Check: PASSED

- Files verified present: `alembic/versions/0009_stream_state_alerts_repair_headlines.py`, `scripts/verify_roles.sql`, `tests/integration/test_guard.py`, `tests/conftest.py`, `03-03-SUMMARY.md`
- Commits verified: `062915e`, `e2034a9`, `d2097e4`
- `alembic upgrade head` + `python -m app.healthcheck` → `healthcheck: database ok`; `verify_roles.sql` → `ALL CHECKS PASSED` (exit 0); `pytest tests/integration/test_guard.py -q` → 21 passed; `pytest -q` → 322 passed
