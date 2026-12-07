"""BarView — the pure look-ahead guard (D-05, RESEARCH §Pattern 7, T-01-05).

A ``BarView`` holds a pandas DataFrame of *closed* bars for one timeframe and
exposes ``as_of(t)``: the view of history a strategy is allowed to see at time
``t``. A bar is visible only once it has closed (``close_time <= t``); a bar
closing exactly at ``t`` is visible, a bar still open at ``t`` is not. This is a
value object — it never touches a database, so a strategy can never hold a
session and read a future bar.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from app.domain.time import require_utc, timeframe_to_timedelta


@dataclass(frozen=True)
class BarView:
    """A DataFrame of closed bars for one timeframe, ordered by ``open_time``."""

    frame: pd.DataFrame
    timeframe: str

    @classmethod
    def from_frame(cls, frame: pd.DataFrame, timeframe: str) -> BarView:
        """Build a view, asserting ``open_time`` is strictly ascending and unique.

        ``as_of`` is only correct if the frame is sorted and deduplicated, so the
        invariant is enforced at construction rather than assumed.
        """
        timeframe_to_timedelta(timeframe)  # validate the timeframe early
        if "open_time" not in frame.columns:
            raise ValueError("BarView frame must include an 'open_time' column")

        open_times = pd.to_datetime(frame["open_time"], utc=True)
        if not open_times.is_monotonic_increasing:
            raise ValueError("BarView frame must be sorted ascending by open_time")
        if bool(open_times.duplicated().any()):
            raise ValueError("BarView frame must be unique by open_time")

        return cls(frame=frame.reset_index(drop=True), timeframe=timeframe)

    def _closed_times(self) -> pd.Series:
        """Per-bar close times: ``open_time + timeframe`` (D-05)."""
        open_times = pd.to_datetime(self.frame["open_time"], utc=True)
        interval = pd.Timedelta(timeframe_to_timedelta(self.timeframe))
        return open_times + interval

    def as_of(self, t: datetime) -> pd.DataFrame:
        """Return only bars that had closed by ``t`` (inclusive at the boundary).

        A bar whose close time equals ``t`` is included (it has closed); a bar
        still open at ``t`` is excluded. Naive datetimes are rejected.
        """
        t_utc = require_utc(t)  # raises ValueError on a naive datetime
        closed = self._closed_times()
        return self.frame.loc[closed <= pd.Timestamp(t_utc)]
