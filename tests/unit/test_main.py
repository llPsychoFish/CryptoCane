"""``app.main`` must import and build without ``APP_DATABASE_URL`` (WR-01).

The documented no-database run ``pytest -m "not db"`` imports every test module
at collection time, including the health tests that import ``app.main``. Building
the app must therefore not touch ``APP_DATABASE_URL``: the default engine is
resolved lazily on the first request, never at import or factory time.
"""
from __future__ import annotations

from app import main as main_module


def test_module_import_builds_app_without_a_dsn():
    # Importing the module already built the module-level ``app``; a missing DSN
    # would have raised ``RuntimeError`` at import before the WR-01 fix.
    assert main_module.app.title == "CryptoCane API"


def test_create_app_defers_engine_until_first_request(monkeypatch):
    def _boom() -> None:
        raise AssertionError("create_app built the engine eagerly")

    # ``_resolve_engine`` reads the module-global ``app_engine`` at call time, so
    # patching it here would make an eager build fail. Constructing the app must
    # not call it.
    monkeypatch.setattr(main_module, "app_engine", _boom)
    application = main_module.create_app()
    assert application.title == "CryptoCane API"
