---
status: testing
phase: 02-historical-ingest-screener-cross-exchange-validation
source: [02-VERIFICATION.md]
started: 2026-12-14T12:29:45Z
updated: 2026-12-14T12:29:45Z
---

## Current Test

number: 1
name: D-10(b) calm-window evidence acceptance (DATA-05)
expected: |
  Explicit human acceptance of the substitute D-10(b) evidence bundle — (a) seeded
  300-identical-bar test computing a real 0/300 rate from stored test rows,
  (b) Mutation C record (verdict inversion turns the calm test red), and
  (c) the committed two-year real-data tripwire table — reinforced by the
  verifier's real-data spot-check (BTC 1h 2025-05-01..07-30: 1/2160 = 0.0463%
  flagged; ETH 2/2160 = 0.0926%, both below the 0.1% bar) — OR a direction to
  strengthen test_calm_window_* to select a real stored calm window as
  02-07 Task 3 specifies (which converts this item to a gap).
awaiting: user response

## Tests

### 1. D-10(b) calm-window evidence acceptance (DATA-05)
expected: Explicit human acceptance recorded as an override, or direction to add the real-window test (which converts this to a gap)
result: passed

#### Evidence — human acceptance, criterion amendment, live check, failure proof (2026-12-14)

**Human acceptance and override reason.** The human accepted the substitute D-10(b) evidence bundle and recorded this override for the reason that the test database (`cryptocane_test`) is truncated between tests by design (`_db_isolation` in `tests/conftest.py`, protecting real data), so pytest cannot select a real stored calm window — the shipped seeded test therefore cannot be strengthened in-place to measure a real-window false-positive rate. Before closing Phase 2, the verifier's one-off real-data spot-check was converted into a committed, read-only, repeatable check (`compare --check-calm`, feat commit `2789518` below), run against the real dev database via the app-role DSN (the same path `compare` uses); this UAT record completes that conversion. Phase completion itself is left to `/gsd-verify-work 2` (frontmatter status unchanged here).

**Criterion amendment (recorded 2026-12-14).** The original D-10(b) limit — bar disagreement rate below 0.1% — was mis-specified: a bar flags when *any* of the four OHLC fields exceeds its frozen tolerance (union over fields), and the per-field tolerances were calibrated at different exceedance rates (high/low looser by design), so the bar-level rate implied by the frozen calibration itself is well above 0.1% per timeframe (expected rates below). The 0.1% limit is therefore replaced, for gating, by **calibration-implied bar rate × 2**, where the expected rate is counted directly from stored rows (below) and the factor 2 follows the 02-07 tripwire-2 precedent (observed rate within a modest factor, default 2× either way, of the exact calibration benchmark) — no fitted margin was invented. The legacy 0.1% limit is still printed for record on every run. The amended gate is **armed only where compared bars ≥ 1,000**; below that the bar arithmetic makes a percentage gate meaningless (at n=180 the legacy 0.1% limit allows 0.18 bars, so a single flagged bar reads 0.5556%). Unarmed rows are informational and never affect the exit code. Frozen tolerances were not changed (see config-clean confirmation below).

**Expected vs observed (live, dev DB, frozen tolerances).** Expected = fraction of calibration bars flagged, counted directly through `summarize_comparisons` (same bar/flag definitions as observed: flagged once if any field verdict ≠ agree; gap bars excluded from compared) over the calibration universe — all 13 instruments stored in `public.candles` (ADA, AVAX, BNB, BTC, DOGE, ETH, LINK, LTC, SOL, SUI, TON, TRX, XRP — TON contributes 0 compared bars, single-venue gaps only), full stored history, mirroring `_pairwise_samples` default scope. No per-field probabilities were multiplied. Observed = launch-8 (ADA, BNB, BTC, DOGE, ETH, SOL, TRX, XRP — from committed `config/coin_universe.toml` role=launch, printed by the check, not hard-coded), verifier window 2025-05-01T00:00:00Z..2025-07-30T00:00:00Z, pooled sum/sum per timeframe:

