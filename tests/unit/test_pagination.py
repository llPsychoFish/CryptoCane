"""Pure pagination planner tests (Pitfall 2: no boundary gap or repeat)."""
from __future__ import annotations

from math import ceil

import pytest

from app.ingest.paginate import advance, is_done, plan_next

TF_MS = 3_600_000
START = 1_700_000_000_000


def test_advance_is_one_full_interval():
    assert advance(START, TF_MS) == START + TF_MS


def test_advance_is_not_plus_one():
    # A `last_open_ms + 1` implementation must fail this: it re-fetches the
    # same boundary bar on every page and never terminates.
    assert advance(START, TF_MS) != START + 1
    assert advance(START, TF_MS) - START == TF_MS


def test_is_done_short_or_empty_page():
    assert is_done(500, 500) is False
    assert is_done(499, 500) is True
    assert is_done(0, 500) is True


def test_plan_next_clamps_limit_to_now():
    now = START + 2 * TF_MS
    since, limit = plan_next(START, TF_MS, 500, now)
    assert since == START
    assert limit == 2
    assert since + limit * TF_MS <= now


def test_plan_next_caps_at_page_size():
    now = START + 1000 * TF_MS
    assert plan_next(START, TF_MS, 300, now) == (START, 300)


def test_plan_next_empty_window_returns_zero_limit():
    assert plan_next(START, TF_MS, 500, START) == (START, 0)
    assert plan_next(START, TF_MS, 500, START - TF_MS) == (START, 0)


def test_plan_next_rejects_bad_arguments():
    with pytest.raises(ValueError):
        plan_next(START, 0, 500, START + TF_MS)
    with pytest.raises(ValueError):
        plan_next(START, TF_MS, 0, START + TF_MS)


def _simulate(start_ms: int, total_bars: int, page_size: int, tf_ms: int) -> list[tuple[int, int]]:
    """Drive the planner as the backfill loop does; return ``(since, limit)`` pages."""
    now_ms = start_ms + total_bars * tf_ms
    cursor = start_ms
    pages: list[tuple[int, int]] = []
    while True:
        since, limit = plan_next(cursor, tf_ms, page_size, now_ms)
        if limit == 0:
            break
        pages.append((since, limit))
        last_open = since + (limit - 1) * tf_ms
        cursor = advance(last_open, tf_ms)
        if is_done(limit, page_size):
            break
    return pages


def test_iteration_yields_contiguous_full_pages():
    total_bars = 1234
    page_size = 500
    pages = _simulate(START, total_bars, page_size, TF_MS)
    assert len(pages) == ceil(total_bars / page_size)
    assert [since for since, _ in pages] == [
        START,
        START + 500 * TF_MS,
        START + 1000 * TF_MS,
    ]
    assert [limit for _, limit in pages] == [500, 500, 234]


def test_pages_cover_every_bar_exactly_once():
    # No overlap and no skip: the concatenated pages are exactly the full range.
    total_bars = 1234
    page_size = 500
    pages = _simulate(START, total_bars, page_size, TF_MS)
    covered = [since + i * TF_MS for since, limit in pages for i in range(limit)]
    assert covered == [START + i * TF_MS for i in range(total_bars)]
