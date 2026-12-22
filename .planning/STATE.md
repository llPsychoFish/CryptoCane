---
gsd_state_version: 1.0
milestone: v1.0
milestone_name: milestone
current_phase: 03
current_phase_name: Live Streaming, Gap Repair & Health Alerts
status: awaiting_soak
stopped_at: Soak started 2026-12-22T11:12:57Z — code frozen for 24–48h
last_updated: "2026-12-22T12:26:00.000Z"
last_activity: 2026-12-22
last_activity_desc: Soak continuing without reset; 12:00 UTC boundary passed with recorded 11:38-12:03Z network-outage observation (all bars inside 10-min grace, no dups/repairs/alerts); docs-only review follow-ups queued for post-soak
progress:
  total_phases: 3
  completed_phases: 2
  total_plans: 19
  completed_plans: 19
---

# Project State

## Project Reference

See: .planning/PROJECT.md (updated 2026-12-14)

**Core value:** The backtester must tell the truth — signals must survive realistic fees, slippage, walk-forward testing and a buy-and-hold comparison.
**Current focus:** Phase 03 — Live Streaming, Gap Repair & Health Alerts

## Current Position

Phase: 03 (Live Streaming, Gap Repair & Health Alerts) — EXECUTED, SOAK RUNNING
Plan: 9 of 9
Status: Live soak running (started 2026-12-22T11:12:57Z); verification pending soak + manual checks
Last activity: 2026-12-22 — pending code committed, DNS fixed in compose, Telegram startup test delivered, soak clock started

Progress: [████████████████████] 19/19 (100%) — verification pending

## Phase 3 Soak (active)

- **Soak start (UTC):** `2026-12-22T11:12:57Z` (containers started; runtime matches commit `c33673f`; docs at `90173ed`)
- **Code freeze:** active — any rebuild or code change restarts the clock
- **Clean first 24h:** do NOT run deliberate Drills before the clean window completes. Earliest 24h completion: `2026-12-23T11:12:57Z`; the window must also cross the `2026-12-23T00:00:00Z` UTC daily boundary. No deliberate alerts, container kills or sleep tests during this window.
- **Target window:** 24–48h (must cross 00:00 UTC and the 4-hour boundaries).
- **Baseline:** 24 launch streams at 1h (8 coins × 3 venues, 72 stream_state rows total); `ALERTS_ENABLED=true`; startup Telegram test delivered `2026-12-22T11:15Z`; explicit DNS `1.1.1.1`/`8.8.8.8` in compose for api/ingest/jobs; no `/etc/hosts` exchange entries.
- **Observer (persistent):** `/home/psychofsih/.local/share/cryptocane/soak/soak_day1.jsonl` (script `soak_watch.py`, PID in `soak_watch.pid`, outside git). One JSON snapshot every 5 min; captures launch stream health, per-timeframe expected bar presence + arrival delay (`ingested_at - bar close`), duplicates, `repair_log`, `alert_state`, container status and ingest/jobs error-line counts. First 3 samples were copied over from the old `/tmp/opencode/soak_day1.jsonl`; new watcher started `2026-12-22T11:31:53Z` with the enhanced fields.
- **Boundary checks to report:**
  - `2026-12-22T12:00:00Z`: new 1h bar at `11:00Z` and new 4h bar at `08:00Z` for all 24 streams in each timeframe. Design rule is the 10-minute overdue grace; ~2 minutes is only a target, not a failure threshold. **PASSED with delay note (user decision, no reset)** — see outage observation below.
  - `2026-12-23T00:00:00Z`: new 1h bar at `23:00Z`, new 4h bar at `20:00Z`, and the first new 1d bar at `2026-12-22T00:00:00Z` for all 24 streams.
  - Across the window: zero alerts apart from drills (none during clean window), zero duplicate candle keys, `repair_log` flat (0 entries since soak start), no error/warn log lines.
