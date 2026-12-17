# Roadmap: CryptoCane

## Overview

CryptoCane is built as one dependency chain: clean candles → indicators → signals → backtester → dashboard → deployment → paper trading. Each phase is a horizontal layer that lands on top of the previous one, and each phase ends with something runnable and inspectable — a CLI report, a health view, or a working page — never just merged code. The sequence deliberately puts the backtester (Phase 5) before the dashboard so no one is tempted to draw pretty charts of untrustworthy numbers, and it freezes the two invariants that cannot be retrofitted — the single closed-candle writer and one reference exchange per coin — in Phases 1 and 2. Phase 5 is the gate: five hand-checked trades, a coin-flip test that loses slightly after fees, and passing automated tests must all hold. Phase 7 then deploys the system to the VPS and Netlify and passes the pre-launch checklist; only after that does the 1–3 month paper-trading clock (Phase 8) start, running unattended with health and signal alerts already wired and headline history already accumulating.

**Requirement count:** 47 v1 requirement IDs (DATA 9, SIGNAL 4, BACK 9, UI 7, AUTH 2, ALERT 3, PAPER 7, OPS 6). The earlier "39" figure in REQUIREMENTS.md was stale; every listed ID is mapped below.

## Phases

**Phase Numbering:**

- Integer phases (1, 2, 3): Planned milestone work
- Decimal phases (2.1, 2.2): Urgent insertions (marked with INSERTED)

Decimal phases appear between their surrounding integers in numeric order.

- [x] **Phase 1: Foundation, Schema & Closed-Candle Invariant** - One write path for candles, final schema, every process boots from Compose (completed 2026-12-08)
- [x] **Phase 2: Historical Ingest, Screener & Cross-Exchange Validation** - Backfill 8 coins × 3 exchanges × 3 timeframes, prove the data is clean, freeze reference exchanges (completed 2026-12-14)
- [ ] **Phase 3: Live Streaming, Gap Repair & Health Alerts** - Live closed candles with reconnect, gap repair, a visible heartbeat, real Telegram health alerts and early headline capture
- [ ] **Phase 4: Indicators, Strategies & Signal Generation** - RSI/MACD/EMA/BB/volume/ATR plus three explainable rule strategies with full audit traces and signal alerts
- [ ] **Phase 5: Backtester, Walk-Forward & Audit (GATE)** - Fee/slippage-aware engine, walk-forward, buy-and-hold baseline, mandatory audit
- [ ] **Phase 6: API, Auth & Dashboard** - Single-password dashboard: charts, signal history, strategy comparison, trust panel, backtest launcher
- [ ] **Phase 7: Deploy & Operations** - VPS + Netlify deploy, pre-launch checklist and tested off-VPS backups
- [ ] **Phase 8: Paper Trading** - Live signals with virtual funds on the audited execution model, judged against a frozen done bar

### Delivery Map

| Phase | Name | Goal | Requirements | Success Criteria |
|-------|------|------|--------------|------------------|
| 1 | Foundation, Schema & Closed-Candle Invariant | Every candle enters through one gate and the schema is final | DATA-02, OPS-01, OPS-04 | 5 |
| 2 | Historical Ingest, Screener & Cross-Exchange Validation | Trustworthy historical data for the launch set, with frozen reference exchanges | DATA-01, DATA-03, DATA-04, DATA-05, DATA-06 | 5 |
| 3 | Live Streaming, Gap Repair & Health Alerts | Live closed candles with provable gap recovery, a visible heartbeat, real Telegram health alerts and early headline capture | DATA-07, DATA-08, DATA-09, ALERT-02, ALERT-03, OPS-03 | 5 |
| 4 | Indicators, Strategies & Signal Generation | Explainable signals with indicator values and rule traces attached, plus signal alerts | SIGNAL-01, SIGNAL-02, SIGNAL-03, SIGNAL-04, ALERT-01 | 6 |
| 5 | Backtester, Walk-Forward & Audit (GATE) | A backtester that tells the truth, proven by a mandatory audit | BACK-01, BACK-02, BACK-03, BACK-04, BACK-05, BACK-06, BACK-07, BACK-08, BACK-09 | 5 |
| 6 | API, Auth & Dashboard | A protected dashboard that surfaces trustworthy results | UI-01, UI-02, UI-03, UI-04, UI-05, UI-06, AUTH-01, AUTH-02 | 5 |
| 7 | Deploy & Operations | A deployed system with a passing pre-launch checklist and backups that restore | OPS-02, OPS-05, OPS-06 | 4 |
| 8 | Paper Trading | Live virtual trading on the audited execution model, judged by a frozen done bar | PAPER-01, PAPER-02, PAPER-03, PAPER-04, PAPER-05, PAPER-06, PAPER-07, UI-07 | 5 |

