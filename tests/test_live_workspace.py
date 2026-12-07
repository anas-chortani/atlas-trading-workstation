"""Offline integration checks for independent-feed state and freshness.

These fixtures use temporary SQLite workspaces, fake credentials and fake
provider responses. No monitor thread, external request or broker is started.
"""
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from trading_agent.core import Candle, SPECS
from trading_agent.live_data import ProviderError, RateLimitError, RequestBudget
from trading_agent.service import Workspace

NOW = int(time.time())
KEY = "workspace-offline-key-fixture"


class FakeSecretStore:
    keys = {}
    storage_mode = "session-only"

    def __init__(self, directory):
        self.identifier = str(directory)

    def save(self, key):
        self.keys[self.identifier] = key
        return False

    def load(self):
        return self.keys.get(self.identifier)

    def clear(self):
        self.keys.pop(self.identifier, None)


class FakeClient:
    history_calls = []
    quote_calls = []
    fail_history = False
    fail_quote = False
    history_gate = None

    def __init__(self, key):
        self.key = key

    def fetch_history(self, symbol, count=500):
        type(self).history_calls.append((symbol, self.key))
        if type(self).history_gate is not None:
            started, release = type(self).history_gate
            type(self).history_gate = None
            started.set()
            if not release.wait(3):
                raise ProviderError("Offline fixture timed out.")
        if type(self).fail_history:
            raise ProviderError("The provider did not accept this API key.", code="authentication")
        rows = []
        base = 145.0 if symbol.endswith("JPY") else 1.1
        pip = SPECS[symbol]["pip_size"]
        end_open = NOW // 900 * 900 - 900
        for i in range(250):
            close = base + (i % 17 - 8) * pip * .2
            rows.append(Candle(end_open - (249 - i) * 900, close, close + pip, close - pip, close, 1.0))
        return {"candles": rows, "meta": {"provider": "Twelve Data", "price_basis": "provider aggregate",
                "received_at": NOW, "last_bar_close": end_open + 900,
                "interval": "15min", "spread_is_modelled": True}}

    def fetch_quote(self, symbol):
        type(self).quote_calls.append((symbol, self.key))
        if type(self).fail_quote:
            raise RateLimitError("Provider allowance exhausted.", retry_after=123)
        return {"symbol": symbol, "price": 145.0 if symbol.endswith("JPY") else 1.1,
                "timestamp": NOW - 30, "received_at": NOW, "provider": "Twelve Data",
                "bid": None, "ask": None, "market_open": True, "timestamp_kind": "last_minute_candle"}


class LiveWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="atlas-live-fixture-")
        self.addCleanup(self.directory.cleanup)
        FakeSecretStore.keys = {}
        FakeClient.history_calls = []
        FakeClient.quote_calls = []
        FakeClient.fail_history = False
        FakeClient.fail_quote = False
        FakeClient.history_gate = None
        self.environment = patch.dict(os.environ, {"TWELVE_DATA_API_KEY": "", "ASSISTANT_PROVIDER": "local"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.secret_patch = patch("trading_agent.live_workspace.SecretStore", FakeSecretStore)
        self.secret_patch.start()
        self.addCleanup(self.secret_patch.stop)
        self.client_patch = patch("trading_agent.live_workspace.TwelveDataClient", FakeClient)
        self.client_patch.start()
        self.addCleanup(self.client_patch.stop)
        self.workspace = Workspace(self.directory.name)
        self.live = self.workspace.live
        self.live.budget = RequestBudget(clock=lambda: NOW)

    def configure(self, watchlist=None, **extra):
        payload = {"api_key": KEY, "watchlist": watchlist or ["EURUSD"], **extra}
        self.live.configure(payload)

    def test_without_key_all_opportunities_are_wait_and_setup_is_visible(self):
        state = self.workspace.state()
        self.assertEqual(state["provider"]["status"], "needs_key")
        self.assertFalse(state["provider"]["configured"])
        self.assertIsNone(state["opportunity_analysis"]["best_symbol"])
        for opportunity in state["opportunity_analysis"]["opportunities"].values():
            self.assertEqual(opportunity["action"], "WAIT")
            self.assertTrue(opportunity["hypothetical"])
        self.assertFalse(state["execution_enabled"])
        self.assertEqual(FakeClient.history_calls, [])

    def test_configure_reserves_all_requests_and_never_exposes_key(self):
        self.configure(["EURUSD", "GBPUSD", "USDJPY"])
        self.assertEqual(self.workspace.data_source, "INDEPENDENT FOREX FEED")
        self.assertEqual(set(self.workspace.data), {"EURUSD", "GBPUSD", "USDJPY"})
        self.assertEqual(len(FakeClient.history_calls), 3)
        self.assertEqual(len(FakeClient.quote_calls), 3)
        self.assertEqual(self.workspace.store.get("provider_budget")["count"], 6)
        state = self.workspace.state()
        self.assertTrue(state["provider"]["configured"])
        self.assertEqual(state["provider"]["status"], "connected")
        self.assertNotIn(KEY, json.dumps(state, allow_nan=False))
        self.assertNotIn(KEY, json.dumps(self.workspace.store.events(1000)))
        self.assertIsNone(state["market_context"]["EURUSD"]["quote"]["bid"])

    @patch("trading_agent.live_workspace.time.time",new=lambda:NOW)
    def test_repeated_refresh_uses_short_cache_without_spending_credits(self):
        self.configure()
        calls = (len(FakeClient.history_calls), len(FakeClient.quote_calls))
        credits = self.live.budget.snapshot()["count"]
        self.live.refresh(all_quotes=True)
        self.assertEqual((len(FakeClient.history_calls), len(FakeClient.quote_calls)), calls)
        self.assertEqual(self.live.budget.snapshot()["count"], credits)

    def test_changed_credentials_get_uncached_validation_even_with_recent_history(self):
        self.configure()
        old_data = deepcopy(self.workspace.data)
        FakeClient.fail_history = True
        with self.assertRaises(ValueError):
            self.live.configure({"api_key": "different-offline-fixture-key", "watchlist": ["EURUSD"]})
        self.assertEqual(len(FakeClient.history_calls), 2)
        self.assertEqual(FakeClient.history_calls[-1][1], "different-offline-fixture-key")
        self.assertEqual(self.workspace.data, old_data)
        self.assertEqual(self.live.status()["status"], "error")

    def test_provider_failure_does_not_partially_replace_dataset(self):
        original = deepcopy(self.workspace.data)
        FakeClient.fail_quote = True
        with self.assertRaisesRegex(ValueError, "allowance"):
            self.configure()
        self.assertEqual(self.workspace.data, original)
        self.assertEqual(self.workspace.data_source, "SYNTHETIC DEMO")
        self.assertEqual(self.live.metadata, {})
        self.assertEqual(self.live.quotes, {})
        self.assertEqual(self.workspace.store.get("provider_budget")["count"], 2)
        self.assertGreaterEqual(self.live._retry_after, NOW + 120)
        self.assertTrue(all(o["action"] == "WAIT" for o in self.workspace.opportunities()["opportunities"].values()))

    def test_daily_budget_blocks_network_before_request_and_preserves_history(self):
        self.live.secrets.save(KEY)
        state = {"day": datetime.fromtimestamp(NOW, timezone.utc).date().isoformat(), "count": 780,
                 "minute": NOW // 60, "countminute": 0}
        self.live.budget = RequestBudget(state, clock=lambda: NOW)
        self.workspace.store.put("provider_budget", state)
        original = deepcopy(self.workspace.data)
        with self.assertRaisesRegex(ValueError, "daily"):
            self.live.refresh()
        self.assertEqual(FakeClient.history_calls, [])
        self.assertEqual(FakeClient.quote_calls, [])
        self.assertEqual(self.workspace.data, original)
        self.assertEqual(self.workspace.store.get("provider_budget")["count"], 780)

    def test_failed_refresh_suppresses_new_entries_even_when_old_quotes_are_recent(self):
        self.configure()
        self.live.last_error = "A later refresh failed."
        contexts = self.live.context()
        self.assertTrue(any("refresh failed" in text for text in contexts["EURUSD"]["blockers"]))
        result = self.workspace.opportunities()["opportunities"]["EURUSD"]
        self.assertEqual(result["action"], "WAIT")
        self.assertTrue(any("refresh failed" in text for text in result["blockers"]))

    def test_stale_quote_cannot_become_live_by_recent_receipt_time(self):
        self.configure()
        self.live.quotes["EURUSD"]["timestamp"] = NOW - 1000
        self.live.quotes["EURUSD"]["received_at"] = NOW
        result = self.workspace.opportunities()["opportunities"]["EURUSD"]
        self.assertEqual(result["action"], "WAIT")
        self.assertTrue(any("quote is stale" in text for text in result["blockers"]))

    def test_watchlist_change_filters_old_data_quotes_and_metadata(self):
        self.configure(["EURUSD", "GBPUSD"])
        self.live.configure({"watchlist": ["USDJPY"]})
        self.assertEqual(set(self.workspace.data), {"USDJPY"})
        self.assertEqual(set(self.live.metadata), {"USDJPY"})
        self.assertEqual(set(self.live.quotes), {"USDJPY"})
        self.assertEqual(self.live.active_symbol, "USDJPY")
        saved = self.workspace.store.get("dataset")
        self.assertEqual(set(saved["data"]), {"USDJPY"})
        self.assertEqual(self.live.budget.snapshot()["count"], 6)

    def test_disconnect_waits_for_inflight_work_then_cannot_reenable_live(self):
        self.live.secrets.save(KEY)
        self.live.config["watchlist"] = ["EURUSD"]
        started, release = threading.Event(), threading.Event()
        FakeClient.history_gate = (started, release)
        refresh_errors = []

        def refresh():
            try:
                self.live.refresh(all_quotes=True)
            except Exception as exc:
                refresh_errors.append(exc)

        refresh_thread = threading.Thread(target=refresh)
        refresh_thread.start()
        self.assertTrue(started.wait(2))
        disconnected = threading.Event()

        def disconnect():
            self.live.disconnect()
            disconnected.set()

        disconnect_thread = threading.Thread(target=disconnect)
        disconnect_thread.start()
        self.assertFalse(disconnected.wait(.05))
        release.set()
        refresh_thread.join(timeout=3)
        disconnect_thread.join(timeout=3)
        self.assertFalse(refresh_thread.is_alive())
        self.assertFalse(disconnect_thread.is_alive())
        self.assertTrue(disconnected.is_set())
        self.assertFalse(self.live.status()["configured"])
        self.assertNotEqual(self.workspace.data_source, "INDEPENDENT FOREX FEED")
        self.assertEqual(self.live.quotes, {})
        self.assertEqual(self.live.metadata, {})
        self.assertEqual(self.workspace.store.get("provider_metadata"), {})
        self.assertTrue(all(o["action"] == "WAIT" for o in self.workspace.opportunities()["opportunities"].values()))

    def test_sample_mode_pauses_provider_before_switch_and_never_fakes_live(self):
        self.configure()
        self.workspace.load_sample()
        self.assertEqual(self.workspace.data_source, "SYNTHETIC DEMO")
        self.assertFalse(self.live.config["refresh_enabled"])
        self.assertFalse(self.workspace.store.get("provider_config")["refresh_enabled"])
        self.assertTrue(all(o["action"] == "WAIT" for o in self.workspace.opportunities()["opportunities"].values()))

    def test_background_refresh_rechecks_pause_without_network_or_credit_usage(self):
        self.live.secrets.save(KEY)
        self.live.config["watchlist"] = ["EURUSD"]
        self.live.config["refresh_enabled"] = False
        original = deepcopy(self.workspace.data)
        result = self.live.refresh(background=True)
        self.assertIsNone(result)
        self.assertEqual(FakeClient.history_calls, [])
        self.assertEqual(FakeClient.quote_calls, [])
        self.assertEqual(self.live.budget.snapshot()["count"], 0)
        self.assertEqual(self.workspace.data, original)
        self.assertEqual(self.workspace.data_source, "SYNTHETIC DEMO")
        # A later explicit user refresh is still a deliberate source switch;
        # only a monitor with an obsolete pre-pause decision must be suppressed.
        self.live.refresh()
        self.assertEqual(self.workspace.data_source, "INDEPENDENT FOREX FEED")
        self.assertEqual(self.live.budget.snapshot()["count"], 2)

    def test_no_key_refresh_and_duplicate_plan_cannot_create_execution(self):
        with self.assertRaisesRegex(ValueError, "Connect"):
            self.live.refresh()
        with self.assertRaisesRegex(ValueError, "no valid current entry"):
            self.live.track("EURUSD", {"action": "WAIT"})
        self.assertEqual(self.live.plans, [])
        self.assertFalse(self.workspace.state()["execution_enabled"])

    def test_overdue_plan_expires_without_a_quote_or_connected_feed(self):
        self.live.plans = [{"id": "fixture-plan", "symbol": "EURUSD", "side": "BUY", "entry": 1.1,
                            "stop_loss": 1.09, "take_profit": 1.12, "created_at": NOW - 3600,
                            "review_at": NOW - 60, "status": "WATCHING"}]
        self.live.quotes = {}
        state = self.workspace.state()
        self.assertEqual(state["plans"][0]["status"], "EXPIRED")
        self.assertEqual(self.workspace.store.get("tracked_plans")[0]["status"], "EXPIRED")


if __name__ == "__main__":
    unittest.main()
