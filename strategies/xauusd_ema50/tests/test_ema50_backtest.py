"""Rule and execution tests for the XAUUSD EMA50 pullback backtester."""
import math
import re
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "backtest"))

import ema50_backtest as bt  # noqa: E402

DAY0 = 1_796_515_200  # 2026-12-05 00:00 UTC


def bars_from(rows, start=DAY0):
    return [bt.Bar(start + i * 900, *row) for i, row in enumerate(rows)]


def flat_then(rows, level=2000.0, count=120):
    """A flat warm-up at ``level`` so EMA50 == level, followed by ``rows``."""
    return [(level, level, level, level)] * count + rows


class EmaTests(unittest.TestCase):
    def test_ema_is_sma_seeded_and_converges(self):
        values = [float(i) for i in range(1, 101)]
        line = bt.ema(values, 50)
        self.assertTrue(math.isnan(line[48]))
        self.assertAlmostEqual(line[49], sum(range(1, 51)) / 50)
        self.assertLess(line[-1], values[-1])


class SignalTests(unittest.TestCase):
    def test_buy_pullback_touches_and_closes_above(self):
        rows = flat_then([(2001, 2002, 2000.5, 2001.5), (2001.5, 2001.6, 1999.8, 2001.2)])
        bars = bars_from(rows)
        line = bt.ema([b.close for b in bars], 50)
        self.assertEqual(bt.signal_at(bars, line, len(bars) - 1), "BUY")

    def test_sell_pullback_touches_and_closes_below(self):
        rows = flat_then([(1999, 1999.5, 1998, 1998.5), (1998.5, 2000.4, 1998.4, 1998.8)])
        bars = bars_from(rows)
        line = bt.ema([b.close for b in bars], 50)
        self.assertEqual(bt.signal_at(bars, line, len(bars) - 1), "SELL")

    def test_no_signal_without_touch(self):
        rows = flat_then([(2003, 2004, 2002.5, 2003.5), (2003.5, 2004, 2003, 2003.8)])
        bars = bars_from(rows)
        line = bt.ema([b.close for b in bars], 50)
        self.assertIsNone(bt.signal_at(bars, line, len(bars) - 1))

    def test_cross_from_below_is_not_a_buy_pullback(self):
        rows = flat_then([(1998, 1998.5, 1997.5, 1998), (1998, 2003, 1997.9, 2002.5)])
        bars = bars_from(rows)
        line = bt.ema([b.close for b in bars], 50)
        self.assertIsNone(bt.signal_at(bars, line, len(bars) - 1))


class ExecutionTests(unittest.TestCase):
    def cfg(self, **kw):
        return bt.Config(spread_usd=.3, stop_slippage_usd=.05, **kw)

    def test_buy_take_profit_is_exactly_10_usd_from_ask_fill(self):
        rows = flat_then([(2001, 2002, 2000.5, 2001.5), (2001.5, 2001.6, 1999.8, 2001.2),
                          (2001.3, 2001.5, 2000, 2001), (2001, 2012, 2000.5, 2011)])
        trades, summary = bt.run(bars_from(rows), self.cfg())
        t = trades[0]
        self.assertEqual((t.side, t.reason), ("BUY", "TP"))
        self.assertAlmostEqual(t.entry, 2001.6)          # open 2001.3 + spread 0.30
        self.assertAlmostEqual(t.stop, t.entry - 5)
        self.assertAlmostEqual(t.target, t.entry + 10)
        self.assertAlmostEqual(t.pnl, 10 * 100 * t.lots)
        self.assertEqual(summary["wins"], 1)

    def test_same_candle_sl_and_tp_counts_as_stop(self):
        rows = flat_then([(2001, 2002, 2000.5, 2001.5), (2001.5, 2001.6, 1999.8, 2001.2),
                          (2001.3, 2015, 1990, 2001)])
        trades, _ = bt.run(bars_from(rows), self.cfg())
        self.assertEqual(trades[0].reason, "SL")
        self.assertLess(trades[0].pnl, 0)

    def test_gap_through_stop_fills_at_open(self):
        rows = flat_then([(2001, 2002, 2000.5, 2001.5), (2001.5, 2001.6, 1999.8, 2001.2),
                          (2001.3, 2001.5, 2000, 2001), (1990, 1991, 1989, 1990.5)])
        trades, _ = bt.run(bars_from(rows), self.cfg())
        self.assertAlmostEqual(trades[0].exit, 1990 - .05)

    def test_risk_sizing_half_percent(self):
        self.assertEqual(bt.position_size(10_000, bt.Config()), 0.10)   # 50 USD / (5 USD x 100 oz)
        self.assertEqual(bt.position_size(1_000, bt.Config()), 0.01)
        self.assertEqual(bt.position_size(100, bt.Config()), 0.01)      # broker minimum

    def test_max_two_trades_per_day(self):
        cycle = [(2001, 2002, 2000.5, 2001.5), (2001.5, 2001.6, 1999.8, 2001.2),
                 (2001.3, 2001.5, 1995, 1996), (1996, 1997, 1995.5, 1996)] + \
                [(2000, 2000.2, 1999.8, 2000)] * 4
        rows = flat_then(cycle * 6)
        trades, _ = bt.run(bars_from(rows), self.cfg())
        days = {}
        for t in trades:
            day = t.entry_time // 86400
            days[day] = days.get(day, 0) + 1
        self.assertTrue(trades)
        self.assertLessEqual(max(days.values()), 2)

    def test_one_position_at_a_time(self):
        rows = flat_then([(2001, 2002, 2000.5, 2001.5), (2001.5, 2001.6, 1999.8, 2001.2)] * 10)
        trades, _ = bt.run(bars_from(rows), self.cfg())
        for a, b in zip(trades, trades[1:]):
            self.assertGreaterEqual(b.entry_time, a.exit_time)


