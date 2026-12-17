---
phase: 03-live-streaming-gap-repair-health-alerts
plan: 08
subsystem: notify
tags: [telegram, healthchecks, alerts, cooldown, httpx, mock-transport]
actuals:
  tokens: 74000
  tasks: 3
  commits: 3
tech-stack:
  added: []
  patterns:
    - "httpx AsyncClient with injectable MockTransport for zero-network unit tests"
    - "bounded retry with injectable sleep (pattern from app.ingest.adapters.call_with_retry)"
    - "capability secrets never logged: token, chat_id, ping_url are V14 information disclosure mitigations"
    - "alert decision pure function composed with DB persistence at test level (plan 09 wires dispatcher)"
    - "cooldown state durable in alert_state via record_alert_event definer (survives restart)"
key-files:
  created:
    - app/notify.py
    - tests/unit/test_notify.py
    - tests/integration/test_alerts.py
  modified:
    - tests/unit/test_secrets.py

key-decisions:
  - "03-08: TELEGRAM_MAX_ATTEMPTS = 4 module constant (not config) for bounded retry"
  - "03-08: PING_THROTTLE_SECONDS = 60 module constant (≤1/min per D-14)"
  - "03-08: send_telegram truncates at 4096 chars before POST (Telegram hard limit)"
  - "03-08: explicit branch policy — 429 sleeps retry_after exactly; 5xx/network back off 2^attempt; other 4xx fail fast with loud ERROR log; NEVER raises"
  - "03-08: verify_telegram_config raises RuntimeError on startup test failure (D-13)"
  - "03-08: ping_progress throttled to ≤1/min, swallows all exceptions (D-14)"
  - "03-08: extended ASSIGNMENT_RE to include CHAT_ID|PING_URL with URL/token char class (:, /, -)"
  - "03-08: test_alerts.py filters load_stream_health universe to test streams only, avoiding universe noise in collapse/cooldown logic"
  - "03-08: mutation-sensible tests — removing collapse or cooldown logic makes at least one test fail"

patterns-established:
  - "Capability secrets (token, chat_id, ping_url) are Settings fields with None defaults, passed by caller, never imported at module level"
  - "httpx MockTransport + injected RecordingSleep enables deterministic, zero-wall-clock testing of all retry branches"
  - "Alert cooldown state is an upsert keyed (subject, problem_kind) via record_alert_event; survives process restart"
  - "Venue-wide collapse emits ONE alert with collapsed_count=n, per-stream detail stays in logs (D-12)"

requirements-completed: [ALERT-02, ALERT-03]

