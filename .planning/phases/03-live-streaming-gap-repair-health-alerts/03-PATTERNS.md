# Phase 3: Live Streaming, Gap Repair & Health Alerts — Pattern Map

**Mapped:** 2026-12-16
**Files analyzed:** 24 (new + modified)
**Analogs found:** 21 / 24 with a direct in-repo analog

Analog sources are the Phase 1/2 modules named in `03-CONTEXT.md` `<canonical_refs>` and the notes block. Every excerpt below quotes real repository code with `file:line`; nothing is invented. Sections with no analog are listed in `## No Analog Found`.

---

## File Classification

| New/Modified File | Role | Data Flow | Closest Analog | Match Quality |
|-------------------|------|-----------|----------------|---------------|
| `app/ingest/poller.py` | service (pure policy + async venue loop) | request-response (REST poll) → CRUD write | `app/ingest/backfill.py` + `app/ingest/paginate.py` | role-match |
| `app/ingest/sweep.py` | service (gap SQL + classification) | batch scan → CRUD repair | `app/screener/metrics.py` + `app/ingest/backfill.py` | role-match |
| `app/ingest/news.py` | service (feed fetch/parse/dedupe) | request-response → CRUD write | `app/ingest/backfill.py` (write path) + `scripts/connectivity_test.py` (never-crash HTTP) | role-match |
| `app/healthstreams.py` | service (pure decision + definer-fn writers) | transform / event-driven decisions | `app/screener/metrics.py` + `app/screener/rules.py` | role-match |
| `app/notify.py` | service (external HTTP client) | request-response (one-way) | `scripts/connectivity_test.py` (never-crash HTTP) + `app/ingest/adapters.py:74-102` (bounded retry) | role-match |
| `app/workers/ingest.py` | worker (poller host) | streaming loop (long-running) | itself (Phase 1 shell, kept) | exact |
| `app/workers/jobs.py` | worker (scheduler host) | event-driven (scheduled) | itself (Phase 1 shell, kept) | exact |
| `app/healthcheck.py` | utility (probe) | request-response (DB read) | itself (`probe()` reused) | exact |
| `app/cli.py` | CLI | CRUD (read-only) | itself (`_inspect`, `--checksum-only`) | exact |
| `app/config.py` | config | — | itself (optional DSN fields) | exact |
| `app/seed.py` (read-only ref) | config/data | batch | `alembic/versions/0008_*.py` | exact |
| `alembic/versions/0009_*.py` | migration | CRUD (DDL + grants) | `alembic/versions/0003_*.py` | exact |
| `pyproject.toml` | config (deps) | — | itself (`ccxt==4.5.94` pin) | exact |
| `docker-compose.yml` | config (infra) | — | itself (`ingest`/`jobs` env blocks) | exact |
| `.env.example` | config template | — | itself (placeholder-only, `<...>` style) | exact |
| `tests/conftest.py` | test (fixture) | batch | itself (`_db_isolation`) | exact |
| `scripts/verify_roles.sql` | script (assertion) | batch | itself (per-block `DO $$` sections) | exact |
| `tests/integration/test_guard.py` | test | CRUD (privilege probes) | itself (`test_default_privileges_future_table`) | exact |
| `tests/unit/test_poller.py` | test (pure) | transform | `tests/unit/test_pagination.py` | exact |
| `tests/unit/test_overdue.py`, `test_alert_collapse.py` | test (pure) | transform | `tests/unit/test_pagination.py` (pure rule tests) | exact |
| `tests/unit/test_notify.py` | test (pure, mock transport) | request-response | `tests/unit/test_adapters.py:136-146` (injected `sleep`) | exact |
| `tests/unit/test_news.py` (+ fixtures) | test (pure) | transform | `tests/unit/test_adapters.py:60-93` (row-shape tests) | exact |
| `tests/integration/test_sweep.py`, `test_poller_write.py`, `test_alerts.py`, `test_health_streams.py`, `test_audit.py`, `test_news_db.py` | test (db-marked) | CRUD | `tests/integration/test_backfill.py` + `tests/integration/test_staleness.py` | exact |
| `tests/unit/fixtures/*.xml` | test fixture | — | (no existing fixture dir) | **no analog** |

---

## Pattern Assignments

### 1. `app/ingest/poller.py` (service — pure close detection + due-boundary math + async venue loop)

**Analog:** `app/ingest/paginate.py` (pure policy module shape) and `app/ingest/backfill.py` (page-loop + write path shapes). Split the module the same way those two are split: pure functions first, then the I/O loop.

**Module shape + docstring convention** (`app/ingest/paginate.py:1-13`):
```python
"""Pure candle pagination planner (Pitfall 2: off-by-one at page boundaries).

Exchanges interpret the ``since`` argument differently — Binance includes the
bar containing ``startTime``, Bybit rounds ``start`` up to the interval, OKX
needs ``before = since - 1`` — and ccxt hides that translation. The one rule
this module enforces is: advance to the *next interval boundary*,
``last_open_ms + tf_ms``. Advancing by ``last_open_ms + 1`` re-fetches the
boundary bar forever (or, against venues that round, skips one bar per page —
roughly 18 gaps across a two-year 1h pair).

Nothing here touches ccxt, the database, or the wall clock, so the arithmetic
is unit-testable without a network.
"""
from __future__ import annotations
```

