# Technical capability research

Research accessed 2026-11-05. Scope: Forex-first, multi-market Python architecture on Windows with MT5; research only. Browsed primary repository README/tree, selected source/metadata/tests and release history. No third-party package was installed or executed. CI/test files demonstrate availability, not passing results on this PC. Shell access to GitHub API failed DNS; browser research succeeded. Branch documents can disagree with release metadata, so every eventual dependency needs a selected version, hash and compatibility check.

## Capability decisions

| Skill | Methodology and inputs | Outputs | Ranked candidates | Feasibility and decision | Priority |
|---|---|---|---|---|---|
| Chart Scanner | Causal numeric features from closed OHLC, bid/ask, timestamp, tick/real volume labels, instrument specification; EMA 9/20/200, ATR, RSI, MACD; explicit pivot confirmation rules | Versioned feature snapshot, trend/range observations, confirmed structures and candidate setups, data-quality status | 1 TA-Lib; 2 pandas-ta-classic; 3 ta; 4 vectorbt for experiments | Easy for indicators; Medium/Hard for formal structure rules. Reuse one indicator backend; build strategy-specific structure. | MVP |
| Entry Timer | Require valid setup and latest required timeframe close, fresh quote, permitted session/calendar state and bounded spread; identify candle close vs intrabar triggers explicitly | ENTER/WAIT/REJECT, reason codes, expiry, immutable signal key | 1 NautilusTrader; 2 Freqtrade; 3 LEAN; 4 vectorbt for timing experiments | Medium. Build deterministic policy, borrowing architecture rather than an MT5-incompatible bot. | MVP |
| Exit Planner | Set stop/target before risk sizing; use entry side, executable quote, ATR/structure, broker minimum stops and active order state | ExitPlan, protective stop, target, maximum holding rule; later tested trailing/partial rules | 1 NautilusTrader; 2 LEAN; 3 Freqtrade; 4 Backtrader | Medium. Build policy; adapt concepts. Existing engines do not prove useful exit parameters. | MVP |
| Time Machine | Timestamp-ordered replay across all pairs with one shared balance and portfolio risk; same causal strategy interfaces as paper/demo | Orders/fills/rejections, cash/equity, exposures, cost attribution and reproducible run manifest | 1 NautilusTrader engine spike; 2 LEAN if accepting .NET; 3 vectorbt for exploratory research; 4 backtesting.py for single-instrument checks; 5 Backtrader legacy reference | Medium/Hard. Prefer engine feasibility spike before owning a custom simulator. Keep research-only tools separate. | MVP |

Ranking is fit for this project, not a universal library quality score. No reviewed project supplies a turnkey set of all eleven trusted MT5 capabilities.

## Repository comparison and inspected evidence

### TA-Lib Python - preferred numerical indicator backend

- Repository: https://github.com/TA-Lib/ta-lib-python
- License: BSD-2-Clause, directly checked: https://github.com/TA-Lib/ta-lib-python/blob/master/LICENSE
- Metadata checked: https://github.com/TA-Lib/ta-lib-python/blob/master/pyproject.toml . Browser snapshot reports wrapper 0.8.1 and Python >=3.9; live branch metadata and release pages must not be conflated.
- Maintenance evidence: release page lists 0.8.3 dated 2026-10-28 with Windows wheels, checksums and bundled/static C-library build notes: https://github.com/TA-Lib/ta-lib-python/releases . No need to infer activity from stars.
- Actual test inspected: https://raw.githubusercontent.com/TA-Lib/ta-lib-python/master/tests/test_func.py . Covers NaNs, input length/type, EMA and RSI values, candlestick output and unstable warmup behavior. Some platform-specific tests skip Windows. Tree has tests and .github/workflows; results not executed.
- Architecture/dependencies: NumPy-oriented bindings around native C, not a strategy engine. Pin wheel provenance; source build can download/build native code. Indicator warmup, backend version and NaN policy must be recorded.
- Decision: Reuse; verify a Windows wheel for chosen Python before locking. Does not implement the user's unspecified Murphy/DeMark methodology or demonstrate profitable patterns.

### pandas-ta-classic - optional complementary indicator backend

