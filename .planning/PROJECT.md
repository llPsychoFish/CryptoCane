# CryptoCane

## What This Is

A personal crypto analytics and signals platform. It pulls historical and live market data for major pairs from Binance, Bybit and OKX, computes indicators, generates rule-based buy/sell/hold signals, and proves them with a fee- and slippage-aware backtester, a dashboard, Telegram alerts, and live paper trading. Built for one user first, but structured as API + workers + Postgres so accounts and billing can be added later without a rewrite.

## Core Value

The backtester must tell the truth. Signals are only worth anything if they survive realistic fees, slippage, out-of-sample (walk-forward) testing, and a buy-and-hold comparison — impressive-looking backtests that fail live are the failure mode this project exists to prevent.

## Business Context

- **Customer**: The builder first. Later, paying retail crypto traders via subscription — only after paper trading proves an edge.
- **Revenue model**: Subscription to dashboard/backtester/alerts, then a premium tier (more pairs, strategies, faster alerts), then possible white-label for trading communities.
- **Success metric**: Positive return after fees that beats buy-and-hold over 100+ paper trades, with max drawdown under 15%.
- **Strategy notes**: `docs/crypto-analytics-plan.md`

## Requirements

### Validated

<!-- Shipped and confirmed valuable. -->

- [x] Local foundation: three-role PostgreSQL with the final `exchanges` / `instruments` / `markets` / `candles` schema created only through Alembic, a single `upsert_closed` closed-bar write gate, and all four Compose services (`api`, `ingest`, `jobs`, `postgres`) booting healthy in one command — *Validated in Phase 1: Foundation, Schema & Closed-Candle Invariant* (DATA-02, OPS-01, OPS-04)
- [x] Historical data proven trustworthy: idempotent backfill of the launch set across Binance/Bybit/OKX at 1h/4h/1d through `upsert_closed` only (zero duplicates, zero forming bars); a six-rule screener that freezes one reference exchange per coin and the screening thresholds/universe in committed config measured from stored data; and a cross-exchange comparison report (bps tolerances with third-exchange tiebreak suspects, gaps never counted as disagreements) with perturbation/calm/gap acceptance tests and a repeatable real-data calm gate (`compare --check-calm`) — *Validated in Phase 2: Historical Ingest, Screener & Cross-Exchange Validation* (DATA-01, DATA-03, DATA-04, DATA-05, DATA-06)

### Active

<!-- Current scope. Building toward these. -->

- [ ] Store candles in PostgreSQL, cleaning gaps and duplicates (live gap repair lands in Phase 3)
- [ ] Stream live candles over WebSockets with auto-reconnect, saving every closed candle and backfilling gaps after disconnects
- [ ] Compute indicators: RSI, MACD, EMA/SMA, Bollinger Bands, volume, ATR
- [ ] Implement 2-3 rule strategies (EMA crossover, RSI reversal, breakout) that emit buy/sell/hold signals
- [ ] Backtest on history with fees (~0.1% per trade) and slippage
- [ ] Report win rate, total return, max drawdown, Sharpe ratio and profit factor
- [ ] Walk-forward testing: train on past, test on unseen future data only
- [ ] Buy-and-hold baseline comparison over the same period and coins
- [ ] React dashboard with price charts, indicator overlays, signal markers and a strategy results page
- [ ] Protect the dashboard with a single shared password/session
- [ ] Paper-trading tracker running live signals with fake money, tracking win rate, drawdown, profit factor and trade history
- [ ] Telegram bot for signal alerts and system-health alerts (stream down, gaps, stalled jobs)
- [ ] Store crypto news headlines with timestamps in the background (no sentiment scoring in v1)
- [ ] Local development via Docker Compose (backend, workers, Postgres); deploy backend + workers + Postgres to a VPS and the dashboard to Netlify

### Out of Scope

<!-- Explicit boundaries. Includes reasoning to prevent re-adding. -->

- News sentiment scoring — deferred to v2; headlines are stored now so the history exists when scoring is added
- ML model and automatic retraining — added only after the rule-based system proves an edge out-of-sample
- User accounts, subscriptions and billing — v1 is a personal, single-password tool
- Auto-trading with exchange API keys (v3) — high risk; requires trade-only keys and proven paper results before consideration
- 15-minute and shorter candles — more noise and data volume for no proven benefit
- Stablecoin pairs (USDT/USDC) as analysis targets — pegged, nothing to predict
- Holding or moving user funds — the tool only reads market data
- Promising profit or "guaranteed" accuracy — legally and ethically unacceptable

## Context

The full product reasoning lives in `docs/crypto-analytics-plan.md`. Key context carried forward:

- **Market reality**: no tool is 100% accurate; a good outcome is a small, consistent edge that survives costs. Most signal bots die at the fee/slippage line, which is why the backtester is the product's most important component.
- **Launch set (8 coins, all vs USDT)**: BTC, ETH, SOL, XRP, BNB, DOGE, ADA, TRX. Phase 2 candidates (LINK, LTC, AVAX, SUI, TON) were screened in Phase 2 and all four measured candidates were rejected; TON was retired unlisted (series ended 2026-06-30 after the GRAM rename). DOGE/TRX/ADA sit on `watch` (included but flagged) — later phases must never hide them.
- **Coin selection rules**: at least 1 year of clean candles, listed on at least two of the three exchanges, enough volume to trade, and passes backtest + paper trading before live signals.
- **Data sources**: public endpoints only via `ccxt` (no API keys), unified `BTC/USDT` symbols. Prices differ slightly between exchanges; pick one reference exchange per coin for signal generation and show signals for the user's chosen exchange.
- **Exchange risk note**: Binance had a reported security incident in October 2026. The tool never asks users to trust an exchange with funds; it only reads data.
- **Honesty constraints**: show losing periods in results, keep a clear "not financial advice" disclaimer, and check Ghana (Bank of Ghana, SEC Ghana) and user-country rules before charging anyone.
- **Fake-result traps to design against**: overfitting, look-ahead bias, ignoring fees, small samples.

