"""Pure offline contract tests; staged outside normal discovery until milestone D."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from trading_agent.core import Candle
from trading_agent.analytics import opportunity_statistics, session_utc, regime_context, multi_timeframe_confluence, position_size


def bars(count=160, seconds=900, direction=1, start=None):
    start = 1_700_000_000//seconds*seconds if start is None else start
    rows = []
    for index in range(count):
        previous = 100+direction*index*.02
        close = previous+direction*.02
        rows.append(Candle(start+index*seconds, previous, max(previous, close)+.01, min(previous, close)-.01, close, 1))
    return rows


def record(status="SUCCESS", **updates):
    return {"symbol": "EURUSD", "timeframe": "M15", "side": "BUY", "strategy": "Example",
            "status": status, "issued_at": 1_700_000_000, "entry": 100., "stop_loss": 99., "take_profit": 102., **updates}


class ObservationAnalyticsTests(unittest.TestCase):
    def test_empty_denominator_withholds_rate_and_interval(self):
        report = opportunity_statistics([])
        self.assertEqual(report["overall"]["total"], 0)
        self.assertIsNone(report["overall"]["conditional_success_fraction"])
        self.assertIsNone(report["overall"]["conditional_success_interval"])
        self.assertTrue(report["overall"]["small_sample"])

    def test_all_rows_and_statuses_partition_without_turning_unclear_into_loss(self):
        rows = [record() for _ in range(260)] + [record(status) for status in ("FAILURE", "AMBIGUOUS", "EXPIRED", "OPEN", "UNKNOWN")]
        report = opportunity_statistics(rows)
        summary = report["overall"]
        self.assertEqual(summary["total"], 265)
        self.assertEqual([summary[key] for key in ("success", "failure", "unclear", "expired", "open")], [260, 1, 2, 1, 1])
        self.assertAlmostEqual(summary["conditional_success_fraction"], 260/261)
        for dimension in report["breakdowns"].values():
            self.assertEqual(sum(item["total"] for item in dimension.values()), 265)
        self.assertEqual(report["breakdowns"]["regime"]["UNKNOWN"]["total"], 265)
        json.dumps(report, allow_nan=False)

    def test_small_perfect_sample_still_has_nonzero_uncertainty(self):
        report = opportunity_statistics([record()])
        interval = report["overall"]["conditional_success_interval"]
        self.assertLess(interval["lower"], .25)
        self.assertAlmostEqual(interval["upper"], 1.)
        self.assertTrue(report["overall"]["small_sample"])

    def test_frozen_level_r_excludes_unresolved_invalid_geometry_and_current_quote(self):
        rows = [record(current_price=1000), record("FAILURE"), record("AMBIGUOUS"),
                record(entry=99., stop_loss=99.), record(side="SELL", entry=100, stop_loss=102, take_profit=94)]
        result = opportunity_statistics(rows)["overall"]["planned_level_r"]
        self.assertEqual(result["count"], 3)
        self.assertEqual(result["missing_level_count"], 1)
        self.assertAlmostEqual(result["mean"], 4/3)
        self.assertEqual(result["median"], 2.)
        self.assertIn("Level-only", result["basis"])

    def test_session_uses_issued_at_and_legacy_regime_is_not_reconstructed(self):
        timestamp = datetime(2024, 2, 1, 8, tzinfo=timezone.utc).timestamp()
        a = record(issued_at=timestamp, created_at=timestamp+8*3600, regime_at_issue={"label": "TREND"})
        b = record(issued_at=timestamp, regime={"label": "HIGH_VOLATILITY"})
        result = opportunity_statistics([a, b])
        self.assertEqual(result["breakdowns"]["session"]["EUROPE_UTC_07_13"]["total"], 2)
        self.assertEqual(set(result["breakdowns"]["regime"]), {"TREND", "UNKNOWN"})
        for value in (None, float("nan"), True, 0, 1e99):
            self.assertEqual(session_utc(value), "UNKNOWN")

    def test_finite_extreme_level_ratios_cannot_overflow_the_json_summary(self):
        rows = [record(entry=100., stop_loss=99., take_profit=1e308) for _ in range(2)]
        result = opportunity_statistics(rows)
        json.dumps(result, allow_nan=False)
        self.assertEqual(result["overall"]["planned_level_r"]["mean"], 1e308)


class ContextTests(unittest.TestCase):
    def test_forming_and_future_extremes_cannot_change_closed_regime(self):
        rows = bars()
        now = rows[-1].timestamp+900
        before = regime_context(rows, now=now)
        extra = Candle(now, 100, 100000, .001, 200, 1)
        self.assertEqual(before, regime_context(rows+[extra], now=now))
        self.assertEqual(before["label"], "TREND")
        self.assertEqual(before["direction"], "BULLISH")

    def test_current_volatility_does_not_enter_its_reference_quantile(self):
        rows = bars()
        latest = rows[-1]
        rows[-1] = Candle(latest.timestamp, latest.open, latest.close+20, latest.open-20, latest.close, 1)
        context = regime_context(rows, now=latest.timestamp+900)
        self.assertEqual(context["label"], "HIGH_VOLATILITY")
        reference = context["volatility_percentile_reference"]
        self.assertTrue(reference["excludes_current"])
        self.assertLess(reference["atr_fraction"]*100, context["atr_percent"])

    def test_gapped_suffix_warms_up_and_stale_history_is_explicit(self):
        rows = bars()
        now = rows[-1].timestamp+900
        gapped = rows[:110]+rows[111:]
        result = regime_context(gapped, now=now)
        self.assertEqual(result["status"], "warming_up")
        self.assertTrue(result["history_gap_truncated"])
        self.assertEqual(regime_context(rows, now=now+2700)["status"], "stale")

    def test_four_hour_bars_never_create_fifteen_minute_or_hourly_paths(self):
        rows = bars(seconds=14400)
        result = multi_timeframe_confluence({"H4": {"XAUUSD": rows}}, "XAUUSD", now=rows[-1].timestamp+14400)
        for tf in ("M15", "H1"):
            self.assertEqual(result["frames"][tf]["history_basis"], "missing")
            self.assertEqual(result["frames"][tf]["completed_bars"], 0)
        self.assertEqual(result["frames"]["H4"]["history_basis"], "provided")
        self.assertEqual(result["agreement"], "INSUFFICIENT")

    def test_real_opposite_frames_conflict_and_stale_frames_are_excluded(self):
        now = 1_720_000_000//86400*86400
        m15 = bars(start=now-160*900)
        hourly = bars(seconds=3600, direction=-1, start=now-160*3600)
        histories = {"M15": {"EURUSD": m15}, "H1": {"EURUSD": hourly}}
        result = multi_timeframe_confluence(histories, "EURUSD", now=now)
        self.assertEqual(result["agreement"], "CONFLICT")
        self.assertTrue(result["conflict"])
        self.assertEqual(result["bullish"], ["M15"])
        self.assertIn("H1", result["bearish"])
        stale = multi_timeframe_confluence(histories, "EURUSD", now=now+86400)
        self.assertEqual(stale["usable_frames"], 0)
        self.assertFalse(stale["conflict"])


class PositionSizeTests(unittest.TestCase):
    def test_fx_uses_explicit_pip_value_and_never_rounds_risk_up(self):
        result = position_size({"account_size": 10000, "risk_percent": 1, "sl_distance": .003,
                                "price_unit": .0001, "value_per_price_unit": 10, "size_step": .01,
                                "account_currency": "USD", "size_unit": "lot"})
        self.assertEqual(result["loss_per_size_unit_at_stop"], 300.)
        self.assertEqual(result["size"], .33)
        self.assertEqual(result["assumed_loss_at_stop"], 99.)
        self.assertLessEqual(result["assumed_loss_at_stop"], result["risk_budget"])

    def test_gold_ounce_and_maximum_cap_are_explicit(self):
        result = position_size({"account_size": 5000, "risk_percent": 2, "entry": 2500, "stop_loss": 2490,
                                "price_unit": 1, "value_per_price_unit": 1, "size_step": 1,
                                "max_size": 7, "size_unit": "ounce"})
        self.assertEqual(result["size"], 7.)
        self.assertEqual(result["assumed_loss_at_stop"], 70.)
        self.assertTrue(result["capped_by_maximum"])

    def test_minimum_size_never_forces_an_over_budget_position(self):
        result = position_size({"account_size": 10, "risk_percent": 1, "sl_distance": .01,
                                "price_unit": .0001, "value_per_price_unit": 10, "min_size": .01})
        self.assertEqual(result["size"], 0)
        self.assertEqual(result["assumed_loss_at_stop"], 0)
        self.assertTrue(result["below_minimum"])

    def test_invalid_values_missing_conversion_and_ambiguous_geometry_rejected(self):
        valid = {"account_size": 10000, "risk_percent": 1, "sl_distance": .002,
                 "price_unit": .0001, "value_per_price_unit": 10}
        for key in valid:
            for value in (0, -1, True, float("nan"), float("inf")):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    position_size({**valid, key: value})
        for payload in ({**valid, "entry": 1.1, "stop_loss": 1.09}, {key: value for key, value in valid.items() if key != "value_per_price_unit"}):
            with self.assertRaises(ValueError):
                position_size(payload)

    def test_decimal_steps_respect_budget_across_size_scales(self):
        for distance in (.0003, .0007, .0011, 10):
            for step in (.001, .01, 1):
                result = position_size({"account_size": 19321.41, "risk_percent": .73, "sl_distance": distance,
                                        "price_unit": .0001, "value_per_price_unit": 9.71, "size_step": step})
                self.assertLessEqual(result["assumed_loss_at_stop"], result["risk_budget"])
                json.dumps(result, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
