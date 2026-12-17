"""Typed application settings loaded from the environment / .env.

One BaseSettings instance is the single source of DSN truth. Runtime modules
import from here; they never read os.environ for connection strings.

Each DSN is optional so a single container can be started with only the role it
needs (the api/jobs services receive ``APP_DATABASE_URL``; ingest receives
``INGEST_DATABASE_URL``; only Alembic/seed receive the owner ``DATABASE_URL``).
The engine accessors in ``app.db`` raise a clear error if the DSN a process
actually needs is absent — a missing credential still fails loudly, just at the
point of use rather than at import.
"""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """DSNs for the three least-privilege roles plus the isolated test DBs."""

    # Development database (owner default; Alembic + seed use this).
    database_url: str | None = None
    ingest_database_url: str | None = None
    app_database_url: str | None = None

    # Per-service override used by ``python -m app.healthcheck`` (Compose
    # healthcheck). Falls back to ``app_database_url`` when unset.
    healthcheck_database_url: str | None = None

    # Test database (separate cryptocane_test database on the same instance).
    # Optional so tooling that only needs the dev DSNs still loads.
    test_database_url: str | None = None
    test_ingest_database_url: str | None = None
    test_app_database_url: str | None = None

    # --- Phase 3 external services (env-only; capability secrets, never logged) ---
    # Telegram bot token and owner chat id (D-13). No defaults: values live
    # only in the gitignored .env, placeholders only in .env.example.
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    # Healthchecks.io dead-man's-switch ping URL (D-14) — a capability secret.
    healthchecks_ping_url: str | None = None

    # Explicit arming switch for health alerts. A deliberate boolean, never
    # inferred from whether telegram_bot_token happens to be set: local dev
    # keeps it false; the VPS must set ALERTS_ENABLED=true.
    alerts_enabled: bool = False

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings singleton."""
    return Settings()
