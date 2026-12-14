<!-- GSD:project-start source:PROJECT.md -->

## Project

**CryptoCane**

A personal crypto analytics and signals platform. It pulls historical and live market data for major pairs from Binance, Bybit and OKX, computes indicators, generates rule-based buy/sell/hold signals, and proves them with a fee- and slippage-aware backtester, a dashboard, Telegram alerts, and live paper trading. Built for one user first, but structured as API + workers + Postgres so accounts and billing can be added later without a rewrite.

**Core Value:** The backtester must tell the truth. Signals are only worth anything if they survive realistic fees, slippage, out-of-sample (walk-forward) testing, and a buy-and-hold comparison — impressive-looking backtests that fail live are the failure mode this project exists to prevent.

### Constraints

- **Tech stack**: Python + FastAPI backend; `ccxt` for exchange data; pandas/numpy/pandas-ta for analysis; PostgreSQL for storage; React SPA (Vite) + TradingView Lightweight Charts for the dashboard; scheduled workers for streaming, signals and gap repair.
- **Hosting**: built locally first with Docker Compose; production target is a VPS (backend, workers, Postgres) with the dashboard on Netlify.
- **Market scope**: 8 launch coins × 3 exchanges × 3 timeframes (1h/4h/1d). Expansion only through the documented coin-admission rules.
- **Cost realism**: backtests and paper results must include ~0.1% per-trade fees plus slippage.
- **Risk controls**: stop-losses and 1-2% of capital risked per trade; pause signals during extreme market spikes.
- **No custody**: read-only market data; never handle user funds or require withdrawal permissions.
- **Definition of done for v1**: 100+ paper trades, positive after fees *and* better than buy-and-hold, max drawdown under 15%, results holding in both rising and falling markets, plus a pre-launch pipeline checklist (no missing candles, exchanges agree, alerts fire, backtester matches hand-calculated examples).
- **Backtester audit (mandatory, Phase 5)**: hand-check 5 trades from raw candles including fees; run the backtester with coin-flip signals and confirm it loses slightly after fees; confirm each phase leaves automated tests behind.

<!-- GSD:project-end -->

<!-- GSD:stack-start source:research/STACK.md -->

## Technology Stack

## Recommended Stack

### Core Technologies

| Technology | Version | Purpose | Why Recommended |
|------------|---------|---------|-----------------|
| Python | 3.13 | Runtime | Every dependency below supports it. 3.14/3.15 also work; 3.13 has the widest wheel coverage for pandas/numpy/asyncpg. |
| FastAPI | 0.165.2 | HTTP API | Async-native, Pydantic-native, matches the async streaming model. |
| Uvicorn | 0.55.0 | ASGI server | Standard FastAPI runner; `--workers 1` per container, scale with containers not threads. |
| Pydantic | 2.14.4 | Validation / settings | v2 core; use `pydantic-settings` for env config. |
| ccxt | 4.5.96 | Exchange REST + WebSocket | `ccxt.pro` is bundled, free, MIT. `watch_ohlcv` confirmed on Binance, Bybit, OKX. |
| pandas | 3.1.2 | Dataframes | Copy-on-Write is default in pandas 3 — write indicator code accordingly. |
| numpy | 2.5.5 | Numerics | Required floor for pandas-ta-classic. |
| pandas-ta-classic | 0.9.0 | Indicators | Maintained fork of pandas-ta; requires pandas>=3.1, supports Python 3.11–3.15. |
| SQLAlchemy | 2.1.10 | ORM / DB layer | Async ORM is stable; `create_async_engine` + `asyncpg`. |
| asyncpg | 0.32.0 | Postgres driver | Fastest async driver; the SQLAlchemy asyncpg dialect targets it directly. |
| Alembic | 1.20.1 | Migrations | `alembic init -t async` gives an async-ready env.py. |
| PostgreSQL | 18 | Storage | Stable, mature. 19.0 exists but is ~3 months old — avoid for v1. |
| React | 19.3.1 | Dashboard | Current stable. |
| Vite | 8.4.1 | Build tool | Current stable; SPA output is a static `dist/`. |
| TypeScript | 7.0.2 | Frontend types | TS 7 is the native compiler line. Typecheck-only under Vite; pin 6.x if the toolchain fights you. |
| lightweight-charts | 5.3.0 | Price charts | TradingView's library, Apache-2.0. v5 API differs from v4 — see gotchas. |