**Pure-math + rejection discipline** (`app/ingest/paginate.py:17-31`):
```python
def plan_next(since_ms: int, tf_ms: int, page_size: int, now_ms: int) -> tuple[int, int]:
    """Return ``(since_ms, limit)`` for the next page, clamped to ``now_ms``.

    ``limit`` is capped so one page never asks for bars past ``now_ms``
    (``since_ms + limit * tf_ms <= now_ms``). ``limit == 0`` means the window is
    already exhausted — the caller must stop rather than fetch again.
    """
    if tf_ms <= 0:
        raise ValueError(f"tf_ms must be positive, got {tf_ms!r}")
    if page_size <= 0:
        raise ValueError(f"page_size must be positive, got {page_size!r}")
    remaining = (now_ms - since_ms) // tf_ms
    if remaining <= 0:
        return since_ms, 0
    return since_ms, min(page_size, remaining)
```
Apply to `select_closed_bar` and the due-boundary math: unknown timeframe raises via `timeframe_to_timedelta` (see below), never silently treated as a bar length.

**Reuse domain time, never re-derive** (`app/domain/time.py:16-20, 33-44`):
```python
_TIMEFRAMES: dict[str, timedelta] = {
    "1h": timedelta(hours=1),
    "4h": timedelta(hours=4),
    "1d": timedelta(days=1),
}
```
```python
def timeframe_to_timedelta(timeframe: str) -> timedelta:
    """Return the bar duration for a supported timeframe (``1h``/``4h``/``1d``).

    Raises ``ValueError`` for anything else so an unknown timeframe can never be
    silently treated as a bar length (the SQL NULL-interval trap, Pitfall 1).
    """
    try:
        return _TIMEFRAMES[timeframe]
    except KeyError:
        raise ValueError(
            f"unknown timeframe {timeframe!r}; expected one of {sorted(_TIMEFRAMES)}"
        ) from None
```

**Write path — the only candle writer, verbatim** (`app/ingest/backfill.py:48-53`):
```python
UPSERT_SQL = """
SELECT public.upsert_closed(
    :exchange, :instrument, :timeframe, :open_time,
    :open, :high, :low, :close, :volume
)
"""
```
Copy this constant into the poller rather than building a new statement; `03-RESEARCH.md` Pattern 3 requires the same write gate.

**Closed-bar filter already proven in-repo** (`app/ingest/backfill.py:245-249`) — the poller's future-close drop is the same predicate:
```python
        # Keep only closed bars inside the requested window: the newest REST row
        # is the still-forming candle (Pitfall 3), and nothing at/after until.
        rows = [
            row for row in page if row[0] + tf_ms <= now_ms and row[0] < until_ms
        ]
```
Plus the forming-bar drop, `app/ingest/adapters.py:131-140` (`sum_quote_volume` docstring + body), which documents that Binance is oldest-first and Bybit/OKX newest-first — normalize through `normalize_rows` first (`app/ingest/adapters.py:57-71`).

**Retry wrapper already exists — do not write a second one** (`app/ingest/adapters.py:74-102`):
```python
def call_with_retry(fn, *, retries: int = 4, base_delay: float = 1.0, sleep=None):
    ...
    if sleep is None:
        sleep = time.sleep
    for attempt in range(retries + 1):
        try:
            return fn()
        except _RATE_LIMIT_ERRORS:
            if attempt >= retries:
                raise
            delay = (base_delay * 4) * (2**attempt) + random.uniform(0, base_delay)
            sleep(delay)
        except _RETRYABLE_ERRORS:
            if attempt >= retries:
                raise
            delay = base_delay * (2**attempt) + random.uniform(0, base_delay)
            sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover
```
Note: this helper is **blocking** (`time.sleep`). `03-RESEARCH.md` Directive 1/Pitfall 1 requires calling it inside `asyncio.to_thread` so one venue's backoff cannot stall the loop.

**Venue adapter seam the poller calls through** (`app/ingest/adapters.py:203-210`):
```python
    def fetch_page(
        self, native_symbol: str, timeframe: str, since_ms: int, limit: int
    ) -> list[list]:
        """Fetch one page of raw OHLCV rows, normalised to ascending time."""
        rows = self.client.fetch_ohlcv(native_symbol, timeframe, since_ms, limit)
        # Bybit/OKX return newest-first; sort so ``rows[-1]`` is really the
        # newest bar and the cursor never moves backwards.
        return normalize_rows(rows)
```

**Per-pair-runaway guard naming** (`app/ingest/backfill.py:221-230`) — reuse the same "abort loudly, never hammer" wording for the poller's catch-up cap:
```python
    while cursor_ms < until_ms:
        if pages >= page_cap:
            raise BackfillAborted(
                f"{adapter.venue} {instrument} {timeframe}: page cap {page_cap} exceeded"
            )
        if time.monotonic() - started > wall_clock_seconds:
            raise BackfillAborted(
                f"{adapter.venue} {instrument} {timeframe}: wall clock "
                f"{wall_clock_seconds}s exceeded"
            )
```

**Unit-test analog:** `tests/unit/test_pagination.py:1-92` — module docstring states the pitfall, then one assertion per rule, including a "wrong implementation fails" test (`test_advance_is_not_plus_one`, lines 18-22) and a full-coverage simulation (`test_pages_cover_every_bar_exactly_once`, lines 86-92). `tests/unit/test_adapters.py:60-93` is the analog for row-shape/forming-bar assertions; `tests/unit/test_adapters.py:129-133` is the no-network `make_client` test pattern (monkeypatch `load_markets`).

---

### 2. `app/ingest/sweep.py` (service — gap SQL planner + venue-wide/exchange-side classification)

**Analog:** `app/screener/metrics.py` (parameter-bound read query + pure derivation functions) and `app/ingest/backfill.py` (repair writes reuse the write path).

