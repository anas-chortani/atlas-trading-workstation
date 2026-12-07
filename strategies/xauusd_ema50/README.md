# XAUUSD M15 EMA50 Pullback: Pine Script, MT5 EA, real-data backtests, CI/CD

One strategy, built exactly to the specification. All source code is plain and readable, with no DLLs, no locked files and no hidden code.

## Result first

**On real data, this strategy as specified lost money after costs. It does not meet a "demonstrated net profitability" requirement.**

| Test | Data | Trades | Win rate | Profit factor | Net | Max drawdown |
|---|---|---|---|---|---|---|
| MT5 Strategy Tester, **last ~1000 M15 candles** | MetaQuotes-Demo, **100% real ticks** (4.3M ticks), 2026.11.20 – 12.08 | 20 | 25.0% | **0.66** | **−$233.24** (−2.3%) | $423.96 (4.22% equity) |
| MT5 Strategy Tester, **full year 2026**, EA v1.00 (no risk locks) | MetaQuotes-Demo, **99% real ticks** (139.6M ticks), 2026.01.01 – 12.08 | 452 | 30.1% | **0.88** | **−$1,681.13** (−16.8%) | $2,011.22 (19.73% equity) |
| MT5 Strategy Tester, **full year 2026**, EA v1.10 with the default 10% drawdown lock | Same data, 99% real ticks | 76 | 26.3% | 0.67 | **−$891.31** (−8.9%) | $1,057.76 (10.40%) |
| Python backtest, **last 1000 M15 candles** | The same MT5 server's bars, exported with their real spread | 20 | 35.0% | 1.04 | +$24.00 (+0.24%) | $144.10 (1.44%) |

All tests start with a $10,000 balance, risk 0.5% per trade, and use SL $5 / TP $10, a maximum of 2 trades per day and one position at a time.

- **Why it loses:** with TP = 2 × SL, the strategy needs a win rate above about 35% once spread and slippage are included. Over 2026 it won 30%.
- **Why the two-week tests disagree:** 20 trades is far too few to judge anything. The year-long real-tick test (452 trades) is the meaningful one.
- **Why MT5 and Python differ on the same window:** both engines produce the **same signals at the same prices**, which was checked trade by trade. The gaps have three causes:
  - MT5 had history before the window and took two trades on 20 Nov, while Python was still warming up its EMA.
  - The EA skipped a Monday-reopen signal because the spread was above its $0.80 limit.
  - Real ticks include spread spikes that bar data cannot show.
- **What the drawdown lock did:** in v1.10 the lock fired on 26 Feb 2026, when equity was 10.4% below its peak. It then blocked the remaining 1,558 signals and capped the year's loss at −$891 instead of −$1,681. It limits the damage; it does not create an edge. The daily summaries and the whole-test signal funnel are in [reports/mt5/ema50_2026_v110_funnel.txt](reports/mt5/ema50_2026_v110_funnel.txt).
- **Full MT5 reports:** [reports/mt5/](reports/mt5/). Open `ema50_2026.htm`, `ema50_2026_v110.htm` and `ema50_last1000.htm` in a browser. They include the settings, every deal and the charts.
- **Python report:** [reports/python_backtest/REPORT.md](reports/python_backtest/REPORT.md), with the trade list and the cost sensitivity.

I did not optimise or curve-fit the rules to make the numbers look better. The specification fixes them.

## Strategy rules (identical in Pine, MQL5 and Python)

| Item | Rule |
|---|---|
| Market / timeframe | XAUUSD, M15, completed candles only |
| BUY | Previous close **above** EMA50, the candle's low **touches** EMA50, and the candle **closes above** EMA50 |
| SELL | Previous close **below** EMA50, the candle's high **touches** EMA50, and the candle **closes below** EMA50 |
| Entry | Market order at the next candle's open, with SL and TP attached to the order (broker-side from the moment it opens) |
| Stop loss / take profit | $5.00 / $10.00 price distance from the fill |
| Size | 0.5% of equity at risk. On a 100 oz contract, $10,000 → 0.10 lot. A fixed-lot mode is also available |
| Limits | At most 2 entries per broker-server day, and one position at a time |
| Not used | Grid, martingale, averaging down or any loss-recovery sizing. CI enforces this |

## 1. TradingView Pine Script: `pine/XAUUSD_EMA50_Pullback.pine`

1. In TradingView, open **Pine Editor**, paste the file, then click **Save** and **Add to chart**. Use an XAUUSD chart on **15m**, ideally your broker's own feed.
2. On the chart you get:
   - the EMA50 line
   - **BUY / SELL labels** showing the SL, TP and lot size
   - red **SL** and green **TP** lines drawn from the actual fill
   - small triangles on every raw signal
