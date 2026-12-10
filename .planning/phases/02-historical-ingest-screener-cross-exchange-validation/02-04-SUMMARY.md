---
phase: 02-historical-ingest-screener-cross-exchange-validation
plan: 04
subsystem: screener
tags: [screener, completeness, admission, reference-selection, cross-exchange, tolerances, tiebreak, decimal]
status: complete
dependency-graph:
  requires:
    - phase: 02
      plan: 02
      provides: "ReferenceEntry / ReferenceMap / Thresholds / ToleranceSet validated config models"
    - phase: 01
      provides: "app.domain helpers (to_decimal, require_utc, timeframe_to_timedelta), app.db app_engine, public.candles"
  provides:
    - "app.screener.metrics.Completeness, completeness_from_bounds, empty_completeness, load_completeness, sum_quote_volume, median_spread_bps"
    - "app.screener.rules.RuleResult, CoinMetrics, Admission, evaluate, admission, is_narrow_miss, select_reference, concentration_warning"
    - "app.compare.align.AlignedBar, BarRow, align_rows, classify_availability"
    - "app.compare.tolerances.FieldVerdict, bps_diff, classify_prices, compare_bar"
  affects:
    - "plan 02-05 (calibration calls metrics/rules against real data)"
    - "plan 02-06 (screen report renders evaluate()/admission() and select_reference())"
    - "plan 02-07 (disagreement report calls align_rows/compare_bar with frozen ToleranceSet)"
tech-stack:
  added: []
  patterns:
    - "pure frozen dataclasses for every decision result (RuleResult/FieldVerdict/Completeness/AlignedBar)"
    - "integer timedelta floor division for expected_bars (no float division)"
    - "basis-point relative tolerance via a single bps_diff helper (never absolute currency)"
    - "full pairwise disagreement matrix with a unique-max odd-one-out rule (reference not special-cased)"
key-files:
  created:
    - app/screener/__init__.py
    - app/screener/metrics.py
    - app/screener/rules.py
    - app/compare/__init__.py
    - app/compare/align.py
    - app/compare/tolerances.py
    - tests/unit/test_screener.py
    - tests/unit/test_disagreement.py
  modified: []
key-decisions:
  - "completeness_from_bounds takes keyword-only exchange/instrument so it can populate Completeness (plan's 4-arg signature could not)"
  - "RuleResult exposes a computed narrow_miss property (pass -> None): the must-have requires a narrow-vs-wide flag without bloating the dataclass"
  - "classify_prices uses unique-max pairwise conflict resolution instead of the research E9 minority formula, which returns ambiguous for a genuine single-venue odd-one-out"
  - "select_reference accepts both dict rows and ReferenceEntry objects; final deterministic tiebreak is the documented binance,bybit,okx order then the exchange name"
  - "median_spread_bps quantizes to 4 dp and returns None for any invalid book (never 0)"
requirements-completed: [DATA-04, DATA-05]
coverage:
  - id: D1
    description: "Completeness and history derived from stored rows as two separate facts; empty input returns a zero result without raising"
    requirement: DATA-04
    verification:
      - kind: unit
        ref: "tests/unit/test_screener.py#test_short_history_is_reported_separately_from_completeness"
        status: pass
      - kind: unit
        ref: "tests/unit/test_screener.py#test_empty_input_returns_zero_without_raising"
        status: pass
    human_judgment: false
  - id: D2
    description: "Quote-volume sum (drops forming bar) and median spread snapshot in bps, None for invalid books"
    requirement: DATA-04
    verification:
      - kind: unit
        ref: "tests/unit/test_screener.py#test_sum_quote_volume_drops_the_forming_bar_when_asked"
        status: pass
      - kind: unit
        ref: "tests/unit/test_screener.py#test_median_spread_bps_zero_bid_or_ask_is_none"
        status: pass
    human_judgment: false
  - id: D3
    description: "Five deterministic admission rules with actual/limit/unit and narrow-vs-wide miss; failing launch coins flagged, not dropped"
    requirement: DATA-04
    verification:
      - kind: unit
        ref: "tests/unit/test_screener.py#test_five_rule_names_in_fixed_order"
        status: pass
      - kind: unit
        ref: "tests/unit/test_screener.py#test_failing_launch_coin_is_flagged_not_dropped"
        status: pass
    human_judgment: false
  - id: D4
    description: "Deterministic reference selection: >=99% gate, then volume, then spread, then binance,bybit,okx"
    requirement: DATA-04
    verification:
      - kind: unit
        ref: "tests/unit/test_screener.py#test_select_reference_is_deterministic_and_order_independent"
        status: pass
    human_judgment: false
  - id: D5
    description: "Exact-instant OHLC alignment; missing venue is a gap flag, never a disagreement"
    requirement: DATA-05
    verification:
      - kind: unit
        ref: "tests/unit/test_disagreement.py#test_missing_venue_is_gap_and_yields_no_field_verdicts"
        status: pass
    human_judgment: false
  - id: D6
    description: "Inclusive bps tolerance and third-exchange tiebreak naming the reference when it is the odd one out; all-differ -> ambiguous"
    requirement: DATA-05
    verification:
      - kind: unit
        ref: "tests/unit/test_disagreement.py#test_difference_exactly_at_tolerance_agrees"
        status: pass
      - kind: unit
        ref: "tests/unit/test_disagreement.py#test_reference_odd_one_out_is_named_suspect"
        status: pass
      - kind: unit
        ref: "tests/unit/test_disagreement.py#test_all_three_differ_is_ambiguous_with_no_blame"
        status: pass
    human_judgment: false
