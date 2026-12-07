# SelectiveScalper 1.01 — EURUSD demo research EA

> **New in 1.01:** `InpRequireFlatAccount` (default `true` = unchanged 1.00 behaviour). Set it to `false` to let SelectiveScalper and the new **BTCUSD EA in [`AtlasBTC/`](AtlasBTC/START_HERE.md)** trade at the same time. Positions/orders on EURUSD itself still always block a new entry. Recompiled: 0 errors, 0 warnings.

Built for your **$860 USD demo account**, starting with EURUSD M5. This is a complete automatic Expert Advisor written in MQL5. Its strategy has **no established profitable edge**. It is not proven better than ProScalper or TickScalper. More indicators and better execution controls cannot establish that by themselves.

## Files and verification

- `SelectiveScalper.mq5`: complete editable source. The only dependency is MT5's bundled Standard Library.
- `SelectiveScalper.ex5`: compiled EA, ready to copy to MT5's Experts folder.
- `SelectiveScalper.log`: actual MetaEditor compilation log.
- `START_HERE.md`: this guide.

The final source compiled locally with **0 errors and 0 warnings**, using the installed MetaEditor and installed MQL5 Standard Library. Two independent code reviews checked execution, risk sizing, persistence and closed-bar signals. **No broker-data backtest, executed demo trial, or profitability validation was performed.** Compilation and review do not prove correct runtime behavior or trading performance.

Your existing Atlas application and account settings were not changed. The EA was not attached to a chart, and Algo Trading was not enabled.

## Install and test first

1. In MT5 choose **File → Open Data Folder**.
2. Open **MQL5 → Experts**. Create a folder named `SelectiveScalper` and copy the `.mq5` and `.ex5` files into it.
3. In MT5's Navigator, right-click **Expert Advisors → Refresh**. If you prefer to paste the source, press **F4**, create an Expert Advisor named `SelectiveScalper`, replace its generated code with the entire `.mq5` contents, and press **F7**.
4. Press **Ctrl+R** to open Strategy Tester. Select `SelectiveScalper`, **EURUSD**, **M5**, **Every tick based on real ticks**, **860 USD**, and your actual demo account's leverage. **UNCHECK "profit in pips for faster calculations".** It bypasses normal deposit-currency profit conversion, commission/swap calculations and margin control. A run with that option checked is not a validation of this EA's dollar returns or account-risk controls, even when real ticks and an execution delay are selected.
5. Start with the supplied defaults. Use several separate historical periods and the broker's available real-tick history. Inspect the Journal and Deals, including commission, swap and rejected orders. Stress execution delay and costs. Keep a final chronological period untouched while developing settings.
6. After testing, attach it to **one EURUSD M5 demo chart**, allow algorithmic trading in the EA's Common tab, and enable MT5's **Algo Trading** button. The terminal and connection must stay running. The chart's status explains most reasons for waiting.

Stop/remove ProScalper and TickScalper before this trial. Use a dedicated demo account without manual trades or other EAs during evaluation. This EA blocks new entries whenever **any account position or pending order** exists. It manages only positions on its chart symbol carrying its magic number.

A normal MT5 demo account still has a hosting trading server, often MetaQuotes-Demo. You can see the server name in your account's connection details. Broker symbol settings, spread, commission, leverage and server timezone affect results even on demo.

## Automatic analysis and entries

The strategy is a specific hypothesis: an established short-term trend may resume after a pullback. It is evaluated only at the start of a new M5 candle, using **completed** M5 and M15 candles.

- **Trend:** M15 EMA50 above/below EMA200, with EMA50 rising/falling over three completed M15 bars.
- **Pullback:** the previous completed M5 candle touches the EMA20 area.
- **Confirmation:** the latest completed M5 candle closes beyond the preceding candle's high/low in the trend direction. Body size and closing location must qualify, and M5 ADX/+DI/-DI must agree.
- **Volatility and price:** ATR14 must be in range; spread must be acceptable both in pips and relative to ATR; the current Bid must remain near the signal close. It will not enter after the first 15 seconds of the new candle.
- **Trade economics:** estimated spread, commission and slippage must be small enough relative to stop distance. Margin and minimum lot constraints must also pass.

