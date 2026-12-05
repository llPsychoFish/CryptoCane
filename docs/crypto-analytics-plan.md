# Crypto Analytics & Signals Platform: Project Plan

## 1. Reality check (read first)

- **No tool gives 100% accuracy.** Markets are noisy. A good result is a small, consistent edge that survives fees, tested honestly.
- **Stablecoins (USDT, USDC) are the wrong starting point.** They're pegged to $1, so they barely move. There's almost nothing to predict or profit from. "Safer" comes from small position sizes and stop-losses, not from stablecoins.
- **Start with liquid volatile pairs**: BTC/USDT and ETH/USDT. Trade against a stablecoin, but analyze the volatile coin.
- **Most "signal bots" fail** once fees and slippage are counted. That's why the backtester is the most important part of this product.

## 2. What to build

| Version | What it is | Risk |
|---|---|---|
| **v1 (build this)** | Analytics dashboard: live charts, indicators, backtester, signal alerts | Low |
| **v2** | Paper trading: the system "trades" with fake money to prove itself live | Low |
| **v3 (optional)** | Auto-trading bot using the user's own exchange API keys | High |

Skip v3 until v1 and v2 show real results. For v3, API keys must have **trade permission only, never withdrawal**.

## 3. Features

1. Live price feed from Binance, Bybit and OKX (public APIs, free)
2. Live market streaming (real-time prices, order book, trades) with no manual data uploads
3. Indicators: RSI, MACD, EMA/SMA, Bollinger Bands, volume, ATR
4. Live news and sentiment feed (crypto news, market mood)
5. Signal engine: rule-based first, ML model later
6. Backtester with fees and slippage included
7. Paper-trading tracker with win rate, drawdown, profit factor
8. Alerts (Telegram bot, email, web push)
9. User accounts, subscription, admin panel

## 3b. Coin list

Coins are chosen for **demand and data quality**: what traders on Binance, Bybit and OKX actually trade, with deep order books and long clean price history. Volatility is not a filter. Big swings are where signals can make money, and they come with risk, which stop-losses and position sizing handle.

**Number of coins doesn't hurt accuracy.** Use one general model trained across all coins, plus per-coin settings. Quality depends on data per coin, not how many coins you support. The limit is testing: every coin has to pass the backtester before it gets signals.

### Launch set (8 coins, all vs USDT)

| Coin | Why |
|---|---|
| BTC | Most traded, benchmark for the market |
| ETH | Second most traded, huge data history |
| SOL | Very popular with active traders |
| XRP | High volume, large retail following |
| BNB | Big on Binance, strong liquidity |
| DOGE | Very popular with retail, active community |
| ADA | Long history, large user base |
| TRX | Very high volume, steady data |

### Phase 2 additions (only after the launch set is proven)

LINK, LTC, AVAX, SUI, TON. Add each one only after it passes the backtester.

### Rules for adding a coin
- At least 1 year of clean candle history
- Listed on at least two of the three exchanges
- Enough daily volume that signals can actually be traded
- Passes backtest and paper trading before getting live signals

**Phase 1 task:** build a coin screener that pulls candles for the launch set plus the Phase 2 candidates and ranks them by volume, spread and data completeness. Adjust the list from your numbers.

**Risk rules for sudden drops:** stop-losses, small position sizes (1-2% of capital risked per trade), and pause signals when the market spikes.

## 3c. Exchanges and data sources

| Exchange | Role |
|---|---|
| Bybit | Supported, public data via `ccxt` |
| OKX | Supported, public data via `ccxt` |
| Binance | Supported, public data via `ccxt` (see note) |