actuals:
  tokens: 10621
  tasks: 3
  commits: 3
metrics:
  duration: "~15 min"
  completed: "2026-12-10"
---

# Phase 2 Plan 4: Screener Metrics, Admission Rules & Cross-Exchange Comparison Summary

**Pure, boundary-tested screener metrics, five deterministic admission rules with a stable reference-selection tiebreak, and an exact-instant cross-exchange comparator that names the odd venue out without ever mistaking a gap for a disagreement.**

## Performance

- **Duration:** ~15 min
- **Tasks:** 3
- **Files modified:** 8 (all created)
- **Tests:** 132 pass under `pytest -m "not db"` (53 new in the two suites)

## Accomplishments

- `app/screener/metrics.py` — completeness (100% contiguous, <100% on a gap), history reported separately, parameter-bound DB reader through the app engine, quote-volume sum that drops the forming bar, and a spread-snapshot median that returns `None` (never `0`) on an empty/invalid book.
- `app/screener/rules.py` — the five documented rules in fixed order (`history>=365d`, `completeness>=99pct`, `listed>=2of3`, `volume>=floor`, `spread<=cap`) carrying actual/limit/unit; `None` spread fails as unknown; rejected launch coins become `flagged-for-human`; `select_reference` applies the 99% gate then volume → spread → `binance,bybit,okx`; `concentration_warning` warns above 70% without auto-diversifying.
- `app/compare/align.py` + `app/compare/tolerances.py` — exact-`open_time` pivot with deterministic ordering, gap classification, `bps_diff` as the only difference helper, inclusive `<= tol` comparison, and the full pairwise tiebreak that blames the reference itself when it is the odd one out.

## Task Commits

Each task was committed atomically:

1. **Task 1: completeness, quote-volume and spread metrics** — `e3fc9dc` (feat)
2. **Task 2: admission rules, miss classification, reference selection** — `455bbfa` (feat)
3. **Task 3: alignment, bps tolerances and tiebreak** — `d008d03` (feat)

## Files Created/Modified

- `app/screener/__init__.py` — package exports for metrics + rules.
- `app/screener/metrics.py` — `Completeness`, `completeness_from_bounds`, `empty_completeness`, `load_completeness`, `sum_quote_volume`, `median_spread_bps`.
- `app/screener/rules.py` — `RuleResult`, `CoinMetrics`, `Admission`, `evaluate`, `admission`, `is_narrow_miss`, `select_reference`, `concentration_warning`.
- `app/compare/__init__.py` — package exports.
- `app/compare/align.py` — `BarRow`, `AlignedBar`, `align_rows`, `classify_availability`.
- `app/compare/tolerances.py` — `FieldVerdict`, `bps_diff`, `classify_prices`, `compare_bar`.
- `tests/unit/test_screener.py` — 35 pure tests (metrics + rules + reference selection).
- `tests/unit/test_disagreement.py` — 18 pure tests (alignment + tolerances + tiebreak).

## Decisions Made