### Supporting Libraries

| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| APScheduler | 3.11.3 | Cron-style jobs | Gap repair, news fetch, daily rollups. **Not 4.0** — still alpha (4.0.0a6). |
| httpx | current 0.2x (verify) | HTTP client + Telegram send | Telegram alerts; also exchange/news fetches outside ccxt. |
| aiogram | 3.34.0 | Telegram bot | Only if you want `/status`, `/health` commands. MIT, actively released. |
| python-telegram-bot | 22.8 | Telegram bot (alt) | Fine, but LGPL and heavier; aiogram preferred for asyncio-native code. |
| websockets | 17.4 | Frontend live feed | Only if you add a FastAPI `WebSocket` endpoint to push closed candles to React. |
| pytest + pytest-asyncio | current (verify) | Tests | Mandatory for backtester hand-check tests. |
| @tanstack/react-query | 5.108.5 | Server-state fetching | Caching/polling of REST endpoints; pairs with WS for live. |
| zustand | 5.1.0 | Client state | Selected coin/exchange/timeframe, chart settings. |
| react-router-dom | 7.18.7 | Routing | Multi-page SPA (charts / backtest / paper / settings). |
| Tailwind CSS | 4.3.5 | Styling | Optional; v4 uses the CSS-first config. |
| uv | 0.13.13 | Python package manager | Lockfile + fast installs; use in Docker builds. |

### Development Tools

| Tool | Purpose | Notes |
|------|---------|-------|
| Vitest 5.1.2 | Frontend unit tests | Backtester logic lives in Python; this is for chart/format helpers only. |
| ESLint 10.16.0 | Lint | Flat config. |
| Docker Compose | Local dev | postgres + api + 2–3 worker containers. |
| Ruff | Python lint/format | Use instead of black+flake8+isort. |

## Decisions by Area

### 1. ccxt vs ccxt.pro — **use `ccxt` only**

- **There is no `ccxt.pro` package.** PyPI 404s on `ccxt.pro`. Pro is bundled inside `ccxt` (4.5.96, MIT). Import with `import ccxt.pro as ccxt`.
- **No paid tier.** Official CCXT docs: *"CCXT Pro is in the `ccxt` package… There is no paid tier."*
- **`watch_ohlcv` is confirmed supported** on Binance, Bybit and OKX (all three appear in the official `watchOHLCV` supported-exchange list). ccxt handles reconnect, resubscribe, ping/pong and per-URL connection pooling.
- **Verdict:** use `ccxt` for both REST (`fetch_ohlcv`, paginated backfill) and streaming (`watch_ohlcv`). Set `enableRateLimit: True` on REST clients. Note: ccxt's Python WebSocket transport pulls in `aiohttp`.
- **Caveat to verify at implementation time:** public Binance endpoints can be geo-restricted (you are in Ghana). Keep Bybit/OKX as first-class so the app degrades gracefully if one exchange's public API is unreachable.

### 2. Indicators — **`pandas-ta-classic` 0.9.0, not `pandas-ta`**

- **`pandas-ta` is effectively stalled.** Latest is `0.4.71b0` (Beta status), requires Python **3.12 only**, only 2 releases ever on PyPI, last upload **2025-09-14**. It is a beta rewrite, not a safe dependency.
- **`pandas-ta-classic` 0.9.0** (MIT) is the community-maintained continuation: 203 indicators, active releases (latest 2026-10-28), requires `pandas>=3.1.0` and `numpy>=2.4.6`, supports Python 3.11–3.15. Import as `import pandas_ta_classic as ta`.
- Covers everything you need: `ta.rsi`, `ta.macd`, `ta.ema`, `ta.sma`, `ta.bbands`, `ta.atr`, `ta.obv`.
- **TA-Lib 0.8.4** is available and fast, but it's a C-library wrapper and a second source of truth. Use it **only inside tests** as an independent cross-check of your RSI/MACD values — not as a runtime dependency.
- **Verdict:** `pandas-ta-classic` for production; hand-verify 3 indicator values against a spreadsheet in Phase 2.

