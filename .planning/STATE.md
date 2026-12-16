---
gsd_state_version: 1.0
milestone: v1.0
milestone_name: milestone
current_phase: 3
current_phase_name: Live Streaming, Gap Repair & Health Alerts
status: executing
stopped_at: Phase 3 context gathered
last_updated: "2026-12-16T15:05:29.970Z"
last_activity: 2026-12-15
last_activity_desc: closed CR-01/CR-02 (quick 261215-eew); Phase 3 ready to discuss
progress:
  total_phases: 3
  completed_phases: 2
  total_plans: 19
  completed_plans: 10
---

# Project State

## Project Reference

See: .planning/PROJECT.md (updated 2026-12-14)

**Core value:** The backtester must tell the truth — signals must survive realistic fees, slippage, walk-forward testing and a buy-and-hold comparison.
**Current focus:** Phase 3 — Live Streaming, Gap Repair & Health Alerts

## Current Position

Phase: 3 — Live Streaming, Gap Repair & Health Alerts
Plan: Not started
Status: Ready to execute
Last activity: 2026-12-15 — closed CR-01/CR-02 (quick 261215-eew); Phase 3 ready to discuss

Progress: [████████████████████] 10/10 plans (100%)

## Performance Metrics

**Velocity:**

- Total plans completed: 10
- Average duration: —
- Total execution time: 0 hours

**By Phase:**

| Phase | Plans | Total | Avg/Plan |
|-------|-------|-------|----------|
| 01 | 3 | - | - |
| 2 | 7 | - | - |

**Recent Trend:**

- Last 5 plans: —
- Trend: — (no data yet)

*Updated after each plan completion*
**Per-Plan Metrics:**

| Plan | Duration | Tasks | Files |
|------|----------|-------|-------|
| Phase 01 P01 | 20 | 2 tasks | 21 files |
| Phase 01 P02 | 30 | 3 tasks | 12 files |
| Phase 01 P03 | 18 | 3 tasks | 13 files |
| Phase 02 P01 | 9 | 3 tasks | 9 files |
| Phase 02 P02 | 5 | 3 tasks | 5 files |
| Phase 02 P04 | 15 | 3 tasks | 8 files |
| Phase 02 P07 | 45 | 4 tasks | 5 files |

## Accumulated Context

### Decisions

Decisions are logged in PROJECT.md Key Decisions table. Roadmap-shaping decisions made at creation:

