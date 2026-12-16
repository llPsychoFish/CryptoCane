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
| 03-01-01 | 01 | 1 | DATA-07 | — | Closed-bar selection: forming bar dropped, future-close dropped, successor-present confirmation; catch-up capped at 200 bars; per-pair jitter spreads requests | unit | `pytest tests/unit/test_poller.py -q` | ❌ W0 | ⬜ pending |
| 03-01-02 | 01 | 1 | DATA-07, plan-check-1 | T-03-01 | Poll write goes through `upsert_closed` as ingest role; re-fetch changes no row; no new ingest privileges | integration | `pytest tests/integration/test_poller_write.py -q` | ❌ W0 | ⬜ pending |
| 03-02-01 | 02 | 1 | DATA-08 | T-03-02 | Gap SQL finds seeded holes; repair writes only holes through `upsert_closed`; venue-wide vs exchange-side classification; unrepairable slot not retried each cycle | integration | `pytest tests/integration/test_sweep.py -q` | ❌ W0 | ⬜ pending |
| 03-02-02 | 02 | 1 | DATA-08 | — | No-interpolation: hole survives when exchange returns nothing for it | integration | `pytest tests/integration/test_sweep.py::test_hole_never_filled -q` | ❌ W0 | ⬜ pending |
| 03-02-03 | 02 | 1 | DATA-08 | — | Read-only 2-year audit reports holes and repairs nothing | integration | `pytest tests/integration/test_audit.py -q` | ❌ W0 | ⬜ pending |
| 03-03-01 | 03 | 1 | DATA-09 | — | Overdue rule: stream overdue 10 min after its expected boundary for 1h/4h/1d alike (pure function, fake clock) | unit | `pytest tests/unit/test_overdue.py -q` | ❌ W0 | ⬜ pending |
| 03-03-02 | 03 | 1 | DATA-09 | — | `ingest health` output: newest closed candle + age per stream + heartbeat row, read-only path | integration | `pytest tests/integration/test_health_streams.py -q` | ❌ W0 | ⬜ pending |
| 03-04-01 | 04 | 1 | ALERT-02, plan-check-2 | T-03-03 | Telegram sender: 4096 cap, 429 `retry_after` honored, other failures logged-not-raised, owner-chat-only; token from `.env` only | unit | `pytest tests/unit/test_notify.py -q` | ❌ W0 | ⬜ pending |
| 03-04-02 | 04 | 1 | ALERT-02 | — | Startup test message failure → non-zero exit / loud failure | unit | `pytest tests/unit/test_notify.py::test_startup_message_gate -q` | ❌ W0 | ⬜ pending |
| 03-05-01 | 05 | 2 | ALERT-03, plan-check-3 | T-03-04 | Killed stream → exactly one alert; recovery → exactly one recovery message; repeat inside 1h cooldown → none; reminder at 6h | integration | `pytest tests/integration/test_alerts.py -q` | ❌ W0 | ⬜ pending |
| 03-05-02 | 05 | 2 | ALERT-03, plan-check-3 | T-03-04 | Venue-wide outage (all streams of one venue overdue) collapses to one message | unit | `pytest tests/unit/test_alert_collapse.py -q` | ❌ W0 | ⬜ pending |
| 03-06-01 | 06 | 2 | ALERT-03, ALERT-02 | T-03-05 | Alert cooldown/dedupe state persisted in DB; restart neither re-sends nor forgets | integration | `pytest tests/integration/test_alerts.py -q` | ❌ W0 | ⬜ pending |
| 03-07-01 | 07 | 2 | OPS-03, plan-check-6 | T-03-06 | RSS parse of captured fixtures → title/url/published_at; dedupe by URL hash; re-run inserts no duplicates; schema has no score columns | unit + integration | `pytest tests/unit/test_news.py -q; pytest tests/integration/test_news_db.py -q` | ❌ W0 | ⬜ pending |
| 03-08-01 | 08 | 1 | plan-check-1 | — | Privilege invariant: new tables no direct DML for ingest/app; definer functions EXECUTE-only; `upsert_closed` unchanged; `verify_roles.sql` passes | integration | `pytest tests/integration/test_guard.py -q` | ⚠️ extend existing | ⬜ pending |
| 03-08-02 | 08 | 1 | plan-check-2 | — | No token/chat-id/ping-URL literals in tracked files; secret scan passes | unit | `pytest tests/unit/test_secrets.py -q` | ⚠️ extend existing | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `tests/conftest.py` — extend `_db_isolation` truncation list to new tables (`stream_state`, alert state, `repair_log`, `headlines`) while keeping `cryptocane_test` guards
- [ ] `tests/unit/test_poller.py` — close detection + jitter + catch-up cap (DATA-07)
- [ ] `tests/unit/test_overdue.py`, `tests/unit/test_alert_collapse.py` — pure alert decision (DATA-09, ALERT-03)
- [ ] `tests/unit/test_notify.py` — Telegram 4096/429/owner-chat + startup gate (ALERT-02; httpx MockTransport)
- [ ] `tests/unit/test_news.py` + `tests/unit/fixtures/*.xml` — captured live feeds as fixtures (OPS-03)
- [ ] `tests/integration/test_sweep.py`, `test_poller_write.py`, `test_alerts.py`, `test_health_streams.py`, `test_audit.py`, `test_news_db.py` — db-marked suites
- [ ] `alembic/versions/0009_*.py` — additive migration (new tables + definer writers); no `candles` privilege change
- [ ] Framework install: none new; `uv add APScheduler==3.11.3 feedparser==6.0.14 httpx==0.29.0` after human-verify checkpoint

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| Telegram health alert appears in the owner's real chat | ALERT-02 | Requires a live bot token and the owner's chat ID in `.env` (no secrets in CI) | Start `ingest` with real token; confirm startup test message arrives; kill the stream; confirm one alert within one sweep cycle and one recovery message after restart |
| Healthchecks.io ping registers when ingest makes real progress | DATA-09 / OPS-03 | Requires a live check UUID in `.env` | Configure HC check; confirm a ping appears after a closed candle is stored; stop the worker and confirm the check goes late |
| Live soak: every closed candle stored within one bar interval | DATA-07 | Requires live exchange endpoints over a soak window | Run `ingest` for the soak window; query `ingest health` and reconcile against exchange kline history |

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
