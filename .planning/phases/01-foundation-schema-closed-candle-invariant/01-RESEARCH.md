# Phase 1: Foundation, Schema & Closed-Candle Invariant — Research

**Researched:** 2026-12-06
**Domain:** PostgreSQL privilege-guarded write path, candle schema, async migrations, Compose health
**Confidence:** HIGH (Postgres/Compose/Alembic semantics) / HIGH (schema) — no LOW-item is load-bearing

<user_constraints>
## User Constraints (from CONTEXT.md)

### Locked Decisions
- **D-01:** Use a canonical `instruments` table keyed by the ccxt standard name (e.g. `BTC/USDT`). — **Reversibility:** one-way — every candle row, signal and backtest references this identity; changing the naming model means migrating the entire candle history and re-running every stored result.
- **D-02:** Keep a separate per-exchange symbol mapping table translating native symbols (`BTCUSDT`, `BTC-USDT`) to the canonical instrument. Candles reference `(exchange, instrument)` and never store a native symbol; a symbol quirk is fixed in one mapping row. — **Reversibility:** costly — the mapping table itself is cheap to change, but any native symbol that leaked onto candles would require a data migration plus re-ingest.
- **D-03:** `candles` is keyed on `(exchange, instrument, timeframe, open_time)` with a unique constraint, enabling idempotent upserts and cheap gap detection. — **Reversibility:** one-way — the key is what makes `upsert_closed` idempotent and gap queries correct; changing it invalidates the dedupe guarantee and all gap logic.
- **D-04:** Store all timestamps as `timestamptz` in UTC. Exchanges send epoch milliseconds; convert exactly once at the ingestion boundary and nowhere else. — **Reversibility:** one-way — a storage-type or timezone-discipline change touches every table and every backtest.
- **D-05:** A bar closes at `open_time + timeframe`. It is visible to `as_of(t)` when `close_time <= t`; a bar closing exactly at `t` is visible because it has closed. A bar still open at `t` is never visible. This is the look-ahead-bias guard and must be a tested rule, not an implicit convention. — **Reversibility:** one-way — a wrong edge here silently inflates every backtest result.
- **D-06:** Store prices, fees and P&L in `NUMERIC` with at least 10 decimal places; exact precision/scale per column is the planner's choice. No price, fee or P&L column may be a float. Apply `Decimal(str(x))` exactly once at the ingestion boundary — never `Decimal(float)` — and prefer the exchange's original text where the API exposes it. Floats remain acceptable only inside indicator math; anything entering a trade or P&L calculation returns to `Decimal`. — **Reversibility:** one-way — changing column types later means migrating every candle and trade and recomputing stored P&L.
- **D-07:** Enforce the closed-candle rule in the database, not in application convention. The ingestion role has no direct `INSERT`/`UPDATE` on `candles` — only `EXECUTE` on `upsert_closed`. The function is `SECURITY DEFINER` with a fixed `search_path`. A cheap trigger may be added as a backup. — **Reversibility:** costly — privileges can be adjusted without data migration, but later phases will have been built assuming this is the only write path.
- **D-08:** Tests must prove both failure modes: a direct `INSERT` as the real ingestion role fails with permission denied, and calling `upsert_closed` with an unclosed candle is rejected. Tests run against a real Postgres — never SQLite or mocks — because the guard depends on actual roles and permissions. The permission test must connect as the real ingestion role. — **Reversibility:** costly — a mock-based harness would have to be discarded and every invariant test rewritten.
- **D-09:** "Boots" has a concrete meaning: each of the `api`, `ingest`, `jobs` stubs exposes a health check that fails when the database is unreachable, and the criterion is one command that starts all four Compose services and verifies every health check passes. A process that merely starts does not count. — **Reversibility:** reversible — a local harness detail.
- **D-10:** Exchange and instrument mapping rows come from an idempotent, versioned seed step that is safe to re-run — not hand-edited rows. — **Reversibility:** reversible — the seed can be edited and re-run.

### the agent's Discretion
- Exact `NUMERIC` precision and scale per column (floor: 10 decimal places, no float columns).
- Test harness choice between the Compose Postgres and testcontainers, provided tests run against real Postgres and the permission test uses the real ingestion role. The Compose Postgres is explicitly fine if simpler.
- Whether the backup trigger ships in Phase 1 or waits until a bypass attempt demonstrates the need.

### Deferred Ideas (OUT OF SCOPE)
- Exact `NUMERIC` precision/scale per column — planner decides (floor 10 dp).
- Whether the backup trigger ships in Phase 1 — deferred until justified.
- Symbol-rename handling (e.g. MATIC→POL) and re-validation of exchange mappings — Phase 2.
- Exchange rate-limit specifics and pagination — Phase 2.
</user_constraints>

<phase_requirements>
## Phase Requirements

