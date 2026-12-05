# Architecture Research

**Domain:** Crypto market-data + signals + backtesting platform
**Researched:** 2026-12-05
**Confidence:** HIGH (patterns) / MEDIUM (ccxt.pro stream specifics)

## The Two Decisions That Decide Correctness

Everything below follows from these. Get them wrong and no amount of testing saves the backtest.

1. **A closed-candle invariant, enforced in one place.** One function (`bar_store.upsert_closed`) is the only writer of `candles`, and it rejects any bar where `open_time + timeframe <= now`. Signals, backtests, and paper trades all read through `BarView.as_of(decision_ts)`, a type that *cannot* return a bar whose close is after `decision_ts`. Partial candles never enter the database, so they can never enter a backtest.
2. **One reference exchange per coin, stored, never blended.** Each instrument has a `reference_exchange_id`. Signals are computed from that exchange's candles only. The other two exchanges are stored for cross-check and display, never averaged into the signal series. Mixing sources silently creates a synthetic price that no exchange ever traded.

Both are cheap now and expensive to retrofit. Treat them as phase-1 acceptance criteria.

## Standard Architecture

### System Overview

```
┌──────────────────────────────────────────────────────────────────┐
│  Clients                                                          │
│   React SPA (Netlify)  ·  Telegram bot  ·  browser                 │
└───────────────┬──────────────────────────────────┬───────────────┘
                │ HTTPS (CORS + session cookie)     │ Bot API
┌───────────────▼──────────────────────────────────▼───────────────┐
│  api  (uvicorn, FastAPI)                                          │
│   auth · read endpoints · enqueue backtest jobs · SSE/ws progress │
└───────────────┬──────────────────────────────────────────────────┘
                │ SQL (read/write, no compute-heavy work)
┌───────────────▼──────────────────────────────────────────────────┐
│  PostgreSQL                                                       │
│   candles · instruments · signals · backtest_* · paper_* · jobs   │
└───────▲───────────────────▲───────────────────▲──────────────────┘
        │                   │                   │
┌───────┴────────┐  ┌───────┴────────┐  ┌───────┴────────────────┐
│ ingest         │  │ jobs           │  │ domain (imported lib)   │
│ asyncio        │  │ APScheduler +  │  │ pure: indicators,       │
│ ccxt.pro ws    │  │ advisory lock  │  │ strategies, execution,  │
│ + REST backfill│  │ backtest/paper │  │ metrics, bars           │
└────────────────┘  └────────────────┘  └─────────────────────────┘
        │
┌───────▼──────────────────────────────────────────────────────────┐
│  Exchanges (public REST + WS): Binance · Bybit · OKX              │
└──────────────────────────────────────────────────────────────────┘
```

### Component Responsibilities

| Component | Owns | Implementation |
|---|---|---|
| `api` | Auth, reads, job submission, progress | FastAPI + SQLAlchemy. **No** backtest compute in-request. |
| `ingest` | WS subscriptions, closed-bar writes, reconnect, gap repair | One asyncio process; `ccxt.pro`; one exchange client per exchange |
| `jobs` | Scheduled + queued work: backfill, gap scan, signals, paper tick, news, backtests | APScheduler in-process, guarded by `pg_try_advisory_lock` |
| `domain` | All business logic, pure functions, no I/O | Imported library, heavily unit-tested |
| `db` | Schema, migrations, repositories | Alembic + SQLAlchemy |
| React SPA | Charts, signals, backtest results, paper dashboard | Vite + Lightweight Charts |

**In-process vs separate:** keep `domain` as plain Python imported by all three processes — it is a library, not a service. Keep `ingest` separate from `api` because a blocking/looping WS consumer must never share an event loop with request handling. Keep `jobs` separate so a 5-minute backtest does not stall ingestion or HTTP. Everything else stays one deployable package.

## Recommended Project Structure

