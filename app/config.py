"""Typed application settings loaded from the environment / .env.

One BaseSettings instance is the single source of DSN truth. Runtime modules
import from here; they never read os.environ for connection strings.
"""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """DSNs for the three least-privilege roles plus the isolated test DBs."""

    # Development database (owner default; Alembic + seed use this).
    database_url: str
    ingest_database_url: str
    app_database_url: str

    # Test database (separate cryptocane_test database on the same instance).
    # Optional so tooling that only needs the dev DSNs still loads.
    test_database_url: str | None = None
    test_ingest_database_url: str | None = None
    test_app_database_url: str | None = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings singleton."""
    return Settings()
