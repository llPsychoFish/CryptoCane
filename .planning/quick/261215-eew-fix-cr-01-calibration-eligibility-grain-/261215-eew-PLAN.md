---
phase: quick
plan: 261215-eew
type: execute
wave: 1
depends_on: []
autonomous: true
files_modified:
  - app/screener/rules.py
  - app/screener/calibrate.py
  - app/cli.py
  - app/screener/select.py
  - tests/unit/test_calibrate.py
  - tests/unit/test_select.py
requirements: [CR-01, CR-02]
estimate:
  tokens: 45000
  raw_tokens: 22000
  tasks: 3
  confidence: low

must_haves:
  truths:
    - "A venue is calibration-eligible only when its 1h, 4h and 1d stored series each clear 99% completeness (a missing timeframe scores 0), decided by `reference_completeness` — the same rule reference selection already uses."
    - "`_calibrate` hands every stored timeframe per (coin, venue) to `CoinCalibrationInput` and prints the worst-case completeness its eligibility gate actually used."
    - "An override naming a measured but sub-99% venue produces a note and no entry: `build_reference_entries` never lets a below-gate `completeness_pct` reach `ReferenceEntry` and never raises a pydantic ValidationError for that data condition."
    - "An eligible override still yields an entry with `volume_rule_exchange` and `override_reason` recorded; an empty reason and an unmeasured venue still raise ValueError."
    - "The 99% gate has one runtime source — `ELIGIBILITY_PCT` in `app/screener/rules.py` — consumed by calibration and by reference selection; the two pydantic schema constraints that keep the literal `ge=99` (`Thresholds.completeness_min_pct`, `ReferenceEntry.completeness_pct`) are cited in the consuming code's comment because `app/configs` cannot import `app/screener` without inverting the dependency."
    - "Committed artifacts are unchanged: no file under `config/` is modified, the frozen config tests still pass, and a fully complete series set selects exactly the same eligible venues as before."
  artifacts:
    - "app/screener/rules.py — `_ELIGIBILITY_PCT` promoted to the public `ELIGIBILITY_PCT` (single runtime source of the 99% gate)"
    - "app/screener/calibrate.py — `venue_metrics: dict[str, list[Completeness]]`, `venue_completeness()`, `series_by_coin_venue()`, `launch_eligibility_rows()`, worst-case `_eligible_venues`"
    - "app/cli.py — all-series grouping in `_calibrate` plus a printed calibration-eligibility table built from `launch_eligibility_rows`"
    - "app/screener/select.py — completeness gate on the chosen venue before `ReferenceEntry` construction"
    - "tests/unit/test_calibrate.py — gappy/missing-timeframe exclusion and eligibility-row tests (red before the fix)"
    - "tests/unit/test_select.py — ineligible-override and eligible-override tests (red before the fix)"
  key_links:
    - "app/cli.py `_calibrate` -> `series_by_coin_venue` -> `CoinCalibrationInput.venue_metrics` (every timeframe) -> `venue_completeness` -> `reference_completeness` (one shared rule, no duplicate)"
    - "`launch_eligibility_rows` -> `venue_completeness` -> the printed `calibration eligibility` table (the printed number and the gating number are the same call)"
    - "`build_reference_entries` chosen venue -> `ELIGIBILITY_PCT` check -> `ReferenceEntry(completeness_pct ge=99)` is only ever constructed from a passing value"
    - "`ELIGIBILITY_PCT` (app/screener/rules.py) is the one runtime constant: imported by app/screener/calibrate.py and app/screener/select.py; the literal `ge=99` survives only in the two pydantic schema fields Thresholds.completeness_min_pct and ReferenceEntry.completeness_pct, whose consumer comment cites the constant"
---

<objective>
Close the two Critical correctness findings from `02-REVIEW.md`:

- **CR-01** — threshold calibration gated venue eligibility on a single 1h-preferred `Completeness` per (coin, venue), while reference selection gates on worst-case completeness across 1h/4h/1d. A venue with a perfect 1h series and a gappy or missing 4h/1d was therefore "eligible" for calibration and could skew the frozen volume floor and spread cap; with no 1h series, whichever timeframe sorted first won arbitrarily.
- **CR-02** — `build_reference_entries` accepted an override to any *measured* venue without checking completeness, then constructed `ReferenceEntry(completeness_pct=...)` whose field requires `ge=99`, raising an uncaught pydantic `ValidationError` instead of the documented "note, no entry" outcome.

