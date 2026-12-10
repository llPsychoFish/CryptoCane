"""Pure candle pagination planner (Pitfall 2: off-by-one at page boundaries).

Exchanges interpret the ``since`` argument differently — Binance includes the
bar containing ``startTime``, Bybit rounds ``start`` up to the interval, OKX
needs ``before = since - 1`` — and ccxt hides that translation. The one rule
this module enforces is: advance to the *next interval boundary*,
``last_open_ms + tf_ms``. Advancing by ``last_open_ms + 1`` re-fetches the
boundary bar forever (or, against venues that round, skips one bar per page —
roughly 18 gaps across a two-year 1h pair).

Nothing here touches ccxt, the database, or the wall clock, so the arithmetic
is unit-testable without a network.
"""
from __future__ import annotations


def plan_next(since_ms: int, tf_ms: int, page_size: int, now_ms: int) -> tuple[int, int]:
    """Return ``(since_ms, limit)`` for the next page, clamped to ``now_ms``.

    ``limit`` is capped so one page never asks for bars past ``now_ms``
    (``since_ms + limit * tf_ms <= now_ms``). ``limit == 0`` means the window is
    already exhausted — the caller must stop rather than fetch again.
    """
    if tf_ms <= 0:
        raise ValueError(f"tf_ms must be positive, got {tf_ms!r}")
    if page_size <= 0:
        raise ValueError(f"page_size must be positive, got {page_size!r}")
    remaining = (now_ms - since_ms) // tf_ms
    if remaining <= 0:
        return since_ms, 0
    return since_ms, min(page_size, remaining)


def advance(last_open_ms: int, tf_ms: int) -> int:
    """Next ``since``: exactly one interval past the last bar — never ``+1``."""
    return int(last_open_ms) + int(tf_ms)


def is_done(page_len: int, page_size: int) -> bool:
    """A short or empty page is the last one (Pitfall 4: trust the real page size).

    A venue may silently clamp ``limit`` (OKX caps at 300, Bybit at 1000), so
    the loop must terminate on the *returned* length, not the requested one.
    """
    return page_len == 0 or page_len < page_size
