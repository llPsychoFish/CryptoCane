FROM python:3.13-slim

# Install uv from the official image.
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

# Install pinned dependencies without building the local project (copied next).
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Alembic migration tooling. Copied into the image so the one-shot `migrate`
# Compose service can run `alembic upgrade head` against a fresh database; the
# migration env imports `app`, copied below (WR-02).
COPY alembic.ini ./
COPY alembic ./alembic

# Application code (importable as `app` because WORKDIR is /app).
COPY app ./app

# Config files (frozen references, thresholds, universe)
COPY config ./config

# Default service: the HTTP API. The ingest/jobs services override the command
# with `python -m app.workers.{ingest,jobs}`; the Compose healthcheck runs
# `python -m app.healthcheck`. All three use this one image.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
