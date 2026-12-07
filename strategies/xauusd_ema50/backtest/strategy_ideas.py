"""Out-of-sample test of candidate XAUUSD M15 strategy ideas.

Every idea is declared here once, with fixed parameters chosen BEFORE looking at the
data (textbook defaults, no tuning). Each one runs through the same execution model as
ema50_backtest.py (next-open entry, real per-bar spread, stop slippage, SL-first when a
candle touches both, max 2 entries per day, one position at a time) on the committed
year of MetaQuotes-Demo M15 bars.

The year is split by time:
  development = the first two thirds of the candles (ideas may be judged here),
  holdout     = the last third (looked at once, never used to choose anything).

An idea PASSES only when the development t-statistic of its per-trade R is at least
T_REQUIRED (a strict bar, because several ideas are tested at once) AND its holdout
mean R is above zero. Results are in R (profit / planned risk), so position sizing and
compounding do not change them.

    python strategies/xauusd_ema50/backtest/strategy_ideas.py
"""
from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import ema50_backtest as bt

HERE = Path(__file__).resolve().parent
DEV_FRACTION = 2 / 3
T_REQUIRED = 2.5          # about a 1% one-sided test per idea; roughly 5% family-wise over 7 ideas
LONDON_SERVER_HOURS = range(10, 19)   # MetaQuotes-Demo server is UTC+2/+3: about 08:00-17:00 London


def sma(values, period):
    out = [math.nan] * len(values)
    total = 0.0
    for i, v in enumerate(values):
        total += v
        if i >= period:
            total -= values[i - period]
        if i >= period - 1:
            out[i] = total / period
    return out


def stdev(values, period, mean):
    out = [math.nan] * len(values)
    for i in range(period - 1, len(values)):
        window = values[i - period + 1:i + 1]
        out[i] = math.sqrt(sum((v - mean[i]) ** 2 for v in window) / period)
    return out


def _cross(a, b, i):
    """+1 when a crosses above b on candle i, -1 when below, else 0."""
    if any(math.isnan(x) for x in (a[i], b[i], a[i - 1], b[i - 1])):
        return 0
    if a[i - 1] <= b[i - 1] and a[i] > b[i]:
        return 1
    if a[i - 1] >= b[i - 1] and a[i] < b[i]:
        return -1
    return 0


def _side(direction):
    return {1: "BUY", -1: "SELL"}.get(direction)


def ema50_pullback(bars):
    line = bt.ema([b.close for b in bars], 50)
    return lambda i: bt.signal_at(bars, line, i)


def ema50_london(bars):
    line = bt.ema([b.close for b in bars], 50)

    def signal(i):
        hour = datetime.fromtimestamp(bars[i].time, timezone.utc).hour
        return bt.signal_at(bars, line, i) if hour in LONDON_SERVER_HOURS else None
    return signal


def _macd(bars):
    closes = [b.close for b in bars]
    fast, slow = bt.ema(closes, 12), bt.ema(closes, 26)
    macd = [f - s for f, s in zip(fast, slow)]
    start = next(i for i, v in enumerate(macd) if not math.isnan(v))
    signal_line = [math.nan] * start + bt.ema(macd[start:], 9)
    return macd, signal_line, bt.ema(closes, 200)


def macd_cross_trend(bars):
    """MACD(12,26,9) crosses its signal line, in the direction of the EMA200."""
    macd, sig, trend = _macd(bars)

    def signal(i):
        direction = _cross(macd, sig, i)
        if direction and not math.isnan(trend[i]) and (bars[i].close - trend[i]) * direction > 0:
            return _side(direction)
        return None
    return signal


def macd_cross_tight(bars):
    """The scalper geometry seen in public bots: MACD cross, SL 1.50 USD, TP 1.00 USD."""
    macd, sig, _ = _macd(bars)

    def signal(i):
        side = _side(_cross(macd, sig, i))
        return (side, 1.5, 1.0) if side else None
    return signal


def ema_9_21_cross(bars):
    closes = [b.close for b in bars]
    fast, slow = bt.ema(closes, 9), bt.ema(closes, 21)
    return lambda i: _side(_cross(fast, slow, i))


def bollinger_reversion(bars):
    """Close back inside Bollinger(20, 2) after closing outside it. SL 5, TP 5 (mean target)."""
    closes = [b.close for b in bars]
    mid = sma(closes, 20)
    dev = stdev(closes, 20, mid)

    def signal(i):
        if math.isnan(dev[i - 1]):
            return None
        lower = lambda k: mid[k] - 2 * dev[k]
        upper = lambda k: mid[k] + 2 * dev[k]
        if closes[i - 1] < lower(i - 1) and closes[i] > lower(i):
            return ("BUY", 5.0, 5.0)
        if closes[i - 1] > upper(i - 1) and closes[i] < upper(i):
            return ("SELL", 5.0, 5.0)
        return None
    return signal


def donchian_breakout(bars):
    """Close beyond the highest high / lowest low of the previous 20 candles."""
    def signal(i):
        if i < 21:
            return None
        window = bars[i - 20:i]
        if bars[i].close > max(b.high for b in window) and bars[i - 1].close <= max(b.high for b in bars[i - 21:i - 1]):
            return "BUY"
        if bars[i].close < min(b.low for b in window) and bars[i - 1].close >= min(b.low for b in bars[i - 21:i - 1]):
            return "SELL"
        return None
    return signal


