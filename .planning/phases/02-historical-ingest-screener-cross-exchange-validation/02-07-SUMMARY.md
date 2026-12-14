---
phase: 02-historical-ingest-screener-cross-exchange-validation
plan: 07
subsystem: database
tags: [cross-exchange, compare, disagreement-report, calibration, tripwire]

requires:
  - phase: 02-04
    provides: pure comparator (align_rows, classify_prices tiebreak, bps_diff)
  - phase: 02-06
    provides: committed reference map, frozen thresholds, config fingerprint loader
provides:
  - "`compare` CLI reading stored rows plus committed config, printing and (unless `--no-write`) writing one stamped, never-overwritten disagreement report"
  - "Bar-level and pair-level aggregation with gap-first classification, third-exchange suspect naming, clustering views, exact calibration benchmark, and October 2026 Binance check"
  - "Committed two-year real-data disagreement report (`reports/disagreement-2026-12-14.md`, stamped `685dccc`)"
affects: [phase-03-live-ingest, cross-exchange-validation]

actuals:
  tokens: 19789
  tasks: 4
  commits: 5

tech-stack:
  added: []
  patterns: ["bar-level flag rate is a union over fields/pairs; pair-level observed-vs-benchmark is the like-for-like calibration check", "hour clustering read per-timeframe (1h column), never summed across timeframes"]

key-files:
  created:
    - app/compare/report.py
    - tests/unit/test_compare_report.py
    - tests/integration/test_compare_acceptance.py
    - reports/disagreement-2026-12-14.md
  modified:
    - app/cli.py

key-decisions:
  - "02-07: calibration benchmark re-read from the same selection as the run via parameterised `_pairwise_samples`, so observed-vs-benchmark proves the two counting paths agree (1.00x); it does not re-prove the frozen tolerances against their original all-instrument calibration sample"
  - "02-07: `test_calm_window_false_positive_rate_below_point_one_percent` seeds 300 identical bars in `cryptocane_test`; it does NOT select a real stored calm window, so D-10(b) real-window evidence rests on the seeded test plus the rendered computed rate plus the real-data tripwire table, stated here without overstating the test"
  - "02-07: stale report stamped `561b812` (old renderer, single-column hour histogram) was deliberately removed untracked and regenerated after the code commit as stamp `685dccc`; no same-date `-1` suffix file was produced because the stale file was removed before regeneration"

patterns-established:
  - "Pattern: `compare` joins on exact `open_time`, classifies gaps before any price maths, counts pair disagreements with the same `bps_diff > tolerance` rule calibration used"
  - "Pattern: frozen `config/` is never edited to make a tripwire pass; a fired tripwire is diagnosed in the comparator"

requirements-completed: [DATA-05]

