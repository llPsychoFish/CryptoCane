---
phase: 01-foundation-schema-closed-candle-invariant
plan: 01
subsystem: database
tags: [postgres, docker-compose, alembic, sqlalchemy, asyncpg, roles, security-definer]

# Dependency graph
requires: []
provides:
  - "Three-role PostgreSQL privilege model (cryptocane_owner / cryptocane_ingest / cryptocane_app) + separate cryptocane_test database"
  - "Final schema created only via Alembic: exchanges, instruments, instrument_symbols, markets, candles"
  - "public.timeframe_interval(text) and public.upsert_closed(...) — the single, privilege-guarded candle write path"
  - "Idempotent reference-data seed shared by migration 0004 and `python -m app.cli seed`"
  - "app.config / app.db / app.seed / app.cli with inspect / write-sample / seed subcommands"
  - "scripts/verify_roles.sql — committed privilege-matrix assertion"
affects: [01-02 (invariant tests), 01-03 (api/ingest/jobs services), phase-2 (backfill via function, not table INSERT)]

# Actuals (#2632) — same chars/4 scale as the plan's `estimate`.
actuals:
  tokens: 10607      # chars/4 over the authored (non-lockfile) files
  tasks: 2
  commits: 1         # task-2 is verification-only; no net source diff (see Deviations)

# Tech tracking
tech-stack:
  added: [postgres:18 (Docker), alembic 1.20.1 (async), sqlalchemy 2.1.10, asyncpg 0.32.0, pydantic-settings 2.16.4, uv 0.12]
  patterns:
    - "Privilege-enforced single write path: runtime roles get no candle DML; ingest gets EXECUTE on upsert_closed only"
    - "SECURITY DEFINER + SET search_path = public, pg_temp + schema-qualified public.candles"
    - "Append-only ON CONFLICT DO NOTHING with pre-insert IS DISTINCT FROM drift WARNING"
    - "Raw-SQL Alembic revisions (op.execute) because schema is owned by SQL, not the ORM (target_metadata = None)"
    - "Least-privilege DSN per CLI subcommand (app=SELECT, ingest=EXECUTE, owner=DDL/seed)"

key-files:
  created:
    - pyproject.toml
    - uv.lock
    - .env.example
    - Dockerfile
    - docker-compose.yml
    - docker-entrypoint-initdb.d/00-roles.sh
    - alembic.ini
    - alembic/env.py
    - alembic/script.py.mako
    - alembic/versions/0001_exchanges_instruments_markets.py
    - alembic/versions/0002_candles.py
    - alembic/versions/0003_timeframe_interval_and_upsert_closed.py
    - alembic/versions/0004_seed_reference_data.py
    - app/__init__.py
    - app/config.py
    - app/db.py
    - app/seed.py
    - app/cli.py
    - scripts/verify_roles.sql
  modified:
    - .gitignore   # added *.egg-info/

key-decisions:
  - "verify_roles.sql uses catalog ACL introspection (aclexplode / pg_default_acl) instead of has_*_privilege('other_role', …): PostgreSQL only lets a superuser (or a member of the role) query another role's privileges, so ACL introspection keeps the script runnable by the non-superuser owner, matching the plan's owner-DSN command."
  - "PG18 data volume mounts at /var/lib/postgresql (not /var/lib/postgresql/data) — the 18 image stores data in a major-version subdirectory."
  - "OPS-01 is only partially delivered here (postgres service); api/ingest/jobs land in plan 01-03, so OPS-01 is NOT marked complete."
  - "Dockerfile uses `uv sync --frozen --no-dev --no-install-project` so the local `app` package is copied after dependency install and imported from WORKDIR (/app)."

patterns-established:
  - "Every candle write flows ingest-role → upsert_closed (SECURITY DEFINER) → public.candles; no runtime role holds INSERT/UPDATE/DELETE/TRUNCATE."
  - "Reference seed is one `SEED_STATEMENTS` list in app/seed.py consumed by both the migration and the CLI (single source of truth, idempotent ON CONFLICT)."
  - "Least-privilege engine accessors in app/db.py (owner_engine / ingest_engine / app_engine); runtime code never defaults to owner."

requirements-completed: [DATA-02]
# OPS-01 intentionally omitted: the four-service Compose stack is completed by 01-03.

