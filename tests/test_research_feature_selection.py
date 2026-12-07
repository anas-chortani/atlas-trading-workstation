"""Feature additions are screened on purged development folds, never final labels."""
from copy import deepcopy
import json
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from trading_agent.research_feature_selection import select_feature_groups


def rows(count=600):
    rng=random.Random(227)
    result=[]
    for index in range(count):
        signal=rng.choice((-1.,1.));noise=rng.uniform(-1,1)
        result.append({"index":index,"x":[noise,signal,0.],"y":int(signal>0),
                       "feature_at":1700000000+index*30,"label_end":1700000000+index*30+10})
    return result


class FeatureSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows=rows()
        cls.groups={"true_signal":["signal"],"constant":["constant"]}
        cls.result=select_feature_groups(cls.rows,["base"],cls.groups,feature_names=["base","signal","constant"],embargo_seconds=1)

    def test_retains_predictive_group_and_drops_constant(self):
        self.assertEqual(self.result["accepted_groups"],["true_signal"])
        self.assertEqual(self.result["selected_indices"],[0,1])
        self.assertEqual([item["group"] for item in self.result["dropped_groups"]],["constant"])

    def test_every_comparison_reports_both_protocols_and_per_fold_metrics(self):
        self.assertEqual(len(self.result["baseline_folds"]),6)
        for group in self.result["group_comparisons"]:
            self.assertEqual(len(group["folds"]),6)
            self.assertEqual(set(group["by_mode"]),{"expanding","rolling"})
            for fold in group["folds"]:
                self.assertIn("reference_metrics",fold)
                self.assertIn("candidate_metrics",fold)

    def test_final_holdout_contents_are_never_read_even_if_malformed(self):
        changed=deepcopy(self.rows)
        start=self.result["protocol"]["holdout_start_position"]
        for index in range(start,len(changed)):changed[index]=None
        changed[start]={"feature_at":self.rows[start]["feature_at"]}
        self.assertEqual(self.result,select_feature_groups(changed,[0],self.groups,feature_names=["base","signal","constant"],embargo_seconds=1))

    def test_holdout_changing_labels_and_extreme_features_cannot_select_group(self):
        changed=deepcopy(self.rows)
        start=self.result["protocol"]["holdout_start_position"]
        for row in changed[start:]:row.update(x=[1e99,-1e99,1e99],y=1-row["y"])
        self.assertEqual(self.result,select_feature_groups(changed,[0],self.groups,feature_names=["base","signal","constant"],embargo_seconds=1))

    def test_training_and_calibration_boundaries_are_purged(self):
        for fold in self.result["selected_folds"]:
            self.assertLess(fold["core_label_end"]+1,fold["calibration_feature_start"])
            self.assertLess(fold["calibration_label_end"]+1,fold["first_test_feature_at"])
            self.assertEqual(fold["scaler_fit_scope"],"core_training_only")

    def test_development_selection_label_overlap_with_holdout_is_purged(self):
        changed=deepcopy(self.rows)
        boundary=self.result["protocol"]["holdout_start_position"]
        changed[boundary-1]["label_end"]=changed[boundary]["feature_at"]
        changed[boundary-3]["label_end"]=changed[boundary+10]["feature_at"]
        result=select_feature_groups(changed,[0],self.groups,feature_names=["base","signal","constant"],embargo_seconds=1)
        self.assertEqual(result["protocol"]["selection_boundary_purged_rows"],2)
        self.assertLess(result["protocol"]["selection_labels_end"]+1,result["protocol"]["holdout_feature_at"])
        for group in result["group_comparisons"]:
            self.assertTrue(all(fold["end"]+1<result["protocol"]["holdout_feature_at"] for fold in group["folds"]))

    def test_json_roundtrip_and_deterministic_group_order(self):
        self.assertEqual(self.result,json.loads(json.dumps(self.result,allow_nan=False)))
        self.assertEqual(self.result["protocol"]["group_order"],["constant","true_signal"])
        reverse={"constant":[2],"true_signal":[1]}
        self.assertEqual(self.result,select_feature_groups(self.rows,[0],reverse,feature_names=["base","signal","constant"],embargo_seconds=1))

    def test_insufficient_history_preserves_base_only(self):
        result=select_feature_groups(rows(100),[0],{"signal":[1]},feature_names=["base","signal","constant"])
        self.assertEqual(result["status"],"insufficient_data")
        self.assertEqual(result["selected_indices"],[0])
        self.assertEqual(result["accepted_groups"],[])

    def test_invalid_references_or_groups_are_rejected(self):
        for base,groups in (([True],{}),([0],{"signal":[99]}),([0],{"signal":[1,1]}),([0],{"missing":["absent"]})):
            with self.subTest(base=base,groups=groups),self.assertRaises(ValueError):
                select_feature_groups(self.rows,base,groups,feature_names=["base","signal","constant"])


if __name__=="__main__":unittest.main()
