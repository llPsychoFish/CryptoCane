---
phase: 01-foundation-schema-closed-candle-invariant
verified: 2026-12-08T10:15:00Z
status: passed
score: 5/5 success criteria verified (all plan must-have truths verified)
behavior_unverified: 0
overrides_applied: 0
re_verification: false
gaps: []
deferred: []
# Requirement traceability for the phase's declared IDs:
requirements:
  DATA-02: verified
  OPS-01: verified
  OPS-04: verified
---

# Phase 1: Foundation, Schema & Closed-Candle Invariant — Verification Report

**Phase Goal:** A repository where every candle is written through one closed-bar gate, the candle/exchange/instrument schema is final, and all four processes boot from Docker Compose.
**Verified:** 2026-12-08T10:15:00Z (UTC), empirically against a live Docker Compose stack
**Status:** passed
**Score:** 5/5 success criteria; all plan `must_haves` truths independently re-checked
**Re-verification:** No — initial verification

## Goal Achievement

### Observable Truths (Roadmap Success Criteria)

| # | Truth | Status | Evidence |
|---|-------|--------|----------|
| 1 | `docker compose up` starts `api`, `ingest`, `jobs`, `postgres`; `GET /health` returns 200; Alembic creates `exchanges`, `instruments`, `markets`, `candles` from an empty database | ✓ VERIFIED | `docker compose up -d --build --wait --wait-timeout 180` → EXIT=0; `docker compose ps` → all four `running healthy`. `curl localhost:8000/health` → `HTTP 200 {"db":"ok"}`. Fresh temp DB (`cryptocane_verify_tmp`): `alembic upgrade head` ran 0001→0004, EXIT=0, leaving `exchanges`(3), `instruments`(8), `instrument_symbols`(24), `markets`, `candles` + `upsert_closed` + `timeframe_interval`, all owned by `cryptocane_owner`; `alembic current` on dev = `0004 (head)`. |
| 2 | One `upsert_closed` writer is the only candle write path; a future-closing bar is rejected by an automated test **and** by a CLI command that exits non-zero | ✓ VERIFIED | Full suite `pytest -q` → `38 passed` (incl. `test_unclosed_bar_rejected` asserting SQLSTATE 23514, `test_direct_insert_denied`/`test_direct_update_delete_truncate_denied` asserting 42501 for the ingest role). CLI: `python -m app.cli try-write-unclosed` → `rejected as required`, exit **3**; `--expect-reject` → exit **0**. `grep "INSERT INTO .*candles" app/` → no matches (no direct DML in app code). |
| 3 | Re-inserting an identical candle leaves row count unchanged; `BarView.as_of(t)` returns no bar that closed after `t` — both covered by tests | ✓ VERIFIED | `test_upsert_idempotent` asserts second `upsert_closed` returns `False` and `count(*)` unchanged; `test_upsert_mismatch_warns` asserts no overwrite + WARNING naming key/`close`. `tests/unit/test_bars.py` (9 tests) prove close==t included, still-open excluded, naive-t rejected, non-ascending/duplicate frame rejected. All pass (`pytest -q` 38 passed). |
| 4 | `python -m app.cli inspect` prints per-(exchange, instrument, timeframe) row counts and the newest closed bar time | ✓ VERIFIED | Live run: header + `binance BTC/USDT 1h 3 2026-12-08T09:00:00+00:00`, exit 0. Uses `app_engine()` (APP_DATABASE_URL, SELECT-only) and `max(open_time + timeframe_interval(timeframe))`. |
| 5 | `.env` is gitignored and no secret is committed (`git check-ignore .env` passes; secret scan empty) | ✓ VERIFIED | `git check-ignore -v .env` → `.gitignore:11:.env  .env`, exit 0; `git ls-files --error-unmatch .env` → not tracked. Value-level scans (assignment + literal-credential-DSN regexes over tracked contents, excluding `.md`/`.planning/`/`.env.example`) → both `returncode=1` (clean). `tests/unit/test_secrets.py` → 3 passed. Anonymous `git ls-remote https://github.com/llPsychoFish/CryptoCane.git` → `Repository not found` / auth failed, while `origin/main` exists at HEAD — consistent with a private remote (OPS-04 "repository stays private"). |

