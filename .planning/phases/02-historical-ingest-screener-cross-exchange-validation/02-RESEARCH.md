# Phase 2: Historical Ingest, Screener & Cross-Exchange Validation — Research

**Researched:** 2026-12-09
**Domain:** ccxt REST historical backfill, exchange rate limits/pagination, data-quality screening, cross-exchange validation, committed-config validation
**Confidence:** HIGH on exchange mechanics (ccxt source read this session + official exchange docs); MEDIUM on numeric rate-limit budgets; HIGH on in-repo invariants (source files read this session)

## Summary

The phase is buildable with no new architectural invention. Phase 1 already gives the only candle write path (`upsert_closed`, SECURITY DEFINER, closed-time + epoch-alignment guards) and a schema whose key is `(exchange, instrument, timeframe, open_time)`. Phase 2 adds exactly four things on top: a paginated ccxt REST reader, a screener that reads what was ingested, a cross-exchange comparator that reads the same rows, and two committed TOML files validated at startup.

Four findings change how the plan should be shaped:

1. **Per-request limits are 1,000 (Binance spot, 500 default), 1,000 (Bybit, 200 default), 300 (OKX, 100 default).** The Phase 2 connectivity observation (200/300/500) is not exchange caps — `scripts/connectivity_test.py` *passed* `limit=200` to Bybit and `limit=500` to Binance. Only OKX's 300 was actually its ceiling. All three **silently clamp** an oversized `limit`; none error.
2. **OKX needs its history endpoint for 1h and 4h but not 1d.** The recent-candles endpoint serves only the latest 1,440 bars; ccxt switches to `HistoryCandles` per request when `since` is older than `now - 1439 × duration`. At 1d, 730 bars fit inside 1,440 so the daily leg never touches the history endpoint. Depth is not a blocker: OKX serves daily BTC-USDT back to 2017, Bybit spot goes back to its 2021 spot launch, Binance to listing.
3. **The full backfill is ~20–30 minutes, not "a few minutes per pair".** ~1,924 `fetch_ohlcv` requests and ~883k rows. The 1h leg dominates (58–59 OKX requests per coin). Per-row `upsert_closed` is roughly as expensive as the network calls — ~883k function round-trips at ~0.2–0.5 ms each.
4. **The 5 candidate coins are not in the seed.** `app/seed.py` seeds only the 8 launch coins, so 5 instruments + 15 symbol mappings must be added by an idempotent seed migration before any candidate backfill can resolve a canonical instrument.

**Primary recommendation:** build a thin per-exchange adapter (raw-endpoint calls where unified ccxt drops required fields), a caller-controlled pagination loop (never `params={'paginate': True}` with default `paginationCalls`), stream each page straight into batched `upsert_closed` calls, and derive every screener number from the stored rows rather than from guesses.

## User Constraints (from CONTEXT.md)

<user_constraints>

### Locked Decisions

#### Backfill command, depth & bulk path
- **D-01:** Every backfilled bar is written **per-row through the existing `upsert_closed`** (SECURITY DEFINER, closed-time + alignment + DO NOTHING checks), batched in transactions. No new bulk/staging write path is added; if the one-time runtime is unacceptable, measure first and only then consider a set-based SECURITY DEFINER function.
- **D-02:** Default history is a **fixed 2 years (730 days)**, overridable per run with a CLI flag. Windows must be comparable across pairs.
- **D-03:** **One command** backfills all 24 launch pairs sequentially, honoring ccxt `enableRateLimit`. Re-running is the resume mechanism — the `(exchange, instrument, timeframe, open_time)` PK plus `DO NOTHING` makes it idempotent. It prints per-pair row counts, date ranges and checksums. Subset flags: `--coins`, `--exchanges`, `--timeframes`, `--since`, `--until`.

#### Candidate backfill scope
- **D-04:** Backfill **all 13 coins with the same 2-year window** (changed from the earlier "1y candidates" idea). One code path, one window, fair screener comparison, no second backfill when a candidate is admitted. Young coins (SUI, TON) take only what exists; the report shows actual history length. **Never pad or fill gaps** — a short history simply fails the ≥1-year admission rule with the real number shown.

#### Reference exchange & frozen config
- **D-05:** The frozen reference exchange per coin is chosen by a data-quality gate first — **only exchanges with ≥99% complete candles for that coin are eligible** — then **highest 30-day USDT quote volume** (normalize coin/USDT volume to USDT first, same window), with **spread as tie-break**. A **manual override is allowed only with a written reason**. Spread-first and Binance-by-default are rejected (candles don't carry spread; one exchange must not back every coin, especially after October's incident). — **Reversibility:** costly — changing the reference changes the data every signal/backtest is computed from, so affected backtests must be re-run.
- **D-06:** The reference map is a **committed TOML file at `config/reference_exchanges.toml`**, one line per coin with exchange, frozen date, 30-day USDT quote volume, completeness %, spread proxy and optional override reason. It is **schema-validated at startup and the app refuses to boot on error** (every launch coin has exactly one entry; exchange ∈ {binance, bybit, okx}; any line differing from the volume rule must carry an override reason). **The file hash is logged with every run** so results trace to the exact map used. The screener **warns on drift but never edits the file**. **Git history is the audit log**; a change is a migration that re-runs the affected backtests and carries the reason in the commit message. — **Reversibility:** costly — a change invalidates stored results computed under the previous map.

#### Disagreement rule + OKX daily alignment
- **D-07:** **OKX daily candles are requested UTC-aligned.** Confirmed: OKX `1D` opens at UTC+8 midnight; the UTC bar is `1Dutc`. ccxt 4.5.x maps `1d`→`1D` and, with `fetchOHLCV.timezone='UTC'` (its default) and duration ≥6h, appends `utc` → requests `1Dutc`. Set the timezone **explicitly** and **pin ccxt**. 1h/4h are unaffected (UTC+8 is a whole multiple). The Phase 1 alignment guard (migration 0006) stays as the loud backstop. Fall back to the raw `1Dutc` parameter only if the verification test fails.
- **D-08:** Add a **boundary test on real responses (or saved real fixtures, never mocks)** that rebuilds each OKX daily bar from that day's **24 hourly candles** and asserts: daily open = first hour open, close = last hour close, high/low = the hourly extremes, and the day starts at midnight UTC. This proves the boundary without trusting Bybit/Binance.
- **D-09:** Cross-exchange disagreement compares **per-field OHLC against the coin's frozen reference exchange** with **separate tolerances per field** — tight for close, looser for high/low — **calibrated from the real backfilled data, not guessed**, then frozen in config. The **third exchange is the tiebreaker**: if two agree and one differs, name the odd one out; if all three differ, flag with no blame. **Volume is excluded** (counted differently per exchange). **Missing bars are gap flags, not disagreements.**
- **D-10:** Two acceptance tests are required: (a) inject synthetic bad bars (spiked high, shifted close) and assert **only those** are flagged; (b) run on a **calm real window** and assert very few false positives.

#### Screener metrics, rules & report
- **D-11:** Admission is **deterministic and documented**, evaluated on the reference exchange: **≥1 year of history**, **≥99% completeness**, **listed on ≥2 of 3 exchanges**, **30-day USDT quote volume above a floor**, and **spread snapshot below a cap**. The volume floor and spread cap are **calibrated from the backfilled data, then frozen in a committed config with the date** — not set before seeing data. Every rejected coin shows the **failing rule and the actual number against the limit** (narrow vs wide miss). A **launch coin that fails is flagged for human decision, never auto-dropped**; removal is a human commit with a reason. — **Reversibility:** costly — changing thresholds or the universe changes which coins are admissible and invalidates downstream comparisons.
- **D-12:** **Spread is a snapshot, not a candle field.** Take several order-book readings across different times of day and use the **median**; label it a snapshot in the report. **"Admitted" means eligible (data and liquidity good enough to try signals), not profitable** — the backtester and paper trading still decide whether signals work.
- **D-13:** A **`screen` CLI command** prints the ranked table to stdout and writes a **dated Markdown report** `reports/screener-YYYY-MM-DD.md` (never overwrites prior runs; keep each small — one table per run). Each report is **stamped with the date, git commit, thresholds used and the reference-file hash**. The admitted universe lives in **`config/coin_universe.toml`**, validated at startup (refuse to run if a launch coin is missing or a coin has no reference exchange) and **never auto-edited** — the CLI may print "would add/remove", a person commits the change with a reason. Add a **`--no-write`** flag for dry runs.

### the agent's Discretion
- Exact per-field tolerance values, volume floor and spread cap are left to research/planning to calibrate from the real backfilled data, then freeze.
- Exact order-book snapshot count and times of day for the spread median.
- Pagination, retry/backoff and per-exchange rate-limit handling are research items (see ROADMAP research notes).
- Precise CLI output layout and the internal structure of the report table.

### Deferred Ideas (OUT OF SCOPE)
- Symbol-rename handling (e.g. MATIC→POL) — not in the launch/candidate set; treat as a research item if the universe later expands.
- Dashboard UI for the screener/reports — later UI phase; Phase 2 ships CLI + Markdown + committed config.
- Live streaming / gap repair — Phase 3; Phase 2 is historical backfill only.

</user_constraints>

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| DATA-01 | Backfill historical 1h/4h/1d candles for the 8 launch coins from Binance, Bybit and OKX | §Directive 1–3 (per-request caps, depth, pagination), §Architecture Patterns P1–P3, §Code Examples E1–E3 |
| DATA-03 | Re-run a backfill idempotently: identical stored data, no duplicates | §Pattern P5 (checksum + idempotency proof), §Code Examples E6; PK + `ON CONFLICT DO NOTHING` already enforced ([VERIFIED: alembic/versions/0002_candles.py:36]) |
| DATA-04 | Screener ranking launch set + candidates by volume, spread and data completeness | §Screener Design (quote-volume source per exchange, spread median, completeness math), §Code Examples E7–E8 |
| DATA-05 | Flag coins whose candles disagree materially across exchanges | §Cross-Exchange Disagreement Design (per-field tolerances, tiebreak, gap-vs-disagreement split), §Code Examples E9 |
| DATA-06 | Record one frozen reference exchange per coin and use it for signal generation | §Reference-Exchange Selection, §Config Validation (pydantic + tomllib), §Code Examples E10 |
</phase_requirements>

## Mandatory Research Directives — Answers

These four directives were user-mandated. Each is answered against current primary sources: the ccxt source (`python/ccxt/{okx,bybit,binance,base/exchange}.py`, fetched from `master` and read this session), official exchange docs, and PyPI.

### Directive 1 — Per-request candle limits, and what `limit` actually caps

