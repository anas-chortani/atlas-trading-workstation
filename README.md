# Atlas Premium — market analysis workstation

**Markets:** Forex pairs, gold (XAU/USD) and Bitcoin (BTC/USD).

Double-click **start.cmd**, then open **http://127.0.0.1:8848/**. Reopening the launcher reuses this workspace. Python 3.12 or newer is required; this PC has a prepared environment. Atlas has no third-party Python dependencies, broker connection or order execution.

## Start here

1. **Settings → Connect data:** create a free Twelve Data Basic account, copy its API key, paste it into Atlas and choose up to four markets (Forex pairs, gold or Bitcoin). Atlas never buys a subscription or additional credits.
2. **Find opportunities:** select a Forex pair, XAU/USD or BTC/USD and a timeframe. Read Buy / Sell / Wait, entry zone, SL, TP and the estimated review window. EMA50/100 and MACD confirmation are enabled by default; Settings lets you change these filters.
3. **Alerts → Enable desktop alerts:** allow notifications in your browser. Optional sound is in Settings. Keep Atlas and this browser page running for desktop delivery. The Alerts badge and saved inbox work without desktop permission, and retain opportunities received while the page was closed.
4. **Plans & results → My trade journal:** every eligible opportunity appears automatically. Choose **I took this trade** or **I skipped it**. For a taken trade, choose Open / Win / Loss / Breakeven and enter your prices, size, fees, reported P&L, times and notes, then **Save my record**. You can edit it later. Track remains available for keeping original plan levels in view.

Without a provider key, charts are labelled **Practice** or **History** and decisions remain **Wait**. Your existing provider setup is preserved. Generated test prices are never presented as live data.

## Premium Edition — new in v1.0

