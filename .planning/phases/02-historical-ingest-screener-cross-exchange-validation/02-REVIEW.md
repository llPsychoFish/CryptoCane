---
phase: 02-historical-ingest-screener-cross-exchange-validation
reviewed: 2026-12-14T00:00:00Z
depth: standard
files_reviewed: 32
files_reviewed_list:
  - alembic/versions/0008_seed_candidate_coins.py
  - app/cli.py
  - app/compare/align.py
  - app/compare/report.py
  - app/compare/tolerances.py
  - app/configs/__init__.py
  - app/configs/reference.py
  - app/configs/thresholds.py
  - app/configs/universe.py
  - app/domain/money.py
  - app/domain/time.py
  - app/ingest/adapters.py
  - app/ingest/backfill.py
  - app/ingest/book.py
  - app/ingest/paginate.py
  - app/main.py
  - app/screener/calibrate.py
  - app/screener/metrics.py
  - app/screener/report.py
  - app/screener/rules.py
  - app/screener/select.py
  - app/screener/tables.py
  - app/seed.py
  - app/workers/ingest.py
  - scripts/verify_ingest.py
  - tests/unit/test_adapters.py
  - tests/unit/test_book.py
  - tests/unit/test_calibrate.py
  - tests/unit/test_compare_report.py
  - tests/unit/test_configs.py
  - tests/unit/test_pagination.py
  - tests/unit/test_screener.py
findings:
  critical: 4
  warning: 13
  info: 3
  total: 20
status: issues_found
---

# Phase 02: Code Review Report

**Reviewed:** 2026-12-14T00:00:00Z
**Depth:** standard
**Files Reviewed:** 32
**Status:** issues_found

## Summary

Adversarial standard-depth review of the Phase 2 ingest, screener, compare, config, CLI and seed code. Parameter-bound SQL and the never-overwrite report writers are sound, and no hardcoded secrets, `eval`, or string-built SQL were found. However, several eligibility/metric paths use the wrong grain (wrong series, wrong venue, wrong timeframe) and fail silently instead of failing loudly — exactly the failure mode this project's "backtester must tell the truth" constraint forbids. 4 Critical, 13 Warning and 3 Info findings below.

## Narrative Findings (AI reviewer)

## Critical Issues

### CR-01: Calibration eligibility gate uses a single 1h-preferred series, not worst-case completeness

**File:** `app/cli.py:503-509`, `app/screener/calibrate.py:134-139`
**Issue:** `_calibrate` builds one `Completeness` per (coin, venue) preferring the `1h` series (`if key not in metric_by_key or series.timeframe == "1h"`), and `propose_thresholds` gates on that single series via `_eligible_venues`. Reference selection deliberately uses worst-case completeness across 1h/4h/1d with a missing timeframe scoring 0 (`app/screener/select.py:48-61`). A venue with a complete 1h series but gappy/missing 4h or 1d is therefore "eligible" for calibration and skews the frozen volume floor/spread cap; if 1h is absent, whichever series arrives first in `ORDER BY timeframe` text order (`1d`) wins arbitrarily.
**Fix:** Pass all series per venue into `CoinCalibrationInput` and gate with `reference_completeness()`:

```python
# app/cli.py: build venue_metrics from every series, then in calibrate.py:
def _eligible_venues(coin):
    return [v for v, rows in coin.series_by_venue.items()
            if reference_completeness(rows) >= _ELIGIBLE_PCT]
```

### CR-02: Override venue bypasses the 99% gate, then crashes inside ReferenceEntry validation

**File:** `app/screener/select.py:123-149`, `app/configs/reference.py:45`
**Issue:** `build_reference_entries` accepts an override naming any *measured* venue without checking its completeness, then constructs `ReferenceEntry(completeness_pct=measurement.completeness_pct, ...)` where the field requires `ge=99`. An override to an ineligible venue raises an uncaught pydantic `ValidationError` instead of producing the documented "note, no entry" outcome — crashing a library caller mid-sweep. The CLI never passes overrides, so the defect is latent in the public API.
**Fix:** Check eligibility for the chosen (override or winner) venue before constructing the entry; on failure append a note and `continue`, mirroring the `spread_bps is None` branch at lines 135-140.