IDEAS = {
    "ema50_pullback": (ema50_pullback, "Client strategy: EMA50 pullback, SL 5 / TP 10 (baseline)"),
    "ema50_london": (ema50_london, "Same rule, signals only in London hours (server 10:00-18:59)"),
    "macd_cross_trend": (macd_cross_trend, "MACD(12,26,9) cross with EMA200 trend filter, SL 5 / TP 10"),
    "macd_cross_tight": (macd_cross_tight, "MACD cross, scalper geometry SL 1.50 / TP 1.00"),
    "ema_9_21_cross": (ema_9_21_cross, "EMA9 / EMA21 crossover, SL 5 / TP 10"),
    "bollinger_reversion": (bollinger_reversion, "Bollinger(20,2) re-entry, SL 5 / TP 5"),
    "donchian_breakout": (donchian_breakout, "20-candle close breakout, SL 5 / TP 10"),
}


def r_multiple(trade, cfg):
    sl = abs(trade.entry - trade.stop)
    return trade.pnl / (trade.lots * sl * cfg.contract_size)


def stats(rs):
    n = len(rs)
    if n == 0:
        return {"trades": 0, "win_rate_pct": 0.0, "mean_r": None, "total_r": 0.0, "t_stat": None}
    mean = sum(rs) / n
    sd = math.sqrt(sum((r - mean) ** 2 for r in rs) / (n - 1)) if n > 1 else 0.0
    return {"trades": n, "win_rate_pct": round(100 * sum(r > 0 for r in rs) / n, 1),
            "mean_r": round(mean, 4), "total_r": round(sum(rs), 2),
            "t_stat": round(mean / (sd / math.sqrt(n)), 2) if sd > 0 else None}


def evaluate(bars, cfg=None, spread_floor=None):
    cfg = cfg or bt.Config()
    split_time = bars[int(len(bars) * DEV_FRACTION)].time
    results = []
    for name, (factory, description) in IDEAS.items():
        trades, _ = bt.run(bars, cfg, signal=factory(bars), spread_floor=spread_floor)
        dev = [r_multiple(t, cfg) for t in trades if t.entry_time < split_time]
        hold = [r_multiple(t, cfg) for t in trades if t.entry_time >= split_time]
        d, h = stats(dev), stats(hold)
        passed = d["t_stat"] is not None and d["t_stat"] >= T_REQUIRED and (h["mean_r"] or 0) > 0
        results.append({"idea": name, "description": description, "development": d, "holdout": h,
                        "verdict": "PASS" if passed else "FAIL"})
    fmt = lambda ts: datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M")
    return {"from": fmt(bars[0].time), "split": fmt(split_time), "to": fmt(bars[-1].time),
            "candles": len(bars), "t_required": T_REQUIRED, "ideas": results}


def write_report(result, out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    cell = lambda s: (f"{s['trades']} | {s['win_rate_pct']}% | {s['mean_r'] if s['mean_r'] is not None else 'n/a'} | "
                      f"{s['t_stat'] if s['t_stat'] is not None else 'n/a'}")
    passed = [r["idea"] for r in result["ideas"] if r["verdict"] == "PASS"]
    lines = ["# XAUUSD M15 strategy ideas - out-of-sample test", "",
             f"Data: MetaQuotes-Demo M15 bid bars with the real per-bar spread, {result['candles']} candles. "
             f"Development {result['from']} -> {result['split']}; holdout {result['split']} -> {result['to']} (server time).",
             "", "Same execution model as the main backtest: next-open entry, real spread, stop slippage 0.05 USD, "
             "SL counted first when a candle touches both, max 2 entries per day, one position at a time. "
             "Parameters are textbook defaults fixed before the test. Results are per trade in R (profit / planned risk).",
             "", f"**Pass rule:** development t-statistic >= {result['t_required']} AND holdout mean R > 0.", "",
             "| Idea | Rule | Dev trades | Dev win | Dev mean R | Dev t | Holdout trades | Holdout win | Holdout mean R | Holdout t | Verdict |",
             "|---|---|---|---|---|---|---|---|---|---|---|",
             *[f"| {r['idea']} | {r['description']} | {cell(r['development'])} | {cell(r['holdout'])} | **{r['verdict']}** |"
               for r in result["ideas"]], "",
             f"**Result:** {', '.join(passed) if passed else 'no idea passed'}.", "",
             "**How to read this:** a mean R near -0.1 to -0.3 means the rule loses about the trading costs: it has no "
             "edge, and the spread decides the result. Seven ideas were tested, so one could look good by luck; that is "
             "why the bar is a t-statistic of 2.5 on development data plus a positive untouched holdout. Even a PASS "
             "would need a forward demo test on the client's broker before real money."]
    (out / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--csv", default=str(HERE / "data" / "XAUUSD_M15_year_mt5.csv"))
    parser.add_argument("--report-dir", default=str(HERE.parent / "reports" / "strategy_ideas"))
    parser.add_argument("--spread-profile", help="SpreadProfile.mq5 CSV: use its p95 per hour as a spread floor")
    args = parser.parse_args(argv)
    floor = bt.load_spread_floor(args.spread_profile) if args.spread_profile else None
    result = evaluate(bt.load_csv(args.csv), spread_floor=floor)
    write_report(result, args.report_dir)
    for r in result["ideas"]:
        print(f"{r['idea']:22s} dev {r['development']} | holdout {r['holdout']} -> {r['verdict']}")
    return result


if __name__ == "__main__":
    main()
