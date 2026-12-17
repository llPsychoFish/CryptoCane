---
phase: 03-live-streaming-gap-repair-health-alerts
plan: 09
completed_at: "2026-12-17T19:30:00.000Z"
duration_minutes: 65
tasks_completed: 5
---

# Plan 03-09 Complete — Live Workers + Compose Topology + Fake-Telegram E2E

## What was built

**Code artifacts:**

1. **`app/workers/ingest.py`** — Poller host (commit 242a66b):
   - Three venue asyncio tasks over `asyncio.to_thread` (Binance, Bybit, OKX)
   - Due-boundary + jitter schedule (`poller.poll_tick` + `poller.poll_delay_seconds`)
   - ≤200-bar catch-up (`poller.plan_catch_up_since`)
   - `heartbeat_stream` on every stored bar progress
   - `ping_progress` (progress-only dead-man, throttled ≤1/min)
   - `fetch_time` skew check (`SKEW_WARN_SECONDS=5`, `SKEW_HALT_SECONDS=60` from `fetch_time` delta vs local clock)
   - `enforce_alert_startup(settings, ...)` ALERTS_ENABLED gate:
     - `ALERTS_ENABLED=true` → requires non-blank `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` + `verify_telegram_config` test message succeeds, or **refuses to start** (non-zero exit)
     - `ALERTS_ENABLED=false` → logs `alerts DISABLED` and starts without contacting Telegram
   - D-22 delisting safety (`ccxt.BadSymbol` → mark stream inactive, skip)
   - Phase-1 signal/stop/config-exit-2 shell KEPT

2. **`app/workers/jobs.py`** — APScheduler host (commit 3959def):
   - `pg_try_advisory_lock(SCHEDULER_LOCK_KEY)` on dedicated connection held for process lifetime
   - `AsyncIOScheduler(timezone=utc)` with `misfire_grace_time=90s`, `coalesce=True`, `max_instances=1`
   - Jobs registered with `replace_existing=True`:
     - `gap_sweep` every 5 minutes (ordered: `find_gaps` → `classify` → `repair_gaps` → alert cycle)
     - `news_poll` every ≥15 minutes (`news.run_news_poll`)
     - `daily_audit` once/day at `DAILY_AUDIT_HOUR` (`sweep.audit_gaps`, read-only)
     - `heartbeat` ~hourly (dead-man `ping_progress` tied to real progress)
   - Testable `run_alert_cycle` gated by `ALERTS_ENABLED`:
     - `false` → logs `alerts DISABLED`, sends nothing
     - `true` → `load_alert_state` → `decide_alerts` → `notify.send_telegram` → `persist_alert_outcomes`; failed send never crashes cycle
   - Phase-1 shell KEPT + config gate and `enforce_alert_startup` mirrored

3. **`docker-compose.yml`** (commit ac451f5):
   - `jobs` service: `INGEST_DATABASE_URL` (ingest role), `ALERTS_ENABLED`, `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`/`HEALTHCHECKS_PING_URL`, `restart: unless-stopped`
   - `ingest` service: `ALERTS_ENABLED`, `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`/`HEALTHCHECKS_PING_URL`, `restart: unless-stopped`
   - No service receives owner DSN; `candles` privileges untouched

4. **`docs/phase3-ops-notes.md`** (commit bd0c697) — Operator-facing ops guide:
   - D-04 VPS NTP assumption with `timedatectl show` / `chronyc tracking` verification commands
   - Shipped `SKEW_WARN_SECONDS`/`SKEW_HALT_SECONDS` skew check + 2-bar close backstop
   - Explicit `ALERTS_ENABLED` arming contract (true requires valid Telegram config or refuses start; false logs `alerts DISABLED`)
   - Go-live ops summary: two workers + restart policy, one advisory lock, three `.env`-only secrets, read-only `ingest health` / `ingest audit`

5. **Tests** (commit 5a5c8e2):
   - `tests/unit/test_ingest_alerts_gate.py` — proves both ALERTS_ENABLED branches:
     - `true` + missing/blank token/chat → raises `RuntimeError`, zero Telegram requests
     - `true` + valid config + fake Telegram 401 → raises
     - `true` + valid config + fake Telegram 200 → returns None, sends test message
     - `false` → returns without raising, zero Telegram requests, logs `alerts DISABLED`
   - `tests/integration/test_worker_fault_e2e.py` — Fake-Telegram E2E:
     - Killed stream → exactly ONE alert → exactly ONE recovery (2 total captured messages)
     - Cooldown suppresses repeat within 1h
     - 6h reminder fires once
     - Venue-wide 24 streams → ONE collapsed alert (D-12)
     - `ALERTS_ENABLED=false` → zero Telegram requests, logs `alerts DISABLED`
     - Restart reloads `alert_state` → cooldown survives, unalerted stream alerts
     - Uses mock transport + injected `RecordingSleep`; no real network, real DB roles

## Checkpoint reached (blocking-human)

**Task 5: Operator provisioning checkpoint** — requires human action:
- `.env` must hold `ALERTS_ENABLED=true` and the three real values (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `HEALTHCHECKS_PING_URL`) before go-live
- Both workers must start with a successful test message
- This is an operator-only provisioning step; no code change, no tracked-file change
- Timed before the live soak / `/gsd-verify-work`

For local development, `ALERTS_ENABLED=false` is used (the default in `.env.example`); the VPS must set `true` with real credentials.

## Verification

- `pytest tests/unit/test_ingest_alerts_gate.py tests/integration/test_worker_fault_e2e.py -q` → **14 passed**
- `pytest tests/unit -q` → **356 passed**
- `pytest tests/integration -q` → **92 passed**
- `ruff check app/workers/ingest.py app/workers/jobs.py tests/unit/test_ingest_alerts_gate.py tests/integration/test_worker_fault_e2e.py` → **clean**
- `config/` byte-identical (`git status --porcelain config/` empty)
- Pre-existing untracked `.planning/research/.cache/` left untouched

## Requirements completed

- **DATA-07** (live closed candles) — via poller host
- **DATA-08** (repair gaps) — via gap_sweep job
- **DATA-09** (health/heartbeat) — via `heartbeat_stream` + `ingest health` CLI
- **ALERT-02** (Telegram health alerts) — via `notify.send_telegram` + startup gate
- **ALERT-03** (dedupe/cooldown) — via `decide_alerts` + `persist_alert_outcomes`
- **OPS-03** (headlines) — via `news_poll` job
- **D-13/D-14/D-16/D-17/D-18/D-19/D-22** — all addressed

## Commits

- `242a66b` feat(03-09): implement ingest poller host with ALERTS_ENABLED gate
- `3959def` feat(03-09): implement jobs scheduler host with advisory lock and alert cycle
- `ac451f5` feat(03-09): wire compose with jobs ingest DSN, ALERTS_ENABLED, Telegram/HC env, restart policy
- `bd0c697` feat(03-09): add phase3-ops-notes.md with D-04 NTP assumption, ALERTS_ENABLED contract, go-live summary
- `5a5c8e2` feat(03-09): implement ingest + jobs workers with ALERTS_ENABLED gate, fake-Telegram E2E tests

## Next steps

1. **Operator provisioning** (blocking-human): provision `.env` on VPS with `ALERTS_ENABLED=true` + real Telegram/HC secrets; verify both workers start and send test message
2. **24–48h live soak**: run ingest on laptop, verify bars arrive on time, no duplicates, alerts fire only when expected, deliberate kill detected; paste observations
3. **Phase verification**: `/gsd-verify-work 03` after soak observations