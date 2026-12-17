"""Headline capture — text + timestamps only, one terms-reviewed RSS feed (OPS-03, D-20/D-21).

**OPS-03 / D-20: text + timestamps only, no scoring.** A stored headline is
``url_hash``, ``url``, ``title``, ``published_at`` (UTC, NULL when the source
omits it) and ``fetched_at`` (UTC). There is deliberately **no** sentiment,
score, symbol or price field anywhere in this module or in ``public.headlines``
— sentiment scoring is deferred to v2.

**D-21: one terms-reviewed source.** ``NEWS_SOURCES`` contains exactly
Bitcoin Magazine (``https://bitcoinmagazine.com/feed``). Its Terms of Service
were read on 2026-12-17 and the approval is for **personal, non-commercial v1
use only**: headlines are never displayed or redistributed, and the terms must
be **re-reviewed before any public or paid launch**. Each ``FeedSource``
carries the review date and conclusion so the decision lives with the code.

**Dropped sources (recorded here, not silently forgotten).** The publisher
Terms-of-Service review on 2026-12-17 dropped CoinTelegraph (terms prohibit
automated scraping and independent content pipelines without prior written
authorization) and Decrypt (terms explicitly ban automated collection/access
and caching without prior written consent). CryptoPanic, CoinDesk and
CryptoCompare were already dropped because their free-tier terms could not be
confirmed (fail-safe). A dropped source is never polled; see
``DROPPED_SOURCES`` for the full record and reasons.

**Automatic drop rules.** A source is dropped automatically when any of these
hold, and a dropped source is skipped on every later poll and logged loudly:

* it returns **403/429 on ``DROP_AFTER_CONSECUTIVE_BLOCKS`` consecutive polls**
  (``SourceHealthTracker.record_status``);
* its **robots.txt stops allowing the feed path**
  (``SourceHealthTracker.record_robots_change``);
* a **takedown request** is received (``SourceHealthTracker.record_takedown``).

``evaluate_drop`` is the pure rule; ``SourceHealthTracker`` holds the mutable
per-source state that ``run_news_poll`` consults.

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

# Automatic drop rules (user decision 2026-12-17).
DROP_AFTER_CONSECUTIVE_BLOCKS = 3
BLOCK_STATUS_CODES = frozenset({403, 429})
DROP_REASON_ROBOTS_CHANGED = "robots.txt no longer allows the feed path"
DROP_REASON_TAKEDOWN = "takedown request received"


@dataclass(frozen=True)
class FeedSource:
    """One approved public syndication feed, with its terms-review record."""

    name: str
    url: str
    terms_reviewed: str
    terms_conclusion: str
    user_agent: str = USER_AGENT


@dataclass(frozen=True)
class DroppedSource:
    """A source that is deliberately not polled, with the reason it was dropped."""

    name: str
    url: str
    reason: str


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

    ``status`` is ``"ok"`` when items were fetched and persisted, ``"empty"``
    when the feed returned HTTP-non-200, malformed XML or zero items (a
    stream-health event, never an exception), or ``"dropped"`` when the source
    was skipped because a drop rule fired (``reason`` then says why).
    """

    source: str
    fetched: int
    inserted: int
    status: str
    reason: str | None = None


# D-21 + the 2026-12-17 ToS review: exactly one approved source. Approval is
# for personal, non-commercial v1 use only — headlines are never displayed or
# redistributed, and the terms must be re-reviewed before any public or paid
# launch. Do not add a dropped candidate here.
NEWS_SOURCES: tuple[FeedSource, ...] = (
    FeedSource(
        "bitcoinmagazine",
        "https://bitcoinmagazine.com/feed",
        terms_reviewed="2026-12-17",
        terms_conclusion=(
            "Approved for personal, non-commercial v1 use only: headlines are "
            "never displayed or redistributed and must be re-reviewed before any "
            "public or paid launch."
        ),
    ),
)

