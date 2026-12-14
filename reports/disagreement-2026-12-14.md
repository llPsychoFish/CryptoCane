# Cross-exchange disagreement report — 2026-12-14

> Every number below is derived from stored candles (`public.candles`) and the
> committed config. Volume is never compared; a gap is missing data, never a
> price disagreement.

## Stamps

- generated_at: 2026-12-14
- git_sha: 685dccc
- thresholds_calibrated_at: 2026-12-10
- reference_hash: 8d841259f18f
- thresholds_hash: 5f791921b9fc
- config_fingerprint: reference=8d841259f18f universe=3fffb7ccbe9e thresholds=5f791921b9fc

## Summary (per coin and timeframe)

```
coin       tf  compared  agree  flagged  gaps  suspects                     fields                             
---------  --  --------  -----  -------  ----  ---------------------------  -----------------------------------
ADA/USDT   1d       728    720        8     0  binance:2,bybit:2            open:2,high:2,low:3,close:2        
ADA/USDT   1h     17472  17288      184     0  binance:25,bybit:38,okx:7    open:54,high:47,low:42,close:54    
ADA/USDT   4h      4368   4318       50     0  binance:9,bybit:7            open:17,high:12,low:13,close:11    
AVAX/USDT  1d       728    717       11     0  binance:2,bybit:1,okx:2      open:2,high:4,low:3,close:3        
AVAX/USDT  1h     17472  17263      209     0  binance:35,bybit:38,okx:23   open:71,high:58,low:45,close:72    
AVAX/USDT  4h      4368   4311       57     0  binance:14,bybit:9,okx:5     open:15,high:18,low:10,close:19    
BNB/USDT   1d       728    723        5     0  binance:3                    high:4,low:1                       
BNB/USDT   1h     17472  17331      141     0  binance:29,bybit:35,okx:25   open:22,high:84,low:42,close:21    
BNB/USDT   4h      4368   4325       43     0  binance:7,bybit:12,okx:10    open:8,high:21,low:10,close:7      
BTC/USDT   1d       728    725        3     0  binance:1                    high:1,low:2                       
BTC/USDT   1h     17472  17444       28     0  binance:21,bybit:7           open:4,high:13,low:18,close:4      
BTC/USDT   4h      4368   4356       12     0  binance:8,bybit:1            high:7,low:5                       
DOGE/USDT  1d       728    721        7     0  binance:1,okx:2              open:1,high:3,low:3,close:1        
DOGE/USDT  1h     17472  17381       91     0  binance:33,bybit:10,okx:17   open:6,high:41,low:53,close:5      
DOGE/USDT  4h      4368   4334       34     0  binance:17,bybit:5,okx:4     open:1,high:16,low:17,close:1      
ETH/USDT   1d       728    723        5     0  binance:2,bybit:2            high:1,low:5                       
ETH/USDT   1h     17472  17425       47     0  binance:31,bybit:4,okx:2     open:2,high:18,low:32,close:1      
ETH/USDT   4h      4368   4352       16     0  binance:10,bybit:4,okx:1     high:8,low:10                      
LINK/USDT  1d       728    722        6     0  binance:1,bybit:1            open:2,high:2,low:2,close:2        
LINK/USDT  1h     17472  17296      176     0  binance:42,bybit:33,okx:17   open:37,high:75,low:54,close:37    
LINK/USDT  4h      4368   4319       49     0  binance:12,bybit:9,okx:6     open:11,high:20,low:12,close:11    
LTC/USDT   1d       728    722        6     0  binance:5                    high:4,low:2                       
LTC/USDT   1h     17472  17327      145     0  binance:61,bybit:29,okx:11   open:12,high:79,low:62,close:9     
LTC/USDT   4h      4368   4324       44     0  binance:24,bybit:7,okx:2     open:3,high:26,low:13,close:3      
SOL/USDT   1d       728    718       10     0  binance:3,bybit:2,okx:2      open:3,high:3,low:3,close:3        
SOL/USDT   1h     17472  17375       97     0  binance:39,bybit:33,okx:20   open:22,high:44,low:48,close:25    
SOL/USDT   4h      4368   4340       28     0  binance:16,bybit:7,okx:4     open:5,high:12,low:12,close:5      
SUI/USDT   1d       728    714       14     0  binance:11,bybit:1           high:6,low:8                       
SUI/USDT   1h     17472  17198      274     0  binance:118,bybit:29,okx:29  open:11,high:136,low:135,close:9   
SUI/USDT   4h      4368   4267      101     0  binance:58,bybit:4,okx:9     open:4,high:47,low:50,close:3      
TRX/USDT   1d       728    710       18     0  binance:1,bybit:7,okx:3      open:4,high:8,low:7,close:5        
TRX/USDT   1h     17472  17163      309     0  binance:38,bybit:138,okx:84  open:138,high:133,low:142,close:146
TRX/USDT   4h      4368   4284       84     0  binance:8,bybit:38,okx:19    open:34,high:29,low:29,close:36    
XRP/USDT   1d       728    724        4     0  okx:2                        open:1,low:3,close:1               
XRP/USDT   1h     17472  17377       95     0  binance:38,bybit:13,okx:7    open:6,high:44,low:53,close:5      
XRP/USDT   4h      4368   4339       29     0  binance:12,bybit:2,okx:2     open:2,high:8,low:18,close:3       
```

