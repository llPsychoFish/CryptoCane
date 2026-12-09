---
phase: 01-foundation-schema-closed-candle-invariant
verified: 2026-12-09T11:36:06Z
status: passed
score: 5/5 success criteria (27/27 plan must-have truths)
behavior_unverified: 0
overrides_applied: 0
re_verification: true
re_verification:
  previous_status: passed
  previous_score: 5/5
  previous_verified: 2026-12-08T10:15:00Z
  gaps_closed: []
  gaps_remaining: []
  regressions: []
gaps: []
deferred: []
requirements:
  DATA-02: verified
  OPS-01: verified
  OPS-04: verified
---

# Phase 1: Foundation, Schema & Closed-Candle Invariant — Verification Report

**Phase Goal:** A repository where every candle is written through one closed-bar gate, the candle/exchange/instrument schema is final, and all four processes boot from Docker Compose.
**Verified:** 2026-12-09T11:36:06Z (UTC) against current HEAD
**HEAD:** `1d9b767` (`docs: add v2 guided onboarding plan`; last code commit `883c7b6`)
**Status:** passed
**Score:** 5/5 roadmap success criteria; 27/27 plan `must_haves` truths
**Re-verification:** Yes — prior report was pre-fix; regenerated against post-fix HEAD

## Re-verification (post-fix)

The previous report was dated **2026-12-08T10:15:00Z**, before five code-review fix
commits landed. Everything below was re-executed at HEAD `1d9b767`, not carried
forward from that report.

| Fix | Commit | Why it mattered to verification |
|-----|--------|----------------------------------|
| WR-01 | `d4fbbed` | `app.main` now resolves `app_engine()` lazily on the first request; importing the app without `APP_DATABASE_URL` no longer raises. Prior report could not exercise the documented no-DB run. |
| WR-02 | `66296c7` | Added the one-shot `migrate` Compose service and copied Alembic into the image. Prior report migrated via a host command; fresh-boot now migrates from Compose itself. |
| WR-03 | `3f36e36` | Migration `0005` makes `'1d'` an absolute `interval '24 hours'`, matching Python's `timedelta(days=1)` across DST. |
| WR-04 | `3c1c8b8` | Migration `0006` rejects an `open_time` off the timeframe grid (epoch modulus), closing a duplicate-logical-bar hole in the write gate. |
| WR-05 | `883c7b6` | Migration `0007` tightens `candle_ohlc_sane` to require `close > 0`, `low > 0`, `volume >= 0`. |

`git diff --stat 883c7b6..HEAD -- app alembic tests docker-compose.yml Dockerfile scripts docker-entrypoint-initdb.d`
is empty — no application, test, migration, or Compose change has landed after the
fix commits. The prior `passed` verdict was therefore stale only because it
predated these changes, not because it was wrong; this run re-proves each claim.

## Goal Achievement

### Observable Truths (Roadmap Success Criteria)

