# Feature Research

**Domain:** Crypto analytics, signal generation & backtesting (retail/prosumer, 2026)
**Researched:** 2026-12-05
**Confidence:** HIGH (backtester metrics, dashboard, paper trading are well-documented across 2026 guides); MEDIUM (exact competitor feature sets shift fast)

## Feature Landscape

### Table Stakes — Backtester (the product's core)

Missing any of these makes results untrustworthy; users of 2026 backtesting tools assume they exist.

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| Net return **after fees & slippage** | Edge often dies at the cost line; 41 trades × 0.4% round-trip ≈ 16% drag | S | ~0.1%/side + configurable slippage; show gross AND net side-by-side |
| Max drawdown + drawdown duration | The #1 "can I live with this" metric; <20% is the informal bar | S | Track peak-to-trough and recovery length |
| Profit factor | Gross profit / gross loss; <1.2 fragile, >1.5 good, >3.0 suspicious | S | Pair with trade count — PF on 10 trades means nothing |
| Win rate **paired with avg win / avg loss** | Win rate alone is a vanity metric (90% WR can lose money) | S | Show expectancy and R:R per trade |
| Sharpe (and/or Sortino) | Return per unit risk; >1.0 target | S | Annualize honestly; state the risk-free assumption |
| Trade count / statistical significance | <100 trades = anecdote, not edge | S | Flag "insufficient sample" in UI |
| Equity curve (vs buy-and-hold overlay) | Visual truth; reveals if returns come from one lucky run | M | Overlay B&H on same axis, same period |
| Trade log (entry/exit, price, size, P&L, fee, reason) | Auditability — the anti-fake-results backbone | M | Every trade reconstructable from raw candles |
| Walk-forward / out-of-sample split | The single strongest overfitting defense | M | Train on past, test on unseen future only; report OOS metrics separately |
| Buy-and-hold baseline | "A strategy that can't beat holding isn't adding value" | S | Same coins, same window, same costs |

### Table Stakes — Signals Dashboard

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| Candlestick chart with indicator overlays | Baseline expectation (TradingView-trained users) | M | Lightweight Charts; EMA/SMA, BB, volume pane, RSI/MACD subpanes |
| Signal markers on chart (entry/exit, buy/sell/hold) | The whole point — signals must be visible in price context | M | Arrow markers + hover tooltip with strategy/reason |
| Signal history table (time, coin, TF, strategy, action, price) | Audit + replay; users want "what fired when" | M | Filter by coin/TF/strategy/date; pagination |
| Per-strategy comparison | Deciding which of 2–3 strategies to trust | M | Side-by-side metrics table + overlaid equity curves |
| Data freshness indicator | Crypto is 24/7; stale data = silent failure | S | "Last candle: 14:00 UTC (3m ago)" + red badge on gap/stall |
| Timeframe + exchange selector | 8 coins × 3 TFs × 3 exchanges is the chosen scope | S | Persist selection; show which exchange is reference vs display |
| Coin screener / ranking view | Already in PROJECT.md; expected entry point | M | Volume, spread, data completeness, mismatch flags |

### Table Stakes — Paper Trading

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| Virtual balance + reset | Fake-money proof stage; needs a clean starting point | S | Fixed starting capital; "reset run" with confirmation |
| Position sizing (1–2% risk/trade) | Risk control is a stated constraint; without it results are fantasy | M | Risk-based sizing from stop distance, not fixed notional |
| Stop-loss / take-profit on open positions | Risk rules in PROJECT.md; crypto moves fast | M | Support both; record which triggered the exit |
| Trade journal / history with notes | Learning + honesty; "why did I take this" | M | Auto-filled + optional manual note |
| Daily P&L + equity curve | Progress at a glance; matches backtest presentation | M | Daily rollup; drawdown tracking on the curve |
| Live metrics: win rate, drawdown, profit factor | PROJECT.md success criteria; must mirror backtester definitions | M | Reuse the exact metric functions from the backtester — one source of truth |
| Open positions view (unrealized P&L) | Users need "what am I in right now" | S | Mark-to-market on latest close |
| Fee deduction on simulated fills | Otherwise paper results are inflated vs backtest | S | Same fee/slippage config as backtester |

### Differentiators

