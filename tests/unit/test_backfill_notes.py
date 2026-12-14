"""Exit-code contract for an incomplete backfill sweep or a dead screener.

A pair that stopped because a whole fetched page was filtered has truncated
history. It must not look like a clean run: the sweep exits non-zero and names
the pair. Likewise ``screen`` must not exit 0 when every venue failed and every
number in the table is a zero.
"""
from __future__ import annotations

from app.cli import EXIT_OK, EXIT_OTHER_ERROR, backfill_exit_code, screen_exit_code
from app.ingest.backfill import PairResult


def _pair(note: str | None) -> PairResult:
    return PairResult(
        exchange="binance",
        instrument="BTC/USDT",
        timeframe="1h",
        rows_seen=0,
        rows_written=0,
        rows_rejected=0,
        first_bar=None,
        last_bar=None,
        note=note,
    )


def test_clean_sweep_exits_zero():
    assert backfill_exit_code([_pair(None)]) == EXIT_OK
    assert backfill_exit_code([_pair("not listed")]) == EXIT_OK


def test_failed_pair_exits_nonzero():
    assert backfill_exit_code([_pair("failed: boom")]) == EXIT_OTHER_ERROR


def test_fully_filtered_page_exits_nonzero():
    note = "stopped: page 3 fully filtered (2 row(s) returned, none writable)"
    assert backfill_exit_code([_pair(note)]) == EXIT_OTHER_ERROR


def test_screen_exits_nonzero_when_no_venue_measured_anything():
    assert screen_exit_code(0) == EXIT_OTHER_ERROR
    assert screen_exit_code(1) == EXIT_OK
