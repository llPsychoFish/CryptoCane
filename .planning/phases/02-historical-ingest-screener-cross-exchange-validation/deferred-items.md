# Deferred Items — Phase 2

Out-of-scope discoveries logged during execution (not fixed here).

| Item | File | Discovered | Why deferred |
|---|---|---|---|
| `test_no_credential_values_in_tracked_files` fails: `git grep` matches `PASSWORD=${..._PW}` assignment lines in `scripts/init-env.sh` (added with quick task 261209-g8u). | `scripts/init-env.sh`, `tests/unit/test_secrets.py` | 2026-12-10 (plan 02-01) | Pre-existing failure in an unrelated file; plan 02-01 touches only ingest/backfill code. The scan's assignment-pattern heuristic needs a change (e.g. skip `${...}` expansions) or the script needs rewriting, which is outside this plan's scope. |
