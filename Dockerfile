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

# Application code (importable as `app` because WORKDIR is /app).
COPY app ./app

# Placeholder entrypoint; plan 01-03 replaces this with real service commands.
CMD ["python", "-c", "import app; print('cryptocane app placeholder')"]
