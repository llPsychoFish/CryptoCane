"""D-10 acceptance and real-data report checks against ``cryptocane_test``.

The autouse ``_db_isolation`` fixture truncates ``candles`` before every DB test,
so each test seeds its own deterministic window through the real
``public.upsert_closed`` write gate as the ingest role. Nothing here issues a
direct candle INSERT, and no test touches the dev database.

Covered:

* the clean window produces zero findings;
* exactly one spiked ``high`` and one shifted ``close`` are flagged, at the
  injected venue and no other;
* a calm seeded window's false-positive rate is below 0.1% and is rendered from
  the computed number;
* a missing venue is a gap, never a disagreement;
* the rendered rate and calibration benchmark equal the fractions computed from
  the stored rows, so neither can be a hard-coded constant.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.cli import _pairwise_samples
from app.compare.report import (
    calibration_exceedance,
    load_comparison_rows,
    render_disagreement_report,
    summarize_comparisons,
)
from app.configs import load_required_configs
from app.seed import apply_seed

pytestmark = pytest.mark.db

_REPO = Path(__file__).resolve().parents[2]
_CONFIG = _REPO / "config"
_VENUES = ("binance", "bybit", "okx")
_T0 = datetime(2024, 1, 1, tzinfo=UTC)
_UPSERT = "SELECT public.upsert_closed($1, $2, $3, $4, $5, $6, $7, $8, $9)"


def _configs():
    return load_required_configs(
        reference_path=_CONFIG / "reference_exchanges.toml",
        universe_path=_CONFIG / "coin_universe.toml",
        thresholds_path=_CONFIG / "screening_thresholds.toml",
    )


async def _seed_registry(test_dsns) -> None:
    engine = create_async_engine(test_dsns["owner"])
    try:
        async with engine.begin() as conn:
            await conn.run_sync(apply_seed)
    finally:
        await engine.dispose()


async def _write(
    conn,
    exchange: str,
    open_time: datetime,
    *,
    o: str = "100",
    h: str = "105",
    low: str = "95",
    c: str = "100",
    instrument: str = "BTC/USDT",
    timeframe: str = "1h",
) -> None:
    await conn.execute(
        _UPSERT,
        exchange,
        instrument,
        timeframe,
        open_time,
        Decimal(o),
        Decimal(h),
        Decimal(low),
        Decimal(c),
        Decimal("1"),
    )


async def _seed_window(conn, bars: int, *, missing=None, override=None) -> None:
    for index in range(bars):
        open_time = _T0 + timedelta(hours=index)
        for venue in _VENUES:
            if missing is not None and venue == missing[0] and index == missing[1]:
                continue
            kwargs = {}
            if override is not None and venue == override[0] and index == override[1]:
                kwargs = override[2]
            await _write(conn, venue, open_time, **kwargs)


async def _read_rows(test_dsns):
    engine = create_async_engine(test_dsns["app"])
    try:
        return await load_comparison_rows(engine, "BTC/USDT", "1h")
    finally:
        await engine.dispose()


def _render(summaries, findings, calibration=None) -> str:
    configs = _configs()
    return render_disagreement_report(
        generated_at=datetime(2026, 12, 14, tzinfo=UTC).date(),
        git_sha="test123",
        fingerprint="reference=aaaaaaaaaaaa universe=bbbbbbbbbbbb thresholds=cccccccccccc",
        calibration_date=configs.thresholds.calibrated_at,
        reference_hash=configs.reference_hash,
        thresholds_hash=configs.thresholds_hash,
        summaries=summaries,
        findings=findings,
        calibration=calibration,
    )


async def test_clean_seeded_window_has_no_findings(test_dsns, ingest_conn):
    await _seed_registry(test_dsns)
    await _seed_window(ingest_conn, 4)
    configs = _configs()

    summaries, findings = summarize_comparisons(
        await _read_rows(test_dsns),
        configs.reference.coins["BTC"].exchange,
        _VENUES,
        configs.thresholds.tolerances["1h"],
    )

    assert findings == []
    assert len(summaries) == 1
    assert summaries[0].compared_bars == 4
    assert summaries[0].disagreements == 0


async def test_perturbation_flags_exactly_injected(test_dsns, ingest_conn):
    await _seed_registry(test_dsns)
    await _seed_window(ingest_conn, 4)
    configs = _configs()
    reference = configs.reference.coins["BTC"].exchange
    tolerances = configs.thresholds.tolerances["1h"]
    rows = await _read_rows(test_dsns)

    clean, clean_findings = summarize_comparisons(rows, reference, _VENUES, tolerances)
    assert clean_findings == []
    assert clean[0].disagreements == 0

    high_time = _T0 + timedelta(hours=1)
    close_time = _T0 + timedelta(hours=2)
    perturbed = [
        row._replace(high=Decimal("106.05"))
        if row.exchange == "binance" and row.open_time == high_time
        else row._replace(close=Decimal("101"))
        if row.exchange == "binance" and row.open_time == close_time
        else row
        for row in rows
    ]

    _, findings = summarize_comparisons(perturbed, reference, _VENUES, tolerances)

    assert len(findings) == 2, findings
    assert {(finding.field, finding.suspect, finding.open_time) for finding in findings} == {
        ("high", "binance", high_time),
        ("close", "binance", close_time),
    }


async def test_calm_window_false_positive_rate_below_point_one_percent(test_dsns, ingest_conn):
    await _seed_registry(test_dsns)
    await _seed_window(ingest_conn, 300)
    configs = _configs()
    summaries, findings = summarize_comparisons(
        await _read_rows(test_dsns),
        configs.reference.coins["BTC"].exchange,
        _VENUES,
        configs.thresholds.tolerances["1h"],
    )

    compared = sum(summary.compared_bars for summary in summaries)
    flagged = sum(summary.disagreements for summary in summaries)
    rate = flagged / compared

    assert findings == []
    assert compared == 300
    assert rate < 0.001
    assert f"{rate * 100:.4f}%" in _render(summaries, findings)


async def test_gap_is_not_disagreement(test_dsns, ingest_conn):
    await _seed_registry(test_dsns)
    await _seed_window(ingest_conn, 4, missing=("okx", 2))
    configs = _configs()

    summaries, findings = summarize_comparisons(
        await _read_rows(test_dsns),
        configs.reference.coins["BTC"].exchange,
        _VENUES,
        configs.thresholds.tolerances["1h"],
    )
    summary = summaries[0]
    assert summary.gaps["okx"] == 1
    assert summary.disagreements == 0
    assert findings == []

    text = _render(summaries, findings)
    gap_section = text.split("## Gaps (not disagreements)")[1]
    assert "okx" in gap_section
    assert "No disagreement was found." in text


async def test_rendered_rate_and_benchmark_are_computed_not_constant(test_dsns, ingest_conn):
    await _seed_registry(test_dsns)
    await _seed_window(ingest_conn, 10, override=("okx", 3, {"c": "101"}))
    configs = _configs()
    rows = await _read_rows(test_dsns)
    summaries, findings = summarize_comparisons(
        rows,
        configs.reference.coins["BTC"].exchange,
        _VENUES,
        configs.thresholds.tolerances["1h"],
    )

    engine = create_async_engine(test_dsns["app"])
    try:
        pairwise = await _pairwise_samples(
            engine,
            instruments=["BTC/USDT"],
            timeframes=("1h",),
            since=_T0,
            until=_T0 + timedelta(days=1),
        )
    finally:
        await engine.dispose()
    calibration = calibration_exceedance(pairwise, configs.thresholds)
    close_rate = next(
        rate for rate in calibration if rate.timeframe == "1h" and rate.field == "close"
    )
    observed = (
        summaries[0].field_pair_disagreements["close"] / summaries[0].field_pair_checks["close"]
    )

    assert close_rate.samples == 30  # 10 bars x 3 venue pairs
    assert close_rate.exceeded == 2  # binance-okx and bybit-okx
    assert close_rate.fraction == pytest.approx(observed)

    text = _render(summaries, findings, calibration)
    expected = f"{observed * 100:.4f}%"
    assert expected in text
    assert "1h" in text and "4h" in text and "1d" in text
    # A hard-coded zero would not survive: the measured rate is non-zero.
    assert expected != "0.0000%"
