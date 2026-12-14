---
phase: 02-historical-ingest-screener-cross-exchange-validation
plan: 05
subsystem: screener
tags: [calibration, thresholds, spread-snapshot, percentiles, tolerances, order-book, cli, report, decimal]
status: complete
dependency-graph:
  requires:
    - phase: 02
      plan: 02
      provides: "Thresholds / ToleranceSet validated config models"
    - phase: 02
      plan: 03
      provides: "populated public.candles (832,136 rows), fetch_quote_volume, is_listed, OKX 1Dutc"
    - phase: 02
      plan: 04
      provides: "Completeness / load_completeness / median_spread_bps, align_rows, bps_diff"
    - phase: 01
      provides: "app.domain (to_decimal, require_utc, timeframe_to_timedelta), app.db app_engine"
  provides:
    - "app.ingest.book.SpreadSnapshot, spread_bps_from_book, fetch_spread_snapshot"
    - "app.screener.tables.format_table (shared fixed-width formatter)"
    - "app.screener.calibrate.CoinCalibrationInput, ThresholdProposal, propose_thresholds, _percentile, render_proposal, write_proposal_report"
    - "app.cli calibrate subcommand (--spread-samples, --write/--no-write)"
    - "reports/thresholds-proposal-2026-12-10.md (real measured proposal, committed as evidence)"
  affects:
    - "plan 02-06 (freezes this proposal's floor/cap/tolerances into config/screening_thresholds.toml)"
tech-stack:
  added: []
  patterns:
    - "spread measured as a labelled median-of-N snapshot; None (n/a) for an empty/crossed/failed book, never 0"
    - "thresholds derived by nearest-rank percentiles over measured samples; thin data raises instead of guessing"
    - "tolerance calibration is reference-independent (all pairwise venue comparisons), breaking the D-05/D-09 circular dependency"
    - "one shared format_table for stdout and Markdown report tables"
    - "dated report written with open(..., 'x') and -2/-3 suffixes; never overwrites, never writes config/"
key-files:
  created:
    - app/ingest/book.py
    - app/screener/tables.py
    - app/screener/calibrate.py
    - tests/unit/test_book.py
    - tests/unit/test_calibrate.py
    - reports/thresholds-proposal-2026-12-10.md
  modified:
    - app/cli.py
    - app/screener/metrics.py
key-decisions:
  - "volume floor = p25 of the 8 launch coins' best eligible-venue 30-day USDT quote volume; spread cap = p75 of launch coins' median snapshot spread (2x median if tight)"
  - "tolerances: close/open = p99.9, high/low = p99.5 x 1.5, each floored at 5 bps with high/low >= close (nearest-rank so a tolerance is always an observed sample)"
  - "nearest-rank percentile computed with Decimal ceil to avoid 0.999*1000 = 1000 float drift"
  - "the evidence run used --spread-samples 3 (CLI default remains 5) to keep live order-book volume modest; the report labels the real N"
  - "TON kept visible as EXCLUDED in the report rather than dropped: single venue (binance), market ended 2026-06-30, fails listed>=2of3"
patterns-established:
  - "SpreadSnapshot: a snapshot is only trusted if labelled with samples + captured_at"
  - "propose_thresholds refuses thin data (missing launch coin / empty sample) with the missing input named"