**Parameter-bound SQL constant + docstring** (`app/screener/metrics.py:43-54`):
```python
# One parameter-bound aggregate: group by the natural candle key. ``:instrument``
# is a bound parameter and a NULL value disables the filter, so the same
# statement serves "all coins" and "one coin" without string building.
COMPLETENESS_SQL = """
SELECT exchange,
       instrument,
       timeframe,
       count(*)       AS bars,
       min(open_time) AS first_bar,
       max(open_time) AS last_bar
FROM public.candles
WHERE (CAST(:instrument AS text) IS NULL OR instrument = CAST(:instrument AS text))
GROUP BY exchange, instrument, timeframe
ORDER BY exchange, instrument, timeframe
"""
```
The gap-detection SQL belongs here in the same style; note the `CAST(:param AS text) IS NULL` idiom already lets one statement serve both the 30-day sweep and the 2-year audit (`03-CONTEXT.md` D-08).

**Frozen result dataclass** (`app/screener/metrics.py:57-74`):
```python
@dataclass(frozen=True)
class Completeness:
    """Per ``(exchange, instrument, timeframe)`` completeness and history.

    ``history_days`` and ``completeness_pct`` are independent facts: a coin can
    be 100% complete over a 400-day span and still fail the >=1-year rule.
    """

    exchange: str
    instrument: str
    timeframe: str
    bars: int
    first_bar: datetime
    last_bar: datetime
    expected_bars: int
    completeness_pct: Decimal
    history_days: int
```

**Read-only loader shape (app role, `engine.connect()`, `.all()`)** (`app/screener/metrics.py:138-160`):
```python
async def load_completeness(
    engine: AsyncEngine, instrument: str | None = None
) -> list[Completeness]:
    """Read completeness for every stored series (optionally one instrument).

    Runs one parameter-bound aggregate over ``public.candles``. An empty table
    returns ``[]`` — never an exception.
    """
    params = {"instrument": instrument}
    async with engine.connect() as conn:
        rows = (await conn.execute(text(COMPLETENESS_SQL), params)).all()
    ...
```

**Repair write reuse** (`app/ingest/backfill.py:101-140`): the sweep's repair loop copies `_write_page`'s page-transaction + per-row-fallback semantics; per `03-RESEARCH.md` Pattern 3 it must reuse `_write_page`/`UPSERT_SQL` rather than a new writer.

**Engine split to respect:** writes through `ingest_engine()` (`app/db.py:46-50`), reads through `app_engine()` (`app/db.py:53-55`). The jobs container needs the ingest DSN added in `docker-compose.yml` (`03-RESEARCH.md` Pattern 6).

---

### 3. `app/ingest/news.py` (service — RSS fetch/parse/dedupe/URL-hash)

**Analogs:** `scripts/connectivity_test.py` (polite external HTTP, identify yourself, never crash) + `app/ingest/backfill.py:48-53` (the write path) + `app/ingest/adapters.py:74-102` (bounded retry).

**Never-crash external HTTP + explicit User-Agent** (`scripts/connectivity_test.py:29, 34-45`):
```python
UA = "CryptoCane-connectivity/1.0 (smoke test)"
```
```python
def get(url, timeout=20):
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "application/json"}
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, dict(r.headers.items()), r.read(), time.time() - t0, None
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers.items()), e.read(), time.time() - t0, str(e)
    except Exception as e:  # noqa: BLE001 - report, don't crash the sweep
        return None, {}, b"", time.time() - t0, repr(e)
```
A feed failure is a stream-health event (`03-RESEARCH.md` Pitfall 8), never an exception that kills the jobs process. The dedupe insert goes through a `SECURITY DEFINER` writer (`ON CONFLICT (url_hash) DO NOTHING`) per `03-RESEARCH.md` Example 4 — see the migration pattern §10 below.

**UTC conversion comes from the domain, not a local helper** (`app/domain/time.py:47-51`):
```python
def require_utc(dt: datetime) -> datetime:
    """Return ``dt`` as an aware UTC datetime, rejecting naive input (Pitfall 9)."""
    if dt.tzinfo is None:
        raise ValueError("datetime must be timezone-aware UTC, got a naive datetime")
    return dt.astimezone(UTC)
```

---

### 4. `app/healthstreams.py` (service — overdue rule + alert decision, pure; stream_state/alert_state writers)

**Analogs:** `app/screener/rules.py` (pure decision objects) and `app/screener/metrics.py` (loaded result + DB read shape).

**Pure decision-object pattern** (`app/screener/rules.py` — see `app/cli.py:1019-1047` for how a decision is consumed):
```python
            metrics = CoinMetrics(
                coin=coin,
                venues_listed=listed_venues,
                history_days=history_days,
                completeness_pct=completeness_pct,
                quote_volume_30d=volume,
                spread_bps=spread,
                stale_days=stale,
            )
            decision = admission(
                metrics, thresholds, role=universe.coins[coin].role
            )
            screener_rows.append(
                ScreenerRow(
                    ...
                    status=decision.status,
                    failing=decision.failing,
```
The overdue rule (D-10), cooldown/reminder decision (D-11) and venue-wide collapse (D-12) belong in the same shape: frozen dataclasses in, decision objects out, no clock and no DB inside.

**DB-read shape for `ingest health`** (reuse `app/screener/metrics.py:138-160` above, on the app engine).

