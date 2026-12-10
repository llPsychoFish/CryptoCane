---
phase: 02-historical-ingest-screener-cross-exchange-validation
plan: 01
subsystem: ingest
tags: [ccxt, backfill, pagination, postgres, upsert_closed, pytest]

# Dependency graph
requires:
  - phase: 01-foundation-schema-closed-candle-invariant
    provides: candles schema, upsert_closed guard, role-bound engines, cryptocane_test harness
provides:
  - app.ingest.paginate (plan_next/advance/is_done) — pure cursor planner
  - app.ingest.adapters (PAGE_SIZE, make_client, VenueAdapter, get_adapter)
  - app.ingest.backfill (DEFAULT_HISTORY_DAYS, PairResult, BackfillAborted, backfill_pair, backfill)
  - python -m app.cli backfill --coins/--exchanges/--timeframes/--since/--until
  - ccxt==4.5.94 pinned in pyproject.toml and uv.lock
affects: [02-03 full 13-coin backfill, 02-04/02-05 validation, phase 3 streaming ingest]

actuals:
  tokens: 79000
  tasks: 3
  commits: 2

tech-stack:
  added: [ccxt==4.5.94]
  patterns:
    - caller-controlled pagination loop (no ccxt auto-paginate)
    - per-page transaction + row-by-row fallback on rejection
    - forming-bar prefilter before the write gate
    - page cap + wall-clock abort for runaway loops

key-files:
  created:
    - app/ingest/__init__.py
    - app/ingest/paginate.py
    - app/ingest/adapters.py
    - app/ingest/backfill.py
    - tests/unit/test_pagination.py
    - tests/integration/test_backfill.py
  modified:
    - app/cli.py
    - pyproject.toml
    - uv.lock

key-decisions:
  - "Pin ccxt==4.5.94, not the newest 4.5.97: a newly added package must sit on PyPI for ≥14 days."
  - "ccxt auto-pagination is a trap (maxCalls=10 truncates); the loop is caller-controlled."
  - "One transaction per page; a rejected page retries one row per transaction so good bars still land and rejected bars are counted and logged."
  - "The forming bar is dropped client-side before the write, so a page of good bars is never rolled back by a 23514 rejection."

patterns-established:
  - "Planner purity: advance(last_open_ms, tf_ms) = last + tf_ms, never +1 (Pitfall 2)."
  - "Single write path: every candle row goes through SELECT public.upsert_closed(...) on the ingest engine."
  - "Adapter seam: native symbol mapping + page size + quote-volume index live in VenueAdapter."

requirements-completed: [DATA-01, DATA-03]

coverage:
  - id: D1
    description: "A live Binance BTC/USDT 1h page flows ccxt -> adapter -> Decimal/UTC -> upsert_closed and shows a positive count in app.cli inspect"
    requirement: DATA-01
    verification:
      - kind: manual_procedural
        ref: "python -m app.cli backfill --coins BTC --exchanges binance --timeframes 1h --since <5d>; python -m app.cli inspect"
        status: pass
    human_judgment: false
  - id: D2
    description: "Re-running the identical backfill inserts zero new rows and leaves count(*) unchanged"
    requirement: DATA-03
    verification:
      - kind: integration
        ref: "tests/integration/test_backfill.py#test_backfill_idempotent_rerun"
        status: pass
      - kind: manual_procedural
        ref: "second identical CLI run printed written=0, count stayed 120"
        status: pass
    human_judgment: false
  - id: D3
    description: "Every candle is written per-row via upsert_closed; a direct INSERT by the ingest role fails with 42501"
    verification:
      - kind: integration
        ref: "tests/integration/test_backfill.py#test_backfill_writes_only_via_upsert_closed"
        status: pass
      - kind: other
        ref: "grep -rn 'INSERT INTO public.candles' app/ingest/ -> no matches"
        status: pass
    human_judgment: false
  - id: D4
    description: "Forming bars are dropped client-side and a rejected bar cannot discard a page (rows_rejected reported, SQLSTATE + open_time logged)"
    verification:
      - kind: integration
        ref: "tests/integration/test_backfill.py#test_backfill_drops_forming_bar"
        status: pass
      - kind: integration
        ref: "tests/integration/test_backfill.py#test_backfill_rejected_row_falls_back"
        status: pass
    human_judgment: false
  - id: D5
    description: "Pagination is contiguous with no overlap or skip and terminates on a short page; a runaway loop aborts via page_cap"
    verification:
      - kind: unit
        ref: "tests/unit/test_pagination.py#test_pages_cover_every_bar_exactly_once"
        status: pass
      - kind: integration
        ref: "tests/integration/test_backfill.py#test_backfill_aborts_on_page_cap"
        status: pass
    human_judgment: false
  - id: D6
    description: "OKX client sets fetchOHLCV.timezone=UTC explicitly and ccxt is pinned exactly at 4.5.94"
    verification:
      - kind: other
        ref: "grep 'ccxt==' pyproject.toml -> ccxt==4.5.94; uv run python -c 'import ccxt; assert ccxt.__version__==\"4.5.94\"'"
        status: pass
      - kind: manual_procedural
        ref: "app/ingest/adapters.py::make_client sets options['fetchOHLCV']={'timezone':'UTC'} for okx"
        status: pass
    human_judgment: false

