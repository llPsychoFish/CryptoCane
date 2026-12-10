# Phase 2: Historical Ingest, Screener & Cross-Exchange Validation — Pattern Map

**Mapped:** 2026-12-09
**Files analyzed:** 31 (new/modified)
**Analogs found:** 18 real analog files / 31 — 13 files have no true analog (greenfield subpackages)

## Codebase reality check

Phase 1 actually shipped code, so unlike Phase 1's map this is **not** greenfield. The real
convention set lives in exactly these files:

| File | What it establishes |
|---|---|
| `app/db.py` | role-bound engine accessors; the only way to reach a DSN |
| `app/cli.py` | `argparse` subcommands, `asyncio.run(_cmd())`, exit-code contract, `text()` + bound params, stdout table formatting, per-row `UPSERT_SQL` |
| `app/seed.py` | idempotent `ON CONFLICT` seed as module-level constant statements + `apply_seed(conn)` |
| `app/config.py` | pydantic-settings singleton, **deliberately tolerant** of missing DSNs |
| `app/domain/{time,money,types}.py` | pure, DB-free helpers: integer epoch math, `Decimal(str(x))`, value objects that validate at construction |
| `scripts/connectivity_test.py` | the only per-exchange descriptor/parser table in the repo (stdlib HTTP today → ccxt in Phase 2) |
| `tests/conftest.py` | `cryptocane_test` isolation, `_migrated_test_db`, `owner_conn`/`ingest_conn`/`app_conn` |
| `alembic/versions/0003/0006/0007` | the guard: NULL gate → timeframe → alignment → closed → append-only insert |

Three conflicts the planner must resolve deliberately (do not average them):

1. **`app/configs/` vs `app/config.py`.** CONTEXT §code_context says "place the new TOML config
   path/validation in `app/config.py`". RESEARCH §Standard Stack (Alternative considered table,
   line 259) and §Config Validation (lines 605–634) say the opposite: keep `Settings` for DSNs
   and put the hard-required maps in `app/configs/`. **Follow RESEARCH.** The reason is mechanical:
   `Settings.model_config` has `extra="ignore"` and every field is `| None` (`app/config.py:24-38`);
   merging a hard-required map into it makes "optional" and "must exist" indistinguishable and
   breaks `pytest -m "not db"` collection, which `tests/unit/test_main.py` actively guards.
2. **`config/screening_thresholds.toml` needs a third loader.** RESEARCH's project tree
   (`02-RESEARCH.md:351-379`) lists only `app/configs/reference.py` and `app/configs/universe.py`,
   but §Config Validation (line 563) freezes tolerances + floor/cap into `config/screening_thresholds.toml`.
   That file needs `app/configs/thresholds.py` with the same loader shape. Classified below as
   **implied** — the planner must add it or the tolerances have no validated home.
