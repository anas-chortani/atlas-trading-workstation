"""Setup geometry, freshness, causality and time-window regression checks."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from trading_agent.core import Candle, SPECS, calculate_features, sample_market_data
from trading_agent.opportunities import (
    analyze_opportunities, _candidate_at, _historical_window, _plan,
)


class OpportunityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = sample_market_data(900)
        cls.fixtures = {}
        for symbol, candles in cls.data.items():
            features = calculate_features(candles)
            for index in range(len(candles) - 1, 200, -1):
                candidate = _candidate_at(candles, features, index)
                if candidate and not candidate.get("conflict") and _plan(candles, features, index, candidate, SPECS[symbol]):
                    cls.fixtures.setdefault(candidate["direction"], (symbol, candles[:index + 1]))
        assert set(cls.fixtures) == {"BUY", "SELL"}

    def analyze(self, direction="BUY", **overrides):
        symbol, candles = self.fixtures[direction]
        now = candles[-1].timestamp + 930
        ctx = {"source": "live", "provider_configured": True,
               "quote": {"price": candles[-1].close, "timestamp": now}}
        ctx.update(overrides)
        result = analyze_opportunities({symbol: candles}, context={symbol: ctx}, now=now)
        return result, result["opportunities"][symbol], symbol, candles, now

    def test_confirmed_live_long_and_short_have_valid_cost_aware_geometry(self):
        for direction in ("BUY", "SELL"):
            with self.subTest(direction=direction):
                aggregate, result, symbol, _, _ = self.analyze(direction)
                self.assertEqual(result["action"], direction)
                self.assertEqual(aggregate["best_symbol"], symbol)
                low, high = result["entry"]["low"], result["entry"]["high"]
                if direction == "BUY":
                    self.assertLess(result["stop_loss"], low)
                    self.assertLess(high, result["take_profit"])
                else:
                    self.assertLess(result["take_profit"], low)
                    self.assertLess(high, result["stop_loss"])
                self.assertGreaterEqual(result["reward_risk"], 1.5)
                self.assertTrue(json.dumps(result, allow_nan=False))

    def test_three_strategies_are_detected_from_real_synthetic_candle_geometry(self):
        seen = set()
        for candles in self.data.values():
            features = calculate_features(candles)
            for index in range(200, len(candles)):
                candidate = _candidate_at(candles, features, index)
                if candidate and not candidate.get("conflict"):
                    seen.add(candidate["strategy"])
        self.assertEqual(seen, {"range_breakout", "trend_pullback", "range_rejection"})

    def test_sample_and_imported_data_never_return_actionable_buy_or_sell(self):
        for source in ("sample", "imported", "legacy", "unknown"):
            with self.subTest(source=source):
                aggregate, result, _, _, _ = self.analyze(source=source)
                self.assertEqual(result["action"], "WAIT")
                self.assertEqual(result["candidate_direction"], "BUY")
                self.assertIsNotNone(result["entry"])
                self.assertIsNone(aggregate["best_symbol"])
                self.assertTrue(result["hypothetical"])

    def test_unconfigured_failed_paused_or_closed_feed_blocks_new_entries(self):
        for changes in ({"provider_configured": False}, {"feed_error": "quota"}, {"halted": True},
                        {"market_open": False}, {"blockers": ["USD calendar blackout"]}):
            with self.subTest(changes=changes):
                _, result, _, _, _ = self.analyze(**changes)
                self.assertEqual(result["action"], "WAIT")
                self.assertTrue(result["blockers"])

    def test_missing_stale_future_and_nonfinite_quotes_are_rejected(self):
        _, _, _, candles, now = self.analyze()
        price = candles[-1].close
        for quote in ({}, {"price": price, "timestamp": now - 361},
                      {"price": price, "timestamp": now + 6},
                      {"price": float("nan"), "timestamp": now},
                      {"price": price, "timestamp": float("inf")}):
            with self.subTest(quote=quote):
                _, result, _, _, _ = self.analyze(quote=quote)
                self.assertEqual(result["action"], "WAIT")
                json.dumps(result, allow_nan=False)

    def test_price_outside_entry_zone_and_beyond_stop_target_is_never_actionable(self):
        for direction in ("BUY", "SELL"):
            _, base, _, _, now = self.analyze(direction)
            for price in (base["stop_loss"], base["take_profit"], base["entry"]["high"] + .001):
                _, result, _, _, _ = self.analyze(direction, quote={"price": price, "timestamp": now})
                self.assertEqual(result["action"], "WAIT")
                self.assertTrue(any("entry zone" in message for message in result["blockers"]))

    def test_stale_candles_and_expired_setup_remain_wait_with_fresh_quote(self):
        symbol, candles = self.fixtures["BUY"]
        now = candles[-1].timestamp + 900 + 1801
        ctx = {"source": "live", "quote": {"price": candles[-1].close, "timestamp": now}}
        result = analyze_opportunities({symbol: candles}, context={symbol: ctx}, now=now)["opportunities"][symbol]
        self.assertEqual(result["action"], "WAIT")
        self.assertTrue(any("stale" in blocker for blocker in result["blockers"]))
        self.assertTrue(any("expired" in blocker for blocker in result["blockers"]))

    def test_future_candles_cannot_change_a_past_decision_or_drawing(self):
        aggregate, result, symbol, candles, now = self.analyze()
        base = candles[-1]
        future = candles + [Candle(base.timestamp + 900 * i, base.close * 1.5, base.close * 1.6,
                                   base.close * 1.4, base.close * 1.55) for i in range(1, 6)]
        ctx = {symbol: {"source": "live", "provider_configured": True,
                        "quote": {"price": base.close, "timestamp": now}}}
        expanded = analyze_opportunities({symbol: future}, context=ctx, now=now)
        self.assertEqual(aggregate, expanded)

    def test_all_drawing_coordinates_are_prices_and_confirmed_pivots_are_available(self):
        _, result, _, candles, now = self.analyze()
        kinds = {line["kind"] for line in result["drawings"]["lines"]}
        self.assertTrue({"support", "resistance", "entry", "stop", "target"} <= kinds)
        for line in result["drawings"]["lines"]:
            for point in line["points"]:
                self.assertGreater(point["price"], 0)
                self.assertLessEqual(point.get("available_at", now), now)
            self.assertLessEqual(line.get("available_at", now), now)
        for zone in result["drawings"]["zones"]:
            self.assertLessEqual(zone["low"], zone["high"])
            self.assertGreater(zone["from_time"], candles[-1].timestamp)

    def test_warmup_missing_spec_and_wrong_timeframe_return_wait_without_plans(self):
        symbol, candles = self.fixtures["BUY"]
        now = candles[-1].timestamp + 930
        contexts = {symbol: {"source": "live", "quote": {"price": candles[-1].close, "timestamp": now}}}
        for data in ({symbol: candles[:100]}, {"UNKNOWN": candles}, {symbol: candles[::4]}, {symbol: []}):
            output = analyze_opportunities(data, context=contexts, now=now)
            result = next(iter(output["opportunities"].values()))
            self.assertEqual(result["action"], "WAIT")
            self.assertIsNone(result["entry"])
            self.assertIsNone(output["best_symbol"])

    def test_no_forced_trade_on_flat_chart_and_empty_universe(self):
        _, _, symbol, candles, now = self.analyze()
        flat = [Candle(bar.timestamp, 1.1, 1.1003, 1.0997, 1.1) for bar in candles]
        output = analyze_opportunities({symbol: flat}, now=now)
        result = output["opportunities"][symbol]
        self.assertEqual(result["action"], "WAIT")
        self.assertIsNone(result["candidate_direction"])
        self.assertIsNone(result["stop_loss"])
        self.assertIsNone(result["holding_time"])
        self.assertIsNone(output["best_symbol"])
        self.assertEqual(analyze_opportunities({}, now=now)["ranked"], [])

    def test_quality_and_time_fields_do_not_claim_win_odds_or_exact_close(self):
        _, result, _, _, _ = self.analyze()
        self.assertLessEqual(result["quality_score"], 100)
        self.assertIn("not a win probability", result["quality_label"])
        time_window = result["holding_time"]
        self.assertGreater(time_window["min_minutes"], 0)
        self.assertGreaterEqual(time_window["max_minutes"], time_window["min_minutes"])
        self.assertNotIn("close_at", result)
        self.assertIn("not", time_window["disclaimer"].lower())


class HistoricalWindowTests(unittest.TestCase):
    def setUp(self):
        self.start = 1785715200
        self.candidate = {"strategy": "range_breakout", "direction": "BUY", "quality": 84}
        self.features = [{"atr14": .001}] * 350

    def test_only_resolved_independent_examples_produce_historical_range(self):
        candles = [Candle(self.start + i * 900, 1.1, 1.12, 1.0999, 1.1) for i in range(350)]
        plan = _plan(candles, self.features, 349, self.candidate, SPECS["EURUSD"])
        with patch("trading_agent.opportunities._candidate_at", return_value=self.candidate) as detector:
            output = _historical_window(candles, self.features, self.candidate, plan, SPECS["EURUSD"])
        self.assertEqual(output["method"], "resolved_historical_examples")
        self.assertGreaterEqual(output["sample_size"], 10)
        self.assertEqual(output["min_minutes"], 15)
        # No end-censored candidate is evaluated without its full future horizon.
        self.assertTrue(all(call.args[2] <= len(candles) - 34 for call in detector.call_args_list))
        self.assertTrue(all(b.args[2] - a.args[2] >= 2 for a, b in zip(detector.call_args_list, detector.call_args_list[1:])))

    def test_unresolved_examples_are_not_fabricated_as_quick_closes(self):
        candles = [Candle(self.start + i * 900, 1.1, 1.1002, 1.0998, 1.1) for i in range(350)]
        plan = _plan(candles, self.features, 349, self.candidate, SPECS["EURUSD"])
        with patch("trading_agent.opportunities._candidate_at", return_value=self.candidate):
            output = _historical_window(candles, self.features, self.candidate, plan, SPECS["EURUSD"])
        self.assertEqual(output["method"], "volatility_planning_window")
        self.assertEqual(output["sample_size"], 0)
        self.assertGreater(output["unresolved_count"], 0)
        self.assertIn("Too few", output["disclaimer"])


if __name__ == "__main__":
    unittest.main()