**Score:** 5/5 success criteria verified (0 present-but-behavior-unverified).

### Supporting Plan Must-Haves (spot re-verified)

| Truth | Status | Evidence |
|-------|--------|----------|
| Privilege model: ingest holds EXECUTE on `upsert_closed` only; app/PUBLIC hold none; no runtime role holds candle DML | ✓ VERIFIED | `scripts/verify_roles.sql` run as owner → `ALL CHECKS PASSED` (exit 0); unit/integration tests assert 42501 for INSERT/UPDATE/DELETE/TRUNCATE and ACL `grantee=0` has no EXECUTE. |
| `upsert_closed` NULL-input gate and unknown-timeframe rejection raise SQLSTATE 23514 before interval math | ✓ VERIFIED | Alembic 0003 source order (NULL gate → interval → `v_close > now()`); `test_null_input_rejected`, `test_unknown_timeframe_rejected` assert 23514 and nothing stored. |
| `SECURITY DEFINER` with `search_path = public, pg_temp`, schema-qualified `public.candles` | ✓ VERIFIED | 0003 DDL; `verify_roles.sql` search_path/ownership block passes; owner non-superuser. |
| Schema is final: numeric OHLCV, no `close_time`, PK `(exchange, instrument, timeframe, open_time)` | ✓ VERIFIED | `information_schema.columns` → open/high/low/close/volume all `numeric`, no `close_time`; PK + `candles_timeframe_check` + `candle_ohlc_sane` + `candles_lookup_idx` confirmed via `pg_constraint`/`pg_indexes`. |
| Idempotent seed (3 exchanges / 8 instruments / 24 mappings) | ✓ VERIFIED | Migration 0004 seeds on an empty temp DB → 3/8/24; `app/cli seed` uses `ON CONFLICT DO UPDATE` in `app/seed.py`. |
| Compose healthchecks reflect DB reachability (not liveness) | ✓ VERIFIED | `python -m app.healthcheck` schema probe backs both `/health` and the container healthcheck; `test_health.py` proves 503 on dead port and on a reachable DB missing `candles`/`upsert_closed`, 200 on the migrated DB. |
| Least-privilege DSN per service | ✓ VERIFIED | `docker-compose.yml`: api/jobs → `APP_DATABASE_URL`, ingest → `INGEST_DATABASE_URL`, all `postgres:5432`; no runtime service receives `DATABASE_URL`. |

### Required Artifacts

| Artifact | Expected | Status | Details |
|----------|----------|--------|---------|
| `docker-compose.yml` | postgres + api + ingest + jobs, healthchecks | ✓ VERIFIED | 4 services, shared `&db_health` anchor, `depends_on: service_healthy` |
| `docker-entrypoint-initdb.d/00-roles.sh` | 3 roles + `cryptocane_test` + grants/default privs | ✓ VERIFIED | `verify_roles.sql` confirms roles, test DB CONNECT, SELECT-only default privileges |
| `alembic/versions/0001..0004` | full schema + guard + seed | ✓ VERIFIED | `alembic upgrade head` from empty temp DB EXIT=0 |
| `app/{config,db,seed,cli}.py` | settings/engines/seed/CLI | ✓ VERIFIED | inspect/write-sample/try-write-unclosed/seed all exercised |
| `app/domain/{time,money,types}.py` | to_utc, to_decimal, BarView.as_of | ✓ VERIFIED | unit tests pass; BarView is a pure value object |
| `app/main.py`, `app/healthcheck.py`, `app/workers/*` | /health probe + worker stubs | ✓ VERIFIED | `/health` 200 live; workers healthy in Compose |
| `tests/` (unit + integration) | guard/CLI/health/secrets coverage | ✓ VERIFIED | 38 passed |
| `scripts/verify_roles.sql` | committed privilege assertion | ✓ VERIFIED | exit 0 on correct matrix |

### Key Link Verification