| # | Truth | Status | Evidence (current HEAD) |
|---|-------|--------|-------------------------|
| 1 | `docker compose up` starts `api`, `ingest`, `jobs`, `postgres`; `GET /health` returns 200; Alembic creates `exchanges`, `instruments`, `markets`, `candles` from an empty database | ✓ VERIFIED | `docker compose up -d --build --wait --wait-timeout 300` → exit **0**; `docker compose ps` → api/ingest/jobs/postgres all `Up … (healthy)` (migrate exited 0 before them). `curl localhost:8000/health` → **HTTP 200** `{"db":"ok"}`. Two independent empty-DB proofs: (a) host `alembic upgrade head` on fresh `cc_verify_0109` ran **0001→0007**, exit 0; (b) `docker compose run --rm --no-deps -e DATABASE_URL=…/cc_verify_compose migrate` migrated a second empty DB using the built image to **0007** and created all 5 tables. |
| 2 | A single `upsert_closed` writer is the only candle write path; a future-closing bar is rejected by an automated test **and** by a CLI command that exits non-zero | ✓ VERIFIED | `tests/integration/test_guard.py::test_unclosed_bar_rejected` asserts SQLSTATE **23514** and zero rows; `test_direct_insert_denied` / `test_direct_update_delete_truncate_denied` assert **42501** for the ingest role. Live CLI: `python -m app.cli try-write-unclosed` → `rejected as required`, exit **3**; `--expect-reject` → exit **0**. `grep -rE "INSERT INTO .*candles" app scripts` → no matches (only the guard function writes). |
| 3 | Re-inserting an identical candle leaves the row count unchanged; `BarView.as_of(t)` returns no bar that closed after `t` — both covered by tests | ✓ VERIFIED | `test_upsert_idempotent` (second call returns `False`, count unchanged), `test_upsert_mismatch_warns` (no overwrite + WARNING naming key/`close`), and `tests/unit/test_bars.py` boundary cases (close==t included, still-open excluded, naive `t` rejected, non-ascending/duplicate frame rejected) all pass in the 43-test suite. |
| 4 | `python -m app.cli inspect` prints per-(exchange, instrument, timeframe) row counts and the newest closed bar time | ✓ VERIFIED | Live: header + `binance BTC/USDT 1h 3 2026-12-08T09:00:00+00:00`, exit **0**. Query uses `max(open_time + public.timeframe_interval(timeframe))` through the SELECT-only app role. |
| 5 | `.env` is gitignored and no secret is committed (`git check-ignore .env` passes; secret-pattern scan of tracked files is empty) | ✓ VERIFIED | `git check-ignore -v .env` → `.gitignore:11:.env` (exit 0); `git ls-files --error-unmatch .env` → not tracked. `tests/unit/test_secrets.py` (3 tests) runs both value-level regex scans over tracked contents (excluding Markdown/`.planning/`/`.env.example`) and passes as part of the 43-test suite; `.env.example` is tracked with empty/`<placeholder>` values only. Anonymous `git ls-remote https://github.com/llPsychoFish/CryptoCane.git` fails with `could not read Username` while `origin` exists → private remote. |

**Score:** 5/5 roadmap success criteria verified (0 present-but-behavior-unverified).

### Supporting Plan Must-Haves (27/27 re-checked)

#### Plan 01-01 — schema, roles, guard function

| Truth | Status | Evidence |
|-------|--------|----------|
| Postgres 18 healthy on host port 55432 | ✓ VERIFIED | `docker compose ps` → `0.0.0.0:55432->5432`, healthy |
| `alembic upgrade head` on empty DB creates all tables + functions | ✓ VERIFIED | Fresh `cc_verify_0109`: 0001→0007; tables + `timeframe_interval` + `upsert_closed` present |
| One candle through `upsert_closed` as ingest role is visible to `inspect` | ✓ VERIFIED | Dev DB shows `binance BTC/USDT 1h 3 …`; ingest path exercised by `try-write-unclosed` reaching the guard |
| Ingest has EXECUTE; app/PUBLIC do not; no runtime candle DML | ✓ VERIFIED | `has_function_privilege` → ingest `t`, app `f`; ACL `grantee=0` EXECUTE rows = 0; `has_table_privilege(ingest, candles, INSERT)` = `f`; `verify_roles.sql` → `ALL CHECKS PASSED` |
| NULL inputs rejected with 23514 before close-time math | ✓ VERIFIED | `test_null_input_rejected` (NULL open_time and NULL close) |
| SECURITY DEFINER, `search_path` ends `pg_temp`, `public.candles` qualified | ✓ VERIFIED | `pg_proc.proconfig` = `{"search_path=public, pg_temp"}`; function body uses `public.candles` |
| `candles`/`upsert_closed` owned by owner, owner not superuser | ✓ VERIFIED | `pg_get_userbyid(proowner)` = `cryptocane_owner`, `rolsuper = f` |
| Future owner tables: SELECT only to ingest/app | ✓ VERIFIED | `test_default_privileges_future_table` (SELECT allowed, 42501 on INSERT/UPDATE/DELETE/TRUNCATE for both roles) |
| Re-fetch with different OHLCV: unchanged, false, WARNING | ✓ VERIFIED | `test_upsert_mismatch_warns` captures WARNING with key + differing column |
| `00-roles.sh` creates `cryptocane` + `cryptocane_test` with CONNECT/USAGE | ✓ VERIFIED | Script reviewed; `verify_roles.sql` "separate test database exists with CONNECT for ingest" passes |
| `app.cli seed` idempotent | ✓ VERIFIED | Ran twice: both `exchanges=3 instruments=8 instrument_symbols=24` |

