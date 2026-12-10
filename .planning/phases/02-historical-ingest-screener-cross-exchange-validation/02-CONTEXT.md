# Phase 2: Historical Ingest, Screener & Cross-Exchange Validation - Context

**Gathered:** 2026-12-08
**Status:** Ready for planning

<domain>
## Phase Boundary

Deliver a clean, idempotent historical dataset for the 8 launch coins plus the 5 Phase 2 candidates (LINK, LTC, AVAX, SUI, TON) across Binance, Bybit and OKX at 1h/4h/1d; a screener that ranks all 13 coins by quote volume, spread snapshot and data completeness and applies documented coin-admission rules; a cross-exchange disagreement report; and one frozen reference exchange per coin committed as config (DATA-01, DATA-03, DATA-04, DATA-05, DATA-06).

Everything writes candles through the Phase 1 `upsert_closed` guard — no direct INSERT/COPY. This phase does not build signals, indicators, the backtester, live streaming or the dashboard UI.

</domain>

<decisions>
## Implementation Decisions

### Backfill command, depth & bulk path
- **D-01:** Every backfilled bar is written **per-row through the existing `upsert_closed`** (SECURITY DEFINER, closed-time + alignment + DO NOTHING checks), batched in transactions. If a batched page transaction is rejected, fall back to one transaction per row so the good bars still land, count and log the rejected rows (SQLSTATE + bar time), and keep going. **No new bulk/staging write path is added** — no staging table, no set-based batch function — and the run adds no `INSERT` or `COPY` privilege on `candles`; if the one-time runtime is unacceptable, measure first and only then consider a set-based SECURITY DEFINER function.
- **D-02:** Default history is a **fixed 2 years (730 days)**, overridable per run with a CLI flag. Windows must be comparable across pairs.
- **D-03:** **One command** backfills all 24 launch pairs sequentially, honoring ccxt `enableRateLimit`. Re-running is the resume mechanism — the `(exchange, instrument, timeframe, open_time)` PK plus `DO NOTHING` makes it idempotent. It prints per-pair row counts, date ranges and checksums. Subset flags: `--coins`, `--exchanges`, `--timeframes`, `--since`, `--until`.

### Candidate backfill scope
- **D-04:** Backfill **all 13 coins with the same 2-year window** (changed from the earlier "1y candidates" idea). One code path, one window, fair screener comparison, no second backfill when a candidate is admitted. Young coins (SUI, TON) take only what exists; the report shows actual history length. **Never pad or fill gaps** — a short history simply fails the ≥1-year admission rule with the real number shown.

### Reference exchange & frozen config
- **D-05:** The frozen reference exchange per coin is chosen by a data-quality gate first — **only exchanges with ≥99% complete candles for that coin are eligible** — then **highest 30-day USDT quote volume** (normalize coin/USDT volume to USDT first, same window), with **spread as tie-break**. A **manual override is allowed only with a written reason**. Spread-first and Binance-by-default are rejected (candles don't carry spread; one exchange must not back every coin, especially after October's incident). — **Reversibility:** costly — changing the reference changes the data every signal/backtest is computed from, so affected backtests must be re-run.
- **D-06:** The reference map is a **committed TOML file at `config/reference_exchanges.toml`**, one line per coin with exchange, frozen date, 30-day USDT quote volume, completeness %, spread proxy and optional override reason. It is **schema-validated at startup and the app refuses to boot on error** (every launch coin has exactly one entry; exchange ∈ {binance, bybit, okx}; any line differing from the volume rule must carry an override reason). **The file hash is logged with every run** so results trace to the exact map used. The screener **warns on drift but never edits the file**. **Git history is the audit log**; a change is a migration that re-runs the affected backtests and carries the reason in the commit message. — **Reversibility:** costly — a change invalidates stored results computed under the previous map.

### Disagreement rule + OKX daily alignment
- **D-07:** **OKX daily candles are requested UTC-aligned.** Confirmed: OKX `1D` opens at UTC+8 midnight; the UTC bar is `1Dutc`. ccxt 4.5.x maps `1d`→`1D` and, with `fetchOHLCV.timezone='UTC'` (its default) and duration ≥6h, appends `utc` → requests `1Dutc`. Set the timezone **explicitly** and **pin ccxt**. 1h/4h are unaffected (UTC+8 is a whole multiple). The Phase 1 alignment guard (migration 0006) stays as the loud backstop. Fall back to the raw `1Dutc` parameter only if the verification test fails.
- **D-08:** Add a **boundary test on real responses (or saved real fixtures, never mocks)** that rebuilds each OKX daily bar from that day's **24 hourly candles** and asserts: daily open = first hour open, close = last hour close, high/low = the hourly extremes, and the day starts at midnight UTC. This proves the boundary without trusting Bybit/Binance.
- **D-09:** Cross-exchange disagreement compares **per-field OHLC against the coin's frozen reference exchange** with **separate tolerances per field** — tight for close, looser for high/low — **calibrated from the real backfilled data, not guessed**, then frozen in config. The **third exchange is the tiebreaker**: if two agree and one differs, name the odd one out; if all three differ, flag with no blame. **Volume is excluded** (counted differently per exchange). **Missing bars are gap flags, not disagreements.**
- **D-10:** Two acceptance tests are required: (a) inject synthetic bad bars (spiked high, shifted close) and assert **only those** are flagged; (b) run on a **calm real window** and assert very few false positives.

