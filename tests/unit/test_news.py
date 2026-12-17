"""Headline capture unit tests — parse, dedupe hash, caps, fail-safe (OPS-03, D-20/D-21).

No network and no database: each publisher's captured feed sample is read from
``tests/unit/fixtures/`` and the HTTP seam uses ``httpx.MockTransport``. The
suite asserts the OPS-03 invariant structurally — the ``Headline`` shape has no
sentiment, score, symbol or price field — and the D-21 fail-safe: exactly the
three robots-verified sources are registered and a fetch failure returns ``[]``
rather than raising.
"""
from __future__ import annotations

import dataclasses
import hashlib
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.ingest.news import (
    MIN_CADENCE_SECONDS,
    NEWS_SOURCES,
    FeedSource,
    Headline,
    fetch_feed,
    parse_feed,
)

FIXTURES = Path(__file__).parent / "fixtures"

APPROVED_URLS = {
    "cointelegraph": "https://cointelegraph.com/rss",
    "decrypt": "https://decrypt.co/feed",
    "bitcoinmagazine": "https://bitcoinmagazine.com/feed",
}

FORBIDDEN_FIELD_NAMES = {"score", "sentiment", "symbol", "price"}


def _fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _rss(item_title: str, item_link: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel><title>T</title>'
        f"<item><title>{item_title}</title><link>{item_link}</link>"
        "<pubDate>Tue, 15 Dec 2026 09:30:00 +0000</pubDate></item>"
        "</channel></rss>"
    ).encode()


# --- source registry (D-21) -------------------------------------------------


def test_news_sources_are_exactly_the_three_approved_feeds():
    assert {s.name for s in NEWS_SOURCES} == set(APPROVED_URLS)
    assert {s.name: s.url for s in NEWS_SOURCES} == APPROVED_URLS
    # Dropped candidates must not appear anywhere in the registry.
    joined = " ".join(f"{s.name} {s.url}" for s in NEWS_SOURCES).lower()
    for dropped in ("cryptopanic", "coindesk", "cryptocompare"):
        assert dropped not in joined


def test_every_source_carries_an_identifying_user_agent():
    for source in NEWS_SOURCES:
        assert isinstance(source, FeedSource)
        assert "CryptoCane" in source.user_agent


def test_min_cadence_is_at_least_fifteen_minutes():
    assert MIN_CADENCE_SECONDS >= 900


# --- OPS-03 structural invariant --------------------------------------------


def test_headline_shape_is_text_and_timestamps_only():
    names = {field.name for field in dataclasses.fields(Headline)}
    assert names == {"url", "url_hash", "title", "published_at"}
    assert names.isdisjoint(FORBIDDEN_FIELD_NAMES)
    for forbidden in FORBIDDEN_FIELD_NAMES:
        assert not hasattr(Headline, forbidden)


# --- fixture parsing --------------------------------------------------------


def test_cointelegraph_fixture_parses_title_url_hash_and_published_at():
    headlines = parse_feed(_fixture("cointelegraph_sample.xml"))
    assert len(headlines) == 3

    first = headlines[0]
    assert first.title == "Bitcoin reclaims $100k as ETF inflows accelerate"
    assert first.url == (
        "https://cointelegraph.com/news/bitcoin-reclaims-100k-etf-inflows"
    )
    assert first.url_hash == hashlib.sha256(first.url.encode("utf-8")).hexdigest()
    assert first.published_at == datetime(2026, 12, 15, 9, 30, tzinfo=UTC)
    # No description / content:encoded leaks into the parsed shape.
    assert "Sample description" not in repr(first)


def test_decrypt_fixture_missing_pubdate_is_none():
    headlines = parse_feed(_fixture("decrypt_sample.xml"))
    assert len(headlines) == 2
    assert headlines[0].published_at == datetime(2026, 12, 15, 10, 15, tzinfo=UTC)
    assert headlines[1].url == (
        "https://decrypt.co/123456790/bitcoin-mining-firm-texas-warehouse"
    )
    assert headlines[1].published_at is None