### 3. Background workers — **separate asyncio processes + APScheduler 3.x**

- **Do not run long-lived streaming loops inside FastAPI request workers.** Uvicorn restarts and multiple workers will duplicate streams.
- **Pattern:** one container per job class, each a plain `python -m app.workers.stream` / `...workers.jobs` process:
- **Use FastAPI `lifespan` only for API-scoped resources** (engine, HTTP client). Startup/shutdown events are deprecated in favour of `lifespan`.
- **APScheduler 3.11.3, not 4.0** — 4.0 is still at alpha (`4.0.0a6`). Pin 3.x.
- **Reject Celery 5.7** (needs a broker; you have no Redis/RabbitMQ) and **arq 0.28** (needs Redis). Adding Redis purely for a task queue is unjustified for 8 coins × 3 exchanges. Revisit arq only if you later add Redis for caching.

### 4. PostgreSQL layer — **SQLAlchemy 2.1 async + asyncpg + Alembic**

- `create_async_engine("postgresql+asyncpg://…")` + `async_sessionmaker` is the documented current pattern.
- `alembic init -t async alembic` generates an async `env.py` using `async_engine_from_config` + `connection.run_sync(...)`.
- **Candle writes go through `upsert_closed` only.** Do not use `asyncpg.copy_records_to_table`, `COPY`, a staging table or any bulk insert for `public.candles`: the ingest role holds no table DML, and the guard must see every row. Backfill writes one row per `SELECT public.upsert_closed(...)`, even though it is slower than row inserts.
- **psycopg 3.3.9** is a fine alternative and supports sync + async, but asyncpg is faster for this read-heavy workload. Don't use psycopg2 (sync-only, legacy).
- **Schema note:** candles table keyed on `(exchange, symbol, timeframe, open_time)` with a unique constraint — that's what makes idempotent upserts and gap detection cheap.

### 5. React 19 + Vite 8 + lightweight-charts 5.3 — **v5 has breaking changes**

| v4 (do not use) | v5 (use this) |
|---|---|
| `chart.addCandlestickSeries(opts)` | `chart.addSeries(CandlestickSeries, opts)` |
| `chart.addLineSeries(opts)` | `chart.addSeries(LineSeries, opts)` |
| `series.setMarkers([...])` | `createSeriesMarkers(series, [...])` then `.setMarkers()` |
| chart-level `watermark` option | `createTextWatermark(chart.panes()[0], …)` |

- **Series types must be imported explicitly** (tree-shaken): `import { createChart, CandlestickSeries, LineSeries } from 'lightweight-charts'`.
- **`UTCTimestamp` is in seconds, not ms** — `Math.floor(Date.now()/1000)`.
- **Live updates:** call `series.update(point)` on each closed candle; never `setData()` per tick (resets viewport).
- **React lifecycle:** create the chart once in `useEffect`, call `chart.remove()` in cleanup, use `autoSize: true`. Never recreate on re-render.
- **Data must be strictly ascending and unique by time**; one time format per series.

### 6. Telegram — **httpx for alerts; aiogram 3.34 if you want commands**

- Alerts are one-way: a 10-line `httpx.post(f"https://api.telegram.org/bot{token}/sendMessage", json=…)` with retry/backoff is enough. No framework, no dependency weight.
- If you want `/status`, `/health`, `/pause` commands, use **aiogram 3.34.0** (MIT, released 2026-11-22, asyncio-native). PTB 22.8 works but is LGPL and its `Application` abstraction is more ceremony than needed.
- **Verdict:** httpx now; add aiogram only when interactive commands are actually required.

