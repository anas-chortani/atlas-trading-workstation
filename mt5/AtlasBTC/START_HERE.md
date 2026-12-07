# AtlasBTC 1.10 — BTCUSD demo research EA

An automatic MT5 Expert Advisor for **BTCUSD** (broker suffixes allowed), built on the same risk and persistence framework as SelectiveScalper (EURUSD). It compiled with **0 errors, 0 warnings** in the installed MetaEditor. **It has not been backtested or forward-tested. No trading edge or profit is established.** Treat it as a hypothesis to test on demo, not a money machine.

## Files

- `AtlasBTC.mq5` is the editable source.
- `AtlasBTC.ex5` is the compiled EA.
- `AtlasBTC.log` is the MetaEditor compile log.

## Why this strategy for Bitcoin

Published research on crypto mostly finds that **trend-following/time-series momentum** has historically worked better than short-term mean reversion. Bitcoin also tends to alternate between quiet **volatility compression** and sharp **expansion**. The EA therefore trades **with the higher-timeframe trend only**, and it lets winners run with a trailing stop instead of taking small fixed profits. Mean-reversion "range rejection" entries are deliberately **not** used for BTC. Liquidation cascades tend to run straight through range edges.

## Entry logic (completed candles only, default M15 signals / H1 trend)

1. **Regime:** H1 EMA50 must be above EMA200 and rising for longs (mirror for shorts). M15 EMA50 must be on the same side of M15 EMA200, and the close must be beyond M15 EMA200.
2. **Setup A, volatility-squeeze breakout:** in the last 6 closed bars, Bollinger(20,2) bandwidth fell to the lowest 20% of the previous 120 bars. The signal candle then closes beyond the **prior 20-bar Donchian** high/low. ADX must be ≥18 and rising, +DI/−DI must agree, and the body must be ≥50% of the range with the close in its outer 30%. RSI must be in 52–80 for buys or 20–48 for sells.
3. **Setup C, liquidity sweep + market-structure shift (new in 1.10):** price pulls back into the M15 EMA50 and wicks beyond a **confirmed swing low/high**. That wick takes out the stops resting there. The candle then closes back inside (a swing failure). Within 3 candles, a strong candle closes beyond the local structure (a market-structure shift). The stop goes beyond the sweep wick. The swing must be confirmed by 3 candles on each side that closed *before* the sweep, so the setup never uses future candles.
4. **Setup B, trend pullback:** the previous candle touched EMA20. The signal candle closes back in the trend direction beyond the previous candle's high/low, with ADX/DI/RSI agreement.
5. **Filters that block entries:**
   - ATR% must be within 0.08–1.5% of price.
   - **Volatility shock:** ATR above 2.5× its 100-bar median pauses entries.
   - Spread must be ≤0.06% of price and ≤0.25 ATR.
   - Estimated costs must be ≤25% of the stop.
   - The signal candle must be ≤3.5 ATR, so there is no chasing.
   - The entry price must still be near the signal close.
   - No entries within ±20 minutes of server midnight (rollover, when spreads widen).
   - Optional manual news blackout times.

## Exits

| Item | Default |
|---|---|
| Stop loss | max(1.5 ATR, beyond the setup swing + 0.2 ATR). Skipped if it would exceed 3 ATR |
| Take profit | 2.5R (trend-following needs larger winners) |
| TP1 partial (new) | At +1R, close 50% of the volume once, if the position is at least 2× the minimum lot |
| Break-even | At +1R, the SL moves to entry + spread + slippage buffer. A trade too small to split still gets break-even |
| Trailing | From +1.5R, an ATR chandelier: highest high (or lowest low) since entry − 2.5 ATR. It only ever tightens |
| Time stop | 24 hours |

## Risk defaults (tuned for a small demo, about $860)

| Setting | Default |
|---|---|
| Risk per trade | 0.50% of equity |
| Min-lot override | If the broker's 0.01 BTC minimum lot exceeds the budget, it trades only if that risk is ≤ **1.0%** of equity. Otherwise it skips the trade |
| Daily loss lock | 2% · **Peak drawdown lock** 8% · **3 consecutive losses** stops the day |
| Max trades/day | 4 · **Cooldown** 30 min · **Max lots** 0.10 · **Margin use** ≤30% of free margin |
| Margin level guard (new) | Skips a new entry if it would push the account margin level below **250%** |
| Real accounts | Rejected unless `InpAllowRealAccount=true` |

