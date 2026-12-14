---
phase: 02
slug: historical-ingest-screener-cross-exchange-validation
status: verified
# threats_open = count of OPEN threats at or above workflow.security_block_on severity (the blocking gate)
threats_open: 0
asvs_level: 1
created: 2026-12-14
---

# Phase 02 — Security

> Per-phase security contract: threat register, accepted risks, and audit trail.
> Register authored at plan time in the seven `02-0X-PLAN.md` `<threat_model>` blocks
> (T-02-01…T-02-30 plus T-02-SC). Verified at ASVS L1 (grep-level) against the
> implementation on 2026-12-14; every mitigation below names the code or test evidence.

---

## Trust Boundaries

| Boundary | Description | Data Crossing |
|----------|-------------|---------------|
| exchange REST → adapter | Untrusted third-party JSON (types, NaN, string numbers, unordered rows) | Public market data; no credentials |
| adapter → Postgres | Only `public.upsert_closed` may be called; ingest role must never gain table DML | Candle rows via parameter-bound SQL |
| operator → CLI flags | `--coins/--exchanges/--timeframes/--since/--until` are operator input | Local operator; single-user tool |
| PyPI → build | A new third-party package enters the dependency graph | `ccxt==4.5.94` only, exact-pinned |
| live exchanges → measurement | Untrusted volume/spread readings decide references and thresholds | Measured samples, never config writes |
| measurement output → committed config | A generated value must be committed deliberately, never written by a command | Printed output copied by hand |
| committed config → API/worker boot | A malformed map must stop the process, not degrade it | Strict-validated TOML |
| compare read path → reports | Reads stored rows; writes only stamped reports under `reports/` | Parameter-bound SQL; exclusive-create files |

---

## Threat Register