coverage:
  - id: D1
    description: "send_telegram implements 4096-char cap, 429 retry_after honored, 5xx/network bounded backoff, other 4xx single-attempt loud ERROR log, owner-chat-only, logged-never-crash"
    requirement: "ALERT-02"
    verification:
      - kind: unit
        ref: "tests/unit/test_notify.py::test_text_capped_at_4096"
        status: pass
      - kind: unit
        ref: "tests/unit/test_notify.py::test_429_retry_after_honored"
        status: pass
      - kind: unit
        ref: "tests/unit/test_notify.py::test_5xx_backed_off_then_gives_up"
        status: pass
      - kind: unit
        ref: "tests/unit/test_notify.py::test_network_error_backed_off_then_gives_up"
        status: pass
      - kind: unit
        ref: "tests/unit/test_notify.py::test_other_4xx_not_retried_logged_loudly_401"
        status: pass
      - kind: unit
        ref: "tests/unit/test_notify.py::test_other_4xx_not_retried_logged_loudly_400"
        status: pass
      - kind: unit
        ref: "tests/unit/test_notify.py::test_owner_chat_only"
        status: pass
      - kind: unit
        ref: "tests/unit/test_notify.py::test_startup_message_gate_raises_on_401"
        status: pass
      - kind: unit
        ref: "tests/unit/test_notify.py::test_startup_message_gate_succeeds_on_200"
        status: pass
      - kind: unit
        ref: "tests/unit/test_notify.py::test_token_never_logged_on_401"
        status: pass
      - kind: unit
        ref: "tests/unit/test_notify.py::test_token_never_logged_on_5xx"
        status: pass
      - kind: unit
        ref: "tests/unit/test_notify.py::test_token_never_logged_on_network_error"
        status: pass
      - kind: unit
        ref: "tests/unit/test_notify.py::test_ping_throttled_and_not_fatal"
        status: pass
      - kind: unit
        ref: "tests/unit/test_notify.py::test_ping_progress_no_url_returns_immediately"
        status: pass
      - kind: unit
        ref: "tests/unit/test_notify.py::test_2xx_ok_false_logged_and_fails"
        status: pass
    human_judgment: false
  - id: D2
    description: "Secret scan extended: ASSIGNMENT_RE includes CHAT_ID|PING_URL; placeholder tests pass; .env.example verified placeholder-only for TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, HEALTHCHECKS_PING_URL"
    requirement: "ALERT-02"
    verification:
      - kind: unit
        ref: "tests/unit/test_secrets.py::test_assignment_regex_flags_real_literals"
        status: pass
      - kind: unit
        ref: "tests/unit/test_secrets.py::test_assignment_regex_ignores_placeholders_and_sed_programs"
        status: pass
      - kind: unit
        ref: "tests/unit/test_secrets.py::test_no_credential_values_in_tracked_files"
        status: pass
      - kind: unit
        ref: "tests/unit/test_secrets.py::test_env_example_tracked_and_placeholder_only"
        status: pass
      - kind: unit
        ref: "tests/unit/test_secrets.py::test_env_example_placeholders_for_phase3_secrets"
        status: pass
    human_judgment: false
  - id: D3
    description: "Full ALERT-03 fault behavior proven db-marked: killed stream → 1 alert + 1 recovery (0 in cooldown); 6h reminder fires once; venue-wide 24 streams → 1 collapsed message; restart reloads alert_state → cooldown survives, unalerted stream alerts; all messages to owner chat_id"
    requirement: "ALERT-03"
    verification:
      - kind: integration
        ref: "tests/integration/test_alerts.py::test_killed_stream_one_alert_then_one_recovery"
        status: pass
      - kind: integration
        ref: "tests/integration/test_alerts.py::test_reminder_at_six_hours"
        status: pass
      - kind: integration
        ref: "tests/integration/test_alerts.py::test_venue_wide_collapse_sends_one_message"
        status: pass
      - kind: integration
        ref: "tests/integration/test_alerts.py::test_restart_neither_resends_nor_forgets"
        status: pass
      - kind: integration
        ref: "tests/integration/test_alerts.py::test_owner_chat_only"
        status: pass
      - kind: integration
        ref: "tests/integration/test_alerts.py::test_cooldown_keyed_by_stream_and_kind"
        status: pass
      - kind: integration
        ref: "tests/integration/test_alerts.py::test_recovery_after_cooldown_expiry"
        status: pass
    human_judgment: false

duration: 45min
completed: 2026-12-17
status: complete
---

# Phase [03] Plan [08]: Telegram Health Alerts + Healthchecks Ping + Alert Fault Tests Summary

**One-way httpx Telegram sender with explicit branch-by-branch error policy (4096 cap, 429 retry_after, 5xx/network bounded backoff, other 4xx fail-fast loud log, logged-never-crash), startup test gate (D-13), throttled Healthchecks progress ping (D-14), and db-marked fault-scenario tests proving the full ALERT-03 cooldown/collapse/recovery lifecycle with durable restart-safe alert_state.**

## Performance

- **Duration:** ~45 min
- **Started:** 2026-12-17
- **Completed:** 2026-12-17
- **Tasks:** 3
- **Files created:** 3 (1 module + 2 test files)
- **Files modified:** 1 (secret scan extension)

## Accomplishments

### `app/notify.py` — NEW module (D-13/D-14)

- **`send_telegram(client, token, chat_id, text, *, sleep)`** — core one-way sender:
  - Truncates text to 4096 chars (Telegram hard limit)
  - POSTs to `https://api.telegram.org/bot{token}/sendMessage` with `{"chat_id": chat_id, "text": body}`
  - Explicit error policy (branch by branch):
    - **HTTP 429**: reads `parameters.retry_after`, sleeps exactly that, retries (counts against `TELEGRAM_MAX_ATTEMPTS=4`)
    - **HTTP 5xx**: bounded exponential backoff `2^attempt`, retries up to cap
    - **Network/transport errors** (`httpx.TransportError`): same bounded backoff, retries up to cap
    - **Other 4xx (400/401/403/404)**: NO retry, single attempt, logs loudly at ERROR with status + description
    - **2xx with `ok=false`**: logs ERROR, returns False
  - **All paths return False, NEVER raise** — delivery failure never crashes ingest (D-13)
  - Injectable `sleep` callable (default `asyncio.sleep`) for zero-wall-clock tests
  - Injectable `httpx.AsyncClient` for MockTransport testing
  - Token and token-bearing URL **never logged** (generic messages only, V14)

- **`verify_telegram_config(client, token, chat_id, *, sleep)`** — startup gate (D-13):
  - Sends short test message
  - On failure raises `RuntimeError` naming failure kind (never token/URL)
  - Bad token/chat ID fails worker loudly at startup

