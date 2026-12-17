---
phase: 03-live-streaming-gap-repair-health-alerts
plan: 01
subsystem: ingest
tags: [rest-polling, close-detection, upsert_closed, jitter, catch-up, ccxt]

# Dependency graph
requires:
  - phase: 01-03
    provides: "public.upsert_closed (SECURITY DEFINER, closed-candle guard) and the ingest role's EXECUTE-only write privilege"
  - phase: 02-01
    provides: "app/ingest/adapters.py fetch_page/normalize_rows/call_with_retry and the page loop pattern in app/ingest/backfill.py"
provides:
  - "app/ingest/poller.py — pure select_closed_bar (future-close drop + successor confirmation), next_boundary_after/poll_tick, poll_delay_seconds (60 + uniform(0, 120)), catch_up_limit=200 + plan_catch_up_since"
  - "poll_one_pair: fetch the last 2 bars of one due timeframe, select only the closed bar, write it solely through public.upsert_closed"
  - "PollResult (open_time, written) so plan 09 can heartbeat/ping only on real progress"
affects: [phase-03-live-streaming-gap-repair-health-alerts, live-ingest-host, gap-sweep]

actuals:
  tokens: 6810
  tasks: 2
  commits: 3

tech-stack:
  added: []
  patterns:
    - "close detection = 2-bar fetch + future-close drop (open_time + tf > now) + successor-present confirmation, upsert_closed as the backstop"
    - "per-pair jitter: 60 s grace + uniform(0, 120 s) so the 72-request 00:00 UTC boundary is spread over >= 2 minutes"
    - "restart catch-up resumes one interval past the last stored bar, clamped to at most 200 bars; older holes belong to the 30-day sweep"

key-files:
  created:
    - app/ingest/poller.py
    - tests/unit/test_poller.py
    - tests/integration/test_poller_write.py
  modified:
    - app/ingest/__init__.py

key-decisions:
  - "03-01: select_closed_bar sorts ascending and dedupes by open_time (last row wins) so newest-first or duplicate exchange rows can never change which bar is selected (T-03-01b); adapters.normalize_rows remains the primary guarantee"
  - "03-01: catch_up_limit is a lowercase module constant = 200, matching the plan text and plans 04/09 which reference poller.catch_up_limit directly; it is deliberately not copied into config (agent's-discretion constant, D-03)"
  - "03-01: plan_catch_up_since(last_stored_open_ms, tf_ms, cap) resumes at last + tf (never +1); an optional keyword-only now_ms clamps a long outage to exactly cap bars of work and leaves the older hole to the sweep (D-05)"
  - "03-01: poll_one_pair takes a bound AsyncConnection and leaves the transaction to the caller (async with engine.begin()) so one poll tick is one atomic write; it contains no retry (retry/backoff stays in adapters.call_with_retry, applied by the host loop in plan 09)"
  - "03-01: the adapter seam is a local PollAdapter Protocol, not a VenueAdapter import, so poller.py never pulls ccxt into its import surface"

patterns-established:
  - "Pattern: pure close-detection/I-O split (poller.py mirrors paginate.py's pure-first module shape) with an injected adapter + AsyncConnection seam"
  - "Pattern: the Phase 1 UPSERT_SQL gate is copied verbatim into a new writer module rather than rebuilt"

requirements-completed: [DATA-07]

