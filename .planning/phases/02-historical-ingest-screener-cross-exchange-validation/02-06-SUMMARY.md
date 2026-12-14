---
phase: 02-historical-ingest-screener-cross-exchange-validation
plan: 06
subsystem: screener
tags: [freeze, reference-exchange, thresholds, screener, staleness, watch, ton-retirement, startup-validation, cli, report]
status: complete
dependency-graph:
  requires:
    - phase: 02
      plan: 02
      provides: "ReferenceMap / Thresholds / CoinUniverse strict config models"
    - phase: 02
      plan: 03
      provides: "populated public.candles (832,136 rows), quote volume + listing adapters"
    - phase: 02
      plan: 04
      provides: "Completeness / load_completeness, cross-exchange comparison"
    - phase: 02
      plan: 05
      provides: "reports/thresholds-proposal-2026-12-10.md (the frozen numbers)"
  provides:
    - "config/coin_universe.toml (8 launch + 4 candidates)"
    - "config/reference_exchanges.toml (12 measured entries, volume_window_end recorded)"
    - "config/screening_thresholds.toml (the 02-05 proposal frozen verbatim)"
    - "app.screener.select (VenueMeasurement, reference_completeness, choose_reference, build_reference_entries, concentration_report, measure_coin)"
    - "app.screener.report (ScreenerRow, format_failure, render_screener_report, write_report)"
    - "app.screener.rules fresh<=3d sixth rule + watch status"
    - "app.main.validate_startup_config + create_app(validate_config=False)"
    - "app.cli select-references and screen"
    - "reports/screener-2026-12-14.md (TON rejected) and reports/screener-2026-12-14-2.md (12-coin universe)"
  affects:
    - "plan 02-07 (signals consume the frozen reference map and thresholds)"
tech-stack:
  added: []
  patterns:
    - "reference choice is eligibility (>=99%) -> highest 30d quote volume -> lowest spread -> binance,bybit,okx; never dict order"
    - "a missing measurement is a printed note, never a fabricated reference/volume/zero spread"
    - "staleness is a module constant (3 days), not a calibrated threshold, so the frozen fingerprint does not move"
    - "launch failure = watch and keep; candidate failure = rejected; stored data is never deleted"
    - "dated reports use exclusive create + -2/-3 suffixes; config/ is never written by a command"
key-files:
  created:
    - app/screener/select.py
    - app/screener/report.py
    - config/coin_universe.toml
    - config/reference_exchanges.toml
    - config/screening_thresholds.toml
    - tests/unit/test_select.py
    - tests/unit/test_report.py
    - tests/unit/test_committed_configs.py
    - tests/integration/test_staleness.py
    - reports/screener-2026-12-14.md
    - reports/screener-2026-12-14-2.md
  modified:
    - app/screener/rules.py
    - app/configs/universe.py
    - app/cli.py
    - app/main.py
    - app/workers/ingest.py
    - tests/unit/test_screener.py
    - tests/unit/test_configs.py
key-decisions:
  - "freeze option A: copy the 02-05 proposal exactly (floor 809,257,563.72; cap 2.07); do not recalibrate from the same burst that decides DOGE"
  - "add the sixth staleness rule before the freeze: no threshold to calibrate and it closes the delisted-market gap the other five rules miss"
  - "watch replaces flagged-for-human for a failing launch coin; rejected stays for candidates"
  - "TON removed only after the first report records its measured rejection; the measured reason is 1 venue + dead series + no book, never insufficient history"
  - "ADA/DOGE/TRX stay in the universe as watch rows; the launch floor/cap are the launch set's own percentiles, so failures are expected"
