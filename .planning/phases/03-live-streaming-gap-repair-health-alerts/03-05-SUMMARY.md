---
phase: 03-live-streaming-gap-repair-health-alerts
plan: 05
completed_at: "2026-12-17T18:45:00.000Z"
duration_minutes: 32
tasks_completed: 3
---

# Plan 03-05 Complete — RSS Headline Capture (One Terms-Reviewed Source)

## What was built

**Code artifacts:**
- `app/ingest/news.py` — headline capture module (text + timestamps only, OPS-03/D-20/D-21):
  - `FeedSource` dataclass now carries `terms_reviewed` and `terms_conclusion` fields so the legal decision lives with the code
  - `NEWS_SOURCES`: exactly **one** approved source — Bitcoin Magazine (`https://bitcoinmagazine.com/feed`), approved 2026-12-17 for **personal, non-commercial v1 use only** (headlines never displayed or redistributed; terms must be re-reviewed before any public or paid launch)
  - `DROPPED_SOURCES`: permanent record of CoinTelegraph (ToS prohibits automated scraping/independent content pipelines), Decrypt (ToS explicitly bans automated collection/access and caching), plus the earlier fail-safe drops (CryptoPanic, CoinDesk, CryptoCompare)
  - Automatic drop rules via pure `evaluate_drop` + mutable `SourceHealthTracker`: source dropped after 3 consecutive 403/429 responses, or robots.txt change, or takedown request; dropped sources are skipped on later polls and logged at ERROR
  - `fetch_feed` records response status when a tracker is provided; `run_news_poll` skips dropped sources and returns `"dropped"` status
  - All existing OPS-03 invariants preserved: `Headline` has only `url`, `url_hash`, `title`, `published_at`; no sentiment/score/symbol/price anywhere; polite fetch (identifying UA, ≥15-min cadence); never raises on fetch errors

- `tests/unit/test_news.py` — 22 unit tests covering:
  - Registry is exactly Bitcoin Magazine; dropped publishers absent and recorded with reasons
  - Every source carries `terms_reviewed == "2026-12-17"` and conclusion naming personal/non-commercial v1 scope
  - Fixture parsing (title, URL, hash, pubDate; missing pubDate → None; CDATA handling; caps; Atom variant)
  - Fetch fail-safe (HTTP 500, malformed XML, empty feed, transport error all return `[]`)
  - Drop rules: threshold (3 consecutive 403/429), robots change, takedown, success-resets-run, dropped-source-skipped

- `tests/integration/test_news_db.py` — 7 DB-marked integration tests:
  - Table has exactly `url_hash/url/title/published_at/fetched_at`; no scoring columns
  - Persist + re-run dedupe by `url_hash` (inserted=0 second time)
  - Missing pubDate stored as NULL
  - `run_news_poll` persists the one source, re-run is no-op
  - Empty feed returns `"empty"` status, zero DB rows
  - Dropped source returns `"dropped"` status, never fetches, zero DB rows
  - Repeated 403 → drops on 3rd attempt, later polls skip network

- `tests/unit/fixtures/bitcoinmagazine_sample.xml` — captured feed sample (3 items: 2 with pubDate, 1 without; CDATA-wrapped titles; mirrors live shape verified 2026-12-16)

**Documentation updates:**
- `03-05-PLAN.md`: truths/prohibitions/tasks updated to one terms-reviewed source + drop rules; checkpoint marked RESOLVED 2026-12-17 with full decision record
- `03-RESEARCH.md` Directive 4: one approved (Bitcoin Magazine), five dropped (CoinTelegraph, Decrypt + three fail-safes); A2 RESOLVED
- `03-VALIDATION.md`: row 03-05-01 updated to "RSS parse of captured Bitcoin Magazine fixture"; Wave-0 gap updated
- `ROADMAP.md` Phase 3 Research line: "one terms-reviewed RSS source (Bitcoin Magazine) was verified live and approved for personal non-commercial v1 use"
- `STATE.md` decision log: 03-05 ToS decision recorded

## Checkpoint resolution

**Human checkpoint (blocking-human, ToS review) — RESOLVED 2026-12-17:**
- User read the publishers' Terms of Service pages
- **Bitcoin Magazine kept** — approved for personal, non-commercial v1 use only; headlines never displayed/redistributed; re-review before public/paid launch
- **CoinTelegraph dropped** — ToS prohibits automated scraping and independent content pipelines without prior written authorization
- **Decrypt dropped** — ToS explicitly bans automated collection/access and caching without prior written consent
- Decision recorded in `FeedSource` terms metadata, `DROPPED_SOURCES`, plan docs, and STATE.md

## Verification

- `pytest tests/unit/test_news.py tests/integration/test_news_db.py -q` → **30 passed**
- `pytest tests/unit -q` → **294 passed**
- `ruff check app/ingest/news.py tests/unit/test_news.py tests/integration/test_news_db.py` → **clean**
- `config/` byte-identical (`git status --porcelain config/` empty)
- Pre-existing untracked `.planning/research/.cache/` left untouched

## Deviations from original plan

- Original plan had 3 approved sources; human ToS review reduced to 1 (Bitcoin Magazine only)
- Added automatic drop rules (`evaluate_drop`, `SourceHealthTracker`, `DROPPED_SOURCES`) per user decision
- Dropped source fixtures deleted (no fixture should imply approval for a dropped publisher)
- All references to "three feeds" updated throughout docs
- Terms-review metadata now part of the source config (not just a human checkpoint)

## Next steps

Plan 09 (`jobs` worker) will schedule `news.run_news_poll` at ≥15-min cadence with the `SourceHealthTracker` instance so drops decided on one poll are honoured by later polls in the same process.

## Commits

- `8bf3e28` feat(03-05): resolve ToS checkpoint — keep Bitcoin Magazine only, add drop rules
- `1995b62` docs(03-05): update plans, research, roadmap and state for one-source ToS decision