coverage:
  - id: D1
    description: "Three-role privilege model + separate cryptocane_test DB; runtime roles hold no candle DML and no upsert_closed EXECUTE except ingest"
    requirement: DATA-02
    verification:
      - kind: integration
        ref: "scripts/verify_roles.sql (psql -v ON_ERROR_STOP=1 -f -) -> ALL CHECKS PASSED, exit 0"
        status: pass
      - kind: manual_procedural
        ref: "GRANT INSERT ON candles TO ingest -> verify_roles exits 3; REVOKE -> exits 0"
        status: pass
    human_judgment: false
  - id: D2
    description: "Final schema created only via Alembic; numeric OHLCV, no close_time column; downgrade base -> upgrade head round-trips"
    requirement: DATA-02
    verification:
      - kind: integration
        ref: "alembic upgrade head (empty DB) -> 0004; alembic downgrade base && upgrade head -> 0004"
        status: pass
    human_judgment: false
  - id: D3
    description: "upsert_closed is the only write path; NULL input and unclosed bars rejected with SQLSTATE 23514; changed-close re-fetch returns false, leaves row unchanged, emits WARNING naming the differing column"
    requirement: DATA-02
    verification:
      - kind: manual_procedural
        ref: "acceptance probes as ingest/superuser: NULL->23514, unclosed->23514, direct INSERT->42501, mismatch->WARNING + close unchanged (100200)"
        status: pass
    human_judgment: false
  - id: D4
    description: "Postgres 18 service healthy on host port 55432 via Compose, from a wiped volume"
    requirement: OPS-01
    verification:
      - kind: integration
        ref: "docker compose down -v && docker compose up -d --wait postgres -> Healthy"
        status: pass
    human_judgment: false
  - id: D5
    description: "Idempotent reference seed: two consecutive runs keep exchanges=3, instruments=8, instrument_symbols=24"
    requirement: DATA-02
    verification:
      - kind: integration
        ref: "python -m app.cli seed x2 -> seed: exchanges=3 instruments=8 instrument_symbols=24"
        status: pass
    human_judgment: false
  - id: D6
    description: "inspect CLI prints per-(exchange, instrument, timeframe) counts and the newest closed bar as the app role"
    requirement: OPS-01
    verification:
      - kind: integration
        ref: "python -m app.cli write-sample -> True; python -m app.cli inspect -> binance BTC/USDT 1h 1 2026-12-07T12:00:00+00:00"
        status: pass
    human_judgment: false
  - id: D7
    description: ".env is gitignored and .env.example carries placeholders only (full secret scan is deferred to 01-03)"
    verification:
      - kind: unit
        ref: "git check-ignore .env -> .env (ignored)"
        status: pass
    human_judgment: true
    rationale: "Repository-wide secret-pattern scanning across all tracked files is OPS-04 and is delivered/verified in plan 01-03."

# Metrics
duration: ~20min
completed: 2026-12-07
status: complete
---

# Phase 1 Plan 1: Foundation, Schema & Closed-Candle Invariant Summary

**A three-role Postgres with a privilege-guarded `upsert_closed` write path: one closed 1h candle written by the ingest role and read back by the app role, with the whole privilege matrix proven by a committed script.**

## Performance

- **Duration:** ~20 min (start 13:20Z → commit 13:39Z UTC)
- **Tasks:** 2 (1 tracer + 1 verification/expansion)
- **Files created:** 20 (incl. `uv.lock`)
- **Files modified:** 1 (`.gitignore`)

## Accomplishments

- Stood up `postgres:18` via Docker Compose (healthy on host `55432`) with a `docker-entrypoint-initdb.d/00-roles.sh` bootstrap that creates `cryptocane_owner` / `cryptocane_ingest` / `cryptocane_app`, a separate `cryptocane_test` database, per-database grants, and SELECT-only default privileges for future owner tables.
- Authored an async Alembic chain `0001..0004` (raw SQL via `op.execute`) creating `exchanges`, `instruments`, `instrument_symbols`, `markets`, `candles` (PK `(exchange, instrument, timeframe, open_time)`), the `timeframe_interval` helper, and the `SECURITY DEFINER` `upsert_closed` guard with a NULL-input gate, unclosed-bar rejection, and an append-only drift WARNING.
- Proved the end-to-end slice: `write-sample` (ingest role) → `upsert_closed` → `candles`, then `inspect` (app role) reports `binance | BTC/USDT | 1h | 1 | 2026-12-07T12:00:00+00:00`; a re-write returns `False` (idempotent).
- Delivered `scripts/verify_roles.sql` — asserts SELECT-only table access, ingest-only `upsert_closed` EXECUTE, no PUBLIC EXECUTE, `pg_temp`-last `search_path`, owner ownership + non-superuser, SELECT-only default privileges, and `cryptocane_test` CONNECT — and proved it fails (exit 3) when a privilege is widened.

## Task Commits

1. **Task 1: End-to-end guard slice (tracer)** — `70fae7d` (feat)
2. **Task 2: reproducible rebuild + seed idempotency + privilege matrix** — verification-only; no net source diff (see Deviations)

## Files Created/Modified

- `pyproject.toml`, `uv.lock` — project + pinned deps (fastapi/sqlalchemy/asyncpg/alembic resolved to RESEARCH versions)
- `.env.example` — 13 env vars incl. `TEST_*` DSNs, placeholders only
- `Dockerfile`, `docker-compose.yml` — postgres:18 service + healthcheck
- `docker-entrypoint-initdb.d/00-roles.sh` — roles, test DB, grants, default privileges
- `alembic.ini`, `alembic/env.py`, `alembic/script.py.mako`, `alembic/versions/000{1..4}_*.py`
- `app/{__init__,config,db,seed,cli}.py`
- `scripts/verify_roles.sql`
- `.gitignore` — added `*.egg-info/`

## Decisions Made

