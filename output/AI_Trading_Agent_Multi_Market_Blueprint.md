# AI Trading Agent
## Multi-market research and architecture - Forex first

Research snapshot: 5 November 2026. Environment: local Windows PC with an existing MT5 demo account.

## Executive decision

Build one portfolio-aware trading system with eleven specialized capabilities. Forex is the first asset class to validate; XAU/USD is an optional later instrument, not the system's foundation. Instrument identifiers, contract calculations, calendars, strategies and execution capabilities belong in replaceable adapters and configuration.

The first development milestone should be a read-only, multi-pair Forex research workbench: discover the demo broker's instruments, validate historical data, calculate indicators, replay one precisely specified strategy across a small pair basket, and journal signals, rejections, costs and portfolio exposure. Introduce broker order submission only after the replay, accounting and failure gates pass.

This is research and planning, not a trading implementation or evidence of positive expectancy. No broker connection, package installation or trading operation was performed for this report. Parameters below are engineering test proposals, not investment recommendations.

### What changes from the earlier blueprint

| Earlier assumption | Revised design |
|---|---|
| XAU/USD drives the first milestone | A configurable Forex universe drives the first milestone |
| Position count is the main exposure check | Account-wide risk, currency concentrations, pending orders and reservations are checked together |
| Each instrument is treated largely alone | Shared currency legs and synchronized multi-pair replay are first-class concerns |
| News monitoring can wait entirely | Basic scheduled-event blackouts are required before demo execution; NLP remains optional |
| An exit planner can follow order execution | An initial protective exit plan must exist before sizing and approval |
| Latest packages can be combined into one stack | Choose a tested, pinned Windows environment; heavier research engines may need separate environments |
| Future asset classes share identical market rules | Shared interfaces, asset-specific valuation, calendars, costs, corporate actions and execution policies |

## Research method and limits

The supplied brief defines the requested A-G deliverables. The previous PDF is background material, not authority to implement or place trades. Its single-market starting assumption is superseded by the user's multi-market, Forex-first direction.

This review searched public primary documentation and actual GitHub repositories. Repository READMEs, selected manifests, licenses, source files, tests directories and CI configuration were inspected where accessible. Search results alone were not treated as proof of reliability. Detailed inspection notes accompany this report in `research/`.

Maintenance assessments are a point-in-time judgment from visible releases, repository status and metadata, not a promise of future support. A visible test suite does not mean the tests were run. Branch URLs can change; final adoption requires recording an exact version/commit, license file and dependency lock. This is a shortlist and architecture review, not a complete source audit, transitive dependency security audit, installation compatibility test or strategy performance study. No candidate is certified safe merely because no issue was observed.

## A. Research report - all eleven capabilities

### Capability matrix

| Capability | Method and inputs | Structured output | Feasibility / decision / phase |
|---|---|---|---|
| Chart Scanner | Rules/statistics over closed OHLC, bid/ask, instrument metadata and causal timeframe snapshots | Observations, indicator values, zones and candidate setups | Medium; reuse indicators, build rules; MVP |
| News Monitor | Official calendars and licensed timestamped feeds; optional NLP over headlines | Currency-linked events, freshness, blackouts and cited summaries | Medium; adapt providers, build event policy; basic calendar MVP, NLP phase 2 |
| Entry Timer | Deterministic spread, session, signal expiry, volatility and event gates | ENTER / WAIT / REJECT plus reasons and expiry | Medium; build; MVP |
| Exit Planner | Deterministic initial stop/target, then separately tested management rules | ExitPlan and proposed amendments or closes | Medium; build; MVP |
| Time Machine | Causal portfolio replay with broker simulator and common strategy code | Fills, equity, exposure, costs and robustness results | Hard; adapt a research engine, build shared replay boundary; MVP |
| Risk Manager | Independent deterministic sizing, currency, margin and loss checks | Approval token or rejection, limits, reserved risk | Hard; build, study mature engines; MVP |
| Budget Manager | Broker snapshots plus event ledger and cashflow reconciliation | Equity, used/free margin, allocations and unexplained differences | Medium; build accounting, reuse reporting; MVP |
| Order Executor | Official MT5 API behind a capability-limited demo gateway | Order lifecycle, deals, positions, protection status | Hard; build thin adapter; after replay gates |
| Price Alerts | Event detection, durable deduplication and configurable delivery | Alert event and delivery status | Easy-medium; reuse delivery, build triggers; phase 2, local safety events MVP |
| Earnings Analyst | Filing extraction, licensed consensus, optional cited LLM analysis | Point-in-time facts, surprises and research annotations | Medium; reuse extraction, adapt analysis; equities phase 3 |
| Pelosi Tracker | Primary disclosure parsing, amendments and availability timestamps | Verified delayed disclosure records with provenance | Hard; adapt cautiously/build collector; research phase 3 |

### 1. Chart Scanner

**Purpose and method.** Calculate EMA 9/20/200, RSI, MACD and ATR as features. Detect candidate support/resistance and structure using explicit mathematical definitions. Separate observations from actionable strategy signals. Record indicator library/version, smoothing conventions, warm-up policy and source candle IDs.

**Inputs and outputs.** Accept validated bars, completed higher-timeframe bars, quotes, volume type and InstrumentSpec. Emit MarketObservation objects and separately identified candidate signals, never an implied order. A pivot needing right-hand candles becomes available only when those candles have arrived; do not backdate its availability.