requirements-completed: [DATA-04, DATA-06]
coverage:
  - id: D1
    description: "One frozen reference exchange per coin, committed and cross-validated against the universe"
    requirement: DATA-06
    verification:
      - kind: integration
        ref: "tests/unit/test_committed_configs.py (18 tests)"
        status: pass
      - kind: manual_procedural
        ref: "python -m app.cli select-references (2026-12-14) -> 12 entries, TON none, concentration warning binance 11/12"
        status: pass
    human_judgment: false
  - id: D2
    description: "Six deterministic admission rules, including staleness, with actual-vs-limit output"
    requirement: DATA-04
    verification:
      - kind: unit
        ref: "tests/unit/test_screener.py (39 tests: fixed order, 3d/4d boundary, None unknown, watch/rejected)"
        status: pass
      - kind: integration
        ref: "tests/integration/test_staleness.py#test_ton_dead_series_fails_staleness_and_launch_coins_pass"
        status: pass
    human_judgment: false
  - id: D3
    description: "Dated report never overwrites; TON recorded rejected before retirement; 12-coin rerun after"
    requirement: DATA-04
    verification:
      - kind: unit
        ref: "tests/unit/test_report.py (8 tests: stamps, failure lines, ordering, suffixing)"
        status: pass
      - kind: manual_procedural
        ref: "reports/screener-2026-12-14.md (TON rejected) then reports/screener-2026-12-14-2.md (no TON)"
        status: pass
    human_judgment: false
  - id: D4
    description: "API lifespan and ingest worker refuse to boot on ConfigError; factory stays config-free"
    requirement: DATA-06
    verification:
      - kind: unit
        ref: "tests/unit/test_committed_configs.py#test_validate_startup_config_propagates_config_error + test_create_app_without_validation_builds_without_reading_config"
        status: pass
    human_judgment: false
actuals:
  tokens: 61000
  tasks: 4
  commits: 3
metrics:
  duration: "~2 h"
  completed: "2026-12-14"
---

# Phase 2 Plan 6: Reference Map, Thresholds and Screener Summary

**Froze the measured reference map and the 02-05 thresholds, shipped the six-rule `screen` command, and retired TON on the record of its measured rejection — all 244 tests pass, and the app refuses to boot on an invalid config.**

## The freeze (2026-12-14)

- **volume_window_end:** `2026-12-09T00:00:00+00:00` (UTC open time of the newest stored daily bar; every 30-day sum ends here)
- **calibrated_at:** `2026-12-10` · **git_sha recorded in the thresholds:** `e66b9cc`
- **spread samples:** 3 per venue (matches the 02-05 evidence run)
- **config fingerprint:** `reference=8d841259f18f universe=3fffb7ccbe9e thresholds=5f791921b9fc`

| Frozen value | Value | Derivation |
|---|---|---|
| `volume_floor_usdt` | **809,257,563.72** | p25 of the 8 launch coins' 30-day USDT quote volume on the volume-rule-winning eligible venue (nearest rank = 2nd of 8: TRX) |
| `spread_cap_bps` | **2.07** | p75 of the 8 launch coins' median order-book spread (2.0659; the `2 x median` branch did not apply) |
| `completeness_min_pct` / `history_min_days` | 99 / 365 | fixed by D-05/D-11, never calibrated |
| tolerances 1h | 20.64 / 20.96 / 25.39 / 34.60 | close/open p99.9; high/low p99.5 x 1.5; floored at 5 bps |
| tolerances 4h | 20.40 / 20.63 / 31.57 / 47.37 | same derivation |
| tolerances 1d | 23.61 / 23.11 / 47.47 / 94.86 | same derivation |

The values were copied from `reports/thresholds-proposal-2026-12-10.md`, not re-derived. Re-deriving hours before the freeze, from the same snapshot that decides DOGE, would fit the threshold to the answer: DOGE's spread moved 2.1028 -> 2.1073 between two samplings minutes apart.

## Reference map (measured 2026-12-14)

