"""XAUUSD M15 EMA50 pullback - deterministic backtester (Python 3.12 stdlib only).

Rules (identical to the Pine script and the MT5 EA):
  BUY  signal on a CLOSED candle i: close[i-1] > EMA50[i-1], low[i] <= EMA50[i], close[i] > EMA50[i]
  SELL signal on a CLOSED candle i: close[i-1] < EMA50[i-1], high[i] >= EMA50[i], close[i] < EMA50[i]
  Entry at the next candle's open. Stop loss 5 USD and take profit 10 USD from the fill.
  Risk 0.5% of equity per trade, max 2 entries per UTC day, one position at a time.

Execution model (MT5 convention): candle prices are BID. Buys fill at ASK = bid + spread
and exit on BID; sells fill at BID and exit on ASK. Stop exits receive extra adverse
slippage. A candle touching both SL and TP is counted as a STOP (conservative). A gap
through the stop fills at the open. Optional commission per lot per side.

    python strategies/xauusd_ema50/backtest/ema50_backtest.py --csv <file> --report-dir <dir>
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class Bar:
    time: int
    open: float
    high: float
    low: float
    close: float
    spread: float | None = None   # real per-bar spread (USD) when the data source provides it


@dataclass
class Config:
    ema_period: int = 50
    sl_usd: float = 5.0
    tp_usd: float = 10.0
    risk_percent: float = 0.5
    max_trades_per_day: int = 2
    initial_balance: float = 10_000.0
    contract_size: float = 100.0          # ounces per lot (Exness / ADSS XAUUSD standard lot)
    lot_step: float = 0.01
    min_lot: float = 0.01
    max_lot: float = 50.0
    spread_usd: float = 0.30              # modelled average XAUUSD spread
    stop_slippage_usd: float = 0.05       # extra adverse fill on stop-loss exits
    commission_per_lot_side: float = 0.0  # Exness Standard = 0; set for commission accounts
    use_bar_spread: bool = True           # use the data's per-bar spread when present (MT5 export)
    warmup_bars: int = 100                # EMA settles before the first signal


@dataclass
class Trade:
    side: str
    signal_time: int
    entry_time: int
    entry: float
    stop: float
    target: float
    lots: float
    exit_time: int = 0
    exit: float = 0.0
    reason: str = ""
    pnl: float = 0.0
    balance_after: float = 0.0
    extra: dict = field(default_factory=dict)


def load_csv(path):
    bars = []
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            raw = row.get("time_server") or row["time_utc"]
            stamp = datetime.strptime(raw.replace(".", "-"), "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
            spread = row.get("spread_usd")
            bars.append(Bar(int(stamp.timestamp()), float(row["open"]), float(row["high"]),
                            float(row["low"]), float(row["close"]), float(spread) if spread not in (None, "") else None))
    bars.sort(key=lambda b: b.time)
    return bars


def load_spread_floor(path, column="p95_usd"):
    """{server_hour: USD} from a SpreadProfile.mq5 / mt5_bridge spread-profile CSV."""
    floor = {}
    with open(path, newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            if row.get(column) not in (None, ""):
                floor[int(row["server_hour"])] = float(row[column])
    return floor


def ema(values, period):
    """Standard EMA seeded with the SMA of the first ``period`` values (TradingView/MT5 style)."""
    out = [math.nan] * len(values)
    if len(values) < period:
        return out
    k = 2 / (period + 1)
    out[period - 1] = sum(values[:period]) / period
    for i in range(period, len(values)):
        out[i] = values[i] * k + out[i - 1] * (1 - k)
    return out


def signal_at(bars, line, i):
    """BUY / SELL / None for the closed candle ``i`` (uses only i and i-1)."""
    if i < 1 or math.isnan(line[i]) or math.isnan(line[i - 1]):
        return None
    prev, bar = bars[i - 1], bars[i]
    if prev.close > line[i - 1] and bar.low <= line[i] and bar.close > line[i]:
        return "BUY"
    if prev.close < line[i - 1] and bar.high >= line[i] and bar.close < line[i]:
        return "SELL"
    return None


def position_size(equity, cfg, sl_usd=None):
    risk_cash = equity * cfg.risk_percent / 100
    per_lot = (sl_usd or cfg.sl_usd) * cfg.contract_size
    lots = math.floor(risk_cash / per_lot / cfg.lot_step + 1e-9) * cfg.lot_step
    return round(min(cfg.max_lot, max(cfg.min_lot, lots)), 2)


def run(bars, cfg=None, signal=None, spread_floor=None):
    """Replay ``bars``. ``signal(i)`` may replace the EMA50 rule: it returns None, "BUY"/"SELL",
    or ("BUY"/"SELL", sl_usd, tp_usd). ``spread_floor`` maps server hour -> minimum spread (USD),
    e.g. the p95 from SpreadProfile.mq5, to stress the per-bar spread."""
    cfg = cfg or Config()
    line = ema([b.close for b in bars], cfg.ema_period)
    if signal is None:
        signal = lambda i: signal_at(bars, line, i)

    def spread_of(b):
        value = b.spread if cfg.use_bar_spread and b.spread is not None else cfg.spread_usd
        if spread_floor:
            value = max(value, spread_floor.get(datetime.fromtimestamp(b.time, timezone.utc).hour, 0.0))
        return value
    balance = cfg.initial_balance
    trades, open_trade, per_day = [], None, {}
    for i in range(len(bars)):
        bar = bars[i]
        spread = spread_of(bar)
        if open_trade is not None:
            t = open_trade
            if t.side == "BUY":   # exits on BID = candle prices
                hit_stop, hit_target = bar.low <= t.stop, bar.high >= t.target
                stop_fill = min(t.stop, bar.open) - cfg.stop_slippage_usd
            else:                 # exits on ASK = candle + spread
                hit_stop = bar.high + spread >= t.stop
                hit_target = bar.low + spread <= t.target
                stop_fill = max(t.stop, bar.open + spread) + cfg.stop_slippage_usd
            if hit_stop or hit_target:
                t.exit_time = bar.time
                t.reason = "SL" if hit_stop else "TP"
                t.exit = round(stop_fill if hit_stop else t.target, 5)
                direction = 1 if t.side == "BUY" else -1
                gross = direction * (t.exit - t.entry) * cfg.contract_size * t.lots
                t.pnl = round(gross - 2 * cfg.commission_per_lot_side * t.lots, 2)
                balance = round(balance + t.pnl, 2)
                t.balance_after = balance
                trades.append(t)
                open_trade = None
        if open_trade is not None or i < cfg.warmup_bars or i + 1 >= len(bars):
            continue
        side = signal(i)
        if side is None:
            continue
        sl_usd, tp_usd = cfg.sl_usd, cfg.tp_usd
        if isinstance(side, tuple):
            side, sl_usd, tp_usd = side
        nxt = bars[i + 1]
        day = datetime.fromtimestamp(nxt.time, timezone.utc).date().isoformat()
        if per_day.get(day, 0) >= cfg.max_trades_per_day:
            continue
        per_day[day] = per_day.get(day, 0) + 1
        entry = nxt.open + spread_of(nxt) if side == "BUY" else nxt.open
        stop = entry - sl_usd if side == "BUY" else entry + sl_usd
        target = entry + tp_usd if side == "BUY" else entry - tp_usd
        open_trade = Trade(side, bar.time, nxt.time, round(entry, 5), round(stop, 5), round(target, 5),
                           position_size(balance, cfg, sl_usd))
        # The entry candle itself can hit SL/TP: it is evaluated at the top of the next loop.
    if open_trade is not None:
        last = bars[-1]
        exit_price = last.close if open_trade.side == "BUY" else last.close + spread_of(last)
        direction = 1 if open_trade.side == "BUY" else -1
        open_trade.exit_time, open_trade.exit, open_trade.reason = last.time, exit_price, "END"
        open_trade.pnl = round(direction * (exit_price - open_trade.entry) * cfg.contract_size * open_trade.lots
                               - 2 * cfg.commission_per_lot_side * open_trade.lots, 2)
        balance = round(balance + open_trade.pnl, 2)
        open_trade.balance_after = balance
        trades.append(open_trade)
    return trades, summarize(trades, cfg, bars)


def summarize(trades, cfg, bars):
    wins = [t.pnl for t in trades if t.pnl > 0]
    losses = [t.pnl for t in trades if t.pnl <= 0]
    equity = peak = cfg.initial_balance
    max_dd = max_dd_pct = 0.0
    streak = worst_streak = 0
    for t in trades:
        equity = t.balance_after
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
        max_dd_pct = max(max_dd_pct, (peak - equity) / peak * 100 if peak else 0)
        streak = streak + 1 if t.pnl <= 0 else 0
        worst_streak = max(worst_streak, streak)
    net = round(sum(t.pnl for t in trades), 2)
    fmt = lambda ts: datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M")
    return {
        "symbol": "XAUUSD", "timeframe": "M15", "candles": len(bars),
        "from": fmt(bars[0].time) if bars else None, "to": fmt(bars[-1].time + 900) if bars else None,
        "total_trades": len(trades), "wins": len(wins), "losses": len(losses),
        "win_rate_pct": round(100 * len(wins) / len(trades), 2) if trades else 0.0,
        "profit_factor": round(sum(wins) / -sum(losses), 3) if losses and sum(losses) < 0 else None,
        "net_profit": net, "net_profit_pct": round(100 * net / cfg.initial_balance, 2),
        "final_balance": round(cfg.initial_balance + net, 2),
        "max_drawdown": round(max_dd, 2), "max_drawdown_pct": round(max_dd_pct, 2),
        "expectancy_per_trade": round(net / len(trades), 2) if trades else 0.0,
        "average_win": round(sum(wins) / len(wins), 2) if wins else 0.0,
        "average_loss": round(sum(losses) / len(losses), 2) if losses else 0.0,
        "largest_win": max(wins, default=0.0), "largest_loss": min(losses, default=0.0),
        "max_consecutive_losses": worst_streak,
        "buy_trades": sum(t.side == "BUY" for t in trades), "sell_trades": sum(t.side == "SELL" for t in trades),
        "exits": {r: sum(t.reason == r for t in trades) for r in ("TP", "SL", "END")},
        "settings": asdict(cfg),
    }


def equity_svg(trades, cfg, width=900, height=260):
    points = [cfg.initial_balance] + [t.balance_after for t in trades]
    lo, hi = min(points), max(points)
    if hi == lo:
        hi, lo = hi + 1, lo - 1
    pad = 28
    xy = [(pad + i * (width - 2 * pad) / max(1, len(points) - 1),
           pad + (hi - v) * (height - 2 * pad) / (hi - lo)) for i, v in enumerate(points)]
    path = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}" for i, (x, y) in enumerate(xy))
    colour = "#16a34a" if points[-1] >= points[0] else "#dc2626"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">'
            f'<rect width="100%" height="100%" fill="#0f0f12"/>'
            f'<text x="{pad}" y="18" fill="#e6c27a" font-family="Segoe UI,Arial" font-size="13">'
            f'XAUUSD M15 EMA50 pullback - balance after each trade (USD)</text>'
            f'<text x="{pad}" y="{height - 8}" fill="#9a9488" font-family="Segoe UI,Arial" font-size="11">'
            f'start {points[0]:,.2f}  min {lo:,.2f}  max {hi:,.2f}  end {points[-1]:,.2f}</text>'
            f'<path d="{path}" fill="none" stroke="{colour}" stroke-width="2"/></svg>')


def write_report(trades, summary, cfg, out_dir, sensitivity=None):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps({**summary, "sensitivity": sensitivity or []}, indent=2), encoding="utf-8")
    with (out / "trades.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator=chr(10))
        writer.writerow(["#", "side", "signal_utc", "entry_utc", "entry", "stop", "target", "lots",
                         "exit_utc", "exit", "reason", "pnl_usd", "balance"])
        fmt = lambda ts: datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M")
        for n, t in enumerate(trades, 1):
            writer.writerow([n, t.side, fmt(t.signal_time), fmt(t.entry_time), t.entry, t.stop, t.target, t.lots,
                             fmt(t.exit_time), t.exit, t.reason, t.pnl, t.balance_after])
    (out / "equity.svg").write_text(equity_svg(trades, cfg), encoding="utf-8")
    s = summary
    rows = [("Period", f"{s['from']} -> {s['to']} ({s['candles']} candles)"),
            ("Total trades", f"{s['total_trades']} ({s['buy_trades']} buy / {s['sell_trades']} sell)"),
            ("Wins / losses", f"{s['wins']} / {s['losses']}"), ("Win rate", f"{s['win_rate_pct']}%"),
            ("Profit factor", s["profit_factor"] if s["profit_factor"] is not None else "n/a (no losing trades)"),
            ("Net profit", f"{s['net_profit']:,.2f} USD ({s['net_profit_pct']}%)"),
            ("Max drawdown", f"{s['max_drawdown']:,.2f} USD ({s['max_drawdown_pct']}%)"),
            ("Expectancy / trade", f"{s['expectancy_per_trade']:,.2f} USD"),
            ("Average win / loss", f"{s['average_win']:,.2f} / {s['average_loss']:,.2f} USD"),
            ("Max consecutive losses", s["max_consecutive_losses"]),
            ("Exits", ", ".join(f"{k} {v}" for k, v in s["exits"].items()))]
    lines = ["# XAUUSD M15 EMA50 pullback - backtest report", "",
             f"Data: {s.get('data_source', 'real XAU/USD M15 candles')}. Times are the data source's clock. "
             "Spread, stop slippage and commission are included.", "",
             "| Metric | Value |", "|---|---|", *[f"| {k} | {v} |" for k, v in rows], "",
             "## Settings", "", "| Setting | Value |", "|---|---|",
             *[f"| {k} | {v} |" for k, v in s["settings"].items()], ""]
    if sensitivity:
        lines += ["## Cost sensitivity (same data, fixed spread instead of the real per-bar spread)", "", "| Spread USD | Trades | Win rate | Profit factor | Net USD | Max DD % |",
                  "|---|---|---|---|---|---|",
                  *[f"| {r['spread_usd']} | {r['total_trades']} | {r['win_rate_pct']}% | {r['profit_factor']} | "
                    f"{r['net_profit']:,.2f} | {r['max_drawdown_pct']}% |" for r in sensitivity], ""]
    lines += ["![Equity](equity.svg)", "", "Full trade list: [trades.csv](trades.csv).", "",
              "**Limits:** 1000 M15 candles are about two weeks of gold, so the trade count is small and the result "
              "is not statistically conclusive. Candle data cannot show the order of prices inside a candle; a candle "
              "touching both SL and TP is counted as a loss. Broker spreads, swaps and slippage vary. Past results do "
              "not guarantee future profit."]
    (out / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="XAUUSD M15 EMA50 pullback backtest")
    parser.add_argument("--csv", default=str(here / "data" / "XAUUSD_M15_last1000_mt5.csv"))
    parser.add_argument("--source", default="MetaQuotes-Demo MT5 server (bid OHLC + per-bar spread)")
    parser.add_argument("--report-dir", default=str(here.parent / "reports" / "python_backtest"))
    parser.add_argument("--balance", type=float, default=10_000.0)
    parser.add_argument("--spread", type=float, default=0.30)
    parser.add_argument("--commission", type=float, default=0.0, help="USD per lot per side")
    parser.add_argument("--spread-profile", help="SpreadProfile.mq5 CSV: use its p95 per hour as a spread floor")
    args = parser.parse_args(argv)
    floor = load_spread_floor(args.spread_profile) if args.spread_profile else None
    bars = load_csv(args.csv)
    cfg = Config(initial_balance=args.balance, spread_usd=args.spread, commission_per_lot_side=args.commission)
    trades, summary = run(bars, cfg, spread_floor=floor)
    if floor:
        summary["spread_floor"] = f"p95 per server hour from {Path(args.spread_profile).name}"
    sensitivity = []
    for spread in (0.0, 0.20, 0.30, 0.50):
        _, s = run(bars, Config(initial_balance=args.balance, spread_usd=spread, use_bar_spread=False,
                                commission_per_lot_side=args.commission))
        sensitivity.append({"spread_usd": spread, **{k: s[k] for k in ("total_trades", "win_rate_pct", "profit_factor",
                                                                     "net_profit", "max_drawdown_pct")}})
    summary["data_source"] = args.source
    write_report(trades, summary, cfg, args.report_dir, sensitivity)
    print(json.dumps({k: v for k, v in summary.items() if k != "settings"}, indent=2))
    return summary


if __name__ == "__main__":
    main()
