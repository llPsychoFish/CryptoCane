"""FastAPI application factory and the DB-backed ``GET /health`` probe.

``/health`` returns 200 ``{"db":"ok"}`` only when the database is reachable *and*
``public.candles`` + ``public.upsert_closed`` exist; otherwise 503
``{"db":"down"}``. It shares :func:`app.healthcheck.probe` with the container
healthcheck so the two cannot disagree (D-09, T-01-09).

Boot refusal (D-06): the committed Phase 2 config is a **hard** requirement. The
lifespan calls :func:`validate_startup_config`, which propagates ``ConfigError``
so a process with a missing or cross-invalid map never starts serving. This is
deliberately inside the lifespan, never at import or factory time, so
``pytest -m "not db"`` can still import and construct the app with no config and
no DSN (``create_app(validate_config=False)``).
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import app_engine
from app.healthcheck import probe


def validate_startup_config() -> str:
    """Load the committed config and return its fingerprint, or raise ``ConfigError``.

    Used by both the API lifespan and the ingest worker so "the app refuses to
    boot on a bad config" is one code path. ``ConfigError`` is intentionally not
    caught here: the caller decides how to report it, the process never boots.
    """
    from app.configs import config_fingerprint, load_required_configs

    loaded = load_required_configs()
    return config_fingerprint(loaded)


def create_app(
    engine: AsyncEngine | None = None, validate_config: bool = True
) -> FastAPI:
    """Build the FastAPI app.

    ``engine`` is injectable so tests can point the probe at a dead port or a
    reachable database without the phase schema. The default uses
    :func:`app.db.app_engine` (the ``APP_DATABASE_URL`` app role, SELECT only),
    but it is resolved **lazily on the first request** so importing this module
    never requires a DSN — the documented no-database run ``pytest -m "not db"``
    imports this module at collection time without ``APP_DATABASE_URL`` (WR-01).
    An engine this factory creates is disposed on shutdown; an injected engine is
    owned by the caller and left untouched.

    ``validate_config=False`` skips the boot-time config check, for tests and for
    constructing an app object with no committed config present.
    """
    owns_engine = engine is None
    state: dict[str, AsyncEngine | None] = {"engine": engine}

    def _resolve_engine() -> AsyncEngine:
        if state["engine"] is None:
            state["engine"] = app_engine()
        return state["engine"]

    @asynccontextmanager
    async def lifespan(_application: FastAPI) -> AsyncIterator[None]:
        if validate_config:
            print(f"config: {validate_startup_config()}")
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