requirements-completed: [DATA-04]
coverage:
  - id: D1
    description: "Order-book spread snapshot: median of N readings, None (n/a) for empty/crossed/failed books, never a 0 bps spread"
    requirement: DATA-04
    verification:
      - kind: unit
        ref: "tests/unit/test_book.py (12 tests: formula, degraded book, median, all-failed, sample count)"
        status: pass
    human_judgment: false
  - id: D2
    description: "Calibration engine derives volume floor, spread cap and per-timeframe tolerances from measured samples only"
    requirement: DATA-04
    verification:
      - kind: unit
        ref: "tests/unit/test_calibrate.py#test_floor_and_cap_come_from_launch_coins_only"
        status: pass
      - kind: unit
        ref: "tests/unit/test_calibrate.py#test_high_low_tolerances_are_not_tighter_than_close"
        status: pass
    human_judgment: false
  - id: D3
    description: "Thin data is refused with the missing input named (no invented numbers)"
    requirement: DATA-04
    verification:
      - kind: unit
        ref: "tests/unit/test_calibrate.py#test_missing_launch_coin_raises_naming_it"
        status: pass
      - kind: unit
        ref: "tests/unit/test_calibrate.py#test_empty_comparison_sample_raises"
        status: pass
    human_judgment: false
  - id: D4
    description: "`calibrate` CLI measures the real backfill, prints distributions + proposal, and writes a dated report without ever touching config/"
    requirement: DATA-04
    verification:
      - kind: manual_procedural
        ref: ".venv/bin/python -m app.cli calibrate --no-write (2026-12-10, real backfill: volume_window_end=2026-12-09T00:00:00+00:00; floor 809,257,563.72; cap 2.07 bps)"
        status: pass
      - kind: unit
        ref: "tests/unit/test_calibrate.py#test_render_proposal_holds_stamp_fields"
        status: pass
      - kind: manual_procedural
        ref: "git status --porcelain config/ -> empty after a calibration run"
        status: pass
    human_judgment: false
  - id: D5
    description: "The dated proposal report never overwrites an existing file (-2/-3 suffix)"
    requirement: DATA-04
    verification:
      - kind: unit
        ref: "tests/unit/test_calibrate.py#test_proposal_report_never_overwrites"
        status: pass
    human_judgment: false
  - id: D6
    description: "Ineligible TON stays visible in the report with its exclusion reason rather than being silently dropped"
    requirement: DATA-04
    verification:
      - kind: manual_procedural
        ref: "reports/thresholds-proposal-2026-12-10.md coin coverage table row: TON | candidate | 1 | 679,516,237 | n/a | EXCLUDED | single venue (binance only); market ended 2026-06-30; fails listed>=2of3"
        status: pass
    human_judgment: false
actuals:
  tokens: 16010
  tasks: 3
  commits: 3
metrics:
  duration: "~40 min"
  completed: "2026-12-10"
---

# Phase 2 Plan 5: Threshold Calibration Summary

**A `calibrate` command that measures the real 832,136-row backfill — volume floor 809.26M USDT, spread cap 2.07 bps, per-field tolerances 20.6/20.9/25.4/34.6 bps at 1h — and emits a dated, git-stamped proposal report while leaving `config/` byte-identical.**

## Performance

- **Duration:** ~40 min
- **Tasks:** 3
- **Files modified:** 8 (6 created, 2 modified)
- **Tests:** 167 pass under `pytest -m "not db"` (32 DB tests deselected); 23 new across the two plan suites (12 book, 11 calibrate)

## Measured result (the evidence run, 2026-12-10)

- **volume_window_end:** `2026-12-09T00:00:00+00:00` (UTC open time of the newest closed daily bar the 30-day sums cover — the same cutoff for every coin and venue)
- **calibrated_at:** `2026-12-10` · **git_sha:** `e66b9cc` (HEAD at generation)

| Proposed value | Value |
|---|---|
| `volume_floor_usdt` (p25 of launch best-eligible-venue 30d quote volume) | **809,257,563.72** |
| `spread_cap_bps` (p75 of launch median snapshot spread) | **2.07** |
| `completeness_min_pct` / `history_min_days` (fixed by D-11) | 99 / 365 |

**Per-field tolerances (bps, floored at 5, high/low ≥ close):**

| tf | close (p99.9) | open (p99.9) | high (p99.5×1.5) | low (p99.5×1.5) |
|---|---|---|---|---|
| 1h | 20.64 | 20.96 | 25.39 | 34.60 |
| 4h | 20.40 | 20.63 | 31.57 | 47.37 |
| 1d | 23.61 | 23.11 | 47.47 | 94.86 |

**Launch-coin 30-day volume distribution (USDT):** ADA 602.0M, TRX 809.3M, DOGE 1.14B, BNB 2.87B, XRP 4.03B, SOL 7.59B, ETH 23.44B, BTC 60.22B.