coverage:
  - id: D1
    description: "select_closed_bar drops the still-forming/future-close bar, keeps the newest closed bar, confirms closure via successor presence, and returns the quiet bar / None for an empty page"
    requirement: "DATA-07"
    verification:
      - kind: unit
        ref: "tests/unit/test_poller.py#test_forming_bar_is_dropped_and_the_closed_bar_below_is_kept"
        status: pass
      - kind: unit
        ref: "tests/unit/test_poller.py#test_future_close_is_dropped_even_when_a_successor_is_present"
        status: pass
      - kind: unit
        ref: "tests/unit/test_poller.py#test_successor_presence_keeps_a_bar_a_few_seconds_past_the_boundary"
        status: pass
      - kind: unit
        ref: "tests/unit/test_poller.py#test_quiet_bar_without_a_successor_is_still_closed"
        status: pass
      - kind: unit
        ref: "tests/unit/test_poller.py#test_empty_page_returns_none"
        status: pass
      - kind: unit
        ref: "tests/unit/test_poller.py#test_newest_first_and_duplicate_rows_select_the_same_bar"
        status: pass
    human_judgment: false
  - id: D2
    description: "Due-boundary math wakes at next boundary + 60 s per timeframe (1h/4h/1d, UTC-aligned) and the per-pair delay is 60 + uniform(0, 120) seconds"
    requirement: "DATA-07"
    verification:
      - kind: unit
        ref: "tests/unit/test_poller.py#test_next_boundary_is_strictly_after_now"
        status: pass
      - kind: unit
        ref: "tests/unit/test_poller.py#test_poll_tick_is_next_boundary_plus_grace"
        status: pass
      - kind: unit
        ref: "tests/unit/test_poller.py#test_poll_delay_is_bounded_and_spread"
        status: pass
      - kind: unit
        ref: "tests/unit/test_poller.py#test_unknown_timeframe_never_becomes_a_silent_bar_length"
        status: pass
    human_judgment: false
  - id: D3
    description: "Restart catch-up resumes one interval past the last stored bar and is capped at 200 bars; older holes are left to the gap sweep"
    requirement: "DATA-07"
    verification:
      - kind: unit
        ref: "tests/unit/test_poller.py#test_catch_up_cap_bounds_a_long_outage"
        status: pass
      - kind: unit
        ref: "tests/unit/test_poller.py#test_catch_up_simulation_covers_every_bar_exactly_once"
        status: pass
      - kind: unit
        ref: "tests/unit/test_poller.py#test_catch_up_resumes_one_interval_past_the_last_stored_bar"
        status: pass
    human_judgment: false
  - id: D4
    description: "One poll path stores only the closed bar through public.upsert_closed on the ingest role; a re-poll stores no duplicate and changes no row; the forming bar is never written; a direct INSERT from the ingest role is still rejected with 42501"
    requirement: "DATA-07"
    verification:
      - kind: integration
        ref: "tests/integration/test_poller_write.py#test_poll_writes_one_closed_bar_through_upsert_closed"
        status: pass
      - kind: integration
        ref: "tests/integration/test_poller_write.py#test_repeat_poll_is_idempotent_and_changes_no_row"
        status: pass
      - kind: integration
        ref: "tests/integration/test_poller_write.py#test_forming_bar_is_never_written"
        status: pass
    human_judgment: false

duration: 5min
completed: 2026-12-17
status: complete
---

# Phase [03] Plan [01]: Live Streaming, Gap Repair & Health Alerts — Poller Tracer Summary

**Restart-safe REST poller core: two-bar close detection with future-close drop and successor confirmation, 60 s + ≤120 s jittered due-boundary math, a 200-bar catch-up cap, and one poll path writing only the closed bar through `public.upsert_closed`.**

## Performance

- **Duration:** 5 min
- **Started:** 2026-12-17T09:56:00Z
- **Completed:** 2026-12-17T10:01:00Z
- **Tasks:** 2
- **Files modified:** 4 (3 created, 1 modified)

## Accomplishments

