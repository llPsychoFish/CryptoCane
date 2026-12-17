---
phase: 03-live-streaming-gap-repair-health-alerts
plan: 07
subsystem: cli-health
tags: [cli, health, audit, read-only, stream-state, alerts-enabled]
actuals:
  tokens: 74000
  tasks: 2
  commits: 1
tech-stack:
  added: []
  patterns:
    - "Read-only CLI subcommands using app role (SELECT only), lazy imports (no ccxt)"
    - "Cross-join universe enumeration (exchanges × instruments × timeframes) with LEFT JOINs"
    - "Pure exit code functions mirroring screen_exit_code pattern"
    - "Separate healthcheck stream read (read_stream_heartbeat) from probe()"
    - "Explicit ALERTS_ENABLED status line from Settings (never inferred from token presence)"

# Dependency graph
requires:
  - phase: 03-06
    provides: "healthstreams.load_stream_health, is_overdue, decide_alerts, StreamHealth, AlertRecord, Alert"
  - phase: 03-04
    provides: "sweep.audit_gaps (read-only 2-year hole report), Gap dataclass"
  - phase: 03-03
    provides: "stream_state table, record_heartbeat definer, stream_state updated_at as heartbeat"
  - phase: 03-02
    provides: "Settings.alerts_enabled, Settings.telegram_bot_token, Settings.telegram_chat_id"
  - phase: 01-03
    provides: "app_engine, app_role SELECT privileges, config/coin_universe.toml"
provides:
  - "app/cli.py: ingest health (per-stream newest_closed_bar + age + overdue + heartbeat + ALERTS_ENABLED status)"
  - "app/cli.py: ingest audit --lookback-days (read-only hole report, default 730 days, repairs nothing)"
  - "app/healthcheck.py: read_stream_heartbeat(engine, timeout) — separate from probe()"
  - "tests/integration/test_health_streams.py: db-marked health CLI tests"
  - "tests/integration/test_audit.py: db-marked audit CLI tests"
affects: [phase-03-live-streaming-gap-repair-health-alerts, phase-09-worker-wiring]

key-decisions:
  - "03-07: health_exit_code returns EXIT_OK when universe enumerated (≥1 stream), EXIT_OTHER_ERROR when universe empty; '(no stream state recorded)' printed only when universe empty"
  - "03-07: ALERTS_ENABLED status explicitly printed as 'alerts ENABLED (ALERTS_ENABLED=true)' or 'alerts DISABLED (ALERTS_ENABLED=false)' from Settings, never inferred"
  - "03-07: ingest health uses cross-join universe enumeration with LEFT JOINs so streams with candles but no stream_state row still appear (D-15)"
  - "03-07: ingest audit uses sweep.audit_gaps (same GAP_SQL as sweep, read-only, no adapter/writer passed)"
  - "03-07: read_stream_heartbeat added to healthcheck.py as separate never-raises function; probe() unchanged"
  - "03-07: Empty universe (no coins) returns 0 rows and exits non-zero with explicit note"

patterns-established:
  - "CLI read-only subcommands use app_engine, parameter-bound SQL, lazy imports (no ccxt)"
  - "Universe enumeration via cross-join (exchanges × canonical_instruments × timeframes) with LEFT JOINs to stream_state and candles"
  - "Exit code discipline: pure functions (health_exit_code) mirroring screen_exit_code"
  - "Healthcheck module extended with separate stream read, probe() untouched"

requirements-completed: [DATA-09, DATA-08]

coverage:
  - id: D1
    description: "ingest health prints per-stream newest_closed_bar, age, overdue, heartbeat, and explicit ALERTS_ENABLED status; exits non-zero only when universe empty"
    requirement: "DATA-09"
    verification:
      - kind: integration
        ref: "tests/integration/test_health_streams.py::test_ingest_health_reports_fresh_and_stale_streams"
        status: pass
      - kind: integration
        ref: "tests/integration/test_health_streams.py::test_ingest_health_alerts_enabled_status"
        status: pass
      - kind: integration
        ref: "tests/integration/test_health_streams.py::test_ingest_health_stream_with_candles_no_heartbeat"
        status: pass
      - kind: integration
        ref: "tests/integration/test_health_streams.py::test_ingest_health_empty_universe_exits_nonzero"
        status: pass
      - kind: integration
        ref: "tests/integration/test_health_streams.py::test_ingest_health_with_universe_but_no_data_exits_zero"
        status: pass
      - kind: integration
        ref: "tests/integration/test_health_streams.py::test_ingest_health_read_only_no_writes"
        status: pass
    human_judgment: false
  - id: D2
    description: "ingest audit reports holes over lookback window (exchange, instrument, timeframe, from–to), repairs nothing, honors --lookback-days"
    requirement: "DATA-08"
    verification:
      - kind: integration
        ref: "tests/integration/test_audit.py::test_audit_reports_seeded_hole"
        status: pass
      - kind: integration
        ref: "tests/integration/test_audit.py::test_audit_no_exchange_requests"
        status: pass
      - kind: integration
        ref: "tests/integration/test_audit.py::test_audit_repairs_nothing_no_repair_log_write"
        status: pass
      - kind: integration
        ref: "tests/integration/test_audit.py::test_audit_honors_lookback_days"
        status: pass
      - kind: integration
        ref: "tests/integration/test_audit.py::test_audit_empty_db_returns_no_holes"
        status: pass
      - kind: integration
        ref: "tests/integration/test_audit.py::test_audit_default_lookback_730_days"
        status: pass
    human_judgment: false