| Threat ID | Category | Component | Severity | Disposition | Mitigation | Status |
|-----------|----------|-----------|----------|-------------|------------|--------|
| T-02-01 | Elevation of Privilege | backfill write path | high | mitigate | Per-row `SELECT public.upsert_closed(...)` only — no INSERT/COPY/staging in `app/ingest/`; guard tests assert 42501 on direct INSERT (`tests/integration/test_backfill.py`, `test_guard.py`); `scripts/verify_roles.sql` unchanged | closed |
| T-02-02 | Information Disclosure | logs / fixtures / report output | medium | mitigate | No API keys exist in this phase; DSNs never logged; `tests/unit/test_secrets.py` gate green; public market data only | closed |
| T-02-03 | Tampering | `ccxt` supply chain | high | mitigate | Blocking human-verify checkpoint in 02-01 proved the PyPI release identity; exact pin `ccxt==4.5.94` in `pyproject.toml` + `uv.lock`; no floating range | closed |
| T-02-04 | Denial of Service | runaway pagination loop | high | mitigate | `page_cap` and `wall_clock_seconds` abort with `BackfillAborted` (`app/ingest/backfill.py:221-228`) → CLI exit 2; tested | closed |
| T-02-SC | Tampering | package installs (pip) | high | mitigate | Same pin/checkpoint as T-02-03; no other new package added in the phase (02-03 summary); no `[SLOP]` packages | closed |
| T-02-05 | Tampering | malformed/typo'd committed config | high | mitigate | `extra="forbid"` on strict models (`app/configs/thresholds.py:36,64`, `reference.py:40,94`) + cross-field validators; `ConfigError` names file/coin; unit tests for typo/missing coin/bad range | closed |
| T-02-06 | Tampering | tolerant `Settings` absorbing hard-required config | medium | mitigate | Separate `app/configs/` package (reference/thresholds/universe); `app/config.py` untouched since Phase 1 (git log) | closed |
| T-02-07 | Information Disclosure | config hash logging | low | mitigate | Only first 12 hex chars of sha256 returned/logged (`app/configs/__init__.py:87`); no file contents logged | closed |
| T-02-08 | Tampering | garbled exchange JSON | high | mitigate | Adapter normalises row order; `to_decimal` (`app/domain/money.py:13`) rejects NaN/inf via Decimal parse; `upsert_closed` CHECKs reject bad signs; captured-fixture unit tests (`tests/fixtures/`) | closed |
| T-02-09 | Denial of Service | rate-limit abuse / runaway sweep | high | mitigate | `enableRateLimit=True` (`app/ingest/adapters.py:177`); exponential backoff in `call_with_retry` (`adapters.py:74`) on rate-limit/unavailable; page cap + wall-clock → exit 2 | closed |
| T-02-10 | Repudiation | fabricated fixtures | medium | mitigate | Fixtures captured from live API with capture date in filename (e.g. `binance_1d_2026-12-10.json`); perturbations applied in-memory only by tests | closed |
| T-02-11 | Elevation of Privilege | seed migration / backfill DML | high | mitigate | Migrations 0004/0008 call only `apply_seed`; no new table; `scripts/verify_roles.sql` unchanged; direct-INSERT guard tests green | closed |
| T-02-12 | Tampering | absolute-currency tolerance | high | mitigate | All tolerances in bps of reference price; `bps_diff` is the only difference helper (`app/compare/tolerances.py:36`); `Thresholds` rejects close < 5 bps (`thresholds.py:30,44-48`) | closed |
| T-02-13 | Repudiation | reference-blind blame | high | mitigate | Full pairwise matrix; reference-as-odd-one-out names the reference as suspect (`classify_prices`, `tolerances.py`); unit-tested | closed |
| T-02-14 | Tampering | gap reported as price disagreement | high | mitigate | `classify_availability` runs before any comparison (`app/compare/align.py:90`); `test_gap_is_not_disagreement` green; volume excluded from verdicts | closed |
| T-02-15 | Tampering | non-deterministic tie-break decides a reference | medium | mitigate | Explicit `binance, bybit, okx` order (`app/screener/rules.py:55`, `select.py:66`); compare suspect logic is the symmetric odd-one-out; determinism tests in `test_screener.py`/`test_select.py` | closed |
| T-02-16 | Tampering | zero/absent spread passing the cap | high | mitigate | `spread_bps_from_book` returns `None` on empty/crossed books (`app/ingest/book.py:55`); `None` fails the rule as unknown (D-12); tests assert `None`, never 0 | closed |
| T-02-17 | Repudiation | invented thresholds presented as calibrated | high | mitigate | Proposal derived only from measured samples; thin data raises; output stamps date/git SHA; no default floor/cap constant (`app/screener/calibrate.py`) | closed |
| T-02-18 | Tampering | calibration silently rewrites config | high | mitigate | `calibrate` CLI has no config-write path; `config/` byte-identical after runs (acceptance criterion, asserted repeatedly incl. 02-07 close-out) | closed |
| T-02-19 | Denial of Service | order-book burst trips rate limits | medium | mitigate | `call_with_retry` backoff on book fetches; sample count defaults to 5 | closed |
| T-02-20 | Tampering | `screen`/`select-references` rewriting reference or universe | high | mitigate | CLI prints drift only — no config-write path in `app/cli.py` screen/select commands; `git status --porcelain config/` empty after runs | closed |
| T-02-21 | Repudiation | threshold/reference typed from memory | high | mitigate | Values copied from printed `calibrate`/`select-references` output and frozen by commit (02-06); strict validators reject out-of-range values (close ≥ 5 bps floor, `history_min_days` ≥ 365); commit messages record windows | closed |
| T-02-22 | Elevation of Privilege | rejected launch coin auto-dropped | high | mitigate | Failing launch coin is marked `watch` and kept, never dropped (`app/screener/rules.py:195-204`, D-11 — implemented status name is `watch`); universe is a committed file no command writes | closed |
| T-02-23 | Denial of Service / Spoofing | boot with missing/cross-invalid config | high | mitigate | `validate_startup_config` called in API lifespan (`app/main.py:28`) and worker `main()` (`app/workers/ingest.py:52`); `ConfigError` propagates; import path stays config-free | closed |
| T-02-24 | Tampering | overwritten/unstamped report hiding drift | medium | mitigate | Exclusive-create writer (`open(path, "x")` with suffixing, `app/screener/report.py:201-212`, `calibrate.py:407-417`); render tests assert every stamp | closed |
| T-02-25 | Tampering | tolerance widened in code to suppress a finding | high | mitigate | Tolerances read only from committed `Thresholds` (`app/compare/report.py:67`); no tolerance literal in comparison code; report stamps `thresholds_hash` (`report.py:939,966`) | closed |
| T-02-26 | Repudiation | unreproducible/unstamped report | medium | mitigate | Deterministic ordering; date + git SHA + calibration date + reference hash + thresholds hash stamps; exclusive-create writer; `--checksum-only` reruns byte-identical (verifier evidence) | closed |
| T-02-27 | Tampering | gap counted as disagreement (`compare`) | high | mitigate | Same control as T-02-14: `classify_availability` first, gap section separate, `test_gap_is_not_disagreement` | closed |
| T-02-28 | Repudiation | perturbation test passing despite extra findings | medium | mitigate | Test asserts the exact finding set `{(field, suspect, open_time)} == injected` and zero findings on the clean window (`tests/integration/test_compare_acceptance.py:144,170`) | closed |
| T-02-29 | Denial of Service | unbounded two-year report | low | mitigate | Summary table per coin/timeframe plus `--max-details` cap with omission note (`app/cli.py:1567`) | closed |
| T-02-30 | Tampering | frozen tolerance retuned to green a tripwire | high | mitigate | Thresholds read only from committed config; `thresholds_hash` (`5f791921b9fc`) stable across every report in the phase; `git status --porcelain config/` empty at each close-out — **no retune occurred**. The D-10(b) resolution amended the *rate-limit interpretation* by recorded human override (`02-UAT.md`), not the tolerances, which remained byte-identical | closed |