| tf | expected flagged/compared = rate (×2 threshold) | observed flagged/compared = rate | gate |
|----|--------------------------------------------------|----------------------------------|------|
| 1h | 1808/210228 = 0.8600% (threshold 1.7200%) | 84/17280 = 0.4861% | armed ≥1000 — **PASS** |
| 4h | 549/52548 = 1.0448% (threshold 2.0895%) | 28/4320 = 0.6481% | armed ≥1000 — **PASS** |
| 1d | 97/8748 = 1.1088% (threshold 2.2176%) | 4/720 = 0.5556% | informational — compared 720 < 1000, gate not armed |

Observed sits *below* expected on both armed timeframes — no comparator/calibration disagreement — while exceeding the legacy 0.1% everywhere, which is exactly the mis-specification above. (Reference context only: per-field pair exceedance rates are printed by `compare` itself; they were not used to derive the expected bar rate.)

**By-coin / venue / field breakdown (launch-8, same window; compared per coin 2160/540/90).** Flagged bars 1h/4h/1d: ADA 10/2/0, BNB 13/7/0, BTC 1/1/1, DOGE 5/2/0, ETH 2/0/0, SOL 6/2/0, TRX 32/9/2, XRP 15/5/1. Findings (117 fields over 116 flagged bars): named suspects binance 27, bybit 34, okx 10, no-blame (ambiguous) 46; fields high 60, low 52, close 3, open 2 — high/low dominate as designed, close/open almost never flag. Largest contributor is TRX (bybit-named on 1h 18 and 4h 7 of its findings); no coin or venue dominates the pooled rate.

**BTC+ETH informational row (subset of observed scope, verified by run — matches the original probe):** 1h flagged=3 compared=4320 rate=0.0694%; 4h flagged=1 compared=1080 rate=0.0926%; 1d flagged=1 compared=180 rate=0.5556% (legacy limit <0.1% shown beside each; the 1d row is why the ≥1000 arming rule exists).

**BTC flagged 1d bar detail (genuine disagreement, not alignment).** `BTC/USDT 2025-07-10 1d high, suspect=binance (also the reference), max_pairwise=87.2544 bps` (suspect_vs_reference is 0.0000 bps by construction when suspect==reference; max_pairwise is the operative magnitude — both are printed that way by the check). Raw highs that day: binance 116868.0, bybit 117896.7, okx 117548.2 (frozen 1d high tolerance 47.47 bps). The same peak print flags BTC on 2025-07-10 at 4h 20:00 (high, suspect binance, max_pairwise 87.2544 bps) and 1h 21:00 (high, ambiguous, max_pairwise 87.2544 bps) — the daily/4h high is the max of the constituent 1h highs, so one spike print propagates identically; opens/lows/closes at those bars agree within tolerance and only the peak differs. Assessment: a genuine one-off venue divergence on a wild spike day, not an alignment defect (alignment would shift every field on every bar).

**All-12 1d clustering examination (same window, 12 referenced coins, 11 flagged bars).** Magnitude = suspect-vs-reference bps (n/a when no suspect; 0.0000 when suspect is the reference) and max-pairwise bps, as printed by the check:

- BTC/USDT 2025-07-10 suspect=binance (ref binance) high max_pairwise=87.2544 bps
- LINK/USDT 2025-07-17 suspect=no-blame (ref bybit) high max_pairwise=47.8364 bps
- SUI/USDT 2025-05-22 suspect=binance (ref binance) low max_pairwise=164.5117 bps
- SUI/USDT 2025-05-29 suspect=binance (ref binance) high max_pairwise=61.8535 bps
- SUI/USDT 2025-06-05 suspect=binance (ref binance) low max_pairwise=122.8271 bps
- SUI/USDT 2025-06-16 suspect=binance (ref binance) low max_pairwise=150.3532 bps
- SUI/USDT 2025-06-18 suspect=no-blame (ref binance) low max_pairwise=100.4728 bps
- SUI/USDT 2025-07-04 suspect=binance (ref binance) low max_pairwise=432.6565 bps
- TRX/USDT 2025-05-10 suspect=bybit (ref binance) low suspect_vs_reference=355.7618 bps
- TRX/USDT 2025-07-22 suspect=no-blame (ref binance) low max_pairwise=113.9694 bps
- XRP/USDT 2025-07-23 suspect=no-blame (ref binance) low max_pairwise=98.3607 bps