- **Real-world observation — 2026-12-22 11:38–12:03Z Wi-Fi outage (12:00 UTC boundary): passed, no soak reset (user decision).** Details saved outside git at `/home/psychofsih/.local/share/cryptocane/soak/incident_2026-12-22_1200_boundary.md`. Timeline: `11:38:27Z` wpa_supplicant beacon loss/disconnect on `wlp2s0` (SSID LiG); `11:38:42Z` NetworkManager link timeout (`ssid-not-found`); `11:39:20Z` logind `Lid closed.` (no suspend occurred; inhibitor/wake settings held); `12:01:44Z` Wi-Fi reconnected; `12:02:56Z` lid opened. Stack stayed up throughout (containers healthy, no restart). During the outage ingest logged `clock skew check failed` for all three exchanges every ~5 min; jobs logged 5 `Dead-man ping failed: ConnectTimeout` lines and 2 news DNS failures (`Temporary failure in name resolution`). After reconnect, all 24/24 1h bars (`open_time 11:00Z`) and 24/24 4h bars (`open_time 08:00Z`) arrived `12:01:47Z–12:03:04Z`: arrival delay after close min 107.2s / 108.4s, median ~178s, max 183.6s / 184.0s (22/24 1h and 23/24 4h >120s) — all inside the 10-minute overdue grace, so no alert fired. Zero duplicates, zero gaps, `repair_log` stayed 0, `alert_state` unchanged (only 2 historical recovered rows from 2026-12-21). Observer at `12:22:18Z`: 72 rows, 0 overdue, 0 lagging, 0 duplicates, 0 repairs, 0 open alerts, 0 new error lines. Root cause of Wi-Fi drop unconfirmed (weak signal/power saving suspected; beacon loss preceded lid close). Keep laptop near router with lid open; cable/USB tether if drops recur. Note: unplanned outage does **not** replace the planned drills.
- **Wi-Fi power saving:** runtime `Power Management:on` (`iwconfig wlp2s0`), link ~-51 dBm; profile `802-11-wireless.powersave: 0 (default)` with NetworkManager conf `wifi.powersave = 3` in `/etc/NetworkManager/conf.d/default-wifi-powersave-on.conf` (root-owned). Attempted runtime disable at `2026-12-22T12:25:49Z` via `iwconfig wlp2s0 power off` — failed `Operation not permitted` (no sudo/passwordless access). No change made; user may disable via OS GUI/sudo and record time here if changed.
- **Laptop kept awake:** AC online, battery Full 100%; GNOME power settings set lid-close AC/battery = `nothing`, inactive sleep type = `nothing`, timeouts 0; persistent `systemd-inhibit --what=handle-lid-switch:idle:sleep --mode=block` launch (PID in `/home/psychofsih/.local/share/cryptocane/soak/inhibit.pid`). Unattended-upgrades enabled but `Automatic-Reboot` is false/unset and `/var/run/reboot-required` is absent (no automatic restart expected); snap refresh timer active (does not reboot the machine). Rootless Docker user service enabled with `Linger=yes`; all four containers now have `restart: unless-stopped` (postgres/api updated at runtime via `docker update`; no code/compose change).
- **Visual confirmations pending user:** Telegram chat must show the startup test message(s) from ~11:13Z and ~11:15Z (Bot API `DELIVERED`/2xx does not prove the user saw them; Bot API cannot read outbound bot messages); Healthchecks.io page must show recent pings, notifications wired to user's Telegram/email, and a **"down" event around 11:50Z** from the 11:43Z+ failed pings (dashboard requires user login). If no down notice arrived, the dead-man check period/grace or notification channel needs tightening after soak.
- **Manual drills (after clean 24h only), in this order — record each start/end UTC in this file:**
  1. Containers kill test (stop ingest 15–20 min across a boundary, expect one collapsed/stream alert after grace + one recovery on restart; restart container).
  2. Laptop sleep test (suspend via lid or `systemctl suspend`; missed bars repaired with `repair_log` entries; resume and verify).
  3. Healthchecks.io dead-man's-switch test (stop worker pings past the grace; verify late notification, then resume).
  - Then `ingest audit` and only afterward `/gsd-verify-work 3`. Do NOT run `/gsd-execute-phase 03` or `/gsd-verify-work 3` before soak observations + manual checks exist.

## Performance Metrics

**Velocity:**

- Total plans completed: 10
- Average duration: —
- Total execution time: 0 hours

**By Phase:**

| Phase | Plans | Total | Avg/Plan |
|-------|-------|-------|----------|
| 01 | 3 | - | - |
| 2 | 7 | - | - |

**Recent Trend:**

- Last 5 plans: —
- Trend: — (no data yet)

*Updated after each plan completion*
**Per-Plan Metrics:**

| Plan | Duration | Tasks | Files |
|------|----------|-------|-------|
| Phase 01 P01 | 20 | 2 tasks | 21 files |
| Phase 01 P02 | 30 | 3 tasks | 12 files |
| Phase 01 P03 | 18 | 3 tasks | 13 files |
| Phase 02 P01 | 9 | 3 tasks | 9 files |
| Phase 02 P02 | 5 | 3 tasks | 5 files |
| Phase 02 P04 | 15 | 3 tasks | 8 files |
| Phase 02 P07 | 45 | 4 tasks | 5 files |
| Phase 03 P01 | 5 | 2 tasks | 4 files |
| Phase 03 P02 | 24 | 2 tasks | 4 files |
| Phase 03 P03 | 8 | 3 tasks | 4 files |
| Phase 03 P04 | 8 | 2 tasks | 2 files |
| Phase 03 P05 | 32 | 3 tasks | 4 files |
| Phase 03 P06 | 45 | 2 tasks | 3 files |
| Phase 03 P03-07 | 45min | 2 tasks | 5 files |
| Phase 03 P03-08 | 45 | 3 tasks | 4 files |
| Phase 03 P03-09 | 65 | 5 tasks | 8 files |

## Accumulated Context

### Decisions

Decisions are logged in PROJECT.md Key Decisions table. Roadmap-shaping decisions made at creation:

