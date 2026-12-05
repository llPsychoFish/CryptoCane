# Pitfalls Research

**Domain:** Crypto market-data ingestion + indicator signals + fee-aware backtesting + paper trading
**Researched:** 2026-12-05
**Confidence:** HIGH (domain fundamentals), MEDIUM (exact exchange/API limits — verify at implementation)

> Scope note: phase numbers follow the plan — **P1 Data**, **P2 Indicators/Signals**, **P3 Backtester**, **P4 Dashboard**, **P5 Paper Trading / Ops**. Each pitfall lists a warning sign and a concrete check.

---

## Critical Pitfalls

### Pitfall 1: WebSocket reconnect gaps (silent missing candles)

**What goes wrong:** The stream drops, reconnects, and resumes at "now" — every candle that closed during the outage is never stored. Indicators then compute on a broken series and signals fire on wrong values.
**Why it happens:** Reconnect logic re-subscribes but does not diff stored candles against the exchange's REST history.
**How to avoid:** On every reconnect (and on a scheduled sweep), fetch REST candles for `[last_stored_open_time, now]` and upsert the missing window. Make ingestion idempotent with a unique key `(exchange, symbol, timeframe, open_time)`.
**Warning signs:** Daily candle count < expected; gaps where `open_time[n] - open_time[n-1] != timeframe`; indicators "jump" after a restart.
**Check:** Kill the WS for 2h, restart, assert the gap backfills and candle count matches expected. Add a gap-detector job that alerts via Telegram.
**Phase:** P1 (must be a Phase-1 acceptance test, not a later fix).

---

### Pitfall 2: Partial / unclosed candles used as if closed (look-ahead bias at the source)

**What goes wrong:** The last candle from a REST fetch or WS update is still forming. Using it as a closed candle means the signal "knows" the close before it happened, and the backtest fills at a price that did not exist yet.
**Why it happens:** REST returns the in-progress candle as the final row; WS pushes intermediate updates; code forgets to filter.
**How to avoid:** Only persist/act on candles where `open_time + timeframe <= now`. Drop the trailing candle from every REST response. Store `is_closed` or infer it; the signal engine must read only closed candles.
**Warning signs:** Signal fires mid-candle; backtest fill price equals the signal candle's close; results degrade the moment you enforce closed-only.
**Check:** Assert the last row of any fetch has `open_time + timeframe <= now` before it enters the DB/engine.
**Phase:** P1 (ingestion) + enforced in P2/P3.

---

### Pitfall 3: Candle-boundary and timezone drift between exchanges

**What goes wrong:** 1h boundaries usually align, but 4h and 1d boundaries do **not** always — exchanges differ on daily close (UTC vs local) and 4h anchoring. Mixing series, or comparing across exchanges without normalizing, produces false "disagreement" flags and misaligned joins.
**Why it happens:** Assuming all exchanges share candle anchors; storing naive/local datetimes.
**How to avoid:** Store `open_time` as UTC integer milliseconds (what `ccxt` returns). Pick **one reference exchange per coin** for signal generation. Normalize/aggregate cross-exchange comparisons to a common UTC grid before diffing. Never `JOIN` candles across exchanges on a naive date.
**Warning signs:** Candles offset by exactly 4h/1d; cross-exchange diff spikes at day boundaries only; duplicate-looking rows.
**Check:** Unit test that a known timestamp maps to the expected UTC boundary; cross-exchange comparison uses an explicit UTC grid.
**Phase:** P1.

---

### Pitfall 4: Duplicate candles inflating volume/indicators

**What goes wrong:** Backfill + live stream both write the same candle; volume doubles, EMA/RSI distort.
**Why it happens:** No unique constraint; upsert keyed on wrong columns; re-running a backfill.
**How to avoid:** Unique constraint on `(exchange, symbol, timeframe, open_time)`; `INSERT ... ON CONFLICT DO UPDATE`. Backfills are replay-safe.
**Warning signs:** Row counts exceed expected; volume spikes on specific candles; re-running ingestion changes results.
**Check:** Run ingestion twice; row count and checksums must be identical.
**Phase:** P1.

---

### Pitfall 5: Look-ahead bias in the backtester (signal at close, fill at close)