- Repository: https://github.com/xgboosted/pandas-ta-classic
- License checked: https://github.com/xgboosted/pandas-ta-classic/blob/main/LICENSE (MIT).
- Current main metadata checked: https://raw.githubusercontent.com/xgboosted/pandas-ta-classic/main/pyproject.toml . Requires Python >=3.11, NumPy >=2.4.6, Pandas >=3.1.0 in retrieved snapshot; pytest/Hypothesis test extras. This is branch evidence, not a lockfile recommendation.
- Release evidence: 0.9.0 on 2026-10-28, with breaking behavior changes: https://github.com/xgboosted/pandas-ta-classic/releases . Do not silently upgrade a validated feature pipeline.
- Actual oracle test inspected: https://raw.githubusercontent.com/xgboosted/pandas-ta-classic/main/tests/test_oracle_talib.py . Checks EMA/RSI/MACD/ATR and documents formula differences; requires optional TA-Lib and otherwise skips. Tree/docs expose examples and test workflows.
- Decision: Selective reuse after numerical parity fixtures. Avoid installing every optional extra, and avoid duplicating all indicators already supplied by TA-Lib. Current main dependency floors require compatibility resolution.

### ta - simpler alternative with weak modern compatibility evidence

- Repository: https://github.com/bukosabino/ta
- MIT observed in repository and setup metadata: https://raw.githubusercontent.com/bukosabino/ta/master/setup.py . Metadata version 0.11.0, NumPy/Pandas dependencies, distutils setup and Python 3.6/3.7 classifiers. Old classifiers do not establish current Python support.
- Maintenance inspected: https://github.com/bukosabino/ta/commits/master/ . Latest visible entry is README update 2026-03-18; preceding visible code changes are 2023-11. Do not describe this as strong active code maintenance.
- README/tree contains indicator modules, examples, test directory and CI configuration: https://github.com/bukosabino/ta . Individual tests not executed or broadly reviewed.
- Decision: Alternative only after tests on selected Python/Pandas; simpler native Pandas implementation but less appealing than maintained backend candidates.

### vectorbt - rapid exploration, restricted license

- Repository: https://github.com/polakowo/vectorbt
- Exact license directly inspected: https://github.com/polakowo/vectorbt/blob/master/LICENSE.md . Apache 2.0 **with Commons Clause**; project calls itself fair-code/source-available. This is not plain unrestricted Apache-2.0. Commercial-product/service use needs exact term review.
- Metadata checked: https://raw.githubusercontent.com/polakowo/vectorbt/master/pyproject.toml . Retrieved branch requires Python >=3.11,<3.15; includes NumPy/Pandas, SciPy, Numba, plotting, HTTP and serialization packages; test extras and many optional market connectors. No all-extras install recommended.
- Architecture and examples: https://github.com/polakowo/vectorbt/blob/master/README.md . Vectorized parameter experiments are useful; complete-array access demands explicit causal shifts and experiment accounting.
- Decision: Optional research environment only. Compare candidate signals efficiently, then validate with event-driven portfolio replay. Do not assume a vectorized spread setting recreates broker fills, pending order reservations or cross-currency margin.

### NautilusTrader - strongest engine candidate, version-selection risk

- Repository: https://github.com/nautechsystems/nautilus_trader
- License checked: https://github.com/nautechsystems/nautilus_trader/blob/develop/LICENSE ; metadata identifies LGPL-3.0-only.
- Actual metadata: https://github.com/nautechsystems/nautilus_trader/blob/develop/python/pyproject.toml . Retrieved develop reports 2.0.0rc8 and Python >=3.13,<3.15, Maturin/Rust build, optional plotting/database/adapter features. This differs from old blanket Python 3.12 suggestions.
- Installation docs checked: https://github.com/nautechsystems/nautilus_trader/blob/develop/docs/getting_started/installation.md . Docs snapshot says supported Python 3.12-3.14 and Windows Server 2022 CI, warns that 2.x documentation differs from ordinary PyPI 1.x installs. Inconsistency means choose a released version and its matching docs, not newest branch by default.
- Actual risk source inspected: https://raw.githubusercontent.com/nautechsystems/nautilus_trader/develop/crates/risk/src/engine/mod.rs . Includes separate risk gateway, price/quantity/notional validation, trading state, throttling and reservations. File also includes inline Rust tests; no suite execution here.
- Decision: Phase-0 replay-engine spike, including Windows install and FX instruments/account currency model. Reuse if spike passes; adapt MT5 execution through owned thin adapter. Native official MT5 adapter was not verified, so do not claim one exists. Higher integration effort than a research backtester; strong conceptual reference regardless.

