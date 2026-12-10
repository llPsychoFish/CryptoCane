---
phase: 02-historical-ingest-screener-cross-exchange-validation
plan: 02
subsystem: config
tags: [config, toml, pydantic, validation, reference-map, thresholds]
status: complete
dependency-graph:
  requires: []
  provides:
    - "app.configs.ConfigError"
    - "app.configs.load_toml_model"
    - "app.configs.LoadedConfigs"
    - "app.configs.load_required_configs"
    - "app.configs.config_fingerprint"
    - "app.configs.reference.ReferenceMap"
    - "app.configs.universe.CoinUniverse"
    - "app.configs.thresholds.Thresholds"
  affects:
    - "plan 02-04 (screener rule evaluator reads Thresholds)"
    - "plan 02-05 (calibration writes the real thresholds file)"
    - "plan 02-06 (CLI/API startup calls load_required_configs; authors config/*.toml)"
    - "plan 02-07 (comparator reads per-field tolerances)"
tech-stack:
  added: []
  patterns:
    - "strict pydantic model + stdlib tomllib loader (inverts app.config.Settings permissiveness)"
    - "content hash = sha256(raw bytes)[:12] for run traceability (D-06)"
    - "model_validator(mode='after') for cross-field and cross-coin rules"
key-files:
  created:
    - app/configs/__init__.py
    - app/configs/reference.py
    - app/configs/universe.py
    - app/configs/thresholds.py
    - tests/unit/test_configs.py
  modified: []
decisions:
  - "Added optional volume_rule_exchange to ReferenceEntry so the D-06 override rule is enforceable from the frozen file alone"
  - "completeness_min_pct and history_min_days are required (not defaulted) so an omitted threshold fails instead of being guessed"
  - "volume_rule_winner keys entries as '<COIN>' or '<COIN>@<exchange>' so competing candidates can be ranked deterministically"
metrics:
  duration: "~5 min"
  completed: "2026-12-10"
actuals:
  tokens: 8100
  tasks: 3
  commits: 3
---

# Phase 2 Plan 2: Strict Committed-Config Loaders Summary

One strict, hash-returning loader for the three Phase 2 TOML files (reference map, coin universe, screening thresholds) with cross-file validation, so a typo'd key or a missing launch-coin entry fails the process instead of silently degrading the screener.

## What Was Built

`app/configs/` is a new package that inverts `app/config.py`'s deliberately-tolerant settings:

- **`ConfigError` + `load_toml_model(path, Model)`** — reads raw bytes, parses with stdlib `tomllib`, validates with a pydantic model, and returns `(model, sha256(raw_bytes)[:12])`. A missing file, invalid UTF-8/TOML, or a validation failure (including `extra="forbid"` typo catches) raises `ConfigError` naming the file and the offending field. There is no default/empty fallback.
- **`app/configs/universe.py`** — `CoinEntry` (`role: launch|candidate`), `CoinUniverse` (`extra="forbid"`) whose validator pins the launch set to exactly `{BTC, ETH, SOL, XRP, BNB, DOGE, ADA, TRX}` and the candidate set to exactly `{LINK, LTC, AVAX, SUI, TON}`.
- **`app/configs/reference.py`** — `ReferenceEntry` (exchange enum, frozen_date not in the future, quote_volume_30d > 0, completeness_pct >= 99, spread_snapshot_bps >= 0, optional override_reason) and `ReferenceMap` with a cross-file `cross_validate(universe)` (every launch coin has exactly one entry; no entry names an unknown coin). `volume_rule_winner()` ranks competing `"COIN@exchange"` entries by volume, then spread, then the stable `binance,bybit,okx` order. The override rule requires a non-empty `override_reason` whenever an entry's exchange differs from its recorded `volume_rule_exchange`.
- **`app/configs/thresholds.py`** — `ToleranceSet` (close/open/high/low bps; close floored at 5; high and low >= close) and `Thresholds` (completeness >= 99, history >= 365, positive volume floor, non-negative spread cap, `calibrated_at` + `git_sha` mandatory, all three timeframe tolerances required — a missing one is rejected, never defaulted).
- **Facade** — `LoadedConfigs` (frozen dataclass of the three models + three hashes), `load_required_configs()` (loads all three, cross-validates reference against universe), and `config_fingerprint()` (one line with all three hashes for the D-06 run banner).

