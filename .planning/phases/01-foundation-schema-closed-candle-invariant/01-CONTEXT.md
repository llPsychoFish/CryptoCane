# Phase 1: Foundation, Schema & Closed-Candle Invariant - Context

**Gathered:** 2026-12-05
**Status:** Ready for planning

<domain>
## Phase Boundary

Establish the skeleton every later phase builds on: project structure (config, db, `domain/types`, migrations), the `exchanges` / `instruments` / per-exchange symbol mapping / `markets` / `candles` schema with its unique constraint, `BarView.as_of()` with the closed-bar visibility rule, and `upsert_closed()` as the single, bypass-proof write path for candles. Include the Docker Compose skeleton (`api`, `ingest`, `jobs`, `postgres`) and the test harness.

This phase delivers infrastructure and invariants only — no exchange fetches, no indicators, no signals, no backtester.

</domain>

<decisions>
## Implementation Decisions

### Candle identity
- **D-01:** Use a canonical `instruments` table keyed by the ccxt standard name (e.g. `BTC/USDT`). — **Reversibility:** one-way — every candle row, signal and backtest references this identity; changing the naming model means migrating the entire candle history and re-running every stored result.
- **D-02:** Keep a separate per-exchange symbol mapping table translating native symbols (`BTCUSDT`, `BTC-USDT`) to the canonical instrument. Candles reference `(exchange, instrument)` and never store a native symbol; a symbol quirk is fixed in one mapping row. — **Reversibility:** costly — the mapping table itself is cheap to change, but any native symbol that leaked onto candles would require a data migration plus re-ingest.
- **D-03:** `candles` is keyed on `(exchange, instrument, timeframe, open_time)` with a unique constraint, enabling idempotent upserts and cheap gap detection. — **Reversibility:** one-way — the key is what makes `upsert_closed` idempotent and gap queries correct; changing it invalidates the dedupe guarantee and all gap logic.

### Time handling
- **D-04:** Store all timestamps as `timestamptz` in UTC. Exchanges send epoch milliseconds; convert exactly once at the ingestion boundary and nowhere else. — **Reversibility:** one-way — a storage-type or timezone-discipline change touches every table and every backtest.
- **D-05:** A bar closes at `open_time + timeframe`. It is visible to `as_of(t)` when `close_time <= t`; a bar closing exactly at `t` is visible because it has closed. A bar still open at `t` is never visible. This is the look-ahead-bias guard and must be a tested rule, not an implicit convention. — **Reversibility:** one-way — a wrong edge here silently inflates every backtest result.

### Money precision
- **D-06:** Store prices, fees and P&L in `NUMERIC` with at least 10 decimal places; exact precision/scale per column is the planner's choice. No price, fee or P&L column may be a float. Apply `Decimal(str(x))` exactly once at the ingestion boundary — never `Decimal(float)` — and prefer the exchange's original text where the API exposes it. Floats remain acceptable only inside indicator math; anything entering a trade or P&L calculation returns to `Decimal`. — **Reversibility:** one-way — changing column types later means migrating every candle and trade and recomputing stored P&L.

### Guard enforcement
- **D-07:** Enforce the closed-candle rule in the database, not in application convention. The ingestion role has no direct `INSERT`/`UPDATE` on `candles` — only `EXECUTE` on `upsert_closed`. The function is `SECURITY DEFINER` with a fixed `search_path`. A cheap trigger may be added as a backup. — **Reversibility:** costly — privileges can be adjusted without data migration, but later phases will have been built assuming this is the only write path.
- **D-08:** Tests must prove both failure modes: a direct `INSERT` as the real ingestion role fails with permission denied, and calling `upsert_closed` with an unclosed candle is rejected. Tests run against a real Postgres — never SQLite or mocks — because the guard depends on actual roles and permissions. The permission test must connect as the real ingestion role. — **Reversibility:** costly — a mock-based harness would have to be discarded and every invariant test rewritten.

