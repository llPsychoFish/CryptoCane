---
phase: quick
plan: 261209-g8u
subsystem: dev-tooling
tags: [bootstrap, env, scripts, docs]
status: complete
requires: []
provides:
  - scripts/init-env.sh (one-command .env bootstrap)
  - README Quickstart section
affects: [onboarding, docker-compose-up]
tech-stack:
  added: []
  patterns: [atomic-file-write-via-mktemp-mv, hex-only-secret-generation]
key-files:
  created: [scripts/init-env.sh]
  modified: [README.md]
decisions:
  - "Generate 32-char lowercase hex passwords via `openssl rand -hex 16` so DSN substitution never needs URL-encoding."
  - "Build .env at a mktemp path in the repo root and `mv` into place only after all substitutions succeed, so a partial failure cannot leave a half-filled .env that trips the overwrite guard."
  - "Refuse to overwrite an existing .env; no silent backup or truncation."
metrics:
  duration: "~10 minutes"
  completed: 2026-12-09
  tasks: 3
  commits: 2
actuals:
  tokens: 6100
  tasks: 3
  commits: 2
---

# Phase quick Plan 261209-g8u: Add scripts/init-env.sh and README quickstart Summary

One-command local bootstrap: `scripts/init-env.sh` turns `.env.example` into a
usable `.env` with four random 32-hex role passwords substituted into all six
DSNs, and the README now documents clone → healthy `/health` in three commands.

## What Was Built

### `scripts/init-env.sh` (new, mode 755)

- `#!/usr/bin/env bash` + `set -euo pipefail`.
- Resolves `ROOT_DIR` from `BASH_SOURCE`, so it works from any cwd and after the
  repo is moved or copied (verified from a nested subdirectory).
- Guards, in order: `.env.example` present; `.env` absent (refuses to overwrite,
  exit 1, message on stderr); `openssl` on PATH.
- Generates `POSTGRES_PW`, `OWNER_PW`, `INGEST_PW`, `APP_PW` independently via
  `openssl rand -hex 16` (exactly 32 lowercase hex chars, distinct).
- Copies the template to `mktemp "$ROOT_DIR/.env.tmp.XXXXXX"`, rewrites the four
  `*_PASSWORD=` lines with `sed -i` (`|` delimiter), substitutes
  `<owner-pw>`/`<ingest-pw>`/`<app-pw>` everywhere, then `mv`s into place.
  `trap ... EXIT` removes the temp file on any early failure.
- Prints only `init-env: wrote $ENV_FILE with generated role passwords.` and a
  `Next: docker compose up -d --build --wait` hint — never the password values.
- `.env.example`, `.gitignore` and `docker-compose.yml` untouched.

### `README.md`

Original title and one-line description preserved; `## Quickstart` appended with
prerequisites (Docker + Compose v2, `openssl`), the three steps
(`./scripts/init-env.sh`, `docker compose up -d --build --wait`,
`curl -s localhost:8000/health` → 200 with `{"db":"ok"}`), a `down -v` reset note,
and a pointer to `scripts/README.md`. No secret values or `.env.example` contents
duplicated.

## Verification

Task 3 proof ran in `/tmp/opencode/initenv-XXXXXX` (throwaway copy, real `.env`
never touched). All assertions passed:

| Check | Result |
|-------|--------|
| `bash -n scripts/init-env.sh`, mode 755, `openssl` present | PASS |
| First run exit 0, `.env` created | PASS |
| `^(POSTGRES\|OWNER\|INGEST\|APP)_PASSWORD=[0-9a-f]{32}$` for all four | PASS |
| Four password values distinct | PASS (4 unique) |
| No `<owner-pw>`/`<ingest-pw>`/`<app-pw>` left | PASS |
| Six DSNs match `://cryptocane_(owner\|ingest\|app):[0-9a-f]{32}@` | PASS (count = 6) |
| `DATABASE_URL` pw == `OWNER_PASSWORD`, ingest and app likewise | PASS |
| Second run exit non-zero, prints refusal, `.env` byte-identical (`cmp`) | PASS |
| `.env.example` unchanged (`cmp` against repo copy, `git diff --exit-code`) | PASS |
| No `.env.tmp.*` leftovers | PASS |
| Runs correctly from an unrelated cwd (nested subdir invocation) | PASS |

Commands used (abridged):

```bash
TMP=$(mktemp -d /tmp/opencode/initenv-XXXXXX)
mkdir -p "$TMP/scripts"
cp scripts/init-env.sh "$TMP/scripts/init-env.sh"; cp .env.example "$TMP/.env.example"
bash "$TMP/scripts/init-env.sh"                 # rc 0
grep -Eq '^OWNER_PASSWORD=[0-9a-f]{32}$' "$TMP/.env"
grep -Ec '://(cryptocane_owner|cryptocane_ingest|cryptocane_app):[0-9a-f]{32}@' "$TMP/.env"   # 6
cp "$TMP/.env" "$TMP/.env.saved"
bash "$TMP/scripts/init-env.sh"                 # rc 1, refusal message
cmp "$TMP/.env" "$TMP/.env.saved"
cmp "$TMP/.env.example" .env.example
rm -rf "$TMP"
```

## Deviations from Plan

None — plan executed as written. No bugs, blocking issues, or architectural
changes surfaced.

## Known Stubs

None.

## Commits

- `6bd7a90` `feat(quick-261209-g8u): add scripts/init-env.sh to bootstrap .env`
- `8a4dfef` `docs(quick-261209-g8u): add Quickstart section to README`

## Self-Check: PASSED

- `scripts/init-env.sh` exists, mode 755, `bash -n` clean.
- `README.md` contains `## Quickstart`, `scripts/init-env.sh`,
  `docker compose up -d --build --wait`, `localhost:8000/health`.
- `git diff --exit-code .env.example` clean.
- Both task commits present in `git log`.