## Test Coverage

`tests/unit/test_configs.py` — 36 tests, `tmp_path` only, no DB/network:

- valid universe/reference/thresholds pairs load and return 12-char hex hashes; editing one byte changes the hash
- typo'd key (`exchnage`) raises `ConfigError` naming the file and the field
- missing launch coin, unknown coin, completeness 98.9 (99.0 passes), non-positive volume, negative spread, future `frozen_date`, unknown exchange each fail
- override without a reason fails; with a reason (or when matching the rule) passes
- `volume_rule_winner` picks highest volume, tie-breaks on spread then order
- thresholds: completeness 98, history 364, missing 4h tolerance, close 0/<5, high<close, missing calibrated_at, short git_sha, zero volume floor, negative spread cap each fail
- facade: bundle loads, fingerprint contains all three hashes, missing launch coin / unknown coin / missing reference file all raise `ConfigError`

## Verification

- `pytest -m "not db" tests/unit/test_configs.py -q` → 36 passed
- `pytest -m "not db" tests/unit -q` → 79 passed (no DSN required)
- `git diff --exit-code app/config.py` → unchanged (tolerant settings untouched, T-02-06)
- `grep -rnE "write_text|open\(.*['\"]w" app/configs/` → nothing (read-only loaders)
- `ruff check app/configs tests/unit/test_configs.py` → clean

## Deviations from Plan

### Auto-fixed / Design Adjustments

**1. [Rule 2 - Correctness] Added optional `volume_rule_exchange` to `ReferenceEntry`**
- **Found during:** Task 1
- **Issue:** Plan requires "an entry whose exchange differs from the volume-rule winner must carry `override_reason`", but the frozen file stores only the *chosen* exchange's metrics — competitors are absent, so the winner is unknowable from the file alone.
- **Fix:** Record the rule's pick per line as optional `volume_rule_exchange`; when present and differing from `exchange`, a non-empty `override_reason` is mandatory. This makes D-06's override auditable within the file. `volume_rule_winner()` remains the pure helper that computes the pick from a candidate set.
- **Files:** `app/configs/reference.py`

**2. [Rule 2 - Correctness] `completeness_min_pct` / `history_min_days` are required, not defaulted**
- **Found during:** Task 2
- **Issue:** The plan gives `= Decimal("99")` / `= 365` defaults, but the same task's acceptance criteria require a *missing* value to raise `ConfigError`, and the plan's own prohibition says no threshold may be silently defaulted.
- **Fix:** Made both required fields with `ge=99` / `ge=365` floors. An omitted value now fails rather than being invented.
- **Files:** `app/configs/thresholds.py`

**3. [Rule 2 - Correctness] `volume_rule_winner` uses composite keys**
- **Found during:** Task 1
- **Issue:** Ranking multiple candidate exchanges for a coin needs a unique key per candidate while keeping `dict[str, ReferenceEntry]`.
- **Fix:** Keys accept `"<COIN>"` (single known winner) or `"<COIN>@<exchange>"` (competing candidates), grouped by coin.
- **Files:** `app/configs/reference.py`

## Known Stubs

None.

## Threat Flags

None — no new endpoints, auth paths, or trust boundaries beyond the committed-config loader already covered by T-02-05/06/07.

## Threat Model Coverage

| Threat ID | Disposition | Status |
|-----------|-------------|--------|
| T-02-05 (typo'd config silently ignored) | mitigate | Mitigated — `extra="forbid"` + validators; `ConfigError` names file/coin; tests cover typo, missing launch coin, bad ranges |
| T-02-06 (hard-required map merged into tolerant `Settings`) | mitigate | Mitigated — separate `app/configs/`; `app/config.py` verified unchanged |
| T-02-07 (hash leaks file contents) | mitigate | Mitigated — only first 12 hex chars of sha256 are ever returned |

## Self-Check: PASSED

- `app/configs/__init__.py` — FOUND
- `app/configs/reference.py` — FOUND
- `app/configs/universe.py` — FOUND
- `app/configs/thresholds.py` — FOUND
- `tests/unit/test_configs.py` — FOUND
- Commit 04cd07f — FOUND
- Commit 515d4f0 — FOUND
- Commit 07b8a18 — FOUND
