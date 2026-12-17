# Phase 3 Operations Notes

This document captures the operational assumptions, checks, and go-live summary for Phase 3 (Live Streaming, Gap Repair & Health Alerts). It is written so an operator on a fresh VPS can act without opening any `.planning/` artifact.

---

## 1. Clock Discipline (D-04) — The Documented NTP Assumption

**The machine clock decides "closed".** The ingest worker wakes at `boundary + 60s` and treats a bar as closed only when `open_time + timeframe <= now` (local clock). A clock that is minutes off can reject good bars or admit a still-forming one.

### Assumption
The VPS image is expected to run `systemd-timesyncd` (or equivalent) and sync NTP **by default** — this is the standard state on Ubuntu/Debian VPS images. This is an **assumption about the VPS image**, not something measured on the eventual host.

### Verification Commands
Run these on the VPS before go-live to confirm NTP is synchronized:

```bash
# systemd-timesyncd (Ubuntu/Debian default)
timedatectl show
# Must report: NTPSynchronized=yes

# Or on chrony-based images
chronyc tracking
# Must show: "Reference ID" and "Stratum" indicating a valid sync source
```

### Implemented Skew Check (Layered Defense)
The ingest worker does **not** rely on the assumption alone. At startup and periodically (~every 5 minutes), it calls `fetch_time()` on each venue and compares the machine clock to the exchange server time:

| Constant | Value | Action |
|----------|-------|--------|
| `SKEW_WARN_SECONDS` | 5 s | Log WARNING when `\|local - exchange\| > 5s` |
| `SKEW_HALT_SECONDS` | 60 s | Refuse writes + raise one alert when `\|local - exchange\| > 60s` |

These constants are defined in `app/workers/ingest.py` and can be adjusted by editing the source.

### Clock-Independent Backstop
The **2-bar close confirmation** remains the ultimate guard: the presence of the newer forming bar (at `open_time + timeframe`) proves the exchange's own clock has passed the boundary, without trusting the local clock at all. This is implemented in `app/ingest/poller.py::select_closed_bar`.

### Failure Mode
A clock minutes fast can admit a still-forming bar before the exchange publishes it (the future-close drop compares against the same wrong clock). A clock minutes slow can reject good bars. The layered defense (NTP assumption → skew check → 2-bar confirmation) exists exactly for this reason.

---

## 2. Alert Channel Arming (`ALERTS_ENABLED`) and Secrets

### Explicit Switch
| Environment | `ALERTS_ENABLED` | Behavior |
|-------------|------------------|----------|
| Local development | `false` | Startup logs and `ingest health` print `alerts DISABLED (ALERTS_ENABLED=false)`; no Telegram contact |
| VPS / go-live | `true` | **Mandatory** — requires valid Telegram config (see below) |

### Contract When `ALERTS_ENABLED=true`
1. Both `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` must be **non-blank**.
2. A startup test message is sent via `notify.verify_telegram_config`.
3. **Missing/blank token or chat id → process refuses to start (non-zero exit).**
4. **Failed startup test → process refuses to start (non-zero exit).**
5. This ensures alerts can **never be silently off** — a misconfiguration fails loudly at startup.

### Contract When `ALERTS_ENABLED=false`
- Startup logs `alerts DISABLED (ALERTS_ENABLED=false)` at WARNING level.
- `ingest health` prints `alerts DISABLED (ALERTS_ENABLED=false)`.
- No Telegram contact is attempted.
- No alert messages are sent.

### Capability Secrets (Gitignored `.env` Only)
| Secret | Purpose | Notes |
|--------|---------|-------|
| `TELEGRAM_BOT_TOKEN` | Bot token from @BotFather | Never logged, never committed |
| `TELEGRAM_CHAT_ID` | Owner's chat id (from getUpdates) | Never logged, never committed |
| `HEALTHCHECKS_PING_URL` | Healthchecks.io ping UUID URL | Never logged, never committed |

**These values live ONLY in the gitignored `.env`** — never in `.env.example`, a commit, or a log.

### Delivery Failure Handling
- Telegram delivery failures (429 `retry_after`, 5xx/network bounded backoff, other 4xx fail-fast loud log) **never crash a worker**.
- A failed send is logged and the alert cycle continues.
- The cooldown is not consumed on a failed send — the alert will retry next cycle.

---

## 3. Go-Live Ops Summary

### Worker Services
| Service | Command | Restart Policy |
|---------|---------|----------------|
| `ingest` | `python -m app.workers.ingest` | `unless-stopped` |
| `jobs` | `python -m app.workers.jobs` | `unless-stopped` |

A crashed worker restarts automatically; the dead-man's switch catches long outages.

### Topology & Locking
- **One ingest container** with **one asyncio task per venue** (Binance, Bybit, OKX) — venue isolation ensures one exchange's rate-limit stall cannot block the others (D-16).
- **One jobs container** holding a **session-level Postgres advisory lock** (`pg_try_advisory_lock(SCHEDULER_LOCK_KEY)`) for the process lifetime — a restart overlap or second instance exits non-zero (D-17).
- The lock is held on a dedicated connection; a killed process drops the connection and the lock releases automatically.

### Secrets (Three `.env`-Only Capability Secrets + Arming Switch)
```
ALERTS_ENABLED=true          # Must be true on VPS
TELEGRAM_BOT_TOKEN=...       # From @BotFather /newbot
TELEGRAM_CHAT_ID=...         # Owner's chat id
HEALTHCHECKS_PING_URL=...    # From Healthchecks.io → add check → copy ping UUID URL
```

### Dead-Man's Switch
- **Healthchecks.io** (free tier: 20 checks, 100 log entries per job).
- Ping fires **only on real progress**: a closed candle stored or a clean sweep completed (D-14).
- Throttled ≤1/min via `PING_THROTTLE_SECONDS=60`.
- A stuck process must look stuck — no liveness ping.

### Read-Only Operator Surfaces
| Command | Purpose |
|---------|---------|
| `ingest health` | Reports newest closed candle time and age per stream, plus heartbeat row; reads DB only, never pokes the running worker. Prints `alerts ENABLED (ALERTS_ENABLED=true)` or `alerts DISABLED (ALERTS_ENABLED=false)`. |
| `ingest audit` | Read-only 2-year full-history audit (reports holes without repairing). |

Both commands use the app role (SELECT-only) and are safe to run anytime.

---

## Quick Verification Checklist (Post-Deploy)

1. **NTP sync**: `timedatectl show` → `NTPSynchronized=yes`
2. **Workers up**: `docker compose ps` → `ingest` and `jobs` show `Up` with `restart: unless-stopped`
3. **Startup logs**: `docker compose logs ingest jobs` — confirm:
   - No `alerts DISABLED` (if `ALERTS_ENABLED=true`)
   - Successful Telegram test message logged
   - `ingest health` prints `alerts ENABLED (ALERTS_ENABLED=true)`
4. **Dead-man ping**: Check Healthchecks.io dashboard — ping received within first minute
5. **Lock guard**: Try `docker compose run --rm jobs python -m app.workers.jobs` — second instance should exit non-zero with "scheduler lock held by another instance"

---

## What NOT to Change
- **No ROADMAP.md edits** — already corrected to REST polling in pre-execution docs commit.
- **No config/ files** — byte-identical, frozen.
- **No `.env.example` real values** — placeholders only, `ALERTS_ENABLED=false`.
- **No tracked secrets** — real values only in gitignored `.env`.