3. **Strategy Tester:** the backtest panel shows total trades, win rate, profit factor and maximum drawdown. The input *"Backtest only the last N candles"* defaults to **1000**. Spread is modelled as $0.15 per oz per side ($0.30 round turn) through the commission setting.
4. **Screenshot of the backtest settings (you need to do this):** in Strategy Tester, open **⚙ Settings → Properties** and take a screenshot together with the **Overview / Performance Summary** tab. I cannot run TradingView from here.

## 2. MT5 Expert Advisor: `mt5/XAUUSD_EMA50_Pullback.mq5` (compiled: `.ex5`)

**Install**
1. In MT5, go to **File → Open Data Folder → MQL5 → Experts**. Create a folder `XAUUSD_EMA50` and copy the `.mq5` and `.ex5` files into it.
2. In **Navigator**, click **Refresh** and drag the EA onto an **XAUUSD M15** chart. Use your broker's gold symbol: Exness Standard accounts usually add a suffix such as `XAUUSDm`.
3. Turn on **Algo Trading**.
4. Alternatively, run `tools/deploy_mt5.ps1`. It copies and compiles the EA into every installed MT5 terminal and stops with an error unless the result is "0 errors, 0 warnings".

**On/off button:** a chart button shows **EMA50 EA: ON** in green or **OFF** in red; click it to switch. The state is stored per account, symbol and magic number, so it survives restarts. When the EA is OFF:
- it takes no new trades
- it still sends signal alerts
- any open position keeps its broker-side SL and TP

**Inputs**

| Group | Inputs |
|---|---|
| Strategy | timeframe, EMA period, SL USD, TP USD, maximum trades per day |
| Position size | **Lot mode** (risk % or fixed lot), risk %, **fixed lot size**, maximum lot |
| Execution | maximum spread, deviation, magic number |
| Risk locks (v1.10) | **daily loss %** (default 2%), **maximum drawdown %** from peak equity (default 10%), reset the drawdown lock |
| Alerts | push, pop-up, sound, **daily summary** |

**Safety**
- SL and TP are sent **with** the order, then re-anchored to the real fill price.
- If the broker refuses the stops, the EA **closes the position** rather than leave it unprotected.
- Lot size is calculated with `OrderCalcProfit`, so it uses the broker's real contract size. This works on Exness, ADSS or any other broker without editing the code.
- If the broker's minimum lot would risk more than 2× the target risk, the EA skips the trade.
- The daily trade count is read from the account history, so a restart cannot reset it.
- **Daily loss lock:** no new entries for the rest of the server day once equity is `InpDailyLossPercent` below the day's starting equity.
- **Drawdown lock:** no new entries once equity is `InpMaxDrawdownPercent` below its highest value. This lock stays on, through restarts, until you set `InpResetDrawdownLock = true` once. When it fires, the EA sends a push notification. Set either input to 0 to disable that lock.
- Open positions are never closed by a lock: they keep their broker-side SL and TP.

**Signal funnel and daily summary (v1.10)**
- The EA counts every signal and what happened to it: traded, EA off, position already open, daily limit, spread too wide, lot too risky, Algo Trading off, risk lock, or order refused.
- The chart comment shows today's counts. Just after midnight (server time), the EA prints the previous day's funnel and pushes it to the phone, for example `signals=3, traded=2, skipped_daily_limit=1 | equity 9951.90`.
- In the Strategy Tester, the Journal ends with the funnel for the whole test. This tells you *why* the EA traded less than the raw signal count.

**Broker compatibility (Exness Standard, ADSS)**
- The EA uses market orders with SL and TP in the same request. The order filling mode is detected automatically (`SetTypeFillingBySymbol`).
- The "max 2 per day" limit uses **broker server time**. Exness server time is UTC+0. Check what ADSS uses.

**Demo test:**
- Done in the MT5 Strategy Tester on the **MetaQuotes-Demo** server, using real ticks. Results are in the table above.
- **Still needed:** a forward test on a live **demo account** for 1–2 weeks. Attach the EA to an Exness Standard or ADSS **demo** XAUUSD M15 chart and leave it running.

## 3. Mobile alerts that work with the phone screen off

The EA sends an MT5 **push notification** (`SendNotification`) on every entry, failure and ON/OFF change. Push notifications arrive on a locked phone with the screen off.

1. Install the **MetaTrader 5** app on the phone and log in. Open **Settings → Messages** and copy your **MetaQuotes ID**.
2. In the desktop MT5, go to **Tools → Options → Notifications**. Tick *Enable push notifications*, paste the MetaQuotes ID, and click **Test**. The phone should ring.
3. **Make it loud:**
   - **Android:** go to Settings → Apps → MetaTrader 5 → Notifications. Set the channel to **High / Urgent**, choose a loud sound, enable **Override Do Not Disturb** and allow lock-screen display.
   - **iPhone:** go to Settings → Notifications → MetaTrader 5. Turn on **Allow, Sounds, Lock Screen and Banners**. Keep the ring/silent switch on ring. iOS does not let MT5 bypass silent mode.
