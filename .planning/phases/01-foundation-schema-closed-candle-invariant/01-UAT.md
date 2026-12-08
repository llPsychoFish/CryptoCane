---
status: complete
phase: 01-foundation-schema-closed-candle-invariant
source:
  - 01-01-SUMMARY.md
  - 01-02-SUMMARY.md
  - 01-03-SUMMARY.md
started: 2026-12-08T11:20:00Z
updated: 2026-12-08T11:25:36Z
---

## Current Test

[testing complete]

## Tests

### 1. Cold Start Smoke Test
expected: Kill any running service, clear ephemeral state, start from scratch. Migrations complete and a primary query returns live data.
result: pass
source: automated
evidence: `docker compose up -d --build --wait --wait-timeout 300` → exit 0; postgres healthy → `migrate` exited 0 → api/ingest/jobs healthy. Compose ps shows all four services healthy. (Full clean-clone variant additionally verified after /gsd-secure-phase — see REVIEW-FIX / session log.)

### 2. Four services up, `/health` returns 200
expected: `api`, `ingest`, `jobs`, `postgres` all healthy; `GET /health` returns 200 with a live DB probe.
result: pass
source: automated
evidence: `curl -s -w "%{http_code}" localhost:8000/health` → body `{"db":"ok"}`, `HTTP 200`.

### 3. Schema created from an empty database by Alembic
expected: `alembic upgrade head` on a blank database creates exchanges, instruments, instrument_symbols, markets, candles with no manual steps.
result: pass
source: automated
evidence: throwaway DB `cc_uat_scratch` → `alembic upgrade head` ran 0001→0007; tables present: alembic_version, candles, exchanges, instrument_symbols, instruments, markets; `alembic_version` = 0007. Scratch DB dropped after.

### 4. Future bar rejected by the single write gate, with a non-zero CLI exit
expected: A bar whose close time is in the future is rejected by `upsert_closed`; the CLI attempt exits non-zero.
result: pass
source: automated
evidence: `.venv/bin/python -m app.cli try-write-unclosed` → prints `rejected as required`, raw exit 3; `--expect-reject` → exit 0. Integration suite proves SQLSTATE 23514 for unclosed bars and 42501 on direct ingest DML to `candles`.

### 5. Idempotent re-insert and look-ahead guard
expected: Re-inserting an identical candle leaves the row count unchanged; `BarView.as_of(t)` returns no bar that closed after `t`.
result: pass
source: automated
evidence: `pytest -q tests/integration/test_guard.py tests/unit/test_bars.py` → 22 passed (covers idempotency, mismatch WARNING without overwrite, and 9 `BarView.as_of` boundary cases). Full suite: 43 passed.

### 6. `python -m app.cli inspect` prints per-pair row counts and newest closed bar
expected: Prints per-(exchange, instrument, timeframe) row counts and the newest closed bar time from the live database.
result: pass
source: automated
evidence: `.venv/bin/python -m app.cli inspect` → `binance  BTC/USDT  1h  3  2026-12-08T09:00:00+00:00`.

### 7. Secret hygiene
expected: `.env` is gitignored; no secret is committed; a secret-pattern scan of tracked files is empty.
result: pass
source: automated
evidence: `git check-ignore -v .env` → `.gitignore:11:.env`; tracked-content scan for AWS keys, private-key headers, Slack tokens, and Telegram bot tokens returned no matches.

### 8. Privilege matrix holds
expected: Runtime roles hold no table DML on `candles`; `upsert_closed` is EXECUTE-granted to ingest only.
result: pass
source: automated
evidence: `scripts/verify_roles.sql` → `verify_roles: ALL CHECKS PASSED` (candles SELECT-only for runtime roles, function EXECUTE grants, ownership/search_path, default privileges, separate test DB).

### 9. No-DB test run works without a DSN (WR-01 regression)
expected: `pytest -m "not db"` passes with `APP_DATABASE_URL` unset — importing `app.main` must not require a DSN.
result: pass
source: automated
evidence: `APP_DATABASE_URL= .venv/bin/python -m pytest -m "not db" -q` → 25 passed, 18 deselected.

### 10. One-shot migrate gates the app services (WR-02 regression)
expected: A migration service runs `alembic upgrade head` before api/ingest/jobs start, using the owner DSN only.
result: pass
source: automated
evidence: `migrate` container exited 0 before the three app services reported healthy; owner DSN is scoped to `migrate` in docker-compose.yml. Clean-clone proof (fresh directory, only `.env.example`) run separately after secure-phase.

## Summary

total: 10
passed: 10
issues: 0
pending: 0
skipped: 0
blocked: 0

## Gaps

[none]
