"""Headline storage integration tests against the real roles (OPS-03, D-20/D-21).

DB-backed because dedupe and the text+timestamps-only shape live in Postgres:
``public.insert_headline`` (migration 0009) is the SECURITY DEFINER writer and
``ON CONFLICT (url_hash) DO NOTHING`` is what makes a re-poll a no-op. Feeds are
parsed from the captured fixtures (or served by an ``httpx.MockTransport`` in
the poll test) — no live network is used.

Assertions: rows land through the ingest role, re-running persists zero new
rows, the stored columns are exactly ``url_hash/url/title/published_at/
fetched_at`` and no score/sentiment/price/symbol column exists.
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
    NEWS_SOURCES,
    parse_feed,
    persist_headlines,
    run_news_poll,
)

pytestmark = pytest.mark.db

FIXTURES = Path(__file__).resolve().parents[1] / "unit" / "fixtures"

EXPECTED_COLUMNS = ["url_hash", "url", "title", "published_at", "fetched_at"]
FORBIDDEN_COLUMN_HINTS = ("score", "sentiment", "price", "symbol")

FIXTURE_BY_URL = {
    "https://cointelegraph.com/rss": "cointelegraph_sample.xml",
    "https://decrypt.co/feed": "decrypt_sample.xml",
    "https://bitcoinmagazine.com/feed": "bitcoinmagazine_sample.xml",
}


def _all_fixture_headlines():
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
    headlines = _all_fixture_headlines()
    assert len(headlines) == 7

    async with ingest_engine.begin() as conn:
        inserted = await persist_headlines(conn, headlines)
    assert inserted == 7

    async with ingest_engine.begin() as conn:
        inserted_again = await persist_headlines(conn, headlines)
    assert inserted_again == 0

    total = await owner_conn.fetchval("SELECT count(*) FROM public.headlines")
    assert total == 7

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
    headlines = parse_feed((FIXTURES / "decrypt_sample.xml").read_bytes())
    async with ingest_engine.begin() as conn:
        inserted = await persist_headlines(conn, headlines)
    assert inserted == 2

    null_count = await owner_conn.fetchval(
        "SELECT count(*) FROM public.headlines WHERE published_at IS NULL"
    )
    assert null_count == 1

    dated = await owner_conn.fetchval(
        "SELECT published_at FROM public.headlines WHERE published_at IS NOT NULL"
    )
    assert dated == datetime(2026, 12, 15, 10, 15, tzinfo=UTC)


async def test_run_news_poll_persists_all_sources_and_rerun_is_noop(
    ingest_engine, owner_conn: asyncpg.Connection
):
    transport = _fixture_transport()
    results = await run_news_poll(
        ingest_engine,
        lambda: httpx.AsyncClient(transport=transport),
        sources=NEWS_SOURCES,
    )

    assert [result.source for result in results] == [
        "cointelegraph",
        "decrypt",
        "bitcoinmagazine",
    ]
    assert all(result.status == "ok" for result in results)
    assert sum(result.inserted for result in results) == 7

    again = await run_news_poll(
        ingest_engine,
        lambda: httpx.AsyncClient(transport=transport),
        sources=NEWS_SOURCES,
    )
    assert all(result.status == "ok" for result in again)
    assert [result.inserted for result in again] == [0, 0, 0]

    total = await owner_conn.fetchval("SELECT count(*) FROM public.headlines")
    assert total == 7


async def test_run_news_poll_reports_empty_source_without_raising(
    ingest_engine, owner_conn: asyncpg.Connection
):
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://decrypt.co/feed":
            return httpx.Response(503, content=b"unavailable")
        fixture = FIXTURE_BY_URL[str(request.url)]
        return httpx.Response(200, content=(FIXTURES / fixture).read_bytes())

    transport = httpx.MockTransport(handler)
    results = await run_news_poll(
        ingest_engine,
        lambda: httpx.AsyncClient(transport=transport),
        sources=NEWS_SOURCES,
    )

    by_source = {result.source: result for result in results}
    assert by_source["decrypt"].status == "empty"
    assert by_source["decrypt"].inserted == 0
    assert by_source["cointelegraph"].status == "ok"
    assert by_source["bitcoinmagazine"].status == "ok"
    total = await owner_conn.fetchval("SELECT count(*) FROM public.headlines")
    assert total == 5