coverage:
  - id: D1
    description: "compare CLI aggregates stored rows into a stamped deterministic report with gaps separate and suspects named"
    requirement: "DATA-05"
    verification:
      - kind: unit
        ref: "tests/unit/test_compare_report.py (17 tests)"
        status: pass
      - kind: other
        ref: ".venv/bin/python -m app.cli compare --coins BTC --timeframes 1h --no-write (exit 0, stamp 685dccc)"
        status: pass
    human_judgment: false
  - id: D2
    description: "D-10(a) perturbation flags exactly the injected high/close at binance and nothing else; gap is never a disagreement"
    requirement: "DATA-05"
    verification:
      - kind: integration
        ref: "tests/integration/test_compare_acceptance.py#test_perturbation_flags_exactly_injected"
        status: pass
      - kind: integration
        ref: "tests/integration/test_compare_acceptance.py#test_gap_is_not_disagreement"
        status: pass
    human_judgment: false
  - id: D3
    description: "D-10(b) calm-window false-positive rate below 0.1% with the rate computed and rendered, not fabricated"
    requirement: "DATA-05"
    verification:
      - kind: integration
        ref: "tests/integration/test_compare_acceptance.py#test_calm_window_false_positive_rate_below_point_one_percent"
        status: pass
    human_judgment: true
    rationale: "The test seeds 300 identical bars in cryptocane_test instead of selecting a real stored calm window as Task 3 words it; a human must accept the documented deviation (seeded clean window + rendered computed rate + real-data tripwire table) as the D-10(b) evidence"
  - id: D4
    description: "Two-year real-data tripwires: clustering/hour/per-venue views, October 2026 Binance check, per-timeframe bar rates and per-field observed-vs-benchmark table"
    requirement: "DATA-05"
    verification:
      - kind: other
        ref: ".venv/bin/python -m app.cli compare --since 2024-12-11T00:00:00+00:00 --until 2026-12-09T00:00:00+00:00 --top 10 (exit 0, wrote reports/disagreement-2026-12-14.md stamped 685dccc)"
        status: pass
    human_judgment: false
  - id: D5
    description: "Tests can fail: tiebreak, tolerance-widening, and verdict-inversion mutations turned target tests red and were restored exactly"
    verification:
      - kind: other
        ref: "mutation runs recorded in ## Mutation Testing below (red, restore, green)"
        status: pass
    human_judgment: false

duration: 45min
completed: 2026-12-14
status: complete
---

# Phase 2 Plan 07: Cross-Exchange Disagreement Report Summary

**`compare` CLI over stored rows with gap-first pairwise classification, third-exchange suspect naming, exact calibration benchmark, and a committed two-year tripwire report (stamped `685dccc`) — with mutation proof the acceptance tests can fail**

## Performance

- **Duration:** ~45 min (close-out session; prior session committed Task 1)
- **Completed:** 2026-12-14
- **Tasks:** 4
- **Files modified:** 5

## Accomplishments

- `app/compare/report.py` aggregates stored bars per coin/timeframe: gaps counted before price maths, one `FieldFinding` per non-agree field with the tiebreak suspect, bar-level and pair-level counters side by side, deterministic stamped Markdown (`tests/unit/test_compare_report.py`, 17 passed).
- `app/cli.py` gains `compare` (`--coins --timeframes --since --until --no-write --reports-dir --max-details --top 10`): committed reference/tolerances only, skipped-with-reason for coins without a reference, shared never-overwrite `write_report`; `_pairwise_samples` parameterised so the benchmark covers the run selection while `calibrate` defaults stay unchanged (full suite 266 passed).
- D-10 acceptance in `tests/integration/test_compare_acceptance.py`: clean seeded window zero findings; perturbation flags exactly `{("high","binance"),("close","binance")}`; gap counted with zero disagreements and listed only under Gaps; rendered rate/benchmark equal fractions computed from stored rows (`pytest -q tests/integration/test_compare_acceptance.py`, 5 passed).
- Committed real-data evidence `reports/disagreement-2026-12-14.md` from the full stored range, regenerated after the code commit so its stamp is the code commit `685dccc`.

## Task Commits

Each task was committed atomically (Task 1 in the prior session; Tasks 2–4 closed out here):

1. **Task 1: aggregation, stored-row reader, renderer** - `64099e4` (feat)
2. **Plan amendment: exact calibration benchmark pinned** - `4a4fb78` (docs)
3. **Tasks 2+3+4 code: `compare` CLI, parameterised `_pairwise_samples`, October check, acceptance tests** - `685dccc` (feat)
4. **Task 4 evidence: generated two-year disagreement report** - `19d4370` (docs)
5. **Plan metadata: this SUMMARY + STATE/ROADMAP tracking** - this commit (docs)

## Files Created/Modified

