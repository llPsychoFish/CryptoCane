"""Headline capture — text + timestamps only, three robots-verified RSS feeds (OPS-03, D-20/D-21).

**OPS-03 / D-20: text + timestamps only, no scoring.** A stored headline is
``url_hash``, ``url``, ``title``, ``published_at`` (UTC, NULL when the source
omits it) and ``fetched_at`` (UTC). There is deliberately **no** sentiment,
score, symbol or price field anywhere in this module or in ``public.headlines``
— sentiment scoring is deferred to v2.

**D-21: fail-safe source registry.** ``NEWS_SOURCES`` is exactly the three
feeds verified live in 03-RESEARCH Directive 4 whose robots.txt allows the feed
path: CoinTelegraph ``/rss``, Decrypt ``/feed`` and Bitcoin Magazine ``/feed``.
CryptoPanic, CoinDesk and CryptoCompare were dropped because their terms could
not be confirmed; a source whose terms cannot be confirmed is never polled.

**Polite fetching.** Requests carry an identifying User-Agent, polling is at a
≥15-minute cadence (``MIN_CADENCE_SECONDS``), only headline text + timestamps
are stored, and nothing is republished. No conditional-GET/ETag handling is
claimed or implemented.

**Fail-safe on fetch errors.** ``fetch_feed`` never raises: a transport error,
HTTP-non-200 or a zero-item mutilated feed returns ``[]`` and emits a
stream-health log line — never an exception that kills the jobs process
(T-03-06b). Untrusted XML is parsed with ``feedparser`` (T-03-06), title and URL
are length-capped, and dedupe is by ``sha256`` of the canonical URL via
``public.insert_headline`` (``ON CONFLICT (url_hash) DO NOTHING``).
"""
from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from time import struct_time
from typing import Protocol

import feedparser
import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.domain import require_utc

logger = logging.getLogger(__name__)

# Identifying User-Agent (polite crawl; 03-RESEARCH Directive 4 mitigations).
USER_AGENT = (
    "CryptoCane/0.1 (personal crypto analytics; headline capture; "
    "https://github.com/cryptocane)"
)

# D-20: poll no more often than every 15 minutes.
MIN_CADENCE_SECONDS = 900

# Pitfall 8: caps so a hostile/oversized feed cannot bloat the table (T-03-06).
TITLE_MAX_CHARS = 500
URL_MAX_CHARS = 1000

# Never wait forever on a slow publisher; a timeout is a logged fetch failure.
FETCH_TIMEOUT_SECONDS = 20.0


@dataclass(frozen=True)
class FeedSource:
    """One approved public syndication feed."""

    name: str
    url: str
    user_agent: str = USER_AGENT


@dataclass(frozen=True)
class Headline:
    """Parsed headline — text + timestamps only (OPS-03)."""

    url: str
    url_hash: str
    title: str
    published_at: datetime | None


@dataclass(frozen=True)
class SourceResult:
    """Outcome of polling one source, for the health/sweep machinery.

    ``status`` is ``"ok"`` when items were fetched and persisted, or
    ``"empty"`` when the feed returned HTTP-non-200, malformed XML or zero
    items — a stream-health event, never an exception.
    """

    source: str
    fetched: int
    inserted: int
    status: str


# D-21: exactly the three research-approved endpoints. Do not add dropped
# candidates (CryptoPanic, CoinDesk, CryptoCompare) — a source whose terms
# cannot be confirmed is dropped, not scraped.
NEWS_SOURCES: tuple[FeedSource, ...] = (
    FeedSource("cointelegraph", "https://cointelegraph.com/rss"),
    FeedSource("decrypt", "https://decrypt.co/feed"),
    FeedSource("bitcoinmagazine", "https://bitcoinmagazine.com/feed"),
)

# The SECURITY DEFINER writer from migration 0009 — parameters only, never
# f-string SQL. ON CONFLICT (url_hash) DO NOTHING makes re-runs a no-op.
INSERT_HEADLINE_SQL = """
SELECT public.insert_headline(
    :url_hash, :url, :title, :published_at, :fetched_at
)
"""

ClientFactory = Callable[[], AbstractAsyncContextManager[httpx.AsyncClient]]


class _PersistableConnection(Protocol):
    async def execute(self, statement, parameters=None): ...  # pragma: no cover


def _struct_time_to_utc(struct: struct_time | None) -> datetime | None:
    """Convert a feedparser ``*_parsed`` struct_time to aware UTC (or None)."""
    if struct is None:
        return None
    return datetime(*struct[:6], tzinfo=UTC)