class RealDataReportTests(unittest.TestCase):
    def test_report_on_committed_real_data(self):
        csv_path = HERE / "backtest" / "data" / "XAUUSD_M15_last1000_mt5.csv"
        bars = bt.load_csv(csv_path)
        self.assertEqual(len(bars), 1000)
        self.assertTrue(all(b.time % 900 == 0 for b in bars))
        trades, summary = bt.run(bars)
        with tempfile.TemporaryDirectory() as tmp:
            bt.write_report(trades, summary, bt.Config(), tmp)
            report = (Path(tmp) / "REPORT.md").read_text(encoding="utf-8")
        for field in ("Total trades", "Win rate", "Profit factor", "Max drawdown"):
            self.assertIn(field, report)
        self.assertEqual(summary["total_trades"], summary["wins"] + summary["losses"])


class SourceHygieneTests(unittest.TestCase):
    """The deliverables must be clean: no DLLs, no grid/martingale, SL/TP on every order."""
    def test_mql5_has_no_dll_or_recovery_logic(self):
        source = (HERE / "mt5" / "XAUUSD_EMA50_Pullback.mq5").read_text(encoding="utf-8")
        self.assertNotRegex(source, r"#import|\.dll")
        self.assertNotRegex(source.lower(), r"martingale|grid|averag|recover")
        calls = re.findall(r"trade\.(Buy|Sell)\(([^)]*)\)", source)
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertEqual(len(call[1].split(",")), 6, call)  # volume, symbol, price, sl, tp, comment

    def test_pine_has_sl_tp_labels_and_alerts(self):
        pine = (HERE / "pine" / "XAUUSD_EMA50_Pullback.pine").read_text(encoding="utf-8")
        self.assertTrue(pine.startswith("//@version=6"))
        for token in ("strategy.exit", "label.new", "line.new", "alert(", "maxTradesPerDay"):
            self.assertIn(token, pine)
        self.assertNotIn("lookahead_on", pine)

    def test_ea_v110_funnel_and_risk_locks(self):
        source = (HERE / "mt5" / "XAUUSD_EMA50_Pullback.mq5").read_text(encoding="utf-8")
        for token in ("InpDailyLossPercent", "InpMaxDrawdownPercent", "InpResetDrawdownLock", "InpDailySummary",
                      "F_RISK_LOCK", "RiskLockReason()", "RollDay()", "SendNotification", "GlobalVariableSet"):
            self.assertIn(token, source)
        # every skip path is counted, and the lock is checked before an order can be sent
        on_tick = source[source.index("void OnTick()"):]
        self.assertLess(on_tick.index("RiskLockReason()"), on_tick.index("trade.Buy("))
        for reason in ("F_OFF", "F_POSITION", "F_DAILY_LIMIT", "F_SPREAD", "F_LOT", "F_ALGO", "F_RISK_LOCK",
                       "F_ORDER_FAILED", "F_TRADED"):
            self.assertIn("Count(" + reason, on_tick)

    def test_helper_scripts_are_read_only(self):
        for name in ("ExportBars.mq5", "SpreadProfile.mq5"):
            text = (HERE / "mt5" / name).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"OrderSend|CTrade|trade\.|#import")
        self.assertIn("CopyTicksRange", (HERE / "mt5" / "SpreadProfile.mq5").read_text(encoding="utf-8"))


