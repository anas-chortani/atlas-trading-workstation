"""Nested validation is deterministic, causal and honest about unavailable evidence."""
from copy import deepcopy
import json
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from trading_agent.research_validation import (evaluate_validation,fit_platt,
    probability_metrics,purged_split,psi_drift,_calibrate,_block_permutation_indices)


def samples(count=520,seed=391,constant_label=None):
    rng=random.Random(seed)
    rows=[]
    for index in range(count):
        signal=rng.choice((-1.,1.))
        vector=[signal,rng.uniform(-1.,1.),(index%24)/24]
        label=int(signal>0) if constant_label is None else constant_label
        rows.append({"x":vector,"y":label,"index":index,"feature_at":1700000000+index*30,
                     "label_end":1700000000+index*30+10})
    return rows


class ProbabilityEvidenceTests(unittest.TestCase):
    def test_losses_reliability_and_baseline_are_exact_for_balanced_prior(self):
        metrics=probability_metrics([0,1,0,1],[.5]*4)
        self.assertAlmostEqual(metrics["brier"],.25)
        self.assertAlmostEqual(metrics["log_loss"],math.log(2))
        self.assertEqual(metrics["balanced_accuracy"],.5)
        self.assertEqual(metrics["ece"],0.)
        self.assertEqual(sum(bin_["count"] for bin_ in metrics["reliability_curve"]),4)

    def test_reliability_contains_empty_bins_and_endpoints_without_nan(self):
        metrics=probability_metrics([0,1],[0.,1.])
        self.assertEqual(metrics["reliability_curve"][0]["count"],1)
        self.assertEqual(metrics["reliability_curve"][-1]["count"],1)
        self.assertIsNone(metrics["reliability_curve"][1]["mean_prediction"])
        self.assertEqual(metrics["brier"],0.)
        json.dumps(metrics,allow_nan=False)

    def test_empty_or_one_class_does_not_invent_balanced_accuracy(self):
        self.assertIsNone(probability_metrics([],[])["brier"])
        self.assertIsNone(probability_metrics([1,1],[.7,.8])["balanced_accuracy"])

    def test_invalid_probabilities_labels_and_dimensions_are_rejected(self):
        for labels,probabilities in [([0],[float("nan")]),([1],[1.1]),([True],[.5]),([.0],[.5]),([0],[])]:
            with self.subTest(labels=labels,probabilities=probabilities),self.assertRaises(ValueError):
                probability_metrics(labels,probabilities)

    def test_platt_reduces_systematic_bias_on_separate_calibration_labels(self):
        labels=[0,1]*40
        before=[.9]*len(labels)
        calibration=fit_platt(labels,before)
        after=[_calibrate(calibration,p) for p in before]
        self.assertEqual(calibration["status"],"fitted")
        self.assertGreater(calibration["a"],0)
        self.assertLess(probability_metrics(labels,after)["brier"],probability_metrics(labels,before)["brier"])

    def test_calibration_refuses_small_or_one_class_data(self):
        self.assertEqual(fit_platt([1]*40,[.7]*40)["status"],"insufficient_data")
        self.assertEqual(fit_platt([0,1]*5,[.5]*10)["status"],"insufficient_data")


class ChronologicalProtocolTests(unittest.TestCase):
    def test_nested_training_calibration_and_test_boundaries_are_purged(self):
        rows=samples()
        core,calibration,test,train=purged_split(rows,300,400,embargo_seconds=25)
        self.assertLess(max(row["label_end"] for row in core)+25,calibration[0]["feature_at"])
        self.assertLess(max(row["label_end"] for row in train)+25,test[0]["feature_at"])
        self.assertTrue(set(row["index"] for row in core).isdisjoint(row["index"] for row in calibration))
        self.assertTrue(set(row["index"] for row in train).isdisjoint(row["index"] for row in test))

    def test_rolling_bounds_history_and_expanding_keeps_earlier_observations(self):
        rows=samples()
        rolling=purged_split(rows,400,450,embargo_seconds=1,mode="rolling",rolling_train=100)
        expanding=purged_split(rows,400,450,embargo_seconds=1,mode="expanding")
        self.assertEqual(len(rolling[3]),100)
        self.assertEqual(expanding[3][0]["index"],0)
        self.assertGreater(len(expanding[3]),len(rolling[3]))

    def test_no_post_test_training_even_when_label_horizon_is_long(self):
        rows=samples()
        for row in rows:row["label_end"]+=100
        core,calibration,test,train=purged_split(rows,400,450,embargo_seconds=35)
        self.assertLess(max(row["index"] for row in train),396)
        self.assertLess(max(row["label_end"] for row in train)+35,test[0]["feature_at"])

    def test_deterministic_block_permutation_preserves_all_observations(self):
        a=_block_permutation_indices(37,random.Random(7))
        self.assertEqual(a,_block_permutation_indices(37,random.Random(7)))
        self.assertEqual(sorted(a),list(range(37)))
        self.assertNotEqual(a,list(range(37)))


