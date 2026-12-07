# Phase 1: Foundation, Schema & Closed-Candle Invariant — Pattern Map

**Mapped:** 2026-12-06
**Files analyzed:** 24 (new) / 1 (reuse)
**Analogs found:** 2 real files (both in `scripts/`) — everything else is greenfield

## Codebase reality check

The only Python in the repo is `scripts/connectivity_test.py` (stdlib-only exchange smoke test). There is **no** `app/` package, no `tests/`, no `pyproject.toml`, no `Dockerfile`, no Alembic. `.planning/research/ARCHITECTURE.md` contains a *proposed* layout, not code. So:

- **Do not treat ARCHITECTURE.md as an analog.** Where it disagrees with `01-RESEARCH.md`, RESEARCH wins: it adds a `closed_at`/`close_time` column (RESEARCH §Pattern 3 says **do not store it** — derive from `open_time + timeframe_interval()`), and puts the guard in `bar_store.upsert_closed` rather than a SQL function + role model.
- **Excerpt source for SQL / Compose / Alembic:** `01-RESEARCH.md` §Pattern 1–7. Those blocks are the specification; copy them, do not paraphrase.
- Package root is `app/` (`python -m app.healthcheck`, `python -m app.cli` per RESEARCH §Pattern 5/6), **not** `cryptocane/`.

## File Classification

| New/Modified File | Role | Data Flow | Closest Analog | Match |
|---|---|---|---|---|
| `pyproject.toml` | config | build | — | none — greenfield |
| `.env.example` | config | — | `.gitignore` (already whitelists it) | reuse |
| `Dockerfile` | infra | batch | — | none — greenfield |
| `docker-compose.yml` | infra | service-orchestration | — | none — greenfield (RESEARCH §Pattern 5) |
| `docker-entrypoint-initdb.d/00-roles.sh` | shell/security | DDL | — | none — greenfield (RESEARCH §Pattern 1) |
| `alembic.ini`, `alembic/env.py` | config/migration | batch | — | none — greenfield (RESEARCH §Pattern 4) |
| `alembic/versions/0001..0004_*.py` | migration | batch | — | none — greenfield (RESEARCH §Pattern 2–3) |
| `app/__init__.py`, `app/domain/__init__.py` | package marker | — | — | trivial |
| `app/config.py` | config | — | — | none — greenfield (pydantic-settings) |
| `app/db.py` | infra | request-response | — | none — greenfield |
| `app/healthcheck.py` | utility/CLI | one-shot DB probe | `scripts/connectivity_test.py` | **role-match** |
| `app/main.py` | app entry (FastAPI) | request-response | — | none — greenfield |
| `app/cli.py` | CLI | one-shot DB write | `scripts/connectivity_test.py` | **role-match** |
| `app/domain/types.py` | domain model | transform (pure) | — | none — greenfield (RESEARCH §Pattern 7) |
| `app/workers/ingest.py`, `app/workers/jobs.py` | worker stub | long-running loop | — | none — greenfield |
| `tests/conftest.py` | test fixture | DB session | — | none — greenfield |
| `tests/unit/test_bars.py`, `test_secrets.py` | test | unit | — | none — greenfield |
| `tests/integration/test_guard.py`, `test_health.py`, `test_cli.py` | test | integration | — | none — greenfield |

## Real Analog: `scripts/connectivity_test.py`

The **only** real Python convention set in this repo. Copy these four habits for `app/healthcheck.py`, `app/cli.py`, and worker entry modules.

**Module header + usage docstring** (lines 1–21):
```python
#!/usr/bin/env python3
"""CryptoCane public-market-data connectivity smoke test.
...
Usage:
    python3 scripts/connectivity_test.py
"""
```

**Module constants in `UPPER_CASE`, env-driven** (lines 28–31):
```python
COINS = ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "TRX"]
OUT = os.environ.get("CONNECTIVITY_OUT", "/tmp/opencode/connectivity_results.json")
```