- `completeness_from_bounds` gained keyword-only `exchange`/`instrument`; the plan's 4-arg signature could not fill the `Completeness` dataclass.
- `RuleResult.narrow_miss` is a computed property (pass → `None`) rather than a stored field, satisfying the narrow-vs-wide requirement while keeping the documented five-field artifact.
- `classify_prices` implements the tiebreak with a unique-max conflict rule; the research E9 "minority" formula was inverted and returned `ambiguous` for a real single-venue odd-one-out.
- `select_reference` accepts `dict` or `ReferenceEntry` and adds the exchange name as a final deterministic tiebreak after the documented order; `None` is returned (never an invented reference) when no venue clears 99%.
- All tolerances flow through `bps_diff`; no absolute-currency tolerance constant exists.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Corrected the third-exchange tiebreak algorithm**
- **Found during:** Task 3
- **Issue:** RESEARCH §E9's `minority = [v for v, c in counts.items() if c < len(venues) - 1]` returns `ambiguous` for the canonical odd-one-out (the odd venue has count `n-1`; the two agreeing venues have count `1` and are both selected as "minority").
- **Fix:** Computed a per-venue conflict count, required exactly one venue to conflict with all others, and verified the remaining venues pairwise agree; otherwise `ambiguous`. The reference is deliberately not special-cased, so it is named when it is the outlier.
- **Files modified:** `app/compare/tolerances.py`
- **Verification:** `test_reference_odd_one_out_is_named_suspect`, `test_non_reference_odd_one_out_is_named_suspect`, `test_all_three_differ_is_ambiguous_with_no_blame`.
- **Committed in:** `d008d03` (Task 3)

**2. [Rule 2 - Correctness] Extended `completeness_from_bounds` with exchange/instrument**
- **Found during:** Task 1
- **Issue:** The planned signature only accepted `timeframe`, so the returned `Completeness` could not carry the exchange/instrument the DB reader needs.
- **Fix:** Added keyword-only `exchange=""` / `instrument=""`; `load_completeness` supplies them per row.
- **Files modified:** `app/screener/metrics.py`
- **Committed in:** `e3fc9dc` (Task 1)

**3. [Rule 2 - Correctness] Added `RuleResult.narrow_miss`**
- **Found during:** Task 2
- **Issue:** The plan's must-have requires each result to carry a narrow-vs-wide miss flag, but the artifact list only named five dataclass fields.
- **Fix:** Added a computed `narrow_miss` property using `is_narrow_miss` (≤10% of the limit), `None` on pass, `False` when actual is unknown.
- **Files modified:** `app/screener/rules.py`
- **Committed in:** `455bbfa` (Task 2)

---

**Total deviations:** 3 auto-fixed (1 bug, 2 correctness)
**Impact on plan:** All three were necessary for the documented behaviour; no scope creep, no new dependency, no new module.

## Issues Encountered

- Two test-authoring errors (a mistyped local name and an align expectation that ignored the second distinct `open_time`) were fixed before the Task 3 commit; production code was unaffected.
- Docstrings were reworded to keep the plan's `grep -rnE "mean\(|average|interpolate"` verification clean (no semantic change).

## User Setup Required

None — no external service configuration required.

## Next Phase Readiness

- Plan 02-05 (calibration) can call `load_completeness`, `sum_quote_volume`, `median_spread_bps`, `evaluate`/`admission` and `select_reference` against real backfilled rows.
- Plan 02-06/02-07 can render `Admission.failing`, `RuleResult.narrow_miss`, `AlignedBar` gap flags and `FieldVerdict.suspect` directly.
- Remaining Phase 2 work: calibrate and freeze `config/screening_thresholds.toml`, add the DB-backed integration tests, and wire the `backfill`/`screen` CLI.

---

*Phase: 02-historical-ingest-screener-cross-exchange-validation*
*Completed: 2026-12-10*

## Self-Check: PASSED

- `app/screener/metrics.py` — FOUND
- `app/screener/rules.py` — FOUND
- `app/compare/align.py` — FOUND
- `app/compare/tolerances.py` — FOUND
- `tests/unit/test_screener.py` — FOUND
- `tests/unit/test_disagreement.py` — FOUND
- Commit `e3fc9dc` — FOUND
- Commit `455bbfa` — FOUND
- Commit `d008d03` — FOUND