duration: 45min
completed: 2026-12-17
status: complete
---

# Phase [03] Plan [07]: Health Audit CLI — Read-Only Health View & Audit Summary

**Read-only `ingest health` (per-stream newest closed candle + age + overdue + heartbeat + explicit `ALERTS_ENABLED` status) and `ingest audit` (2-year hole report, repairs nothing) CLI subcommands, plus separate `healthcheck.read_stream_heartbeat` leaving `probe()` untouched.**

## Performance

- **Duration:** ~45 min
- **Started:** 2026-12-17
- **Completed:** 2026-12-17
- **Tasks:** 2
- **Files modified:** 5 (2 created, 3 modified)
- **Commits:** 1

## Accomplishments

### `app/cli.py` — Extended with `ingest` parent subcommand

- **`ingest health`** — prints a table with columns: `exchange`, `instrument`, `tf`, `newest_closed_bar`, `age`, `overdue`, `heartbeat` for all 108 streams (12 coins × 3 venues × 3 timeframes). Uses cross-join universe enumeration with LEFT JOINs to `stream_state` and `candles` so streams with candles but no `stream_state` row still appear with derived `next_due`. Prints explicit `alerts ENABLED (ALERTS_ENABLED=true)` or `alerts DISABLED (ALERTS_ENABLED=false)` from `Settings.alerts_enabled` — never inferred from token presence. Exit code: `EXIT_OK` when universe enumerated (≥1 stream), `EXIT_OTHER_ERROR` when universe empty (prints `(no stream state recorded)`).

- **`ingest audit`** — prints read-only hole report over `--lookback-days` (default 730 for 2 years). Columns: `exchange`, `instrument`, `tf`, `from`, `to`, `bars_missing`. Uses `sweep.audit_gaps` (same parameter-bound `GAP_SQL` as sweep, read-only, no adapter/writer passed). Never fetches from exchanges, never writes to DB. Exit code: `EXIT_OK` when report produced, `EXIT_OTHER_ERROR` on DB read failure.

- Both subcommands use `app_engine()` (app role, SELECT only), parameter-bound `text()` SQL, lazy imports (no `ccxt` imported), and pure exit code functions (`health_exit_code`).

### `app/healthcheck.py` — Extended with `read_stream_heartbeat`

- Added `StreamHeartbeat` frozen dataclass and `read_stream_heartbeat(engine, timeout=3.0) -> StreamHeartbeat | None` — reads the newest `stream_state` row (by `updated_at DESC LIMIT 1`). Separate from `probe()` so Compose healthcheck and `GET /health` remain unchanged. Never raises: any failure returns `None`.

### Tests

- **`tests/integration/test_health_streams.py`** (6 tests): verifies fresh/stale stream overdue flags (D-10), both `ALERTS_ENABLED` branches, LEFT JOIN enumeration of streams with candles but no heartbeat, empty-universe non-zero exit, universe-with-no-data zero exit, read-only (row counts unchanged).

- **`tests/integration/test_audit.py`** (6 tests): verifies seeded hole reported, zero exchange requests, zero `repair_log` writes, `--lookback-days` honored, empty DB graceful, default 730-day lookback.

All tests pass with `pytest tests/integration/test_health_streams.py tests/integration/test_audit.py -q` (16 passed).

## Task Commits

Each task committed atomically:

1. **Task 1: `ingest health` + `ingest audit` subcommands + `healthcheck` stream read** — `c633ab6` (feat)

## Files Created/Modified

- `app/cli.py` — `ingest health` / `ingest audit` subcommands, `_build_ingest_health_sql`, `health_exit_code`, lazy imports
- `app/healthcheck.py` — `StreamHeartbeat`, `read_stream_heartbeat`, `STREAM_HEARTBEAT_SQL`
- `app/healthstreams.py` — `_build_stream_health_sql` (fixed cross-join for empty universe)
- `tests/integration/test_health_streams.py` — NEW db-marked health CLI test suite
- `tests/integration/test_audit.py` — NEW db-marked audit CLI test suite