4. **TradingView alternative:** create an alert on the script with the condition **"Any alert() function call"** and tick **Notify on app**. The TradingView app plays the alert while the phone is locked.
5. **Video proof (you need to do this):** I cannot operate a real phone. To record it: lock the phone, click **Test** in MT5 *Tools → Options → Notifications*, and film the phone ringing with the screen off.

## 4. Python backtester: `backtest/`

- `ema50_backtest.py`: a deterministic engine using only the standard library. It follows MT5 conventions:
  - buys fill at the ask and exit at the bid; sells the reverse
  - the real per-bar spread is used when available
  - stop exits get extra slippage, and a gap through the stop fills at the open
  - a candle touching both SL and TP counts as the stop
  - it writes `REPORT.md`, `summary.json`, `trades.csv` and `equity.svg`
- `data/XAUUSD_M15_last1000_mt5.csv`: the last 1000 **completed** XAUUSD M15 bars from the MetaQuotes-Demo server, exported by `mt5/ExportBars.mq5`. It contains bid OHLC and spread in USD.
- `fetch_data.py`: an alternative source (Twelve Data). It drops weekend bars, because that feed fills the closed market with flat quotes, which are not tradable prices.

Rerun with `python strategies/xauusd_ema50/backtest/ema50_backtest.py`. Add `--spread`, `--commission` or `--balance` to change the cost and balance assumptions.

**Broker spread profile (`mt5/SpreadProfile.mq5`)**
- This read-only MT5 script reads every bid/ask tick from the last N days. It writes `MQL5/Files/XAUUSD_spread_profile.csv` with the tick count and the mean, median, 95th-percentile and maximum spread for each server hour.
- Run it on the broker the client will really use: drag it onto any chart of an Exness or ADSS **demo** terminal.
- The committed profile [data/spread_profiles/MetaQuotes-Demo_XAUUSD_30d.csv](backtest/data/spread_profiles/MetaQuotes-Demo_XAUUSD_30d.csv) comes from 8.2 million ticks over 30 days.
  - The spread is about **$0.15** for most of the day and **$0.19–0.23** in the Asian session.
  - At the **01:00 server-time rollover** it averages $0.51, has a 95th percentile of $1.07 and spiked to **$62**.
- Add `--spread-profile <csv>` to `ema50_backtest.py` or `strategy_ideas.py` to use each hour's 95th percentile as a minimum spread.
- On the year of data, this stress test moved the strategy from PF 0.86 to **0.79**, with drawdown rising from 22% to 30%. Most of the extra cost comes from trades taken around the rollover.

## 5. Machine learning: can an ML filter rescue the strategy?

**`backtest/meta_label.py`** runs a *meta-labelling* study, a well-known way to add ML on top of a rules-based strategy:
- The EMA50 rules still decide direction.
- A second model learns from past signals which ones reached TP first, and filters the new ones.
- It is trained on a **full year of real MT5 bars**: 23,000 M15 candles from 4 Dec 2025 to 7 Dec 2026, which produced 487 trades.
- Each signal is described by 12 causal features: trend, distance to EMA50, EMA slope, momentum, ATR level and regime, RSI, ADX, Bollinger-squeeze rank, candle body and hour.
- Testing is **purged walk-forward**. The model is only ever trained on trades that had already closed and only predicts later signals. The keep rule is fixed in advance, so nothing is tuned on test data.

| Out-of-sample (405 signals) | Take every signal | With ML filter |
|---|---|---|
| Trades | 405 | 212 |
| Win rate | 31.9% | 32.6% |
| Expectancy | −0.051 R | −0.030 R |
| Profit factor | 0.93 | 0.96 |

**Verdict: NOT SUPPORTED.**
- The AUC is **0.506**, essentially a coin flip.
- The probabilities were worse than simply predicting the average win rate.
- The +0.02 R improvement has a 90% interval of −0.10 to +0.13 R, so it could easily be zero.

The fold table in [reports/meta_label/REPORT.md](reports/meta_label/REPORT.md) shows why the walk-forward test matters:

| Test period | Out-of-sample AUC |
|---|---|
| Feb–Jun 2026 | **0.59 and 0.67**: looks like a real edge |
| Oct–Dec 2026 | **0.29**: worse than random |

A study that stopped in June would have "discovered" a filter that then failed. For that reason the EA has **no ML filter**: adding one would only be curve-fitting. To repeat the study after more data arrives, run `python strategies/xauusd_ema50/backtest/meta_label.py --csv <new export>`. CI reruns it on every push and fails if the committed report changes.

