# Screening thresholds proposal — 2026-12-10

> Derived from stored data (`public.candles`) and live order-book snapshots.
> This is a **proposal**: nothing under `config/` was written. Freeze it by
> copying the values into `config/screening_thresholds.toml` in a human commit.

## Provenance

- calibrated_at: 2026-12-10
- git_sha: e66b9cc
- volume_window_end: 2026-12-09T00:00:00+00:00
- spread_samples: 3 (median of N, same burst)
- completeness_min_pct: 99
- history_min_days: 365
- volume_floor_usdt: 809257563.72
- spread_cap_bps: 2.07

## Proposed thresholds

```
threshold                    value
--------------------  ------------
volume_floor_usdt     809257563.72
spread_cap_bps                2.07
completeness_min_pct            99
history_min_days               365
```

## Per-timeframe tolerances (bps)

```
timeframe  close   open   high    low
---------  -----  -----  -----  -----
1h         20.64  20.96  25.39  34.60
4h         20.40  20.63  31.57  47.37
1d         23.61  23.11  47.47  94.86
```

## Observed sample statistics (derived bps -> frozen bps)

```
timeframe  field  derived_bps  frozen_bps
---------  -----  -----------  ----------
1h         close      20.6416     20.6416
1h         open       20.9644     20.9644
1h         high       25.3879     25.3879
1h         low        34.6021     34.6021
4h         close      20.3972     20.3972
4h         open       20.6327     20.6327
4h         high       31.5727     31.5727
4h         low        47.3668     47.3668
1d         close      23.6109     23.6109
1d         open       23.1098     23.1098
1d         high       47.4684     47.4684
1d         low        94.8617     94.8617
```

## Launch-coin volume distribution (30-day USDT quote volume)

```
coin      volume_30d
----  --------------
ADA      602,021,778
TRX      809,257,564
DOGE   1,138,725,825
BNB    2,869,147,759
XRP    4,027,285,452
SOL    7,587,755,782
ETH   23,440,316,132
BTC   60,216,504,104
```

## Launch-coin spread distribution (median snapshot, bps)

```
coin  spread_bps
----  ----------
BTC       0.0207
ETH       0.0677
BNB       0.2229
XRP       1.2431
SOL       1.6615
DOGE      2.0659
TRX       3.6907
ADA       7.7369
```

## Coin coverage (all measured coins, ineligible ones kept visible)

```
coin  role       venues      volume_30d  spread_bps  status     note                                                                    
----  ---------  ------  --------------  ----------  ---------  ------------------------------------------------------------------------
BTC   launch          3  60,216,504,104      0.0207  launch     calibration input                                                       
ETH   launch          3  23,440,316,132      0.0677  launch     calibration input                                                       
SOL   launch          3   7,587,755,782      1.6615  launch     calibration input                                                       
XRP   launch          3   4,027,285,452      1.2431  launch     calibration input                                                       
BNB   launch          3   2,869,147,759      0.2229  launch     calibration input                                                       
DOGE  launch          3   1,138,725,825      2.0659  launch     calibration input                                                       
ADA   launch          3     602,021,778      7.7369  launch     calibration input                                                       
TRX   launch          3     809,257,564      3.6907  launch     calibration input                                                       
LINK  candidate       3     632,213,275      1.3478  candidate  candidate                                                               
LTC   candidate       3     532,340,097      2.8047  candidate  candidate                                                               
AVAX  candidate       3     427,028,824      1.7490  candidate  candidate                                                               
SUI   candidate       3     794,708,996      1.6743  candidate  candidate                                                               
TON   candidate       1     679,516,237         n/a  EXCLUDED   single venue (binance only); market ended 2026-06-30; fails listed>=2of3
```

## Notes

- derived from stored data (public.candles) and live order-book snapshots; no value is invented
- volume floor = p25 of 8 launch coins' 30-day USDT quote volume on the volume-rule-winning eligible venue
- spread cap = p75 of the launch coins' median order-book spread snapshot
- tolerances = per-field percentiles of all pairwise venue price differences (reference-independent)
- close/open = p99.9; high/low = p99.5 x 1.5; floored at 5 bps with high/low no tighter than close