**Launch-coin spread snapshot (bps):** BTC 0.02, ETH 0.07, BNB 0.22, XRP 1.24, SOL 1.66, DOGE 2.07, TRX 3.69, ADA 7.74.

**TON exclusion (kept visible in the report, never dropped, never interpolated):**
`TON | candidate | 1 venue | volume 679.5M (last 30 bars, ended 2026-06-30) | spread n/a | EXCLUDED — single venue (binance only); market ended 2026-06-30; fails listed>=2of3`.

The calibration deliberately runs over the **12 eligible coins** (BTC, ETH, SOL, XRP, BNB, DOGE, ADA, TRX, LINK, LTC, AVAX, SUI). TON is measured and reported but cannot enter any launch-only percentile because it is a candidate and is listed on only one venue.

## Accomplishments

- `app/ingest/book.py` — `SpreadSnapshot` + `spread_bps_from_book` + async `fetch_spread_snapshot`: a labelled median-of-N order-book spread that returns `None` (never `0`) on an empty, crossed or entirely failed book, so a deleted/one-sided book can never pass the spread cap.
- `app/screener/tables.py` — a single `format_table(headers, rows, aligns)` fixed-width formatter shared by stdout and the Markdown report; ragged rows raise rather than shift columns.
- `app/screener/calibrate.py` — `CoinCalibrationInput`, `ThresholdProposal`, `_percentile` (nearest-rank over a sorted copy), `propose_thresholds`, `render_proposal`, `write_proposal_report`. Floor = p25, cap = p75 (or 2× median when tight), tolerances = p99.9 / p99.5×1.5 floored at 5 bps, all computed over **all pairwise** venue differences (reference-independent).
- `app/cli.py calibrate` — reads completeness + stored bars, fetches live 30-day quote volume and spread snapshots per listed (coin, venue), computes pairwise bps samples, prints distributions and the proposed `Thresholds`, stamps `calibrated_at`/`git_sha`/`volume_window_end`, and writes `reports/thresholds-proposal-YYYY-MM-DD.md` with mode `x` + `-2`/`-3` collision suffixes. `--no-write` prints only.
- `reports/thresholds-proposal-2026-12-10.md` — the real, committed proposal (114 lines), with provenance, thresholds, tolerances, both distributions, the full 13-coin coverage table (TON excluded) and notes.

## Task Commits

Each task was committed atomically:

1. **Task 1: order-book spread snapshot as a labelled median-of-N** — `67edcf2` (feat)
2. **Task 2: calibration engine + shared table formatter** — `e66b9cc` (feat)
3. **Task 3: `calibrate` CLI + dated proposal report (evidence), plus the asyncpg cast fix** — `9f0835e` (feat)

**Plan metadata:** `docs(02-05): complete plan` (this SUMMARY commit)

## Files Created/Modified

- `app/ingest/book.py` — `SpreadSnapshot`, `spread_bps_from_book`, `fetch_spread_snapshot`.
- `app/screener/tables.py` — `format_table`.
- `app/screener/calibrate.py` — `CoinCalibrationInput`, `ThresholdProposal`, `_percentile`, `propose_thresholds`, `render_proposal`, `write_proposal_report`.
- `app/cli.py` — `calibrate` subcommand and its `_calibrate`/helpers (`_git_sha`, `_config_note`, `_newest_daily_open`, `_pairwise_samples`).
- `app/screener/metrics.py` — `COMPLETENESS_SQL` NULL filter cast to `text` (see Deviations).
- `tests/unit/test_book.py` — 12 pure tests (fake client, no network).
- `tests/unit/test_calibrate.py` — 11 pure tests (percentiles, launch-only floor/cap, thin-data refusal, format_table, writer collision, render stamps).
- `reports/thresholds-proposal-2026-12-10.md` — committed evidence.

## Decisions Made

