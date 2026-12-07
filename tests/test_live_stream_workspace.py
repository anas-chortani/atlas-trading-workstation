"""Isolated stream/controller integration; no external key or network use."""
from copy import deepcopy
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from trading_agent.core import Candle, SPECS, sample_market_data, calculate_features
from trading_agent.opportunities import _candidate_at, _plan
from trading_agent.live_data import RequestBudget
from trading_agent.service import Workspace
from trading_agent.timeframes import timeframe_seconds, TIMEFRAMES

BASE = 1793966400 // 900 * 900
KEY = "offline-stream-workspace-fixture"


class MemorySecrets:
    def __init__(self, directory):
        self.key = None
    def save(self, key):
        self.key = key
    def load(self):
        return self.key
    def clear(self):
        self.key = None


class FakeStream:
    instances = []
    def __init__(self, key, on_quote, on_status):
        self.quote = on_quote
        self.status = on_status
        self.started = False
        self.stopped = False
        type(self).instances.append(self)
    def start(self):
        self.started = True
    def stop(self):
        self.stopped = True
        self.status({"status": "stopped"})
    def snapshot(self):
        return {"status": "stopped" if self.stopped else "subscribed", "symbols": ["EURUSD"],
                "last_tick_at": None, "last_error": ""}


class StreamWorkspaceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="atlas-stream-controller-")
        self.addCleanup(directory.cleanup)
        self.clock = [BASE + 10]
        self.history_lag = [0]
        self.quote_lag = [1]
        self.calls = []
        clock, calls, history_lag, quote_lag = self.clock, self.calls, self.history_lag, self.quote_lag
        class FakeProvider:
            def __init__(self, key):
                pass
            def fetch_history(self, symbol, count=500, timeframe="M15"):
                calls.append(("history", symbol, timeframe))
                seconds = timeframe_seconds(timeframe)
                end = int(clock[0]) // seconds * seconds - seconds - history_lag[0]
                price = 145.0 if symbol.endswith("JPY") else 1.1
                pip = SPECS[symbol]["pip_size"]
                rows = [Candle(end - (219-i)*seconds, price, price+pip, price-pip, price)
                        for i in range(220)]
                return {"candles": rows, "meta": {"timeframe": timeframe, "received_at": int(clock[0]),
                        "last_bar_close": end+seconds, "interval": TIMEFRAMES[timeframe]["provider_interval"],
                        "price_basis": "provider aggregate", "spread_is_modelled": True}}
            def fetch_quote(self, symbol):
                calls.append(("quote", symbol))
                return {"symbol": symbol, "timestamp": int(clock[0])-quote_lag[0], "received_at": int(clock[0]),
                        "price": 145.0 if symbol.endswith("JPY") else 1.1, "bid": None, "ask": None,
                        "market_open": True, "timestamp_kind": "last_minute_candle"}
        for fixture in (patch.dict(os.environ, {"TWELVE_DATA_API_KEY": "", "ASSISTANT_PROVIDER": "local"}),
                        patch("trading_agent.live_workspace.SecretStore", MemorySecrets),
                        patch("trading_agent.live_workspace.TwelveDataClient", FakeProvider),
                        patch("trading_agent.live_workspace.TwelveDataStream", FakeStream),
                        patch("trading_agent.live_workspace.time.time", side_effect=lambda: self.clock[0])):
            fixture.start()
            self.addCleanup(fixture.stop)
        FakeStream.instances = []
        self.workspace = Workspace(directory.name)
        self.live = self.workspace.live
        self.live.budget = RequestBudget(clock=lambda: self.clock[0], minute_limit=100)
        self.workspace.set_preferences({"timeframe": "M1", "stream_enabled": True})
        self.live.configure({"api_key": KEY, "watchlist": ["EURUSD", "GBPUSD"]})

    def tick(self, timestamp, price=1.1, generation=None, now=None, **changes):
        self.clock[0] = timestamp if now is None else now
        quote = {"symbol": "EURUSD", "price": price, "timestamp": timestamp,
                 "received_at": self.clock[0], "provider": "Twelve Data", "market_open": None,
                 "bid": None, "ask": None, "timestamp_kind": "provider_tick", **changes}
        self.live._receive_tick(quote, self.live._generation if generation is None else generation)
        return quote

    def test_first_partial_bar_dropped_then_contiguous_bar_has_explicit_update_volume(self):
        original = len(self.workspace.data["EURUSD"])
        self.tick(BASE+10, 1.1)
        self.tick(BASE+60, 1.1001)
        self.assertEqual(len(self.workspace.data["EURUSD"]), original)
        self.tick(BASE+70, 1.1005)
        self.tick(BASE+90, 1.0998)
        self.tick(BASE+120, 1.1003)
        rows = self.workspace.data["EURUSD"]
        self.assertEqual(len(rows), original+1)
        bar = rows[-1]
        self.assertEqual(bar.timestamp, BASE+60)
        self.assertEqual((bar.open, bar.high, bar.low, bar.close), (1.1001, 1.1005, 1.0998, 1.0998))
        self.assertEqual(bar.volume, 3)
        self.assertEqual(bar.volume_kind, "quote_updates")
        self.assertEqual(self.live.metadata["EURUSD"]["volume_kind"], "quote_updates")
        self.assertLessEqual(bar.timestamp+60, self.clock[0])

    def test_future_tick_cannot_complete_a_bar_before_actual_close(self):
        self.tick(BASE+10)
        self.tick(BASE+60)
        original = deepcopy(self.workspace.data)
        previous = deepcopy(self.live.quotes)
        self.tick(BASE+120, now=BASE+117)
        self.assertEqual(self.workspace.data, original)
        self.assertEqual(self.live.quotes, previous)

    def test_late_generation_disabled_paused_and_nonlive_callbacks_have_no_effect(self):
        before = deepcopy(self.workspace.data)
        quotes = deepcopy(self.live.quotes)
        self.tick(BASE+11, generation=self.live._generation-1)
        self.assertEqual(self.live.quotes, quotes)
        for switch in ("automatic", "stream", "pause", "source"):
            refresh, enabled, halted, source = self.live.config["refresh_enabled"], self.workspace.preferences["stream_enabled"], self.workspace.kill_switch, self.workspace.data_source
            if switch == "automatic":
                self.live.config["refresh_enabled"] = False
            elif switch == "stream":
                self.workspace.preferences["stream_enabled"] = False
            elif switch == "pause":
                self.workspace.kill_switch = True
            else:
                self.workspace.data_source = "SYNTHETIC DEMO"
            self.tick(BASE+12)
            self.assertEqual(self.live.quotes, quotes, switch)
            self.assertEqual(self.workspace.data, before, switch)
            self.live.config["refresh_enabled"], self.workspace.preferences["stream_enabled"], self.workspace.kill_switch, self.workspace.data_source = refresh, enabled, halted, source

    def test_stale_out_of_order_and_nonfree_symbol_ticks_are_ignored(self):
        self.tick(BASE+20)
        previous = deepcopy(self.live.quotes)
        self.tick(BASE+19, now=BASE+21)
        self.tick(BASE-10, now=BASE+21)
        self.tick(BASE+22, symbol="GBPUSD")
        self.assertEqual(self.live.quotes, previous)

    def test_reconnect_discards_partial_bucket_and_never_fills_missing_bucket(self):
        self.tick(BASE+10)
        self.tick(BASE+60)
        self.live._stream_status({"status": "retrying"}, self.live._generation)
        self.assertEqual(self.live._forming, {})
        self.tick(BASE+80)
        self.tick(BASE+120)
        self.tick(BASE+180)
        rows = self.workspace.data["EURUSD"]
        self.assertEqual(rows[-1].timestamp, BASE+120)
        self.assertNotIn(BASE+60, [row.timestamp for row in rows])
        self.assertEqual(rows[-1].volume, 1)

    def test_stale_status_from_previous_generation_cannot_clear_current_forming(self):
        self.tick(BASE+10)
        before = deepcopy(self.live._forming)
        self.live._stream_status({"status": "stopped"}, self.live._generation-1)
        self.assertEqual(self.live._forming, before)

    def test_stream_ensure_is_single_instance_and_generation_restarts_it(self):
        self.live._thread = object()  # Indicates the monitor was started, without creating a thread.
        self.live._ensure_stream()
        self.live._ensure_stream()
        self.assertEqual(len(FakeStream.instances), 1)
        old = FakeStream.instances[0]
        self.assertTrue(old.started)
        self.live._generation += 1
        self.live._ensure_stream()
        self.assertTrue(old.stopped)
        self.assertEqual(len(FakeStream.instances), 2)
        current = FakeStream.instances[-1]
        before = deepcopy(self.live.quotes)
        old.quote({"symbol": "EURUSD", "timestamp": BASE+11, "received_at": BASE+11, "price": 1.2})
        self.assertEqual(self.live.quotes, before)
        self.workspace.preferences["stream_enabled"] = False
        self.live._ensure_stream()
        self.assertTrue(current.stopped)
        self.assertIsNone(self.live._stream)

    def test_background_all_quotes_refreshes_every_watchlist_pair(self):
        self.clock[0] += 181
        self.calls.clear()
        self.live.refresh(all_quotes=True, background=True)
        self.assertEqual({call[1] for call in self.calls if call[0] == "quote"}, {"EURUSD", "GBPUSD"})

    def test_timeframe_change_fetches_real_history_and_retains_original_cache(self):
        original = deepcopy(self.workspace.data)
        self.calls.clear()
        self.workspace.set_preferences({"timeframe": "H1"})
        self.assertEqual(self.workspace.dataset_timeframe, "H1")
        self.assertEqual(self.live.history_cache["M1"], original)
        self.assertEqual({call[2] for call in self.calls if call[0] == "history"}, {"H1"})
        for rows in self.workspace.data.values():
            self.assertTrue(all(row.timestamp % 3600 == 0 for row in rows))
        self.assertEqual(set(self.live.history_cache), {"M1", "H1"})

    def test_rest_refresh_does_not_rewind_newer_streamed_quote_or_bar(self):
        self.tick(BASE+10)
        self.tick(BASE+60)
        self.tick(BASE+120, 1.101)
        streamed = deepcopy(self.live.quotes["EURUSD"])
        bar = self.workspace.data["EURUSD"][-1]
        self.clock[0] = BASE+151
        self.history_lag[0] = 120
        self.quote_lag[0] = 120
        self.calls.clear()
        self.live.refresh(all_quotes=True, force_history=True)
        self.assertIn(("quote", "EURUSD"), self.calls)
        self.assertEqual(self.live.quotes["EURUSD"], streamed)
        self.assertGreaterEqual(self.workspace.data["EURUSD"][-1].timestamp, bar.timestamp)
        self.assertEqual(self.workspace.data["EURUSD"][-1].timestamp+60, BASE+120)
        self.assertEqual(self.workspace.data["EURUSD"][-1].volume_kind, "quote_updates")

    def test_data_and_quote_update_provenance_survive_workspace_reload(self):
        self.tick(BASE+10)
        self.tick(BASE+60)
        self.tick(BASE+120)
        restored = Workspace(self.workspace.store.path.parent)
        last = restored.data["EURUSD"][-1]
        self.assertEqual(last.timestamp, BASE+60)
        self.assertEqual(last.volume_kind, "quote_updates")
        self.assertEqual(last.volume, 1)
        self.assertIn("M1", restored.live.history_cache)

    def minute_timestamp_setup(self):
        """A genuine detected setup isolates freshness from no-signal WAITs."""
        rows = sample_market_data(timeframe="M1")["EURUSD"]
        features = calculate_features(rows)
        for index in range(len(rows)-1, 200, -1):
            candidate = _candidate_at(rows, features, index)
            if candidate and not candidate.get("conflict") and _plan(rows, features, index, candidate, SPECS["EURUSD"]):
                selected = rows[:index+1]
                offset = BASE-selected[-1].timestamp
                self.workspace.data["EURUSD"] = [Candle(**{**bar.to_dict(), "timestamp": bar.timestamp+offset}) for bar in selected]
                self.workspace.preferences["indicator_filters"] = {"ema50_100": False, "macd": False, "volume": False}
                return selected[-1].close, candidate["direction"]
        self.fail("Expected a real setup in the deterministic sample fixture.")

    def test_minute_granular_stream_timestamp_is_accepted_without_rewriting(self):
        price, direction = self.minute_timestamp_setup()
        self.tick(BASE+60, price, now=BASE+110)
        context = self.live.context()["EURUSD"]
        self.assertEqual(context["quote"]["timestamp"], BASE+60)
        self.assertEqual(context["quote"]["received_at"], BASE+110)
        self.assertEqual(context["max_quote_age_seconds"], 90)
        self.assertFalse(context["feed_error"])
        self.assertEqual(context["blockers"], [])
        self.assertEqual(self.workspace.opportunities()["opportunities"]["EURUSD"]["action"], direction)
        # A fresh HTTP/socket receipt never rehabilitates an old provider time.
        previous = deepcopy(self.live.quotes["EURUSD"])
        self.tick(BASE+61, price, now=BASE+152)
        self.assertEqual(self.live.quotes["EURUSD"], previous)

    def test_silent_stream_blocks_setup_before_provider_timestamp_becomes_stale(self):
        price, direction = self.minute_timestamp_setup()
        self.tick(BASE+60, price, now=BASE+110)
        self.assertEqual(self.workspace.opportunities()["opportunities"]["EURUSD"]["action"], direction)
        self.clock[0] = BASE+121  # Provider age 61s; receipt silence 11s.
        context = self.live.context()["EURUSD"]
        self.assertLess(self.clock[0]-context["quote"]["timestamp"], context["max_quote_age_seconds"])
        self.assertTrue(context["feed_error"])
        self.assertTrue(any("stream update" in item for item in context["blockers"]))
        result = self.workspace.opportunities()["opportunities"]["EURUSD"]
        self.assertEqual(result["action"], "WAIT")
        self.assertTrue(any("stream update" in item for item in result["blockers"]))
        self.assertFalse(any("quote is stale" in item for item in result["blockers"]))


if __name__ == "__main__":
    unittest.main()
