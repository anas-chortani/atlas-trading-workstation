# XAUUSD M15 strategy ideas - out-of-sample test

Data: MetaQuotes-Demo M15 bid bars with the real per-bar spread, 23000 candles. Development 2025-12-04 17:30 -> 2026-08-06 12:00; holdout 2026-08-06 12:00 -> 2026-12-07 13:45 (server time).

Same execution model as the main backtest: next-open entry, real spread, stop slippage 0.05 USD, SL counted first when a candle touches both, max 2 entries per day, one position at a time. Parameters are textbook defaults fixed before the test. Results are per trade in R (profit / planned risk).

**Pass rule:** development t-statistic >= 2.5 AND holdout mean R > 0.

| Idea | Rule | Dev trades | Dev win | Dev mean R | Dev t | Holdout trades | Holdout win | Holdout mean R | Holdout t | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| ema50_pullback | Client strategy: EMA50 pullback, SL 5 / TP 10 (baseline) | 324 | 29.3% | -0.1322 | -1.73 | 163 | 33.1% | -0.0128 | -0.12 | **FAIL** |
| ema50_london | Same rule, signals only in London hours (server 10:00-18:59) | 255 | 29.8% | -0.1129 | -1.31 | 118 | 35.6% | 0.0614 | 0.46 | **FAIL** |
| macd_cross_trend | MACD(12,26,9) cross with EMA200 trend filter, SL 5 / TP 10 | 326 | 28.5% | -0.1513 | -2.01 | 164 | 32.9% | -0.0189 | -0.17 | **FAIL** |
| macd_cross_tight | MACD cross, scalper geometry SL 1.50 / TP 1.00 | 342 | 19.3% | -0.7053 | -19.41 | 174 | 21.8% | -0.6621 | -12.4 | **FAIL** |
| ema_9_21_cross | EMA9 / EMA21 crossover, SL 5 / TP 10 | 324 | 30.6% | -0.1082 | -1.36 | 162 | 32.1% | -0.0438 | -0.4 | **FAIL** |
| bollinger_reversion | Bollinger(20,2) re-entry, SL 5 / TP 5 | 342 | 40.4% | -0.1989 | -3.73 | 174 | 44.3% | -0.1205 | -1.59 | **FAIL** |
| donchian_breakout | 20-candle close breakout, SL 5 / TP 10 | 342 | 36.0% | 0.0725 | 0.93 | 174 | 29.3% | -0.1278 | -1.23 | **FAIL** |

**Result:** no idea passed.

**How to read this:** a mean R near -0.1 to -0.3 means the rule loses about the trading costs: it has no edge, and the spread decides the result. Seven ideas were tested, so one could look good by luck; that is why the bar is a t-statistic of 2.5 on development data plus a positive untouched holdout. Even a PASS would need a forward demo test on the client's broker before real money.