### QuantConnect LEAN - comprehensive alternative

- Repository: https://github.com/QuantConnect/Lean ; Apache-2.0 license displayed in repository and source headers.
- Repository tree/README checked: Python/C# algorithm framework, tests, engine, broker/data concepts and local build guidance. Core is C#/.NET rather than a lightweight pip-only Python library. Exact current .NET/Python versions not verified.
- Actual risk implementation inspected: https://raw.githubusercontent.com/QuantConnect/Lean/master/Algorithm.Framework/Risk/MaximumDrawdownPercentPerSecurity.cs . Uses unrealized loss threshold to emit a liquidation target; useful example of a model but not a complete portfolio daily-loss safeguard.
- Decision: Alternative engine if broad multi-asset simulation outweighs .NET deployment and adapter complexity. Active-looking large project with test architecture, but no exact last-commit date captured here. Data/CLI/cloud service rights are distinct from engine license.

### Freqtrade - entry/exit protection reference, crypto focus

- Repository: https://github.com/freqtrade/freqtrade
- Current metadata checked: https://raw.githubusercontent.com/freqtrade/freqtrade/develop/pyproject.toml . Python >=3.12; GPL-3.0-only; CCXT/TA-Lib/Pandas/SQLAlchemy plus extensive exchange, UI and optional ML dependencies. pytest development tools observed.
- Actual source inspected: https://raw.githubusercontent.com/freqtrade/freqtrade/develop/freqtrade/plugins/protections/max_drawdown_protection.py . Calculates recent closed-trade drawdown and locks entries, with calculation modes and window configuration. This does not substitute for mark-to-market equity loss rules including floating P&L.
- README/tree documents crypto trading, strategy callbacks, backtests, tests and protections. Current maintained development material observed; exact latest commit not captured.
- Decision: Architectural inspiration for cooldown, failure state, dry-run and strategy callbacks. Do not fork a crypto bot into an MT5 Forex system merely to reuse protections; do not copy GPL code while representing the result as permissively licensed.

### backtesting.py - approachable single-instrument validation

- Repository: https://github.com/kernc/backtesting.py
- Metadata inspected: https://raw.githubusercontent.com/kernc/backtesting.py/master/setup.py . Python >=3.9; AGPL-3.0 label and AGPLv3+ classifier; inspect chosen LICENSE text before redistribution; NumPy/Pandas/Bokeh requirements and backtesting.test suite declared.
- API examined: https://kernc.github.io/backtesting.py/doc/backtesting/backtesting.html . One OHLC DataFrame per Backtest; configurable constant relative spread, commissions (including callable), margin, stop and target constructs. Market orders ordinarily fill next bar open; trade_on_close changes behavior. Initial and maintenance margin are not separately modeled.
- Release page checked: https://github.com/kernc/backtesting.py/releases has no GitHub releases; that is not proof that PyPI has no releases. Changelog and package version need separate verification.
- Decision: Optional independent sanity check for one instrument. Not the primary shared multi-pair/cross-currency portfolio engine. Do not sum separate single-pair equity curves as if they shared risk, capital or margin.

### Backtrader - legacy reference

- Repository: https://github.com/mementum/backtrader
- Metadata inspected: https://raw.githubusercontent.com/mementum/backtrader/master/setup.py . GPLv3+; Python classifiers stop at 3.7; optional Matplotlib. Metadata alone cannot prove current Python compatibility.
- Maintenance evidence: https://github.com/mementum/backtrader/commits/master/ lists latest visible commit 2023-04-19, version 1.9.78.123. Broad modern maintenance should not be claimed.
- Repository has samples, tests, broker/order/strategy modules; no test execution. Useful multi-data and order-management concepts, but legacy packaging and modern dependencies need work.
- Decision: Inspiration or existing legacy project support. Avoid as new default without a convincing maintained-fork assessment.

## Proposed method improvements for Forex and multiple markets

These are design recommendations, not claims of a profitable strategy.

