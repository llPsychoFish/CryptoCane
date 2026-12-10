# Deferred Items — Phase 2

Out-of-scope discoveries logged during execution (not fixed here).

| Item | File | Discovered | Why deferred |
|---|---|---|---|
| `test_no_credential_values_in_tracked_files` fails: `git grep` matches `PASSWORD=${..._PW}` assignment lines in `scripts/init-env.sh` (added with quick task 261209-g8u). | `scripts/init-env.sh`, `tests/unit/test_secrets.py` | 2026-12-10 (plan 02-01) | **status: resolved** — commit `a2a6f8d` tightened the assignment regex to require a plausible secret token (so sed programs and `${...}` do not match) and added fixture cases; full suite 67 passed. |
