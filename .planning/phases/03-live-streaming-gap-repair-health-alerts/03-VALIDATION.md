---
phase: 3
slug: live-streaming-gap-repair-health-alerts
# status lifecycle: draft (seeded by plan-phase) → validated (set by validate-phase §6)
# audit-milestone §5.5 distinguishes NOT-VALIDATED (draft) from PARTIAL (validated + nyquist_compliant: false) (#2117)
status: draft
nyquist_compliant: false
wave_0_complete: false
created: 2026-12-16
---

# Phase 3 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest + pytest-asyncio (`asyncio_mode = "auto"`); `db` marker for live-Postgres tests |
| **Config file** | `pyproject.toml [tool.pytest.ini_options]` (lines 36-41) |
| **Quick run command** | `pytest tests/unit -q` |
| **Full suite command** | `pytest -q` (db-marked tests require Compose Postgres + `TEST_*` DSNs pointing at `cryptocane_test`; conftest aborts otherwise) |
| **Estimated runtime** | ~60–120 seconds (full suite with DB) |

---

## Sampling Rate

- **After every task commit:** Run `pytest tests/unit -q`
- **After every plan wave:** Run `pytest -q`
- **Before `/gsd-verify-work`:** Full suite must be green
- **Max feedback latency:** 120 seconds

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 03-01-01 | 01 | 1 | DATA-07, plan-check-4 | T-03-01b | Closed-bar selection: forming bar dropped, future-close dropped, successor-present confirmation; catch-up capped at 200 bars; per-pair jitter spreads the 00:00 UTC burst | unit | `pytest tests/unit/test_poller.py -q` | ❌ W0 | ⬜ pending |
| 03-01-02 | 01 | 1 | DATA-07, plan-check-1 | T-03-01 | Poll write goes through `upsert_closed` as ingest role; re-fetch changes no row; no new ingest privileges | integration | `pytest tests/integration/test_poller_write.py -q` | ❌ W0 | ⬜ pending |
| 03-02-01 | 02 | 1 | ALERT-02, plan-check-2, plan-check-5 | T-03-02b (leak) | Deps pinned exactly (`APScheduler==3.11.3`, `feedparser==6.0.14`, `httpx==0.29.0`, each ≥14 days old); token/chat-id/ping-URL plus explicit `alerts_enabled` (from `ALERTS_ENABLED`, default false) read only from Settings; `.env.example` placeholders + `ALERTS_ENABLED=false` only and the secret scan stays clean | unit | `pytest tests/unit/test_secrets.py -q` | ⚠️ extend existing | ⬜ pending |
| 03-03-01 | 03 | 1 | DATA-09, DATA-08, plan-check-1 | T-03-03 (privilege) | Privilege invariant: new tables take no direct DML for ingest/app; definer functions EXECUTE-only with pinned `search_path`; `upsert_closed` unchanged; `verify_roles.sql` passes; the headlines schema carries no score column | integration | `pytest tests/integration/test_guard.py -q` | ⚠️ extend existing | ⬜ pending |
| 03-04-01 | 04 | 2 | DATA-08 | T-03-02c | Gap SQL finds seeded holes; repair writes only holes through `upsert_closed`; venue-wide vs exchange-side classification; unrepairable slot not retried each cycle | integration | `pytest tests/integration/test_sweep.py -q` | ❌ W0 | ⬜ pending |
| 03-04-02 | 04 | 2 | DATA-08 | T-03-02b (interp) | No-interpolation: the hole survives when the exchange returns nothing for it | integration | `pytest tests/integration/test_sweep.py::test_hole_never_filled -q` | ❌ W0 | ⬜ pending |
| 03-04-03 | 04 | 2 | DATA-08 | T-03-02d | Clean sweep is a DB query only — a contiguous fixture leaves the adapter spy at zero exchange requests | integration | `pytest tests/integration/test_sweep.py::test_clean_sweep_is_db_only -q` | ❌ W0 | ⬜ pending |
| 03-05-01 | 05 | 2 | OPS-03, plan-check-6 | T-03-06c |  RSS parse of captured Bitcoin Magazine fixture → title/url/published_at; dedupe by URL hash; re-run inserts no duplicates; the schema has no score columns; a failing feed is logged, never fatal | unit + integration | `pytest tests/unit/test_news.py -q; pytest tests/integration/test_news_db.py -q` | ❌ W0 | ⬜ pending |
| 03-06-01 | 06 | 2 | DATA-09 | T-03-04b | Overdue rule: a stream is overdue 10 min after its expected boundary for 1h/4h/1d alike (pure function, fake clock); a quiet-but-healthy 1d stream is not flagged | unit | `pytest tests/unit/test_overdue.py -q` | ❌ W0 | ⬜ pending |
| 03-06-02 | 06 | 2 | ALERT-03, plan-check-3 | T-03-04 | Killed stream → exactly one alert; recovery → exactly one recovery message; repeat inside 1h cooldown → none; reminder at 6h; a venue-wide outage collapses to one message | unit | `pytest tests/unit/test_alert_collapse.py -q` | ❌ W0 | ⬜ pending |
| 03-07-01 | 07 | 3 | DATA-09 | T-03-07 | `ingest health` output: newest closed candle + age per stream + heartbeat row + exact `alerts ENABLED (ALERTS_ENABLED=true)` / `alerts DISABLED (ALERTS_ENABLED=false)` line from Settings, read-only path; streams enumerated from `config/coin_universe.toml` with a LEFT JOIN onto `stream_state`/newest `candles` so a candles-but-no-state stream is still visible | integration | `pytest tests/integration/test_health_streams.py -q` | ❌ W0 | ⬜ pending |
| 03-07-02 | 07 | 3 | DATA-08 | T-03-07b | Read-only 2-year audit reports holes (exchange/pair/timeframe/from–to) and repairs nothing — never a table of zeros | integration | `pytest tests/integration/test_audit.py -q` | ❌ W0 | ⬜ pending |
| 03-08-01 | 08 | 3 | ALERT-02, plan-check-2 | T-03-05 | Telegram sender explicit branches: 4096 cap; 429 sleeps Telegram `retry_after` then retries; 5xx and network errors retry with bounded backoff; other 4xx not retried and logged loudly at ERROR; every failure returns False/never raises; owner-chat-only; token from `.env` only and never logged; HC ping tied to progress, throttled ≤1/min | unit | `pytest tests/unit/test_notify.py -q` | ❌ W0 | ⬜ pending |
| 03-08-02 | 08 | 3 | ALERT-02 | T-03-05b | Startup test message failure (401, non-retried) → raises / loud failure | unit | `pytest tests/unit/test_notify.py::test_startup_message_gate -q` | ❌ W0 | ⬜ pending |
| 03-08-03 | 08 | 3 | ALERT-03, ALERT-02, plan-check-3 | T-03-04c | Killed stream → one alert then one recovery; repeat inside 1h cooldown → none; reminder at 6h; venue-wide collapse; cooldown/dedupe state persisted in DB so a restart neither re-sends nor forgets | integration | `pytest tests/integration/test_alerts.py -q` | ❌ W0 | ⬜ pending |
| 03-08-04 | 08 | 3 | plan-check-2 | T-03-03 (leak) | No token/chat-id/ping-URL literals in tracked files; the secret scan passes | unit | `pytest tests/unit/test_secrets.py -q` | ⚠️ extend existing | ⬜ pending |
| 03-09-01 | 09 | 4 | DATA-07, DATA-08, DATA-09, ALERT-02, ALERT-03, OPS-03 | T-03-08, T-03-12 | Worker glue: ingest host + jobs scheduler + compose wiring validate; advisory lock makes a second instance refuse to start; `ALERTS_ENABLED=true` missing/blank token or chat id or failed startup test refuses to start; `ALERTS_ENABLED=false` logs exact `alerts DISABLED`; isolation guards (`asyncio.to_thread`, no `MarketNotFound`, no owner DSN) hold | smoke + unit | `pytest tests/unit/test_ingest_alerts_gate.py -q && uv run python -c "import app.workers.ingest, app.workers.jobs"` and `docker compose config --quiet` | ❌ W0 — new gate test | ⬜ pending |
| 03-09-02 | 09 | 4 | ALERT-02, ALERT-03 | T-03-12, T-03-04c | End-to-end fault test with fake Telegram transport over real DB state: killed stream → exactly one alert → recovery → exactly one recovery message; `ALERTS_ENABLED=false` sends none and logs `alerts DISABLED` | integration | `pytest tests/integration/test_worker_fault_e2e.py -q` | ❌ W0 — new E2E | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `tests/conftest.py` — extend `_db_isolation` truncation list to new tables (`stream_state`, alert state, `repair_log`, `headlines`) while keeping `cryptocane_test` guards
- [ ] `tests/unit/test_poller.py` — close detection + jitter + catch-up cap (DATA-07)
- [ ] `tests/unit/test_overdue.py`, `tests/unit/test_alert_collapse.py` — pure alert decision (DATA-09, ALERT-03)
- [ ] `tests/unit/test_ingest_alerts_gate.py` — ALERTS_ENABLED startup gate: true missing/blank token or chat id or failed test refuses; false logs `alerts DISABLED` with zero Telegram requests (ALERT-02)
- [ ] `tests/unit/test_notify.py` — Telegram 4096/429-retry_after/5xx-backoff/network-backoff/other-4xx-no-retry-loud-log/owner-chat + startup gate (ALERT-02; httpx MockTransport)
- [ ] `tests/unit/test_news.py` + `tests/unit/fixtures/*.xml` — captured Bitcoin Magazine feed as fixture (OPS-03)
- [ ] `tests/integration/test_sweep.py`, `test_poller_write.py`, `test_alerts.py`, `test_health_streams.py` (incl. both ALERTS_ENABLED status lines), `test_audit.py`, `test_news_db.py`, `test_worker_fault_e2e.py` (fake-Telegram killed-stream → one alert → one recovery) — db-marked suites
- [ ] `alembic/versions/0009_*.py` — additive migration (new tables + definer writers); no `candles` privilege change
- [ ] Framework install: none new; `uv add APScheduler==3.11.3 feedparser==6.0.14 httpx==0.29.0` after human-verify checkpoint

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| Telegram health alert appears in the owner's real chat | ALERT-02 | Requires a live bot token and the owner's chat ID in `.env` (no secrets in CI) | With `ALERTS_ENABLED=true` and real values, start `ingest`; confirm the startup test message arrives and `ingest health` says `alerts ENABLED`; kill the stream; confirm one alert within one sweep cycle and one recovery message after restart. Also confirm locally with `ALERTS_ENABLED=false` that startup logs and `ingest health` say `alerts DISABLED` and no messages are sent |
| Healthchecks.io ping registers when ingest makes real progress | DATA-09 / OPS-03 | Requires a live check UUID in `.env` | Configure HC check; confirm a ping appears after a closed candle is stored; stop the worker and confirm the check goes late |
| 24–48h laptop live soak (Phase 3 closure gate) | DATA-07, DATA-09, ALERT-02, ALERT-03 | Requires live exchange endpoints, real Telegram, and elapsed wall-clock time | After the code lands, run `ingest` (and `jobs`) on the laptop for **24–48 hours** with `ALERTS_ENABLED=true`. Verify and paste observations: (a) new bars arrive on time within one bar interval against exchange kline history, (b) no duplicate `(exchange, instrument, timeframe, open_time)` rows, (c) alerts fire only when expected and cooldown suppresses repeats, (d) a deliberate kill is detected within the expected-bar+grace window (one alert + one recovery on restart). Do NOT close Phase 3 on green tests alone |

*If none: "All phase behaviors have automated verification."*

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 120s
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