### CR-03: `screen` exits 0 when every exchange client failed, and crashes with a traceback on per-coin measurement errors

**File:** `app/cli.py:890-910`, `app/cli.py:1042`
**Issue:** Adapter build failures are only printed (lines 891-895); with all three venues unavailable `measure_coin` returns `{}` for every coin, every row fails by construction, a report is written, and the command returns `EXIT_OK`. Contrast `_select_references` which returns exit 2 when `not adapters` (line 780). Additionally the per-coin loop sits in a bare `try/finally` with no `except`, so an exception from `measure_coin`/`choose_reference` propagates as a traceback instead of the documented exit-2 contract.
**Fix:** Mirror `_select_references`: `if not adapters: return EXIT_OTHER_ERROR`; wrap the loop in `except Exception` that disposes, closes clients, prints, and returns 2.

### CR-04: Backfill silently truncates a pair when a whole page is filtered out

**File:** `app/ingest/backfill.py:231-250`
**Issue:** `now_ms` is captured before the (retrying) fetch, then `if not rows: break` conflates an exhausted/empty page with a page whose bars were all filtered as still-forming or at/after `until`. A bar that closes during a long fetch/retry, or a venue returning only the forming bar for a short remaining window, ends the pair with no cursor advance and no error, and the result reports stored bounds as a normal success (exit 0). End-of-history is never distinguished from filtered-page.
**Fix:** Distinguish cases: break only when the raw `page` is empty; if `page` is non-empty but `rows` is empty, advance the cursor past the last raw row (or re-plan with a fresh `now_ms`) and continue:

```python
if not page:
    break
if not rows:
    cursor_ms = advance(page[-1][0], tf_ms)
    continue
```

## Warnings

### WR-01: Screen fallback feeds another venue's metrics into admission for the committed reference

**File:** `app/cli.py:932-967`
**Issue:** The comment at lines 934-935 states rules see zeros/None when the committed reference is unmeasured, but the code assigns `best` (highest-volume measured venue) completeness/volume/spread into `CoinMetrics` (lines 941-943, 959-967). The report then presents a different venue's numbers under the committed reference's name, and failure lines are computed against the wrong venue. (Admission still fails overall because `stale=None`, but the evidence is wrong.)
**Fix:** Set `completeness_pct=Decimal("0")`, `volume=Decimal("0")`, `spread=None` in the `chosen is None` branch; if best-venue numbers are wanted for display, keep them in separate display-only fields.

### WR-02: `listed>=2of3` counts stored venues and history uses the best venue/timeframe, not listing or the reference

**File:** `app/cli.py:904-905`
**Issue:** `listed_venues = len({row.exchange for row in stored})` measures backfill success, not exchange listing (`measure_coin` uses the separate `is_listed` market check), and `history_days` is the max over every stored series — so a coin passes the history rule on a non-reference venue/timeframe while its reference series is short, the mirror image of the worst-case completeness grain used beside it.
**Fix:** Derive `listed_venues` from `is_listed` market membership; derive `history_days` from the reference venue's series (at minimum the 1d series on that venue).

### WR-03: `measure_coin` silently discards venue volume failures

**File:** `app/screener/select.py:188-191`
**Issue:** On any `fetch_quote_volume` exception the venue is `continue`d with no log, note, or record — contradicting the docstring claim (lines 171-172) that the failure is "attached to that venue". A transient outage silently removes a venue from reference contention and can flip the measured winner without a trace.
**Fix:** Log with `logging.warning(..., exc_info=True)` and/or return per-venue failure notes that `build_reference_entries` surfaces.

### WR-04: Quote-volume raw calls are not wrapped in `call_with_retry`

**File:** `app/ingest/adapters.py:143-167`
**Issue:** `fetch_page` callers and the order-book path retry transient/rate-limit errors, but `fetch_quote_volume` calls `publicGetKlines`/`publicGetV5MarketKline`/`publicGetMarketCandles` bare. One DNS blip or 429 drops the venue from calibration/screening measurement entirely (see WR-03).
**Fix:** Wrap each raw call in `call_with_retry(lambda: ...)` as in `app/ingest/book.py:97`.

