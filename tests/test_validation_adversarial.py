"""Adversarial protocol checks using explicitly artificial classification fixtures.

These fixtures exercise leakage/drift guards, not market performance. No data
provider, active workspace database, clock or network is used.
"""
from copy import deepcopy
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from trading_agent.research_validation import evaluate_validation, probability_metrics, purged_split


def classification_rows(count=600):
    rng = random.Random(414)
    rows = []
    for index in range(count):
        sign = 1 if rng.random() > .5 else -1
        target = int(sign > 0)
        if index % 23 == 0:
            target = 1-target
        feature_at = 1_700_000_000+index*1800
        rows.append({"index": index, "x": [sign, rng.uniform(-1, 1)], "y": target,
                     "feature_at": feature_at, "label_end": feature_at+900})
    return rows


class AdversarialValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = classification_rows()
        cls.window = [row["x"] for row in cls.rows[-60:]]
        cls.report = evaluate_validation(cls.rows, cls.rows[-1]["x"], live_window=cls.window,
                                         feature_names=["fixture_signal", "fixture_noise"], permutation_repeats=1)

    def test_holdout_features_and_labels_cannot_change_selection_scaler_or_calibrator(self):
        altered = deepcopy(self.rows)
        # The last quarter is the sealed holdout at this fixture size. Change
        # both covariates and targets enough to expose preprocessing leakage.
        holdout_start = len(altered)-max(120, len(altered)//4)
        for row in altered[holdout_start:]:
            row["x"] = [value+1_000_000 for value in row["x"]]
            row["y"] = 1-row["y"]
        after = evaluate_validation(altered, self.rows[-1]["x"], live_window=self.window,
                                    feature_names=["fixture_signal", "fixture_noise"], permutation_repeats=1)
        self.assertEqual(after["selected_model"], self.report["selected_model"])
        self.assertEqual(after["comparison"], self.report["comparison"])
        self.assertEqual(after["permutation_importance"], self.report["permutation_importance"])
        self.assertEqual(after["holdout"]["calibration"], self.report["holdout"]["calibration"])
        self.assertEqual(after["holdout"]["scaler_fit_samples"], self.report["holdout"]["scaler_fit_samples"])
        self.assertNotEqual(after["holdout"]["metrics"], self.report["holdout"]["metrics"])

    def test_good_historical_fit_still_withholds_when_recent_feature_distribution_shifts(self):
        self.assertTrue(self.report["gate"]["passed_historical_gate"])
        self.assertIsNotNone(self.report["prediction"]["probability_up"])
        shifted = [[vector[0]+100, vector[1]-100] for vector in self.window]
        after = evaluate_validation(self.rows, shifted[-1], live_window=shifted,
                                    feature_names=["fixture_signal", "fixture_noise"], permutation_repeats=1)
        self.assertTrue(after["gate"]["passed_historical_gate"])
        self.assertEqual(after["selected_model"], self.report["selected_model"])
        self.assertEqual(after["drift"]["status"], "drifted")
        self.assertFalse(after["gate"]["live_probability_allowed"])
        self.assertIsNone(after["prediction"]["probability_up"])
        self.assertIn("drift", after["prediction"]["withheld_reason"].lower())

    def test_one_class_fixture_does_not_turn_high_accuracy_into_an_edge(self):
        rows = deepcopy(self.rows)
        for row in rows:
            row["y"] = 1
        report = evaluate_validation(rows, rows[-1]["x"], live_window=self.window, permutation_repeats=1)
        self.assertFalse(report["gate"]["passed_historical_gate"])
        self.assertFalse(report["gate"]["live_probability_allowed"])
        self.assertIsNone(report["prediction"]["probability_up"])
        self.assertIsNone(report["holdout"]["metrics"]["balanced_accuracy"])
        self.assertEqual(report["holdout"]["negative_count"], 0)

    def test_every_reported_fold_has_separate_core_calibration_and_later_test(self):
        for fold in self.report["folds"]+[self.report["holdout"]]:
            with self.subTest(mode=fold["mode"], start=fold["start"]):
                embargo = fold["embargo_seconds"]
                self.assertLess(fold["core_label_end"]+embargo, fold["calibration_feature_start"])
                self.assertLess(fold["calibration_label_end"]+embargo, fold["first_test_feature_at"])
                self.assertEqual(fold["scaler_fit_scope"], "core_training_only")
                self.assertEqual(fold["scaler_fit_samples"], fold["core_train_count"])
                self.assertEqual(fold["calibration"]["fit_count"], fold["calibration_count"])
        self.assertEqual({fold["mode"] for fold in self.report["folds"]}, {"rolling", "expanding"})

    def test_long_label_intervals_are_purged_even_when_their_features_are_early(self):
        rows = classification_rows(450)
        # An early feature row can have a target that extends into a much later
        # test window. Feature chronology alone must not admit this target.
        rows[180]["label_end"] = rows[301]["feature_at"]
        rows[100]["label_end"] = rows[270]["feature_at"]
        for mode in ("rolling", "expanding"):
            core, calibration, test, train = purged_split(rows, 300, 350, mode=mode,
                                                         rolling_train=120, embargo_seconds=900)
            with self.subTest(mode=mode):
                self.assertNotIn(180, {row["index"] for row in train})
                self.assertTrue(all(row["label_end"]+900 < test[0]["feature_at"] for row in train))
                self.assertTrue(all(row["label_end"]+900 < calibration[0]["feature_at"] for row in core))
                self.assertTrue({row["index"] for row in core}.isdisjoint(row["index"] for row in calibration))
                if mode == "rolling":
                    self.assertLessEqual(len(train), 120)

    def test_proper_losses_and_reliability_match_a_known_two_observation_case(self):
        result = probability_metrics([0, 1], [.25, .75])
        self.assertAlmostEqual(result["brier"], .0625)
        self.assertAlmostEqual(result["log_loss"], -math.log(.75))
        self.assertAlmostEqual(result["ece"], .25)
        self.assertEqual(sum(point["count"] for point in result["reliability_curve"]), 2)


if __name__ == "__main__":
    unittest.main()
