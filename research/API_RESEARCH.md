# Research and analytics JSON contract

All outputs are hypothetical research observations, not fills, P&L, trade win
probabilities or guarantees. Prices retain their Practice/History/Live source.
All existing endpoints and report fields remain available. Fields below are
additive; missing fields in older saved reports mean **not evaluated**.

## Direction research

`POST /api/research/run` retains the existing payload (`symbol`, optional
`horizon_bars` of 4/8/12, optional boolean `refresh_history`) and report envelope.
Reports also appear under `GET /api/state` → `research.reports[SYMBOL]`.

The compatibility endpoint waits for its dedicated worker and returns HTTP 200
with `{ok, report, state}`. New clients should use the asynchronous endpoint
below. `state` returns compact new summaries: it omits v2 comparison/fold/OOS/
permutation arrays, feature-selection fold/comparison arrays and edge trades/
bootstrap resamples. Legacy fields are unchanged. `details_available` and
`run_id` link to the complete immutable report archive. Missing detail is not
zero evidence. The complete synchronous `report` retains all new fields.

`report.validation` and `report.feature_importance` retain the original fixed
logistic reference metrics and coefficient associations. Their results do not
govern new forecasts. The existing research panel displays the new holdout when
available, with a short protocol/drift note; there is no layout redesign.

`report.validation_v2` contains:

- `version`, `seed`, `sample_count`, `feature_names`, `status`.
- `protocol`: immutable candidate parameters, raw/Platt calibration variants,
  expanding/rolling modes, rolling window, embargo and predeclared signal
  thresholds. Selection occurs in development only; the final holdout is neither
  used for selection nor refitted.
- `comparison[]`: candidate/calibration ID, availability, development baseline
  verdict, proper-loss summaries, per-mode dispersion and per-fold evidence.
- `selected_model`: chosen candidate, parameters, calibration and selection scope.
  A selected diagnostic model may still have `development_beats_baseline=false`.
- `folds[]`, `fold_dispersion`, `holdout`: train/core/calibration/test counts and
  time bounds, purge/embargo, core-only scaler fit scope, calibration status,
  training prior, raw/calibrated and baseline metrics. Dispersion reports count,
  mean, population standard deviation, minimum and maximum, not independent-fold
  confidence bounds.
- Metrics: Brier, log loss (natural log), ECE, accuracy, balanced accuracy and ten
  reliability bins (count, mean prediction, observed up fraction, absolute gap).
  Empty/undefined quantities are `null`. Proper losses describe overall quality;
  ECE alone does not establish calibration or edge.
- `permutation_importance`: development-test block permutation increase in Brier,
  per-fold/repeat variability and positive-fold fraction. This is descriptive
  model dependence; it is not causal and never selects features on the holdout.
- `drift`: fixed pre-holdout reference quantile bins, smoothed proportions,
  per-feature PSI, maximum PSI, threshold `.25`, current/reference counts and
  `within_reference` / `drifted` / `unknown`. At least 30 recent closed feature
  vectors and 60 reference vectors are needed. PSI is a heuristic, not a p-value.
- `gate`: historical evidence gate and live allowance. It can fail even when a
  diagnostic candidate is selected. Never convert this boolean or a checklist
  score into a probability.
- `prediction`: the same source/freshness-gated snapshot estimate as the existing
  `report.prediction`; use the top-level prediction with the current catalyst
  review for presentation. Missing/stale/new candle contexts invalidate it.
- `oos_predictions[]`: **historical final-holdout diagnostic scores only**, with
  candle index, feature/label timestamps, observed label, probability of a higher
  future close, training prior and predeclared LONG/SHORT/HOLD side. These remain
  historical diagnostics when live probability is withheld. They are not current
  opportunities, TP/SL outcomes or validated trade win chances.

The target remains `close[t+h] > close[t]`; ties are not-up. Completed candles
only, non-overlapping label horizons, chronological nested calibration and
train-only scaling are required. Human reuse of a holdout can still overfit it.

## Cost-aware model edge experiment

`report.edge_test` is a separate experiment on `validation_v2.oos_predictions`:

- `verdict`: `no_edge_detected` or `historical_support_only`, with
  `verdict_reasons` and `direction_validation_passed`. Failure of direction
  validation forces the conservative no-edge verdict.
- `protocol`, `assumptions`: frozen .55/.45 thresholds, next observed open,
  fixed-horizon close, reference-price/bid convention, indicative pip or explicit
  bps spread, adverse slippage on each side and zero assumed commission. Stocks
  use assumed 10 bps spread/2 bps slippage per side; FX/gold use candle spread
  assumptions plus .2 pip slippage per side. No venue execution is verified.