def _canonical_url(entry) -> str:
    """Return the entry's canonical URL (link, falling back to guid), capped."""
    raw = entry.get("link") or entry.get("guid") or ""
    return str(raw).strip()[:URL_MAX_CHARS]


def _parse_entry(entry) -> Headline | None:
    """Build a ``Headline`` from one feedparser entry, or None if url-less."""
    url = _canonical_url(entry)
    if not url:
        return None
    title = str(entry.get("title") or "")[:TITLE_MAX_CHARS]
    published = _struct_time_to_utc(
        entry.get("published_parsed") or entry.get("updated_parsed")
    )
    return Headline(
        url=url,
        url_hash=hashlib.sha256(url.encode("utf-8")).hexdigest(),
        title=title,
        published_at=published,
    )


def parse_feed(payload: bytes | str) -> list[Headline]:
    """Parse an RSS/Atom document into text-only headlines; never raises.

    ``feedparser`` normalizes RSS and Atom variants, CDATA sections, RFC-2822
    and ISO dates and expands XML entities safely. A malformed or non-feed
    document yields ``[]`` (fail-safe: report, don't crash).
    """
    try:
        parsed = feedparser.parse(payload)
        headlines: list[Headline] = []
        for entry in parsed.entries:
            headline = _parse_entry(entry)
            if headline is not None:
                headlines.append(headline)
        return headlines
    except Exception as exc:  # noqa: BLE001 - untrusted XML must never crash the poller
        logger.warning("news: feed parse failed: %r", exc)
        return []


async def fetch_feed(
    client: httpx.AsyncClient, source: FeedSource
) -> list[Headline]:
    """Fetch and parse one feed; returns ``[]`` on any failure (never raises).

    HTTP-non-200, transport errors, malformed XML and zero-item feeds are all
    logged as stream-health signals and return an empty list (T-03-06/T-03-06b).
    """
    try:
        response = await client.get(
            source.url,
            headers={
                "User-Agent": source.user_agent,
                "Accept": "application/rss+xml, application/xml, text/xml, */*",
            },
            timeout=FETCH_TIMEOUT_SECONDS,
            follow_redirects=True,
        )
    except Exception as exc:  # noqa: BLE001 - report, don't crash the poll loop
        logger.warning("news: %s fetch failed: %r", source.name, exc)
        return []

    if response.status_code != 200:
        logger.warning(
            "news: %s returned HTTP %s (stream-health)", source.name, response.status_code
        )
        return []

    headlines = parse_feed(response.content)
    if not headlines:
        logger.warning("news: %s returned zero items (stream-health)", source.name)
    return headlines


async def persist_headlines(
    conn: _PersistableConnection, headlines: Iterable[Headline]
) -> int:
    """Insert headlines through ``public.insert_headline``; return new-row count.

    ``fetched_at`` is the aware-UTC fetch instant (``require_utc`` rejects
    naive). Dedupe is the writer's ``ON CONFLICT (url_hash) DO NOTHING``, so a
    re-run or re-poll inserts no duplicates and returns 0 for them.
    """
    fetched_at = require_utc(datetime.now(UTC))
    inserted = 0
    statement = text(INSERT_HEADLINE_SQL)
    for headline in headlines:
        result = await conn.execute(
            statement,
            {
                "url_hash": headline.url_hash,
                "url": headline.url,
                "title": headline.title,
                "published_at": headline.published_at,
                "fetched_at": fetched_at,
            },
        )
        if result.scalar_one():
            inserted += 1
    return inserted


async def run_news_poll(
    engine: AsyncEngine,
    client_factory: ClientFactory,
    sources: Sequence[FeedSource] = NEWS_SOURCES,
) -> list[SourceResult]:
    """Poll each source once, persist, and return per-source results.

    A source whose feed is HTTP-non-200/malformed/empty becomes an ``"empty"``
    stream-health result instead of raising. No sentiment or price linkage is
    ever computed or stored (OPS-03).
    """
    fetched: list[tuple[FeedSource, list[Headline]]] = []
    async with client_factory() as client:
        for source in sources:
            fetched.append((source, await fetch_feed(client, source)))

    results: list[SourceResult] = []
    async with engine.begin() as conn:
        for source, headlines in fetched:
            if not headlines:
                results.append(
                    SourceResult(source.name, 0, 0, "empty")
                )
                continue
            inserted = await persist_headlines(conn, headlines)
            results.append(
                SourceResult(source.name, len(headlines), inserted, "ok")
            )
    return results