| Exchange | Documented max per request | Documented default | ccxt client-side clamp | Oversized `limit` behaviour |
|---|---|---|---|---|
| Binance spot | **1,000** | 500 | `min(limit, 1000)` [VERIFIED: python/ccxt/binance.py:5045-5052] | **Silently clamps**, no error (`limit=1001` returned 1,000 with HTTP 200) [CITED: fincodelabs.com/en/blog/binance-historical-data-api] |
| Bybit v5 | **1,000** | 200 | passes `limitResolved` straight through [VERIFIED: python/ccxt/bybit.py:2792-2805] | **Silently clamps**, `retCode: 0` (`limit=1001` returned 1,000) [CITED: bybit-exchange.github.io/docs/v5/market/kline] [CITED: fincodelabs.com/en/blog/crypto-historical-data-download] |
| OKX v5 | **300** (recent *and* history) | 100 | `min(limit, 300)` [VERIFIED: python/ccxt/okx.py:2691,2696] | **Silently clamps**, `code: "0"` (`limit=301` returned 300) [CITED: fincodelabs.com/en/blog/crypto-historical-data-download] |

**Reconciling the Phase 2 connectivity observation (Bybit ~200 / OKX ~300 / Binance ~500).** The observation is an artifact of the probe, not the ceiling:

- `scripts/connectivity_test.py` asks Bybit for `limit=200` and Binance for `limit=500` explicitly — those are exactly the two documented *defaults*, so all it proved is that the default is honoured.
- OKX's probe asked for `limit=300`, which really is the ceiling.

Current ccxt also declares the caps in `describe()`: OKX `'fetchOHLCV': {'limit': 300, # regular candles (recent & historical) both have 300 max}` [VERIFIED: python/ccxt/okx.py:1495-1498]; Bybit `'fetchOHLCV': {'limit': 1000}` [VERIFIED: python/ccxt/bybit.py:1408-1410].

**What `limit` caps:** the number of bars *requested from one page*, not the total. `fetch_ohlcv(symbol, tf, since, limit)` returns at most `limit` bars and **does not paginate** unless `params['paginate'] = True`. Passing a huge `limit` gets you one clamped page, never the whole range — this is the single most common ccxt backfill bug (see `[CITED: github.com/ccxt/ccxt/issues/25679]`).

**A caveat worth honouring on Binance.** ccxt's own source comments: "binance docs say that the default limit 500, max 1500 for futures, max 1000 for spot markets / the reality is that the time range wider than 500 candles won't work right" [VERIFIED: python/ccxt/binance.py:5043-5044]. **Plan for `limit=500` on Binance**, not 1,000 — it costs more requests but matches the adapter's own guidance.

### Directive 2 — Historical depth: can the backfill actually reach 730 days?

**OKX is the exchange that needs a history endpoint — but only at 1h and 4h.** The current adapter computes, per request:

```python
historyBorder = now - (1439 * durationInMilliseconds)
if since < historyBorder:
    defaultType = 'HistoryCandles'
```

[VERIFIED: python/ccxt/okx.py:2711-2714]

So the recent `market/candles` endpoint covers only the latest **1,440 bars**; anything older is served by `market/history-candles`. That gives, per timeframe over a 730-day window:

| Timeframe | Bars needed (730 d) | OKX recent-endpoint coverage | History endpoint needed? | OKX first request type |
|---|---|---|---|---|
| 1h | 17,520 | 1,440 bars = **60 days** | **Yes** — oldest 16,080 bars | `HistoryCandles` |
| 4h | 4,380 | 1,440 bars = **240 days** | **Yes** — oldest 2,940 bars | `HistoryCandles` |
| 1d | 730 | 1,440 bars = **1,440 days** | **No** — 730 < 1,440 | `Candles` |

**Does ccxt route to it automatically?** Yes — the switch above is inside `fetch_ohlcv`, keyed on `since`. But the routing is *per request*, so a forward-paginating loop will start on `HistoryCandles` and flip to `Candles` once it crosses the 1,440-bar border. That is correct behaviour, but it means a single `fetch_ohlcv` call can return a different page size than the previous one if you rely on the default (`100` when `limit` is omitted). **Always pass an explicit `limit`.**

**How deep does each exchange actually go?**

