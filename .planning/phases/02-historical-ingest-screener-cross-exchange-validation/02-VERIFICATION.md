---
phase: 02-historical-ingest-screener-cross-exchange-validation
verified: 2026-12-14T12:28:30Z
status: human_needed
score: 4/5 must-haves verified
behavior_unverified: 1
overrides_applied: 0
behavior_unverified_items:
  - truth: "D-10(b): on a calm stored window the disagreement rate is below 0.1% of compared bars, computed from the data (02-07 Task 3: 'select a real calm window from stored data'), with perturbation as the only flagged fixture when the rest is clean (ROADMAP SC3, second clause)"
    test: "Human decision: accept the combined D-10(b) evidence as-is, or require a strengthened test that selects a real stored calm window from the dev database instead of seeding 300 identical bars in cryptocane_test"
    expected: "Either an explicit human acceptance (recorded as an override) of seeded-test + Mutation C record + real-data tripwire table (+ verifier's 90-day real-window spot-check below), or a new/strengthened acceptance test measuring the false-positive rate on a real stored calm window"
    why_human: "The shipped test_calm_window_false_positive_rate_below_point_one_percent seeds 300 identical OHLC bars on all venues (tests/integration/test_compare_acceptance.py:91-100,176-194) — identical bars disagree by 0 bps under ANY tolerance, so it cannot measure a real-world false-positive rate (the SUMMARY's own Mutation B admission). Whether the combined substitute evidence satisfies D-10(b) is a judgment call the 02-07 SUMMARY itself flags human_judgment:true; the verifier cannot self-accept an override without an accepted_by"
human_verification:
  - test: "Accept or reject the D-10(b) deviation: test_calm_window seeds 300 identical bars in cryptocane_test instead of selecting a real stored calm window as 02-07 Task 3 words it"
    expected: "Explicit human acceptance of (a) seeded clean-window computed 0/300 rate, (b) Mutation C record (verdict inversion turns the calm test red — spot-checked consistent with code and git history, see report), and (c) the committed real-data tripwire table — reinforced by the verifier's own real-data spot-check (BTC 1h 2025-05-01..07-30: 1/2160 = 0.0463% flagged; ETH 2/2160 = 0.0926%) — OR a direction to add a real-calm-window acceptance test (which converts this item to a gap)"
    why_human: "Presence/wiring checks prove the comparator computes rates from stored rows, but identical seeded bars make the shipped calm test tautological for real-data false positives; accepting a substitute evidence bundle is a human judgment (02-07 SUMMARY coverage D3, human_judgment: true)"
---

# Phase 2: Historical Ingest, Screener & Cross-Exchange Validation Verification Report

**Phase Goal:** A clean, idempotent historical dataset for the launch set, a screener that justifies the coin list, and one frozen reference exchange per coin.
**Verified:** 2026-12-14T12:28:30Z
**Status:** human_needed
**Re-verification:** No — initial verification (no prior VERIFICATION.md existed)

## Goal Achievement

### Observable Truths

Roadmap Success Criteria are the contract; PLAN must-haves were merged in as supporting detail (they add, never subtract). Verification was goal-backward against the live dev database (`docker compose` postgres, healthy), committed config, reports on disk, code, git history, and named tests run by this verifier — not SUMMARY claims.