- Horizontal layers only (data → indicators → signals → backtester → dashboard → deploy → paper), no vertical feature slices; every phase ends with a runnable, inspectable artifact.
- Phase 5 (backtester) is a hard gate: 5 hand-checked trades, coin-flip-loses-after-fees, and passing tests must hold before Phase 8 paper trading starts.
- Closed-candle invariant and one frozen reference exchange per coin are Phase 1/2 acceptance criteria because they cannot be retrofitted without invalidating every backtest.
- Phase 5 includes a thin end-to-end smoke test: one coin + one strategy + stored data → printed backtest result.
- Deploy-before-paper-trading: Phase 7 (Deploy & Operations) must pass its pre-launch checklist and tested off-VPS restore before the 1–3 month Phase 8 paper-trading clock starts, so the test runs unattended on a deployed, backed-up system.
- Alerts and headline capture move early: Phase 3 owns both health-alert detection and Telegram delivery (DATA-09, ALERT-02, ALERT-03) plus background headline storage (OPS-03); Phase 4 adds signal alerts (ALERT-01) on the same notifier and cooldown.
- `.planning/research/SUMMARY.md` reconciled to the final 8-phase order (deploy before paper trading; alerts/headlines in Phases 3–4) so research and planning agents cannot follow the old sequence.
- Phase 1 plans hardened after a plan-level review (2026-12-07): test-DSN name check precedes Alembic; NULL-input gate in `upsert_closed`; ownership/superuser assertions in `verify_roles.sql`; SELECT-only default privileges for future tables; `/health` checks `candles` + `upsert_closed`; integer epoch-ms math; a timeframe mapping-agreement test; and no explicit `BEGIN`/`COMMIT` in the migration (Alembic owns the transaction). Cross-exchange mismatch table deferred to Phase 3.
- [Phase 01] verify_roles.sql uses catalog ACL introspection (aclexplode/pg_default_acl) instead of has_*_privilege on other roles, so it runs as the non-superuser owner; equivalent has_* checks confirmed manually as superuser.
- [Phase 01] postgres:18 volume must mount at /var/lib/postgresql (not /data); OPS-01 stays open until plan 01-03 adds api/ingest/jobs.
- [Phase ?]: 01-02: try-write-unclosed exit contract 23514->3 (0 with --expect-reject), unexpected success->1, other->2; pure decide_exit_code.
- [Phase ?]: 01-02: tests run only on cryptocane_test via TEST_* DSNs; pre-Alembic DB-name check + per-connection current_database() guard.
- [Phase ?]: 01-02: privilege tests act as the real role (SELECT ok / DML 42501; has_function_privilege(current_user,...)); PUBLIC-EXECUTE via aclexplode.
- [Phase ?]: 01-03: /health and python -m app.healthcheck share one schema probe (reachable AND candles + upsert_closed); 503/exit 1 unless both exist, never a bare SELECT 1.
- [Phase ?]: 01-03: Settings DSNs optional so a container boots with only its own role; app/db accessors raise at use; api/jobs get APP_DATABASE_URL, ingest INGEST_DATABASE_URL, only Alembic/cli seed use owner DATABASE_URL.
- [Phase ?]: 01-03: container DSNs use postgres:5432 while host .env keeps localhost:55432; postgres data volume preserved across up --build (dev DB intact).
- [Phase ?]: 01-03: secret scan matches credential values (literal assignment or DSN password), line-by-line so empty KEY= and ${...}/<...> placeholders do not false-positive.
- [Phase 02] ccxt pin is `4.5.94` (uploaded 2026-11-23), not the newest release: a newly added package needs ≥14 days on PyPI. 4.5.95/4.5.96/4.5.97 are deliberately skipped; exact pin only, and the OKX `1Dutc` adapter behaviour D-07 depends on is unchanged in 4.5.x.
- [Phase 02]: 02-01: ccxt pinned at 4.5.94 (14-day quarantine, human-approved); backfill writes per-row via upsert_closed with per-page txn + row fallback, forming-bar prefilter, page-cap/wall-clock abort.
- [Phase ?]: Plan 02-02: committed config (reference map/universe/thresholds) loaded by one strict tomllib+pydantic loader returning a sha256[:12] content hash; extra=forbid + cross-file validators fail loudly (D-06/D-13)
- [Phase ?]: 02-04: completeness_from_bounds takes keyword-only exchange/instrument so Completeness can be populated from the DB reader
- [Phase ?]: 02-04: classify_prices uses a unique-max pairwise conflict rule (the research E9 minority formula returned ambiguous for a real odd-one-out)
- [Phase ?]: 02-04: RuleResult.narrow_miss is a computed property; select_reference accepts dict or ReferenceEntry and returns None when no venue clears 99%
- [Phase 02] 02-06: reference map and thresholds frozen from the 02-05 proposal (floor 809,257,563.72, cap 2.07, tolerances 20.64/20.96/25.39/34.60 at 1h) over `volume_window_end` 2026-12-09T00:00:00+00:00; no recalibration.
- [Phase 02] 02-06: admission is six rules, the sixth being `fresh<=3d` (module constant, not a `Thresholds` field, so the frozen fingerprint does not move). A failing launch coin is `watch`, a failing candidate is `rejected`; stored candles are never deleted.
- [Phase 02] 02-06: TON retired from candidates after the first report recorded its measured rejection (1 venue, series ended 2026-06-30 after rename to GRAM, no readable spread); `history>=365d` passes at 566 days, so insufficient history is not the reason. TON instrument + 17,564 candles kept as evidence.
- [Phase 02] 02-06: effective universe is 8 coins — admitted BTC/ETH/SOL/XRP/BNB; **watch (included but flagged)** DOGE/TRX/ADA; all four candidates rejected. Later phases must render `watch` as included-but-flagged, never hidden.
- [Phase ?]: 02-07: calibration benchmark re-read from same selection as run (observed-vs-benchmark 1.00x proves counting paths agree); frozen config untouched
- [Phase ?]: 02-07: calm-window test seeds 300 identical bars in cryptocane_test (deviation documented in 02-07-SUMMARY D3); real-window D-10b evidence is seeded test + rendered rate + tripwire table
- [Phase 02] 02-07 close-out: D-10(b) accepted as a human override (the test DB is truncated by design, so pytest cannot select a real stored calm window). The verifier's one-off spot-check became the committed read-only `compare --check-calm` gate (1h/4h/1d, launch-8 default scope from committed config, BTC+ETH informational row).
- [Phase 02] 02-07 D-10(b) criterion amendment: the bar-level limit is calibration-implied rate × 2 (expected counted directly from stored rows: 1h 0.8600%, 4h 1.0448%, 1d 1.1088%), armed only where compared bars ≥ 1,000; the legacy 0.1% limit was mis-specified (a bar flags on the union of four per-field tolerances). Frozen tolerances unchanged (`thresholds=5f791921b9fc`); `config/` byte-identical after every run.
- [Phase 02] 02-07 real-data findings: observed launch-8 rates (1h 84/17280=0.4861%, 4h 28/4320=0.6481%, 1d 4/720=0.5556%) sit below the calibration-implied rates — no comparator defect. The 11 all-12 1d flags are scattered (densest SUI×binance 5/90, no venue on every bar), so no alignment-bug signature; BTC's 2025-07-10 high is a genuine one-off spike-day divergence, not misalignment.
- [Phase 02] Phase 2 closed with 31/31 STRIDE threats mitigated and verified (`02-SECURITY.md`, threats_open 0); advisory `02-REVIEW.md` still lists 4 Critical / 13 Warning correctness findings to fix with `/gsd-code-review 02 --fix` — they did not block phase completion.