## Flag rate per timeframe

```
timeframe  flagged  compared  bar rate  pair rate  pair benchmark  ratio
---------  -------  --------  --------  ---------  --------------  -----
1h            1796    209664   0.8566%    0.1525%         0.1525%  1.00x
4h             547     52416   1.0436%    0.1707%         0.1707%  1.00x
1d              97      8736   1.1103%    0.1936%         0.1936%  1.00x
```

Rough per-pair band: ~0.1%-0.5% (secondary). `pair rate` is the exact
like-for-like observed fraction, `pair benchmark` is the calibration
exceedance fraction, and `ratio` is observed/benchmark.

A bar is flagged when **any** field's venue pair disagrees, so the bar-level
rate is a union over four fields and up to three venue pairs and is expected
to be higher than the per-pair benchmark. The benchmark test is the pairwise
table below, where like is compared with like.

```
timeframe  field   pairs  over  observed  benchmark  ratio
---------  -----  ------  ----  --------  ---------  -----
1h         open   628992   626   0.0995%    0.0995%  1.00x
1h         high   628992  1332   0.2118%    0.2118%  1.00x
1h         low    628992  1254   0.1994%    0.1994%  1.00x
1h         close  628992   624   0.0992%    0.0992%  1.00x
4h         open   157248   158   0.1005%    0.1005%  1.00x
4h         high   157248   407   0.2588%    0.2588%  1.00x
4h         low    157248   353   0.2245%    0.2245%  1.00x
4h         close  157248   156   0.0992%    0.0992%  1.00x
1d         open    26208    26   0.0992%    0.0992%  1.00x
1d         high    26208    73   0.2785%    0.2785%  1.00x
1d         low     26208    77   0.2938%    0.2938%  1.00x
1d         close   26208    27   0.1030%    0.1030%  1.00x
```

## Clustering

### Most-flagged bars

```
rank  open_time                  coin       tf  findings  suspects  fields             
----  -------------------------  ---------  --  --------  --------  -------------------
   1  2025-01-19T22:00:00+00:00  SOL/USDT   1h         4  okx       close,high,low,open
   2  2025-01-19T23:00:00+00:00  SOL/USDT   1h         4  okx       close,high,low,open
   3  2025-01-20T00:00:00+00:00  SOL/USDT   1h         4  okx       close,high,low,open
   4  2025-02-21T19:00:00+00:00  LTC/USDT   1h         4  bybit     close,high,low,open
   5  2025-02-22T01:00:00+00:00  AVAX/USDT  1h         4  bybit     close,high,low,open
   6  2025-09-07T01:00:00+00:00  TRX/USDT   1h         4  binance   close,high,low,open
   7  2025-09-07T02:00:00+00:00  TRX/USDT   1h         4  binance   close,high,low,open
   8  2025-10-10T22:00:00+00:00  ADA/USDT   1h         4  binance   close,high,low,open
   9  2025-10-10T22:00:00+00:00  AVAX/USDT  1h         4  no-blame  close,high,low,open
  10  2025-10-10T22:00:00+00:00  DOGE/USDT  1h         4  binance   close,high,low,open
```

