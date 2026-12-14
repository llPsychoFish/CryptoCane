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
result: [pending]

## Summary

total: 1
passed: 0
issues: 0
pending: 1
skipped: 0
blocked: 0

## Gaps