**Projects.** [TA-Lib Python](https://github.com/TA-Lib/ta-lib-python), [pandas-ta-classic](https://github.com/xgboosted/pandas-ta-classic), [ta](https://github.com/bukosabino/ta), [vectorbt](https://github.com/polakowo/vectorbt). TA-Lib has BSD-2-Clause bindings and tests. pandas-ta-classic is MIT with broad coverage, but current branch dependency floors are materially newer than a generic Python 3.10 stack. `ta` is a simpler MIT alternative; verify its older dependency conventions before adoption. vectorbt is useful for feature research, with Apache-2.0 plus Commons Clause restrictions.

**Decision.** Reuse one primary indicator backend; add another only for a documented missing feature. Build structure and strategy definitions. Murphy and DeMark methodologies require exact, versioned rules before implementation. A chart pattern or candlestick label is not a demonstrated edge. Spot-Forex tick volume is broker activity, not global traded volume; label any tick-volume-weighted calculation accordingly. Do not apply exchange VWAP assumptions to missing or unsuitable volume.

### 2. News Monitor

**Purpose and method.** Map events to currencies first, then to affected instruments: a USD event concerns both EUR/USD and USD/JPY. Central-bank, inflation and labor-market events must cover every traded currency, not just the Federal Reserve and US releases. A configurable currency relevance map can also capture broader risk events.

**Inputs and outputs.** Store scheduled time, published time, received time, source, event currency, actual/forecast/prior values, revisions, importance and confidence separately. Emit EventContext and blackout windows; an unknown forecast is missing data, not zero surprise. Headline sentiment and expected price direction are different fields.

**Projects.** [OpenBB](https://github.com/openbq-org/OpenBB), [newsapi-python](https://github.com/mattlisiv/newsapi-python), [FinBERT](https://github.com/ProsusAI/finBERT), [gdeltPyR](https://github.com/linwoodc3/gdeltPyR), [day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill). OpenBB licensing is version-sensitive: V5 documentation specifies Apache-2.0 while V4 is AGPL. NewsAPI client code is MIT; feed access, latency and redistribution terms remain separate. FinBERT's code is Apache-2.0, but its publisher labels weights CC-BY-NC-SA-4.0 and Financial PhraseBank CC-BY-NC-SA-3.0; unrestricted model reuse is not established. The model card also disclaims ongoing support. [FinBERT model card](https://huggingface.co/ProsusAI/finbert), [OpenBB license FAQ](https://github.com/OpenBB-finance/openbb-docs/blob/main/content-odp/python/faqs/license.mdx). gdeltPyR is an older GPL client. The skill package is stock-oriented and lacks a verified FX calendar integration.

**Decision.** Start with a minimal event calendar and deterministic blackouts before demo trading; add headline interpretation in phase 2. Official sources include [BLS](https://www.bls.gov/schedule/), [Federal Reserve](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm), [ECB](https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html) and the relevant central banks/statistical agencies for the selected currencies. Calendar access does not provide a licensed consensus history. MT5's documented calendar functions are MQL5 functions using server time; they are not automatically exposed in the official Python function list. An MQL export or an independent provider is a separate integration task. [MQL5 calendar reference](https://www.mql5.com/en/docs/calendar).

**Failure policy.** If the strategy requires a fresh calendar and the feed is stale or coverage is incomplete, block affected new entries while continuing position monitoring. Do not describe this as protection against unscheduled news.

### 3. Entry Timer

**Method.** Candidate signal -> data and candle validation -> session/event gates -> spread-to-stop and volatility checks -> expiry check -> portfolio arbitration. The output is ENTER, WAIT or REJECT with explicit reason codes and valid-until, not a broker order. WAIT retains a valid candidate; expiry or a changed setup invalidates it.

**Projects.** [Freqtrade](https://github.com/freqtrade/freqtrade), [NautilusTrader](https://github.com/nautechsystems/nautilus_trader), [vectorbt](https://github.com/polakowo/vectorbt), [LEAN](https://github.com/QuantConnect/Lean). Their callback, event and insight mechanisms are references. Freqtrade is crypto-oriented; none is a drop-in MT5 entry scheduler. License and runtime differences are in section B.

**Decision.** Build the small deterministic policy in the shared strategy layer. Forex session windows use IANA time zones for London/New York and handle DST; user display time is Africa/Tunis. Evaluate H1 context only after its close; never join the final H1 close onto earlier M15 bars. Reject incomplete, out-of-order or missing required data. Liquidity proxies are spread and execution observations, not an unsupported claim to observe the entire FX market.

### 4. Exit Planner

**Method.** Generate the initial stop and target before risk sizing. Validate price increments, stop distance and entry side. After fills, reconcile actual size and entry price, verify broker protection and reevaluate the planned risk. Subsequent trailing, break-even, partial and time exits are separate versioned experiments, not discretionary LLM decisions.

**Projects.** [NautilusTrader](https://github.com/nautechsystems/nautilus_trader), [Freqtrade](https://github.com/freqtrade/freqtrade), [Backtrader](https://github.com/mementum/backtrader), [LEAN](https://github.com/QuantConnect/Lean). These expose mature order/position lifecycle or strategy-exit concepts, under LGPL/GPL/Apache terms as applicable. Backtrader's older release cadence and GPL license make it a reference or isolated research choice, not the default new production dependency.

**Decision.** Build an explicit ExitPlan; initially use one protective stop and one target with no pyramiding or partial exits. Management commands pass through the gateway too. A protective stop must not be widened automatically to disguise an adverse trade. A trailing amendment must be valid under current broker freeze/stops restrictions. Stop prices do not guarantee fill prices. If protection is absent after a fill, suspend new entries and invoke the predefined demo recovery policy; closure can also fail during a disconnection and must remain visible as an unresolved incident.

### 5. Time Machine

**Method.** Replay one synchronized event stream for the entire portfolio, using the same strategy, entry, exit, accounting and risk code as paper/demo operation. Inject a historical clock and a simulated execution adapter. Independent pair backtests followed by adding their returns are insufficient when they share equity, margin and risk limits.

**Projects.** [NautilusTrader](https://github.com/nautechsystems/nautilus_trader), [LEAN](https://github.com/QuantConnect/Lean), [vectorbt](https://github.com/polakowo/vectorbt), [backtesting.py](https://github.com/kernc/backtesting.py), [Backtrader](https://github.com/mementum/backtrader). Nautilus is the strongest event-driven architecture reference here; LEAN is broad but brings a C#/.NET engine. vectorbt is efficient for experiments; backtesting.py is approachable but not a ready-made shared-margin, multi-pair MT5 simulator. Building a complete engine is not the first milestone: first run a bounded event-engine spike and select one authoritative replay path.

**Execution realism.** Model bid/ask, entry latency, spread widening, commissions, swaps, margin, partial fills where applicable, rejected orders, holidays and gaps. Buy at ask and sell at bid; long exits execute against bid and short exits against ask. Record whether bars are bid, ask or midpoint. MT5 bar spread is not a full historical bid/ask path. When both SL and TP are touched in a bar, use finer data or a declared conservative policy; do not silently choose the profitable path. Never fill a new signal retrospectively at a close only known after that close.

**Historical integrity.** Today's `order_calc_profit` and `order_calc_margin` operate in the current environment, not a historical one. Replay needs timestamped conversion quotes, costs and contract assumptions. Save data/configuration hashes and seeds. Use chronological development/validation/untouched test windows, walk-forward checks and parameter sensitivity; purge overlapping labels when relevant. Track all trials so selection across many pairs and parameters is visible.

### 6. Risk Manager

**Purpose.** Independently authorize every exposure-increasing request against an account-wide snapshot. Inputs include candidate entry and ExitPlan, current equity, all positions/pending orders, existing reservations, instrument specs, conversion quotes, event state and risk configuration. Output includes approval/rejection, final normalized volume, estimated loss/costs, margin estimate, snapshot version, expiry and order fingerprint.

**Projects.** [NautilusTrader](https://github.com/nautechsystems/nautilus_trader), [LEAN](https://github.com/QuantConnect/Lean), [Freqtrade](https://github.com/freqtrade/freqtrade). Their dedicated risk, portfolio and protection mechanisms are useful references, not proof that their defaults enforce our requirements.

**Decision.** Build the application's risk authority, reusing calculations rather than copying an entire framework. Check per-trade planned stop loss plus costs; aggregate stop risk; currency-factor concentration; gross and net exposure; margin/stop-out buffer; daily loss; high-water drawdown; active orders; data freshness; and account identity/mode. Include external/manual positions in account risk. If an unprotected position cannot be assigned bounded planned risk, block new risk rather than count it as zero.

**Currency example.** Long EUR/USD and long GBP/USD both carry short-USD exposure. For quantity q in base units of BASE/QUOTE, a long has approximate legs +q BASE and -q*p QUOTE; a short reverses them. Aggregate signed currency legs using fresh conversions, retain gross exposure, and separately compute loss under adverse shocks. A netting benefit cannot erase gross risk or gap risk. Spot-FX CFDs require broker-specific contract interpretation, not the assumption that the account holds deliverable currencies. Rolling correlations supplement this analysis; they must not justify unlimited offsets in stress.

**Sizing.** Select a permitted reference volume v_ref, estimate adverse loss to stop in account currency with MT5, and estimate raw volume as budget / loss-per-volume including costs. Normalize downward to the broker's valid volume grid, then recompute loss and margin at the final size. If minimum size exceeds the budget, skip; never round up to force a trade. Missing conversions, non-finite values or failed broker calculations block approval. `order_calc_margin` excludes existing positions and pending orders, so it is an estimate, not a complete portfolio feasibility check. [Profit calculation](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py), [margin calculation](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcmargin_py).

After both price-tick and volume normalization, recalculate total account-currency loss plus commission/slippage allowances, including fixed or minimum fees; accept only if it remains within budget. The reference-volume approximation is a sizing starting point, not the final acceptance calculation.

**Concurrency.** Reserve risk and capacity atomically with the order intent. Two candidates must not both pass against the same unused equity. Uncertain orders keep their reservation until reconciled; a timeout is not evidence that no fill occurred. Revalidate expired approvals, changed prices/specs and account switches before submission. A hand-created object labelled APPROVED is insufficient authority.

### 7. Budget Manager

**Method.** Record deal-level cashflows, commissions, financing and P&L; reconcile with broker balance, equity, used margin and free margin. Maintain account-currency values and original-currency amounts with conversion provenance. Margin, notional exposure and maximum planned loss are distinct quantities; free margin is not a trading budget.

Define daily loss fraction explicitly as max(0, E_start + net_external_cashflows - E_now) / E_start, using equity including open P&L and costs. Persist E_start at the configured day boundary; a nonpositive or missing baseline blocks arming. Classify external cashflows and adjust the high-water drawdown baseline as well, so deposits/withdrawals do not manufacture or hide performance.

**Projects.** [QuantStats](https://github.com/ranaroussi/quantstats), [PyPortfolioOpt](https://github.com/PyPortfolio/PyPortfolioOpt), [bt](https://github.com/pmorissette/bt), [LEAN](https://github.com/QuantConnect/Lean). QuantStats is a reporting component; PyPortfolioOpt/bt are research tools, not broker ledgers. Covariance allocation can be unstable and is unnecessary for the initial fixed-budget strategy experiment.

**Decision.** Build the authoritative operational ledger and reconciler; reuse analytics. Use broker account fields as operational truth and flag unexplained differences. Simplified equity = balance + floating P&L omits possible credit/account adjustments; ingest those fields explicitly. Daily loss is based on equity including open P&L, adjusted for external cashflows, with a configured day boundary and persisted baseline. Broker overnight financing schedules and holiday adjustments must be captured; do not assume every market uses an identical Wednesday triple swap.

### 8. Order Executor

**Method.** Use the official [MetaTrader5 package](https://pypi.org/project/MetaTrader5/) with a thin, serialized gateway. It is vendor-distributed software with declared package metadata; a public, fully auditable official GitHub source repository was not established in this review. Do not mislabel community wrappers as official.

**GitHub comparisons.** [NautilusTrader](https://github.com/nautechsystems/nautilus_trader) for adapter/state patterns; [MetaTrader5-Python](https://github.com/Akinzou/MetaTrader5-Python) for community helper behavior; [ejtraderMT](https://github.com/ejtraderLabs/ejtraderMT) as an alternative bridge architecture; [pymt5adapter](https://github.com/nicholishen/pymt5adapter---DEPRECATED) for historical safety ideas only. Reject the Akinzou wrapper for this system: inspected source automatically invokes a GUI hotkey to enable Algo Trading and contains order retry loops. Its CC-BY-NC license declaration conflicts with an MIT classifier. [Inspected execution source](https://raw.githubusercontent.com/Akinzou/MetaTrader5-Python/master/src/PythonMetaTrader5/__init__.py), [license metadata](https://raw.githubusercontent.com/Akinzou/MetaTrader5-Python/master/pyproject.toml). ejtraderMT adds bridge dependencies and deployment examples with exposed ports/default credentials. Avoid it for V1. Do not adopt the deprecated wrapper. A new bridge needs a demonstrated benefit over the vendor API.

**Controls.** Every place/modify/cancel/close operation checks configured demo login/server, actual demo trade mode, terminal state and command permissions. Contest and unknown modes fail closed. Broker capabilities determine Market/Limit/Stop support, filling mode, expiration, stop/freeze levels and volume/price increments. `digits` describes display precision; it does not replace the price tick size. The implementation must distinguish account netting from hedging. [Account properties](https://www.mql5.com/en/docs/constants/environment_state/accountinformation), [symbol properties](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants).

V1 entries must carry a valid server-accepted SL in the initial request; reject entry paths that require an intentionally unprotected attach-later interval. Verify actual protection after each fill, including partial fills. On netting accounts require one strategy owner per symbol initially, or use a central target-position allocator; magic numbers do not isolate strategies sharing one net position. On hedging accounts reductions must identify the correct position ticket and respect applicable FIFO rules.

**State and failures.** Proposed -> Reserved -> Sending -> Acknowledged/Pending/PartiallyFilled/Filled, or Rejected/Cancelled/Expired. Any ambiguous send enters Unknown and freezes related new risk pending history/orders/deals reconciliation. Do not blindly retry writes. `magic` and comments assist attribution; they do not create a broker-enforced idempotency key. Persist local unique intents and mapping to broker tickets. `order_check()` success is not a fill guarantee. Validate `order_send()` retcode, actual fill/remaining volume and protection. See [order_check](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercheck_py) and [order_send](https://www.mql5.com/en/docs/python_metatrader5/mt5ordersend_py).

**Future adapters.** Consider [CCXT](https://github.com/ccxt/ccxt) for a future exchange integration and [ib_async](https://github.com/ib-api-reloaded/ib_async) for Interactive Brokers only after their capabilities, terms and demo environments receive a separate review. They are expansion leads, not installed or audited choices. Keep unsupported features explicit rather than emulate them invisibly.

### 9. Price Alerts

**Method.** Detect threshold crossings and risk events in the event stream, not by repeatedly testing the same unchanged price. Inputs are quotes, conditions and risk/health events; outputs include event IDs, severity, cooldown and delivery status. Persist deduplication across restarts.

**Projects.** [Apprise](https://github.com/caronc/apprise), [APScheduler](https://github.com/agronholm/apscheduler), [python-telegram-bot](https://github.com/python-telegram-bot/python-telegram-bot). Their delivery/scheduling capabilities are reusable; none supplies the trading condition definitions. APScheduler major-version APIs differ, so pin the selected documentation and package together.

**Decision.** Reuse Apprise for delivery and build event rules/outbox. Keep notification retries bounded and independent of broker execution. Local journal/health alerts belong in MVP; external notifications can follow. Credentials must be redacted, and no destination will be configured or messaged without user authorization.

### 10. Earnings Analyst

**Method.** Extract issuer facts, period, filing acceptance/publication time, actual revenue/EPS, guidance and original evidence. Compare against point-in-time consensus only from a permitted feed. Earnings surprise is undefined when the consensus denominator or measure is unsuitable; preserve GAAP/non-GAAP and period distinctions.

**Projects.** [EdgarTools](https://github.com/dgunning/edgartools), [sec-edgar-downloader](https://github.com/jadchaar/sec-edgar-downloader), [OpenBB](https://github.com/OpenBB-finance/OpenBB), [yfinance](https://github.com/ranaroussi/yfinance). The filing libraries expose useful extraction/download paths and tests; yfinance's code license does not grant unrestricted Yahoo data use. SEC data is not itself historical analyst consensus.

**Decision.** Phase 3 for equities, not a required Forex directional module. Some earnings events may affect market context, but a company surprise does not translate automatically into a currency trade. Comply with [SEC automated-access policy](https://www.sec.gov/about/developer-resources), use a descriptive identity, caching and bounded request rates. LLM summaries must cite extracted evidence and abstain on unsupported numbers.

### 11. Pelosi Tracker

**Method.** Preserve member/household owner, asset description, transaction direction/type, reported value interval, transaction date, filing date, public availability/first-seen time, amendment linkage and original document hash/URL. A value range is not an exact notional; options disclosures are not interchangeable with common-stock purchases.

**Projects.** [day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) includes a primary-House-document parser; [pelosi-stock-tracker](https://github.com/gilhermanns/pelosi-stock-tracker) has offline monitoring tests but depends on an external feed; [congress-stock-tracker](https://github.com/brycemcole/congress-stock-tracker) is a small unfinished-ingestion prototype with no verified license; [capitol-stock-watch-open-data](https://github.com/MichaelBMiner/capitol-stock-watch-open-data) is a community dataset with limited history and no observed test suite; [senate-stock-watcher-data](https://github.com/timothycarambat/senate-stock-watcher-data) is historical with no verified reusable license or current refresh commitment. Quality candidates are fewer here than for indicators; these are investigated leads, not five endorsed integrations.

**Decision.** Research-only phase 3; prefer [House Clerk disclosures](https://disclosures-clerk.house.gov/FinancialDisclosure) for Pelosi and household records. Senate records are a separate source and do not provide House-member coverage. PTR timing follows both the awareness and transaction deadlines, not an assumption of immediate disclosure. Preserve publication/first-seen latency; filing date alone is not always a verified public availability timestamp. The House guidance describes the earlier 30-day awareness / 45-day transaction deadlines. [House financial-disclosure guidance](https://ethics.house.gov/financial-disclosure/).

**Limits.** Check access/use restrictions independently of a repository's code or dataset license. The [Senate portal agreement](https://efdsearch.senate.gov/search/home/) and [5 USC 13107](https://uscode.house.gov/us/usc/119-120/t5/s13107/) expressly restrict uses, including commercial purposes with a news/media exception; this review gives no legal clearance. Test post-publication returns against matched benchmarks, costs, disclosure lags and a held-out period; address multiple testing. No statistically demonstrated predictive benefit has been established by this review, and this capability has no necessary role in the initial Forex execution path.

## B. Ranked open-source comparison

The rank is project fit, transparency and integration value for this particular system, not expected trading returns. Detailed file-level evidence and caveats are in the accompanying research notes. License labels below describe the inspected project/version context, not every bundled asset or provider entitlement.

| Rank / fit | Project / license | Maintenance and quality evidence | Main limitation / action |
|---|---|---|---|
| 1 - core | [TA-Lib Python](https://github.com/TA-Lib/ta-lib-python); BSD-2-Clause | October 2026 release observed; numerical tests and Windows wheels | Native dependency/warm-up conventions; reuse after wheel/parity checks |
| 2 - reference / engine spike | [NautilusTrader](https://github.com/nautechsystems/nautilus_trader); LGPL-3.0-only | Dedicated risk source/tests and active 2.x transition observed | Python/docs/release mismatch; Windows FX spike before adoption; no verified MT5 adapter |
| 3 - reporting | [QuantStats](https://github.com/ranaroussi/quantstats); Apache-2.0 | Modern metadata and actual statistics tests inspected | Not ledger/account truth; reuse for validated returns |
| 4 - delivery | [Apprise](https://github.com/caronc/apprise); BSD-2-Clause | Plugin architecture, API tests, security policy | Tokens in URLs, many providers; reuse selected channels |
| 5 - optional indicators | [pandas-ta-classic](https://github.com/xgboosted/pandas-ta-classic); MIT | October 2026 release; TA-Lib oracle tests and modern manifests | New dependency floors and formula differences; selective reuse |
| 6 - alternative engine | [LEAN](https://github.com/QuantConnect/Lean); Apache-2.0 | Portfolio/risk architecture and C#/Python risk tests inspected | .NET engine and data integration cost; adapt or choose as alternative |
| 7 - later data | [OpenBB V5](https://github.com/openbq-org/OpenBB); Apache-2.0 | Provider tests/docs and active version transition | V4 is AGPL; data rights/API availability separate; adapt narrowly |
| 8 - equities later | [EdgarTools](https://github.com/dgunning/edgartools); MIT | Modern metadata, offline/network test guidance and recent merges | Current main Python 3.11+; no consensus history by itself; reuse |
| 9 - filing alternative | [sec-edgar-downloader](https://github.com/jadchaar/sec-edgar-downloader); MIT | Modern release/metadata, rate-limiter and tests | Downloading is not financial normalization; reuse if smaller tool suffices |
| 10 - future allocation | [PyPortfolioOpt](https://github.com/PyPortfolio/PyPortfolioOpt); MIT | Current metadata, covariance/risk tests inspected | Optimizer not leveraged FX risk model; defer |
| 11 - future allocation | [bt](https://github.com/pmorissette/bt); MIT | Current metadata and accounting/core tests inspected | Cython/ffn dependencies; research, not MT5 ledger |
| 12 - research | [vectorbt](https://github.com/polakowo/vectorbt); Apache-2.0 + Commons Clause | Modern metadata, examples and source license inspected | Restricted/source-available; causal portfolio validation still required |
| 13 - simple research | [backtesting.py](https://github.com/kernc/backtesting.py); AGPL-3.0 context | OHLC API, tests declaration and metadata inspected | Single-dataframe model, simplified margin; not shared FX portfolio engine |
| 14 - ideas | [Freqtrade](https://github.com/freqtrade/freqtrade); GPL-3.0-only | Current Python metadata, protection source and tests | Crypto architecture; reference rather than fork for MT5 |
| 15 - optional jobs | [APScheduler](https://github.com/agronholm/apscheduler); MIT | Scheduler tests/current development metadata | Major APIs differ; not a trading event ledger |
| 16 - channel alternative | [python-telegram-bot](https://github.com/python-telegram-bot/python-telegram-bot); LGPL-3.0-only | Modern async metadata, tests and signing guidance | Optional scheduler pins can conflict; defer until channel chosen |
| 17 - headline client | [newsapi-python](https://github.com/mattlisiv/newsapi-python); MIT | Tests/examples and requests metadata | Exact recent activity unverified; no FX calendar/SLA; conditional reuse |
| 18 - research workflow | [TradingAgents](https://github.com/TauricResearch/TradingAgents); Apache-2.0 | Recent changelog/release and point-in-time fixes observed | LLM/data costs, no hard MT5 safety boundary; adapt research only |
| 19 - research workflow | [ai-hedge-fund](https://github.com/virattt/ai-hedge-fund); MIT | Modern Python metadata and paper/test documentation | Educational/evolving, provider costs; not Forex base |
| 20 - isolated research | [RD-Agent](https://github.com/microsoft/RD-Agent); MIT | Factor/model experimentation and Python metadata | Generated code must be sandboxed; not broker execution |
| 21 - assistant skills | [day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill); MIT | All eleven names, SKILL.md tools and selected tests/source | Equity precision/calendar/temporal assumptions; adapt ideas, not drop-in Forex |
| 22 - conditional NLP | [FinBERT](https://github.com/ProsusAI/finBERT); Apache code, noncommercial weights | Code/environment/model card inspected | No model maintenance promise; macro-domain evaluation and rights review |
| 23 - research convenience | [yfinance](https://github.com/ranaroussi/yfinance); Apache-2.0 software | Current releases/metadata and test configuration | Personal-use data terms, adjustment/history pitfalls; not execution quotes |
| 24 - low priority | [gdeltPyR](https://github.com/linwoodc3/gdeltPyR); GPL-3.0 | Tests/examples visible; Alpha/older guidance | Resource and freshness concerns; broad-event experiments only |
| 25 - alternative only | [ta](https://github.com/bukosabino/ta); MIT | 2026 README update, older code/packaging evidence | Modern compatibility unproven; test before use |
| 26 - legacy | [Backtrader](https://github.com/mementum/backtrader); GPLv3+ | Samples/tests; latest visible commit April 2023 | Older release/runtime assumptions; avoid as new default |
| Excluded | [Akinzou wrapper](https://github.com/Akinzou/MetaTrader5-Python); conflicting CC-BY-NC/MIT metadata | Source toggles Algo Trading and retries | Reject adoption |
| Excluded V1 | [ejtraderMT](https://github.com/ejtraderLabs/ejtraderMT); GPL-3.0 | Bridge source/old pins and insecure deployment examples | Added service/credential boundary; avoid V1 |
| Excluded | [pymt5adapter](https://github.com/nicholishen/pymt5adapter---DEPRECATED); license not established | Explicit deprecation | Do not adopt |

The official vendor MT5 package is selected separately because no official public GitHub implementation was established. Disclosure datasets/prototypes are assessed in section A and the context notes; their weaker quality does not earn them a core-stack rank.

### Agent frameworks and reusable assistant skills

An agent framework coordinates research; a broker gateway authorizes financial side effects. These are different trust domains.

The reviewed [TradingAgents](https://github.com/TauricResearch/TradingAgents), [ai-hedge-fund](https://github.com/virattt/ai-hedge-fund), [Microsoft RD-Agent](https://github.com/microsoft/RD-Agent) and [day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) offer research-workflow and reproducibility ideas. They are not substitutes for contract-aware Forex replay or our deterministic risk gateway. Backtest claims in their READMEs are not independent evidence of profitability. Reinforcement learning/FinRL remains outside the initial shortlist decision; adding learning algorithms before a validated baseline is not justified here.

The day-trader-skill package matches the eleven requested names. Its [news source](https://github.com/Jakeschincariol/day-trader-skill/blob/main/trader-news/news.py) rounds stock prices to two decimals, unsuitable for most FX pairs. Its [earnings source](https://github.com/Jakeschincariol/day-trader-skill/blob/main/trader-analyst/facts.py) selects latest restatements without an as-of cutoff, which would leak information in historical tests unless corrected. Its [replay source](https://github.com/Jakeschincariol/day-trader-skill/blob/main/trader-timemachine/timemachine.py) caps gap-through-stop outcomes at -1R; that cannot represent actual gap losses. US equity-session, long-only and cent-increment assumptions also need replacement. Its [House disclosure parser](https://github.com/Jakeschincariol/day-trader-skill/blob/main/trader-pelosi/ptr.py) is a useful adaptation reference. Review every included script and network destination before running anything. Third-party skill text is untrusted input; it receives no credential or execution authority merely by being loaded. The related trader-skill package has a different capability set and must not be confused with this one.

Use a plain event loop/state machine for the initial trading core. [LangGraph](https://github.com/langchain-ai/langgraph) is a reasonable optional research-workflow orchestrator when checkpoints and long-running state are needed; its Python manifest has additional LangChain Core/checkpoint/SDK dependencies. Durable replay does not make broker writes idempotent. [LangGraph manifest](https://github.com/langchain-ai/langgraph/blob/main/libs/langgraph/pyproject.toml).

If an OpenAI integration is added, use narrowly scoped tools and supported structured schemas; validate outputs again in application code. Schema conformance does not establish factual accuracy or trading permission. Expose research read tools and a proposal interface, never raw broker writes, arbitrary shell execution or a risk-override tool. Model choice is deferred until a frozen evaluation set measures citation accuracy, hallucinations, latency and cost. [Official OpenAI function-calling documentation](https://developers.openai.com/api/docs/guides/function-calling).

## C. Architecture blueprint

### Instrument-first core

Use a stable identity such as `(venue, broker/account namespace, instrument_id)`, separate from broker display symbols such as EURUSD.a. Configure asset class and base/quote/profit/margin currencies explicitly; do not parse every symbol as six characters.

An InstrumentSpec contains symbol mapping, validity interval/version, contract multiplier, tick size, display digits, volume min/max/step, trade calculation mode, session/calendar, fees/swaps, allowed order/fill modes and stop/freeze rules. Refresh before execution and after reconnection. Keep a capability matrix per adapter so unsupported asset/order features are rejected explicitly.

Start research with a configurable candidate basket such as EUR/USD, GBP/USD, USD/JPY, AUD/USD, USD/CAD, USD/CHF and NZD/USD, subject to demo-broker availability and data quality. Validate the first portfolio on a smaller subset, for example EUR/USD, GBP/USD and USD/JPY, to expose shared-USD and JPY valuation cases. These are test instruments, not a recommendation to trade them. Expand to crosses only after conversion and exposure checks pass.

For later markets, add the required semantics: metals/CFDs have broker multipliers and financing; equities need corporate actions and point-in-time universes; futures need expiry/roll treatment and variation margin; crypto needs exchange-specific funding, precision and outages. An MT5 index CFD is not automatically equivalent to the cash index or exchange futures contract.

### Component boundaries

```text
MT5 / historical files / calendar and research providers
                         |
         adapters -> validation -> timestamped event store
                         |
                Chart Scanner + context
                         |
              versioned Strategy -> candidate
                         |
             Entry Timer + initial Exit Planner
                         |
           portfolio arbitration + Budget snapshot
                         |
           Risk authority + atomic reservation
                         |
      simulated broker OR separately armed MT5 demo gateway
                         |
          order/deal reconciliation + position monitoring
                         |
             ledger -> journal -> evaluation / alerts
```

The Time Machine replaces the data stream, clock and execution adapter; the decision code remains shared. Optional news/earnings/disclosure agents publish research context with provenance and availability times. They cannot publish an approval token or execute a broker command.

### Structured shared models

| Model | Required fields / invariant |
|---|---|
| EventEnvelope | event_id, schema_version, type, source, event_time, available_at, received_at, correlation/causation IDs |
| InstrumentSpec | canonical ID, broker symbol, currencies, contract/tick/volume rules, capabilities, spec_version and valid interval |
| Quote / Candle | instrument, source, UTC timestamp, bid/ask or OHLC basis, interval, close status, volume kind, quality flags |
| MarketObservation | feature values, source candle IDs, feature/config version, availability time, warm-up state |
| Signal | strategy/version, instrument, direction, setup/trigger IDs, timeframe, created/expiry times, invalidation and evidence |
| EventContext | source URL, event currency, scheduled/published/received time, revisions, blackout interval, freshness |
| ExitPlan | entry assumptions, stop/target, amendment policy, tick-normalized prices, estimated adverse loss |
| AccountSnapshot | login/server/mode/currency, broker balance/equity/margin, cashflow baseline, all positions/orders, snapshot version |
| RiskEvaluation | proposed order hash, snapshot/config/spec versions, checks/reasons, final volume, risk/margin reservation and expiry |
| OrderIntent / command | unique local ID, operation, account, instrument, side, size, prices, approval reference and lifecycle state |
| Order / Deal / Position | separate broker identifiers, requested/filled/remaining size, realized cashflows, actual protection, reconciliation status |
| Ledger / Alert | immutable source event, monetary currency/precision or dedup key, delivery/reconciliation state |

Use timezone-aware UTC internally. MT5 Python bars/ticks are documented as UTC; MT5 calendar server times need a separate conversion rule and recorded offset. [MT5 historical bars](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py). Keep decimal or integer-tick arithmetic for order grids and cash values; float arrays are acceptable for indicators with documented tolerances. Conversion quotes carry timestamp, path and bid/ask assumptions. Never substitute today's FX rate for a historical cross-currency valuation.

### Communication and durable state

For one Windows account, a single local service with bounded queues, a serialized MT5 gateway and one SQLite writer is simpler to recover than eleven trading processes. Heavy research and LLM work may run outside that service. Dashboard commands go through authenticated local command handlers; a dashboard rerun must not submit an order.

SQLite in WAL mode stores events, intents, risk reservations, orders/deals, ledger, baselines, reconciliation checkpoints and alert outbox. Use short transactions, uniqueness constraints and schema migrations. Persist intent/reservation before submission; persist broker results afterward. There is no atomic transaction spanning SQLite and a broker, which is why Unknown and reconciliation are mandatory.

Historical data belongs in immutable Parquet partitions with manifests, time ranges, source, timezone, bar basis, spec/cost versions and hashes. A separate analytics process may read these datasets. PostgreSQL is justified when multiple writers/accounts or remote services require it; Redis/Kafka are unnecessary for the initial local design.

An approval is bound to the exact order, snapshot and account. A changed price, size, stop, account or expired token requires revalidation. Enforce the boundary through process permissions/IPC and restricted credentials, not just by writing 'LLM cannot override' in a prompt. A separate process under the same Windows user is only logical separation: enforcing isolation for untrusted research/generated code needs a restricted identity or sandbox, ACLs and no direct terminal/IPC/session access. Keep the LLM worker away from broker credentials and execution capabilities.

### Failure behavior

| Failure | Required behavior |
|---|---|
| Stale/missing market or conversion data | Block affected new exposure; continue reconciliation and flag valuation uncertainty |
| Required calendar unavailable | Block affected entries; no fabricated event clearance |
| MT5 disconnect or uncertain submission | Freeze new risk, retain reservations, inspect orders/deals/history after reconnect |
| Crash/restart | Reconcile account, pending orders, deals, stops and persisted intents before arming |
| SQLite/journal write failure | Block new sends; reconcile uncertain state after recovery |
| LLM timeout or malformed output | Drop optional context or abstain; no autonomous fallback order |
| Partial fill or missing stop | Recompute size/risk, verify protection and run bounded recovery policy |
| Account or contract changes | Invalidate approvals and require current account/spec validation |

## D. Recommended technology stack

| Layer | Proposed choice | Reason and boundary |
|---|---|---|
| Runtime | Windows x64, CPython 3.12 as initial core candidate | Official MT5 cp312 Windows wheel observed; select final lock only after smoke tests |
| MT5 integration | Vendor MetaTrader5 package | Use terminal connection directly; no wrapper required |
| Data/indicators | NumPy, Pandas, TA-Lib; optional pandas-ta-classic | One tested primary feature backend; avoid redundant latest dependencies |
| Validation | Pydantic v2 or equivalent typed schemas | Boundary validation plus explicit semantic checks; not financial authorization |
| Events/clock | Standard-library queue/event loop plus injected clock | Auditable sequencing and common replay/demo interfaces |
| State | SQLite WAL plus migrations | Local transactionality and durable reservations/outbox |
| Historical data | Parquet via PyArrow | Immutable datasets and replay manifests |
| Research engine | Evaluate Nautilus release in an isolated spike; vectorbt/backtesting.py optional experiments | Verify engine/release/Windows compatibility before choosing; single authoritative replay implementation |
| Analytics | QuantStats with independently checked metrics | Reporting, not account truth or execution |
| Testing | pytest and Hypothesis | Calculation, chronology, state-machine and failure properties |
| Logging/health | Structured JSON logs, heartbeats, local status | Correlate every proposal, rejection, order and incident |
| Dashboard | Streamlit later, local-only service client | Monitoring and controlled commands; no broker secrets in UI code |
| Notifications | Apprise | Delivery adapter, persistent outbox and rate limits |
| Research AI | Optional provider adapter; LangGraph only if needed | Bounded research tools, source citations and evaluation |

The [official MT5 package page](https://pypi.org/project/MetaTrader5/) currently shows Windows x64 wheels including CPython 3.12 and a September 2026 release. This supports a candidate environment, not a tested complete stack. Nautilus development metadata and release docs differ in Python floors; a current development branch must not be assumed compatible with Python 3.12. Select a released version and isolate it if necessary. No dependencies were installed or pinned by this research task.

Use a dependency lock with hashes, separate core/research/LLM environments where practical, and controlled upgrades. At adoption inspect install/build hooks, remote script execution, telemetry, dependencies and credential access. Run package vulnerability and secret scans against the actual lock; inspect model weight formats and avoid untrusted pickle loading. Code license, model/data license, API entitlement and data redistribution rights are separate checks.

## E. Workflow and implementation roadmap

### End-to-end decision cycle

1. Discover account/symbol capabilities and reconcile existing state. Start unarmed.
2. Ingest quotes/bars and events. Validate freshness, chronology, completeness and source conventions.
3. Build a causal multi-timeframe snapshot and technical observations. Attach only context available by the decision time.
4. Generate separately identified strategy candidates; resolve contradictory required confirmations with NO TRADE initially.
5. Check entry gates and create the initial ExitPlan. Expire stale setups.
6. Obtain the latest account/portfolio snapshot. Rank simultaneous candidates deterministically using a frozen policy; do not allocate capacity by thread timing or symbol iteration order.
7. Size and risk-check the candidate, reserve capacity transactionally, and journal approval/rejection.
8. Simulate in replay/paper; in a later armed demo mode, recheck identity, freshness, authorization and broker preflight, then submit once.
9. Reconcile deals, pending volume, actual price and protection; update risk and accounting from actual state.
10. Monitor positions, evaluate only permitted management commands, journal outcomes and compute costs/exposure/performance.

Price Alerts consume these events. Earnings and disclosures remain context producers, not order shortcuts. Every queued command, including modifications and closures, follows the gateway's account and command checks. A risk-reducing closure is evaluated under a distinct reduction policy so a daily-loss lock cannot accidentally prevent closing an existing position.

### Suggested phases and exit gates

| Phase | Concrete output | Required gate |
|---|---|---|
| 0 - Specifications | Universe config, broker/spec schema, strategy rulebook, dependency/license evidence and risk definitions | No unresolved executable rule ambiguity; supported demo identity and target runtime documented |
| 1 - Read-only foundation | Demo discovery, multi-pair candles/ticks, contract snapshots, data quality report, local journal | Correct UTC, symbol mapping, account currency and no order-write path enabled |
| 2 - Baseline portfolio replay | One simple strategy, shared clock, FX valuation, sizing, reservations, costs and chronological evaluation | Reproducible trade list, causal snapshots, verified calculations and untouched test set |
| 3 - Live-data paper operation | Same decisions on incoming demo quotes, calendar blackouts, reconciler and safety controls | Data outages/restarts/duplicate events handled; monitoring and ledger agree within explained tolerances |
| 4 - Controlled demo execution | Explicitly armed demo gateway, initial stops, lifecycle recovery, kill switch | Failure simulations pass; no unresolved Unknown/unprotected state; each action attributable and reconciled |
| 5 - Incremental expansion | More FX pairs/strategies, alerts/NLP, then separately validated asset adapters | Benefit measured out of sample and incremental portfolio risk understood |
| 6 - Equities research | Earnings and congressional disclosures with timestamped provenance | Licensed data, publication-time integrity and separate research evaluation |

Phases are acceptance gates rather than promised dates. Failure to establish positive net expectancy keeps a strategy in research; successful software tests alone do not justify demo promotion as a profitable strategy.

### First baseline experiment

Use an explicitly labelled engineering baseline rather than claiming to reproduce Murphy or DeMark without a rulebook. For example: H1 EMA200 trend context and an M15 EMA9/EMA20 closed-bar crossover trigger, ATR14-based stop and a fixed multiple-of-risk target. Specify indicator conventions, warm-up, equality/crossing semantics, allowed sessions, spread threshold, entry on the next executable quote and no pyramiding. Do not optimize all parameters at once. A baseline with no forecasting skill is still useful for finding accounting and replay errors.

Suggested initial demo test limits: 0.25% equity planned loss per trade, 1% aggregate planned stop risk including reservations/pending orders, 1.5% daily equity-loss entry lock, 5% high-water drawdown entry lock and at most three simultaneous positions. These are conservative hypotheses for failure testing, not validated safe or optimal values. Currency-factor caps, stress shocks and margin buffers must be configured before demo arming; an absent limit blocks arming rather than implies unlimited exposure. Stop/gap losses can exceed planned risk.

Daily baselines, cashflows and high-water marks persist across restarts. Define day boundary explicitly (for example UTC midnight initially), and keep a daily breach latched until an authorized reset policy permits release. Emergency STOP_ENTRIES blocks new risk and cancels eligible pending entry orders while preserving monitoring/protection. A separate FLATTEN_DEMO command attempts reconciled reductions; neither command guarantees broker execution during outages.

### Validation and acceptance

| Area | Required evidence |
|---|---|
| Calculations | EUR/USD, USD/JPY and a cross on non-USD account examples; volume grids, tick size, commission/swap and conversion failures |
| Chronology | Changing future bars cannot change past decisions; no unfinished H1 features on earlier M15 decisions; pivots activate at confirmation |
| Portfolio | Shared USD exposures, correlation breakdown, pending/manual positions, simultaneous signals and capacity reservations |
| Execution | Preflight rejection, partial fill, timeout after acceptance, duplicate event, stop failure, cancellation race and account switch |
| Recovery | Crash before/after send, persisted Unknown state, restart without daily-loss reset, terminal reconnect and journal outage |
| Simulation | Bid/ask costs, spread/latency stress, both stop/target in one bar, gaps, stale conversion and financing rollover |
| Performance | Net expectancy, drawdown, profit factor, turnover, exposure, tail losses and uncertainty, not only win rate |
| Robustness | Held-out chronology, walk-forward, adjacent parameters, regimes, pair/session slices and disclosure of all trials |
| AI | Cited numerical accuracy, prompt injection resistance, abstention, latency/cost, and no tool path to broker credentials |

Reported Sharpe and confidence intervals must disclose sampling and serial-dependence assumptions. Use block-aware resampling where justified and report sample size and period; do not annualize a tiny favorable sample into a reliable claim. A demo fill is not proof of equivalent real-market execution.

## F. Proposed project structure and interfaces

This is a future repository layout, not trading code created by this task.

```text
trading-agent/
  README.md
  pyproject.toml
  dependency-lock-and-hashes
  .env.example
  config/
    universe.forex.yaml
    brokers.mt5.demo.yaml
    instruments.yaml
    sessions.yaml
    news_policy.yaml
    risk.yaml
    strategies.yaml
  src/trading_agent/
    core/             # typed models, clock, event envelopes, IDs
    instruments/      # registry, capabilities, contract/valuation rules
    adapters/
      mt5/            # discovery, data, serialized demo gateway
      historical/     # immutable dataset reader
      calendars/      # provider-specific timestamps and event adapters
      notifications/  # delivery only
    data/             # validation, resampling, quality, FX conversion
    analysis/         # indicator backend, patterns, causal features
    strategies/       # pure versioned signal and conflict policies
    execution/        # entry gates, exit plans, lifecycle, broker simulator
    portfolio/        # currency exposure, allocation, account ledger
    risk/             # sizing, limits, stress, approvals, reservations
    replay/           # event scheduler, fill/cost models, evaluation
    orchestration/    # bounded queues, startup reconciliation, modes
    storage/          # SQLite migrations, repositories, outbox
    research_agents/  # optional news/earnings/disclosure workflows
    monitoring/       # health, audit, alerts, kill-switch commands
    dashboard/        # local service client, no direct broker access
  tests/
    unit/
    property/
    replay/
    integration_demo_readonly/
    execution_simulations/
    recovery/
  data/               # ignored credentials-free datasets/manifests
  docs/
    architecture.md
    strategy_rules.md
    risk_policy.md
    data_contracts.md
    execution_state_machine.md
    runbooks.md
    dependency_evidence.md
```

### Module contracts

| Interface | Responsibility and invariant |
|---|---|
| MarketDataProvider | Return timestamped quotes, bars and specs with source/quality metadata; no implicit data repair |
| Strategy | Consume an as-of snapshot and emit versioned candidates; no broker I/O or future data access |
| EntryPolicy / ExitPolicy | Return eligibility/expiry and initial or amended exit plans; preserve reason codes |
| ValuationService | Compute contract results in account currency using fresh or historical as-of conversions |
| RiskAuthority | Validate the exact intent against a versioned portfolio; atomically reserve risk/capacity |
| ExecutionGateway | Accept only authorized typed commands for the pinned account and supported capabilities |
| Reconciler | Match broker orders/deals/positions to intents; preserve Unknown states until resolved |
| Journal / ResearchProvider | Record immutable audit events / return cited context with availability times |

Replay and demo implement the same provider/gateway contracts with different clocks and fill behavior. Strategy logic must not branch on a hidden backtest-only shortcut.

Configuration declares the universe, broker mapping, supported currency conversions, timeframes, sessions, risk limits, loss-baseline day, feed freshness thresholds, order types, fill policy and execution mode. Unknown keys and missing required limits fail validation. Secrets stay outside configuration in environment/OS-protected storage. Modes are REPLAY, PAPER and DEMO; DEMO requires explicit arming and account allowlisting. A future LIVE mode requires a separate reviewed change and explicit configuration/confirmation, as requested; it is outside the initial implementation scope.

## G. Final recommendations

Reuse official MT5 connectivity, one tested indicator library, typed validation, reporting, notification delivery and filing-access libraries when their relevant phases arrive. Adapt research-engine and provider interfaces where their benefits exceed their complexity. Build the strategy rulebook, entry/exit policies, instrument registry, currency-aware risk authority, account ledger, durable order lifecycle and reconciliation specifically for this application.

Avoid an eleven-LLM voting system, an all-in-one latest-dependency install, reinforcement learning before a baseline, and the assumption that three correlated Forex positions are three independent risks. Use optional AI where it can be evaluated: source-grounded research extraction, explanations and bounded context classification. Profitability must come from repeatable evidence, not agreement among agents.

The best starting point is **multi-pair Forex demo discovery -> validated historical dataset -> one documented baseline -> synchronized portfolio replay -> risk/ledger journal**. This validates the hard multi-market foundations before order submission. Exact broker symbol suffixes, account currency, account netting/hedging mode and available data remain discovery inputs; they do not require guessing or delaying the architecture work.

## Supporting evidence files

The accompanying files `research/technical_findings.md`, `research/risk_execution_findings.md` and `research/context_findings.md` contain repository-level source links, inspected metadata and deferred checks. They document evidence available during this review, not install approval or a complete security audit. The prior PDF remains unchanged; this document supersedes its XAU/USD-first assumption.