### Most-flagged calendar days

```
rank  day         findings
----  ----------  --------
   1  2026-10-31       167
   2  2025-10-10       143
   3  2026-10-30       138
   4  2025-10-11        74
   5  2025-02-03        67
   6  2025-02-21        65
   7  2026-11-01        53
   8  2025-02-22        52
   9  2025-01-20        38
  10  2026-09-01        36
```

### Flagged bars by hour (UTC)

1d bars open at 00:00 and 4h bars at 00/04/08/12/16/20 by construction; read
the 1h column for alignment bugs.

```
hour    1h   4h  1d
-----  ---  ---  --
00:00   74   88  97
01:00   75    0   0
02:00   80    0   0
03:00   63    0   0
04:00   51   93   0
05:00   62    0   0
06:00   72    0   0
07:00   71    0   0
08:00   85   73   0
09:00   64    0   0
10:00   60    0   0
11:00   58    0   0
12:00  100  105   0
13:00   74    0   0
14:00   76    0   0
15:00   94    0   0
16:00   83   83   0
17:00   78    0   0
18:00   86    0   0
19:00   52    0   0
20:00   67  105   0
21:00   84    0   0
22:00  101    0   0
23:00   86    0   0
```

### Findings by named venue and timeframe

```
suspect   timeframe  findings
--------  ---------  --------
no-blame  1h             1112
binance   1h              510
bybit     1h              407
no-blame  4h              260
okx       1h              242
binance   4h              195
bybit     4h              105
okx       4h               62
no-blame  1d               53
binance   1d               32
bybit     1d               16
okx       1d               11
```

## October 2026 check (Binance)

- window: 2026-10-01T00:00:00+00:00 .. 2026-11-01T00:00:00+00:00 (end exclusive)
- compared bars (Binance + at least one other venue): 11532
- bars naming Binance as suspect: 38
- Binance venue pairs over tolerance: 575
- maximum Binance divergence: 546.4632 bps on `low` at 2026-10-29T23:00:00+00:00
- finding: Binance is named as the odd venue out in this window.

## Named suspects (details)