It automatically opens buys and sells when all rules qualify. It can remain inactive for extended periods. Waiting is expected; do not loosen filters solely to force more trades.

This is deterministic technical analysis of MT5 prices and indicators. It has no trained AI model, external market scanner, sentiment analysis or automatic news feed. It monitors **the attached EURUSD symbol**, including broker suffixes, rather than searching all markets.

## Default risk and exits

| Setting | Default | Initially at $860 |
|---|---|---|
| Planned risk per position | 0.25% of equity | About $2.15, including estimated commission/slippage |
| Daily equity loss lock | 1% of the day's equity baseline | About $8.60 |
| Equity drawdown lock | 5% below the observed equity peak | About $43 below an $860 peak |
| Consecutive completed losses | 3 in the server day | Stops new entries for that day |
| Entries per server day | 4 maximum | Counts positions, not partial fills |
| Cooldown after a completed trade | 15 minutes | Applies after wins and losses |
| Maximum volume | 0.10 lot | Sizing usually selects less |
| New-trade margin allowance | 25% of current free margin | A ceiling, not a target |
| Stop loss | At least 1.5 ATR, beyond recent structure | Skip if required stop exceeds 2.5 ATR |
| Take profit | 1.5 times entry-to-stop price distance | Gross price ratio, before costs |
| Maximum holding time | 40 minutes | Attempts to close at the deadline |

The lot size is calculated from entry to the normalized stop in **account currency** using `OrderCalcProfit`. It adds commission and slippage reserves, rounds volume **down**, and skips entries when the minimum broker lot would exceed the budget. It also reduces the budget near daily/drawdown thresholds. The EA checks the actual fill's stop risk and tries to close if that exceeds the saved budget by more than 10%, or if broker SL/TP protection is missing.

SL and TP are included in the original market request. There is no break-even or trailing-stop adjustment in this baseline. The trade is managed every tick and on a one-second timer while connected. Close attempts can fail or be delayed; they are retried with a five-second gap. Actual losses can exceed planned risk and equity limits because of gaps, slippage, fees, disconnection or rejected closes. The deviation setting is not a guaranteed maximum fill slippage on all execution modes.

## Check these inputs against your demo server

**Session:** defaults are **07:00–19:00 broker server time**, with Friday ending at **16:00**. These are initial research settings, not optimized hours. They are neither Tunis time nor automatically adjusted London/New York sessions. Read the chart's server clock and set the hours for the period you intend to trade, including daylight-saving changes.

**Spread:** maximum 1.2 EURUSD pips and 18% of ATR. One pip is 0.0001, including on five-decimal EURUSD quotes. The deviation input is in MT5 **points**; five points means 0.5 pip on five-decimal EURUSD and 5 pips on four-decimal EURUSD. Review that input against your quote precision.

**Commission reserve:** `InpRoundTurnCommissionPerLot=7.0` means an estimated **7 account-currency units per 1.00 lot, for entry plus exit**. It is an assumption because your fee schedule is unknown. The slippage reserve is at least the configured deviation, per side. These inputs affect sizing and cost eligibility. **They do not charge synthetic costs to Strategy Tester's P&L.** Tester commissions and fills must separately reflect the trading conditions you want to evaluate. If the report shows zero commission, do not interpret it as validation for a commission-charging account.

For an explicit research cost scenario, the tester's advanced commission settings can charge **3.50 USD per 1.00 lot on entry and 3.50 USD per 1.00 lot on exit**, totaling the EA's assumed 7.00 USD round trip. Choose commission per lot, not per deal. This is an illustrative assumption, not a verified fee schedule for your demo server. With "profit in pips" unchecked, verify the resulting commission debits in the actual Deals/report. Do not add this on top of an already equivalent commission schedule.

**News:** `InpNewsTimes` is empty by default, so **no news blackout is active**. You can enter known high-impact EUR/USD release times in broker server time, for example `2026.11.10 15:30;2026.11.11 21:00` (format examples, not verified event dates). Each listed event blocks fresh entries for 20 minutes before and 15 minutes after. Existing positions retain their normal exits. The same historical list can be used in testing; no live-only calendar is silently substituted. Keep the schedule current. This does not cover unscheduled news.