### WR-05: Quote-volume sums unconditionally drop one bar assuming a forming bar is present

**File:** `app/ingest/adapters.py:131-140`, `app/screener/metrics.py:163-174`
**Issue:** `rows[:-1]` (Binance) / `rows[1:]` (Bybit/OKX) always discards the newest bar. If an endpoint returns closed bars only (e.g. queried exactly at a daily boundary, or a venue that excludes the forming bar), a valid closed day is dropped, yielding a 29-day sum labelled 30-day — unevenly across venues and times of day, biasing the volume-rule comparison.
**Fix:** Drop by timestamp (`row_open + day_ms > now_ms`) instead of by position, using the same closed-bar predicate as backfill.

### WR-06: Blocking `time.sleep` and synchronous ccxt calls inside async code

**File:** `app/ingest/book.py:94-97`
**Issue:** `fetch_spread_snapshot` is `async` but calls `time.sleep(spacing_seconds)` and synchronous `call_with_retry(... fetch_order_book ...)` (whose backoff also sleeps), blocking the event loop for the whole snapshot; `spacing_seconds` across a day (the documented D-12 use) would freeze the process's loop entirely. `measure_coin` likewise calls sync `fetch_quote_volume` from async code.
**Fix:** `await asyncio.sleep(...)` between readings and run sync ccxt calls via `asyncio.to_thread`, or drop `async` and document the blocking contract at call sites.

### WR-07: Local `date.today()` used where UTC dates are promised

**File:** `app/ingest/book.py:120`, `app/configs/reference.py:56`
**Issue:** Docstrings promise UTC dates, but `captured_at=date.today()` and the `frozen_date > date.today()` future check use the process-local timezone, while the rest of the codebase uses `datetime.now(UTC).date()`. Near midnight the validator can reject a legitimately frozen-today (UTC) entry or accept a tomorrow-dated one, depending on host TZ — a flaky, environment-dependent config gate.
**Fix:** Use `datetime.now(UTC).date()` in both places.

### WR-08: Completeness can exceed 100% and no `bars <= expected` invariant is enforced

**File:** `app/screener/metrics.py:96-107`
**Issue:** `completeness_from_bounds` computes `bars/expected*100` with no clamp or validation. Misaligned bounds for the claimed timeframe (bars stored off-grid, or a span shorter than `bars * interval`) inflate the percentage past 100 and pass the >=99% eligibility/admission gates. The DB's alignment guard makes this unreachable via stored rows today, but the pure function is the gate's last line of defence and accepts arbitrary caller input.
**Fix:** Raise `ValueError` when `safe_bars > expected_bars` (or clamp and flag), so a >100% reading can never silently pass.

### WR-09: `select_reference` crashes on a `None` spread for direct callers

**File:** `app/screener/rules.py:238-245`
**Issue:** `sort_key` does `to_decimal(_field(candidate, "spread_snapshot_bps"))`; with `None` that is `Decimal("None")` → `InvalidOperation`. `choose_reference` masks this with a `999999999` sentinel (select.py:79-83), but the public `select_reference` API — whose candidates come from `VenueMeasurement` objects that explicitly allow `spread_bps=None` — crashes instead of sorting unknown spreads last as documented.
**Fix:** In `sort_key`, map `None` to a worst-case sentinel locally: `Decimal("999999999") if raw is None else to_decimal(raw)`.

### WR-10: Config provenance checks are bypassable

**File:** `app/configs/reference.py:99-113`, `app/configs/thresholds.py:67`
**Issue:** (a) The override-reason check only fires when `volume_rule_exchange` is present; omitting that optional field lets a committed entry name any exchange with no reason and still validate — the audit hole the field exists to close is opt-in. (b) `git_sha` requires only `min_length=7`, which the literal string `"unknown"` (7 chars, the `_git_sha()` fallback in cli.py) satisfies, so a proposal calibrated with no git provenance validates as frozen.
**Fix:** Require `volume_rule_exchange` on every entry (or require `override_reason` whenever it is absent and exchange differs from a recomputed winner); validate `git_sha` against a hex pattern (`^[0-9a-f]{7,40}$`).

