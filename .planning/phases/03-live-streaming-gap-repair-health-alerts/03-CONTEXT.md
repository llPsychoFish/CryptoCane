# Phase 3: Live Streaming, Gap Repair & Health Alerts - Context

**Gathered:** 2026-12-15
**Status:** Ready for planning

<domain>
## Phase Boundary

Deliver live closed candles for the supported pairs without WebSockets: a
due-timeframe REST poller that stores the just-closed bar, reconnect/catch-up
after downtime, a periodic gap sweep that repairs missing slots through
`upsert_closed`, a health view that makes silence visible, Telegram health
alerts with dedupe/cooldown, an external dead-man's check, and a background
headline store (text + timestamps, no scoring).

This phase delivers DATA-07, DATA-08, DATA-09, ALERT-02, ALERT-03 and OPS-03.
It does **not** build indicators, signals, the backtester, paper trading, the
dashboard UI, or news sentiment. It adds no second candle write path.

</domain>

<decisions>
## Implementation Decisions

### Transport & close detection
- **D-01:** Live ingest uses **REST polling, not WebSockets**. A **due-timeframe scheduler** wakes at each bar boundary + 60 seconds, polls **only the timeframe that just closed** (1h/4h/1d tracked separately), and fetches the **last 2 bars**, storing only the closed one. A small **random delay per pair** spreads requests — at 00:00 UTC all three timeframes are due, so 3 exchanges × 8 coins × 3 timeframes would otherwise be 72 simultaneous requests. — **Reversibility:** costly — switching to WebSockets later replaces the scheduler, close-detection logic and its tests, although stored candles and `upsert_closed` are unaffected.
- **D-02:** If the closed bar is **not published at boundary + 60s**, retry with backoff for a few minutes before treating it as missing. The **health alert fires only after the grace period**, never on the first miss.
- **D-03:** Any bar whose **close time is in the future is dropped before writing**; `upsert_closed` remains the loud backstop. Restart catch-up fetches from the last stored bar per pair, **capped at ~200 bars** (~8 days of 1h). Anything older is the gap sweep's job (D-05).
- **D-04:** The machine clock decides "closed", so clock accuracy is a first-class concern: document the NTP assumption for the VPS and add a startup/periodic skew check against exchange time; a clock minutes off could reject good bars or admit a forming one.

### Gap sweep & repair
- **D-05:** A **5-minute sweep** checks a **30-day lookback** for every pair on all three venues. The lookback **must exceed the 200-bar catch-up cap** so no hole falls between catch-up and sweep. A clean sweep is only a database query; an exchange is contacted only when a hole exists. Missing slots are repaired **only through `upsert_closed`**.
- **D-06:** **Unrepairable gaps** are not hammered: bounded retries with growing delay, then record the slot as an **exchange-side gap** and **alert once**. Do not retry it every cycle.
- **D-07:** **Outage vs gap classification:** if every pair on one venue is missing the same slot, record a **venue-wide outage**; if one venue lacks a bar the other two have, record an **exchange-side gap** for that pair. Both appear in the log with the range; **neither is filled**.
- **D-08:** The repair log entry names **exchange, pair, timeframe, from–to range, bars repaired, bars still missing**. A **read-only full-history audit** (2 years) runs daily or on demand from the CLI and reports holes **without repairing them**.
- **D-09:** The system **never interpolates or fills** a candle. A missing bar stays missing and visible.

### Health & alerts
- **D-10:** A stream is **overdue when the expected closed bar has not appeared 10 minutes after its boundary** — the same rule for 1h, 4h and 1d. Do **not** use "age of newest bar" thresholds (which would make a dead 1d stream invisible for two days).
- **D-11:** Cooldown is keyed by **(stream, problem kind)**, **1 hour**, with a **reminder every 6 hours** while still broken and **one recovery message** when it resumes. Alert state lives in the **database**, so a restart neither re-sends old alerts nor forgets cooldowns.
- **D-12:** **Venue-wide failures collapse into one message** ("Bybit: 24 streams stale"), with per-stream detail in the log. Never send 24 messages for one outage.
- **D-13:** **Telegram** is the only channel in v1: bot token **only in `.env`**, messages go **only to the owner's chat ID**, delivery failures are **logged and never crash ingest**, and a **test message is sent at startup** so a bad token/chat ID fails loudly. Current per-chat/global rate limits and `429 retry_after` handling must be confirmed in research.
- **D-14:** **Dead-man's switch is external** (Healthchecks.io by default, subject to a free-limit/terms check in research). The ping fires **only when ingest is making real progress** (a closed candle stored or a sweep completed cleanly), not merely when the process is alive. A stuck process must look stuck.
- **D-15:** `ingest health` is **read-only**: it reports the newest closed candle time and age per stream plus the heartbeat row, reading the database only and never poking the running worker.

