---
phase: quick
plan: 261215-eew
type: execute
wave: 1
depends_on: []
autonomous: true
files_modified:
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
    - "Committed artifacts are unchanged: no file under `config/` is modified, the frozen config tests still pass, and a fully complete series set selects exactly the same eligible venues as before."
  artifacts:
    - "app/screener/calibrate.py — `venue_metrics: dict[str, list[Completeness]]`, `venue_completeness()`, `series_by_coin_venue()`, worst-case `_eligible_venues`"
    - "app/cli.py — all-series grouping in `_calibrate` plus a printed calibration-eligibility table"
    - "app/screener/select.py — completeness gate on the chosen venue before `ReferenceEntry` construction"
    - "tests/unit/test_calibrate.py — gappy/missing-timeframe exclusion tests (red before the fix)"
    - "tests/unit/test_select.py — ineligible-override and eligible-override tests (red before the fix)"
  key_links:
    - "app/cli.py `_calibrate` -> `series_by_coin_venue` -> `CoinCalibrationInput.venue_metrics` (every timeframe) -> `venue_completeness` -> `reference_completeness` (one shared rule, no duplicate)"
    - "`build_reference_entries` chosen venue -> `_ELIGIBLE_PCT` check -> `ReferenceEntry(completeness_pct ge=99)` is only ever constructed from a passing value"
    - "`ReferenceEntry.completeness_pct` ge=99 <-> `_ELIGIBLE_PCT` in app/screener/calibrate.py and app/screener/select.py (one numeric contract, three places)"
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
  <name>Task 1: CR-01 — gate calibration eligibility on worst-case completeness across all timeframes</name>
  <files>app/screener/calibrate.py, tests/unit/test_calibrate.py</files>
  <behavior>
    Expected behaviors, written as tests first (see the red result below):
    - A launch coin whose highest-volume venue has 1h = 100%, 4h = 85.71%, 1d = 100% contributes the *lower-volume, fully complete* venue's volume to `volume_distribution` (the gappy venue is excluded). Asserted on the emitted `volume_distribution` value and on `venue_completeness()` returning the worst timeframe.
    - A venue with 1h = 100% and 1d = 100% but no 4h series is excluded (worst case 0), even with the highest volume.
    - A venue set where all three timeframes are 100% complete for every venue yields the existing numbers: `volume_floor_usdt == Decimal("200.00")`, `spread_cap_bps == Decimal("6.00")` (eligible set unchanged).
    - `series_by_coin_venue` keeps all three timeframe rows for one (coin, venue) key and drops only zero-bar rows.
  </behavior>
  <action>
    Step 1 — write the failing tests in `tests/unit/test_calibrate.py` before touching production code, then run them and confirm the red result: the new tests fail with `AttributeError: 'list' object has no attribute 'completeness_pct'` (the old `_eligible_venues` reads one `Completeness` per venue, and the old dataclass field annotation is a bare `Completeness`). Record that red output in the task summary.

    Step 2 — change `app/screener/calibrate.py`:
    1. Add module-level `from app.screener.select import reference_completeness` (no import cycle: `select` imports `metrics`, `rules` and `configs.reference`, never `calibrate`). Do not reimplement the rule.
    2. Change `CoinCalibrationInput.venue_metrics` to `dict[str, list[Completeness]]` and rewrite its docstring: the list holds every stored timeframe series for that venue because eligibility is the *worst* case across 1h/4h/1d (a missing timeframe is ineligible, not ignored), matching reference selection; keeping the full list is what lets the report state which completeness it gated on. Keep the dataclass frozen and the other fields unchanged.
    3. Add `def venue_completeness(coin: CoinCalibrationInput) -> dict[str, Decimal]` returning `{venue: reference_completeness(series)}`. Docstring: this is the exact value the gate uses, exposed so the printed report cannot describe a different number than the gate applied.
    4. Add `def series_by_coin_venue(series: Iterable[Completeness]) -> dict[tuple[str, str], list[Completeness]]` grouping by `(instrument.split("/")[0], exchange)` and skipping rows with `bars == 0` (a zero-bar series is indistinguishable from absent, and `reference_completeness` already scores it 0). Docstring must say why: the CLI used to collapse each (coin, venue) to one preferred timeframe, which is precisely how CR-01 happened.
    5. Rewrite `_eligible_venues` to iterate `venue_completeness(coin)` and keep venues with `>= _ELIGIBLE_PCT`; keep the private name and the `_ELIGIBLE_PCT = Decimal("99")` constant.
    6. Extend the `propose_thresholds` failure message so it prints each venue's worst-case percentage (e.g. `bybit=85.71`) instead of only the venue names — a rejected calibration must show the number that rejected it. Keep raising `ValueError` with the same leading text.
    7. Append one entry to the `notes` list: eligibility is the worst-case completeness across 1h/4h/1d with a missing timeframe scoring 0, the same rule the reference map uses. Do not rename or reorder existing notes.
    8. Add `venue_completeness` and `series_by_coin_venue` to `__all__`. Update the module docstring bullet list to name the eligibility rule explicitly.

    Step 3 — update the test fixtures in `tests/unit/test_calibrate.py` so `_coin` supplies a list of three series per venue. Use `completeness_from_bounds` with a fixed window per timeframe: 1h spans 23 hours and needs 24 bars for 100%; 4h spans 1 day and needs 7 bars for 100% (6 bars = 85.71%); 1d spans 6 days and needs 7 bars for 100%. Keep the existing `_percentile`, floor/cap, thin-data and report-writer tests unchanged in intent and still green.

    Constraints: strict typing with `from __future__ import annotations` already present; docstrings explain why, not what; no new dependency; no change to `_ELIGIBLE_PCT`, `_COMPLETENESS_MIN`, `_HISTORY_MIN_DAYS` or any percentile/threshold constant; do not touch `config/`.
  </action>
  <verify>
    <automated>cd "/home/psychofsih/Documents/VS Code/Python/CryptoCane" &amp;&amp; uv run pytest tests/unit/test_calibrate.py -q &amp;&amp; uv run ruff check app/screener/calibrate.py tests/unit/test_calibrate.py</automated>
  </verify>
  <done>
    `tests/unit/test_calibrate.py` passes with the new gappy-4h, missing-4h and all-complete cases; `CoinCalibrationInput.venue_metrics` is `dict[str, list[Completeness]]`; `venue_completeness` and `series_by_coin_venue` are exported and used by `_eligible_venues`; the sub-99 venue's volume never appears in `volume_distribution`; the fully complete fixture still yields `volume_floor_usdt == 200.00` and `spread_cap_bps == 6.00`; the red result was observed and recorded before the change; ruff is clean.
  </done>
