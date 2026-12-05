# Roadmap: CryptoCane

## Overview

CryptoCane is built as one dependency chain: clean candles → indicators → signals → backtester → paper trading → surfaces and operations. Each phase is a horizontal layer that lands on top of the previous one, and each phase ends with something runnable and inspectable — a CLI report, a health view, or a working page — never just merged code. The sequence deliberately puts the backtester (Phase 5) before the dashboard so no one is tempted to draw pretty charts of untrustworthy numbers, and it freezes the two invariants that cannot be retrofitted — the single closed-candle writer and one reference exchange per coin — in Phases 1 and 2. Phase 5 is the gate: five hand-checked trades, a coin-flip test that loses slightly after fees, and passing automated tests must all hold before any paper trading starts.

**Requirement count:** 47 v1 requirement IDs (DATA 9, SIGNAL 4, BACK 9, UI 7, AUTH 2, ALERT 3, PAPER 7, OPS 6). The earlier "39" figure in REQUIREMENTS.md was stale; every listed ID is mapped below.

## Phases

**Phase Numbering:**
- Integer phases (1, 2, 3): Planned milestone work
- Decimal phases (2.1, 2.2): Urgent insertions (marked with INSERTED)

Decimal phases appear between their surrounding integers in numeric order.

- [ ] **Phase 1: Foundation, Schema & Closed-Candle Invariant** - One write path for candles, final schema, every process boots from Compose
- [ ] **Phase 2: Historical Ingest, Screener & Cross-Exchange Validation** - Backfill 8 coins × 3 exchanges × 3 timeframes, prove the data is clean, freeze reference exchanges
- [ ] **Phase 3: Live Streaming, Gap Repair & Health Heartbeat** - Live closed candles with reconnect, gap repair and a visible ingestion heartbeat
- [ ] **Phase 4: Indicators, Strategies & Signal Generation** - RSI/MACD/EMA/BB/volume/ATR plus three explainable rule strategies with full audit traces
- [ ] **Phase 5: Backtester, Walk-Forward & Audit (GATE)** - Fee/slippage-aware engine, walk-forward, buy-and-hold baseline, mandatory audit
- [ ] **Phase 6: API, Auth & Dashboard** - Single-password dashboard: charts, signal history, strategy comparison, trust panel, backtest launcher
- [ ] **Phase 7: Paper Trading** - Live signals with virtual funds on the audited execution model, judged against a frozen done bar
- [ ] **Phase 8: Alerts, News & Operations** - Telegram alerts, headline storage, VPS + Netlify deploy, pre-launch checklist and tested backups

### Delivery Map

| Phase | Name | Goal | Requirements | Success Criteria |
|-------|------|------|--------------|------------------|
| 1 | Foundation, Schema & Closed-Candle Invariant | Every candle enters through one gate and the schema is final | DATA-02, OPS-01, OPS-04 | 5 |
| 2 | Historical Ingest, Screener & Cross-Exchange Validation | Trustworthy historical data for the launch set, with frozen reference exchanges | DATA-01, DATA-03, DATA-04, DATA-05, DATA-06 | 5 |
| 3 | Live Streaming, Gap Repair & Health Heartbeat | Live closed candles with provable gap recovery and a visible heartbeat | DATA-07, DATA-08, DATA-09 | 5 |
| 4 | Indicators, Strategies & Signal Generation | Explainable signals with indicator values and rule traces attached | SIGNAL-01, SIGNAL-02, SIGNAL-03, SIGNAL-04 | 5 |
| 5 | Backtester, Walk-Forward & Audit (GATE) | A backtester that tells the truth, proven by a mandatory audit | BACK-01, BACK-02, BACK-03, BACK-04, BACK-05, BACK-06, BACK-07, BACK-08, BACK-09 | 5 |
| 6 | API, Auth & Dashboard | A protected dashboard that surfaces trustworthy results | UI-01, UI-02, UI-03, UI-04, UI-05, UI-06, AUTH-01, AUTH-02 | 5 |
| 7 | Paper Trading | Live virtual trading on the audited execution model, judged by a frozen done bar | PAPER-01, PAPER-02, PAPER-03, PAPER-04, PAPER-05, PAPER-06, PAPER-07, UI-07 | 5 |
| 8 | Alerts, News & Operations | Alerts that fire, a deployed system, and backups that restore | ALERT-01, ALERT-02, ALERT-03, OPS-02, OPS-03, OPS-05, OPS-06 | 5 |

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
**Plans**: TBD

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
**Plans**: TBD