- Horizontal layers only (data → indicators → signals → backtester → dashboard → deploy → paper), no vertical feature slices; every phase ends with a runnable, inspectable artifact.
- Phase 5 (backtester) is a hard gate: 5 hand-checked trades, coin-flip-loses-after-fees, and passing tests must hold before Phase 8 paper trading starts.
- Closed-candle invariant and one frozen reference exchange per coin are Phase 1/2 acceptance criteria because they cannot be retrofitted without invalidating every backtest.
- Phase 5 includes a thin end-to-end smoke test: one coin + one strategy + stored data → printed backtest result.
- Deploy-before-paper-trading: Phase 7 (Deploy & Operations) must pass its pre-launch checklist and tested off-VPS restore before the 1–3 month Phase 8 paper-trading clock starts, so the test runs unattended on a deployed, backed-up system.
- Alerts and headline capture move early: Phase 3 owns both health-alert detection and Telegram delivery (DATA-09, ALERT-02, ALERT-03) plus background headline storage (OPS-03); Phase 4 adds signal alerts (ALERT-01) on the same notifier and cooldown.
- `.planning/research/SUMMARY.md` reconciled to the final 8-phase order (deploy before paper trading; alerts/headlines in Phases 3–4) so research and planning agents cannot follow the old sequence.
- Phase 1 plans hardened after a plan-level review (2026-12-07): test-DSN name check precedes Alembic; NULL-input gate in `upsert_closed`; ownership/superuser assertions in `verify_roles.sql`; SELECT-only default privileges for future tables; `/health` checks `candles` + `upsert_closed`; integer epoch-ms math; a timeframe mapping-agreement test; and no explicit `BEGIN`/`COMMIT` in the migration (Alembic owns the transaction). Cross-exchange mismatch table deferred to Phase 3.
- [Phase 01] verify_roles.sql uses catalog ACL introspection (aclexplode/pg_default_acl) instead of has_*_privilege on other roles, so it runs as the non-superuser owner; equivalent has_* checks confirmed manually as superuser.
- [Phase 01] postgres:18 volume must mount at /var/lib/postgresql (not /data); OPS-01 stays open until plan 01-03 adds api/ingest/jobs.
- [Phase ?]: 01-02: try-write-unclosed exit contract 23514->3 (0 with --expect-reject), unexpected success->1, other->2; pure decide_exit_code.
- [Phase ?]: 01-02: tests run only on cryptocane_test via TEST_* DSNs; pre-Alembic DB-name check + per-connection current_database() guard.
- [Phase ?]: 01-02: privilege tests act as the real role (SELECT ok / DML 42501; has_function_privilege(current_user,...)); PUBLIC-EXECUTE via aclexplode.
- [Phase ?]: 01-03: /health and python -m app.healthcheck share one schema probe (reachable AND candles + upsert_closed); 503/exit 1 unless both exist, never a bare SELECT 1.
- [Phase ?]: 01-03: Settings DSNs optional so a container boots with only its own role; app/db accessors raise at use; api/jobs get APP_DATABASE_URL, ingest INGEST_DATABASE_URL, only Alembic/cli seed use owner DATABASE_URL.
- [Phase ?]: 01-03: container DSNs use postgres:5432 while host .env keeps localhost:55432; postgres data volume preserved across up --build (dev DB intact).
- [Phase ?]: 01-03: secret scan matches credential values (literal assignment or DSN password), line-by-line so empty KEY= and ${...}/<...> placeholders do not false-positive.
- [Phase 02] ccxt pin is `4.5.94` (uploaded 2026-11-23), not the newest release: a newly added package needs ≥14 days on PyPI. 4.5.95/4.5.96/4.5.97 are deliberately skipped; exact pin only, and the OKX `1Dutc` adapter behaviour D-07 depends on is unchanged in 4.5.x.
- [Phase 02]: 02-01: ccxt pinned at 4.5.94 (14-day quarantine, human-approved); backfill writes per-row via upsert_closed with per-page txn + row fallback, forming-bar prefilter, page-cap/wall-clock abort.
- [Phase ?]: Plan 02-02: committed config (reference map/universe/thresholds) loaded by one strict tomllib+pydantic loader returning a sha256[:12] content hash; extra=forbid + cross-file validators fail loudly (D-06/D-13)
- [Phase ?]: 02-04: completeness_from_bounds takes keyword-only exchange/instrument so Completeness can be populated from the DB reader
- [Phase ?]: 02-04: classify_prices uses a unique-max pairwise conflict rule (the research E9 minority formula returned ambiguous for a real odd-one-out)
- [Phase ?]: 02-04: RuleResult.narrow_miss is a computed property; select_reference accepts dict or ReferenceEntry and returns None when no venue clears 99%
- [Phase 02] 02-06: reference map and thresholds frozen from the 02-05 proposal (floor 809,257,563.72, cap 2.07, tolerances 20.64/20.96/25.39/34.60 at 1h) over `volume_window_end` 2026-12-09T00:00:00+00:00; no recalibration.
- [Phase 02] 02-06: admission is six rules, the sixth being `fresh<=3d` (module constant, not a `Thresholds` field, so the frozen fingerprint does not move). A failing launch coin is `watch`, a failing candidate is `rejected`; stored candles are never deleted.
- [Phase 02] 02-06: TON retired from candidates after the first report recorded its measured rejection (1 venue, series ended 2026-06-30 after rename to GRAM, no readable spread); `history>=365d` passes at 566 days, so insufficient history is not the reason. TON instrument + 17,564 candles kept as evidence.
- [Phase 02] 02-06: effective universe is 8 coins — admitted BTC/ETH/SOL/XRP/BNB; **watch (included but flagged)** DOGE/TRX/ADA; all four candidates rejected. Later phases must render `watch` as included-but-flagged, never hidden.
- [Phase ?]: 02-07: calibration benchmark re-read from same selection as run (observed-vs-benchmark 1.00x proves counting paths agree); frozen config untouched
- [Phase ?]: 02-07: calm-window test seeds 300 identical bars in cryptocane_test (deviation documented in 02-07-SUMMARY D3); real-window D-10b evidence is seeded test + rendered rate + tripwire table
- [Phase 02] 02-07 close-out: D-10(b) accepted as a human override (the test DB is truncated by design, so pytest cannot select a real stored calm window). The verifier's one-off spot-check became the committed read-only `compare --check-calm` gate (1h/4h/1d, launch-8 default scope from committed config, BTC+ETH informational row).
- [Phase 02] 02-07 D-10(b) criterion amendment: the bar-level limit is calibration-implied rate × 2 (expected counted directly from stored rows: 1h 0.8600%, 4h 1.0448%, 1d 1.1088%), armed only where compared bars ≥ 1,000; the legacy 0.1% limit was mis-specified (a bar flags on the union of four per-field tolerances). Frozen tolerances unchanged (`thresholds=5f791921b9fc`); `config/` byte-identical after every run.
- [Phase 02] 02-07 real-data findings: observed launch-8 rates (1h 84/17280=0.4861%, 4h 28/4320=0.6481%, 1d 4/720=0.5556%) sit below the calibration-implied rates — no comparator defect. The 11 all-12 1d flags are scattered (densest SUI×binance 5/90, no venue on every bar), so no alignment-bug signature; BTC's 2025-07-10 high is a genuine one-off spike-day divergence, not misalignment.
- [Phase 02] Phase 2 closed with 31/31 STRIDE threats mitigated and verified (`02-SECURITY.md`, threats_open 0); advisory `02-REVIEW.md` still lists 4 Critical / 13 Warning correctness findings to fix with `/gsd-code-review 02 --fix` — they did not block phase completion.
- [Phase 03] Pre-execution plan/ROADMAP patch (2026-12-16): (1) explicit `ALERTS_ENABLED` (`Settings.alerts_enabled`, default false) — plan 09 startup gate refuses ingest when true and Telegram token/chat is missing/blank or startup test fails; when false logs and `ingest health` print `alerts DISABLED`; plan 07 prints `alerts ENABLED`/`alerts DISABLED`; (2) plan 08 Telegram policy explicit — 429 waits `retry_after` then retries, 5xx and network errors retry with bounded backoff, other 4xx are not retried and logged loudly, failures never crash ingest, one test per branch; (3) plan 05 conditional-GET claim removed (not implemented), only the one terms-reviewed RSS source (Bitcoin Magazine, robots verified, ToS reviewed 2026-12-17 — personal non-commercial v1 only; CoinTelegraph and Decrypt dropped); (4) `.planning/ROADMAP.md` Phase 3 wording corrected to REST polling (no WebSockets/`ccxt.pro`) in this docs commit. Plan 09 kept at 5 tasks, adding `tests/unit/test_ingest_alerts_gate.py` and fake-Telegram `tests/integration/test_worker_fault_e2e.py` (killed stream → exactly one alert → exactly one recovery). Pins held ≥14 days: `APScheduler==3.11.3`, `feedparser==6.0.14`, `httpx==0.29.0`, `ccxt==4.5.94` behind the human-verify gate.
- [Phase ?]: 03-01: select_closed_bar sorts ascending and collapses duplicate open_time rows (last wins) so newest-first or duplicate exchange rows can never change the selected bar (T-03-01b); adapters.normalize_rows stays the primary guarantee
- [Phase ?]: 03-01: poller.catch_up_limit = 200 is a lowercase module constant (plans 04/09 reference it directly); plan_catch_up_since resumes at last_stored + tf (never +1) and, with optional now_ms, clamps a long outage to exactly cap bars — older holes are the sweep's job (D-03/D-05)
- [Phase ?]: 03-01: poll_one_pair takes a bound AsyncConnection and leaves the transaction to the caller (async with engine.begin()); no retry inside (adapters.call_with_retry is applied by the plan-09 host loop); returns PollResult(open_time, written) so heartbeat/progress pings key on written=True
- [Phase ?]: 03-01: poller.py's adapter seam is a local PollAdapter Protocol (no ccxt/httpx/APScheduler/engine-factory import); UPSERT_SQL copied verbatim from app/ingest/backfill.py and the write gate is the only candle writer
- [Phase ?]: 03-02: human package-legitimacy gate APPROVED by the user for APScheduler==3.11.3, feedparser==6.0.14 and httpx==0.29.0 (SUS flag was unknown-downloads; transitives tzlocal + feedparser-sgmllib verified via PyPI JSON: real repos, ages 55-171 days >=14d)
- [Phase ?]: 03-02: uv.lock committed with only 4 new entries (apscheduler 3.11.3, feedparser 6.0.14, feedparser-sgmllib 2.1.0, tzlocal 5.4.5); httpx==0.29.0 promoted from dev to main deps; no unrelated pin moved (ccxt==4.5.94, pandas>=3.1.2, pytest/ruff unchanged); APScheduler stays on 3.x
- [Phase ?]: 03-02: Settings.telegram_bot_token/telegram_chat_id/healthchecks_ping_url optional None + alerts_enabled: bool = False from ALERTS_ENABLED (never inferred from token); .env.example placeholders + ALERTS_ENABLED=false (VPS must set true); ALERT-02 left pending until plan 08 delivers the Telegram sender
- [Phase ?]: 03-03: migration 0009 adds stream_state, alert_state, repair_log and headlines plus four SECURITY DEFINER writers (search_path=public,pg_temp, REVOKE ALL FROM PUBLIC, EXECUTE to cryptocane_ingest+cryptocane_app); tables stay SELECT-only, candles/upsert_closed privileges unchanged; DATA-08/DATA-09 left pending for their feature plans (03-04/03-06/03-07/03-09)
- [Phase ?]: 03-04: gap sweep uses one parameter-bound generate_series anti-join with epoch date_bin alignment and open_time + interval <= now so the still-forming bar is never a hole; repair fetches real bars only and writes through public.upsert_closed, classifies venue_wide_outage vs exchange_side_gap, records unrepairables once after MAX_REPAIR_ATTEMPTS with growing delay, and audit_gaps is the read-only 730-day window; DATA-08 marked complete
- [Phase ?]: 03-04: repair_gaps skips repair_log slots with bars_still_missing > 0 on later passes (D-06); an already-present fetch increments bars_already_present without re-recording; audit_gaps shares GAP_SQL with no adapter and no writes
- [Phase ?]: 03-05: RSS headline capture — one terms-reviewed source (Bitcoin Magazine, personal non-commercial v1 only), five dropped (CoinTelegraph, Decrypt, CryptoPanic, CoinDesk, CryptoCompare); automatic drop rules on 3 consecutive 403/429, robots.txt change, takedown request; `evaluate_drop` pure, `SourceHealthTracker` holds state; `Headline` has only url/url_hash/title/published_at/fetched_at (OPS-03)
- [Phase ?]: 03-06: OVERDUE_GRACE = 10 min module constant (D-10); DEFAULT_COOLDOWN = 1h, DEFAULT_REMINDER = 6h module constants (D-11); venue collapse only when >1 stream in venue all overdue; load_stream_health enumerates full universe from config/coin_universe.toml × 3 venues × 3 timeframes with LEFT JOINs; is_overdue/decide_alerts provably pure (fake clock, hand-built inputs, no I/O)
- [Phase ?]: 03-07: health_exit_code returns EXIT_OK when universe enumerated (≥1 stream), EXIT_OTHER_ERROR when universe empty; '(no stream state recorded)' printed only when universe empty
- [Phase ?]: 03-07: ALERTS_ENABLED status explicitly printed as 'alerts ENABLED (ALERTS_ENABLED=true)' or 'alerts DISABLED (ALERTS_ENABLED=false)' from Settings.alerts_enabled, never inferred from token presence
- [Phase ?]: 03-07: ingest health uses cross-join universe enumeration with LEFT JOINs so streams with candles but no stream_state row still appear (D-15)
- [Phase ?]: 03-07: ingest audit uses sweep.audit_gaps (same GAP_SQL as sweep, read-only, no adapter/writer passed)
- [Phase ?]: 03-07: read_stream_heartbeat added to healthcheck.py as separate never-raises function; probe() unchanged
- [Phase ?]: 03-07: Empty universe (no coins) returns 0 rows and exits non-zero with explicit note
- [Phase ?]: 03-08: TELEGRAM_MAX_ATTEMPTS=4, PING_THROTTLE_SECONDS=60 as module constants; explicit branch policy for send_telegram (429 retry_after, 5xx/network backoff, other 4xx fail-fast); verify_telegram_config raises on failure; ping_progress throttles and swallows errors; ASSIGNMENT_RE extended for CHAT_ID|PING_URL; integration tests filter universe to test streams
- [Phase 03] Poller/health-stream universe decision (2026-12-18): the live poller, gap sweep, and health-alert enumeration follow the **admitted launch universe (8 coins: BTC, ETH, SOL, XRP, BNB, DOGE, ADA, TRX)** only, not the full reference map (12 coins incl. candidates LINK, LTC, AVAX, SUI). Candidates remain in `config/coin_universe.toml` and `config/reference_exchanges.toml` for record-keeping but are not polled, swept, or alerted — an alert for a rejected coin is noise. Changed `workers/ingest.py`, `app/healthstreams.py` (`load_stream_health`), and `workers/jobs.py` (gap sweep instrument filter) to select `role == "launch"` coins. Effective stream count at 1h is now 24 (8 coins × 3 venues), not 36. Read-only diagnostics (`ingest health`, `ingest audit`) still enumerate the full config universe because they report stored/config data; they do not poll or alert.
- [Phase 03] Collapsed-alert cooldown fix (2026-12-21): the first pass of `decide_alerts` re-sent a venue-wide `stalled` on every cycle while the venue outage was open (spam one message per alert cycle). It now reads the venue-subject record (`<venue>:stream_stalled`), suppresses repeats while that record is `open` (cooldown applies), and emits a `reminder` for that subject at the 6h interval (same first_sent/last_reminder rule as individual records). A stream that goes overdue only after the venue collapse was sent still folds (no new message). New regression tests: `TestCollapsedOutageLifecycle` (one stalled → silent cooldown → reminder at 6h → one recovery when the venue is clear; partial recovery sends nothing) and `test_restart_collapsed_outage_neither_resends_nor_forgets`. Mutation check: removing the fold `continue` in the second pass makes `TestPartialOutageFolding::test_second_stream_same_venue_folded_no_new_message` fail (1 != 0, the second stream gets its own message); removing both recovery emissions (individual + venue-level) makes `TestSingleStreamAlertLifecycle::test_recovery_emits_exactly_one_recovered` and `TestVenueLevelRecovery::test_venue_full_recovery_sends_one_recovered` fail (0 != 1). Full suite: 472 passed (378 unit + 94 integration).
- [Phase 03] Soak re-baseline (2026-12-21): the soak clock restarts from the rebuilt stack (the 2026-12-18 soak ran on pre-fix code and pre-launch-universe poller, so its 36-stream/1h numbers do not describe this code); with the launch-universe decision the effective stream count is 24 at 1h (8 launch coins × 3 venues), and the re-baselined soak must be 24 streams on time, zero duplicates, zero alerts, `repair_log` flat.