## Constraints

- **Tech stack**: Python + FastAPI backend; `ccxt` for exchange data; pandas/numpy/pandas-ta for analysis; PostgreSQL for storage; React SPA (Vite) + TradingView Lightweight Charts for the dashboard; scheduled workers for streaming, signals and gap repair.
- **Hosting**: built locally first with Docker Compose; production target is a VPS (backend, workers, Postgres) with the dashboard on Netlify.
- **Market scope**: 8 launch coins × 3 exchanges × 3 timeframes (1h/4h/1d). Expansion only through the documented coin-admission rules.
- **Cost realism**: backtests and paper results must include ~0.1% per-trade fees plus slippage.
- **Risk controls**: stop-losses and 1-2% of capital risked per trade; pause signals during extreme market spikes.
- **No custody**: read-only market data; never handle user funds or require withdrawal permissions.
- **Definition of done for v1**: 100+ paper trades, positive after fees *and* better than buy-and-hold, max drawdown under 15%, results holding in both rising and falling markets, plus a pre-launch pipeline checklist (no missing candles, exchanges agree, alerts fire, backtester matches hand-calculated examples).
- **Backtester audit (mandatory, Phase 5)**: hand-check 5 trades from raw candles including fees; run the backtester with coin-flip signals and confirm it loses slightly after fees; confirm each phase leaves automated tests behind.

## Key Decisions

<!-- Decisions that constrain future work. Add throughout project lifecycle. -->

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Binance + Bybit + OKX from day one via `ccxt` | One interface, free public data, cross-exchange validation built in | — Pending |
| 8 launch coins vs USDT; Phase 2 list screened only | Liquidity and clean history matter more than coin count; every coin must pass the backtester | — Pending |
| 1h / 4h / 1d timeframes | Matches the plan; less noise and cheaper to test than 15m | — Pending |
| Rule-based signals before ML | Rules are explainable and give the ML model an honest baseline to beat | — Pending |
| React SPA (Vite) instead of Next.js | Lightweight client-only dashboard behind FastAPI; simpler deploy to Netlify | — Pending |
| Single shared password instead of accounts | v1 is personal; full auth is deferred until there are real users | — Pending |
| Telegram for alerts | Free, reliable from a VPS, doubles as a system-health channel | — Pending |
| VPS + Netlify hosting, Docker Compose locally | Cheap, portable, and keeps production close to dev | — Pending |
| News headlines stored now, sentiment deferred to v2 | Preserves history without adding a noisy signal to v1 | — Pending |
| Paper trading gates any monetization | Prove the edge with fake money before charging anyone | — Pending |
| Buy-and-hold baseline in every backtest | A strategy that can't beat holding isn't adding value | — Pending |
| YOLO execution with a mandatory review gate at every phase boundary | Low real-world risk (no real money), but inflated backtest results are invisible on skim; gate Phase 5 especially | — Pending |
| Research and plan-check effort scaled by phase | Data/exchange, backtester and paper-trading phases are where memory-based API and methodology errors cost most; rules and dashboard phases are cheap to fix | — Pending |
| Private git repo; no secrets in `.planning/` | Strategy rules, thresholds and results are the edge; tokens/passwords belong in a gitignored `.env` | — Pending |
| `ccxt==4.5.94` exact pin (14-day PyPI quarantine) | A newly added package needs age on PyPI before it enters the trusted build; 4.5.95+ deliberately skipped | — Validated Phase 2 |
| Historical backfill writes per-row through `upsert_closed` only — no INSERT/COPY/staging | Keeps the Phase 1 guarantee that no runtime role can write `candles` directly; page transactions with row fallback | — Validated Phase 2 |
| Reference exchanges, thresholds and universe frozen in committed strict config (hash-fingerprinted); no command writes config | Measured values are committed deliberately and stamped into every report; a mis-typed value fails loudly at load/boot | — Validated Phase 2 |
| Admission = six documented rules incl. `fresh<=3d`; failing launch coin is `watch` (kept, flagged), failing candidate is `rejected` | Ranking the launch set by its own p25/p75 floors guarantees some launch coins miss by construction — that is a ranking, not a verdict | — Validated Phase 2 |
| D-10(b) calm gate amended to calibration-implied bar rate × 2, armed only where compared bars ≥ 1,000 | A bar flags on the union of four per-field tolerances calibrated at different rates, so the implied bar rate is ~0.9–1.1%, not <0.1%; tolerances themselves never changed | — Validated Phase 2 |

## Evolution

This document evolves at phase transitions and milestone boundaries.

**After each phase transition** (via `/gsd-transition`):
1. Requirements invalidated? → Move to Out of Scope with reason
2. Requirements validated? → Move to Validated with phase reference
3. New requirements emerged? → Add to Active
4. Decisions to log? → Add to Key Decisions
5. "What This Is" still accurate? → Update if drifted

**After each milestone** (via `/gsd-complete-milestone`):
1. Full review of all sections
2. Core Value check — still the right priority?
3. Audit Out of Scope — reasons still valid?
4. Update Context with current state

---
*Last updated: 2026-12-14 after Phase 2 completion*
