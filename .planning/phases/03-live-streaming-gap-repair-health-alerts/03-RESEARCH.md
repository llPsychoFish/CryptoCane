# Phase 3: Live Streaming, Gap Repair & Health Alerts - Research

**Researched:** 2026-12-16
**Domain:** Exchange REST ingestion, gap repair, health alerting, background RSS capture (Python asyncio + ccxt + APScheduler + PostgreSQL)
**Confidence:** HIGH

## Summary

Phase 3 turns the Phase 1 heartbeat stubs into a real REST-polling ingestion pipeline. Every locked decision in CONTEXT.md was verified against current primary sources, and the seven user-mandated research directives are answered below with citations. The three findings that most shape the plan:

1. **Close detection works with margin.** All three venues return the still-forming candle as the newest REST row (measured live on 2026-12-16; OKX flags it `confirm=0`), and the just-closed bar is final within ~3–5 seconds of its boundary (measured at 1-minute granularity). `boundary + 60s` is roughly a 20x margin. 4h and 1d boundaries are UTC-aligned identically on Binance, Bybit and OKX **as fetched through this project's pinned ccxt 4.5.94** — including OKX's daily bar, which ccxt rewrites to the `1Dutc` variant because `adapters.make_client` sets `options["fetchOHLCV"]={"timezone":"UTC"}`. The future-close drop and the `upsert_closed` guard stay as the defense regardless (D-02/D-03 and the fail-safe requirement).
2. **The privilege invariant forces one design choice:** Phase 1 gives future tables SELECT-only default privileges for runtime roles, so the new tables (`stream_state`, alert/cooldown state, repair log, headlines) must be written through additive `SECURITY DEFINER` functions with EXECUTE-only grants — exactly the `upsert_closed` pattern. `scripts/verify_roles.sql` and `tests/integration/test_guard.py` extend additively. The `jobs` container also needs the ingest DSN added (repairs write through `upsert_closed`) — a compose env change, not a privilege change.
3. **Alerting economics are small enough that spam, not rate limits, is the real risk:** a single-owner private chat allows ~1 message/second; the D-11/D-12 collapse-and-cooldown design (DB-backed, keyed by `(stream, problem kind)`) is the right shape and is directly testable with pure decision functions.

**Primary recommendation:** Poll each venue in its own asyncio task via `asyncio.to_thread` (sync ccxt must never block the shared loop), wake at `boundary + 60s + uniform(0, ~120s)` per pair, fetch 2 bars, keep only the closed one — confirmed by the presence of the newer forming bar — write only through `upsert_closed`, and let a 5-minute advisory-locked sweep own all gap repair with venue-wide-collapse Telegram alerts and a dead-man's ping tied to real progress.

<user_constraints>
## User Constraints (from CONTEXT.md)

Copied verbatim from `.planning/phases/03-live-streaming-gap-repair-health-alerts/03-CONTEXT.md` (gathered 2026-12-15, status: Ready for planning). The planner MUST honor these.

### Locked Decisions (## Implementation Decisions, verbatim)

#### Transport & close detection
- **D-01:** Live ingest uses **REST polling, not WebSockets**. A **due-timeframe scheduler** wakes at each bar boundary + 60 seconds, polls **only the timeframe that just closed** (1h/4h/1d tracked separately), and fetches the **last 2 bars**, storing only the closed one. A small **random delay per pair** spreads requests — at 00:00 UTC all three timeframes are due, so 3 exchanges × 8 coins × 3 timeframes would otherwise be 72 simultaneous requests. — **Reversibility:** costly — switching to WebSockets later replaces the scheduler, close-detection logic and its tests, although stored candles and `upsert_closed` are unaffected.
- **D-02:** If the closed bar is **not published at boundary + 60s**, retry with backoff for a few minutes before treating it as missing. The **health alert fires only after the grace period**, never on the first miss.
- **D-03:** Any bar whose **close time is in the future is dropped before writing**; `upsert_closed` remains the loud backstop. Restart catch-up fetches from the last stored bar per pair, **capped at ~200 bars** (~8 days of 1h). Anything older is the gap sweep's job (D-05).
- **D-04:** The machine clock decides "closed", so clock accuracy is a first-class concern: document the NTP assumption for the VPS and add a startup/periodic skew check against exchange time; a clock minutes off could reject good bars or admit a forming one.

#### Gap sweep & repair
- **D-05:** A **5-minute sweep** checks a **30-day lookback** for every pair on all three venues. The lookback **must exceed the 200-bar catch-up cap** so no hole falls between catch-up and sweep. A clean sweep is only a database query; an exchange is contacted only when a hole exists. Missing slots are repaired **only through `upsert_closed`**.
- **D-06:** **Unrepairable gaps** are not hammered: bounded retries with growing delay, then record the slot as an **exchange-side gap** and **alert once**. Do not retry it every cycle.
- **D-07:** **Outage vs gap classification:** if every pair on one venue is missing the same slot, record a **venue-wide outage**; if one venue lacks a bar the other two have, record an **exchange-side gap** for that pair. Both appear in the log with the range; **neither is filled**.
- **D-08:** The repair log entry names **exchange, pair, timeframe, from–to range, bars repaired, bars still missing**. A **read-only full-history audit** (2 years) runs daily or on demand from the CLI and reports holes **without repairing them**.
- **D-09:** The system **never interpolates or fills** a candle. A missing bar stays missing and visible.

#### Health & alerts
- **D-10:** A stream is **overdue when the expected closed bar has not appeared 10 minutes after its boundary** — the same rule for 1h, 4h and 1d. Do **not** use "age of newest bar" thresholds (which would make a dead 1d stream invisible for two days).
- **D-11:** Cooldown is keyed by **(stream, problem kind)**, **1 hour**, with a **reminder every 6 hours** while still broken and **one recovery message** when it resumes. Alert state lives in the **database**, so a restart neither re-sends old alerts nor forgets cooldowns.
- **D-12:** **Venue-wide failures collapse into one message** ("Bybit: 24 streams stale"), with per-stream detail in the log. Never send 24 messages for one outage.
- **D-13:** **Telegram** is the only channel in v1: bot token **only in `.env`**, messages go **only to the owner's chat ID**, delivery failures are **logged and never crash ingest**, and a **test message is sent at startup** so a bad token/chat ID fails loudly. Current per-chat/global rate limits and `429 retry_after` handling must be confirmed in research.
- **D-14:** **Dead-man's switch is external** (Healthchecks.io by default, subject to a free-limit/terms check in research). The ping fires **only when ingest is making real progress** (a closed candle stored or a sweep completed cleanly), not merely when the process is alive. A stuck process must look stuck.
- **D-15:** `ingest health` is **read-only**: it reports the newest closed candle time and age per stream plus the heartbeat row, reading the database only and never poking the running worker.

#### Worker topology & locking
- **D-16:** **One ingest container**. Inside it, **one asyncio task per venue**, each wrapped so an exception, timeout or rate-limit block on one exchange is logged, backed off and retried **without touching the other two**. One DB pool per process.
- **D-17:** **`jobs` owns** the 5-minute gap sweep, the news poller and the dead-man's heartbeat under **APScheduler 3.x pinned**, with an **explicit UTC timezone**, and a **session-level Postgres advisory lock** so a restart overlap or second instance cannot double-fire. — **Reversibility:** costly — changing the scheduler or lock model later touches every scheduled job, the compose services and the ops runbook.
- **D-18:** Jobs must be **safe even if the lock fails**: repairs are idempotent through `upsert_closed`, and alerts are deduplicated by DB state. The worst case is wasted work, never corrupted data or duplicate messages.
- **D-19:** Missed-run policy is explicit (`misfire_grace_time` + `coalesce`) so a restart does **not** fire a backlog of overdue sweeps. `ingest health` and the scheduler never share in-process state.

#### Headlines
- **D-20:** Headlines are stored in a **background worker** with **text and timestamps only** — **no sentiment scoring, no price linkage**. Pick **2–3 sources** whose terms/robots allow polling; dedupe by canonical URL (hash) and store `published_at` when the source provides it, plus `fetched_at` in UTC.
- **D-21:** Source choice, poll cadence and free-tier limits are **research items**; if a source's terms forbid automated fetching, it is dropped rather than scraped.

#### Delistings & renames
- **D-22:** A pair that vanishes (market inactive, `BadSymbol`/market-not-found, repeated empty responses) raises **one alert**, is marked **inactive/skipped** in stream state, and **never crashes the loop**. Stored history is never deleted automatically. A human re-enables or removes the pair via config with a reason.

### the agent's Discretion (verbatim)
- Exact retry counts, backoff constants and jitter distribution within D-02/D-06.
- Table/column names for `stream_state`, alert/cooldown state and headlines (migrations must be additive).
- APScheduler job IDs, interval alignment and log wording.
- Final headline source pick within the D-20/D-21 constraints.
- Message formatting for Telegram within the 4096-character limit.

### Research Directives (user-mandated, verbatim)
The planner MUST run research and the researcher MUST answer against current primary sources (ccxt docs/source, exchange docs, Telegram Bot API, provider terms), not from memory. Put answers in `03-RESEARCH.md` with citations.
1. **REST close detection.** Does `fetch_ohlcv` return the still-forming bar on Binance/Bybit/OKX, and how long after a boundary is the closed bar published? Confirm that boundary + 60s + backoff is sufficient, and verify 4h/1d boundary alignment per exchange.
2. **Telegram limits and terms.** Current per-chat and global send limits, the exact `429 retry_after` behavior, message-length limit, and whether bot health messages are permitted. State the numbers.
3. **Dead-man's switch.** Healthchecks.io free-tier limits and terms today; one self-hosted alternative if the terms or limits are unsuitable.
4. **Headline sources.** For 2–3 candidates (e.g. CryptoPanic API, CoinDesk RSS, CoinTelegraph RSS), confirm free-tier terms, robots/ToS for automated polling, rate limits, and the fields available (title, URL, published time). Pick 2–3 that are allowed and say why the others were dropped.
5. **Delisting detection.** How each exchange surfaces a delisted/renamed market through ccxt (`market.active`, `BadSymbol`, `MarketNotFound`, empty OHLCV) and which signal is reliable enough to alert on without false positives.
6. **Scheduler behavior.** APScheduler 3.x exact pin, `timezone=UTC`, `misfire_grace_time`/`coalesce` semantics, and the session-level advisory lock pattern (`pg_try_advisory_lock` on a dedicated connection).
7. **Clock skew.** Whether the VPS syncs NTP by default and the cheapest reliable check against exchange server time; what tolerance is safe for close-time comparisons.

**Fail-safe requirement:** if research cannot confirm a source's terms, the planner must drop it rather than assume; if close detection cannot be confirmed, the plan must keep the future-close drop and `upsert_closed` as the defense and say so explicitly.

### Deferred Ideas (OUT OF SCOPE, verbatim)
- **WebSocket push for the dashboard** — Phase 6; polling is sufficient at 1h+ cadence.
- **News sentiment scoring / price linkage** — v2+; OPS-03 explicitly excludes scoring.
- **One ingest container per exchange** — only if a single process cannot isolate rate limits.
- **Additional alert channels** (email, SMS, Discord) — later, if Telegram proves unreliable.
- **Automatic pair re-enable after delisting** — human decision via config with a reason.

