# Scripts

- `connectivity_test.py` — run from the local machine before Phase 2 and on the VPS on day one before Phase 7, to confirm Bybit, OKX and Binance public candle data are reachable for all 8 launch coins (stdlib only, no API keys).
- `verify_ingest.py` — repeatable data-faithfulness gate, read-only. Compares a stored Binance bar to Binance's own monthly archive (`data.binance.vision`) with `ccxt` out of the loop, proves every venue's quote-volume column is USDT-denominated (`idx / (base × close) ≈ 1`), and rebuilds OKX daily bars from their 24 hourly bars on DST dates. Exit 0 only when every check passes.
- `verify_roles.sql` — role/grant assertions for the ingest/app accounts.
- `init-env.sh` — local env bootstrap.
