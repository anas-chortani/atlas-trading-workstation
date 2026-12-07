"""Multi-interval causality, real volume provenance and indicator confirmations."""
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from trading_agent.core import Candle, SPECS, calculate_features, ema, parse_csv, sample_market_data, scan
from trading_agent.opportunities import _candidate_at, _plan, analyze_opportunities
from trading_agent.timeframes import TIMEFRAMES, aggregate_candles, normalize_timeframe, timeframe_seconds


class TimeframeTests(unittest.TestCase):
    def test_supported_intervals_and_aliases_are_explicit(self):
        self.assertEqual(normalize_timeframe("1min"), "M1")
        self.assertEqual(normalize_timeframe("4h"), "H4")
        self.assertEqual(normalize_timeframe("1day"), "D1")
        self.assertEqual(timeframe_seconds("H1"), 3600)
        for value in ("M2", "", None, True, 60):
            with self.assertRaises(ValueError):
                normalize_timeframe(value)

    def test_aggregation_requires_all_contiguous_completed_constituents(self):
        start = 1785715200
        rows = [Candle(start + index * 60, 1.1, 1.1004, 1.0998, 1.1001,
                       volume=100 + index, volume_kind="tick") for index in range(10)]
        combined = aggregate_candles(rows, "M1", "M5", now=start + 600)
        self.assertEqual(len(combined), 2)
        self.assertEqual(combined[0].volume, 510)
        self.assertEqual(combined[0].volume_kind, "tick")
        self.assertEqual(combined[0].timestamp, start)
        self.assertEqual(combined[0].open, rows[0].open)
        self.assertEqual(combined[0].close, rows[4].close)
        self.assertEqual(len(aggregate_candles(rows, "M1", "M5", now=start + 599)), 1)
        self.assertEqual(len(aggregate_candles(rows[1:], "M1", "M5", now=start + 600)), 1)
        self.assertEqual(len(aggregate_candles(rows[:2] + rows[3:], "M1", "M5", now=start + 600)), 1)
        with self.assertRaises(ValueError):
            aggregate_candles(rows, "M15", "M1", now=start + 600)

    def test_aggregation_never_invents_missing_or_mixed_volume(self):
        start = 1785715200
        rows = [Candle(start + index * 60, 1.1, 1.1004, 1.0998, 1.1001,
                       volume=100, volume_kind="tick") for index in range(5)]
        for replacement in (replace(rows[2], volume=None, volume_kind=None),
                            replace(rows[2], volume_kind="trade")):
            changed = rows[:2] + [replacement] + rows[3:]
            combined = aggregate_candles(changed, "M1", "M5", now=start + 300)
            self.assertIsNone(combined[0].volume)
            self.assertIsNone(combined[0].volume_kind)

    def test_sample_and_csv_are_genuine_intervals_without_upsampling(self):
        for timeframe in TIMEFRAMES:
            seconds = timeframe_seconds(timeframe)
            data = sample_market_data(201, timeframe=timeframe)
            rows = data["EURUSD"]
            self.assertEqual(len(rows), 201)
            self.assertTrue(all(bar.timestamp % seconds == 0 for bar in rows))
            self.assertTrue(any(b.timestamp - a.timestamp == seconds for a, b in zip(rows, rows[1:])))
            self.assertTrue(all(bar.volume is None for bar in rows))
            row = rows[0]
            stamp = datetime.fromtimestamp(row.timestamp, timezone.utc).isoformat()
            csv = f"timestamp,open,high,low,close,volume,volume_kind\n{stamp},1.1,1.2,1.0,1.15,20,tick\n"
            imported = parse_csv(csv, "EURUSD", timeframe=timeframe)
            self.assertEqual(imported[0].volume, 20)
            self.assertEqual(imported[0].volume_kind, "tick")
            self.assertEqual(scan(data, timeframe=timeframe)["EURUSD"]["timeframe"], timeframe)