### Phase 3: Live Streaming, Gap Repair & Health Heartbeat
**Goal**: Live closed candles for every supported pair, with reconnect, automatic gap repair and an ingestion heartbeat that makes silence visible.
**Depends on**: Phase 2
**Requirements**: DATA-07, DATA-08, DATA-09
**Success Criteria** (what must be TRUE):
  1. With the ingest worker running, every candle that closes for the supported pairs is stored within one bar interval of closing, checked against the exchange's own kline history over a soak window.
  2. Killing the WebSocket for roughly two hours and restarting it produces reconnect with backoff and jitter, an automatic backfill, and zero missing candles across the outage window.
  3. Deliberately deleting one stored candle is detected and repaired by the periodic gap sweep with no operator action, and the sweep log names the repaired range.
  4. An `ingest health` view reports last closed candle time and age per stream, and a stalled stream raises a health-alert event within one sweep cycle (Telegram delivery itself lands in Phase 8).
  5. An automated test proves the stream path never persists a forming candle: a pushed partial bar is rejected by the same `upsert_closed` gate as the historical path.
**Artifact**: Running `ingest` service, post-kill gap-repair report, `ingest health` view output.
**Research**: thorough — `ccxt.pro` partial-candle push behaviour and 4h/1d boundary alignment across Binance, Bybit and OKX are MEDIUM confidence and must be verified empirically with a short capture before relying on close detection.
**Plans**: TBD

### Phase 4: Indicators, Strategies & Signal Generation
**Goal**: Indicators and three explainable rule strategies that emit buy/sell/hold signals, each carrying the evidence that produced it.
**Depends on**: Phase 3
**Requirements**: SIGNAL-01, SIGNAL-02, SIGNAL-03, SIGNAL-04
**Success Criteria** (what must be TRUE):
  1. RSI, MACD, EMA/SMA, Bollinger Bands, volume and ATR computed on a fixed candle fixture match hand-calculated expected values, and indicator tests refuse any input containing a bar that closed after the evaluation time.
  2. The signal job produces buy/sell/hold rows for EMA-crossover, RSI-reversal and breakout over a fixed historical window, viewable in a CLI report per coin and timeframe.
  3. Every stored signal carries its indicator snapshot, the rule trace that fired and its strategy version (parameters plus code revision); a query shows 100% of signals have non-empty traces and versions.
  4. Re-running the same window on the same data inserts no duplicate signals (uniqueness guard), and the report renders "why it fired" for any selected row.
  5. Strategies are handed only a `BarView` and never a database session, so the identical strategy code can run against backtest and live data — enforced by a test or import check.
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
**Gate**: Paper trading (Phase 7) does not start until criteria 2, 3 and 5 hold and the phase's automated tests pass.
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

### Phase 7: Paper Trading
**Goal**: Live signals traded with virtual funds on the audited execution and metrics code, measured against a done bar frozen before the run.
**Depends on**: Phase 5 (gate passed) and Phase 3 (live closed bars); Phase 6 for the paper page
**Requirements**: PAPER-01, PAPER-02, PAPER-03, PAPER-04, PAPER-05, PAPER-06, PAPER-07, UI-07
**Success Criteria** (what must be TRUE):
  1. The paper job processes each newly closed live candle exactly once — a mid-run restart neither duplicates nor skips a trade — and open positions and cash are rebuilt from the database after restart.
  2. Paper and backtest produce trade-for-trade identical results on a fixed historical window (same entries, exits, fees), because both call the same execution and metric functions — proven by an automated parity test.
  3. The paper page shows virtual balance, open positions, trade journal, daily P&L, an equity curve against buy-and-hold, and progress toward the done bar (trade count, drawdown).
  4. The done-bar thresholds (100+ closed trades, net return positive and above buy-and-hold after fees, max drawdown under 15%, positive in rising and falling periods) live in a committed config file that is hashed at run start and cannot be edited mid-run without detection; risk sizing (1–2%) and SL/TP are configurable.
  5. Paper metrics (win rate, drawdown, profit factor) are computed by the backtester's metric functions, and a test asserts identical output for identical trade logs.