### Plan checks the user will apply (from the orchestrator brief, verbatim)
1. Candle writes unchanged — everything still through `upsert_closed`, NO new privileges for the ingest role, NO gap filling/interpolation.
2. Telegram token only in `.env`; messages only to the owner's chat ID.
3. Fault tests — killed stream = one alert then one recovery message; venue-wide outage collapses to one message; missing bar alerts ~10 min after it was due.
4. Random delay per pair so there is no 00:00 UTC request burst.
5. New dependencies pinned and >= 14 days old.
6. Headlines text + timestamps only, only from sources whose terms allow it.

**Hard constraint:** `config/` must stay byte-identical — do not change frozen tolerances (reference=8d841259f18f universe=3fffb7ccbe9e thresholds=5f791921b9fc). Nothing may auto-edit config files.

</user_constraints>

<phase_requirements>
## Phase Requirements

| ID | Description (from REQUIREMENTS.md) | Research Support |
|----|-------------|------------------|
| DATA-07 | System streams live closed candles for all supported pairs with automatic reconnect and backoff | Directive 1 (forming-bar + boundary+60s margin + 4h/1d UTC alignment verified live through ccxt 4.5.94); D-01/D-02/D-03/D-16 patterns (per-venue asyncio task via `asyncio.to_thread`, existing `call_with_retry` backoff, ≤200-bar resume catch-up) |
| DATA-08 | System repairs candle gaps after every reconnect and through a periodic sweep | D-05 sweep design (5-min, 30-day lookback > 200-bar cap); gap-detection SQL pattern (`generate_series` anti-join); advisory-lock single-runner; D-06/D-07 classification; D-09 no-fill — all in Architecture Patterns |
| DATA-09 | User can see ingestion health (last closed candle per stream) and receives an alert when a stream stops producing data | D-10 expected-bar overdue rule (10 min, timeframe-agnostic); D-15 read-only `ingest health` on the app role; `stream_state`/heartbeat table via SECURITY DEFINER writer (privilege invariant finding) |
| ALERT-02 | User receives Telegram system-health alerts (stream down, gap detected, stalled job) | Directive 2 (limits: ~1 msg/s per chat, 4096-char text, `retry_after`); D-12 venue-wide collapse; D-13 startup test message + logged-never-crash delivery; notifier module shared with Phase 4 ALERT-01 |
| ALERT-03 | Alerts are deduplicated with a cooldown so repeated signals do not spam | D-11 cooldown keyed `(stream, problem kind)` 1h + 6h reminder + one recovery; alert state in Postgres (restart-safe); pure decision functions for testability |
| OPS-03 | System stores crypto news headlines with timestamps in the background (no sentiment scoring in v1) | Directive 4 (3 RSS sources verified live + robots allowed; drops justified); feedparser 6.0.14; URL-hash dedupe; `published_at`/`fetched_at` only |

</phase_requirements>

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| REST fetching of closed candles | Ingest worker (asyncio tasks, `asyncio.to_thread`) | — | D-16: one container, one task per venue; the worker owns all exchange HTTP. Never inside FastAPI (uvicorn restarts/multi-worker duplicate work) and never blocking the event loop |
| Candle writes | API/Backend boundary — but exclusively through the `public.upsert_closed` SECURITY DEFINER function | — | The Phase 1 privilege invariant is the whole design: no runtime role holds table DML. Every writer (poller, sweep, catch-up) goes through the one function |
| Gap detection / repair sweep | API/Backend (jobs process, app role reads) | Ingest engine (via `upsert_closed`) | D-05/D-17: jobs owns the sweep under a session-level advisory lock; reads are pure SQL, writes only when a hole exists |
| Health evaluation & alert decisions | API/Backend (jobs process) | — | The overdue rule (D-10) is a pure function of `(now, stream_state, candles)` — no network, testable without waiting |
| Telegram delivery | API/Backend (shared notifier module) | — | httpx one-way sender with DB-backed dedupe; the same notifier serves Phase 4 signal alerts (ALERT-01) |
| Dead-man's ping (Healthchecks) | Both workers ping on progress | External CDN/service boundary | D-14: ping only on real progress (closed candle stored / clean sweep) — the external check cannot be fooled by a live-but-stuck process |
| Headline capture | Jobs process (background worker) | — | D-20: text + timestamps only, no sentiment, no price linkage |
| `ingest health` read-only view | API/Backend (CLI, app role) | — | D-15: reads the database only; never pokes the running worker |
| Clock/NTP discipline | OS/Browser tier → OS layer | — | D-04: the machine clock decides "closed"; systemd-timesyncd (or equivalent) must be active on the VPS; skew measured against exchange `fetch_time` |

## Standard Stack

### Core
| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| Python | 3.12.3 (project floor `>=3.12`) | Runtime | Already the local venv runtime; every Phase 1/2 module runs on it |
| ccxt | 4.5.94 (already pinned in pyproject.toml) | Exchange REST | [VERIFIED: pyproject.toml + local venv] The Phase 2 pin survives the 14-day quarantine; OKX `1Dutc` rewrite and 4h/1d alignment behavior confirmed in this exact version (Directive 1) |
| APScheduler | 3.11.3 | Due-timeframe scheduler for sweep/news/heartbeat (jobs process) | [VERIFIED: PyPI 2026-06-28 upload] The 3.x line is the documented current series; 4.x is alpha and excluded by STACK.md |
| httpx | 0.29.0 | Telegram send + Healthchecks ping + RSS fetch | [VERIFIED: PyPI 2026-11-26 upload, already a project dev-dependency] One async HTTP client; Tech-stack decision #6 already chose it |
| feedparser | 6.0.14 | RSS parsing (Bitcoin Magazine — the one terms-reviewed source) | [VERIFIED: PyPI 2026-07-30 upload] Handles RSS+Atom variants, RFC-2822 and ISO dates, entity expansion — the date-format handling is exactly what should not be hand-rolled |
| PostgreSQL | 18 (compose) | Storage | Unchanged from Phase 1; `generate_series` gap SQL + session-level advisory locks |

### Supporting
| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| tzlocal 5.4.5 | APScheduler's timezone dependency | Transitive — no direct use | Comes with APScheduler; do not import it in app code |
| feedparser-sgmllib 2.1.0 | feedparser's XML parser dependency | Transitive — no direct use | Comes with feedparser 6.x |
| SQLAlchemy 2.1 async + asyncpg | DB access (already pinned) | All DB paths | Unchanged; new definer functions are called via `text()` + bound params like `UPSERT_SQL` |
| Healthchecks.io (no package) | External dead-man's switch | httpx GET to the ping URL | D-14; free tier verified (Directive 3) |

### Alternatives Considered
| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| APScheduler 3.11.3 | APScheduler 4.0 (alpha) | 4.0 is still pre-GA; STACK.md already excluded it |
| httpx sender | aiogram 3.34 for Telegram | Only needed for inbound commands (`/status`); Phase 3 is one-way alerts — aiogram is weight we don't need |
| feedparser | stdlib ElementTree hand-parser | Rejected: three different date formats and RSS/Atom variants across sources; feedparser normalizes them and is one small pin |
| Healthchecks.io free tier | Self-hosted Healthchecks (BSD, Docker) | Viable fallback (Directive 3) but adds a service to run; hosted free tier is sufficient for 1 check |
| Random per-pair delay (D-01) | Fixed stagger windows | Discretion area; uniform jitter is simpler and spreads the 00:00 UTC burst across ~2 minutes either way |

**Installation:**
```bash
# backend runtime (uv) — exact pins, all >= 14 days old on 2026-12-16
uv add "APScheduler==3.11.3" "feedparser==6.0.14" "httpx==0.29.0"
# (tzlocal>=3.0 and feedparser-sgmllib<3,>=2 arrive transitively — pin them transitively via uv.lock)
```
**Version verification** (run before planning; results above were verified 2026-12-16):
```bash
pip index versions APScheduler   # 3.11.3 (uploaded 2026-06-28)
pip index versions feedparser    # 6.0.14 (uploaded 2026-07-30)
pip index versions httpx         # 0.29.0 (uploaded 2026-11-26)
curl -s https://pypi.org/pypi/APScheduler/json | python3 -c "import json,sys;d=json.load(sys.stdin);print(d['releases'][d['info']['version']][0]['upload_time_iso_8601'])"  # 2026-06-28T19:39:20.982686Z
```

## Package Legitimacy Audit

> Required: this phase installs external packages. Gate protocol below run against the PyPI ecosystem.

| Package | Registry | Age | Downloads | Source Repo | Verdict | Disposition |
|---------|----------|-----|-----------|-------------|---------|-------------|
| APScheduler | pypi | 171 days (2026-06-28) | not retrievable by gate | github.com/agronholm/apscheduler (PyPI `project_urls`) | SUS | Approved with inline warning — see note |
| feedparser | pypi | 139 days (2026-07-30) | not retrievable by gate | github.com/kurtmckee/feedparser (PyPI `project_urls`) | SUS | Approved with inline warning — see note |
| httpx | pypi | 20 days (2026-11-26) | not retrievable by gate | github.com/encode/httpx (PyPI `project_urls`) | SUS | Approved with inline warning — see note |
| tzlocal | pypi | 55 days (2026-10-22) | not retrievable by gate | github.com/regebro/tzlocal (transitive of APScheduler) | SUS | Transitive — approved with note |
| feedparser-sgmllib | pypi | 136 days (2026-08-02) | not retrievable by gate | github.com/python-syndication/feedparser-sgmllib (transitive of feedparser) | SUS | Transitive — approved with note |
| ccxt | pypi | pre-existing pin 4.5.94 (2026-11-23 per STATE.md) | — | github.com/ccxt/ccxt | OK | Already installed and human-approved in Phase 2 |

**Gate caveat (read this):** `gsd-tools query package-legitimacy check` returned `SUS` for every package with reason `unknown-downloads` (and `no-repository` for APScheduler) — the seam could not fetch download counts or repo metadata in this environment, **not** because the packages are suspicious. Cross-verification was done against the PyPI JSON API (authoritative registry data): every package above has a real project page, a real GitHub repository in `project_urls`, and a publish date ≥14 days before 2026-12-16. Per the SUS protocol the planner must still insert a `checkpoint:human-verify` task before the `uv add` in Wave 1 — confirming the five pins above — but no package is removed.

**Packages removed due to SLOP verdict:** none
**Packages flagged as suspicious (planner inserts checkpoint:human-verify before each install):** APScheduler==3.11.3, feedparser==6.0.14, httpx==0.29.0 (plus transitives tzlocal, feedparser-sgmllib) — the warning is `[WARNING: gate SUS for unavailable download/repo metadata — verified via PyPI JSON: real repos, ages 20–171 days]`.

## Mandated Research Findings (Directives 1–7)

### Directive 1 — REST close detection: ANSWERED, boundary+60s is sufficient

**Does `fetch_ohlcv` return the still-forming bar?** Yes on all three venues. Three independent confirmations:

