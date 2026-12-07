---
phase: 01-foundation-schema-closed-candle-invariant
plan: 03
subsystem: infra
tags: [docker-compose, fastapi, healthcheck, sqlalchemy, asyncpg, secrets, ops]

# Dependency graph
requires:
  - "01-01: three-role Postgres, candles schema, upsert_closed, app.config/app.db"
  - "01-02: domain helpers + cryptocane_test harness (reused by health tests)"
provides:
  - "GET /health -> 200 {\"db\":\"ok\"} only when Postgres is reachable AND candles+upsert_closed exist; else 503 {\"db\":\"down\"}"
  - "python -m app.healthcheck (Compose healthcheck primitive; exit 0/1 on schema-aware probe)"
  - "app/workers/ingest.py + app/workers/jobs.py long-running stubs (clean SIGTERM/SIGINT shutdown)"
  - "Four-service Compose stack (api/ingest/jobs/postgres) healthy in one command, least-privilege DSN per service"
  - "tests/integration/test_health.py (dead-port 503, missing-schema 503, live 200) + tests/unit/test_secrets.py (OPS-04 gate)"
affects: [phase-2 (ingest worker grows exchange fetch; reuse healthcheck probe), phase-3 (streaming), phase-7 (VPS compose replay)]

# Actuals (#2632) — same chars/4 scale as the plan's `estimate`.
actuals:
  tokens: 5800      # chars/4 over authored (non-lockfile) files changed by this plan
  tasks: 3
  commits: 3

# Tech tracking
tech-stack:
  added: [fastapi 0.165.2, uvicorn 0.55.0, httpx ASGITransport]
  patterns:
    - "One shared schema probe (reachable AND candles + upsert_closed) backs both /health and the container healthcheck, so they cannot disagree"
    - "Per-service DSN injection: api/jobs get APP_DATABASE_URL, ingest gets INGEST_DATABASE_URL, all on postgres:5432; no runtime service receives the owner DSN"
    - "Compose YAML anchor (&db_health) shares the python -m app.healthcheck healthcheck across api/ingest/jobs"
    - "DSNs optional in Settings; engine accessors raise a clear error when the DSN a process actually needs is absent"
    - "Workers are separate asyncio processes with SIGTERM/SIGINT clean shutdown; healthcheck is an exec, not liveness"

key-files:
  created:
    - app/main.py
    - app/healthcheck.py
    - app/workers/__init__.py
    - app/workers/ingest.py
    - app/workers/jobs.py
    - tests/integration/test_health.py
    - tests/unit/test_secrets.py
  modified:
    - Dockerfile                 # uvicorn app.main:app default command
    - docker-compose.yml         # api/ingest/jobs services + shared healthcheck
    - .env.example               # document container-only HEALTHCHECK_DATABASE_URL
    - app/config.py              # DSNs optional + healthcheck_database_url
    - app/db.py                  # _require() guard on each role accessor
    - alembic/env.py             # fail clearly if owner DSN missing

key-decisions:
  - "Health probe checks schema, not connectivity: to_regclass('public.candles') AND upsert_closed present, shared by /health and python -m app.healthcheck. A bare SELECT 1 would false-green an unmigrated DB."
  - "Settings DSN fields made optional so a single container boots with only its own role; owner/ingest/app accessors raise a clear error at use. The api container never sees the owner DSN."
  - "Container DSNs use host postgres:5432 while host .env keeps localhost:55432 for host-run Alembic/CLI — same .env works for migrations from the host and service-name resolution in containers."
  - "Healthcheck uses SQLAlchemy (postgresql+asyncpg://) rather than raw asyncpg, avoiding the URL-prefix pitfall and sharing one DSN format."
  - "Secret scan matches credential *values* only (assignment with a literal value, or a DSN with a plausible literal password); grep is line-by-line so empty KEY= lines and ${...}/<...> placeholders never false-positive."

patterns-established:
  - "A dependency healthcheck that fails on DB loss: Compose healthcheck -> python -m app.healthcheck -> schema probe via the service's least-privilege role."
  - "API /health -> app_engine (app role) probe -> 503 on failure; injectable engine for tests."
  - "Runtime services are least-privilege: only Alembic and cli seed use DATABASE_URL (owner)."

requirements-completed: [OPS-01, OPS-04]

