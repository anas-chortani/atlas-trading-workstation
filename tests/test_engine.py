import copy
import math
import unittest
from unittest.mock import patch

from trading_agent.core import Candle, SPECS, atr, calculate_features, ema, parse_csv, rsi, sample_market_data, scan
from trading_agent.replay import conversion_rate, replay


START = 1785715200  # 2026-08-03 UTC, M15-aligned


def bars(count=230, price=1.1, spread=1.):
    return [Candle(START + i*900, price, price+.001, price-.001, price, spread) for i in range(count)]


def entry_once(candles, features, index):
    return ("BUY", "Test trigger") if index == 200 else ("WAIT", "No trigger")


class IndicatorTests(unittest.TestCase):
    def test_ema_is_sma_seeded_then_recursive(self):
        self.assertEqual(ema([1., 2., 3., 4.], 3), [None, None, 2., 3.])

    def test_wilder_rsi_handles_flat_and_one_way(self):
        self.assertEqual(rsi([5.]*20)[-1], 50.)
        self.assertEqual(rsi(list(range(20)))[-1], 100.)
        self.assertEqual(rsi(list(reversed(range(20))))[-1], 0.)

    def test_atr_includes_gaps(self):
        candles = [Candle(START, 1., 1.1, .9, 1.), Candle(START+900, 1.5, 1.6, 1.4, 1.5)]
        self.assertAlmostEqual(atr(candles, 2)[1], .4)

    def test_features_are_causal(self):
        data = sample_market_data(260)["EURUSD"]
        short = calculate_features(data[:230]); full = calculate_features(data)
        self.assertEqual(short, full[:230])
        future = data[:230] + [Candle(c.timestamp, c.open*1.7, c.high*1.7, c.low*1.7, c.close*1.7, c.spread_pips) for c in data[230:]]
        self.assertEqual(short, calculate_features(future)[:230])

    def test_scan_outputs_only_json_safe_numbers(self):
        result = scan(sample_market_data(250))
        import json
        self.assertTrue(json.dumps(result, allow_nan=False))
        self.assertEqual(result["EURUSD"]["timeframe"], "M15")