- `app/compare/report.py` - `FieldFinding`, `CoinTimeframeSummary`, `CalibrationRate`, `OctoberCheck`, `load_comparison_rows`, `summarize_comparisons`, `calibration_exceedance`, `october_binance_check`, `render_disagreement_report` (clustering, rate/benchmark tables, gap section).
- `app/cli.py` - `compare` subcommand and `_compare`; `_pairwise_samples` gained optional `instruments/timeframes/since/until`.
- `tests/unit/test_compare_report.py` - pure aggregation/renderer/clustering/benchmark/October unit tests.
- `tests/integration/test_compare_acceptance.py` - 5 DB tests (`cryptocane_test`, writes only via `public.upsert_closed` as ingest).
- `reports/disagreement-2026-12-14.md` - generated two-year report, git_sha `685dccc`, thresholds `5f791921b9fc`, reference `8d841259f18f`.

## Decisions Made

- Benchmark scope follows the amended plan: re-read from the **same selection** as the run. Consequence stated plainly: every per-field ratio is exactly `1.00x`, which proves `summarize_comparisons` pair counting and `_pairwise_samples` + `calibration_exceedance` agree on identical rows; it does not independently re-validate the frozen tolerances against the original all-instrument calibration sample (the committed tolerances were frozen in 02-06 and are untouched here).
- Stale untracked report handling: the pre-existing `reports/disagreement-2026-12-14.md` stamped `561b812` used an older renderer (single-column hour histogram, no pair-rate column). It was **deleted untracked** before regeneration, so the regenerated file keeps the plain dated name (no `-1`/`-2` suffix) and carries stamp `685dccc`. The stale file was never committed.
- One-word docstring fix in `app/compare/report.py` ("never averages" → "never blends") so the plan's no-averaging grep is clean on `.py` files; no behaviour change.

## Resume Audit (before any new commit)

| Item | State at close-out start | Evidence |
|------|--------------------------|----------|
| Task 1 `app/compare/report.py` + unit tests | **Finished**, committed `64099e4` (`git show 64099e4 --stat`: 752 + 370 lines) | unit tests pass (below) |
| Task 2 `compare` CLI in `app/cli.py` | **Finished but uncommitted** (`git diff -- app/cli.py` reviewed: subcommand, `--top`, parameterised `_pairwise_samples`, October wiring; no tolerance literals, config untouched) | CLI smoke exit 0; full suite 266 passed |
| Tasks 3+4 acceptance tests | **Finished but untracked** (5 tests read in full) | `pytest -q tests/integration/test_compare_acceptance.py` → 5 passed |
| Task 4 generated report | **Questionable/stale**: untracked, stamped `561b812`, older renderer format | deleted untracked, regenerated stamped `685dccc`, committed `19d4370` |
| `test_calm_window_...` wording vs Task 3 | **Questionable**: seeds 300 identical bars in `cryptocane_test`; does not select a real stored calm window | documented as deviation below; never claimed as a real window |
| `.planning/STATE.md` modification | Legitimate phase-start timestamps from orchestrator `state.begin-phase` | carried into final tracking commit only |
| `config/` | **Clean** (`git status --porcelain config/` empty at audit, after runs, and at end) | pasted in Verification |

## Mutation Testing (tests able to fail)

All mutations were applied to `app/compare/tolerances.py` (the actual suspect/tolerance path used by `compare_bar` → `classify_prices`), run, then restored with `git checkout -- app/compare/tolerances.py`; after every restore `git diff -- app/compare/tolerances.py` was empty and `diff` against a pre-mutation backup was identical. No mutated code was committed (code commit `685dccc` contains none of these changes; `git status` was checked before staging).

### Mutation A — tiebreak suspect-naming disabled

