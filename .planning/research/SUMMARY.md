# Project Research Summary

**Project:** CryptoCane
**Domain:** Crypto market-data ingestion, rule-based signals, fee-aware backtesting and paper trading (single-user Python backend + React SPA)
**Researched:** 2026-12-05
**Confidence:** HIGH

## Executive Summary

CryptoCane is a personal crypto analytics platform whose product *is* the backtester. Anyone can emit RSI/MACD signals; the thing that has value is knowing whether those signals survive realistic costs (0.1% taker per side + slippage), out-of-sample walk-forward, and a buy-and-hold baseline. Experts build this as a pure-logic domain library wrapped by three thin I/O surfaces — an ingestion worker, a job worker, and an API — with Postgres as the single source of truth. All four research streams converge on the same conclusion: the hard part is not indicators or React, it is eliminating the four fake-result traps (look-ahead bias, fee/slippage omission, overfitting, small samples) structurally rather than by discipline.

The recommended build is deliberately conventional: `ccxt` (Pro is bundled, free, MIT — there is no separate package) for REST backfill and `watch_ohlcv` streaming; `pandas-ta-classic` 0.9.0 (the maintained fork — `pandas-ta` 0.4.x is a dead beta pinned to Python 3.12) for indicators; FastAPI + SQLAlchemy 2.1 async + asyncpg + Alembic on Postgres 18; React 19 + Vite 8 + lightweight-charts 5.3 (v5 has breaking API changes from v4). Compute indicators on read, never materialize an indicator history table; backtests run in a worker, never inside a request.

Two decisions dominate correctness and must be locked in Phase 1, before any strategy code exists: (1) **a single closed-candle invariant** — one `upsert_closed` writer that rejects any bar whose `open_time + timeframe > now`, plus a `BarView.as_of(ts)` type that physically cannot return future bars; and (2) **one immutable reference exchange per coin**, never averaged across exchanges. Retrofitting either means re-running every backtest and distrusting every stored signal. The second-order risk is silent failure: a stream death or gap that nobody notices turns "no trades" into a fake result, so heartbeats and dead-man's-switch alerts are Phase 3 (delivery) and Phase 8 (unattended paper trading) acceptance criteria, not polish.

## Key Findings

### Recommended Stack

Full detail in `STACK.md`. Versions verified against PyPI/npm/Docker Hub on 2026-12-05; library behaviour verified via Context7 official docs.

**Core technologies:**
- **Python 3.13** — widest wheel coverage for pandas/numpy/asyncpg
- **FastAPI 0.165.2 + Uvicorn 0.55** — async-native, matches the streaming model; one worker per container, scale with containers
- **ccxt 4.5.96** — `import ccxt.pro as ccxt`; `watch_ohlcv` confirmed on Binance/Bybit/OKX; Pro is bundled and free
- **pandas 3.1.2 + numpy 2.5.5 + pandas-ta-classic 0.9.0** — 203 indicators, actively maintained; Copy-on-Write is the pandas 3 default, so indicator code must not rely on chained mutation
- **SQLAlchemy 2.1 async + asyncpg 0.32 + Alembic 1.20** — `create_async_engine`, `alembic init -t async`; drop to `copy_records_to_table` for bulk backfill
- **PostgreSQL 18** — 19 is too new for v1
- **React 19.3 + Vite 8.4 + TypeScript 7 + lightweight-charts 5.3** — v5 series API: `addSeries(CandlestickSeries, …)`, `createSeriesMarkers()`, UTCTimestamp in **seconds**
- **APScheduler 3.11.3** — pin 3.x; 4.0 is still alpha. No Celery, no Redis, no arq.

**Hard "do not use" list:** `pandas-ta` 0.4.x, `ccxt.pro` as a PyPI package, `psycopg2`, Celery, lightweight-charts v4 APIs, cookies for cross-site auth, `watch_ohlcv` inside FastAPI.

### Expected Features

Full detail in `FEATURES.md`. Positioning is explicit: **compete on trustworthiness of results, not feature count.**

**Must have (v1 table stakes):**
- Fee/slippage-aware backtester showing gross *and* net — the product's core
- Metric set that forces honesty: net return, max drawdown + duration, profit factor, Sharpe/Sortino, win rate **paired with avg win/avg loss**, expectancy, trade count with "insufficient sample" warning
- Equity curve with buy-and-hold overlay; full trade log reconstructable from raw candles
- Walk-forward/OOS split built into the harness — not bolted on
- Candlestick chart with overlays and signal markers; signal history table; per-strategy comparison; data-freshness badge
- Paper trading: virtual balance + reset, risk-based sizing (1–2%), SL/TP, journal, daily P&L, **metrics computed by the exact same functions as the backtester**
- Telegram signal + system-health alerts; single-password session; headline storage (no scoring)