- The floor uses each launch coin's **volume-rule-winning eligible venue** (max 30-day quote volume among ≥99% complete venues); the cap uses each launch coin's **median** eligible-venue snapshot spread, then p75 across coins — matching the plan's must-haves.
- Nearest-rank (`ceil(p/100·n)`) percentiles, computed with `Decimal` ceil so `99.9%` of `1000` is `999`, not `1000` from binary-float drift; a tolerance is therefore always an observed sample, never an interpolation.
- Reference-independent tolerance calibration (all venue pairs) removes the circular dependency between choosing a reference map (D-05) and setting disagreement tolerances (D-09).
- The evidence run used `--spread-samples 3` (the CLI default stays 5) to keep live order-book request volume modest; the report labels the real sample count (`median of N, same burst`).

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] `load_completeness(None)` could not bind its NULL parameter on asyncpg**
- **Found during:** Task 3 (running `calibrate --no-write` against the real DB)
- **Issue:** `app/screener/metrics.py`'s `COMPLETENESS_SQL` used `WHERE (:instrument IS NULL OR instrument = :instrument)`. On the real asyncpg path this raised `could not determine data type of parameter $1` whenever `instrument` was `None` (the "all coins" call), blocking the whole calibration read. No prior test exercised `load_completeness` against a live DB, so the bug was latent.
- **Fix:** Cast the bound parameter: `WHERE (CAST(:instrument AS text) IS NULL OR instrument = CAST(:instrument AS text))`. One statement still serves both the filtered and unfiltered call.
- **Files modified:** `app/screener/metrics.py`
- **Verification:** `calibrate --no-write` against the real backfill now reads all 37 (coin, venue, timeframe) series and exits 0; the pure suite is unchanged (167 passed).
- **Committed in:** `9f0835e` (Task 3)

---

**Total deviations:** 1 auto-fixed (Rule 1 bug).
**Impact on plan:** Necessary to run at all against the real DB; no scope creep, no schema/privilege change, no new dependency.

## Issues Encountered

- The 30-day quote-volume sums and order-book spreads move between runs (e.g. TRX spread 3.6907 → 3.6894 bps; Binance volume drifts daily). This is why the report stamps `volume_window_end` = `2026-12-09T00:00:00+00:00` alongside `calibrated_at` and the git SHA, so 02-06 can reproduce a near-tie instead of guessing it.
- The spread distribution is not "tight" (p75 = 2.07 bps ≫ 1.1×median ≈ 1.85 bps), so the cap used the p75 branch, not the `2×median` branch. Both branches are implemented and unit-covered via the launch-only floor/cap test.
- The proposal's embedded `git_sha` is `e66b9cc` (HEAD when the numbers were measured) because the report is generated before it is committed; the commit that carries the evidence is `9f0835e`. This is the correct provenance — the SHA names the repo state the numbers were frozen from, not the commit that happened to file the report.

## User Setup Required

None — Postgres was already running and populated; the calibration only made public, rate-limited exchange requests (~37 quote-volume + ~111 order-book calls at `--spread-samples 3`).

## Next Phase Readiness

- Plan 02-06 can copy the proposed values verbatim into `config/screening_thresholds.toml` (volume floor, spread cap, per-timeframe tolerances, `calibrated_at`, `git_sha`) and record `volume_window_end` in the reference file.
- `format_table` is ready for the screener report; `fetch_spread_snapshot` is ready for `screen` to measure candidate spreads live.
- `config/` is still untouched (`git status --porcelain config/` is empty); freezing thresholds remains a deliberate human commit in 02-06.

---

*Phase: 02-historical-ingest-screener-cross-exchange-validation*
*Completed: 2026-12-10*

## Self-Check: PASSED

- `app/ingest/book.py` — FOUND
- `app/screener/tables.py` — FOUND
- `app/screener/calibrate.py` — FOUND
- `tests/unit/test_book.py` — FOUND
- `tests/unit/test_calibrate.py` — FOUND
- `reports/thresholds-proposal-2026-12-10.md` — FOUND
- Commit `67edcf2` — FOUND
- Commit `e66b9cc` — FOUND
- Commit `9f0835e` — FOUND