duration: 9min
completed: 2026-12-10
status: complete
---

# Phase 2 Plan 1: Historical Ingest Backfill (tracer) Summary

**ccxt-backed paginated backfill that writes every closed candle per row through `upsert_closed`, with a forming-bar prefilter, row-level rejection fallback and an idempotent re-run — proven live on Binance BTC/USDT 1h.**

## Performance

- **Duration:** ~9 min (plan start 07:16:28Z, commit 07:25:04Z)
- **Started:** 2026-12-10T07:16:28Z
- **Completed:** 2026-12-10T07:25:04Z
- **Tasks:** 3 (1 checkpoint resolved by human, 1 tracer, 1 expansion)
- **Files modified:** 9 (incl. uv.lock)

## Task 1 — ccxt pin approved (checkpoint resolved by human)

The blocking `checkpoint:human-verify` was resolved **with an amended pin**:

- **Install `ccxt==4.5.94` exactly — not `4.5.96`.** Rule applied by the user: a newly
  added package needs **≥14 days on PyPI** as of 2026-12-10. `4.5.94` was uploaded
  **2026-11-23T15:24:07Z** (17 days old); `4.5.95` / `4.5.96` / `4.5.97` are
  deliberately skipped as too new.
- Identity check (automated, re-run before install):
  `ccxt 4.5.94 present, uploaded 2026-11-23` — name exactly `ccxt`, no yanked artifacts,
  project URLs point at the official `github.com/ccxt/ccxt`.
- Installed with `uv add "ccxt==4.5.94"`; `pyproject.toml` now contains the literal
  `ccxt==4.5.94` and `uv.lock` pins the sdist + wheel hashes. No floating spec, no upgrade.
- Verified: `uv run python -c "import ccxt; assert ccxt.__version__ == '4.5.94'"` passes.

## Accomplishments

- **Live tracer proof:** `backfill --coins BTC --exchanges binance --timeframes 1h --since <5d>`
  fetched 120 bars, wrote 117 new rows (3 already present), and `inspect` shows 120 candles
  for `binance / BTC/USDT / 1h`. The identical second run reported `written=0` and the count
  stayed at 120.
- **Single write path preserved:** `grep -rn "INSERT INTO public.candles" app/ingest/` is empty;
  `scripts/verify_roles.sql` is untouched (`git diff --exit-code` clean). Integration test
  asserts a direct INSERT as the ingest role fails with SQLSTATE `42501`.
- **Pure planner:** `plan_next` clamps a page so it never asks past `now`; `advance` is
  `last_open_ms + tf_ms` (never `+1`); `is_done` terminates on a short/empty page. Unit test
  proves the concatenated pages cover every bar exactly once.
- **Rejection fallback:** a page is one transaction; if it raises, the same rows retry
  one-per-transaction, each rejected bar is logged with SQLSTATE + `open_time`, and
  `PairResult.rows_rejected` reports the count. Integration test injects `low > high` →
  `rows_written=2`, `rows_rejected=1`, SQLSTATE `23514` logged.
- **Runaway guard:** `page_cap` (400) and `wall_clock_seconds` (3600) raise `BackfillAborted`;
  `backfill` returns exit code 2 on abort.

## Files Created/Modified

- `app/ingest/__init__.py` — package contract: all exchange I/O here, every write via `upsert_closed`.
- `app/ingest/paginate.py` — `plan_next`, `advance`, `is_done` (pure, no I/O).
- `app/ingest/adapters.py` — `PAGE_SIZE` (500/1000/300), `QUOTE_VOLUME_INDEX`, `make_client`
  (OKX `fetchOHLCV.timezone=UTC` explicit), frozen `VenueAdapter` (`native_symbol`, `fetch_page`),
  `get_adapter`.
- `app/ingest/backfill.py` — `DEFAULT_HISTORY_DAYS=730`, `PairResult`, `BackfillAborted`,
  `backfill_pair`, `backfill`; per-page txn + row fallback; forming-bar prefilter.
- `app/cli.py` — `backfill` subcommand (`--coins/--exchanges/--timeframes/--since/--until`),
  ISO-8601 aware-UTC parsing (naive rejected → exit 2), per-pair summary table, ingest engine
  disposed in `finally`; module docstring role table updated.