**Should have (differentiators, mostly v1.x):**
- Honesty-first "trust panel" (sample size, OOS vs IS ratio, cost drag) — cheap and on-brand
- Cost-sensitivity slider / "edge survives up to X% costs"
- Cross-exchange agreement flag on the screener; signal "why" rule trace
- Backtest-vs-paper drift tracker; Monte Carlo drawdown distribution

**Defer (v2+):** news sentiment scoring, ML/auto-retraining, accounts/billing, auto-execution, social/copy-trading, native mobile, parameter auto-optimizer, real-time order book.

### Architecture Approach

Full detail in `ARCHITECTURE.md`. One deployable package containing a pure `domain/` library (no DB, no network, no clock) plus three processes that import it: `ingest` (one asyncio process, one client per exchange, 24 subscriptions per exchange — well under the 200/stream cap), `jobs` (APScheduler guarded by `pg_try_advisory_lock`), and `api` (auth, reads, job submission, no compute). `backtest/` and `paper/` are thin adapters over the same `domain` primitives with *different data sources only* — that boundary is what prevents future data leaking into paper trading.

**Major components:**
1. `domain/` — types, `BarView`, indicators, strategies, execution (fees/slippage/stop-target), metrics. The only place a leak can hide, so it is I/O-free and the easiest thing to test.
2. `ingest/` — historical paginated backfill, live `watch_ohlcv_for_symbols`, close detection, reconnect with backoff+jitter, gap repair on every reconnect + 5-minute sweep.
3. `jobs/` — e.g. signals, paper tick, gap scan, news, backtests. Advisory-locked so a restart or second container cannot double-fire.
4. `api/` + React SPA — auth, reads, `POST /backtests` → 202 + poll. Lightweight Charts, one chart instance per `useEffect`, `series.update()` per closed candle.
5. Postgres — `candles` PK `(exchange_id, instrument_id, timeframe, open_time)`; ~1.4M rows for 5 years, no partitioning needed yet.

**Key rule:** signal decided at bar *t* close → **fill at bar *t+1* open**. Capitalised-regime warm-up and fold plumbing matter; per-window results, not best-fold.

### Critical Pitfalls

Full detail in `PITFALLS.md` — 12 critical + 15 moderate, each with a warning sign and a concrete check.

1. **Look-ahead at the source (partial candles)** — REST and WS both hand you the forming bar. Enforce `open_time + timeframe <= now` in a single `upsert_closed`; never persist a forming bar "just in case."
2. **WS reconnect gaps** — reconnecting resumes at "now" and silently drops every candle that closed during the outage. Gap-repair on every reconnect *and* a scheduled sweep; kill-the-WS-for-2h is a Phase 3 acceptance test.
3. **Look-ahead in the fill / ignored costs** — filling at the signal bar's close, or defaulting to zero fees, makes equity curves smooth and fake. Fill at next open; coin-flip signals must *lose slightly* after fees (audit gate).
4. **Overfitting + data snooping** — sweeps, best-fold reporting, and re-running until it "looks right." Pre-register params, tune on train only, report OOS aggregate, log every trial, require a parameter **plateau** not a spike.
5. **Paper ≠ backtest drift** — reimplementing execution in the live loop means "it works live" tells you nothing. Share the modules; verify trade-for-trade parity on a fixed window.
6. **Silent pipeline death** — no heartbeat means "no trades" looks like "no signals." Dead-man's-switch on *absence* of expected candles, per-worker heartbeat, `/health`.

## Implications for Roadmap

Suggested phase structure, aligned with the final `.planning/ROADMAP.md` (2026-12-05). It follows dependency order, not feature count. Deployment (Phase 7) lands before paper trading (Phase 8) so the 1–3 month test can run unattended, and alerts plus headline capture are wired early in Phases 3–4.

### Phase 1: Foundation, Schema & Closed-Candle Invariant
**Rationale:** The closed-bar invariant and the `candles` schema are the two things that cannot be retrofitted without invalidating every backtest. Nothing else should exist yet.
**Delivers:** Project skeleton (config, db, `domain/types`, migrations), `BarView.as_of()`, `upsert_closed()` with its rejection test, `exchanges`/`instruments`/`markets`/`candles` schema with the unique constraint, Docker Compose skeleton, test harness.
**Addresses:** Candle storage foundation.
**Avoids:** Pitfall 2 (partial candles), Pitfall 4 (duplicates), and phases 3/4 of Pitfall 3 (UTC-ms storage discipline established here).

