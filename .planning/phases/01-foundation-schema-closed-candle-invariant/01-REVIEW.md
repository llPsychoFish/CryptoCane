---
phase: 01-foundation-schema-closed-candle-invariant
reviewed: 2026-12-07T14:21:13Z
depth: standard
files_reviewed: 34
files_reviewed_list:
  - alembic/env.py
  - alembic.ini
  - alembic/script.py.mako
  - alembic/versions/0001_exchanges_instruments_markets.py
  - alembic/versions/0002_candles.py
  - alembic/versions/0003_timeframe_interval_and_upsert_closed.py
  - alembic/versions/0004_seed_reference_data.py
  - app/__init__.py
  - app/cli.py
  - app/config.py
  - app/db.py
  - app/domain/__init__.py
  - app/domain/money.py
  - app/domain/time.py
  - app/domain/types.py
  - app/healthcheck.py
  - app/main.py
  - app/seed.py
  - app/workers/__init__.py
  - app/workers/ingest.py
  - app/workers/jobs.py
  - docker-compose.yml
  - docker-entrypoint-initdb.d/00-roles.sh
  - Dockerfile
  - .env.example
  - .gitignore
  - pyproject.toml
  - scripts/verify_roles.sql
  - tests/conftest.py
  - tests/integration/test_cli.py
  - tests/integration/test_guard.py
  - tests/integration/test_health.py
  - tests/unit/test_bars.py
  - tests/unit/test_money.py
  - tests/unit/test_secrets.py
  - tests/unit/test_time.py
findings:
  critical: 0
  warning: 5
  info: 4
  total: 9
status: issues_found
---

# Phase 1: Code Review Report

**Reviewed:** 2026-12-07T14:21:13Z
**Depth:** standard
**Files Reviewed:** 34
**Status:** issues_found

## Summary

The Phase 1 foundation is well constructed. The core security invariant holds up under
adversarial reading: `upsert_closed` is the only write path for `candles`, it is
`SECURITY DEFINER` with `search_path = public, pg_temp` (pg_temp last), all references
inside it are schema-qualified, and the runtime roles hold no table DML — `cryptocane_ingest`
gets `EXECUTE` only, `PUBLIC` gets nothing. NULL inputs are gated before interval math, and
`RETURN FOUND` after `INSERT … ON CONFLICT DO NOTHING` correctly distinguishes a new row from
an idempotent no-op. Migrations are atomic (no explicit BEGIN/COMMIT), downgrades drop in FK
order, and the test harness genuinely pins itself to `cryptocane_test` with a pre-Alembic DSN
check plus a per-connection `current_database()` assertion.

I verified the CLI exit-code contract empirically rather than assuming it: SQLAlchemy's
asyncpg adapter exposes `.sqlstate` on `exc.orig` (it is set from the driver error at
`AsyncAdapt_asyncpg_dbapi.Error.__init__`), so the `23514 → exit 3` mapping is sound. Ruff
passes on `app/`, `alembic/`, and `tests/`. Unit tests pass (22/22). No hardcoded secrets; `.env`
is untracked and gitignored; `00-roles.sh` quotes the psql password variables correctly.

The defects found are not in the security-critical path. They are: an import-time coupling that
makes the "no DB needed" unit run depend on `APP_DATABASE_URL`; a Compose stack with no migration
step so a fresh boot is unhealthy; a latent `1d` interval-vs-timedelta divergence under non-UTC
session timezones; and two gaps in what the single write gate actually validates (bar alignment,
signs of close/volume). All are WARNING/INFO tier.

## Narrative Findings (AI reviewer)

_No structural (fallow) findings were provided for this review; all findings below are from direct code review._

### Critical Issues

None. The closed-candle write gate and privilege model survived adversarial review.

### Warnings

#### WR-01: `app.main` creates a DB engine at import and hard-requires `APP_DATABASE_URL`