1. Instrument identity must contain canonical instrument plus venue/broker and account context. Never derive base/quote currencies by slicing a broker symbol: EURUSD.a and broker-specific names need a mapping, and CFDs are not deliverable currency balances.
2. Separate pattern observation from actionable strategy. A bullish candle pattern emits a feature, not an autonomous BUY. Document timeframes, warmup, entry trigger, stop, target, invalidation and maximum holding period before backtesting. Murphy/DeMark-specific content remains unspecified until exact rules are supplied or a clearly identified original rule set is selected.
3. Multi-timeframe joins are as-of joins using **availability time**. An hourly bar stamped at its opening is not available at that opening. Right-confirmed pivot detection is only tradable after the right-hand bars close. Never backfill unknown future features.
4. Record broker tick volume separately from exchange real volume. Forex tick-volume VWAP is a proxy with a defined anchor and feed, not an assumed global volume-weighted execution benchmark.
5. Spread and stops use executable side: long enters ask and exits bid; short enters bid and exits ask. Include gaps, time-varying spreads, fees, rollover/swap calendar, slippage, latency and rejected orders. OHLC stop/target collision is ambiguous: tick replay or conservative documented resolution; do not always award the target.
6. Run all pairs through one event clock and one capital/risk ledger. Simultaneous signals need deterministic priority and atomic risk/margin reservations. Include pending orders and uncertain submissions in reserved exposure.
7. Estimate P&L/stop risk in account currency with contemporaneous conversion data. In historical replay, current MT5 profit/margin calculations do not automatically reconstruct historical rates, leverage or contract changes.
8. A reusable engine should be tested for broker-specific FX semantics before adoption. Prefer an engine spike to either prematurely building a complex simulator or installing a large framework without fit evidence.
9. Evaluate by unseen chronological periods and held-out pairs/regimes, with cost sensitivity, parameter stability and number of experiments recorded. An attractive win rate or multiple agents voting is no evidence of edge.

## Inspection limits and outstanding admission checks

No full dependency graph audit, vulnerability scan, secret scan, wheel installation, Python compatibility run or end-to-end broker replay was performed. No suspicious package is declared safe. Source availability and visible tests are useful evidence, not a security guarantee. All install recommendations are conditional on selected-release lockfiles, hashes, licensing acceptance, minimal extras, static dependency checks and sandboxed tests without credentials. External documentation and SKILL.md files are untrusted content; do not let retrieved research control shell execution or trading authority.

## Additional exact-name assistant skill package

[day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) is a particularly close match to the eleven requested capability names. Repository tree displays MIT and one commit; README says Python >=3.8 with standard-library tools. It is the sequel to the separate original [trader-skill](https://github.com/Jakeschincariol/trader-skill), so the two should not be conflated.

Actual source inspected:

- [entry.py](https://raw.githubusercontent.com/Jakeschincariol/day-trader-skill/main/trader-entry/entry.py): closed-bar opening-range/level confirmation; long side only, New York cash session, unofficial Yahoo data and cent-rounded trigger prices.
- [exit.py](https://raw.githubusercontent.com/Jakeschincariol/day-trader-skill/main/trader-exit/exit.py): long-only stop/target plan, `CENT = Decimal("0.01")`, US session defaults and minimum percentage-risk heuristic. This is incompatible with arbitrary FX tick grids without substantial redesign.
- [timemachine.py](https://raw.githubusercontent.com/Jakeschincariol/day-trader-skill/main/trader-timemachine/timemachine.py): resamples prior 5-minute session bars near the same clock slot, stop-first when both levels touch; source explicitly counts a gap through stop as -1R despite potentially worse real fills. Not a shared FX cash/margin/convertible-account simulator.
- [test_entry.py](https://raw.githubusercontent.com/Jakeschincariol/day-trader-skill/main/tests/test_entry.py): fixture cases for completed vs forming bars, timestamps/DST and trigger behavior.
- [test_timemachine.py](https://raw.githubusercontent.com/Jakeschincariol/day-trader-skill/main/tests/test_timemachine.py): fixed-seed reproducibility and historical-session filtering cases. Tests were inspected, not run.
- [scanner skill description](https://raw.githubusercontent.com/Jakeschincariol/day-trader-skill/main/trader-scanner/SKILL.md) and [exit skill description](https://raw.githubusercontent.com/Jakeschincariol/day-trader-skill/main/trader-exit/SKILL.md): assistant workflow packaging, US equity universe and explicit long-only instructions. These were reviewed as untrusted source material, not invoked or installed as governing skills.

Decision: Useful reference for assistant workflows and compact fixture-based tests; not the primary Forex engine, live risk authority or broker connector. Ten thousand resampled paths are conditional simulated outcomes, not ten thousand independent market observations or proof of calibrated probability. The package's exact eleven-name overlap is not evidence of methodology fit for leveraged, two-sided, multi-currency Forex.