**Prohibitions (must-NOT)** — all negative checks confirmed: ingest-only EXECUTE on
`upsert_closed` with PUBLIC none (SQL + ACL); no runtime role holds candle DML
(`verify_roles.sql`, 42501 tests); `upsert_closed` signature is exactly the nine
data arguments (no caller clock); every price/volume column is `numeric`; no
`close_time` column; `search_path` and `public.candles` confirmed.

#### Plan 01-02 — invariant proof, BarView, tests

| Truth | Status | Evidence |
|-------|--------|----------|
| `try-write-unclosed` exits 3; `--expect-reject` exits 0 | ✓ VERIFIED | Live CLI runs reproduced both exit codes |
| Direct INSERT/UPDATE/DELETE/TRUNCATE as ingest → 42501 | ✓ VERIFIED | `test_direct_insert_denied`, `test_direct_update_delete_truncate_denied` |
| Unclosed bar / unknown timeframe / NULL all 23514, nothing stored | ✓ VERIFIED | `test_unclosed_bar_rejected`, `test_unknown_timeframe_rejected`, `test_null_input_rejected` |
| Test session refuses any DB not named `cryptocane_test` before Alembic | ✓ VERIFIED | `tests/conftest.py::test_dsns` parses each `TEST_*` DSN and `pytest.exit`s before `_migrated_test_db`; every connection re-asserts `current_database()` |
| SQL/SQL-constraint/Python timeframe mapping agree | ✓ VERIFIED | `test_timeframe_mappings_agree` + `test_1d_close_time_absolute_under_dst_session_timezone` |
| Owner-created throwaway table SELECT-able, not writable by runtime roles | ✓ VERIFIED | `test_default_privileges_future_table` |
| Re-insert identical → false, count unchanged | ✓ VERIFIED | `test_upsert_idempotent` |
| Re-insert different OHLCV → unchanged, false, WARNING | ✓ VERIFIED | `test_upsert_mismatch_warns` |
| Integration tests confined to `cryptocane_test` | ✓ VERIFIED | conftest guard + `current_database()` assertion before every write/TRUNCATE |
| `BarView.as_of(t)` excludes close>t, includes close==t, rejects naive | ✓ VERIFIED | `tests/unit/test_bars.py` (9 tests) |
| Money uses `Decimal(str(x))` | ✓ VERIFIED | `tests/unit/test_money.py` in suite |

**Prohibitions:** no candle closing after `t` visible through `BarView.as_of(t)`
(boundary tests pass); no SQL assembled with f-strings/`%` in `app/`
(`grep -rnE "execute\(f|execute\(.*%" app/` → no matches).

#### Plan 01-03 — boot, health, secret hygiene

| Truth | Status | Evidence |
|-------|--------|----------|
| `docker compose up -d --build --wait` exits 0, four services healthy | ✓ VERIFIED | Reproduced: exit 0, all four healthy |
| `/health` 200 only with reachable DB + `candles`/`upsert_closed`; 503 otherwise | ✓ VERIFIED | Live 200 `{"db":"ok"}`; `test_health_dead_port_returns_503`, `test_health_missing_schema_returns_503`, `test_health_live_db_returns_200` |
| `python -m app.healthcheck` exits 0/1 per schema probe | ✓ VERIFIED | Same `probe()` backs both surfaces; Compose healthchecks report healthy and tests cover both failure modes |
| `.env` gitignored; `.env.example` placeholders; credential scan empty | ✓ VERIFIED | `git check-ignore`, not tracked, 3 secret tests pass |
| `COVERAGE.md` records "No external API integration" for Phase 1 | ✓ VERIFIED | `.planning/phases/01-…/COVERAGE.md` present with rationale |

