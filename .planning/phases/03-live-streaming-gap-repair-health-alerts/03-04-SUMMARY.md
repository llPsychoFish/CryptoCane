---
phase: 03-live-streaming-gap-repair-health-alerts
plan: 04
subsystem: ingest
tags: [postgres, gap-sweep, repair-log, upsert-closed, generate-series, audit, asyncio]

# Dependency graph
requires:
  - phase: 01-02
    provides: "public.upsert_closed as the sole closed-bar write gate (ingest role has EXECUTE, no table DML)"
  - phase: 02-04
    provides: "candles schema and timeframe_interval/canonical domain helpers"
  - phase: 03-01
    provides: "poller.catch_up_limit = 200, adapters.call_with_retry, poller/backfill test fixtures"
  - phase: 03-03
    provides: "public.repair_log and SECURITY DEFINER writer public.record_repair(...)"
provides:
  - "app/ingest/sweep.py: GAP_SQL parameter-bound generate_series anti-join over public.candles"
  - "find_gaps(engine, ...) read-only hole detection over a window, excluding the still-forming bar"
  - "classify(holes, all_pairs_for_venue) -> VenueWideOutage / ExchangeSideGap per D-07"
  - "repair_gaps(engine, adapter, holes, ...) — real-bar-only repair via public.upsert_closed, bounded retries, record-once unrepairables in repair_log"
  - "audit_gaps(engine, *, lookback_days=730) — read-only 2-year audit"
  - "tests/integration/test_sweep.py — 7 db-marked integration tests (DATA-08)"
affects: [03-07-health-audit, 03-09-worker-wiring, phase-4-signals, verify-work]

actuals:
  tokens: 10309
  tasks: 2
  commits: 2

tech-stack:
  added: []
  patterns:
    - "Sweep uses one parameter-bound generate_series anti-join joined on the (exchange, instrument, timeframe, open_time) key; NULL-bound CAST(:p AS text) filters serve single-pair, all-pairs and 2-year audit windows from the same SQL"
    - "Repair fetches one real bar per hole through the injected adapter, writes only through public.upsert_closed (UPSERT_SQL copied verbatim, page-txn + per-row fallback), and never synthesizes a bar"
    - "Unrepairable slots: bounded MAX_REPAIR_ATTEMPTS with exponential REPAIR_BACKOFF delay, record_repair once, then skipped via repair_log bars_still_missing > 0"
    - "classify is pure and deterministic: venue_wide_outage when every pair of a venue misses the same slot; exchange_side_gap otherwise; contiguous missing slots merged into from_time..to_time ranges"

key-files:
  created:
    - app/ingest/sweep.py
    - tests/integration/test_sweep.py
  modified: []

key-decisions:
  - "03-04: expected-bar grid is date_bin aligned to the epoch and each slot is included only when open_time + interval <= :now, so the still-forming newest bar is never reported as a hole"
  - "03-04: repair_gaps records a repair via record_repair on success (bars_repaired=1, bars_still_missing=0) and after MAX_REPAIR_ATTEMPTS (0, 1); an already-present rejected-row fetch increments bars_already_present and is not re-recorded"
  - "03-04: test fixtures seed candles/reference rows through the owner engine; repair writes are exercised as cryptocane_app/ingest roles with no direct candles INSERT, proving the upsert_closed gate"
  - "03-04: audit_gaps is literally find_gaps with a 730-day window and repairs nothing; no exchange adapter or writer is passed"
  - "03-04: DATA-08 marked complete (gap detection, repair and read-only audit now exist); 03-07 still owns the health CLI/audit surface"

patterns-established:
  - "Pattern: a DB-only sweep computes the expected grid in SQL and only touches the exchange adapter for confirmed holes (clean sweep = zero requests)"
  - "Pattern: bounded retry + record-once skips previously-unrepairable slots on subsequent sweep cycles to prevent hammering"

requirements-completed: [DATA-08]

coverage:
  - id: D1
    description: "Gap sweep finds seeded holes in stored candles, classifies venue-wide vs exchange-side gaps, repairs holes only with real fetched bars written through public.upsert_closed, and records unrepairable slots once so they are not retried every cycle"
    requirement: "DATA-08"
    verification:
      - kind: integration
        ref: "pytest tests/integration/test_sweep.py -q -> 7 passed (test_sweep_finds_seeded_holes, test_repair_writes_only_real_bars_through_upsert_closed, test_venue_wide_vs_exchange_side, test_unrepairable_not_retried_every_cycle)"
        status: pass
    human_judgment: false
  - id: D2
    description: "No interpolation or synthesis: when the adapter returns nothing for a hole, the hole remains missing and a repair_log row records bars_still_missing > 0"
    requirement: "DATA-08"
    verification:
      - kind: integration
        ref: "pytest tests/integration/test_sweep.py::test_hole_never_filled -q -> passed"
        status: pass
    human_judgment: false
  - id: D3
    description: "A clean sweep is a pure DB query: with a contiguous fixture the adapter spy records zero exchange requests"
    requirement: "DATA-08"
    verification:
      - kind: integration
        ref: "pytest tests/integration/test_sweep.py::test_clean_sweep_is_db_only -q -> passed"
        status: pass
    human_judgment: false

metrics:
  duration: 8min
  completed: 2026-12-17
  status: complete
---

# Phase 3 Plan 04: Live Streaming, Gap Repair & Health Alerts — Gap Sweep Summary

**Parameter-bound generate_series gap sweep finds missing bars DB-only, classifies venue-wide vs exchange-side per D-07, repairs only with real bars through `upsert_closed` under bounded retries, and exposes a read-only 2-year audit.**

## Performance

