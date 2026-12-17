# Requirements: CryptoCane

**Defined:** 2026-12-05
**Core Value:** The backtester must tell the truth — signals must survive realistic fees, slippage, walk-forward testing and a buy-and-hold comparison.

## v1 Requirements

Requirements for the initial personal release. Each maps to exactly one roadmap phase.

### Data Pipeline

- [x] **DATA-01**: User can backfill historical 1h/4h/1d candles for the 8 launch coins (BTC, ETH, SOL, XRP, BNB, DOGE, ADA, TRX) from Binance, Bybit and OKX
- [x] **DATA-02**: System never stores an unclosed candle; a single `upsert_closed` writer rejects any bar whose close time is in the future
- [x] **DATA-03**: User can re-run a backfill idempotently and get identical stored data with no duplicates
- [x] **DATA-04**: User can view a screener ranking the launch set and Phase 2 candidates by volume, spread and data completeness
- [x] **DATA-05**: System flags coins where candles disagree materially across exchanges
- [x] **DATA-06**: System records one frozen reference exchange per coin and uses it for signal generation
- [x] **DATA-07**: System streams live closed candles for all supported pairs with automatic reconnect and backoff
- [x] **DATA-08**: System repairs candle gaps after every reconnect and through a periodic sweep
- [x] **DATA-09**: User can see ingestion health (last closed candle per stream) and receives an alert when a stream stops producing data

### Indicators & Signals

- [ ] **SIGNAL-01**: System computes RSI, MACD, EMA/SMA, Bollinger Bands, volume and ATR from closed candles only
- [ ] **SIGNAL-02**: User can run EMA-crossover, RSI-reversal and breakout strategies that emit buy/sell/hold signals
- [ ] **SIGNAL-03**: Every signal stores the indicator values and rule trace that produced it
- [ ] **SIGNAL-04**: Every signal records its strategy version (parameters + code revision)

### Backtesting

- [ ] **BACK-01**: Backtester applies taker fees (~0.1% per side) and slippage to every simulated trade
- [ ] **BACK-02**: Backtester fills at the next candle open after a signal and never fills on the signal bar itself
- [ ] **BACK-03**: Backtest report shows net return, max drawdown and duration, profit factor, Sharpe/Sortino, win rate with average win/loss, expectancy and trade count
- [ ] **BACK-04**: Backtest output includes an equity curve with a buy-and-hold overlay and a full trade log
- [ ] **BACK-05**: User can run walk-forward tests with strict in-sample/out-of-sample fold isolation and correct warm-up accounting
- [ ] **BACK-06**: User can run a coin-flip/random-signal backtest and see it lose slightly after fees (system-validation check)
- [ ] **BACK-07**: User can hand-reconstruct any backtested trade from raw candles using the trade log's timestamps, prices and fees
- [ ] **BACK-08**: Backtest runs are deterministic and immutable, recording parameters, data range and code revision
- [ ] **BACK-09**: Backtester supports the same 1-2% risk-based position sizing and stop-loss/take-profit rules as paper trading

### Dashboard

- [ ] **UI-01**: User can view candlestick charts with indicator overlays and entry/exit signal markers
- [ ] **UI-02**: User can browse and filter signal history by coin, strategy and timeframe
- [ ] **UI-03**: User can compare strategy results side by side
- [ ] **UI-04**: User can see a data-freshness badge for each pair
- [ ] **UI-05**: User can see a trust panel showing out-of-sample vs in-sample performance, sample size and cost drag
- [ ] **UI-06**: User can start a backtest from the dashboard and poll its result
- [ ] **UI-07**: User can view a paper-trading page with virtual balance, open positions, trade journal, equity curve against buy-and-hold, and progress toward the done bar (trade count, drawdown)

### Access

- [ ] **AUTH-01**: Dashboard requires a single shared password and keeps the session across browser refresh
- [ ] **AUTH-02**: API rejects unauthenticated requests and rate-limits login attempts

### Alerts

- [ ] **ALERT-01**: User receives Telegram alerts for new signals
- [ ] **ALERT-02**: User receives Telegram system-health alerts (stream down, gap detected, stalled job)
- [x] **ALERT-03**: Alerts are deduplicated with a cooldown so repeated signals do not spam

### Paper Trading

- [ ] **PAPER-01**: System executes live signals with virtual funds using the same execution and cost code as the backtester
- [ ] **PAPER-02**: Paper trades are processed exactly once per closed candle and survive process restarts
- [ ] **PAPER-03**: User can configure 1-2% risk-based position sizing and stop-loss/take-profit levels
- [ ] **PAPER-04**: User can view virtual balance, open positions, trade journal, daily P&L and equity curve
- [ ] **PAPER-05**: Paper metrics (win rate, drawdown, profit factor) are computed by the same functions as the backtester
- [ ] **PAPER-06**: System verifies paper-vs-backtest trade-for-trade parity on a fixed historical window
- [ ] **PAPER-07**: Paper trading is evaluated against a fixed done bar: 100+ closed trades, net return positive and better than buy-and-hold after fees, max drawdown under 15%, and positive results in both rising and falling market periods. Thresholds live in a config file fixed before the test starts and cannot be edited during it

### Operations

- [x] **OPS-01**: Project runs locally via Docker Compose with `api`, `ingest`, `jobs` and `postgres` services
- [ ] **OPS-02**: Backend, workers and Postgres deploy to a VPS, and the dashboard deploys to Netlify
- [ ] **OPS-03**: System stores crypto news headlines with timestamps in the background (no sentiment scoring in v1)
- [x] **OPS-04**: All secrets live in a gitignored `.env`; the repository stays private
- [ ] **OPS-05**: A runnable pre-launch checklist covers no missing candles, cross-exchange agreement, alerts firing, and hand-verified backtest results
- [ ] **OPS-06**: Database is backed up on a schedule to storage off the VPS, with a tested restore procedure