**File:** `app/main.py:26`, `app/main.py:38`, `app/db.py:53-55`
**Issue:** `app = create_app()` runs at module import, and `create_app()` immediately calls
`app_engine()`, which raises `RuntimeError` when `APP_DATABASE_URL` is unset/empty. Because
pytest imports every test module at collection time regardless of marker, the documented
"no database required" run `pytest -m "not db"` fails during collection of
`tests/integration/test_health.py` (which imports `app.main`) whenever `APP_DATABASE_URL` is
absent. Verified:

```
$ APP_DATABASE_URL= .venv/bin/python -m pytest -m "not db" -q
E   RuntimeError: APP_DATABASE_URL is not set; this process cannot build its database engine
ERROR tests/integration/test_health.py
```

Secondary issue: the engine built at import is never disposed (no `lifespan`/shutdown hook), and
it is built even when a caller passes an explicit engine to `create_app()` in tests.
**Fix:** Build the engine lazily inside the route (or via a FastAPI `lifespan` handler) so importing
`app.main` has no DSN dependency, and dispose it on shutdown:
```python
@application.get("/health")
async def health() -> JSONResponse:
    engine = probe_engine  # already resolved lazily by the factory
    ok = await probe(engine)
    ...
```
At minimum, make `create_app(engine=None)` defer `app_engine()` until first request and guard the
module-level `app = create_app()` so import never raises on a missing DSN.

#### WR-02: Compose stack has no migration step — a fresh `docker compose up --wait` is unhealthy