## Phase Details

### Phase 1: Foundation, Schema & Closed-Candle Invariant

**Goal**: A repository where every candle is written through one closed-bar gate, the candle/exchange/instrument schema is final, and all four processes boot from Docker Compose.
**Depends on**: Nothing (first phase)
**Requirements**: DATA-02, OPS-01, OPS-04
**Success Criteria** (what must be TRUE):

  1. `docker compose up` starts `api`, `ingest`, `jobs` and `postgres`, `GET /health` returns 200, and Alembic creates the `exchanges`, `instruments`, `markets` and `candles` schema from an empty database.
  2. A single `upsert_closed` writer is the only candle write path; a bar whose close time is in the future is rejected, proven by an automated test and by a CLI command that exits non-zero on the attempt.
  3. Re-inserting an identical candle leaves the row count unchanged, and `BarView.as_of(t)` returns no bar that closed after `t` — both covered by tests.
  4. `python -m app.cli inspect` prints per-(exchange, instrument, timeframe) row counts and the newest closed bar time from the local database, so the store can be eyeballed after any run.
  5. `.env` is gitignored and no secret is committed (`git check-ignore .env` passes; a secret-pattern scan of tracked files is empty).

**Artifact**: `docker compose up` + `alembic upgrade head` + `app.cli inspect` output against a local Postgres.
**Research**: light — skeleton, schema and invariant are fully specified by the research architecture document; no research-phase needed.
**Plans:** 3/3 plans complete
**Wave 1**

- [x] 01-01-PLAN.md — Postgres roles, final schema, seed, and the `upsert_closed` guard (tracer: one candle through the guard → `inspect`)

**Wave 2** *(blocked on Wave 1 completion)*

- [x] 01-02-PLAN.md — Invariant proof: `try-write-unclosed` exit contract, `BarView.as_of`, guard + CLI integration tests

**Wave 3** *(blocked on Wave 2 completion)*

- [x] 01-03-PLAN.md — Boot: `api`/`ingest`/`jobs`/`postgres` healthy in one command, `/health` DB probe, secret hygiene

### Phase 2: Historical Ingest, Screener & Cross-Exchange Validation

**Goal**: A clean, idempotent historical dataset for the launch set, a screener that justifies the coin list, and one frozen reference exchange per coin.
**Depends on**: Phase 1
**Requirements**: DATA-01, DATA-03, DATA-04, DATA-05, DATA-06
**Success Criteria** (what must be TRUE):

  1. One command backfills 8 coins × 3 exchanges × 3 timeframes and prints per-pair row counts and date ranges; running it twice produces identical per-pair checksums and zero duplicate rows.
  2. A screener report ranks the 8 launch coins plus the 5 Phase 2 candidates (LINK, LTC, AVAX, SUI, TON) by quote volume, spread proxy and data completeness, and marks each as admitted or rejected by the documented coin-admission rules.
  3. A cross-exchange comparison report flags every pair whose UTC-aligned candles disagree beyond the configured threshold, and a deliberately perturbed fixture is the only thing flagged when the rest is clean.
  4. One frozen reference exchange per coin is written to committed config and shown in the report; no code path averages prices across exchanges, and changing a reference exchange requires an explicit logged edit.
  5. A database query proves every stored candle has `close_time <= now()` (zero violations), so no forming bar has entered the dataset.