**What goes wrong:** The strategy computes a signal using candle *t*'s close and fills at candle *t*'s close — a price you could not have traded on. Equity curve looks smooth and unrealistically good.
**Why it happens:** The natural loop "compute indicator → act on same bar" hides the one-bar delay.
**How to avoid:** Signal at close of *t*, **fill at open of *t+1** (plus slippage). Indicators may only use data `<= t`. Document the execution model in one place and share it with paper trading.
**Warning signs:** Fill price == signal-bar close; suspiciously smooth equity; win rate far above live/paper results.
**Check:** Hand-verify 5 trades from raw candles (Phase 3 audit rule); assert fill timestamp > signal timestamp.
**Phase:** P3 (mandatory audit).

---

### Pitfall 6: Ignoring fees and slippage (the "fee/slippage line")

**What goes wrong:** A 55% win rate loses money after ~0.1% taker per side (~0.2% round trip) plus slippage. Most signal bots die exactly here.
**Why it happens:** Backtest defaults to zero cost; or counts fee once per trade, not per side; or assumes maker fills.
**How to avoid:** Configurable cost model: default **taker 0.1% per side**, plus a slippage bps assumption (stress-test 5–20 bps for alts). Apply cost on entry and exit. Report gross vs net.
**Warning signs:** Net ≈ gross; strategy profitable only at 0 fees; results flip negative when slippage added.
**Check:** Coin-flip signal test must lose **slightly after fees** (Phase 3 audit). If it breaks even or gains, costs are mis-modeled.
**Phase:** P3.

---

### Pitfall 7: Overfitting via parameter sweeps + multiple testing

**What goes wrong:** Grid-searching EMA lengths / RSI thresholds on full history picks the luckiest combo; reporting only the winner is p-hacking. With enough trials, something always looks good.
**Why it happens:** Sweeps are easy and the "best" row is seductive.
**How to avoid:** Pre-register a small parameter set; tune only on train folds; report **out-of-sample** only. Count and log every trial; prefer deflated Sharpe / Bonferroni-style correction. Treat a strategy that only wins on the sweep's best cell as rejected.
**Warning signs:** One param cell much better than neighbors (spike, not plateau); OOS collapses vs in-sample; results change every re-run of the sweep.
**Check:** Require a parameter **plateau** (neighbors also positive), not a spike. Log trial count in results.
**Phase:** P3.

---

### Pitfall 8: Tuning and evaluation on the same period (and data snooping via repeated backtests)

**What goes wrong:** Same data used to choose params and to report performance → optimistic, meaningless numbers. Re-running the backtest until it "looks right" leaks the test set into decisions.
**Why it happens:** One dataset, no holdout discipline; iterative tweaking without logging.
**How to avoid:** Strict train/test split; a **held-out final period touched once**. Every backtest run logged (params, period, git SHA). Walk-forward for the honest number.
**Warning signs:** "Final" results keep improving after each tweak; no record of prior runs; test period reused many times.
**Check:** Immutable run log; the reported number comes from the untouched holdout.
**Phase:** P3.

---

### Pitfall 9: Walk-forward leakage, warm-up, and best-fold cherry-picking

**What goes wrong:** (a) Scalers/normalizers fit on the full series leak future into train; (b) indicators need warm-up candles that eat into test data or are skipped, shifting results; (c) reporting the best fold instead of the aggregate.
**Why it happens:** Fold plumbing is fiddly; warm-up is forgotten; "best fold" is a tempting headline.
**How to avoid:** Fit any transform **inside each fold's train window only**. Reserve warm-up candles *before* the test window (not from it). Use rolling/anchored folds; report **all folds + aggregate**, never the best.
**Warning signs:** OOS per-fold wildly inconsistent; first test trades missing; aggregate ≠ mean of folds.
**Check:** Assert no test-window timestamp appears in any train fit; report fold count and aggregate.
**Phase:** P3.

---

### Pitfall 10: Survivorship bias and point-in-time universe