class EngineExtensionTests(unittest.TestCase):
    def test_custom_signal_with_its_own_geometry(self):
        rows = flat_then([(2000, 2001, 1999, 2000)] * 3 + [(2000, 2000.4, 1999.9, 2000.2), (2000.2, 2000.3, 1997, 1998)])
        bars = bars_from(rows)
        cfg = bt.Config(spread_usd=0.0, stop_slippage_usd=0.0)
        fire = len(bars) - 4
        trades, _ = bt.run(bars, cfg, signal=lambda i: ("BUY", 1.5, 1.0) if i == fire else None)
        self.assertEqual(len(trades), 1)
        t = trades[0]
        self.assertEqual((t.entry, t.stop, t.target), (2000.0, 1998.5, 2001.0))
        self.assertEqual(t.lots, bt.position_size(cfg.initial_balance, cfg, 1.5))

    def test_spread_floor_raises_costs_only_where_given(self):
        bars = bt.load_csv(HERE / "backtest" / "data" / "XAUUSD_M15_last1000_mt5.csv")
        _, base = bt.run(bars)
        _, same = bt.run(bars, spread_floor={})
        _, worse = bt.run(bars, spread_floor={h: 1.0 for h in range(24)})
        self.assertEqual(base["net_profit"], same["net_profit"])
        self.assertLess(worse["net_profit"], base["net_profit"])


class StrategyIdeasTests(unittest.TestCase):
    def test_every_idea_runs_with_dev_and_holdout(self):
        import strategy_ideas
        bars = bt.load_csv(HERE / "backtest" / "data" / "XAUUSD_M15_last1000_mt5.csv")
        result = strategy_ideas.evaluate(bars)
        self.assertEqual([r["idea"] for r in result["ideas"]], list(strategy_ideas.IDEAS))
        self.assertLess(result["from"], result["split"])
        self.assertLess(result["split"], result["to"])
        for r in result["ideas"]:
            self.assertIn(r["verdict"], ("PASS", "FAIL"))

    def test_signals_only_use_closed_candles(self):
        """Changing the future must not change a past signal (no look-ahead)."""
        import strategy_ideas
        bars = bt.load_csv(HERE / "backtest" / "data" / "XAUUSD_M15_last1000_mt5.csv")
        cut = 700
        future = bars[:cut] + [bt.Bar(b.time, b.open * 1.1, b.high * 1.1, b.low * 1.1, b.close * 1.1, b.spread)
                               for b in bars[cut:]]
        for name, (factory, _) in strategy_ideas.IDEAS.items():
            a, b = factory(bars), factory(future)
            self.assertEqual([a(i) for i in range(1, cut)], [b(i) for i in range(1, cut)], name)

    def test_committed_study_requires_strict_evidence(self):
        import json
        summary = json.loads((HERE / "reports" / "strategy_ideas" / "summary.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(summary["candles"], 20000)
        for r in summary["ideas"]:
            passed = (r["development"]["t_stat"] or 0) >= summary["t_required"] and (r["holdout"]["mean_r"] or 0) > 0
            self.assertEqual(r["verdict"], "PASS" if passed else "FAIL", r["idea"])


if __name__ == "__main__":
    unittest.main()


class MetaLabelStudyTests(unittest.TestCase):
    def test_study_runs_and_reports_out_of_sample_only(self):
        import meta_label
        with tempfile.TemporaryDirectory() as tmp:
            result = meta_label.main(["--csv", str(HERE / "backtest" / "data" / "XAUUSD_M15_last1000_mt5.csv"),
                                      "--report-dir", tmp])
            report = (Path(tmp) / "REPORT.md").read_text(encoding="utf-8")
        self.assertEqual(result["verdict"], "insufficient")  # 20 trades cannot train a model
        self.assertIn("Verdict: INSUFFICIENT", report)

    def test_committed_year_study_is_honest(self):
        import json
        summary = json.loads((HERE / "reports" / "meta_label" / "summary.json").read_text(encoding="utf-8"))
        meta = summary["meta_label"]
        self.assertGreaterEqual(meta["samples"], 400)
        self.assertIn(meta["verdict"], ("supported", "weak", "not_supported"))
        if meta["out_of_sample"]["auc"] < .55:
            self.assertNotEqual(meta["verdict"], "supported")
