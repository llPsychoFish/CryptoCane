---
phase: 03-live-streaming-gap-repair-health-alerts
plan: 02
subsystem: config-deps
tags: [apscheduler, feedparser, httpx, pydantic-settings, env-secrets, alerts-enabled, uv-lock]

# Dependency graph
requires:
  - phase: 01-03
    provides: "app/config.py Settings (pydantic-settings, env_file=.env, extra=ignore) and the secret-hygiene gate tests/unit/test_secrets.py"
  - phase: 02-01
    provides: "uv.lock exact-pin + >=14-day package quarantine convention (ccxt==4.5.94)"
provides:
  - "pyproject.toml [project].dependencies: APScheduler==3.11.3, feedparser==6.0.14, httpx==0.29.0 (httpx promoted from dev group); uv.lock pins tzlocal 5.4.5 and feedparser-sgmllib 2.1.0"
  - "Settings.telegram_bot_token / telegram_chat_id / healthchecks_ping_url (optional str|None, default None) plus alerts_enabled: bool = False from ALERTS_ENABLED (never inferred from token presence)"
  - ".env.example: placeholder-only TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID / HEALTHCHECKS_PING_URL plus ALERTS_ENABLED=false (comment: VPS must set true)"
affects: [phase-03-live-streaming-gap-repair-health-alerts, notifier, alerts-gate, ingest-health]

actuals:
  tokens: 1124
  tasks: 2
  commits: 3

tech-stack:
  added:
    - "APScheduler==3.11.3 (3.x line, UTC scheduler; depends on tzlocal, not pytz)"
    - "feedparser==6.0.14 (RSS headlines; depends on feedparser-sgmllib)"
    - "httpx==0.29.0 (promoted from dev group to main dependency)"
  patterns:
    - "exact-pinned main dependencies in pyproject.toml with transitives locked in uv.lock (committed)"
    - "env-only capability secrets in Settings with None defaults; explicit boolean arming switch (alerts_enabled) never inferred from a token's presence"
    - ".env.example carries angle-bracket placeholders only plus ALERTS_ENABLED=false"

key-files:
  created: []
  modified:
    - pyproject.toml
    - uv.lock
    - app/config.py
    - .env.example

key-decisions:
  - "03-02: human package-legitimacy gate APPROVED by the user for APScheduler==3.11.3, feedparser==6.0.14 and httpx==0.29.0 (checkpoint:human-verify gate=blocking-human resolved in-session; recorded here per user instruction)"
  - "03-02: uv normalizes distribution names to lowercase in pyproject.toml; the spec was written back as 'APScheduler==3.11.3' to match the plan's acceptance text and uv lock --check stays clean"
  - "03-02: uv.lock committed; only 4 new package entries (apscheduler 3.11.3, feedparser 6.0.14, feedparser-sgmllib 2.1.0, tzlocal 5.4.5), no unrelated pin moved (ccxt==4.5.94, pandas>=3.1.2, pytest/pytest-asyncio/ruff unchanged)"
  - "03-02: transitive age re-verified against PyPI JSON on 2026-12-17: APScheduler 171d, feedparser 139d, feedparser-sgmllib 136d, tzlocal 55d — all >=14 days; httpx 0.29.0 already locked (upload 2026-11-26, 21d)"
  - "03-02: ALERT-02 is NOT marked complete here — this plan only adds the env/config surface; the Telegram health sender lands in plan 08 (which also lists ALERT-02), so requirement completion waits for the code that actually delivers the alert"

patterns-established:
  - "Pattern: capability secrets are Settings fields with None defaults and are never given defaults; .env.example shows <...> placeholders only"
  - "Pattern: ALERTS_ENABLED is a deliberate boolean switch (default False) so a missing token can never silently disarm alerting"

requirements-completed: []