### Screener metrics, rules & report
- **D-11:** Admission is **deterministic and documented**, evaluated on the reference exchange: **≥1 year of history**, **≥99% completeness**, **listed on ≥2 of 3 exchanges**, **30-day USDT quote volume above a floor**, and **spread snapshot below a cap**. The volume floor and spread cap are **calibrated from the backfilled data, then frozen in a committed config with the date** — not set before seeing data. Every rejected coin shows the **failing rule and the actual number against the limit** (narrow vs wide miss). A **launch coin that fails is flagged for human decision, never auto-dropped**; removal is a human commit with a reason. — **Reversibility:** costly — changing thresholds or the universe changes which coins are admissible and invalidates downstream comparisons.
- **D-12:** **Spread is a snapshot, not a candle field.** Take several order-book readings across different times of day and use the **median**; label it a snapshot in the report. **"Admitted" means eligible (data and liquidity good enough to try signals), not profitable** — the backtester and paper trading still decide whether signals work.
- **D-13:** A **`screen` CLI command** prints the ranked table to stdout and writes a **dated Markdown report** `reports/screener-YYYY-MM-DD.md` (never overwrites prior runs; keep each small — one table per run). Each report is **stamped with the date, git commit, thresholds used and the reference-file hash**. The admitted universe lives in **`config/coin_universe.toml`**, validated at startup (refuse to run if a launch coin is missing or a coin has no reference exchange) and **never auto-edited** — the CLI may print "would add/remove", a person commits the change with a reason. Add a **`--no-write`** flag for dry runs.

### the agent's Discretion
- Exact per-field tolerance values, volume floor and spread cap are left to research/planning to calibrate from the real backfilled data, then freeze.
- Exact order-book snapshot count and times of day for the spread median.
- Pagination, retry/backoff and per-exchange rate-limit handling are research items (see ROADMAP research notes).
- Precise CLI output layout and the internal structure of the report table.

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Scope and requirements
- `.planning/PROJECT.md` — Core Value, market scope, coin-admission constraint, "no custody / public endpoints only" constraints
- `.planning/REQUIREMENTS.md` — DATA-01, DATA-03, DATA-04, DATA-05, DATA-06
- `.planning/ROADMAP.md` §Phase 2 — goal, requirements, five success criteria, research notes
- `docs/crypto-analytics-plan.md` — source plan (screener and data-provenance intent)

### Research and pitfalls
- `.planning/research/SUMMARY.md` §Phase 2 — deliverables (paginated `fetch_ohlcv`, idempotent checksums, `copy_records_to_table` note, UTC-grid comparison, screener, reference exchange, listing/delisting metadata)
- `.planning/research/PITFALLS.md` — quote-volume normalization, ≥1yr clean history, adjusted-vs-raw volume
- `.planning/research/STACK.md` — ccxt 4.5.96, SQLAlchemy async, PostgreSQL, `enableRateLimit`
- `scripts/connectivity_test.py` / `scripts/README.md` — exchange reachability and native symbol/alignment facts

### Phase 1 invariants this phase builds on
- `.planning/phases/01-foundation-schema-closed-candle-invariant/01-CONTEXT.md` — D-04 UTC discipline, D-07 single write path, D-03 candle key
- `alembic/versions/0003_timeframe_interval_and_upsert_closed.py` — `upsert_closed` guard (the only write path)
- `alembic/versions/0005_timeframe_interval_absolute.py` — `1d` = absolute 24h
- `alembic/versions/0006_upsert_closed_alignment.py` — epoch-modulus alignment guard (the OKX daily backstop)
- `scripts/verify_roles.sql` — privilege matrix to keep intact

### Artifacts this phase creates
- `config/reference_exchanges.toml` — frozen reference map (validate at startup)
- `config/coin_universe.toml` — admitted universe (validate at startup; never auto-edited)
- `reports/screener-YYYY-MM-DD.md` — dated, stamped screener reports

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `app/domain/types.BarView` / `app/domain/time` (`to_utc`, `require_utc`, `timeframe_to_timedelta`) — reuse for candle reads and UTC conversion at the ingest boundary; do not re-implement.
- `app/db.py` engine helpers (`ingest_engine`, app engine) — the backfill connects with the **ingest** role and calls `upsert_closed`; reads use the app role.
- `app/cli.py` — established `text()` + bound-parameter pattern and the CLI subcommand style; extend with `backfill`/`screen` subcommands.
- `app/config.py` (pydantic-settings) — place for the new TOML config path/validation or a companion loader.
- `app/seed.py` — idempotent seed pattern to mirror for config/seed-style data.
- `tests/conftest.py` — `cryptocane_test` isolation and DSN guards; new integration tests must use these fixtures.