### Pending Todos

- [ ] Soak re-baseline on the current code: STARTED 2026-12-22T11:12:57Z on frozen commit `c33673f`; run clean and untouched until at least `2026-12-23T11:12:57Z` AND past `2026-12-23T00:00:00Z`; re-baseline at 24 streams for 1h (8 launch coins × 3 venues), 24–48h total; must cross the 00:00 UTC daily boundary and the 4-hour boundaries. Persistent observer log: `/home/psychofsih/.local/share/cryptocane/soak/soak_day1.jsonl`.
- [ ] User visual confirmation: Telegram chat shows startup test message(s); Healthchecks.io page shows recent pings and notifications reach the user, including a down event around 11:50Z during the 11:38–12:03Z network outage.
- [ ] User action now: make the GitHub repo private (still public per unauthenticated API at `2026-12-22T12:25Z`); no history rewrite. After private, push local docs commit `3050b1d` (chat-ID redaction + follow-ups) to `origin/dev`.
- [ ] Drill 1 (after clean 24h) — real container-kill test: record start/end UTC in STATE.md; stop the ingest container for 15–20 minutes across a boundary with the real stack; expect a single alert about 10 minutes after the missed bar and one recovery after restart.
- [ ] Drill 2 — laptop-sleep test: record start/end UTC in STATE.md; suspend, resume, verify missed bars repaired with entries in `repair_log`.
- [ ] Drill 3 — Healthchecks.io dead-man's test: record start/end UTC in STATE.md; stop pings past grace, verify late notification, resume.
- [ ] `ingest audit` after the soak and drills, then `/gsd-verify-work 3` (never run `/gsd-execute-phase 03`).

