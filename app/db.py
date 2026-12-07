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


def owner_engine() -> AsyncEngine:
    """Owner role: DDL, seed and migrations only."""
    return engine_for(get_settings().database_url)


def ingest_engine() -> AsyncEngine:
    """Ingest role: EXECUTE on upsert_closed only (no table DML)."""
    return engine_for(get_settings().ingest_database_url)


def app_engine() -> AsyncEngine:
    """App role: SELECT-only read paths (inspect CLI)."""
    return engine_for(get_settings().app_database_url)