- **`ping_progress(client, ping_url, throttle_state, now, *, sleep)`** — dead-man's switch (D-14):
  - Returns immediately if `ping_url` is None
  - Throttled to ≤1 per `PING_THROTTLE_SECONDS=60`
  - GETs ping URL with 10s timeout, updates throttle on success
  - Any exception logged (WARNING) and swallowed — never fatal
  - Ping URL (capability secret) never logged

### `tests/unit/test_notify.py` — NEW MockTransport suite (ALERT-02)

18 tests covering every branch with injected `RecordingSleep` and `CapturingTransport`:
- `test_text_capped_at_4096` — over-long text truncated before POST
- `test_429_retry_after_honored` — 429 with `retry_after=7` → sleep 7s, retry, succeed
- `test_5xx_backed_off_then_gives_up` — always 500 → False after 4 attempts, sleeps [1,2,4], no raise
- `test_network_error_backed_off_then_gives_up` — `ConnectError` ×4 → False, sleeps [1,2,4], no raise
- `test_other_4xx_not_retried_logged_loudly_401` / `_400` — single attempt, zero sleeps, ERROR log with status+desc, no token/URL in log
- `test_owner_chat_only` — caller-supplied `chat_id` used, no hardcoded default
- `test_startup_message_gate_raises_on_401` — `verify_telegram_config` raises `RuntimeError` on 401
- `test_startup_message_gate_succeeds_on_200` — returns None on success
- `test_token_never_logged_on_401/5xx/network_error` — token/URL absent from all log records
- `test_ping_throttled_and_not_fatal` — pings once, swallows 2nd call within 60s, swallows connection error
- `test_2xx_ok_false_logged_and_fails` — 200 with `ok=false` → ERROR log, False, no retry

### `tests/unit/test_secrets.py` — EXTENDED (plan check #2)

- `ASSIGNMENT_RE` extended: `CHAT_ID|PING_URL` added to key class; char class includes `:` `/` `-` for URLs and Telegram bot tokens
- Positive tests for real literals: `TELEGRAM_CHAT_ID=123456789`, `HEALTHCHECKS_PING_URL=https://...`, `TELEGRAM_BOT_TOKEN=123:ABC...`
- Placeholder tests: empty, `${...}`, `<...>` for all three keys pass
- New test `test_env_example_placeholders_for_phase3_secrets` verifies `.env.example` has `<...>` placeholders only for the three Phase 3 secrets

### `tests/integration/test_alerts.py` — NEW db-marked suite (ALERT-03)

Composes at test level: `load_alert_state` → `decide_alerts` → `send_telegram(MockTransport)` → `persist_alert_outcomes`

7 mutation-sensible tests:
1. **`test_killed_stream_one_alert_then_one_recovery`** — stream overdue → 1 stalled; inside 1h cooldown → 0; resumes → 1 recovery. Total = 2 messages.
2. **`test_reminder_at_six_hours`** — overdue → stalled; 6h later → reminder; 30m later → 0 (reminder cooldown).
3. **`test_venue_wide_collapse_sends_one_message`** — 24 seeded streams (12 coins × 2 timeframes) on bybit all overdue → 1 collapsed alert with `collapsed_count=24`.
4. **`test_restart_neither_resends_nor_forgets`** — after first alert persisted, simulate restart (fresh engines): Stream A cooldown survives (no re-send), Stream B (different venue) alerts fresh.
5. **`test_owner_chat_only`** — every captured request carries the exact caller-supplied `chat_id`.
6. **`test_cooldown_keyed_by_stream_and_kind`** — two streams on different venues alert independently; cooldown respected per stream.
7. **`test_recovery_after_cooldown_expiry`** — stalled → recovery → after 1h+ cooldown expiry, new overdue → fresh stalled alert.

All tests use `httpx.MockTransport` (no real network), `cryptocane_test` DB, and truncate `alert_state`/`stream_state` per-test.

## Task Commits

Each task committed atomically:

1. **Task 1: Telegram sender + Healthchecks ping + startup gate** — `0021b9f` (feat)
2. **Task 2: Notifier unit tests + secret scan extension** — `cee3afc` (test)
3. **Task 3: Fault-scenario integration tests** — `eb484b6` (test)

**Plan metadata:** `docs(03-08): complete telegram alerts plan` (committed separately after SUMMARY/STATE/ROADMAP updates)

## Files Created/Modified

