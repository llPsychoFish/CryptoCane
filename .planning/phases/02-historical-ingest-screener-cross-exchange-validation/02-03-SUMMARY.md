---
phase: 02-historical-ingest-screener-cross-exchange-validation
plan: 03
subsystem: ingest
tags: [ccxt, backfill, idempotency, checksums, okx-1dutc, quote-volume, seed-migration, pytest]
status: complete
dependency-graph:
  requires:
    - phase: 02
      plan: 01
      provides: "app.ingest adapters/planner/backfill tracer, public.upsert_closed write path, backfill CLI"
    - phase: 01
      provides: "public.candles schema, timeframe_interval, SECURITY DEFINER upsert_closed, Instrument/InstrumentSymbol tables"
  provides:
    - "alembic/versions/0008_seed_candidate_coins.py (LINK/LTC/AVAX/SUI/TON + 15 symbol rows)"
    - "app.ingest.adapters per-venue quote-volume/listing/normalisation + OKX 1Dutc timezone"
    - "app.ingest.backfill full-scope backfill, checksums(), MAX_PAGES_PER_PAIR, MAX_WALL_CLOCK_SECONDS, BackfillAborted"
    - "app.cli backfill --checksum-only and the cost/window run banner"
    - "captured real fixtures for binance/bybit/okx (1d, okx 1Dutc, okx 1h)"
  affects:
    - "plan 02-05 (calibration reads the stored candles and per-pair coverage)"
    - "plan 02-06 (screen/reference selection reads stored candles + frozen config)"
    - "plan 02-07 (disagreement report reads stored rows across venues)"
tech-stack:
  added: []
  patterns:
    - "one write path: every bar goes through public.upsert_closed (append-only, DO NOTHING)"
    - "idempotency proven from stored rows via md5(string_agg(... ORDER BY open_time))"
    - "captured real exchange responses as fixtures, dated in the filename"
    - "client-side forming-bar filter (newest REST row is the open candle)"
key-files:
  created:
    - alembic/versions/0008_seed_candidate_coins.py
    - tests/integration/test_seed_candidates.py
    - tests/fixtures/binance/binance_1d_2026-12-10.json
    - tests/fixtures/bybit/bybit_1d_2026-12-10.json
    - tests/fixtures/okx/okx_1d_1Dutc_2026-12-10.json
    - tests/fixtures/okx/okx_1h_2026-12-10.json
  modified:
    - app/seed.py
    - app/ingest/adapters.py
    - app/ingest/paginate.py
    - app/ingest/backfill.py
    - app/cli.py
    - tests/unit/test_adapters.py
    - tests/integration/test_backfill.py
key-decisions:
  - "The seed is an idempotent migration (0008), not a runtime seed call, so re-running changes nothing and candidate symbols resolve through the same path"
  - "checksums() computes the digest from stored rows only (never the in-flight fetch buffer), so it proves DATA-03 rather than restating the fetch"
  - "upsert_closed stays append-only (ON CONFLICT DO NOTHING); a re-run must write zero rows, and a revised venue bar warns but never overwrites"
  - "Quote volume is read from each venue's own field (binance idx 7 oldest-first, bybit idx 6 newest-first, okx idx 7 newest-first); close x volume is never used"
