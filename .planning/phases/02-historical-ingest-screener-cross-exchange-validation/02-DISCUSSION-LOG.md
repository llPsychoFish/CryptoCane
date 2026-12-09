# Phase 2: Historical Ingest, Screener & Cross-Exchange Validation - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-12-08
**Phase:** 2-historical-ingest-screener-cross-exchange-validation
**Areas discussed:** Backfill command/depth/bulk path, Reference exchange & frozen config, Disagreement rule + OKX daily, Screener metrics/rules/report, Candidate backfill scope

---

## Backfill command, depth & bulk path

| Option | Description | Selected |
|--------|-------------|----------|
| Per-row upsert_closed (Recommended) | Every bar through the existing audited function; no new write path; measure first | ✓ |
| Set-based SECURITY DEFINER batch fn | Faster, but a second write path to threat-review | |
| Staging table + merge | Fastest, most moving parts | |
| You decide | Defer to research | |

**User's choice:** Per-row `upsert_closed`.
**Notes:** Strictly honors the Phase 1 single-write-path guarantee; only add a batch path if measured too slow.

| Option | Description | Selected |
|--------|-------------|----------|
| Fixed 2 years, flag override (Recommended) | Uniform, comparable windows; buffer over ≥1yr rule | ✓ |
| Max available per pair | Best coverage, unequal windows | |
| 2y launch, 90d candidates | Rejected later — candidates need ≥1yr | |
| You decide | Defer | |

**User's choice:** Fixed 2 years with a per-run override flag.

| Option | Description | Selected |
|--------|-------------|----------|
| One command, sequential, idempotent re-run (Recommended) | All 24 launch pairs, enableRateLimit, re-run resumes | ✓ |
| One command, parallel per exchange | Faster, more 429 handling | |
| Per-pair explicit runs | Maximum control, needs wrapper | |
| You decide | Defer | |

**User's choice:** One command, sequential, idempotent re-run.

---

## Reference exchange & frozen config

| Option | Description | Selected |
|--------|-------------|----------|
| Highest quote volume, tie-break spread (Recommended) | Data-driven, reproducible | ✓ (with additions) |
| Tightest spread first | Optimizes execution fidelity | |
| Manual with Binance default | Human-controlled | |
| You decide | Defer | |

**User's choice:** Highest 30-day USDT quote volume among exchanges with ≥99% complete candles, spread tie-break, manual override with a written reason.
**Notes:** Convert to USDT first; compare same window. Spread-first rejected (candles carry no spread). Binance-by-default rejected (October incident). Freeze with date + justifying numbers.

| Option | Description | Selected |
|--------|-------------|----------|
| Committed TOML, git is the log (Recommended) | `config/reference_exchanges.toml`, validated at startup | ✓ |
| TOML + DB audit table | Queryable but second copy to sync | |
| DB as source of truth | Not reviewable; breaks "committed config" | |
| You decide | Defer | |

**User's choice:** Committed TOML, git is the audit log.
**Notes:** Validate at startup and refuse to boot on errors; override requires a reason; log the file hash with every run; screener warns on drift but never edits; a change is a migration that re-runs affected backtests.

---

## Disagreement rule + OKX daily

| Option | Description | Selected |
|--------|-------------|----------|
| Rely on ccxt UTC + boundary test (Recommended) | Explicit UTC, pinned ccxt, boundary test, guard backstop | ✓ (strengthened) |
| Force raw bar=1Dutc via params | Explicit but couples to OKX native API | |
| Exclude OKX daily | Loses a third of the daily cross-check | |
| You decide | Probe first | |

**User's choice:** ccxt UTC explicit + pinned version + real-response boundary test.
**Notes:** Test rebuilds each OKX daily from that day's 24 hourly bars (open/close/high/low + midnight UTC start) — proves the boundary without trusting other exchanges. Real responses/fixtures, not mocks. Keep raw `1Dutc` as fallback. 1h/4h unaffected.

| Option | Description | Selected |
|--------|-------------|----------|
| Per-field OHLC vs reference, tolerance (Recommended) | Catches bad wicks, configurable | ✓ (refined) |
| Close-only vs reference | Misses wicks/gaps | |
| Returns/shape divergence | Misses wrong level | |
| You decide | Defer | |

**User's choice:** Per-field OHLC vs frozen reference, separate tolerances calibrated from data; third exchange as tiebreaker; volume excluded; missing bars = gap flags.
**Notes:** Two tests: synthetic bad bars → only those flagged; calm real window → very few false positives.

---

## Screener metrics, rules & report

| Option | Description | Selected |
|--------|-------------|----------|
| Deterministic threshold rules (Recommended) | Documented, reproducible thresholds | ✓ (with additions) |
| Composite score, top N | Arbitrary, shifts with universe | |
| Human-in-the-loop config | Not reproducible | |
| You decide | Defer | |

**User's choice:** Deterministic rules on the reference exchange: ≥1yr history, ≥99% completeness, listed on ≥2/3 exchanges, volume floor + spread cap calibrated from data then frozen; failing rule + number per rejection; failing launch coin flagged for human decision, never auto-dropped.
**Notes:** Spread is a snapshot median from several order-book readings across the day (candles carry no spread), labeled as a snapshot. "Admitted" = eligible, not profitable.

| Option | Description | Selected |
|--------|-------------|----------|
| CLI + committed Markdown + universe TOML (Recommended) | Reviewable in git | ✓ (with additions) |
| DB tables + query | Not reviewable; adds migrations | |
| CSV only | Freezes nothing | |
| You decide | Defer | |

**User's choice:** `screen` command prints table + writes dated `reports/screener-YYYY-MM-DD.md`, stamped with date/commit/thresholds/reference-file hash; universe in committed `config/coin_universe.toml`, validated at startup, never auto-edited; `--no-write` flag.
**Notes:** Keep dated history (no overwrite); reports small (one table per run); CLI may print "would add/remove" but a person commits the change.

---

## Candidate backfill scope

| Option | Description | Selected |
|--------|-------------|----------|
| Same 2y for all 13 (Recommended) | Fair comparison, no second backfill, tests ≥1yr rule | ✓ |
| 2y launch, 1y candidates | Uneven windows for small saving | |
| Launch only; ad-hoc candidate fetch | Ranks candidates on shallow data | |
| You decide | Defer | |

**User's choice:** Same 2 years for all 13 coins.
**Notes:** Young coins (SUI/TON) take what exists; the report shows actual history length; never pad or fill gaps; a short history simply fails the ≥1yr rule with the real number shown.

---

## the agent's Discretion

- Exact per-field tolerances, volume floor and spread cap — calibrate from real backfilled data, then freeze.
- Order-book snapshot count and times of day for the spread median.
- Pagination, retry/backoff and per-exchange rate-limit handling — research items.
- Exact CLI output layout and report table structure.

## Deferred Ideas

- Symbol-rename handling (MATIC→POL) — not in the current universe.
- Dashboard UI for screener/reports — later UI phase.
- Live streaming / gap repair — Phase 3.