*Status: open · closed · open — below high threshold (non-blocking)*
*Severity: critical > high > medium > low — only open threats at or above `workflow.security_block_on` (high) count toward threats_open*
*Disposition: mitigate (implementation required) · accept (documented risk) · transfer (third-party)*

---

## Accepted Risks Log

| Risk ID | Threat Ref | Rationale | Accepted By | Date |
|---------|------------|-----------|-------------|------|

No accepted risks. All 31 register entries are `mitigate` with implementation evidence; none were accepted or transferred.

---

## Security Audit Trail

| Audit Date | Threats Total | Closed | Open | Run By |
|------------|---------------|--------|------|--------|
| 2026-12-14 | 31 | 31 | 0 | gsd-secure-phase (ASVS L1, orchestrator grep-level verification against plan threat models + implementation + tests) |

Notes for future auditors:

- Advisory code review `02-REVIEW.md` (4 Critical / 13 Warning / 3 Info) records *correctness* defects outside this STRIDE register (calibration completeness source, override validation path, `screen` exit codes, backfill page-filter truncation). They do not reopen any threat above, but they are tracked as follow-up work (`/gsd-code-review 02 --fix` recommended), not accepted risks.
- SUMMARY `## Threat Flags` sections (02-01, 02-02, 02-07) report no new endpoints, auth paths, or trust boundaries beyond this register.
- The phase handles no user funds, no API keys, and no network listener changes; the only egress is public exchange REST reads and the only writes are `upsert_closed` rows plus stamped reports under `reports/`.

---

## Sign-Off

- [x] All threats have a disposition (mitigate / accept / transfer)
- [x] Accepted risks documented in Accepted Risks Log (none)
- [x] `threats_open: 0` confirmed
- [x] `status: verified` set in frontmatter

**Approval:** verified 2026-12-14
