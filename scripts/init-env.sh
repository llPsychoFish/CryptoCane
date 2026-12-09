#!/usr/bin/env bash
# init-env.sh — bootstrap a local .env from .env.example.
#
# Copies .env.example to .env, fills the four password variables with random
# 32-character lowercase hex values, and substitutes them into the placeholder
# DSNs so the resulting file is immediately usable.
#
# Hex-only passwords are deliberate: they contain no symbols, so they need no
# URL-encoding inside a DSN.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

ENV_EXAMPLE="$ROOT_DIR/.env.example"
ENV_FILE="$ROOT_DIR/.env"

if [ ! -f "$ENV_EXAMPLE" ]; then
  echo "init-env: .env.example not found at $ENV_EXAMPLE" >&2
  exit 1
fi

if [ -e "$ENV_FILE" ]; then
  echo "init-env: .env already exists — refusing to overwrite. Delete it first if you want to regenerate." >&2
  exit 1
fi

if ! command -v openssl >/dev/null 2>&1; then
  echo "init-env: openssl is required to generate passwords but was not found on PATH." >&2
  exit 1
fi

POSTGRES_PW="$(openssl rand -hex 16)"
OWNER_PW="$(openssl rand -hex 16)"
INGEST_PW="$(openssl rand -hex 16)"
APP_PW="$(openssl rand -hex 16)"

# Build into a temp file so a mid-script failure never leaves a half-filled
# .env that would then trip the overwrite guard on the next run.
TMP_FILE="$(mktemp "$ROOT_DIR/.env.tmp.XXXXXX")"
cleanup() {
  rm -f "$TMP_FILE"
}
trap cleanup EXIT

cp "$ENV_EXAMPLE" "$TMP_FILE"

# Replace the whole password lines (POSTGRES_USER / POSTGRES_DB / POSTGRES_PORT
# are left as-is).
sed -i \
  -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=${POSTGRES_PW}|" \
  -e "s|^OWNER_PASSWORD=.*|OWNER_PASSWORD=${OWNER_PW}|" \
  -e "s|^INGEST_PASSWORD=.*|INGEST_PASSWORD=${INGEST_PW}|" \
  -e "s|^APP_PASSWORD=.*|APP_PASSWORD=${APP_PW}|" \
  "$TMP_FILE"

# Substitute the DSN placeholders everywhere they appear (three dev DSNs and
# three test DSNs).
sed -i \
  -e "s|<owner-pw>|${OWNER_PW}|g" \
  -e "s|<ingest-pw>|${INGEST_PW}|g" \
  -e "s|<app-pw>|${APP_PW}|g" \
  "$TMP_FILE"

mv "$TMP_FILE" "$ENV_FILE"

trap - EXIT

echo "init-env: wrote $ENV_FILE with generated role passwords."
echo "Next: docker compose up -d --build --wait"
