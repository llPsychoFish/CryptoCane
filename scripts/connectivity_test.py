#!/usr/bin/env python3
"""CryptoCane public-market-data connectivity smoke test.

Run from the local machine before Phase 2, and on the VPS on day one
before building anything there (before Phase 7). Compares public candle
access for the 8 launch coins on Bybit, OKX and Binance.

No API keys, no dependencies outside the Python standard library.
Records per exchange:
  - whether the request succeeded (status + candle count)
  - the exchange-native symbol format actually used
  - how many candles one request returns
  - any rate-limit headers the exchange exposes

Binance is retried against data-api.binance.vision if the primary
api.binance.com host is blocked.

Usage:
    python3 scripts/connectivity_test.py
    CONNECTIVITY_OUT=/path/to/results.json python3 scripts/connectivity_test.py
"""
import json
import os
import time
import urllib.error
import urllib.request

COINS = ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "TRX"]
UA = "CryptoCane-connectivity/1.0 (smoke test)"
OUT = os.environ.get("CONNECTIVITY_OUT", "/tmp/opencode/connectivity_results.json")
RATE_KEYS = ("x-bapi", "x-mbx", "ratelimit", "retry-after")


def get(url, timeout=20):
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "application/json"}
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers.items()), r.read(), time.time() - t0, None
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers.items()), e.read(), time.time() - t0, str(e)
    except Exception as e:  # noqa: BLE001 - report, don't crash the sweep
        return None, {}, b"", time.time() - t0, repr(e)


def extract_rate(headers):
    out = {}
    for k, v in headers.items():
        lk = k.lower()
        if any(t in lk for t in RATE_KEYS):
            out[k] = v
    return out


def parse_bybit(raw):
    j = json.loads(raw)
    rows = j.get("result", {}).get("list", [])
    # Bybit returns newest first: [start, open, high, low, close, volume, turnover]
    return len(rows), (rows[-1][0] if rows else None), (rows[0][0] if rows else None), j.get("retMsg")


def parse_okx(raw):
    j = json.loads(raw)
    rows = j.get("data", [])
    # OKX returns newest first: [ts, open, high, low, close, vol, volCcy, volCcyQuote, confirm]
    return len(rows), (rows[-1][0] if rows else None), (rows[0][0] if rows else None), j.get("msg")


def parse_binance(raw):
    j = json.loads(raw)
    rows = j if isinstance(j, list) else []
    # Binance returns oldest first: [openTime, open, high, low, close, volume, closeTime, ...]
    return len(rows), (rows[0][0] if rows else None), (rows[-1][0] if rows else None), None


EXCHANGES = [
    (
        "Bybit",
        "https://api.bybit.com/v5/market/kline?category=spot&symbol={sym}USDT&interval=60&limit=200",
        parse_bybit,
        "{sym}USDT",
    ),
    (
        "OKX",
        "https://www.okx.com/api/v5/market/candles?instId={sym}-USDT&bar=1H&limit=300",
        parse_okx,
        "{sym}-USDT",
    ),
    (
        "Binance",
        "https://api.binance.com/api/v3/klines?symbol={sym}USDT&interval=1h&limit=500",
        parse_binance,
        "{sym}USDT",
    ),
]


def sweep(exchanges, results):
    for name, tpl, parser, symbol_fmt in exchanges:
        print(f"\n## {name}  (symbol format: {symbol_fmt.format(sym='BTC')})")
        per = {}
        for coin in COINS:
            url = tpl.format(sym=coin)
            status, hdrs, raw, dt, err = get(url)
            rec = {"status": status, "ms": round(dt * 1000), "error": err}
            if status == 200:
                try:
                    count, oldest, newest, msg = parser(raw)
                    rec.update(
                        {
                            "candles": count,
                            "oldest_ms": oldest,
                            "newest_ms": newest,
                            "ret_msg": msg,
                        }
                    )
                except Exception as e:  # noqa: BLE001
                    rec["parse_error"] = repr(e)
                    rec["body_prefix"] = raw[:160].decode("utf-8", "replace")
            else:
                rec["body_prefix"] = raw[:200].decode("utf-8", "replace")
            rec["rate"] = extract_rate(hdrs)
            per[coin] = rec
            ok = "OK" if status == 200 and rec.get("candles", 0) > 0 else "FAIL"
            print(
                f"  {coin:5} {ok:4} status={status} candles={rec.get('candles', '-')} ms={rec['ms']}"
            )
            if ok == "FAIL":
                print(f"        err={err} body={rec.get('body_prefix', '')[:140]}")
        results[name] = per
    return results


def main():
    results = sweep(EXCHANGES, {})

    blocked = [c for c, r in results["Binance"].items() if r.get("status") != 200]
    if blocked:
        print("\n## Binance fallback: data-api.binance.vision")
        results["BinanceFallback"] = sweep(
            [
                (
                    "BinanceFallback",
                    "https://data-api.binance.vision/api/v3/klines?symbol={sym}USDT&interval=1h&limit=500",
                    parse_binance,
                    "{sym}USDT",
                )
            ],
            {},
        )["BinanceFallback"]

    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(results, f, indent=2)

    failed = sum(
        1
        for ex, per in results.items()
        for rec in per.values()
        if rec.get("status") != 200 or rec.get("candles", 0) == 0
    )
    total = sum(len(per) for per in results.values())
    print(f"\nSaved {OUT}")
    print(f"Result: {total - failed}/{total} requests OK")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