### Post-soak review follow-ups (do NOT apply during the clean window)

- [ ] **Reviewer finding — function default privileges:** `scripts/00-roles.sh` line 51 uses `ALTER DEFAULT PRIVILEGES FOR ROLE cryptocane_owner IN SCHEMA public REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;`, which PostgreSQL docs say cannot remove the hard-wired global PUBLIC EXECUTE default (per-schema defaults only add; per-schema REVOKE only reverses a per-schema GRANT). Read-only check of live DB: `pg_default_acl` has only one row (tables, `r`), no function entry; existing functions carry explicit ACLs with no PUBLIC. After soak: verify with throwaway function ACL as owner, then add a migration (new revision, not editing 00-roles.sh) setting `ALTER DEFAULT PRIVILEGES FOR ROLE cryptocane_owner REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;` **without `IN SCHEMA`**, plus an integration test creating a throwaway function and asserting no PUBLIC entry. Also verify existing functions stay explicitly revoked. A migration changes the running system, so do this after soak/drills (restarts soak clock if applied before).
- [ ] **Permanent restart policy:** put `restart: unless-stopped` for `postgres` and `api` into `docker-compose.yml` (currently set only at runtime via `docker update`; lost on recreate) and commit after the soak. Code freeze applies now.
- [ ] **Repo hygiene:** repo was public for review; make it private now (no history rewrite; reviewer decision) and push redaction commit `3050b1d` after private. No `cred.txt` ever committed; no `.env` ever tracked; targeted regex + exact `.env`-value scan across all 184 commits/refs found no bot token, Healthchecks ping URL/UUID, private keys, DB passwords or AWS keys. Chat ID exact/numeric-boundary search across **every tracked file** (including `docs/`, `reports/`, `.planning/`) now finds **0** occurrences; history only has it in commit `696d7c1` (present on `origin/dev`, not on `origin/main`) and current HEAD redacts it. After soak, run gitleaks or trufflehog via Docker as an independent second opinion. Do not publish chat IDs, bot names, laptop hostnames or Healthchecks ping URLs. Add README line that this is a personal project and not financial advice; no LICENSE means all rights reserved (leave as-is unless decided otherwise).
- [ ] **Telegram-unreachable pending alert behavior:** read-only source check confirms `run_alert_cycle` only persists successful sends (`send_telegram` returns False after bounded retries; failed alert not marked sent, cooldown not consumed, retried next cycle), so an alert due during a network outage should remain pending and send on recovery. No existing regression test found. After soak: add a regression test (Telegram unreachable → alert not persisted/retried → delivered once network returns) and verify no lost alert at the DB/job level; do not change code now. Note a network outage also blocks Telegram delivery itself; this is why the dead-man's check (Healthchecks.io) matters.