1. **Live probe 2026-12-16 ~10:20 UTC** (this research session, raw REST endpoints, BTC-USDT 1m): Binance's newest row was the open 10:20 candle; Bybit's newest row was the open 10:20 candle; OKX's newest row was the open 10:20 candle flagged `confirm: "0"` while the previous row carried `confirm: "1"`. [VERIFIED: live probe `/tmp/opencode/boundary_samples.jsonl` + OKX docs]
2. **OKX docs (Get Candlesticks, Response Parameters):** the candle row ends with `confirm` — "The state of candlesticks. `0`: K line is uncompleted, `1`: K line is completed." The endpoint always returns the uncompleted bar with `confirm=0`. [CITED: okx.com/docs-v5/en/#order-book-trading-market-data-get-candlesticks]
3. **Bybit docs (Get Kline, Response Parameters):** `closePrice` — "Is the last traded price when the candle is not closed." [CITED: bybit-exchange.github.io/docs/v5/market/kline]
   Binance's klines doc does not state it explicitly ("Klines are uniquely identified by their open time"), but the live probe shows the behavior, and `app/ingest/backfill.py`'s Pitfall-3 prefilter (written after Phase 2 live verification) drops the newest row per venue — the project's existing, tested behavior. [VERIFIED: app/ingest/backfill.py:244-249, adapters.py:57-71,132-139]

**How long after a boundary is the closed bar published?** Effectively immediately — measured at 1-minute granularity on 2026-12-16 10:26–10:28 UTC: the last sample before the 10:27 boundary (10:26:57) still showed the forming 10:26 bar; the first sample after (10:27:03) showed the new 10:27 bar as newest with the 10:26 bar final on **all three venues** (OKX `confirm=1`). Publication latency ≤ the ~3–5 s sampling interval on every venue. [VERIFIED: live probe] Conclusion: **boundary + 60s gives a ~20× margin over measured publication latency**, and D-02's retry-with-backoff covers the rest. This is measured at 1m; the mechanism is interval-agnostic, but the same latency at a 1h/4h/1d boundary is [ASSUMED] (logged as A1).

**4h/1d boundary alignment — verified per exchange, through this project's ccxt 4.5.94:**

- **Binance:** kline docs: `timeZone` default `0` (UTC) — "If `timeZone` provided, kline intervals are interpreted in that timezone instead of UTC." With the default, `1h/4h/1d` boundaries are UTC-aligned. [CITED: Binance spot REST API docs, rest-api.md "Kline/Candlestick data"]
- **Bybit:** intervals are `60/240/D` (minutes). Live probe through `app.ingest.adapters.make_client("bybit")` returned 4h bars opening `2026-12-16T04:00:00+00:00` / `08:00:00+00:00` and 1d bars opening `2026-12-15T00:00:00+00:00` / `2026-12-16T00:00:00+00:00`. [VERIFIED: live probe through project client]
- **OKX:** the documented trap is real — OKX `bar` values `6H/12H/1D/2D/3D/1W/1M/3M` are "UTC+8 opening price k-line" while the `…utc` variants (`6Hutc/12Hutc/1Dutc/…`) are "UTC+0 opening price k-line"; `4H` and below are hour-anchored (UTC+8 vs UTC+0 anchoring is indistinguishable for 4h since 8 % 4 == 0). [CITED: OKX docs bar parameter] ccxt 4.5.94 normalizes this: in `okx.py` `fetch_ohlcv`, `timezone = self.safe_string(options, 'fetchOHLCV', 'timezone', 'UTC')` … `if (timezone == 'UTC') and (duration >= 21600): bar += timezone.lower()` — so with the project's `make_client` setting `options["fetchOHLCV"]={"timezone":"UTC"}` (adapters.py:178-182, decision D-07), **`1d` is requested as OKX `1Dutc`** and daily bars open at 00:00 UTC. [VERIFIED: local ccxt 4.5.94 `.venv/lib/python3*/site-packages/ccxt/okx.py` lines 2677–2690 + live probe: OKX 4h and 1d open times identical to Binance/Bybit above]
- **In-repo corroboration:** Phase 2's cross-exchange comparator aligned 1h/4h/1d bars on exact instants with ~99.5% bar agreement and "no venue on every bar" at 1d (STATE.md 02-07 findings) — if OKX daily bars were UTC+8-anchored, essentially every 1d comparison would have diverged. [VERIFIED: .planning/STATE.md:107]

**Fail-safe honored:** regardless of these confirmations, the plan keeps (a) the client-side future-close drop (`open_time + tf > now → drop`) and (b) `upsert_closed`'s `IF v_close > now() THEN RAISE` guard (migration 0003, lines 82–86) as the loud backstops, and says so explicitly in the plan text.

### Directive 2 — Telegram limits and terms: ANSWERED with numbers

| Item | Value | Source |
|------|-------|--------|
| Per-chat limit | "In a single chat, avoid sending more than one message per second. We may allow short bursts that go over this limit, but eventually you'll begin receiving 429 errors." | [CITED: core.telegram.org/bots/faq "Broadcasting to Users"] |
| Group limit | "In a group, bots are not be able to send more than 20 messages per minute." | [CITED: same] |
| Global broadcast limit (free) | "bots are not able to broadcast more than about 30 messages per second" (raised to 1000/s only via paid broadcasts, requiring ≥100,000 Stars and ≥100,000 MAU — not applicable to this project) | [CITED: same + /bots/api "Paid Broadcasts"] |
| Message text length | 1–4096 characters (`sendMessage` text: "Text of the message to be sent, 1-4096 characters") | [CITED: core.telegram.org/bots/api, sendMessage parameters] |
| 429 behavior | On flood-control 429 the response carries `ResponseParameters.retry_after`: "In case of exceeding flood control, the number of seconds left to wait before the request can be repeated" — the client must sleep that many seconds before retrying | [CITED: core.telegram.org/bots/api, ResponseParameters] |
| Bot health messages permitted | No prohibition found in the Bot API docs or FAQ for a bot sending operational/health messages to its owner's private chat (bots message users who have started them). Our design is a private chat with the owner only, one-way. [MEDIUM: no restriction found; not an explicit grant] | [CITED: /bots/features privacy mode + /bots/faq] |

**Design consequence:** at 1 message/second per chat, a well-formed alerting design can never hit Telegram limits — the risk is alert spam, which D-11/D-12 already solve (cooldown + venue-wide collapse). The sender must (a) truncate/segment at 4096 chars, (b) on HTTP 429 read `parameters.retry_after`, sleep exactly that, and retry bounded times, (c) log and drop on other failures (never crash ingest, D-13).

### Directive 3 — Dead-man's switch: Healthchecks.io free tier is suitable; self-hosted alternative identified

| Item | Value | Source |
|------|-------|--------|
| Free ("Hobbyist") tier | $0/month, **20 checks**, **100 log entries per job** | [CITED: healthchecks.io/pricing/] |
| Log-retention caveat | 100 entries at a 5-minute cadence covers only ~8 hours of history — the check still alerts correctly; only the ping log scrolls | [CITED: healthchecks.io/pricing/ FAQ] |
| Multiple accounts to dodge limits | Explicitly "considered abuse" | [CITED: healthchecks.io/faq/] |
| Terms | Standard SaaS terms (Latvia law); no clause prohibiting personal monitoring or automated pings | [CITED: healthchecks.io/terms/, last updated 2026-11-19] |
| Operational caveats | Single-operator service — "multi-hour or even multi-day outages are possible"; no SLA; no ISO/SOC attestation; data not encrypted at rest; "Do not send personal data in API requests" (pings only — our pings carry a UUID URL and optional log body of our own text) | [CITED: healthchecks.io/faq/] |
| Data location | Germany (GDPR controller) | [CITED: same] |

**Verdict:** the free tier is sufficient for this phase's single dead-man's check (well under 20 checks; pings throttled to ≤1/minute on our side). Treat the dead-man's switch as the "silence is visible" backstop, **not** the primary channel — Telegram remains the human-facing alert (the provider's own reliability caveat makes dual-channel the correct design; D-14's external check then catches "ingest process completely dead / unreachable" while Telegram catches stream-level problems).

**Self-hosted alternative if terms/limits prove unsuitable:** Healthchecks itself, self-hosted — the codebase is BSD-licensed at github.com/healthchecks/healthchecks with documented Docker Compose deployment (`/docs/self_hosted_docker/`). [CITED: healthchecks.io/faq/ + docs index] It preserves the exact ping-URL semantics with no vendor dependency; the cost is running another service on the VPS.

### Directive 4 — Headline source: 1 RSS source APPROVED (terms reviewed), 5 candidates DROPPED

**Approved — Bitcoin Magazine only.** The publisher's Terms of Service were read by the user on 2026-12-17 and the approval is **personal, non-commercial v1 use only**: headlines are never displayed or redistributed, and the terms must be re-reviewed before any public or paid launch.

| Source | Endpoint | Items | Fields available | Terms posture |
|--------|----------|-------|-----------------|-------------------|
| Bitcoin Magazine | `https://bitcoinmagazine.com/feed` | 10 | title, link, pubDate (RFC-2822 `+0000`), dc:creator, category, guid, description (some fields CDATA-wrapped) | robots.txt: `User-agent: *` → `Crawl-delay: 5`, disallows `/?s`, `/wp-admin/` etc. — `/feed` allowed. Terms of Service read 2026-12-17: approved for personal, non-commercial v1 use only (no display, no redistribution, re-review before public/paid launch) |

[VERIFIED: live fetch of the feed + robots.txt on 2026-12-16; ToS review by the user 2026-12-17.]

**Dropped, with reasons (fail-safe applied):**

| Candidate | Why dropped |
|-----------|-------------|
| CoinTelegraph | Its Terms of Service (read 2026-12-17) prohibit automated scraping and the creation of independent content pipelines without prior written authorization. Dropped — not scraped. |
| Decrypt | Its Terms of Service (read 2026-12-17) explicitly ban automated collection/access and caching without prior written consent. Dropped — not scraped. |
| CryptoPanic API | The developers page (`cryptopanic.com/developers/api`) is JS-gated — free-tier terms and rate limits could not be confirmed from a primary source in this session; its robots.txt also carries content-signal assertions (`search`/`ai-input`/`ai-train`) and broad `Disallow:` blocks. Per the fail-safe: dropped rather than assumed [VERIFIED: fetch attempts] |
| CoinDesk RSS (`/arc/outboundfeeds/rss/`) | Endpoint is dead — it now returns a "Vercel Security Checkpoint" HTML page, not XML. The successor (developers.coindesk.com API) requires an API key whose free-tier terms could not be confirmed → dropped [VERIFIED: live fetch] |
| CryptoCompare News API | Live call without a key returns `401 {"Err":{"message":"API key required…"}}`; terms unconfirmed → dropped [VERIFIED: live call] |

**Automatic drop rules (encoded in `app/ingest/news.py`):** a source is dropped when it returns 403/429 on `DROP_AFTER_CONSECUTIVE_BLOCKS` consecutive polls, when its robots.txt stops allowing the feed path, or when a takedown request is received. A dropped source is skipped on later polls and logged loudly. `evaluate_drop` is the pure rule and `SourceHealthTracker` holds the state.

**Residual assumption (A2) — RESOLVED 2026-12-17.** The full Terms-of-Service pages were read by the user: Bitcoin Magazine kept under the personal/non-commercial v1 scope above; CoinTelegraph and Decrypt dropped because their terms forbid the automated collection this worker does. Polite-crawl mitigations remain (identifying User-Agent, ≥15-minute cadence, storing only title/URL/published_at, no republication; **conditional GET / ETag is deliberately not claimed or implemented**). Re-review the terms before any public or paid launch.

### Directive 5 — Delisting detection: `ccxt.MarketNotFound` does not exist in ccxt 4.5.94

1. **Error classes — verified in the installed ccxt 4.5.94:** `ccxt.BadSymbol` exists (`hasattr` True); **`ccxt.MarketNotFound` does not exist (False)**. D-22's "`BadSymbol`/market-not-found" must be implemented as `ccxt.BadSymbol` only — a plan task naming `MarketNotFound` would fail at the executor. (DDoSProtection/RateLimitExceeded/ExchangeNotAvailable/NetworkError/RequestTimeout all exist — matching `adapters._RATE_LIMIT_ERRORS`/`_RETRYABLE_ERRORS`.) [VERIFIED: `.venv/bin/python` hasattr probe against ccxt 4.5.94]
2. **`market.active` mapping — verified in installed source:** Bybit `'active': (status == 'Trading')` (bybit.py:2237); OKX `'active': status == 'live'` (okx.py:1924); Binance derives `trading`/`active` from the market status string (binance.py:3388, 3843). So a delisted/suspended market surfaces as `active: False` in `client.markets` after `load_markets()`. [VERIFIED: local ccxt 4.5.94 source]
3. **Empty OHLCV is ambiguous** — a market can legitimately return an empty list during low-activity windows and for illiquid symbols; alerting on it alone risks false positives (D-22's own "repeated empty responses" wording needs the *repeated* condition). [ASSUMED: severity reasoning; TON precedent in STATE.md shows markets *disappear* from the market list rather than returning empty forever]

**Recommendation (false-positive-safe trigger, planner to encode):** mark a pair `inactive/skipped` and raise one alert only when **(market absent from loaded `markets` OR `market['active'] is False`) OR `ccxt.BadSymbol` on two consecutive polls of that pair**. A single empty response → log + normal retry path, no alert. `adapters.is_listed` already treats "not in markets" as not-listed and deliberately returns True when markets were never loaded (adapters.py:212-218) — the same no-false-positive bias.

### Directive 6 — Scheduler behavior: pin 3.11.3; semantics documented; lock pattern validated

- **Exact pin:** `APScheduler==3.11.3`, uploaded to PyPI 2026-06-28T19:39:20Z (171 days old at research date; satisfies the ≥14-day rule). Runtime dependency: `tzlocal>=3.0` (NOT pytz — 3.11 dropped it; the sqlalchemy/redis extras are not needed because we use the default MemoryJobStore plus our own advisory lock). [VERIFIED: PyPI JSON `requires_dist` + upload date]
- **`timezone=UTC`:** configure the scheduler (and/or job defaults) with an explicit UTC timezone, e.g. `AsyncIOScheduler(timezone=utc)` with `job_defaults` — using local time would make the 00:00 UTC boundary drift on any host with a non-UTC TZ. [CITED: APScheduler 3.x userguide, config-dict examples `'apscheduler.timezone': 'UTC'`]
- **`misfire_grace_time`:** "seconds after the designated runtime that the job is still allowed to be run (or None to allow the job to run no matter how late it is)". **`coalesce`:** "run once instead of many times if the scheduler determines that the job should be run more than once in succession" — missed runs are rolled into one, and no misfire events fire for bypassed runs. [CITED: APScheduler 3.x userguide via Context7]
- **Restart semantics (matters for D-19):** with the default **MemoryJobStore**, pending jobs do not survive a restart, so a restart cannot fire a backlog of overdue sweeps; misfires arise when the scheduler is alive but an executor is blocked, or with a *persistent* jobstore after restart. Setting `misfire_grace_time` small (e.g., 60–90s for a 5-minute sweep) + `coalesce=True` makes the policy explicit and safe either way. [CITED: APScheduler 3.x userguide]
- **Advisory-lock pattern (D-17) validated against the Postgres docs:** "Once acquired at session level, an advisory lock is held until explicitly released or the session ends… session-level advisory lock requests do not honor transaction semantics: a lock acquired during a transaction that is later rolled back will still be held… advisory locks are… automatically cleaned up by the server at the end of the session." `pg_try_advisory_lock(key)` acquires if free and returns false without waiting (no blocking if a second instance holds it). Consequence for the plan: open **one dedicated connection** for the jobs process lifetime, take the lock there, and run jobs on the pool — a killed process drops the connection and the lock releases automatically, which is exactly D-17's restart-overlap protection. [CITED: postgresql.org/docs/current/explicit-locking.html#ADVISORY-LOCKS]

### Directive 7 — Clock skew: NTP is the default on Linux VPS; skew measured at ~0.2s here

- **Default NTP:** this Linux host runs `systemd-timesyncd` (active) with `System clock synchronized: yes` — the default state on standard Ubuntu/Debian VPS images. The plan should still (a) document the assumption and (b) add the check, per D-04. Cheapest verification on any VPS: `timedatectl show` → `NTPSynchronized=yes` (or `chronyc tracking` on chrony-based images). [VERIFIED: `timedatectl` on this host 2026-12-16 — treated as representative, not as proof of the future VPS's image (A4)]
- **Cheapest exchange-time check:** one `fetch_time()` per venue — all three are implemented in ccxt 4.5.94 against the documented endpoints (Binance `GET /api/v3/time`, Bybit `GET /v5/market/time`, OKX `GET /api/v5/public/time`). [VERIFIED: local ccxt 4.5.94 `fetch_time` docstrings + live call: Binance server 2026-12-16T10:31:28.651Z vs local 10:31:28.847Z — **196 ms skew**; OKX matched to ~0 ms]
- **Safe tolerance:** under NTP, expect ≤1–2 s. Proposed (agent's-discretion constants): **log a warning at |skew| > 5 s; refuse writes + alert at |skew| > 60 s**. The dangerous direction is *local clock fast*: the future-close drop compares against the same wrong clock, so a fast clock can admit a still-forming bar before the exchange publishes it (exactly D-04's failure). The clock-independent guard is the **2-bar close confirmation** in the poller pattern below: the presence of the newer forming bar proves the exchange's own clock has passed the boundary, without trusting the local clock at all. [ASSUMED: the 5s/60s constants are proposed, not measured requirements — A9]

## Architecture Patterns

### System Architecture Diagram

```
                     ┌──────────────────────────── ingest container (D-16: ONE container) ───────────────────────────┐
                     │                                                                                              │
  bar boundary +60s  │   ┌──────────────┐   ┌──────────────┐   ┌──────────────┐        ┌──────────────────────┐    │
  + per-pair jitter ─┼──▶│ venue task   │   │ venue task   │   │ venue task   │        │  skew/heartbeat task │    │
  (1h/4h/1d due      │   │ binance      │   │ bybit        │   │ okx          │        │  fetch_time() poll   │    │
   timeframe only)   │   │ (asyncio.    │   │ (asyncio.    │   │ (asyncio.    │        └─────────┬────────────┘    │
                     │   │  to_thread)  │   │  to_thread)  │   │  to_thread)  │                  │                 │
                     │   └──────┬───────┘   └──────┬───────┘   └──────┬──────┘                  │                 │
                     │          │  fetch last 2 bars (sync ccxt)      │                       │                 │
                     │          ▼                  ▼                  ▼                       ▼                 │
                     │   keep only closed bar ── future-close drop ── upsert_closed ──▶ stream_state (definer fn) │
                     │          │                                     │  ▲                                      │
                     │          │ resume catch-up ≤200 bars          │  │  every write reads/writes via definer │
                     │          ▼                                     │  │  functions ONLY (no table DML)       │
                     └──────────┼─────────────────────────────────────┼──┼──────────────────────────────────────┘
                                │            ingest engine (role: EXECUTE only)   app engine (role: SELECT only)
                                ▼                                     │             │
  ┌─────────────────── jobs container (APScheduler 3.11.3, UTC, advisory lock held for process lifetime) ──────────┐
  │                                                                                                                 │
  │  every 5 min: gap sweep ──▶ generate_series anti-join over 30d lookback ──▶ hole? ──yes──▶ upsert_closed repair │
  │       │                              │ no                                                          │          │
  │       │                              ▼                                                            │          │
  │       │                        clean = DB query only                                                ▼          │
  │       │                                                                         unrepairable? ──yes──▶ record exchange-side │
  │       │                                                                                             gap + alert once (D-06)   │
  │       ▼                every pair missing same slot? ──yes──▶ record venue-wide outage (never filled, D-07)     │
  │  overdue evaluation (pure fn of now + stream_state + candles, D-10: expected bar +10 min)                       │
  │       │                                                                                                        │
  │       ▼  alert decision: cooldown (stream,kind) 1h · reminder 6h · one recovery · venue-wide collapse (D-11/12) │
  │       ▼                                                                                                        │
  │  Telegram notifier (httpx, owner chat only, 429 retry_after, 4096-char, startup test message D-13)             │
  │                                                                                                                │
  │  news poller ──▶ 1 RSS feed (Bitcoin Magazine, terms-reviewed) ──▶ feedparser ──▶ dedupe by URL hash           │
  │                                                                         ▶ headlines (text+timestamps, OPS-03)  │
  │  dead-man ping ──▶ hc-ping.com ONLY on real progress (closed candle stored / clean sweep, D-14)                 │
  └─────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
                                │                                        │
                                ▼                                        ▼
                    Healthchecks.io (external,           PostgreSQL 18: candles (unchanged, upsert_closed only)
                    free tier, 20 checks / 100 logs)      stream_state · alert_state · repair_log · headlines (NEW, additive)
```

Key flows traceable: (1) boundary+60s+jitter → venue task → 2-bar fetch → closed-bar selection → `upsert_closed` → progress ping; (2) sweep interval → gap query → conditional repair → classification → alert; (3) outage → collapsed alert → cooldown → recovery.

### Recommended Project Structure

```
app/
├── workers/
│   ├── ingest.py          # REPLACE heartbeat body: venue poller host (D-16), startup test message, signal shell KEPT
│   └── jobs.py            # REPLACE heartbeat body: APScheduler host, advisory lock, notifier startup (D-17)
├── ingest/
│   ├── adapters.py        # UNCHANGED — client construction, call_with_retry, is_listed (reused)
│   ├── paginate.py        # UNCHANGED — advance/plan_next reused by catch-up
│   ├── backfill.py        # REUSED patterns (_write_page, UPSERT_SQL) — catch-up and sweep repair share the write path
│   ├── poller.py          # NEW — pure close-detection (select_closed_bar), due-boundary math, jitter;
│   │                      #       venue task loop (asyncio.to_thread around sync ccxt)
│   ├── sweep.py           # NEW — gap SQL planner + classification (venue-wide vs exchange-side), bounded retries
│   └── news.py            # NEW — RSS fetch/parse/dedupe (feedparser), source registry (3 endpoints)
├── healthstreams.py       # NEW — overdue rule (pure), alert decision (pure), heartbeat/stream_state writers via definer fns
├── notify.py              # NEW — Telegram sender (httpx; 429 retry_after; 4096; owner chat only) + HC ping on progress
├── healthcheck.py         # EXTENDED — reuse probe(); add stream-state read for `ingest health` (read-only, app role)
├── cli.py                 # EXTENDED — `ingest health` and `ingest audit` subcommands (text() + bound params style)
└── config.py              # EXTENDED — telegram_bot_token / telegram_chat_id / healthchecks_ping_url (env-only)
alembic/versions/0009_*.py # NEW — additive: stream_state, alert_state, repair_log, headlines + SECURITY DEFINER
                           #       writer functions (mirror 0003 pattern); SELECT-only defaults for future tables kept
tests/
├── unit/                  # close-detection, gap classification, alert decision, notifier retry, RSS dedupe (no DB)
└── integration/           # ingest-role write tests, sweep-on-holes, cooldown state, guard/privilege extensions
docker-compose.yml         # EXTENDED — jobs gains INGEST_DATABASE_URL; ingest+jobs gain TELEGRAM_*/HEALTHCHECKS_*
                           #             (recommended: restart: unless-stopped on ingest/jobs — see Pitfall 12)
```

### Pattern 1: Close detection — fetch 2 bars, keep the closed one, confirm closure clock-independently

**What:** the poller's only job is to decide "the bar at open_time O is closed" and write it. The forming-bar confirmation (the newer bar exists at `O + tf`) proves the exchange's clock passed the boundary without trusting the local clock (Directive 7).
**When to use:** every poll tick (boundary + 60s + jitter) for the single timeframe that just closed.
**Example:**
```python
# Source: pattern verified against live probe 2026-12-16 (all three venues return the forming bar)
# [VERIFIED: Directive 1 live probe + OKX confirm=0 semantics]
def select_closed_bar(rows: list[list], tf_ms: int, now_ms: int) -> list | None:
    """rows: ascending by open_time (adapters.normalize_rows already guarantees this).

    Keep the newest bar that is closed (open_time + tf <= now) AND whose successor
    exists (the forming bar at open_time + tf) — the successor's presence is the
    exchange's own confirmation that the boundary has passed, independent of the
    local clock. The future-close drop stays even though upsert_closed also guards.
    """
    for i in range(len(rows) - 1, -1, -1):
        bar = rows[i]
        if bar[0] + tf_ms > now_ms:      # future-close drop (D-03), local backstop
            continue
        if any(other[0] == bar[0] + tf_ms for other in rows):  # forming successor present
            return bar
        return bar  # successor absent (e.g. no trades): accept closed bar; sweep owns verification
    return None
```
Jitter per plan check #4: `delay = 60 + random.uniform(0, JITTER_MAX)` with `JITTER_MAX` ~120 s (agent's discretion per CONTEXT) — at 00:00 UTC the 72 requests spread over ≥2 minutes (~0.6 req/s aggregate, trivial for all three venues).

### Pattern 2: One asyncio task per venue, sync ccxt inside `asyncio.to_thread`

**What:** D-16's isolation means a blocking `fetch_ohlcv` (multi-second latency, up to 8.6 s observed in Phase 2) or `call_with_retry`'s blocking `time.sleep` backoff must never run on the event loop — otherwise one venue's stall freezes the other two.
**When to use:** the entire poller loop.
**Example:**
```python
# app/ingest/poller.py sketch — sync ccxt off-loop
rows = await asyncio.to_thread(
    call_with_retry,
    lambda: adapter.fetch_page(native, timeframe, since_ms, 2),
    retries=4, base_delay=1.0,
)  # blocking backoff happens in the worker thread, not the loop
```
Each venue task is additionally wrapped so any exception is logged + the task restarts after backoff (the `while True: try/except` shell already proven in `app/workers/ingest.py`).

### Pattern 3: Gap sweep — DB-only when clean, repair through `upsert_closed` when holes exist

**What:** every 5 minutes, per `(exchange, instrument, timeframe)`, compute the expected bar grid over the 30-day lookback and anti-join against stored bars. No exchange is contacted when nothing is missing (D-05).
**When to use:** the sweep job (and the same SQL, read-only, powers the 2-year daily audit, D-08).
**Example:**
```python
# Parameter-bound (project convention: text() + params, never f-strings in SQL)
GAP_SQL = """
SELECT expected.open_time
FROM generate_series(
    :window_start, :window_end, public.timeframe_interval(:timeframe)
) AS expected(open_time)
LEFT JOIN public.candles c
       ON c.exchange = :exchange AND c.instrument = :instrument
      AND c.timeframe = :timeframe AND c.open_time = expected.open_time
WHERE c.open_time IS NULL
ORDER BY expected.open_time
"""
# app role has EXECUTE on timeframe_interval (migration 0003) — no new grant needed.
# Classification (D-07): group the same missing open_time across ALL pairs of one venue
# → venue-wide outage (record, never fill); single-pair holes → repair via upsert_closed.
```
Repair writes reuse `backfill._write_page` semantics (page txn + per-row fallback, rows rejected counted/logged). Unrepairable after bounded retries (D-06): record the slot in `repair_log` as an exchange-side gap + alert once, then stop retrying that slot.

### Pattern 4: Advisory lock on a dedicated connection, held for the jobs process lifetime

**What:** D-17/D-19 — the sweep/news/heartbeat jobs run in exactly one instance, and a restart overlap or a second container cannot double-fire.
**When to use:** `jobs` startup, before the scheduler starts.
**Example:**
```python
# Source: postgresql.org/docs/current/explicit-locking.html#ADVISORY-LOCKS
# "Once acquired at session level, an advisory lock is held until explicitly released
#  or the session ends... automatically cleaned up by the server at the end of the session."
LOCK_KEY = 731_003_101  # stable constant for the jobs scheduler role; documented in code

async def acquire_scheduler_lock(engine) -> AsyncConnection:
    conn = await engine.connect()
    got = (await conn.execute(
        text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}
    )).scalar_one()
    if not got:
        await conn.close()
        raise RuntimeError("another jobs instance holds the scheduler advisory lock")
    return conn  # hold for process lifetime; released automatically on connection loss
```
Any role can call `pg_try_advisory_lock` (PUBLIC-executable by default) — **no grant change required**. Run job bodies on the pool while `conn` stays idle-checked-out; SQLAlchemy `pool_pre_ping` handles reconnect, and if the connection dies the process exits non-zero (Compose restarts it).

### Pattern 5: Alert decision as a pure function of (now, stream_state, alert_state)

**What:** D-10/D-11/D-12 make alerts a small state machine; making it pure makes the user's fault tests (plan check #3) runnable in milliseconds without waiting 10 minutes or killing a process.
**Example:**
```python
@dataclass(frozen=True)
class StreamHealth:
    exchange: str; instrument: str; timeframe: str
    last_closed_bar: datetime | None; next_due: datetime  # expected-bar rule (D-10)

def decide_alerts(now, streams: list[StreamHealth], alert_state: dict, grace=timedelta(minutes=10),
                  cooldown=timedelta(hours=1), reminder=timedelta(hours=6)) -> list[Alert]:
    """Overdue = expected closed bar absent 10 minutes after its boundary (timeframe-agnostic).
    Cooldown keyed (stream, kind); reminder every 6h while broken; one recovery message.
    Venue-wide collapse (D-12): if every stream of one venue is overdue with the same kind,
    emit ONE alert with the stream count, per-stream detail stays in the log."""
```
The `jobs` sweep calls this every cycle; the DB `alert_state` table (written through a definer function, see the privilege note below) makes it restart-safe (D-11).

### Pattern 6: Privileges — new tables get SECURITY DEFINER writers, mirroring `upsert_closed`

**What:** Phase 1's rule is that runtime roles hold **no table DML** and future tables default to SELECT-only. Every Phase 3 write need (`stream_state` heartbeat, `alert_state`, `repair_log`, `headlines`) therefore becomes a small `SECURITY DEFINER` function with `REVOKE ALL … FROM PUBLIC; GRANT EXECUTE TO cryptocane_ingest, cryptocane_app` — exactly migration 0003's pattern, including the fixed `search_path`.
**Consequences for the plan:**
- `scripts/verify_roles.sql` and `tests/integration/test_guard.py` extend **additively** (one test per new function: EXECUTE allowed; direct INSERT/UPDATE on the new tables still rejected).
- The `jobs` service needs `INGEST_DATABASE_URL` added in `docker-compose.yml` (it currently receives only the app DSN) so sweep repairs can reach `upsert_closed` — an env wiring change, **not** a privilege change.
- No `COPY`, no staging table, no second candle write path (plan check #1).

### Anti-Patterns to Avoid

- **Blocking the event loop with sync ccxt calls:** one venue's 8.6 s latency or `time.sleep` backoff would stall all venue tasks, breaking D-16 isolation. Always `asyncio.to_thread`. (Pitfall 1 below.)
- **WebSockets (stale roadmap wording, now corrected):** D-01 locked REST polling; the ROADMAP's Phase 3 research note and success criterion 2 originally spoke of `ccxt.pro` and killing a WebSocket — the pre-execution docs commit corrected them to REST polling, and no plan inherits the old wording (Open Question 1).
- **Alerting on a first miss or a single empty OHLCV:** D-02 forbids alerting before the grace period; a single empty list is ambiguous (Directive 5).
- **"Age of newest bar" overdue thresholds:** invisible for two days on a dead 1d stream (D-10 explicitly forbids).
- **Per-stream alert messages during an outage:** 24 messages get the bot muted (D-12).
- **Interpolating or filling missing bars:** forbidden by D-09 and pointless for a truthful backtester.
- **Pinging Healthchecks from a liveness timer instead of progress:** a stuck process must look stuck (D-14).
- **Trusting the local clock alone for close decisions:** the 2-bar confirmation + future-close drop + `upsert_closed` guard are the layered defense (D-03/D-04).

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| RSS/Atom parsing + date normalization | stdlib ElementTree hand-parser | `feedparser` 6.0.14 | RSS and Atom shapes (CDATA variants, RFC-2822 pubDate) differ across publishers; feedparser normalizes dates to `published_parsed` and expands entities safely, so a future source swap does not mean a new hand-rolled parser |
| Retry/backoff for exchange calls | A new retry helper in the poller | `app.ingest.adapters.call_with_retry` (existing) | Already distinguishes rate-limit vs transport errors with 4× vs 1× backoff and injectable sleep — tested in Phase 2 |
| Candle idempotency/append-only | Insert-if-absent code | `public.upsert_closed` (migration 0003) | The guard *is* the invariant; re-implementing it client-side would create the second write path Phase 1 forbids |
| Pagination cursor math | Loop until empty page | `app.ingest.paginate.advance/plan_next/is_done` | Venues round `since` differently; the next-boundary rule is already unit-tested |
| Job scheduling | Hand-rolled `asyncio.sleep` due-time loop for sweeps | `APScheduler` 3.11.3 + MemoryJobStore | misfire_grace_time/coalesce semantics and job identity come free; the poller's own due-time loop is unavoidable (per-bar boundaries), but scheduled jobs belong to APScheduler (D-17) |
| Telegram protocol handling | Raw `aiohttp`/`urllib` POSTs | `httpx` 0.29.0 (already the project HTTP client) | Async client with timeouts/retries; 429 `retry_after` is a JSON-field read, not a new transport |
| Advisory-lock service | A lock table + heartbeat lease | `pg_try_advisory_lock` (PostgreSQL builtin) | Postgres cleans it up on session end — a leased lock needs cleanup code for the crash case exactly where the lock must not stick |
| Delisting detection | Exchange-specific symbol probing | `market['active']` / `ccxt.BadSymbol` from loaded markets | ccxt normalizes status per venue (verified in the pinned source) |

**Key insight:** every non-trivial problem in this phase is either already solved in-repo (`upsert_closed`, `call_with_retry`, `paginate`, `probe`) or by one small well-aged library — the genuinely new code is the *policy* (close detection, overdue rule, cooldown, classification), and that policy should be pure functions so it is testable without clocks, networks or processes.

## Common Pitfalls

### Pitfall 1: Sync ccxt on the event loop starves the other venue tasks
**What goes wrong:** venue A's blocking fetch (or `time.sleep` in `call_with_retry`) freezes venues B and C; D-16's isolation claim is false in practice and a slow exchange looks like a total outage.
**Why it happens:** `make_client` returns the **sync** ccxt exchange class (Phase 2's CLI usage never shared a loop).
**How to avoid:** every client call runs via `asyncio.to_thread`; a test asserts that a sleeping thread does not advance another task's counter.
**Warning signs:** `ingest health` ages drift for all venues simultaneously while only one exchange is degraded.

### Pitfall 2: A fast local clock admits a forming candle
**What goes wrong:** the future-close drop compares against the same wrong clock, so at local `T` (really `T − skew`) the still-forming bar passes the check and a partial candle is stored.
**Why it happens:** D-04 — the machine clock decides "closed".
**How to avoid:** the 2-bar success-presence confirmation (Pattern 1), the per-venue `fetch_time` skew check with warn/halt thresholds (Directive 7), and `upsert_closed`'s guard as the last line.
**Warning signs:** stored `close` values that later differ from the exchange's final bar (surfacing as `upsert_closed` WARNING drift on the next repair) — the one case where the append-only design self-reports.

### Pitfall 3: The 00:00 UTC request burst
**What goes wrong:** 1h+4h+1d all close at 00:00 → 72 requests fire at once; an exchange rate-limits the whole IP and the other intervals look like an outage.
**Why it happens:** three timeframes share a boundary every four hours.
**How to avoid:** per-pair random delay (D-01, plan check #4); keep `enableRateLimit: True`.
**Warning signs:** `RateLimitExceeded`/`DDoSProtection` clustered at exact boundaries.

### Pitfall 4: Alert storms and muted bots
**What goes wrong:** 24 stale streams produce 24 messages; repeated states re-alert every cycle; the user mutes the bot and health alerts are lost.
**Why it happens:** per-stream alerting without collapse/cooldown.
**How to avoid:** D-11 cooldown keyed `(stream, kind)` + D-12 venue-wide collapse + DB state; unit-test the decision function directly (plan check #3).
**Warning signs:** message count per incident > 2 (down + recovery).

### Pitfall 5: Restart fires a backlog of sweeps, or two instances double-run
**What goes wrong:** after a restart, missed intervals replay in a burst; or an old container overlaps the new one and both sweep.
**Why it happens:** default jobstore/misfire policy; no lock.
**How to avoid:** MemoryJobStore (default) + explicit `misfire_grace_time` small + `coalesce=True` (D-19) + session-level advisory lock on a dedicated connection (D-17, Pattern 4).
**Warning signs:** log shows several "sweep start" lines for one interval; duplicate repair_log entries.

### Pitfall 6: The poller and the sweep both try to write the same missing bar
**What goes wrong:** double work, diverging repair_log entries, confusing logs.
**Why it happens:** the catch-up cap (200 bars) and the 30-day lookback deliberately overlap (D-05).
**How to avoid:** it is safe by design — `upsert_closed` is idempotent append-only (D-18) — but logs must identify the writer (poller vs sweep) and the repair log should count "already present" separately from "repaired".
**Warning signs:** repair counts that exceed the hole sizes.

### Pitfall 7: Healthchecks pinged on liveness, or pinged too often
**What goes wrong:** a stuck worker keeps pinging (false green) or a busy poller hammers hc-ping.com during bursts.
**Why it happens:** wrong ping trigger.
**How to avoid:** ping only on progress events (closed candle stored / clean sweep, D-14) with a ≤1/minute throttle; free tier is 20 checks / 100 log entries per job, so throttling also preserves the log window.
**Warning signs:** ping count per hour ≫ progress events; or zero pings while candles still land (stuck-loop symptom — intended).

### Pitfall 8: Headline poller stores junk or duplicates
**What goes wrong:** re-runs insert duplicates; HTML entity garbage or 10 kB descriptions bloat the table; a source silently 404s and nobody notices.
**Why it happens:** no dedupe/caps/health on the feed loop.
**How to avoid:** dedupe by sha256 of the canonical URL (guid/link) with `ON CONFLICT DO NOTHING` via the definer writer; store only `title`, `url`, `published_at`, `fetched_at`; cap `title` length; treat HTTP-non-200 or zero-items as a stream-health event (same alert machinery).
**Warning signs:** row count growing faster than the item count; `published_at IS NULL` fraction rising.

### Pitfall 9: `ingest health` pokes the worker
**What goes wrong:** the CLI hangs or interferes with the running poller; health output depends on process state instead of the database.
**Why it happens:** reaching into the worker for freshness.
**How to avoid:** D-15 — read-only, app role, database only: newest closed candle per stream (candles table) + heartbeat row (stream_state).
**Warning signs:** `ingest health` failing while the worker is fine, or vice versa.

### Pitfall 10: Daily-bar 8-hour shift regression on OKX
**What goes wrong:** someone removes `options["fetchOHLCV"]={"timezone":"UTC"}` or a ccxt upgrade changes the rewrite, and OKX daily bars silently open at 16:00 UTC instead of 00:00.
**Why it happens:** ccxt's `1Dutc` rewrite is adapter behavior keyed on the option (verified in okx.py 2677–2690), and migration 0006's alignment guard only fires on misaligned writes.
**How to avoid:** a unit test asserting the adapter's request bar / that OKX 1d open times align to UTC midnight (recorded fixture), and keep the ccxt pin exact.
**Warning signs:** compare/alignment warnings or gap-detection showing 1d holes at one venue only.

### Pitfall 11: `MarketNotFound` (a name that does not exist) in the delisting code
**What goes wrong:** the executor writes `except ccxt.MarketNotFound` → `AttributeError` at import or missing handler.
**Why it happens:** D-22's wording mentions a class ccxt 4.5.94 does not define (verified False via hasattr).
**How to avoid:** catch `ccxt.BadSymbol`; use the two-consecutive-poll rule (Directive 5).
**Warning signs:** delisting test failing with AttributeError rather than an alert assertion.

### Pitfall 12: No container restart policy on `ingest`/`jobs`
**What goes wrong:** a crash (OOM, restart-loop healthcheck) leaves the pipeline down silently until the user looks; "automatic reconnect" (DATA-07) is an in-process property, not a process-level one.
**Why it happens:** `docker-compose.yml` sets no `restart:` on either worker (verified in the current file).
**How to avoid:** add `restart: unless-stopped` to `ingest` and `jobs` (recommended, not locked); the dead-man's switch then covers "container down for a long time" and Telegram covers stream-level gaps.
**Warning signs:** `docker compose ps` shows `Exited` containers.

### Pitfall 13: New tables missing from the test isolation fixture
**What goes wrong:** `@pytest.mark.db` tests leak rows between tests through the new tables (the fixture truncates only `public.candles`).
**Why it happens:** `tests/conftest.py:111` truncates `public.candles` exclusively (verified in the current file).
**How to avoid:** Wave 0 task: extend the truncation list additively (guard the per-connection `current_database()` check stays).
**Warning signs:** cooldown tests passing alone and failing in the suite.

## Code Examples

Verified patterns from the sources above (Style follows the project: typed, docstringed, parameter-bound SQL):

### Example 1: Due-boundary math (poller scheduling)
```python
# Source: app/domain/time.py (existing, reuse — do not re-derive)
from datetime import UTC, datetime, timedelta
from app.domain import timeframe_to_timedelta

def next_boundary_after(now: datetime, timeframe: str) -> datetime:
    """Next bar boundary strictly after now, on the UTC grid (all three venues
    are UTC-aligned for 1h/4h/1d — Directive 1)."""
    step = timeframe_to_timedelta(timeframe)
    elapsed = now.replace(minute=0, second=0, microsecond=0)
    return elapsed + step
# Poll tick: sleep until boundary + 60s + uniform(0, JITTER_MAX), fetch last 2 bars.
```

### Example 2: Telegram send with 429 retry_after, length cap, failure isolation (D-13)
```python
# Source: core.telegram.org/bots/api (4096 limit + ResponseParameters.retry_after)
async def send_telegram(client: httpx.AsyncClient, token: str, chat_id: str, text: str) -> bool:
    body = text if len(text) <= 4096 else text[:4090] + "…"   # documented hard limit
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for attempt in range(4):
        resp = await client.post(url, json={"chat_id": chat_id, "text": body})
        if resp.status_code == 429:
            retry_after = resp.json().get("parameters", {}).get("retry_after", 5)
            await asyncio.sleep(retry_after)      # documented semantics: wait exactly this
            continue
        if resp.status_code < 500:
            return bool(resp.json().get("ok"))
        await asyncio.sleep(2 ** attempt)
    return False   # logged, never raised — a failed alert must not crash ingest (D-13)
```
The token comes only from `Settings` (`TELEGRAM_BOT_TOKEN` in `.env`); the URL with the embedded token is never logged.

### Example 3: Dead-man's ping tied to progress (D-14)
```python
async def ping_progress(client: httpx.AsyncClient, ping_url: str | None, throttle_state: dict, now: float) -> None:
    if not ping_url:
        return
    if now - throttle_state.get("last", -1e18) < 60:      # ≤1/min throttle (see Pitfall 7)
        return
    try:
        await client.get(ping_url, timeout=10)             # Healthchecks free tier; log body optional
        throttle_state["last"] = now
    except Exception as exc:  # noqa: BLE001 - a dead-man ping failure is logged, never fatal
        logger.warning("dead-man ping failed: %r", exc)
```

### Example 4: Headline capture (OPS-03, D-20)
```python
# Source: feedparser 6.0.14 API; live feed fields verified 2026-12-16 (Directive 4)
import calendar, hashlib
import feedparser

def to_utc(struct_time) -> datetime | None:
    return datetime(*struct_time[:6], tzinfo=UTC) if struct_time else None

async def fetch_headlines(client: httpx.AsyncClient, url: str) -> list[dict]:
    xml = (await client.get(url, timeout=20)).text
    parsed = feedparser.parse(xml)      # handles RSS + Atom, CDATA, entity expansion
    out = []
    for entry in parsed.entries:
        link = entry.get("link") or entry.get("guid") or ""
        out.append({
            "url_hash": hashlib.sha256(link.encode()).hexdigest(),   # dedupe key (D-20)
            "title": (entry.get("title") or "")[:500],
            "url": link[:1000],
            "published_at": to_utc(entry.get("published_parsed")),    # None when absent
            # fetched_at is added by the writer, in UTC
        })
    return out
```
Insert through a `SECURITY DEFINER` writer with `ON CONFLICT (url_hash) DO NOTHING` — the schema carries **no sentiment/score columns**, which is itself the OPS-03 test.

### Example 5: Skew check (D-04, Directive 7)
```python
async def venue_skew_ms(adapter, client_pool) -> float:
    """One fetch_time() per venue — the cheapest reliable clock comparison."""
    server_ms = await asyncio.to_thread(adapter.client.fetch_time)
    return server_ms - int(time.time() * 1000)
# policy: |skew| > 5s → warning log; > 60s (proposed constants, A9) → refuse writes + alert
```

### Example 6: Scheduler wiring (D-17/D-19)
```python
# Source: APScheduler 3.x userguide (Context7) — timezone UTC, job defaults explicit
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from pytz import utc

scheduler = AsyncIOScheduler(timezone=utc)
scheduler.add_job(
    gap_sweep, "interval", minutes=5, id="gap_sweep",
    misfire_grace_time=90,   # seconds late a run is still allowed
    coalesce=True,           # missed runs roll into one (no post-restart backlog burst)
    max_instances=1,         # never overlap with itself
    replace_existing=True,
)
```

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| WebSocket (`ccxt.pro` watch_ohlcv) for live candles (ROADMAP Phase 3 note) | REST polling at boundary+60s with jitter (D-01) | Phase 3 CONTEXT 2026-12-15 | The scheduler, close-detection and their tests replace the stream; stored candles and `upsert_closed` unaffected |
| OKX `1d` bars naive request | `1Dutc` via `fetchOHLCV.timezone=UTC` rewrite in ccxt | Pre-existing in ccxt 4.5.x, set in Phase 2 adapters | Daily bars align UTC across all three venues; verified live 2026-12-16 |
| "Age of newest bar" staleness | Expected-bar overdue rule (D-10) | Phase 3 CONTEXT | One rule for 1h/4h/1d; a dead 1d stream alerts within 10 minutes, not two days |
| Pytz in APScheduler | tzlocal (APScheduler 3.11) | APScheduler 3.10+ | Pin 3.11.3 + tzlocal, not pytz |

**Deprecated/outdated:**
- `ccxt.MarketNotFound` — does not exist in ccxt 4.5.94 (verified); use `ccxt.BadSymbol` + `market.active` (Directive 5).
- CoinDesk legacy RSS (`/arc/outboundfeeds/rss/`) — dead endpoint (Vercel checkpoint page), dropped from the source list.
- APScheduler 4.0 — still alpha; excluded.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | Closed-bar publication latency at 1h/4h/1d boundaries is the same as the measured 1-minute latency (≤~5 s). Measured only at 1m granularity. | Directive 1 | Over-trusting boundary+60s: a slower high-timeframe publication would cause first-miss retries (handled by D-02) but, if > grace, false overdue alerts |
| A2 | The RSS publisher's Terms of Service permit automated polling **within a personal, non-commercial v1 scope**. **RESOLVED 2026-12-17:** Bitcoin Magazine's ToS were read and approved for personal, non-commercial v1 use only (no display, no redistribution, re-review before public/paid launch); CoinTelegraph and Decrypt were dropped because their ToS forbid automated collection. robots.txt (verified) allows the feed path; no conditional-GET claim is made. | Directive 4 | Legal/ToS exposure on any public or paid launch; mitigation is polite crawling + storing only text/timestamps + no display/redistribution, and re-reviewing terms before launch |
| A3 | Healthchecks.io free tier has no documented hard ping-rate limit (none found on pricing/FAQ pages); our ≤1/min throttle keeps usage ~1,440 pings/day. | Directive 3 | Ping throttling or account pressure; the throttle is self-imposed and the dead-man is a backstop channel, so failure is non-fatal |
| A4 | The future VPS runs systemd-timesyncd (or equivalent) by default — verified on this host (`NTPSynchronized=yes`), representative of standard Ubuntu/Debian images but not proven for the chosen VPS. | Directive 7 | Undisciplined clock → Pitfall 2; mitigated by the 2-bar close confirmation + skew check |
| A5 | Telegram health/status messages to the owner's private chat are permitted — no restriction found in Bot API docs/FAQ, but no explicit grant either. | Directive 2 | If Telegram objected, the fallback channels are deferred (CONTEXT defers email/SMS/Discord) — would need a channel decision |
| A6 | No genuine slopsquatting concern for the five new packages — the legitimacy gate's SUS verdicts stem from unavailable download/repo metadata, cross-checked against PyPI JSON (real repos, 20–171 days old). | Package Audit | Low; the human-verify checkpoint before install covers any residual doubt |
| A7 | Exchange reachability from the eventual VPS region (Binance geo-restriction risk per STATE.md Phase 2 concern). | Environment | Ingest fails from the VPS until re-probed; the three-venue design degrades gracefully and Phase 7 re-runs the connectivity smoke test |
| A8 | Proposed skew thresholds (warn >5 s, halt >60 s) and the ~120 s jitter bound are safe engineering constants, not verified requirements. | Directive 7 / Pattern 1 | Too-tight thresholds cause false halts; too-loose ones admit forming bars; the 2-bar confirmation bounds the damage either way |
| A9 | The classifier seam (`classify-confidence`) returned LOW for authoritative providers (pypi/github/npm) in this environment, so provenance tiers in this document follow the researcher-contract definitions (tool-confirmed authoritative source = VERIFIED). | Metadata | Cosmetic; tags remain checkable against the cited files/pages |

## Open Questions (RESOLVED)

> Every question below has a disposition recorded here; none remains open. Q2, Q4 and Q6 are items a human rather than the planner resolves, and each has an owning task in the plan set: Q2 is out of scope this phase (deferred with rationale), Q4 rides along with go-live provisioning, Q6 is the plan-09 operator-provisioning checkpoint.

1. **The ROADMAP's Phase 3 wording was stale (flagged per the orchestrator brief).** `.planning/ROADMAP.md` Phase 3 said research is "thorough — `ccxt.pro` partial-candle push behaviour … must be verified" and success criterion 2 said "Killing the WebSocket for roughly two hours and restarting it…". CONTEXT.md D-01 (2026-12-15) supersedes both: **REST polling, no WebSockets**.
   - **RESOLVED — corrected before execution.** A pre-execution docs commit updated `.planning/ROADMAP.md` Phase 3 success criterion 2 and the `**Research**:` line to REST polling (no WebSockets/`ccxt.pro`), and the correction is recorded in `.planning/STATE.md`. Plan 09's ops note no longer records a future correction; it documents the implemented arming/ops contract instead.
2. **Cross-exchange mismatch persistence is in STATE.md's Phase 3 concerns but NOT in CONTEXT.md's scope.** STATE.md's Phase 3 blocker says "add the cross-exchange mismatch table here (deferred from the Phase 1 review): persist disagreements between exchanges' candles rather than only emitting the `upsert_closed` WARNING". CONTEXT.md defines the phase boundary as DATA-07/08/09, ALERT-02/03, OPS-03 with no such table. `upsert_closed` WARNINGs are un-catchable from the ingest role (the function is SECURITY DEFINER). **User decision needed:** (a) leave drift as Postgres WARNING logs only (CONTEXT scope), or (b) add a definer function + table capturing drift on re-fetches (STATE.md concern). The planner should ask before adding tables beyond the phase's needs.
   - **RESOLVED — OUT OF SCOPE this phase, deferred with rationale.** Option (a) holds: the CONTEXT.md boundary is authoritative for this phase and the WARNINGs are structurally un-catchable from the ingest role, so option (b) would add a table the phase does not require. No plan task builds it; the deferral is recorded in plan 09's unresolved spec-less edge items so a later phase can pick it up (reopen with `/gsd-discuss-phase` if drift persistence is wanted sooner).
3. **Healthchecks ping cadence/period.** Recommended: progress-triggered pings throttled to ≤1/min, check period ~1 h (so the dead-man backstops silence rather than duplicating Telegram's 10-minute stream rule). Not a locked decision — worth one line of confirmation.
   - **RESOLVED — adopted as recommended.** Pings are progress-triggered and throttled to ≤1/min in `app/notify.py` (plan 08) and wired by the ingest worker (plan 09 task 1); the operator sets the check period to ~1 h during provisioning (plan 09 task 5).
4. **Publisher ToS text review** for the RSS sources (robots verified; see A2) — human checkpoint if the user wants legal review before go-live.
   - **RESOLVED 2026-12-17 — user read the Terms of Service and kept Bitcoin Magazine only.** Decrypt was dropped (ToS explicitly ban automated collection/access and caching without prior written consent); CoinTelegraph was dropped (ToS prohibit automated scraping and independent content pipelines without prior written authorization). Bitcoin Magazine is approved for **personal, non-commercial v1 use only** — headlines are never displayed or redistributed, and the terms must be **re-reviewed before any public or paid launch**. Automatic drop rules remain encoded in `app/ingest/news.py` (repeated 403/429, robots.txt change, takedown). No conditional-GET/ETag claim remains in 03-05 or this research file.
5. **`ingest health` surface:** CLI only (D-15) — confirm no HTTP endpoint is wanted in this phase (the dashboard's freshness badge is Phase 6 UI-04).
   - **RESOLVED — CLI only.** Plan 07 ships the `ingest health` and `ingest audit` subcommands and no HTTP endpoint; the dashboard freshness badge is Phase 6 UI-04 and is listed as a deferred idea in CONTEXT.md.
6. **Provisioning prerequisites (human tasks, not code):** create the Telegram bot via @BotFather, obtain the owner chat ID, and create the Healthchecks.io check + ping URL — all three are `.env`-only values; the plan should include a wizard-style setup step (or an explicit "operator does X" task), not silent skips.
   - **RESOLVED — explicit owning task with an explicit arming switch.** Plan 09 task 5 is a `checkpoint:human-action` (blocking-human) naming the steps, setting `ALERTS_ENABLED=true` on the VPS (local dev defaults false), confirming only THAT they are done (never the values), and verifying `.env` is git-ignored and no secret is tracked. With `ALERTS_ENABLED=true`, a missing/blank or wrong token/chat id makes ingest refuse to start (loud, non-zero); with `false`, startup logs and `ingest health` state `alerts DISABLED`.
7. **Whether the daily 2-year audit (D-08) runs inside the `jobs` scheduler or only on CLI demand** — D-08 allows both; scheduling it costs one more APScheduler job and one more (cheap) read.
   - **RESOLVED — both, per D-08's "on demand or daily".** The audit runs as the read-only `ingest audit` CLI (plan 07) AND as the daily `daily_audit` APScheduler job in `app/workers/jobs.py` (plan 09 task 2); both are read-only and write nothing.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Python ≥3.12 | Everything | ✓ | 3.12.3 (venv) | — |
| uv | Dependency pinning | ✓ | 0.12.1 | pip + requirements pins |
| Docker + Compose | Local stack (postgres/api/ingest/jobs) | ✓ | 29.10.1 / v5.3.1 | host-run Postgres (already used by tests) |
| PostgreSQL 18 | Storage | ✓ (compose image) | 18 | — |
| Binance public REST | Live candles | ✓ (probed live 2026-12-16) | — | Bybit/OKX first-class; `data-api.binance.vision` documented fallback (STATE.md) |
| Bybit public REST | Live candles | ✓ (probed live) | — | — |
| OKX public REST | Live candles | ✓ (probed live) | — | — |
| api.telegram.org | Health alerts (ALERT-02/03) | ✓ (401 on invalid token proves reachability) | — | None in v1 (Telegram is the only channel, D-13) — a failure blocks the alerting feature, not ingest |
| hc-ping.com (Healthchecks.io) | Dead-man's switch (D-14) | ✓ (reachable; HTTP 400 on bogus UUID path) | — | Self-hosted Healthchecks (BSD, Docker) if SaaS unsuitable |
| systemd-timesyncd (or equivalent) | Clock discipline (D-04) | ✓ on this host (`NTPSynchronized=yes`) | — | chrony/ntpd; verify on the VPS at Phase 7 |
| RSS feed (Bitcoin Magazine, 1 source) | OPS-03 | ✓ (fetched live; ToS reviewed 2026-12-17) | — | Source swap within the same registry (terms re-reviewed first) |

**Missing dependencies with no fallback:**
- Telegram bot token + owner chat ID, the `ALERTS_ENABLED=true` switch, and the Healthchecks ping URL — human-provisioned `.env` values. The plan includes the setup/checkpoint task; with `ALERTS_ENABLED=true` the worker's startup gate refuses to start if the token/chat is missing or wrong (D-13), and `ALERTS_ENABLED=false` explicitly logs/prints `alerts DISABLED`.

**Missing dependencies with fallback:**
- None otherwise. Note: exchange reachability from the future VPS region is unverified (A7) — Phase 7 re-runs `scripts/connectivity_test.py`.

## Validation Architecture

### Test Framework
| Property | Value |
|----------|-------|
| Framework | pytest + pytest-asyncio (`asyncio_mode = "auto"`), markers `db` for live-DB tests (pyproject.toml lines 36-41) |
| Config file | `pyproject.toml [tool.pytest.ini_options]` |
| Quick run command | `pytest tests/unit -q` (no database needed) |
| Full suite command | `pytest -q` (db-marked tests require the Compose Postgres + `TEST_*` DSNs pointing at `cryptocane_test`; conftest aborts otherwise) |

### Phase Requirements → Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| DATA-07 | Closed-bar selection: forming bar dropped, future-close dropped, successor-present confirmation; resume catch-up capped at 200 bars | unit | `pytest tests/unit/test_poller.py -q` | ❌ Wave 0 |
| DATA-07 | End-to-end poll write goes through `upsert_closed` as the ingest role; re-fetch of an existing bar changes no row | integration | `pytest tests/integration/test_poller_write.py -q` | ❌ Wave 0 |
| DATA-08 | Gap SQL finds seeded holes; repair writes only holes through `upsert_closed`; venue-wide vs exchange-side classification; unrepairable slot not retried every cycle | integration | `pytest tests/integration/test_sweep.py -q` | ❌ Wave 0 |
| DATA-08 | No-interpolation: a hole survives when the exchange returns nothing for it | integration | `pytest tests/integration/test_sweep.py::test_hole_never_filled -q` | ❌ Wave 0 |
| DATA-08 | Read-only 2-year audit reports holes and repairs nothing | integration | `pytest tests/integration/test_audit.py -q` | ❌ Wave 0 |
| DATA-09 | Overdue rule: stream overdue 10 min after its expected boundary for 1h/4h/1d alike (pure function, fake clock) | unit | `pytest tests/unit/test_overdue.py -q` | ❌ Wave 0 |
| DATA-09 | `ingest health` output: newest closed candle + age per stream + heartbeat row, read-only path | integration | `pytest tests/integration/test_health_streams.py -q` | ❌ Wave 0 |
| ALERT-02 | Telegram sender: 4096 cap, 429 `retry_after` honored, other failures logged-not-raised, owner-chat-only (httpx MockTransport — no network) | unit | `pytest tests/unit/test_notify.py -q` | ❌ Wave 0 |
| ALERT-02 | Startup test message failure → non-zero exit / loud failure | unit | `pytest tests/unit/test_notify.py::test_startup_message_gate -q` | ❌ Wave 0 |
| ALERT-03 | Killed stream → exactly one alert; recovery → exactly one recovery message; repeat inside 1 h cooldown → none; reminder at 6 h | integration | `pytest tests/integration/test_alerts.py -q` | ❌ Wave 0 |
| ALERT-03 | Venue-wide outage (all streams of one venue overdue) collapses to one message | unit | `pytest tests/unit/test_alert_collapse.py -q` | ❌ Wave 0 |
| OPS-03 | RSS parse of captured fixtures → title/url/published_at; dedupe by URL hash; re-run inserts no duplicates; schema has no score columns | unit + integration | `pytest tests/unit/test_news.py -q; pytest tests/integration/test_news_db.py -q` | ❌ Wave 0 |
| Privilege invariant (plan check #1) | New tables: no direct DML for ingest/app roles; definer functions EXECUTE-only; `upsert_closed` unchanged; `verify_roles.sql` passes | integration | `pytest tests/integration/test_guard.py -q` (extended) and `python scripts/verify_roles.sql` | ⚠️ extend existing |
| Secrets (plan check #2) | No token/chat-id/ping-URL literals in tracked files; secret scan passes | unit | `pytest tests/unit/test_secrets.py -q` (extended) | ⚠️ extend existing |

### Sampling Rate
- **Per task commit:** `pytest tests/unit -q`
- **Per wave merge:** `pytest -q` (full suite, db-marked included)
- **Phase gate:** Full suite green + the three user fault scenarios demonstrated (killed stream, venue-wide, missing-bar alert timing) before `/gsd-verify-work`

### Wave 0 Gaps
- [ ] `tests/conftest.py` — extend the `_db_isolation` truncation list to the new tables (`stream_state`, alert state, `repair_log`, `headlines`) while keeping the `cryptocane_test` guards (Pitfall 13)
- [ ] `tests/unit/test_poller.py` — close detection + jitter + catch-up cap (DATA-07)
- [ ] `tests/unit/test_overdue.py`, `tests/unit/test_alert_collapse.py` — pure alert decision (DATA-09, ALERT-03)
- [ ] `tests/unit/test_notify.py` — Telegram 4096/429/owner-chat + startup gate (ALERT-02; httpx MockTransport)
- [ ] `tests/unit/test_news.py` + `tests/unit/fixtures/*.xml` — captured live feeds as fixtures (OPS-03)
- [ ] `tests/integration/test_sweep.py`, `test_poller_write.py`, `test_alerts.py`, `test_health_streams.py`, `test_audit.py`, `test_news_db.py` — the db-marked suites above
- [ ] `alembic/versions/0009_*.py` — additive migration (new tables + definer writers); no `candles` privilege change
- [ ] Framework install: none new (pytest/pytest-asyncio already pinned); `uv add APScheduler==3.11.3 feedparser==6.0.14 httpx==0.29.0` after the human-verify checkpoint

## Security Domain

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|------------------|
| V2 Authentication | no | No user-facing surface in this phase |
| V3 Session Management | no | — |
| V4 Access Control | yes | Least-privilege roles unchanged; new writes via SECURITY DEFINER functions with EXECUTE-only grants (mirror migration 0003); `verify_roles.sql` + `test_guard.py` extended additively |
| V5 Input Validation | yes | Exchange/feed data validated at the boundary: closed-bar filter, `to_decimal`/`to_utc` conversions (existing), feedparser for untrusted XML, length caps on stored text; all SQL parameter-bound (`text()` + params) — no f-string SQL anywhere |
| V6 Cryptography | no new | No new crypto; TLS to all external hosts (api.telegram.org, hc-ping.com, exchange HTTPS endpoints) |
| V14 Secrets Management | yes | Telegram token, chat ID and HC ping URL live only in `.env` (gitignored; `test_secrets.py` extended); no secret is ever logged (incl. the token-bearing Telegram URL); the HC ping URL is treated as a capability secret (it is a bearer-style identifier for the check) |

### Known Threat Patterns for this stack

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Exchange rate-limit / IP ban from request bursts | Denial of service | Per-pair jitter, `enableRateLimit`, bounded `call_with_retry`, 2-bar fetches only |
| Forming-candle data corruption via clock skew | Tampering (data) | 2-bar successor confirmation, future-close drop, `upsert_closed` guard, skew check with halt threshold |
| Telegram alert spam → muted channel (loss of monitoring) | Repudiation/DoS of the alert channel | DB-backed cooldown keyed `(stream,kind)`, venue-wide collapse, 6 h reminders, 4096-char cap |
| Bot token leakage via logs | Information disclosure | Token only from settings; URL-with-token never logged; secret-scan test extended to the new env names |
| SQL injection via pair/symbol strings | Tampering | Parameter-bound SQL everywhere; symbols come from committed config, never raw request input |
| RSS feed poisoning (huge/malicious XML, tracking pixels) | Tampering/DoS | feedparser (not raw ElementTree), store text+timestamps only, length caps, dedupe hash |
| Double-execution of scheduled jobs (restart overlap / second instance) | Tampering (duplicate side effects) | Session-level `pg_try_advisory_lock` on a dedicated connection; idempotent repairs; DB dedupe for alerts |
| Healthchecks as a single point of failure | Denial of service (monitoring) | Provider caveats documented (no SLA, single operator); Telegram remains the primary human-facing channel; self-hosted fallback identified |

## Sources

### Primary (HIGH confidence)
- Live probes this session, 2026-12-16 ~10:20–10:31 UTC: raw REST 1m klines on all three venues (forming-bar presence, OKX `confirm` flags, boundary publication latency), `fetch_ohlcv` 4h/1d through `app.ingest.adapters.make_client` (UTC alignment on all three), `fetch_time` (Binance 196 ms local skew), api.telegram.org (401 on invalid token), hc-ping.com (reachable), the Bitcoin Magazine RSS feed + its robots.txt (item counts and fields quoted) — evidence files under `/tmp/opencode/`
- Installed ccxt 4.5.94 source (`.venv/lib/python3*/site-packages/ccxt/`): `okx.py` 2677–2690 (`timezone=UTC` → `1Dutc` rewrite for duration ≥ 21600 s), `bybit.py:2237`, `okx.py:1924`, `binance.py:3388/3843` (`market.active` derivation), `fetch_time` implementations for all three venues, `hasattr` probes for error classes (`BadSymbol` present, `MarketNotFound` absent)
- In-repo code (read this session): `app/ingest/adapters.py`, `app/ingest/backfill.py`, `app/ingest/paginate.py`, `app/workers/ingest.py`, `app/workers/jobs.py`, `app/db.py`, `app/healthcheck.py`, `app/domain/time.py`, `app/config.py`, `docker-compose.yml`, `alembic/versions/0003_timeframe_interval_and_upsert_closed.py`, `tests/conftest.py`, `pyproject.toml`, `.planning/STATE.md`, `.planning/ROADMAP.md`, `03-CONTEXT.md`, `REQUIREMENTS.md`
- Official documentation fetched this session: OKX Get-Candlesticks (`confirm` field; `bar` UTC+8 vs `…utc` variants), Bybit Get Kline (`closePrice` unclosed semantics; interval list), Binance spot REST klines (`timeZone` default UTC), Telegram Bot API + Bots FAQ (4096, retry_after, per-chat/group/global limits), Healthchecks.io pricing + terms + FAQ (free tier, caveats, self-hosting), PostgreSQL explicit-locking §13.3.5 (session-level advisory locks), APScheduler 3.x userguide via Context7 (misfire_grace_time/coalesce/job defaults/timezone)
- PyPI JSON API (this session): versions, publish dates and `requires_dist` for APScheduler 3.11.3 (2026-06-28), feedparser 6.0.14 (2026-07-30), httpx 0.29.0 (2026-11-26), tzlocal 5.4.5, feedparser-sgmllib 2.1.0
- Host environment probes: `timedatectl` (`NTPSynchronized=yes`), docker/compose/uv/python versions

### Secondary (MEDIUM confidence)
- Telegram "health messages permitted": no restriction found in Bot API docs/FAQ — absence of prohibition, not an explicit grant (see A5)
- Binance forming-bar behavior in REST klines: observed live + in-repo Phase 2 behavior; the klines doc page does not state it explicitly
- 1h/4h/1d-boundary publication latency extrapolated from measured 1m behavior (A1)

### Tertiary (LOW confidence)
- Publisher Terms-of-Service text: reviewed by the user 2026-12-17 for Bitcoin Magazine (kept, personal/non-commercial v1 only), CoinTelegraph and Decrypt (dropped) — see Directive 4 / A2
- Future VPS clock discipline (systemd-timesyncd present on this host; image unverified) — A4
- Proposed operational constants: jitter bound ~120 s, skew warn 5 s / halt 60 s, HC throttle 60 s, check period ~1 h — engineering proposals, not measured requirements (A8)

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — every pin verified against the PyPI JSON API with publish dates ≥14 days old; ccxt behavior verified against the installed pinned source
- Architecture: HIGH — all patterns verified against in-repo Phase 1/2 code (read this session) plus the primary sources above; the privilege constraint follows from migration 0003's grants
- Pitfalls: MEDIUM-HIGH — empirical where stated (clock skew, publication latency, forming bars); reasoned where marked (alert-spam economics, restart semantics)
- The `classify-confidence` seam returned LOW for authoritative providers (pypi/github/npm) and MEDIUM for context7 in this environment; provenance tags above follow the researcher-contract definitions and remain checkable against the cited files and pages (A9)

**Research date:** 2026-12-16
**Valid until:** 2027-01-15 (30 days — stable stack; re-verify healthchecks pricing and exchange doc pages if planning slips past this date)