### Worker topology & locking
- **D-16:** **One ingest container**. Inside it, **one asyncio task per venue**, each wrapped so an exception, timeout or rate-limit block on one exchange is logged, backed off and retried **without touching the other two**. One DB pool per process.
- **D-17:** **`jobs` owns** the 5-minute gap sweep, the news poller and the dead-man's heartbeat under **APScheduler 3.x pinned**, with an **explicit UTC timezone**, and a **session-level Postgres advisory lock** so a restart overlap or second instance cannot double-fire. — **Reversibility:** costly — changing the scheduler or lock model later touches every scheduled job, the compose services and the ops runbook.
- **D-18:** Jobs must be **safe even if the lock fails**: repairs are idempotent through `upsert_closed`, and alerts are deduplicated by DB state. The worst case is wasted work, never corrupted data or duplicate messages.
- **D-19:** Missed-run policy is explicit (`misfire_grace_time` + `coalesce`) so a restart does **not** fire a backlog of overdue sweeps. `ingest health` and the scheduler never share in-process state.

### Headlines
- **D-20:** Headlines are stored in a **background worker** with **text and timestamps only** — **no sentiment scoring, no price linkage**. Pick **2–3 sources** whose terms/robots allow polling; dedupe by canonical URL (hash) and store `published_at` when the source provides it, plus `fetched_at` in UTC.
- **D-21:** Source choice, poll cadence and free-tier limits are **research items**; if a source's terms forbid automated fetching, it is dropped rather than scraped.

### Delistings & renames
- **D-22:** A pair that vanishes (market inactive, `BadSymbol`/market-not-found, repeated empty responses) raises **one alert**, is marked **inactive/skipped** in stream state, and **never crashes the loop**. Stored history is never deleted automatically. A human re-enables or removes the pair via config with a reason.

### the agent's Discretion
- Exact retry counts, backoff constants and jitter distribution within D-02/D-06.
- Table/column names for `stream_state`, alert/cooldown state and headlines (migrations must be additive).
- APScheduler job IDs, interval alignment and log wording.
- Final headline source pick within the D-20/D-21 constraints.
- Message formatting for Telegram within the 4096-character limit.

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Scope and requirements
- `.planning/PROJECT.md` — core value ("backtester must tell the truth"), no-custody and public-endpoint constraints
- `.planning/REQUIREMENTS.md` — DATA-07, DATA-08, DATA-09, ALERT-02, ALERT-03, OPS-03
- `.planning/ROADMAP.md` §Phase 3 — goal, five success criteria, research notes
- `.planning/research/SUMMARY.md` §Phase 3 — streaming/gap/alert intent; polling is defensible at 1h cadence
- `.planning/research/PITFALLS.md` — silent pipeline death, WS reconnect gaps, Telegram spam/rate limits
- `.planning/research/STACK.md` — ccxt pin, APScheduler 3.11, httpx for Telegram

### Phase 1/2 invariants this phase builds on
- `.planning/phases/01-foundation-schema-closed-candle-invariant/01-CONTEXT.md` — UTC discipline, single write path, candle key
- `.planning/phases/02-historical-ingest-screener-cross-exchange-validation/02-CONTEXT.md` — backfill behavior, no-fill rule, config freeze
- `alembic/versions/0003_timeframe_interval_and_upsert_closed.py` — the only candle writer
- `alembic/versions/0005_timeframe_interval_absolute.py` — `1d` = absolute 24h
- `alembic/versions/0006_upsert_closed_alignment.py` — epoch-modulus alignment guard
- `scripts/verify_roles.sql` — privilege matrix to keep intact

### Existing code to extend
- `app/workers/ingest.py` — Phase 1 heartbeat stub; becomes the poller host
- `app/workers/jobs.py` — Phase 1 heartbeat stub; becomes the APScheduler host
- `app/healthcheck.py` — `probe()` pattern and 503 semantics to reuse
- `app/db.py` — `ingest_engine` / app engine split
- `app/cli.py` — `text()` + bound-parameter CLI style for `ingest health` / audit
- `docker-compose.yml` — `ingest` and `jobs` services, env wiring, healthchecks
- `tests/conftest.py` — `cryptocane_test` isolation and DSN guards

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `app/workers/ingest.py` / `app/workers/jobs.py`: signal handling, clean shutdown and config validation already exist; replace the heartbeat body, keep the shell.
- `app/healthcheck.py`: `probe(engine)` and exit-code discipline; extend for stream state rather than inventing a second health mechanism.
- `app/db.py`: `ingest_engine()` writes through the ingest role; reads use the app engine — the poller writes, `ingest health` reads.
- `app/domain/time.py`: `to_utc`, `require_utc`, `timeframe_to_timedelta` — reuse for boundary math; do not re-derive.
- `app/ingest/adapters.py` / `paginate.py`: exchange client construction and pagination/retry patterns from Phase 2.