- [ ] After the Phase 5 backtester: revisit **ADA** — widest spread of the launch set (8.1 bps) and lowest launch volume; LINK beat it on both but was rejected by the volume floor. Keep ADA on `watch` until its backtest result exists. Re-check DOGE too (spread misses the 2.07 cap by ~2% and moves inside the noise band).

- [x] Exchange connectivity smoke test from the local machine (Bybit, OKX, Binance public candles) — done 2026-12-05, see Verification Log.
- [ ] Repeat the connectivity smoke test from the chosen VPS region on day one, before building anything there — run `python3 scripts/connectivity_test.py` and compare against the local table above.
- [ ] Phase 1 discussion inputs to settle: candle key `(exchange, instrument, timeframe, open_time)` with unique constraint; UTC everywhere with one conversion boundary; `NUMERIC` columns + `Decimal(str(x))` at ingestion for prices/fees/P&L; and a closed-candle guard that is structurally impossible to bypass, with a test proving it (not just convention/documentation).
- [ ] Phase 1 self-review at the boundary: all four Compose services start; attempt to write a candle outside `upsert_closed` and confirm rejection; schema key and UTC storage confirmed; price/fee columns use `NUMERIC` and ingestion converts floats with `Decimal(str(x))`.

### Blockers/Concerns

