# Research upgrade audit — 2026-11-07

Baseline: Python 3.12, standard library only. 274 existing tests passed in
55.535 seconds before source changes. An earlier run had one transient Windows
loopback connection abort; its isolated 16-test HTTP suite and the full rerun passed.

## Existing architecture

Immutable completed candles feed causal indicator features and three transparent
technical strategy checklists. The separate direction classifier uses ten features,
regularized logistic regression, non-overlapping forecast labels, train-only
scaling, three purged expanding development folds and a final untouched holdout.
The opportunity journal freezes hypothetical entry/SL/TP observations and keeps
unclear and expired outcomes separate. Its results are not executable fills or P&L.
The three-second market/catalyst review never trains models. REST and streaming
retain source/freshness labels and the shared free request budget.

Weaknesses: no rolling validation, calibration, model comparison, permutation
importance or distribution-drift gate; the existing replay tests a different
strategy; no feature-group out-of-sample ablation; saved observations lack grouped
uncertainty estimates. Research fitting currently runs synchronously in the HTTP
handler. SQLite initialization resets user_version to 1, which needs correction
before additive research-run migrations.

## Milestones and controls

1. A — purged expanding/rolling development comparison, nested chronological
   calibration, sealed final holdout, fold dispersion, permutation stability,
   reliability and PSI drift gating. Preserve the legacy reference report fields.
2. B — a separate cost-aware final-holdout model-signal simulator, next-open
   entries, explicit assumptions, dependent bootstrap intervals and conservative
   no-edge verdicts.
3. C — causal feature groups with development-only ablations. Freeze feature and
   model choices before the final holdout; discard groups without evidence.
4. D — grouped opportunity observations, Wilson intervals, sample warnings,
   regime/confluence context, planned-level R statistics and a unit-explicit
   position-size calculator.
5. E — bounded background jobs, immutable-content caching and append-only
   reproducibility records through additive SQLite migration. Preserve the old
   research endpoint and exports; add an asynchronous endpoint.

Run the full suite after each milestone. The principal risks are adaptive selection
leakage, correlated observations, inadequate samples, unavailable higher-timeframe
warm-up and uncertain execution costs. Historical scores do not establish a trade
win probability. Insufficient, drifted or baseline-losing results withhold live
probabilities. Repeated manual research on the same holdout remains a limitation.

No UI redesign, new provider, paid dependency, broker or execution integration is
part of this work. Existing data and schemas are retained.

## Verified milestones

- A: 306 tests passed in 62.979 seconds. Added nested validation, two logistic
  regularizations and boosted stumps, calibration diagnostics, six development
  folds, permutation stability, PSI and extrapolation guards. Adversarial tests
  verify that final-holdout changes cannot affect model/scaler/calibrator
  selection. JavaScript syntax check passed for the minimal existing-panel note.
- B: 331 tests passed in 66.875 seconds. Added final-holdout next-open model
  experiments with explicit costs, dependent-bootstrap intervals, matched prior
  baseline and cost stress. Additional audit tightened the development-selection
  label purge against the sealed holdout boundary; its regression test passes.
- C: 354 tests passed in 111.913 seconds. Added causal, masked feature groups and
  development-only coverage/ablation. A fixed-order logistic prefilter can miss
  interactions; development metrics are selection evidence, not unbiased
  performance estimates. The final holdout remains the unseen evaluation.
- D: 372 tests passed in 127.225 seconds. Added all-record grouped outcome/R
  statistics, Wilson/sample warnings, frozen future regime metadata, closed
  M15/H1/H4/D1 context and explicit-unit sizing APIs. Legacy summary/export
  contracts remain unchanged. Source histories are not mixed across imports.
- E: 396 tests passed in 117.608 seconds. Added a bounded worker/async API,
  immutable queued snapshots and content-addressed datasets, append-only run
  records, additive v2 migrations and compact three-second review inputs. Real
  loopback tests verify background execution, stable input under chart changes,
  deduplicated datasets with separate cache-hit run IDs, legacy endpoint shape
  and complete archive retrieval. Expected storage-failure injection logs an
  error during tests; its lifecycle recovery assertions pass. Final JavaScript
  syntax check passed. No third-party dependency was introduced.

## Installed-workspace smoke check

The verified v0.5 Atlas parent/child were stopped after identity checks and the
saved SQLite database was backed up to
`data/workspace.before-v06-20261107-155415.sqlite3`. The v0.6 loopback instance
started successfully. Schema v2, SQLite integrity, all four saved opportunities,
their frozen entry/SL/TP/identity fields, existing workspace keys and configured
provider were verified. New analytics/context/job endpoints returned correctly;
no broker/order API was introduced. This check establishes installation/data
retention, not live market accuracy or profitable trading performance.

An actual asynchronous EURUSD run on already-saved provider history also
completed and archived its dataset, seed and code version without requesting
fresh history. The available independent sample was insufficient, so its
probability stayed null and its edge verdict was no_edge_detected. No positive
performance result was inferred from this installation check.