**File:** `docker-compose.yml:29-71`, `Dockerfile:12-16`
**Issue:** `api`, `ingest`, and `jobs` all health-check via `python -m app.healthcheck`, which
returns 503/exit 1 until `public.candles` and `public.upsert_closed` exist. No service runs
`alembic upgrade head`, and the image does not even copy `alembic/` or `alembic.ini`, so
migrations are impossible from inside the stack. The success criterion ("all four processes boot
from Compose in one command") therefore only holds if a developer has *already* run
`alembic upgrade head` from the host against the dev database. On a fresh clone the three app
services stay unhealthy and `--wait` fails.
**Fix:** Add a one-shot migration service (requires copying `alembic/` + `alembic.ini` into the
image and giving it the owner DSN), and make `api`/`ingest`/`jobs` depend on it completing:
```yaml
  migrate:
    image: cryptocane-app:local
    command: ["alembic", "upgrade", "head"]
    environment:
      DATABASE_URL: postgresql+asyncpg://cryptocane_owner:${OWNER_PASSWORD}@postgres:5432/cryptocane
    depends_on:
      postgres:
        condition: service_healthy
```
and add `depends_on: { migrate: { condition: service_completed_successfully } }` to the app
services. (This also means `api` should not receive the owner DSN — keep it on `migrate` only.)

#### WR-03: `1d` bar length is a calendar day in SQL but a fixed 24h `timedelta` in Python

**File:** `alembic/versions/0003_timeframe_interval_and_upsert_closed.py:35`, `app/domain/time.py:19`
**Issue:** The SQL mapping uses `interval '1 day'`. For `timestamptz + interval`, PostgreSQL
advances a *calendar* day in the session timezone, which is 23h/25h across a DST transition when
the session timezone observes DST. The Python mapping is `timedelta(days=1)`, which is always
exactly 86400s. They agree under the default UTC session timezone (the container default) but
diverge if the session timezone is ever set to a DST zone. `test_timeframe_mappings_agree` cannot
catch this because it compares the *interval value* (`interval '1 day'` → `timedelta(days=1)`),
not the computed close time, so it gives false confidence that the two paths agree on bar
boundaries.
**Fix:** Use an absolute duration in SQL to match the Python contract:
```sql
WHEN '1d' THEN interval '24 hours'
```
(`interval '24 hours'` is added as absolute time regardless of session timezone.)

#### WR-04: `upsert_closed` validates closure but not `open_time` alignment to the timeframe grid

**File:** `alembic/versions/0003_timeframe_interval_and_upsert_closed.py:76-118`
**Issue:** The gate rejects bars whose computed close is after `now()`, but accepts any
`open_time` that is already closed. An ingest caller can therefore store a "closed" bar at an
unaligned `open_time` (e.g. `10:30` for `1h`, or `03:00` for `4h`) — `v_close = open_time + tf`
may still be in the past, so it passes. Nothing else rejects it: the `candles` CHECK constraint
only validates the timeframe enum and OHLC sanity. Since the PK is the exact `open_time`, a
malformed feed could create multiple rows representing the same logical bar at different offsets,
silently corrupting counts and downstream `BarView`/backtest assumptions. Phase 2's exchange data
is aligned, so the practical risk is low, but the single write path is the correct place to
enforce the invariant.
**Fix:** Reject unaligned open_times inside `upsert_closed` before the insert, e.g. for the
hour-based timeframes:
```sql
IF p_open_time <> date_trunc(
       CASE p_timeframe WHEN '1h' THEN 'hour'
                        WHEN '4h' THEN 'hour' END,
       p_open_time AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'
   AND p_timeframe IN ('1h','4h') THEN
    RAISE EXCEPTION 'unaligned open_time % for %', p_open_time, p_timeframe
        USING ERRCODE = 'check_violation';
END IF;
```
(or add a `CHECK (date_trunc(...) …)` / generated-column constraint). Handle `1d` against the UTC
day boundary explicitly.

#### WR-05: `candles` sanity CHECK does not constrain close/low positivity or volume sign

**File:** `alembic/versions/0002_candles.py:37-40`
**Issue:** `candle_ohlc_sane` requires `high >= low`, `high >= open`, `high >= close`,
`low <= open`, `low <= close`, `open > 0`. It does **not** require `close > 0`, `low > 0`, or
`volume >= 0`. A candle with a positive `open`/`high` but a negative `close`, `low`, or `volume`
passes the gate and would silently poison indicators and any P&L derived from it. Since the
schema is declared "final" and this is the last place to catch it, the invariant should be
complete.
**Fix:**
```sql
CONSTRAINT candle_ohlc_sane CHECK (
    high >= low AND high >= open AND high >= close
    AND low <= open AND low <= close
    AND open > 0 AND close > 0 AND low > 0 AND volume >= 0
)
```

### Info

#### IN-01: Duplicate assertion in the exit-code contract test

**File:** `tests/integration/test_cli.py:29-30`
**Issue:** Line 30 re-asserts the same call as line 29 (once with the literal `3`, once with
`EXIT_REJECTED`). Redundant, not wrong.
**Fix:** Drop one of the two lines (keep the symbolic `EXIT_REJECTED` assertion).

#### IN-02: Identical heartbeat/signal loop duplicated across workers

**File:** `app/workers/ingest.py:26-43`, `app/workers/jobs.py:25-42`
**Issue:** `_run` is byte-for-byte identical except the log label and engine accessor. Duplication
means a future shutdown/heartbeat fix must be applied twice.
**Fix:** Extract a shared `async def heartbeat(engine, *, label, heartbeat_seconds)` helper (e.g. in
`app/workers/__init__.py`) and have both modules call it.

#### IN-03: `to_decimal` does not guard `None`/non-finite input

**File:** `app/domain/money.py:13-21`
**Issue:** `to_decimal(None)` raises `decimal.InvalidOperation` (`Decimal("None")`), and
`to_decimal(float("nan"))` yields `Decimal('NaN')`, which can then propagate silently through money
math. The function is documented as the single ingestion-boundary conversion, so a clear error (or
an explicit reject) is preferable to a downstream `NaN`.
**Fix:** Add an explicit guard:
```python
def to_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if value is None:
        raise ValueError("cannot convert None to Decimal")
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError(f"non-finite decimal from {value!r}")
    return result
```

#### IN-04: Privilege-probe table is created without a leftover guard

**File:** `tests/integration/test_guard.py:163`
**Issue:** `CREATE TABLE public._priv_probe (id int)` is not `IF NOT EXISTS`/drop-first. If a prior
run fails between CREATE and the `finally` DROP (e.g. process kill), the next run errors on
"relation already exists" instead of testing privileges.
**Fix:** `DROP TABLE IF EXISTS public._priv_probe` before creating it (or use a uniquely named
table per run).

---

_Reviewed: 2026-12-07T14:21:13Z_
_Reviewer: the agent (gsd-code-reviewer)_
_Depth: standard_