class CsvTests(unittest.TestCase):
    def test_csv_offset_and_valid_ohlc(self):
        text = "timestamp,open,high,low,close,spread_pips\n2026-08-03T01:00:00+01:00,1.1,1.2,1.0,1.15,1.2\n"
        parsed = parse_csv(text, "EURUSD")
        self.assertEqual(parsed[0].timestamp, START)
        self.assertEqual(parsed[0].spread_pips, 1.2)

    def test_naive_duplicate_future_invalid_ohlc_and_sub_m15_rejected(self):
        header = "timestamp,open,high,low,close\n"
        for line in ("2026-08-03T00:00:00,1,2,.5,1.5", "2099-01-01T00:00:00Z,1,2,.5,1.5",
                     "2026-08-03T00:00:00Z,1,1.1,.5,1.5", "2026-08-03T00:01:00Z,1,2,.5,1.5"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                parse_csv(header+line, "EURUSD")
        row = "2026-08-03T00:00:00Z,1,2,.5,1.5\n"
        with self.assertRaises(ValueError):
            parse_csv(header+row+row, "EURUSD")

    def test_nonfinite_or_negative_prices_cannot_enter_core(self):
        for price in (float('nan'), float('inf'), -1., 0., True):
            with self.assertRaises(ValueError):
                Candle(START, price, 2., .5, 1.)


class ConversionTests(unittest.TestCase):
    def test_jpy_positive_and_negative_executable_sides(self):
        quotes = {"USDJPY": (150., 150.02, START)}
        self.assertAlmostEqual(conversion_rate("JPY", "USD", quotes, START), 1/150.02)
        self.assertAlmostEqual(conversion_rate("JPY", "USD", quotes, START, liability=True), 1/150.)

    def test_cross_path_and_stale_quotes(self):
        quotes = {"EURGBP": (.85, .8502, START), "EURUSD": (1.1, 1.1002, START)}
        self.assertAlmostEqual(conversion_rate("GBP", "USD", quotes, START), 1.1/.8502)
        with self.assertRaises(ValueError):
            conversion_rate("JPY", "USD", quotes, START)
        with self.assertRaises(ValueError):
            conversion_rate("GBP", "USD", quotes, START+1801)


class ReplayTests(unittest.TestCase):
    @patch("trading_agent.replay.signal_at", side_effect=entry_once)
    def test_next_bar_entry_and_total_ledger_reconciles(self, _):
        result = replay({"EURUSD": bars()})
        self.assertEqual(len(result["trades"]), 1)
        trade = result["trades"][0]
        self.assertEqual(trade["entry_time"], START+201*900)
        self.assertGreater(trade["entry"], 1.1)  # ask plus slippage
        self.assertAlmostEqual(result["metrics"]["net_profit"], sum(t["pnl"] for t in result["trades"]), places=3)
        self.assertLessEqual(trade["planned_risk"], 25.00001)
        self.assertEqual(result["equity"][-1]["open_positions"], 0)

    @patch("trading_agent.replay.signal_at", side_effect=entry_once)
    def test_gap_loss_is_not_capped_at_one_r(self, _):
        candles = bars()
        for i in range(202, len(candles)):
            candles[i] = Candle(START+i*900, 1.05, 1.051, 1.049, 1.05, 1.)
        result = replay({"EURUSD": candles})
        trade = result["trades"][0]
        self.assertEqual(trade["reason"], "STOP_GAP")
        self.assertLess(trade["pnl"], -trade["planned_risk"]*5)

    @patch("trading_agent.replay.signal_at", side_effect=entry_once)
    def test_intrabar_collision_chooses_stop(self, _):
        candles = bars(); candles[201] = Candle(START+201*900, 1.1, 1.2, 1.0, 1.1, 1.)
        trade = replay({"EURUSD": candles})["trades"][0]
        self.assertEqual(trade["reason"], "STOP_AMBIGUOUS")
        self.assertLess(trade["pnl"], 0)

    @patch("trading_agent.replay.signal_at", side_effect=entry_once)
    def test_shared_capacity_blocks_second_correlated_entry(self, _):
        result = replay({"EURUSD": bars(), "GBPUSD": bars(price=1.25)}, {"max_portfolio_risk": .003})
        self.assertEqual(len(result["trades"]), 1)
        self.assertTrue(any("portfolio stop-risk" in r["reason"] for r in result["rejections"]))

    @patch("trading_agent.replay.signal_at", side_effect=entry_once)
    def test_currency_cap_blocks_concentration(self, _):
        result = replay({"EURUSD": bars()}, {"max_currency_gross_leverage": .1})
        self.assertFalse(result["trades"])
        self.assertTrue(any("currency-factor" in r["reason"] for r in result["rejections"]))

    @patch("trading_agent.replay.signal_at", side_effect=entry_once)
    def test_kill_switch_and_currency_blackout(self, _):
        result = replay({"EURUSD": bars()}, {"kill_switch": True})
        self.assertEqual(result["metrics"]["trade_count"], 0)
        result = replay({"EURUSD": bars()}, {"blackout_windows": [{"start": START, "end": START+300*900, "currencies": ["EUR"]}]})
        self.assertEqual(result["metrics"]["trade_count"], 0)
        self.assertTrue(any("blackout" in r["reason"] for r in result["rejections"]))

    def test_daily_loss_latch_blocks_new_pair_on_floating_loss(self):
        euro = bars(); sterling = bars(price=1.3)
        euro[202] = Candle(START+202*900, 1.1, 1.101, 1.089, 1.09, 1.)
        for i in range(203, len(euro)):
            euro[i] = Candle(START+i*900, 1.09, 1.091, 1.089, 1.09, 1.)
        def trigger(candles, features, index):
            expected = 200 if candles[0].close < 1.2 else 202
            return ("BUY", "test") if index == expected else ("WAIT", "no")
        with patch("trading_agent.replay.signal_at", side_effect=trigger):
            result = replay({"EURUSD": euro, "GBPUSD": sterling}, {"atr_multiplier": 10., "daily_loss_limit": .0005})
        self.assertTrue(any(r["symbol"] == "GBPUSD" and "Daily equity loss" in r["reason"] for r in result["rejections"]))
        self.assertEqual([t["symbol"] for t in result["trades"]], ["EURUSD"])

    @patch("trading_agent.replay.signal_at", side_effect=entry_once)
    def test_shorter_history_position_closes_before_valuation_goes_stale(self, _):
        result = replay({"EURUSD": bars(count=220), "GBPUSD": bars(count=230, price=1.3)})
        trade = next(t for t in result["trades"] if t["symbol"] == "EURUSD")
        self.assertEqual(trade["reason"], "END_OF_DATA")
        self.assertEqual(trade["exit_time"], START+220*900)

    @patch("trading_agent.replay.signal_at", side_effect=entry_once)
    def test_missing_conversion_and_minimum_size_skip(self, _):
        result = replay({"EURGBP": bars(price=.85)})
        self.assertTrue(any("conversion path" in r["reason"] for r in result["rejections"]))
        result = replay({"EURUSD": bars()}, {"initial_balance": 1.})
        self.assertTrue(any("minimum volume" in r["reason"] for r in result["rejections"]))

    def test_repeatability_and_json_safe_results(self):
        import json
        data = sample_market_data(450)
        first = replay(data); second = replay(data)
        self.assertEqual(first, second)
        json.dumps(first, allow_nan=False)

    @patch("trading_agent.replay.signal_at", return_value=("SELL", "Short test"))
    def test_short_stop_uses_ask_and_legal_volume_grid(self, _):
        candles = bars()
        candles[201] = Candle(START+201*900, 1.1, 1.1035, 1.099, 1.1, 2.)
        custom = copy.deepcopy(SPECS)
        custom["EURUSD"].update(volume_min=.03, volume_step=.03, volume_max=.1)
        result = replay({"EURUSD": candles}, specs=custom)
        self.assertTrue(result["trades"])
        for trade in result["trades"]:
            self.assertLessEqual(trade["lots"], .09+1e-9)
            self.assertAlmostEqual((trade["lots"]-.03)/.03, round((trade["lots"]-.03)/.03), places=6)
        self.assertEqual(result["trades"][0]["reason"], "STOP")

    def test_higher_timeframe_data_is_not_mislabeled_m15(self):
        hourly = [Candle(START+i*3600, 1.1, 1.101, 1.099, 1.1) for i in range(220)]
        with self.assertRaises(ValueError):
            replay({"EURUSD": hourly})

    def test_invalid_config_cannot_relax_checks_with_nan(self):
        for config in ({"risk_per_trade": float('nan')}, {"initial_balance": float('inf')},
                       {"max_positions": True}, {"kill_switch": "false"}, {"unknown": 1}):
            with self.subTest(config=config), self.assertRaises(ValueError):
                replay({"EURUSD": bars()}, config)


if __name__ == "__main__":
    unittest.main()
