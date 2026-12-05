# Phase 1: Foundation, Schema & Closed-Candle Invariant - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-12-05
**Phase:** 1-Foundation, Schema & Closed-Candle Invariant
**Areas discussed:** Candle identity, Time handling, Money precision, Guard enforcement, Boot criterion & seed data

---

## Candle identity

| Option | Description | Selected |
|--------|-------------|----------|
| Canonical instruments + per-exchange mapping table | `instruments` keyed by ccxt name; mapping table translates `BTCUSDT` / `BTC-USDT`; candles reference `(exchange, instrument)` | ✓ |
| Store exchange-native symbols directly on candles | Simpler now, duplicates the quirk across every row | |
| One symbol column normalised at write time | Fewer tables, but normalisation rules live in code and drift | |

**User's choice:** Canonical `instruments` table using the ccxt standard name (`BTC/USDT`), a separate per-exchange mapping table, and candles referencing `(exchange, instrument)` only. Key is `(exchange, instrument, timeframe, open_time)` with a unique constraint.
**Notes:** "That way a symbol quirk is fixed in one place."

---

## Time handling

| Option | Description | Selected |
|--------|-------------|----------|
| `timestamptz` UTC, convert once at ingestion, `close_time <= t` | One conversion boundary; tested visibility rule | ✓ |
| `bigint` epoch-ms storage, convert at read | Avoids DB timezone handling but pushes conversion everywhere | |
| Naive timestamps converted at query time | Cheapest to write, most error-prone | |

**User's choice:** Store `timestamptz` in UTC. Convert exchange epoch milliseconds once at the ingestion boundary. A bar closing exactly at `t` is visible at `as_of(t)` (`close_time <= t`); an open bar never is. Make it a tested rule.
**Notes:** "This is your main protection against look-ahead bias."

---

## Money precision

| Option | Description | Selected |
|--------|-------------|----------|
| `NUMERIC` >= 10 dp + `Decimal(str(x))` once at ingestion | No floats in the DB; text-form conversion preserves the exchange value | ✓ |
| `double precision` columns, Decimal only in app code | Faster, but drift enters the stored data | |
| Integer-scaled prices | Exact, but scaling rules leak into every query | |

**User's choice:** `NUMERIC` with at least 10 decimal places, exact sizes left to the planner. No floats in the database. Apply `Decimal(str(x))` once, at ingestion, never `Decimal(float)`. Floats stay inside indicator math only; trade prices, fees and P&L are Decimal.
**Notes:** "Converting the float directly bakes its tiny rounding error into the Decimal, which defeats the point. Better still, store prices as the exchange sent them where the library allows it."

---

## Guard enforcement

| Option | Description | Selected |
|--------|-------------|----------|
| DB role privileges + `SECURITY DEFINER` function, trigger backup | Ingestion role has only `EXECUTE` on `upsert_closed`; fixed `search_path` | ✓ |
| Application-layer guard only | Easy to bypass from any other process or psql | |
| RLS policy on `candles` | Row-level rules, but doesn't enforce the closed-bar condition on its own | |

**User's choice:** Database-enforced. Ingestion role has no direct write on `candles`, only `EXECUTE` on `upsert_closed`; the function is `SECURITY DEFINER` with a fixed `search_path`; an optional cheap trigger is a backup. Tests must prove a direct INSERT fails with permission denied and that `upsert_closed` rejects an unclosed candle.
**Notes:** The review step is to attempt a candle write outside the guard and confirm rejection. "A candle should be impossible to write without going through the guard, not just discouraged."

---

## Boot criterion & seed data

| Option | Description | Selected |
|--------|-------------|----------|
| Real Postgres tests + health-checked boot command + versioned seed | Proves roles/permissions; "boots" means health checks pass | ✓ |
| Mock/SQLite tests + "process started" check | Faster, proves nothing about the guard or the stack | |
| Hand-edited mapping rows | Simple once, drifts and cannot be re-applied | |

**User's choice:** Tests run against a real Postgres, never SQLite or mocks; the permission test connects as the real ingestion role. "Boots" means one command starts all four services and every health check passes, with each stub's health check failing when the DB is unreachable. Mapping rows come from an idempotent, versioned seed step.
**Notes:** Compose Postgres is acceptable as the harness if simpler. NUMERIC sizes remain planner discretion under the no-float rule.

---

## the agent's Discretion

- Exact `NUMERIC` precision/scale per column.
- Test harness: Compose Postgres vs testcontainers (must be real Postgres; permission test uses the real ingestion role).
- Whether the backup trigger ships in Phase 1.

## Deferred Ideas

- Symbol-rename handling (MATIC→POL) and mapping re-validation — Phase 2.
- Exchange pagination and rate-limit specifics — Phase 2.
- Backup trigger — only if a bypass attempt justifies it.