| Feature | Value Proposition | Complexity | Notes |
|---------|-------------------|------------|-------|
| **Honesty-first reporting** (always show losing periods, OOS drop, insufficient-sample warnings) | Most signal products hide losses; this is the Core Value made visible | S–M | A "trust panel" — sample size, OOS vs IS ratio, cost drag — is rare and on-brand |
| Cost-sensitivity slider (fees/slippage) | Shows how thin the edge is; instantly kills fake strategies | S | Re-run metrics at 0.05/0.1/0.2% + slippage; "edge survives up to X%" |
| Walk-forward with per-window results | Granular overfitting evidence, not one blended number | M | Table of windows: IS PF vs OOS PF |
| Cross-exchange agreement flag | Data-quality moat; catches bad feeds before they poison signals | M | Already scoped — surface as a trust signal on screener |
| Champion/challenger strategy view | Compare rule strategies head-to-head on same data | M | Foundation for later ML comparison |
| Monte Carlo drawdown distribution | "Worst realistic drawdown" beyond the single historical path | M | Defer to v1.x; powerful but not required |
| Alert cooldown / dedupe + system-health channel | Prevents alert fatigue; health alerts catch silent stream death | S | Telegram doubles as ops channel (already decided) |
| Signal "why" explanation (rule trace) | Explainability — the rule fired because X crossed Y | S | Store triggering indicator values with each signal |
| Backtest-vs-paper drift tracker | Flags when live paper results diverge from backtest expectation | M | v1.x; the real "is it working" check |

### Anti-Features (deliberately NOT in v1)

| Feature | Why Requested | Why Problematic | Alternative |
|---------|---------------|-----------------|-------------|
| Social feed / community / copy-trading | Engagement, growth | Moderation, legal exposure, distracts from proving an edge; needs real users | Single-user tool; add only post-PMF |
| Auto-execution (live orders w/ API keys) | "Set and forget" | Real-money risk; needs trade-only keys + proven paper results; regulatory weight | Paper trading first; v3 only after edge proven |
| News **sentiment scoring** | Feels like an edge | Noisy, often lags price; adds a fake signal to v1 | Store headlines now (already scoped), score in v2 only if backtest proves it |
| Mobile app (native) | "I trade on my phone" | Doubles surface area; responsive web + Telegram alerts cover it | Responsive React + Telegram push |
| Real-time order book / tick trades | "Pro" feel | Huge data volume, no proven benefit for 1h+ strategies | Closed-candle streaming only |
| ML model / auto-retraining | Hype, "AI" | Overfits without an honest rule baseline; premature | Rule-based first (already decided) |
| Parameter auto-optimizer / "find best settings" | One-click alpha | The #1 overfitting machine; produces beautiful fake results | Manual, documented params; walk-forward only |
| Dozens of indicators / indicator marketplace | Feature-count marketing | Noise, maintenance, no proven edge | Curated 6 (RSI, MACD, EMA/SMA, BB, volume, ATR) |
| Multi-user accounts / billing | Monetization | Not needed to validate; auth rewrite risk | Single shared password; API/worker split keeps door open |
| Arbitrage / cross-exchange execution | "Free money" | Needs execution + capital + latency infra | Read-only cross-exchange *validation* only |
| Guaranteed-accuracy / profit claims | Marketing | Legally and ethically unacceptable | Explicit "not financial advice" + losing periods shown |

## Feature Dependencies

```
Candle ingestion (historical + live)
    └──requires──> Indicators
                       └──requires──> Rule strategies (signals)
                                          ├──requires──> Backtester
                                          │                  └──requires──> Walk-forward
                                          │                  └──requires──> Buy-and-hold baseline
                                          ├──requires──> Signal history storage
                                          │                  └──requires──> Dashboard (markers, history)
                                          └──requires──> Paper-trading engine
                                                             └──requires──> Live metric parity w/ backtester
                                                                                └──requires──> Telegram alerts

Backtester ──enhances──> Paper trading (shared metric functions + cost model)
Dashboard ──enhances──> Paper trading (positions, P&L, journal UI)
Cross-exchange agreement ──enhances──> Screener / trust panel
Alert cooldown ──enhances──> Telegram bot (prevents fatigue)
Backtest-vs-paper drift ──requires──> Backtester + Paper trading (both exist)
Monte Carlo ──enhances──> Backtester (post-v1)
```

### Dependency Notes
- **Everything requires clean candles.** Data ingestion is the root; gaps/dupes poison every downstream metric.
- **Backtester and paper trading MUST share metric + cost functions.** Divergent definitions (two "profit factors") is a trust-killer and a common bug.
- **Walk-forward requires a strict time-split harness** — build it into the backtester, not bolted on later (look-ahead bias creeps in otherwise).
- **Dashboard depends on signal history being persisted**, not recomputed on read — store signals at emission time with triggering indicator values (enables the "why" trace).
- **Sentiment scoring conflicts with v1 scope** — deliberately excluded; headlines stored only.

## MVP Definition

### Launch With (v1)
- [ ] Historical + live candle ingestion w/ gap repair — root dependency
- [ ] Indicators (6) — input to strategies
- [ ] 2–3 rule strategies emitting buy/sell/hold with stored reason — the product
- [ ] Fee/slippage-aware backtester: net return, max DD (+duration), profit factor, Sharpe, win rate + avg win/loss, expectancy, trade count, equity curve, trade log — the trust core
- [ ] Walk-forward / OOS split + buy-and-hold baseline — the anti-fake-results pair
- [ ] React dashboard: chart + overlays + signal markers, signal history, per-strategy comparison, freshness badge — usability
- [ ] Single-password session — access control
- [ ] Paper trading: virtual balance, risk-based sizing, SL/TP, journal, daily P&L, equity curve, live metrics (shared w/ backtester) — the proof stage
- [ ] Telegram signal + system-health alerts — delivery + ops
- [ ] Headline storage (no scoring) — preserves history for v2
- [ ] Docker Compose + VPS/Netlify deploy — shippability