## 6. Other strategy ideas, tested out-of-sample: `backtest/strategy_ideas.py`

Seven rule sets were run through the same execution model on the same year of real MT5 bars:
- the client strategy
- a London-hours-only version of it
- MACD cross with an EMA200 trend filter
- MACD cross with the $1.50 SL / $1.00 TP scalper geometry used by public GitHub gold bots
- EMA9/21 crossover
- Bollinger re-entry
- 20-candle breakout

**Rules of the test**
- Every parameter is a textbook default, fixed before the run.
- The year is split by time:
  - the first two thirds are for **development**
  - the last third, **6 Aug – 7 Dec 2026**, is the **holdout**, looked at once
- An idea passes only if its development t-statistic is at least 2.5 **and** its holdout mean is above zero. The bar is strict because testing seven ideas at once makes a lucky winner likely.

| Idea | Development mean R (t) | Holdout mean R | Verdict |
|---|---|---|---|
| EMA50 pullback (client) | −0.13 (−1.73) | −0.01 | FAIL |
| EMA50 pullback, London hours | −0.11 (−1.31) | +0.06 | FAIL |
| MACD cross + EMA200 | −0.15 (−2.01) | −0.02 | FAIL |
| MACD cross, SL 1.50 / TP 1.00 | **−0.71 (−19.4)** | −0.66 | FAIL |
| EMA9/21 cross | −0.11 (−1.36) | −0.04 | FAIL |
| Bollinger re-entry | −0.20 (−3.73) | −0.12 | FAIL |
| 20-candle breakout | +0.07 (+0.93) | −0.13 | FAIL |

**What this shows**
- **No idea passed.** These simple M15 rules lose about their trading costs: the spread decides the result.
- The London filter's positive holdout is not significant: it is negative on the development data.
- The tight-geometry MACD scalper is the worst by far. A $1 target against a $0.15–0.30 spread plus slippage cannot work.
- The full table, with trade counts and win rates, is in [reports/strategy_ideas/REPORT.md](reports/strategy_ideas/REPORT.md). CI reruns the study on every push.

## 7. CI/CD (GitHub Actions)

| Workflow | Trigger | What it does |
|---|---|---|
| [`ci.yml`](../../.github/workflows/ci.yml) | Every push to `main`, every pull request, or manually | Runs the full Atlas test suite on Windows. Runs the strategy unit tests (rules, fills, sizing, daily limit, source hygiene). **Re-runs the backtest on the committed data and fails if the report changed** (reproducibility). Runs the **deliverable audit**: no DLL, no grid or recovery logic, every order has SL and TP, and the `.ex5` matches the `.mq5` it was compiled from (`BUILD_INFO.txt` hash). It also checks that the Pine script is v6 with no lookahead or repainting |
| [`release.yml`](../../.github/workflows/release.yml) | A pushed tag `xauusd-ema50-v*` | Runs all the gates above, builds `XAUUSD_EMA50_Pullback.zip` plus `SHA256SUMS.txt`, and publishes a **GitHub Release** with the backtest report as release notes |
| `tools/deploy_mt5.ps1` | Run locally (MT5 cannot run on GitHub's servers) | Copies and compiles the EA into the installed MT5 terminals. Fails unless the result is "0 errors, 0 warnings". With `-UpdateBuildInfo` it refreshes the compiled `.ex5` and the source hash that CI checks |

**Release flow:**
1. Edit the `.mq5`.
2. Run `deploy_mt5.ps1 -UpdateBuildInfo` and then `python backtest/ema50_backtest.py`.
3. Commit and push. CI must be green.
4. Run `git tag xauusd-ema50-v1.0.0 && git push --tags` to publish the release.

## Delivery checklist

| Requirement | Status |
|---|---|
| Pine Script with BUY/SELL labels, SL/TP lines and alerts | Done |
| Backtest on real data, last 1000 candles: trades, win rate, PF, maximum drawdown | Done (MT5 real ticks and Python). **TradingView settings screenshot: you need to take it** |
| MT5 EA with on/off button, lot size setting and automatic SL/TP | Done. Compiled with 0 errors and 0 warnings, run in the tester on MetaQuotes demo real ticks. v1.10 adds daily-loss and drawdown locks, plus the signal funnel and daily summary |
| Forward test on a demo account | **You need to run it** for 1–2 weeks |
| Loud mobile alert with the screen off | Done (MT5 push and TradingView app). **Video on a real phone: you need to record it** |
| Clean source: no DLL, no locked files, no hidden code | Done, and enforced by CI |
| Net profitability after realistic costs | **Not met.** PF 0.88 over 2026 on real ticks. An ML meta-filter and six alternative rule sets were tested and all failed out-of-sample |

The client owns the full project-specific source code.