| ID | Description (verbatim from REQUIREMENTS.md) | Research Support |
|----|-------------|------------------|
| DATA-02 | "System never stores an unclosed candle; a single `upsert_closed` writer rejects any bar whose close time is in the future" `[VERIFIED: .planning/REQUIREMENTS.md:13]` | §Pattern 1–2 (role model + function DDL), §Validation T3 |
| OPS-01 | "Project runs locally via Docker Compose with `api`, `ingest`, `jobs` and `postgres` services" `[VERIFIED: .planning/REQUIREMENTS.md:74]` | §Pattern 5 (healthchecks, `up --wait`) |
| OPS-04 | "All secrets live in a gitignored `.env`; the repository stays private" `[VERIFIED: .planning/REQUIREMENTS.md:77]` | §Pattern 6; `.gitignore` already contains `.env` / `.env.*` `[VERIFIED: .gitignore:10-11]` |
</phase_requirements>

## Summary

Phase 1 is not research-heavy in the stack sense — the architecture is already specified. The genuinely load-bearing unknowns are three, and all three are now answered with exact SQL/YAML:

1. **The privilege model must be three roles, not two.** A guard built by `REVOKE INSERT` fails if the app connects as the role that owns the table (the owner can always re-grant itself). The migration/DDL role must be separate from the runtime ingestion role. The ingestion role then gets **zero** table privileges — which it receives by default anyway, since new roles are granted nothing on new tables — plus `EXECUTE` on one function and `SELECT` for gap checks.
2. **`SECURITY DEFINER` needs `SET search_path` *and* an explicit `REVOKE … FROM PUBLIC` in the same transaction**, because PostgreSQL grants `EXECUTE` to `PUBLIC` on new functions by default. Both requirements are stated in the official `CREATE FUNCTION` docs.
3. **`docker compose up --wait` is the "one command verifies every healthcheck" primitive** — it exits non-zero if any service with a healthcheck is not healthy, and is the same condition `depends_on: condition: service_healthy` uses.

**Primary recommendation:** build the guard as `cryptocane_owner` (DDL only), `cryptocane_ingest` (EXECUTE on `upsert_closed` + SELECT), `cryptocane_app` (SELECT only); create tables/functions/grants in one Alembic revision authored with `op.execute`; make every one of `api`/`ingest`/`jobs` healthcheck by probing that `public.candles` and `public.upsert_closed` exist (a bare `SELECT 1` only proves connectivity).

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|---|---|---|---|
| Closed-bar rejection | Database (function + role) | Domain (`BarView`) | D-07: must be structurally impossible to bypass; Python is a convenience, not the guard |
| Idempotent candle write | Database (`ON CONFLICT`) | — | Unique key is the dedupe authority; app retries are harmless |
| `as_of(t)` look-ahead guard | Domain (pure) | — | Strategies must never hold a session; the type itself withholds future bars |
| Schema/migrations | Database (owner role, Alembic) | — | Runtime roles must not hold DDL |
| Boot verification | Compose / container runtime | API (`/health`) | Compose decides "healthy"; `/health` gives a human/HTTP-readable reason |

## Standard Stack

Versions re-verified against the PyPI JSON API on 2026-12-06 (all match `research/STACK.md`): `fastapi 0.165.2`, `uvicorn 0.55.0`, `pydantic 2.14.4`, `pydantic-settings 2.16.4`, `sqlalchemy 2.1.10`, `asyncpg 0.32.0`, `alembic 1.20.1`, `pytest 9.2.0`, `pytest-asyncio 1.5.0`, `httpx 0.29.0`, `ruff 0.17.6` `[VERIFIED: pypi.org/pypi/*/json]`. Image: `postgres:18` `[CITED: research/STACK.md]`.

Two additions Phase 1 needs that STACK.md does not pin: **`psycopg[binary]` is *not* needed** (healthchecks use asyncpg), and **no `python-dotenv`** — `pydantic-settings` reads `.env` itself `[CITED: docs.pydantic.dev/concepts/pydantic_settings]`.

### Package Legitimacy Audit