- `select_closed_bar` implements the close rule end-to-end: the still-forming/future-close bar (`open_time + tf > now`) is dropped before it can reach the write gate, the newest closed bar is kept, and the successor row at `open_time + tf` is the exchange's clock-independent confirmation (D-03/D-04). Empty rows → `None` (a single empty OHLCV response is a retry, never an alert).
- `poll_tick`/`next_boundary_after` reuse `timeframe_to_timedelta` for epoch-aligned UTC boundaries (1h/4h/1d = absolute 24 h) and wake at boundary + 60 s; `poll_delay_seconds` returns `60 + uniform(0, JITTER_MAX=120)` so the 72 requests due at 00:00 UTC spread over ≥ 2 minutes (D-01, plan check #4).
- `poll_one_pair` fetches exactly the last 2 bars via `adapter.fetch_page(native_symbol, timeframe, since_ms, 2)`, selects the closed bar, and writes only through the verbatim `UPSERT_SQL` gate (`SELECT public.upsert_closed(...)`) on the ingest role's bound connection. No ccxt/httpx/APScheduler/engine-factory import reaches the module.
- `catch_up_limit = 200` + `plan_catch_up_since` resume one interval past the last stored bar (never `+1`) and clamp a long outage to at most 200 bars of catch-up work; older holes are the sweep's job (D-03/D-05).
- Unit suite (20 tests) and the db-marked integration suite (3 tests) prove forming-bar rejection, idempotent re-poll, and the single-write-path privilege (direct INSERT from the ingest role still 42501).

## Task Commits

Each task was committed atomically:

1. **Task 1: End-to-end polled closed candle: one pair → upsert_closed → inspect (tracer)** - `af1f87d` (feat)
2. **Task 2: Close-detection rules, jitter, catch-up cap — unit suite** - `2208b52` (test)

**Plan metadata:** `docs(03-01): complete poller tracer plan` (see git log for hash)

## Files Created/Modified

- `app/ingest/poller.py` — pure `select_closed_bar`, `timeframe_ms`, `next_boundary_after`/`poll_tick`, `poll_delay_seconds`, `catch_up_limit`/`plan_catch_up_since`, `PollResult`, `poll_one_pair` (the single polled write path) and the verbatim `UPSERT_SQL` gate
- `tests/unit/test_poller.py` — 20 pure-policy tests (close detection, boundary math, jitter, catch-up cap + simulation, unknown timeframe, import-surface guard)
- `tests/integration/test_poller_write.py` — 3 db-marked tests against `cryptocane_test` via the ingest role (write through `upsert_closed`, idempotent re-poll, forming-bar rejection, direct-INSERT 42501)
- `app/ingest/__init__.py` — package layout docstring and `__all__` gain `poller`

## Decisions Made

- **Dedupe/sort inside `select_closed_bar`**: rows are sorted ascending and duplicate `open_time` rows collapsed (last wins) so newest-first (Bybit/OKX) or duplicated rows cannot alter the selection (T-03-01b); `adapters.normalize_rows` remains the primary guarantee.
- **`catch_up_limit` lowercase** = 200 exactly as the plan text names it (plans 04 and 09 reference `poller.catch_up_limit` directly); not a config value — agent's-discretion constant.
- **`plan_catch_up_since` optional `now_ms`**: the 3-argument call resumes at `last_stored + tf`; supplying `now_ms` additionally clamps a long outage to exactly `cap` bars of work (leaving the older hole to the sweep, D-05).
- **Transaction ownership**: `poll_one_pair` takes a bound `AsyncConnection` and does not commit — the caller wraps `async with engine.begin()` so one poll tick is one atomic write. No retry inside; `adapters.call_with_retry` is applied by the host loop (plan 09).
- **`PollAdapter` Protocol** instead of importing `VenueAdapter` keeps ccxt out of `poller.py`'s import surface (asserted by a unit test).
- **`PollResult(exchange, instrument, timeframe, open_time, written)`** is the return value so plan 09 can heartbeat/ping only when `written` is true (real progress, D-14).

## Deviations from Plan

None — behavior matches the plan exactly. Minor implementation choices within the plan's latitude:
- `app/ingest/__init__.py` was touched (not in `files_modified`) only to list `poller` in the package layout/`__all__`.
- `poll_one_pair` returns a `PollResult` dataclass (the plan named the function but not its return shape).
- `plan_catch_up_since` gained an optional keyword-only `now_ms` (3-arg form works as specified).

## Issues Encountered

- The Compose Postgres container was not running at start; `docker compose up -d postgres` brought it up healthy on port 55432 before the db-marked tests.
- `ruff format --check` reports the repo is not format-clean (52 existing files), so only `ruff check` (the enforced lint gate) was applied to the new files — both pass.

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness

- The write path, close detection, jitter and catch-up cap are proven; plans 03-02..03-09 (health state, sweep, alerts, host loop wiring) can build on `poller.select_closed_bar`, `poller.poll_tick`, `poller.poll_delay_seconds`, `poller.catch_up_limit` and `poller.poll_one_pair` without touching `config/` or candle privileges.
- Verification run: `pytest tests/unit -q` → 271 passed; `pytest tests/integration/test_poller_write.py -q` → 3 passed; `pytest tests/unit/test_secrets.py -q` → 13 passed; `pytest tests/integration/test_guard.py -q` → 13 passed; `git check-ignore .env` clean; `config/` byte-identical.
- Live-exchange behaviour (24–48 h soak) still required before Phase 3 closes (per STATE.md).

## Self-Check

- `app/ingest/poller.py` — FOUND
- `tests/unit/test_poller.py` — FOUND
- `tests/integration/test_poller_write.py` — FOUND
- Commit `af1f87d` — FOUND
- Commit `2208b52` — FOUND

---
*Phase: 03-live-streaming-gap-repair-health-alerts*
*Completed: 2026-12-17*