```
cryptocane/
├── config.py                # pydantic-settings; no secrets in code
├── db/
│   ├── models.py            # SQLAlchemy models
│   ├── session.py
│   ├── repositories/        # candles.py, signals.py, backtests.py, paper.py
│   └── migrations/          # alembic
├── domain/                  # PURE — no DB, no network, no clock
│   ├── types.py             # Candle, BarView, Order, Fill, Position, Signal
│   ├── bars.py              # as_of(), closed-bar guard, gap helpers
│   ├── indicators.py        # rsi, macd, ema, bbands, atr, volume
│   ├── strategies/
│   │   ├── base.py          # Strategy protocol: decide(view, state) -> Signal
│   │   ├── ema_cross.py
│   │   ├── rsi_reversal.py
│   │   └── breakout.py
│   ├── execution.py         # fees, slippage, stop/target, next-open fill
│   └── metrics.py           # sharpe, drawdown, profit factor, win rate
├── backtest/
│   ├── engine.py            # deterministic loop over BarView
│   ├── splits.py            # walk-forward fold generation
│   └── report.py            # metrics + buy-and-hold comparison
├── paper/
│   └── engine.py            # consumes closed bars, persists state
├── ingest/
│   ├── historical.py        # paginated fetch_ohlcv backfill
│   ├── live.py              # watch_ohlcv_for_symbols, close detection
│   └── gap_repair.py
├── api/
│   ├── main.py
│   ├── auth.py              # single-password session
│   └── routes/
├── jobs/
│   ├── scheduler.py         # advisory-lock guarded
│   └── tasks/
├── news/                    # fetch + store headlines only
├── alerts/                  # Telegram
└── tests/
    ├── unit/                # indicators, execution, metrics, splits
    └── golden/              # hand-checked backtest fixtures
```

**Rationale:** `domain/` is the only place a leak can hide, so it is deliberately I/O-free and the easiest thing to test. `backtest/` and `paper/` are thin adapters over the same `domain` primitives but with *different data providers* — that is the boundary that prevents future data leaking into paper trading.

## Data Flow

### Live → signal → paper → alert

```
WS tick (forming bar)
   │  ignore until open_time + tf <= now
   ▼
candles (upsert_closed, ON CONFLICT DO NOTHING)
   │
   ├─► signals job: BarView.as_of(bar.close_time) → strategy.decide()
   │        → signals row (indicator values embedded as JSONB)
   │        → alert if action != hold
   │
   └─► paper job: same BarView → execution model → paper_trades/positions
            (idempotent: unique on strategy_version, instrument, tf, bar_open_time)
```

### Backtest request

```
POST /backtests  → insert jobs row (status=queued) → 202 + job_id
jobs worker      → backtest.engine.run() → backtest_runs + trades + equity
SPA polls /backtests/{id} → renders results
```

## Data Model

| Table | Key / Notes |
|---|---|
| `exchanges` | code (`binance`), taker/maker fee defaults |
| `instruments` | unified symbol, base/quote, **reference_exchange_id**, active |
| `markets` | (exchange_id, instrument_id) → exchange symbol, tick size, fees, active |
| `candles` | **PK (exchange_id, instrument_id, timeframe, open_time)**; OHLCV, `closed_at`; index `(instrument_id, timeframe, open_time DESC)` |
| `signals` | strategy_version_id, instrument, exchange(ref), tf, bar_open_time, action, `indicators JSONB`; UNIQUE(strategy_version, instrument, tf, bar_open_time) |
| `strategies` | name, version, params JSONB, git_sha — config, not code |
| `backtest_runs` | strategy_version, params, universe, period, fee_bps, slippage_bps, seed, status, metrics JSONB, git_sha |
| `backtest_trades` | run_id, instrument, side, entry/exit time+price, qty, fees, pnl, exit_reason |
| `backtest_equity` | run_id, ts, equity (downsample to ≤2k points) |
| `paper_positions` / `paper_trades` / `paper_equity` | strategy_version scoped; `processed_bars` UNIQUE guard |
| `headlines` | source, url UNIQUE, title, published_at, coins TEXT[] |
| `jobs` | kind, payload JSONB, status, run_at, attempts, locked_by |
| `stream_state` | (exchange, instrument, tf) → last_bar_open_time, last_connected_at, status |

**Indicators: compute on read, do not materialize a history table.** Over ~500 bars pandas is milliseconds; a full indicator table across 8×3×3 becomes a staleness and backfill liability. The only persisted indicator values are the ones embedded in `signals` as the audit trail of what produced each decision. If the dashboard needs overlays, compute from candles per request (or cache the response).

