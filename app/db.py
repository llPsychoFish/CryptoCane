"""Async SQLAlchemy engine/session factories.

Each accessor binds to a specific role DSN so callers cannot accidentally run
as the owner when they should run as the least-privilege runtime role.
"""
from __future__ import annotations

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import get_settings


def engine_for(dsn: str) -> AsyncEngine:
    """Build an async engine for an arbitrary DSN."""
    return create_async_engine(dsn, pool_pre_ping=True)


def sessionmaker_for(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Build a session factory bound to ``engine``."""
    return async_sessionmaker(engine, expire_on_commit=False)


def _require(dsn: str | None, var: str) -> str:
    """Return ``dsn`` or raise a clear error naming the missing env var.

    DSNs are optional in ``Settings`` so a container only needs its own role;
    a process that actually needs a DSN fails loudly here if it is absent.
    """
    if not dsn:
        raise RuntimeError(
            f"{var} is not set; this process cannot build its database engine"
        )
    return dsn


def owner_engine() -> AsyncEngine:
    """Owner role: DDL, seed and migrations only."""
    return engine_for(_require(get_settings().database_url, "DATABASE_URL"))


def ingest_engine() -> AsyncEngine:
    """Ingest role: EXECUTE on upsert_closed only (no table DML)."""
    return engine_for(
        _require(get_settings().ingest_database_url, "INGEST_DATABASE_URL")
    )


def app_engine() -> AsyncEngine:
    """App role: SELECT-only read paths (inspect CLI, /health)."""
    return engine_for(_require(get_settings().app_database_url, "APP_DATABASE_URL"))