coverage:
  - id: D1
    description: "GET /health returns 200 {\"db\":\"ok\"} only against the live migrated DB; 503 {\"db\":\"down\"} for a dead port and for a reachable DB missing candles/upsert_closed"
    requirement: OPS-01
    verification:
      - kind: integration
        ref: "pytest tests/integration/test_health.py -> 3 passed (dead-port, missing-schema, live)"
        status: pass
    human_judgment: false
  - id: D2
    description: "python -m app.healthcheck exits 0 only when the DB is reachable with candles+upsert_closed, 1 on a dead DB or missing schema (generic message, no DSN printed)"
    requirement: OPS-01
    verification:
      - kind: manual_procedural
        ref: "python -m app.healthcheck -> exit 0; dead-port -> exit 1; reachable postgres DB w/o schema -> exit 1"
        status: pass
    human_judgment: false
  - id: D3
    description: "docker compose up -d --build --wait starts api/ingest/jobs/postgres all healthy in one command; stopping postgres flips the three app healthchecks unhealthy"
    requirement: OPS-01
    verification:
      - kind: manual_procedural
        ref: "docker compose up -d --build --wait --wait-timeout 120 -> exit 0; ps shows 4 healthy; stop postgres -> api/ingest/jobs unhealthy"
        status: pass
    human_judgment: false
  - id: D4
    description: ".env gitignored, .env.example tracked and placeholder-only, no credential value in tracked-file contents"
    requirement: OPS-04
    verification:
      - kind: unit
        ref: "pytest -m 'not db' tests/unit/test_secrets.py -> 3 passed"
        status: pass
    human_judgment: false
  - id: D5
    description: "COVERAGE.md declares 'No external API integration' with a Phase-1 reason"
    verification:
      - kind: manual_procedural
        ref: ".planning/phases/01-foundation-schema-closed-candle-invariant/COVERAGE.md present and tracked"
        status: pass
    human_judgment: false

# Metrics
duration: ~18min
completed: 2026-12-07
status: complete
---

# Phase 1 Plan 3: Boot — Four Services Healthy, /health DB Probe & Secret Hygiene Summary

**"Boots" now means something: `docker compose up -d --build --wait` brings `api`, `ingest`, `jobs` and `postgres` up healthy in one command, `GET /health` returns 503 unless Postgres is reachable *and* `candles`+`upsert_closed` exist, and a secret scan proves nothing sensitive is tracked.**

## Performance

- **Duration:** ~18 min (start 13:56Z → final task commit 14:09Z)
- **Tasks:** 3 (1 tracer + 2 expansion)
- **Commits:** 3 task commits (+ this metadata commit)
- **Tests:** 38 passing (22 unit + 16 integration; +3 health, +3 secrets vs plan 01-02's 32)

## Accomplishments

- Built one shared schema probe (`app.healthcheck.probe`): reachable **and** `to_regclass('public.candles')` **and** `upsert_closed` exists, with a ~3 s timeout. It backs both `GET /health` and `python -m app.healthcheck`, so the HTTP surface and the container healthcheck cannot disagree (D-09).
- `GET /health` returns `200 {"db":"ok"}` only against the live migrated DB and `503 {"db":"down"}` for a dead port or a reachable database without the phase objects — proven by three tests using an injectable engine and httpx `ASGITransport`.
- Completed the four-service Compose stack: `api` (uvicorn), `ingest` (ingest role), `jobs` (app role), `postgres`, each with `depends_on: service_healthy` and the shared `python -m app.healthcheck` healthcheck. Stopping `postgres` flipped all three app services to `unhealthy`, proving dependency probes rather than liveness.
- Long-running `ingest`/`jobs` worker stubs with idle heartbeats and clean SIGTERM/SIGINT shutdown (no exchange fetch until Phase 2/3).
- Secret-hygiene gate (`tests/unit/test_secrets.py`): `git check-ignore .env`, a `git grep` scan of tracked-file *contents* for credential values (excluding Markdown/`.planning/`/`.env.example`), and a placeholder-only `.env.example` check. No service is given the owner DSN.

## Task Commits

1. **Task 1: api boots, /health probes Postgres, stack healthy (tracer)** — `129c0d5` (feat)
2. **Task 2: ingest/jobs worker stubs; all four services healthy** — `d7655e0` (feat)
3. **Task 3: secret-hygiene gate + document healthcheck DSN** — `32de6c9` (test)

**Plan metadata:** this commit (docs: complete 01-03 plan)

## Files Created/Modified

- `app/healthcheck.py` — `SCHEMA_PROBE_SQL`, `probe(engine, timeout)`, `main()` (exit 0/1), generic message
- `app/main.py` — `create_app(engine=None)` factory + `GET /health`; module-level `app` for uvicorn
- `app/workers/{__init__,ingest,jobs}.py` — package marker + two heartbeat stubs (clean shutdown)
- `Dockerfile` — default `CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]`
- `docker-compose.yml` — `api`/`ingest`/`jobs` services, shared `&db_health` anchor, per-service least-privilege DSNs on `postgres:5432`
- `app/config.py` — DSNs optional + `healthcheck_database_url`; `app/db.py` — `_require()` guards; `alembic/env.py` — owner-DSN guard
- `.env.example` — document container-only `HEALTHCHECK_DATABASE_URL` (no value)
- `tests/integration/test_health.py` — dead-port 503, missing-schema 503, live 200
- `tests/unit/test_secrets.py` — 3 secret-hygiene assertions

## Decisions Made

- **Schema-aware probe, not connectivity.** A bare `SELECT 1` reports healthy against an unmigrated database — exactly the false-green D-09 forbids. The probe checks `public.candles` and `public.upsert_closed` existence and is shared by `/health` and the CLI.
- **DSNs optional in `Settings`, required at point of use.** A container needs only its own role DSN; the engine accessors raise a clear error if the DSN they actually need is missing. This keeps the api container free of the owner DSN while preserving fail-loud behavior.
- **Host vs container DSNs.** Host `.env` keeps `localhost:55432` for Alembic/CLI; Compose overrides runtime DSNs to `postgres:5432`. Verified the dev DB volume survived the full `up --build` cycle and `write-sample`/`inspect` still work.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 2 - Missing critical] Per-service DSNs required making `Settings` fields optional**
- **Found during:** Task 1 (api container boot)
- **Issue:** `Settings` required `DATABASE_URL`/`INGEST_DATABASE_URL`/`APP_DATABASE_URL` simultaneously. The api container (only `APP_DATABASE_URL` + `HEALTHCHECK_DATABASE_URL`) would fail validation at import, so `/health` could never start. Giving every service all three DSNs would have forced the owner DSN into runtime containers — violating T-01-11 and the "no runtime service uses DATABASE_URL owner" acceptance.
- **Fix:** Made the three DSN fields (and a new `healthcheck_database_url`) optional; added `_require()` in `app/db.py` so each accessor raises a clear error if its DSN is absent; added an owner-DSN guard in `alembic/env.py`. Containers now receive only their role's DSN.
- **Files modified:** `app/config.py`, `app/db.py`, `alembic/env.py`
- **Verification:** all four services healthy; full suite green; grep of resolved Compose env shows api/jobs = app role, ingest = ingest role, no owner DSN.
- **Committed in:** `129c0d5`