- **Change:** `return ("suspect", suspect)` → `return ("ambiguous", None)` in `classify_prices`.
- **Command:** `.venv/bin/python -m pytest tests/unit/test_compare_report.py::test_reference_odd_one_out_names_reference_as_suspect tests/unit/test_compare_report.py::test_single_shifted_close_flags_exactly_that_venue_and_field -v` and `.venv/bin/python -m pytest tests/integration/test_compare_acceptance.py::test_perturbation_flags_exactly_injected -v`
- **Red result:** unit `AssertionError: assert None == 'binance'` (reference odd-one-out) and `assert None == 'okx'` (shifted close); integration perturbation set became `{('high', None, ...), ('close', None, ...)}` instead of naming `binance` — both FAILED.
- **Restore/Green:** `git checkout -- app/compare/tolerances.py` (diff empty, backup-identical); re-run of both tests → 2 passed.

### Mutation B — tolerance widened ×100

- **Change:** `tolerance = to_decimal(tol_bps)` → `tolerance = to_decimal(tol_bps) * 100` in `classify_prices` (temporary code mutation; `config/*.toml` was never edited).
- **Command:** `.venv/bin/python -m pytest tests/integration/test_compare_acceptance.py::test_perturbation_flags_exactly_injected -v`
- **Red result:** `AssertionError: []` / `assert 0 == 2` — the ~99 bps injected high/close faults fell inside the widened tolerance and produced zero findings — FAILED as required.
- **Honest mechanics:** the same mutation left `test_calm_window_false_positive_rate_below_point_one_percent` **passing** (identical bars disagree at 0 bps under any tolerance). A widening mutation cannot turn that test red; its failure mode is a broken verdict/renderer, covered by Mutation C.
- **Restore/Green:** checkout (diff empty, backup-identical); perturbation + calm tests → 2 passed.

### Mutation C — verdict inversion (calm-test failure mode)

- **Change:** agree branch `return ("agree", None)` → `return ("ambiguous", None)` in `classify_prices`.
- **Command:** `.venv/bin/python -m pytest tests/integration/test_compare_acceptance.py::test_calm_window_false_positive_rate_below_point_one_percent -v`
- **Red result:** `AssertionError: assert [FieldFinding...] == []` — "Left contains 1200 more items" (300 bars × 4 fields flagged) — FAILED as required, proving the calm test's rate/findings assertions can fail.
- **Restore/Green:** checkout (diff empty for `tolerances.py` and `report.py`, backup-identical); full compare tests → 22 passed (17 unit + 5 integration).

## Verification (every command actually run)

| Command | Result |
|---------|--------|
| `docker compose up -d --wait postgres` | healthy (`cryptocane-postgres-1` Up, healthy) |
| `.venv/bin/python -m pytest -m "not db" tests/unit/test_compare_report.py -x -q` | 17 passed |
| `.venv/bin/python -m pytest -q tests/integration/test_compare_acceptance.py` | 5 passed |
| `.venv/bin/python -m app.cli compare --coins BTC --timeframes 1h --no-write` | exit 0; stamp `685dccc` post-commit; BTC 1h 17519 compared / 28 flagged (full history, no window); no file written |
| `.venv/bin/python -m app.cli compare --since 2024-12-11T00:00:00+00:00 --until 2026-12-09T00:00:00+00:00 --top 10` | exit 0 in ~45 s; wrote `reports/disagreement-2026-12-14.md` stamped `685dccc` (committed `19d4370`) |
| never-overwrite proof: two `compare --coins BTC --timeframes 1h --reports-dir /tmp/opencode/reports-test` runs | run 1 wrote `disagreement-2026-12-14.md`, run 2 wrote `disagreement-2026-12-14-2.md`; nothing overwritten (temp dir only) |
| `.venv/bin/python -m pytest -q` (full suite) | **266 passed** |
| `grep -rnE "mean\(|average|consensus\|median" --include="*.py" app/compare/` | no matches |
| `grep -rnE "tolerance\|bps" app/compare/report.py` | every tolerance comes from `Thresholds`/`getattr(tolerances, field)`; no numeric threshold literal (numbers present are formatting/caps: `100` in `_pct`, `max_details=100`, `top=10`, secondary-band caption text) |
| `git status --porcelain config/` | *(empty — clean at audit, after every run, and at end; frozen config untouched)* |

