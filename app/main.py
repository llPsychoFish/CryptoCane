"""FastAPI application factory and the DB-backed ``GET /health`` probe.

``/health`` returns 200 ``{"db":"ok"}`` only when the database is reachable *and*
``public.candles`` + ``public.upsert_closed`` exist; otherwise 503
``{"db":"down"}``. It shares :func:`app.healthcheck.probe` with the container
healthcheck so the two cannot disagree (D-09, T-01-09).
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import app_engine
from app.healthcheck import probe


def create_app(engine: AsyncEngine | None = None) -> FastAPI:
    """Build the FastAPI app.

    ``engine`` is injectable so tests can point the probe at a dead port or a
    reachable database without the phase schema. The default uses
    :func:`app.db.app_engine` (the ``APP_DATABASE_URL`` app role, SELECT only).
    """
    application = FastAPI(title="CryptoCane API")
    probe_engine = engine if engine is not None else app_engine()

    @application.get("/health")
    async def health() -> JSONResponse:
        if await probe(probe_engine):
            return JSONResponse(status_code=200, content={"db": "ok"})
        return JSONResponse(status_code=503, content={"db": "down"})

    return application


# Uvicorn entrypoint: ``uvicorn app.main:app``.
app = create_app()