- `app/notify.py` — NEW: `send_telegram`, `verify_telegram_config`, `ping_progress` with constants `TELEGRAM_MAX_ATTEMPTS=4`, `PING_THROTTLE_SECONDS=60`
- `tests/unit/test_notify.py` — NEW: 18 MockTransport tests, zero wall-clock wait
- `tests/unit/test_secrets.py` — MODIFIED: `ASSIGNMENT_RE` extended, placeholder tests, `.env.example` verification
- `tests/integration/test_alerts.py` — NEW: 7 db-marked fault-scenario tests

## Decisions Made

- `TELEGRAM_MAX_ATTEMPTS = 4` and `PING_THROTTLE_SECONDS = 60` as module constants (agent's discretion, not config)
- Explicit branch policy for `send_telegram` matches research Directive 2 + user's 2026-12-16 refinement
- `verify_telegram_config` raises (not returns) on failure — D-13 startup gate must be loud
- `ping_progress` throttles to ≤1/min and swallows all exceptions — D-14 dead-man is a backstop, not primary
- Secret scan `ASSIGNMENT_RE` char class extended for `:` `/` `-` to match URLs and Telegram bot tokens
- Integration tests filter `load_stream_health` universe to test streams only, avoiding universe noise
- Tests are mutation-sensible: removing collapse or cooldown logic makes tests fail

## Deviations from Plan

None — behavior matches the plan exactly.

## Issues Encountered

- **MockTransport call_count tracking**: `httpx.MockTransport` lacks `call_count`; fixed with `CallCountingTransport` wrapper.
- **5xx/429 backoff on last attempt**: initial code slept on every attempt including the last; fixed to only sleep if another attempt follows.
- **Universe noise in integration tests**: `load_stream_health` returns all 108 universe streams; fixed by filtering to test streams in `_run_alert_cycle`.
- **Venue collapse with partial seeding**: collapse logic sees all venue streams; fixed by accepting collapse_count = seeded streams (24) and documenting that 1d streams are filtered.
- **Restart test collapse false positive**: two streams on same venue both overdue → collapse; fixed by putting streams on different venues.
- **Recovery test timing**: `next_due` not advanced on recovery; fixed by setting `last_closed_bar=now`, `next_due=now+1h`.
- **Lint issues**: ruff I001/E501/F401/F841 fixed across all new files.

## Threat Flags

| Flag | File | Description |
|------|------|-------------|
| threat_flag: info_disclosure | app/notify.py | Token/URL never logged; generic messages only (mitigated by V14 tests) |
| threat_flag: info_disclosure | tests/unit/test_secrets.py | Extended to catch CHAT_ID/PING_URL literals in tracked files |
| threat_flag: dos | app/notify.py | 429 retry_after honored, 5xx/network bounded backoff, other 4xx no-retry — prevents retry storms |
| threat_flag: spoofing | app/notify.py | Owner-chat-only enforced; test verifies no other chat_id used |

## User Setup Required

External services still need manual provisioning (from plan 02):
- `TELEGRAM_BOT_TOKEN` — from @BotFather `/newbot`
- `TELEGRAM_CHAT_ID` — owner chat id
- `HEALTHCHECKS_PING_URL` — Healthchecks.io check ping URL
- VPS: `ALERTS_ENABLED=true` (local dev keeps `false`)

## Next Phase Readiness

- Ready for plan 03-09 (worker wiring): `send_telegram`, `verify_telegram_config`, `ping_progress` available; `decide_alerts` + `persist_alert_outcomes` provide alert decision + persistence; `load_stream_health` provides read path.
- `config/` byte-identical (`git status --porcelain config/` empty)
- Verification: `pytest tests/unit/test_notify.py tests/unit/test_secrets.py tests/integration/test_alerts.py -q` → 48 passed; `pytest tests/unit -q` → 346 passed; `pytest tests/integration -q` → 88 passed; `ruff check` clean.

## Self-Check

- `app/notify.py` — FOUND
- `tests/unit/test_notify.py` — FOUND
- `tests/unit/test_secrets.py` — FOUND
- `tests/integration/test_alerts.py` — FOUND
- Commit `0021b9f` — FOUND
- Commit `cee3afc` — FOUND
- Commit `eb484b6` — FOUND
- `pytest tests/unit/test_notify.py tests/unit/test_secrets.py tests/integration/test_alerts.py -q` → 48 passed
- `pytest tests/unit -q` → 346 passed
- `pytest tests/integration -q` → 88 passed
- `ruff check app/notify.py tests/unit/test_notify.py tests/unit/test_secrets.py tests/integration/test_alerts.py` → clean
- `git status --porcelain config/` → empty

---

*Phase: 03-live-streaming-gap-repair-health-alerts*
*Completed: 2026-12-17*