- `pyproject.toml`, `uv.lock` — `ccxt==4.5.94`.
- `tests/unit/test_pagination.py` — 9 pure tests.
- `tests/integration/test_backfill.py` — 5 `@pytest.mark.db` tests against `cryptocane_test`
  and the real ingest/app roles.

## Decisions Made

- **ccxt pin quarantined at 4.5.94** (human-amended, recorded in STATE.md) instead of the
  STACK.md-recommended 4.5.96; the `1Dutc` adapter behaviour D-07 depends on is unchanged in 4.5.x.
- **Lazy ccxt import in `app.cli._backfill`** so `inspect`/`seed` do not pay ccxt import cost.
- **Test double at the adapter seam** for integration tests; captured real fixtures remain plan
  02-03's job (Pitfall 13).
- **`AllRowsAdapter` variant** lets a stub return the in-progress candle even when the planner
  clamped the window, so the client-side forming-bar filter is genuinely exercised rather than
  vacuously satisfied by the `now` clamp.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] `plan_next` return value not unpacked**
- **Found during:** Task 2 (manual tracer run — first live call)
- **Issue:** `limit = plan_next(...)` assigned the whole `(since, limit)` tuple; ccxt then
  raised `TypeError: '<' not supported between instances of 'int' and 'tuple'`.
- **Fix:** `_, limit = plan_next(...)`.
- **Files modified:** `app/ingest/backfill.py`
- **Verification:** live backfill wrote 120 bars; `test_pagination.py` + `test_backfill.py` green.
- **Committed in:** `a1fa4a3` (Task 2 commit)

**2. [Rule 1 - Bug] Forming-bar test did not exercise the filter**
- **Found during:** Task 3 (first integration run)
- **Issue:** `plan_next` clamps the page to `now`, so the stub never returned the still-open bar
  and `rows_seen` was 2, not 3 — the client-side drop was untested.
- **Fix:** added `AllRowsAdapter` (returns every row at/after `since`, ignoring `limit`) so the
  forming bar reaches the filter; test now proves `rows_seen=3`, `rows_written=2`.
- **Files modified:** `tests/integration/test_backfill.py`
- **Verification:** `pytest -q tests/integration/test_backfill.py` → 5 passed.
- **Committed in:** `e2524b3` (Task 3 commit)

---

**Total deviations:** 2 auto-fixed (2 bugs)
**Impact on plan:** Both were correctness fixes found by the plan's own verification steps; no scope creep, no architectural change.

## Issues Encountered

- **Pre-existing unrelated test failure:** `tests/unit/test_secrets.py::test_no_credential_values_in_tracked_files`
  fails because `git grep` matches `PASSWORD=${..._PW}` assignment lines in `scripts/init-env.sh`
  (added with quick task 261209-g8u). Out of scope for this plan — logged in
  `deferred-items.md`. Full suite otherwise: 56 passed, 1 failed (that test).

## Known Stubs

None. The adapter's `quote_volume_index` is data for plan 02-03/04 (screener reads raw
quote volume); it is not an unwired stub.

## Threat Flags

None — no new network endpoint, auth path or trust boundary beyond the exchange REST client
already covered by T-02-01..T-02-04.

## Verification Evidence

| Check | Result |
|---|---|
| `uv run python -c "import ccxt; assert ccxt.__version__=='4.5.94'"` | pass |
| `grep -n 'ccxt==' pyproject.toml` | `ccxt==4.5.94` |
| `grep -rn "INSERT INTO public.candles" app/ingest/` | no matches |
| `git diff --exit-code scripts/verify_roles.sql` | clean |
| `python -m app.cli backfill --coins BTC --exchanges binance --timeframes 1h --since <5d>` | exit 0, 120 bars, 117 new |
| `python -m app.cli inspect` | `binance BTC/USDT 1h 120` |
| second identical backfill run | `written=0`, count unchanged |
| `pytest -m "not db" tests/unit/test_pagination.py -x` | 9 passed |
| `pytest -q tests/integration/test_backfill.py` | 5 passed |
| `ruff check app tests` | All checks passed |

## Next Phase Readiness

- Plan 02-03 can scale this loop to 13 coins × 3 exchanges × 3 timeframes without re-proving
  pagination or the write path; it still needs captured real fixtures and the full 730-day run.
- OKX daily (`1Dutc`) behaviour is wired but not yet proven live — plan 02-03/02-05 owns the
  real-fixture boundary test (D-08).
- Binance public REST is reachable from this workstation (verified again 2026-12-10); VPS-region
  reachability remains an open Phase 7 check.

---
*Phase: 02-historical-ingest-screener-cross-exchange-validation*
*Completed: 2026-12-10*

## Self-Check: PASSED

- All 6 created code/test files exist on disk (verified 2026-12-10).
- Task commits `a1fa4a3` and `e2524b3` exist in git history.
- `02-01-SUMMARY.md` exists at the phase directory.