### WR-11: CSV coin/timeframe lists are neither deduplicated nor validated

**File:** `app/cli.py:214-216`, `app/cli.py:306-308`, `app/cli.py:1076-1089`
**Issue:** `_split_csv` preserves duplicates. `--coins BTC,BTC` doubles network measurement in screen/backfill and, in compare, doubles summary rows and pairwise samples — silently inflating report totals (pair-rate numerator and denominator) for the affected coin. Backfill also accepts arbitrary coin strings (no membership check) that flow into `f"{coin}/USDT"`.
**Fix:** Deduplicate preserving order (`list(dict.fromkeys(...))`) in `_split_csv` consumers, and validate backfill coins against the seed/universe set.

### WR-12: Compare "calibration benchmark" is recomputed over the same rows it judges

**File:** `app/cli.py:1129-1142`, `app/compare/report.py:240-259`
**Issue:** `_compare` derives `pairwise` from the identical instruments/timeframes/window as the findings, then `calibration_exceedance` compares the observed pair rate against that same sample's exceedance fraction. The ratio is therefore ~1.0 by construction (modulo fully-present vs >=2-venue denominators) and cannot detect tolerance drift — presented in the report as an independent benchmark test. The Decimal→float conversions at report.py:258-259 additionally put exactly-at-tolerance samples at the mercy of binary rounding.
**Fix:** Persist the calibration-time pairwise samples (or their exceedance fractions) with the frozen thresholds and benchmark against those; compare in Decimal (`to_decimal(sample) > tolerance`) not float.

### WR-13: Default backfill sweep still includes retired TON

**File:** `app/seed.py:14-27`, `app/configs/universe.py:21-27`, `app/cli.py:306`
**Issue:** `COINS` still lists TON (delisted/renamed June 2026, removed from `CANDIDATE_COINS`), and `_backfill` defaults to `list(COINS)`, so every default sweep attempts a dead `TON/USDT` on all venues. It is skipped only while market metadata still lists it; once unlisted-everywhere behaviour changes it becomes a per-run FAILED pair and exit 2.
**Fix:** Derive the default backfill coin set from the universe (launch + candidates) rather than the seed constant, keeping TON's stored candles as evidence only.

## Info

### IN-01: Duplicated never-overwrite writers and divergent spread helpers

**File:** `app/screener/calibrate.py:404-424`, `app/screener/report.py:201-217`, `app/screener/metrics.py:177-199`
**Issue:** `write_proposal_report` and `write_report` are copy-paste twins (same 999-suffix loop); `metrics.median_spread_bps` reimplements `book.spread_bps_from_book` with different failure semantics (one bad book nullifies the whole list vs. skipped readings).
**Fix:** Keep one `write_report` in `app/screener/tables.py` (or a reports util); have `median_spread_bps` delegate to `spread_bps_from_book`.

### IN-02: Library ingest code prints to stdout instead of logging

**File:** `app/ingest/backfill.py:271,325,371`
**Issue:** `backfill_pair`/`backfill` use bare `print(..., flush=True)` for progress and failures while also using `logger.warning` for rejections — inconsistent, unfilterable, and hostile to embedding/test capture.
**Fix:** Use `logger.info`/`logger.warning` throughout; let the CLI layer render progress if wanted.

### IN-03: Verification script reads unbounded HTTP responses into memory

**File:** `scripts/verify_ingest.py:57-66`
**Issue:** `http_json`/`http_bytes` do `response.read()` with no size cap before `json.loads`/`ZipFile(BytesIO(...))`; a compromised or erroneous upstream response can exhaust memory. Low risk for a manual local script, but it is the only non-ccxt network surface.
**Fix:** Read with a cap (e.g. `response.read(64 * 1024 * 1024 + 1)` and reject oversize) before parsing.

---

_Reviewed: 2026-12-14T00:00:00Z_
_Reviewer: the agent (gsd-code-reviewer)_
_Depth: standard_