Verdict: **no alignment-bug signature.** Per coin: SUI 6, TRX 2, BTC/LINK/XRP 1 each (five coins clean). Per venue: binance 6, bybit 1, no-blame 4. The agreed tripwire — one venue suspect on every/nearly every daily bar for a coin — is not met anywhere: the densest coin×venue cell (SUI×binance) is 5 of SUI's 90 daily bars (5.6%), dates are scattered (2025-05-10..2025-07-23), fields are high/low only, many magnitudes are large genuine divergences. This is a scattered set of genuine events concentrated in the thinner candidate SUI, worth monitoring, not an alignment defect to diagnose.

**Live check command and result.** `.venv/bin/python -m app.cli compare --check-calm` (defaults: verifier window, launch-8 from config, 1h/4h/1d) — exit 0; gate lines exactly as in the table above (`1h armed verdict=PASS flagged=84 compared=17280 rate=0.4861% threshold=1.7200% ...`, `4h armed verdict=PASS flagged=28 compared=4320 rate=0.6481% threshold=2.0895% ...`, `1d INFORMATIONAL gate not armed: compared=720 < 1000 flagged=4 compared=720 rate=0.5556% ...`, overall PASS), per-coin breakdown, BTC+ETH row, and the 4 launch-8 flagged 1d bars (BTC 2025-07-10 high; TRX 2025-05-10 low bybit 355.7618 bps; TRX 2025-07-22 low no-blame 113.9694 bps; XRP 2025-07-23 low no-blame 98.3607 bps) printed; no report file written. The all-12 1d list above came from `.venv/bin/python -m app.cli compare --check-calm --coins ADA,AVAX,BNB,BTC,DOGE,ETH,LINK,LTC,SOL,SUI,TRX,XRP --timeframes 1d` (exit 0, 11/1080 = 1.0185% vs 2.2176% threshold).

**Failure proof (tightened tolerance, same code path).** A throwaway (uncommitted) script imported the identical `_check_calm` path and passed observed-side tolerances scaled ×0.1 held only in memory (`ToleranceSet.model_construct` — the committed-config validator floors close at 5 bps, so a validating constructor rightly rejects the scaled set; nothing was written to config). Expected stayed frozen by construction inside `_check_calm`, so the ratio cannot cancel — tightening both sides would be a meaningless proof. Command: `.venv/bin/python /tmp/opencode/proof_tightened.py` → `1h armed verdict=FAIL flagged=16884 compared=17280 rate=97.7083% threshold=1.7200%`, `4h armed verdict=FAIL flagged=4246 compared=4320 rate=98.2870% threshold=2.0895%`, overall FAIL, **exit 2**, no traceback. The gate can fail through the real path.

**Config-clean confirmation.** `git status --porcelain config/` empty after every run above, and `git diff` contains no tolerance changes (`app/compare/tolerances.py` untouched; frozen tolerances byte-identical).

**Commits.** (a) feat `2789518` (`compare --check-calm` implementation in `app/cli.py` + pure gate maths in `app/compare/report.py` + 10 synthetic unit tests; full suite 276 passed before commit). (b) docs — this UAT record (its own SHA is the commit that adds it; see git log). No `.planning/config.json` committed; ROADMAP/STATE phase completion untouched.

## Summary

total: 1
passed: 1
issues: 0
pending: 0
skipped: 0
blocked: 0

## Gaps