### Add After Validation (v1.x)
- [ ] Cost-sensitivity slider / "edge survives up to X% costs" — after backtester proven
- [ ] Walk-forward per-window table — once multi-window runs exist
- [ ] Backtest-vs-paper drift tracker — needs both systems running
- [ ] Monte Carlo drawdown distribution — trust upgrade once core metrics stable
- [ ] Signal "why" rule-trace UI — after reason storage lands
- [ ] Screener ranking polish / Phase-2 coin onboarding flow — after launch set proven

### Future Consideration (v2+)
- [ ] News sentiment scoring — only if backtest shows improvement OOS
- [ ] ML model + champion/challenger retraining — after rules prove an edge
- [ ] Accounts / billing / premium tier — after paper trading proves an edge
- [ ] Auto-execution (trade-only keys) — v3, highest risk, last
- [ ] Social/copy-trading, native mobile — post-PMF, if ever

## Feature Prioritization Matrix

| Feature | User Value | Impl. Cost | Priority |
|---------|-----------|-----------|----------|
| Candle ingestion + gap repair | HIGH | MEDIUM | P1 |
| Indicators + rule signals | HIGH | MEDIUM | P1 |
| Backtester core metrics + costs | HIGH | MEDIUM | P1 |
| Walk-forward + B&H baseline | HIGH | MEDIUM | P1 |
| Dashboard chart + markers + history | HIGH | MEDIUM | P1 |
| Paper trading engine + shared metrics | HIGH | HIGH | P1 |
| Telegram alerts (signal + health) | HIGH | LOW | P1 |
| Single-password access | MEDIUM | LOW | P1 |
| Headline storage | LOW | LOW | P1 (cheap, preserves history) |
| Cost-sensitivity slider | HIGH | LOW | P2 |
| Walk-forward per-window table | MEDIUM | LOW | P2 |
| Backtest-vs-paper drift tracker | HIGH | MEDIUM | P2 |
| Monte Carlo drawdown | MEDIUM | MEDIUM | P2 |
| Signal "why" trace UI | MEDIUM | LOW | P2 |
| Sentiment scoring | MEDIUM | HIGH | P3 |
| ML + retraining | MEDIUM | HIGH | P3 |
| Accounts/billing | MEDIUM | HIGH | P3 |
| Auto-execution | LOW (risk) | HIGH | P3 (v3) |

## Competitor Feature Analysis

| Feature | TradingView | 3Commas / Bitsgap | CryptoQuant / Glassnode | Our Approach |
|---------|-------------|-------------------|--------------------------|--------------|
| Backtesting | Pine + strategy tester (basic costs) | Strategy backtest w/ fees | Limited / indicator-based | Fee+slippage-aware, walk-forward, B&H baseline — honesty-first |
| Signal delivery | Server-side alerts, webhooks | Bot alerts + execution | Data alerts | Telegram signal + health, dedupe/cooldown |
| Paper trading | Basic paper trading | Demo accounts | N/A | Native, shares metric/cost code with backtester |
| Charting | Best-in-class | Decent | Minimal | Lightweight Charts + our overlays/markers |
| Cost realism | Manual config | Configurable | N/A | Explicit, visible, sensitivity slider |
| Trust signals | N/A | Rarely shows losses | Data-focused | Losing periods + OOS + sample-size warnings surfaced |

**Positioning:** compete on *trustworthiness of results*, not feature count. The differentiator is showing the user when a strategy is bad — the opposite of most signal products.

## Sources

- Enliko, "How to Backtest Crypto Trading Strategies (2026 Guide)" — metrics ordering, PF/DD targets
- TrendRider, "How to Backtest a Crypto Trading Strategy: Complete Guide 2026" — go/no-go thresholds, OOS ≥70% of IS
- Coin Bureau, "How to Backtest a Crypto Strategy in 2026" — metric set, benchmark, losing streaks
- Bitsgap, "How to Read Crypto Backtest Results Like a Pro (2026)" — 8-point checklist, slippage bands
- LedgerMind, "Backtesting Crypto Trading Strategies: The Complete 2026 Guide" — fee drag example, Calmar
- Backtrex, "Crypto trading edge backtesting" — OOS trade-count bars, walk-forward
- Vantixs, "Crypto Trading Bot Alerts: Rules That Work (2026)" — alert dedupe/cooldown, ops alerts
- TradingView / RTX5 alert feature comparisons (2026) — server-side alerts, charting baseline
- Project docs: `.planning/PROJECT.md`, `docs/crypto-analytics-plan.md`

---
*Feature research for: crypto analytics & signals platform*
*Researched: 2026-12-05*
