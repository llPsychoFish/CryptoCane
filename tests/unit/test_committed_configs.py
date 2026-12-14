"""The real committed config must load, cross-validate and stamp (D-06, D-13).

Unlike ``test_configs.py`` (which drives the loaders with ``tmp_path`` fixtures to
prove they reject bad input), this suite reads the **actual repo files** under
``config/``. It is the guard that the freeze is internally consistent:

* the universe is 8 launch + 4 candidates (TON retired after the first screener
  report recorded its measured rejection);
* every launch coin has exactly one reference entry and every entry names a
  universe coin;
* the thresholds equal the plan 02-05 proposal's frozen numbers, not a
  re-derivation;
* the reference file carries the 30-day volume window end as a UTC comment;
* the startup facade refuses to boot on a config error but can still be built
  with ``validate_config=False`` and no config read.

No database and no network are touched.
"""
from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from app.configs import (
    ConfigError,
    config_fingerprint,
    load_required_configs,
)
from app.configs.universe import CANDIDATE_COINS, LAUNCH_COINS
from app.main import create_app, validate_startup_config

_REPO = Path(__file__).resolve().parents[2]
_CONFIG = _REPO / "config"
_REFERENCE_PATH = _CONFIG / "reference_exchanges.toml"
_UNIVERSE_PATH = _CONFIG / "coin_universe.toml"
_THRESHOLDS_PATH = _CONFIG / "screening_thresholds.toml"

_EXPECTED_LAUNCH = {"BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "TRX"}
_EXPECTED_CANDIDATES = {"LINK", "LTC", "AVAX", "SUI"}


def _loaded():
    return load_required_configs(
        reference_path=_REFERENCE_PATH,
        universe_path=_UNIVERSE_PATH,
        thresholds_path=_THRESHOLDS_PATH,
    )


def _boom(*_args, **_kwargs):
    raise ConfigError("config/reference_exchanges.toml: required config file is missing")


# --- bundle + hashes -------------------------------------------------------


def test_committed_bundle_loads_with_three_12_char_hex_hashes():
    loaded = _loaded()
    for digest in (
        loaded.reference_hash,
        loaded.universe_hash,
        loaded.thresholds_hash,
    ):
        assert len(digest) == 12
        assert all(char in "0123456789abcdef" for char in digest)


def test_config_fingerprint_contains_all_three_hashes():
    loaded = _loaded()
    fingerprint = config_fingerprint(loaded)
    assert loaded.reference_hash in fingerprint
    assert loaded.universe_hash in fingerprint
    assert loaded.thresholds_hash in fingerprint
    assert fingerprint.count("=") == 3


# --- universe -------------------------------------------------------------


def test_universe_has_8_launch_and_4_candidates_after_ton_retirement():
    universe = _loaded().universe
    launch = {c for c, entry in universe.coins.items() if entry.role == "launch"}
    candidates = {c for c, entry in universe.coins.items() if entry.role == "candidate"}
    assert launch == _EXPECTED_LAUNCH
    assert candidates == _EXPECTED_CANDIDATES
    assert len(universe.coins) == 12
    assert "TON" not in universe.coins


def test_universe_constants_match_the_committed_file():
    universe = _loaded().universe
    launch = {c for c, entry in universe.coins.items() if entry.role == "launch"}
    candidates = {c for c, entry in universe.coins.items() if entry.role == "candidate"}
    assert launch == set(LAUNCH_COINS)
    assert candidates == set(CANDIDATE_COINS)


# --- reference map --------------------------------------------------------


def test_every_launch_coin_has_exactly_one_reference_entry():
    loaded = _loaded()
    launch = {
        c for c, entry in loaded.universe.coins.items() if entry.role == "launch"
    }
    assert set(loaded.reference.coins) >= launch


def test_every_reference_entry_names_a_universe_coin():
    loaded = _loaded()
    assert set(loaded.reference.coins) <= set(loaded.universe.coins)


def test_every_reference_entry_is_allowed_and_complete():
    for coin, entry in _loaded().reference.coins.items():
        assert entry.exchange in {"binance", "bybit", "okx"}, coin
        assert entry.completeness_pct >= Decimal("99"), coin


def test_no_override_is_in_force_at_the_freeze():
    for coin, entry in _loaded().reference.coins.items():
        assert entry.override_reason is None, coin
        assert entry.exchange == entry.volume_rule_exchange, coin


def test_ton_is_absent_from_universe_and_reference_map():
    """TON was retired after the report recorded its measured rejection.

    The stored candle series and the seeded instrument stay in place; only
    universe membership and the (already absent) reference entry are gone.
    """
    loaded = _loaded()
    assert "TON" not in loaded.universe.coins
    assert "TON" not in loaded.reference.coins


# --- thresholds equal the frozen 02-05 proposal ---------------------------


def test_thresholds_match_the_frozen_02_05_proposal():
    thresholds = _loaded().thresholds
    assert thresholds.calibrated_at == date(2026, 12, 10)
    assert thresholds.git_sha == "e66b9cc"
    assert thresholds.volume_floor_usdt == Decimal("809257563.72")
    assert thresholds.spread_cap_bps == Decimal("2.07")
    assert thresholds.completeness_min_pct == Decimal("99")
    assert thresholds.history_min_days == 365


def test_thresholds_define_all_three_timeframe_tolerance_sets():
    tolerances = _loaded().thresholds.tolerances
    assert set(tolerances) == {"1h", "4h", "1d"}
    assert (tolerances["1h"].close, tolerances["1h"].open) == (
        Decimal("20.64"),
        Decimal("20.96"),
    )
    assert (tolerances["1d"].high, tolerances["1d"].low) == (
        Decimal("47.47"),
        Decimal("94.86"),
    )


def test_calibrated_at_is_not_in_the_future_and_git_sha_is_usable():
    thresholds = _loaded().thresholds
    assert thresholds.calibrated_at <= date.today()
    assert len(thresholds.git_sha) >= 7


# --- volume window stamp --------------------------------------------------


def test_reference_file_records_a_parseable_utc_volume_window_end():
    text = _REFERENCE_PATH.read_text(encoding="utf-8")
    match = re.search(
        r"^#\s*volume_window_end\s*=\s*(\S+)\s*$", text, re.MULTILINE
    )
    assert match is not None, "reference file lost its volume_window_end comment"
    stamp = datetime.fromisoformat(match.group(1))
    assert stamp.tzinfo is not None, "volume_window_end must be timezone-aware"
    assert stamp.utcoffset() == timedelta(0), "volume_window_end must be UTC"
    assert stamp <= datetime.now(UTC), "volume_window_end is in the future"


# --- startup facade -------------------------------------------------------


def test_create_app_without_validation_builds_without_reading_config(monkeypatch):
    monkeypatch.setattr("app.configs.load_required_configs", _boom)
    app = create_app(validate_config=False)
    assert app.title == "CryptoCane API"


def test_validate_startup_config_returns_the_fingerprint():
    fingerprint = validate_startup_config()
    assert fingerprint.startswith("reference=")
    assert fingerprint.count("=") == 3


def test_validate_startup_config_propagates_config_error(monkeypatch):
    # ``validate_startup_config`` imports the loader from ``app.configs`` at call
    # time, so patching the module attribute is the loader patch.
    monkeypatch.setattr("app.configs.load_required_configs", _boom)
    with pytest.raises(ConfigError, match="required config file is missing"):
        validate_startup_config()