**2. [Plan-shape] `docker-compose.yml` edited in two tasks**
- Task 1 added `api`; Task 2 added `ingest`/`jobs` and factored the shared healthcheck into a YAML `&db_health` anchor. Both edits are in the plan's `files_modified`.

### Tracer feedback gate note

Auto mode is not active (`workflow.auto_advance = false`), but this executor was dispatched to run the whole plan to completion. After committing the tracer, its `<verify>` was re-run end-to-end — `docker compose up -d --build --wait api postgres` exit 0 and `curl -fsS localhost:8000/health` → `{"db":"ok"}` — and passed before any expansion task, satisfying the gate's intent.

## Issues Encountered

- The postgres data volume had to be preserved across `up --build` (which recreated api/ingest/jobs). Confirmed: after the full build cycle the dev `cryptocane` DB still had its candle row, and `write-sample`/`inspect` worked (count 1 → 2).
- `docker compose config --format json` piped into a heredoc-fed `uv run python -` consumed stdin; worked around by writing to a temp file before parsing (environment-only, no repo change).

## Known Stubs

- `app/workers/ingest.py` and `app/workers/jobs.py` are **intentional Phase 1 stubs**: idle DB heartbeat loops, no exchange fetch and no scheduled jobs yet. Phase 2 fills the ingest loop with paginated backfill; Phase 3 adds streaming and the scheduler. This is by design (plan scope), not an unwired data path.

## Threat Flags

None — the new surface (`/health`, the healthcheck exec, container DSN wiring) is exactly the plan's threat register (T-01-08..T-01-11), all mitigated and exercised. No new endpoints, auth paths, or trust boundaries beyond the plan.

## Self-Check: PASSED

- `pytest -q` → **38 passed** (22 unit + 16 integration) against the live Compose Postgres.
- `docker compose up -d --build --wait --wait-timeout 120` → exit 0; `ps` shows `api`, `ingest`, `jobs`, `postgres` all `healthy`.
- `curl -fsS localhost:8000/health` → `{"db":"ok"}`; dead-port and missing-schema probes → 503 `{"db":"down"}`.
- `python -m app.healthcheck` → exit 0 live; exit 1 dead-port and exit 1 reachable-DB-missing-schema.
- `pytest -m "not db" tests/unit/test_secrets.py -q` → 3 passed; `git check-ignore .env` exits 0.
- `write-sample` → `True`; `inspect` → 2 rows (dev DB preserved).
- Task commits present: `129c0d5`, `d7655e0`, `32de6c9`.

## Next Phase Readiness

- Phase 1 complete: all four services boot healthy, `/health` and the container healthcheck are schema-aware, and no secret is tracked.
- Phase 2: the ingest worker loop is where paginated backfill lands; it must still load closed candles only through a `SECURITY DEFINER` function (never direct `INSERT`/`COPY` into `candles`), reusing the `BarView` read boundary.
- Phase 7: this Compose stack + healthcheck pattern is the VPS replay target; the postgres:18 volume must mount at `/var/lib/postgresql`.

---
*Phase: 01-foundation-schema-closed-candle-invariant*
*Completed: 2026-12-07*
