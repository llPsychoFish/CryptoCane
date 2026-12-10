"""Strict loaders for the committed Phase 2 TOML config files (D-06, D-13).

Unlike :mod:`app.config` — whose :class:`~app.config.Settings` is *deliberately
tolerant* of missing values so a container can boot with only its own DSN — the
files here are **hard requirements**. A missing, empty or malformed file must
stop the process, never fall back to a default: a signal or a backtest computed
from a silently-emptied reference map is worse than a crash.

The loaders are **read-only**. Application code never writes to ``config/*.toml``;
those files change only by a human commit (D-06: git history is the audit log).
Each loader also returns the first 12 hex characters of the SHA-256 of the raw
file bytes, so every run can log exactly which revision of the map it used.

This package intentionally does **not** live in ``app/config.py``: merging a
hard-required map into the permissive settings singleton would make "optional"
and "must exist" indistinguishable and break ``pytest -m "not db"`` collection.
"""
from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ValidationError

__all__ = [
    "ConfigError",
    "LoadedConfigs",
    "config_fingerprint",
    "load_required_configs",
    "load_toml_model",
]


class ConfigError(Exception):
    """A committed config file is missing, malformed or semantically invalid.

    The message always names the offending file and, where applicable, the coin
    or field that failed — callers surface it verbatim (the CLI exits ``2``).
    """


def _format_validation_errors(exc: ValidationError) -> str:
    """Render pydantic errors so they name the file, coin and field."""
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err["loc"])
        parts.append(f"{loc}: {err['msg']}" if loc else err["msg"])
    return "; ".join(parts)


def load_toml_model[ModelT: BaseModel](path: Path, model: type[ModelT]) -> tuple[ModelT, str]:
    """Parse ``path`` as TOML, validate it with ``model``, return ``(model, hash)``.

    The hash is the first 12 hex chars of ``sha256`` over the **raw file bytes**
    (not a re-serialisation of the model), so editing any byte — even whitespace
    — changes the fingerprint and the run traces to the exact file used.

    Raises :class:`ConfigError` when the file is absent, is not valid UTF-8/TOML,
    or fails the model's validation (including ``extra="forbid"`` typo catches).
    There is deliberately no default/empty fallback.
    """
    path = Path(path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError as exc:
        raise ConfigError(f"{path}: required config file is missing") from exc
    except OSError as exc:  # unreadable (permissions, is-a-directory, ...)
        raise ConfigError(f"{path}: cannot read config file: {exc}") from exc

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ConfigError(f"{path}: config file is not valid UTF-8: {exc}") from exc

    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: invalid TOML: {exc}") from exc

    try:
        instance = model.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"{path}: {_format_validation_errors(exc)}") from exc

    return instance, hashlib.sha256(raw).hexdigest()[:12]


# Imported last: each submodule re-imports ``ConfigError`` / ``load_toml_model``
# from this package, so those names must already be bound before the imports run.
from app.configs.reference import ReferenceMap, load_reference_map  # noqa: E402
from app.configs.thresholds import Thresholds, load_thresholds  # noqa: E402
from app.configs.universe import CoinUniverse, load_universe  # noqa: E402


@dataclass(frozen=True)
class LoadedConfigs:
    """The three validated maps plus the content hash of each file."""

    reference: ReferenceMap
    universe: CoinUniverse
    thresholds: Thresholds
    reference_hash: str
    universe_hash: str
    thresholds_hash: str


def load_required_configs(
    reference_path: Path = Path("config/reference_exchanges.toml"),
    universe_path: Path = Path("config/coin_universe.toml"),
    thresholds_path: Path = Path("config/screening_thresholds.toml"),
) -> LoadedConfigs:
    """Load, validate and cross-check all committed config; fail fast on any error.

    This is the single entry point the API, workers and CLI call so "the app
    refuses to boot on a bad config" is one code path (D-06/D-13). Nothing is
    cached here — a caller may cache the result for its process lifetime.

    Raises :class:`ConfigError` if any file is missing/malformed, if a launch
    coin lacks a reference entry, or an entry names a coin absent from the
    universe.
    """
    reference, reference_hash = load_reference_map(reference_path)
    universe, universe_hash = load_universe(universe_path)
    thresholds, thresholds_hash = load_thresholds(thresholds_path)

    reference.cross_validate(universe)

    return LoadedConfigs(
        reference=reference,
        universe=universe,
        thresholds=thresholds,
        reference_hash=reference_hash,
        universe_hash=universe_hash,
        thresholds_hash=thresholds_hash,
    )


def config_fingerprint(loaded: LoadedConfigs) -> str:
    """One-line banner of the three file hashes for the run log (D-06)."""
    return (
        f"reference={loaded.reference_hash} "
        f"universe={loaded.universe_hash} "
        f"thresholds={loaded.thresholds_hash}"
    )