### Phase 2: Historical Ingest, Screener & Cross-Exchange Validation
**Rationale:** Root dependency — everything downstream is poisoned by bad candles. Data quality must be *proven* here before any signal exists to blame.
**Delivers:** Paginated `fetch_ohlcv` backfill for 8 coins × 3 exchanges × 3 TFs, idempotent re-run (identical checksums) and `copy_records_to_table` bulk path, UTC-grid cross-exchange comparison, screener (quote volume, spread, completeness), reference-exchange decision per coin, listing/delisting metadata for the universe.
**Uses:** ccxt REST, asyncpg COPY, pandas.
**Avoids:** Pitfall 1 (partial), 3, 4, 10 (survivorship), plus rate-limit bans and symbol-rename pitfalls from the moderate table.
**Note:** The reference-exchange choice lands *here* and is frozen before Phase 4.

### Phase 3: Live Streaming, Gap Repair & Health Alerts
**Rationale:** Live data can only be trusted once gaps are handled, and an unattended system needs a real alert channel before the paper-trading clock can start. Splitting streaming from Phase 2 keeps the historical path debuggable before async complexity arrives; headline capture starts here so history accumulates well before it is needed.
**Delivers:** `watch_ohlcv_for_symbols` per exchange with close detection, reconnect with backoff+jitter, reconnect-triggered backfill, 5-minute gap sweep, `stream_state` table, ingestion heartbeat, **Telegram health alerts with dedupe/cooldown (ALERT-02, ALERT-03)**, **headline storage worker with timestamps and no scoring (OPS-03)**, kill-WS acceptance test.
**Uses:** ccxt Pro streaming (bundled), APScheduler 3.x, asyncpg, httpx (Telegram send).
**Avoids:** Pitfall 1 (fully), Pitfall 12 (partially), and Telegram rate-limit/spam pitfalls via the shared notifier.

### Phase 4: Indicators, Strategies & Signal Generation
**Rationale:** Signals need closed bars (Phase 1/3) and indicators. Rules before ML — the explainable baseline.
**Delivers:** `domain/indicators.py` (RSI, MACD, EMA/SMA, BB, volume, ATR) with hand-verified values, 2–3 strategies behind a `decide(view, state) -> Signal` protocol, `signals` table with `indicators JSONB` audit trail and the uniqueness guard, strategy versioning with params + git SHA, **signal Telegram alerts on the shared notifier with cooldown dedupe (ALERT-01)**.
**Uses:** pandas-ta-classic 0.9.0, `BarView` only (strategies never see a DB session).
**Avoids:** Anti-pattern "strategy receives a DB session"; enables the signal "why" trace later.

### Phase 5: Backtester, Walk-Forward & Audit — **the product**
**Rationale:** Cannot test a strategy that does not exist. This is the phase where the Core Value is either real or fake, and PROJECT.md already mandates an audit here.
**Delivers:** `BarView`-driven deterministic engine, next-open fills with slippage, shared `execution.py` cost model (taker 10 bps/side default, configurable), full metric suite, equity curve with buy-and-hold overlay, trade log, walk-forward with strict fold isolation and warm-up handling, immutable run log, **mandatory audit**: 5 hand-checked trades + coin-flip-loses-after-fees test + parameter plateau check.
**Avoids:** Pitfalls 5, 6, 7, 8, 9 — this phase is defined by avoiding them.
**Gate:** Do not start paper trading (Phase 8) until the audit passes. This is the phase the user's review gate is for.

### Phase 6: API, Auth & Dashboard
**Rationale:** Surfaces results, but only after there are trustworthy results to surface. Can begin in parallel with late Phase 5 once candles and signals land.
**Delivers:** FastAPI routes, single-password login with rate limiting, CORS allowlist, `POST /backtests` → job → poll; React SPA: candlestick chart + overlays + signal markers, signal history, per-strategy comparison, data-freshness badge, trust panel.
**Uses:** lightweight-charts 5.3 (v5 API), TanStack Query, zustand, react-router.
**Avoids:** The v4→v5 API traps; polling is viable at 1h cadence — defer WebSocket push.

