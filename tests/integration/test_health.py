"""``GET /health`` proves the database, not liveness (OPS-01, T-01-09).

Three cases exercise the probe's real contract:

* engine at a dead port -> 503 ``{"db":"down"}``
* engine at a reachable database with no ``candles`` / ``upsert_closed`` -> 503
* engine at the live, migrated ``cryptocane_test`` -> 200 ``{"db":"ok"}``
"""
from __future__ import annotations

import httpx
import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import engine_for
from app.main import create_app

pytestmark = pytest.mark.db

# A port nothing listens on. Deliberately has no password segment so this file
# cannot trip the secret-pattern scan in tests/unit/test_secrets.py.
DEAD_DSN = "postgresql+asyncpg://nobody@127.0.0.1:1/nowhere"


async def _get_health(engine: AsyncEngine) -> httpx.Response:
    app = create_app(engine=engine)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get("/health")


async def test_health_dead_port_returns_503():
    engine = engine_for(DEAD_DSN)
    try:
        resp = await _get_health(engine)
    finally:
        await engine.dispose()
    assert resp.status_code == 503
    assert resp.json() == {"db": "down"}


async def test_health_missing_schema_returns_503(test_dsns, _migrated_test_db):
    # A reachable maintenance database (`postgres`) that has no public.candles
    # or public.upsert_closed — proves the probe checks the phase artifacts.
    url = make_url(test_dsns["app"]).set(database="postgres")
    engine = engine_for(url.render_as_string(hide_password=False))
    try:
        resp = await _get_health(engine)
    finally:
        await engine.dispose()
    assert resp.status_code == 503
    assert resp.json() == {"db": "down"}


async def test_health_live_db_returns_200(test_dsns, _migrated_test_db):
    engine = engine_for(test_dsns["app"])
    try:
        resp = await _get_health(engine)
    finally:
        await engine.dispose()
    assert resp.status_code == 200
    assert resp.json() == {"db": "ok"}