class DriftTests(unittest.TestCase):
    def test_same_distribution_passes_but_shifted_features_suppress(self):
        reference=[[float(i%30),float(i%7)] for i in range(300)]
        same=psi_drift(reference,reference[-60:],feature_names=["a","b"])
        shifted=psi_drift(reference,[[1000.,float(i%7)] for i in range(60)],feature_names=["a","b"])
        self.assertTrue(same["passed"])
        self.assertEqual(shifted["status"],"drifted")
        self.assertFalse(shifted["passed"])
        self.assertGreaterEqual(shifted["max_psi"],.25)
        self.assertEqual(same["features"][0]["cut_points"],shifted["features"][0]["cut_points"])

    def test_constant_features_have_finite_fixed_bounds_and_detect_changes(self):
        reference=[[0.] for _ in range(100)]
        self.assertTrue(psi_drift(reference,[[0.]]*30)["passed"])
        shifted=psi_drift(reference,[[1.]]*30)
        self.assertFalse(shifted["passed"])
        json.dumps(shifted,allow_nan=False)

    def test_small_or_invalid_live_window_is_unknown(self):
        reference=[[float(i)] for i in range(100)]
        for window in ([],[[0.]]*29,[[float("nan")]]*30,[[1.,2.]]*30,[None]*30):
            with self.subTest(window=window[:1]):
                result=psi_drift(reference,window)
                self.assertEqual(result["status"],"unknown")
                self.assertFalse(result["passed"])


class EndToEndValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows=samples()
        cls.report=evaluate_validation(cls.rows,cls.rows[-1]["x"],feature_names=["signal","noise","time"],
                                       live_window=[r["x"] for r in cls.rows[-60:]],embargo_seconds=1,permutation_repeats=1)

    def test_comparison_reports_both_protocols_per_fold_and_dispersion(self):
        report=self.report
        self.assertEqual(report["status"],"evaluated")
        self.assertEqual(len(report["comparison"]),6)
        for candidate in report["comparison"]:
            self.assertEqual(len(candidate["folds"]),6)
            self.assertEqual(set(candidate["by_mode"]),{"rolling","expanding"})
            self.assertIsNotNone(candidate["summary"]["brier"]["std"])
            self.assertTrue(all("baseline_metrics" in fold for fold in candidate["folds"]))

    def test_chosen_pipeline_and_calibration_exclude_final_holdout(self):
        report=self.report
        holdout=report["holdout"]
        self.assertLess(holdout["core_label_end"]+1,holdout["calibration_feature_start"])
        self.assertLess(holdout["calibration_label_end"]+1,holdout["first_test_feature_at"])
        self.assertEqual(holdout["scaler_fit_samples"],holdout["core_train_count"])
        self.assertEqual(report["selected_model"]["selection_domain"],"development_only")
        self.assertFalse(report["protocol"]["holdout_used_for_selection"])
        self.assertEqual(len(report["selected_model"]["fit_fingerprint"]),64)

    def test_historical_scores_include_frozen_baseline_and_oos_boundaries(self):
        report=self.report
        predictions=report["oos_predictions"]
        self.assertEqual(len(predictions),130)
        self.assertEqual(predictions[0]["index"],390)
        self.assertTrue(all(row["partition"]=="final_holdout" for row in predictions))
        self.assertTrue(all(row["training_prior_up"]==report["holdout"]["training_prior_up"] for row in predictions))
        self.assertTrue(all(0<row["probability_up"]<1 for row in predictions))

    def test_permutation_highlights_known_signal_and_exposes_fold_stability(self):
        importance=self.report["permutation_importance"]
        signal=next(feature for feature in importance["features"] if feature["feature"]=="signal")
        noise=next(feature for feature in importance["features"] if feature["feature"]=="noise")
        self.assertGreater(signal["mean_delta_brier"],noise["mean_delta_brier"])
        self.assertGreater(signal["positive_fold_fraction"],.5)
        self.assertFalse(importance["used_for_feature_selection"])
        self.assertEqual(len(importance["per_fold"]),6)

    def test_report_survives_json_roundtrip_without_nonstandard_numbers(self):
        self.assertEqual(self.report,json.loads(json.dumps(self.report,allow_nan=False)))

    def test_missing_drift_window_withholds_even_for_a_strong_historical_signal(self):
        report=evaluate_validation(self.rows,self.rows[-1]["x"],embargo_seconds=1,permutation_repeats=1)
        self.assertTrue(report["gate"]["passed_historical_gate"])
        self.assertFalse(report["gate"]["live_probability_allowed"])
        self.assertIsNone(report["prediction"]["probability_up"])
        self.assertIn("drift",report["prediction"]["withheld_reason"].lower())

    def test_single_extreme_live_vector_withholds_before_window_psi_moves(self):
        report=evaluate_validation(self.rows,[1000.,0.,.5],embargo_seconds=1,permutation_repeats=1,
                                   live_window=[row["x"] for row in self.rows[-60:]])
        self.assertTrue(report["gate"]["passed_historical_gate"])
        self.assertFalse(report["drift"]["current_point"]["passed"])
        self.assertIsNone(report["prediction"]["probability_up"])

    def test_no_edge_or_class_diversity_is_not_reported_as_probability(self):
        rows=samples(400,constant_label=1)
        report=evaluate_validation(rows,rows[-1]["x"],live_window=[r["x"] for r in rows[-60:]],
                                   embargo_seconds=1,permutation_repeats=1)
        self.assertFalse(report["gate"]["passed_historical_gate"])
        self.assertIsNone(report["prediction"]["probability_up"])
        self.assertIsNone(report["holdout"]["metrics"]["balanced_accuracy"])

    def test_small_dataset_returns_complete_withheld_contract(self):
        report=evaluate_validation(samples(50))
        self.assertEqual(report["status"],"insufficient_data")
        self.assertFalse(report["gate"]["passed_historical_gate"])
        self.assertIsNone(report["prediction"]["probability_up"])
        self.assertEqual(report["oos_predictions"],[])
        self.assertEqual(evaluate_validation([])["status"],"insufficient_data")

    def test_long_embargo_fails_closed_as_insufficient_history(self):
        report=evaluate_validation(self.rows,embargo_seconds=100000)
        self.assertEqual(report["status"],"insufficient_data")
        self.assertIsNone(report["prediction"]["probability_up"])

    def test_development_selection_labels_are_purged_against_final_holdout(self):
        rows=deepcopy(self.rows)
        final_start=390
        # A variable-horizon development label reaches inside final research.
        rows[380]["label_end"]=rows[final_start+5]["feature_at"]
        rows[389]["label_end"]=rows[final_start]["feature_at"]
        report=evaluate_validation(rows,embargo_seconds=1,permutation_repeats=1)
        protocol=report["protocol"]
        self.assertEqual(protocol["final_holdout_start_position"],390)
        self.assertEqual(protocol["selection_boundary_purged_rows"],2)
        self.assertLess(protocol["selection_labels_end"]+1,protocol["final_holdout_feature_at"])
        self.assertEqual(report["oos_predictions"][0]["index"],390)
        for candidate in report["comparison"]:
            self.assertTrue(all(fold["end"]+1<protocol["final_holdout_feature_at"] for fold in candidate["folds"]))
        # Mutating the purged development labels cannot affect candidate choice.
        changed=deepcopy(rows)
        for index in (380,389):changed[index]["y"]=1-changed[index]["y"]
        other=evaluate_validation(changed,embargo_seconds=1,permutation_repeats=1)
        self.assertEqual(report["comparison"],other["comparison"])
        self.assertEqual(report["selected_model"],other["selected_model"])

    def test_invalid_inputs_fail_before_any_fit(self):
        for mutation in (lambda r:r.__setitem__(0,None),lambda r:r[0].__setitem__("x",[float("inf")]),
                         lambda r:r[0].__setitem__("y",True),lambda r:r[0].__setitem__("y",1.0),
                         lambda r:r[1].__setitem__("feature_at",r[0]["feature_at"]),
                         lambda r:r[0].__setitem__("label_end",r[0]["feature_at"]-1)):
            rows=deepcopy(self.rows)
            mutation(rows)
            with self.assertRaises(ValueError):evaluate_validation(rows)


if __name__=="__main__":unittest.main()