**What goes wrong:** Universe = coins listed *today*. Delisted/renamed coins vanish, inflating historical performance. Matters more for Phase-2 candidates (SUI/TON short history, renames like MATIC→POL) than the 8 majors.
**Why it happens:** `ccxt.load_markets()` returns only current markets.
**How to avoid:** Store listing/delisting dates; build the universe as of each backtest date. For screening, flag coins without ≥1yr clean history.
**Warning signs:** Screener only shows currently-live symbols; backtest universe differs by run date; symbol renames cause missing rows.
**Check:** Universe query is date-parameterized; a renamed symbol maps to one canonical id.
**Phase:** P1 (store metadata) + P3 (use it).

---

### Pitfall 11: Paper trading diverges from the backtester

**What goes wrong:** Paper trading reimplements signal/execution logic and drifts from the backtest, so "it works live" or "it fails live" tells you nothing about the strategy — only about the code difference.
**Why it happens:** Separate live loop vs backtest loop; different fee/slippage handling; different candle-close handling.
**How to avoid:** **Share the exact signal + execution + cost modules** between backtest and paper. Paper trading replays the same closed-candle input and the same fill model.
**Warning signs:** Same period backtest vs paper results differ materially; fee/slippage constants defined in two places.
**Check:** Feed a fixed historical window through both paths; outputs must match trade-for-trade.
**Phase:** P3 (design for reuse) + P5 (verify parity).

---

### Pitfall 12: Silent pipeline death (no health checks)

**What goes wrong:** A worker crashes or stalls; no candles/signals/paper trades are produced; nobody notices for days. Paper-trading stats quietly become "no trades" instead of "system down."
**Why it happens:** No heartbeat, no dead-man's switch; Telegram alerts only on errors that never fire.
**How to avoid:** Heartbeat per worker; alert if no closed candle processed in > 1.5× timeframe; `/health` endpoint; dead-man's-switch (alert on *absence* of expected events, not just errors).
**Warning signs:** Flat trade count; stale "last updated" in dashboard; no Telegram messages for a day.
**Check:** Kill a worker; confirm a health alert fires within the expected window.
**Phase:** P1 (ingestion heartbeat) + P5 (full ops).

---

## Moderate Pitfalls

| Pitfall | What goes wrong | Prevention | Phase |
|---|---|---|---|
| Rate-limit bans | `ccxt` bursts trip 429/418; IP temp-ban; backfill stalls | `enableRateLimit=True`, paginate, exponential backoff, respect weight limits | P1 |
| Exchange maintenance/outage | Missing candles during maintenance look like strategy gaps | Detect gap, mark exchange-degraded, backfill later; don't trade a degraded feed | P1 |
| Symbol renames | `MATIC/USDT` → `POL/USDT` breaks joins/history | Canonical symbol map + `load_markets()` refresh; store rename history | P1 |
| Adjusted vs raw volume | Exchanges report base vs quote volume differently; liquidity rank is nonsense | Normalize to **quote volume** (USDT) for ranking; document the field used | P1 |
| New-coin short history | SUI/TON backtests on 3 months look great | Enforce ≥1yr clean history in admission rule; screener flags coverage | P1/P3 |
| Intrabar stop/target ambiguity | Both hit in same candle; backtest assumes favorable one | Conservative assumption (stop first) or lower timeframe for fills; state the rule | P3 |
| Small samples | 10–30 trades is noise | Gate: require 100+ trades before trusting; show trade count prominently | P3/P5 |
| Regime dependence | Profitable only in one bull run | Split results by year/regime; always show buy-and-hold baseline | P3 |
| Metric errors | Sharpe annualization, drawdown, compounding wrong | Unit-test metrics against hand-computed fixtures | P3 |
| Job overlap | Cron runs overlap, double-processing/duplicate alerts | Advisory lock / singleton job guard; idempotent handlers | P5 |
| VPS clock drift | Candle boundaries and "now" checks drift | Enable NTP (`chrony`/`systemd-timesyncd`); alert on offset > 1s | P5 |
| Telegram rate limits | Burst of alerts gets throttled/dropped | Queue + dedupe alerts; batch; respect per-chat limits | P5 |
| DB growth | Candles accumulate unbounded | Partition by timeframe/month; retention policy; index on `(symbol,tf,open_time)` | P1/P5 |
| Paper-trading downtime | Gaps in coverage silently excluded from stats | Track uptime; flag/exclude downtime windows explicitly | P5 |
| Cherry-picked start date | Paper trading starts after a favorable move | Freeze start date in advance; report full period including drawdown | P5 |
| No decision logging | Cannot audit why a signal/trade happened | Log every signal: inputs, indicator values, timestamp, params, git SHA | P2/P5 |
| Secret leakage | Tokens/passwords committed | `.env` gitignored; never in `.planning/`; pre-commit secret scan | All |