| # | Truth | Status | Evidence |
| --- | ----- | ------ | -------- |
| 1 | One command backfills 8 coins × 3 exchanges × 3 timeframes, prints per-pair row counts and date ranges; running twice produces identical per-pair checksums and zero duplicate rows | ✓ VERIFIED | Dev DB (`public.candles`): **832,136 rows, 111 distinct pairs** (13 coins × 3 × 3 minus TON's 6 unlisted bybit/okx pairs); every pair satisfies `bars == floor((last-first)/tf)+1` (verifier query returned **zero anomalies** — 17,519/4,379/729 bars per full pair, TON binance-only 13,598/3,399/567 ending 2026-06-30 as recorded); duplicate-key query = 0 (also PK-enforced). `app.cli backfill --checksum-only` run twice by verifier: exit 0, 111 pair rows with counts/first/last/digest, outputs **byte-identical**. Named test `test_idempotent_full_rerun` passed in verifier's own run. Second-run-zero-writes on the real sweep is SUMMARY-recorded (02-03) and consistent with the append-only `upsert_closed` + resume-from-tail code; the checksum determinism half was re-proven live. |
| 2 | Screener ranks the 8 launch coins plus the 5 candidates (LINK, LTC, AVAX, SUI, TON) by quote volume, spread proxy and data completeness, marking each admitted/rejected by the documented rules | ✓ VERIFIED | `reports/screener-2026-12-14.md` (on disk, stamped `9f0835e`, fingerprint `reference=8d841259f18f universe=753202740030 thresholds=5f791921b9fc`): all **13 coins ranked by 30-day quote volume** with completeness, spread snapshot, fresh_days and status; TON `rejected` with per-rule actual-vs-limit (listed 1 vs 2, volume, spread n/a, fresh 162d vs 3d). Second report `screener-2026-12-14-2.md` (12-coin universe after TON retirement) shows DOGE/TRX/ADA `watch` (launch failures kept, per 02-06 amendment), all candidates `rejected`. Two-commit TON sequence confirmed in git: `da83819` (report with TON rejected) → `6701349` (retire TON; seed COINS/candles untouched). DB completeness proof above (100% every stored pair) means the review's wrong-grain findings WR-01/WR-02 cannot have changed these outcomes on this dataset (see Review Disposition). |
| 3 | Cross-exchange comparison flags every pair whose UTC-aligned candles disagree beyond the configured threshold, and a deliberately perturbed fixture is the only thing flagged when the rest is clean | ⚠️ PRESENT_BEHAVIOR_UNVERIFIED | Perturbation half **verified by verifier's own run**: `test_perturbation_flags_exactly_injected` passed — exactly `{("high","binance"),("close","binance")}` flagged, clean rest zero findings; `test_gap_is_not_disagreement` passed. Real-data half **verified on artifacts**: `reports/disagreement-2026-12-14.md` (stamped `685dccc`) flags 2,440 bars over 2 years with named suspects, per-field/pair rates, clustering, and the October-2026 Binance check (38 Binance-suspect bars, max 546.46 bps — correctly not claimed within tolerance); non-midnight `1d` bars in DB = 0 (UTC alignment holds). **Unverified sub-clause:** D-10(b) calm-real-window acceptance as specified in 02-07 Task 3 ("select a real calm window from stored data… assert below 0.001") — the shipped test seeds 300 identical bars instead. Code is present and wired (rate computed from stored rows and rendered), but no shipped test exercises the rate on a real calm window. Routed to human verification; see the explicit D-10(b) judgment below. Verifier spot-check on real stored data: BTC 1h 2025-05-01..07-30 flagged 1/2160 = **0.0463%**, ETH 2/2160 = **0.0926%** — both below 0.1% bar-level. |
| 4 | One frozen reference exchange per coin in committed config, shown in the report; no code path averages prices across exchanges; changing a reference requires an explicit logged edit | ✓ VERIFIED | `config/reference_exchanges.toml` (117 lines, committed): 12 entries (all 8 launch + LINK/LTC/AVAX/SUI candidates), each with exchange, frozen_date, quote_volume_30d, completeness 100.00, spread snapshot, `volume_rule_exchange` == exchange (no overrides in force); TON has no entry by design (not in universe, no readable book — documented in file header and screener note, never invented). Shown in screener reports (`reference` column + drift section "No drift"). `grep mean(/average/consensus/median app/compare/` = **no matches** (median appears only for order-book spread snapshots in screener, per D-12). No code writes `config/*.toml` (loaders read-only; writers target `reports/` only, exclusive-create). Freeze is a deliberate human commit (`47078df`); git is the audit log. Startup refusal wired: `app/main.py:28-69` lifespan + `app/workers/ingest.py:49-52` call `validate_startup_config()` → `load_required_configs()`; `tests/unit/test_committed_configs.py` passed in verifier run (33 tests with test_compare_report). |
| 5 | DB query proves every stored candle has close_time <= now() (zero violations) | ✓ VERIFIED | Verifier query on dev DB (close_time derived as `open_time + timeframe interval`, the schema stores open_time only): **0 violations** over 832,136 rows; max close_time 2026-12-10T12:00Z (dataset frozen at backfill; nothing forming stored). Named test `test_no_forming_bar_stored` passed in verifier's own run. |

**Score:** 4/5 truths verified (1 present, behavior-unverified — SC3's D-10(b) sub-clause)

### D-10(b) judgment (explicit, as requested)

**Judgment: `human_needed` — not satisfied as-is on the literal Task-3 wording, and not `gaps_found` either.** Reasoning:

1. **The literal must-have is not met by the shipped test.** 02-07 Task 3 (PLAN line 161) requires selecting "a real calm window from stored data"; CONTEXT D-10(b) says "calm **real** window"; PLAN line 259 repeats "calm real window". `test_calm_window_false_positive_rate_below_point_one_percent` (test_compare_acceptance.py:176-194) seeds 300 bars with identical OHLC (100/105/95/100) on every venue via `_seed_window` defaults. Identical bars differ by 0 bps, so the computed rate is 0.0000% under *any* tolerance — the test cannot measure a false-positive rate on real data. The SUMMARY's Mutation B admission concedes exactly this.
2. **The underlying behavior is nonetheless present, wired, and independently demonstrated.** The comparator computes rates from stored rows and renders them (`test_rendered_rate_and_benchmark_are_computed_not_constant` passed: non-zero measured rate 6.6667% rendered, not a constant). The committed two-year real-data report computes pair rates 0.0992%–0.2938% per field from stored rows. This verifier additionally ran `compare` on real stored windows: BTC 1h 90 days at 0.0463% bar-level flagged, ETH 0.0926% — below the 0.1% D-10(b) bar on real data, over n=2160 bars each.
3. **Why not `gaps_found`:** ROADMAP SC3's literal clauses both hold — over-threshold disagreements are flagged on real data (committed report, October Binance named), and the perturbed fixture is the only thing flagged in the perturbation test's clean seeded rest (verifier-run). The unmet item is acceptance-test *fidelity* to Task 3's wording, i.e. whether the substitute bundle (seeded computed rate + Mutation-C record + tripwire table + verifier spot-check) is accepted as D-10(b) evidence. That is precisely the deviation the SUMMARY flags `human_judgment: true` (coverage D3) — an Escalation Gate decision requiring a human `accepted_by`, which a verifier cannot self-grant. If the human rejects the substitution, this item converts to a gap: add a test selecting a real calm window (e.g. a named BTC 1h window from the dev DB, run outside the truncating test isolation or via a marked real-data check).
4. **Mutation-record spot-check (git, not trust):** commits `64099e4` (Task 1: report.py 752 lines + unit tests 370 — matches SUMMARY), `685dccc` (CLI + acceptance tests; `app/compare/tolerances.py` **not** in the commit, confirming no mutated code was committed), `19d4370` (report only), `20a6158` (SUMMARY/state/roadmap) all exist with the claimed subjects. Current `tolerances.py` logic read directly: agree branch, inclusive `> tolerance` disagreement, unique-max odd-one-out intact — consistent with "restored exactly". The mutation *runs* themselves leave no git artifact (transient by design) and were not re-run here (verifier does not modify source); Mutation C's claimed red outcome follows mechanically from the code (inverting agree→ambiguous flags all 300×4 fields). Recorded as SUMMARY-attested, code-consistent evidence — one more reason the acceptance belongs to a human.

### Required Artifacts

| Artifact | Expected | Status | Details |
| -------- | -------- | ------ | ------- |
| `app/ingest/{adapters,paginate,backfill,book}.py` + `app/cli.py backfill` | ccxt paginated backfill through `upsert_closed` only | ✓ VERIFIED | Substantive (432/232/45/121 lines); no `INSERT INTO candles` anywhere in `app/`; `scripts/verify_roles.sql` untouched since Phase 1 (`git log` 70fae7d only); OKX `fetchOHLCV.timezone=UTC` + ccxt==4.5.94 pinned in pyproject/uv.lock (verified by grep) |
| `alembic/versions/0008_seed_candidate_coins.py` + fixtures | Candidate seed + real captured fixtures | ✓ VERIFIED | Exists (46 lines); fixtures `tests/fixtures/{binance,bybit,okx}/*2026-12-10.json` present per 02-03 SUMMARY file list; DB contains candidate pairs |
| `app/configs/{__init__,reference,universe,thresholds}.py` | Strict TOML loaders, fail-closed, content hash | ✓ VERIFIED | Substantive; `test_committed_configs.py` + `test_configs.py` suites pass (verifier run); missing/malformed config → `ConfigError` (no default fallback path found) |
| `config/{coin_universe,reference_exchanges,screening_thresholds}.toml` | Frozen universe/reference/thresholds | ✓ VERIFIED | Read in full: 8 launch + 4 candidate roles (TON removed with dated note); 12 reference entries, no overrides in force; thresholds verbatim from 02-05 proposal (floor 809,257,563.72, cap 2.07, per-tf tolerances, calibrated_at 2026-12-10, git_sha e66b9cc) |
| `app/screener/{metrics,rules,select,report,calibrate,tables}.py` | Metrics, admission rules, reference selection, reports, calibration | ✓ VERIFIED | Substantive (199–424 lines ea.); wired into `screen`/`select-references`/`calibrate` CLI subcommands (present in `--help`) |
| `app/compare/{align,tolerances,report}.py` + `compare` CLI | Gap-first comparator + stamped report | ✓ VERIFIED | Substantive (97/116/752 lines); no averaging/consensus/median in `app/compare/`; tolerances read from committed `Thresholds`, no numeric threshold literals in report path |
| `app/main.py` lifespan + `app/workers/ingest.py` | Boot refusal on invalid config | ✓ VERIFIED | `validate_startup_config()` called in lifespan (main.py:69) and before worker loop (ingest.py:52); factory-without-validation preserved per committed-config tests |
| `reports/screener-2026-12-14.md` + `-2.md`, `reports/disagreement-2026-12-14.md`, `reports/thresholds-proposal-2026-12-10.md` | Dated stamped evidence reports, never overwritten | ✓ VERIFIED | All present on disk and read; stamps/hash fingerprints verified in-file; two screener reports prove the TON two-commit sequence |

### Key Link Verification

| From | To | Via | Status | Details |
| ---- | -- | --- | ------ | ------- |
| CLI `backfill` | `public.upsert_closed` | ccxt adapter → Decimal/UTC → ingest engine SELECT | ✓ WIRED | Code read (backfill.py loop, per-page txn + row fallback); DB populated exclusively through this path (832,136 rows, roles intact) |
| Stored rows | `checksums()` / `--checksum-only` | md5 over open_time-ordered stored rows | ✓ WIRED | Verifier ran twice: identical digests, 111 pairs |
| Stored rows + live volume/book | `select-references` → `config/reference_exchanges.toml` | eligibility → volume → spread → binance,bybit,okx | ✓ WIRED | Committed entries match screener-report measurements; CLI passes no overrides (cli.py:803) |
| `Thresholds`/`ReferenceMap` configs | `screen` admission + `compare` tolerances | `load_required_configs()` + fingerprint stamp | ✓ WIRED | Reports carry matching hashes (`8d841259f18f`/`5f791921b9fc`); boot refusal tested |
| Stored rows + reference map | `compare` → disagreement report | exact-instant `align_rows` → `classify_prices` tiebreak → `write_report` (exclusive) | ✓ WIRED | Committed report stamped `685dccc` generated from this path; verifier `--no-write` runs reproduced summaries |

### Data-Flow Trace (Level 4)

| Artifact | Data Variable | Source | Produces Real Data | Status |
| -------- | ------------- | ------ | ------------------ | ------ |
| Screener reports | volume/completeness/spread per coin | `public.candles` (DB-verified 100% pairs) + live order-book snapshots labelled median-of-N | Yes — values cross-checked against DB counts and config floor/cap | ✓ FLOWING |
| Disagreement report | compared/agree/flagged/gaps/suspects | `public.candles` via `load_comparison_rows` + committed tolerances | Yes — verifier re-ran compare on dev DB and reproduced BTC/ETH window summaries | ✓ FLOWING |
| Reference map | exchange/volume/completeness/spread per coin | measured select-references output copied into committed TOML | Yes — header records window end + source command; entries match screener drift section ("No drift") | ✓ FLOWING |

### Behavioral Spot-Checks

| Behavior | Command | Result | Status |
| -------- | ------- | ------ | ------ |
| No forming bars stored (SC5) | psql: `count(*) WHERE open_time + tf_interval > now()` | 0 violations / 832,136 rows | ✓ PASS |
| Dataset completeness + zero duplicates (SC1) | psql group-by anomalies + duplicate query | 0 anomalies, 0 duplicates, 111 pairs | ✓ PASS |
| Checksum determinism (SC1/DATA-03) | `app.cli backfill --checksum-only` ×2 + `diff` | exit 0 both, byte-identical | ✓ PASS |
| Perturbation exactness (SC3/D-10a) | pytest `test_perturbation_flags_exactly_injected` | passed (verifier run, 5-test bundle, 5.17s) | ✓ PASS |
| Calm-window rate, <0.1% (SC3/D-10b) | shipped test (seeded identical bars) | passed but tautological — see judgment | ⚠️ PRESENT_BEHAVIOR_UNVERIFIED |
| Calm-window rate on **real** stored data | verifier: `compare --coins BTC,ETH --timeframes 1h --since 2025-05-01 --until 2025-07-30 --no-write` | BTC 0.0463%, ETH 0.0926% bar-level flagged | ✓ PASS (verifier spot-check, not a shipped test) |
| Full-history compare reproduces committed report shape | `disagreement-2026-12-14.md` read + verifier BTC-window runs | stamps/hashes match config; October Binance named | ✓ PASS |
| Committed-config + compare-report unit suites | pytest `test_committed_configs.py test_compare_report.py` | 33 passed | ✓ PASS |
| Idempotent re-run + no-forming-bar integration | pytest `test_idempotent_full_rerun`, `test_no_forming_bar_stored` | passed (same verifier bundle) | ✓ PASS |

### Probe Execution

No `scripts/*/tests/probe-*.sh` exist and no PLAN/SUMMARY declares probes (`find scripts -name probe-*.sh` empty; `scripts/verify_ingest.py` is a manual network fidelity script, not a phase probe). Step 7c: N/A.

### Requirements Coverage

PLAN frontmatter union = {DATA-01, DATA-03, DATA-06, DATA-04, DATA-05} — exactly the phase IDs; cross-checked against REQUIREMENTS.md Phase 2 mapping. **No orphaned requirements.**

| Requirement | Source Plan | Description | Status | Evidence |
| ----------- | ----------- | ----------- | ------ | -------- |
| DATA-01 | 02-01, 02-03 | Backfill 1h/4h/1d for 8 launch coins from Binance/Bybit/OKX | ✓ SATISFIED | 832,136 rows / 111 pairs in DB (13 coins incl. candidates; TON pairs only where listed); single write path verified |
| DATA-03 | 02-01, 02-03 | Idempotent re-run, identical data, no duplicates | ✓ SATISFIED | Duplicate query 0; checksum-only ×2 identical (verifier); `test_idempotent_full_rerun` passed (verifier) |
| DATA-04 | 02-04, 02-05, 02-06 | Screener ranking by volume/spread/completeness | ✓ SATISFIED | Two stamped screener reports on disk; 13 ranked incl. TON rejected, then 12-coin universe; calibration proposal committed |
| DATA-05 | 02-04, 02-07 | Flag material cross-exchange disagreement | ⚠️ PRESENT_BEHAVIOR_UNVERIFIED | Comparator + committed 2-year report flag real divergences (verified); D-10(b) real-calm-window acceptance test substituted with seeded test — human decision required (see judgment) |
| DATA-06 | 02-02, 02-06 | One frozen reference exchange per coin, used downstream | ✓ SATISFIED (Phase-2 scope) | 12 committed entries for universe coins, loader/boot-refusal tests pass, no averaging path; signal-generation consumption is Phase 4 by roadmap |

### Anti-Patterns Found

No debt markers (`TBD|FIXME|XXX`) in phase source; no placeholders/stubs found in artifacts (all substantive, wired, data flowing). The 02-REVIEW.md findings were each re-checked against code and this dataset. **None falsifies a roadmap success criterion on the committed evidence** — every Critical/Warning below is a latent wrong-grain or error-path defect whose trigger conditions are absent from the committed artifacts (proven by the DB queries above), except WR-12/D-10(b) which feed the human item. They are recorded as warnings for follow-up before Phase 3 builds on these paths, not as gaps.

| File | Finding | Severity | Impact on must-haves |
| ---- | ------- | -------- | -------------------- |
| `app/cli.py:503-509`, `app/screener/calibrate.py:134-139` (CR-01) | Calibration eligibility prefers single 1h series, not worst-case across 1h/4h/1d | ⚠️ Warning | Real defect; **no effect on frozen artifacts** — verifier DB proof: every stored pair is 100% contiguous, so 1h-gate ≡ worst-case gate here; launch percentiles are launch-only. Fix before any recalibration on gappy data |
| `app/screener/select.py:123-149` (CR-02) | Override to ineligible venue crashes in `ReferenceEntry` instead of note-and-skip | ⚠️ Warning | Latent API only — CLI calls `build_reference_entries(measured, frozen_date)` with **no overrides** (cli.py:803); committed map has no overrides. Fail-loud, never fabricates |
| `app/cli.py:890-1042` (CR-03) | `screen` returns EXIT_OK if all clients failed; per-coin errors propagate as traceback | ⚠️ Warning | Plan mandates exit-2 only for `ConfigError` (honored at _screen head); committed screen runs measured all venues and wrote correct reports. Mirror `_select_references` hardening recommended |
| `app/ingest/backfill.py:231-250` (CR-04) | Page fully filtered as forming → `break` conflates end-of-history with truncation | ⚠️ Warning | Latent tail-truncation path; realized dataset has **zero** missing bars (expected-count query), and re-run resume heals the newest bar. Fix: break only on raw-empty page |
| `app/cli.py:932-967` (WR-01), `:904-905` (WR-02) | Fallback feeds best-venue metrics under committed-reference name; listed/history use stored/max grain | ⚠️ Warning | Not triggered in committed runs (all references measured; TON separate branch); outcomes coincide on this dataset (stored==listed, history 729 everywhere except TON's single venue). Evidence would be wrong if a reference venue went unmeasured |
| `app/screener/select.py:188-191`, `app/ingest/adapters.py:131-167` (WR-03/04/05) | Volume-fetch failures silently drop venue; no retry; unconditional drop-one-bar | ⚠️ Warning | Committed measurements succeeded for all venues; drop-newest is the planned forming-bar exclusion. Timestamp-based drop + retry recommended |
| `app/ingest/book.py:94-120`, `app/configs/reference.py:56` (WR-06/07) | Blocking `time.sleep` in async snapshot; local `date.today()` vs promised UTC | ⚠️ Warning | CLI-sequential use unaffected; committed frozen_date valid on this host. Latent hang/TZ-flake risk |
| `app/screener/metrics.py:96-107` (WR-08), `app/screener/rules.py:238-245` (WR-09) | Completeness can exceed 100%; `select_reference` crashes on `None` spread | ⚠️ Warning | DB alignment guard makes >100% unreachable from stored rows (reviewer concurs; DB confirms); `choose_reference` masks the None-spread crash on the CLI path |
| `app/configs/reference.py:99-113`, `thresholds.py:67` (WR-10) | Override-reason check bypassable by omitting `volume_rule_exchange`; `git_sha` accepts "unknown" | ⚠️ Warning | Committed entries all carry `volume_rule_exchange` == exchange and a hex sha (`e66b9cc`); no override in force; git-commit logging still enforced (no code writes config). Loader hole only |
| `app/cli.py` CSV parsing (WR-11); `app/seed.py` COINS incl. TON (WR-13) | Duplicate coins not deduped; default sweep still attempts retired TON | ⚠️ Warning | Default/operator runs unaffected; TON-in-seed is deliberate per 02-06 plan (historical registry preserved; not-listed/ended-market handled as measured absence) |
| `app/cli.py:1129-1142`, `app/compare/report.py:240-259` (WR-12) | "Calibration benchmark" recomputed over same rows as the run → ratio 1.00x by construction | ⚠️ Warning | Disclosed in 02-07 SUMMARY key-decisions; proves counting-path agreement, not tolerance validity vs the original calibration sample. Mitigated here because the original calibration population (all stored pairs, full window) materially equals the compare population (TON contributes no pairs), and reports stamp `thresholds_hash`. Persists into the D-10(b) human decision |
| IN-01..03 | Duplicated writers/helpers; prints in ingest lib; unbounded HTTP reads in verify script | ℹ️ Info | No must-have impact |

Prohibitions (all plans): checked by grep/test evidence above — no second write path, no INSERT/COPY, no grant widening (`verify_roles.sql` untouched), no padding/interpolation/`close×volume`, no config writes by code, no overwriting reports, no fabricated references/thresholds in committed artifacts. WR-10 is a loader-level partial hole only; no committed artifact fabricates anything.

### Human Verification Required

#### 1. D-10(b) calm-window evidence acceptance (DATA-05)

**Test:** Decide whether to accept the documented D-10(b) substitute evidence — (a) seeded 300-identical-bar test computing a real 0/300 rate from stored test rows, (b) Mutation C record showing the test goes red under verdict inversion, (c) committed two-year tripwire table (pair rates 0.0992%–0.2938% per field) — as satisfying D-10(b), reinforced by this verifier's real-data spot-check (BTC 90-day bar rate 0.0463%, ETH 0.0926%, both < 0.1% on stored dev-DB rows).
**Expected:** Explicit acceptance recorded (e.g. an `overrides:` entry in a re-verification with `accepted_by`), **or** direction to strengthen `test_calm_window_*` to select a real stored calm window as 02-07 Task 3 specifies — in which case this becomes a gap to close before Phase 3 relies on DATA-05.
**Why human:** The shipped test is tautological for real-data false positives (identical bars disagree 0 bps under any tolerance). Whether the combined bundle is sufficient evidence is a judgment the executor explicitly deferred (SUMMARY D3 `human_judgment: true`); presence checks cannot make that call.

### Gaps Summary

No gaps. Four of five roadmap success criteria are verified against live evidence (dev-DB queries, checksums, committed config/reports, named tests re-run by this verifier, git history). The fifth (SC3) is verified in its perturbation and real-data-flagging clauses; its D-10(b) real-calm-window acceptance-test clause is present-but-behavior-unverified because the shipped test seeds identical bars rather than selecting a real calm window. That single item is escalated for a human accept-or-strengthen decision. The 02-REVIEW.md critical/warning findings are real latent defects (wrong-grain eligibility/history/listing, error-path exit codes, filtered-page break, benchmark self-comparison) but none alters any committed artifact on this dataset — each is dispositioned above with the dataset proof — so none blocks the phase goal; they should be fixed before Phase 3/4 code reuses those paths on less-clean data.

---

_Verified: 2026-12-14T12:28:30Z_
_Verifier: the agent (gsd-verifier)_
