"""Time discipline (D-04, D-05, Pitfall 9).

Exchanges send epoch milliseconds; convert exactly once here, with integer math,
and always produce a timezone-aware UTC instant. Never ``epoch_ms / 1000`` —
floating division loses sub-millisecond precision at current epoch values.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

# Naive-free epoch anchor: every conversion is UTC-aware by construction.
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# Mirrors the SQL ``public.timeframe_interval`` mapping exactly (D-05). One
# mapping cannot drift if both are tested against each other.
_TIMEFRAMES: dict[str, timedelta] = {
    "1h": timedelta(hours=1),
    "4h": timedelta(hours=4),
    "1d": timedelta(days=1),
}


def to_utc(epoch_ms: int) -> datetime:
    """Convert epoch milliseconds to an aware UTC ``datetime``.

    Uses integer ``divmod`` so every millisecond is preserved:
    ``to_utc(1_759_795_200_123).microsecond == 123_000``.
    """
    sec, ms = divmod(int(epoch_ms), 1000)
    return _EPOCH + timedelta(seconds=sec, milliseconds=ms)


def timeframe_to_timedelta(timeframe: str) -> timedelta:
    """Return the bar duration for a supported timeframe (``1h``/``4h``/``1d``).

    Raises ``ValueError`` for anything else so an unknown timeframe can never be
    silently treated as a bar length (the SQL NULL-interval trap, Pitfall 1).
    """
    try:
        return _TIMEFRAMES[timeframe]
    except KeyError:
        raise ValueError(
            f"unknown timeframe {timeframe!r}; expected one of {sorted(_TIMEFRAMES)}"
        ) from None


def require_utc(dt: datetime) -> datetime:
    """Return ``dt`` as an aware UTC datetime, rejecting naive input (Pitfall 9)."""
    if dt.tzinfo is None:
        raise ValueError("datetime must be timezone-aware UTC, got a naive datetime")
    return dt.astimezone(UTC)
