"""Headline capture unit tests — parse, dedupe hash, caps, fail-safe (OPS-03, D-20/D-21).

No network and no database: the single approved publisher's captured feed sample
is read from ``tests/unit/fixtures/`` and the HTTP seam uses
``httpx.MockTransport``. The suite asserts the OPS-03 invariant structurally —
the ``Headline`` shape has no sentiment, score, symbol or price field — and the
D-21 / 2026-12-17 ToS decision: exactly one terms-reviewed source (Bitcoin
Magazine) is registered, the dropped publishers are recorded with reasons, and
the automatic drop rules (repeated 403/429, robots.txt change, takedown) are
proven branch by branch.
"""
from __future__ import annotations

import dataclasses
import hashlib
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.ingest.news import (
    DROP_AFTER_CONSECUTIVE_BLOCKS,
    DROP_REASON_ROBOTS_CHANGED,
    DROP_REASON_TAKEDOWN,
    DROPPED_SOURCES,
    MIN_CADENCE_SECONDS,
    NEWS_SOURCES,
    FeedSource,
    Headline,
    SourceHealthTracker,
    evaluate_drop,
    fetch_feed,
    parse_feed,
    run_news_poll,
)

FIXTURES = Path(__file__).parent / "fixtures"

APPROVED_URLS = {"bitcoinmagazine": "https://bitcoinmagazine.com/feed"}

DROPPED_NAMES = {"cointelegraph", "decrypt", "cryptopanic", "coindesk", "cryptocompare"}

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


class _UnusedEngine:
    """Engine stand-in that fails if a poll actually tries to touch the DB."""

    def begin(self):  # pragma: no cover - must never be reached
        raise AssertionError("engine.begin() must not be called for a dropped source")


# --- source registry (D-21 + 2026-12-17 ToS review) -------------------------


def test_news_sources_are_exactly_bitcoin_magazine():
    assert {s.name for s in NEWS_SOURCES} == set(APPROVED_URLS)
    assert {s.name: s.url for s in NEWS_SOURCES} == APPROVED_URLS


def test_dropped_sources_are_absent_from_the_registry():
    registered = {s.name for s in NEWS_SOURCES}
    joined = " ".join(f"{s.name} {s.url}" for s in NEWS_SOURCES).lower()
    for dropped in DROPPED_NAMES:
        assert dropped not in registered
        assert dropped not in joined


def test_dropped_sources_are_recorded_with_reasons():
    recorded = {source.name: source for source in DROPPED_SOURCES}
    assert set(recorded) == DROPPED_NAMES
    for name in ("cointelegraph", "decrypt"):
        assert "terms" in recorded[name].reason.lower()
    for source in DROPPED_SOURCES:
        assert source.reason.strip()
        assert source.url.startswith("https://")


def test_every_source_records_its_terms_review():
    for source in NEWS_SOURCES:
        assert isinstance(source, FeedSource)
        assert source.terms_reviewed == "2026-12-17"
        conclusion = source.terms_conclusion.lower()
        assert "personal" in conclusion
        assert "non-commercial" in conclusion
        assert "re-reviewed" in conclusion


def test_every_source_carries_an_identifying_user_agent():
    for source in NEWS_SOURCES:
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


def test_bitcoinmagazine_fixture_parses_title_url_hash_and_published_at():
    headlines = parse_feed(_fixture("bitcoinmagazine_sample.xml"))
    assert len(headlines) == 3

    first = headlines[0]
    assert first.title == "Bitcoin Magazine: Mining difficulty hits new high"
    assert first.url == (
        "https://bitcoinmagazine.com/markets/mining-difficulty-hits-new-high"
    )
    assert first.url_hash == hashlib.sha256(first.url.encode("utf-8")).hexdigest()
    assert first.published_at == datetime(2026, 12, 15, 8, 0, tzinfo=UTC)
    # No description / content:encoded leaks into the parsed shape.
    assert "Sample description" not in repr(first)


def test_bitcoinmagazine_item_without_pubdate_is_none():
    headlines = parse_feed(_fixture("bitcoinmagazine_sample.xml"))
    assert headlines[2].url == (
        "https://bitcoinmagazine.com/weekly/recap-without-timestamp"
    )
    assert headlines[2].published_at is None


def test_published_at_is_always_aware_utc_or_none():
    for headline in parse_feed(_fixture("bitcoinmagazine_sample.xml")):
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
            content=_fixture("bitcoinmagazine_sample.xml"),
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


# --- automatic drop rules (2026-12-17 decision) -----------------------------


def test_evaluate_drop_threshold_is_consecutive_blocks():
    assert evaluate_drop(0) is None
    assert evaluate_drop(DROP_AFTER_CONSECUTIVE_BLOCKS - 1) is None
    reason = evaluate_drop(DROP_AFTER_CONSECUTIVE_BLOCKS)
    assert reason is not None
    assert "403/429" in reason


def test_evaluate_drop_robots_change_and_takedown():
    assert evaluate_drop(0, robots_changed=True) == DROP_REASON_ROBOTS_CHANGED
    assert evaluate_drop(0, takedown=True) == DROP_REASON_TAKEDOWN
    # Takedown is the most specific reason and wins over the others.
    assert evaluate_drop(99, robots_changed=True, takedown=True) == DROP_REASON_TAKEDOWN


def test_tracker_drops_after_repeated_403_or_429():
    tracker = SourceHealthTracker()
    for _ in range(DROP_AFTER_CONSECUTIVE_BLOCKS - 1):
        assert tracker.record_status("bitcoinmagazine", 403) is None
        assert not tracker.is_dropped("bitcoinmagazine")
    reason = tracker.record_status("bitcoinmagazine", 429)
    assert reason is not None
    assert tracker.is_dropped("bitcoinmagazine")
    assert tracker.reason("bitcoinmagazine") == reason


def test_tracker_success_resets_the_consecutive_block_run():
    tracker = SourceHealthTracker()
    for _ in range(DROP_AFTER_CONSECUTIVE_BLOCKS - 1):
        tracker.record_status("bitcoinmagazine", 403)
    tracker.record_status("bitcoinmagazine", 200)
    assert tracker.consecutive_blocks("bitcoinmagazine") == 0
    assert not tracker.is_dropped("bitcoinmagazine")


def test_tracker_robots_change_and_takedown_drop_immediately():
    robots = SourceHealthTracker()
    robots.record_robots_change("bitcoinmagazine", "Crawl-delay removed /feed disallowed")
    assert robots.is_dropped("bitcoinmagazine")
    assert DROP_REASON_ROBOTS_CHANGED in robots.reason("bitcoinmagazine")

    takedown = SourceHealthTracker()
    takedown.record_takedown("bitcoinmagazine", "publisher email 2026-12-17")
    assert takedown.is_dropped("bitcoinmagazine")
    assert DROP_REASON_TAKEDOWN in takedown.reason("bitcoinmagazine")
    assert takedown.dropped() == {
        "bitcoinmagazine": f"{DROP_REASON_TAKEDOWN}: publisher email 2026-12-17"
    }


async def test_run_news_poll_skips_a_dropped_source_without_fetching_or_writing():
    tracker = SourceHealthTracker()
    tracker.record_takedown("bitcoinmagazine", "test")

    def handler(_request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("a dropped source must never be fetched")

    results = await run_news_poll(
        _UnusedEngine(),
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        health=tracker,
    )

    assert len(results) == 1
    assert results[0].source == "bitcoinmagazine"
    assert results[0].status == "dropped"
    assert results[0].inserted == 0
    assert DROP_REASON_TAKEDOWN in (results[0].reason or "")
