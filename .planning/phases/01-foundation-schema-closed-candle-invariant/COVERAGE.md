# Phase 1 — API Coverage Declaration

No external API integration: Phase 1 ("Foundation, Schema & Closed-Candle Invariant") only stands up a local PostgreSQL database via Docker Compose and a Python/FastAPI health surface. It introduces **no** calls to Binance, Bybit, OKX, ccxt, Telegram, or any third-party HTTP/WebSocket API — the only network boundary is the local `postgres` Compose service. Exchange data fetching, pagination, and rate limits are explicitly deferred to Phase 2 (DATA-01, DATA-03..DATA-06); live streaming is Phase 3.

Consequently there is no request/response contract to inventory for this phase, so an API coverage matrix is intentionally omitted rather than fabricated.

Reviewed: 2026-12-06 · Requirements in scope: DATA-02, OPS-01, OPS-04.