class IndicatorTests(unittest.TestCase):
    def test_standard_ema_macd_and_prior_volume_baseline_are_causal(self):
        start = 1785715200
        rows = [Candle(start + index * 60, 1 + index / 10000,
                       1.0001 + index / 10000, .9999 + index / 10000,
                       1 + index / 10000, volume=200 if index == 200 else 100,
                       volume_kind="tick") for index in range(201)]
        features = calculate_features(rows)
        closes = [bar.close for bar in rows]
        self.assertEqual(features[-1]["ema50"], ema(closes, 50)[-1])
        self.assertEqual(features[-1]["ema100"], ema(closes, 100)[-1])
        self.assertEqual(features[-1]["macd"], ema(closes, 12)[-1] - ema(closes, 26)[-1])
        self.assertEqual(features[-1]["volume_ma20"], 100)
        self.assertEqual(features[-1]["relative_volume20"], 2)
        earlier = calculate_features(rows[:-1])
        self.assertEqual(features[:-1], earlier)
        absent = calculate_features([replace(bar, volume=None, volume_kind=None) for bar in rows])
        self.assertIsNone(absent[-1]["relative_volume20"])

    def test_volume_requires_finite_nonnegative_measurements_and_known_kind(self):
        base = Candle(1785715200, 1.1, 1.2, 1.0, 1.15)
        for bad in (True, -1, float("inf"), float("nan"), "100"):
            with self.assertRaises(ValueError):
                replace(base, volume=bad)
        with self.assertRaises(ValueError):
            replace(base, volume=100, volume_kind="institutional_holdings")
        self.assertEqual(replace(base, volume=0, volume_kind="tick").volume, 0)

    def test_extreme_volume_never_leaks_nonfinite_derived_values(self):
        start = 1785715200
        rows = [Candle(start + index * 60, 1.1, 1.2, 1.0, 1.15,
                       volume=1e308, volume_kind="tick") for index in range(25)]
        features = calculate_features(rows)
        self.assertAlmostEqual(features[-1]["relative_volume20"], 1)
        json.dumps(features, allow_nan=False)
        combined = aggregate_candles(rows[:5], "M1", "M5", now=start + 300)
        self.assertIsNone(combined[0].volume)
        tiny = [replace(bar, volume=1e-308) for bar in rows[:-1]] + [rows[-1]]
        self.assertIsNone(calculate_features(tiny)[-1]["relative_volume20"])


class MultiIntervalOpportunityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rows = sample_market_data(900)["EURUSD"]
        features = calculate_features(rows)
        cls.fixture = None
        for index in range(len(rows) - 1, 200, -1):
            candidate = _candidate_at(rows, features, index)
            if candidate and not candidate.get("conflict") and _plan(rows, features, index, candidate, SPECS["EURUSD"]):
                cls.fixture = rows[:index + 1]
                break
        assert cls.fixture

    def analyze(self, timeframe, *, filters=None, volume=False, now_offset=1):
        seconds = timeframe_seconds(timeframe)
        start = 1609459200
        # Keep the exact same OHLC evidence, represented as genuine intervals.
        rows = [replace(bar, timestamp=start + index * seconds,
                        volume=(200 if index == len(self.fixture) - 1 else 100) if volume else None,
                        volume_kind="tick" if volume else None) for index, bar in enumerate(self.fixture)]
        now = rows[-1].timestamp + seconds + now_offset
        context = {"EURUSD": {"source": "live", "timeframe": timeframe,
                              "quote": {"price": rows[-1].close, "timestamp": now},
                              "indicator_filters": filters or {}}}
        output = analyze_opportunities({"EURUSD": rows}, context=context, timeframe=timeframe, now=now)
        return output["opportunities"]["EURUSD"], rows, context, now

    def test_interval_scales_expiry_and_planning_without_changing_price_geometry(self):
        first, _, _, _ = self.analyze("M1")
        for timeframe in TIMEFRAMES:
            result, rows, _, _ = self.analyze(timeframe)
            seconds = timeframe_seconds(timeframe)
            self.assertIn(result["action"], ("BUY", "SELL"))
            self.assertEqual(result["timeframe"], timeframe)
            self.assertEqual(result["last_bar_close"], rows[-1].timestamp + seconds)
            self.assertEqual(result["expires_at"] - result["last_bar_close"], 2 * seconds)
            self.assertEqual(result["entry"], first["entry"])
            self.assertEqual(result["stop_loss"], first["stop_loss"])
            self.assertEqual(result["holding_time"]["min_minutes"] / first["holding_time"]["min_minutes"], seconds / 60)

    def test_incomplete_bars_are_excluded_on_each_selected_interval(self):
        for timeframe in ("M1", "H1", "D1"):
            result, rows, context, now = self.analyze(timeframe)
            last = rows[-1]
            future = replace(last, timestamp=last.timestamp + timeframe_seconds(timeframe),
                             open=1.5, high=1.6, low=1.4, close=1.55)
            output = analyze_opportunities({"EURUSD": rows + [future]}, context=context,
                                           timeframe=timeframe, now=now)
            self.assertEqual(output["opportunities"]["EURUSD"], result)

    def test_wrong_dataset_timeframe_is_blocked_instead_of_relabelled(self):
        _, rows, context, now = self.analyze("M1")
        context["EURUSD"]["timeframe"] = "H1"
        result = analyze_opportunities({"EURUSD": rows}, context=context, timeframe="H1", now=now)
        opportunity = result["opportunities"]["EURUSD"]
        self.assertEqual(opportunity["action"], "WAIT")
        self.assertIsNone(opportunity["entry"])

    def test_missing_required_volume_blocks_and_measured_tick_activity_confirms(self):
        missing, _, _, _ = self.analyze("M15", filters={"volume": True})
        self.assertEqual(missing["action"], "WAIT")
        self.assertTrue(any("volume" in item.lower() and "unavailable" in item.lower() for item in missing["blockers"]))
        measured, _, _, _ = self.analyze("M15", filters={"volume": True}, volume=True)
        self.assertIn(measured["action"], ("BUY", "SELL"))
        self.assertEqual(measured["indicator_analysis"]["volume"]["relative20"], 2)
        self.assertIn("not traded global Forex volume", measured["indicator_analysis"]["volume"]["note"])

    def test_required_conflicting_indicator_does_not_become_actionable(self):
        from trading_agent.opportunities import _indicator_analysis
        latest = {"ema50": 1.1, "ema100": 1.2, "macd_hist": -.01}
        analysis, blockers = _indicator_analysis(latest, 1.0, {"ema50_100": True, "macd": True}, "BUY")
        self.assertEqual(analysis["ema_bias"], "SELL")
        self.assertEqual(analysis["macd_bias"], "SELL")
        self.assertEqual(len(blockers), 2)
        self.assertTrue(all(item["status"] == "conflict" for item in analysis["checks"][:2]))

    def test_proprietary_names_are_unavailable_and_never_faked(self):
        result, _, _, _ = self.analyze("M15", filters={"luken_v4": True})
        self.assertEqual(result["action"], "WAIT")
        indicators = result["indicator_analysis"]["custom_indicators"]
        self.assertEqual({item["name"] for item in indicators}, {"LUKEN V4", "MCDX PLUS", "L3"})
        self.assertTrue(all(item["status"] == "source_required" for item in indicators))
        self.assertNotIn("luken_v4", result["indicators"])
        json.dumps(result, allow_nan=False)

    def test_history_freshness_scales_to_interval_but_quotes_still_need_freshness(self):
        result, _, _, _ = self.analyze("M1", now_offset=121)
        self.assertEqual(result["action"], "WAIT")
        self.assertTrue(any("history is stale" in item for item in result["blockers"]))
        result, _, _, _ = self.analyze("H4", now_offset=121)
        self.assertIn(result["action"], ("BUY", "SELL"))

    def test_stream_freshness_override_is_strict_and_invalid_override_cannot_relax_default(self):
        _, rows, context, now = self.analyze("H1")
        context["EURUSD"]["quote"]["timestamp"] = now - 31
        context["EURUSD"]["max_quote_age_seconds"] = 30
        result = analyze_opportunities({"EURUSD": rows}, context=context, timeframe="H1", now=now)
        self.assertEqual(result["opportunities"]["EURUSD"]["action"], "WAIT")
        context["EURUSD"]["quote"]["timestamp"] = now - 361
        for invalid in (float("inf"), True, 0, 100000):
            context["EURUSD"]["max_quote_age_seconds"] = invalid
            result = analyze_opportunities({"EURUSD": rows}, context=context, timeframe="H1", now=now)
            self.assertEqual(result["opportunities"]["EURUSD"]["action"], "WAIT")


if __name__ == "__main__":
    unittest.main()
