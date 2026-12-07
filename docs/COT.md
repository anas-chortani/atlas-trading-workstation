# CFTC positioning in Atlas

## Enable COT

Add `COT_ENABLED=1` to the project’s `.env` and restart the Atlas server. The panel appears in the selected market’s plan card as soon as COT is enabled. Ask the assistant “Explain COT positioning for EUR/USD” to see the same evidence in text. Set `COT_ENABLED=0` and restart to disable the module.

| Setting | Default | Behavior |
|---|---|---|
| `COT_ENABLED` | `0` | `1` starts the updater and attaches COT to technical decisions. |
| `COT_CONFLICT` | `observe` | `block` vetoes an otherwise eligible entry on disagreement. |
| `COT_STRATEGY_CONFLICTS` | `{}` | JSON overrides keyed by `range_breakout`, `trend_pullback`, `range_rejection` or replay's `ema_crossover`. Example `{"range_breakout":"block"}`. |
| `COT_UNAVAILABLE` | `observe` | `block` vetoes new entries on supported markets with missing, stale or insufficient comparison data. |
| `COT_WINDOW_REPORTS` | `52` | Percentile and chart history, in distinct reports. Minimum 4. |
| `COT_STALE_DAYS` | `10` | Maximum age in UTC calendar days from the position date. |
| `COT_POLL_SECONDS` | `1800` | Delay between updater passes. Minimum 300. |

The optional settings apply to the Python workstation. Atlas analyzes completed candles for support/resistance breakout, trend pullback and range rejection. It uses candle structure and indicators including EMA, RSI, MACD and ADX. The independent M15 replay simulates its EMA9/20 crossover with EMA200 trend confirmation and applies its existing fill, sizing, drawdown and currency-conversion rules. `mt5/SelectiveScalper.mq5` runs separately in MT5 and enforces a demo-account check. Python COT context can only veto a new Atlas entry or a replay entry. Existing plan monitoring, broker execution, stop-loss rules, sizing and leverage remain under their existing controls.

## Data and interpretation

The updater pulls the official [TFF Futures Only](https://publicreporting.cftc.gov/Commitments-of-Traders/TFF-Futures-Only/gpe5-46if) and [Disaggregated Futures Only](https://publicreporting.cftc.gov/d/72hh-3qpy) datasets. The CFTC also provides [historical compressed reports](https://www.cftc.gov/MarketReports/CommitmentsofTraders/HistoricalCompressed/index.htm). Atlas caches positions in `data/workspace.sqlite3`, checks recent reports each pass, checks older rows weekly for revisions, and uses conditional HTTP requests where the publisher provides validators. It reads the [official release schedule](https://www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm) daily. The schedule is tentative, including holidays, and the [semiweekly announcement](https://www.cftc.gov/PressRoom/PressReleases/9316-26) describes the transition. Atlas polls for published rows on any day. A date-based freshness check allows through the calendar day of an expected release.

- TFF uses Leveraged Funds for the main view and shows Asset Managers, Dealers and Other Reportables in structured output. It covers EUR, GBP, JPY, CAD, CHF, AUD, NZD, DXY and standard CME Bitcoin futures.
- Disaggregated uses Managed Money for gold, silver, WTI and natural gas. Producer, Swap Dealer and Other Reportable positions are also available. Crosses such as EUR/GBP are unsupported. USD/JPY, USD/CAD and USD/CHF invert the futures change for technical agreement.
- Direction uses net contracts as a percentage of open interest. The neutral band is ±1 percentage point of open interest. Momentum uses the signed report-to-report net contract change. Technical agreement compares the direction of that change, adjusted for pair orientation, with the technical candidate. A weakening net-short position can support a buy candidate while remaining bearish in level.
- Crowding uses a midrank percentile of open-interest-normalized net exposure within the same market and primary category. At least four reports are required. At or above the 90th percentile and at or below the 10th flag positioning extremes. A COT extreme leaves the entry decision with the technical and risk checks.
- `MISSING` means no accessible report at the analysis time. `STALE` means a known report is overdue or over age. `VALID` means a recent report is available. The technical agreement field independently reports whether sufficient history exists to compute a change. Eligible opportunities save a COT snapshot at issue time.

## Publication time and replay

The datasets provide position dates. They do not provide an authoritative row-level timestamp for the original release or later corrections. Atlas stores `publication_at` when supplied with a verified vintage, and otherwise stores a separate conservative `available_at` based on when it first observed that exact version. The scheduler never substitutes a tentative calendar time for evidence. Corrections append versions. Reports first backfilled today become visible from today onward in replay unless verified vintages are imported.

PowerShell commands from the project folder:

```powershell
$env:PYTHONPATH = 'src'
.venv/Scripts/python.exe -m trading_agent.cot refresh --since 2025-01-01
.venv/Scripts/python.exe -m trading_agent.cot show EURUSD
.venv/Scripts/python.exe -m trading_agent.cot import-vintage TFF report.json 2026-06-22T15:30:00-04:00
```

The import command accepts an array using the Futures Only API's field names. One timestamp applies to every record in the file. Use it only when the exact file version and its public timestamp are independently verified. Apply the timestamp of a correction to that correction's file. A modern backfill paired with the original scheduled date could expose revised data in historical tests.

For a cost-aware comparison, import real M15 candles, choose a holdout start after the development interval and lock the COT policy before evaluating it. Send the timezone-aware cutoff and usual replay settings to the loopback API:

```powershell
$body = @{test_start='2026-08-01T00:00:00Z'; settings=@{}} | ConvertTo-Json
$result = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8848/api/cot/replay' -ContentType 'application/json' -Body $body
$result.report.cot_comparison | ConvertTo-Json -Depth 6
```

Both simulations start with the same capital and use only post-cutoff entries. Earlier candles warm the indicators. Compare profit factor, maximum drawdown, expectancy, trade count and frequency, explicit costs and net P&L after modeled costs. Check candidate coverage before drawing conclusions. With `observe` policies, the two runs have the same entry rules. For a filter test, set `COT_STRATEGY_CONFLICTS={"ema_crossover":"block"}` before the holdout and leave other strategies in observe mode. This comparison covers the existing M15 replay strategy. Atlas's dashboard strategies use a separate opportunity-outcome system and the MQL5 EA uses its own tester.

## Verified historical examples

| Instrument and position date | Category | Long | Short | Net | Change in net | Net / OI | Interpretation |
|---|---|---:|---:|---:|---:|---:|---|
| EUR/USD, 2026-11-17 | Leveraged Funds | 116,493 | 193,080 | −76,587 | −4,911 | −8.84% | Bearish positioning strengthened from November 10. A hypothetical buy candidate would disagree. |
| XAU/USD, 2026-11-24 | Managed Money | 122,882 | 21,471 | +101,411 | −1,531 | +27.15% | Bullish net contracts fell from November 17, while the share of open interest rose because open interest contracted. A hypothetical buy candidate would disagree with the contract change. |

The examples use official futures-only positions and report-to-report comparisons. They illustrate the analysis without supplying signals or claiming holdout results. The tentative release calendar listed November 20 and November 30 for the respective release weeks. [EUR report](https://www.cftc.gov/sites/default/files/files/dea/cotarchives/2026/futures/financial_lf111726.htm) · [Gold report](https://publicreporting.cftc.gov/resource/72hh-3qpy.json?id=261124088691F)