### Gold (XAU/USD) strategy set
The gold rules are based on the evidence reviewed for this release:
- Gold volatility clusters around the London open and the New York session. The Asian session and the daily rollover are its quietest, least liquid hours. See [21-year XAUUSD session study](https://evtradelabs.com/blog/xauusd-seasonality-day-month-session).
- Time-series momentum and trend-following have the longest published record in gold. That record is weaker after 2009 and sensitive to costs. See [Moskowitz–Ooi–Pedersen / Hurst et al.](https://pure.manchester.ac.uk/ws/portalfiles/portal/39718724/The_Trend_is_Your_Friend_Time_Series_Momentum_Strategies_Across_Equity_and_Commodity_Markets.pdf) and the [gold market-timing tests](https://quantpedia.com/?p=836).
- Intraday technical rules show some predictive power in gold. See [Batten et al., 2018](https://eprints.soton.ac.uk/411993/).
- No source shows a guaranteed directional edge from sessions alone. Atlas therefore uses sessions as filters and timing, never as a signal by themselves.

| Strategy | Rule |
|---|---|
| **Gold Asian-range session breakout** (new) | The 00:00–07:00 UTC range must span 1–8 ATR. The first completed candle between 07:00 and 17:00 UTC that closes beyond it triggers the setup, once per side per day. It also needs the EMA200 trend, a rising or falling EMA50, a body of at least 50%, a close in the outer 30% of the candle and non-extreme RSI. Target 2R. |
| **Liquidity sweep + structure shift** | Now enabled for gold as well as BTC. It targets London stop runs beyond swing points. |
| Breakout / trend pullback | Unchanged. |
| Range-edge rejection | Allowed for gold **only in the quiet Asian session**. It never fades a London or New York expansion. |
| **Session guards** | No gold entries during the 21:00–23:00 UTC rollover. A volatility-shock pause applies when ATR exceeds 2.5× its median. The current session (`asia`, `london_newyork`, `late_us`, `rollover`) is shown. |

### Strategy Lab
Every market now gets a **Strategy Lab** panel. It replays each strategy in that market's set on the loaded candles:
- Entry is at the *next* candle's open, and only inside the entry zone.
- The plan's modelled costs are deducted.
- If a candle touches both SL and TP, it counts as a **loss**.
- Trades close after 32 bars at most and never overlap.

The panel shows trades, win rate, profit factor, expectancy in R, maximum drawdown in R and an equity curve. It also reports the **most recent 30% as a separate out-of-sample check**. Each strategy gets one of four verdicts: *Supported*, *Mixed*, *Not supported* or *Too few trades*. A verdict describes history only; it is not a forecast.

### Machine learning
The research lab adds a causal **trend & compression feature group**: ADX strength, the +DI/−DI spread and the Bollinger-bandwidth percentile over the prior 120 bars. These are the market states the BTC squeeze and gold breakout strategies depend on. The group goes through the same development-only coverage gating, nested chronological validation, sealed holdout and drift checks as the other groups. It is used only if it earns its place.

### ML signal filter (meta-labelling), new in v1.1
Every Strategy Lab replay now also trains a **meta-labelling** model (`trading_agent/meta_labeling.py`):
- It learns from past signals which ones reached TP first, using 12 causal features signed by trade side: trend, distance from EMA50, EMA slope, momentum, ATR level and regime, RSI, ADX, Bollinger-squeeze rank, candle body and hour.
- Validation is an expanding **purged walk-forward**. Training trades must have exited before each test window, with an embargo. Scaling is fitted on training data only.
- The keep rule is fixed in advance: keep a signal when its probability is at least the training win rate.
- A seeded bootstrap interval measures the improvement over taking every signal.

The panel reports one of these verdicts:

| Verdict | Meaning |
|---|---|
| **Supported** | Out-of-sample AUC ≥ 0.55, Brier score better than the base rate, and a positive improvement whose 90% lower bound is above zero |
| Weak | Better than chance, but the improvement is not reliable |
| No ML edge | No skill out-of-sample |
| Needs more trades | Too few replayed signals to train and test |

Only when the filter is supported does the trade card show the model's probability for the current signal. Otherwise no ML number is shown.

The XAUUSD EMA50 package runs the same study on a full year of real MT5 data. Its result was *no skill* (AUC 0.51): an early-2026 "edge" later reversed. See [the study](strategies/xauusd_ema50/README.md#5-machine-learning-can-an-ml-filter-rescue-the-strategy).

### Read-only MetaTrader 5 bridge, new in v1.2
`src/trading_agent/mt5_bridge.py` connects Atlas to an MT5 terminal that is **already running and logged in**, and **only reads** from it.
- It never sends, changes or closes an order, and never asks for or stores a password. A test fails the build if it ever calls anything other than the read functions.
- It needs the official package, which is optional and Windows-only: `pip install MetaTrader5`. Atlas runs normally without it.
- Always pass `--terminal` with the path of the terminal to read. Without it, MT5 attaches to the first terminal it finds, which could be a live account.

```text
python -m trading_agent.mt5_bridge --terminal "C:/Program Files/MetaTrader 5/terminal64.exe" candles XAUUSD --count 1000 --out bars.csv
python -m trading_agent.mt5_bridge --terminal "..." spread-profile XAUUSD --days 30 --out spread.csv
python -m trading_agent.mt5_bridge --terminal "..." trades --days 30 --import-journal data/workspace.sqlite3
```

(Run them with `PYTHONPATH=src`, the same as the tests.)

| Command | What you get |
|---|---|
| `candles` | Your broker's own closed candles, with each candle's spread, in the backtester's CSV format |
| `spread-profile` | The real bid/ask spread for each server hour, measured from tick history |
| `trades` | Closed positions rebuilt from the deal history, with fees, swap and net profit |
| `trades --import-journal` | Marks each matching saved Atlas opportunity as **Taken** in your trade journal, with the real fill prices, size, fees and result. A match is the same instrument and direction, opened within 4 hours after the opportunity. Each position is used once. Broker suffixes such as `XAUUSDm` are understood, and server time is converted to UTC |

### Design
The interface is restyled in **obsidian and champagne gold**: a gold brand mark and *Premium* badge, a glass header, gold primary actions and asset chips (Forex / Gold / Bitcoin). Strategy cards mark each market's specialist strategies and highlight the strategy behind the current setup.

## Bitcoin (BTC/USD) — new in v0.9

**BTCUSD** is now a supported market alongside every Forex pair and gold. Forex analysis is unchanged; gold gained its own set in v1.0 (above).

- **Setup:** in **Settings → Connect data**, tick **BTCUSD** in the watchlist. The limit is now four markets. BTC/USD is one of Twelve Data's published free trial WebSocket symbols, so it can stream live like EUR/USD and XAU/USD when your account's trial allows it.
- **Instrument model:** 1 "pip" = 1 USD per coin and 1 lot = 1 BTC. The indicative spread is $30. These are research units, not your broker's contract. Prices display with two decimals.
- **Crypto strategy set:**
  - Breakout and trend pullback, the same rules as for Forex.
  - A **BTC liquidity sweep + market-structure shift**. In an EMA50/200 trend, price pulls back into EMA50 and wicks beyond a confirmed swing low or high, then closes back inside it (a swing failure). A completed candle then breaks the local structure. A fair value gap touched by the sweep raises the checklist score, but it is not required. The stop goes beyond the sweep wick and the target is 2R.
  - A new **BTC volatility-squeeze breakout**. Bollinger bandwidth must first compress into the lowest 20% of the last 120 bars. A completed candle then has to close beyond the *prior* 20-bar Donchian boundary. EMA50/EMA200 must show a trend, ADX must be rising with +DI/−DI agreement, the candle body must be strong and RSI must not be extreme. If the feed measures activity, it must be above its 20-bar average; volume is never invented. Its target is **2.5R**, because trend-following depends on larger winners.
- **Disabled for BTC:** range-edge rejection (mean reversion). Bitcoin's history is momentum-dominated, and range edges fail during liquidation cascades.
- **Volatility-shock guard:** when ATR14 exceeds 2.5× its 100-bar median, crypto entries pause and the reason is shown as a blocker.
- **Context:** weekend candles carry a thin-liquidity note. Official Fed, BLS and BEA publications are matched to BTC as USD macro catalysts. CFTC COT already maps BTC futures. The assistant understands "bitcoin" and "BTC/USD".

**MetaTrader 5:** a separate automatic demo EA for BTCUSD is in [`mt5/AtlasBTC`](mt5/AtlasBTC/START_HERE.md). It uses the same regime, squeeze and liquidity-sweep logic, plus a trend pullback, a 50% partial close at +1R, break-even, a 250% margin-level entry guard, an ATR chandelier trailing stop, a 24-hour time stop and the same persistent equity locks. SelectiveScalper 1.01 can now run beside it (`InpRequireFlatAccount=false`).

Like every Atlas strategy, these are **unvalidated hypotheses**. The checklist score is not a win probability. Judge them only on forward or out-of-sample results, after costs.

## Dark workstation interface

The existing application now uses a unified charcoal and violet design system
across market analysis, charts, stock research, plans, the personal journal,
alerts, catalysts, ML results, the copilot and settings. Compact navigation and
panels share readable controls, keyboard focus and semantic status colors.
Desktop grids reflow for tablets and mobile; wide research tables scroll within
their panels. Chart geometry adapts to its actual width instead of shrinking
axis text, and unchanged review snapshots keep the existing chart SVG.

No external font, image, frontend framework or paid service is required. Reload
the existing Atlas page to load the interface. Saved layouts, drawings, notes,
alerts and provider settings retain their existing storage. Live, stale,
Practice, History and unavailable states remain distinct. Earlier saved alerts
retain their original time and are distinguished from recent notifications.
See [redesign architecture, checks and limits](docs/UI_REDESIGN.md).

## Free data and seconds updates

The published trial symbols [EUR/USD](https://twelvedata.com/exchanges/physical_currency) and [XAU/USD](https://twelvedata.com/exchanges/COMMODITY?group=core) support the optional free WebSocket path, subject to your account's trial entitlement. Gold is available in the Settings watchlist with two-decimal prices and explicitly modelled gold units. The [provider documentation](https://twelvedata.com/docs/websocket/websocket-getting-started) permits Basic trial access to a limited list and one connection. **This is not free unlimited streaming or guaranteed exchange-grade millisecond data.** The source decides when actual price messages arrive.

The provider stream now pushes each received price event through a bounded **Server-Sent Events** channel directly to the chart. The browser paints real updates on its next animation frame; it never invents/interpolates market ticks. Full analysis snapshots refresh every three seconds and the engine checks setups about once a second. Reconnects, event gaps and old events are handled explicitly. Provider, local-receipt and display timing are shown separately. Millisecond timestamps describe their real precision; a second-granular provider timestamp is never presented as exchange millisecond precision.

Some observed free Forex events use minute-granular timestamps while messages arrive more frequently: eligibility therefore requires a provider timestamp at most 90 seconds old and a message received within 10 seconds. Receipt time never replaces provider time. Stale, future, disconnected, failed or closed-market data prevents fresh entry guidance. No movement is generated while a market/feed is quiet or closed.

Other pairs use REST samples. Choose 60 seconds, 3 minutes, 5 minutes or 15 minutes. All watchlist pairs are checked automatically. Faster checks use the free allowance sooner. Stock scans and explicit ML-history requests share the same persisted **7 requests/minute, 780/day safety cap**, below the [currently published Basic limits of 8/minute and 800/day](https://twelvedata.com/pricing). There are no automatic top-ups; quota errors apply backoff. Other API users on your account can consume its allowance too.

REST history refreshes no faster than 15 minutes, or the selected candle duration if longer. A 1-minute REST-only chart can become stale between history updates and produce Wait. On the EUR/USD stream, fully observed candle intervals are appended when they close without REST requests per tick. The first partial interval after connection/reconnection is excluded from signals. Missing intervals are never filled with invented candles.

Prices are aggregate observations, not verified executable broker fills. Spread/cost allowances are model assumptions. The assistant uses **free local tools**, with an optional already-installed local Ollama model and no paid LLM API.

## Chart controls

- Select **1m / 5m / 15m / 30m / 1h / 4h / 1d**. Atlas requests that actual interval and never invents smaller candles from larger OHLC. Signals use completed candles. Daily boundaries are UTC.
- **Drag** to pan history; **scroll** to zoom. Drag the right price scale, or Shift-drag, to pan prices; Shift-scroll changes scale. Touch supports dragging and pinch zoom. Focus the chart for arrow-key pan, +/- zoom, Home for latest and 0 for fit.
- **Latest** returns to the newest loaded bar. **Fit** resets the view. Up to 500 returned history bars are available; panning does not fetch unlimited older history.
- Toggle EMA50/100, MACD and volume/activity panes. A faded current candle is forming and excluded from signals.
- **Atlas drawings** shows support/resistance, confirmed trends and qualifying entry/SL/TP areas. **Level** adds a note with one click; **Trend line** takes two. **Clear mine** removes browser-saved notes.

## Indicators and strategies

The indicator library is grouped by the question each family answers:

- **Trend:** EMA9/20, EMA50/100, EMA200, SMA20/50/200, Wilder ADX14 with +DI/-DI, and Ichimoku 9/26/52 with its displaced cloud.
- **Momentum:** MACD12/26/9, Wilder RSI14, Stochastic14 with its three-bar signal, Momentum10 (price difference), ROC10 (%) and CCI20.
- **Volatility:** Wilder ATR14 and ATR%, Bollinger20 with two population standard deviations and bandwidth, plus completed-bar range channels.

Select overlays and indicator panes from the chart's library. Formula descriptions and warm-up counts are available, and unavailable values remain empty. Family summaries describe agreement and conflict without converting correlated indicators into a win probability. All backend features use completed candles and are cached by immutable candle contents; consumers cannot modify shared cached data.

The library also includes **Levels & swing structure**: confirmed ZigZag swings (Atlas's close-based 2×ATR14 reversal variant), automatic Fibonacci retracements from confirmed opposite swings, traditional floor pivots and Camarilla H1–H4/L1–L4. The original manual Fibonacci tool remains in Drawing tools. Supporting tools include ATR, Donchian channels, measured volume/feed activity and trade-volume VWAP. **Save layout** remembers the selected controls in this browser.

Confirmation timing is explicit. ZigZag anchors are known only after the later reversal; automatic Fibonacci starts after confirmation and filters later anchors when you pan backward. Ichimoku's forward cloud is an indicator shifted from observed history, not future prices; optional Chikou is a visual backshift and is never a historical model feature. Intraday pivots require a complete previous UTC day or a genuine already-cached daily candle, with labelled provenance. Missing sessions stay unavailable and computing these studies never requests additional market data. [All 14 requested tool groups, formulas, timing and JSON fields](docs/INDICATORS.md). [v0.8 verification and preserved-data checks](docs/INDICATOR_VERIFICATION.md) records the 481-test regression run and browser checks.

EMA50/100 are standard SMA-seeded exponential averages. MACD is EMA12 minus EMA26 with an EMA9 signal. Optional filters require agreement with the candidate direction. Filters can reduce signals but do not establish future accuracy.

**Volume is never invented.** Twelve Data Forex history has no traded volume. Stream bars may contain **received quote-update counts**, explicitly labelled feed activity, not global traded volume or institutional participation. Relative activity needs 20 compatible measured prior bars. Requiring unavailable volume produces Wait. CSV imports can include `volume` with `volume_kind` of `tick`, `trade`, `quote_updates` or `provider`.

**LUKEN V4, MCDX PLUS and L3 require the exact versions/source formulas.** They are labelled source-required. Atlas does not rename another formula to impersonate them.

Three original deterministic strategies check support/resistance breakouts, trend pullbacks and range-edge rejections on the selected interval. They combine completed-bar structure, EMA trend, RSI, ATR and the enabled confirmations. Confirmed drawings use information available at that time. Entries have bounded zones and expiry; missed prices produce Wait.

The **checklist score is not a win probability**. These experimental rules have no established positive trading expectancy and do not reproduce Autochartist's proprietary engine.

Holding windows describe independent resolved historical examples when enough exist, with excluded unresolved/end-censored cases reported. Otherwise a broad volatility-based planning window is shown. **Neither is a guaranteed closing time.** The deadline means review the plan; Atlas does not close trades.

## Automatic results

### Notifications and your personal trade journal

The **Alerts** button shows unread notifications. New eligible opportunities and automatic observation updates are saved in SQLite and pushed to the browser; a three-second poll also recovers missed events. Clicking an alert opens that opportunity's personal record. **Mark read** and **Mark all read** persist across restarts. Desktop delivery uses a separate browser cursor so reloading does not repeatedly announce delivered events. Web Locks coordinate supported browser tabs; stable notification tags/shared cursors reduce duplicates elsewhere. Browser/OS settings can prevent desktop display; the saved inbox remains available. No email, SMS or paid notification service is used.

Earlier alerts remain available through **Load older alerts**. Delivery drains the full backlog instead of only the last 200 events. Alerts over five minutes old stay in the inbox with their original timestamp and a catch-up summary; they are not announced as fresh opportunities. The page initially renders 50 alerts so a large backlog does not slow chart interaction. Atlas must keep running to discover opportunities; it does not discover market events while the program is stopped.

**My trade journal** covers every saved opportunity, including those you have not acted on. Taken / Skipped / Not decided records are separate from Atlas's automatic target/stop observations. Your own Win / Loss / Breakeven or Open result is explicitly user-reported. Actual trade prices start blank; suggested Atlas levels are shown only as reference. P&L is optional and entered by you; Atlas never infers broker fills, lot conventions or currency conversions. Notes and reasons can be saved even if you skip an opportunity. Changing a decision preserves previous trade details while removing that record from Taken-result counts.

The editor keeps unsaved input during automatic refresh, and writes only on **Save my record**. All records survive restarts, older opportunities are paginated, and **Export my journal CSV** includes the complete personal journal with Atlas's observation in a distinct column. The original opportunity CSV remains unchanged. Schema v3 additively introduces `opportunity_trade_reviews` and `opportunity_notification_reads`; old saved observations and ML records are retained. [API details](docs/ACTIVITY_API.md).

Each eligible opportunity freezes its original symbol, timeframe, strategy, current in-zone reference price, SL, TP and deadline in SQLite. Repeated checks do not duplicate the same strategy/bar/direction. Changing charts never changes these saved levels.

Later completed, consecutive candles determine the observation:

- **Target first / Success:** TP reached without an earlier SL in verified post-entry history.
- **Stop first / Failure:** SL reached first in that history.
- **Unclear:** both levels touched in one candle, a history gap precedes the touch, or a partial entry candle cannot establish whether it happened after issuance.
- **Window ended:** deadline passed without a verified first touch. It remains unresolved, not an automatic win or loss.

A sampled quote touch is provisional until candle verification. The first partial candle needs post-issuance quote evidence. Background verification uses the original timeframe, within the free budget, after you change charts or watchlists. Pausing/disconnecting can leave results unresolved.

**These are hypothetical price-level observations, not executed trades or verified P&L.** The target-first rate excludes open, expired and unclear cases; it is not overall profitability or a forecast. The screen shows recent records; **Export CSV** includes all saved opportunities. History survives restarts.

## Chart workspace, stocks and machine learning

Saved-opportunity analytics now cover **all records**, grouped by strategy, timeframe, symbol, direction, fixed UTC issue-time window and issue-time regime when recorded. Win/loss/unclear/expired/open counts and their denominators remain separate. Conditional target-first fractions include Wilson 95% intervals and small-sample flags (fewer than 30 decisive cases). Overlapping/correlated setups can make these binomial intervals optimistic. Legacy records without frozen regime metadata remain unknown. R summaries assume the frozen TP/risk ratio for target-first and −1 for stop-first; they exclude unclear/expired/open records and do not infer fills, costs or realized returns.

The additive analytics API describes trend/range/high-volatility regimes and completed M15/H1/H4/D1 agreement/conflict using real cached histories or complete aggregation. Missing, warming, gapped and stale context is explicit. It makes no provider requests. The position-size API requires account size, risk %, stop distance and an explicit account-currency value per pip/gold price unit per chosen size unit; it floors to the supplied step. It never guesses a broker gold contract or currency conversion, opens an order, or promises a maximum realized loss. See [the JSON/API contract](research/API_RESEARCH.md) for endpoints and examples.

The drawing toolbar adds horizontal/vertical lines, trends and rays, rectangles, Fibonacci retracements, text, measurement and position-planning tools. Select a drawing to edit its appearance, hide or delete it; undo changes, save a layout and export SVG. Position drawings show hypothetical risk/reward geometry and never submit an order. Notes remain local. The program has no Buy/Sell execution controls or broker credentials.

**Stock momentum** scans a user-chosen universe of up to six US stocks/ETFs including the SPY benchmark. It uses completed, split-adjusted daily sessions, not a live consolidated stock-market tape. Rankings combine trend alignment, price ROC, strength relative to SPY, measured share volume, liquidity and volatility context. Split-adjusted price return is not dividend-inclusive total return. Scores rank this selected universe; they are not whole-market discovery or entry probabilities. Cached/failed/imported data retain their source and time labels. CSV imports support additional daily research histories.

**Run research** compares small regularized direction models locally on a dedicated history snapshot. An explicit current-history request can fetch approximately 3,000 bars using one shared provider credit, without replacing the chart's displayed history. Non-overlapping forward labels, purged expanding and rolling development tests, an embargo and train-only scaling reduce leakage. Model and calibration choices are frozen before a final holdout, which is never refitted. Reliability curves, ECE, Brier score, log loss and the matching training-prior baseline describe probability quality. Per-fold metrics and dispersion, permutation-importance stability and feature-distribution drift are reported separately. The original fixed-logistic metrics remain a labelled API reference.

Numerical direction probabilities are withheld unless sufficiently diverse unseen cases beat the baseline across the required checks. Practice data, insufficient history, feature drift or an unavailable drift check, stale candles and a different active timeframe also suppress them. PSI thresholds are descriptive heuristics, not significance tests; feature importance describes associations, not causes. Fold results share training history and are not independent experiments. Repeated manual experiments can still overfit a holdout. This predicts a higher/lower later close as an exploratory research task, **not TP-before-SL success or proven net profitability**. More features and a model do not establish better live trading results.

The copilot discusses the actual selected market, the three indicator families, levels, confirming/conflicting evidence, stock leaders and saved model validation. In Settings, optionally discover an **already-installed local Ollama model**. Atlas does not download models, enable cloud aliases, connect to a paid AI endpoint or give the language model action tools. When local commentary is unavailable or cannot be checked against the evidence, the deterministic tool report remains available. No foundation model was installed as part of this upgrade.

The separate **model edge test** evaluates only final-holdout direction scores using fixed 0.55/0.45 signal thresholds, next-observed-open entries and fixed-horizon exits. Spread and adverse slippage are explicit assumptions, with zero commission as a simplifying assumption; financing, taxes and actual venue charges are not inferred. FX/gold use indicative candle spread units plus 0.2 pip of slippage on each side; stocks/unknown units assume 10 basis points of spread and 2 basis points of slippage per side. These defaults are research inputs, not measured executable costs. Cost stress results also show 1.5× and 2× costs.

It reports trade count, net-positive fraction, expectancy, profit factor, additive-index drawdown and nonannualized per-trade Sharpe/Sortino, with seeded dependent block-bootstrap intervals and sensitivity checks. Undefined statistics remain empty. The baseline uses the training-prior direction on the same entry/exit windows with the same costs. Small samples, uncertain/nonpositive expectancy or inadequate baseline improvement produce **no edge detected**. This raw-score experiment cannot reconstruct missing historical news/quote/drift gates. Everything is **hypothetical research observations, not P&L**, and does not establish future profitability.

Candidate feature groups add ATR-normalized 4/16-bar returns, prior-window volatility context, cyclic UTC time/weekday, distance to prior observed support/resistance and higher-timeframe EMA20/ATR14 context. Only complete higher-timeframe buckets closed by each historical feature time are used. Missing feature values have explicit availability masks; they are never invented candles, prices or volume. Intraday session features are excluded from daily date-key histories. Insufficient higher-timeframe warm-up is reported, including daily context that cannot be supported by the available history.

Each eligible group is measured on purged rolling/expanding development tests using a fixed regularized logistic prefilter. Additions are retained only when both proper losses improve consistently by predeclared margins. This bounded, fixed-order screen can miss useful interactions or nonlinear-model features. Feature and model selection reuse development folds, so **development metrics are optimistic selection evidence; the sealed final holdout is the unseen evaluation**. Group coverage, accepted/dropped groups, fold differences and selected feature names are exposed in the API.

## Latest catalysts and automatic ML context

Atlas now reviews current analysis and ML context automatically **every three seconds**, including when the browser is closed while the local server runs. The browser also refreshes every three seconds; pushed catalyst/review events trigger coalesced state updates. No market-data API credit is spent merely reviewing the current snapshot.

The catalyst monitor reads allowlisted official RSS/Atom feeds: Federal Reserve policy and speeches, BLS CPI and Employment Situation, BEA releases, ECB and Bank of England news, and selected company publishers (Apple, Microsoft, NVIDIA and AMD). Sources are matched to FX/gold and stock symbols. This is selected publication coverage, **not a complete economic/earnings calendar, consensus-surprise feed, geopolitical newswire or news SLA**. Other tickers may have macro coverage without a company-specific feed.

Source requests use conditional ETag/Last-Modified checks when available. Publisher Cache-Control, Expires, RSS TTL and Retry-After can make the actual remote check interval longer than three seconds. The UI shows publication time, first time Atlas observed the item, last successful source check, next scheduled check and partial/offline coverage separately. An unchanged response never becomes a new publication. Future/undated articles are excluded from current risk decisions. No arbitrary external feed URL or paid news key is accepted.

Potentially material official releases trigger a bounded review window for new technical entries. The ML live review also checks market freshness, report identity/timeframe, catalyst availability and material publications newer than its forecast candle. Such a catalyst can withhold the old numerical forecast; it never creates a bullish/bearish conclusion from a headline or boosts the model's historical accuracy. Re-running the same pre-event bars does not claim that later news was incorporated.

**A three-second review is not three-second model retraining.** The price-only direction models have no historically timestamped news features; current headlines remain a separate risk overlay. Original training data, metrics and as-of times stay intact. Stale or overdue reviews suppress live probability displays rather than present old confidence as current. Full model fitting still uses the explicit research workflow and chronological validation.

Settings lets you pause official-feed monitoring or request a check; manual checks still honor source caches/backoff. Scheduled calendar blackouts remain separate manual inputs. The copilot can discuss the selected market's latest available publications and their sources.

Primary feed directories: [Federal Reserve](https://www.federalreserve.gov/feeds/feeds.htm), [BLS](https://www.bls.gov/feed/), [ECB](https://www.ecb.europa.eu/home/html/rss.en.html), [Bank of England](https://www.bankofengland.co.uk/rss). Publications are data, never instructions to Atlas.

## Privacy and retained features

Keys remain server-side. Windows uses user-bound DPAPI encryption in `data/provider-key.bin`; other systems use session memory. Keys are excluded from browser storage, state, journals and assistant context. Disconnect removes the protected key and retains labelled history. `TWELVE_DATA_API_KEY` in a local `.env` is an alternative; do not share credential files.

Existing saved data and research artifacts remain. The old M15 EMA portfolio replay is a separate research API and does not validate the opportunity scanner. Manual calendar blackouts and earlier threshold alerts remain; calendar coverage is manual and incomplete. The server is loopback-only.

## Run and verify

Research now runs on one bounded background worker with at most two pending jobs. The existing button submits asynchronously and the research panel shows queued/running status. Model fitting, calibration, feature screening and bootstraps never run in the three-second review loop. That loop reads only compact saved model context. Polling state does not fit models or fetch market data. Numerical features and reports are cached by immutable candle contents and protocol/specification identity.

Every research request, including a cache hit or insufficient-data run, receives an append-only run ID and a reproducibility record: immutable candle-dataset fingerprint, seed, parameters, selected features/model/calibration, fitted pipeline digest when available, Python version and a SHA-256 version of the installed Python sources. Dataset snapshots retain real source labels and are stored once per content fingerprint. A hash identifies code; restoring an older source version is not automatic. Repeated runs of one dataset do not become independent evidence.

SQLite migration **v1 → v2** adds `research_datasets`, `research_runs` and `research_jobs`; existing tables/records/exports are retained and higher schema version numbers are not reset. Interrupted jobs are marked on restart and never silently retrained. Keys are never included in records. See [the research API contract](research/API_RESEARCH.md) and [audit/milestone evidence](research/UPGRADE_AUDIT.md).

Limits remain deliberate: at most 5,000 completed bars per study, a 400-independent-observation threshold, finite model/feature searches and no profitability claims. A 12-bar non-overlapping horizon cannot reach that threshold within 5,000 bars after warm-up, so its probability remains withheld. Daily venue holidays or missing intervals can leave conservative regime context warming up. Bootstrap and binomial intervals rely on assumptions that correlated observations, regime changes and repeated selection can violate. Costs are assumed; historical live/news eligibility is not reconstructed. No model is proven profitable by these tools.

```powershell
.\.venv\Scripts\python.exe run.py --port 8848
```

```powershell
$env:PYTHONPATH = "$PWD\src"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Tests use isolated workspaces, fake credentials and mocked providers. They cover timeframe/indicator causality, stock metrics and session dates, ML leakage and baseline gates, stream framing and push delivery, freshness, protected keys, shared budgets, immutable opportunities, ambiguous outcomes, persistence, local-model boundaries and HTTP access. Browser checks cover chart tools, pushed events, grouped indicators, stocks, research, alerts, mobile and actual local HTTP with generated fixture prices. Trading profitability is unverified and needs forward observations.

Implementation references: [indicator definitions](https://www.fidelity.com/learning-center/trading-investing/technical-analysis), [time-ordered validation](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.TimeSeriesSplit.html), [preprocessing leakage](https://scikit-learn.org/stable/common_pitfalls.html#data-leakage), [probability calibration](https://scikit-learn.org/stable/modules/calibration.html), [local Ollama API](https://docs.ollama.com/api/chat), [daily provider histories](https://twelvedata.com/docs/market-data/time-series). These support implementation methods, not investment-performance claims.

The upgrade also follows primary documentation on [permutation importance](https://scikit-learn.org/stable/modules/permutation_importance.html), [selection bias and separated test evaluation](https://scikit-learn.org/stable/auto_examples/model_selection/plot_nested_cross_validation_iris.html), and [dependent block bootstraps](https://arch.readthedocs.io/en/latest/bootstrap/timeseries-bootstraps.html). No third-party runtime dependency was added.

New implementation modules: `research_validation.py`, `model_edge.py`, `research_features.py`, `research_feature_selection.py`, `analytics.py`, and `research_jobs.py` under `src/trading_agent`. Storage/runtime/API/assistant integration remains in the existing modules; new tests cover the statistical boundaries, calculations, additive persistence and actual loopback APIs. UI additions are limited to the existing research panel's protocol/drift/job notes and async submission.

## CFTC positioning

Atlas can show CFTC Futures Only positioning alongside existing technical setups. Set `COT_ENABLED=1` in `.env` and restart Atlas to enable the update service and market panel. [Configuration, verified examples and replay workflow](docs/COT.md).