- 2025-01-19T22:00:00+00:00 SOL/USDT 1h close: suspect (okx)
- 2025-01-19T22:00:00+00:00 SOL/USDT 1h high: suspect (okx)
- 2025-01-19T22:00:00+00:00 SOL/USDT 1h low: suspect (okx)
- 2025-01-19T22:00:00+00:00 SOL/USDT 1h open: suspect (okx)
- 2025-01-19T23:00:00+00:00 SOL/USDT 1h close: suspect (okx)
- 2025-01-19T23:00:00+00:00 SOL/USDT 1h high: suspect (okx)
- 2025-01-19T23:00:00+00:00 SOL/USDT 1h low: ambiguous (no-blame)
- 2025-01-19T23:00:00+00:00 SOL/USDT 1h open: suspect (okx)
- 2025-01-20T00:00:00+00:00 SOL/USDT 1h close: suspect (okx)
- 2025-01-20T00:00:00+00:00 SOL/USDT 1h high: suspect (okx)
- 2025-01-20T00:00:00+00:00 SOL/USDT 1h low: ambiguous (no-blame)
- 2025-01-20T00:00:00+00:00 SOL/USDT 1h open: suspect (okx)
- 2025-02-21T19:00:00+00:00 LTC/USDT 1h close: suspect (bybit)
- 2025-02-21T19:00:00+00:00 LTC/USDT 1h high: suspect (bybit)
- 2025-02-21T19:00:00+00:00 LTC/USDT 1h low: ambiguous (no-blame)
- 2025-02-21T19:00:00+00:00 LTC/USDT 1h open: suspect (bybit)
- 2025-02-22T01:00:00+00:00 AVAX/USDT 1h close: suspect (bybit)
- 2025-02-22T01:00:00+00:00 AVAX/USDT 1h high: suspect (bybit)
- 2025-02-22T01:00:00+00:00 AVAX/USDT 1h low: suspect (bybit)
- 2025-02-22T01:00:00+00:00 AVAX/USDT 1h open: suspect (bybit)
- 2025-09-07T01:00:00+00:00 TRX/USDT 1h close: ambiguous (no-blame)
- 2025-09-07T01:00:00+00:00 TRX/USDT 1h high: ambiguous (no-blame)
- 2025-09-07T01:00:00+00:00 TRX/USDT 1h low: ambiguous (no-blame)
- 2025-09-07T01:00:00+00:00 TRX/USDT 1h open: suspect (binance)
- 2025-09-07T02:00:00+00:00 TRX/USDT 1h close: suspect (binance)
- 2025-09-07T02:00:00+00:00 TRX/USDT 1h high: suspect (binance)
- 2025-09-07T02:00:00+00:00 TRX/USDT 1h low: ambiguous (no-blame)
- 2025-09-07T02:00:00+00:00 TRX/USDT 1h open: suspect (binance)
- 2025-10-10T22:00:00+00:00 ADA/USDT 1h close: suspect (binance)
- 2025-10-10T22:00:00+00:00 ADA/USDT 1h high: suspect (binance)
- 2025-10-10T22:00:00+00:00 ADA/USDT 1h low: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 ADA/USDT 1h open: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 AVAX/USDT 1h close: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 AVAX/USDT 1h high: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 AVAX/USDT 1h low: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 AVAX/USDT 1h open: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 DOGE/USDT 1h close: suspect (binance)
- 2025-10-10T22:00:00+00:00 DOGE/USDT 1h high: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 DOGE/USDT 1h low: suspect (binance)
- 2025-10-10T22:00:00+00:00 DOGE/USDT 1h open: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 LINK/USDT 1h close: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 LINK/USDT 1h high: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 LINK/USDT 1h low: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 LINK/USDT 1h open: suspect (binance)
- 2025-10-10T22:00:00+00:00 LTC/USDT 1h close: suspect (okx)
- 2025-10-10T22:00:00+00:00 LTC/USDT 1h high: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 LTC/USDT 1h low: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 LTC/USDT 1h open: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 SOL/USDT 1h close: suspect (binance)
- 2025-10-10T22:00:00+00:00 SOL/USDT 1h high: suspect (binance)
- 2025-10-10T22:00:00+00:00 SOL/USDT 1h low: suspect (bybit)
- 2025-10-10T22:00:00+00:00 SOL/USDT 1h open: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 SUI/USDT 1h close: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 SUI/USDT 1h high: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 SUI/USDT 1h low: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 SUI/USDT 1h open: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 XRP/USDT 1h close: suspect (binance)
- 2025-10-10T22:00:00+00:00 XRP/USDT 1h high: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 XRP/USDT 1h low: ambiguous (no-blame)
- 2025-10-10T22:00:00+00:00 XRP/USDT 1h open: ambiguous (no-blame)
- 2025-10-10T23:00:00+00:00 ADA/USDT 1h close: ambiguous (no-blame)
- 2025-10-10T23:00:00+00:00 ADA/USDT 1h high: suspect (binance)
- 2025-10-10T23:00:00+00:00 ADA/USDT 1h low: suspect (binance)
- 2025-10-10T23:00:00+00:00 ADA/USDT 1h open: suspect (binance)
- 2025-10-10T23:00:00+00:00 AVAX/USDT 1h close: suspect (okx)
- 2025-10-10T23:00:00+00:00 AVAX/USDT 1h high: suspect (okx)
- 2025-10-10T23:00:00+00:00 AVAX/USDT 1h low: suspect (okx)
- 2025-10-10T23:00:00+00:00 AVAX/USDT 1h open: ambiguous (no-blame)
- 2025-10-10T23:00:00+00:00 DOGE/USDT 1h close: suspect (okx)
- 2025-10-10T23:00:00+00:00 DOGE/USDT 1h high: ambiguous (no-blame)
- 2025-10-10T23:00:00+00:00 DOGE/USDT 1h low: ambiguous (no-blame)
- 2025-10-10T23:00:00+00:00 DOGE/USDT 1h open: suspect (binance)
- 2025-10-10T23:00:00+00:00 LINK/USDT 1h close: ambiguous (no-blame)
- 2025-10-10T23:00:00+00:00 LINK/USDT 1h high: ambiguous (no-blame)
- 2025-10-10T23:00:00+00:00 LINK/USDT 1h low: ambiguous (no-blame)
- 2025-10-10T23:00:00+00:00 LINK/USDT 1h open: ambiguous (no-blame)
- 2025-10-10T23:00:00+00:00 SOL/USDT 1h close: suspect (binance)
- 2025-10-10T23:00:00+00:00 SOL/USDT 1h high: ambiguous (no-blame)
- 2025-10-10T23:00:00+00:00 SOL/USDT 1h low: suspect (binance)
- 2025-10-10T23:00:00+00:00 SOL/USDT 1h open: suspect (binance)
- 2025-10-10T23:00:00+00:00 XRP/USDT 1h close: suspect (okx)
- 2025-10-10T23:00:00+00:00 XRP/USDT 1h high: ambiguous (no-blame)
- 2025-10-10T23:00:00+00:00 XRP/USDT 1h low: ambiguous (no-blame)
- 2025-10-10T23:00:00+00:00 XRP/USDT 1h open: suspect (binance)
- 2025-10-11T00:00:00+00:00 DOGE/USDT 1h close: suspect (okx)
- 2025-10-11T00:00:00+00:00 DOGE/USDT 1h high: ambiguous (no-blame)
- 2025-10-11T00:00:00+00:00 DOGE/USDT 1h low: suspect (okx)
- 2025-10-11T00:00:00+00:00 DOGE/USDT 1h open: suspect (okx)
- 2025-10-11T00:00:00+00:00 LINK/USDT 1h close: suspect (binance)
- 2025-10-11T00:00:00+00:00 LINK/USDT 1h high: suspect (binance)
- 2025-10-11T00:00:00+00:00 LINK/USDT 1h low: suspect (binance)
- 2025-10-11T00:00:00+00:00 LINK/USDT 1h open: ambiguous (no-blame)
- 2025-10-11T00:00:00+00:00 SUI/USDT 1h close: ambiguous (no-blame)
- 2025-10-11T00:00:00+00:00 SUI/USDT 1h high: suspect (binance)
- 2025-10-11T00:00:00+00:00 SUI/USDT 1h low: suspect (binance)
- 2025-10-11T00:00:00+00:00 SUI/USDT 1h open: ambiguous (no-blame)
- 2026-01-31T17:00:00+00:00 TRX/USDT 1h close: suspect (bybit)
- 2026-01-31T17:00:00+00:00 TRX/USDT 1h high: suspect (bybit)
- 2026-01-31T17:00:00+00:00 TRX/USDT 1h low: ambiguous (no-blame)
- 2026-01-31T17:00:00+00:00 TRX/USDT 1h open: suspect (bybit)
- … 2905 more finding(s) omitted by --max-details 100

## Gaps (not disagreements)

No gaps: every compared bar had all venues present.

## Caption

- `flagged` counts each compared bar once when at least one field is non-agree.
- `observed` is `disagreeing venue pairs / checked venue pairs`, the same
  pairwise quantity the tolerances were calibrated from; `benchmark` is the
  exact calibration exceedance fraction for that timeframe/field.
- Tolerances are read from the committed config; this report never changes one.
- Gaps are missing bars, listed separately and never counted as disagreements.