### Phase 7: Deploy & Operations
**Rationale:** The paper-trading clock needs a deployed, backed-up system with alerts already firing. Deploying before the long test also shakes out CORS, auth and ops problems while iteration is still cheap.
**Delivers:** VPS Compose (`api`, `ingest`, `jobs`, `postgres`), Netlify SPA with Bearer JWT auth, pre-launch checklist command (missing candles, cross-exchange agreement, alerts fire, backtest matches hand-checked examples), scheduled off-VPS Postgres backups with a tested restore drill, post-reboot resilience, NTP clock-drift alert, secrets scan, retention policy.
**Avoids:** Untested backups, VPS clock drift, secret leakage, job overlap, and deploying a long-running test on an unverified stack.

### Phase 8: Paper Trading
**Rationale:** Starts only after Phase 7's checklist passes. Must reuse the *audited* execution model, never a new one. Consumes live closed bars from Phase 3; the paper page depends on Phase 6.
**Delivers:** `paper` job polling for newly closed bars, `processed_bars` unique guard for exactly-once processing, positions/cash reconstructed from DB on restart, virtual balance + reset, risk-based sizing, SL/TP, journal, daily P&L, live metrics from the shared functions, paper UI with progress toward a frozen done bar.
**Avoids:** Pitfall 11 (trade-for-trade parity test against a fixed historical window), paper-trading downtime, cherry-picked start dates, and moving the done bar mid-run (thresholds hashed at run start).

### Phase Ordering Rationale

- **Invariants first, features later.** Closed-bar enforcement and reference-exchange selection are Phase 1/2 acceptance criteria because they are load-bearing for Phase 5 and free to add early.
- **Data → streaming → signals** mirrors the real dependency chain. Streaming is split out because async reconnect/gap logic is the single most bug-prone area and deserves isolated verification.
- **Backtester before dashboard.** The dashboard is a viewer; building it earlier tempts you to make pretty charts of untrustworthy numbers. A thin CLI/JSON report suffices for reviewing Phase 5 output.
- **Deploy before the long test.** Paper trading is a 1–3 month unattended run; it needs real health/signal alerts, backups and a deployed system first. Phase 7 verifies all of that before the clock starts.
- **Paper trading last of the build phases** because it must consume the audited execution model and a deployed system. Building it earlier guarantees drift and an unmonitored test.
- **Cross-cutting anti-patterns are structural, not procedural:** `BarView` (not discipline) prevents look-ahead; shared `execution.py` (not code review) prevents cost drift; advisory locks (not care) prevent double-firing.

### Research Flags

The user's stated preference: thorough research on data/exchange, backtester and paper trading; light elsewhere.

**Needs deeper research (`/gsd-plan-phase --research-phase <N>`):**
- **Phase 2 (Data/Exchange):** HIGH priority. Binance public endpoints may be geo-restricted from Ghana/VPS — must establish reachability and a graceful-degradation order. Also verify `ccxt` pagination edge behaviour, exact rate-limit weights per exchange, symbol-rename handling (MATIC→POL), and quote-vs-base volume fields.
- **Phase 3 (Streaming, Alerts & Headlines):** HIGH priority. ccxt.pro *partial-candle push behaviour* is MEDIUM confidence in ARCHITECTURE.md — must be verified empirically with a short capture before relying on close detection. Also verify 4h/1d boundary alignment across exchanges, Telegram per-chat rate limits/cooldowns, and current free-tier terms for the chosen headline sources.
- **Phase 5 (Backtester):** HIGH priority. Metric definitions (Sharpe annualization basis, drawdown/compounding conventions), intrabar stop-vs-target rule, walk-forward warm-up accounting, and the deflated-Sharpe/trial-count approach all need concrete decisions and test fixtures.
- **Phase 8 (Paper Trading):** HIGH priority. Exactly-once processing, restart reconciliation, and the parity-test harness design are the risky parts; also confirm downtime exclusion and start-date freezing policy.

**Standard patterns (skip research-phase):**
- **Phase 1:** skeleton, schema, invariant — fully specified by ARCHITECTURE.md.
- **Phase 4:** indicators + simple rules — well-trodden; the only work is hand-verifying values.
- **Phase 6:** React/Vite/FastAPI CRUD + charts — documented; lightweight-charts v5 migration table already captured.
- **Phase 7:** Docker/Netlify/backups — operational, standard practice (MEDIUM confidence acceptable); verify backup tooling and run the restore drill rather than researching it.

## Confidence Assessment