3. **The 5 candidate coins do not exist in the database.** `app/seed.py:11` is
   `COINS = ["BTC", …, "TRX"]` (8 coins) and migration `0004` already ran. A "candidate backfill"
   cannot resolve `LINK/USDT` until an idempotent seed migration adds 5 instruments + 15
   `instrument_symbols` rows (RESEARCH finding #4, line 16).

Also note: **`config/` and `reports/` do not exist yet** (`ls` confirms). Both are new directories;
`config/` is committed, `reports/` is generated output.

## File Classification

| New/Modified File | Role | Data Flow | Closest Analog | Match |
|---|---|---|---|---|
| `app/ingest/__init__.py` | package marker | — | `app/domain/__init__.py` | exact (role) |
| `app/ingest/adapters.py` | adapter / service | request-response (external REST, paginated) | `scripts/connectivity_test.py` | **role-match** |
| `app/ingest/paginate.py` | utility | transform (pure) | `app/domain/time.py` | **role-match** |
| `app/ingest/backfill.py` | service / orchestrator | batch write (per-row) | `app/cli.py` (`_write_sample`) + `app/workers/ingest.py` | **role-match** |
| `app/ingest/book.py` | adapter | request-response (order book) | `scripts/connectivity_test.py` (`get()`) | **partial** |
| `app/screener/__init__.py` | package marker | — | `app/domain/__init__.py` | exact (role) |
| `app/screener/metrics.py` | utility | transform (pure, over stored rows) | `app/cli.py` (`INSPECT_SQL`) + `app/domain/types.py` | **partial** |
| `app/screener/rules.py` | utility | transform (pure) | `app/cli.py` (`decide_exit_code`) | **role-match** |
| `app/screener/report.py` | utility | file-I/O (write) | `scripts/connectivity_test.py` (`json.dump` tail) + `app/cli.py` (`print` table) | **partial** |
| `app/compare/__init__.py` | package marker | — | `app/domain/__init__.py` | exact (role) |
| `app/compare/align.py` | utility | transform (pure) | — | **none** |
| `app/compare/tolerances.py` | utility | transform (pure) | — | **none** |
| `app/configs/__init__.py` | package marker | — | `app/domain/__init__.py` | exact (role) |
| `app/configs/reference.py` | config loader | file-I/O (read) + validation | `app/config.py` | **role-match** |
| `app/configs/universe.py` | config loader | file-I/O (read) + validation | `app/config.py` | **role-match** |
| `app/configs/thresholds.py` *(implied)* | config loader | file-I/O (read) + validation | `app/config.py` | **role-match** |
| `app/cli.py` **(modify)** | CLI / controller | one-shot request-response | itself (`main()` 203–233) | **exact** |
| `app/seed.py` **(modify)** | seed | batch, idempotent upsert | itself (`COINS`, `_build_statements`) | **exact** |
| `alembic/versions/0008_seed_candidate_coins.py` | migration | batch | `alembic/versions/0004_seed_reference_data.py` | **exact** |
| `pyproject.toml` **(modify)** | config | dependency | itself (`dependencies`, line 5–13) | **exact** |
| `config/reference_exchanges.toml` | data artifact | static | `.env.example` (committed, placeholder-only, `test_secrets.py` gate) | **partial** |
| `config/coin_universe.toml` | data artifact | static | `.env.example` | **partial** |
| `config/screening_thresholds.toml` | data artifact | static | `.env.example` | **partial** |
| `reports/screener-YYYY-MM-DD.md` (generated) | data artifact | file-I/O (write) | — | **none** |
| `tests/unit/test_pagination.py` | test | unit (pure) | `tests/unit/test_time.py` | **exact** |
| `tests/unit/test_adapters.py` | test | unit (fixtures) | `tests/unit/test_bars.py` | **role-match** |
| `tests/unit/test_screener.py` | test | unit (pure) | `tests/unit/test_time.py` | **exact** |
| `tests/unit/test_disagreement.py` | test | unit (pure) | `tests/unit/test_bars.py` | **role-match** |
| `tests/unit/test_configs.py` | test | unit (tmp files) | `tests/unit/test_time.py` | **role-match** |
| `tests/integration/test_backfill.py` | test | integration (@pytest.mark.db) | `tests/integration/test_guard.py` | **exact** |
| `tests/integration/test_disagreement.py` | test | integration (@pytest.mark.db) | `tests/integration/test_guard.py` | **exact** |
| `tests/fixtures/{binance,bybit,okx}/*.json` | test fixture data | static, captured-real | — | **none** |

---

## Pattern Assignments

### `app/ingest/adapters.py` (adapter, external request-response)

**Analog:** `scripts/connectivity_test.py` — the repo's only existing per-exchange knowledge
table, and the file that already encodes each venue's symbol format and raw kline layout.

**Per-exchange descriptor table** (lines 78–97) — copy this shape, extend with `page_size`,
`timeframe_token`, `quote_volume_index`:
```python
EXCHANGES = [
    (
        "Bybit",
        "https://api.bybit.com/v5/market/kline?category=spot&symbol={sym}USDT&interval=60&limit=200",
        parse_bybit,
        "{sym}USDT",
    ),
    ("OKX", "…instId={sym}-USDT&bar=1H&limit=300", parse_okx, "{sym}-USDT"),
    ("Binance", "…symbol={sym}USDT&interval=1h&limit=500", parse_binance, "{sym}USDT"),
]
```

**Raw payload layout comments** (lines 57–75) — these are the *verified* field indices the screener
depends on (`quote` at 7/6/7). Keep them as comments above each parser, because RESEARCH §Screener
Design (lines 458–478) warns ccxt's unified `fetch_ohlcv` discards index 7 entirely:
```python
def parse_bybit(raw):
    j = json.loads(raw)
    rows = j.get("result", {}).get("list", [])
    # Bybit returns newest first: [start, open, high, low, close, volume, turnover]
    ...

def parse_okx(raw):
    # OKX returns newest first: [ts, open, high, low, close, vol, volCcy, volCcyQuote, confirm]
    ...

def parse_binance(raw):
    # Binance returns oldest first: [openTime, open, high, low, close, volume, closeTime, ...]
```
**Direction differs per venue** (Bybit/OKX newest-first, Binance oldest-first). Every adapter must
normalise to ascending before handing rows to `backfill`.

**Client construction + explicit OKX timezone** — no analog; use RESEARCH E1 (`02-RESEARCH.md:740-751`):
```python
def make_client(venue: str) -> ccxt.Exchange:
    ex = getattr(ccxt, venue)({"enableRateLimit": True})   # do NOT lower rateLimit for OKX
    if venue == "okx":
        ex.options["fetchOHLCV"] = {"timezone": "UTC"}     # D-07: explicit, not the default
    ex.load_markets()                                      # once per process, not per pair
    return ex

PAGE_SIZE = {"binance": 500, "bybit": 1000, "okx": 300}    # RESEARCH §Directive 3, line 140-146
```

**Error normalisation** — mirror `scripts/connectivity_test.get()`'s never-crash contract
(lines 34–45) but on ccxt exceptions (`RateLimitExceeded`, `DDoSProtection`, `ExchangeNotAvailable`)
per RESEARCH Pitfall 12 (line 724–728). Also mirror `app/healthcheck.probe`'s discipline of
returning a boolean/no-raise rather than exploding a caller (`app/healthcheck.py:55-58`).

---

### `app/ingest/paginate.py` (utility, pure transform)

**Analog:** `app/domain/time.py` — the pattern for "pure integer math module, no I/O, unit-tested
in isolation, docstring states the pitfall it prevents" (lines 1–6 explain *why* integer divmod).

Copy the module docstring style and the fail-loud contract:
```python
# app/domain/time.py:39-44
try:
    return _TIMEFRAMES[timeframe]
except KeyError:
    raise ValueError(
        f"unknown timeframe {timeframe!r}; expected one of {sorted(_TIMEFRAMES)}"
    ) from None
```

Bodies come from RESEARCH E2 (`02-RESEARCH.md:761-772`) — `plan_next`, `advance`, `is_done`.
The critical invariant, stated in the docstring (Pitfall 2, line 664–668): advance by
`last_open_ms + tf_ms`, **never** `last_open_ms + 1`.

---

### `app/ingest/backfill.py` (service, per-row batch write)

**Analogs:** `app/cli.py::_write_sample` (the exact per-row `upsert_closed` call through the ingest
engine) and `app/workers/ingest.py` (long-running loop + signal handling shape).

**Engine + per-row call — copy verbatim** (`app/cli.py:55-60`, `119-123`):
```python
UPSERT_SQL = """
SELECT public.upsert_closed(
    :exchange, :instrument, :timeframe, :open_time,
    :open, :high, :low, :close, :volume
)
"""
...
async with engine.begin() as conn:
    inserted = (await conn.execute(text(UPSERT_SQL), params)).scalar_one()
```

**Role discipline** — `ingest_engine()` only (`app/db.py:46-50`); D-01 forbids `INSERT`/`COPY`.
The `engine.dispose()` in a `finally:` block is the established teardown (`app/cli.py:122-123`,
`188-193`).

**Boundary conversion — reuse, do not re-implement** (`app/domain/__init__.py:9-19`):
```python
from app.domain import to_decimal, to_utc, timeframe_to_timedelta
to_utc(epoch_ms)                 # app/domain/time.py:23-30 (integer divmod)
to_decimal(x)                    # app/domain/money.py:13-21 (Decimal(str(x)), never Decimal(float))
tf_ms = timeframe_to_timedelta(timeframe) // timedelta(milliseconds=1)
```
`Decimal(str(...))` is non-negotiable: `app/domain/money.py:4-6` documents exactly the corruption
RESEARCH Pitfall 6 and the ASVS V5 row (line 1057) are guarding against.

**Page loop body** — RESEARCH E3 (`02-RESEARCH.md:777-809`): one transaction per page, drop the
forming bar with `r[0] + tf_ms <= now_ms`, `cursor = advance(rows[-1][0], tf_ms)`.

**Progress output** — reuse the `_inspect` table style (`app/cli.py:93-99`):
```python
print(f"{'exchange':<10} {'instrument':<10} {'tf':<4} {'candles':>8}  newest_closed_bar")
print("-" * 66)
for exchange, instrument, timeframe, candle_count, newest in rows:
    newest_str = newest.isoformat() if newest is not None else "-"
    print(f"{exchange:<10} {instrument:<10} {timeframe:<4} {candle_count:>8}  {newest_str}")
```

**Runtime host** — `app/workers/ingest.py` (its docstring line 3–4 already says "Phase 1 does **not**
fetch exchanges yet (that is Phase 2/3)"). Keep the `async def _run(engine)` + `main()` +
`if __name__ == "__main__"` shape (`app/workers/ingest.py:27-49`). Never call this from FastAPI.

---

### `app/ingest/book.py` (adapter, order-book snapshot)

**Analog:** `scripts/connectivity_test.py` `get()` (lines 34–45) — one-shot, timeout-bounded,
returns a record instead of raising. Nothing in the repo fetches an order book; the ccxt call
(`fetch_order_book(symbol, limit=5)`) and the median-of-5 aggregation come from RESEARCH
§Spread snapshot (`02-RESEARCH.md:495-497`).

**Non-negotiable from D-12 / RESEARCH:** guard an empty book and record `n/a`, never `0` — a zero
spread would wrongly pass the cap. Use `statistics.median` (stdlib), not hand-rolled maths
(RESEARCH "Don't Hand-Roll", line 440).

---

### `app/screener/rules.py` (utility, pure transform)

**Analog:** `app/cli.py::decide_exit_code` (lines 69–82) — the repo's established pattern for
"pure decision function returning a code, unit-tested in isolation, contract documented in the
docstring". Phase 2's `evaluate()` returns `list[RuleResult]` instead of an int, but the shape is
identical: pure, deterministic, testable without a DB or network.

```python
# app/cli.py:69-82 — copy this structure
def decide_exit_code(*, rejected: bool, succeeded: bool, expect_reject: bool) -> int:
    """Map a ``try-write-unclosed`` outcome to a CLI exit code (pure, testable).

    Contract (RESEARCH Open Question #1): …
    """
    if rejected:
        return EXIT_OK if expect_reject else EXIT_REJECTED
    ...
```
Bodies: `RuleResult` frozen dataclass + `evaluate()` from RESEARCH §Admission rules as data
(`02-RESEARCH.md:503-513`), plus `classify()` tiebreak from E9 (lines 899–915). A frozen dataclass
matches `BarView`'s style (`app/domain/types.py:20-21`).

---

### `app/screener/metrics.py` (utility, read-only over stored rows)

**Analog:** `app/cli.py::INSPECT_SQL` (lines 44–53) for the aggregate-over-`candles` query shape,
and `app/domain/types.py:27-44` for "validate the invariant at construction, never assume it".

`INSPECT_SQL` already groups by `(exchange, instrument, timeframe)` and uses
`public.timeframe_interval(timeframe)` — the exact read pattern the completeness query extends:
```python
# app/cli.py:44-53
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
Completeness SQL: RESEARCH E7 (lines 864–877). Read via `app_engine()` (`app/db.py:53-55`) — the
app role holds `SELECT` on `candles` and `EXECUTE` on `timeframe_interval`
(`alembic/versions/0003_…py:133-140`).

**P4 reminder (RESEARCH line 401–405):** every number comes from `public.candles`, never from the
in-flight fetch buffer.

---

### `app/screener/report.py` (utility, file-I/O write)

**Analog:** two partial ones — `scripts/connectivity_test.py`'s artifact-write tail (lines 154–156)
for "write a dated/path-ed file and print where it went", and `app/cli.py`'s fixed-width `print`
tables (lines 93–97) for column layout.

```python
# scripts/connectivity_test.py:154-156
os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
with open(OUT, "w") as f:
    json.dump(results, f, indent=2)
```
```python
# app/cli.py:93-97 — fixed-width columns, no f-string padding bugs
print(f"{'exchange':<10} {'instrument':<10} {'tf':<4} {'candles':>8}  newest_closed_bar")
print("-" * 66)
```
D-13 requirements with no analog: dated filename `reports/screener-YYYY-MM-DD.md`, **never
overwrite** (open with `"x"` or check-then-suffix), and a stamp of date + git SHA + thresholds +
`sha256` prefix of `reference_exchanges.toml`. Use a single `format_table(rows)` shared with the
CLI (RESEARCH line 441) — and use `Path.write_text`/`open(..., "x")`, not a heredoc.

---

### `app/configs/reference.py`, `universe.py`, `thresholds.py` (config loaders, file-I/O read)

**Analog:** `app/config.py` — pydantic validation as the project's only schema layer (lines 20–44),
**but deliberately inverted**: `Settings` tolerates missing values (`| None` on every field,
`extra="ignore"`); the TOML loaders must be strict.

```python
# app/config.py:20-44 — copy the pydantic style, invert the permissiveness
class Settings(BaseSettings):
    database_url: str | None = None
    ...
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

@lru_cache
def get_settings() -> Settings:
    return Settings()
```

Loaders: RESEARCH E10 (lines 919–929) — `tomllib.loads(raw.decode("utf-8"))` →
`Model.model_validate(...)` → return `(model, sha256(raw)[:12])`. `extra="forbid"` and
`model_validator(mode="after")` for the cross-coin rules (RESEARCH line 929 and lines 622–630).
Errors raise a `ConfigError` naming file + coin; the CLI catches it and exits `2`, matching the
existing contract (`app/cli.py:38`).

**`lru_cache` precedent** (`app/config.py:41`) — cache the validated map per process, but hash the
raw bytes so the logged hash is the actual file content, not the model's re-serialisation.

---

### `app/compare/align.py`, `app/compare/tolerances.py` (utility, pure transform)

**No analog exists** — nothing in the repo joins across exchanges or computes relative tolerances.
Use RESEARCH §Cross-Exchange Disagreement Design as the specification:
- exact-instant join on `open_time` (RESEARCH line 530–541), not a date string;
- four outcomes table (`02-RESEARCH.md:545-550`) — gap vs agree vs `suspect:<exchange>` vs `no-blame`;
- all tolerances in **bps of the reference price**, floored non-zero (Pitfall 10, line 712–716);
- `classify()` pure function, E9 (lines 899–915).

For the *code shape*, copy `app/domain/types.py`: a module-scoped docstring stating the invariant it
protects, frozen dataclasses for results, validation at construction (`app/domain/types.py:1-9`,
`20-44`).

---

### `app/cli.py` **(modify)** (CLI, one-shot)

**Analog:** itself — extend, do not restructure.

**Exit codes — reuse the module constants** (lines 35–42). `2` is already "connection/config/unknown
error", which is exactly what a `ConfigError` and a rate-limit abort should return:
```python
EXIT_OK = 0
EXIT_UNEXPECTED_SUCCESS = 1
EXIT_OTHER_ERROR = 2
EXIT_REJECTED = 3
```

**Subparser registration** (lines 203–233) — add `backfill` and `screen` with the documented flags.
Note the existing dispatch is a flat `if args.command == …` chain returning `asyncio.run(_cmd())`;
keep that (no new CLI framework — RESEARCH line 248).

```python
# app/cli.py:203-233
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli", description="CryptoCane database CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("inspect", help="…")
    ...
    args = parser.parse_args(argv)
    if args.command == "inspect":
        return asyncio.run(_inspect())
    ...
```
New flags per CONTEXT D-03/D-13: `--coins`, `--exchanges`, `--timeframes`, `--since`, `--until`,
`--checksum-only`, `--no-write`. Update the module docstring's subcommand table
(`app/cli.py:4-21`) so the role-per-command mapping stays truthful.

**Startup validation hook** — `main()` should load + validate the two/three TOMLs before
dispatching, so a bad config exits `2` before any network call.

---

### `app/seed.py` **(modify)** + `alembic/versions/0008_*.py` (seed + migration)

**Analog:** itself, plus `alembic/versions/0004_seed_reference_data.py` — the established
"migration delegates to `app/seed.py` so the two cannot drift" pattern.

```python
# app/seed.py:11-19
COINS = ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "TRX"]
EXCHANGES = [("binance", "Binance"), ("bybit", "Bybit"), ("okx", "OKX")]
```
Change: add `LINK, LTC, AVAX, SUI, TON` to `COINS`. `_build_statements()` (lines 49–75) already
derives native symbols correctly (`f"{coin}-USDT" if code == "okx" else f"{coin}USDT"`) and
`ON CONFLICT … DO UPDATE` makes re-running a no-op — so the new migration is seven lines:

```python
# alembic/versions/0004_seed_reference_data.py:21-22
def upgrade() -> None:
    apply_seed(op.get_bind())
```
Name it `0008_seed_candidate_coins.py` (head is `0007`), with `down_revision = "0007"` and a
downgrade that deletes only the 15 new `instrument_symbols` rows + 5 instruments (mirroring 0004's
narrow downgrade, lines 25–28).

**Do not** make the candidate list a separate constant/table. One `COINS` list keeps the screener's
launch/candidate split in `config/coin_universe.toml` (a `role` field), not in Python.

**Privilege warning (Pitfall 11, RESEARCH line 718–722):** no new grants, no `backfill_runs` table.
`scripts/verify_roles.sql` and `tests/integration/test_guard.py::test_direct_insert_denied` must stay
green untouched.

---

## Shared Patterns

### 1. Role-bound engine access
**Source:** `app/db.py:41-55`
**Apply to:** backfill (ingest), screener/compare/checksum (app), seed/migration (owner)
```python
def ingest_engine() -> AsyncEngine:
    """Ingest role: EXECUTE on upsert_closed only (no table DML)."""
    return engine_for(_require(get_settings().ingest_database_url, "INGEST_DATABASE_URL"))

def app_engine() -> AsyncEngine:
    """App role: SELECT-only read paths (inspect CLI, /health)."""
    return engine_for(_require(get_settings().app_database_url, "APP_DATABASE_URL"))
```
Every new module takes an `AsyncEngine` argument rather than building its own — that is what makes
`tests/integration/test_backfill.py` able to point at `cryptocane_test` without touching `app.db`.

### 2. Parameter-bound SQL only
**Source:** `app/cli.py:55-60`, `app/cli.py:89`
**Apply to:** all of `backfill.py`, `metrics.py`, checksum query, compare reads
```python
rows = (await conn.execute(text(INSPECT_SQL))).all()
(await conn.execute(text(UPSERT_SQL), params)).scalar_one()
```
No f-strings into SQL, ever — CONTEXT §Established Patterns and ASVS V5.

### 3. Decimal + UTC at the boundary, once
**Source:** `app/domain/money.py:13-21`, `app/domain/time.py:23-44`, exported by
`app/domain/__init__.py:9-19`
**Apply to:** every adapter row, every quote-volume sum, every tolerance computation
```python
to_decimal(x)                    # Decimal(str(x)) — never Decimal(float)
to_utc(epoch_ms)                 # integer divmod, aware UTC
timeframe_to_timedelta(tf)       # raises ValueError on anything but 1h/4h/1d
```

### 4. Exit-code contract
**Source:** `app/cli.py:35-42`
**Apply to:** `backfill`, `screen`, config validation, rate-limit abort
`0` ok · `1` unexpected success (guard broken) · `2` config/connection/unknown · `3` deliberate guard
rejection. A runaway pagination loop aborts with `2` (RESEARCH line 1069).

### 5. Idempotent, re-runnable steps
**Source:** `app/seed.py:21-46`, `app/cli.py:186-200`
**Apply to:** the backfill itself and the seed migration
`ON CONFLICT … DO NOTHING/DO UPDATE` keyed on the natural PK is the repo's resume mechanism; D-03
says re-running `backfill` *is* the resume. Do not add a progress table.

### 6. Test harness — reuse, never parallel
**Source:** `tests/conftest.py:100-144`
**Apply to:** all `tests/integration/test_backfill.py` / `test_disagreement.py`
```python
@pytest.mark.db
async def test_...(ingest_conn, owner_conn):
    ...
```
`_db_isolation` truncates `public.candles` before each db test (lines 100–114); `_migrated_test_db`
runs `alembic upgrade head` against `cryptocane_test` only (lines 70–84); every connection asserts
`current_database() = 'cryptocane_test'` (lines 87–97). Do **not** invent a new fixture harness or a
second test database.

### 7. Unit tests are pure and DB-free
**Source:** `tests/unit/test_time.py`, `tests/unit/test_bars.py`
**Apply to:** `test_pagination.py`, `test_adapters.py`, `test_screener.py`, `test_disagreement.py`,
`test_configs.py`
```python
# tests/unit/test_time.py:32-34
def test_unknown_timeframe_raises():
    with pytest.raises(ValueError):
        timeframe_to_timedelta("7m")
```
No marker, no DSN, runs under `pytest -m "not db"`. Fixture loading for `test_adapters.py` must be a
plain `json.loads(Path(...).read_text())` — no network, and the JSON is a captured real response
(RESEARCH Pitfall 13 and Validation Architecture line 1043).

### 8. Fixtures are real responses with a capture date
**Source:** no analog — repo has no `tests/fixtures/`
**Apply to:** `tests/fixtures/{binance,bybit,okx}/*.json`
Filename must carry the capture date (e.g. `okx_1d_1Dutc_2026-12-09.json`). Never hand-write a
fixture (Pitfall 13, Research line 730–734). `test_okx_daily_utc` (E11, lines 933–945) asserts
`ts % 86_400_000 == 0` — that check is only meaningful against captured data.

---

## No Analog Found

| File | Role | Data Flow | Why no analog / what to follow instead |
|---|---|---|---|
| `app/compare/align.py` | utility | transform (pure) | Nothing in the repo does cross-venue joins. Follow `02-RESEARCH.md:530-579` (exact-instant join, 4-outcome classification). |
| `app/compare/tolerances.py` | utility | transform (pure) | No relative-tolerance code exists. Follow `02-RESEARCH.md:552-579` + E9 (bps tolerances, third-exchange tiebreak). |
| `reports/screener-YYYY-MM-DD.md` | generated artifact | file-I/O write | No report generator, no `reports/` dir. Follow D-13 (dated, never overwrite, stamped with date/git SHA/thresholds/hash). |
| `tests/fixtures/{binance,bybit,okx}/*.json` | test fixture data | static | No fixtures directory and no fixture-loader conftest helper. Follow `02-RESEARCH.md:1043` (captured real responses, capture date in filename) and Pitfall 13. |
| `config/*.toml` (3 files) | data artifact | static | No committed config exists; `.env.example` is the only precedent and `tests/unit/test_secrets.py:39` excludes `*.md`/`.planning/**`/`.env.example` from the credential scan — a new `config/*.toml` **is** scanned, so it must contain no secret-shaped literals. |
| `app/ingest/book.py` | adapter | request-response | Nothing fetches an order book. Follow `02-RESEARCH.md:495-497`, and reuse the no-raise `get()` contract from `scripts/connectivity_test.py:34-45`. |
| `app/screener/report.py` | utility | file-I/O write | No Markdown/table renderer. Compose from `app/cli.py:93-97` (fixed-width columns) + `02-RESEARCH.md:441` (`format_table`). |

Additional "no analog, but only a shape needed": `app/ingest/__init__.py`, `app/screener/__init__.py`,
`app/compare/__init__.py`, `app/configs/__init__.py` — copy `app/domain/__init__.py:1-19` (docstring
stating the package's purity rule, re-exports in `__all__`).

---

## Planner Notes

1. **Order of work follows the dependency graph, not the file list:** seed migration (candidates
   must resolve) → adapters + paginate (pure, testable without network) → backfill (requires ccxt
   installed behind `checkpoint:human-verify`) → config loaders (needed before screener/compare) →
   screener/compare pure functions → report + CLI wiring.
2. **`ccxt` is the only new dependency** and it carries a `[SUS]` package-audit verdict that
   RESEARCH line 279–287 explicitly judges a false positive. The plan must include
   `checkpoint:human-verify` before `uv add ccxt==4.5.94`, and pin it in `uv.lock` — D-07's `1Dutc`
   behaviour depends on the adapter.
3. **`config/reference_exchanges.toml` cannot be authored until after the backfill and the
   calibration run.** It is an output of Phase 2, not an input. The loader lands first; the file is
   committed with measured numbers and a *stated* calibration date (Assumptions A1–A4).
4. **Every `No Analog` file is a pure function or a generated artifact** — which is why the phase
   needs no new architectural tier beyond the REST adapter (RESEARCH line 229).
5. **Do not modify** `app/healthcheck.py`, `app/main.py`, `app/domain/*`, or any migration
   `0001`–`0007`. They are Phase 1 invariants; `tests/integration/test_guard.py` and
   `scripts/verify_roles.sql` are the tripwire.

## Metadata

**Analog search scope:** `app/`, `app/domain/`, `app/workers/`, `tests/`, `alembic/versions/`,
`scripts/`, repo root (`pyproject.toml`, `docker-compose.yml`, `.env.example`)
**Files read this session:** `app/cli.py`, `app/config.py`, `app/db.py`, `app/domain/{__init__,time,money,types}.py`,
`app/seed.py`, `app/healthcheck.py`, `app/main.py`, `app/workers/{ingest,jobs}.py`,
`tests/conftest.py`, `tests/unit/{test_time,test_bars,test_main,test_secrets}.py`,
`tests/integration/{test_cli,test_guard}.py`, `scripts/connectivity_test.py`,
`alembic/versions/0001–0007`, `pyproject.toml`, `.planning/phases/01-*/01-PATTERNS.md`
**Pattern extraction date:** 2026-12-09