## v2 Requirements

Deferred to a future release. Tracked, not in the current roadmap.

### News & Sentiment

- **NEWS-01**: Score headlines with a sentiment model per coin per hour
- **NEWS-02**: Show a news panel on the dashboard
- **NEWS-03**: Backtest with and without sentiment; keep it only if it improves out-of-sample results

### Machine Learning

- **ML-01**: Train a model on indicators, returns, volatility and volume to predict price direction over N candles
- **ML-02**: Compare ML against the rule baseline; keep only if it clearly wins out-of-sample
- **ML-03**: Scheduled retraining with champion/challenger evaluation and saved model versions
- **ML-04**: Drift monitor that pauses signals when live accuracy drops

### Accounts & Billing

- **BILL-01**: User accounts and sessions for multiple users
- **BILL-02**: Subscription billing (Paystack or Flutterwave for Ghana, Stripe internationally)
- **BILL-03**: Premium tier with more pairs, strategies and faster alerts

### Expansion

- **EXP-01**: Add LINK, LTC, AVAX, SUI and TON after each passes the backtester
- **EXP-02**: 15-minute candles
- **EXP-03**: WebSocket push for the dashboard instead of polling
- **EXP-04**: Auto-execution via trade-only exchange API keys (v3, high risk)

## Out of Scope

Explicitly excluded. Documented to prevent scope creep.

| Feature | Reason |
|---------|--------|
| Holding or moving user funds | The tool only reads public market data; custody is a regulatory and security liability |
| Profit guarantees or "guaranteed accuracy" claims | Illegal/misleading; results are shown honestly including losing periods |
| Social, copy-trading or leaderboard features | Not core to proving an edge; invites regulatory and trust problems |
| Order-book streaming | Adds data volume and complexity with no proven benefit for 1h+ strategies |
| Parameter auto-optimizers | The fastest route to overfitting; parameters must be pre-registered and plateau-tested |
| Native mobile app | Web-first dashboard is sufficient for a single user |
| Stablecoin pairs as analysis targets | Pegged assets have nothing to predict |
| Sentiment scoring in v1 | Deferred to v2; headlines are stored now so history exists later |

## Traceability

Which phases cover which requirements. Updated at roadmap creation (2026-12-05).

| Requirement | Phase | Status |
|-------------|-------|--------|
| DATA-01 | Phase 2 | Complete |
| DATA-02 | Phase 1 | Complete |
| DATA-03 | Phase 2 | Complete |
| DATA-04 | Phase 2 | Complete |
| DATA-05 | Phase 2 | Complete |
| DATA-06 | Phase 2 | Complete |
| DATA-07 | Phase 3 | Complete |
| DATA-08 | Phase 3 | Complete |
| DATA-09 | Phase 3 | Complete |
| SIGNAL-01 | Phase 4 | Pending |
| SIGNAL-02 | Phase 4 | Pending |
| SIGNAL-03 | Phase 4 | Pending |
| SIGNAL-04 | Phase 4 | Pending |
| BACK-01 | Phase 5 | Pending |
| BACK-02 | Phase 5 | Pending |
| BACK-03 | Phase 5 | Pending |
| BACK-04 | Phase 5 | Pending |
| BACK-05 | Phase 5 | Pending |
| BACK-06 | Phase 5 | Pending |
| BACK-07 | Phase 5 | Pending |
| BACK-08 | Phase 5 | Pending |
| BACK-09 | Phase 5 | Pending |
| UI-01 | Phase 6 | Pending |
| UI-02 | Phase 6 | Pending |
| UI-03 | Phase 6 | Pending |
| UI-04 | Phase 6 | Pending |
| UI-05 | Phase 6 | Pending |
| UI-06 | Phase 6 | Pending |
| UI-07 | Phase 8 | Pending |
| AUTH-01 | Phase 6 | Pending |
| AUTH-02 | Phase 6 | Pending |
| ALERT-01 | Phase 4 | Pending |
| ALERT-02 | Phase 3 | Pending |
| ALERT-03 | Phase 3 | Complete |
| PAPER-01 | Phase 8 | Pending |
| PAPER-02 | Phase 8 | Pending |
| PAPER-03 | Phase 8 | Pending |
| PAPER-04 | Phase 8 | Pending |
| PAPER-05 | Phase 8 | Pending |
| PAPER-06 | Phase 8 | Pending |
| PAPER-07 | Phase 8 | Pending |
| OPS-01 | Phase 1 | Complete |
| OPS-02 | Phase 7 | Pending |
| OPS-03 | Phase 3 | Pending |
| OPS-04 | Phase 1 | Complete |
| OPS-05 | Phase 7 | Pending |
| OPS-06 | Phase 7 | Pending |

**Coverage:**

- v1 requirements: 47 total (the earlier "39" figure was stale — 47 requirement IDs are listed above)
- Mapped to phases: 47
- Unmapped: 0 ✓
- Orphans / duplicates: none

**Per-phase counts:** Phase 1 = 3, Phase 2 = 5, Phase 3 = 6, Phase 4 = 5, Phase 5 = 9, Phase 6 = 8, Phase 7 = 3, Phase 8 = 8.

## Delivery Approach

Horizontal layers in dependency order, with a visible artifact at the end of every phase (CLI report or simple page), not just code. After the backtester phase, a thin end-to-end smoke test runs one coin and one strategy from stored data through to a backtest result.

---
*Requirements defined: 2026-12-05*
*Last updated: 2026-12-05 after initial definition*
