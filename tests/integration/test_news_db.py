"""Headline storage integration tests against the real roles (OPS-03, D-20/D-21).

DB-backed because dedupe and the text+timestamps-only shape live in Postgres:
``public.insert_headline`` (migration 0009) is the SECURITY DEFINER writer and
``ON CONFLICT (url_hash) DO NOTHING`` is what makes a re-poll a no-op. Feeds are
parsed from the captured Bitcoin Magazine fixture (or served by an
``httpx.MockTransport`` in the poll tests) — no live network is used.

Assertions: rows land through the ingest role, re-running persists zero new
rows, the stored columns are exactly ``url_hash/url/title/published_at/
fetched_at`` and no score/sentiment/price/symbol column exists. The automatic
drop rules are proven through ``run_news_poll``: a dropped source is skipped,
and repeated 403/429 responses drop a source for later polls.
"""
from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import asyncpg
import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine

from app.ingest.news import (
    DROP_AFTER_CONSECUTIVE_BLOCKS,
    NEWS_SOURCES,
    SourceHealthTracker,
    parse_feed,
    persist_headlines,
    run_news_poll,
)

pytestmark = pytest.mark.db

FIXTURES = Path(__file__).resolve().parents[1] / "unit" / "fixtures"

EXPECTED_COLUMNS = ["url_hash", "url", "title", "published_at", "fetched_at"]
FORBIDDEN_COLUMN_HINTS = ("score", "sentiment", "price", "symbol")

FIXTURE_BY_URL = {
    "https://bitcoinmagazine.com/feed": "bitcoinmagazine_sample.xml",
}


def _fixture_headlines():
    headlines = []
    for name in FIXTURE_BY_URL.values():
        headlines.extend(parse_feed((FIXTURES / name).read_bytes()))
    return headlines


def _fixture_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        fixture = FIXTURE_BY_URL[str(request.url)]
        return httpx.Response(
            200,
            content=(FIXTURES / fixture).read_bytes(),
            headers={"Content-Type": "application/rss+xml"},
        )

    return httpx.MockTransport(handler)