</task>

<task type="auto">
  <name>Task 2: CR-01 — feed every stored timeframe into calibration and print the completeness the gate used</name>
  <files>app/cli.py</files>
  <action>
    In `_calibrate` (`app/cli.py`, around the `_calibrate` function body):
    1. Replace the single-series per-venue map in `_calibrate` (the block that keeps one `Completeness` per (coin, venue), preferring that venue's 1h series) with `series_by_key = series_by_coin_venue(completeness)`, imported from `app.screener.calibrate` alongside the existing imports in that function. Delete the now-dead preference logic and its comment; do not drop 4h/1d rows.
    2. In the `coin_inputs` loop, set `venue_metrics[venue] = series_by_key[(coin, venue)]` (the full list) instead of a single series; leave the volume/spread collection, the `if venue_metrics:` guard and every other branch byte-for-byte in behavior.
    3. Keep the printed report truthful. After the existing "coin coverage" table, print a new section titled `calibration eligibility (worst-case completeness across 1h/4h/1d):` rendered with the existing `format_table` helper and columns `coin`, `venue`, `completeness_pct`, `eligible` (`yes`/`no`). Source the rows from `venue_completeness(coin_input)` for every `coin_input` whose `role == "launch"` (the gate only reads launch coins), sorted by coin then venue. This is the same function `_eligible_venues` uses, so the printed number and the gating number cannot diverge.
    4. Leave `_pairwise_samples`, `_newest_daily_open`, the `failures` list, `--no-write`, the report writer and the exit codes untouched. `render_proposal`/`coin_rows` keep their current shape — the new eligibility table is printed, not persisted, so `reports/` output stays comparable to the existing proposal.
    5. Update the function docstring to say eligibility is decided on worst-case completeness across all stored timeframes per venue.

    Constraint: `app/cli.py` must not import anything new beyond `series_by_coin_venue` and `venue_completeness`; no SQL changes, no writes to `config/`, no change to the `upsert_closed`-only candle write path (this task writes no candles at all).
  </action>
  <verify>
    <automated>cd "/home/psychofsih/Documents/VS Code/Python/CryptoCane" &amp;&amp; uv run pytest tests/unit -q &amp;&amp; uv run ruff check app/cli.py &amp;&amp; grep -q "series_by_coin_venue" app/cli.py &amp;&amp; grep -q "venue_completeness" app/cli.py &amp;&amp; ! grep -q "metric_by_key" app/cli.py</automated>
  </verify>
  <done>
    `_calibrate` builds `CoinCalibrationInput.venue_metrics` from every stored timeframe per venue via `series_by_coin_venue`; the stale single-series-per-venue map and its 1h-preference comment are gone; the run prints a calibration-eligibility table with one row per measured launch-coin venue showing the worst-case completeness and a yes/no gate flag computed by `venue_completeness`; `uv run python -c "import app.cli"` succeeds; the unit suite and ruff are green.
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
    1. Add a module constant `_ELIGIBLE_PCT = Decimal("99")` with a comment tying it to `ReferenceEntry.completeness_pct`'s `ge=99` field and the calibration gate, so the three copies of the number are visibly one contract.
    2. In `build_reference_entries`, immediately after `measurement = measurements[chosen]` (i.e. after both the volume-rule winner and the override have been resolved) and *before* the `spread_bps is None` branch, insert a gate: when `measurement.completeness_pct < _ELIGIBLE_PCT`, append a note stating the coin, the chosen venue and its measured completeness against the 99% gate, then `continue`. Never fall through to `ReferenceEntry` with a sub-99 value. The note must make the outcome read as "no reference", matching the existing no-entry notes, so it is distinguishable from a missing order book.
    3. Keep the earlier caller-error checks untouched and in place: empty/whitespace `override_reason` still raises `ValueError`, and an override naming an unmeasured venue still raises `ValueError`. Those are caller mistakes, not data conditions — do not convert them to notes.
    4. Update the `build_reference_entries` docstring (and the module docstring's one-line pipeline list if it needs it) to state that the chosen venue — override or volume-rule winner — must itself clear the 99% gate, and that failing it yields a note and no entry.
    5. Do not change `choose_reference`, `reference_completeness`, `measure_coin`, `VenueMeasurement`, `concentration_report`, or anything under `app/configs/`. The CLI passes no overrides today, so the committed reference map must remain byte-identical and its entries must still validate.
  </action>
  <verify>
    <automated>cd "/home/psychofsih/Documents/VS Code/Python/CryptoCane" &amp;&amp; uv run pytest tests/unit/test_select.py -q &amp;&amp; uv run ruff check app/screener/select.py tests/unit/test_select.py</automated>
  </verify>
  <done>
    An override to a measured-but-ineligible venue returns a note and no entry with no `ValidationError`; an eligible override still returns an entry recording `volume_rule_exchange` and `override_reason`; the empty-reason and unmeasured-venue `ValueError` tests still pass; `ReferenceEntry` construction is unreachable for a sub-99 completeness; the red `ValidationError` was observed and recorded before the fix; ruff is clean.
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
| T-261215-02 | Repudiation | `app/cli.py::_calibrate` report | medium | mitigate | Printed eligibility table shows the exact worst-case percentage and yes/no flag the gate applied, sourced from the same `venue_completeness` call |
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
5. `git diff --stat` — only the five files in `files_modified` plus `.planning/` artifacts.
6. `uv run python -c "import app.cli, app.screener.calibrate, app.screener.select"` — no import cycle introduced by `calibrate` importing `reference_completeness` from `select`.
7. Red-evidence check: the task summaries record the observed failing result for each fix before implementation (AttributeError for CR-01, pydantic `ValidationError` for CR-02). If red was not observed, the test is not proving the fix.
8. Do NOT run `calibrate` or `select-references` against live exchanges and do NOT recalibrate; the committed threshold values are proven unaffected (all stored series are 100% complete, so worst-case and 1h-preferred eligibility select identical venues).
</verification>

<success_criteria>
- CR-01: calibration eligibility is the worst-case completeness across 1h/4h/1d per venue, computed by `reference_completeness` (imported, not duplicated); a venue that is 100% on 1h but gappy or missing on 4h/1d is excluded; the unit test for that is red on the old code.
- CR-01: `_calibrate` passes every stored timeframe per venue and prints the worst-case completeness its gate used.
- CR-02: an override to a measured-but-ineligible venue produces a note and no entry, never a `ValidationError`; an eligible override still records `volume_rule_exchange`; caller errors (empty reason, unmeasured venue) still raise.
- No production thresholds, tolerances or `config/` files change; no new dependency; no candle write path touched; public helpers added rather than removed.
- `uv run pytest tests/unit -q` and `uv run ruff check app tests` pass.
</success_criteria>

<output>
Create `.planning/quick/261215-eew-fix-cr-01-calibration-eligibility-grain-/261215-eew-SUMMARY.md` when done, recording for each fix: the red test and its observed failure, the implementation, and the green verification command output.
</output>
