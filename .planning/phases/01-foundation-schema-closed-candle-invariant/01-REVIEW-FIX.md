---
phase: 01
fixed_at: 2026-12-08T11:10:56Z
review_path: .planning/phases/01-foundation-schema-closed-candle-invariant/01-REVIEW.md
iteration: 1
findings_in_scope: 5
fixed: 5
skipped: 0
status: all_fixed
---

# Phase 01: Code Review Fix Report

**Fixed at:** 2026-12-08T11:10:56Z
**Source review:** `.planning/phases/01-foundation-schema-closed-candle-invariant/01-REVIEW.md`
**Iteration:** 1

**Summary:**
- Findings in scope: 5 (WR-01 … WR-05; Info findings IN-01 … IN-04 were intentionally out of scope)
- Fixed: 5
- Skipped: 0

**Where verification ran (#2825):** All fixes were applied and committed in an isolated git
worktree (`/tmp/opencode/sv-01-reviewfix-11yBtx`, branch `gsd-reviewfix/01-34805` off `main`) with
`.venv` and `.env` symlinked to the main checkout. Postgres was the existing Compose project
(`COMPOSE_PROJECT_NAME=cryptocane`, reusing the `cryptocane_pgdata` volume). The numbers below are
reproducible by running the same commands from the main checkout after the fast-forward.

## Fixed Issues

| Finding | Status | Commit | Files changed | Change | Test evidence |
|---------|--------|--------|---------------|--------|---------------|
| WR-01 | fixed | `d4fbbed` | `app/main.py`, `tests/unit/test_main.py` | Engine is resolved lazily on first request via a lifespan-managed closure and disposed on shutdown; an injected engine is left to the caller. `/health` returns 503 when no DSN is configured. Importing `app.main` no longer builds an engine. | `APP_DATABASE_URL= .venv/bin/python -m pytest -m "not db" -q` → **25 passed** (pre-fix: collection error `RuntimeError`). New unit tests prove the factory defers `app_engine()`. |
| WR-02 | fixed | `66296c7` | `Dockerfile`, `docker-compose.yml` | Image now copies `alembic/` + `alembic.ini`. New one-shot `migrate` service runs `alembic upgrade head` with the owner DSN (the only service given it); `api`/`ingest`/`jobs` declare `depends_on: migrate: service_completed_successfully`. | `docker compose up -d --build --wait` → all services healthy, exit 0. `migrate` upgraded the live dev DB **0004 → 0007**. A freshly created DB was migrated by the image **0001 → 0007** (head verified). `GET /health` → 200 `{"db":"ok"}`. |
| WR-03 | fixed | `3f36e36` | `alembic/versions/0005_timeframe_interval_absolute.py`, `tests/integration/test_guard.py` | New migration `0005` `CREATE OR REPLACE`s `public.timeframe_interval` so `1d` is `interval '24 hours'` (absolute 86 400 s) instead of a calendar day, matching Python's `timedelta(days=1)`. `0003` left untouched; `CREATE OR REPLACE` preserves the ACL. | New test sets session `TIME ZONE 'America/New_York'` across the 2024-03-10 DST spring-forward and asserts `open_time + timeframe_interval('1d') == open_time + timedelta(days=1)` (06:00 UTC). Verified the calendar-day form yields 05:00 UTC and would fail the test. |
| WR-04 | fixed | `3c1c8b8` | `alembic/versions/0006_upsert_closed_alignment.py`, `tests/integration/test_guard.py` | New migration `0006` `CREATE OR REPLACE`s `upsert_closed` to reject an `open_time` that is not an exact multiple of the timeframe interval since the UTC epoch (`mod(extract(epoch …))`), placed after the NULL/unknown-timeframe gates and before the insert. Ingest-only EXECUTE grant preserved. **Logic-bearing — covered by an explicit rejection test.** | New test proves an unaligned, already-closed bar is rejected with SQLSTATE 23514 for both `1h` (10:30) and `4h` (03:00) and nothing is stored. Full guard suite (13 tests) green; privilege-matrix tests unchanged and pas. |
| WR-05 | fixed | `883c7b6` | `alembic/versions/0007_candle_check_tighten.py`, `tests/integration/test_guard.py` | New migration `0007` drops/re-adds `candle_ohlc_sane` requiring `close > 0`, `low > 0`, `volume >= 0` on top of the existing ordering rules (`high >= max(open, close, low)` already implied). | New test proves negative `volume` and zero `low` are rejected with SQLSTATE 23514. Fresh throwaway DB: `alembic upgrade head` reached **0007** and the tightened constraint rejected a negative-volume insert. |

## Skipped Issues

None. (IN-01 … IN-04 are out of scope for this `critical_warning` run and were not attempted.)

## Final Verification

- **Full suite:** `.venv/bin/python -m pytest -q` → **43 passed** (38 original + 5 new: WR-01 ×2, WR-03 ×1, WR-04 ×1, WR-05 ×1).
- **Documented no-DB run:** `APP_DATABASE_URL= .venv/bin/python -m pytest -m "not db" -q` → **25 passed, 18 deselected**.
- **Lint:** `.venv/bin/ruff check app alembic tests` → all checks passed.
- **Compose:** `docker compose up -d --build --wait` → exit 0, all four app/DB processes healthy, `GET /health` 200 `{"db":"ok"}`, dev DB at Alembic head `0007`.
- **Security invariant:** `upsert_closed` remains the only candle write path; runtime roles still hold no `candles` DML (privilege-matrix and `has_function_privilege` tests pass unchanged).

## Notes

- Migrations were added as new revisions (0005–0007) rather than editing already-applied 0002/0003, so an existing database upgrades cleanly via `alembic upgrade head`.
- WR-04 introduces conditional logic in PL/pgSQL (epoch-modulus alignment). It passed the rejection tests, but per the fixer protocol it is flagged here as logic-bearing for a human to sanity-check the modulus semantics.

---

_Fixed: 2026-12-08T11:10:56Z_
_Fixer: the agent (gsd-code-fixer)_
_Iteration: 1_
