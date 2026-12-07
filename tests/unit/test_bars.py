"""BarView.as_of look-ahead guard tests (D-05, T-01-05)."""
from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
import pytest

from app.domain.types import BarView


def _frame(open_times: list[datetime]) -> pd.DataFrame:
    return pd.DataFrame({"open_time": open_times, "close": [1.0] * len(open_times)})


def test_bar_closing_exactly_at_t_is_included():
    open_time = datetime(2024, 1, 1, 0, 0, tzinfo=UTC)
    view = BarView.from_frame(_frame([open_time]), "1h")
    result = view.as_of(datetime(2024, 1, 1, 1, 0, tzinfo=UTC))  # close == t
    assert len(result) == 1


def test_bar_still_open_is_excluded():
    open_time = datetime(2024, 1, 1, 0, 0, tzinfo=UTC)
    view = BarView.from_frame(_frame([open_time]), "1h")
    result = view.as_of(datetime(2024, 1, 1, 0, 59, 59, tzinfo=UTC))  # close > t
    assert result.empty


def test_bar_closing_one_second_after_t_is_excluded():
    open_time = datetime(2024, 1, 1, 0, 0, tzinfo=UTC)
    view = BarView.from_frame(_frame([open_time]), "1h")
    # close is 01:00:00; one second before the close the bar must stay hidden.
    result = view.as_of(datetime(2024, 1, 1, 0, 59, 59, tzinfo=UTC))
    assert result.empty


def test_naive_t_raises():
    view = BarView.from_frame(_frame([datetime(2024, 1, 1, tzinfo=UTC)]), "1h")
    with pytest.raises(ValueError):
        view.as_of(datetime(2024, 1, 1, 1, 0))  # naive -> rejected


def test_non_ascending_frame_raises():
    times = [datetime(2024, 1, 1, 1, tzinfo=UTC), datetime(2024, 1, 1, 0, tzinfo=UTC)]
    with pytest.raises(ValueError):
        BarView.from_frame(_frame(times), "1h")


def test_duplicate_open_time_raises():
    t = datetime(2024, 1, 1, tzinfo=UTC)
    with pytest.raises(ValueError):
        BarView.from_frame(_frame([t, t]), "1h")


def test_empty_frame_returns_empty():
    view = BarView.from_frame(_frame([]), "1h")
    assert view.as_of(datetime(2024, 1, 1, tzinfo=UTC)).empty


def test_unknown_timeframe_raises_on_from_frame():
    with pytest.raises(ValueError):
        BarView.from_frame(_frame([datetime(2024, 1, 1, tzinfo=UTC)]), "7m")


def test_multiple_bars_boundary_includes_only_closed():
    times = [datetime(2024, 1, 1, 0, tzinfo=UTC), datetime(2024, 1, 1, 1, tzinfo=UTC)]
    view = BarView.from_frame(_frame(times), "1h")
    result = view.as_of(datetime(2024, 1, 1, 1, tzinfo=UTC))
    assert list(result["open_time"]) == [times[0]]