At around $90,000 BTC, a 0.01-lot stop of about $400 risks about $4. On an $860 account that is about 0.47%. Check this against your broker's contract size: some brokers' 1 lot ≠ 1 BTC. The EA sizes with `OrderCalcProfit`, so it uses the broker's real contract either way.

## Small accounts (read this)

On a **$60 account**, a 0.01-lot BTC trade with a $400 stop risks about $4, which is about **7% of equity per trade**. The EA's hard ceiling is 3% (`InpMinLotRiskCapPercent`), so on an account that size it will usually **skip every setup**. That is deliberate. Funding the demo to a few hundred dollars, or accepting that it waits, is safer than removing the cap. Two or three open 0.01-lot BTC buys can lose most of a $60 account in a normal intraday move, even with a 250% margin level.

## Install and test

1. MT5 → **File → Open Data Folder → MQL5 → Experts**. Create a folder named `AtlasBTC` and copy `AtlasBTC.mq5` and `AtlasBTC.ex5` into it. Then go to **Navigator → Expert Advisors → Refresh**.
2. **Strategy Tester (Ctrl+R):**
   - Select AtlasBTC, your broker's BTCUSD, **M15**, and **Every tick based on real ticks**, with your deposit and leverage.
   - **Uncheck "profit in pips"**.
   - Test several separate periods: a bull trend, a bear trend and a choppy range.
   - Keep the last few months untouched as a final check.
   - Stress spread and delay.
3. Check the Journal: every entry prints which setup fired (`Squeeze breakout BUY`, `Trend pullback SELL`...), plus its SL, TP and risk budget.
4. Then attach it to **one BTCUSD M15 demo chart**. Enable Algo Trading and let it run **unchanged** for weeks before judging it.

## Running together with SelectiveScalper (EURUSD)

- AtlasBTC blocks entries only when a position or order already exists **on its own symbol**. Set `InpRequireFlatAccount=true` if you want a dedicated-account mode.
- SelectiveScalper 1.01 has a new input, `InpRequireFlatAccount`. It defaults to `true`, the original behaviour, which blocks EURUSD entries while a BTC trade is open. Set it to `false` to let both EAs trade at the same time.
- Use different magic numbers (the defaults already differ).
- Daily-loss and drawdown locks read **account equity**, so a loss in one EA also tightens the other. This is conservative by design.

## Settings to review for your broker

- **Server time:** the rollover window and the optional hours use broker server time.
- **Weekends:** `InpTradeWeekends=true`. Crypto trades 24/7, but some brokers close BTC CFDs or widen spreads at weekends. Set it to `false` if your broker's spreads widen too much.
- **Deviation:** `InpDeviationPoints=1500` is $15 on a 2-digit quote. Recalculate it for your quote's digits.
- **Commission:** 0 by default, because most BTC CFDs are spread-only. Set your real round-turn commission per lot.
- **News:** add US CPI, FOMC and NFP times (server time) in `InpNewsTimes`, using the format `2026.12.10 15:30;2026.12.17 21:00`.
- **Swap/financing:** BTC CFDs often charge large overnight financing. That is why the 24-hour time stop exists. Check your broker's swap.

## State and safety (same model as SelectiveScalper)

Risk state persists in terminal global variables with the prefix `ABTC1.<login>.<server-hash>.<magic>`, which is shown on the chart.

- Re-attaching the EA does not reset locks.
- An ambiguous order result (timeout) locks entries until you inspect it. Positions are still managed while locked.
- To recover, make the account flat on demo. Then, in F3, set only the matching `.uncertain` variable to 0.
- Never reset a drawdown lock just to keep trading a losing test.

## Evaluate honestly

Judge only **net** results on periods you did not use to choose settings: expectancy, profit factor, max drawdown, trade count, and costs including swap. A trend-following system has many small losses and a few large wins. Long flat or losing stretches are normal, and they are also exactly what a strategy with no edge looks like. If out-of-sample results are negative or inconclusive, there is no demonstrated edge.