- **No API key is needed** to read prices and candles. Public endpoints are free.
- `ccxt` gives all three the same code interface, so adding an exchange is a small change. Use the unified symbol format, e.g. `BTC/USDT`.
- **Prices differ slightly between exchanges.** Pick one reference exchange per coin for training, then show signals on the user's chosen exchange.
- **Check data between exchanges.** If candles disagree a lot, flag the coin.
- **Binance note:** CoinGecko reports a security incident on Binance in October 2026. Never ask users to trust the platform with funds. The tool should only read data, so that risk stays with the exchange.
- Users choose their exchange in settings, and the signals page shows pairs, tick sizes and fees for that exchange.

## 3d. Live data, news and automatic learning

**Two different jobs, don't mix them up:**

1. **Live analysis (no retraining needed).** The trained model reads fresh data as it arrives and produces a signal every time a new candle closes. You never feed it new data by hand.
2. **Keeping the model up to date (automatic retraining).** Markets change, so a model trained months ago slowly gets worse. The system retrains itself on a schedule, with no manual work.

### Live data pipeline
- **Price streams:** WebSockets from Bybit, OKX and Binance (`ccxt.pro` or each exchange's own WebSocket API). Candles, trades and order book arrive in real time.
- **Storage:** every new candle is saved to the database as it closes, so the dataset grows on its own.
- **Gap repair:** a job checks for missing candles after any disconnect and backfills them.
- **Feature engine:** indicators are recalculated on each new candle and passed straight to the signal engine.

### Automatic retraining (not true "learning on every tick")
- A scheduled job (e.g. weekly, or daily for short timeframes) retrains on the latest data.
- The new model (the "challenger") is tested on recent unseen data against the current model (the "champion"). It only replaces the champion if it is better after fees.
- Every model version is saved, so you can roll back if a new one behaves badly.
- A drift monitor watches live accuracy. If results drop below a limit, signals pause and an alert is sent to you.
- Why not retrain on every new tick? It overfits to noise and can learn from bad data. Scheduled retraining with a safety check is much more reliable.

### News and sentiment
- **Sources to evaluate** (check current free-tier limits and terms before depending on any):
  - CryptoPanic API (aggregated crypto news)
  - RSS feeds from major crypto news sites
  - Fear & Greed Index (market mood number)
  - CoinGecko API (market data and trending coins)
  - Exchange announcement pages (listings, maintenance, delistings)
- **Sentiment scoring:** run headlines through a sentiment model (FinBERT-style) or an LLM, producing a score per coin per hour.
- **How it's used:** the sentiment score is one extra input feature, plus a news panel on the dashboard. It does not decide trades alone.
- **Honest warning:** news sentiment is noisy and often arrives after the price has already moved. Keep it only if it improves results on unseen data. Compare "with news" and "without news" in the backtester.
- **Event guard:** pause or lower position size around big scheduled events (e.g. major economic announcements) and when news volume spikes.

### What this can't do
Nobody can predict sudden shocks such as hacks, exchange failures or surprise announcements. The system can reduce losses with stop-losses and pauses, but it cannot see them coming.

## 4. Tech stack

- **Backend**: Python + FastAPI
- **Exchange data**: `ccxt` library (Binance, Bybit, OKX behind one interface)
- **Analysis**: pandas, numpy, `pandas-ta`
- **ML (later)**: scikit-learn, LightGBM
- **Database**: PostgreSQL (Supabase works, you already know it)
- **Frontend**: React or Next.js with TradingView Lightweight Charts
- **Jobs**: scheduled workers for streaming candles, news fetching, signals and retraining
- **Streaming**: WebSockets via `ccxt.pro` (or exchange WebSocket APIs), with auto-reconnect
- **NLP (news)**: sentiment model from Hugging Face, or an LLM API
- **Hosting**: Netlify for frontend, Render/Railway/VPS for backend

## 5. Roadmap

### Phase 1: Data (week 1-2)
- [ ] Pull historical candles (1h, 4h, 1d) for the launch coins from Bybit, OKX and Binance
- [ ] Build the coin screener (volume, spread, data completeness)
- [ ] Compare candles across exchanges and flag mismatches
- [ ] Store in the database, clean gaps and duplicates
- [ ] Stream live candles through WebSockets with auto-reconnect
- [ ] Save each closed candle automatically, with gap repair after disconnects

### Phase 2: Indicators and rule-based signals (week 3-4)
- [ ] Compute indicators
- [ ] Write 2-3 simple strategies (EMA crossover, RSI reversal, breakout)
- [ ] Generate buy/sell/hold signals

### Phase 3: Backtester (week 5-6)
- [ ] Simulate trades on history with fees (about 0.1% per trade) and slippage
- [ ] Metrics: win rate, total return, max drawdown, Sharpe ratio
- [ ] **Walk-forward testing**: train on past, test on unseen future data. Never test on data the model has seen.

### Phase 4: Dashboard (week 7-9)
- [ ] Charts with indicators and signal markers
- [ ] Strategy results page
- [ ] Login and user accounts

### Phase 5: Paper trading (week 10-14)
- [ ] Run signals live with fake money for **at least 1-3 months**
- [ ] Track results publicly or in a dashboard
- [ ] Only continue if results stay profitable after fees

### Phase 5b: News feed (after Phase 3 works)
- [ ] Pull news from 2-3 sources and store with timestamps
- [ ] Score sentiment per coin
- [ ] Show news panel on the dashboard
- [ ] Backtest with and without sentiment. Keep it only if it helps.

### Phase 6: ML model and automatic retraining (after phase 5)
- [ ] Features: indicators, returns, volatility, volume
- [ ] Target: price direction over the next N candles
- [ ] Compare against the simple rules. Keep the ML model only if it clearly beats them out-of-sample.
- [ ] Scheduled retraining job with champion/challenger test and saved model versions
- [ ] Drift monitor that pauses signals when live accuracy drops

### Phase 7: Launch
- [ ] Subscription (Paystack or Flutterwave for Ghana, Stripe for international)
- [ ] Telegram alert channel
- [ ] Terms of service and risk disclaimer

## 6. Avoiding fake results

- **Overfitting**: a strategy tuned to past data looks amazing and fails live. Always test on unseen data.
- **Look-ahead bias**: never let the model use future candles.
- **Ignoring fees**: a 55% win rate can still lose money after costs.
- **Small samples**: need hundreds of trades, not ten.

## 7. Your own test (before renting to anyone)

Run paper trading and treat it as a proof stage. Set the rule now:

- Minimum 100+ simulated trades
- Positive return **after fees**
- Max drawdown you could actually live with (e.g. under 15%)
- Results hold in both rising and falling markets

If it fails, you've lost nothing and learned a lot. That's the point of testing first.

## 8. Legal and honesty rules for renting it out

- Never promise profit or "guaranteed" accuracy. That's how these products get reported and shut down.
- Show real backtest and live paper results, including losing periods.
- Add a clear disclaimer: *not financial advice, trading can lose all your money.*
- Check crypto and financial-advice rules in Ghana (Bank of Ghana, SEC Ghana) and in your users' countries before charging.
- Never hold or move user funds.

## 9. Ways to make money from it

1. Subscription for the dashboard, backtester and alerts
2. Premium tier with more pairs, more strategies, faster alerts
3. Educational content: teaching people to backtest honestly
4. Selling it as a white-label tool to trading communities

## 10. Build workflow (OpenCode + GSD)

Each phase above maps to one GSD phase. For each phase, give OpenCode:
- the goal and the checklist from that phase
- the rule that no phase is "done" until its tests pass (data checks for Phase 1, backtest numbers for Phase 3)
- the rule that nothing in Phase 5 or later starts until paper-trading results exist

Keep the strategy logic and the backtester in plain Python modules with tests, so the AI-written code can be checked against known answers.

## 11. Next step

Start with Phase 1: a Python script that uses `ccxt` to pull candles for the launch coins from Bybit, OKX and Binance, saves them to CSV, and prints a screener table. Ask me for that code when you're ready.
