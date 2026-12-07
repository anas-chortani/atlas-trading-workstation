"""ML meta-labelling study for the XAUUSD EMA50 pullback.

1. Replays the strategy with the same execution model as ema50_backtest.py on a
   year of real MT5 M15 bars (bid OHLC + per-bar spread).
2. For every trade, builds causal features at the signal candle (Atlas
   trading_agent.meta_labeling.signal_features).
3. Runs a purged, expanding walk-forward: the model is always trained on trades
   that had already closed, and predicts later, unseen signals. A signal is kept
   when its predicted probability is at least the training win rate (fixed rule).
4. Compares filtered vs unfiltered out-of-sample results on the SAME trades, with
   a 90% bootstrap interval, and writes reports/meta_label/.

    python strategies/xauusd_ema50/backtest/meta_label.py
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "src"))

import ema50_backtest as bt  # noqa: E402
from trading_agent import meta_labeling as ml  # noqa: E402
from trading_agent.core import Candle, calculate_features  # noqa: E402


def build_samples(bars, trades, cfg):
    candles = [Candle(b.time, b.open, b.high, b.low, b.close, (b.spread or cfg.spread_usd) * 100) for b in bars]
    features = calculate_features(candles)
    index = {b.time: i for i, b in enumerate(bars)}
    samples = []
    for t in trades:
        i = index[t.signal_time]
        risk_cash = t.lots * cfg.sl_usd * cfg.contract_size
        samples.append({"time": t.signal_time + 900, "exit_time": t.exit_time + 900,
                        "r": round(t.pnl / risk_cash, 4), "side": t.side,
                        "x": ml.signal_features(candles, features, i, t.side)})
    return samples


def write_report(result, summary, out_dir, data_name):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    public = ml.public(result)
    (out / "summary.json").write_text(json.dumps({"strategy_backtest": {k: v for k, v in summary.items() if k != "settings"},
                                                  "meta_label": public}, indent=2), encoding="utf-8")
    fmt = lambda ts: datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
    lines = ["# XAUUSD EMA50 pullback - ML meta-labelling study", "",
             f"Data: `{data_name}` - {summary['candles']} real MT5 M15 bars, {summary['from']} -> {summary['to']} (server time).", "",
             "## Strategy on the full period (no ML)", "",
             f"{summary['total_trades']} trades, win rate {summary['win_rate_pct']}%, profit factor {summary['profit_factor']}, "
             f"net {summary['net_profit']:,.2f} USD ({summary['net_profit_pct']}%), max drawdown {summary['max_drawdown_pct']}%.", "",
             "## ML filter, out-of-sample only", ""]
    o = public.get("out_of_sample")
    if o:
        b, f = o["baseline"], o["filtered"]
        lines += ["| | Take every signal | With ML filter |", "|---|---|---|",
                  f"| Trades | {b['trades']} | {f['trades']} ({o['kept_fraction'] * 100:.0f}% kept) |",
                  f"| Win rate | {b['win_rate'] * 100:.1f}% | {(f['win_rate'] or 0) * 100:.1f}% |",
                  f"| Expectancy | {b['expectancy_r']:.3f} R | {f['expectancy_r'] if f['expectancy_r'] is not None else 'n/a'} R |",
                  f"| Profit factor | {b['profit_factor']} | {f['profit_factor']} |",
                  f"| Total | {b['total_r']:.1f} R | {f['total_r']:.1f} R |", "",
                  f"- Improvement in expectancy: **{o['expectancy_improvement_r']:+.3f} R per trade**, "
                  f"90% bootstrap interval {o['improvement_90pct_interval'][0]:+.3f} to {o['improvement_90pct_interval'][1]:+.3f} R.",
                  f"- Out-of-sample AUC {o['auc']} (0.50 = no skill). Brier {o['brier']} vs {o['baseline_brier']} for the base rate.", ""]
    lines += [f"**Verdict: {public['verdict'].upper().replace('_', ' ')}.** {public['note']}", "",
              "## Walk-forward folds", "", "| Fold | Test period | Train | Purged | Test | Baseline exp. R | Filtered exp. R | AUC |",
              "|---|---|---|---|---|---|---|---|"]
    for n, fold in enumerate(public["folds"], 1):
        lines.append(f"| {n} | {fmt(fold['from'])} -> {fmt(fold['to'])} | {fold['train']} | {fold['purged']} | {fold['test']} | "
                     f"{fold['baseline']['expectancy_r']} | {fold['filtered']['expectancy_r']} | {fold['auc']} |")
    if public.get("final_model"):
        lines += ["", "## Final model (trained on all trades) - largest coefficients", "", "| Feature | Weight |", "|---|---|",
                  *[f"| {c['feature']} | {c['weight']} |" for c in public["final_model"]["coefficients"][:6]]]
    lines += ["", "## Method", "",
              "- Features are computed only from the closed signal candle and earlier candles. Directional features are "
              "signed by trade side.",
              "- Expanding walk-forward in 5 folds. Every training trade exited before the first signal of its test fold "
              "(purging) plus a one-bar embargo. Scaling is fitted on training trades only.",
              "- The keep rule is fixed in advance (probability >= training win rate). No threshold is tuned on test data.",
              "- `supported` requires a positive improvement, a 90% bootstrap lower bound above zero, at least 30 kept "
              "trades and a filtered profit factor above 1.",
              "- One study on one instrument and one year. Even a supported filter can fail in the future; forward-test on demo."]
    (out / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", default=str(HERE / "data" / "XAUUSD_M15_year_mt5.csv"))
    parser.add_argument("--report-dir", default=str(HERE.parent / "reports" / "meta_label"))
    args = parser.parse_args(argv)
    bars = bt.load_csv(args.csv)
    cfg = bt.Config()
    trades, summary = bt.run(bars, cfg)
    samples = build_samples(bars, trades, cfg)
    result = ml.walk_forward(samples, embargo_seconds=900)
    write_report(result, summary, args.report_dir, Path(args.csv).name)
    print(json.dumps({"trades": summary["total_trades"], "net": summary["net_profit"], "pf": summary["profit_factor"],
                      "verdict": result["verdict"], "out_of_sample": result.get("out_of_sample")}, indent=1))
    return result


if __name__ == "__main__":
    main()