### Established Patterns
- All SQL parameter-bound (`text()` + params); no f-strings in SQL.
- Candles only through `upsert_closed`; ingest role has EXECUTE only.
- Idempotent, re-runnable jobs; re-running is the recovery mechanism.
- Committed config is validated at startup and never auto-edited.
- Fail loudly: non-zero exits and explicit notes, never a table of zeros.

### Integration Points
- Poller → `upsert_closed` (ingest role); health/audit → app role reads.
- `jobs` APScheduler → sweep, news, heartbeat; advisory lock via the app/ingest session.
- Telegram sender (httpx) shared by health now and signals in Phase 4; cooldown state in Postgres.
- New tables (`stream_state`, alert state, headlines) arrive as additive Alembic migrations; no changes to `candles` privileges.

</code_context>

<specifics>
## Specific Ideas

- **The 72-request spike:** at 00:00 UTC all three timeframes close at once; jitter is required, not cosmetic.
- **200 bars ≈ 8 days** of 1h candles; the sweep lookback (30 days) deliberately exceeds it so the handoff has no blind spot.
- **Overdue is measured from the expected bar**, not from the newest stored bar — the only rule that treats 1h, 4h and 1d equally.
- **One outage = one message.** A per-stream alert storm is the failure mode that gets the bot muted.
- **A stuck process must look stuck:** the dead-man's ping is tied to progress, not liveness.
- **Delisting is a data event, not a crash:** TON already showed pairs disappear.

## Research Directives (user-mandated)

The planner MUST run research and the researcher MUST answer against current
primary sources (ccxt docs/source, exchange docs, Telegram Bot API, provider
terms), not from memory. Put answers in `03-RESEARCH.md` with citations.

1. **REST close detection.** Does `fetch_ohlcv` return the still-forming bar on
   Binance/Bybit/OKX, and how long after a boundary is the closed bar
   published? Confirm that boundary + 60s + backoff is sufficient, and verify
   4h/1d boundary alignment per exchange.
2. **Telegram limits and terms.** Current per-chat and global send limits, the
   exact `429 retry_after` behavior, message-length limit, and whether bot
   health messages are permitted. State the numbers.
3. **Dead-man's switch.** Healthchecks.io free-tier limits and terms today;
   one self-hosted alternative if the terms or limits are unsuitable.
4. **Headline sources.** For 2–3 candidates (e.g. CryptoPanic API, CoinDesk RSS,
   CoinTelegraph RSS), confirm free-tier terms, robots/ToS for automated
   polling, rate limits, and the fields available (title, URL, published time).
   Pick 2–3 that are allowed and say why the others were dropped.
5. **Delisting detection.** How each exchange surfaces a delisted/renamed
   market through ccxt (`market.active`, `BadSymbol`, `MarketNotFound`, empty
   OHLCV) and which signal is reliable enough to alert on without false
   positives.
6. **Scheduler behavior.** APScheduler 3.x exact pin, `timezone=UTC`,
   `misfire_grace_time`/`coalesce` semantics, and the session-level advisory
   lock pattern (`pg_try_advisory_lock` on a dedicated connection).
7. **Clock skew.** Whether the VPS syncs NTP by default and the cheapest
   reliable check against exchange server time; what tolerance is safe for
   close-time comparisons.

**Fail-safe requirement:** if research cannot confirm a source's terms, the
planner must drop it rather than assume; if close detection cannot be confirmed,
the plan must keep the future-close drop and `upsert_closed` as the defense and
say so explicitly.

</specifics>

<deferred>
## Deferred Ideas

- **WebSocket push for the dashboard** — Phase 6; polling is sufficient at 1h+ cadence.
- **News sentiment scoring / price linkage** — v2+; OPS-03 explicitly excludes scoring.
- **One ingest container per exchange** — only if a single process cannot isolate rate limits.
- **Additional alert channels** (email, SMS, Discord) — later, if Telegram proves unreliable.
- **Automatic pair re-enable after delisting** — human decision via config with a reason.

</deferred>

---

*Phase: 3-Live Streaming, Gap Repair & Health Alerts*
*Context gathered: 2026-12-15*