### Pending Todos

- [ ] After the Phase 5 backtester: revisit **ADA** — widest spread of the launch set (8.1 bps) and lowest launch volume; LINK beat it on both but was rejected by the volume floor. Keep ADA on `watch` until its backtest result exists. Re-check DOGE too (spread misses the 2.07 cap by ~2% and moves inside the noise band).

- [x] Exchange connectivity smoke test from the local machine (Bybit, OKX, Binance public candles) — done 2026-12-05, see Verification Log.
- [ ] Repeat the connectivity smoke test from the chosen VPS region on day one, before building anything there — run `python3 scripts/connectivity_test.py` and compare against the local table above.
- [ ] Phase 1 discussion inputs to settle: candle key `(exchange, instrument, timeframe, open_time)` with unique constraint; UTC everywhere with one conversion boundary; `NUMERIC` columns + `Decimal(str(x))` at ingestion for prices/fees/P&L; and a closed-candle guard that is structurally impossible to bypass, with a test proving it (not just convention/documentation).
- [ ] Phase 1 self-review at the boundary: all four Compose services start; attempt to write a candle outside `upsert_closed` and confirm rejection; schema key and UTC storage confirmed; price/fee columns use `NUMERIC` and ingestion converts floats with `Decimal(str(x))`.

### Blockers/Concerns

- **Phase 2:** Local connectivity check passed 2026-12-05 (all three exchanges reachable; see Verification Log). Remaining: rerun from the chosen VPS region before Phase 7 and keep a fallback order (Bybit/OKX) in case Binance is geo-blocked there.
- **Phase 2 backfill privilege constraint (carry-forward from the Phase 1 plan review):** the historical backfill must **not** require `INSERT` on `candles`, and must **not** `COPY` directly into `candles`. Research's `COPY` recommendation would need exactly the DML privilege Phase 1 removes, and a staging table plus batch merge would add a second candle write path the phase does not want. Per locked decision D-01 the backfill writes **per-row through the existing `upsert_closed`** (SECURITY DEFINER), batched in page transactions, with row-by-row fallback when a page transaction is rejected and rejected rows counted and logged (SQLSTATE + bar time). No staging table and no set-based/batch write function unless a benchmark shows the one-time run is unacceptably slow. This keeps the Phase 1 guarantee — no runtime role can write `candles` directly — intact through Phase 2.
- **Phase 3:** `ccxt.pro` partial-candle push behaviour is MEDIUM confidence; capture live data before trusting close detection. Telegram health-alert delivery (ALERT-02/03) now lives here, so confirm per-chat rate limits and news-source availability before wiring the notifier. Also add the cross-exchange mismatch table here (deferred from the Phase 1 review): persist disagreements between exchanges' candles rather than only emitting the `upsert_closed` WARNING.
- **Phase 5:** Metric formulas (Sharpe annualization, drawdown/compounding, intrabar stop-vs-target) are requirements but not yet formulas — pin them with hand-computed fixtures.
- **Phase 6:** Auth transport unresolved (Bearer JWT vs HttpOnly cookie) — pick Bearer JWT per research before building login.
- **Phase 7:** VPS + Netlify deployment and off-VPS backup restore must be proven (not assumed) before Phase 8 starts; verify VPS clock drift and backup storage/restore during implementation.
- **Requirements count:** REQUIREMENTS.md listed "39" but contains 47 v1 IDs; roadmap maps all 47 and the header count is corrected.