---

## Technical Debt Patterns

| Shortcut | Immediate Benefit | Long-term Cost | When Acceptable |
|---|---|---|---|
| Separate live vs backtest signal code | Faster first demo | Results not comparable; edge unprovable | **Never** |
| Zero fees/slippage default | Prettier numbers | The exact failure this project exists to prevent | **Never** |
| No unique candle constraint | Simpler schema | Duplicates, corrupt indicators | **Never** |
| Single train/test split | Quick | No regime/OOS confidence | Only as first pass, never final |
| SQLite/CSV instead of Postgres | Faster start | No concurrent workers, weak constraints | Local prototyping only |
| Manual backfill, no gap job | Less code | Silent gaps → fake results | Never in prod |

---

## "Looks Done But Isn't" Checklist

- [ ] **Ingestion:** backfill is idempotent — run twice, identical rows.
- [ ] **Ingestion:** WS-kill test backfills the gap and alerts.
- [ ] **Candles:** only closed candles reach the signal engine.
- [ ] **Cross-exchange:** comparison runs on a normalized UTC grid, not naive dates.
- [ ] **Backtester:** fill is at next open, never the signal-bar close.
- [ ] **Backtester:** coin-flip signal loses slightly after fees (audit).
- [ ] **Backtester:** 5 trades hand-checked from raw candles (audit).
- [ ] **Walk-forward:** no test timestamp in any train fit; aggregate reported, not best fold.
- [ ] **Baseline:** buy-and-hold shown for same period/coins.
- [ ] **Paper trading:** trade-for-trade parity with backtest on a fixed window.
- [ ] **Ops:** killing a worker raises a health alert; clock offset monitored.
- [ ] **Secrets:** `.env` gitignored; no tokens in `.planning/`.

---

## Pitfall-to-Phase Mapping

| Pitfall | Prevention Phase | Verification |
|---|---|---|
| WS reconnect gaps | P1 | Kill WS → backfill matches expected count |
| Partial candles / source look-ahead | P1 | Last row satisfies `open+tf <= now` |
| Boundary/timezone drift | P1 | UTC boundary unit test |
| Duplicate candles | P1 | Re-run ingestion → identical checksums |
| Look-ahead fill | P3 | Hand-check 5 trades; fill ts > signal ts |
| Fees/slippage ignored | P3 | Coin-flip loses slightly after costs |
| Overfitting / p-hacking | P3 | Plateau test + logged trial count |
| Train=test / data snooping | P3 | Immutable run log; untouched holdout |
| Walk-forward leakage | P3 | No test ts in train fit; aggregate reported |
| Survivorship bias | P1 store, P3 use | Date-parameterized universe |
| Paper ≠ backtest | P3 design, P5 verify | Trade-for-trade parity on fixed window |
| Silent pipeline death | P1 + P5 | Kill worker → alert fires |
| Regime dependence / small sample | P3/P5 | Per-year split; trade-count gate |
| Ops (clock, overlap, DB, Telegram, secrets) | P5 | NTP alert, job lock, retention, alert queue, secret scan |

---

## Sources

- Project constraints: `.planning/PROJECT.md` (Core Value, Phase 3 audit rule, definition of done), `docs/crypto-analytics-plan.md` §6 "Avoiding fake results".
- Domain fundamentals: fee/slippage drag on signal strategies, look-ahead bias, walk-forward validation, survivorship bias.
- Exchange/API behavior: `ccxt` unified symbols, `enableRateLimit`, UTC ms timestamps, in-progress last candle; exchange daily-close boundary differences.
- Verify exact rate-limit weights and Telegram limits at implementation time (MEDIUM confidence on specific numeric limits).

---
*Pitfalls research for: CryptoCane — crypto analytics, backtesting, paper trading*
*Researched: 2026-12-05*
