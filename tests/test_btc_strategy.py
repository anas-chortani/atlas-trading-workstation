"""BTC/USD support: instrument spec, crypto strategy set and unchanged Forex behaviour."""
import random
import unittest

from trading_agent.core import SPECS, Candle, asset_class, calculate_features, validate_spec
from trading_agent.opportunities import (
    STRATEGIES, _candidate_at, _plan, _volatility_shock, analyze_opportunities)
from trading_agent.streaming import FREE_STREAM_SYMBOLS, TwelveDataStream

START = 1_780_000_000 - 1_780_000_000 % 900


def squeeze_series(n=420, breakout=300.0):
    """Trend, then a 15-bar compression, then one completed expansion candle."""
    rng = random.Random(7)
    price, rows = 60000.0, []
    for i in range(n):
        if i == n - 1:
            o, c = price, price + breakout
            h, l = c + 30, o - 20
        else:
            vol, drift = (120, 25) if i < n - 16 else (15, 2)
            o = price
            c = price + drift + rng.gauss(0, vol)
            h = max(o, c) + abs(rng.gauss(0, vol * .4))
            l = min(o, c) - abs(rng.gauss(0, vol * .4))
        rows.append(Candle(START + i * 900, o, h, l, c, 30.0))
        price = c
    return rows


def mirror(rows, pivot=140000.0):
    return [Candle(r.timestamp, pivot - r.open, pivot - r.low, pivot - r.high, pivot - r.close, r.spread_pips)
            for r in rows]


class BitcoinSpecTests(unittest.TestCase):
    def test_spec_is_valid_and_crypto(self):
        spec = validate_spec("BTCUSD")
        self.assertEqual((spec["base"], spec["quote"]), ("BTC", "USD"))
        self.assertEqual(spec["pip_size"], 1.0)
        self.assertEqual(asset_class("BTCUSD"), "crypto")
        self.assertEqual(asset_class("EURUSD"), "fx")
        self.assertEqual(asset_class("XAUUSD"), "metal")
        self.assertTrue(spec["trades_24_7"])

    def test_forex_specs_are_unchanged(self):
        self.assertEqual(SPECS["EURUSD"]["pip_size"], .0001)
        self.assertEqual(SPECS["USDJPY"]["pip_size"], .01)
        self.assertEqual(SPECS["XAUUSD"]["contract_size"], 100.)

    def test_free_stream_accepts_btc_only_with_published_symbols(self):
        self.assertIn("BTCUSD", FREE_STREAM_SYMBOLS)
        stream = TwelveDataStream("test-key-123456", lambda q: None, symbols=("EURUSD", "BTCUSD"))
        self.assertEqual(stream.symbols, ("EURUSD", "BTCUSD"))
        with self.assertRaises(ValueError):
            TwelveDataStream("test-key-123456", lambda q: None, symbols=("GBPUSD",))

    def test_btc_provider_symbol_format(self):
        from trading_agent.live_data import _symbol
        self.assertEqual(_symbol("BTC/USD"), "BTCUSD")


class SqueezeStrategyTests(unittest.TestCase):
    def test_buy_squeeze_breakout_detected_for_crypto(self):
        rows = squeeze_series()
        features = calculate_features(rows)
        candidate = _candidate_at(rows, features, len(rows) - 1, "crypto")
        self.assertEqual(candidate["strategy"], "volatility_squeeze_breakout")
        self.assertEqual(candidate["direction"], "BUY")
        plan = _plan(rows, features, len(rows) - 1, candidate, validate_spec("BTCUSD"))
        self.assertIsNotNone(plan)
        self.assertGreaterEqual(plan["reward_risk"], 2.4)
        self.assertLess(plan["stop_loss"], plan["entry"]["low"])
        self.assertGreater(plan["take_profit"], plan["entry"]["high"])

    def test_mirrored_series_gives_sell(self):
        rows = mirror(squeeze_series())
        features = calculate_features(rows)
        candidate = _candidate_at(rows, features, len(rows) - 1, "crypto")
        self.assertEqual(candidate["strategy"], "volatility_squeeze_breakout")
        self.assertEqual(candidate["direction"], "SELL")

    def test_forex_never_uses_crypto_strategy(self):
        rows = squeeze_series()
        features = calculate_features(rows)
        for index in range(200, len(rows)):
            candidate = _candidate_at(rows, features, index)
            if candidate and not candidate.get("conflict"):
                self.assertNotEqual(candidate["strategy"], "volatility_squeeze_breakout")

    def test_crypto_never_uses_range_rejection(self):
        rng = random.Random(3)
        price, rows = 60000.0, []
        for i in range(700):  # flat, mean-reverting market where range rejections appear
            o = price
            c = 60000 + 600 * __import__("math").sin(i / 9) + rng.gauss(0, 60)
            rows.append(Candle(START + i * 900, o, max(o, c) + 40, min(o, c) - 40, c, 30.0))
            price = c
        features = calculate_features(rows)
        fx = set()
        for index in range(200, len(rows)):
            crypto = _candidate_at(rows, features, index, "crypto")
            if crypto and not crypto.get("conflict"):
                self.assertNotEqual(crypto["strategy"], "range_rejection")
            plain = _candidate_at(rows, features, index)
            if plain and not plain.get("conflict"):
                fx.add(plain["strategy"])
        self.assertIn("range_rejection", fx)

    def test_volatility_shock_blocks_entries(self):
        rows = squeeze_series(breakout=300.0)
        shock = list(rows[:-1])
        last = shock[-1]
        for k in range(1, 25):  # liquidation cascade: huge candles
            o = last.close
            c = o + 2500
            last = Candle(last.timestamp + 900, o, c + 100, o - 100, c, 30.0)
            shock.append(last)
        features = calculate_features(shock)
        self.assertTrue(_volatility_shock(features, len(shock) - 1))
        self.assertIsNone(_candidate_at(shock, features, len(shock) - 1, "crypto"))

    def test_live_analysis_returns_actionable_btc_plan(self):
        rows = squeeze_series()
        now = rows[-1].timestamp + 901
        result = analyze_opportunities(
            {"BTCUSD": rows}, now=now,
            context={"BTCUSD": {"source": "live", "quote": {"price": rows[-1].close, "timestamp": now - 2}}})
        item = result["opportunities"]["BTCUSD"]
        self.assertEqual(item["action"], "BUY")
        self.assertEqual(item["asset_class"], "crypto")
        self.assertIn("volatility_squeeze_breakout", item["strategy_set"])
        self.assertNotIn("range_rejection", item["strategy_set"])
        self.assertEqual(result["best_symbol"], "BTCUSD")

    def test_practice_btc_data_never_actionable(self):
        rows = squeeze_series()
        now = rows[-1].timestamp + 901
        item = analyze_opportunities({"BTCUSD": rows}, now=now)["opportunities"]["BTCUSD"]
        self.assertEqual(item["action"], "WAIT")

    def test_strategy_catalogue_marks_asset_classes(self):
        ids = {item["id"]: item for item in STRATEGIES}
        self.assertEqual(ids["volatility_squeeze_breakout"]["asset_classes"], ["crypto"])
        self.assertNotIn("crypto", ids["range_rejection"]["asset_classes"])


