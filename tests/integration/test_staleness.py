"""The staleness rule against real stored rows (plan 02-06, D-11).

A coin whose reference venue has stopped printing daily bars must fail
``fresh<=3d`` even when its venue count and book look healthy — TON is the
motivating case (delisted 2026-06-30 after the rename to GRAM, still in
Binance's market list). This test seeds one closed daily bar per coin into
``cryptocane_test`` and runs the *real* rule over the committed ``Thresholds``:

* TON's newest daily bar (2026-06-30) is 162 days before the volume window end
  (2026-12-09) and must fail;
* all eight launch coins' newest daily bar is the window end and must pass.

It is a DB test because the staleness input is read from ``public.candles``, not
constructed by hand. No network is used.
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.cli import _stale_days
from app.configs import load_required_configs
from app.configs.universe import LAUNCH_COINS
from app.screener.rules import CoinMetrics, evaluate
from app.seed import apply_seed

pytestmark = pytest.mark.db

_REPO = Path(__file__).resolve().parents[2]
_CONFIG = _REPO / "config"
_WINDOW_END = datetime(2026, 12, 9, tzinfo=UTC)
_TON_LAST_DAILY = datetime(2026, 6, 30, tzinfo=UTC)
_TON_EXPECTED_STALE_DAYS = 162

_INSERT = (
    "INSERT INTO public.candles "
    "(exchange, instrument, timeframe, open_time, open, high, low, close, volume) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)"
)


def _thresholds():
    return load_required_configs(
        reference_path=_CONFIG / "reference_exchanges.toml",
        universe_path=_CONFIG / "coin_universe.toml",
        thresholds_path=_CONFIG / "screening_thresholds.toml",
    ).thresholds


def _fresh_result(coin: str, stale_days: int | None):
    metrics = CoinMetrics(
        coin=coin,
        venues_listed=3,
        history_days=729,
        completeness_pct=Decimal("100.00"),
        quote_volume_30d=Decimal("1000000000"),
        spread_bps=Decimal("1.0000"),
        stale_days=stale_days,
    )
    return next(
        rule for rule in evaluate(metrics, _thresholds()) if rule.name == "fresh<=3d"
    )


async def test_ton_dead_series_fails_staleness_and_launch_coins_pass(
    test_dsns, owner_conn
):
    # Guarantee the instrument registry exists for the foreign keys.
    engine = create_async_engine(test_dsns["owner"])
    try:
        async with engine.begin() as conn:
            await conn.run_sync(apply_seed)
    finally:
        await engine.dispose()

    ohlc = (Decimal("100"), Decimal("100"), Decimal("100"), Decimal("100"), Decimal("1"))
    for coin in LAUNCH_COINS:
        await owner_conn.execute(
            _INSERT, "binance", f"{coin}/USDT", "1d", _WINDOW_END, *ohlc
        )
    await owner_conn.execute(
        _INSERT, "binance", "TON/USDT", "1d", _TON_LAST_DAILY, *ohlc
    )

    rows = await owner_conn.fetch(
        "SELECT instrument, max(open_time) AS last_bar "
        "FROM public.candles WHERE timeframe = '1d' GROUP BY instrument"
    )
    last_by_instrument = {row["instrument"]: row["last_bar"] for row in rows}
    assert len(last_by_instrument) == 9  # 8 launch + TON

    ton_stale = _stale_days(_WINDOW_END, last_by_instrument["TON/USDT"])
    assert ton_stale == _TON_EXPECTED_STALE_DAYS
    ton_rule = _fresh_result("TON", ton_stale)
    assert ton_rule.passed is False
    assert ton_rule.actual == _TON_EXPECTED_STALE_DAYS
    assert ton_rule.limit == 3

    for coin in sorted(LAUNCH_COINS):
        stale = _stale_days(_WINDOW_END, last_by_instrument[f"{coin}/USDT"])
        assert stale == 0, coin
        rule = _fresh_result(coin, stale)
        assert rule.passed is True, coin