**Artifact**: Running paper job with live virtual positions, plus the paper-trading dashboard page and a progress-toward-done-bar readout.
**Research**: thorough — exactly-once processing, restart reconciliation, parity-test harness design, downtime exclusion and start-date freezing are the risky parts and need concrete design decisions.
**UI hint**: yes
**Plans**: TBD

### Phase 8: Alerts, News & Operations
**Goal**: A deployed system where signals and failures both reach Telegram, headlines are stored for later use, and the database can be restored.
**Depends on**: Phase 3 (health events), Phase 5 (signal + backtest evidence), Phase 6 (deployed dashboard), Phase 7 (paper trading running)
**Requirements**: ALERT-01, ALERT-02, ALERT-03, OPS-02, OPS-03, OPS-05, OPS-06
**Success Criteria** (what must be TRUE):
  1. A new signal produces exactly one Telegram message; a repeat inside the cooldown produces none; an injected stream stop, detected gap and stalled job each produce a distinct health alert.
  2. News headlines are stored with timestamps in the background with no sentiment scoring, and a query shows continuous coverage over a test window.
  3. Backend, workers and Postgres run on the VPS via Docker Compose while the dashboard is served from Netlify over HTTPS against the VPS API, with password login working in production.
  4. The pre-launch checklist command runs end to end (no missing candles, cross-exchange agreement, alerts fire, backtest matches hand-verified examples) and prints a pass/fail table.
  5. A scheduled backup lands in storage off the VPS, and restoring it into a scratch database reproduces row counts and checksums.
**Artifact**: Live VPS + Netlify deployment, Telegram alert transcript, headline coverage query, passing pre-launch checklist, completed restore drill.
**Research**: light — Docker/Netlify/Telegram operations are standard practice; verify per-chat rate limits and VPS clock drift handling during implementation.
**Plans**: TBD

## Progress

**Execution Order:**
Phases execute in numeric order: 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8

Phase 5 is a hard gate: Phase 7 (paper trading) starts only after the Phase 5 audit passes. Phase 6 may overlap the end of Phase 5.

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Foundation, Schema & Closed-Candle Invariant | 0/TBD | Not started | - |
| 2. Historical Ingest, Screener & Cross-Exchange Validation | 0/TBD | Not started | - |
| 3. Live Streaming, Gap Repair & Health Heartbeat | 0/TBD | Not started | - |
| 4. Indicators, Strategies & Signal Generation | 0/TBD | Not started | - |
| 5. Backtester, Walk-Forward & Audit (GATE) | 0/TBD | Not started | - |
| 6. API, Auth & Dashboard | 0/TBD | Not started | - |
| 7. Paper Trading | 0/TBD | Not started | - |
| 8. Alerts, News & Operations | 0/TBD | Not started | - |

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
| UI-07 | Phase 7 |
| AUTH-01 | Phase 6 |
| AUTH-02 | Phase 6 |
| ALERT-01 | Phase 8 |
| ALERT-02 | Phase 8 |
| ALERT-03 | Phase 8 |
| PAPER-01 | Phase 7 |
| PAPER-02 | Phase 7 |
| PAPER-03 | Phase 7 |
| PAPER-04 | Phase 7 |
| PAPER-05 | Phase 7 |
| PAPER-06 | Phase 7 |
| PAPER-07 | Phase 7 |
| OPS-01 | Phase 1 |
| OPS-02 | Phase 8 |
| OPS-03 | Phase 8 |
| OPS-04 | Phase 1 |
| OPS-05 | Phase 8 |
| OPS-06 | Phase 8 |

**Mapped: 47/47 — no orphans, no duplicates.**

*Note on ALERT-02 vs DATA-09:* Phase 3 owns detection and the health surface (heartbeat, stalled-stream event); Phase 8 owns delivery (Telegram transport, dedupe/cooldown), so each requirement has exactly one home.