| Package | Registry | Latest release | Source Repo | Verdict | Disposition |
|---|---|---|---|---|---|
| fastapi | PyPI | 0.165.2 (2026-12-05) | github.com/fastapi/fastapi | OK | Approved |
| uvicorn | PyPI | 0.55.0 (2026-11-28) | github.com/Kludex/uvicorn | OK | Approved |
| pydantic / pydantic-settings | PyPI | 2.14.4 / 2.16.4 | github.com/pydantic/* | OK | Approved |
| sqlalchemy / alembic | PyPI | 2.1.10 / 1.20.1 | sqlalchemy.org / github.com/sqlalchemy/alembic | OK | Approved |
| asyncpg | PyPI | 0.32.0 (2026-10-06) | github.com/MagicStack/asyncpg | OK | Approved |
| pytest / pytest-asyncio / httpx / ruff | PyPI | 9.2.0 / 1.5.0 / 0.29.0 / 0.17.6 | pytest-dev, encode, astral-sh | OK | Approved |

`gsd-tools query package-legitimacy check --ecosystem pypi` returned `SUS` for all of the above with reasons `too-new` / `unknown-downloads` / `no-repository`. **These are checker artifacts, not risk signals:** the `too-new` test compares the *latest release date* (SQLAlchemy shipped a release 2 days ago) against package age, and the seam has no PyPI download metric. Every package above resolves on PyPI with a maintainer-controlled repo; none is a slopsquat. Note this so the planner does not add nine needless checkpoints. If strict protocol compliance is preferred, one `checkpoint:human-verify` before the first `uv sync` covers all of them.

## Architecture Patterns

### Pattern 1: Three-role privilege model (roles created outside Alembic)

`CREATE ROLE` needs a superuser, so it runs from `docker-entrypoint-initdb.d/00-roles.sh` (a `.sh` so passwords come from the environment), not from a migration. Alembic then runs as `cryptocane_owner`.

```sql
-- 00-roles.sql (superuser, once per cluster)
CREATE ROLE cryptocane_owner  LOGIN PASSWORD :'owner_pw';
CREATE ROLE cryptocane_ingest LOGIN PASSWORD :'ingest_pw';
CREATE ROLE cryptocane_app    LOGIN PASSWORD :'app_pw';

-- separate test database on the same instance (initdb/superuser only; CREATE DATABASE
-- cannot run inside a transaction, so the shell wrapper guards it against re-run)
CREATE DATABASE cryptocane_test OWNER cryptocane_owner;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;              -- PG15+ hardening; already default
GRANT  USAGE  ON SCHEMA public TO cryptocane_ingest, cryptocane_app;
GRANT  CONNECT ON DATABASE cryptocane TO cryptocane_ingest, cryptocane_app;
GRANT  CONNECT ON DATABASE cryptocane_test TO cryptocane_ingest, cryptocane_app;

-- future functions created by the owner are not world-executable
ALTER DEFAULT PRIVILEGES FOR ROLE cryptocane_owner IN SCHEMA public
  REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

-- future tables created by the owner are readable but never writable by runtime roles
-- (prevents a later phase from "fixing" zero access with a broad GRANT ALL, which
-- would restore write access to candles)
ALTER DEFAULT PRIVILEGES FOR ROLE cryptocane_owner IN SCHEMA public
  GRANT SELECT ON TABLES TO cryptocane_ingest, cryptocane_app;
```

Sources: `REVOKE CREATE ON SCHEMA public` `[CITED: postgresql.org/docs/15/ddl-schemas.html]`; the `ALTER DEFAULT PRIVILEGES … REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC` form is verbatim from the docs `[VERIFIED: postgresql.org/docs/current/sql-alterdefaultprivileges.html]`.

**Why nothing is revoked from `cryptocane_ingest` on `candles`:** a freshly created role holds **no** table privileges. The guard works by *omission*, which is stronger than revocation — there is no statement a later migration can "forget to re-apply". Still add `REVOKE ALL ON TABLE candles FROM PUBLIC` as belt-and-braces.

### Pattern 2: `upsert_closed` — SECURITY DEFINER, fixed `search_path`, closed-bar check

```sql
CREATE FUNCTION public.timeframe_interval(tf text) RETURNS interval
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT CASE tf WHEN '1h' THEN interval '1 hour'
                 WHEN '4h' THEN interval '4 hours'
                 WHEN '1d' THEN interval '1 day' END
$$;

CREATE FUNCTION public.upsert_closed(
  p_exchange text, p_instrument text, p_timeframe text, p_open_time timestamptz,
  p_open numeric, p_high numeric, p_low numeric, p_close numeric, p_volume numeric
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  v_close    timestamptz;
  v_open     numeric; v_high numeric; v_low numeric; v_close_stored numeric; v_volume numeric;
  v_diff     text;
BEGIN
  -- Reject NULL inputs before any interval math: a NULL open_time or timeframe would
  -- make v_close NULL and masquerade as the "unknown timeframe" path, while NULL
  -- numerics would bypass the NOT NULL intent via a confusing failure. One explicit gate.
  IF p_exchange IS NULL OR p_instrument IS NULL OR p_timeframe IS NULL OR p_open_time IS NULL
     OR p_open IS NULL OR p_high IS NULL OR p_low IS NULL OR p_close IS NULL OR p_volume IS NULL THEN
    RAISE EXCEPTION 'upsert_closed rejects NULL input (exchange=%, instrument=%, timeframe=%, open_time=%)',
      p_exchange, p_instrument, p_timeframe, p_open_time USING ERRCODE = 'check_violation';
  END IF;
  v_close := p_open_time + public.timeframe_interval(p_timeframe);
  IF v_close IS NULL THEN                      -- unknown timeframe ⇒ interval NULL ⇒ '<' is NULL
    RAISE EXCEPTION 'unknown timeframe %', p_timeframe USING ERRCODE = 'check_violation';
  END IF;
  IF v_close > now() THEN
    RAISE EXCEPTION 'unclosed bar: % % % closes % (now %)',
      p_exchange, p_instrument, p_timeframe, v_close, now() USING ERRCODE = 'check_violation';
  END IF;
  -- Append-only: compare, warn on drift, never overwrite.
  SELECT c.open, c.high, c.low, c.close, c.volume
    INTO v_open, v_high, v_low, v_close_stored, v_volume
    FROM public.candles c
   WHERE c.exchange = p_exchange AND c.instrument = p_instrument
     AND c.timeframe = p_timeframe AND c.open_time = p_open_time;
  IF FOUND THEN
    v_diff := concat_ws(', ',
      CASE WHEN v_open         IS DISTINCT FROM p_open    THEN 'open'   END,
      CASE WHEN v_high         IS DISTINCT FROM p_high    THEN 'high'   END,
      CASE WHEN v_low          IS DISTINCT FROM p_low     THEN 'low'    END,
      CASE WHEN v_close_stored IS DISTINCT FROM p_close   THEN 'close'  END,
      CASE WHEN v_volume       IS DISTINCT FROM p_volume  THEN 'volume' END);
    IF v_diff <> '' THEN
      RAISE WARNING 'upsert_closed mismatch for (%) % % @ %: differing column(s) [%]',
        p_exchange, p_instrument, p_timeframe, p_open_time, v_diff;
    END IF;
  END IF;
  -- Race-safety unchanged: a concurrent insert between the SELECT and this INSERT
  -- may skip the mismatch warning; ON CONFLICT still prevents any overwrite. Acceptable.
  INSERT INTO public.candles
    (exchange, instrument, timeframe, open_time, open, high, low, close, volume)
  VALUES (p_exchange, p_instrument, p_timeframe, p_open_time,
          p_open, p_high, p_low, p_close, p_volume)
  ON CONFLICT (exchange, instrument, timeframe, open_time) DO NOTHING;
  RETURN FOUND;                                 -- true ⇔ a new row landed
END $$;

-- No explicit BEGIN/COMMIT: Alembic runs the whole revision in one transaction, so the
-- CREATE and the REVOKE/GRANT are already atomic. Emitting BEGIN/COMMIT inside the
-- revision would fight Alembic's transaction control.
REVOKE ALL ON FUNCTION public.upsert_closed(text,text,text,timestamptz,numeric,numeric,numeric,numeric,numeric) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.upsert_closed(text,text,text,timestamptz,numeric,numeric,numeric,numeric,numeric) TO cryptocane_ingest;
```

Facts this leans on, all from the official docs:
- Default grant of `EXECUTE` to `PUBLIC` on new functions, and the recommendation to create + revoke + grant **in a single transaction** `[VERIFIED: postgresql.org/docs/current/sql-createfunction.html]`.
- `SET search_path = admin, pg_temp` as the documented safe arrangement — trusted schema(s), then `pg_temp` **last** so a temp table cannot mask `public.candles` `[VERIFIED: postgresql.org/docs/current/sql-createfunction.html]`. Fully qualifying `public.candles` inside the body is the second layer.
- `ON CONFLICT (cols) DO NOTHING` uses unique-index inference; `DO UPDATE` requires an explicit conflict target `[VERIFIED: postgresql.org/docs/current/sql-insert.html]`.
- `timestamptz + interval → timestamptz` `[VERIFIED: postgresql.org/docs/current/functions-datetime.html]`.

**`now()` vs `clock_timestamp()`:** `now()` is the transaction timestamp, constant for the whole transaction. Use it deliberately — a batch of inserts in one transaction is judged against one instant, so a slow batch cannot half-accept a bar. Do **not** add a caller-supplied `p_as_of` parameter: that is a documented bypass (caller passes the future). Tests exercise the boundary by choosing bar timestamps relative to real `now()`.

**`DO NOTHING` vs `DO UPDATE`:** use `DO NOTHING` for Phase 1 (history is append-only; a replayed live bar cannot silently rewrite a stored one). To keep drift observable without overwriting, the function first `SELECT`s the stored row and `RAISE WARNING`s the key plus any differing OHLCV columns; it never `UPDATE`s. A concurrent insert between that `SELECT` and the `INSERT` may skip the warning — accepted, because `ON CONFLICT DO NOTHING` still guarantees no overwrite. If Phase 2 needs REST-corrected bytes for a bar the WS wrote first, add a separate `p_overwrite boolean DEFAULT false` and record it — do not make overwrite the default.

### Pattern 3: Schema DDL (D-01..D-06, D-10)

```sql
CREATE TABLE exchanges (
  code text PRIMARY KEY,                     -- 'binance' | 'bybit' | 'okx'
  name text NOT NULL,
  taker_fee_bps numeric(6,2) NOT NULL DEFAULT 10.00,
  maker_fee_bps numeric(6,2) NOT NULL DEFAULT 10.00);

CREATE TABLE instruments (
  symbol text PRIMARY KEY,                   -- ccxt unified: 'BTC/USDT'
  base text NOT NULL, quote text NOT NULL,
  reference_exchange text REFERENCES exchanges(code),   -- frozen in Phase 2
  active boolean NOT NULL DEFAULT true);

CREATE TABLE instrument_symbols (            -- D-02 native mapping
  exchange text NOT NULL REFERENCES exchanges(code),
  instrument text NOT NULL REFERENCES instruments(symbol),
  native_symbol text NOT NULL,               -- 'BTCUSDT' | 'BTC-USDT'
  PRIMARY KEY (exchange, instrument),
  UNIQUE (exchange, native_symbol));

CREATE TABLE markets (
  exchange text NOT NULL REFERENCES exchanges(code),
  instrument text NOT NULL REFERENCES instruments(symbol),
  tick_size numeric(28,12) NOT NULL, lot_size numeric(28,12),
  active boolean NOT NULL DEFAULT true,
  PRIMARY KEY (exchange, instrument));

CREATE TABLE candles (
  exchange text NOT NULL REFERENCES exchanges(code),
  instrument text NOT NULL REFERENCES instruments(symbol),
  timeframe text NOT NULL CHECK (timeframe IN ('1h','4h','1d')),
  open_time timestamptz NOT NULL,
  open  numeric(28,12) NOT NULL, high numeric(28,12) NOT NULL,
  low   numeric(28,12) NOT NULL, close numeric(28,12) NOT NULL,
  volume numeric(38,12) NOT NULL,
  ingested_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (exchange, instrument, timeframe, open_time),
  CONSTRAINT candle_ohlc_sane CHECK (high >= low AND high >= open AND high >= close
                                 AND low <= open AND low <= close AND open > 0));
CREATE INDEX candles_lookup_idx ON candles (instrument, timeframe, open_time DESC);
```

Notes: `numeric(28,12)` gives 12 dp — above D-06's 10 dp floor, room for sub-satoshi alts. Aggregates/fees may use `numeric(20,10)`. **Do not store `close_time`** as a column: `timestamptz + interval` is `STABLE`, not `IMMUTABLE`, so it cannot be a generated column, and a plain column would be writable by the function only — a drift risk for zero benefit. Derive it with `public.timeframe_interval(timeframe)` everywhere (SQL) and `timedelta` (Python). This deviates from `ARCHITECTURE.md`'s suggested `closed_at`; the derivation is testable in one place and cannot disagree with `open_time`.

Seed (D-10): one Alembic data revision with `INSERT … ON CONFLICT (code) DO UPDATE` for 3 exchanges / 8 instruments / 24 mappings, keyed so re-running is a no-op. Load the 8 coins and the two native symbol forms from `scripts/connectivity_test.py`'s confirmed formats `[VERIFIED: .planning/STATE.md:92-102]`.

### Pattern 4: Alembic async layout and revision order

`alembic init -t async alembic` generates the async `env.py`; `run_migrations_online()` uses `async_engine_from_config(...prefix="sqlalchemy.")` + `connection.run_sync(do_run_migrations)` `[VERIFIED: alembic.sqlalchemy.org/en/latest/cookbook.html]`. Raw SQL in a revision goes through `op.execute("…")` `[VERIFIED: alembic.sqlalchemy.org/en/latest/ops.html]`.

Revision order (one file each, all run as owner):
`0001_exchanges_instruments_markets` → `0002_candles` → `0003_timeframe_interval_and_upsert_closed` (function + `REVOKE`/`GRANT` + `GRANT SELECT`) → `0004_seed_reference_data`.

Two pitfalls this ordering avoids: (a) granting `EXECUTE` before the function exists (fails), and (b) creating the function before `ALTER DEFAULT PRIVILEGES` has been set by the owner — solved by doing the explicit `REVOKE` in the same revision regardless.

`env.py` DSNs: `DATABASE_URL` (owner, for `alembic upgrade head`), `INGEST_DATABASE_URL`, `APP_DATABASE_URL`. All from `pydantic-settings` reading `.env`.

### Pattern 5: Compose healthchecks that actually fail

```yaml
services:
  postgres:
    image: postgres:18
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U $${POSTGRES_USER} -d $${POSTGRES_DB}"]
      interval: 5s
      timeout: 3s
      retries: 10
      start_period: 10s
  api:
    depends_on: { postgres: { condition: service_healthy } }
    healthcheck: &db_health
      test: ["CMD", "python", "-m", "app.healthcheck"]
      interval: 10s
      timeout: 5s
      retries: 3
      start_period: 20s
  ingest: { depends_on: { postgres: { condition: service_healthy } }, healthcheck: *db_health }
  jobs:   { depends_on: { postgres: { condition: service_healthy } }, healthcheck: *db_health }
```

`pg_isready` returns exit 0 when accepting connections and 1 when rejecting `[VERIFIED: postgresql.org/docs/15/app-pg-isready.html]`. `depends_on: {condition: service_healthy}` is the documented long-form dependency `[VERIFIED: github.com/docker/compose — internal/e2e/testdata/TestUpInteractiveWaitsForHealthy/compose.yaml]`. `docker compose up --wait` "exits once the services are running or healthy" and fails with `application not healthy after <timeout>` if they are not `[VERIFIED: github.com/docker/compose — docs/reference/compose_up.md, pkg/compose/up.go]`.

**Do not use `pg_isready` in the Python containers** — the slim Python image has no Postgres client. `python -m app.healthcheck` runs the schema probe (reachable AND `candles` + `upsert_closed` exist) with a 3 s wait, exit 0/1. That is a *dependency* check, not liveness, which is what D-09 demands.

Honest limitation: Docker healthchecks do not restart containers; a container that goes unhealthy mid-run stays running. `--wait` catches boot failure only. Continuous detection is Phase 3's dead-man's-switch — note this in the plan rather than promising more than Compose does.

### Pattern 6: `GET /health` and secret hygiene

`/health` must run the schema probe and return `503` with `{"db": "down"}` on failure, `200 {"db":"ok"}` only when the DB is reachable **and** `candles`/`upsert_closed` exist. A route returning static `200 {"status":"ok"}` satisfies success criterion 1 but violates D-09's intent — plan the DB probe and tests that point the engine at a dead port and at a reachable database without the phase schema.

`.env` is already ignored: `.env` and `.env.*` appear at `.gitignore:10-11` `[VERIFIED: .gitignore:10-11]`, and `git check-ignore .env` exits 0 on this repo `[VERIFIED: shell, 2026-12-06]`. Commit `.env.example` with empty placeholders and add a CI/step check `! git grep -nE 'PASSWORD|TOKEN|dsn://[^:]+:[^@]+@' -- ':!.env.example'`.

### Pattern 7: `BarView.as_of(t)`

```python
def as_of(self, t: datetime) -> pd.DataFrame:                 # D-05
    if t.tzinfo is None:
        raise ValueError("as_of() requires a tz-aware UTC datetime")   # naive compare is a bug
    t = t.astimezone(timezone.utc)
    closed = self.open_times + self.timeframe                   # Timedelta, vectorised
    return self.frame.loc[closed <= t]                          # bar closing exactly at t IS visible
```

Construct `BarView` only from a query ordered by `open_time` with a uniqueness assertion — `as_of` can only be correct if the frame is strictly ascending and deduped.

### Anti-patterns to avoid
- **Two roles** (owner = runtime): `REVOKE INSERT` is then meaningless; the role re-grants itself.
- **`GRANT INSERT … TO cryptocane_ingest` "for backfill speed"** — deletes the invariant in one line.
- **`p_as_of` parameter on `upsert_closed`** — a caller-controlled clock is a bypass.
- **`Decimal(float)`** — `Decimal(str(x))` reproduces the exchange's text; `Decimal(x)` bakes in float error (D-06).
- **`search_path = public` without `pg_temp` last / without qualifying `public.candles`**.
- **`timeframe` stored as `interval`** — loses the `'1h'|'4h'|'1d'` contract that the unique key and ccxt both speak.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---|---|---|---|
| Idempotent write | read-then-insert / `SELECT … FOR UPDATE` dance | `INSERT … ON CONFLICT (key) DO NOTHING` | Atomic under concurrency; 1 round trip; `FOUND` reports insert-vs-noop |
| Privileged single write path | app-level "please use the repository" convention | role + `SECURITY DEFINER` function | D-07: convention is bypassable, privilege is not |
| Async migrations | hand-written `asyncpg` DDL script | `alembic init -t async` + `op.execute` | Versioned, reversible, one source of truth for schema |
| Boot readiness | `sleep 5` in the entrypoint | `healthcheck` + `depends_on: service_healthy` + `up --wait` | Deterministic; non-zero exit on failure |
| Timeframe arithmetic | per-call `if tf == '1h'` in Python **and** SQL | one `IMMUTABLE timeframe_interval(text)` SQL helper | Two mappings drift; one cannot |
| Secret loading | `os.environ[...]` + manual `.env` parse | `pydantic-settings` `BaseSettings` | Validation, typed defaults, `.env` support built in |

## Common Pitfalls

1. **`v_close > now()` with `v_close` NULL silently passes.** An unrecognised timeframe yields a NULL interval, `NULL > now()` is NULL, `IF NULL` is false → the row lands. Guard with the `IS NULL` raise *and* the `CHECK (timeframe IN …)`. This is the single most likely way this phase ships broken.
2. **Function created but `EXECUTE` still public.** Default `PUBLIC` grant is real; verify with `has_function_privilege('cryptocane_app','public.upsert_closed(text,text,text,timestamptz,numeric,numeric,numeric,numeric,numeric)','EXECUTE')` returning false.
3. **Tests connect as the owner**, so "direct INSERT fails" passes for the wrong reason or fails confusingly. The permission fixture must use the real ingestion-role DSN — under tests, `TEST_INGEST_DATABASE_URL` (which points at `cryptocane_test`) — and assert SQLSTATE **42501** (`insufficient_privilege`), not just "raises".
4. **`TRUNCATE` is a distinct privilege** from `DELETE`. Assert all four verbs (INSERT/UPDATE/DELETE/TRUNCATE) are denied; a test that only checks `INSERT` leaves a hole.
5. **Test isolation needs the owner.** Ingest cannot clean up; the session fixture truncates as owner, then the test acts as ingest.
6. **`depends_on` without `condition`** only waits for *start*, not readiness — the classic "api crash-loops because Postgres wasn't up yet".
7. **`$$` in Compose `healthcheck.test`** is Compose interpolation; `$${VAR}` escapes to a literal `${VAR}` for the shell `[ASSUMED]`. If it misbehaves, hardcode `-U cryptocane -d cryptocane`; the container's `POSTGRES_*` env is fixed for this stack.
8. **Configuring asyncpg with a `postgresql://` URL** — SQLAlchemy needs `postgresql+asyncpg://`; Alembic's `sqlalchemy.url` inherits the same requirement.
9. **Naive datetimes at the boundary.** `datetime.fromtimestamp(ms/1000)` returns *local* naive time. Use `datetime.fromtimestamp(ms/1000, tz=timezone.utc)` once, at ingestion (D-04).

## Validation Architecture

> `workflow.nyquist_validation` is `true` `[VERIFIED: .planning/config.json]` — section required.

### Test Framework
| Property | Value |
|---|---|
| Framework | pytest 9.2.0 + pytest-asyncio 1.5.0 |
| Config file | `pyproject.toml` `[tool.pytest.ini_options]` — none yet, Wave 0 |
| Quick run command | `pytest -m "not db" -q` |
| Full suite command | `pytest -q` (needs `docker compose up -d postgres`) |

### Phase Requirements → Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|---|---|---|---|---|
| DATA-02 | ingest role `INSERT INTO candles` → SQLSTATE 42501 | integration | `pytest tests/integration/test_guard.py::test_direct_insert_denied -x` | ❌ Wave 0 |
| DATA-02 | `UPDATE`/`DELETE`/`TRUNCATE` denied for ingest | integration | `...::test_direct_update_delete_truncate_denied -x` | ❌ Wave 0 |
| DATA-02 | `upsert_closed` with `open_time = now()` (bar still open) raises `check_violation` (23514) | integration | `...::test_unclosed_bar_rejected -x` | ❌ Wave 0 |
| DATA-02 | unknown timeframe rejected (not silently inserted) | integration | `...::test_unknown_timeframe_rejected -x` | ❌ Wave 0 |
| DATA-02 | re-insert identical candle → `count(*)` unchanged, function returns false | integration | `...::test_upsert_idempotent -x` | ❌ Wave 0 |
| DATA-02 | re-insert changed OHLCV → stored row unchanged, WARNING surfaced | integration | `...::test_upsert_mismatch_warns -x` | ❌ Wave 0 |
| DATA-02 | `EXECUTE` not held by `cryptocane_app` / `PUBLIC` | integration | `...::test_execute_privilege_only_ingest -x` | ❌ Wave 0 |
| DATA-02 | `BarView.as_of(t)` excludes bar closing after `t`, includes bar closing at `t` | unit | `pytest tests/unit/test_bars.py -q` | ❌ Wave 0 |
| DATA-02 | CLI attempt exits non-zero on rejection | integration | `pytest tests/integration/test_cli.py::test_cli_unclosed_exits_nonzero -x` | ❌ Wave 0 |
| OPS-01 | `/health` → 503 when engine points at a dead port | integration | `pytest tests/integration/test_health.py -x` | ❌ Wave 0 |
| OPS-01 | all four services healthy in one command | smoke (manual/CI) | `docker compose up -d --wait --wait-timeout 120` → exit 0 | ❌ Wave 0 |
| OPS-01 | Alembic upgrades an empty DB to head | integration | `alembic upgrade head && alembic current` | ❌ Wave 0 |
| OPS-04 | `.env` ignored, `.env.example` committed | unit | `pytest tests/unit/test_secrets.py -q` (wraps `git check-ignore`) | ❌ Wave 0 |

### Sampling Rate
- **Per task commit:** `pytest -m "not db" -q` + `ruff check .`
- **Per wave merge:** `pytest -q` against the live Compose Postgres
- **Phase gate:** full suite green **and** `docker compose up -d --wait` exit 0 **and** `python -m app.cli inspect` prints rows

### Wave 0 Gaps
- [ ] `tests/conftest.py` — `TEST_*` DSN fixtures against `cryptocane_test`, session `alembic upgrade head` on the test DB, `current_database()` safety assertion, truncate-between-tests
- [ ] `docker-entrypoint-initdb.d/00-roles.sh` creates the separate `cryptocane_test` database (same cluster, port 55432); `.env.example` carries the `TEST_*` DSNs
- [ ] `pyproject.toml` pytest config with a `db` marker
- [ ] `tests/unit/test_bars.py`, `tests/integration/test_guard.py`, `test_health.py`, `test_cli.py`

## Security Domain

`workflow.security_enforcement` is `true`, ASVS level 1 `[VERIFIED: .planning/config.json]`.

| ASVS Category | Applies | Standard Control |
|---|---|---|
| V2 Authentication | no (Phase 6) | — |
| V3 Session Management | no (Phase 6) | — |
| V4 Access Control | **yes** | Postgres roles + `SECURITY DEFINER`; least privilege per process |
| V5 Input Validation | **yes** | `CHECK` constraints + typed `numeric`; pydantic for config; parameterised SQL only |
| V6 Cryptography | no | No crypto in Phase 1; passwords are Postgres SCRAM, not app-managed |

| Threat Pattern | STRIDE | Mitigation |
|---|---|---|
| Privilege escalation via `search_path` temp-table shadowing | Elevation | `SET search_path = public, pg_temp` + schema-qualified `public.candles` |
| Silent bypass of the write guard | Tampering | No table DML for runtime roles; test asserts 42501 for all four verbs |
| Secret committed to git | Information disclosure | `.env*` ignored; `.env.example` only; tracked-file pattern scan |
| SQL injection in the `inspect` CLI | Tampering | Parameter binding; no f-string SQL |
| Look-ahead leak through a future bar | Tampering (data integrity) | DB rejection + `BarView.as_of` type boundary |

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|---|---|---|---|---|
| Docker | OPS-01 | ✓ | 29.10.1 | — |
| Docker Compose | OPS-01 | ✓ | v5.3.1 (`up --wait` supported) | — |
| uv | build/lock | ✓ | 0.12.1 | `pip` |
| Python (host) | tooling | ✓ | 3.12.3 | container uses `python:3.13-slim` `[CITED: STACK.md]` |
| PostgreSQL 18 | all | via container | `postgres:18` | — |

Host Python is 3.12.3 while the image targets 3.13 — harmless (Docker is the runtime), but `pyproject.toml` must set `requires-python = ">=3.12"` so a host `uv sync` still resolves.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|---|---|---|
| A1 | `$${VAR}` escapes Compose interpolation inside `healthcheck.test` | Pitfall 7 | Healthcheck passes the literal `${VAR}`; fix is a one-line hardcode |
| A2 | `DO NOTHING` (not `DO UPDATE`) is the right Phase 1 conflict action | Pattern 2 | Phase 2 needs an explicit correction path earlier than expected |
| A3 | The seed can be an Alembic data revision rather than a CLI command | Pattern 3 | Minor: a CLI seed is equally acceptable under D-10 |

## Open Questions (RESOLVED)

1. **"CLI command exiting non-zero" — which reading?** **RESOLVED — reading (a).** `python -m app.cli try-write-unclosed` attempts an unclosed write and exits **3** with `rejected as required`; `--expect-reject` inverts a 23514 rejection to exit **0** for CI (an unexpected success still exits **1**, any other error exits **2**). Adopted verbatim in plan 01-02 task 1 and its exit-code contract.
2. **Where do tests get Postgres?** **RESOLVED — a separate `cryptocane_test` database on the same Compose Postgres instance (host port 55432).** The init script creates `cryptocane_test` (owner `cryptocane_owner`, CONNECT for `cryptocane_ingest`/`cryptocane_app`); tests use only the `TEST_DATABASE_URL` / `TEST_INGEST_DATABASE_URL` / `TEST_APP_DATABASE_URL` DSNs, a session fixture runs `alembic upgrade head` against the test DB, and every connection asserts `current_database() = 'cryptocane_test'` before any TRUNCATE/write. Truncate `candles` as owner between tests. No testcontainers and no new dependency. This replaces the earlier idea of reusing the dev `cryptocane` DB: a test run must never be able to wipe Phase 2's backfilled history. Adopted in plan 01-01 (`00-roles.sh`, `.env.example`) and plan 01-02 task 3 (`tests/conftest.py`).

## Sources

### Primary (HIGH)
- `postgresql.org/docs/current/sql-createfunction.html` — `SECURITY DEFINER`, `SET search_path = admin, pg_temp`, default `PUBLIC` EXECUTE, create+grant in one transaction.
- `postgresql.org/docs/current/sql-alterdefaultprivileges.html` — `ALTER DEFAULT PRIVILEGES FOR ROLE … REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC`.
- `postgresql.org/docs/current/sql-insert.html` — `ON CONFLICT` conflict target rules, `DO NOTHING` vs `DO UPDATE`.
- `postgresql.org/docs/current/functions-datetime.html` — `timestamptz ± interval`.
- `postgresql.org/docs/15/ddl-schemas.html`, `/15/app-pg-isready.html` — `REVOKE CREATE ON SCHEMA public`, `pg_isready` exit status.
- `github.com/docker/compose` — `docs/reference/compose_up.md` (`--wait`, `--wait-timeout`), `pkg/compose/up.go`, e2e `depends_on: condition: service_healthy` fixture.
- `alembic.sqlalchemy.org/en/latest/cookbook.html`, `/ops.html` — `alembic init -t async`, `async_engine_from_config` + `run_sync`, `op.execute`.
- `pypi.org/pypi/<pkg>/json` — versions and upload dates, 2026-12-06.
- In-repo: `01-CONTEXT.md`, `REQUIREMENTS.md`, `ROADMAP.md`, `research/ARCHITECTURE.md`, `research/PITFALLS.md`, `.planning/config.json`, `.gitignore`.

### Secondary (MEDIUM)
- `docs.pydantic.dev/concepts/pydantic_settings` — `.env` loading (behaviour is stable; not re-fetched this session).

## Metadata

**Confidence breakdown**
- Standard stack: HIGH — versions re-read from PyPI; no new package introduced.
- Architecture (roles, function, DDL, Compose): HIGH — every clause traced to official docs above.
- Pitfalls: HIGH — the NULL-interval and PUBLIC-EXECUTE traps are documented semantics, not opinion.

**Research date:** 2026-12-06 · **Valid until:** ~2027-01-05 (Postgres/Compose semantics are stable; re-check Compose behaviour if the CLI major-bumps).