- `metrics`: trade count, wins/losses/breakeven, hit rate, expectancy (fractional
  fixed-reference-notional return), bps and ATR-risk-unit expectancy, profit
  factor, additive-index maximum drawdown, per-trade Sharpe/Sortino, gross/cost
  means. Ratios are not annualized. R uses 1.5× feature-time ATR; it is not an
  applied protective stop or account risk. Undefined values are `null`.
- `trades[]`: immutable historical signal/entry/exit times, assumed fills/costs,
  net/gross returns and matched training-prior baseline; no actual orders/fills.
- `confidence_intervals`: percentile dependent-bootstrap intervals, valid and
  requested resample counts, confidence level and status. Trade count is a fixed
  observed sample size; its bootstrap bounds do not describe arrival uncertainty.
- `bootstrap`: seed, 500 resamples, circular block lengths 3/5 and sensitivity
  results; dependent observations/regime changes still limit inference.
- `baseline_comparison`: paired, same-cost training-prior direction on the same
  windows and paired excess-expectancy intervals.
- `cost_stress`: fixed 1/1.5/2 cost multipliers; no tuning to holdout returns.
- `excluded_predictions`, `warnings`: missing/future/gapped/overlapping/duplicate
  or ineligible cases are skipped with counts. Current live gates are not
  retroactively inferred from today's news. This is a raw-score experiment.

## Feature-group selection

`report.feature_selection` contains `selected_indices`, `selected_features`,
`accepted_groups`, `dropped_groups`, `group_comparisons[]`, `baseline_folds`,
`selected_folds`, `coverage`, `unavailable_groups`, `protocol`, `reproducibility`
and `feature_provenance`. Missing older reports mean no group evaluation.

Groups are `atr_returns`, `volatility_regime`, `session`, `support_resistance`
and `multi_timeframe_M15/H1/H4/D1` when strictly higher than the source interval.
Eligibility needs at least 30 genuinely observed development values and more than
50% development coverage. Historical higher context uses only complete buckets
closed by `feature_at`; missing/stale/warming context becomes masked features,
never repaired market data. Daily histories have no inferred intraday session.

The screen uses a fixed L2=.2 logistic model and fixed alphabetical forward
addition order. Each group's per-fold proper-loss comparison is against the
currently retained set. Both protocols require mean Brier gain >.0005, log-loss
gain >.001 and at least two of three fold wins. It can miss interactions and
features that help another estimator. Groups that lack evidence are dropped.
Development labels are purged/embargoed against the sealed holdout boundary too.

Development metrics are reused for feature/model selection and are **selection
evidence, not unbiased performance estimates**. Only the later final holdout is
unseen evaluation. `validation_v2.feature_names` is authoritative;
`provenance.selected_feature_names` repeats it. Old `provenance.feature_names`
and old model/scaler training keys describe the preserved logistic reference.
`provenance.authoritative_fit` identifies the new core fit/calibration and fitted
pipeline fingerprint. Code versions and development data fingerprints support
reproduction without claiming independent experiments from repeated runs.

## Saved observations, market context and risk arithmetic

- `GET /api/analytics/opportunities` → `{ok, analytics}`. The same cached result
  appears at `state.analytics.opportunities`. It covers all saved observations,
  independently of the recent-record display limit. Existing summary/CSV fields
  are unchanged.
- `analytics.overall` and `breakdowns.strategy/timeframe/symbol/session/direction/regime`
  contain total/success/failure/unclear/expired/open/decisive counts,
  `conditional_success_fraction`, `conditional_success_interval` (Wilson 95%,
  null without decisive cases), `small_sample` and `planned_level_r` statistics.
  R is frozen-level arithmetic (TP/risk for success; −1 for failure), with mean,
  median, standard deviation, min/max and sample/missing-level counts. Unclear,
  expired and open cases are excluded. These are not fill/cost-adjusted returns.
- Session bins use the issue timestamp: 00–07 UTC Asia, 07–13 Europe, 13–21 US,
  21–24 late. These are fixed clock bins, not DST-aware venue sessions.
  New observations freeze `regime_at_issue`; old ones remain `UNKNOWN`.
- Wilson intervals assume independent trials. Correlated/overlapping setups can
  make them optimistic; fractions are descriptive, never future win odds.
