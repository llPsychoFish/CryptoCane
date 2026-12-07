---
phase: 1
slug: foundation-schema-closed-candle-invariant
# status lifecycle: draft (seeded by plan-phase) → validated (set by validate-phase §6)
# audit-milestone §5.5 distinguishes NOT-VALIDATED (draft) from PARTIAL (validated + nyquist_compliant: false) (#2117)
status: draft
nyquist_compliant: false
wave_0_complete: false
created: 2026-12-06
---

# Phase 1 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.
> Seeded from `01-RESEARCH.md` §Validation Architecture before plans exist. Task IDs are
> filled in when the planner writes PLAN.md files; the requirement→test map below is fixed.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest 9.2.0 + pytest-asyncio 1.5.0 |
| **Config file** | `pyproject.toml` `[tool.pytest.ini_options]` — none yet, Wave 0 |
| **Quick run command** | `pytest -m "not db" -q` |
| **Full suite command** | `pytest -q` — the `cryptocane_test` database is created by the init script and migrated to head by the session fixture; requires `docker compose up -d postgres` |
| **Estimated runtime** | ~30 s quick / ~90 s full (estimate; measure at Wave 0) |

---

## Sampling Rate

- **After every task commit:** Run `pytest -m "not db" -q` + `ruff check .`
- **After every plan wave:** Run `pytest -q` against the live Compose Postgres
- **Before `/gsd-verify-work`:** Full suite green **and** `docker compose up -d --wait` exit 0 **and** `python -m app.cli inspect` prints rows
- **Max feedback latency:** 90 seconds

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 01-02-03 | 01-02 | 2 | DATA-02 | T-01-01 | ingest role `INSERT INTO candles` denied (SQLSTATE 42501) | integration | `pytest tests/integration/test_guard.py::test_direct_insert_denied -x` | ❌ W0 | ⬜ pending |
| 01-02-03 | 01-02 | 2 | DATA-02 | T-01-01 | ingest role `UPDATE`/`DELETE`/`TRUNCATE` denied | integration | `pytest tests/integration/test_guard.py::test_direct_update_delete_truncate_denied -x` | ❌ W0 | ⬜ pending |
| 01-02-03 | 01-02 | 2 | DATA-02 | T-01-02 | `upsert_closed` rejects a bar still open at `now()` (23514) | integration | `pytest tests/integration/test_guard.py::test_unclosed_bar_rejected -x` | ❌ W0 | ⬜ pending |
| 01-02-03 | 01-02 | 2 | DATA-02 | T-01-02 | unknown timeframe rejected, not silently inserted (NULL-interval trap) | integration | `pytest tests/integration/test_guard.py::test_unknown_timeframe_rejected -x` | ❌ W0 | ⬜ pending |
| 01-02-03 | 01-02 | 2 | DATA-02 | T-01-02 | any NULL data argument rejected with 23514 before interval math | integration | `pytest tests/integration/test_guard.py::test_null_input_rejected -x` | ❌ W0 | ⬜ pending |
| 01-02-03 | 01-02 | 2 | DATA-02 | — | SQL function, CHECK constraint, and Python agree on timeframes | integration | `pytest tests/integration/test_guard.py::test_timeframe_mappings_agree -x` | ❌ W0 | ⬜ pending |
| 01-02-03 | 01-02 | 2 | OPS-01 | — | owner-created tables are SELECT-only for runtime roles | integration | `pytest tests/integration/test_guard.py::test_default_privileges_future_table -x` | ❌ W0 | ⬜ pending |
| 01-02-03 | 01-02 | 2 | DATA-02 | — | re-insert identical candle leaves `count(*)` unchanged, returns false | integration | `pytest tests/integration/test_guard.py::test_upsert_idempotent -x` | ❌ W0 | ⬜ pending |
| 01-02-03 | 01-02 | 2 | DATA-02 | T-01-12 | re-insert changed OHLCV leaves row unchanged + surfaces WARNING | integration | `pytest tests/integration/test_guard.py::test_upsert_mismatch_warns -x` | ❌ W0 | ⬜ pending |
| 01-02-03 | 01-02 | 2 | DATA-02 | — | session refuses to run unless `current_database() = 'cryptocane_test'` | integration | `pytest tests/integration/test_guard.py -q` (conftest session guard) | ❌ W0 | ⬜ pending |
| 01-02-03 | 01-02 | 2 | DATA-02 | T-01-03 | `EXECUTE` held only by ingest (not `PUBLIC`, not app role) | integration | `pytest tests/integration/test_guard.py::test_execute_privilege_only_ingest -x` | ❌ W0 | ⬜ pending |
| 01-02-02 | 01-02 | 2 | DATA-02 | T-01-04 | `BarView.as_of(t)` excludes bar closing after `t`, includes bar closing at `t` | unit | `pytest tests/unit/test_bars.py -q` | ❌ W0 | ⬜ pending |
| 01-02-01 | 01-02 | 2 | DATA-02 | — | CLI unclosed-write attempt exits non-zero on rejection | integration | `pytest tests/integration/test_cli.py::test_cli_unclosed_exits_nonzero -x` | ❌ W0 | ⬜ pending |
| 01-03-01 | 01-03 | 3 | OPS-01 | — | `/health` returns 503 when engine points at a dead port **or** a DB missing `candles`/`upsert_closed` | integration | `pytest tests/integration/test_health.py -x` | ❌ W0 | ⬜ pending |
| 01-03-02 | 01-03 | 3 | OPS-01 | — | all four services healthy in one command | smoke (manual/CI) | `docker compose up -d --build --wait --wait-timeout 120` → exit 0 | ❌ W0 | ⬜ pending |
| 01-01-01 | 01-01 | 1 | OPS-01 | — | Alembic upgrades an empty DB to head | integration | `alembic upgrade head && alembic current` | ❌ W0 | ⬜ pending |
| 01-03-03 | 01-03 | 3 | OPS-04 | T-01-05 | `.env` ignored, `.env.example` committed, no secret in tracked files | unit | `pytest tests/unit/test_secrets.py -q` (wraps `git check-ignore` + grep scan) | ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `tests/conftest.py` — `TEST_*` DSN session fixtures (owner/ingest/app) against `cryptocane_test`, **DSN database-name assertion (`== cryptocane_test`) before Alembic runs**, session `alembic upgrade head` on the test DB, `current_database() = 'cryptocane_test'` safety assertion on every connection before any TRUNCATE/write, truncate-between-tests as owner
- [ ] `docker-entrypoint-initdb.d/00-roles.sh` creates the separate `cryptocane_test` database (+ CONNECT/USAGE grants); `.env.example` carries `TEST_DATABASE_URL` / `TEST_INGEST_DATABASE_URL` / `TEST_APP_DATABASE_URL`
- [ ] `pyproject.toml` pytest config with a `db` marker
- [ ] `tests/unit/test_bars.py`, `tests/unit/test_secrets.py`
- [ ] `tests/integration/test_guard.py`, `test_health.py`, `test_cli.py`
- [ ] Framework install: `uv add --dev pytest pytest-asyncio httpx ruff`

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| All four Compose services boot healthy | OPS-01 | Requires the Docker daemon; healthchecks do not run in unit CI | `docker compose up -d --wait --wait-timeout 120`; assert exit 0 and `docker compose ps` shows `healthy` for all four |
| `app.cli inspect` output eyeballed | OPS-01 | Human-readable acceptance, not an assertion | Run `python -m app.cli inspect` after a seed + one `upsert_closed`; confirm per-(exchange, instrument, timeframe) counts and newest closed bar time |

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 90s
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