### 7. Docker Compose + VPS + Netlify

- **CORS:** FastAPI `CORSMiddleware` with an explicit `allow_origins=["https://app.yourdomain.com"]`. Do not use `*` once auth exists.
- **Auth: use a Bearer JWT in the `Authorization` header, not cookies.** A Netlify frontend calling a VPS API is cross-site; `SameSite=Lax` cookies won't be sent, and `SameSite=None; Secure` cookies are blocked by Safari ITP and increasingly by Chrome. A short-lived JWT issued from the single-password login avoids the whole class of problems. Store it in memory + `sessionStorage` (not `localStorage` if you care about XSS).
- **SPA routing:** `netlify.toml` with `[[redirects]] from="/*" to="/index.html" status=200` so deep links work.
- **Env:** `VITE_API_URL` baked at build time — rebuild on API URL change.
- **Rate-limit the login endpoint** and put the API behind HTTPS only.

## Installation

# Backend (uv)

# Frontend

## Alternatives Considered

| Recommended | Alternative | When to Use Alternative |
|-------------|-------------|-------------------------|
| SQLAlchemy 2.1 async + asyncpg | psycopg 3.3 | If you want one driver for sync scripts + async app, or need `COPY` via psycopg. |
| Separate asyncio worker containers | arq 0.28 | Only if you already run Redis and want retries/queues. |
| APScheduler 3.11 | APScheduler 4.0 (alpha) | Not yet — wait for GA. |
| pandas-ta-classic | TA-Lib 0.8.4 | If you need C-speed over huge datasets and accept the native build. |
| httpx for Telegram | aiogram 3.34 | When you need a command-driven bot. |
| Bearer JWT | HttpOnly cookie + `SameSite=None` | Only if you later add a shared parent domain for API and app. |

## What NOT to Use

| Avoid | Why | Use Instead |
|-------|-----|-------------|
| `pandas-ta` 0.4.x | Beta, Python 3.12-only, 2 releases, stalled since Sep 2025 | `pandas-ta-classic` 0.9.0 |
| `ccxt.pro` as a package name | Does not exist on PyPI | `import ccxt.pro` from `ccxt` |
| `psycopg2` | Sync-only, blocks the event loop | asyncpg |
| Celery | Broker dependency you don't have | asyncio workers + APScheduler |
| `addCandlestickSeries()` (v4 API) | Removed in lightweight-charts v5 | `addSeries(CandlestickSeries, …)` |
| `series.setMarkers()` | Removed in v5 | `createSeriesMarkers(series, …)` |
| Cookies for cross-site auth | Blocked by ITP/third-party-cookie policy | Bearer JWT in `Authorization` header |
| Running `watch_ohlcv` inside FastAPI | Duplicate streams on restart/multi-worker | Dedicated `worker-stream` process |

## Version Compatibility

| Package A | Compatible With | Notes |
|-----------|-----------------|-------|
| pandas-ta-classic 0.9.0 | pandas>=3.1.0, numpy>=2.4.6, Python 3.11–3.15 | Will not install on pandas 2.x. |
| pandas 3.1.2 | numpy 2.5.5, Python>=3.11 | Copy-on-Write default — chained assignment no longer mutates. |
| SQLAlchemy 2.1.10 | asyncpg 0.32.0, Alembic 1.20.1 | Use the `asyncpg` dialect URL. |
| lightweight-charts 5.3.0 | React 19.3.1, Vite 8.4.1 | Client-only; no SSR concerns (Vite SPA). |
| Vite 8.4.1 | @vitejs/plugin-react 6.3.1, TS 7.0.2 | TS is typecheck-only; esbuild/oxc handles transpile. |

## Open Questions (verify at implementation time)