| From | To | Via | Status | Details |
|------|----|-----|--------|---------|
| ingest role | `upsert_closed` → `candles` | SECURITY DEFINER EXECUTE grant | ✓ WIRED | `write-sample`/`try-write-unclosed` succeed/reject as designed |
| `app.cli inspect` | `app_engine` (app role) | APP_DATABASE_URL SELECT | ✓ WIRED | prints counts + newest closed bar |
| Compose healthcheck | `python -m app.healthcheck` | schema probe | ✓ WIRED | all 4 healthy; `/health` agrees |
| `api /health` | `app_engine` probe | 503 on failure | ✓ WIRED | 200 `{"db":"ok"}` live; 503 proven by tests |
| Tests | `cryptocane_test` only | `TEST_*` DSNs + DB-name guard | ✓ WIRED | conftest aborts before Alembic if DSN ≠ `cryptocane_test`; 38 tests pass |

### Behavioral Spot-Checks

| Behavior | Command | Result | Status |
|----------|---------|--------|--------|
| Four services healthy | `docker compose up -d --build --wait` | EXIT=0; 4/4 healthy | ✓ PASS |
| Health endpoint | `curl localhost:8000/health` | HTTP 200 `{"db":"ok"}` | ✓ PASS |
| Alembic head | `python -m alembic current` | `0004 (head)` | ✓ PASS |
| Migrate empty DB | `DATABASE_URL=…/verify_tmp alembic upgrade head` | 0001→0004, EXIT=0 | ✓ PASS |
| CLI inspect | `python -m app.cli inspect` | `binance BTC/USDT 1h 3 2026-12-08T09:00:00+00:00` | ✓ PASS |
| CLI reject unclosed | `python -m app.cli try-write-unclosed` | `rejected as required`, exit 3 | ✓ PASS |
| CLI expect-reject | `… --expect-reject` | exit 0 | ✓ PASS |
| Full test suite | `pytest -q` | `38 passed` | ✓ PASS |
| Privilege matrix | `scripts/verify_roles.sql` | `ALL CHECKS PASSED`, exit 0 | ✓ PASS |
| Secret hygiene | `git check-ignore .env` + tracked-content scans | exit 0; scans clean | ✓ PASS |

### Requirements Coverage

| Requirement | Source Plan(s) | Description | Status | Evidence |
|-------------|----------------|-------------|--------|----------|
| DATA-02 | 01-01, 01-02 | Never store an unclosed candle; single `upsert_closed` writer rejects future close | ✓ SATISFIED | Guard DDL (0003), `test_unclosed_bar_rejected` (23514), `try-write-unclosed` exit 3, no direct candle DML in `app/` |
| OPS-01 | 01-01, 01-02, 01-03 | Runs locally via Docker Compose with api/ingest/jobs/postgres | ✓ SATISFIED | `docker compose up -d --build --wait` → 4 healthy; `/health` 200; per-service least-privilege DSNs |
| OPS-04 | 01-03 | Secrets in gitignored `.env`; repo stays private | ✓ SATISFIED | `.env` ignored+untracked; value scans clean; test_secrets 3 passed; anonymous remote access denied while `origin/main` exists |

No orphaned requirements: DATA-02, OPS-01, OPS-04 are the only IDs mapped to Phase 1 and all are claimed by the plans.

### Anti-Patterns Found

| File | Line | Pattern | Severity | Impact |
|------|------|---------|----------|--------|
| — | — | No `TBD`/`FIXME`/`XXX`/`HACK`/`PLACEHOLDER` markers in `app/`, `alembic/`, `tests/`, `scripts/`, compose/Dockerfile | ℹ️ none | Debt-marker gate clean |
| — | — | No `INSERT INTO … candles` in `app/` (only the guard function writes) | ℹ️ none | Confirms single write path |

### Human Verification Required

None. All five success criteria and both guard failure modes were exercised empirically against the live stack (Compose boot, `/health`, Alembic-from-empty-DB, test suite, CLI inspect/reject, privilege script, secret scans). Containers were torn down after verification without deleting the pre-existing `pgdata` volume; the temporary `cryptocane_verify_tmp` database was dropped.

### Gaps Summary

No gaps. The closed-candle invariant is enforced by PostgreSQL privileges (not convention), proven by automated tests and by an exit-code CLI, the schema and seed are reproducible from an empty database via Alembic, all four services boot healthy from one Compose command, `/health` reflects real DB+schema reachability, and no secrets are tracked. Phase goal achieved.

---

_Verified: 2026-12-08T10:15:00Z_
_Verifier: gsd-verifier (goal-backward, codebase + live-stack evidence)_