### Boot criterion & seed data
- **D-09:** "Boots" has a concrete meaning: each of the `api`, `ingest`, `jobs` stubs exposes a health check that fails when the database is unreachable, and the criterion is one command that starts all four Compose services and verifies every health check passes. A process that merely starts does not count. — **Reversibility:** reversible — a local harness detail.
- **D-10:** Exchange and instrument mapping rows come from an idempotent, versioned seed step that is safe to re-run — not hand-edited rows. — **Reversibility:** reversible — the seed can be edited and re-run.

### the agent's Discretion
- Exact `NUMERIC` precision and scale per column (floor: 10 decimal places, no float columns).
- Test harness choice between the Compose Postgres and testcontainers, provided tests run against real Postgres and the permission test uses the real ingestion role. The Compose Postgres is explicitly fine if simpler.
- Whether the backup trigger ships in Phase 1 or waits until a bypass attempt demonstrates the need.

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Scope and requirements
- `.planning/PROJECT.md` — constraints, Core Value, money/audit rules
- `.planning/REQUIREMENTS.md` — DATA-02, OPS-01, OPS-04 are Phase 1's requirements
- `.planning/ROADMAP.md` §Phase 1 — goal, requirements, success criteria
- `docs/crypto-analytics-plan.md` — source plan

### Schema, invariants and pitfalls
- `.planning/research/ARCHITECTURE.md` — `candles` schema, `BarView.as_of()`, `upsert_closed()`, component boundaries
- `.planning/research/PITFALLS.md` — pitfalls 1–4 (partial candles, duplicates, UTC-ms discipline, look-ahead)
- `.planning/research/SUMMARY.md` — final phase order and architecture invariants

### Stack
- `.planning/research/STACK.md` — SQLAlchemy 2.1 async + asyncpg + Alembic, PostgreSQL 18, ccxt, uv
- `scripts/connectivity_test.py` / `scripts/README.md` — exchange reachability expectations carried into Phase 2

No external specs beyond these — requirements are fully captured in the decisions above.

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `scripts/connectivity_test.py`: stdlib-only exchange smoke test; not used by Phase 1 code, but it documents the live symbol formats and newest-candle alignment confirmed on 2026-12-05.
- `.gitignore`: already excludes Python caches, `.env*`, `node_modules`, `dist`.

### Established Patterns
- GSD commits and planning artifacts; no application code exists yet.
- Stack pinned in `research/STACK.md`: Python 3.13, SQLAlchemy 2.1 async, asyncpg, Alembic, PostgreSQL 18, uv.

### Integration Points
- New Docker Compose stack (`postgres`, `api`, `ingest`, `jobs`) is the base every later phase extends.
- Alembic migrations create the schema; the idempotent seed step populates exchanges, instruments and symbol mappings.
- `domain/types.BarView` and `domain` Decimal helpers are consumed by every later phase.

</code_context>

<specifics>
## Specific Ideas

- Candle writes should be structurally impossible outside the guard, not merely discouraged: the review step is to attempt a candle write outside `upsert_closed` and confirm rejection.
- "Boots" is not "the process started" — it is all four services up with health checks that actually fail when Postgres is unreachable.
- Convert floats once with `Decimal(str(x))`; the number's text form preserves what the exchange sent, whereas `Decimal(float)` bakes in the float's rounding error.

</specifics>

<deferred>
## Deferred Ideas

- Exact `NUMERIC` precision/scale per column — planner decides (floor 10 dp).
- Whether the backup trigger ships in Phase 1 — deferred until justified.
- Symbol-rename handling (e.g. MATIC→POL) and re-validation of exchange mappings — Phase 2.
- Exchange rate-limit specifics and pagination — Phase 2.

</deferred>

---

*Phase: 1-Foundation, Schema & Closed-Candle Invariant*
*Context gathered: 2026-12-05*