coverage:
  - id: D1
    description: "APScheduler==3.11.3, feedparser==6.0.14 and httpx==0.29.0 installed as exact-pinned main dependencies; httpx no longer a bare dev entry; tzlocal (not pytz) is APScheduler's timezone dep"
    requirement: "ALERT-02"
    verification:
      - kind: unit
        ref: "uv run python -c \"import apscheduler, feedparser, httpx\" (imports-ok 3.11.3 6.0.14 0.29.0)"
        status: pass
      - kind: unit
        ref: "uv lock --check (clean) + git diff uv.lock scoped to 4 new packages"
        status: pass
    human_judgment: true
    rationale: "Package legitimacy was a blocking-human gate; the user approved all three pins in-session (recorded above) because the gate flagged SUS (unknown-downloads) and only a human can accept that residual"
  - id: D2
    description: "Settings exposes telegram_bot_token / telegram_chat_id / healthchecks_ping_url defaulting to None and alerts_enabled defaulting to False, loading from env; extra=ignore preserved"
    verification:
      - kind: unit
        ref: "uv run python -c Settings() defaults + Settings(alerts_enabled=True) + env-load check (ALERTS_ENABLED=true/false) — settings-ok"
        status: pass
    human_judgment: false
  - id: D3
    description: ".env.example adds placeholder-only TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID / HEALTHCHECKS_PING_URL plus ALERTS_ENABLED=false with the VPS-must-set-true comment; secret scan clean; .env gitignored; config/ untouched"
    verification:
      - kind: unit
        ref: "tests/unit/test_secrets.py -q (13 passed)"
        status: pass
      - kind: unit
        ref: "git check-ignore .env (exit 0); git status --porcelain config/ (empty)"
        status: pass
    human_judgment: false

metrics:
  duration: 24min
  completed: 2026-12-17
  status: complete
---

# Phase 3 Plan 02: Live Streaming, Gap Repair & Health Alerts — Dependencies & Alert Config Summary

**APScheduler==3.11.3, feedparser==6.0.14 and httpx==0.29.0 exact-pinned as main dependencies with a committed lockfile, plus env-only Telegram/Healthchecks secrets and an explicit `ALERTS_ENABLED` switch in Settings and `.env.example`.**

## Performance

- **Duration:** ~24 min
- **Started:** 2026-12-17 (session start)
- **Completed:** 2026-12-17
- **Tasks:** 2 code tasks (+ 1 human-verify checkpoint approved)
- **Files modified:** 4 (`pyproject.toml`, `uv.lock`, `app/config.py`, `.env.example`)

## Accomplishments

- Honored the blocking package-legitimacy checkpoint: user explicitly APPROVED all three exact pins (`APScheduler==3.11.3`, `feedparser==6.0.14`, `httpx==0.29.0`), recorded in Decisions.
- Added the three exact pins to `[project].dependencies`, promoted `httpx` out of the dev group (removed the duplicate bare entry), and committed `uv.lock` — new locks are only `apscheduler 3.11.3`, `feedparser 6.0.14`, `feedparser-sgmllib 2.1.0`, `tzlocal 5.4.5`; no unrelated pin moved.
- Re-verified every newly added lock entry against the PyPI JSON API: ages 171 / 139 / 136 / 55 days — all ≥14 days old. `httpx==0.29.0` was already locked (upload 2026-11-26, 21 days).
- APScheduler depends on `tzlocal>=3.0` (no `pytz`); confirmed `pytz` absent and `tzlocal` present in the resolved venv.
- Added env-only capability-secret fields (`telegram_bot_token`, `telegram_chat_id`, `healthchecks_ping_url`, optional `str|None = None`) and `alerts_enabled: bool = False` (from `ALERTS_ENABLED`) to `Settings`; `extra="ignore"` preserved.
- Added placeholder-only entries to `.env.example` (`<from-@botfather>`, `<owner-chat-id>`, `<https://hc-ping.com/<check-uuid>>`) plus `ALERTS_ENABLED=false` with the VPS-must-set-true comment. No real secret tracked.

## Task Commits

Each task was committed atomically:

1. **Task 1: Package-legitimacy checkpoint (human-verify, blocking-human)** — approved in-session (no commit; gate precedes the edit)
2. **Task 2: Install exact-pinned dependencies; promote httpx to a main dependency** — `8ef7f1e` (feat)
3. **Task 3: Add env-only secret Settings fields + ALERTS_ENABLED + placeholder-only .env.example** — `13b0060` (feat)

**Plan metadata:** committed separately after SUMMARY.md/STATE.md/ROADMAP.md updates (docs: complete 03-02 plan).

## Files Created/Modified

- `pyproject.toml` — added `APScheduler==3.11.3`, `feedparser==6.0.14`, `httpx==0.29.0` to main dependencies; removed bare `httpx` from `[dependency-groups].dev`.
- `uv.lock` — committed; pins `apscheduler 3.11.3`, `feedparser 6.0.14`, `feedparser-sgmllib 2.1.0`, `tzlocal 5.4.5`; existing pins untouched.
- `app/config.py` — `Settings.telegram_bot_token`, `telegram_chat_id`, `healthchecks_ping_url` (`str | None = None`) and `alerts_enabled: bool = False`, with comments marking them env-only capability secrets / explicit switch.
- `.env.example` — "Phase 3 external services" section with three `<...>` placeholders and `ALERTS_ENABLED=false` (VPS must set true).

