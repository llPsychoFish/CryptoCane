---
phase: quick
plan: 261215-eew
subsystem: screener
tags: [calibration, reference-selection, completeness, eligibility, CR-01, CR-02]
status: complete
requirements: [CR-01, CR-02]
requires:
  - "app/screener/metrics.Completeness + completeness_from_bounds"
  - "app/screener/select.reference_completeness (worst-case 1h/4h/1d)"
provides:
  - "app/screener/rules.ELIGIBILITY_PCT — the one runtime 99% gate constant"
  - "app/screener/calibrate.venue_completeness / series_by_coin_venue / launch_eligibility_rows"
affects:
  - "app/cli.py `_calibrate` (all-timeframe grouping + printed eligibility table)"
  - "app/screener/select.build_reference_entries (chosen-venue gate)"
key-files:
  created: []
  modified:
    - app/screener/rules.py
    - app/screener/calibrate.py
    - app/cli.py
    - app/screener/select.py
    - tests/unit/test_calibrate.py
    - tests/unit/test_select.py
decisions:
  - "Eligibility is worst-case completeness across 1h/4h/1d via the shared reference_completeness rule; a missing timeframe scores 0"
  - "ELIGIBILITY_PCT is the single runtime 99% gate; the two pydantic ge=99 schema fields mirror it because app.configs cannot import app.screener"
metrics:
  tasks: 3
  commits: 3
  files: 6
actuals:
  tokens: 24500
  tasks: 3
  commits: 3
---

# Quick task 261215-eew: fix CR-01 calibration eligibility grain and CR-02 override gate

## One-liner

Calibration eligibility now uses the same worst-case 1h/4h/1d completeness rule as
reference selection (one shared `ELIGIBILITY_PCT`), the run reports the number it
gated on, and an ineligible override yields a note instead of a pydantic crash.

## What changed

### CR-01 — calibration eligibility grain

Before: `_calibrate` collapsed each `(coin, venue)` to one preferred series (1h if
present, else whatever sorted first) and `_eligible_venues` read that single
`completeness_pct`. A venue with a perfect 1h series and a gappy or missing 4h/1d
was "eligible" and could skew the frozen volume floor and spread cap; with no 1h
series the chosen timeframe was arbitrary.

After:

- `app/screener/rules.py` — `_ELIGIBILITY_PCT` promoted to the public
  `ELIGIBILITY_PCT` (exported, used by `select_reference`, one runtime source).
- `app/screener/calibrate.py` — `CoinCalibrationInput.venue_metrics` is now
  `dict[str, list[Completeness]]`, holding every stored timeframe per venue.
  - `venue_completeness(coin)` → `{venue: reference_completeness(series)}` (imported
    from `select`, not reimplemented).
  - `series_by_coin_venue(series)` groups by `(coin, venue)`, keeping every
    timeframe and dropping zero-bar rows.
  - `launch_eligibility_rows(coins)` → sorted `(coin, venue, worst_case_pct, eligible)`
    tuples for launch coins only.
  - `_eligible_venues` iterates `venue_completeness` and keeps `>= ELIGIBILITY_PCT`.
  - The rejection message prints each venue's worst case (e.g. `bybit=85.71`).
- `app/cli.py` — `_calibrate` builds `series_by_key = series_by_coin_venue(completeness)`
  and reads it with the guarded `series_by_key.get((coin, venue))` + `if series is
  None: continue` (single-venue TON would otherwise raise `KeyError`). A new
  `calibration eligibility (worst-case completeness across 1h/4h/1d):` table is
  printed from `launch_eligibility_rows(coin_inputs)` — printing and gating are the
  same call.

### CR-02 — ineligible override crashed in ReferenceEntry

Before: `build_reference_entries` accepted an override to any *measured* venue
without checking completeness, then constructed
`ReferenceEntry(completeness_pct=Decimal("98"))`, whose field is `ge=99`, raising an
uncaught `pydantic_core.ValidationError`.

After: immediately after resolving `measurement = measurements[chosen]` (before the
`spread_bps is None` branch) the chosen venue is re-checked against
`ELIGIBILITY_PCT`; a sub-99 value appends a "no reference" note and `continue`s.
Caller errors (empty reason, unmeasured venue) still raise `ValueError`.

## Red evidence (recorded before each fix)

| Fix | Red state | Observed |
| --- | --- | --- |
| CR-01 (step 1) | new tests import not-yet-existing names | `ImportError: cannot import name 'ELIGIBILITY_PCT' from 'app.screener.calibrate'` at collection (1 error) |
| CR-01 (step 2, grain) | helpers exist, gate still reads one series | `AttributeError: 'list' object has no attribute 'completeness_pct'` at `_eligible_venues` — 9 failed, 10 passed |
| CR-02 | override to 98-completeness venue | `pydantic_core._pydantic_core.ValidationError: completeness_pct Input should be greater than or equal to 99 [input_value=Decimal('98')]` — 1 failed, 17 passed |

## Green verification

```
uv run pytest tests/unit/test_calibrate.py -q   -> 19 passed
uv run pytest tests/unit/test_select.py   -q    -> 18 passed
uv run pytest tests/unit -q                     -> 251 passed
uv run pytest tests/unit/test_committed_configs.py tests/unit/test_configs.py -q -> 52 passed
uv run ruff check <the six changed files>       -> All checks passed!
git diff --exit-code -- config/                 -> no change (exit 0)
uv run python -c "import app.cli, app.screener.rules, app.screener.calibrate, app.screener.select" -> OK
```

Baseline before this task: 27 passed across the two files (11 calibrate + 16 select).

## Success-criteria mapping

- `ELIGIBILITY_PCT` (app/screener/rules.py) is the only runtime 99% gate; grep shows
  the definition plus imports/uses only, no second numeric gate in calibrate.py or
  select.py.
- The only remaining `ge=99` literals are the two pydantic schema fields named in the
  consumer comment; `_COMPLETENESS_MIN = Decimal("99")` in calibrate.py stays — it is
  the value written into the frozen `Thresholds.completeness_min_pct`, not a gate.
- `config/` byte-identical; the frozen config tests pass; the fully complete fixture
  still yields `volume_floor_usdt == 200.00` and `spread_cap_bps == 6.00`.
- No recalibration, no `calibrate`/`select-references` run against live exchanges, no
  candle write path touched, no new dependency.

## Deviations from Plan

None — plan executed as written, including the amended Task 2 guard
(`series_by_key.get((coin, venue))` with an explicit `None` check).

## Deferred Issues (out of scope, pre-existing)

- `app/compare/report.py:561` trips `ruff check app tests` with `E501 Line too long
  (101 > 100)`. Confirmed present at the pre-task commit `2226f4d` and untouched by
  this task (only the six files above changed). Not fixed — outside the CR-01/CR-02
  scope and out of the scope boundary.

## Self-Check: PASSED

- Files are all present and the diff touches exactly `files_modified` (six files).
- Commits:
  - `386a26f` fix(261215-eew): gate calibration eligibility on worst-case 1h/4h/1d completeness
  - `d718d4a` fix(261215-eew): feed every stored timeframe into calibration and print the gate it used
  - `c81853e` fix(261215-eew): refuse an ineligible override with a note instead of crashing