| Area | Confidence | Notes |
|------|------------|-------|
| Stack | HIGH | Versions/licences from registries on 2026-12-05; ccxt, pandas-ta-classic, lightweight-charts, SQLAlchemy/Alembic verified via Context7. Deployment/CORS specifics are MEDIUM (standard practice, not version-verified). |
| Features | HIGH | Metric sets and go/no-go thresholds corroborated across multiple 2026 backtesting guides; competitor feature sets are MEDIUM (they shift fast). |
| Architecture | HIGH (patterns) / MEDIUM (ccxt.pro stream specifics) | Structure and data model are well-grounded; partial-candle push behaviour is explicitly flagged for empirical verification. |
| Pitfalls | HIGH (domain) / MEDIUM (numeric limits) | Look-ahead, fee drag, overfitting, survivorship are settled domain facts; exact rate-limit weights and Telegram limits need implementation-time verification. |

**Overall confidence:** HIGH

### Gaps to Address

- **Auth transport contradiction — must resolve before Phase 6.** STACK.md recommends **Bearer JWT in `Authorization`** for the Netlify→VPS cross-site call; ARCHITECTURE.md recommends a **HttpOnly `SameSite=None` cookie**. Both acknowledge cookies are blocked by Safari ITP and increasingly Chrome. Recommendation: go with Bearer JWT (STACK.md), and if a cookie is used at all, keep it session-scoped with `Secure`. Do not ship a design that has both.
- **Exchange reachability from the deployment location.** Binance may be geo-blocked; the buy/sell decision on a first-class fallback order (Bybit/OKX) must be made in Phase 2, not discovered in production.
- **ccxt.pro close-detection semantics.** Forming-candle pushes are MEDIUM confidence — capture a few minutes of data in Phase 3 before trusting the close rule.
- **Headline sources and alert limits.** Free-tier terms for CryptoPanic/RSS/CoinGecko change; verify them in Phase 3 (where headline capture now lands), and pin Telegram per-chat rate limits plus the dedupe/cooldown window with the health and signal alert paths.
- **Metric definition specifics.** Sharpe annualization basis, risk-free assumption, compounding convention, and the intrabar stop/target policy are stated as *requirements* by research but not as *formulas*. Pin them in Phase 5 with hand-computed fixtures.
- **Realtime transport for the dashboard.** WebSocket push vs REST polling is undecided; at 1h minimum cadence, polling is defensible. Decide in Phase 6, favour polling for v1.
- **TypeScript 7 maturity with `@vitejs/plugin-react`.** Pin TS 6.x if typechecking misbehaves; low risk, easy to change.
- **Unpinned dev dependencies** (`httpx`, `pytest`, `pytest-asyncio`, `ruff`) — resolve with `uv add` at setup.
- **Phase-numbering drift.** PITFALLS.md's P1–P5 labels map to this roadmap as: P1 Data → Phases 1–3; P2 Signals → Phase 4; P3 Backtester → Phase 5; P4 Dashboard → Phase 6; P5 Paper/Ops → Phases 7–8. Use the mapping, not the raw labels, when applying pitfall guidance to plans.

## Sources

### Primary (HIGH confidence)
- PyPI JSON API + npm registry + Docker Hub tags (queried 2026-12-05) — all package versions, licences, upload dates
- Context7 `/websites/ccxt` — Pro bundled/free, `watch_ohlcv` supported exchanges, `watch_ohlcv_for_symbols`, pagination, `enableRateLimit`
- Context7 `/xgboosted/pandas-ta-classic` — install requirements, indicator API
- Context7 `/tradingview/lightweight-charts` — v4→v5 migration, `addSeries`, `createSeriesMarkers`, UTCTimestamp seconds, React lifecycle
- Context7 `/websites/sqlalchemy_en`, `/websites/alembic_sqlalchemy_en`, `/websites/fastapi_tiangolo` — async engine, `alembic init -t async`, `lifespan`
- `.planning/PROJECT.md`, `docs/crypto-analytics-plan.md` — scope, Core Value, definition of done, Phase 5 audit rule

### Secondary (MEDIUM confidence)
- 2026 backtesting guides (Enliko, TrendRider, Coin Bureau, Bitsgap, LedgerMind, Backtrex) — metric ordering, PF/DD thresholds, OOS ≥70% of IS, fee-drag examples
- Vantixs (2026) — alert dedupe/cooldown and ops-alert practice
- Netlify/CORS/JWT/cookie guidance — standard practice, not version-verified

### Tertiary (LOW confidence)
- ccxt.pro partial-candle push behaviour — inferable from docs/examples but not explicitly specified; **verify empirically in Phase 3**
- Exact per-exchange rate-limit weights and Telegram per-chat limits — verify at implementation time

---
*Research completed: 2026-12-05*
*Ready for roadmap: yes*
