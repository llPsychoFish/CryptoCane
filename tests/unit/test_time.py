"""Time discipline tests (D-04): exact epoch-ms conversion and timeframe mapping."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.domain.time import require_utc, timeframe_to_timedelta, to_utc


def test_to_utc_returns_aware_utc():
    dt = to_utc(0)
    assert dt.tzinfo is not None
    assert dt.utcoffset() == timedelta(0)


def test_to_utc_preserves_every_millisecond():
    # Integer math must keep millisecond fidelity; a float-division regression
    # (epoch_ms / 1000) would lose or round the final millisecond.
    whole = to_utc(1_759_795_200_000)
    with_ms = to_utc(1_759_795_200_123)
    assert with_ms.microsecond == 123_000
    assert with_ms - whole == timedelta(milliseconds=123)


def test_timeframe_to_timedelta_matches_contract():
    assert timeframe_to_timedelta("1h") == timedelta(hours=1)
    assert timeframe_to_timedelta("4h") == timedelta(hours=4)
    assert timeframe_to_timedelta("1d") == timedelta(days=1)


def test_unknown_timeframe_raises():
    with pytest.raises(ValueError):
        timeframe_to_timedelta("7m")


def test_require_utc_rejects_naive():
    with pytest.raises(ValueError):
        require_utc(datetime(2024, 1, 1))


def test_require_utc_converts_to_utc():
    other = datetime(2024, 1, 1, 12, 0, tzinfo=UTC)
    assert require_utc(other) == other