| Exchange | Deepest observed/claimed 1d history | 730 days available? | Evidence |
|---|---|---|---|
| Binance spot | Back to listing (BTCUSDT: 2017) | Yes, all 13 coins | [CITED: developers.binance.com klines docs — startTime/endTime paginate the full series] |
| Bybit spot | Bybit spot launched **July 2021** (first pairs BTC/ETH/XRP/EOS); spot data vendors track from 2021-12 | Yes, all 13 coins | [CITED: cryptopotato.com (spot launch Jul 2021)] [CITED: docs.tardis.dev/historical-data-details/bybit-spot] |
| OKX spot | `history-candles` "from recent years"; a 2026 test retrieved **BTC-USDT daily back to Dec 2017** | Yes, all 13 coins | [CITED: okx.com/docs-v5/en#order-book-trading-market-data-get-candlesticks-history] [CITED: cryptomarkets.tools/tools/okx-api] |

**Young coins are not the risk the plan assumed.** SUI listed on Binance, OKX and Bybit the same day (2023-05-03) → ~43 months. TON listed on **Binance spot 2024-08-08** → ~28 months, still > 730 days [CITED: binance.com/en/square/post TON listing announcement]. From 2026-12-09, a 730-day window opens at 2024-12-10, so TON clears it on Binance.

**Fail-safe (mandatory, per the directive):** do **not** encode these dates as data. The backfill already produces the truth — the earliest stored `open_time` per `(exchange, instrument)` *is* the listing date on that venue. The screener must compute `first_bar`, `last_bar`, `expected_bars` and `completeness_pct` from stored rows, print the real shortfall, and fail the `≥1 year` rule with the actual number. Any pair the exchange does not list never appears in `load_markets()` and must be reported as "not listed", not as "missing data".

### Directive 3 — ccxt pagination and an explicit cost estimate

**Does `fetch_ohlcv(since, limit)` auto-paginate?** **No.** One call = one request = one page. Pagination is opt-in via `params`.

**Two ways to paginate, and one of them is a trap.**

- **Automatic (`params={'paginate': True}`):** ccxt uses *deterministic* pagination for OHLCV. `fetch_paginated_call_deterministic` defaults to `maxCalls = 10` [VERIFIED: python/ccxt/base/exchange.py:7716] and silently truncates when the cap is hit. OKX passes `maxEntriesPerRequest = 200` in this path [VERIFIED: python/ccxt/okx.py:2684], Bybit and Binance pass 1000. Ten calls at 200 entries = **2,000 bars** — 11% of a 1h 2-year window. To use it safely you must set `paginationCalls ≥ ceil(bars/page)` **and** `limit` ≥ page. That is an easy way to silently under-download.
- **Caller-controlled loop (recommended):** call `fetch_ohlcv(sym, tf, since, page)` repeatedly, advance `since = last_open_time + 1 interval`, stop on a short or empty page. Deterministic, resumable, loggable, and it lets you write each page to the DB before fetching the next.

**Per-exchange page sizes to plan with** (adapter limits × adapter guidance):

| Exchange | Plan page size | Why | ccxt pacing (`rateLimit`) |
|---|---|---|---|
| Binance | **500** | adapter comment says >500-bar ranges misbehave; `min(limit,1000)` anyway | 50 ms base; klines cost is `byLimit` → limit ≤499 costs 2, ≤1000 costs 5 [VERIFIED: python/ccxt/binance.py:47, 805] → 100 ms/req at 500 |
| Bybit | **1,000** | hard cap, default 200 | 20 ms [VERIFIED: python/ccxt/bybit.py:42] |
| OKX | **300** | hard cap on both endpoints | 110 ms [VERIFIED: python/ccxt/okx.py:48] |

**Documented rate-limit ceilings** (all per IP):

| Exchange | Documented limit | Basis | Headroom vs ccxt pacing |
|---|---|---|---|
| Binance spot | **6,000 request weight / minute**; klines weight 2 (ccxt models it as 1/2/5 by limit) | IP | ccxt at 500-bar pages: ~600 req/min × 2 = 1,200 weight/min = **20% of budget** |
| Bybit v5 | **600 requests / 5 s** = 120 req/s | IP | ccxt at 20 ms = 50 req/s = **42% of budget** |
| OKX v5 | `market/candles` **40 req / 2 s**; `market/history-candles` **20 req / 2 s** | IP, per endpoint | ccxt at 110 ms = 9.1 req/s = **91% of the history-candles budget** |

[CITED: fincodelabs.com/en/blog/binance-api-rate-limit (read 2026-11-04)] [CITED: bybit-exchange.github.io/docs/v5/rate-limit] [CITED: okx.com/docs-v5/en#order-book-trading-market-data-get-candlesticks-history] [CITED: cryptomarkets.tools/tools/okx-api]

**OKX is the throughput bottleneck** — its history endpoint allows 20 requests per 2 seconds and ccxt already paces at 9.1/s, i.e. it uses ~91% of the allowed rate. Do not "speed it up" by lowering `rateLimit`.

#### Cost estimate — 13 coins × 3 exchanges × 3 timeframes, 730 days each

Bars per pair: 1h = 17,520; 4h = 4,380; 1d = 730 → **22,630 bars per pair**.
Pairs: 13 × 3 = **39**. Total bars: **882,570**.

**Requests, by exchange and timeframe** (13 coins each):

| Exchange | Page | 1h (17,520 b) | 4h (4,380 b) | 1d (730 b) | Requests |
|---|---|---|---|---|---|
| Binance | 500 | ceil(17520/500)=36 → **468** | ceil(4380/500)=9 → **117** | ceil(730/500)=2 → **26** | **611** |
| Bybit | 1,000 | 18 → **234** | 5 → **65** | 1 → **13** | **312** |
| OKX | 300 | 59 → **767** | 15 → **195** | 3 → **39** | **1,001** |
| **Total** | | **1,469** | **377** | **78** | **1,924** |

For the D-03 subset (8 launch coins only) the same table scales by 8/13 → **~1,184 requests**.

**Wall-clock estimate.**

| Step | Basis | Estimate |
|---|---|---|
| Binance network | 611 req × ~0.4 s observed latency, pacing floor 0.1 s | **4 min** |
| Bybit network | 312 req × ~0.3 s | **1.5 min** |
| OKX network | 1,001 req × ~0.45 s (pacing floor 110 ms) | **7.5 min** |
| DB writes | 882,570 rows × ~0.2–0.5 ms per `upsert_closed` round-trip, batched per page | **3–7 min** |
| **Total** | | **~16–20 min** (call it 15–30 min with retries/backoff) |

Observed per-request latency in the Phase 1 connectivity run was **0.85–8.6 s with multi-second outliers** [VERIFIED: .planning/STATE.md:128]. If the outlier tail is common rather than exceptional, the network total can double; budget **up to ~45 min**.

**Is "a few minutes per pair" realistic?** Per pair the network leg is ~1–1.5 min (125 requests) plus ~11 s of writes — so **"a few minutes per pair" is roughly right, and the full 39-pair backfill is ~20–30 minutes, not hours and not seconds.** The correct plan-level statement is: *the whole backfill is a single ~30-minute one-shot job that must be resumable and progress-logged*, not a per-pair interactive loop. The 1h leg is 76% of all requests; the OKX 1h leg alone is 40%.

**Consequence for D-01 (per-row writes).** ~883k function round-trips is the same order of magnitude as the network cost, so per-row `upsert_closed` does **not** make the backfill unacceptably slow. D-01 stands as written; the "measure first" escape hatch is not needed. Do measure it in the first plan anyway and log rows/second.

### Directive 4 — OKX daily alignment (`1Dutc`), verified in the adapter source

The adapter does exactly what D-07 asserts:

```python
timezone = self.safe_string(options, 'timezone', 'UTC')
bar = self.safe_string(self.timeframes, timeframe, timeframe)
if (timezone == 'UTC') and (duration >= 21600):  # if utc and timeframe >= 6h
    bar += timezone.lower()
```

[VERIFIED: python/ccxt/okx.py:2688-2700]

With `timeframes['1d'] = '1D'` [VERIFIED: python/ccxt/okx.py:197] and `duration('1d') = 86400 ≥ 21600`, the request carries **`bar=1Dutc`**. `1h` (3,600 s) and `4h` (14,400 s) are both under 21,600 s, so they send `1H` / `4H` with no suffix — and since UTC+8 midnight is a whole 4-hour multiple of the UTC epoch, the 4h grid is identical either way.

Two independent confirmations remain useful because the suffix is a *default*, not a hard-coded value:

1. **Empirical test (D-08):** fetch 1d and 1h for one OKX coin and assert `open_time_ms % 86_400_000 == 0` for every daily bar, then rebuild one day from its 24 hourly bars.
2. **Database backstop:** the Phase 1 guard rejects an unaligned `open_time` outright — a `1D` (UTC+8) bar at 16:00 UTC has `extract(epoch) % 86400 = 57600 ≠ 0` and is refused. **If the suffix ever silently stops being applied, the backfill fails loudly on the first daily bar rather than storing a misaligned series.**

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|---|---|---|---|
| Historical candle fetch (pagination, rate limiting, retry) | **Ingest adapter (backend process)** | — | I/O-bound, credential-free public REST; belongs in a long-lived process, never in a request handler |
| Exchange-specific field mapping (native symbol, quote-volume column, timeframe token) | **Ingest adapter** | — | The only place where exchange quirks are allowed to exist; keeps the domain/DB layer exchange-agnostic |
| Candle persistence | **Database** (`upsert_closed`, SECURITY DEFINER) | — | Phase 1 D-07: the DB is the write gate; no application code may `INSERT` into `candles` |
| Closed-candle / UTC-alignment enforcement | **Database** | Ingest (pre-filter) | Structural guard in PL/pgSQL; the adapter may skip a forming bar cheaply, but correctness does not depend on it |
| Backfill orchestration + progress reporting | **CLI (backend)** | — | D-03: one command, stdout summary, exit codes |
| Checksum / idempotency proof | **Database** (aggregate query) | CLI (formatting) | The checksum must be computed from stored rows, not from the in-memory fetch, or it proves nothing |
| Completeness / volume ranking (screener) | **Database read (app role)** | CLI (formatting) | Derived only from stored candles; no network dependency for the core ranking |
| Spread snapshot | **Ingest adapter** (order book fetch) | Screener (aggregation) | Live order book is the only source; median aggregation is offline |
| Reference-exchange selection | **Screener (pure function over row-derived metrics)** | Committed config file | Deterministic rule over measured inputs; the *output* is a human-committed artifact |
| Cross-exchange disagreement detection | **Offline comparator (pure functions)** | CLI/report | Reads stored candles only; tolerance config is committed |
| Config validation (`reference_exchanges.toml`, `coin_universe.toml`) | **Application startup (shared library)** | CLI | Must fail the same way for the API, the workers and the CLI — one loader, called from every entry point |
| Markdown report writing | **CLI** | — | Filesystem artifact, not a service concern |

**Tier-takeaway for the planner:** the only new *runtime* tier is a REST adapter. Everything else is either a pure function over stored rows or a config loader. Nothing in this phase belongs in the FastAPI request path.

## Standard Stack

### Core

| Library | Version | Purpose | Why Standard |
|---|---|---|---|
| `ccxt` | **4.5.94** ([VERIFIED: PyPI JSON API — uploaded 2026-11-23, `requires_python >=3.10`]; newest release ≥14 days old as of 2026-12-10 per the user's quarantine rule) | Unified exchange REST client (already chosen; `ccxt.pro` is bundled, no separate package) | Single client for all three exchanges; the adapter source read this session confirms the OKX history-endpoint switch, timezone suffix and per-exchange caps |
| Python `tomllib` | stdlib (3.11+) | Parse the two committed TOML configs | Read-only, zero dependency; the repo runs 3.12.3 ([VERIFIED: .venv/bin/python `sys.version`]) |
| `pydantic` | **2.14.4** ([VERIFIED: installed `pydantic.VERSION`]) | Schema for the two TOML files | Already the project's validation layer (pydantic-settings underneath) |
| `pydantic-settings` | **2.16.4** ([VERIFIED: installed package version]) | Settings; exposes `TomlConfigSettingsSource` if a settings-native route is preferred | Already in `pyproject.toml`; `TomlConfigSettingsSource` confirmed importable in the venv this session |
| `SQLAlchemy` (asyncio) | **2.1.10** ([VERIFIED: installed dist-info]) | `text()` + bound params for every query | Established pattern in `app/cli.py` |
| `asyncpg` | **0.32.0** ([VERIFIED: installed dist-info]) | Driver under SQLAlchemy | Phase 1 choice |

### Supporting

| Library | Version | Purpose | When to Use |
|---|---|---|---|
| `argparse` (stdlib) | — | New `backfill` / `screen` subcommands | Extend the existing `app.cli.main` parser; no new CLI framework |
| `hashlib` (stdlib) | — | Config-file hash logged with every run (D-06) | Compute `sha256` of the TOML bytes, print a short prefix in every report |
| `statistics` (stdlib) | — | Median spread, percentile calibration | Avoids pulling numpy into report code |
| `pytest-asyncio` | already a dev dep | Async ingest/DB tests | `asyncio_mode = "auto"` is already configured |

### Alternatives Considered

| Instead of | Could Use | Tradeoff |
|---|---|---|
| `ccxt` unified `fetch_ohlcv` | Raw `httpx` calls to each exchange | More code, three response parsers, three pagination schemes; ccxt already handles symbol mapping and pacing. **Rejected** — but see the raw-endpoint note below, which *is* required for quote volume |
| `params={'paginate': True}` | Caller-controlled loop | Auto-pagination silently truncates at 10 calls; the loop is more code but observable and resumable. **Use the loop** |
| `pydantic.BaseModel` + `tomllib` | `pydantic_settings.TomlConfigSettingsSource` | The settings source is ergonomic for flat settings but awkward for a list-of-records map with cross-field rules. **Use `BaseModel` + `tomllib` for the map, keep `Settings` for DSNs** |

**Installation**

```bash
uv add ccxt
# pin the resolution in uv.lock; do not float it — D-07 depends on adapter behaviour
uv lock --upgrade-package ccxt   # only deliberately
```

**Version verification:**

```bash
uv run python -c "import ccxt; print(ccxt.__version__)"
```

## Package Legitimacy Audit

Run via `gsd-tools query package-legitimacy check --ecosystem pypi ccxt` on 2026-12-09.

| Package | Registry | Age | Downloads | Source Repo | Verdict | Disposition |
|---|---|---|---|---|---|---|
| `ccxt` | PyPI | Latest release 4.5.96 published **2026-12-04** (5 days old); package itself has released continuously for years | not exposed to the gate | `github.com/ccxt/ccxt` (via `project_urls.Homepage` = ccxt.com, docs → github.com/ccxt/ccxt/wiki) | **[SUS]** — reasons: `too-new`, `unknown-downloads` | **Flagged** — planner must add a `checkpoint:human-verify` before install |

**Why the SUS verdict is a false positive here, and what to do about it** `[ASSUMED]` (A7). The gate's `too-new` signal reads the *latest release timestamp*, not package age; ccxt ships multiple releases per month, so any current version looks "new". `unknown-downloads` is because PyPI exposes no download counter to the seam. Independent corroboration: `/ccxt/ccxt` on Context7 (High source reputation, 42,834 code snippets), official docs at `docs.ccxt.com` and `github.com/ccxt/ccxt/wiki`, and the project's own `scripts/connectivity_test.py` which already made successful unauthenticated calls to all three exchange APIs. **Treat as approved-with-checkpoint:** the checkpoint exists to record that a human looked, not because the package is suspect.

**Packages removed due to [SLOP] verdict:** none.
**Packages flagged as suspicious [SUS]:** `ccxt` (see above).

No other new third-party package is required. Everything else this phase needs (`tomllib`, `hashlib`, `statistics`, `argparse`, `asyncio`, `decimal`) is standard library.

## Architecture Patterns

### System Architecture Diagram

```
                    ┌──────────────────────── config/ ────────────────────────┐
                    │ reference_exchanges.toml     coin_universe.toml         │
                    └───────────────┬─────────────────────────┬───────────────┘
                                    │  (loaded + validated at startup; refuse to boot on error)
                                    ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│ CLI  python -m app.cli backfill | screen                                     │
│  exit codes: 0 ok · 1 unexpected · 2 error                                   │
└───────┬───────────────────────────────────────────────────────────────┬──────┘
        │ backfill                                                      │ screen
        ▼                                                               ▼
┌─────────────────────────────┐                          ┌──────────────────────────────┐
│ Backfill orchestrator       │                          │ Screener (pure)              │
│  for pair in pairs:         │                          │  reads candles (app role)    │
│   for tf in 1h/4h/1d:       │                          │  → completeness %            │
│     page loop ──────────────┼──┐                       │  → 30d quote volume          │
└─────────────────────────────┘  │                       │  → spread median (snapshot)  │
                                 │                       │  → admission rules           │
                                 ▼                       └───────────┬──────────────────┘
                  ┌──────────────────────────────┐                   │
                  │ Exchange adapter (per venue) │                   │
                  │  ccxt client, enableRateLimit│                   │
                  │  page size 500 / 1000 / 300  │                   │
                  │  retry+backoff, resume since │                   │
                  └───────────┬──────────────────┘                   │
                              │ raw rows [ts,o,h,l,c,v]              │
                              ▼                                      │
                  ┌──────────────────────────────┐                   │
                  │ Decimal(str(x)) at boundary  │                   │
                  │ skip bar if close > now()    │                   │
                  └───────────┬──────────────────┘                   │
                              │ per row, batched txn                 │
                              ▼                                      │
        ┌────────────────────────────────────────────┐               │
        │ Postgres: SELECT upsert_closed(...)        │               │
        │  NULL gate → known tf → ALIGNMENT →        │               │
        │  CLOSED gate → compare/warn → INSERT       │               │
        │  ... ON CONFLICT DO NOTHING                │               │
        │ ingest role: EXECUTE only                  │               │
        └───────────────────┬────────────────────────┘               │
                            │                                        │
                            ▼                                        ▼
        ┌────────────────────────────────────────────┐   ┌──────────────────────────┐
        │ public.candles  PK(exch,inst,tf,open_time) │──▶│ Cross-exchange comparator │
        └────────────────────────────────────────────┘   │  per-field vs reference   │
                                                         │  third-exchange tiebreak  │
                                                         └──────────┬───────────────┘
                                                                    ▼
                                                 reports/screener-YYYY-MM-DD.md
                                                 reports/disagreement-YYYY-MM-DD.md
```

Data flow for the primary use case (`backfill` → `screen` → `report`): config validates at startup → the orchestrator resolves canonical instruments through `instrument_symbols` → each page is converted with `Decimal(str(x))` at the boundary and pushed straight into `upsert_closed` inside a transaction → the guard accepts or rejects per row → the screener then reads only stored rows, so every reported number is reproducible from the database.

### Recommended Project Structure

```
app/
├── cli.py                      # extend: add `backfill` and `screen` subparsers
├── config.py                   # add the two TOML paths (optional) alongside the DSN fields
├── ingest/
│   ├── __init__.py
│   ├── adapters.py             # per-exchange: page size, native symbol, timeframe token, quote-volume column
│   ├── paginate.py             # pure: next_since(...) / page planning, unit-testable
│   ├── backfill.py             # orchestration + upsert batching + progress lines
│   └── book.py                 # order-book spread snapshot
├── screener/
│   ├── metrics.py             # pure: completeness, quote volume, spread median
│   ├── rules.py               # pure: admission rules → AdmissionResult(reasons, actual, limit)
│   └── report.py              # Markdown rendering + stamping
├── compare/
│   ├── align.py               # UTC-grid join, gap vs disagreement classification
│   └── tolerances.py          # per-field tolerance application + third-exchange tiebreak
├── configs/                    # NEW: committed-config loaders
│   ├── reference.py           # pydantic model + tomllib loader + hash
│   └── universe.py
config/
├── reference_exchanges.toml    # artifact (committed)
├── coin_universe.toml          # artifact (committed)
└── screening_thresholds.toml   # calibrated floor/cap + tolerances + calibration date
reports/                        # dated markdown, never overwritten
tests/
├── fixtures/                   # saved REAL responses (json), never generated fakes
└── integration/                # @pytest.mark.db, uses existing conftest
```

**Why `app/configs/` and not `app/config.py`:** `app/config.py` is a pydantic-settings `BaseSettings` singleton for DSNs, deliberately tolerant of missing values. The two new files are *hard* requirements with cross-file rules — mixing them into `Settings` would make "optional" and "must exist" indistinguishable.

### Pattern P1: Per-exchange adapter as the only quirk boundary

**What:** one small object per venue exposing `page_size`, `timeframe_token(tf)`, `native_symbol(instrument)`, `fetch_page(symbol, tf, since, limit)`, `fetch_quote_volume(symbol, days)`.
**When to use:** always — it is the seam that keeps `binance`-specific knowledge out of the orchestrator.
**Why:** the three venues disagree on page size (500/1000/300), on where quote volume lives (index 7/6/7), and on whether a history endpoint is needed.

### Pattern P2: Caller-controlled page loop with an explicit resume cursor

**What:** loop `since`, one page at a time, flushing to the DB before the next call; stop on a short/empty page; persist nothing about progress beyond the rows themselves.
**When to use:** all backfill.
**Why:** auto-pagination silently truncates (10-call default); streaming per page keeps memory flat at ~1,000 bars instead of 17,520, and makes "re-run" the resume mechanism exactly as D-03 specifies.

### Pattern P3: Pure pagination planner, tested without a network

**What:** `plan_pages(since_ms, until_ms, timeframe, page_size) -> list[(since, limit)]` and `is_done(page_len, page_size)`.
**When to use:** every adapter.
**Why:** off-by-one errors at page boundaries are the highest-frequency backfill bug (re-fetching the boundary bar forever, or skipping one bar per page). A pure function makes them cheap to test.

### Pattern P4: Metrics derived from stored rows, never from the fetch

**What:** the screener and the checksum query read `public.candles` through the app role; nothing is computed from the in-flight page buffer.
**When to use:** all reporting.
**Why:** a checksum computed from what the API returned proves the API is stable, not that the database is correct. Success criterion #1 is about *stored* data.

### Pattern P5: Idempotency proof as a first-class command

**What:** `backfill --checksum-only` (or equivalent) prints, per `(exchange, instrument, timeframe)`: `count`, `min(open_time)`, `max(open_time)`, and a deterministic digest.
**When to use:** after every backfill, and in the acceptance test.
**Why:** "run it twice, compare" needs a stable, cheap digest; `count(*)` alone misses value drift.

### Pattern P6: Committed config as a validated value object with a hash

**What:** `ReferenceMap` pydantic model, loaded from TOML, whose `sha256` of the raw bytes is logged with every run.
**When to use:** before any signal, screener or comparator work.
**Why:** D-06 requires results to trace to the exact map used; the hash is the link.

### Anti-Patterns to Avoid

- **`params={'paginate': True}` without raising `paginationCalls`:** silently returns 2,000 bars at OKX (200 × 10) and calls it done.
- **Accumulating a whole pair's history in a DataFrame before writing:** 17,520 rows is survivable now and 10× that is not; stream per page.
- **Deriving "can this pair reach 730 days?" from a hard-coded listing-date table:** the table goes stale and the fail-safe is bypassed. Derive from `min(open_time)`.
- **Computing quote volume as `close × volume`:** an approximation that will disagree with exchange-published turnover (and Bybit's `volume` is base units while OKX's unified `volume` is contract units for some market types). Use the exchange's own quote-volume field.
- **Joining candles across exchanges on a naive date string:** Phase 1 stored `timestamptz`; join on the exact `open_time` instant.
- **Averaging prices across exchanges "to be safe":** explicitly forbidden by success criterion #4.
- **Adding a `backfill_runs` table:** it would need an `INSERT` grant, breaking the "no runtime role writes candles-adjacent state" model. Keep run summaries in stdout + report files.
- **Letting the screener rewrite `reference_exchanges.toml`:** D-06 says warn on drift, never edit.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---|---|---|---|
| Pagination across 3 exchanges | Three bespoke cursor schemes | ccxt `fetch_ohlcv` + a caller loop; ccxt already maps `since` → `start`/`before`/`after` correctly per venue | OKX's `after`/`before` semantics are inverted relative to intuition and already correct inside ccxt; Bybit needs `start` rounded to the interval boundary (ccxt does this, issue #26736) |
| Rate-limit pacing | A sleep-and-pray loop | `enableRateLimit=True` with the per-exchange `rateLimit` (50/20/110 ms) | ccxt also multiplies by endpoint weight on Binance (`byLimit`), which a hand-rolled limiter would miss |
| TOML parsing | A regex/ini parser | `tomllib` (stdlib) | Committed config must be unambiguous; TOML is typed and stdlib-supported |
| Config schema validation | `assert` chains in the loader | `pydantic` v2 models with `model_validator` for cross-field rules | Error messages must name the file, the coin and the rule; pydantic gives that for free |
| Candle dedupe / closed-bar enforcement | Application-side `if` checks | `upsert_closed` | D-01/D-07; the DB guard is the only thing that cannot be bypassed |
| Order-book spread | Mid-price from candles | `ccxt.fetch_order_book(symbol, limit=5)` → best bid/ask | Candles do not carry spread; D-12 labels it a snapshot for this reason |
| Percentile/median calibration | Hand-rolled sort maths with edge cases | `statistics.median` / `statistics.quantiles` | Correct on even-length input, documented interpolation |
| Markdown tables | String concatenation with manual padding | `textwrap`/`str.ljust` helpers, or a tiny `format_table(rows)` reused by every report | Column-width bugs are pure noise in a report whose value is legibility |

**Key insight:** every one of these has a subtle failure mode that only shows up on real data (an off-by-one page boundary, a mis-signed OKX cursor, a silently truncated pagination). Using the library's implementation and testing the *pure* parts around it is strictly cheaper than re-deriving the protocol.

## Screener Design (DATA-04)

### 30-day USDT quote volume — the field is NOT in unified ccxt

`ccxt.fetch_ohlcv` returns `[[ts, o, h, l, c, v], ...]` — six numbers, no `info`. The quote-volume column is discarded by `parse_ohlcv`:

```python
volumeIndex = 5 if (type == 'spot') else 6
return [safe_integer(ohlcv,0), ..., safe_number(ohlcv, volumeIndex)]
```

[VERIFIED: python/ccxt/okx.py:2644-2652]

So quote volume must come from the **raw response**, which each venue exposes at a different index:

| Exchange | Raw kline array | Quote-volume index | Evidence |
|---|---|---|---|
| Binance | `[openTime, o, h, l, c, vol, closeTime, quoteAssetVolume, trades, ...]` | **7** | `"0.55490906"` at index 7 in the adapter's own response comment [VERIFIED: python/ccxt/binance.py:5109] |
| Bybit | `[startTime, o, h, l, c, volume(base), turnover(quote)]` | **6** | "`> list[6]`: Turnover … unit is quote coin, e.g. USDT" [CITED: bybit-exchange.github.io/docs/v5/market/kline] |
| OKX | `[ts, o, h, l, c, vol, volCcy(base), volCcyQuote, confirm]` | **7** | `"62800", // quote volume` in the adapter comment [VERIFIED: python/ccxt/okx.py:2630-2641] |

**Recommended method:** one raw-endpoint call per `(coin, exchange)` for the last ~32 daily bars, sum the quote-volume column over 30 completed bars. *The 30-bar window and the ~32-bar fetch are a judgement call, not an exchange-defined standard — the field indices above are verified, the window length is `[ASSUMED]` (A6).*

```python
# Binance
raw = exchange.publicGetApiV3Klines({"symbol": "BTCUSDT", "interval": "1d", "limit": 32})
quote = sum(Decimal(row[7]) for row in raw[:-1])      # drop the forming bar
# Bybit
raw = exchange.publicGetV5MarketKline({"category": "spot", "symbol": "BTCUSDT", "interval": "D", "limit": 32})
quote = sum(Decimal(row[6]) for row in raw["result"]["list"])
# OKX
raw = exchange.publicGetMarketCandles({"instId": "BTC-USDT", "bar": "1Dutc", "limit": 32})
quote = sum(Decimal(row[7]) for row in raw["data"])
```

39 extra requests total (~10 s) and it uses the exchange's own definition of quote volume. **Fallback** (documented, less exact): `Σ(close_i × volume_i)` over the 30 stored daily bars — label it "approximated" in the report so nobody compares it to the exact number later.

**Normalization note (PITFALLS.md "adjusted vs raw volume"):** all 13 instruments are `*_/USDT`, so quote volume is already USDT — no FX conversion. If a non-USDT quote pair is ever added, convert via the quote/USDT daily close and say so in the report.

### Completeness percentage

Per `(exchange, instrument, timeframe)`:

```
expected_bars = floor((last_closed_open_time - first_bar_open_time) / tf) + 1
completeness  = actual_bars / expected_bars
```

Use the **observed** first bar, not the window start, so a short history does not masquerade as 300 gaps. Then apply the D-11 `≥1 year` rule separately on `last - first`. Keep the two numbers distinct in the report: **`history_days` and `completeness_pct`** — a coin can have 400 days at 100% and still fail the 1-year rule, and that must read as two different facts.

### Spread snapshot

`fetch_order_book(symbol, limit=5)`; `spread_bps = (ask0 - bid0) / mid * 10_000` where `mid = (ask0 + bid0) / 2`. Take **5 readings** spread across the day (e.g. 00:00, 06:00, 12:00, 18:00 UTC plus one convenience run) and report the **median**, labelled `spread_snapshot_bps (median of N, <date>)`. Rate-limit cost is trivial (Binance depth weight 5, OKX books 40 req/2 s, Bybit under the 600/5 s IP cap). Guard for an empty book (`ConnectionError`/`ExchangeError`) and record `n/a` rather than zero — a zero spread would wrongly pass the cap.

### Admission rules as data, not control flow

Return a structured result per coin so the report can print *which* rule failed and by how much:

```python
@dataclass(frozen=True)
class RuleResult:
    name: str            # "history>=365d" | "completeness>=99pct" | "listed>=2of3" | "volume>=floor" | "spread<=cap"
    passed: bool
    actual: Decimal | int | float
    limit: Decimal | int | float
    unit: str            # "days" | "%" | "exchanges" | "USDT" | "bps"
```

A rejected coin prints `history>=365d: FAIL 212 days vs 365 (wide miss)` — the narrow/wide distinction D-11 asks for is `abs(actual-limit)/limit <= 0.10` → "narrow miss". Launch coins that fail are marked `FLAGGED FOR HUMAN DECISION`, never dropped.

### Threshold calibration (the agent's discretion, made reproducible)

Do not invent a floor. Run the screener once against real data with no thresholds, dump the distribution, and pick:

- **volume floor** — the 25th percentile of the 8 launch coins' reference-exchange 30-day quote volume (so a typical launch coin clears it with headroom, and a structurally illiquid candidate fails).
- **spread cap** — the 75th percentile of the launch coins' median spread, or `2 × median` if the distribution is tight.
- **completeness** — fixed at 99% by D-11/D-05; do not calibrate.
- **history** — fixed at 365 days by D-11; do not calibrate.

Freeze the chosen numbers into `config/screening_thresholds.toml` **with the calibration date and the git SHA of the data state**. The calibration step is a one-off human-supervised run whose output is a commit — never a runtime side effect.

> The *method* is a recommendation, not a measured fact: the specific percentile choices (25th for volume, 75th for spread) are `[ASSUMED]` — no authoritative source prescribes them, and the first calibration run may justify different cut points. What is **not** assumed is that the numbers must come from data rather than invention (D-11).

## Cross-Exchange Disagreement Design (DATA-05)

### The alignment grid

Compare on `open_time` exactly. Phase 1 has no `close_time` column — it is derived ([VERIFIED: alembic/versions/0002_candles.py:8-9: "No close_time column: the close time is derived everywhere from open_time + timeframe_interval(timeframe)"]). So:

```sql
SELECT exchange, instrument, timeframe, open_time, open, high, low, close
FROM public.candles
WHERE instrument = :instrument AND timeframe = :timeframe
  AND open_time BETWEEN :since AND :until
```

and pivot in Python keyed on `open_time`. Because the guard rejects unaligned rows, an exact-instant join is safe — and if OKX ever stored a `1D` (UTC+8) bar it could not have entered at all.

### Three outcomes per `(instrument, timeframe, open_time)`

| Condition | Classification | Report column |
|---|---|---|
| Reference bar present, others absent | **gap** | `gap:<exchange>` — never a disagreement |
| All three present, all pairwise within tolerance | agree | (not reported) |
| Exactly one differs beyond tolerance, other two agree | **disagreement, named** | `suspect:<exchange>` |
| All three differ beyond tolerance | **disagreement, ambiguous** | `no-blame` |

Per-field, per D-09: `close` tight, `high`/`low` looser, `open` in between. Express each tolerance in **basis points of the reference price** rather than absolute currency — absolute tolerances break the moment BTC is included alongside DOGE.

### Calibration

On the stored 2-year data, for each timeframe compute the distribution of `|(p_exchange - p_ref) / p_ref| × 10_000` per field. Take:

- `close`: the **p99.9** of the observed distribution (a genuine disagreement is rarer than 1-in-1,000).
- `high` / `low`: the **p99.5 × 1.5** (extremes legitimately differ by a tick or two — the wick may be defined by a trade one venue recorded and another did not).
- `open`: the **p99.9**, same as close.
- Floor every tolerance at a small non-zero value (e.g. `close ≥ 5 bps`) so a quiet market with near-identical prices does not produce a zero-width band that flags floating-point noise.

Freeze into `config/screening_thresholds.toml` alongside the admission thresholds, with the calibration date.

> The percentile constants above (p99.9, p99.5 × 1.5, the 5 bps floor) are `[ASSUMED]` starting points, not standards — no exchange or regulator defines them, and they must be re-derived from real data at calibration time. The `2 × median` spread alternative and the 5-readings cadence in §Spread snapshot are likewise `[ASSUMED]`. Only the *relative* ordering (`close` tighter than `high`/`low`, gaps excluded from disagreement) follows from the data model and is verified.

### Tiebreak logic as a pure function

```python
def classify(prices: dict[str, Decimal], ref: str, tol_bps: int) -> tuple[str, str | None]:
    """Returns (verdict, suspect). verdict in {"agree","suspect","ambiguous"}."""
```

- Build the pairwise disagreement matrix.
- If `ref` is the odd one out but the two non-reference venues agree with each other → `suspect = ref` (this is the case that proves the tool is not reference-blind).
- If exactly one venue is the odd one out → `suspect = that venue`.
- Otherwise → `("ambiguous", None)`.

This is where a "reference-only" comparison would quietly lie: if the reference itself is the broken venue, a reference-only check blames nobody.

### Acceptance tests (D-10)

- **(a) Perturbation:** take a stored clean window, inject one spiked `high` and one shifted `close` on one exchange, assert the comparator returns exactly those two rows and nothing else. Perturb in memory or in the test DB, then roll back.
- **(b) Calm window:** run on a real quiet weekend window and assert the false-positive rate is under a documented bar (e.g. <0.1% of compared bars). Record the observed rate in the report so drift is visible later.

## Reference-Exchange Selection (DATA-06)

Deterministic pipeline over measured inputs:

```
for coin in universe:
    eligible = [ex for ex in EXPLICIT_ORDER if completeness(ex, coin) >= 0.99]
    if not eligible:            -> NO_ELIGIBLE_EXCHANGE  (report; human decides)
    ranked   = sort(eligible, key=(-quote_volume_30d_usdt, spread_snapshot_bps))
    chosen   = ranked[0]
    assert chosen is not None and EXACTLY ONE per coin
```

`EXPLICIT_ORDER` must be a **stable, documented tie-break order** (e.g. `binance, bybit, okx`) used only when volume *and* spread are identical — otherwise iteration order of a dict silently decides the reference, which is exactly the non-determinism D-11 forbids.

**Anti-correlation check (D-05's October-incident concern).** After selection, print a distribution: how many coins each venue ended up with. If one venue wins >70% of the 13 coins, print a warning. Do **not** auto-diversify — the rule is the rule — but surface the concentration so a human sees it.

**Overrides.** An override row must carry a non-empty `reason`; the validator rejects a row whose exchange is not the volume-rule winner *and* has no reason. Log every override at startup so it cannot hide.

## Config Validation (D-06, D-13)

**Shape** (one line per coin, per D-06):

```toml
# config/reference_exchanges.toml
frozen_at = "2026-12-10"

[coins.BTC]
exchange            = "binance"
frozen_date         = "2026-12-10"
quote_volume_30d    = "4823000000"
completeness_pct    = "99.98"
spread_snapshot_bps = "0.8"
# override_reason   = "manual: only venue with full 2y on this coin"
```

**Validation rules to encode** (all as pydantic `model_validator`s so the error names the coin):

1. Every coin in `coin_universe.toml` that is `role = "launch"` has exactly one entry here.
2. `exchange ∈ {binance, bybit, okx}` — an enum, so a typo fails at parse time.
3. `frozen_date` parses as ISO date and is not in the future.
4. `completeness_pct >= 99` — an entry below the eligibility gate is a contradiction.
5. `quote_volume_30d > 0`, `spread_snapshot_bps >= 0`.
6. Any entry that is not the volume-rule winner carries a non-empty `override_reason`.
7. `coin_universe.toml`: every admitted coin has a reference entry; no reference entry names a coin absent from the universe.

**Loader shape:** `tomllib.load(open(path,"rb"))` → `ReferenceMap.model_validate(raw)` → return `(model, sha256(raw_bytes)[:12])`. Errors raise a `ConfigError` naming the file and coin; the CLI catches it and exits `2` (consistent with the Phase 1 exit contract). The API/worker startup calls the same loader so "app refuses to boot" is one code path, not three.

**Do not** put these in `app/config.py::Settings`. `Settings` is deliberately tolerant of missing values so a container can boot with only its own DSN; merging a hard-required map into it makes "optional" and "must exist" indistinguishable and breaks `pytest -m "not db"` collection.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|---|---|---|---|---|
| Python | everything | ✓ | 3.12.3 | — (repo `requires-python >=3.12`) |
| `ccxt` | DATA-01 | ✗ — **not in `pyproject.toml` or the venv** | target 4.5.94 | none; must be added |
| PostgreSQL (Compose) | writes/reads/tests | ✓ (Phase 1 delivered) | 18 | — |
| `pydantic` / `pydantic-settings` | config validation | ✓ | 2.14.4 / 2.16.4 | — |
| `tomllib` | config parse | ✓ | stdlib | — |
| Binance public REST (`api.binance.com`) | DATA-01 | ✓ from this machine 2026-12-05 | weight header `X-MBX-USED-WEIGHT-1M` present | `data-api.binance.vision` via `urls.api.public` override |
| Bybit public REST | DATA-01 | ✓ 2026-12-05 | — | — |
| OKX public REST | DATA-01 | ✓ 2026-12-05 | — | — |
| `git` (for the commit SHA stamp) | D-13 report stamp | ✓ | — | print `unknown` rather than fail |

**Missing dependencies with no fallback:**
- `ccxt` — the phase cannot fetch anything without it. Add it in the first plan and gate the install behind the `checkpoint:human-verify` the package audit requires.

**Missing dependencies with fallback:**
- Binance reachability from the **VPS** region is still unproven (only this machine was tested) `[ASSUMED]` (A5). Fallbacks: `data-api.binance.vision` for market data, then degrade to Bybit + OKX and let the screener report Binance as unavailable per coin. **Never silently substitute one exchange's prices for another** — that would violate success criterion #4.

## Common Pitfalls

### Pitfall 1: Auto-pagination silently truncating the window
**What goes wrong:** `fetch_ohlcv(sym, '1h', since_2y_ago, 1000, {'paginate': True})` returns 2,000 OKX bars and looks successful. The dataset is 11% complete and every downstream number is wrong but plausible.
**Why it happens:** `fetch_paginated_call_deterministic` defaults to `maxCalls = 10` and truncates rather than erroring [VERIFIED: python/ccxt/base/exchange.py:7716-7717].
**How to avoid:** caller-controlled loop; or if auto-pagination is used, set `paginationCalls = ceil(bars/page)` explicitly.
**Warning signs:** a pair's `count` is suspiciously round (2,000 / 10,000); every 1h pair has the same row count regardless of listing date.

### Pitfall 2: Off-by-one at the page boundary
**What goes wrong:** advancing `since` by the last bar's timestamp (not `+ 1 interval`, or `+ 1 ms`) either re-fetches the boundary bar forever (infinite loop) or skips one bar per page (≈ 18 gaps per pair).
**Why it happens:** each exchange interprets `since` differently — Binance includes the bar containing `startTime`, Bybit rounds `start` up to the interval boundary, OKX needs `before = since-1`.
**How to avoid:** let ccxt translate `since` (don't hand-build `startTime`), advance with `last_open_time + tf_ms`, and unit-test the planner.
**Warning signs:** the loop never terminates; completeness = 99.9% with a perfectly regular gap pattern.

### Pitfall 3: Trusting the forming bar
**What goes wrong:** every page's last element is a still-forming candle; `upsert_closed` rejects it (loud, correct) and the run aborts — or, if the run started near a boundary, the whole page fails on paging because the rejected row rolled back the transaction.
**Why it happens:** REST always returns the in-progress candle as the newest row.
**How to avoid:** pre-filter client-side with `close_time = open_time + tf <= now()` before calling the function; never let a guard rejection roll back a page of good rows.
**Warning signs:** `23514` on the first page of every timeframe; the newest bar's volume is tiny.

### Pitfall 4: `limit` silently clamped, so the page size in the code is a lie
**What goes wrong:** the loop is written for 1,000-bar pages against OKX; every page is 300 bars, so `is_done = len(page) < page_size` never trips and the loop hammers the history endpoint until rate-limited.
**Why it happens:** the exchange clamps; the client never learns.
**How to avoid:** read the size from the adapter constant (500/1000/300) and terminate on `len(page) < adapter.page_size or not page`.
**Warning signs:** OKX backfills take far longer than estimated and end in a 50011 rate-limit error.

### Pitfall 5: OKX daily bars landing on the UTC+8 grid
**What goes wrong:** daily bars arrive at 16:00 UTC; either the import errors out (guard) or, if the guard were absent, every daily series is shifted by 8 hours and every cross-exchange daily comparison flags all three venues.
**Why it happens:** OKX's default `1D` is UTC+8; only `1Dutc` is midnight-aligned.
**How to avoid:** keep `options['fetchOHLCV']['timezone'] = 'UTC'` explicit rather than relying on the default, pin ccxt, and keep the D-08 boundary test.
**Warning signs:** `unaligned open_time ... for timeframe 1d` on the first daily bar; `extract(epoch) % 86400 = 57600`.

### Pitfall 6: Screener volume measured on the wrong field or the wrong window
**What goes wrong:** `close × volume` is summed and compared across venues; Bybit's `volume` is base units while OKX's unified `volume` for some market types is contract units, so the ranking is meaningless.
**Why it happens:** ccxt's unified OHLCV discards the quote-volume column entirely.
**How to avoid:** read the exchange's own quote-volume field from the raw response (index 7/6/7) and record which field was used in the report.
**Warning signs:** a coin's volume differs by 10× between venues with similar liquidity; DOGE ranks above BTC.

### Pitfall 7: A rejected launch coin being auto-dropped
**What goes wrong:** the screener writes `coin_universe.toml` and a launch coin disappears because of one bad month of volume.
**Why it happens:** "fix the data automatically" is tempting and looks tidy.
**How to avoid:** D-11/D-13: launch coins that fail are `FLAGGED FOR HUMAN DECISION`; the CLI prints "would remove X" and never writes.
**Warning signs:** `coin_universe.toml` changes as a side effect of running `screen`.

### Pitfall 8: Reference-exchange concentration
**What goes wrong:** Binance wins 11 of 13 coins, and the October-style single-venue failure now corrupts almost every signal.
**Why it happens:** Binance genuinely has the most volume, so a pure volume rule concentrates.
**How to avoid:** keep the rule (D-05 rejects diversifying by fiat) but **print the concentration** and warn above 70%. The human sees it and can write an override with a reason.
**Warning signs:** the report's reference column is monochrome.

### Pitfall 9: Comparing across exchanges without excluding gaps
**What goes wrong:** a missing bar at venue B is reported as a 100% price disagreement; thousands of phantom disagreements bury the two real ones.
**Why it happens:** the pivot produces `None` for absent rows and the delta maths treats it as a value.
**How to avoid:** classify `missing` before comparing; count gaps in their own column (D-09).
**Warning signs:** disagreement count ≈ gap count.

### Pitfall 10: Tolerance calibrated in absolute currency
**What goes wrong:** a $1 tolerance makes BTC look perfect and DOGE look broken.
**Why it happens:** calibration copied a raw difference instead of a relative one.
**How to avoid:** all tolerances in bps of the reference price; floor at a non-zero minimum.
**Warning signs:** every DOGE bar flagged, no BTC bar flagged.

### Pitfall 11: Adding `INSERT` privilege "just for backfill bookkeeping"
**What goes wrong:** a `backfill_runs` table needs an insert grant on the ingest role; the Phase 1 guarantee ("no runtime role writes candles-adjacent state") quietly erodes, and a later reviewer cannot tell which grants are load-bearing.
**Why it happens:** progress state feels like it belongs in the database.
**How to avoid:** run summaries go to stdout and `reports/*.md`; resume comes from the candles themselves.
**Warning signs:** new `GRANT INSERT` in a Phase 2 migration; `verify_roles.sql` needs editing.

### Pitfall 12: Treating the cluster-wide 429 as per-endpoint
**What goes wrong:** OKX's 50011 trip is invisible because the code only inspects HTTP status; Binance's 429 is retried immediately.
**Why it happens:** three different error contracts (HTTP 429/418, `retCode 10006`, `code 50011`).
**How to avoid:** normalise on ccxt exceptions (`RateLimitExceeded`, `DDoSProtection`, `ExchangeNotAvailable`) and back off exponentially with jitter; log the exchange-specific code.
**Warning signs:** retries pile up, then a 10-minute IP block.

### Pitfall 13: Fixtures that drift from reality
**What goes wrong:** a hand-written JSON fixture has `close` before `open` or a timestamp that is not on the grid; the test passes but proves nothing about OKX.
**Why it happens:** fabricating fixtures is faster than capturing them.
**How to avoid:** capture real responses once, commit them, and record the capture date in the filename/header. Perturb only the specific fields under test.
**Warning signs:** fixture timestamps are round numbers; no capture date.

## Code Examples

### E1 — Client construction (per exchange, pacing on)

```python
import ccxt

def make_client(venue: str) -> ccxt.Exchange:
    cfg = {"enableRateLimit": True}          # do NOT lower rateLimit for OKX
    ex = getattr(ccxt, venue)(cfg)
    if venue == "okx":
        # D-07: set explicitly, do not rely on the default
        ex.options["fetchOHLCV"] = {"timezone": "UTC"}
    ex.load_markets()                        # once per process, not per pair
    return ex
```

Adapter constants (derived in §Directive 3):

```python
PAGE_SIZE = {"binance": 500, "bybit": 1000, "okx": 300}
```

### E2 — Pure pagination planner (unit-testable, no network)

```python
def plan_next(since_ms: int, tf_ms: int, page_size: int, now_ms: int) -> tuple[int, int]:
    """Return (since, limit) for the next page, clamped to now."""
    remaining = max(0, (now_ms - since_ms) // tf_ms)
    return since_ms, min(page_size, remaining) or page_size

def advance(last_open_ms: int | None, tf_ms: int) -> int:
    """Next `since`: one interval past the last bar. Never last_open_ms + 1."""
    return last_open_ms + tf_ms

def is_done(page_len: int, page_size: int) -> bool:
    return page_len == 0 or page_len < page_size
```

### E3 — Page loop writing through `upsert_closed` (the only write path)

```python
UPSERT_SQL = """
SELECT public.upsert_closed(
    :exchange, :instrument, :timeframe, :open_time,
    :open, :high, :low, :close, :volume
)
"""

async def backfill_pair(engine, client, venue, instrument, native, timeframe, since, until):
    tf_ms = timeframe_to_timedelta(timeframe) // timedelta(milliseconds=1)
    page_size = PAGE_SIZE[venue]
    cursor, new_rows = since, 0
    while cursor < until:
        page = client.fetch_ohlcv(native, timeframe, cursor, page_size)
        rows = [r for r in page if r[0] + tf_ms <= _now_ms()]      # drop forming bar
        if not rows:
            break
        params = [{
            "exchange": venue, "instrument": instrument, "timeframe": timeframe,
            "open_time": to_utc(r[0]),
            # D-06: Decimal(str(x)) once, at the boundary — never Decimal(float)
            "open": Decimal(str(r[1])), "high": Decimal(str(r[2])),
            "low": Decimal(str(r[3])), "close": Decimal(str(r[4])),
            "volume": Decimal(str(r[5])),
        } for r in rows]
        async with engine.begin() as conn:                          # one txn per page
            for p in params:
                got = (await conn.execute(text(UPSERT_SQL), p)).scalar_one()
                new_rows += int(got)
        cursor = advance(rows[-1][0], tf_ms)
        if is_done(len(page), page_size):
            break
    return new_rows
```

Notes for the planner:
- `engine` is `ingest_engine()` — EXECUTE-only role. This is D-01's per-row path; no `INSERT`, no `COPY`.
- Chunk a page into ≤500-row transactions if a 1,000-call transaction shows lock pressure.
- If measurement shows this is too slow, the *sanctioned* optimisation (still one write path) is `asyncpg`'s `executemany` on the same function — it pipelines ~100 calls per round-trip without adding a privilege.

### E4 — Boundary conversion

```python
from app.domain.time import to_utc, require_utc, timeframe_to_timedelta
# to_utc(ms) -> aware UTC datetime, integer divmod (no float division)
# timeframe_to_timedelta("1d") -> timedelta(days=1)   [VERIFIED: app/domain/time.py:16-20]
```

The repo's own mapping is `{"1h": timedelta(hours=1), "4h": timedelta(hours=4), "1d": timedelta(days=1)}` — reuse it; do not re-declare timeframe lengths.

### E5 — Deterministic per-pair checksum

```sql
SELECT exchange, instrument, timeframe,
       count(*)                AS bars,
       min(open_time)          AS first_bar,
       max(open_time)          AS last_bar,
       md5(string_agg(
           concat_ws('|', open_time::text, open::text, high::text,
                          low::text, close::text, volume::text),
           ',' ORDER BY open_time)) AS digest
FROM public.candles
GROUP BY exchange, instrument, timeframe
ORDER BY exchange, instrument, timeframe
```

`numeric::text` is canonical in Postgres, so the digest is stable across runs and sessions. The `ORDER BY` inside `string_agg` is what makes it order-independent.

### E6 — Idempotency acceptance test (success criterion #1)

```python
async def test_backfill_twice_identical(app_conn):
    first  = await digest_all(app_conn)
    await run_backfill(...)              # second run over the same window
    second = await digest_all(app_conn)
    assert first == second               # identical checksums
    dupes = await app_conn.fetchval("""
        SELECT count(*) FROM (
          SELECT exchange, instrument, timeframe, open_time
          FROM public.candles
          GROUP BY 1,2,3,4 HAVING count(*) > 1
        ) d""")
    assert dupes == 0
```

### E7 — Completeness (derived from stored rows, never from listing dates)

```sql
WITH bounds AS (
  SELECT exchange, instrument, timeframe,
         min(open_time) AS first_bar, max(open_time) AS last_bar, count(*) AS bars
  FROM public.candles GROUP BY 1,2,3
)
SELECT exchange, instrument, timeframe, bars, first_bar, last_bar,
       floor(extract(epoch FROM (last_bar - first_bar))
             / extract(epoch FROM public.timeframe_interval(timeframe)))::int + 1
         AS expected_bars
FROM bounds
```

`completeness = bars / expected_bars`; `history_days = (last_bar - first_bar)`.

### E8 — Admission rule evaluation (deterministic, prints the miss)

```python
def evaluate(metrics: CoinMetrics, th: Thresholds) -> list[RuleResult]:
    return [
        RuleResult("history>=365d", metrics.history_days >= 365,
                   metrics.history_days, 365, "days"),
        RuleResult("completeness>=99pct", metrics.completeness_pct >= 99.0,
                   metrics.completeness_pct, 99.0, "%"),
        RuleResult("listed>=2of3", metrics.venues_listed >= 2,
                   metrics.venues_listed, 2, "exchanges"),
        RuleResult("volume>=floor", metrics.quote_volume_30d >= th.volume_floor,
                   metrics.quote_volume_30d, th.volume_floor, "USDT"),
        RuleResult("spread<=cap", metrics.spread_bps <= th.spread_cap,
                   metrics.spread_bps, th.spread_cap, "bps"),
    ]
```

### E9 — Third-exchange tiebreak

```python
def classify(prices: dict[str, Decimal], tol_bps: int) -> tuple[str, str | None]:
    venues = list(prices)
    odd = []
    for i, a in enumerate(venues):
        for b in venues[i + 1:]:
            if _bps(prices[a], prices[b]) > tol_bps:
                odd.append((a, b))
    if not odd:
        return "agree", None
    counts = {v: 0 for v in venues}
    for a, b in odd:
        counts[a] += 1
        counts[b] += 1
    minority = [v for v, c in counts.items() if c < len(venues) - 1]
    return ("suspect", minority[0]) if len(minority) == 1 else ("ambiguous", None)
```

### E10 — Config loader with hash

```python
import hashlib, tomllib
from pathlib import Path

def load_reference_map(path: Path) -> tuple[ReferenceMap, str]:
    raw = path.read_bytes()
    model = ReferenceMap.model_validate(tomllib.loads(raw.decode("utf-8")))
    return model, hashlib.sha256(raw).hexdigest()[:12]
```

`ReferenceMap` uses `model_config = ConfigDict(extra="forbid")` and a `model_validator(mode="after")` for the cross-coin rules; `extra="forbid"` is what catches a typo'd key (`exchnage = "okx"`) instead of silently ignoring it.

### E11 — OKX daily boundary test (D-08, real fixtures only)

```python
def test_okx_daily_is_utc_midnight(okx_1d_fixture, okx_1h_fixture):
    for ts, *_ in okx_1d_fixture:
        assert ts % 86_400_000 == 0          # midnight UTC, not 16:00

def test_okx_daily_rebuilds_from_hours(okx_1d_fixture, okx_1h_fixture):
    day = [r for r in okx_1h_fixture if r[0] // 86_400_000 == target_day]
    assert len(day) == 24
    assert daily[1] == day[0][1]                      # open  = first hour open
    assert daily[4] == day[-1][4]                     # close = last hour close
    assert daily[2] == max(r[2] for r in day)         # high  = hourly max
    assert daily[3] == min(r[3] for r in day)         # low   = hourly min
```

Fixtures are **captured real responses** committed under `tests/fixtures/okx/`, with the capture date in the filename.

### E12 — "No forming bar" proof (success criterion #5)

```sql
SELECT count(*) AS violations
FROM public.candles
WHERE open_time + public.timeframe_interval(timeframe) > now()
```

Must return `0`. Runnable as the **app** role (it holds `EXECUTE` on `timeframe_interval` and `SELECT` on `candles`) [VERIFIED: alembic/versions/0003_timeframe_interval_and_upsert_closed.py:129-140].

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|---|---|---|---|
| `exchange.fetch_ohlcv(...)` in a `for` loop guessing page size | Read the cap from `exchange.features['spot']['fetchOHLCV']['limit']` or a known adapter constant | ccxt exposes `features` per market type | No more silent clamping surprises |
| OKX history max 100/request | **300/request on both `candles` and `history-candles`** | ccxt master `describe()` now states "regular candles (recent & historical) both have 300 max" [VERIFIED: python/ccxt/okx.py:1496] | Halves the OKX request count versus older guidance (which still appears in many 2023–2024 blog posts) |
| Binance IP weight 1,200/min | **6,000/min** with klines weight 2 | Binance change effective 2023-08-25 [CITED: binance.com support announcement] | Backfill that used to need 15 min of pacing now finishes in minutes |
| "OKX loses history older than a few months" | History endpoint serves "recent years"; BTC-USDT daily verified back to Dec 2017 | Current OKX v5 docs | 730-day backfill is safe; the old belief would have caused an unnecessary scope cut |
| Free-text config validation | pydantic model with `extra="forbid"` + cross-field validators | pydantic v2 | A typo'd key fails at startup instead of silently defaulting |

**Deprecated/outdated in this repo's context:**
- `pandas` for the screener/checksum path: the repo has pandas 3.1.2, but these are set operations over a few hundred thousand rows; SQL + `statistics` is simpler and avoids a copy-on-write pitfall. Use pandas only if a later phase needs it.
- `copy_records_to_table` for the backfill (recommended in `.planning/research/SUMMARY.md` §Phase 2): **contradicts D-01 and the Phase 1 privilege model** — it requires `INSERT` on `candles`. The cost estimate in §Directive 3 shows the per-row path is ~3–7 min for 883k rows, so the bulk path is not needed. `.planning/STATE.md:99` already carries this correction; the research summary has not caught up.

## Assumptions Log

> Every claim below is tagged `[ASSUMED]` in the body. None is a verified fact; each needs confirmation (or a calibration run) before it becomes a locked decision.

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | Volume floor = 25th percentile of launch-coin 30-day quote volume | §Screener Design → Threshold calibration | Too high rejects a viable candidate, too low admits an illiquid coin. Impact is contained: the value is data-derived at calibration time, so a bad starting heuristic self-corrects on the first run. |
| A2 | Spread cap = 75th percentile of launch-coin median spread (or `2 × median`) | §Screener Design → Threshold calibration | A too-tight cap flags liquid coins as illiquid. Same containment as A1. |
| A3 | Disagreement tolerances: `close` = p99.9, `high`/`low` = p99.5 × 1.5, floor `close ≥ 5 bps` | §Cross-Exchange Disagreement Design → Calibration | A too-tight tolerance floods the report with false disagreements; a too-loose one hides a real broken venue. Re-derived from stored data before freezing. |
| A4 | Spread snapshot = 5 readings/day (00/06/12/18 UTC + 1), reported as a median | §Screener Design → Spread snapshot | Fewer readings could miss a transiently wide book. Cosmetic to correctness — the field is labelled with N and date. |
| A5 | Binance public REST is reachable from the eventual VPS region | §Environment Availability | If blocked, Binance data is absent for every coin and the screener must report it as unavailable rather than substitute another venue. Fallbacks listed (`data-api.binance.vision`). |
| A6 | 30-day quote-volume window is a good liquidity proxy for 8 coins × 3 venues | §Screener Design → 30-day USDT quote volume | A 7-day window would be more reactive, 90-day more stable. Either is defensible; the report records the window so it is auditable. |
| A7 | `ccxt` 4.5.94 is the right pin (registry `[SUS]` verdict judged a false positive; 4.5.94 chosen as newest release ≥14 days old) | §Package Legitimacy Audit | A defective adapter build would corrupt the backfill. Mitigated by the required `checkpoint:human-verify` before install and by the fixture-driven adapter tests. |

**If this table were empty:** it is not — seven recommendations rest on design judgement rather than a verified source. The planner must carry each as a decision the user can override, not as a fact.

## Open Questions

1. **VPS egress to Binance** — *What we know:* `api.binance.com` answered from this workstation on 2026-12-05 (`X-MBX-USED-WEIGHT-1M` header present). *What's unclear:* the production VPS region is not yet chosen; Binance geo-blocks several regions. *Recommendation:* keep `data-api.binance.vision` as a config-level `urls.api.public` override and let the screener report Binance as unavailable per coin. Do not block the phase on this.

2. **Whether 730 days of OKX `1d` is served by `candles` or by `history-candles`** — *What we know:* the recent-endpoint window is `now − 1439 × duration` (1,440 bars) [VERIFIED: python/ccxt/okx.py], so a 2-year daily request **will** cross into `HistoryCandles`. *What's unclear:* whether OKX caps how far back `history-candles` serves daily bars for every one of the 13 coins. *Recommendation:* the first backfill plan probes one coin end-to-end and asserts `min(open_time) <= now − 730d` before the batch runs; a shortfall is a **finding**, never a silent truncation (D-12).

3. **Exact `httpx` / `pytest` / `ruff` versions** — *What we know:* they are declared unpinned in `pyproject.toml:19-22`. *What's unclear:* the resolved versions in the lockfile. *Recommendation:* no action this phase; the `uv.lock` pins them at install time.

4. **Bybit spot ETF/derivative overlap on the kline endpoint** — *What we know:* Bybit kline returns spot candles per the v5 docs. *What's unclear:* whether Bybit distinguishes spot vs linear in the same `category=spot` param for all 13 symbols (some coins are perp-only on Bybit). *Recommendation:* the screener's `listed>=2of3` rule already absorbs a single-venue absence; the backfill skips a symbol the exchange does not list and records it as a gap, not an error.

## Validation Architecture

> `workflow.nyquist_validation` is `true` in `.planning/config.json`; this section is required.

### Test Framework

| Property | Value |
|----------|-------|
| Framework | pytest + pytest-asyncio (`asyncio_mode = "auto"`) |
| Config file | `pyproject.toml:35-40` — `[tool.pytest.ini_options]`, `asyncio_mode = "auto"`, marker `db` |
| Quick run command | `uv run pytest -m "not db" -q` (unit-only, no Postgres, sub-30 s) |
| Full suite command | `uv run pytest -q` (needs live Compose Postgres + `cryptocane_test`) |

The DB suite is guarded: `tests/conftest.py` migrates `cryptocane_test` at session start (`_migrated_test_db`, line 71), asserts `current_database() = 'cryptocane_test'` on every connection (line 90), and `_db_isolation` truncates `public.candles` before each `@pytest.mark.db` test (lines 101–111) [VERIFIED: tests/conftest.py:71-111]. Phase 2 tests reuse `owner_conn` / `ingest_conn` / `app_conn` — do not invent a parallel harness.

### Phase Requirements → Test Map

| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|--------------|
| DATA-01 | Page planner yields contiguous pages, no overlaps/gaps, terminates at `now` | unit | `uv run pytest tests/unit/test_pagination.py -x` | ❌ Wave 0 |
| DATA-01 | Adapter maps raw Binance/Bybit/OKX payloads → canonical rows (field indices, ms→UTC) | unit (fixtures) | `uv run pytest tests/unit/test_adapters.py -x` | ❌ Wave 0 |
| DATA-01 | Backfill writes only closed bars via `upsert_closed`; ingest role cannot `INSERT` | integration | `uv run pytest tests/integration/test_backfill.py -x` | ❌ Wave 0 |
| DATA-03 | Re-run yields byte-identical checksum, zero duplicates | integration | `uv run pytest tests/integration/test_backfill.py::test_idempotent_rerun -x` | ❌ Wave 0 |
| DATA-04 | Quote volume read from index 7/6/7 correctly | unit (fixtures) | `uv run pytest tests/unit/test_screener.py -x` | ❌ Wave 0 |
| DATA-04 | Completeness %, admission rules, narrow-vs-wide miss | unit | `uv run pytest tests/unit/test_screener.py -x` | ❌ Wave 0 |
| DATA-05 | `classify()` tiebreak: ref-is-odd-one-out → `suspect=ref` | unit | `uv run pytest tests/unit/test_disagreement.py -x` | ❌ Wave 0 |
| DATA-05 | Perturbation injects exactly two rows; calm window <0.1% false positives | integration | `uv run pytest tests/integration/test_disagreement.py -x` | ❌ Wave 0 |
| DATA-06 | Reference selection is deterministic + exactly one per coin | unit | `uv run pytest tests/unit/test_screener.py::test_reference_selection -x` | ❌ Wave 0 |
| DATA-06 | TOML config: valid loads with hash; unknown key / bad range rejected | unit | `uv run pytest tests/unit/test_configs.py -x` | ❌ Wave 0 |
| OKX `1Dutc` | `timezone='UTC'` maps to `1Dutc`, never `1D` | unit (fixtures) | `uv run pytest tests/unit/test_adapters.py::test_okx_daily_utc -x` | ❌ Wave 0 |

### Sampling Rate
- **Per task commit:** `uv run pytest -m "not db" -q`
- **Per wave merge:** `uv run pytest -q`
- **Phase gate:** full suite green (and `test_secrets.py` clean) before `/gsd-verify-work`.

### Wave 0 Gaps
- [ ] `tests/unit/test_pagination.py` — pure planner (no network)
- [ ] `tests/unit/test_adapters.py` — fixture-driven field mapping + `1Dutc`
- [ ] `tests/unit/test_screener.py` — volume indices, completeness, admission rules, reference selection
- [ ] `tests/unit/test_disagreement.py` — `classify()` tiebreak matrix
- [ ] `tests/unit/test_configs.py` — pydantic + `tomllib` loader (valid, unknown key, range)
- [ ] `tests/integration/test_backfill.py` — end-to-end through ingest role + idempotency
- [ ] `tests/integration/test_disagreement.py` — perturbation + calm window
- [ ] `tests/fixtures/{binance,bybit,okx}/*.json` — captured real responses (never hand-written); capture date in the filename
- [ ] No framework install needed — pytest/pytest-asyncio already in `pyproject.toml:19-20`.

## Security Domain

> `security_enforcement` is `true`, ASVS level 1 in `.planning/config.json`.

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | no | Public market data only; no exchange API keys, no user accounts this phase. |
| V3 Session Management | no | No sessions introduced. |
| V4 Access Control | **yes** | Postgres role separation from Phase 1 is the control: the ingest role holds only `EXECUTE upsert_closed`, the app role only `SELECT` [VERIFIED: alembic/versions/0003_timeframe_interval_and_upsert_closed.py:129-140]. Phase 2 must **not** widen grants. |
| V5 Input Validation | **yes** | pydantic `BaseModel` with `extra="forbid"` for TOML config; `Decimal` parsing of exchange payloads; allow-list of symbols/timeframes/exchanges; reject `NaN`/`None`/negative values before write. |
| V6 Cryptography | no | Nothing to protect — no secrets, no tokens. Do not hand-roll anything. |

### Known Threat Patterns for {ccxt + FastAPI + Postgres ingest}

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Privilege escalation via bulk insert (`copy_records_to_table`, ad-hoc `backfill_runs` table) | Elevation of Privilege | Keep the per-row `upsert_closed` path; add no new tables; `test_execute_privilege_only_ingest` stays green [VERIFIED: tests/integration/test_guard.py]. |
| Malicious/garbled exchange JSON (wrong types, `NaN`, string numbers) | Tampering | Parse through adapter with explicit `Decimal(str(...))`; validate sign/order before `upsert_closed` (guard already rejects bad signs, nulls). |
| Credential leakage into fixtures or logs | Information Disclosure | Fixtures are public data; the existing `test_secrets.py` gate must pass unchanged; never log a DSN. |
| SSRF via config-supplied URLs | Tampering | Only allow-list the three exchange base URLs; the `urls.api.public` override is restricted to the `binance.vision` fallback, not arbitrary hosts. |
| Supply-chain compromise via `ccxt` install | Tampering | `checkpoint:human-verify` before `uv add ccxt==4.5.94` (package audit verdict `[SUS]`). |
| DoS via unbounded pagination loop | Denial of Service | Planner asserts a page cap and a wall-clock ceiling; a runaway loop aborts with exit code `2`. |

## Sources

### Primary (HIGH confidence)
- **ccxt `master` source** (read 2026-12-09): `python/ccxt/okx.py` (`describe()` limits, `HistoryCandles` switch, `1Dutc` suffix, quote-volume index), `python/ccxt/bybit.py` (kline `limit` 1–1000, turnover index 6), `python/ccxt/binance.py` (`rateLimit`, klines cap, quote-volume index 7), `python/ccxt/base/exchange.py` (`fetch_paginated_call_deterministic`, `maxCalls` default 10).
- **Official exchange docs:** Bybit v5 `market/kline` + `rate-limit`; Binance klines + IP-weight announcement; OKX v5 `get-candlesticks-history`.
- **PyPI JSON API** — `ccxt` 4.5.96 uploaded 2026-12-04, `requires_python >=3.10`.
- **Installed runtime** — Python 3.12.3, pydantic 2.14.4, pydantic-settings 2.16.4, `tomllib` (stdlib).
- **Repo source** — `alembic/versions/0002/0003/0006`, `app/config.py`, `app/cli.py`, `app/seed.py`, `tests/conftest.py`.
- **Context7** `/ccxt/ccxt` — pagination and OHLCV API shape.

### Secondary (MEDIUM confidence)
- fincodelabs.com blog posts (Binance rate limits, historical-data API) — cross-checked against official docs.
- cryptomarkets.tools OKX API page — cross-checked against ccxt source.
- tardis.dev Bybit spot history — cross-checked against Bybit docs.
- Coin listing dates (SUI 2023-05-03, TON 2024-08-08) from exchange announcements.

### Tertiary (LOW confidence)
- None retained unverified.

## Metadata

**Confidence breakdown:**
- **Standard stack: HIGH** — `ccxt` version, Python/pydantic versions, and existing DB roles all read from source/registry/venv this session.
- **Architecture: HIGH** — pagination, per-exchange quirks, and OKX `1Dutc` verified in ccxt source; DB guard verified in migration files.
- **Pitfalls: HIGH for verified quirks, MEDIUM for calibration heuristics** — the silent-clamp, off-by-one, and forming-bar pitfalls are verified in source; threshold percentiles are design judgement (see Assumptions Log).

**Research date:** 2026-12-09
**Valid until:** 2027-01-08 (30 days — ccxt and exchange rate limits are stable, but re-check `ccxt` version before install).