**Prohibitions:** `/health` never green on an unreachable DB (dead-port test);
no committed secret values (scan clean); runtime services never use the owner
DSN (compose env: api/jobs=`APP_DATABASE_URL`, ingest=`INGEST_DATABASE_URL`,
owner DSN only on `migrate`).

### Required Artifacts

| Artifact | Expected | Status | Details |
|----------|----------|--------|---------|
| `docker-compose.yml` | postgres + migrate + api + ingest + jobs, healthchecks | ✓ VERIFIED | 5 services; `depends_on: migrate: service_completed_successfully`; shared healthcheck anchor |
| `Dockerfile` | deps + `alembic/` + `app/` in image | ✓ VERIFIED | `COPY alembic.ini`, `COPY alembic ./alembic`, `COPY app ./app` |
| `alembic/versions/0001..0007` | final schema, guard, seed, fixes | ✓ VERIFIED | Fresh DB 0001→0007 exit 0 |
| `docker-entrypoint-initdb.d/00-roles.sh` | 3 roles + `cryptocane_test` + grants/default privileges | ✓ VERIFIED | Script reviewed; `verify_roles.sql` passes |
| `app/{config,db,seed,cli}.py` | settings/engines/seed/CLI | ✓ VERIFIED | inspect/write-sample/try-write-unclosed/seed wired |
| `app/domain/{time,money,types}.py` | to_utc, Decimal conversion, `BarView.as_of` | ✓ VERIFIED | Unit tests pass; `BarView` is a pure value object |
| `app/main.py`, `app/healthcheck.py`, `app/workers/*` | `/health` + worker loops | ✓ VERIFIED | Lazy engine (WR-01); workers healthy in Compose |
| `tests/` (unit + integration) | guard/CLI/health/secrets coverage | ✓ VERIFIED | **43 passed** |
| `scripts/verify_roles.sql` | committed privilege assertion | ✓ VERIFIED | `ALL CHECKS PASSED`, exit 0 |

### Key Link Verification

| From | To | Via | Status | Details |
|------|----|-----|--------|---------|
| ingest role | `upsert_closed` → `candles` | SECURITY DEFINER EXECUTE grant | ✓ WIRED | Rejection path reached live; direct DML 42501 |
| `app.cli inspect` | `app_engine` (app role) | `APP_DATABASE_URL` SELECT | ✓ WIRED | Prints counts + newest closed bar |
| Compose healthcheck | `python -m app.healthcheck` | schema probe | ✓ WIRED | All four healthy; `/health` agrees |
| `api /health` | `app_engine` probe | 503 on failure | ✓ WIRED | Live 200; 503 proven by tests |
| Compose `migrate` | Alembic in image | owner DSN | ✓ WIRED | Fresh DB migrated to 0007 via the image |
| Tests | `cryptocane_test` only | `TEST_*` DSNs + DB-name guard | ✓ WIRED | Guard before Alembic; 43 tests pass |

### Data-Flow Trace (Level 4)

Phase 1 has no UI or dynamic render path. The only data flow is
`upsert_closed → candles → inspect`, verified end-to-end: the CLI reads real rows
(3 candles for `binance BTC/USDT 1h`) and the health probe reads real schema
catalogs. No static/empty fallback path exists.

### Behavioral Spot-Checks