**Partitioning: don't, yet.** 5 years × 8 coins × 3 exchanges × 3 timeframes ≈ **1.4M candle rows** (1h dominates at ~1.05M). That is small for Postgres. A btree index on `(instrument_id, timeframe, open_time)` is enough. Add yearly `RANGE` partitioning only when 15m bars or dozens of coins push you past ~50M rows.

**Dedup:** `INSERT … ON CONFLICT (exchange_id, instrument_id, timeframe, open_time) DO UPDATE` on the final closed bar only. Re-running a backfill must be idempotent.

## Live Streaming Architecture

- **One task per exchange**, not per symbol. Use `watch_ohlcv_for_symbols([[symbol, tf], …])` with 24 subscriptions per exchange (8 coins × 3 tf), far under the 200/stream cap.
- **Candle-close detection:** `ccxt.pro` pushes the *forming* candle repeatedly. A bar is final when `bar.open_time + tf_ms <= now_ms` (allow ~2s skew) or when a bar with a newer `open_time` arrives. Flush the previous bar then. Never write the forming bar.
- **Reconnect:** wrap each exchange loop in `while True: try … except` with exponential backoff + jitter (1s → 60s cap). `ccxt.pro` reconnects the socket; your loop re-subscribes and triggers gap repair on success.
- **Gap repair:** on every (re)connect, backfill `last_stored_open_time + tf → now` via paginated REST. Separately, a 5-minute job finds holes with `generate_series` LEFT JOIN over a rolling window and refills them. This catches silent drops, not just disconnects.
- **Dedup:** primary key + upsert; the DB is the source of truth, so a replay is harmless.
- **Rate limits:** `enable_rate_limit=True` (default) and **one exchange client instance per exchange per process**, so REST backfills serialize per exchange. Catch `RateLimitExceeded` / `DDoSProtection` and back off. The gap-repair job must not race the initial backfill on the same pair — claim work with a row lock or `jobs` row.
- **Reference exchange:** signals read only `instrument.reference_exchange_id`; the other exchanges feed `candle_divergence` checks and the dashboard. Never merge.

## Backtest Architecture (structurally leak-free)

- **Data slicing:** `BarView` is constructed once from the candles table and only exposes `as_of(ts)`. The strategy receives a `BarView`, never a DB session. It is physically impossible to query a future bar from inside a strategy.
- **Walk-forward:** `splits.py` produces rolling (train, test) windows. Parameters are chosen on train, evaluated on the *next* test window, then roll forward. Report only concatenated out-of-sample equity. Aggregate in-sample numbers are not reported.
- **Execution timing:** signal decided at bar `t` close → **fill at bar `t+1` open**, plus slippage. Never fill at `t` close (that is the classic look-ahead). Stop/target checked intrabar; if both could trigger in one bar, assume the stop fills first (conservative).
- **Costs:** taker fee both sides (default 10 bps) + configurable slippage bps; both parameters recorded on the run so results are reproducible.
- **Determinism:** no `datetime.now()` inside the engine, no unordered iteration, fixed seed, sorted inputs, `Decimal`/float policy documented. Same inputs + same git_sha ⇒ byte-identical metrics.
- **Baseline:** every run computes buy-and-hold over the same universe and period; a strategy that does not beat it is flagged, not hidden.

`domain/execution.py` is shared by backtest and paper so cost modeling cannot drift. The *data source* is the only thing they do not share — that is where the leak would live.

## Paper Trading Architecture

- **Driver:** the `paper` job polls `candles` for newly closed bars (every ~30s) and processes each exactly once. State is in Postgres (`paper_positions`, `paper_trades`, `paper_equity`) plus a `processed_bars` unique guard, so a restart resumes cleanly with no double fills.
- **No shared data path with the backtester:** paper reads a `LiveBarSource` (one closed bar at a time, from the DB, only bars whose close has passed); backtest reads a `HistoricalBarSource` (cursor over a slice). Both hand a `BarView` to the same pure `Strategy` and `execution` functions.
- **Idempotency:** `(strategy_version, instrument, timeframe, bar_open_time)` is unique in `processed_bars`; replaying the job is safe.
- **Restart safety:** positions and cash are reconstructed from persisted rows, never from memory. A crash between fill and write is resolved by the unique guard + a reconciliation pass on startup.

## Deployment