**Unit-test analog:** `tests/unit/test_screener.py` / `tests/unit/test_select.py` drive pure decisions directly; `03-RESEARCH.md` requires the alert state machine be testable with a fake clock (plan check #3).

---

### 5. `app/notify.py` (service — httpx Telegram sender + Healthchecks ping)

**Analogs:** `app/ingest/adapters.py:74-102` (bounded retry with injectable `sleep`) and `scripts/connectivity_test.py:44` (never-crash). The existing repo has no httpx-async-client module — the retry-with-injectable-sleep contract is the transferable pattern, and the secret-handling pattern comes from `app/healthcheck.py:80` and `tests/unit/test_secrets.py`.

**Retry with injectable sleep (testable, no real waiting)** (`app/ingest/adapters.py:87-96`):
```python
    if sleep is None:
        sleep = time.sleep
    for attempt in range(retries + 1):
        try:
            return fn()
        except _RATE_LIMIT_ERRORS:
            if attempt >= retries:
                raise
            delay = (base_delay * 4) * (2**attempt) + random.uniform(0, base_delay)
            sleep(delay)
```
Applied to Telegram 429 `retry_after` (`03-RESEARCH.md` Example 2) and to the throttled Healthchecks ping (Example 3). Tests inject a recording `sleep` — analog: `tests/unit/test_adapters.py:136-146`:
```python
def test_transient_network_error_is_retried_then_succeeds():
    calls: list[int] = []
    delays: list[float] = []

    def fn():
        calls.append(1)
        if len(calls) < 3:
            raise ccxt.NetworkError("connection reset")
        return "ok"

    assert call_with_retry(fn, sleep=delays.append) == "ok"
    assert len(calls) == 3
    assert len(delays) == 2
```

**Never log a secret; generic message requirement** (`app/healthcheck.py:80`):
```python
    # Generic message only — never echo the DSN or a password (T-01-10).
```
Applied to the token-bearing Telegram URL and the HC ping URL (both are capability secrets per `03-RESEARCH.md` §Security V14).

**Secret-scan extension pattern** (`tests/unit/test_secrets.py:32-45`): the new env names (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `HEALTHCHECKS_PING_URL`) match the existing `ASSIGNMENT_RE` key class (`TOKEN|SECRET|API_KEY`) — the token and chat-id names are already covered; `HEALTHCHECKS_PING_URL` needs an explicit extension of the key class or a dedicated assertion.
```python
ASSIGNMENT_RE = (
    r"(^|[^A-Za-z0-9_])[A-Za-z0-9_]*(PASSWORD|TOKEN|SECRET|API_KEY)"
    r"[ \t]*=[ \t]*[\"']?[A-Za-z0-9._~+/-]{4,}([\"' \t]|$)"
)
# Never scan Markdown/planning docs (they quote placeholder patterns by design)
# or the .env.example template (checked separately for *real* values below).
SCAN_PATHSPECS = (":!*.md", ":!.planning/**", ":!.env.example")
```

---

### 6. `app/workers/ingest.py` (worker — REPLACE heartbeat body, KEEP the shell)

**Analog:** itself — Phase 1's shell is the pattern `03-CONTEXT.md` says to keep (`app/workers/ingest.py:1-12` docstring + `26-43` loop + `46-57` main).

**Keep: signal handling, clean shutdown, `wait_for(stop.wait(), timeout=...)` heartbeat idiom** (`app/workers/ingest.py:26-43`):
```python
async def _run(engine: AsyncEngine) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # pragma: no cover - non-Unix platforms
            pass
    try:
        while not stop.is_set():
            ok = await probe(engine)
            print(f"ingest: heartbeat {'ok' if ok else 'db-unreachable'}", flush=True)
            try:
                await asyncio.wait_for(stop.wait(), timeout=HEARTBEAT_SECONDS)
            except TimeoutError:
                pass
    finally:
        await engine.dispose()
```

**Keep: refuse to start on invalid committed config, exit 2 loudly** (`app/workers/ingest.py:47-56`):
```python
    try:
        fingerprint = validate_startup_config()
    except ConfigError as exc:
        print(f"ingest: refusing to start — {exc}", flush=True)
        raise SystemExit(2) from None
    print(f"config: {fingerprint}", flush=True)
```
D-13's startup Telegram test message slots in beside this: a bad token/chat ID must fail at startup, in the same loud style.

**Replace only:** the heartbeat body. The per-venue asyncio task shell goes inside `_run`'s `try:` block; note `app/workers/__init__.py:1-5` documents why a streaming loop lives in its own container, never inside a FastAPI worker.

---

### 7. `app/workers/jobs.py` (worker — REPLACE heartbeat body, KEEP the shell)

**Analog:** `app/workers/jobs.py:1-11` (docstring), `25-42` (identical `_run` shell), `45-46` (`main`). Same keep/replace rule as §6: keep the signal loop and app-role engine, replace the heartbeat body with the APScheduler host + advisory lock + notifier startup.

Note `app/workers/jobs.py:45-46` has no config-validation gate yet, while `ingest.py` does — `03-CONTEXT.md` D-17/D-19 make `jobs` the scheduler host, so the startup-gate shape from `app/workers/ingest.py:47-56` should be mirrored (wording: `jobs: refusing to start — {exc}`).

---

### 8. `app/healthcheck.py` (utility — EXTEND with stream-state read, keep `probe()`)

**Analog:** itself. `probe()` is the shared, never-raises contract (`app/healthcheck.py:42-58`):
```python
async def probe(engine: AsyncEngine, timeout: float = PROBE_TIMEOUT_SECONDS) -> bool:
    """Return True only when the DB is reachable and both phase objects exist.

    Never raises: any connection/schema/timeout failure is a ``False`` (the
    caller turns that into 503 / exit 1). ``CancelledError`` is a ``BaseException``
    and is deliberately *not* caught, so an outer cancellation still propagates.
    """

    async def _run() -> bool:
        async with engine.connect() as conn:
            row = (await conn.execute(text(SCHEMA_PROBE_SQL))).one()
            return bool(row.candles_ok) and bool(row.upsert_ok)

    try:
        return await asyncio.wait_for(_run(), timeout=timeout)
    except Exception:  # noqa: BLE001 - a health probe must never crash its caller
        return False
```
The stream-state read for `ingest health` is a *separate* function in the same file (D-15: read-only, DB only, never pokes the worker) — do not fold it into `probe()`, which both the Compose healthcheck and `GET /health` depend on (`app/healthcheck.py:10-15, 78-87`).

**Schema-object probe idiom** (`app/healthcheck.py:29-37`) — the pattern to copy if stream_state/headlines presence needs asserting:
```python
SCHEMA_PROBE_SQL = """
SELECT to_regclass('public.candles') IS NOT NULL AS candles_ok,
       EXISTS (
           SELECT 1
           FROM pg_proc p
           JOIN pg_namespace n ON n.oid = p.pronamespace
           WHERE n.nspname = 'public' AND p.proname = 'upsert_closed'
       ) AS upsert_ok
"""
```

---

### 9. `app/cli.py` (CLI — ADD `ingest health` / `ingest audit` subcommands)

**Analog:** itself. Three pieces to copy verbatim.

**Read-only subcommand on the app role + table printing + "(no … stored)" fallback** (`app/cli.py:72-81, 113-128`):
```python
INSPECT_SQL = """
SELECT exchange,
       instrument,
       timeframe,
       count(*) AS candle_count,
       max(open_time + public.timeframe_interval(timeframe)) AS newest_closed_bar
FROM public.candles
GROUP BY exchange, instrument, timeframe
ORDER BY exchange, instrument, timeframe
"""
```
```python
async def _inspect() -> int:
    engine = app_engine()
    try:
        async with engine.connect() as conn:
            rows = (await conn.execute(text(INSPECT_SQL))).all()
    finally:
        await engine.dispose()

    print(f"{'exchange':<10} {'instrument':<10} {'tf':<4} {'candles':>8}  newest_closed_bar")
    print("-" * 66)
    for exchange, instrument, timeframe, candle_count, newest in rows:
        newest_str = newest.isoformat() if newest is not None else "-"
        print(f"{exchange:<10} {instrument:<10} {timeframe:<4} {candle_count:>8}  {newest_str}")
    if not rows:
        print("(no candles stored)")
    return 0
```

**Pure exit-decision function (not inline logic)** — `03-CONTEXT.md` "fail loudly, never a table of zeros" (`app/cli.py:246-265`):
```python
def backfill_exit_code(results: list) -> int:
    """Non-zero when any pair failed after its retries or stopped early."""
    return (
        EXIT_OTHER_ERROR
        if any(
            (result.note or "").startswith(_INCOMPLETE_NOTE_PREFIXES)
            for result in results
        )
        else EXIT_OK
    )


def screen_exit_code(measured_coins: int) -> int:
    """0 only when at least one coin got a measurement from a live venue.

    ``screen`` is meaningless when every venue failed: the report would rank
    zeros and label healthy coins as failing. That is a data failure, not a
    clean run, so it exits non-zero and writes no report.
    """
    return EXIT_OK if measured_coins else EXIT_OTHER_ERROR
```
Exit-code constants (`app/cli.py:57-64`): `EXIT_OK = 0`, `EXIT_UNEXPECTED_SUCCESS = 1`, `EXIT_OTHER_ERROR = 2`, `EXIT_REJECTED = 3` — reuse these for the new subcommands.

**Subcommand registration + dispatch** (`app/cli.py:1477-1490, 1636-1658`):
```python
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("inspect", help="print candle counts + newest closed bar (app role, SELECT)")
```
```python
    if args.command == "inspect":
        return asyncio.run(_inspect())
    ...
    if args.command == "seed":
        return asyncio.run(_seed())
```
Also copy the help-string style naming the role (e.g. `"(app role, SELECT)"`) — the new subcommands' help must state read-only. Lazy ccxt import idiom: `app/cli.py:304` (`# Imported lazily so `inspect`/`seed` never import ccxt.`) — `ingest health`/`audit` must not import ccxt either.

---

### 10. `alembic/versions/0009_*.py` (migration — additive tables + SECURITY DEFINER writers)

**Analog:** `alembic/versions/0003_timeframe_interval_and_upsert_closed.py` — this is *the* pattern `03-RESEARCH.md` Pattern 6 mandates.

**Revision header + the "why privileges, not convention" docstring** (`alembic/versions/0003_*.py:1-21`):
```python
"""timeframe_interval + upsert_closed guard (the only candle write path)

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-07

D-07/D-08: the closed-candle rule is enforced by PostgreSQL privileges, not by
application convention. Runtime roles get no table DML; the ingest role gets
EXECUTE on upsert_closed only. SECURITY DEFINER + fixed search_path (pg_temp
last) + schema-qualified public.candles. No explicit BEGIN/COMMIT — Alembic runs
the whole revision in one transaction, so CREATE + REVOKE/GRANT are atomic.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
```

**SECURITY DEFINER + fixed search_path body** (`alembic/versions/0003_*.py:40-124`, excerpt):
```sql
        CREATE FUNCTION public.upsert_closed(
            p_exchange   text,
            ...
        ) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE
            v_close        timestamptz;
            ...
        BEGIN
```
Copy the `SET search_path = public, pg_temp` clause and the schema-qualified `public.candles` references verbatim into every new writer function (`heartbeat_stream`, alert-state writer, repair-log writer, headline writer).

**REVOKE FROM PUBLIC then GRANT EXECUTE to the runtime roles** (`alembic/versions/0003_*.py:126-140`):
```python
    # Function EXECUTE is granted to PUBLIC by default; revoke it and grant only
    # to the ingest role (T-01-03). App needs timeframe_interval for inspect.
    op.execute(f"REVOKE ALL ON FUNCTION {UPSERT_SIG} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {UPSERT_SIG} TO cryptocane_ingest")
```
`UPSERT_SIG` is a full signature string (`alembic/versions/0003_*.py:22-25`) used by both the REVOKE and GRANT — declare one constant per new function the same way.

**Narrow, non-destructive downgrade** (`alembic/versions/0007_*.py:43-46`, `0008_*.py:38-46`) — additive revisions down-migrate to exactly what they added and nothing more:
```python
def downgrade() -> None:
    op.execute(f"DROP FUNCTION {UPSERT_SIG}")
    op.execute("DROP FUNCTION public.timeframe_interval(text)")
```

**Do NOT touch `candles` privileges** — `alembic/versions/0008_*.py:16` states it explicitly: `"No grant is added and no table is created (Pitfall 11) — scripts/verify_roles.sql stays exactly as Phase 1 left it."`

---

### 11. `tests/conftest.py` (fixture — extend truncation list additively)

**Analog:** itself. Extend `_db_isolation` (`tests/conftest.py:100-114`) while keeping the two guards named in the module docstring (`:1-15`): `cryptocane_test` DSN check before Alembic, and per-connection `current_database()` re-assertion.

**The truncation line to extend** (`tests/conftest.py:100-114`):
```python
@pytest_asyncio.fixture(autouse=True)
async def _db_isolation(request: pytest.FixtureRequest):
    """TRUNCATE ``candles`` as owner before each ``@pytest.mark.db`` test."""
    if request.node.get_closest_marker("db") is None:
        yield
        return
    # Resolve lazily so a unit-only run never migrates or connects.
    request.getfixturevalue("_migrated_test_db")
    dsns = request.getfixturevalue("test_dsns")
    conn = await _connect_checked(dsns["owner"])
    try:
        await conn.execute("TRUNCATE public.candles")
        yield
    finally:
        await conn.close()
```
Pitfall 13: the new tables (`stream_state`, alert state, `repair_log`, `headlines`) must join the TRUNCATE. Keep the `_connect_checked` guard (`:87-97`) and the `TEST_DB_NAME` abort (`:59-66`).

---

### 12. `scripts/verify_roles.sql` (script — extend additively, one block per new function)

**Analog:** itself. Copy the block structure: `\echo` header, `DO $$ … BEGIN … RAISE EXCEPTION … END $$;` with `aclexplode` catalog introspection (never `has_*_privilege` on another role — see the header comment `scripts/verify_roles.sql:7-11`).

**Function EXECUTE block to clone per new definer function** (`scripts/verify_roles.sql:56-108`, excerpt):
```sql
\echo 'verify_roles: function EXECUTE grants (upsert_closed ingest-only, timeframe_interval app)'
DO $$
DECLARE
    v_upsert    regprocedure :=
        'public.upsert_closed(text,text,text,timestamptz,numeric,numeric,numeric,numeric,numeric)'::regprocedure;
    v_acl       aclitem[];
    ...
BEGIN
    ...
    IF NOT EXISTS (
        SELECT 1 FROM aclexplode(v_acl) a
         WHERE a.grantee = v_ingest AND a.privilege_type = 'EXECUTE'
    ) THEN
        RAISE EXCEPTION 'cryptocane_ingest lacks EXECUTE on upsert_closed';
    END IF;
    IF EXISTS (
        SELECT 1 FROM aclexplode(v_acl) a
         WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE'
    ) THEN
        RAISE EXCEPTION 'PUBLIC holds EXECUTE on upsert_closed (default grant not revoked)';
    END IF;
END $$;
```
Also clone the future-table default-privileges block (`scripts/verify_roles.sql:150-183`), which is the invariant the new tables must not violate, and keep `\set ON_ERROR_STOP on` (`:13`) plus the closing `\echo 'verify_roles: ALL CHECKS PASSED'` (`:208`).

---

### 13. `tests/integration/test_guard.py` (test — extend additively)

**Analog:** itself.

**The exact test to clone per new table/function — future-table SELECT-only** (`tests/integration/test_guard.py:221-243`):
```python
async def test_default_privileges_future_table(
    owner_conn: asyncpg.Connection,
    ingest_conn: asyncpg.Connection,
    app_conn: asyncpg.Connection,
):
    await owner_conn.execute("CREATE TABLE public._priv_probe (id int)")
    try:
        # Default privileges grant SELECT on future owner tables to both roles.
        assert await ingest_conn.fetchval("SELECT count(*) FROM public._priv_probe") == 0
        assert await app_conn.fetchval("SELECT count(*) FROM public._priv_probe") == 0

        for conn in (ingest_conn, app_conn):
            for statement in (
                "INSERT INTO public._priv_probe VALUES (1)",
                "UPDATE public._priv_probe SET id = 2 WHERE false",
                "DELETE FROM public._priv_probe WHERE false",
                "TRUNCATE public._priv_probe",
            ):
                with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError) as excinfo:
                    await conn.execute(statement)
                assert excinfo.value.sqlstate == "42501", statement
    finally:
        await owner_conn.execute("DROP TABLE IF EXISTS public._priv_probe")
```
Phase 3 adds one per new table: direct INSERT/UPDATE on `stream_state`/alert state/`repair_log`/`headlines` must still be rejected for both runtime roles.

**Per-function EXECUTE-ACL test** (`tests/integration/test_guard.py:297-327`) — clone the `aclexplode` PUBLIC check for each new definer function:
```python
    # PUBLIC must not hold EXECUTE either. PUBLIC is not a role, so inspect the
    # function ACL: no row with grantee = 0 (PUBLIC) and privilege_type = EXECUTE.
    public_exec_rows = await owner_conn.fetchval(
        """
        SELECT count(*)
        FROM pg_proc p
        CROSS JOIN LATERAL aclexplode(
            coalesce(p.proacl, acldefault('f', p.proowner))
        ) acl
        WHERE p.oid = $1::regprocedure
          AND acl.grantee = 0
          AND acl.privilege_type = 'EXECUTE'
        """,
        UPSERT_SIG,
    )
    assert public_exec_rows == 0
```
Module header (`tests/integration/test_guard.py:1-7`) states the SQLSTATE assertions convention — reuse it verbatim (42501 for permission, 23514 for rejection).

---

### 14. `tests/unit/test_poller.py`, `test_overdue.py`, `test_alert_collapse.py` (pure unit tests)

**Analog:** `tests/unit/test_pagination.py:1-92` — the canonical pure-policy test module for this repo.

Structure to copy: module docstring naming the pitfall (line 1), `from __future__ import annotations` (line 2), imports (3-8), fixed constants (10-11), one assertion per rule including a "the wrong implementation fails here" test (18-22), and a simulation test that covers every case exactly once (86-92):
```python
def test_pages_cover_every_bar_exactly_once():
    # No overlap and no skip: the concatenated pages are exactly the full range.
    total_bars = 1234
    page_size = 500
    pages = _simulate(START, total_bars, page_size, TF_MS)
    covered = [since + i * TF_MS for since, limit in pages for i in range(limit)]
    assert covered == [START + i * TF_MS for i in range(total_bars)]
```
`tests/unit/test_adapters.py:136-146` is the analog for the jitter/backoff test (inject `sleep`, assert call counts and delays).

---

### 15. `tests/unit/test_notify.py` (+ `tests/unit/test_secrets.py` extension)

**Analog:** `tests/unit/test_adapters.py:136-146` (injected sleep) + `tests/unit/test_secrets.py` (secret hygiene). `httpx` is already a dev dependency (`pyproject.toml:22`) and `httpx.MockTransport`/`ASGITransport` is already used in this repo — `tests/integration/test_health.py:29-33`:
```python
def _get_health(engine: AsyncEngine) -> httpx.Response:
    app = create_app(engine=engine)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get("/health")
```
For `test_notify.py` the sender must take a transport/client seam so no network is used (`03-RESEARCH.md` test map, ALERT-02 row). The secret-scan extension is §5 above.

---

### 16. `tests/integration/test_sweep.py`, `test_poller_write.py`, `test_alerts.py`, `test_health_streams.py`, `test_audit.py`, `test_news_db.py` (db-marked)

**Analog:** `tests/integration/test_backfill.py` — test doubles at the adapter seam + role-scoped engine fixtures.

**Adapter-seam doubles** (`tests/integration/test_backfill.py:55-111`) — the poller/sweep/signal tests reuse this exact double style:
```python
class StubAdapter:
    """Test double at the adapter seam: fixed rows, ascending, honouring ``since``."""

    venue = "binance"
    page_size = 500
    quote_volume_index = 7

    def __init__(self, rows: list[list]):
        self._rows = [list(row) for row in rows]

    def native_symbol(self, instrument: str) -> str:
        return instrument.replace("/", "")

    def fetch_page(
        self, native_symbol: str, timeframe: str, since_ms: int, limit: int
    ) -> list[list]:
        return [list(row) for row in self._rows if row[0] >= since_ms][:limit]
```
Plus `AllRowsAdapter` (`:74-85` — "as if a venue ignored ``limit``", which exercises the forming-bar filter), `EndlessAdapter` (`:88-111` — trips the page cap), `GridStubAdapter` (`:141-177` — time-aligned rows, for gap detection) and `FailingAdapter` (`:180-191` — `ccxt.NetworkError` on every fetch, the delisting/transport-failure double).

**Role-scoped engine fixtures** (`tests/integration/test_backfill.py:114-131`):
```python
@pytest_asyncio.fixture
async def ingest_engine(test_dsns: dict[str, str]):
    """Async engine bound to the ingest role on ``cryptocane_test``."""
    engine = create_async_engine(test_dsns["ingest"], pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()
```

**Seeding closed bars through the owner for read-path tests** (`tests/integration/test_staleness.py:39-43, 69-87`) — the analog for `test_health_streams.py` (seed newest bar per stream, then assert the read-only `ingest health` output) and `test_audit.py` (seed a hole, assert the audit reports and repairs nothing):
```python
_INSERT = (
    "INSERT INTO public.candles "
    "(exchange, instrument, timeframe, open_time, open, high, low, close, volume) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)"
)
```
```python
async def test_ton_dead_series_fails_staleness_and_launch_coins_pass(
    test_dsns, owner_conn
):
    ...
    await owner_conn.execute(
        _INSERT, "binance", "TON/USDT", "1d", _TON_LAST_DAILY, *ohlc
    )
```
`tests/integration/test_staleness.py:1-15` is also the docstring template: name the decision IDs, then state *why* the test is DB-backed ("It is a DB test because the staleness input is read from ``public.candles``, not constructed by hand. No network is used.").

---

## Shared Patterns

### Single candle write path
**Source:** `app/ingest/backfill.py:48-53` (`UPSERT_SQL`), guarded by `alembic/versions/0003_*.py:82-86` (`IF v_close > now() THEN RAISE EXCEPTION 'unclosed bar: …'`) and `:113-118` (`ON CONFLICT … DO NOTHING`).
**Apply to:** `app/ingest/poller.py`, `app/ingest/sweep.py` (repair writes), catch-up, every new test that writes a candle.
```python
UPSERT_SQL = """
SELECT public.upsert_closed(
    :exchange, :instrument, :timeframe, :open_time,
    :open, :high, :low, :close, :volume
)
"""
```

### Privilege invariant: SECURITY DEFINER + EXECUTE-only for every new write
**Source:** `alembic/versions/0003_*.py:126-140`; verified by `scripts/verify_roles.sql:56-108` and `tests/integration/test_guard.py:221-243`.
**Apply to:** `alembic/versions/0009_*.py` (stream_state, alert state, repair_log, headlines writers), `scripts/verify_roles.sql`, `tests/integration/test_guard.py`, `tests/conftest.py`.
```python
    op.execute(f"REVOKE ALL ON FUNCTION {UPSERT_SIG} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {UPSERT_SIG} TO cryptocane_ingest")
```

### Parameter-bound SQL only (`text()` + params, never f-strings)
**Source:** `app/screener/metrics.py:41-54` (`COMPLETENESS_SQL`), `app/ingest/backfill.py:143-149` (`_BOUNDS_SQL`), `app/cli.py:72-88`.
**Apply to:** the gap SQL in `app/ingest/sweep.py`, the stream-state reads in `app/healthstreams.py`, the CLI reads in `app/cli.py`, and every new migration that queries data (`alembic/versions/0008_*.py:41-46` uses f-strings only for *fixed* constant lists built from module constants, never for values).

### Never-crash external HTTP; log and continue
**Source:** `scripts/connectivity_test.py:44` (`except Exception as e:  # noqa: BLE001 - report, don't crash the sweep`), `app/healthcheck.py:57` (`# noqa: BLE001 - a health probe must never crash its caller`), `app/ingest/backfill.py:371` (`except Exception as exc:  # noqa: BLE001 - isolate one pair`).
**Apply to:** `app/notify.py` (Telegram delivery, HC ping), `app/ingest/news.py` (feed fetch), per-venue tasks in `app/workers/ingest.py`, per-job bodies in `app/workers/jobs.py`. The `# noqa: BLE001` comment with an explicit reason is a repo convention (`ruff` selects `B`, `pyproject.toml:48`).

### Bounded retry with injectable sleep
**Source:** `app/ingest/adapters.py:74-102`.
**Apply to:** `app/notify.py` (Telegram 429 `retry_after`, 5xx backoff), HC ping throttle, feed fetches, and the poller's first-miss retry (D-02). Never write a second retry helper — `03-RESEARCH.md` "Don't Hand-Roll" names `call_with_retry` as the existing one.

### Pure decision functions over frozen dataclasses
**Source:** `app/ingest/paginate.py:17-45`, `app/screener/rules.py` (`admission`/`evaluate`), `app/cli.py:97-110` (`decide_exit_code`), `246-265` (`backfill_exit_code`, `screen_exit_code`).
**Apply to:** overdue rule, alert/cooldown decision, venue-wide collapse, gap classification, jitter bound, exit codes of `ingest health` / `ingest audit`.

### Time discipline: convert once, in the domain, always UTC-aware
**Source:** `app/domain/time.py:23-51`; re-exported from `app/domain/__init__.py:8-19`.
**Apply to:** due-boundary math, overdue evaluation, `published_at`/`fetched_at` for headlines, repair-log timestamps, every new SQL param passed as a datetime.

### Loud failure, never a table of zeros
**Source:** `app/cli.py:258-265` (`screen_exit_code` docstring), `app/workers/ingest.py:47-56` (refuse to start), `app/healthcheck.py:80-87` (exit 1 with a generic message).
**Apply to:** the D-13 startup Telegram test message, `ingest health` when no stream_state row exists, the sweep's clean-vs-holes reporting, and the news poller's zero-items handling.

### Venue isolation: one failure never aborts the others
**Source:** `app/ingest/backfill.py:371-398` (per-pair try/except that records the failure and keeps sweeping), `app/cli.py:579-594` (a failed client build is a finding, not fatal).
**Apply to:** per-venue asyncio tasks (D-16), per-feed news polling, per-job error handling in `app/workers/jobs.py`.

---

## No Analog Found

Files with no close match in the codebase (planner should use `03-RESEARCH.md` patterns and the shared patterns above):

| File | Role | Data Flow | Reason |
|------|------|-----------|--------|
| `app/notify.py` | service | request-response (one-way HTTP, mock-transport tests) | No outbound HTTP client module exists; `scripts/connectivity_test.py` uses stdlib `urllib` and is a script, not a seam. Retry/secret/never-crash patterns transfer (§5/§15) but the httpx async-client module shape itself is new. |
| `tests/unit/fixtures/*.xml` | test fixture | — | `tests/` has no fixtures directory today (`find` shows only `.py` files). Create the directory and the captured-feed loading pattern from scratch. |
| `app/healthstreams.py` (module name/location) | service | event-driven decisions | No top-level health/alert domain module exists; `probe()` in `app/healthcheck.py` is a boolean DB probe, not a health *policy* module. Analog patterns are split across `app/screener/rules.py` (pure decisions) and `app/screener/metrics.py` (loaded reads). |

---

## Metadata

**Analog search scope:** `app/` (workers, ingest, domain, screener, compare, configs), `alembic/versions/`, `tests/unit/`, `tests/integration/`, `scripts/`, `docker-compose.yml`, `pyproject.toml`, `.env.example`
**Files scanned:** 29
**Pattern extraction date:** 2026-12-16
**Excerpt rule:** every code block above is copied verbatim from the repository file at the stated line range; no code was composed or approximated.

**Reading list for the planner** (all quoted above, in the order they matter):
1. `app/workers/ingest.py` + `app/workers/jobs.py` — the shells to keep
2. `app/ingest/backfill.py` — the write path, page loop, runaway guards, per-pair isolation
3. `app/ingest/adapters.py` — `call_with_retry`, `normalize_rows`, `fetch_page`, `is_listed`, `make_client`
4. `app/ingest/paginate.py` — the pure-policy module template
5. `app/screener/metrics.py` — parameter-bound read + frozen dataclass + pure derivation
6. `alembic/versions/0003_timeframe_interval_and_upsert_closed.py` — the SECURITY DEFINER + grants pattern
7. `tests/conftest.py`, `tests/integration/test_guard.py`, `scripts/verify_roles.sql` — the privilege invariant and its three verifiers
8. `app/cli.py` — exit-code contract, read-only subcommand shape, argparse registration
9. `tests/integration/test_backfill.py` + `tests/integration/test_staleness.py` — the two db-marked test templates
10. `tests/unit/test_pagination.py` + `tests/unit/test_adapters.py` — the two unit-test templates