### Quick Tasks Completed

| # | Description | Date | Commit | Directory |
|---|-------------|------|--------|-----------|
| 261209-g8u | Add scripts/init-env.sh (random hex passwords) and README quickstart | 2026-12-09 | 6bd7a90 | [261209-g8u-add-scripts-init-env-sh-that-copies-env-](./quick/261209-g8u-add-scripts-init-env-sh-that-copies-env-/) |
| 261215-eew | Fix CR-01 calibration eligibility grain and CR-02 override bypass crash | 2026-12-15 | 386a26f | [261215-eew-fix-cr-01-calibration-eligibility-grain-](./quick/261215-eew-fix-cr-01-calibration-eligibility-grain-/) |

### Verification Log

**Local public-market-data connectivity — 2026-12-05 ~20:45 UTC.** No API keys; public REST only. Script: `scripts/connectivity_test.py` (stdlib only; writes JSON to `/tmp/opencode/connectivity_results.json` by default, override with `CONNECTIVITY_OUT`).

| Exchange | Symbol format | Coins OK | Candles / request | Rate-limit observed |
|----------|---------------|----------|-------------------|---------------------|
| Bybit | `BTCUSDT` (spot) | 8/8 | 200 (limit param) | none exposed in response headers — verify documented v5 limits in Phase 2 |
| OKX | `BTC-USDT` | 8/8 | 300 (limit param) | none exposed in response headers — verify documented v5 limits in Phase 2 |
| Binance | `BTCUSDT` | 8/8 | 500 (limit param) | `X-MBX-USED-WEIGHT-1M: 2` per klines call (weight 2) |

Findings:

- All 24 requests returned HTTP 200. Binance is reachable from this machine on this date — no geo-block here. This does **not** prove reachability from the VPS region; rerun before Phase 7.
- Symbol naming differs only by separator: Bybit/Binance `BTCUSDT`, OKX `BTC-USDT`. All 8 launch coins exist on all three spot markets.
- Every exchange returned the same newest closed 1h candle (2026-12-05 20:00 UTC), and 1h boundaries align on the hour across all three.
- One request covers roughly 8.3 days on Bybit (200), 12.5 days on OKX (300) and 20.8 days on Binance (500). Full history needs pagination in Phase 2.
- Per-request latency ranged ~0.85–8.6 s, with multi-second outliers (Binance SOL: 8.6 s). Ingest needs generous timeouts and retries.
- `data-api.binance.vision` was not needed, but keep it as the documented fallback for a blocked `api.binance.com`.

**Phase 1 money-storage note:** `ccxt` returns OHLCV prices as floats. Convert at the ingestion boundary with `Decimal(str(x))` — never `Decimal(x)`, which bakes the float's rounding error into the Decimal. Prefer storing the exchange's original text where the API/library exposes it. Floats stay acceptable inside indicator math; `Decimal` (or integer-scaled) applies to prices, fees and P&L.

**Phase 2 config freeze — 2026-12-14.** `config/reference_exchanges.toml`, `config/screening_thresholds.toml` and `config/coin_universe.toml` committed. Reference map measured over `volume_window_end` 2026-12-09T00:00:00+00:00 (12 entries; binance 11/12, LINK bybit; TON unmeasurable and unlisted). Thresholds copied from the 02-05 proposal, not recalibrated. Fingerprint `reference=8d841259f18f universe=3fffb7ccbe9e thresholds=5f791921b9fc`. First screener report recorded TON as rejected before TON was removed; the committed universe is 12 coins (8 launch + 4 candidates). Full suite: 244 passed. `config/` stays byte-identical after a screen run.

## Deferred Items

Items acknowledged and carried forward from previous milestone close:

| Category | Item | Status | Deferred At |
|----------|------|--------|-------------|
| *(none)* | | | |

## Session Continuity

Last session: 2026-12-15T11:22:58.407Z
Stopped at: Phase 3 context gathered
Resume file: .planning/phases/03-live-streaming-gap-repair-health-alerts/03-CONTEXT.md
