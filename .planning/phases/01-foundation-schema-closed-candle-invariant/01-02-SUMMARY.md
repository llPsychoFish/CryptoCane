---
phase: 01-foundation-schema-closed-candle-invariant
plan: 02
subsystem: testing
tags: [pytest, asyncpg, postgres, look-ahead-guard, decimal, cli, exit-contract, test-isolation]

# Dependency graph
requires:
  - "01-01: three-role Postgres, candles schema, timeframe_interval + upsert_closed guard, cryptocane_test DB"
provides:
  - "try-write-unclosed CLI subcommand + decide_exit_code (3/0/1/2 contract)"
  - "app.domain.time (to_utc, timeframe_to_timedelta, require_utc), app.domain.money (to_decimal), app.domain.types.BarView.as_of"
  - "tests/conftest.py — TEST_* DSN-only fixtures, pre-Alembic name check, current_database() guard, truncate-between-tests"
  - "tests/unit/* + tests/integration/test_guard.py,test_cli.py — 32 passing tests"
affects: [01-03 (uses BarView/domain + harness patterns), phase-2 (backfill tests reuse conftest/test-DB isolation)]

# Actuals (#2632) — same chars/4 scale as the plan's `estimate`.
actuals:
  tokens: 7896      # chars/4 over authored (non-lockfile) files changed by this plan
  tasks: 3
  commits: 3

# Tech tracking
tech-stack:
  added: [pandas 3.1.2 (BarView DataFrame)]
  patterns:
    - "Closed-bar look-ahead guard as a pure value object (BarView) — strategies get a view, never a session"
    - "Test isolation by TEST_* DSNs only + pre-Alembic DB-name check + per-connection current_database() assertion"
    - "Privilege proofs act as the real role (SELECT succeeds / DML raises 42501), not cross-role introspection"
    - "asyncpg Connection.add_log_listener((conn, message)) to capture RAISE WARNING drift notices"

key-files:
  created:
    - app/domain/__init__.py
    - app/domain/time.py
    - app/domain/money.py
    - app/domain/types.py
    - tests/conftest.py
    - tests/unit/test_time.py
    - tests/unit/test_money.py
    - tests/unit/test_bars.py
    - tests/integration/test_guard.py
    - tests/integration/test_cli.py
  modified:
    - app/cli.py        # try-write-unclosed + --expect-reject + decide_exit_code
    - pyproject.toml    # add pandas; asyncio_default_fixture_loop_scope = function
    - uv.lock           # pandas/numpy resolution (for Dockerfile uv sync --frozen)

key-decisions:
  - "CLI exit contract (verbatim): 23514 rejection -> exit 3; --expect-reject inverts only the rejection to exit 0; an unexpected insert success (guard broken) -> exit 1 (never inverted); any other error -> exit 2."
  - "Test Postgres source (verbatim intent): the separate cryptocane_test database on the same Compose Postgres cluster (host port 55432) and the same three roles, via TEST_DATABASE_URL / TEST_INGEST_DATABASE_URL / TEST_APP_DATABASE_URL only. Never the dev cryptocane database."
  - "BarView stores a timeframe code and derives close = open_time + timeframe_to_timedelta(tf); as_of(t) returns frame.loc[closed <= t] so a bar closing exactly at t is visible and a still-open bar is not."
  - "Privilege tests act as the real role instead of has_table_privilege('other_role', ...) (non-superuser owner cannot introspect another role); PUBLIC-EXECUTE absence is proven via aclexplode(acldefault('f', proowner))."

patterns-established:
  - "Look-ahead safety is a type boundary: BarView.from_frame enforces ascending+unique; as_of rejects naive datetimes; a strategy can only receive closed bars."
  - "A pytest session refuses to migrate or write unless TEST_DATABASE_URL names cryptocane_test, checked before Alembic and again on every connection."
  - "All SQL in app/ and the tests is parameter-bound; grep gate for execute(f/execute(...% returns nothing."