requirements-completed: [DATA-01, DATA-03]
coverage:
  - id: D1
    description: "Idempotent migration 0008 seeds LINK/LTC/AVAX/SUI/TON plus their 15 instrument_symbols rows; re-seeding changes nothing"
    requirement: DATA-01
    verification:
      - kind: integration
        ref: "tests/integration/test_seed_candidates.py#test_seed_is_idempotent_and_candidates_resolve"
        status: pass
      - kind: unit
        ref: "tests/integration/test_seed_candidates.py#test_migration_revises_0007_and_has_narrow_downgrade"
        status: pass
    human_judgment: false
  - id: D2
    description: "Full-scope backfill sweeps all coins x venues x timeframes sequentially through upsert_closed, reads per-venue quote volume, and aborts on page cap / wall clock"
    requirement: DATA-01
    verification:
      - kind: integration
        ref: "tests/integration/test_backfill.py#test_full_sweep_two_coins_three_timeframes"
        status: pass
      - kind: integration
        ref: "tests/integration/test_backfill.py#test_backfill_aborts_on_page_cap"
        status: pass
      - kind: unit
        ref: "tests/unit/test_adapters.py#test_quote_volume_indices_are_per_venue"
        status: pass
      - kind: unit
        ref: "tests/unit/test_adapters.py#test_binance_is_oldest_first_bybit_okx_newest_first"
        status: pass
    human_judgment: false
  - id: D3
    description: "OKX daily bars land on midnight-UTC boundaries on captured real fixtures and one daily bar rebuilds exactly from its 24 hourly bars"
    requirement: DATA-01
    verification:
      - kind: unit
        ref: "tests/unit/test_adapters.py#test_okx_daily_is_utc_midnight"
        status: pass
      - kind: unit
        ref: "tests/unit/test_adapters.py#test_okx_daily_rebuilds_from_hours"
        status: pass
      - kind: unit
        ref: "tests/unit/test_adapters.py#test_make_client_okx_sets_utc_timezone"
        status: pass
    human_judgment: false
  - id: D4
    description: "An identical second sweep produces byte-identical per-pair digests, zero duplicate rows and zero new rows"
    requirement: DATA-03
    verification:
      - kind: integration
        ref: "tests/integration/test_backfill.py#test_idempotent_full_rerun"
        status: pass
    human_judgment: false
  - id: D5
    description: "No candle that has not closed is ever stored"
    requirement: DATA-03
    verification:
      - kind: integration
        ref: "tests/integration/test_backfill.py#test_no_forming_bar_stored"
        status: pass
      - kind: integration
        ref: "tests/integration/test_backfill.py#test_backfill_drops_forming_bar"
        status: pass
    human_judgment: false
  - id: D6
    description: "`backfill --checksum-only` prints per (venue, instrument, timeframe) bars, first/last bar and a deterministic md5 digest from stored rows"
    requirement: DATA-03
    verification:
      - kind: manual_procedural
        ref: "python -m app.cli backfill --checksum-only (ran 2026-12-10; printed 728/182/30 bars with digests per pair)"
        status: pass
    human_judgment: false
  - id: D7
    description: "The real 730-day, 13-coin x 3-venue x 3-timeframe sweep is actually executed against the exchange APIs"
    requirement: DATA-01
    verification:
      - kind: manual_procedural
        ref: "python -m app.cli backfill, 2026-12-10 (window 2024-12-10T12:18Z..2026-12-10T12:18Z): 1,618 fetch requests, 0 failed pairs, 0 rejected rows, 832,136 rows stored"
        status: pass
      - kind: manual_procedural
        ref: "second run immediately after: 0 fetch requests, 0 inserts, --checksum-only output byte-identical"
        status: pass
      - kind: manual_procedural
        ref: "scripts/verify_ingest.py: 7/7 (Binance archive fidelity, quote-volume units, OKX daily boundary on 2 DST dates)"
        status: pass
    human_judgment: false
actuals:
  tokens: 19000
  tasks: 3
  commits: 6
metrics:
  duration: "n/a (tasks 1-2 in an earlier session; task 3 finished manually during close-out)"
  completed: "2026-12-10"
---

# Phase 2 Plan 3: Full-Scope Ingestion & Idempotency Summary

**All 13 coins backfill through the single `upsert_closed` gate with per-venue quote volume, resumable pagination and runaway guards, proven idempotent by stored-row checksums and by OKX daily bars captured on real midnight-UTC fixtures. The real 730-day sweep ran to completion: 1,618 requests, 0 failed pairs, 0 rejections, 832,136 rows, and an immediate second run wrote nothing.**

## Real-Data Gate (2026-12-10)

Window `2024-12-10T12:18:03Z .. 2026-12-10T12:18:03Z`, venues binance/bybit/okx, 13 coins, 1h/4h/1d.

| Gate point | Result |
|---|---|
| Per-pair coverage | 108 of 111 pairs at exactly 17,519 / 4,379 / 729 bars; every pair satisfies `bars == (last - first)/tf + 1`; 0 interior gaps from the `lag()` query |
| Rejected rows | 0 across all 1,618 pages |
| Request count | **1,618** — exactly the per-pair arithmetic: 10 fully listed coins × 148 (binance 47 + bybit 24 + okx 77) + ETH 101 (bybit+okx replay) + TON-binance 37; BTC needed 0 (already complete) |
| Hand spot-check | BTC/USDT 1h 2026-06-15 12:00Z: stored OHLCV identical to all three venues' live responses **and** to Binance's official archive CSV (`data.binance.vision`), with `ccxt` out of the path |
| Date range | first 1h 2024-12-10 13:00 (first fully closed hour), last 1h 2026-12-10 11:00, 4h 08:00, 1d 2026-12-09 — all closed; 0 forming bars stored |
| Second run | 0 fetch requests, 0 inserts, `--checksum-only` byte-identical; 832,136 rows before and after |
| OKX daily | 0 non-midnight `1d` bars stored anywhere; daily bar rebuilds exactly from its 24 hourly bars on 2026-06-15, 2026-03-29 and 2026-10-25 (DST dates) |

