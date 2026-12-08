---
phase: 01
slug: foundation-schema-closed-candle-invariant
status: verified
# threats_open = count of OPEN threats at or above workflow.security_block_on severity (the blocking gate)
threats_open: 0
asvs_level: 1
created: 2026-12-08
---

# Phase 01 — Security

> Per-phase security contract: threat register, accepted risks, and audit trail.

---

## Trust Boundaries

| Boundary | Description | Data Crossing |
|----------|-------------|---------------|
| ingest process → PostgreSQL | The sole writer of candles crosses this boundary; it must be unable to write outside `upsert_closed`. | Candle OHLCV rows |
| owner/DDL → runtime roles | Migrations run as `cryptocane_owner`; runtime roles must hold no DDL/DML on `candles`. | Schema, grants |
| test suite → database | pytest truncates `candles`; it must be isolated to `cryptocane_test` and never touch the dev `cryptocane` database. | Test fixtures |
| package registry → build | `uv sync` pulls the pinned dependency set. | Third-party source |
| CLI caller → database | The rejection command drives a real write attempt; a bypass would be a tampering hole. | Operator input |
| strategy/backtest → candle data | `BarView.as_of` is the look-ahead boundary. | Candle reads |
| operator → CLI arguments | `timeframe`/parameters are operator input rendered into SQL. | CLI arguments |
| test harness → database | The suite TRUNCATEs `candles`; it must be confined to `cryptocane_test`, never the dev `cryptocane` DB. | Test fixtures |
| host/CI → git history | `.env` and secrets must never cross into tracked files. | Credentials |
| container runtime → PostgreSQL | Each process connects with a least-privilege role. | Connection DSNs |
| health probe → orchestration | A false "healthy" hides a dead database. | Health status |

---

## Threat Register

| Threat ID | Category | Component | Severity | Disposition | Mitigation | Status |
|-----------|----------|-----------|----------|-------------|------------|--------|
| T-01-01 | Elevation | `upsert_closed` / search_path | high | mitigate | `SET search_path = public, pg_temp` with `pg_temp` last; fully qualify `public.candles`; verified via `pg_proc.proconfig` in `scripts/verify_roles.sql`. | closed |
| T-01-02 | Tampering | `candles` table writes | high | mitigate | Runtime roles receive SELECT only (omission, not grant); `REVOKE ALL ON TABLE public.candles FROM PUBLIC` (0002); `verify_roles.sql` asserts 42501 for INSERT/UPDATE/DELETE/TRUNCATE. | closed |
| T-01-03 | Elevation | function EXECUTE grant | high | mitigate | `REVOKE ALL ON FUNCTION upsert_closed FROM PUBLIC` + `GRANT EXECUTE` only to `cryptocane_ingest` in the same revision (0003); `has_function_privilege` checks in `verify_roles.sql`. | closed |
| T-01-04 | Tampering | schema drift (DDL outside Alembic) | medium | mitigate | All DDL is a versioned Alembic revision run as owner; grep confirms no `CREATE`/`ALTER`/`DROP` DDL in `app/`. | closed |
| T-01-12 | Tampering (data integrity) | re-fetched candle OHLCV drift | medium | mitigate | `DO NOTHING` never overwrites (append-only); pre-insert `IS DISTINCT FROM` comparison emits `RAISE WARNING` naming key + differing columns (0003). | closed |
| T-01-SC | Tampering | `uv sync` dependency install | high | mitigate | RESEARCH §Package Legitimacy Audit present; every package approved (no SUS/slop); no `[ASSUMED]`/`[SLOP]` package; no unlisted packages added. | closed |
| T-01-05 | Tampering | `BarView.as_of` look-ahead | high | mitigate | `as_of` filters on derived close time `<= t`; naive datetimes rejected; ascending/unique invariant enforced by `from_frame`; unit-tested at the boundary. | closed |
| T-01-06 | Tampering | `app/cli.py` / domain SQL | high | mitigate | All SQL parameter-bound via `text()` + params; no f-string/`%` interpolation in `execute`; `inspect` uses one grouped SELECT with no dynamic identifiers. | closed |
| T-01-07 | Tampering (data integrity) | naive datetime at ingestion | medium | mitigate | `to_utc` always passes `tz=timezone.utc`; `require_utc`/`as_of` reject naive input; tested. | closed |
| T-01-13 | Tampering (data loss) | test fixture TRUNCATE / Alembic hitting the dev DB | high | mitigate | Tests read only `TEST_*` DSNs (→ `cryptocane_test`); session parses the DSN and aborts **before Alembic** unless the database name is `cryptocane_test`, then re-asserts `current_database() = 'cryptocane_test'` on every connection before any TRUNCATE/write. | closed |
| T-01-08 | Information disclosure | `.env` / tracked files | high | mitigate | `.env`/`.env.*` ignored; only `.env.example` with empty placeholders committed; `test_secrets.py` runs `git check-ignore` and a tracked-file secret-pattern scan. | closed |
| T-01-09 | Repudiation / monitoring | `/health` | medium | mitigate | `/health` runs a schema probe (`candles` exists AND `upsert_closed` exists) and returns 503 `{"db":"down"}` on failure or missing schema; tested with a dead-port engine and a reachable DB without the objects. | closed |
| T-01-10 | Information disclosure | container logs / healthcheck | medium | mitigate | `app.healthcheck` prints a generic message and never echoes DSNs or passwords; `/health` returns only `{"db": ...}`. | closed |
| T-01-11 | Elevation | runtime DSN selection | high | mitigate | api/jobs use `APP_DATABASE_URL` (SELECT), ingest uses `INGEST_DATABASE_URL` (EXECUTE only); only the `migrate` service and `cli seed` use the owner DSN. | closed |

*Status: open · closed · open — below high threshold (non-blocking)*
*Severity: critical > high > medium > low — only open threats at or above workflow.security_block_on count toward threats_open*
*Disposition: mitigate (implementation required) · accept (documented risk) · transfer (third-party)*

---

## Accepted Risks Log

| Risk ID | Threat Ref | Rationale | Accepted By | Date |
|---------|------------|-----------|-------------|------|

No accepted risks.

---

## Security Audit Trail

| Audit Date | Threats Total | Closed | Open | Run By |
|------------|---------------|--------|------|--------|
| 2026-12-08 | 14 | 14 | 0 | gsd orchestrator (L1 grep-depth, ASVS L1) |

---

## Sign-Off

- [x] All threats have a disposition (mitigate / accept / transfer)
- [x] Accepted risks documented in Accepted Risks Log
- [x] `threats_open: 0` confirmed
- [x] `status: verified` set in frontmatter

**Approval:** verified 2026-12-08