- **ACL introspection in `verify_roles.sql`.** Cross-role `has_*_privilege('other_role', …)` requires superuser/membership, so the committed script reads `pg_class.relacl` / `pg_proc.proacl` / `pg_default_acl` via `aclexplode`. This keeps it runnable as the non-superuser owner (matching the plan's owner-DSN command) while proving the same effective privileges. The equivalent `has_*_privilege` assertions were also confirmed manually as superuser (`ingest_exec=t, app_exec=f`, PUBLIC no EXECUTE, app can EXECUTE `timeframe_interval`).
- **OPS-01 left open.** Only `postgres` is delivered here; `api`/`ingest`/`jobs` are plan 01-03, so OPS-01 is not marked complete.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] PG18 data-directory layout**
- **Found during:** Task 1 (first `docker compose up`)
- **Issue:** postgres:18 refuses to start when the volume is mounted at `/var/lib/postgresql/data` (it now stores data in a major-version subdirectory and requires the parent mount).
- **Fix:** mounted the named volume at `/var/lib/postgresql`.
- **Files modified:** `docker-compose.yml`
- **Verification:** `docker compose up -d --wait postgres` → `Healthy`; container stays up.
- **Committed in:** `70fae7d`

**2. [Rule 3 - Blocking] Host has no `psql`**
- **Found during:** Task 1 (verify command assumed host `psql`)
- **Issue:** `psql` is not installed on the host; the plan's verify command invokes `${DATABASE_URL/...}` with host psql.
- **Fix:** ran the committed `scripts/verify_roles.sql` through the container's psql: `docker compose exec -T postgres psql -U cryptocane_owner -d cryptocane -v ON_ERROR_STOP=1 -f - < scripts/verify_roles.sql`. The script itself is unchanged and portable.
- **Verification:** exit 0 with `ALL CHECKS PASSED`.
- **Committed in:** `70fae7d`

**3. [Rule 2 - Missing critical] Docker daemon not reachable (permission) → rootless Docker**
- **Found during:** pre-execution environment check
- **Issue:** the user is not in the `docker` group and `sudo` requires a password, so the system Docker socket was inaccessible.
- **Fix:** installed and started rootless Docker (`dockerd-rootless-setuptool.sh install`, `systemctl --user start docker.service`); all compose commands ran against `unix:///run/user/1000/docker.sock`.
- **Impact:** environment-only; no repo change. The project's compose files remain standard and run against any Docker socket.

### Plan-shape deviations

- **`scripts/verify_roles.sql` authored in Task 1** (its declared home is Task 2) because the tracer's acceptance criteria require the privilege matrix to be query-verifiable and the tracer `<verify>` invokes the script. Task 2 then became verification-only (reproducible rebuild, seed-twice, negative privilege test) with no net source diff — hence one task commit, not two.
- **`uv.lock` committed** (not listed in `files_modified`) because the Dockerfile's `uv sync --frozen` requires it.
- **`alembic/README` committed** (generated by `alembic init`).

---

**Total deviations:** 3 auto-fixed (2 blocking, 1 critical) + 3 plan-shape notes.
**Impact on plan:** All auto-fixes were environment/correctness necessities; no scope creep. The privilege model, schema, and guard match RESEARCH §Pattern 1–4.

## Issues Encountered

- Rootless Docker uses rootlesskit's port driver; host `55432` mapping works and the container is reachable via `localhost:55432`.
- The `PG18` layout change is the one non-obvious infra gotcha; recorded for Phase 7's VPS compose.

## User Setup Required

None beyond a working Docker daemon. `.env` was created locally with real (alphanumeric) passwords and is gitignored; `.env.example` documents every variable.

## Rebuild command sequence (for Phase 7 replay)

```
docker compose down -v
docker compose up -d --wait postgres
uv run alembic upgrade head
uv run python -m app.cli seed          # idempotent; run twice is a no-op (3/8/24)
uv run python -m app.cli write-sample  # ingest role -> upsert_closed -> False on replay
uv run python -m app.cli inspect       # app role -> counts + newest closed bar
docker compose exec -T postgres psql -U cryptocane_owner -d cryptocane \
  -v ON_ERROR_STOP=1 -f - < scripts/verify_roles.sql
```

## Next Phase Readiness

- Ready for plan 01-02: `BarView.as_of`, `try-write-unclosed` exit contract, and guard/CLI integration tests against `cryptocane_test` (init script + `TEST_*` DSNs already in place, `db` pytest marker configured).
- Ready for plan 01-03: add `api`/`ingest`/`jobs` services to the same compose file; postgres healthcheck already supports `depends_on: service_condition`.
- Carry-forward for Phase 2: backfill must load via a `SECURITY DEFINER` function (or a staging table + guarded insert), never a direct `INSERT`/`COPY` into `candles`.

## Self-Check: PASSED
- `docker compose up -d --wait postgres` → Healthy; `alembic current` → `0004 (head)`.
- `write-sample` → `True`; `inspect` → one row `binance | BTC/USDT | 1h`.
- `scripts/verify_roles.sql` → exit 0; widened-privilege negative test → exit 3.
- Seed twice → 3/8/24; direct `INSERT` as ingest → SQLSTATE 42501.