requirements-completed: [DATA-02]

coverage:
  - id: D1
    description: "try-write-unclosed attempts an unclosed write via the real ingest role and exits 3; --expect-reject exits 0; candles count unchanged"
    requirement: DATA-02
    verification:
      - kind: integration
        ref: "pytest tests/integration/test_cli.py -> 3 passed (incl. subprocess returncode 3 / 0)"
        status: pass
      - kind: manual_procedural
        ref: "python -m app.cli try-write-unclosed -> 'rejected as required', exit 3; --expect-reject -> exit 0; dev candles 1 -> 1"
        status: pass
    human_judgment: false
  - id: D2
    description: "BarView.as_of(t) includes a bar closing exactly at t, excludes a still-open bar, rejects naive t; from_frame rejects non-ascending/duplicate open_time"
    requirement: DATA-02
    verification:
      - kind: unit
        ref: "pytest -m 'not db' tests/unit -q -> 19 passed (test_bars/test_time/test_money)"
        status: pass
    human_judgment: false
  - id: D3
    description: "Direct INSERT/UPDATE/DELETE/TRUNCATE as ingest -> SQLSTATE 42501; upsert_closed unclosed/unknown-timeframe/NULL -> 23514 with nothing stored"
    requirement: DATA-02
    verification:
      - kind: integration
        ref: "pytest tests/integration/test_guard.py -> 10 passed against real cryptocane_ingest/app roles"
        status: pass
    human_judgment: false
  - id: D4
    description: "SQL timeframe_interval, candles CHECK, and Python timeframe_to_timedelta agree on {1h,4h,1d} and reject 7m; idempotent re-insert returns false and keeps count; changed close warns and leaves row intact"
    requirement: DATA-02
    verification:
      - kind: integration
        ref: "test_timeframe_mappings_agree, test_upsert_idempotent, test_upsert_mismatch_warns -> pass"
        status: pass
    human_judgment: false
  - id: D5
    description: "Suite runs only on cryptocane_test and aborts before Alembic if a TEST DSN names another database; current_database() asserted on every connection"
    requirement: DATA-02
    verification:
      - kind: integration
        ref: "TEST_DATABASE_URL=<dev cryptocane> pytest ... -> 'refusing to run: TEST_OWNER_DATABASE_URL names database 'cryptocane', expected 'cryptocane_test''"
        status: pass
    human_judgment: false
  - id: D6
    description: "Owner-created future table is SELECT-able but not writable by both runtime roles (default privileges)"
    requirement: OPS-01
    verification:
      - kind: integration
        ref: "test_default_privileges_future_table -> pass (SELECT ok, INSERT/UPDATE/DELETE/TRUNCATE 42501)"
        status: pass
    human_judgment: false

# Metrics
duration: ~30min
completed: 2026-12-07
status: complete
---

# Phase 1 Plan 2: Invariant Proof — CLI Exit Contract, BarView.as_of & Guard Tests Summary

**The closed-candle invariant is now falsifiable: a CLI attempt against the real ingest role exits 3, `BarView.as_of(t)` withholds every bar not yet closed, and 32 tests prove 42501/23514/idempotency/drift-warning against the real `cryptocane_test` database.**

## Performance

- **Duration:** ~30 min
- **Tasks:** 3 (1 tracer + 2 expansion)
- **Commits:** 3 task commits
- **Tests:** 32 passing (19 unit + 13 integration)

## Accomplishments