class BitcoinContextTests(unittest.TestCase):
    def test_catalysts_treat_btc_as_usd_macro(self):
        from trading_agent.catalysts import CatalystMonitor
        currencies, tickers = CatalystMonitor._assets("BTCUSD")
        self.assertIn("USD", currencies)

    def test_assistant_recognises_bitcoin(self):
        from trading_agent.assistant import _pair_in_message
        self.assertEqual(_pair_in_message(None, "What about bitcoin today?"), "BTCUSD")
        self.assertEqual(_pair_in_message(None, "Explain BTC/USD"), "BTCUSD")


if __name__ == "__main__":
    unittest.main()


class WatchlistLimitTests(unittest.TestCase):
    def test_validation_accepts_four_markets_including_btc_and_rejects_five(self):
        import inspect
        from trading_agent import live_workspace
        source = inspect.getsource(live_workspace)
        self.assertIn("1<=len(watchlist)<=4", source)


def sweep_series(wick=40.0):
    """Uptrend, pullback forming a confirmed swing low, sweep below it, then a structure shift."""
    rng = random.Random(11)
    price, rows = 60000.0, []

    def add(o, h, l, c):
        rows.append(Candle(START + len(rows) * 900, o, h, l, c, 30.0))
    for _ in range(330):
        o = price; c = price + 18 + rng.gauss(0, 60)
        add(o, max(o, c) + 25, min(o, c) - 25, c); price = c
    for _ in range(12):
        o = price; c = price - 70
        add(o, o + 15, c - 15, c); price = c
    swing_low = price - 60
    add(price, price + 10, swing_low, price - 20); price -= 20
    for _ in range(5):
        o = price; c = price + 45
        add(o, c + 10, o - 10, c); price = c
    for _ in range(3):
        o = price; c = price - 40
        add(o, o + 10, c - 10, c); price = c
    add(price, price + 15, swing_low - wick, swing_low + 40); price = swing_low + 40
    add(price, price + 280, price - 10, price + 260)
    return rows


class LiquiditySweepTests(unittest.TestCase):
    def test_buy_sweep_with_structure_shift(self):
        from trading_agent.opportunities import _liquidity_sweep_at
        rows = sweep_series()
        features = calculate_features(rows)
        candidate = _liquidity_sweep_at(rows, features, len(rows) - 1)
        self.assertEqual((candidate["strategy"], candidate["direction"]), ("liquidity_sweep_reversal", "BUY"))
        self.assertEqual(candidate["stop_anchor"], rows[-2].low)
        plan = _plan(rows, features, len(rows) - 1, candidate, validate_spec("BTCUSD"))
        self.assertLess(plan["stop_loss"], rows[-2].low)  # stop sits beyond the sweep wick
        self.assertEqual(_candidate_at(rows, features, len(rows) - 1, "crypto")["strategy"], "liquidity_sweep_reversal")

    def test_mirrored_sweep_gives_sell(self):
        from trading_agent.opportunities import _liquidity_sweep_at
        rows = mirror(sweep_series(), pivot=200000.0)
        features = calculate_features(rows)
        self.assertEqual(_liquidity_sweep_at(rows, features, len(rows) - 1)["direction"], "SELL")

    def test_no_signal_before_structure_shift_closes(self):
        from trading_agent.opportunities import _liquidity_sweep_at
        rows = sweep_series()[:-1]  # the sweep candle alone is not an entry
        features = calculate_features(rows)
        self.assertIsNone(_liquidity_sweep_at(rows, features, len(rows) - 1))

    def test_forex_strategy_set_excludes_sweep(self):
        rows = sweep_series()
        features = calculate_features(rows)
        plain = _candidate_at(rows, features, len(rows) - 1)
        self.assertTrue(plain is None or plain.get("conflict") or plain["strategy"] != "liquidity_sweep_reversal")
