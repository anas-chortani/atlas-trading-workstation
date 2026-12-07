"""XAUUSD premium strategy set: session breakout, session gating and the Strategy Lab."""
import random
import time
import unittest

from trading_agent.core import Candle, calculate_features, validate_spec
from trading_agent.opportunities import (
    STRATEGIES, _candidate_at, _gold_session_breakout_at, _plan, analyze_opportunities, strategy_lab)

DAY = 1_780_012_800 - 1_780_012_800 % 86400  # a UTC midnight


def gold_series(breakout=1.5, asia_noise=.9, direction=1):
    """Three trending days, a quiet Asian session, then one completed 07:00 UTC breakout candle."""
    rng = random.Random(5)
    start = DAY - 3 * 86400
    price, rows = 2400.0, []
    t = start
    while t < DAY:
        o = price
        c = price + direction * .35 + rng.gauss(0, 1.6)
        rows.append(Candle(t, o, max(o, c) + abs(rng.gauss(0, .6)), min(o, c) - abs(rng.gauss(0, .6)), c, 25.0))
        price, t = c, t + 900
    base = price
    while t < DAY + 7 * 3600:
        o = price
        c = base + rng.gauss(0, asia_noise)
        rows.append(Candle(t, o, max(o, c) + .5, min(o, c) - .5, c, 25.0))
        price, t = c, t + 900
    asia_hi = max(r.high for r in rows if r.timestamp >= DAY)
    asia_lo = min(r.low for r in rows if r.timestamp >= DAY)
    o = (asia_hi - .5) if direction > 0 else (asia_lo + .5)
    c = (asia_hi + breakout) if direction > 0 else (asia_lo - breakout)
    h, l = (c + .4, o - .3) if direction > 0 else (o + .3, c - .4)
    rows.append(Candle(t, o, h, l, c, 25.0))
    return rows


class GoldStrategyTests(unittest.TestCase):
    def test_catalogue_has_gold_set(self):
        ids = {item["id"]: item for item in STRATEGIES}
        self.assertEqual(ids["gold_session_breakout"]["asset_classes"], ["metal"])
        self.assertIn("metal", ids["liquidity_sweep_reversal"]["asset_classes"])

    def test_london_breakout_of_asian_range_buy(self):
        rows = gold_series()
        features = calculate_features(rows)
        found = _gold_session_breakout_at(rows, features, len(rows) - 1)
        self.assertIsNotNone(found)
        self.assertEqual((found["strategy"], found["direction"]), ("gold_session_breakout", "BUY"))
        candidate = _candidate_at(rows, features, len(rows) - 1, "metal")
        self.assertEqual(candidate["strategy"], "gold_session_breakout")
        plan = _plan(rows, features, len(rows) - 1, candidate, validate_spec("XAUUSD"))
        self.assertIsNotNone(plan)
        self.assertGreater(plan["take_profit"], plan["entry"]["high"])

    def test_sell_breakout_in_downtrend(self):
        rows = gold_series(direction=-1)
        features = calculate_features(rows)
        found = _gold_session_breakout_at(rows, features, len(rows) - 1)
        self.assertEqual(found["direction"], "SELL")

    def test_forex_never_uses_gold_session_breakout(self):
        rows = gold_series()
        features = calculate_features(rows)
        candidate = _candidate_at(rows, features, len(rows) - 1, "fx")
        self.assertTrue(candidate is None or candidate.get("conflict") or candidate["strategy"] != "gold_session_breakout")

    def test_no_breakout_outside_london_newyork(self):
        rows = gold_series()
        shifted = [Candle(r.timestamp - 6 * 3600, r.open, r.high, r.low, r.close, r.spread_pips) for r in rows]
        features = calculate_features(shifted)
        self.assertIsNone(_gold_session_breakout_at(shifted, features, len(shifted) - 1))

    def test_rollover_hours_block_gold_entries(self):
        rows = gold_series()
        shift = (21 - 7) * 3600  # move the breakout candle to 21:00 UTC
        moved = [Candle(r.timestamp + shift, r.open, r.high, r.low, r.close, r.spread_pips) for r in rows]
        features = calculate_features(moved)
        self.assertEqual(time.gmtime(moved[-1].timestamp).tm_hour, 21)
        self.assertIsNone(_candidate_at(moved, features, len(moved) - 1, "metal"))

    def test_live_gold_analysis_reports_session_and_lab(self):
        rows = gold_series()
        now = rows[-1].timestamp + 901
        result = analyze_opportunities(
            {"XAUUSD": rows}, now=now,
            context={"XAUUSD": {"source": "live", "quote": {"price": rows[-1].close, "timestamp": now - 2}}})
        item = result["opportunities"]["XAUUSD"]
        self.assertEqual(item["asset_class"], "metal")
        self.assertEqual(item["session"], "london_newyork")
        self.assertIn("gold_session_breakout", item["strategy_set"])
        self.assertNotIn("volatility_squeeze_breakout", item["strategy_set"])
        self.assertEqual(item["action"], "BUY")
        self.assertIn("strategy_lab", item)


class StrategyLabTests(unittest.TestCase):
    def test_lab_is_deterministic_and_structured(self):
        rows = gold_series()
        features = calculate_features(rows)
        spec = {**validate_spec("XAUUSD"), "symbol": "XAUUSD"}
        lab = strategy_lab(rows, features, spec, "metal", 900)
        self.assertEqual(lab, strategy_lab(rows, features, spec, "metal", 900))
        ids = [row["id"] for row in lab["strategies"]]
        self.assertIn("gold_session_breakout", ids)
        self.assertNotIn("volatility_squeeze_breakout", ids)
        self.assertIn(lab["portfolio"]["verdict"], ("insufficient", "supported", "not_supported", "mixed"))
        self.assertEqual(len(lab["equity_r"]), min(300, lab["portfolio"]["overall"]["trades"]))

    def test_lab_counts_same_bar_sl_and_tp_as_loss(self):
        from trading_agent.opportunities import _lab_stats
        stats = _lab_stats([{"r": -1.0}, {"r": 2.0}, {"r": -1.0}])
        self.assertEqual(stats["trades"], 3)
        self.assertAlmostEqual(stats["profit_factor"], 1.0)
        self.assertAlmostEqual(stats["max_drawdown_r"], 1.0)


if __name__ == "__main__":
    unittest.main()