- Added `python -m app.cli try-write-unclosed [--expect-reject]`: it drives the real `SECURITY DEFINER upsert_closed` guard as the ingest role with a bar open at `now()`, prints `rejected as required`, and exits **3** (or **0** with `--expect-reject`). The decision lives in a pure `decide_exit_code()`.
- Built the pure domain layer: `to_utc` (integer-math epoch-ms → aware UTC, millisecond-exact), `timeframe_to_timedelta` (mirrors SQL `timeframe_interval`), `require_utc` (rejects naive), `to_decimal` (`Decimal(str(x))` only), and `BarView` with `from_frame` (ascending+unique) and `as_of(t)` (closed-bar visibility at the exact boundary).
- Stood up the pytest harness: TEST_* DSNs only, a pre-Alembic database-name check, a session migration of `cryptocane_test` to head, a per-connection `current_database()` assertion before any TRUNCATE/write, and truncate-between-tests as owner.
- Proved both guard failure modes plus idempotency and drift-warning against the real roles: 42501 for direct INSERT/UPDATE/DELETE/TRUNCATE as ingest; 23514 for unclosed/unknown-timeframe/NULL inputs with zero rows stored; false + unchanged count on identical re-insert; false + unchanged row + WARNING naming `close` on a changed re-fetch.

## Task Commits

1. **Task 1: End-to-end CLI rejection slice (tracer)** — `176aff5` (feat)
2. **Task 2: Pure domain helpers + BarView.as_of** — `da0f5d9` (feat)
3. **Task 3: pytest harness + guard/CLI integration tests** — `bc79e93` (test)

## CLI exit contract (recorded verbatim)

| Outcome | Exit code |
|---|---|
| `upsert_closed` rejects with SQLSTATE 23514 (unclosed bar) | **3** |
| Same rejection, with `--expect-reject` | **0** |
| Insert unexpectedly succeeds (guard broken) — never inverted | **1** |
| Any other error (connection/config/unknown) | **2** |

Verified live: `python -m app.cli try-write-unclosed` → `rejected as required`, exit 3; `--expect-reject` → exit 0; dev `candles` count unchanged (1 → 1).

## Test Postgres source (recorded)

The suite uses the **separate `cryptocane_test` database** on the same Compose Postgres cluster (host port 55432) and the same three roles (`cryptocane_owner` / `cryptocane_ingest` / `cryptocane_app`), via `TEST_DATABASE_URL` / `TEST_INGEST_DATABASE_URL` / `TEST_APP_DATABASE_URL` **only**. It never falls back to the dev `cryptocane` database. Before Alembic runs, `tests/conftest.py` parses every TEST DSN and aborts unless its database name is `cryptocane_test`; every connection then re-asserts `SELECT current_database() = 'cryptocane_test'` before any TRUNCATE or write. A session fixture runs `alembic upgrade head` against the test DB (child-env `DATABASE_URL` override) so the harness owns the test schema. No testcontainers, no new dependency beyond pandas.

## Files Created/Modified

- `app/cli.py` — `try-write-unclosed` subcommand, `--expect-reject`, `decide_exit_code`, exit-code constants
- `app/domain/{__init__,time,money,types}.py` — pure helpers + `BarView`
- `tests/conftest.py` — TEST_* fixtures, pre-Alembic name check, migration, `current_database()` guard, truncate isolation
- `tests/unit/{test_time,test_money,test_bars}.py` — 19 unit tests
- `tests/integration/test_guard.py` — 10 guard/privilege/idempotency tests
- `tests/integration/test_cli.py` — exit-code contract + 2 subprocess tests
- `pyproject.toml` — add `pandas`; `asyncio_default_fixture_loop_scope = "function"`
- `uv.lock` — pandas/numpy resolution (kept in sync for `uv sync --frozen`)

## Decisions Made

- **Exit contract** as tabled above; `decide_exit_code` is pure and unit-tested.
- **BarView boundary:** `as_of(t)` returns `frame.loc[open_time + timeframe <= t]`; a bar closing exactly at `t` is visible, a still-open bar is not; naive `t` raises.
- **Privilege proofs act as the real role** (SELECT succeeds / DML raises 42501; `has_function_privilege(current_user, …)`), because a non-superuser owner cannot introspect another role's privileges — the same constraint 01-01 hit (hence its ACL introspection). PUBLIC-EXECUTE absence is proven with `aclexplode(coalesce(proacl, acldefault('f', proowner)))` exactly as planned.

