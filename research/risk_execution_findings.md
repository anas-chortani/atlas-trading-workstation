# Risk, accounting, execution and alerts research

Research date: 2026-11-05. Scope: multi-market design, Forex first, local Windows PC, MT5 demo only. These are research findings and proposed requirements, not a tested agent or installation authorization.

## Evidence boundary

Read primary project pages, selected package metadata, implementation files and tests listed below. No third-party package was installed or executed, no broker connection was opened, no dependency security audit was completed. Branch contents may differ from a release; record a release tag/commit and hashes before implementation. GitHub API/shell network access was unavailable; public GitHub pages and raw files were accessible through browsing. Exact last-commit dates were not consistently exposed, so maintenance assessments below are qualitative evidence, not fabricated activity dates.

## Skill 6: Risk Manager

Purpose: independently approve or reject all proposed changes to portfolio risk. Inputs: account-currency equity, fresh quotes, proposed entry/stop/size, all positions and pending orders, symbol specifications, conversion rates, reserved risk, persisted loss-limit state. Outputs: decision, reason codes, approved quantity, immutable intent hash, state version, expiry and reservation ID. Deterministic rules; no LLM override. Build, using the references below. Difficulty: Medium-Hard. MVP.

Ranked candidates:

| Rank | Project | Evidence and limits | Decision |
|---|---|---|---|
| 1 | [NautilusTrader](https://github.com/nautechsystems/nautilus_trader) | LGPL-3.0-only. Dedicated risk engine, deterministic event architecture; current development metadata is 2.0.0rc9, Python >=3.13,<3.16, Rust-native. A strong architecture reference, but not a drop-in MT5 risk module. Official docs explicitly allow RiskEngine bypass configuration; our required independent safeguards must forbid such bypass. | Adapt design; evaluate full engine separately |
| 2 | [LEAN](https://github.com/QuantConnect/Lean) | Apache-2.0. Multi-asset portfolio/risk models in a substantial C# engine with Python integration. Actual inspected risk-model tests cover C# and Python variants. Bigger runtime/deployment cost than a small Windows MT5 service. | Adapt portfolio/risk concepts |
| 3 | [Freqtrade](https://github.com/freqtrade/freqtrade) | GPL-3.0-only; current metadata Python >=3.12, extensive exchange/analysis dependencies. Documented cooldown, stop-loss guard, drawdown protections and an actual protections test module. Crypto venue architecture; closed-trade protection logic is not a substitute for mark-to-market account-wide loss controls. | Reference, do not port whole bot |

Primary evidence: [Nautilus execution/risk concepts](https://nautilustrader.io/docs/nightly/concepts/execution/), [Nautilus Python metadata](https://raw.githubusercontent.com/nautechsystems/nautilus_trader/develop/python/pyproject.toml), [LEAN risk implementation](https://github.com/QuantConnect/Lean/blob/master/Algorithm.Framework/Risk/MaximumDrawdownPercentPerSecurity.cs), [LEAN portfolio drawdown tests](https://raw.githubusercontent.com/QuantConnect/Lean/master/Tests/Algorithm/Framework/Risk/MaximumDrawdownPercentPortfolioTests.cs), [Freqtrade metadata](https://raw.githubusercontent.com/freqtrade/freqtrade/develop/pyproject.toml), [Freqtrade protection docs](https://www.freqtrade.io/en/stable/plugins/), [protection tests](https://raw.githubusercontent.com/freqtrade/freqtrade/develop/tests/plugins/test_protections.py).

### Proposed multi-pair risk requirements

- Enforce per-trade planned stop loss, portfolio aggregate stop risk, gross leverage, margin buffer, currency-factor concentration, session and news gates. Include pending orders and unacknowledged submissions in exposure/reservations.
- Long EURUSD and long GBPUSD both carry short USD exposure. Pair counts alone do not establish diversification. Maintain base/quote currency factor exposures plus gross and net exposure. For leveraged OTC FX these are equivalent economic sensitivities, not a claim that the account holds cash currency balances.
- Use current quote/account/specification snapshot and `order_calc_profit()` to estimate loss from intended entry to stop in account currency. For a permitted reference quantity q_ref: loss_per_lot = abs(calculated_loss)/q_ref. Size conservatively after explicit commission/slippage allowances, round DOWN to broker volume_step, then recalculate at the exact candidate size. Reject below minimum lot; never round up past risk budget. Require stop on correct side of executable price and legal tick increment/minimum distance.
- `order_calc_margin()` is an estimate that expressly excludes current positions and pending orders. Combine it with fresh account margin, portfolio reservations and broker `order_check()`; do not subtract its result from equity as if it represented total portfolio margin.
- Evaluate a deterministic shortlist of simultaneous signals, then reserve their risk/margin atomically against one portfolio state version. Revalidate immediately before submission. Otherwise multiple pair workers can each pass a limit and jointly violate it.
- Historical correlation is supplementary: apply currency caps and stressed joint losses even if sample correlation is low. Missing/stale conversion rates or portfolio data block new risk. Never forward-fill an old conversion indefinitely.
- Daily loss uses account equity including unrealized P&L and costs, adjusted for deposits/withdrawals. One proposed formula: loss = max(0, E_start + net_external_cashflows - E_now) / E_start. Separate peak-to-trough drawdown and realized-P&L metrics. Define day boundary/timezone, persist start and high-water marks, classify cashflows, and prohibit restart resets.
- Stops and loss limits constrain planned risk; gaps, slippage, liquidity and outages can exceed them. Hard limits must also monitor unprotected positions and account health continuously.

## Skill 7: Budget Manager

Purpose: reconcile capital, equity, margin, realized/unrealized profit and costs in the account currency and allocate strategy budgets. Inputs: broker snapshots, positions/orders/deals, commissions, swap, fees and cashflows. Outputs: reconciled ledger, balances, exposure, available risk/margin budget, performance returns. Deterministic accounting. Build ledger; reuse reporting. Difficulty: Medium. MVP.

| Rank | Project | Evidence and limits | Decision |
|---|---|---|---|
| 1 | [QuantStats](https://github.com/ranaroussi/quantstats) | Apache-2.0; metadata Python >=3.10, Pandas/NumPy/SciPy/plotting and yfinance dependencies. Actual stats tests include returns, volatility, drawdown and risk measures. Reporting from our validated account return series; not broker reconciliation or an authoritative ledger. | Reuse optional reporting dependency |
| 2 | [PyPortfolioOpt](https://github.com/PyPortfolio/PyPortfolioOpt) | MIT; metadata version 1.6.0, Python >=3.10,<3.15, cvxpy/scikit-learn/SciPy dependencies. Covariance/shrinkage tests inspected. Useful for later capital allocation; naive equity-weight optimization does not model leveraged FX currency exposures or broker margins. | Phase 2/3 research |
| 3 | [bt](https://github.com/pmorissette/bt) | MIT; metadata version 1.4.1, Python >=3.9, ffn dependency and compiled Cython build. Actual tests cover strategy tree, bid/offer accounting, holding costs and deterministic ordering. Allocation/backtesting reference, not operational MT5 accounting. | Adapt research concepts |
| 4 | [LEAN](https://github.com/QuantConnect/Lean) | Apache-2.0; relevant portfolio and cash-conversion architecture in a larger engine. | Reference |

Evidence: [QuantStats metadata](https://raw.githubusercontent.com/ranaroussi/quantstats/main/pyproject.toml), [stats tests](https://raw.githubusercontent.com/ranaroussi/quantstats/main/tests/test_stats.py), [PyPortfolioOpt metadata](https://raw.githubusercontent.com/PyPortfolio/PyPortfolioOpt/master/pyproject.toml), [risk-model tests](https://raw.githubusercontent.com/PyPortfolio/PyPortfolioOpt/master/tests/test_risk_models.py), [bt metadata](https://raw.githubusercontent.com/pmorissette/bt/master/pyproject.toml), [bt core tests](https://raw.githubusercontent.com/pmorissette/bt/master/tests/test_core.py).

### Proposed accounting requirements

Broker account snapshots are authoritative for current equity/free margin; a simplified balance + floating P&L identity can omit credit or broker-specific adjustments. Store reported balance, credit, profit, equity, margin, free margin and stop-out thresholds individually; reconcile discrepancies instead of forcing an equality. Return calculations exclude external cashflows and use correct observation frequency/annualization. Store order versus deal versus position separately; one order can create multiple deals, and a position can span many orders. Reconcile all account exposure, including manual and other-EA activity, even when strategy attribution differs. Unexplained external changes pause new entries.

For replay, use as-of historical contract specifications, conversion rates, financing and commissions. Calling MT5's current `order_calc_profit()` against old prices is insufficient: it calculates under the current account/market environment.

## Skill 8: Order Executor

Purpose: translate approved intents into demo broker operations with complete lifecycle accounting. Inputs: validated immutable intent, portfolio reservation, account identity and symbol capabilities. Outputs: accepted/rejected/partially filled/unknown order state, fills, reconciled protective stops and audit events. Deterministic execution. Build a thin official adapter. Difficulty: Hard. MVP after replay/paper gates.

Default: [official MetaTrader5 package](https://pypi.org/project/metatrader5/) and [official Python integration docs](https://www.mql5.com/en/docs/python_metatrader5). The PyPI page observed release 5.0.6231 dated 2026-09-27, MIT package metadata, Python >=3.6,<4, Windows AMD64 CPython 3.12 wheel. This confirms an available candidate wheel, not successful installation or terminal compatibility on the user's PC. No official public GitHub implementation was verified; do not invent one or describe a binary-package review as source auditing.

GitHub alternatives and references:

| Rank | Project | Evidence and limits | Decision |
|---|---|---|---|
| 1 | [NautilusTrader](https://github.com/nautechsystems/nautilus_trader) | Lifecycle/reconciliation architecture, broad venues, LGPL-3.0-only; no official MT5 adapter established in this review. | Architecture reference |
| 2 | [CCXT](https://github.com/ccxt/ccxt) | MIT; metadata Python >=3.10, many network/crypto/compiled dependencies, useful future crypto adapter. Not MT5 or a general retail Forex broker connector. Repository contains actual `.agents/skills` packages, principally crypto/exchange workflows, which do not enforce our account safeguards. | Defer until crypto venue needed |
| 3 | [Akinzou MetaTrader5-Python](https://github.com/Akinzou/MetaTrader5-Python) | Current metadata version 2.3.2. README and license field say CC BY-NC 4.0 but a classifier says MIT: unresolved conflict. Actual source uses pyautogui to enable Algo Trading on server retcode 10027 and retry loops. No test suite was established in inspected top-level structure. | Reject adoption; reference only |
| 4 | [ejtraderMT](https://github.com/ejtraderLabs/ejtraderMT) | GPL-3.0; extra MQL5 expert/ZeroMQ-style bridge. Requirements show old pins and extra ejtraderTH/ejtraderDB dependencies. README demonstrates exposed bridge/VNC ports and root/root defaults. Wider deployment and credential exposure than direct local API. | Avoid V1 |
| 5 | [pymt5adapter---DEPRECATED](https://github.com/nicholishen/pymt5adapter---DEPRECATED) | Explicitly deprecated. README demonstrates context-manager real-trading-disabled checks; license/current compatibility not established here. | Do not adopt |

Evidence: [CCXT metadata](https://raw.githubusercontent.com/ccxt/ccxt/master/pyproject.toml), [CCXT skill directory](https://github.com/ccxt/ccxt/tree/master/.agents/skills), [Akinzou metadata with conflicting license](https://raw.githubusercontent.com/Akinzou/MetaTrader5-Python/master/pyproject.toml), [Akinzou source](https://raw.githubusercontent.com/Akinzou/MetaTrader5-Python/master/src/PythonMetaTrader5/__init__.py), [ejtrader requirements](https://raw.githubusercontent.com/ejtraderLabs/ejtraderMT/master/requirements.txt).

### Official MT5 verified facts and proposed consequences

1. [Account properties](https://www.mql5.com/en/docs/constants/environment_state/accountinformation) distinguish DEMO, CONTEST and REAL and expose account/server identity, margin/stopout and netting/hedging modes. Proposed: pin login/server identity and require actual DEMO before every write, including modify/cancel/close. Unknown mode is rejected. No live implementation in this phase.
2. [Symbol info](https://www.mql5.com/en/docs/python_metatrader5/mt5symbolinfo_py) returns contract and currency fields, point, digits, trade tick size/value, volume bounds/step, stops/freeze levels and fill modes. Proposed: canonical instrument IDs map to exact broker symbol; never strip suffixes heuristically or assume every FX pip is 0.0001, every contract is 100,000 or every market shares execution rules. Use tick size rather than digits alone for legal prices.
3. [Profit calculation](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py) returns account-currency estimates; [margin calculation](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcmargin_py) excludes existing positions/orders. [Order check](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercheck_py) is not an execution guarantee.
4. [Order send](https://www.mql5.com/en/docs/python_metatrader5/mt5ordersend_py) returns a trade result and exposes magic, comment and order/position fields. [Return codes](https://www.mql5.com/en/docs/constants/errorswarnings/enum_trade_return_codes) distinguish placed, completed, partial and failed states. Proposed: never map all non-error calls to FILLED. Persist intent before submission, then all raw requests/results with secrets removed. A request that timed out locally may have reached the broker: enter UNKNOWN, reconcile, and prohibit automatic resubmission until resolved.
5. [History orders](https://www.mql5.com/en/docs/python_metatrader5/mt5historyordersget_py) and [history deals](https://www.mql5.com/en/docs/python_metatrader5/mt5historydealsget_py) can be filtered by order/position. Proposed: reconcile these with active orders and positions on startup, after uncertain writes and periodically; deduplicate broker tickets/deal IDs. Magic/comment aid attribution but are not broker-enforced idempotency keys or proof of exactly-once delivery.

Proposed lifecycle: CREATED -> RISK_RESERVED -> PRECHECKED -> SUBMITTED -> ACCEPTED/PARTIAL/FILLED/REJECTED/UNKNOWN -> CANCELLED/CLOSED/RECONCILED. Cancellation racing a fill still needs reconciliation. Limit and stop support is capability-dependent; simulate a stop-limit and pending lifecycle before enabling them. Start with market-entry requests carrying mandatory SL and confirm the actual server-side stop after fill. If initial protection cannot be attached, V1 blocks that entry path. No ordinary stop widening; changes that increase risk require new approval.

On netting accounts, multiple strategies share a symbol position; one virtual strategy exit can reduce another strategy's exposure. Start with one owner per symbol or a single target-position allocator. On hedging accounts close the intended position ticket and respect FIFO constraints. Risk covers all account exposure; strategies cannot assume isolated capital.

Emergency halt blocks new/increased exposure and may cancel pending entries while allowing deterministic risk-reducing actions on the pinned demo account. It must not accidentally disable stop monitoring. A separate operator command can request flattening; never claim a halt alone guarantees flat positions. Retain halt state across restarts. Notifications and LLM processes must not possess direct broker-write interfaces. Python module discipline alone does not create a security boundary against arbitrary code running under the same OS user.

## Skill 9: Price Alerts

Purpose: detect price/indicator/risk events and notify without duplicate noise. Inputs: fresh normalized quotes/closed bars, rule configuration and risk/execution events. Outputs: structured AlertEvent plus delivery attempts/status. Deterministic detection and delivery; optional natural-language explanation cannot change thresholds. Reuse delivery library, build event rules. Difficulty: Easy-Medium. MVP local logging/risk alerts; remote channels Phase 2.

| Rank | Project | Evidence and limits | Decision |
|---|---|---|---|
| 1 | [Apprise](https://github.com/caronc/apprise) | BSD-2-Clause, current metadata Python >=3.9, plugin-based notification service routing, tests and security policy visible; actual API tests inspected. Broad providers require selective dependency review; URLs can contain tokens. | Reuse selected channels |
| 2 | [APScheduler](https://github.com/agronholm/apscheduler) | MIT, current development metadata Python >=3.11, scheduler tests cover async/thread/process jobs. Version-specific API and serialization/data-store behavior matter; pin stable release. Not a market-data stream, durable trading engine or deduplication ledger. | Optional calendar/poll jobs |
| 3 | [python-telegram-bot](https://github.com/python-telegram-bot/python-telegram-bot) | LGPL-3.0-only, current metadata Python >=3.11, async API/httpx, explicit test dependencies. Release signature verification documented. Job-queue extra constrains APScheduler >=3.10.4,<3.12, so do not mix with APScheduler development/master API. | Alternative if Telegram-specific features needed |

Evidence: [Apprise metadata](https://github.com/caronc/apprise/blob/master/pyproject.toml), [API tests](https://raw.githubusercontent.com/caronc/apprise/master/tests/test_api.py), [APScheduler metadata](https://raw.githubusercontent.com/agronholm/apscheduler/master/pyproject.toml), [scheduler tests](https://raw.githubusercontent.com/agronholm/apscheduler/master/tests/test_schedulers.py), [Telegram metadata](https://raw.githubusercontent.com/python-telegram-bot/python-telegram-bot/master/pyproject.toml).

Proposed delivery rules: stable event key = instrument + rule/version + event/candle time + direction; durable unique constraint; cooldown and re-arm policy for threshold recrossing; persist outbox and attempts; bounded retry with backoff; redact credentials; notification failure never blocks protective order handling. Separate critical risk events from optional opportunity messages. Remote notifications are configured later and not sent by this research task.

## Implementation validation gates proposed

Unit/property tests: sizing never rounds upward beyond risk; conversions triangulate with fresh rates; long/short adverse move yields loss; pending risk reserved; stop on legal side/tick; external cashflows do not count as strategy performance. Replay and failure tests: concurrent EURUSD/GBPUSD signals; stale EURJPY conversion; account switched to REAL between preflight/write; netting symbol collision; unknown broker result; partial fill; cancel/fill race; crash after send before journal; stop rejection; manual position; crossed-market quotes; loss limit persists after restart. Acceptance is behavioral correctness and reconciliation, not profitability.
