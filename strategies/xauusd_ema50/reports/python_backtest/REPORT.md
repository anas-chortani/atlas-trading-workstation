# XAUUSD M15 EMA50 pullback - backtest report

Data: MetaQuotes-Demo MT5 server (bid OHLC + per-bar spread). Times are the data source's clock. Spread, stop slippage and commission are included.

| Metric | Value |
|---|---|
| Period | 2026-11-20 03:15 -> 2026-12-07 14:00 (1000 candles) |
| Total trades | 20 (8 buy / 12 sell) |
| Wins / losses | 7 / 13 |
| Win rate | 35.0% |
| Profit factor | 1.04 |
| Net profit | 24.00 USD (0.24%) |
| Max drawdown | 144.10 USD (1.44%) |
| Expectancy / trade | 1.20 USD |
| Average win / loss | 90.00 / -46.62 USD |
| Max consecutive losses | 3 |
| Exits | TP 7, SL 13, END 0 |

## Settings

| Setting | Value |
|---|---|
| ema_period | 50 |
| sl_usd | 5.0 |
| tp_usd | 10.0 |
| risk_percent | 0.5 |
| max_trades_per_day | 2 |
| initial_balance | 10000.0 |
| contract_size | 100.0 |
| lot_step | 0.01 |
| min_lot | 0.01 |
| max_lot | 50.0 |
| spread_usd | 0.3 |
| stop_slippage_usd | 0.05 |
| commission_per_lot_side | 0.0 |
| use_bar_spread | True |
| warmup_bars | 100 |

## Cost sensitivity (same data, fixed spread instead of the real per-bar spread)

| Spread USD | Trades | Win rate | Profit factor | Net USD | Max DD % |
|---|---|---|---|---|---|
| 0.0 | 20 | 35.0% | 1.04 | 24.00 | 1.44% |
| 0.2 | 20 | 35.0% | 1.04 | 24.00 | 1.44% |
| 0.3 | 20 | 35.0% | 1.04 | 24.00 | 1.44% |
| 0.5 | 20 | 35.0% | 1.04 | 24.00 | 1.44% |

![Equity](equity.svg)

Full trade list: [trades.csv](trades.csv).

**Limits:** 1000 M15 candles are about two weeks of gold, so the trade count is small and the result is not statistically conclusive. Candle data cannot show the order of prices inside a candle; a candle touching both SL and TP is counted as a loss. Broker spreads, swaps and slippage vary. Past results do not guarantee future profit.