## Deviations from Plan

### Auto-fixed / shape adjustments

**1. [Rule 2 - correctness] Lazy migration resolution in the autouse truncate fixture**
- **Found during:** Task 3
- **Issue:** An autouse fixture that depends on the session migration fixture would run Alembic even for `pytest -m "not db"` unit runs.
- **Fix:** The autouse `_db_isolation` fixture checks the `db` marker first and only then resolves `_migrated_test_db`/`test_dsns` via `request.getfixturevalue`, so unit-only runs never migrate or connect.
- **Files:** `tests/conftest.py`

**2. [Rule 3 - blocking] asyncpg log-listener signature**
- **Found during:** Task 3 (probe before writing `test_upsert_mismatch_warns`)
- **Issue:** `Connection.add_log_listener` invokes the callback with `(connection, message)`, not `(message)`.
- **Fix:** listener signature is `def listener(_connection, message)`; the message exposes `.severity == 'WARNING'` and `.message` (meta is `None`).
- **Files:** `tests/integration/test_guard.py`

**3. [Plan-shape] `uv.lock` committed**
- `uv add pandas` updates the lock; the Dockerfile uses `uv sync --frozen`, so `uv.lock` must move with `pyproject.toml`. Committed with Task 2 (same pattern as plan 01-01).

**4. [Plan-shape] `asyncio_default_fixture_loop_scope = "function"`**
- Added to `[tool.pytest.ini_options]` to pin the fixture loop scope and silence pytest-asyncio's deprecation warning.

### Tracer feedback gate note

Auto mode is not active (`workflow.auto_advance = false`), but this executor was dispatched to run the whole plan to completion. The tracer `<verify>` was re-run end-to-end after committing the tracer — exit 3 / exit 0 with the row count unchanged — and passed before any expansion task, satisfying the gate's intent rather than stopping at a checkpoint.

### Out of scope (deferred, not fixed)

- Pre-existing `ruff` E501 in `scripts/connectivity_test.py` (lines 61, 128). Untouched per the scope boundary; all files changed by this plan pass `ruff check`.

## Issues Encountered

- The test DB had no schema when execution began; the harness's session fixture (and a manual `alembic upgrade head` during probing) migrated it to `0004`. This is expected — the harness owns the test schema.
- The dev `cryptocane` database was never migrated or written by the test run; its candle count stayed at 1 throughout.

## Known Stubs

None — no placeholder/empty-value paths were introduced. `BarView`, the CLI, and the tests are fully wired.

## Threat Flags

None — no new network endpoints, auth paths, file-access patterns, or trust-boundary schema changes beyond those already in the plan's threat model (T-01-05/06/07/02/13, all mitigated and tested).

## Self-Check: PASSED

- `pytest -q` → **32 passed** (19 unit + 13 integration) against the live Compose Postgres.
- `pytest -m "not db" tests/unit -q` → 19 passed; `pytest -q tests/integration/...` → 13 passed.
- `python -m app.cli try-write-unclosed` → exit 3; `--expect-reject` → exit 0; dev candles 1 → 1.
- `TEST_DATABASE_URL=<dev cryptocane>` → suite refuses to run before Alembic.
- `grep -rnE "execute\(f|execute\(.*%" app/` → no matches.
- All plan commits present: `176aff5`, `da0f5d9`, `bc79e93`.

## Next Phase Readiness

- Ready for plan 01-03: `api`/`ingest`/`jobs` healthchecks + `/health` DB probe + secret scan; it can reuse `tests/conftest.py` fixtures and the `cryptocane_test` isolation.
- Carry-forward for Phase 2: backfill must load closed candles through a `SECURITY DEFINER` function (or staging table), never direct `INSERT`/`COPY` into `candles`; `BarView` is the read boundary strategies receive.
