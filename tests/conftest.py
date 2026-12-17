"""pytest fixtures for the guard suite.

Every database test runs only against the separate ``cryptocane_test`` database,
reached through the ``TEST_*`` DSNs. Two safety layers protect the dev
``cryptocane`` database (T-01-13):

1. Before Alembic runs, ``test_dsns`` parses every TEST DSN and aborts unless its
   database name is exactly ``cryptocane_test``. This ordering matters — a wrong
   DSN must never migrate the dev database before the post-connect check runs.
2. Every connection re-asserts ``SELECT current_database() = 'cryptocane_test'``
   before any TRUNCATE or write.

The session fixture migrates the *test* database to head, so the test schema is
owned by the harness, not by whatever state the dev database happens to be in.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy.engine import make_url

from app.config import get_settings

TEST_DB_NAME = "cryptocane_test"
REPO_ROOT = Path(__file__).resolve().parents[1]


def _asyncpg_dsn(dsn: str) -> str:
    """Strip SQLAlchemy's ``+asyncpg`` dialect so asyncpg accepts the DSN."""
    return dsn.replace("postgresql+asyncpg://", "postgresql://", 1)


def _database_name(dsn: str) -> str | None:
    return make_url(dsn).database


@pytest.fixture(scope="session")
def test_dsns() -> dict[str, str]:
    """Validate the TEST_* DSNs and return them; abort loudly if misconfigured."""
    settings = get_settings()
    dsns: dict[str, str | None] = {
        "owner": settings.test_database_url,
        "ingest": settings.test_ingest_database_url,
        "app": settings.test_app_database_url,
    }
    missing = [name for name, dsn in dsns.items() if not dsn]
    if missing:
        pytest.exit(
            f"missing TEST_* DSN(s) {missing}; set them in .env (see .env.example) — "
            "the suite requires the cryptocane_test database",
            returncode=1,
        )
    for name, dsn in dsns.items():
        db = _database_name(dsn)  # type: ignore[arg-type]
        if db != TEST_DB_NAME:
            pytest.exit(
                f"refusing to run: TEST_{name.upper()}_DATABASE_URL names database "
                f"{db!r}, expected {TEST_DB_NAME!r}",
                returncode=1,
            )
    return dsns  # type: ignore[return-value]


@pytest.fixture(scope="session")
def _migrated_test_db(test_dsns: dict[str, str]) -> None:
    """Run ``alembic upgrade head`` against the TEST database, never the dev one.

    ``DATABASE_URL`` is overridden in the child env; pydantic-settings gives env
    vars priority over ``.env``, so ``alembic/env.py`` migrates the test DB.
    """
    env = dict(os.environ)
    env["DATABASE_URL"] = test_dsns["owner"]
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        check=True,
        cwd=REPO_ROOT,
        env=env,
    )


async def _connect_checked(dsn: str) -> asyncpg.Connection:
    """Connect and assert we landed on ``cryptocane_test`` before returning."""
    conn = await asyncpg.connect(_asyncpg_dsn(dsn))
    current = await conn.fetchval("SELECT current_database()")
    if current != TEST_DB_NAME:
        await conn.close()
        pytest.exit(
            f"refusing to run: connected to {current!r}, expected {TEST_DB_NAME!r}",
            returncode=1,
        )
    return conn


@pytest_asyncio.fixture(autouse=True)
async def _db_isolation(request: pytest.FixtureRequest):
    """TRUNCATE candles + Phase 3 state tables as owner before each db test."""
    if request.node.get_closest_marker("db") is None:
        yield
        return
    # Resolve lazily so a unit-only run never migrates or connects.
    request.getfixturevalue("_migrated_test_db")
    dsns = request.getfixturevalue("test_dsns")
    conn = await _connect_checked(dsns["owner"])
    try:
        await conn.execute(
            "TRUNCATE public.candles, public.stream_state, public.alert_state, "
            "public.repair_log, public.headlines"
        )
        yield
    finally:
        await conn.close()


@pytest_asyncio.fixture
async def owner_conn(test_dsns: dict[str, str], _migrated_test_db: None):
    """Owner-role connection to the test DB (DDL/cleanup)."""
    conn = await _connect_checked(test_dsns["owner"])
    try:
        yield conn
    finally:
        await conn.close()


@pytest_asyncio.fixture
async def ingest_conn(test_dsns: dict[str, str], _migrated_test_db: None):
    """Real ingestion-role connection (EXECUTE upsert_closed only)."""
    conn = await _connect_checked(test_dsns["ingest"])
    try:
        yield conn
    finally:
        await conn.close()


@pytest_asyncio.fixture
async def app_conn(test_dsns: dict[str, str], _migrated_test_db: None):
    """App-role connection (SELECT only)."""
    conn = await _connect_checked(test_dsns["app"])
    try:
        yield conn
    finally:
        await conn.close()
