"""Strict committed-config loaders (D-06, D-13): typo and bad-value tests.

Every test runs against ``tmp_path`` files — no database, no network. The point
of the suite is to prove the opposite of ``app.config.Settings``: a missing,
empty or malformed committed config raises :class:`ConfigError` and never returns
a silent default.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from app.configs import (
    ConfigError,
    config_fingerprint,
    load_required_configs,
)
from app.configs.reference import (
    ReferenceEntry,
    load_reference_map,
    volume_rule_winner,
)
from app.configs.thresholds import load_thresholds
from app.configs.universe import load_universe

LAUNCH = ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "TRX"]
CANDIDATES = ["LINK", "LTC", "AVAX", "SUI", "TON"]


def _entry(
    exchange: str = "binance",
    frozen_date: str = "2026-01-01",
    volume: str = "1000",
    completeness: str = "99.5",
    spread: str = "1.0",
    extra: str = "",
) -> str:
    body = (
        f'exchange = "{exchange}"\n'
        f'frozen_date = "{frozen_date}"\n'
        f'quote_volume_30d = "{volume}"\n'
        f'completeness_pct = "{completeness}"\n'
        f'spread_snapshot_bps = "{spread}"\n'
    )
    return body + (extra + "\n" if extra else "")


def _universe_text(coins: dict[str, str] | None = None) -> str:
    if coins is None:
        coins = {**{c: "launch" for c in LAUNCH}, **{c: "candidate" for c in CANDIDATES}}
    lines: list[str] = []
    for coin, role in coins.items():
        lines += [f"[coins.{coin}]", f'role = "{role}"', ""]
    return "\n".join(lines)


def _reference_text(
    coins: dict[str, str] | None = None, frozen_at: str = "2026-01-01"
) -> str:
    if coins is None:
        coins = {c: _entry() for c in LAUNCH}
    lines: list[str] = [f'frozen_at = "{frozen_at}"', ""]
    for coin, body in coins.items():
        lines += [f"[coins.{coin}]", body.rstrip(), ""]
    return "\n".join(lines)


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _ref(tmp_path: Path, text: str) -> Path:
    return _write(tmp_path, "reference_exchanges.toml", text)


def _uni(tmp_path: Path, text: str) -> Path:
    return _write(tmp_path, "coin_universe.toml", text)


# --- happy path + hash -----------------------------------------------------


def test_valid_pair_loads_with_12_char_hash(tmp_path):
    universe, uh = load_universe(_uni(tmp_path, _universe_text()))
    reference, rh = load_reference_map(_ref(tmp_path, _reference_text()))
    reference.cross_validate(universe)

    assert len(uh) == 12 and len(rh) == 12
    assert all(c in "0123456789abcdef" for c in uh + rh)


def test_hash_changes_when_one_byte_changes(tmp_path):
    _, first = load_reference_map(_ref(tmp_path, _reference_text()))
    _, second = load_reference_map(_ref(tmp_path, _reference_text() + "\n"))
    assert first != second


def test_hash_is_over_raw_bytes_not_model_serialisation(tmp_path):
    # Same model, different byte layout (extra blank line) => different hash.
    text = _reference_text()
    _, first = load_reference_map(_ref(tmp_path, text))
    _, second = load_reference_map(_ref(tmp_path, text.replace("\n\n", "\n\n\n", 1)))
    assert first != second


# --- strict schema ---------------------------------------------------------


def test_misspelled_key_raises_naming_file(tmp_path):
    text = _reference_text({c: _entry() for c in LAUNCH})
    text = text.replace('exchange = "binance"', 'exchnage = "binance"', 1)
    with pytest.raises(ConfigError) as excinfo:
        load_reference_map(_ref(tmp_path, text))
    message = str(excinfo.value)
    assert "reference_exchanges.toml" in message
    assert "exchnage" in message


def test_missing_file_raises_not_default(tmp_path):
    with pytest.raises(ConfigError):
        load_reference_map(tmp_path / "does_not_exist.toml")


def test_missing_launch_coin_entry_fails(tmp_path):
    coins = {c: _entry() for c in LAUNCH if c != "DOGE"}
    universe, _ = load_universe(_uni(tmp_path, _universe_text()))
    reference, _ = load_reference_map(_ref(tmp_path, _reference_text(coins)))
    with pytest.raises(ConfigError) as excinfo:
        reference.cross_validate(universe)
    assert "DOGE" in str(excinfo.value)


def test_reference_entry_for_unknown_coin_fails(tmp_path):
    coins = {c: _entry() for c in LAUNCH}
    coins["FAKE"] = _entry()
    universe, _ = load_universe(_uni(tmp_path, _universe_text()))
    reference, _ = load_reference_map(_ref(tmp_path, _reference_text(coins)))
    with pytest.raises(ConfigError) as excinfo:
        reference.cross_validate(universe)
    assert "FAKE" in str(excinfo.value)


def test_universe_with_missing_launch_coin_fails(tmp_path):
    coins = {**{c: "launch" for c in LAUNCH if c != "ADA"}, **{c: "candidate" for c in CANDIDATES}}
    with pytest.raises(ConfigError) as excinfo:
        load_universe(_uni(tmp_path, _universe_text(coins)))
    assert "ADA" in str(excinfo.value)


# --- per-entry value rules -------------------------------------------------


def test_completeness_below_99_fails(tmp_path):
    coins = {c: _entry() for c in LAUNCH}
    coins["BTC"] = _entry(completeness="98.9")
    with pytest.raises(ConfigError) as excinfo:
        load_reference_map(_ref(tmp_path, _reference_text(coins)))
    assert "BTC" in str(excinfo.value)


def test_completeness_exactly_99_passes(tmp_path):
    coins = {c: _entry() for c in LAUNCH}
    coins["BTC"] = _entry(completeness="99.0")
    reference, _ = load_reference_map(_ref(tmp_path, _reference_text(coins)))
    assert reference.coins["BTC"].completeness_pct == pytest.approx(99)


def test_non_positive_volume_fails(tmp_path):
    coins = {c: _entry() for c in LAUNCH}
    coins["BTC"] = _entry(volume="0")
    with pytest.raises(ConfigError):
        load_reference_map(_ref(tmp_path, _reference_text(coins)))


def test_negative_spread_fails(tmp_path):
    coins = {c: _entry() for c in LAUNCH}
    coins["BTC"] = _entry(spread="-0.1")
    with pytest.raises(ConfigError):
        load_reference_map(_ref(tmp_path, _reference_text(coins)))


def test_future_frozen_date_fails(tmp_path):
    coins = {c: _entry() for c in LAUNCH}
    coins["BTC"] = _entry(frozen_date="2999-01-01")
    with pytest.raises(ConfigError):
        load_reference_map(_ref(tmp_path, _reference_text(coins)))


def test_unknown_exchange_fails(tmp_path):
    coins = {c: _entry() for c in LAUNCH}
    coins["BTC"] = _entry(exchange="kraken")
    with pytest.raises(ConfigError):
        load_reference_map(_ref(tmp_path, _reference_text(coins)))


# --- override rule ---------------------------------------------------------


def test_override_without_reason_fails(tmp_path):
    coins = {c: _entry() for c in LAUNCH}
    coins["BTC"] = _entry(
        exchange="bybit",
        extra='volume_rule_exchange = "binance"',
    )
    with pytest.raises(ConfigError) as excinfo:
        load_reference_map(_ref(tmp_path, _reference_text(coins)))
    assert "BTC" in str(excinfo.value)


def test_override_with_reason_passes(tmp_path):
    coins = {c: _entry() for c in LAUNCH}
    coins["BTC"] = _entry(
        exchange="bybit",
        extra=(
            'volume_rule_exchange = "binance"\n'
            'override_reason = "manual: only venue with full 2y"'
        ),
    )
    reference, _ = load_reference_map(_ref(tmp_path, _reference_text(coins)))
    assert reference.coins["BTC"].exchange == "bybit"
    assert reference.coins["BTC"].override_reason


def test_matching_volume_rule_needs_no_reason(tmp_path):
    coins = {c: _entry() for c in LAUNCH}
    coins["BTC"] = _entry(exchange="binance", extra='volume_rule_exchange = "binance"')
    reference, _ = load_reference_map(_ref(tmp_path, _reference_text(coins)))
    assert reference.coins["BTC"].override_reason is None


# --- volume_rule_winner helper --------------------------------------------


def _candidate(exchange: str, volume: str, spread: str = "1.0") -> ReferenceEntry:
    return ReferenceEntry(
        exchange=exchange,
        frozen_date=date(2026, 1, 1),
        quote_volume_30d=volume,
        completeness_pct="99.5",
        spread_snapshot_bps=spread,
    )


def test_volume_rule_winner_picks_highest_volume():
    entries = {
        "AAA@binance": _candidate("binance", "100"),
        "AAA@bybit": _candidate("bybit", "200"),
        "AAA@okx": _candidate("okx", "150"),
    }
    assert volume_rule_winner(entries) == {"AAA": "bybit"}


def test_volume_rule_winner_tie_breaks_on_spread_then_order():
    # Equal volume: lower spread wins.
    entries = {
        "AAA@okx": _candidate("okx", "100", spread="2.0"),
        "AAA@binance": _candidate("binance", "100", spread="0.5"),
    }
    assert volume_rule_winner(entries) == {"AAA": "binance"}
    # Equal volume and spread: stable binance,bybit,okx order.
    entries = {
        "AAA@okx": _candidate("okx", "100", spread="1.0"),
        "AAA@bybit": _candidate("bybit", "100", spread="1.0"),
    }
    assert volume_rule_winner(entries) == {"AAA": "bybit"}


# --- screening thresholds (D-09, D-11) ------------------------------------


def _tolerance(close="5", open_="5", high="10", low="10") -> str:
    return (
        f'close = "{close}"\n'
        f'open = "{open_}"\n'
        f'high = "{high}"\n'
        f'low = "{low}"\n'
    )


def _thresholds_text(
    tolerances: dict[str, str] | None = None,
    overrides: dict[str, str] | None = None,
    drop: tuple[str, ...] = (),
) -> str:
    if tolerances is None:
        tolerances = {tf: _tolerance() for tf in ("1h", "4h", "1d")}
    fields: dict[str, str] = {
        "calibrated_at": '"2026-01-01"',
        "git_sha": '"abcdef1"',
        "completeness_min_pct": '"99"',
        "history_min_days": "365",
        "volume_floor_usdt": '"1000000"',
        "spread_cap_bps": '"10"',
    }
    if overrides:
        fields.update(overrides)
    for key in drop:
        fields.pop(key, None)

    lines: list[str] = [f"{key} = {value}" for key, value in fields.items()]
    lines.append("")
    for tf, body in tolerances.items():
        lines += [f'[tolerances."{tf}"]', body.rstrip(), ""]
    return "\n".join(lines)


def _thr(tmp_path: Path, text: str) -> Path:
    return _write(tmp_path, "screening_thresholds.toml", text)


def test_valid_thresholds_load_with_hash(tmp_path):
    thresholds, digest = load_thresholds(_thr(tmp_path, _thresholds_text()))
    assert len(digest) == 12
    assert set(thresholds.tolerances) == {"1h", "4h", "1d"}
    assert thresholds.history_min_days == 365


def test_thresholds_completeness_below_99_fails(tmp_path):
    text = _thresholds_text(overrides={"completeness_min_pct": '"98"'})
    with pytest.raises(ConfigError):
        load_thresholds(_thr(tmp_path, text))


def test_history_below_365_fails(tmp_path):
    text = _thresholds_text(overrides={"history_min_days": "364"})
    with pytest.raises(ConfigError):
        load_thresholds(_thr(tmp_path, text))


def test_missing_timeframe_tolerance_fails(tmp_path):
    tolerances = {"1h": _tolerance(), "1d": _tolerance()}
    text = _thresholds_text(tolerances=tolerances)
    with pytest.raises(ConfigError) as excinfo:
        load_thresholds(_thr(tmp_path, text))
    assert "4h" in str(excinfo.value)


def test_close_tolerance_below_floor_fails(tmp_path):
    tolerances = {"1h": _tolerance(), "4h": _tolerance(), "1d": _tolerance(close="4")}
    with pytest.raises(ConfigError) as excinfo:
        load_thresholds(_thr(tmp_path, _thresholds_text(tolerances=tolerances)))
    assert "1d" in str(excinfo.value)


def test_zero_close_tolerance_fails(tmp_path):
    tolerances = {"1h": _tolerance(close="0"), "4h": _tolerance(), "1d": _tolerance()}
    with pytest.raises(ConfigError):
        load_thresholds(_thr(tmp_path, _thresholds_text(tolerances=tolerances)))


def test_high_below_close_fails(tmp_path):
    tolerances = {
        "1h": _tolerance(close="8", high="5"),
        "4h": _tolerance(),
        "1d": _tolerance(),
    }
    with pytest.raises(ConfigError):
        load_thresholds(_thr(tmp_path, _thresholds_text(tolerances=tolerances)))


def test_missing_calibrated_at_fails(tmp_path):
    text = _thresholds_text(drop=("calibrated_at",))
    with pytest.raises(ConfigError):
        load_thresholds(_thr(tmp_path, text))


def test_short_git_sha_fails(tmp_path):
    text = _thresholds_text(overrides={"git_sha": '"abc"'})
    with pytest.raises(ConfigError):
        load_thresholds(_thr(tmp_path, text))


def test_non_positive_volume_floor_fails(tmp_path):
    text = _thresholds_text(overrides={"volume_floor_usdt": '"0"'})
    with pytest.raises(ConfigError):
        load_thresholds(_thr(tmp_path, text))


def test_negative_spread_cap_fails(tmp_path):
    text = _thresholds_text(overrides={"spread_cap_bps": '"-1"'})
    with pytest.raises(ConfigError):
        load_thresholds(_thr(tmp_path, text))


def test_missing_thresholds_file_raises(tmp_path):
    with pytest.raises(ConfigError):
        load_thresholds(tmp_path / "nope.toml")


# --- startup facade (load_required_configs + fingerprint) -----------------


def _bundle_paths(
    tmp_path: Path,
    *,
    reference_coins: dict[str, str] | None = None,
    universe_coins: dict[str, str] | None = None,
) -> dict[str, Path]:
    return {
        "reference_path": _ref(tmp_path, _reference_text(reference_coins)),
        "universe_path": _uni(tmp_path, _universe_text(universe_coins)),
        "thresholds_path": _thr(tmp_path, _thresholds_text()),
    }


def test_load_required_configs_returns_all_models_and_hashes(tmp_path):
    loaded = load_required_configs(**_bundle_paths(tmp_path))
    for digest in (loaded.reference_hash, loaded.universe_hash, loaded.thresholds_hash):
        assert len(digest) == 12
    assert set(loaded.reference.coins) >= {"BTC", "ETH"}


def test_config_fingerprint_contains_all_three_hashes(tmp_path):
    loaded = load_required_configs(**_bundle_paths(tmp_path))
    fingerprint = config_fingerprint(loaded)
    assert loaded.reference_hash in fingerprint
    assert loaded.universe_hash in fingerprint
    assert loaded.thresholds_hash in fingerprint
    assert fingerprint.count("=") == 3


def test_facade_rejects_missing_launch_coin(tmp_path):
    weird = {c: _entry() for c in LAUNCH if c != "SOL"}
    paths = _bundle_paths(tmp_path, reference_coins=weird)
    with pytest.raises(ConfigError) as excinfo:
        load_required_configs(**paths)
    assert "SOL" in str(excinfo.value)


def test_facade_rejects_unknown_reference_coin(tmp_path):
    coins = {c: _entry() for c in LAUNCH}
    coins["GHOST"] = _entry()
    paths = _bundle_paths(tmp_path, reference_coins=coins)
    with pytest.raises(ConfigError) as excinfo:
        load_required_configs(**paths)
    assert "GHOST" in str(excinfo.value)


def test_facade_rejects_missing_reference_file(tmp_path):
    paths = _bundle_paths(tmp_path)
    paths["reference_path"] = tmp_path / "absent.toml"
    with pytest.raises(ConfigError):
        load_required_configs(**paths)