- **Phase 2:** Local connectivity check passed 2026-12-05 (all three exchanges reachable; see Verification Log). Remaining: rerun from the chosen VPS region before Phase 7 and keep a fallback order (Bybit/OKX) in case Binance is geo-blocked there.
- **Phase 2 backfill privilege constraint (carry-forward from the Phase 1 plan review):** the historical backfill must **not** require `INSERT` on `candles`, and must **not** `COPY` directly into `candles`. Research's `COPY` recommendation would need exactly the DML privilege Phase 1 removes, and a staging table plus batch merge would add a second candle write path the phase does not want. Per locked decision D-01 the backfill writes **per-row through the existing `upsert_closed`** (SECURITY DEFINER), batched in page transactions, with row-by-row fallback when a page transaction is rejected and rejected rows counted and logged (SQLSTATE + bar time). No staging table and no set-based/batch write function unless a benchmark shows the one-time run is unacceptably slow. This keeps the Phase 1 guarantee — no runtime role can write `candles` directly — intact through Phase 2.
- **Phase 3:** REST polling only (no WebSockets/`ccxt.pro`, D-01; ROADMAP corrected 2026-12-16). Research rated live behavior MEDIUM confidence, so do NOT close Phase 3 on tests alone: after the code lands, run ingest on the laptop for 24–48 hours, verify bars arrive on time, no duplicates, alerts fire only when expected (Telegram delivery ALERT-02/03), and a deliberate kill is detected; paste observations before verify-work. Cross-exchange mismatch table remains deferred (out of Phase 3 scope per CONTEXT.md; `upsert_closed` WARNINGs are un-catchable from the ingest role).
- **Phase 5:** Metric formulas (Sharpe annualization, drawdown/compounding, intrabar stop-vs-target) are requirements but not yet formulas — pin them with hand-computed fixtures.
- **Phase 6:** Auth transport unresolved (Bearer JWT vs HttpOnly cookie) — pick Bearer JWT per research before building login.
- **Phase 7:** VPS + Netlify deployment and off-VPS backup restore must be proven (not assumed) before Phase 8 starts; verify VPS clock drift and backup storage/restore during implementation.
- **Requirements count:** REQUIREMENTS.md listed "39" but contains 47 v1 IDs; roadmap maps all 47 and the header count is corrected.

### Quick Tasks Completed

| # | Description | Date | Commit | Directory |
|---|-------------|------|--------|-----------|
| 261209-g8u | Add scripts/init-env.sh (random hex passwords) and README quickstart | 2026-12-09 | 6bd7a90 | [261209-g8u-add-scripts-init-env-sh-that-copies-env-](./quick/261209-g8u-add-scripts-init-env-sh-that-copies-env-/) |
| 261215-eew | Fix CR-01 calibration eligibility grain and CR-02 override bypass crash | 2026-12-15 | 386a26f | [261215-eew-fix-cr-01-calibration-eligibility-grain-](./quick/261215-eew-fix-cr-01-calibration-eligibility-grain-/) |

### Verification Log

**Local public-market-data connectivity — 2026-12-05 ~20:45 UTC.** No API keys; public REST only. Script: `scripts/connectivity_test.py` (stdlib only; writes JSON to `/tmp/opencode/connectivity_results.json` by default, override with `CONNECTIVITY_OUT`).

| Exchange | Symbol format | Coins OK | Candles / request | Rate-limit observed |
|----------|---------------|----------|-------------------|---------------------|
| Bybit | `BTCUSDT` (spot) | 8/8 | 200 (limit param) | none exposed in response headers — verify documented v5 limits in Phase 2 |
| OKX | `BTC-USDT` | 8/8 | 300 (limit param) | none exposed in response headers — verify documented v5 limits in Phase 2 |
| Binance | `BTCUSDT` | 8/8 | 500 (limit param) | `X-MBX-USED-WEIGHT-1M: 2` per klines call (weight 2) |

Findings:

- All 24 requests returned HTTP 200. Binance is reachable from this machine on this date — no geo-block here. This does **not** prove reachability from the VPS region; rerun before Phase 7.
- Symbol naming differs only by separator: Bybit/Binance `BTCUSDT`, OKX `BTC-USDT`. All 8 launch coins exist on all three spot markets.
- Every exchange returned the same newest closed 1h candle (2026-12-05 20:00 UTC), and 1h boundaries align on the hour across all three.
- One request covers roughly 8.3 days on Bybit (200), 12.5 days on OKX (300) and 20.8 days on Binance (500). Full history needs pagination in Phase 2.
- Per-request latency ranged ~0.85–8.6 s, with multi-second outliers (Binance SOL: 8.6 s). Ingest needs generous timeouts and retries.
- `data-api.binance.vision` was not needed, but keep it as the documented fallback for a blocked `api.binance.com`.

**Phase 1 money-storage note:** `ccxt` returns OHLCV prices as floats. Convert at the ingestion boundary with `Decimal(str(x))` — never `Decimal(x)`, which bakes the float's rounding error into the Decimal. Prefer storing the exchange's original text where the API/library exposes it. Floats stay acceptable inside indicator math; `Decimal` (or integer-scaled) applies to prices, fees and P&L.