# The full record of what was dropped and why, kept next to the registry so no
# future agent mistakes a dropped publisher for an approved one.
DROPPED_SOURCES: tuple[DroppedSource, ...] = (
    DroppedSource(
        "cointelegraph",
        "https://cointelegraph.com/rss",
        "Terms of Service prohibit automated scraping and creation of independent "
        "content pipelines without prior written authorization (reviewed 2026-12-17).",
    ),
    DroppedSource(
        "decrypt",
        "https://decrypt.co/feed",
        "Terms of Service explicitly ban automated collection/access and caching "
        "without prior written consent (reviewed 2026-12-17).",
    ),
    DroppedSource(
        "cryptopanic",
        "https://cryptopanic.com/api/v1/posts/",
        "Free-tier terms and rate limits could not be confirmed from a primary "
        "source (fail-safe, D-21).",
    ),
    DroppedSource(
        "coindesk",
        "https://www.coindesk.com/arc/outboundfeeds/rss/",
        "Endpoint dead (returns a security-checkpoint HTML page, not XML); the "
        "successor API's key-gated terms were unconfirmed (fail-safe, D-21).",
    ),
    DroppedSource(
        "cryptocompare",
        "https://min-api.cryptocompare.com/data/v2/news/",
        "API key required; free-tier terms unconfirmed (fail-safe, D-21).",
    ),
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


def evaluate_drop(
    consecutive_blocks: int,
    *,
    robots_changed: bool = False,
    takedown: bool = False,
) -> str | None:
    """Pure drop rule: return the drop reason if the source must go, else None.

    Takedown wins over a robots.txt change, which wins over the repeated-block
    threshold, so the reported reason is the most specific one available.
    """
    if takedown:
        return DROP_REASON_TAKEDOWN
    if robots_changed:
        return DROP_REASON_ROBOTS_CHANGED
    if consecutive_blocks >= DROP_AFTER_CONSECUTIVE_BLOCKS:
        return (
            f"repeated HTTP 403/429 responses "
            f"({consecutive_blocks} consecutive, threshold {DROP_AFTER_CONSECUTIVE_BLOCKS})"
        )
    return None


class SourceHealthTracker:
    """Mutable per-source health state enforcing the automatic drop rules.

    A source marked dropped stays dropped for the lifetime of the tracker: it
    is skipped on later polls and the drop is logged at ERROR level.
    """

    def __init__(self) -> None:
        self._consecutive_blocks: dict[str, int] = {}
        self._dropped: dict[str, str] = {}

    def is_dropped(self, name: str) -> bool:
        return name in self._dropped

    def reason(self, name: str) -> str | None:
        return self._dropped.get(name)

    def consecutive_blocks(self, name: str) -> int:
        return self._consecutive_blocks.get(name, 0)

    def dropped(self) -> dict[str, str]:
        """A copy of ``{source_name: reason}`` for everything currently dropped."""
        return dict(self._dropped)

    def _drop(self, name: str, reason: str) -> None:
        if name not in self._dropped:
            self._dropped[name] = reason
            logger.error("news: source %s DROPPED — %s", name, reason)

    def record_status(self, name: str, status_code: int) -> str | None:
        """Record one HTTP response; return the drop reason if now dropped.

        Only 403/429 count toward the consecutive-block threshold; any other
        response (including a success) breaks the run.
        """
        if name in self._dropped:
            return self._dropped[name]
        if status_code in BLOCK_STATUS_CODES:
            count = self._consecutive_blocks.get(name, 0) + 1
            self._consecutive_blocks[name] = count
            reason = evaluate_drop(count)
            if reason is not None:
                self._drop(name, reason)
                return reason
            return None
        self._consecutive_blocks[name] = 0
        return None

    def record_robots_change(self, name: str, detail: str = "") -> None:
        """Drop a source because its robots.txt stopped allowing the feed path."""
        reason = evaluate_drop(0, robots_changed=True)
        self._drop(name, f"{reason}: {detail}" if detail else reason)

    def record_takedown(self, name: str, detail: str = "") -> None:
        """Drop a source because a takedown request was received."""
        reason = evaluate_drop(0, takedown=True)
        self._drop(name, f"{reason}: {detail}" if detail else reason)


# Process-lifetime tracker used when a caller does not pass its own, so a drop
# decided on one poll is honoured by every later poll in the same worker.
DEFAULT_SOURCE_HEALTH = SourceHealthTracker()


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
    client: httpx.AsyncClient,
    source: FeedSource,
    health: SourceHealthTracker | None = None,
) -> list[Headline]:
    """Fetch and parse one feed; returns ``[]`` on any failure (never raises).

    HTTP-non-200, transport errors, malformed XML and zero-item feeds are all
    logged as stream-health signals and return an empty list (T-03-06/T-03-06b).
    When ``health`` is supplied, the response status is recorded so repeated
    403/429 responses can drop the source (the drop is logged at ERROR).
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

    if health is not None:
        health.record_status(source.name, response.status_code)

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
    health: SourceHealthTracker | None = None,
) -> list[SourceResult]:
    """Poll each non-dropped source once, persist, and return per-source results.

    A source whose feed is HTTP-non-200/malformed/empty becomes an ``"empty"``
    stream-health result instead of raising; a source already dropped (or
    dropped by this poll's repeated 403/429) becomes a ``"dropped"`` result and
    is skipped on later polls. No sentiment or price linkage is ever computed
    or stored (OPS-03).
    """
    tracker = DEFAULT_SOURCE_HEALTH if health is None else health
    results: dict[str, SourceResult] = {}
    fetched: list[tuple[FeedSource, list[Headline]]] = []

    async with client_factory() as client:
        for source in sources:
            if tracker.is_dropped(source.name):
                reason = tracker.reason(source.name)
                logger.error(
                    "news: %s is dropped (%s) — skipping poll", source.name, reason
                )
                results[source.name] = SourceResult(
                    source.name, 0, 0, "dropped", reason
                )
                continue
            fetched.append((source, await fetch_feed(client, source, health=tracker)))

    if fetched:
        async with engine.begin() as conn:
            for source, headlines in fetched:
                if not headlines:
                    if tracker.is_dropped(source.name):
                        results[source.name] = SourceResult(
                            source.name, 0, 0, "dropped", tracker.reason(source.name)
                        )
                    else:
                        results[source.name] = SourceResult(source.name, 0, 0, "empty")
                    continue
                inserted = await persist_headlines(conn, headlines)
                results[source.name] = SourceResult(
                    source.name, len(headlines), inserted, "ok"
                )

    return [results[source.name] for source in sources]