Purpose: both defects make an eligibility gate silently disagree with itself — exactly the failure mode this project's "the backtester must tell the truth" constraint forbids. Calibration and reference selection must use one worst-case definition, and a documentation-level gate must not be bypassable by an override that then crashes.

Output: calibration eligibility computed from all three timeframes via the shared `reference_completeness` rule; a truthful printed report of what the gate used; an override path that notes-and-skips ineligible venues; unit tests that fail on the old code for both fixes. No recalibration, no change under `config/`, no new dependencies.
</objective>

<context>
@.planning/STATE.md
@.planning/phases/02-historical-ingest-screener-cross-exchange-validation/02-REVIEW.md
@app/screener/calibrate.py
@app/screener/select.py
@app/screener/metrics.py
@app/configs/reference.py
@app/cli.py
@tests/unit/test_calibrate.py
@tests/unit/test_select.py
</context>

<tasks>

<task type="auto" tdd="true">
  <name>Task 1: CR-01 — one shared 99% constant, worst-case calibration eligibility, and a testable eligibility-row builder</name>
  <files>app/screener/rules.py, app/screener/calibrate.py, tests/unit/test_calibrate.py</files>
  <behavior>
    Expected behaviors, written as tests first (see the red results below):
    - A launch coin whose highest-volume venue has 1h = 100%, 4h = 85.71%, 1d = 100% contributes the *lower-volume, fully complete* venue's volume to `volume_distribution` (the gappy venue is excluded). Asserted on the emitted `volume_distribution` value and on `venue_completeness()` returning the worst timeframe.
    - A venue with 1h = 100% and 1d = 100% but no 4h series is excluded (worst case 0), even with the highest volume.
    - Boundary proof of the shared constant: a venue whose worst timeframe is exactly 99.00 is eligible, and one at 98.99 is not (`>=` comparison, so the constant's value and direction are pinned, not assumed). Build these two rows as `Completeness(...)` literals (the way `tests/unit/test_select.py` does) so the percentages are exact rather than derived from bar counts.
    - A venue set where all three timeframes are 100% complete for every venue yields the existing numbers: `volume_floor_usdt == Decimal("200.00")`, `spread_cap_bps == Decimal("6.00")` (eligible set unchanged).
    - `series_by_coin_venue` keeps all three timeframe rows for one (coin, venue) key and drops only zero-bar rows.
    - `launch_eligibility_rows` returns one `(coin, venue, worst_case_pct, eligible)` tuple per measured venue of a launch coin, excludes candidate coins, and sorts by coin then venue.
  </behavior>
  <action>
    Step 1 — write the failing tests in `tests/unit/test_calibrate.py` before touching production code. They import the new names (`series_by_coin_venue`, `venue_completeness`, `launch_eligibility_rows`, `ELIGIBILITY_PCT`) at module top level, so the first run is red at collection with `ImportError: cannot import name 'series_by_coin_venue'`. Record that output, then proceed in the order below so the CR-01 red is the grain failure and not only a missing name.

    Step 2 — promote the gate constant in `app/screener/rules.py`: rename the module-private eligibility constant to the public `ELIGIBILITY_PCT`, update its single use inside `select_reference` (the venue filter), and add it to `__all__` next to the other names. Keep its comment and keep the value a `Decimal`. This makes `app/screener/rules.py` the one runtime source; do not redefine the number anywhere. The tests are still red at this point (the helper names do not exist yet, so collection still raises `ImportError`); that is expected — the constant is only a prerequisite for Step 3.

    Step 3 — reshape `app/screener/calibrate.py` *without* changing the gate yet, and run the tests a second time. After this step the helper/row tests must pass and the `propose_thresholds` tests (including the all-complete floor/cap test and the exclusion tests) must fail with `AttributeError: 'list' object has no attribute 'completeness_pct'` — that is the CR-01 red, proving the old gate reads one series per venue while the dataclass now carries a list. Record that output.
    1. Add module-level imports: `reference_completeness` from `app.screener.select` and `ELIGIBILITY_PCT` from `app.screener.rules` (both acyclic: `select` imports `metrics`, `rules` and `configs.reference`, never `calibrate`; `rules` imports `configs.thresholds` and `app.domain`). Do not reimplement either rule.
    2. Change `CoinCalibrationInput.venue_metrics` to `dict[str, list[Completeness]]` and rewrite its docstring: the list holds every stored timeframe series for that venue because eligibility is the *worst* case across 1h/4h/1d (a missing timeframe is ineligible, not ignored), matching reference selection; keeping the full list is what lets the report state which completeness it gated on. Keep the dataclass frozen and the other fields unchanged.
    3. Add `def venue_completeness(coin: CoinCalibrationInput) -> dict[str, Decimal]` returning `{venue: reference_completeness(series)}`. Docstring: this is the exact value the gate uses, exposed so the printed report cannot describe a different number than the gate applied.
    4. Add `def series_by_coin_venue(series: Iterable[Completeness]) -> dict[tuple[str, str], list[Completeness]]` grouping by `(instrument.split("/")[0], exchange)` and skipping rows with `bars == 0` (a zero-bar series is indistinguishable from absent, and `reference_completeness` already scores it 0). Docstring must say why: the CLI used to collapse each (coin, venue) to one preferred timeframe, which is precisely how CR-01 happened.
    5. Add `def launch_eligibility_rows(coins: Iterable[CoinCalibrationInput]) -> list[tuple[str, str, Decimal, bool]]` returning, for every `coin` with `role == "launch"` only, one tuple per entry of `venue_completeness(coin)`, sorted by `(coin, venue)`, with `eligible = worst >= ELIGIBILITY_PCT`. Docstring: the gate reads launch coins only, and this builder exists so the CLI's printed table cannot be written against a different rule than the gate applies (it is unit-tested here). Keep it formatting-free — the CLI renders the strings.

    Step 4 — finally rewire the gate in `app/screener/calibrate.py`, which turns the exclusion tests green:
    1. Rewrite `_eligible_venues` to iterate `venue_completeness(coin)` and keep venues with `>= ELIGIBILITY_PCT`; delete the local eligibility constant so the shared one is the only source.
    2. Extend the `propose_thresholds` failure message so it prints each venue's worst-case percentage (e.g. `bybit=85.71`) instead of only the venue names, and reports the limit from `ELIGIBILITY_PCT` — a rejected calibration must show the number that rejected it. Keep raising `ValueError` with the same leading text.
    3. Append one entry to the `notes` list: eligibility is the worst-case completeness across 1h/4h/1d with a missing timeframe scoring 0, the same rule the reference map uses. Do not rename or reorder existing notes.
    4. Add `venue_completeness`, `series_by_coin_venue` and `launch_eligibility_rows` to `__all__`. Update the module docstring bullet list to name the eligibility rule explicitly.

    Step 5 — update the test fixtures in `tests/unit/test_calibrate.py` so `_coin` supplies a list of three series per venue. Use `completeness_from_bounds` with a fixed window per timeframe: 1h spans 23 hours and needs 24 bars for 100%; 4h spans 1 day and needs 7 bars for 100% (6 bars = 85.71%); 1d spans 6 days and needs 7 bars for 100%. Keep the existing `_percentile`, floor/cap, thin-data and report-writer tests unchanged in intent and still green.

    Constraints: strict typing with `from __future__ import annotations` already present; docstrings explain why, not what; no new dependency; do not change `_COMPLETENESS_MIN`, `_HISTORY_MIN_DAYS` or any percentile/threshold constant; do not touch `config/`.
  </action>
  <verify>
    <automated>cd "/home/psychofsih/Documents/VS Code/Python/CryptoCane" &amp;&amp; uv run pytest tests/unit/test_calibrate.py -q &amp;&amp; uv run ruff check app/screener/rules.py app/screener/calibrate.py tests/unit/test_calibrate.py &amp;&amp; grep -q "^ELIGIBILITY_PCT" app/screener/rules.py &amp;&amp; grep -q "ELIGIBILITY_PCT" app/screener/calibrate.py &amp;&amp; grep -q "launch_eligibility_rows" app/screener/calibrate.py</automated>
  </verify>
  <done>
    `tests/unit/test_calibrate.py` passes with the new gappy-4h, missing-4h, 99.00/98.99 boundary, all-complete and eligibility-row cases; `ELIGIBILITY_PCT` is the single public runtime constant in `app/screener/rules.py` and `calibrate.py` imports it (no second definition, no local eligibility constant left); `CoinCalibrationInput.venue_metrics` is `dict[str, list[Completeness]]`; `venue_completeness`, `series_by_coin_venue` and `launch_eligibility_rows` are exported and used by `_eligible_venues`; the sub-99 venue's volume never appears in `volume_distribution`; the fully complete fixture still yields `volume_floor_usdt == 200.00` and `spread_cap_bps == 6.00`; both red modes were observed and recorded (ImportError at collection first, then the grain `AttributeError`); ruff is clean.
  </done>
</task>

<task type="auto">
  <name>Task 2: CR-01 — feed every stored timeframe into calibration and print the completeness the gate used</name>
  <files>app/cli.py</files>
  <action>
    In `_calibrate` (`app/cli.py`, around the `_calibrate` function body):
    1. Replace the single-series per-venue map in `_calibrate` (the block that keeps one `Completeness` per (coin, venue), preferring that venue's 1h series) with `series_by_key = series_by_coin_venue(completeness)`, imported from `app.screener.calibrate` alongside the existing imports in that function. Delete the now-dead preference logic and its comment; do not drop 4h/1d rows.
    2. In the `coin_inputs` loop, read the series with a guard and skip a venue that has none: `series = series_by_key.get((coin, venue))`; `if series is None: continue`; `venue_metrics[venue] = series` (the full list). The loop iterates all three venues per coin, but `series_by_coin_venue` only keys venues with stored candles — an unguarded subscript raises `KeyError` for a single-venue coin (TON is binance-only in the current DB). Leave the volume/spread collection, the `if venue_metrics:` guard and every other branch byte-for-byte in behavior.
    3. Keep the printed report truthful. After the existing "coin coverage" table, print a section headed `calibration eligibility (worst-case completeness across 1h/4h/1d):` followed by `format_table` with columns `coin`, `venue`, `completeness_pct`, `eligible`. Build every row from `launch_eligibility_rows(coin_inputs)` imported from `app.screener.calibrate` (formatting only: the percentage as a string, the boolean as `yes`/`no`). Do not recompute eligibility or re-implement the comparison in the CLI — the helper is unit-tested in Task 1 and performs the gate's own arithmetic, so the printed number and the gating number cannot diverge.
    4. Leave `_pairwise_samples`, `_newest_daily_open`, the `failures` list, `--no-write`, the report writer and the exit codes untouched. `render_proposal`/`coin_rows` keep their current shape — the new eligibility table is printed, not persisted, so `reports/` output stays comparable to the existing proposal.
    5. Update the function docstring to say eligibility is decided on worst-case completeness across all stored timeframes per venue.

    Constraint: `app/cli.py` must not import anything new beyond `series_by_coin_venue` and `launch_eligibility_rows`; no SQL changes, no writes to `config/`, no change to the `upsert_closed`-only candle write path (this task writes no candles at all).
  </action>
  <verify>
    <automated>cd "/home/psychofsih/Documents/VS Code/Python/CryptoCane" &amp;&amp; uv run pytest tests/unit -q &amp;&amp; uv run ruff check app/cli.py &amp;&amp; grep -q "series_by_coin_venue" app/cli.py &amp;&amp; grep -q "series_by_key.get((coin, venue))" app/cli.py &amp;&amp; grep -q "launch_eligibility_rows" app/cli.py &amp;&amp; grep -q "calibration eligibility" app/cli.py &amp;&amp; grep -A6 "calibration eligibility" app/cli.py | grep -q "launch_eligibility_rows" &amp;&amp; ! grep -q "metric_by_key" app/cli.py</automated>
  </verify>
  <done>
    `_calibrate` builds `CoinCalibrationInput.venue_metrics` from every stored timeframe per venue via `series_by_coin_venue`; the stale single-series-per-venue map and its 1h-preference comment are gone; the run prints a section headed `calibration eligibility` whose rows come from `launch_eligibility_rows(coin_inputs)` with coin, venue, worst-case completeness and a yes/no gate flag; `uv run python -c "import app.cli"` succeeds; the unit suite and ruff are green.
  </done>
</task>

<task type="auto" tdd="true">
  <name>Task 3: CR-02 — refuse an ineligible override with a note instead of crashing in ReferenceEntry</name>
  <files>app/screener/select.py, tests/unit/test_select.py</files>
  <behavior>
    Tests first, in `tests/unit/test_select.py`:
    - Override to a measured-but-ineligible venue: BTC measured as binance (completeness 100, volume 500, spread 0.5) and bybit (completeness 98, volume 1000, spread 0.1); `build_reference_entries(..., overrides={"BTC": ("bybit", "human prefers bybit")})` returns `entries == {}` and a note naming BTC, bybit and the 99% gate — with no exception. Red before the fix: `pydantic_core.ValidationError` from `ReferenceEntry(completeness_pct=Decimal("98"))`.
    - Eligible override: BTC measured as binance (completeness 100, volume 500, spread 0.5) and bybit (completeness 99.5, volume 100, spread 0.1); the override yields an entry with `exchange == "bybit"`, `volume_rule_exchange == "binance"` and the reason recorded. Green before and after — it pins that the new gate widens nothing.
    - Empty reason and unmeasured override venue still raise `ValueError` (existing tests must stay green; do not weaken them into notes).
  </behavior>
  <action>
    In `app/screener/select.py`:
    1. Import `ELIGIBILITY_PCT` from `app.screener.rules` alongside the existing `concentration_warning, select_reference` import. Do NOT define a second 99-percent constant in this module — one runtime constant, consumed by both gates. Add a short comment where the gate is used recording the chain: this is the same `ELIGIBILITY_PCT` that filters `select_reference`, while the two pydantic schema fields that keep the literal (`Thresholds.completeness_min_pct` and `ReferenceEntry.completeness_pct`, both `ge=99`) cannot import `app.screener` because `app.configs` is the lower layer — so this constant is the runtime source of truth and those fields are its schema mirror.
    2. In `build_reference_entries`, immediately after `measurement = measurements[chosen]` (i.e. after both the volume-rule winner and the override have been resolved) and *before* the `spread_bps is None` branch, insert a gate: when `measurement.completeness_pct < ELIGIBILITY_PCT`, append a note stating the coin, the chosen venue and its measured completeness against the 99% gate, then `continue`. Never fall through to `ReferenceEntry` with a sub-99 value. The note must make the outcome read as "no reference", matching the existing no-entry notes, so it is distinguishable from a missing order book.
    3. Keep the earlier caller-error checks untouched and in place: empty/whitespace `override_reason` still raises `ValueError`, and an override naming an unmeasured venue still raises `ValueError`. Those are caller mistakes, not data conditions — do not convert them to notes.
    4. Update the `build_reference_entries` docstring (and the module docstring's one-line pipeline list if it needs it) to state that the chosen venue — override or volume-rule winner — must itself clear the 99% gate, and that failing it yields a note and no entry.
    5. Do not change `choose_reference`, `reference_completeness`, `measure_coin`, `VenueMeasurement`, `concentration_report`, or anything under `app/configs/`. The CLI passes no overrides today, so the committed reference map must remain byte-identical and its entries must still validate.
  </action>
  <verify>
    <automated>cd "/home/psychofsih/Documents/VS Code/Python/CryptoCane" &amp;&amp; uv run pytest tests/unit/test_select.py -q &amp;&amp; uv run ruff check app/screener/select.py tests/unit/test_select.py &amp;&amp; grep -q "ELIGIBILITY_PCT" app/screener/select.py</automated>
  </verify>
  <done>
    An override to a measured-but-ineligible venue returns a note and no entry with no `ValidationError`; an eligible override still returns an entry recording `volume_rule_exchange` and `override_reason`; the empty-reason and unmeasured-venue `ValueError` tests still pass; `ReferenceEntry` construction is unreachable for a sub-99 completeness; the gate imports the single shared `ELIGIBILITY_PCT` and adds no second constant; the red `ValidationError` was observed and recorded before the fix; ruff is clean.
  </done>
</task>

</tasks>

<threat_model>
## Trust Boundaries

| Boundary | Description |
|----------|-------------|
| stored candles -> calibration gate | stored per-timeframe completeness decides which venues may set the frozen volume floor / spread cap |
| caller -> `build_reference_entries` | a human override tuple crosses into committed-config-shaped output |
| repository -> `config/` | frozen thresholds and reference map must not move as a side effect of a code fix |

## STRIDE Threat Register

| Threat ID | Category | Component | Severity | Disposition | Mitigation Plan |
|-----------|----------|-----------|----------|-------------|-----------------|
| T-261215-01 | Tampering | `app/screener/calibrate.py::_eligible_venues` | high | mitigate | Eligibility computed from worst-case 1h/4h/1d completeness via the shared `reference_completeness` rule; tests prove a gappy or missing timeframe excludes the venue |
| T-261215-02 | Repudiation | `app/cli.py::_calibrate` report | medium | mitigate | Printed eligibility table is built only from `launch_eligibility_rows`, which is unit-tested and calls the same `venue_completeness`/`reference_completeness` path as the gate; greps in Task 2 and the final verification prove the section exists |
| T-261215-03 | Elevation of privilege | `app/screener/select.py::build_reference_entries` override path | high | mitigate | Chosen venue re-checked against the 99% gate before `ReferenceEntry` construction; ineligible override yields a note and no entry |
| T-261215-04 | Tampering | `config/` frozen artifacts | high | mitigate | No task writes `config/`; verification runs `git diff --exit-code -- config/` plus `tests/unit/test_committed_configs.py` |
| T-261215-SC | Tampering | package installs | low | accept | No dependency is added or upgraded; `pyproject.toml` and `uv.lock` must be unchanged in the diff (SLOP/supply-chain risk unchanged) |
</threat_model>

<verification>
Run from the repository root after all three tasks:

1. `uv run pytest tests/unit -q` — full unit suite green (baseline before this task: 27 passed in `test_calibrate.py` + `test_select.py`).
2. `uv run pytest tests/unit/test_committed_configs.py tests/unit/test_configs.py -q` — committed reference map and frozen thresholds still load and validate; fingerprint untouched.
3. `uv run ruff check app tests` — clean.
4. `git diff --exit-code -- config/` — no change to any frozen artifact (empty diff, exit 0).
5. `git diff --stat` — only the six files in `files_modified` plus `.planning/` artifacts.
6. `uv run python -c "import app.cli, app.screener.rules, app.screener.calibrate, app.screener.select"` — no import cycle from `calibrate` importing `reference_completeness` (from `select`) and `ELIGIBILITY_PCT` (from `rules`).
7. Numeric-contract check: `grep -rn 'ELIGIBILITY_PCT' app/screener/` shows the definition in `rules.py` plus imports/uses only, and no second numeric 99 gate exists in `app/screener/calibrate.py` or `app/screener/select.py`.
8. Printout check: `grep -q 'calibration eligibility' app/cli.py` and `grep -q 'launch_eligibility_rows' app/cli.py` (both are also enforced inside Task 2's verify), and `tests/unit/test_calibrate.py` exercises `launch_eligibility_rows` directly — so the table cannot be dropped without a failing test or grep.
9. Red-evidence check: the task summaries record the observed failing result for each fix before implementation — CR-01 in two stages (`ImportError` at collection while the helper names did not exist, then `AttributeError: 'list' object has no attribute 'completeness_pct'` while the old gate still read one series per venue), CR-02 as the pydantic `ValidationError`. If red was not observed, the test is not proving the fix.
10. Do NOT run `calibrate` or `select-references` against live exchanges and do NOT recalibrate; the committed threshold values are proven unaffected (all stored series are 100% complete, so worst-case and 1h-preferred eligibility select identical venues).
</verification>

<success_criteria>
- CR-01: calibration eligibility is the worst-case completeness across 1h/4h/1d per venue, computed by `reference_completeness` (imported, not duplicated); a venue that is 100% on 1h but gappy or missing on 4h/1d is excluded; the unit test for that is red on the old code.
- CR-01: `_calibrate` passes every stored timeframe per venue and prints the worst-case completeness its gate used, sourced from the unit-tested `launch_eligibility_rows`.
- CR-02: an override to a measured-but-ineligible venue produces a note and no entry, never a `ValidationError`; an eligible override still records `volume_rule_exchange`; caller errors (empty reason, unmeasured venue) still raise.
- One runtime 99% *gate* constant (`ELIGIBILITY_PCT` in `app/screener/rules.py`) serves both gates; the only remaining 99% gate literals are the two pydantic `ge=99` schema fields, which cannot import `app.screener`. `_COMPLETENESS_MIN = Decimal("99")` stays in `app/screener/calibrate.py` — it is the value written into the frozen `Thresholds.completeness_min_pct`, not a gate, and is out of scope.
- No production thresholds, tolerances or `config/` files change; no new dependency; no candle write path touched; public helpers added rather than removed.
- `uv run pytest tests/unit -q` and `uv run ruff check app tests` pass.
</success_criteria>

<output>
Create `.planning/quick/261215-eew-fix-cr-01-calibration-eligibility-grain-/261215-eew-SUMMARY.md` when done, recording for each fix: the red test and its observed failure, the implementation, and the green verification command output.
</output>