### Established Patterns
- Async SQLAlchemy 2.x + asyncpg; **all SQL is parameter-bound** (`text()` + params), never f-string interpolation.
- Candle writes go **only** through `upsert_closed`; the ingest role has `EXECUTE` only (no table DML).
- Idempotent, re-runnable steps (seed model); re-running is the resume mechanism.
- Health/exit-code discipline from Phase 1 (`app.healthcheck`, `--expect-reject`).

### Integration Points
- New ingest module (paginated ccxt `fetch_ohlcv` → `upsert_closed`) sits behind the `ingest` worker/CLI; it must not add a second write path.
- New `screen` command reads candles + order-book snapshots and writes the Markdown report and (only on request) the universe TOML.
- ccxt clients per exchange; OKX client sets `fetchOHLCV.timezone='UTC'` explicitly.
- Startup validation hooks for `config/reference_exchanges.toml` and `config/coin_universe.toml`.

</code_context>

<specifics>
## Specific Ideas

- **OKX daily facts (confirmed 2026-12-08):** OKX `1D` = UTC+8 midnight; UTC variant = `1Dutc` (also `6Hutc/12Hutc/1Wutc/…`). ccxt's OKX adapter appends `utc` for bars ≥6h when `timezone='UTC'`, so unified `fetch_ohlcv(sym,'1d')` should already yield `1Dutc`. Verify empirically; do not trust the default blindly — the alignment guard and the 24-hour reconstruction test are the safety net.
- **OKX boundary test design:** aggregate a day's 24 hourly bars and compare to the daily bar's OHLC and midnight-UTC start; use real/saved responses.
- **Reference selection incident context:** avoid making one exchange the default for every coin (recent October incident).
- **Disagreement report** should name the suspect via the third-exchange tiebreak; all-three-differ → no blame.
- **Screener semantics:** admitted = eligible, not profitable; spread is a labeled snapshot median, not a candle field.
- **Idempotent checksums:** running the backfill twice must produce identical per-pair checksums and zero duplicate rows (success criterion #1).
- **No forming bars:** a DB query must prove every stored candle has `close_time <= now()` (success criterion #5).

</specifics>

<deferred>
## Deferred Ideas

- Symbol-rename handling (e.g. MATIC→POL) — not in the launch/candidate set; treat as a research item if the universe later expands.
- Dashboard UI for the screener/reports — later UI phase; Phase 2 ships CLI + Markdown + committed config.
- Live streaming / gap repair — Phase 3; Phase 2 is historical backfill only.

</deferred>

## Research Directives (user-mandated, 2026-12-09)

The planner MUST run research (not skip it) and the researcher MUST answer these
against **current primary sources** (ccxt docs/source, exchange API docs), not
from memory. Put the answers in `02-RESEARCH.md` with citations.

1. **Per-request candle limits.** How many candles does one `fetch_ohlcv` request
   return per exchange? Reconcile with the Phase 2 connectivity test observation:
   **Bybit ~200, OKX ~300, Binance ~500**. Confirm the current documented limit
   and what `limit` actually caps (requested vs returned, and whether exceeding
   it errors or silently clamps).

2. **Historical depth — can the 2-year backfill actually reach 2 years?** For
   each of Binance, Bybit and OKX at 1h/4h/1d, confirm how far back `fetch_ohlcv`
   serves data. Specifically investigate whether **OKX needs a separate history
   endpoint** for older candles (e.g. `fetch_history_ohlcv` / a history-specific
   API), and whether ccxt routes to it automatically. State per-exchange,
   per-timeframe how far back 730 days × 24 bars (1h ≈ 17,520 bars) can go.

3. **ccxt pagination.** How does ccxt paginate on each exchange? Does
   `fetch_ohlcv(symbol, timeframe, since, limit)` auto-paginate or require a
   caller loop? Document `paginate`/`fetchPaginatedCallDynamic` behavior, the
   per-exchange max `limit`, and the expected number of requests + rate-limit
   budget for a full 2-year, 1h backfill of 24 pairs.

   **Also produce an explicit cost estimate** for the real Phase 2 scope —
   **13 coins × 3 exchanges × 3 timeframes (1h/4h/1d)**, 730 days each:
   - total `fetch_ohlcv` requests per exchange and per timeframe, and the sum
     (the 1h leg dominates: 13 × 3 × 17,520 bars ÷ per-request limit);
   - a wall-clock estimate under `enableRateLimit` with the documented
     rate-limit (requests/sec or weight/min) per exchange;
   - a clear statement of whether a "few minutes per pair" assumption is
     realistic, or whether the full backfill is hours. If there is no number,
     the plan is incomplete — do not accept a vague "fast enough".

4. **OKX daily alignment (already D-07, verify empirically).** Confirm
   `fetch_ohlcv(..., '1d')` with `timezone='UTC'` yields `1Dutc` bars starting at
   midnight UTC, per current ccxt OKX adapter.

**Fail-safe requirement:** if research cannot confirm that a given
exchange/timeframe/coin can reach the full 730 days, the plan MUST surface that
as a finding and let the screener's completeness report show the real shortfall —
never silently truncate the window or pad gaps.

---

*Phase: 2-Historical Ingest, Screener & Cross-Exchange Validation*
*Context gathered: 2026-12-08*
*Research directives added: 2026-12-09*
