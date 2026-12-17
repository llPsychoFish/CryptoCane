You are a senior reviewer for a Python + PostgreSQL project. I'm giving you the repo (Phases 1-2 of 8). I want a skeptical review of whether the code actually implements the design below. Don't praise. Don't assume anything works because a test or doc says so. If you can't see a file or can't verify something, say "UNKNOWN" and name the file you'd need. If you can run code, run the test suite and report the result.

RULES FOR THIS REVIEW
- Read-only. Do not change any code, run migrations, or run backfills.
- Never open or read a .env file (it holds real passwords). Only .env.example is allowed.
- Write your findings to .planning/reviews/external-phase-1-2.md.

For every item, answer PASS, FAIL or UNKNOWN, with file:line evidence and one sentence of reasoning. Then, for any PASS that rests on a test, say whether that test could actually fail if the code were wrong (would it go red if the behavior were broken?).

DESIGN: A crypto analytics system that stores exchange candles (Binance, Bybit, OKX) in Postgres. The key rule is that only one function, upsert_closed, may write candles, and it must reject unclosed candles.

PHASE 1 CHECKS
1. Three separate DB roles exist: owner (migrations), ingest, app. The ingest and app roles do not own the candles table or the function and are not used for migrations.
2. The ingest role has NO INSERT, UPDATE, DELETE or TRUNCATE on candles, and only EXECUTE on upsert_closed. The app role is read-only.
3. EXECUTE on upsert_closed is revoked from PUBLIC. The function is SECURITY DEFINER with a fixed search_path, and its owner is not a superuser. Future tables do not accidentally grant write access (check ALTER DEFAULT PRIVILEGES).
4. upsert_closed rejects: unclosed candles, an open_time not aligned to the timeframe (1h on the hour, 4h on 4-hour boundaries, 1d at 00:00 UTC), unknown timeframes, NULL arguments, and bad OHLC values. A bar closing exactly at the current time counts as closed.
5. ON CONFLICT DO NOTHING never overwrites a stored candle, and a mismatching duplicate raises a warning.
6. All prices, fees and volumes use NUMERIC / Decimal, built with Decimal(str(x)), never float. Epoch-ms to timestamp conversion uses integer math. All timestamps are timestamptz in UTC.
7. Tests run against a real Postgres, as the real ingest role, in a separate test database, and abort BEFORE running migrations if the database name is wrong.
8. /health returns 503 when Postgres is unreachable AND when candles or upsert_closed is missing, not just a bare SELECT 1.
9. No secrets, passwords or tokens are committed. Check .gitignore, .env.example and scripts/init-env.sh.

PHASE 2 CHECKS
10. Backfill writes ONLY through upsert_closed, one row at a time. There is no COPY into candles, no staging table, no batch write function, and no new INSERT privilege.
11. Backfill behavior: it never writes the still-forming newest candle; rejected rows are counted and logged, not silently dropped (check specifically what happens when a whole fetched page is filtered out: does history silently stop?); it falls back to row-by-row when a batch is rejected; it retries only transient errors (NetworkError, RequestTimeout) with backoff; a failed pair is logged, the run continues, and the exit code is non-zero; it resumes from each pair's last stored bar, and --full forces a complete replay.
12. ccxt is pinned to an exact version.
13. A test shows OKX daily candles equal the aggregate of that day's 24 hourly candles (UTC boundary), using real or realistic data, not a mock that can't fail.
14. Reference exchange per coin: chosen by highest 30-day USDT quote volume among exchanges whose candle data is at least 99% complete, spread as tie-break; frozen in config/reference_exchanges.toml with frozen_at and volume_window_end; validated at startup, and the program refuses to start on invalid config. Nothing in the code ever edits the config files automatically.
15. Screener: six rules (history >= 365 days, completeness >= 99%, listed on >= 2 of 3 exchanges, volume floor, spread cap, data freshness). Each rejection shows the actual number against the limit. A launch coin that fails is marked "watch" and kept, never silently dropped. Reports are dated, never overwritten, and stamped with git commit and config hashes.
16. Calibration: the volume floor and spread cap use only the launch coins; tolerances come from a stated percentile rule. Check that the completeness figure used in calibration comes from the right source.
17. Cross-exchange comparator: compares open, high, low and close against the reference with per-field frozen tolerances; does NOT compare volume; uses the third exchange to name the odd one out; treats a missing bar as a gap flag, not a disagreement; no code anywhere interpolates or fills gaps.
18. The calm-window check (compare --check-calm) is read-only, repeatable, gated only where compared bars >= 1000, and exits non-zero when a gate fails. Confirm it can fail.

KNOWN FINDINGS TO CONFIRM OR REFUTE (from an internal review; tell me if each is real and how severe)
- CR-01: calibration's completeness source
- CR-02: a config override bypasses the 99% gate and then crashes validation
- CR-03: `screen` exits 0 when every venue fails
- CR-04: backfill silently truncates when a whole page is filtered

COMMIT QUESTION
Run `git show --stat 86208c7`. Did that commit fix CR-01 and CR-02? If not, are they still open in the current tree? Answer for each of CR-01 to CR-04: "fixed in 86208c7", "fixed elsewhere", or "still open", with evidence.

OUTPUT FORMAT
1. A table of items 1-18 with PASS / FAIL / UNKNOWN and file:line evidence.
2. Confirmed bugs, ranked by severity (critical = could corrupt or silently lose data, or let candles be written outside the guard), each with a minimal suggested fix.
3. Tests that cannot fail (vacuous tests), if any.
4. Anything else risky that is not on my list.
Keep it concise. Say "not enough information" rather than guessing.
