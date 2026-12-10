---
phase: 2
slug: historical-ingest-screener-cross-exchange-validation
# status lifecycle: draft (seeded by plan-phase) → validated (set by validate-phase §6)
status: draft
nyquist_compliant: false
wave_0_complete: false
created: 2026-12-09
---

# Phase 2 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.
> Seeded from `02-RESEARCH.md` §Validation Architecture. Per-task rows are filled by `validate-phase` after plans exist.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest + pytest-asyncio (`asyncio_mode = "auto"`) |
| **Config file** | `pyproject.toml` — `[tool.pytest.ini_options]`, marker `db` |
| **Quick run command** | `uv run pytest -m "not db" -q` |
| **Full suite command** | `uv run pytest -q` (needs live Compose Postgres + `cryptocane_test`) |
| **Estimated runtime** | ~30s quick, ~1–2 min full |

DB tests are guarded by `tests/conftest.py`: session-start migration of `cryptocane_test`, `current_database() = 'cryptocane_test'` assertion, and per-test truncation of `public.candles`. Reuse `owner_conn` / `ingest_conn` / `app_conn` — do not invent a parallel harness.

**Data-faithfulness gate (repeatable, not CI):** `scripts/verify_ingest.py` checks a stored Binance bar against Binance's official archive (`data.binance.vision`, no `ccxt` in the path), the quote-volume units of all three venues, and the OKX `1Dutc` daily boundary on DST dates. It exits non-zero on any mismatch, so it can be re-run after adding coins or moving to the VPS. Fixture tests prove the adapter in isolation; this script proves the live dataset.

---

## Sampling Rate

- **After every task commit:** Run `uv run pytest -m "not db" -q`
- **After every plan wave:** Run `uv run pytest -q`
- **Before `/gsd-verify-work`:** Full suite must be green (and `tests/test_secrets.py` clean)
- **Max feedback latency:** 30 seconds (quick), 120 seconds (full)

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| _filled by validate-phase_ | — | — | DATA-01, DATA-03, DATA-04, DATA-05, DATA-06 | T-2-01…T-2-06 | — | unit / integration | see requirement map below | ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

### Requirement → Test Map (research-derived)

| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|--------------|
| DATA-01 | Page planner yields contiguous pages, no overlaps/gaps, terminates at `now` | unit | `uv run pytest tests/unit/test_pagination.py -x` | ❌ W0 |
| DATA-01 | Adapter maps raw Binance/Bybit/OKX payloads → canonical rows | unit (fixtures) | `uv run pytest tests/unit/test_adapters.py -x` | ❌ W0 |
| DATA-01 | Backfill writes only closed bars via `upsert_closed`; ingest role cannot `INSERT` | integration | `uv run pytest tests/integration/test_backfill.py -x` | ❌ W0 |
| DATA-03 | Re-run yields byte-identical checksum, zero duplicates | integration | `uv run pytest tests/integration/test_backfill.py::test_idempotent_rerun -x` | ❌ W0 |
| DATA-04 | Quote volume read from raw index 7/6/7 correctly | unit (fixtures) | `uv run pytest tests/unit/test_screener.py -x` | ❌ W0 |
| DATA-04 | Completeness %, admission rules, narrow-vs-wide miss | unit | `uv run pytest tests/unit/test_screener.py -x` | ❌ W0 |
| DATA-05 | `classify()` tiebreak: ref-is-odd-one-out → `suspect=ref` | unit | `uv run pytest tests/unit/test_disagreement.py -x` | ❌ W0 |
| DATA-05 | Perturbation injects exactly two rows; calm window <0.1% false positives | integration | `uv run pytest tests/integration/test_disagreement.py -x` | ❌ W0 |
| DATA-06 | Reference selection is deterministic + exactly one per coin | unit | `uv run pytest tests/unit/test_screener.py::test_reference_selection -x` | ❌ W0 |
| DATA-06 | TOML config: valid loads with hash; unknown key / bad range rejected | unit | `uv run pytest tests/unit/test_configs.py -x` | ❌ W0 |
| OKX `1Dutc` | `timezone='UTC'` maps to `1Dutc`, never `1D` | unit (fixtures) | `uv run pytest tests/unit/test_adapters.py::test_okx_daily_utc -x` | ❌ W0 |
| Success #5 | Every stored candle has `close_time <= now()` (zero violations) | integration | `uv run pytest tests/integration/test_guard.py -x` | ✅ exists |

---

## Wave 0 Requirements

- [ ] `tests/unit/test_pagination.py` — pure page planner (no network)
- [ ] `tests/unit/test_adapters.py` — fixture-driven field mapping + `1Dutc`
- [ ] `tests/unit/test_screener.py` — volume indices, completeness, admission rules, reference selection
- [ ] `tests/unit/test_disagreement.py` — `classify()` tiebreak matrix
- [ ] `tests/unit/test_configs.py` — pydantic + `tomllib` loader (valid, unknown key, range)
- [ ] `tests/integration/test_backfill.py` — end-to-end through ingest role + idempotency
- [ ] `tests/integration/test_disagreement.py` — perturbation + calm window
- [ ] `tests/fixtures/{binance,bybit,okx}/*.json` — captured real responses (never hand-written); capture date in filename
- [ ] No framework install needed — pytest/pytest-asyncio already declared

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| Stored Binance candles match the exchange's own archive; quote volumes are USDT on every venue; OKX daily bars are midnight-UTC and rebuild from 24 hourly bars | DATA-01, DATA-03, DATA-04 | Needs a populated dataset and live/external sources, so it cannot run in CI | Run `.venv/bin/python scripts/verify_ingest.py` after a backfill (and after adding coins or moving hosts). Exit 0 = all checks pass. Re-run against a second day with `--at`. |
| Binance public REST reachable from deployment location | DATA-01 | Network geography; not reproducible in CI | Run `scripts/connectivity_test.py` against `api.binance.com`; record result; fallback `data-api.binance.vision` |
| Volume floor / spread cap calibration from real data | DATA-04 | Requires a populated dataset to derive thresholds | Run `screen` after backfill, inspect percentile proposal, freeze values in committed config with date |
| Reference-exchange map sign-off | DATA-06 | One-way-door decision (costly to reverse) | Review `config/reference_exchanges.toml` before commit; any override carries a written reason. If Binance wins the volume rule for most coins, the map is only valid where Binance is reachable — run `scripts/connectivity_test.py` from the VPS region **before paying for hosting**, and re-pick + re-run backtests if it is blocked. |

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