**`main() -> int` returning an exit code, invoked via `SystemExit`** (lines 136, 158–171) — this is exactly the shape `app/healthcheck.py` needs (exit 0/1 on the schema probe) and `app/cli.py` needs (exit 3 on rejection, `--expect-reject` inverts):
```python
def main():
    ...
    return 1 if failed else 0

if __name__ == "__main__":
    raise SystemExit(main())
```

**Deliberate broad-except with a `noqa` and a reason** (line 44) — do **not** blanket-copy this into DB code; in Phase 1 only the CLI's "attempt a write outside the guard" path should tolerate an exception, and it must inspect SQLSTATE (`42501`/`23514`), never just `except Exception`:
```python
except Exception as e:  # noqa: BLE001 - report, don't crash the sweep
```

## No Analog Found — use RESEARCH.md

| File | Role | Data Flow | Source of pattern |
|---|---|---|---|
| `docker-entrypoint-initdb.d/00-roles.sh` | shell/security DDL | one-time | RESEARCH §Pattern 1 (3 roles, `cryptocane_test`, `ALTER DEFAULT PRIVILEGES`) |
| `alembic/versions/0003_…upsert_closed.py` | migration | batch | RESEARCH §Pattern 2 (function + `REVOKE`/`GRANT` in one txn) |
| `alembic/versions/0001..0002_*.py` | migration | batch | RESEARCH §Pattern 3 (DDL, `numeric(28,12)`, no `close_time` col) |
| `alembic/versions/0004_seed_reference_data.py` | migration | batch upsert | RESEARCH §Pattern 3 (`ON CONFLICT DO UPDATE`, idempotent) |
| `docker-compose.yml` | infra | orchestration | RESEARCH §Pattern 5 (`pg_isready` for pg, `python -m app.healthcheck` for Python, `up --wait`) |
| `app/domain/types.py` | domain | pure transform | RESEARCH §Pattern 7 (`BarView.as_of`, tz-aware assert, `Decimal(str(x))`) |
| `app/main.py` | route | request-response | RESEARCH §Pattern 6 (`/health` → 503 `{"db":"down"}`) |
| `tests/*` | test | integration/unit | RESEARCH §Validation Architecture (marker `db`, real Postgres, ingest DSN fixture) |

## Shared Patterns

**Config / DSNs** — `app/config.py` holds one `BaseSettings` exposing `DATABASE_URL` (owner), `INGEST_DATABASE_URL`, `APP_DATABASE_URL`. Every new module imports settings from here; no `os.environ[...]` for DSNs. (RESEARCH §Pattern 4/6.)

**Time discipline** — every datetime crossing a boundary is tz-aware UTC; `datetime.fromtimestamp(ms/1000, tz=timezone.utc)` once at ingestion; `as_of()` rejects naive input. (D-04/D-05, RESEARCH Pitfall 9.)

**Money discipline** — `Decimal(str(x))` at the boundary, never `Decimal(float)`; no float column anywhere. (D-06.)

**SQL** — parameterised only; `op.execute()` raw SQL in migrations; no f-string SQL, including in the inspect CLI (Security Domain: injection threat).

**Tests** — pytest + pytest-asyncio, `db` marker for Postgres-backed tests; guard tests connect via `TEST_INGEST_DATABASE_URL` (→ `cryptocane_test`, never the dev DB) and assert SQLSTATE, not "raises". (RESEARCH §Validation, Pitfalls 3–5.)

**Reuse (no edit):** `.gitignore` already has `.env`, `.env.*`, `!.env.example`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/`. Only add `.env.example` with empty placeholders; do not touch `.gitignore` unless a new artifact type appears (`uv.lock` must stay tracked).

## Metadata

**Analog search scope:** repo root, `scripts/`, `.gitignore`; `.planning/research/*` read for spec only.
**Files scanned:** 6 tracked files + 5 research docs.
**Note:** `AGENTS.md` §Conventions states "Conventions not yet established" — this phase establishes them, so `app/` code should follow the docstring/`main()`/exit-code style above and be reflected back into AGENTS.md conventions later.