**Artifact**: Backfill CLI run summary, screener table, cross-exchange disagreement report, committed `reference_exchanges` config.
**Research**: thorough — Binance public-endpoint reachability from the deployment location, per-exchange rate-limit weights, pagination edge behaviour and symbol renames (e.g. MATIC→POL) must be verified before the backfill is trusted.
**Plans:** 7/7 plans complete
**Wave 1**

- [x] 02-01-PLAN.md — ccxt install checkpoint + end-to-end ingest tracer (one Binance 1h page → `upsert_closed` → `inspect`), adapters/planner/backfill, pagination + write-path tests
- [x] 02-02-PLAN.md — Strict TOML config loaders for reference map, universe and thresholds, with cross-file validation and a content hash

**Wave 2** *(blocked on Wave 1 completion)*

- [x] 02-03-PLAN.md — Candidate seed migration `0008`, full 13 × 3 × 3 backfill with resume/runaway guards, quote-volume fetch, OKX `1Dutc` fixture proof, idempotency + no-forming-bar tests
- [x] 02-04-PLAN.md — Pure screener metrics/rules and cross-exchange alignment/bps comparator with the third-exchange tiebreak

**Wave 3** *(blocked on Wave 2 completion)*

- [x] 02-05-PLAN.md — Order-book spread snapshots, threshold/tolerance calibration engine and dated proposal report

**Wave 4** *(blocked on Wave 3 completion)*

- [x] 02-06-PLAN.md — Deterministic reference selection, committed reference/universe/thresholds config, `screen` CLI + stamped report, fail-closed startup validation

**Wave 5** *(blocked on Wave 4 completion)*

- [x] 02-07-PLAN.md — `compare` CLI + stamped disagreement report, D-10 perturbation/calm-window/gap acceptance tests

### Phase 3: Live Streaming, Gap Repair & Health Alerts

**Goal**: Live closed candles for every supported pair, with reconnect, automatic gap repair, an ingestion heartbeat that makes silence visible, real Telegram delivery for health events, and headline history accumulating in the background.
**Depends on**: Phase 2
**Requirements**: DATA-07, DATA-08, DATA-09, ALERT-02, ALERT-03, OPS-03
**UI hint**: no
**Success Criteria** (what must be TRUE):

  1. With the ingest worker running, every candle that closes for the supported pairs is stored within one bar interval of closing, checked against the exchange's own kline history over a soak window.
  2. Killing the ingest worker (REST poller) for roughly two hours and restarting it produces catch-up with backoff and jitter, an automatic backfill capped at the 200-bar resume limit, and zero missing candles across the outage window.
  3. Deliberately deleting one stored candle is detected and repaired by the periodic gap sweep with no operator action, and the sweep log names the repaired range.
  4. An `ingest health` view reports last closed candle time and age per stream; stopping a stream raises exactly one Telegram health alert within one sweep cycle, and a repeat event inside the cooldown produces none.
  5. News headlines are stored in a background worker with timestamps and no sentiment scoring, and a query shows continuous coverage over a test window.

**Artifact**: Running `ingest` service, post-kill gap-repair report, `ingest health` view output, Telegram health-alert transcript, headline coverage query.
**Research**: thorough — REST polling only (no WebSockets/`ccxt.pro`, D-01); all three venues return the still-forming bar as their newest REST row, the just-closed bar is published within seconds of its boundary so boundary + 60s carries a wide margin, and 4h/1d boundaries are UTC-aligned on Binance, Bybit and OKX through the pinned ccxt; Telegram per-chat limits and the one terms-reviewed RSS source (Bitcoin Magazine) was verified live and approved for personal non-commercial v1 use.
**Plans**: 6/9 plans executed

- [x] 03-01-PLAN.md
- [x] 03-02-PLAN.md
- [x] 03-03-PLAN.md
- [x] 03-04-PLAN.md
- [x] 03-05-PLAN.md
- [x] 03-06-PLAN.md
- [ ] 03-07-PLAN.md
- [ ] 03-08-PLAN.md
- [ ] 03-09-PLAN.md

