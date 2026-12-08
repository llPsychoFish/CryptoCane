"""FastAPI application factory and the DB-backed ``GET /health`` probe.

``/health`` returns 200 ``{"db":"ok"}`` only when the database is reachable *and*
``public.candles`` + ``public.upsert_closed`` exist; otherwise 503
``{"db":"down"}``. It shares :func:`app.healthcheck.probe` with the container
healthcheck so the two cannot disagree (D-09, T-01-09).
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import app_engine
from app.healthcheck import probe


def create_app(engine: AsyncEngine | None = None) -> FastAPI:
    """Build the FastAPI app.

    ``engine`` is injectable so tests can point the probe at a dead port or a
    reachable database without the phase schema. The default uses
    :func:`app.db.app_engine` (the ``APP_DATABASE_URL`` app role, SELECT only),
    but it is resolved **lazily on the first request** so importing this module
    never requires a DSN — the documented no-database run ``pytest -m "not db"``
    imports this module at collection time without ``APP_DATABASE_URL`` (WR-01).
    An engine this factory creates is disposed on shutdown; an injected engine is
    owned by the caller and left untouched.
    """
    owns_engine = engine is None
    state: dict[str, AsyncEngine | None] = {"engine": engine}

    def _resolve_engine() -> AsyncEngine:
        if state["engine"] is None:
            state["engine"] = app_engine()
        return state["engine"]

    @asynccontextmanager
    async def lifespan(_application: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if owns_engine and state["engine"] is not None:
                await state["engine"].dispose()

    application = FastAPI(title="CryptoCane API", lifespan=lifespan)

    @application.get("/health")
    async def health() -> JSONResponse:
        try:
            ok = await probe(_resolve_engine())
        except RuntimeError:
            # No APP_DATABASE_URL: this process cannot reach the DB -> not ok.
            ok = False
        if ok:
            return JSONResponse(status_code=200, content={"db": "ok"})
        return JSONResponse(status_code=503, content={"db": "down"})

    return application


# Uvicorn entrypoint: ``uvicorn app.main:app``. Import-safe: no engine is built
# here, so a process without APP_DATABASE_URL can still import this module.
app = create_app()