`InpAllowRealAccount=false` rejects real accounts by default. Keep this research version on demo.

## Saved guards, ownership and restarts

Risk state is stored in **terminal global variables**, keyed by account login, server hash and magic number. The prefix is printed on the chart and in Experts. An exclusive file handle prevents a second instance with the same account/magic in that terminal.

- Reattaching the EA does not reset the observed peak, daily anchor, attempted signal bar or uncertain-order lock.
- A daily lock normally expires on the next server day. If a locked owned position still needs liquidation, the lock carries through midnight.
- The peak-drawdown lock stays active until deliberately reviewed/reset.
- A definite rejected entry waits for a new signal bar. An ambiguous outcome, such as timeout or a merely placed request, locks new entries persistently to avoid duplicate orders. Existing owned positions still receive management.
- Closed-position results include entry/exit commission, swap and deal fees linked to that position. Separately booked account-level charges may not be assignable to a trade, but affect account equity. Partials count as one position. Manual closes are recognized through the original position identifier.
- Mixing another strategy into the same netting position is unsupported. Use exclusive ownership of the account/symbol; magic numbers cannot reliably separate merged netting exposure.

The first daily baseline is equity when the EA is initially attached. Later days use the first observed equity on the new server day. It cannot reconstruct equity peaks or midnight equity while MT5 was stopped. The maximum drawdown is measured from its **observed** equity peaks, not the account's lifetime high. Deposits, withdrawals, credits, unrelated positions and fee bookings affect equity guards without cash-flow adjustment. Use a dedicated unchanged demo balance for comparisons.

Terminal global variables are local to this MT5 data folder and expire after four weeks without access. Moving installations, deleting globals or changing magic numbers can remove/bypass state. The duplicate-instance guard does not coordinate multiple MT5 terminals or computers. Keep one running instance.

To recover an uncertain-order lock on demo, first disable/remove the EA and inspect open positions, pending orders and deal history until the order's outcome is known. If the account is flat, use MT5 **F3** and set **only the matching `.uncertain` variable** to `0`, then reattach. Do not reset a drawdown lock to continue a losing test. For an intentional fresh demo experiment, archive its report, remove the EA, ensure the account is flat, then delete its matching state prefix; that starts new baselines and is a separate experiment.

## Evaluate behavior before evaluating returns

In a demo/tester trial, verify that:

1. Accepted orders have SL/TP and the calculated risk fits the budget, including when the broker's minimum lot would be too large.
2. The daily cap, three-loss lock, equity limits and cooldown block fresh entries as designed.
3. Restarting/reloading preserves protection and does not duplicate a signal's entry.
4. Time/session exits work, and failed closing attempts are visible in the Journal.
5. Partial fills and exits do not inflate daily trade counts or loss streaks.

Then measure **net** expectancy, profit factor, drawdown, trade count, turnover and costs on chronological periods not used to choose settings. Test multiple volatility regimes and worse spreads/commissions/delay, then forward-test unchanged settings on demo. Real-tick mode can still substitute generated ticks where broker data is missing/inconsistent. Inspect history coverage and logs.

If realistic unseen tests remain negative or inconclusive, there is no demonstrated edge. Do not infer future profit from a short winning run, the risk controls, or the compilation result.

## Primary implementation references

- [MQL5 OrderCalcProfit — results in account currency](https://www.mql5.com/en/docs/trading/ordercalcprofit)
- [MQL5 symbol properties — tick size, lot steps, stop distances and execution policies](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants)
- [MQL5 OrderCheck — successful checks and execution results are different](https://www.mql5.com/en/docs/trading/ordercheck)
- [MQL5 deal properties — position identifiers and transaction costs](https://www.mql5.com/en/docs/constants/tradingconstants/dealproperties)
- [MT5 strategy testing — real ticks, history and spread](https://www.mql5.com/en/docs/runtime/testing)
- [MT5 tester settings — disable profit-in-pips mode and configure actual commissions](https://www.metatrader5.com/en/terminal/help/algotrading/testing#settings)
- [Terminal global variables — local persistence and four-week expiration](https://www.mql5.com/en/docs/globals)
- [MetaEditor command-line compilation](https://www.metatrader5.com/en/metaeditor/help/beginning/integration_ide)