### Phase 4: Indicators, Strategies & Signal Generation

**Goal**: Indicators and three explainable rule strategies that emit buy/sell/hold signals, each carrying the evidence that produced it.
**Depends on**: Phase 3
**Requirements**: SIGNAL-01, SIGNAL-02, SIGNAL-03, SIGNAL-04, ALERT-01
**Success Criteria** (what must be TRUE):

  1. RSI, MACD, EMA/SMA, Bollinger Bands, volume and ATR computed on a fixed candle fixture match hand-calculated expected values, and indicator tests refuse any input containing a bar that closed after the evaluation time.
  2. The signal job produces buy/sell/hold rows for EMA-crossover, RSI-reversal and breakout over a fixed historical window, viewable in a CLI report per coin and timeframe.
  3. Every stored signal carries its indicator snapshot, the rule trace that fired and its strategy version (parameters plus code revision); a query shows 100% of signals have non-empty traces and versions.
  4. Re-running the same window on the same data inserts no duplicate signals (uniqueness guard), and the report renders "why it fired" for any selected row.
  5. Strategies are handed only a `BarView` and never a database session, so the identical strategy code can run against backtest and live data — enforced by a test or import check.
  6. A newly emitted buy/sell signal produces exactly one Telegram message, and a repeat signal inside the cooldown produces none (dedupe/cooldown shared with Phase 3 health alerts).
  7. Coin status is carried into every signal, dashboard page and report: a launch coin on `watch` (block 02 left DOGE, TRX and ADA on watch) is shown as **included but flagged**, never hidden, filtered out or treated as rejected. Only `rejected` candidates (all four of them in block 02) are absent from the live universe.

**Artifact**: `signals report` CLI output showing signals with indicator values and rule traces for one coin/timeframe.
**Research**: light — indicators and simple rules are well-trodden; the only real work is hand-verifying values.
**Plans**: TBD

### Phase 5: Backtester, Walk-Forward & Audit (GATE)

**Goal**: A fee- and slippage-aware, walk-forward backtester whose results can be reconstructed by hand, plus the mandatory audit that proves it is not lying.
**Depends on**: Phase 4
**Requirements**: BACK-01, BACK-02, BACK-03, BACK-04, BACK-05, BACK-06, BACK-07, BACK-08, BACK-09
**Success Criteria** (what must be TRUE):

  1. **End-to-end smoke test**: one command runs one coin and one strategy from stored candles to a printed backtest result (net return, trade count, max drawdown, Sharpe, profit factor) and writes an immutable run record.
  2. **Costs are real**: a coin-flip signal run over the same data produces a small negative net return consistent with fee drag, while the same run with fees set to zero is approximately flat — both automated.
  3. **Mandatory audit**: 5 hand-picked trades are reconstructed from raw candles (next-open entry/exit, taker fee per side, slippage, PnL) and match the trade log exactly; the audit sheet is committed alongside the run.
  4. **Walk-forward**: per-fold in-sample/out-of-sample results have no overlapping data, warm-up bars are excluded, and an aggregate out-of-sample report sits beside the buy-and-hold result for the same coins and period.
  5. **Determinism and immutability**: identical inputs produce an identical trade-log hash, and each run records parameters, data range and code revision once; the equity curve, trade log and fold report are all inspectable from the CLI.

**Artifact**: CLI backtest report + JSON run record, equity curve with buy-and-hold overlay, full trade log, walk-forward report, committed audit sheet.
**Gate**: Paper trading (Phase 8) does not start until criteria 2, 3 and 5 hold and the phase's automated tests pass.
**Research**: thorough — Sharpe/Sortino annualization basis, drawdown and compounding conventions, intrabar stop-vs-target ordering, walk-forward warm-up accounting and trial-count handling must be pinned with hand-computed fixtures.
**Plans**: TBD

### Phase 6: API, Auth & Dashboard