| coin | reference | completeness | 30-day volume (USDT) | spread snapshot (bps) | override |
|---|---|---|---:|---:|---|
| BTC | binance | 100.00% | 59,019,596,934.92 | 0.0021 | none |
| ETH | binance | 100.00% | 22,569,797,590.35 | 0.0686 | none |
| SOL | binance | 100.00% | 7,491,806,847.60 | 1.7438 | none |
| XRP | binance | 100.00% | 3,797,304,105.10 | 1.2868 | none |
| BNB | binance | 100.00% | 2,694,820,172.88 | 0.2244 | none |
| DOGE | binance | 100.00% | 1,083,110,613.67 | 2.1095 | none |
| TRX | binance | 100.00% | 822,916,671.05 | 3.6017 | none |
| SUI | binance | 100.00% | 725,665,579.28 | 1.7339 | none |
| LINK | bybit | 100.00% | 573,767,760.37 | 1.3905 | none (volume-rule winner) |
| ADA | binance | 100.00% | 568,268,048.42 | 8.0873 | none |
| LTC | binance | 100.00% | 558,218,693.98 | 2.5566 | none |
| AVAX | binance | 100.00% | 358,155,089.92 | 1.7512 | none |

**TON:** no entry. Binance-only and no readable order book, so no reference can be measured. The note is printed, never a placeholder row.

**Concentration warning (accepted):** binance wins 11/12 coins (92% > 70%). Run the connectivity script from the VPS region before Phase 7.

## Admission result (second run, 12-coin universe)

Limits: history >= 365d; completeness >= 99%; listed >= 2 of 3; volume >= 809,257,563.72; spread <= 2.07 bps; fresh <= 3d.

| coin | role | venue | history | comp | venues | volume (USDT) | spread (bps) | fresh | status |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| BTC | launch | binance | 729d | 100% | 3 | 59,019,596,935 | 0.0021 | 0 | admitted |
| ETH | launch | binance | 729d | 100% | 3 | 22,569,797,590 | 0.0688 | 0 | admitted |
| SOL | launch | binance | 729d | 100% | 3 | 7,491,806,848 | 1.7469 | 0 | admitted |
| XRP | launch | binance | 729d | 100% | 3 | 3,797,304,105 | 1.2889 | 0 | admitted |
| BNB | launch | binance | 729d | 100% | 3 | 2,694,820,173 | 0.2249 | 0 | admitted |
| DOGE | launch | binance | 729d | 100% | 3 | 1,083,110,614 | **2.1122** | 0 | **watch** (spread) |
| TRX | launch | binance | 729d | 100% | 3 | 822,916,671 | **3.6017** | 0 | **watch** (spread) |
| SUI | candidate | binance | 729d | 100% | 3 | **725,665,579** | 1.7333 | 0 | rejected (volume) |
| LINK | candidate | bybit | 729d | 100% | 3 | **573,767,760** | 1.3913 | 0 | rejected (volume) |
| ADA | launch | binance | 729d | 100% | 3 | **568,268,048** | **8.1004** | 0 | **watch** (volume + spread) |
| LTC | candidate | binance | 729d | 100% | 3 | **558,218,694** | **2.5625** | 0 | rejected (volume + spread) |
| AVAX | candidate | binance | 729d | 100% | 3 | **358,155,090** | 1.7530 | 0 | rejected (volume) |

The first report (13 coins, before retirement) also contains TON:

| coin | role | venue | history | comp | venues | volume (USDT) | spread (bps) | fresh | status |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| TON | candidate | binance (measured only) | 566d | 100% | **1** | **679,516,237** | **n/a** | **162** | **rejected** |

Failing rules printed by the report: `listed>=2of3` 1 vs 2 (wide miss), `volume>=floor` 679,516,237.28 vs 809,257,563.72 (wide miss), `spread<=cap` n/a vs 2.07 (wide miss), `fresh<=3d` 162 vs 3 (wide miss).