| Environment | Shape |
|---|---|
| Local | `docker-compose`: `postgres`, `api`, `ingest`, `jobs`, optional `adminer` |
| VPS | Same four services under compose/systemd; Caddy or nginx terminates TLS |
| Netlify | Static SPA build; `VITE_API_URL` → VPS HTTPS origin |

- **CORS:** allowlist exactly the Netlify domain and `http://localhost:5173`; `allow_credentials=True`.
- **Auth:** `POST /auth/login` with the single password → signed HttpOnly `Secure` `SameSite=None` cookie (cross-site Netlify→VPS requires this). Add login rate limiting. Do not put the token in `localStorage`.
- **Scheduler:** one `jobs` replica, guarded by `pg_try_advisory_lock`, so a restart or accidental second container cannot double-fire signals or paper trades.
- **Health:** `ingest` writes `stream_state`; the Telegram health alert reads it (stale `last_bar_open_time` = stream down).

## Build Order (dependency-driven)

| # | Phase | Depends on | Why here |
|---|---|---|---|
| 1 | Skeleton + `domain/types` + candle schema + `upsert_closed` | — | Establishes the closed-bar invariant before any data exists |
| 2 | Historical backfill + screener + cross-exchange compare | 1 | Fills the store; proves data quality before signals |
| 3 | Live streaming + gap repair + `stream_state` | 2 | Live data can only be trusted once gaps are handled |
| 4 | Indicators + strategies + signal generation | 1, 3 | Signals need closed bars; strategies need indicators |
| 5 | Backtester + walk-forward + buy-and-hold + audit | 4 | Cannot test a strategy that does not exist |
| 6 | API + auth + React dashboard | 2, 4, 5 | Surfaces results; can start after candles land |
| 7 | Paper trading | 5 (execution model), 3 | Must reuse the audited execution model, not a new one |
| 8 | News + Telegram + VPS/Netlify deploy | 3, 6 | Operational layer; depends on health signals |

**Hard ordering rule:** the closed-bar invariant (1) and the reference-exchange choice (2) must be locked before phase 4. Retrofitting either means re-running every backtest.

## Anti-Patterns

| Anti-pattern | Why it breaks | Instead |
|---|---|---|
| Computing indicators on the forming candle | Signals repaint; live ≠ backtest | `upsert_closed` rejects partial bars |
| Materializing all indicators in a table | Silent staleness after backfill; invalidation bugs | Compute on read; persist only signal audit values |
| Averaging exchanges into one series | Synthetic price nobody traded; corrupts signals | One reference exchange per coin, stored |
| Filling at the signal bar's close | Look-ahead bias; inflated returns | Fill at next bar open |
| Running backtests inside the API request | Timeouts, blocked event loop | Enqueue `jobs` row, poll |
| Strategy receives a DB session | Future data is one query away | Strategy receives `BarView` only |
| Two scheduler replicas | Duplicate signals and paper fills | Advisory lock |
| Storing the forming bar "just in case" | Every backtest inherits a corrupted last bar | Never write unclosed bars |

## Scaling Considerations

| Scale | Adjustment |
|---|---|
| 1 user (v1) | Single compose stack; vertical Postgres. No partitioning, no cache. |
| Hundreds of users | Read replica for dashboard, precompute indicator responses, move backtests to a queue with workers |
| 100k+ | Split ingestion per exchange, time-series partition candles, object-store for backtest artifacts — out of scope for v1 |

First bottleneck will be backtest runtime on long universes, not database size. Fix by narrowing the universe and caching per-strategy indicator frames, not by sharding.

## Sources

- PROJECT.md and `docs/crypto-analytics-plan.md` (§3c–§3d, §5) — constraints and roadmap intent.
- CCXT docs (Context7, `/ccxt/ccxt`): `watch_ohlcv_for_symbols`, `fetch_ohlcv` pagination (`since = last + 1`, short-page stop), `enableRateLimit`, stream subscription limits (200/stream, 50 default streams) — HIGH confidence.
- ccxt.pro partial-candle behavior: forming candle is pushed repeatedly until close — MEDIUM confidence; verify empirically in phase 3 with a short capture before relying on close detection.

---
*Architecture research for: crypto market-data + signals + backtesting platform*
*Researched: 2026-12-05*