**TON finding (exchange-side, not a bug):** `TON/USDT` is not listed on bybit or okx, and its binance market ends at 2026-06-30 (13,598 / 3,399 / 567 bars, structurally continuous). It therefore fails the `listed >= 2 of 3` admission rule and its history stops 163 days before the window end. Recorded, never interpolated. `02-05`/`02-06` must expect TON to be ineligible.

## Performance

- **Duration:** split across sessions (tasks 1-2 earlier; task 3 closed out manually; the real sweep and its fixes in the final session)
- **Tasks:** 3 (+3 follow-up fix commits)
- **Files modified:** 10 (6 created, 4 modified)
- **Tests:** full suite 168 passed; 28 DB-marked tests passed (`pytest -m db`)

## Accomplishments

- `alembic/versions/0008_seed_candidate_coins.py` + `app/seed.py` — the five candidate coins and their 15 venue symbol rows are seeded idempotently, so `LINK/USDT` and friends resolve without a runtime seed call.
- `app/ingest/adapters.py` — per-venue quote volume (`binance` index 7 oldest-first, `bybit` index 6 newest-first, `okx` index 7 newest-first), `is_listed`, ascending normalisation, retry/backoff, and OKX `fetchOHLCV.timezone = "UTC"` (the `1Dutc` boundary).
- `app/ingest/backfill.py` — full-scope `backfill()` with resumable cursor pagination, `MAX_PAGES_PER_PAIR` / `MAX_WALL_CLOCK_SECONDS` aborting via `BackfillAborted` (exit 2), and `checksums()` computing the digest from stored rows only.
- `app/cli.py` — `backfill --checksum-only` is a pure read (never builds a ccxt client) and the run banner states the real window/venue/coin/cost expectation.
- Fixtures captured from the live APIs and dated in the filename: `binance_1d_2026-12-10.json`, `bybit_1d_2026-12-10.json`, `okx_1d_1Dutc_2026-12-10.json`, `okx_1h_2026-12-10.json`.

## Task Commits

Each task was committed atomically:

1. **Task 1: seed the 5 candidate coins via migration 0008** — `cdc7a8b` (feat)
2. **Task 2: full-scope backfill, quote-volume fetch, resume and runaway guards** — `1aec0e3` (feat)
3. **Task 3: OKX daily UTC boundary on real fixtures + checksum idempotency proof** — `cd62f62` (test)

Follow-ups forced by the real sweep:

4. **Retry transport errors, isolate failed pairs, resume from tail** — `0fadb55` (fix)
5. **`backfill --full` replay to repair interior gaps** — `a7d4e03` (fix)
6. **Repeatable data-faithfulness script** — `494a0e7` (test)

**Plan metadata:** `docs(02-03): complete plan` (this commit)

## Files Created/Modified

- `alembic/versions/0008_seed_candidate_coins.py` — idempotent candidate seed, `down_revision = 0007`, narrow downgrade.
- `app/seed.py` — `COINS` extended to 13; one `_build_statements` path.
- `app/ingest/adapters.py` — quote-volume index per venue, `is_listed`, `normalize_rows`, retry/backoff, OKX UTC timezone.
- `app/ingest/paginate.py` — page planning / `is_done` termination.
- `app/ingest/backfill.py` — `backfill`, `backfill_pair`, `checksums`, `PairChecksum`, abort guards.
- `app/cli.py` — `--checksum-only`, banner, exit-code contract.
- `tests/unit/test_adapters.py` — quote-volume indices, ordering, forming-bar filter, OKX daily boundary + 24h rebuild + UTC timezone (7 tests).
- `tests/integration/test_backfill.py` — single write path, forming-bar drop, rejected-row fallback, idempotent rerun, page-cap abort, full sweep, no forming bar stored, **checksum-stable full re-run** (11 DB tests).
- `tests/integration/test_seed_candidates.py` — seed idempotency + migration/downgrade shape.
- `tests/fixtures/{binance,bybit,okx}/*.json` — real captured responses, capture date in the filename.

## Decisions Made

- Idempotent seed migration over a runtime seed call: candidate symbols must resolve through the same instrument path, and re-running must be a no-op.
- `checksums()` reads stored rows (md5 over `open_time`-ordered OHLCV), not the fetch buffer — otherwise the idempotency test would merely restate the input.
- Append-only write path kept: `upsert_closed` compares and warns on drift but `DO NOTHING` on conflict, so a re-run cannot silently rewrite history.
- Residual `--checksum-only` has no CLI test; verified by command (`python -m app.cli backfill --checksum-only`, real output above) rather than a unit test.