**Phase 2 config freeze — 2026-12-14.** `config/reference_exchanges.toml`, `config/screening_thresholds.toml` and `config/coin_universe.toml` committed. Reference map measured over `volume_window_end` 2026-12-09T00:00:00+00:00 (12 entries; binance 11/12, LINK bybit; TON unmeasurable and unlisted). Thresholds copied from the 02-05 proposal, not recalibrated. Fingerprint `reference=8d841259f18f universe=3fffb7ccbe9e thresholds=5f791921b9fc`. First screener report recorded TON as rejected before TON was removed; the committed universe is 12 coins (8 launch + 4 candidates). Full suite: 244 passed. `config/` stays byte-identical after a screen run.

**Kill drill (real stack + real Telegram) — 2026-12-18.** Rebuilt `cryptocane-app:local`, restarted ingest/jobs. Simulated single-stream kills by inserting overdue `stream_state` via the owner role, then ran the real alert cycle (`run_alert_cycle` → `send_telegram` to chat <redacted-telegram-chat-id>). All four cases passed:

| Case | Action | UTC time | Messages |
|------|--------|----------|----------|
| 1 single-stream kill | SOL/binance/1h overdue inserted | 16:05:26.950 | 1 stalled (`binance:SOL/USDT/1h overdue`) |
| 2 partial-outage folding | BTC/binance/1h added overdue | 16:05:29.008 | 0 (folded into binance outage) |
| 3 restart safety | engines re-created (cooldown in DB) | 16:05:29.333 | 0 (no re-send) |
| 4 recovery | SOL+BTC marked healthy | 16:05:29.594 | 1 recovered (`binance:SOL/USDT/1h recovered`) |

Cooldown persisted across the engine re-create; the BTC stream folded into the existing binance outage instead of a second message; recovery sent once. Test `stream_state` rows cleaned up afterward (legit 4h rows untouched). Same script at `/tmp/kilo/kill_drill.py`.

**Kill drill (real stack + real Telegram) — 2026-12-21.** **Run from this sandbox (host-side), not on the full stack.** The Docker containers could not resolve the exchange hosts (`socket.gaierror: Temporary failure in name resolution`), so no live polling was happening during this drill; the alert cycle was run from the host against the real database and real Telegram. This drill proves the decision logic, the cooldown storage in the DB and message delivery — it does not prove the container-kill chain (stopping the ingest container, alert ~10 min after the missed bar, recovery after restart). `binance:SOL/USDT/1h` inserted overdue, then `binance:BTC/USDT/1h` added overdue (4 s later, inside the cooldown), then both marked healthy. Messages (count per cycle; text from the returned alerts, delivery confirmed by `send_telegram` ok):

| Case | Action | UTC time | Messages |
|------|--------|----------|----------|
| 1 single-stream kill | SOL/binance/1h overdue inserted | 11:45:00 | 1 stalled (`binance:SOL/USDT/1h overdue`) |
| 2 partial-outage folding | BTC/binance/1h added overdue | 11:45:04 | 0 (folded into the binance outage) |
| 3 recovery | SOL+BTC marked healthy | 11:45:09 | 1 recovered (`binance:SOL/USDT/1h recovered`) |

1 message per outage (never one per stream), cooldown suppressed repeats while the outage was open, the BTC stream folded into the SOL outage, recovery sent once. `public.alert_state` kept one record for `binance:SOL/USDT/1h` (alerted 2026-12-21T11:45:01.218 UTC, state recovered); the folded BTC stream never alerted, so it has no record. Stream rows were restored from the stored candles afterward.


**Soak check (2026-12-21) — this environment: zero soak hours logged.**

The soak did **not** run in this environment, so the 2026-12-18 soak numbers (36 streams on time at 1h, zero duplicates, zero alerts, `repair_log` flat) and the "soak started 12:12 UTC" claim belong to the previous session's machine and do not describe this one. Facts checked (2026-12-21 ~12:05 UTC):

- `docker compose ps`: all services (postgres, migrate, api, ingest, jobs) up; postgres/api healthy; ingest/jobs up — but the ingest container could not resolve the exchange hosts (`socket.gaierror: Temporary failure in name resolution`) and was crash-looping until `/etc/hosts` entries for `api.binance.com`, `fapi.binance.com`, `api.bybit.com`, `www.okx.com` were added; live polling resumed only afterwards (stream_state heartbeat updates from ~12:02 UTC).
- `ingest health`: enumerates the 72 launch streams (8 launch coins × 3 venues; rejected candidates LINK/LTC/AVAX/SUI still appear because `ingest health` is a read-only diagnostic over the full config universe). At 12:05 UTC no launch stream is overdue.
- Newest closed 1h bar stored for every launch stream: `2026-12-21T11:00 UTC` (now ~12:05 UTC).
- `docker compose logs --tail 50 ingest`: only the config line (no recent fetch/DNS errors after the workaround).

Conclusion: zero soak hours are logged for this environment. The soak clock must restart on a machine where Docker networking works; re-baseline at 24 streams for 1h (8 launch coins × 3 venues).

## Deferred Items

Items acknowledged and carried forward from previous milestone close:

| Category | Item | Status | Deferred At |
|----------|------|--------|-------------|
| *(none)* | | | |

## Session Continuity

Last session: 2026-12-18
Stopped at: Completed 03-09-SUMMARY.md — awaiting 24–48h live soak + operator provisioning
Resume file: None