- Exact `httpx`, `pytest`, `pytest-asyncio`, `ruff` versions — not pinned here; resolve with `uv add` at setup.
- Whether Binance public endpoints are reachable from your VPS/network location (geo-restriction risk).
- TypeScript 7 native-compiler maturity with `@vitejs/plugin-react` — pin 6.x if typechecking misbehaves.
- Whether to expose live prices to React over a FastAPI `WebSocket` or poll REST every N seconds — decide in the dashboard phase based on candle-close cadence (1h minimum makes polling viable).

## Sources

- PyPI JSON API (queried 2026-12-05) — versions/licences/upload dates for ccxt 4.5.96, pandas-ta 0.4.71b0, pandas-ta-classic 0.9.0, TA-Lib 0.8.4, FastAPI 0.165.2, SQLAlchemy 2.1.10, asyncpg 0.32.0, psycopg 3.3.9, Alembic 1.20.1, pandas 3.1.2, numpy 2.5.5, APScheduler 3.11.3, arq 0.28.0, celery 5.7.0, python-telegram-bot 22.8, aiogram 3.34.0, websockets 17.4, uv 0.13.13. **HIGH**
- npm registry (queried 2026-12-05) — react 19.3.1, vite 8.4.1, typescript 7.0.2, lightweight-charts 5.3.0, @vitejs/plugin-react 6.3.1, @tanstack/react-query 5.108.5, zustand 5.1.0, react-router-dom 7.18.7, tailwindcss 4.3.5, vitest 5.1.2, eslint 10.16.0. **HIGH**
- Docker Hub tags (queried 2026-12-05) — `postgres:18`, `postgres:19`, `python:3.13-slim`. **HIGH**
- Context7 `/websites/ccxt` — CCXT Pro bundled/free, `watch_ohlcv` supported-exchange list (binance, bybit, okx), Python `watch_ohlcv` example. **HIGH**
- Context7 `/xgboosted/pandas-ta-classic` — install requirements (pandas>=3.1.0, numpy>=2.4.6, Python 3.11–3.15), `import pandas_ta_classic as ta`, indicator API. **HIGH**
- Context7 `/tradingview/lightweight-charts` — v4→v5 migration table, `addSeries`, `createSeriesMarkers`, UTCTimestamp seconds, React lifecycle rules. **HIGH**
- Context7 `/websites/sqlalchemy_en`, `/websites/alembic_sqlalchemy_en`, `/websites/fastapi_tiangolo` — `create_async_engine` + asyncpg, `alembic init -t async`, `lifespan` pattern. **HIGH**
- Netlify/CORS/JWT guidance — standard practice, not version-verified. **MEDIUM**

<!-- GSD:stack-end -->

<!-- GSD:conventions-start source:CONVENTIONS.md -->

## Conventions

Conventions not yet established. Will populate as patterns emerge during development.
<!-- GSD:conventions-end -->

<!-- GSD:architecture-start source:ARCHITECTURE.md -->

## Architecture

Architecture not yet mapped. Follow existing patterns found in the codebase.
<!-- GSD:architecture-end -->

<!-- GSD:skills-start source:skills/ -->

## Project Skills

No project skills found. Add skills to any of: `.claude/skills/`, `.agents/skills/`, `.cursor/skills/`, `.github/skills/`, or `.codex/skills/` with a `SKILL.md` index file.
<!-- GSD:skills-end -->

<!-- GSD:workflow-start source:GSD defaults -->

## GSD Workflow Enforcement

Before using Edit, Write, or other file-changing tools, start work through a GSD command so planning artifacts and execution context stay in sync.

Use these entry points:

- `/gsd-quick` for small fixes, doc updates, and ad-hoc tasks
- `/gsd-debug` for investigation and bug fixing
- `/gsd-execute-phase` for planned phase work

Do not make direct repo edits outside a GSD workflow unless the user explicitly asks to bypass it.
<!-- GSD:workflow-end -->

<!-- GSD:profile-start -->

## Developer Profile

> Profile not yet configured. Run `/gsd-profile-user` to generate your developer profile.
> This section is managed by `generate-claude-profile` -- do not edit manually.
<!-- GSD:profile-end -->