def test_bitcoinmagazine_cdata_wrapped_fields_parse():
    headlines = parse_feed(_fixture("bitcoinmagazine_sample.xml"))
    assert len(headlines) == 2
    assert headlines[0].title == "Bitcoin Magazine: Mining difficulty hits new high"
    assert headlines[0].url == (
        "https://bitcoinmagazine.com/markets/mining-difficulty-hits-new-high"
    )
    assert headlines[0].published_at == datetime(2026, 12, 15, 8, 0, tzinfo=UTC)


def test_published_at_is_always_aware_utc_or_none():
    for name in (
        "cointelegraph_sample.xml",
        "decrypt_sample.xml",
        "bitcoinmagazine_sample.xml",
    ):
        for headline in parse_feed(_fixture(name)):
            published = headline.published_at
            assert published is None or (
                published.tzinfo is not None and published.utcoffset().total_seconds() == 0
            )


def test_atom_entry_variant_resolves_link_title_and_published():
    atom = """<?xml version="1.0" encoding="utf-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Sample Atom Feed</title>
      <id>urn:uuid:sample-feed</id>
      <updated>2026-12-15T12:00:00Z</updated>
      <entry>
        <title>Atom entry title</title>
        <link href="https://example.com/atom-entry" rel="alternate"/>
        <id>urn:uuid:atom-entry-1</id>
        <published>2026-12-15T12:00:00Z</published>
      </entry>
    </feed>
    """
    headlines = parse_feed(atom)
    assert len(headlines) == 1
    assert headlines[0].title == "Atom entry title"
    assert headlines[0].url == "https://example.com/atom-entry"
    assert headlines[0].url_hash == hashlib.sha256(
        b"https://example.com/atom-entry"
    ).hexdigest()
    assert headlines[0].published_at == datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def test_oversized_title_and_url_are_capped_and_hashed_after_capping():
    long_title = "T" * 800
    long_url = "https://example.com/" + "a" * 1200
    headlines = parse_feed(_rss(long_title, long_url))
    assert len(headlines) == 1
    assert len(headlines[0].title) == 500
    assert len(headlines[0].url) == 1000
    assert headlines[0].url_hash == hashlib.sha256(
        headlines[0].url.encode("utf-8")
    ).hexdigest()


# --- fetch fail-safe (T-03-06/T-03-06b) ------------------------------------


async def test_fetch_feed_parses_fixture_over_mock_transport():
    source = NEWS_SOURCES[0]
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            content=_fixture("cointelegraph_sample.xml"),
            headers={"Content-Type": "application/rss+xml"},
        )

    async with _mock_client(handler) as client:
        headlines = await fetch_feed(client, source)

    assert len(headlines) == 3
    assert seen[0].headers["user-agent"] == source.user_agent
    assert seen[0].headers["user-agent"] != "python-httpx"


async def test_fetch_feed_returns_empty_on_http_500():
    source = NEWS_SOURCES[0]

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=b"server error")

    async with _mock_client(handler) as client:
        assert await fetch_feed(client, source) == []


async def test_fetch_feed_returns_empty_on_malformed_xml():
    source = NEWS_SOURCES[0]

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<<< this is not xml {{{")

    async with _mock_client(handler) as client:
        assert await fetch_feed(client, source) == []


async def test_fetch_feed_returns_empty_on_empty_rss():
    source = NEWS_SOURCES[0]

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b'<rss version="2.0"><channel><title>Empty</title></channel></rss>',
        )

    async with _mock_client(handler) as client:
        assert await fetch_feed(client, source) == []


async def test_fetch_feed_returns_empty_on_transport_error():
    source = NEWS_SOURCES[0]

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network unreachable", request=request)

    async with _mock_client(handler) as client:
        assert await fetch_feed(client, source) == []