**Goal**: A password-protected React dashboard that displays candles, signals and honest backtest results, and can launch a backtest.
**Depends on**: Phase 5 (can begin late in Phase 5 once candles and signals exist; no paper-trading dependency)
**Requirements**: UI-01, UI-02, UI-03, UI-04, UI-05, UI-06, AUTH-01, AUTH-02
**Success Criteria** (what must be TRUE):

  1. An unauthenticated visitor sees only a password gate; after login the session survives a hard browser refresh, unauthenticated API calls return 401, and repeated bad passwords are rate-limited.
  2. The chart page renders stored candles for a pair with indicator overlays and buy/sell markers placed at the exact signal timestamps (lightweight-charts v5 series API).
  3. Signal history filters by coin, strategy and timeframe; two strategies can be compared side by side; every pair shows a data-freshness badge with its lag.
  4. The trust panel shows in-sample vs out-of-sample performance, sample size and cost drag for a selected backtest run, including losing periods rather than only the best fold.
  5. Starting a backtest from the UI returns a job id, the page polls, and the finished run opens in the same UI without a redeploy.

**Artifact**: Running dashboard locally behind the password gate, showing chart, signal history, comparison, trust panel and a completed UI-launched backtest.
**Research**: light — FastAPI/React/lightweight-charts v5 patterns are documented; the v4→v5 migration table is already captured.
**UI hint**: yes
**Plans**: TBD

### Phase 7: Deploy & Operations

**Goal**: The audited system running on the VPS behind Netlify, with a passing pre-launch checklist and scheduled backups whose restore has been tested — the last gate before the paper-trading clock starts.
**Depends on**: Phase 3 (health alerts fire), Phase 4 (signals exist), Phase 5 (backtest matched to hand-verified examples), Phase 6 (dashboard)
**Requirements**: OPS-02, OPS-05, OPS-06
**Success Criteria** (what must be TRUE):

  1. Backend, workers and Postgres run on the VPS via Docker Compose while the dashboard is served from Netlify over HTTPS against the VPS API, with password login working in production.
  2. A scheduled backup lands in storage off the VPS, and restoring it into a scratch database reproduces row counts and checksums.
  3. The pre-launch checklist command runs end to end (no missing candles, cross-exchange agreement, alerts fire, backtest matches hand-verified examples) and prints a pass/fail table.
  4. After a VPS reboot the Compose services and scheduled jobs come back on their own and the production dashboard still reaches the API, so the checklist can be re-run to green with no manual intervention.

**Artifact**: Live VPS + Netlify deployment, passing pre-launch checklist, completed restore drill.
**Research**: light — Docker/Netlify/Telegram operations are standard practice; verify per-chat rate limits, VPS clock drift handling and backup storage/restore during implementation.
**Plans**: TBD

### Phase 8: Paper Trading

**Goal**: Live signals traded with virtual funds on the audited execution and metrics code, measured against a done bar frozen before the run — an unattended 1–3 month test that starts only after Phase 7's deployment checklist passes.
**Depends on**: Phase 7 (deployed system and checklist passed), Phase 5 (gate passed), Phase 3 (live closed bars), Phase 6 (paper page)
**Requirements**: PAPER-01, PAPER-02, PAPER-03, PAPER-04, PAPER-05, PAPER-06, PAPER-07, UI-07
**Success Criteria** (what must be TRUE):

  1. The paper job processes each newly closed live candle exactly once — a mid-run restart neither duplicates nor skips a trade — and open positions and cash are rebuilt from the database after restart.
  2. Paper and backtest produce trade-for-trade identical results on a fixed historical window (same entries, exits, fees), because both call the same execution and metric functions — proven by an automated parity test.
  3. The paper page shows virtual balance, open positions, trade journal, daily P&L, an equity curve against buy-and-hold, and progress toward the done bar (trade count, drawdown).
  4. The done-bar thresholds (100+ closed trades, net return positive and above buy-and-hold after fees, max drawdown under 15%, positive in rising and falling periods) live in a committed config file that is hashed at run start and cannot be edited mid-run without detection; risk sizing (1–2%) and SL/TP are configurable.
  5. Paper metrics (win rate, drawdown, profit factor) are computed by the backtester's metric functions, and a test asserts identical output for identical trade logs.

