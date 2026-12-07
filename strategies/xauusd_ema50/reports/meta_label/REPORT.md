# XAUUSD EMA50 pullback - ML meta-labelling study

Data: `XAUUSD_M15_year_mt5.csv` - 23000 real MT5 M15 bars, 2025-12-04 17:30 -> 2026-12-07 14:00 (server time).

## Strategy on the full period (no ML)

487 trades, win rate 30.6%, profit factor 0.861, net -1,944.28 USD (-19.44%), max drawdown 21.94%.

## ML filter, out-of-sample only

| | Take every signal | With ML filter |
|---|---|---|
| Trades | 405 | 212 (52% kept) |
| Win rate | 31.9% | 32.6% |
| Expectancy | -0.051 R | -0.0303 R |
| Profit factor | 0.926 | 0.955 |
| Total | -20.8 R | -6.4 R |

- Improvement in expectancy: **+0.021 R per trade**, 90% bootstrap interval -0.095 to +0.128 R.
- Out-of-sample AUC 0.5056 (0.50 = no skill). Brier 0.22528 vs 0.21706 for the base rate.

**Verdict: NOT SUPPORTED.** No predictive skill out-of-sample (AUC 0.5056, Brier 0.2253 vs base rate 0.2171). The outcomes of these signals were not predictable from the features; take or skip signals on the base rules only.

## Walk-forward folds

| Fold | Test period | Train | Purged | Test | Baseline exp. R | Filtered exp. R | AUC |
|---|---|---|---|---|---|---|---|
| 1 | 2026-02-09 -> 2026-04-08 | 80 | 0 | 81 | -0.1553 | 0.0705 | 0.5937 |
| 2 | 2026-04-08 -> 2026-06-08 | 160 | 1 | 81 | -0.0067 | 0.3021 | 0.666 |
| 3 | 2026-06-08 -> 2026-08-07 | 242 | 0 | 81 | -0.081 | -0.0523 | 0.4921 |
| 4 | 2026-08-07 -> 2026-10-06 | 323 | 0 | 81 | 0.0677 | -0.0067 | 0.4476 |
| 5 | 2026-10-07 -> 2026-12-07 | 404 | 0 | 81 | -0.081 | -0.408 | 0.2857 |

## Final model (trained on all trades) - largest coefficients

| Feature | Weight |
|---|---|
| bandwidth_rank120 | -0.0839 |
| side_return16_atr | 0.0686 |
| hour_cos | -0.0652 |
| atr_ratio_prior64 | 0.0497 |
| atr_pct | -0.0389 |
| adx_unit | -0.0386 |

## Method

- Features are computed only from the closed signal candle and earlier candles. Directional features are signed by trade side.
- Expanding walk-forward in 5 folds. Every training trade exited before the first signal of its test fold (purging) plus a one-bar embargo. Scaling is fitted on training trades only.
- The keep rule is fixed in advance (probability >= training win rate). No threshold is tuned on test data.
- `supported` requires a positive improvement, a 90% bootstrap lower bound above zero, at least 30 kept trades and a filtered profit factor above 1.
- One study on one instrument and one year. Even a supported filter can fail in the future; forward-test on demo.