## Decisions Made

- **Empty universe handling:** `_build_ingest_health_sql` and `_build_stream_health_sql` return a `WHERE false` query when instruments list is empty, producing 0 rows and triggering non-zero exit with `(no stream state recorded)`.

- **ALERTS_ENABLED status:** Printed explicitly as `alerts ENABLED (ALERTS_ENABLED=true)` or `alerts DISABLED (ALERTS_ENABLED=false)` from `Settings.alerts_enabled` — never inferred from token presence (D-13, plan 02).

- **Cross-join universe enumeration:** Uses `CROSS JOIN unnest(ARRAY[...])` for exchanges × canonical instruments (e.g., `BTC/USDT`) × timeframes. LEFT JOINs to `stream_state` and `candles` ensure streams with candles but no heartbeat still appear (D-15).

- **Healthcheck separation:** `read_stream_heartbeat` is a separate never-raises function; `probe()` is byte-unchanged (Compose healthcheck + `GET /health` depend on it).

- **Audit read-only:** `ingest audit` calls `sweep.audit_gaps` with no adapter/writer — same `GAP_SQL` as sweep but read-only, no exchange calls, no writes (D-08).

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Cross-join universe enumeration with empty instruments produced 1 row per exchange×timeframe**
- **Found during:** Test `test_ingest_health_empty_universe_exits_nonzero`
- **Issue:** `unnest(ARRAY[''])` creates array with one empty string, cross-joining produces rows with empty instrument
- **Fix:** `_build_ingest_health_sql` and `_build_stream_health_sql` return `WHERE false` query when instruments list empty
- **Files modified:** `app/cli.py`, `app/healthstreams.py`
- **Commit:** `c633ab6`

**2. [Rule 1 - Bug] `_ingest_health`/`_ingest_audit` used dev DSN instead of test DSN in integration tests**
- **Found during:** Test runs showed data from dev database
- **Issue:** Functions created their own engine via `app_engine()` instead of accepting injected engine
- **Fix:** Added optional `engine` parameter to both functions; tests pass `app_engine` fixture
- **Files modified:** `app/cli.py`, `tests/integration/test_health_streams.py`, `tests/integration/test_audit.py`
- **Commit:** `c633ab6`

**3. [Rule 2 - Missing critical functionality] `healthstreams.py` had same cross-join bug for empty universe**
- **Found during:** Fixing #1
- **Issue:** Same `unnest(ARRAY[%(instruments)s])` pattern in `STREAM_HEALTH_SQL`
- **Fix:** Applied same `WHERE false` fix to `_build_stream_health_sql`
- **Files modified:** `app/healthstreams.py`
- **Commit:** `c633ab6`

## Issues Encountered

- **Test database isolation:** The `_db_isolation` fixture correctly truncates tables before each test, but the CLI functions initially used dev DSN. Fixed by injecting test engine.

- **Empty universe edge case:** The universe cross-join with empty instruments produced malformed rows. Fixed with `WHERE false` query.

- **ALERTS_ENABLED cache:** `get_settings()` is LRU-cached; tests modifying `ALERTS_ENABLED` env var must call `get_settings.cache_clear()`.

## User Setup Required

None — no external service configuration required. `ALERTS_ENABLED=false` by default (local dev); VPS must set `ALERTS_ENABLED=true` with valid Telegram credentials for alerts to fire.

## Next Phase Readiness

- Ready for plan 03-08 (Telegram alert delivery): `ingest health` provides the read path; `Settings.alerts_enabled` + secrets provide the config.
- Ready for plan 03-09 (worker wiring): `ingest audit` can be scheduled as daily APScheduler job; `read_stream_heartbeat` available for worker health reporting.
- `config/` byte-identical (`git status --porcelain config/` empty).
- Verification: `pytest tests/unit -q` → 318 passed; `pytest tests/integration -q` → 81 passed; `ruff check app/cli.py app/healthcheck.py tests/integration/test_health_streams.py tests/integration/test_audit.py` → clean.

## Self-Check

- `app/cli.py` — FOUND
- `app/healthcheck.py` — FOUND
- `app/healthstreams.py` — FOUND
- `tests/integration/test_health_streams.py` — FOUND
- `tests/integration/test_audit.py` — FOUND
- Commit `c633ab6` — FOUND
- `pytest tests/integration/test_health_streams.py tests/integration/test_audit.py -q` → 16 passed
- `pytest tests/unit -q` → 318 passed
- `pytest tests/integration -q` → 81 passed
- `git status --porcelain config/` → empty
- `ruff check app/cli.py app/healthcheck.py tests/integration/test_health_streams.py tests/integration/test_audit.py` → clean

---

*Phase: 03-live-streaming-gap-repair-health-alerts*
*Completed: 2026-12-17*