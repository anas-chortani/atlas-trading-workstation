"""Meta-labelling: leakage controls, honest verdicts and Strategy Lab integration."""
import random
import unittest

from trading_agent import meta_labeling as ml

T0 = 1_780_000_000 - 1_780_000_000 % 900


def make_samples(n=400, informative=True, seed=1):
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        x = [rng.gauss(0, 1) for _ in ml.FEATURE_NAMES]
        edge = x[0] if informative else 0.0
        win = rng.random() < (1 / (1 + pow(2.718281828, -2.0 * edge))) * .9 + .05
        t = T0 + i * 3600
        rows.append({"time": t, "exit_time": t + 2700, "x": x, "r": 2.0 if win else -1.0})
    return rows


class MetaLabelTests(unittest.TestCase):
    def test_informative_feature_is_supported_out_of_sample(self):
        result = ml.walk_forward(make_samples(informative=True))
        self.assertEqual(result["verdict"], "supported")
        oos = result["out_of_sample"]
        self.assertGreater(oos["filtered"]["expectancy_r"], oos["baseline"]["expectancy_r"])
        self.assertGreater(oos["improvement_90pct_interval"][0], 0)
        self.assertGreater(oos["auc"], .6)
        self.assertEqual(result["final_model"]["coefficients"][0]["feature"], ml.FEATURE_NAMES[0])

    def test_noise_is_not_reported_as_an_edge(self):
        verdicts = {ml.walk_forward(make_samples(informative=False, seed=s))["verdict"] for s in range(4)}
        self.assertNotIn("supported", verdicts)

    def test_insufficient_samples(self):
        result = ml.walk_forward(make_samples(n=60))
        self.assertEqual(result["verdict"], "insufficient")
        self.assertNotIn("out_of_sample", result)

    def test_training_trades_exit_before_each_test_window(self):
        rows = make_samples(n=300)
        for r in rows:          # long trades that overlap the following signals
            r["exit_time"] = r["time"] + 5 * 3600
        result = ml.walk_forward(rows, embargo_seconds=900)
        self.assertTrue(result["folds"])
        self.assertTrue(all(fold["purged"] >= 5 for fold in result["folds"]))

    def test_future_labels_cannot_change_earlier_folds(self):
        rows = make_samples(n=400)
        first = ml.walk_forward(rows)["folds"][0]
        changed = [dict(r) for r in rows]
        cut = first["to"]
        for r in changed:
            if r["time"] > cut:
                r["r"] = -r["r"]
        again = ml.walk_forward(changed)["folds"][0]
        self.assertEqual(first, again)

    def test_score_only_released_when_supported(self):
        good = ml.walk_forward(make_samples(informative=True))
        self.assertIsNotNone(ml.score_signal(good, [2.0] + [0.0] * (len(ml.FEATURE_NAMES) - 1)))
        bad = ml.walk_forward(make_samples(n=60))
        self.assertIsNone(ml.score_signal(bad, [0.0] * len(ml.FEATURE_NAMES)))
        self.assertNotIn("_model", ml.public(good))

    def test_deterministic(self):
        rows = make_samples()
        self.assertEqual(ml.public(ml.walk_forward(rows)), ml.public(ml.walk_forward(rows)))


class SignalFeatureTests(unittest.TestCase):
    def test_features_are_causal_and_side_symmetric(self):
        from trading_agent.core import Candle, calculate_features
        rng = random.Random(3)
        price, rows = 2000.0, []
        for i in range(400):
            c = price + rng.gauss(.2, 2)
            rows.append(Candle(T0 + i * 900, price, max(price, c) + 1, min(price, c) - 1, c, 30.0))
            price = c
        features = calculate_features(rows)
        buy = ml.signal_features(rows, features, 300, "BUY")
        sell = ml.signal_features(rows, features, 300, "SELL")
        self.assertEqual(len(buy), len(ml.FEATURE_NAMES))
        self.assertAlmostEqual(buy[0], -sell[0])
        self.assertAlmostEqual(buy[4], sell[4])
        # Changing a later candle must not change features at an earlier signal.
        later = rows[:350] + [Candle(rows[350].timestamp, 1.0e4, 1.1e4, 1.0e4, 1.05e4, 30.0)] + rows[351:]
        self.assertEqual(ml.signal_features(later, calculate_features(later), 300, "BUY"), buy)


class StrategyLabIntegrationTests(unittest.TestCase):
    def test_lab_carries_a_serialisable_meta_filter(self):
        import json
        from trading_agent.core import calculate_features, validate_spec
        from trading_agent.opportunities import strategy_lab
        import sys, pathlib
        sys.path.insert(0, str(pathlib.Path(__file__).parent))
        from test_gold_strategy import gold_series
        rows = gold_series()
        lab = strategy_lab(rows, calculate_features(rows), {**validate_spec("XAUUSD"), "symbol": "XAUUSD-meta"}, "metal", 900)
        self.assertIn(lab["meta_filter"]["verdict"], ("insufficient", "supported", "weak", "not_supported"))
        json.dumps(lab)


if __name__ == "__main__":
    unittest.main()