- **Duration:** ~8 min
- **Started:** 2026-12-17 ~10:38 UTC
- **Completed:** 2026-12-17 10:47 UTC
- **Tasks:** 2
- **Files modified:** 2 (`app/ingest/sweep.py`, `tests/integration/test_sweep.py` created)

## Accomplishments

- `app/ingest/sweep.py` created:
  - Constants `LOOKBACK_DAYS = 30` (with module assert `30 * 24 > catch_up_limit == 200`), `AUDIT_LOOKBACK_DAYS = 730`, `MAX_REPAIR_ATTEMPTS = 3`, `REPAIR_BACKOFF = 2.0`, `REPAIR_KINDS = ("venue_wide_outage", "exchange_side_gap")`.
  - `GAP_SQL`: parameter-bound CTE over distinct stored series with `generate_series` on `public.timeframe_interval`, epoch-aligned via `date_bin`, forming-bar guard `open_time + interval <= :now`, and LEFT JOIN anti-join against `public.candles`; no f-string interpolation.
  - Frozen dataclasses `Gap`, `VenueWideOutage`, `ExchangeSideGap`, `RepairSummary`.
  - `find_gaps(...)`: read-only async engine connection, validates timeframe via `timeframe_to_timedelta`, caps window end at now, returns holes ordered ascending.
  - `classify(...)`: pure D-07 classifier; shared venue slot missing on every pair → `VenueWideOutage`, otherwise `ExchangeSideGap`; contiguous holes merged into ranges and returned deterministically.
  - `repair_gaps(...)`: for each hole fetches one real bar through the injected adapter (reusing `adapters.call_with_retry` in `asyncio.to_thread`), accepts only the matching closed bar for the exact open slot, writes via `_write_page` using verbatim `UPSERT_SQL` (`public.upsert_closed`) with page-transaction + per-row fallback. Bounded attempts with growing delay; records success once and unrepairable slots once via `public.record_repair`; loads prior `repair_log` rows with `bars_still_missing > 0` and skips covered slots on later cycles.
  - `audit_gaps(engine, *, lookback_days=730)`: read-only `find_gaps` over the 2-year window, no repair and no exchange access.
- `tests/integration/test_sweep.py` created (7 db-marked tests, `pytestmark = pytest.mark.db`):
  - `test_sweep_finds_seeded_holes`, `test_clean_sweep_is_db_only`, `test_repair_writes_only_real_bars_through_upsert_closed`, `test_hole_never_filled`, `test_venue_wide_vs_exchange_side`, `test_unrepairable_not_retried_every_cycle`, `test_audit_reports_repairs_nothing`.
  - Owner-seeded reference/candles fixtures, stub and failing adapters, no live network.

## Task Commits

Each task was committed atomically:

1. **Task 1: Gap detection, classification, bounded repair, read-only audit** - `3534f90` (feat)
2. **Task 2: Db-marked sweep tests: seeded holes, no-fill, classification, bounded retry** - `e89e41a` (test)

**Plan metadata:** committed separately after SUMMARY.md/STATE.md/ROADMAP.md updates (docs: complete 03-04 plan).

## Files Created/Modified

- `app/ingest/sweep.py` - gap sweep module: SQL, dataclasses, `find_gaps`, `classify`, `repair_gaps`, `audit_gaps`.
- `tests/integration/test_sweep.py` - DB-marked integration coverage for DATA-08 / 03-04-01..03.

## Decisions Made

- `GAP_SQL` aligns the grid with `date_bin(public.timeframe_interval(...), :window_start, epoch)` and excludes any slot whose close exceeds `:now`, so the still-forming bar is never a false hole.
- `repair_log` rows with `bars_still_missing > 0` suppress retry for slots already recorded (D-06); a repair re-record only happens if the slot is not covered.
- Repair path never interpolates or synthesizes bars: an empty/rejected fetch leaves the hole absent and records `bars_still_missing > 0`; successful fetch writes only via `public.upsert_closed`.
- `audit_gaps` shares `GAP_SQL` with a 730-day window and is strictly read-only.

## Deviations from Plan

None - plan executed exactly as written.

## Issues Encountered

None - integration tests, unit suite and import verification passed on the first run.

## Threat Model Mitigations

- T-03-02b (tampering via synthesized bar): repairs accept only an exchange-fetched bar matching the exact open slot; empty fetch leaves the hole (`test_hole_never_filled`), and there is no fill/interpolation code path.
- T-03-02c (DoS via repeated unrepairable slot): `MAX_REPAIR_ATTEMPTS` with growing delay then one `record_repair`; subsequent passes skip recorded slots (`test_unrepairable_not_retried_every_cycle`).
- T-03-02d (DoS via wide requests): clean sweep issues zero exchange requests; repairs are per-hole targeted fetches (`test_clean_sweep_is_db_only`).

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness

- Gap sweep and read-only audit available for plan 03-07 health/audit CLI and plan 03-09 worker scheduling.
- `config/` byte-identical (`git status --porcelain config/` empty); candles privileges untouched; secret scan green (`tests/unit/test_secrets.py`: 13 passed).
- Verification: `pytest tests/integration/test_sweep.py -q` → 7 passed; `pytest tests/unit -q` → 271 passed; `pytest tests/unit/test_secrets.py -q` → 13 passed; import check → `sweep-import-ok`.

---
*Phase: 03-live-streaming-gap-repair-health-alerts*
*Completed: 2026-12-17*

## Self-Check: PASSED

- Files verified present: `app/ingest/sweep.py`, `tests/integration/test_sweep.py`, `03-04-SUMMARY.md`
- Commits verified: `3534f90`, `e89e41a`
- Tests verified: `tests/integration/test_sweep.py` 7 passed; `tests/unit` 271 passed; secret scan 13 passed; `sweep-import-ok`