Note on interpreters: `python` is not on PATH in this environment; all commands above were run with `.venv/bin/python` (the repo venv), which is the same interpreter `python -m app.cli` resolves to under `uv run`/venv activation.

## Real-Data Tripwires (stored two years, `--top 10`, stamp `685dccc`)

Full detail is in `reports/disagreement-2026-12-14.md`; interpretation here:

- **Bar-level flag rate (flagged / compared):** 1h `1796 / 209664 = 0.8566%`, 4h `547 / 52416 = 1.0436%`, 1d `97 / 8736 = 1.1103%`. These sit **above** the secondary ~0.1%–0.5% band and are **not** claimed as a band pass. A bar flags when *any* of 4 fields has *any* over-tolerance venue pair, so the bar rate is a union and is expected to exceed the per-pair rate; the report captions state this.
- **Pair-level observed vs exact benchmark:** every timeframe/field ratio is `1.00x` (e.g. 1h open 0.0995% vs 0.0995%, high 0.2118%, low 0.1994%, close 0.0992%; 1d high 0.2785%, low 0.2938%). Per the decision above, `1.00x` proves the comparator's pair counting and the calibration counting agree on the same rows; no tolerance was changed and `config/` is byte-clean.
- **Clustering — top bars/days:** all top-10 bars are 4-finding 1h bars at genuinely wild moments (SOL 2025-01-19/20 `okx`; LTC 2025-02-21 and AVAX 2025-02-22 `bybit`; TRX 2025-09-07 `binance`; 2025-10-10T22:00Z several coins). Top days: 2026-10-31 (167 findings), 2025-10-10 (143), 2026-10-30 (138). Flags cluster on wild/incident-adjacent days, as expected — not on an alignment boundary.
- **Hour-of-day verdict (explicit):** read the **1h column**: 00:00 = 74 flagged bars, within the other hours' range (51–101; max 22:00 = 101). **No 00:00 UTC clustering in 1h — no alignment-bug signature.** The 1d column is 97 at 00:00 by construction (daily bars open at midnight UTC) and 4h nonzero only at 00/04/08/12/16/20 by construction; the stale report's single summed column (259 at 00:00) mixed timeframes and is superseded by the per-timeframe split.
- **Per-venue/per-timeframe daily verdict:** 1d findings total `no-blame 53, binance 32, bybit 16, okx 11` against 8736 compared 1d bars (97 flagged). **No venue is flagged on every (or nearly every) daily bar** — no single-venue-daily alignment signature.
- **October 2026 Binance check:** window 2026-10-01..2026-11-01 (exclusive), 11532 compared bars with Binance + another venue, **38 bars name Binance as suspect**, 575 Binance pairs over tolerance, maximum measured divergence **546.4632 bps on `low` at 2026-10-29T23:00:00+00:00**. The stored data **does** show Binance divergence in this window and Binance is named the odd venue out; no within-tolerance claim is made.
- **Gaps:** zero gaps in the window — every compared bar had all venues present (gap section states this; unit/integration tests prove a missing venue is a gap, never a disagreement).

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Docstring tripped the no-averaging prohibition grep**
- **Found during:** close-out verification (prohibitions greps)
- **Issue:** `app/compare/report.py` line 5 said "It never averages…", matching the plan's `grep -rnE "mean\(|average|consensus|median" app/compare/` literally (plus a stale `__pycache__` binary match).
- **Fix:** reworded to "It never blends…"; removed `__pycache__`. Grep on `.py` files is now clean. No behaviour change.
- **Files modified:** `app/compare/report.py`
- **Verification:** grep no matches; unit tests 17 passed.
- **Committed in:** `685dccc`