- `GET /api/analytics/context?symbol=EURUSD` → `{ok, context}` with `frames`
  M15/H1/H4/D1, counts, close times, status/staleness, EMA bias, ADX, ATR%,
  prior ATR% quantile reference and regime (`TREND`, `RANGE`, `HIGH_VOLATILITY`,
  `WARMING_UP`). EMA50/100 + ADX≥25 describe trend; ATR% above the prior 90th
  percentile (at least 60 observations) describes high volatility. Unexplained
  gaps truncate warm-up. Context is descriptive history, not verified live data.
  `agreement`, `conflict`, `bullish`, `bearish`, `neutral`, `usable_frames` exclude
  stale/warming/missing frames. Histories are real saved data; no upsampling,
  network fetch, invented bucket or cross-source history mixing is performed.
- `POST /api/risk/position-size` → `{ok, position_size, state}`. Required numeric
  fields: `account_size`, `risk_percent`, `sl_distance` (or both `entry` and
  `stop_loss`), `price_unit`, `value_per_price_unit`. Optional `size_step` (.01),
  `min_size` (0), `max_size`, `account_currency`, `size_unit`.

Example FX: account=10000 USD, risk=1%, SL distance=.002, price_unit=.0001,
value_per_price_unit=10 USD per pip per lot, size_step=.01 → .50 lots.
Example gold: account=10000 USD, risk=1%, SL distance=5 USD/ounce,
price_unit=1, value_per_price_unit=1 USD per one-ounce size unit, size_step=1
→20 ounces. These are arithmetic assumptions; no broker lot or conversion is
inferred. Response includes `risk_budget`, `loss_per_size_unit_at_stop`,
`unrounded_size`, floored `size`, `assumed_loss_at_stop`, `unused_risk_budget`,
minimum/maximum flags and original inputs. Gaps, slippage, commissions and margin
are excluded, so actual losses could differ. No account/broker connection exists.

## Background jobs, archived runs and reproducibility

- `POST /api/research/jobs`: same validated payload as `/api/research/run`.
  HTTP **202** → `{ok, job, state}`. Input is copied before enqueue; chart changes
  cannot replace it. An explicit history refresh runs later on the worker and
  still shares the existing request cap/backoff. The completed fetched snapshot
  is the one archived. No credentials are put in the job payload.
- `GET /api/research/jobs` → worker state, pending limit, last storage error and
  eight latest jobs. `GET /api/research/jobs/ID` → `{ok, job}` plus archive note.
  A job contains `id`, timestamps, validated payload, `status`, `error`, `run_id`.
  States: `queued`, `running`, `completed`, `failed`, `interrupted`. One worker,
  two pending jobs; overflow is HTTP 409. Restart marks unfinished work interrupted.
  Jobs are not automatically retried or reinterpreted as completed research.
- `GET /api/research/runs/RUN_ID` → `{ok, run, historical_archive:true, note}`.
  `run` contains its ID/timestamp, dataset fingerprint, `record` and full `report`.
  These are historical snapshots; use current state/review for live presentation.
- `GET /api/research/datasets/FINGERPRINT` → `{ok, dataset, historical_archive:true}`.
  Dataset includes schema, source, timeframe and completed immutable candle
  contents (including missing-volume provenance). No keys are included.
- Unknown/malformed archive IDs return HTTP 404. Invalid submissions are HTTP
  400. Existing Host/Origin/loopback restrictions apply unchanged.

Every completed computation, insufficient-data result and cache-served request
gets a new `report.run_id`. `provenance` adds `dataset_fingerprint`,
`code_version`, `seed`, `cache_hit`. A record stores these identifiers plus
report fingerprint, Python/platform versions, request time, symbol/timeframe/
source, horizon/target, bounded validation/feature protocols, selected model and
feature names, calibration/fit fingerprint, cost/bootstrap parameters and
instrument research units. Identical immutable datasets are deduplicated;
run-specific timestamps/cache flags stay in run records, not dataset contents.

Migration v2 adds `research_datasets`, `research_runs`, `research_jobs` and indexes
using additive CREATE statements in a transaction. Existing workspace/journal/
opportunity tables and exports are retained; initialization no longer resets
`user_version=1`. Run records have no update/delete API. There is no automatic
record pruning or source-code rollback. Hashes identify code/data, not a claim
that repeated research attempts are statistically independent.

The three-second loop consumes only compact model identity/prediction/provenance
and catalyst context. It does not run selection, fitting, calibration, importance
or bootstraps. Old pre-v2 numerical estimates are withheld until research is rerun.
