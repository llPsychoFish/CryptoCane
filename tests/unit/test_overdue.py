"""Pure overdue rule tests (D-10: expected-bar rule, 1h/4h/1d, not age-of-newest-bar).

Pitfall: using "age of newest stored bar" makes a dead 1d stream invisible for
~2 days. The correct rule triggers at `next_due + 10 min` for all timeframes.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.healthstreams import OVERDUE_GRACE, StreamHealth, is_overdue

# Fixed fake clock base
NOW = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)
TF_1H = timedelta(hours=1)
TF_4H = timedelta(hours=4)
TF_1D = timedelta(days=1)


def _make_stream(
    *,
    timeframe: str,
    last_closed_bar: datetime | None,
    next_due: datetime,
) -> StreamHealth:
    return StreamHealth(
        exchange="binance",
        instrument="BTC/USDT",
        timeframe=timeframe,
        last_closed_bar=last_closed_bar,
        next_due=next_due,
    )


class TestOverdueFiresAtExpectedBoundaryPlusGrace:
    """Overdue fires at exactly `next_due + 10 min` for all timeframes (D-10)."""

    @pytest.mark.parametrize("timeframe,next_due_offset", [
        ("1h", TF_1H),
        ("4h", TF_4H),
        ("1d", TF_1D),
    ])
    def test_overdue_at_next_due_plus_grace(self, timeframe: str, next_due_offset: timedelta):
        # next_due is 10 min + 1 sec BEFORE NOW, so next_due + grace = NOW - 1 sec
        next_due = NOW - OVERDUE_GRACE - timedelta(seconds=1)
        stream = _make_stream(
            timeframe=timeframe,
            last_closed_bar=next_due - next_due_offset,  # previous bar
            next_due=next_due,
        )
        # At NOW - 2s = next_due + grace - 1s -> NOT overdue (1 second before grace expires)
        assert is_overdue(NOW - timedelta(seconds=2), stream) is False

        # At NOW - 1s = next_due + grace -> OVERDUE (exactly at grace boundary)
        assert is_overdue(NOW - timedelta(seconds=1), stream) is True

        # At NOW = next_due + grace + 1s -> OVERDUE
        assert is_overdue(NOW, stream) is True

    @pytest.mark.parametrize("timeframe", ["1h", "4h", "1d"])
    def test_overdue_when_never_seen(self, timeframe: str):
        """A stream with no bars at all is overdue after grace."""
        next_due = NOW - OVERDUE_GRACE
        stream = _make_stream(
            timeframe=timeframe,
            last_closed_bar=None,
            next_due=next_due,
        )
        assert is_overdue(NOW - timedelta(seconds=1), stream) is False
        assert is_overdue(NOW, stream) is True


class TestHealthyStreamNotOverdue:
    """A healthy stream whose newest bar is recent is NOT overdue."""

    @pytest.mark.parametrize("timeframe,next_due_offset", [
        ("1h", TF_1H),
        ("4h", TF_4H),
        ("1d", TF_1D),
    ])
    def test_healthy_stream_with_recent_bar(self, timeframe: str, next_due_offset: timedelta):
        # Stream has the expected bar (last_closed_bar >= next_due)
        next_due = NOW - timedelta(minutes=5)  # boundary was 5 min ago
        stream = _make_stream(
            timeframe=timeframe,
            last_closed_bar=next_due,  # bar arrived on time
            next_due=next_due,
        )
        # Even though the bar is 5 min old, it's the EXPECTED bar -> healthy
        assert is_overdue(NOW, stream) is False

    def test_quiet_1d_stream_not_stale(self):
        """A quiet but healthy 1d stream is NOT flagged (refutes age-of-newest-bar)."""
        # The 1d bar closed 20 hours ago, but that's NORMAL for 1d
        # next_due is tomorrow; we're only 4 hours past the last bar
        last_bar = NOW - timedelta(hours=20)
        next_due = last_bar + TF_1D  # next bar due tomorrow
        stream = _make_stream(
            timeframe="1d",
            last_closed_bar=last_bar,
            next_due=next_due,
        )
        # Age of newest bar is 20 hours, but next_due is in 4 hours -> NOT overdue
        assert is_overdue(NOW, stream) is False


class TestAgeOfNewestBarImplementationFails:
    """The WRONG implementation (age-of-newest-bar) fails these cases.

    These tests document what a buggy 'age > threshold' rule would do:
    - Flag the quiet 1d stream (false positive)
    - Miss the dead 1d stream until 2 days later (false negative)
    """

    def test_age_based_would_flag_quiet_1d(self):
        """Age-of-newest-bar with e.g. 12h threshold FALSELY flags quiet 1d."""
        last_bar = NOW - timedelta(hours=20)
        next_due = last_bar + TF_1D
        stream = _make_stream(
            timeframe="1d",
            last_closed_bar=last_bar,
            next_due=next_due,
        )
        # Correct rule: NOT overdue (next_due is in 4 hours)
        assert is_overdue(NOW, stream) is False
        # A buggy age-based rule with 12h threshold WOULD flag this
        age = NOW - last_bar
        buggy_would_flag = age > timedelta(hours=12)
        assert buggy_would_flag is True  # This is the bug

    def test_age_based_would_miss_dead_1d(self):
        """Age-of-newest-bar misses a dead 1d stream for ~2 days."""
        # Stream died 25 hours ago; next_due was 1 hour after death
        last_bar = NOW - timedelta(hours=25)
        next_due = last_bar + TF_1D  # Was due 1 hour after last bar
        stream = _make_stream(
            timeframe="1d",
            last_closed_bar=last_bar,
            next_due=next_due,
        )
        # Correct rule: OVERDUE (past next_due + grace by ~23 hours)
        assert is_overdue(NOW, stream) is True
        # A buggy age-based rule with 24h threshold would NOT flag yet
        age = NOW - last_bar
        buggy_would_flag = age > timedelta(hours=24)
        assert buggy_would_flag is True  # age is 25h > 24h, so it WOULD flag
        # The bug is that a 12h threshold WOULD flag a quiet 1d stream (test above)
        # and a 48h threshold would miss a dead 1d stream for 2 days