**Artifact**: The 1–3 month paper run started only after the Phase 7 checklist passes, plus the paper-trading dashboard page and a progress-toward-done-bar readout.
**Research**: thorough — exactly-once processing, restart reconciliation, parity-test harness design, downtime exclusion and start-date freezing are the risky parts and need concrete design decisions.
**UI hint**: yes
**Plans**: TBD

## Progress

**Execution Order:**
Phases execute in numeric order: 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8

Phase 5 is a hard gate: the audit must pass before any paper trading. Phase 7 (deploy & operations) must pass its pre-launch checklist before Phase 8 (paper trading) starts, so the 1–3 month clock runs on a deployed, backed-up system with alerts already live. Phase 6 may overlap the end of Phase 5.

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Foundation, Schema & Closed-Candle Invariant | 3/3 | Complete    | 2026-12-08 |
| 2. Historical Ingest, Screener & Cross-Exchange Validation | 7/7 | Complete    | 2026-12-14 |
| 3. Live Streaming, Gap Repair & Health Alerts | 6/9 | In Progress|  |
| 4. Indicators, Strategies & Signal Generation | 0/TBD | Not started | - |
| 5. Backtester, Walk-Forward & Audit (GATE) | 0/TBD | Not started | - |
| 6. API, Auth & Dashboard | 0/TBD | Not started | - |
| 7. Deploy & Operations | 0/TBD | Not started | - |
| 8. Paper Trading | 0/TBD | Not started | - |

## Coverage Validation

| Requirement | Phase |
|-------------|-------|
| DATA-01 | Phase 2 |
| DATA-02 | Phase 1 |
| DATA-03 | Phase 2 |
| DATA-04 | Phase 2 |
| DATA-05 | Phase 2 |
| DATA-06 | Phase 2 |
| DATA-07 | Phase 3 |
| DATA-08 | Phase 3 |
| DATA-09 | Phase 3 |
| SIGNAL-01 | Phase 4 |
| SIGNAL-02 | Phase 4 |
| SIGNAL-03 | Phase 4 |
| SIGNAL-04 | Phase 4 |
| BACK-01 | Phase 5 |
| BACK-02 | Phase 5 |
| BACK-03 | Phase 5 |
| BACK-04 | Phase 5 |
| BACK-05 | Phase 5 |
| BACK-06 | Phase 5 |
| BACK-07 | Phase 5 |
| BACK-08 | Phase 5 |
| BACK-09 | Phase 5 |
| UI-01 | Phase 6 |
| UI-02 | Phase 6 |
| UI-03 | Phase 6 |
| UI-04 | Phase 6 |
| UI-05 | Phase 6 |
| UI-06 | Phase 6 |
| UI-07 | Phase 8 |
| AUTH-01 | Phase 6 |
| AUTH-02 | Phase 6 |
| ALERT-01 | Phase 4 |
| ALERT-02 | Phase 3 |
| ALERT-03 | Phase 3 |
| PAPER-01 | Phase 8 |
| PAPER-02 | Phase 8 |
| PAPER-03 | Phase 8 |
| PAPER-04 | Phase 8 |
| PAPER-05 | Phase 8 |
| PAPER-06 | Phase 8 |
| PAPER-07 | Phase 8 |
| OPS-01 | Phase 1 |
| OPS-02 | Phase 7 |
| OPS-03 | Phase 3 |
| OPS-04 | Phase 1 |
| OPS-05 | Phase 7 |
| OPS-06 | Phase 7 |

**Mapped: 47/47 — no orphans, no duplicates.**

*Note on health alerts:* Phase 3 now owns both detection (heartbeat, stalled-stream/gap job) and delivery (Telegram transport, dedupe/cooldown) for health alerts, so DATA-09's "data stopped" promise has a real channel. Phase 4 adds signal alerts (ALERT-01) on the same notifier, sharing the cooldown — one alert pipeline, two event sources.