## Decisions Made

- **Checkpoint approval:** user explicitly approved `APScheduler==3.11.3`, `feedparser==6.0.14`, `httpx==0.29.0` (transitives `tzlocal`, `feedparser-sgmllib` verified via PyPI JSON: real repos, ages ≥14 days).
- **APScheduler stays on 3.x:** exact pin `==3.11.3`; no 4.x upgrade path.
- **uv.lock committed** so every dependency is pinned; `git diff uv.lock` scoped to the four new packages only.
- **Transitive age gate passed:** no new package <14 days old, so no stop-and-report was needed.
- **Name casing:** uv normalized `apscheduler` lowercase; restored the plan's `APScheduler==3.11.3` spelling in pyproject (uv lock --check clean).
- **ALERT-02 left pending:** this plan only adds config; the actual Telegram health delivery lands in plan 08 (which also lists ALERT-02). Not marking it complete avoids a false "user receives alerts" claim.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] Local venv lost the editable project install after `uv sync`**
- **Found during:** Task 3 verification (`uv run pytest tests/unit/test_secrets.py -q` → `ModuleNotFoundError: No module named 'app'`)
- **Issue:** `uv sync` uninstalled the pre-existing `cryptocane==0.1.0` editable install because `[tool.uv].package = false`; bare `pytest` console script then had no repo root on `sys.path`. `uv run python -m pytest` worked, so the tracked code was fine.
- **Fix:** restored local venv parity with `uv pip install -e . --no-deps` (no tracked-file change, no lock change); `uv run pytest` works again as before.
- **Files modified:** none tracked (`.venv` only).
- **Verification:** `uv run pytest tests/unit -q` → 271 passed; `uv run pytest tests/unit/test_secrets.py -q` → 13 passed.
- **Committed in:** n/a (environment-only)

---

**Total deviations:** 1 auto-fixed (1 blocking, local environment only)
**Impact on plan:** No tracked-file scope creep. The editable-install restoration keeps the documented `pytest` workflow working; if `uv sync` is run again later the same reinstall may be needed (a future pyproject `pythonpath = ["."]` or `package = true` change could remove the trap, left out of scope here).

## Issues Encountered

- **Audit tool availability:** `uv 0.12.1` has no `uv pip audit` subcommand and `pip-audit` is not installed (not added as a dev dependency). As a read-only substitute, the OSV batch API was queried for `APScheduler 3.11.3`, `feedparser 6.0.14`, `feedparser-sgmllib 2.1.0`, `tzlocal 5.4.5` and `httpx 0.29.0`: **0 known advisories** for each. No package install tool was downloaded to do this.
- **Pre-existing untracked file:** `.planning/research/.cache/` was untracked before this plan and left untouched.

## User Setup Required

**External services still need manual provisioning before alerts can fire (plans 08/09):**
- `TELEGRAM_BOT_TOKEN` — from @BotFather `/newbot`, real value only in gitignored `.env`.
- `TELEGRAM_CHAT_ID` — owner chat id, real value only in `.env`.
- `HEALTHCHECKS_PING_URL` — Healthchecks.io check ping URL, real value only in `.env`.
- On the VPS set `ALERTS_ENABLED=true` (local dev keeps `false`).

## Next Phase Readiness

- Ready for every later Phase 3 plan: scheduler (`apscheduler`), RSS (`feedparser`) and HTTP (`httpx`) are importable exact pins; `Settings` exposes the alert secrets and `alerts_enabled` switch.
- `config/` byte-identical (`git status --porcelain config/` empty); `.env` still gitignored; secret scan green.
- Requirement ALERT-02 remains pending until plan 08 delivers the Telegram sender.

---
*Phase: 03-live-streaming-gap-repair-health-alerts*
*Completed: 2026-12-17*

## Self-Check: PASSED

- Files verified present: `pyproject.toml`, `uv.lock`, `app/config.py`, `.env.example`, `03-02-SUMMARY.md`
- Commits verified: `8ef7f1e`, `13b0060`
- `uv lock --check` clean; `imports-ok`; `tests/unit/test_secrets.py` 13 passed; `git check-ignore .env` ok; `config/` clean