@pytest_asyncio.fixture
async def ingest_engine(test_dsns: dict[str, str]):
    """Async engine bound to the ingest role on ``cryptocane_test``."""
    engine = create_async_engine(test_dsns["ingest"], pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


async def _columns(owner_conn: asyncpg.Connection) -> list[str]:
    rows = await owner_conn.fetch(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'headlines'
        ORDER BY ordinal_position
        """
    )
    return [row["column_name"] for row in rows]


async def test_headlines_table_has_no_scoring_columns(
    owner_conn: asyncpg.Connection,
):
    columns = await _columns(owner_conn)
    assert columns == EXPECTED_COLUMNS
    for column in columns:
        for forbidden in FORBIDDEN_COLUMN_HINTS:
            assert forbidden not in column


async def test_persist_headlines_inserts_and_rerun_dedupes_by_url_hash(
    ingest_engine, owner_conn: asyncpg.Connection
):
    headlines = _fixture_headlines()
    assert len(headlines) == 3

    async with ingest_engine.begin() as conn:
        inserted = await persist_headlines(conn, headlines)
    assert inserted == 3

    async with ingest_engine.begin() as conn:
        inserted_again = await persist_headlines(conn, headlines)
    assert inserted_again == 0

    total = await owner_conn.fetchval("SELECT count(*) FROM public.headlines")
    assert total == 3

    rows = await owner_conn.fetch(
        "SELECT url_hash, url, title, published_at, fetched_at FROM public.headlines"
    )
    for row in rows:
        assert row["url_hash"] == hashlib.sha256(
            row["url"].encode("utf-8")
        ).hexdigest()
        assert row["title"] is not None
        assert len(row["title"]) <= 500
        assert len(row["url"]) <= 1000
        fetched_at = row["fetched_at"]
        assert fetched_at.tzinfo is not None
        assert fetched_at.utcoffset().total_seconds() == 0
        if row["published_at"] is not None:
            assert row["published_at"].tzinfo is not None
            assert row["published_at"].utcoffset().total_seconds() == 0


async def test_missing_pubdate_is_stored_as_null(
    ingest_engine, owner_conn: asyncpg.Connection
):
    headlines = parse_feed((FIXTURES / "bitcoinmagazine_sample.xml").read_bytes())
    async with ingest_engine.begin() as conn:
        inserted = await persist_headlines(conn, headlines)
    assert inserted == 3

    null_count = await owner_conn.fetchval(
        "SELECT count(*) FROM public.headlines WHERE published_at IS NULL"
    )
    assert null_count == 1

    dated = await owner_conn.fetchval(
        "SELECT published_at FROM public.headlines "
        "WHERE url = 'https://bitcoinmagazine.com/markets/mining-difficulty-hits-new-high'"
    )
    assert dated == datetime(2026, 12, 15, 8, 0, tzinfo=UTC)


async def test_run_news_poll_persists_the_source_and_rerun_is_noop(
    ingest_engine, owner_conn: asyncpg.Connection
):
    transport = _fixture_transport()
    results = await run_news_poll(
        ingest_engine,
        lambda: httpx.AsyncClient(transport=transport),
        sources=NEWS_SOURCES,
    )

    assert [result.source for result in results] == ["bitcoinmagazine"]
    assert all(result.status == "ok" for result in results)
    assert sum(result.inserted for result in results) == 3

    again = await run_news_poll(
        ingest_engine,
        lambda: httpx.AsyncClient(transport=transport),
        sources=NEWS_SOURCES,
    )
    assert all(result.status == "ok" for result in again)
    assert [result.inserted for result in again] == [0]

    total = await owner_conn.fetchval("SELECT count(*) FROM public.headlines")
    assert total == 3


async def test_run_news_poll_reports_empty_source_without_raising(
    ingest_engine, owner_conn: asyncpg.Connection
):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, content=b"unavailable")

    transport = httpx.MockTransport(handler)
    results = await run_news_poll(
        ingest_engine,
        lambda: httpx.AsyncClient(transport=transport),
        sources=NEWS_SOURCES,
    )

    assert len(results) == 1
    assert results[0].status == "empty"
    assert results[0].inserted == 0
    total = await owner_conn.fetchval("SELECT count(*) FROM public.headlines")
    assert total == 0


async def test_run_news_poll_skips_a_dropped_source(
    ingest_engine, owner_conn: asyncpg.Connection
):
    tracker = SourceHealthTracker()
    tracker.record_takedown("bitcoinmagazine", "test takedown")

    def handler(_request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("a dropped source must never be fetched")

    results = await run_news_poll(
        ingest_engine,
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        sources=NEWS_SOURCES,
        health=tracker,
    )

    assert len(results) == 1
    assert results[0].status == "dropped"
    assert results[0].inserted == 0
    assert "takedown" in (results[0].reason or "")
    total = await owner_conn.fetchval("SELECT count(*) FROM public.headlines")
    assert total == 0


async def test_run_news_poll_drops_after_repeated_403_and_skips_later_polls(
    ingest_engine, owner_conn: asyncpg.Connection
):
    tracker = SourceHealthTracker()
    calls = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(403, content=b"forbidden")

    transport = httpx.MockTransport(handler)
    for _ in range(DROP_AFTER_CONSECUTIVE_BLOCKS - 1):
        results = await run_news_poll(
            ingest_engine,
            lambda: httpx.AsyncClient(transport=transport),
            sources=NEWS_SOURCES,
            health=tracker,
        )
        assert results[0].status == "empty"
        assert not tracker.is_dropped("bitcoinmagazine")

    results = await run_news_poll(
        ingest_engine,
        lambda: httpx.AsyncClient(transport=transport),
        sources=NEWS_SOURCES,
        health=tracker,
    )
    assert results[0].status == "dropped"
    assert "403/429" in (results[0].reason or "")
    assert calls["n"] == DROP_AFTER_CONSECUTIVE_BLOCKS

    # A later poll must not touch the network for a dropped source.
    skipped = await run_news_poll(
        ingest_engine,
        lambda: httpx.AsyncClient(transport=transport),
        sources=NEWS_SOURCES,
        health=tracker,
    )
    assert skipped[0].status == "dropped"
    assert calls["n"] == DROP_AFTER_CONSECUTIVE_BLOCKS

    total = await owner_conn.fetchval("SELECT count(*) FROM public.headlines")
    assert total == 0