## Deviations from Plan

### Close-out deviation (Task 3)

**Task 3 was completed manually during plan close-out rather than by the original executor session.**
- **Found during:** `/gsd-execute-phase 02` safe-resume gate — two task commits existed (`cdc7a8b`, `1aec0e3`) with no `02-03-SUMMARY.md`, and task 3 was left uncommitted.
- **Issue:** The resume gate forbids silently re-dispatching an executor over partial commits (duplicate-work risk).
- **Fix:** Finished task 3 in the orchestrator: added `test_idempotent_full_rerun` (checksum table equality, zero duplicate rows, zero second-run writes), ran the full suite, then committed the tests and this summary separately.
- **Verification:** `pytest -q` → 168 passed; `pytest -m db` → 28 passed.

### Robustness patch (found by the first real sweep)

The first live sweep aborted at 196 requests on a transient `ccxt.NetworkError('bybit GET .../kline?symbol=ETHUSDT...')`. The re-probe of the identical request succeeded seconds later, so it was transport, not a block. Three commits fixed the behavior the plan already promised:

- `0fadb55` `fix(02-03): retry transient errors, isolate failed pairs, resume from tail` — `call_with_retry` now retries `NetworkError`/`RequestTimeout` with exponential backoff + jitter (5 attempts), rate-limits back off 4× longer, non-retryable errors still fail immediately; `backfill()` records a `failed:` pair, keeps sweeping and makes the CLI exit non-zero; `backfill_pair` resumes at `last_bar + timeframe` only when stored history starts at the window, otherwise replays from `since` (protects against the 30-day tracer rows on bybit/okx ETH).
- `a7d4e03` `fix(02-03): add backfill --full to replay the window and repair interior gaps` — tail resume cannot heal a hole left mid-history, so `--full` threads `resume=False` and relies on the append-only write path to fill only what is missing.
- `494a0e7` `test(02-03): make the data-faithfulness checks repeatable` — `scripts/verify_ingest.py` (archive fidelity, quote-volume units, OKX daily on DST dates) with a non-zero exit and a proven-failing run.

New tests: transient retried then succeeds; exhausted retries raise after five attempts; non-retryable (`BadSymbol`) never retried; rate-limit backs off longer; one failed pair isolated with a non-zero exit while the good venue stores its bars; resume from `last_bar + tf`; stale-history replay from `since`; `--full` replay writes nothing over complete data. Suite: 176 passed, 32 DB tests.

### Fault-injection check (test can fail)

The idempotency test was proven able to fail before being accepted: `public.upsert_closed` was temporarily replaced on the **test** database with a `DO UPDATE` variant, and a re-run returning a revised volume produced differing digests and 27 second-run writes. The test failed on `first_checksums == second_checksums` (index 0, `binance BTC/USDT 1d`: `2ac6d399…` vs `e662cdd0…`). The original append-only function was then restored and re-verified (`DO NOTHING` present, `DO UPDATE` absent). The same injection also made the resume-based rerun test red when tail resume was temporarily disabled, so the full-rerun test can fail too.

## Issues Encountered

- The only `upsert_closed` DDL in the repo is append-only; there is no staging table or batch insert, and the ingest role has `EXECUTE` on the function but **no** `INSERT` on `public.candles` (verified against the test DB).
- The first live sweep exposed the missing transport retry and whole-sweep abort; both are fixed above and re-proven by the completed sweep.
- `TON/USDT` is single-venue and its binance market ended 2026-06-30 — an exchange-side fact recorded as a finding, not a gap to fill.
- The 30-day quote-volume totals move daily (Binance 60.22B → 59.35B between two runs minutes apart), so `02-06` now records `volume_window_end` (data cutoff) alongside `frozen_at` (selection date) to keep a close reference call reproducible.

## User Setup Required

None — no external service configuration required.

## Next Phase Readiness

- 02-04 (screener/comparator) is complete and depends only on pure functions.
- `public.candles` is populated: 832,136 rows for all 13 coins on every venue that lists them, 730-day window, zero interior gaps.
- 02-05 (calibration) can proceed. Expect TON to be ineligible (single venue, market ended 2026-06-30) and treat that as data, not a failure.
- Re-running `python -m app.cli backfill` is the resume mechanism and writes 0 rows when no bar has closed; `--full` replays the window to repair a hole.
- Run `scripts/verify_ingest.py` after adding coins or moving hosts; it exits non-zero on any fidelity mismatch.

---
*Phase: 02-historical-ingest-screener-cross-exchange-validation*
*Completed: 2026-12-10*