**2. [Deviation - D-10(b) evidence wording] Calm test seeds identical bars, not a real stored window**
- **Found during:** resume audit (Task 3 wording: "select a real calm window from stored data")
- **Issue:** `test_calm_window_false_positive_rate_below_point_one_percent` seeds 300 identical hourly bars (all venues, same OHLC) in `cryptocane_test` via `upsert_closed`, then asserts computed `disagreements/compared < 0.001`, zero findings, and that the rendered report contains the computed rate. It does **not** select a real stored calm window, and this summary does not claim it does.
- **Fix:** none to the test's mechanics in this close-out (mutation C proves the assertions can fail); the deviation is documented here and in coverage D3 as requiring human acceptance. **Exactly what D-10(b) evidence exists:** (a) the seeded clean-window test computing a real 0/300 rate from stored test rows and rendering that number; (b) Mutation C showing the test goes red under a broken verdict; (c) the real-data tripwire table in the committed report (pair rates 0.0992%–0.2938% per field, bar rates above the secondary band for the union reason stated). No test in this plan measures a false-positive rate on a real calm stored window.
- **Files modified:** none (documentation only)
- **Committed in:** this summary

**3. [Deviation - stale evidence] Pre-existing report regenerated, not committed as-is**
- **Found during:** resume audit
- **Issue:** untracked `reports/disagreement-2026-12-14.md` was stamped `561b812` with an older renderer; committing it would have presented stale-stamp evidence as final.
- **Fix:** deleted the untracked stale file deliberately, committed code first (`685dccc`), then regenerated over the full stored range so the stamp points at the code commit; committed as `19d4370`. Because the stale file was removed first, regeneration produced the plain dated name with no suffix file.
- **Files modified:** `reports/disagreement-2026-12-14.md`
- **Verification:** report head shows `git_sha: 685dccc`; numbers read and interpreted above.
- **Committed in:** `19d4370`

---

**Total deviations:** 1 auto-fixed (Rule 1 docstring) + 2 documented deviations (calm-window evidence, stale report regeneration). No tolerance, threshold, or `config/` change of any kind.

## Issues Encountered

- `python` is not on PATH; used `.venv/bin/python` for every run (recorded in Verification). No other issues; no tripwire fired that required a comparator fix — the hour histogram's apparent 00:00 bunching in the stale report dissolved under the per-timeframe split already implemented in `64099e4`.

## Known Stubs

None. No placeholder values, TODO/FIXME, or unwired components were introduced; `n/a` appears in rendered tables only for genuinely empty benchmark cells (no samples), which is measured-empty rendering, not a stub.

## Threat Flags

None beyond the plan's threat model (T-02-25..T-02-30): `compare` reads stored rows with parameter-bound SQL, writes only under `reports/` via the exclusive-create shared writer, and stamps the thresholds hash. No new endpoint, auth path, or schema change.

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness

- DATA-05 evidence is committed and reproducible (`python -m app.cli compare` over stored rows + committed config); Phase 3 live ingest can reuse `load_comparison_rows`/`summarize_comparisons` shapes for stored-disagreement persistence if that deferred item is scheduled.
- Residual human item: accept or strengthen the D-10(b) calm-window deviation (coverage D3). A future strengthening would select a real stored calm window (e.g. a named BTC 1h week) from the dev database in test setup instead of seeding identical bars; out of scope for this close-out because `_db_isolation` truncates `cryptocane_test` and tests must not read the dev database.
- No blockers. `config/` untouched; frozen tolerances remain the 02-06 calibration.

---
*Phase: 02-historical-ingest-screener-cross-exchange-validation*
*Completed: 2026-12-14*

## Self-Check: PASSED

Verified after writing, before the metadata commit: all created/modified files present (`app/compare/report.py`, `app/cli.py`, `tests/unit/test_compare_report.py`, `tests/integration/test_compare_acceptance.py`, `reports/disagreement-2026-12-14.md`, this SUMMARY) and all cited commits present in `git log` (`64099e4`, `4a4fb78`, `685dccc`, `19d4370`). `git status --porcelain config/` empty.
