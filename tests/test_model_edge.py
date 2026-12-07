"""Offline milestone-B tests; no active DB, provider, broker or server."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from trading_agent.core import Candle
from trading_agent.model_edge import evaluate_edge, _metrics, _quantile


BASE=1790006400//900*900
SPEC={"pip_size":.01}
ZERO={"spread_pips":0.,"slippage_pips":0.}


def candles(count=160, *, price=100., seconds=900):
    return [Candle(BASE//seconds*seconds+i*seconds,price,price+.05,price-.05,price,1.)
            for i in range(count)]


def prediction(bars,index=20, *, horizon=2, probability=.8, prior=.4, seconds=900, **extra):
    return {"index":index,"feature_at":bars[index].timestamp+seconds,
            "label_end":bars[index+horizon].timestamp+seconds,"probability_up":probability,
            "training_prior_up":prior,"fold":"sealed","partition":"final_holdout",**extra}


def bar(bars,index,opening,closing, *, spread=1.):
    bars[index]=replace(bars[index],open=opening,high=max(opening,closing)+.05,
                        low=min(opening,closing)-.05,close=closing,spread_pips=spread)


def evaluate(bars,rows, *, assumptions=None, **kwargs):
    return evaluate_edge(bars,rows,spec=SPEC,assumptions=ZERO if assumptions is None else assumptions,
                         bootstrap_samples=60,now=bars[-1].timestamp+900,**kwargs)


def series_of_trades(outcomes, *, prior=.4, costs=None):
    bars=candles(25+3*len(outcomes))
    rows=[]
    for number,move in enumerate(outcomes):
        index=20+number*3
        bar(bars,index+1,100.,100.)
        bar(bars,index+2,100.,100.+move)
        rows.append(prediction(bars,index,prior=prior))
    return bars,rows


class EdgeExecutionTests(unittest.TestCase):
    def test_next_open_gap_can_lose_despite_an_up_close_label(self):
        bars=candles(50)
        bar(bars,21,105.,104.)
        bar(bars,22,104.,102.)
        result=evaluate(bars,[prediction(bars)])
        trade=result["trades"][0]
        self.assertGreater(bars[22].close,bars[20].close)
        self.assertEqual(trade["entry_time"],bars[21].timestamp)
        self.assertEqual(trade["entry_price"],105.)
        self.assertEqual(trade["exit_price"],102.)
        self.assertAlmostEqual(trade["net_return"],-3/105)
        self.assertAlmostEqual(trade["entry_gap_return"],.05)
        self.assertEqual(trade["exit_time"],bars[22].timestamp+900)
        self.assertEqual(result["verdict"],"no_edge_detected")

    def test_gold_units_and_baseline_use_the_same_explicit_costs(self):
        bars=candles(50,price=2000.)
        bar(bars,22,2000.,2001.)
        result=evaluate(bars,[prediction(bars)],assumptions={"spread_pips":35.,"slippage_pips":.2})
        trade=result["trades"][0]
        self.assertAlmostEqual(trade["entry_price"],2000.177)
        self.assertAlmostEqual(trade["exit_price"],2000.823)
        self.assertAlmostEqual(trade["net_return"],.646/2000)
        self.assertAlmostEqual(trade["baseline_net_return"],-1.354/2000)
        self.assertAlmostEqual(result["baseline_comparison"]["metrics"]["gross_expectancy"],-1/2000)
        self.assertAlmostEqual(result["baseline_comparison"]["metrics"]["assumed_cost_expectancy"],.354/2000)
        self.assertIn("not a verified executable spread",evaluate(bars,[prediction(bars)],assumptions={})["assumptions"]["spread_source"])

    def test_bid_price_convention_charges_full_spread_on_the_correct_side(self):
        bars=candles(50)
        bar(bars,21,100.,100.,spread=20.)
        bar(bars,22,100.,101.,spread=40.)
        args={"price_basis":"bid","slippage_pips":1.}
        buy=evaluate(bars,[prediction(bars)],assumptions=args)["trades"][0]
        sell=evaluate(bars,[prediction(bars,probability=.2)],assumptions=args)["trades"][0]
        self.assertAlmostEqual(buy["entry_price"],100.21)
        self.assertAlmostEqual(buy["exit_price"],100.99)
        self.assertAlmostEqual(sell["entry_price"],99.99)
        self.assertAlmostEqual(sell["exit_price"],101.41)
        self.assertGreater(sell["assumed_cost_return"],buy["assumed_cost_return"])

    def test_stock_requires_explicit_bps_assumptions(self):
        bars=candles(50)
        bar(bars,22,100.,101.)
        with self.assertRaisesRegex(ValueError,"explicit assumed spread_bps"):
            evaluate_edge(bars,[prediction(bars)],bootstrap_samples=60,now=bars[-1].timestamp+900)
        result=evaluate_edge(bars,[prediction(bars)],assumptions={"spread_bps":10.,"slippage_bps":2.,"commission_bps_roundtrip":1.},
                             bootstrap_samples=60,now=bars[-1].timestamp+900)
        self.assertAlmostEqual(result["trades"][0]["net_return"],.8493/100)
        self.assertIsNone(result["assumptions"]["pip_size"])
        self.assertEqual(result["assumptions"]["spread_source"],"Explicit assumed bps")

    def test_thresholds_are_frozen_and_neutral_scores_do_not_trade(self):
        bars=candles(60)
        rows=[prediction(bars,20,probability=.55),prediction(bars,24,probability=.45),
              prediction(bars,28,probability=.5)]
        result=evaluate(bars,rows)
        self.assertEqual([trade["side"] for trade in result["trades"]],["BUY","SELL"])
        self.assertEqual(result["excluded_predictions"]["below_frozen_signal_threshold"],1)
        self.assertEqual(result["protocol"]["decision_thresholds"],{"long":.55,"short":.45})
        self.assertFalse(result["protocol"]["model_selection_performed"])
        self.assertFalse(result["protocol"]["threshold_selection_performed"])

    def test_spread_slippage_commission_and_cost_stress_only_reduce_return(self):
        bars,rows=series_of_trades([.2,-.1,.4,-.3,.5])
        free=evaluate(bars,rows)
        paid=evaluate(bars,rows,assumptions={"spread_pips":2.,"slippage_pips":1.,"commission_bps_roundtrip":1.})
        self.assertLess(paid["metrics"]["expectancy"],free["metrics"]["expectancy"])
        stressed=[case["metrics"]["expectancy"] for case in paid["cost_stress"]]
        self.assertGreater(stressed[0],stressed[1])
        self.assertGreater(stressed[1],stressed[2])
        self.assertTrue(all(case["trade_count"]==5 for case in paid["cost_stress"]))
        self.assertIn("simplifying assumption",free["assumptions"]["missing_costs"])

    def test_atr_r_units_use_only_feature_time_information(self):
        bars=candles(50)
        bar(bars,22,100.,101.)
        first=evaluate(bars,[prediction(bars)])
        changed=deepcopy(bars)
        bar(changed,40,1000.,1010.)
        second=evaluate(changed,[prediction(changed)])
        trade=first["trades"][0]
        self.assertGreater(trade["risk_distance"],0.)
        self.assertAlmostEqual(trade["return_r"],1/trade["risk_distance"])
        self.assertEqual(trade["risk_distance"],second["trades"][0]["risk_distance"])
        self.assertIn("no actual protective stop",first["assumptions"]["r_definition"])


class EdgeFilteringTests(unittest.TestCase):
    def test_development_ineligible_and_forming_targets_are_excluded(self):
        bars=candles(50)
        rows=[prediction(bars,20,partition="development"),prediction(bars,24,eligible=False),
              prediction(bars,28,allow_trade=False),prediction(bars,47)]
        result=evaluate_edge(bars,rows,spec=SPEC,assumptions=ZERO,bootstrap_samples=60,now=bars[-1].timestamp)
        self.assertEqual(result["metrics"]["trade_count"],0)
        self.assertEqual(result["excluded_predictions"]["not_final_holdout"],1)
        self.assertEqual(result["excluded_predictions"]["ineligible_prediction"],2)
        self.assertEqual(result["excluded_predictions"]["missing_or_future_exit"],1)

    def test_invalid_and_future_features_are_excluded(self):
        bars=candles(50)
        row=prediction(bars)
        rows=[{**row,"index":True},{**row,"index":500},{**row,"probability_up":float("nan")},
              {**row,"feature_at":row["feature_at"]-1},{**row,"label_end":row["feature_at"]},None]
        result=evaluate(bars,rows)
        self.assertEqual(result["metrics"]["trade_count"],0)
        self.assertEqual(sum(result["excluded_predictions"].values()),6)
        json.dumps(result,allow_nan=False)

    def test_unexplained_path_gap_is_not_interpolated(self):
        bars=candles(50)
        bars=[replace(candle,timestamp=candle.timestamp+(900 if i>=22 else 0)) for i,candle in enumerate(bars)]
        result=evaluate(bars,[prediction(bars)])
        self.assertEqual(result["metrics"]["trade_count"],0)
        self.assertEqual(result["excluded_predictions"]["unexplained_candle_gap"],1)

    def test_daily_weekend_date_keys_are_allowed_and_documented(self):
        start=int(datetime(2026,10,1,tzinfo=timezone.utc).timestamp())
        timestamps=[start+i*86400 for i in range(55) if datetime.fromtimestamp(start+i*86400,timezone.utc).weekday()<5]
        bars=[Candle(stamp,100.,101.,99.,100.,1.) for stamp in timestamps]
        friday=next(i for i,stamp in enumerate(timestamps) if i>=15 and datetime.fromtimestamp(stamp,timezone.utc).weekday()==4)
        row=prediction(bars,friday,seconds=86400)
        result=evaluate_edge(bars,[row],timeframe="D1",spec=SPEC,assumptions=ZERO,bootstrap_samples=60,now=bars[-1].timestamp+86400)
        self.assertEqual(result["metrics"]["trade_count"],1)
        self.assertEqual(result["trades"][0]["entry_time"]-result["trades"][0]["feature_at"],2*86400)
        self.assertIn("not claimed",result["assumptions"]["daily_dates"])

    def test_all_duplicate_predictions_are_excluded_without_cherry_picking(self):
        bars=candles(50)
        rows=[prediction(bars),prediction(bars,probability=.2),prediction(bars,30)]
        result=evaluate(bars,rows)
        self.assertEqual(result["metrics"]["trade_count"],1)
        self.assertEqual(result["trades"][0]["signal_index"],30)
        self.assertEqual(result["excluded_predictions"]["duplicate_prediction"],2)

    def test_chronological_execution_skips_overlap_and_allows_exact_exit_boundary(self):
        bars=candles(60)
        rows=[prediction(bars,24),prediction(bars,21),prediction(bars,20,horizon=4)]
        result=evaluate(bars,rows)
        self.assertEqual([trade["signal_index"] for trade in result["trades"]],[20,24])
        self.assertEqual(result["trades"][0]["exit_time"],result["trades"][1]["entry_time"])
        self.assertEqual(result["excluded_predictions"]["overlapping_position"],1)

    def test_legacy_p_up_is_supported_without_exposing_live_probabilities(self):
        bars=candles(50)
        row=prediction(bars)
        row["p_up"]=row.pop("probability_up")
        result=evaluate(bars,[row])
        self.assertEqual(result["trades"][0]["probability_up"],.8)
        self.assertFalse(result["protocol"]["live_policy_reconstructed"])
        self.assertFalse(result["execution_enabled"])
        self.assertIn("raw-score experiment",result["warnings"][1])


class EdgeEvidenceTests(unittest.TestCase):
    def test_all_winners_have_null_undefined_ratios_not_infinity_or_an_edge(self):
        bars,rows=series_of_trades([.25+.01*(i%3) for i in range(36)])
        result=evaluate(bars,rows)
        self.assertEqual(result["metrics"]["wins"],36)
        self.assertIsNone(result["metrics"]["profit_factor"])
        self.assertIsNone(result["metrics"]["sortino_per_trade"])
        self.assertEqual(result["confidence_intervals"]["profit_factor"]["status"],"insufficient_or_undefined")
        self.assertEqual(result["verdict"],"no_edge_detected")
        json.dumps(result,allow_nan=False)

    def test_expectancy_ci_crossing_zero_forces_no_edge_and_all_metric_intervals_exist(self):
        moves=[.3,-.3,.2,-.2,.1,-.1]*8
        bars,rows=series_of_trades(moves)
        result=evaluate(bars,rows)
        self.assertEqual(result["metrics"]["trade_count"],48)
        ci=result["confidence_intervals"]["expectancy"]
        self.assertLessEqual(ci["lower"],0.)
        self.assertGreaterEqual(ci["upper"],0.)
        self.assertEqual(result["verdict"],"no_edge_detected")
        for key in ("trade_count","hit_rate","expectancy","expectancy_bps","expectancy_r","profit_factor",
                    "max_drawdown","sharpe_per_trade","sortino_per_trade"):
            self.assertIn(key,result["confidence_intervals"])
        self.assertEqual([part["block_length"] for part in result["bootstrap"]["sensitivity"]],[3,5])
        self.assertEqual(result["confidence_intervals"]["trade_count"]["status"],"fixed_observed_sample_size")

    def test_gross_positive_signals_can_have_no_edge_after_assumed_costs(self):
        bars,rows=series_of_trades([.01,.02]*20)
        result=evaluate(bars,rows,assumptions={"spread_pips":2.,"slippage_pips":1.})
        self.assertGreater(result["metrics"]["gross_expectancy"],0.)
        self.assertLess(result["metrics"]["expectancy"],0.)
        self.assertEqual(result["verdict"],"no_edge_detected")

    def test_model_must_exceed_a_matched_prior_baseline(self):
        bars,rows=series_of_trades([.5,.4,.3,-.02,.6,.7]*8,prior=.7)
        result=evaluate(bars,rows)
        self.assertGreater(result["metrics"]["expectancy"],0.)
        self.assertEqual(result["baseline_comparison"]["paired_excess_expectancy"],0.)
        self.assertEqual(result["verdict"],"no_edge_detected")
        self.assertTrue(any("baseline" in reason for reason in result["verdict_reasons"]))

    def test_missing_baseline_cannot_establish_evidence(self):
        bars,rows=series_of_trades([.3,-.01,.2,.5]*10,prior=None)
        result=evaluate(bars,rows)
        self.assertEqual(result["baseline_comparison"]["paired_count"],0)
        self.assertIsNone(result["baseline_comparison"]["paired_excess_expectancy"])
        self.assertEqual(result["verdict"],"no_edge_detected")

    def test_reproducible_json_is_finite_and_does_not_mutate_inputs(self):
        bars,rows=series_of_trades([.4,-.2,.15,-.1,.3,.05]*6)
        original_bars=deepcopy(bars);original_rows=deepcopy(rows);original_costs=deepcopy(ZERO)
        first=evaluate(bars,rows,seed=42)
        second=evaluate(bars,rows,seed=42)
        self.assertEqual(json.dumps(first,sort_keys=True,allow_nan=False),json.dumps(second,sort_keys=True,allow_nan=False))
        self.assertEqual(bars,original_bars)
        self.assertEqual(rows,original_rows)
        self.assertEqual(ZERO,original_costs)
        self.assertEqual(first["bootstrap"]["seed"],42)
        self.assertIn("not account P&L",first["warnings"][2])

    def test_risk_and_metric_definitions_match_known_returns(self):
        trades=[{"net_return":value,"gross_return":value+.001,"assumed_cost_return":.001,"return_r":value*100}
                for value in (.1,-.05,.02,-.03)]
        metrics=_metrics(trades)
        self.assertAlmostEqual(metrics["expectancy"],.01)
        self.assertEqual(metrics["hit_rate"],.5)
        self.assertAlmostEqual(metrics["profit_factor"],1.5)
        self.assertAlmostEqual(metrics["max_drawdown"],.06/1.1)
        self.assertAlmostEqual(metrics["expectancy_r"],1.)
        self.assertGreater(metrics["sharpe_per_trade"],0.)
        self.assertGreater(metrics["sortino_per_trade"],0.)

    def test_empty_sample_is_safe_and_cannot_claim_an_edge(self):
        result=evaluate_edge([],[],spec=SPEC,assumptions=ZERO,now=BASE,bootstrap_samples=60)
        self.assertEqual(result["metrics"]["trade_count"],0)
        self.assertEqual(result["verdict"],"no_edge_detected")
        self.assertIsNone(result["metrics"]["hit_rate"])
        json.dumps(result,allow_nan=False)

    def test_finite_extreme_returns_do_not_create_nonfinite_json(self):
        for values in ((1e300,-1e300,1e-300,-1e-300),(1e300,-1e-300)):
            trades=[{"net_return":value,"gross_return":value,"assumed_cost_return":0.,"return_r":None}
                    for value in values]
            json.dumps(_metrics(trades),allow_nan=False)
        self.assertEqual(_quantile([-1e308,1e308],.5),0.)

    def test_invalid_configuration_is_rejected_without_search_or_fallback_cost_invention(self):
        bars=candles(50)
        for assumption in ({"spread_pips":-1},{"spread_pips":float("nan")},{"long_threshold":.4},
                           {"bootstrap_block_lengths":[1]},{"minimum_trades":3},{"invented_cost":0},
                           {"spread_pips":1,"spread_bps":1},{"slippage_pips":1,"slippage_bps":1}):
            with self.subTest(assumption=assumption),self.assertRaises(ValueError):
                evaluate(bars,[prediction(bars)],assumptions=assumption)
        with self.assertRaises(ValueError):
            evaluate_edge(bars,[],spec={"pip_size":-1},bootstrap_samples=60,now=bars[-1].timestamp+900)
        with self.assertRaises(ValueError):
            evaluate_edge([object()],[],spec=SPEC,bootstrap_samples=60,now=BASE)
        with self.assertRaises(ValueError):
            evaluate_edge(bars,[],spec=SPEC,bootstrap_samples=1,now=BASE)


if __name__=="__main__":
    unittest.main()