Notes on the snapshot numbers: spread is a live median-of-3 order-book snapshot, so it moves between bursts (DOGE 2.1104 -> 2.1122; ADA 8.1004; LINK 1.3888 -> 1.3913). The verdicts are stable because every failing value is far from its limit except DOGE, which sits just above the cap in both runs and is kept as `watch`.

## The sixth rule and `watch`

- `fresh<=3d`: the reference venue's newest closed daily bar must be within 3 days of `volume_window_end`. `_FRESH_DAYS = 3` is a module constant, not a `Thresholds` field, so no calibration runs and the config fingerprint is unchanged.
- A coin with no committed reference or no daily bar fails as *unknown* (`actual is None`), never passes by omission.
- A failing **launch** coin is `watch`, never `rejected` and never removed: the floor/cap are the launch set's own p25/p75, so two of the eight always fail by construction.
- A failing **candidate** is `rejected`.

## TON retirement

The first report recorded TON as `rejected` from measured data. Only then was it removed from `app/configs/universe.py` and `config/coin_universe.toml`:

- stored on Binance only (1 venue) -> fails `listed>=2of3`;
- daily series ends 2026-06-30 after the rename to GRAM -> 162 days stale, fails `fresh<=3d`;
- order book returns no readable spread -> `spread<=cap` is `n/a`.

Its stored span is 566 days, so `history>=365d` **passes**; insufficient history is explicitly **not** the reason. The seeded `TON/USDT` instrument, its 17,564 candles (2024-12-10 13:00 -> 2026-06-30 02:00 UTC) and `app/seed.py` `COINS` are untouched as evidence. The universe validator was not relaxed.

## Task Commits

1. **Freeze: reference map + thresholds + six-rule screener + startup refusal** — `47078df` (feat)
2. **First screener report (TON rejected)** — `da83819` (docs)
3. **TON retirement + DB staleness test + 12-coin report** — `6701349` (feat)

## Deviations from Plan

1. **DOGE is a third `watch` row.** The plan's task-3 acceptance named ADA and TRX as the expected watch rows. DOGE's measured spread (2.1104 / 2.1122) is above the frozen 2.07 cap in both runs, so it is `watch` too. This matches the approved amendment: a launch coin that fails is `watch`, never `rejected`, and all eight stay in the universe. It is a 2% miss on a noisy snapshot and is exactly the near-tie the plan said to expect.
2. **`tests/integration/test_staleness.py` is a new file** beyond the plan's `files_modified`. The amended must-haves require a DB-marked test proving TON fails `fresh<=3d` and all eight launch coins pass; no existing test file covered the DB read.
3. **`build_reference_entries` takes `overrides: dict[str, tuple[str, str]]`** (exchange, reason), not `dict[str, str]` as the plan text sketched, so an override without a written reason is unrepresentable.
4. **Staleness is carried as `stale_days: int | None` on `CoinMetrics`**, not as datetimes — simpler to test and impossible to confuse with a spread.

## Verification

- `pytest -m "not db"` -> 211 passed, 33 deselected.
- `pytest` (unit + DB) -> **244 passed**.
- `load_required_configs()` -> 12 coins, TON absent; `validate_startup_config()` returns `reference=8d841259f18f universe=3fffb7ccbe9e thresholds=5f791921b9fc`.
- `git status --porcelain config/` is empty after a full `screen` run.
- `docker compose exec postgres psql ... WHERE instrument='TON/USDT'` -> 17,564 rows, min 2024-12-10, max 2026-06-30.

## Self-Check: PASSED

- `app/screener/select.py` — FOUND
- `app/screener/report.py` — FOUND
- `config/reference_exchanges.toml` — FOUND
- `config/screening_thresholds.toml` — FOUND
- `config/coin_universe.toml` (12 coins) — FOUND
- `reports/screener-2026-12-14.md` (TON rejected) — FOUND
- `reports/screener-2026-12-14-2.md` (12 coins) — FOUND
- Commit `47078df` — FOUND
- Commit `da83819` — FOUND
- Commit `6701349` — FOUND