| Behavior | Command | Result | Status |
|----------|---------|--------|--------|
| Four services healthy | `docker compose up -d --build --wait` | exit 0; 4/4 healthy | ✓ PASS |
| Health endpoint | `curl localhost:8000/health` | HTTP 200 `{"db":"ok"}` | ✓ PASS |
| Fresh-DB migrate (host CLI) | `DATABASE_URL=…/cc_verify_0109 alembic upgrade head` | 0001→0007, exit 0 | ✓ PASS |
| Fresh-DB migrate (image service) | `docker compose run --rm migrate` on empty DB | 0007; 5 tables, exit 0 | ✓ PASS |
| Schema shape | catalog query on fresh DB | numeric OHLCV, no `close_time`, PK `(exchange,instrument,timeframe,open_time)`, tightened CHECK | ✓ PASS |
| `'1d'` absolute | `timeframe_interval('1d')` | `24:00:00` | ✓ PASS |
| CLI inspect | `python -m app.cli inspect` | `binance BTC/USDT 1h 3 2026-12-08T09:00:00+00:00`, exit 0 | ✓ PASS |
| CLI reject unclosed | `python -m app.cli try-write-unclosed` | `rejected as required`, exit 3 | ✓ PASS |
| CLI expect-reject | `… --expect-reject` | exit 0 | ✓ PASS |
| Full test suite | `pytest -q` | **43 passed** | ✓ PASS |
| No-DB suite (WR-01) | `APP_DATABASE_URL= pytest -m "not db" -q` | **25 passed, 18 deselected** | ✓ PASS |
| Import without DSN | `APP_DATABASE_URL= python -c "import app.main"` | `import ok`, exit 0 | ✓ PASS |
| Privilege matrix | `scripts/verify_roles.sql` | `ALL CHECKS PASSED`, exit 0 | ✓ PASS |
| Seed idempotency | `python -m app.cli seed` twice | 3/8/24 both times | ✓ PASS |
| Secret hygiene | `git check-ignore .env` + tracked-content scan | ignored/untracked; scan clean | ✓ PASS |

### Probe Execution

Step 7c: SKIPPED — Phase 1 declares no probe scripts and no migration/tooling probe
convention exists in `scripts/` (only `verify_roles.sql` and `connectivity_test.py`).

### Requirements Coverage

| Requirement | Source Plan(s) | Description | Status | Evidence |
|-------------|----------------|-------------|--------|----------|
| DATA-02 | 01-01, 01-02 | Never store an unclosed candle; single `upsert_closed` writer rejects future close | ✓ SATISFIED | Guard DDL 0003/0006, 23514 tests, CLI exit 3, no candle DML in `app/`/`scripts/` |
| OPS-01 | 01-01, 01-02, 01-03 | Runs locally via Docker Compose with api/ingest/jobs/postgres | ✓ SATISFIED | Compose exit 0, 4 healthy, `/health` 200, per-service least-privilege DSNs |
| OPS-04 | 01-03 | Secrets in gitignored `.env`; repository stays private | ✓ SATISFIED | `.env` ignored+untracked; value scans clean; anonymous remote access denied |

No orphaned requirements: DATA-02, OPS-01, OPS-04 are the only IDs mapped to
Phase 1 in `ROADMAP.md` and all three are claimed by the plans.

### Anti-Patterns Found

| File | Line | Pattern | Severity | Impact |
|------|------|---------|----------|--------|
| — | — | No `TBD`/`FIXME`/`XXX`/`HACK`/`PLACEHOLDER` markers in `app/`, `alembic/`, `tests/`, `scripts/`, Compose/Dockerfile | ℹ️ none | Debt-marker gate clean |
| — | — | No `INSERT INTO … candles` in `app/` or `scripts/` | ℹ️ none | Confirms the single write path |
| — | — | No f-string/`%` SQL interpolation in `app/` | ℹ️ none | Parameter-bound queries only |

### Human Verification Required

None. Every roadmap success criterion, both guard failure modes, all five
post-review fixes, and the fresh-boot health probe were exercised empirically
against a live Compose stack, a fresh migrated database, the test suite, and the
CLI. No visual, real-time, or external-service behavior is in scope for Phase 1.

### Gaps Summary

No gaps and no deferred items. The closed-candle invariant is enforced by
PostgreSQL privileges and a `SECURITY DEFINER` function (not convention), proven
by automated tests and an exit-code CLI. Migrations `0005`–`0007` close the
review findings (DST-safe `1d`, timeframe-grid alignment, tighter OHLC sanity)
and are present in both a freshly migrated database and the live dev database at
head `0007`. All four services boot healthy from one Compose command with a
one-shot migrate gate; `/health` reflects real DB + schema reachability; the seed
is idempotent; and no secrets are tracked. Phase goal achieved.

---

_Verified: 2026-12-09T11:36:06Z_
_Verifier: gsd-verifier (re-verification, goal-backward against HEAD `1d9b767`)_
