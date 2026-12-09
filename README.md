# CryptoCane
Live analytics and signal for crypto trading

## Quickstart

**Prerequisites:** Docker with Docker Compose v2, and `openssl` on your `PATH`.

**Step 1 — generate a local env file:**

```bash
./scripts/init-env.sh
```

This writes `.env` from `.env.example`, filling the database role passwords with
random 32-character hex values. It refuses to run if `.env` already exists — delete
it first if you want fresh passwords.

**Step 2 — build and start the stack:**

```bash
docker compose up -d --build --wait
```

`--wait` blocks until Postgres is healthy and the one-shot `migrate` service has
finished, then until `api`, `ingest` and `jobs` become healthy. One command brings
up the schema and every service; there is no host-side `alembic upgrade head` step.

**Step 3 — verify:**

```bash
curl -s localhost:8000/health
```

Expect HTTP 200 with a body containing `{"db":"ok"}`.

**Reset:** `docker compose down -v` stops the stack and deletes the `pgdata` volume
(destroying local data) for a clean rerun. Delete `.env` too if you want new passwords.

See `scripts/README.md` for the other helper scripts.
