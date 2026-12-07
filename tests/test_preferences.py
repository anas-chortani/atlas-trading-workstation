"""Persistent chart preferences and isolated local HTTP contracts."""
from copy import deepcopy
import csv
from dataclasses import replace
from datetime import datetime, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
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

from trading_agent import assistant
from trading_agent.core import sample_market_data
from trading_agent.server import load_environment, make_handler
from trading_agent.service import Workspace
from trading_agent.timeframes import timeframe_seconds


def csv_text(bars):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["timestamp", "open", "high", "low", "close", "spread_pips", "volume", "volume_kind"])
    for bar in bars:
        writer.writerow([datetime.fromtimestamp(bar.timestamp, timezone.utc).isoformat(),
                         bar.open, bar.high, bar.low, bar.close, bar.spread_pips, bar.volume, bar.volume_kind])
    return stream.getvalue()


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="atlas-preferences-")
        self.addCleanup(self.directory.cleanup)
        self.environment = patch.dict(os.environ, {"TWELVE_DATA_API_KEY": ""})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.workspace = Workspace(self.directory.name)

    def test_practice_timeframe_switches_create_real_spacing_and_persist(self):
        previous = self.workspace.data["EURUSD"][-1].timestamp
        for timeframe in ("M1", "H1", "D1"):
            with self.subTest(timeframe=timeframe):
                self.workspace.set_preferences({"timeframe": timeframe})
                seconds = timeframe_seconds(timeframe)
                rows = self.workspace.data["EURUSD"]
                self.assertEqual(len(rows), 900)
                self.assertTrue(all(bar.timestamp % seconds == 0 for bar in rows))
                self.assertTrue(any(b.timestamp-a.timestamp == seconds for a, b in zip(rows, rows[1:])))
                self.assertEqual(self.workspace.scans["EURUSD"]["timeframe"], timeframe)
                restored = Workspace(self.directory.name)
                self.assertEqual(restored.dataset_timeframe, timeframe)
                self.assertEqual(restored.preferences["timeframe"], timeframe)
                self.assertEqual(restored.data, self.workspace.data)
                self.assertEqual(restored.store.get("dataset")["timeframe"], timeframe)
                self.assertIn(timeframe, restored.source_detail)
        self.assertNotEqual(self.workspace.data["EURUSD"][-1].timestamp, previous)

    def test_invalid_preferences_are_atomic_in_memory_and_on_disk(self):
        original = deepcopy(self.workspace.preferences)
        dataset = deepcopy(self.workspace.data)
        saved = self.workspace.store.get("preferences")
        generation = self.workspace.live._generation
        cases = [[], {"timeframe": "M2"}, {"timeframe": True}, {"quote_interval_seconds": True},
                 {"quote_interval_seconds": 1}, {"quote_interval_seconds": "60"},
                 {"quote_interval_seconds": float("nan")}, {"notifications_enabled": 1},
                 {"sound_enabled": "yes"}, {"stream_enabled": 0},
                 {"indicator_filters": []}, {"indicator_filters": {"macd": 1}},
                 {"indicator_filters": {"luken_v4": True}}, {"provider_plan": "paid"},
                 {"timeframe": "H1", "notifications_enabled": True, "indicator_filters": {"volume": "yes"}}]
        for payload in cases:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    self.workspace.set_preferences(payload)
                self.assertEqual(self.workspace.preferences, original)
                self.assertEqual(self.workspace.store.get("preferences"), saved)
                self.assertEqual(self.workspace.data, dataset)
                self.assertEqual(self.workspace.dataset_timeframe, "M15")
                self.assertEqual(self.workspace.live._generation, generation)

    def test_partial_filter_and_notification_updates_merge_and_persist(self):
        self.workspace.set_preferences({"notifications_enabled": True, "sound_enabled": True,
                                        "quote_interval_seconds": 300, "indicator_filters": {"volume": True}})
        expected = deepcopy(self.workspace.preferences)
        self.assertEqual(expected["indicator_filters"], {"ema50_100": True, "macd": True, "volume": True})
        restored = Workspace(self.directory.name)
        self.assertEqual(restored.preferences, expected)
        self.assertEqual(restored.live.status()["quote_interval_seconds"], 300)

    def test_stream_toggle_invalidates_callbacks_but_timeframe_change_preserves_generation(self):
        original = self.workspace.live._generation
        self.workspace.set_preferences({"stream_enabled": False})
        self.assertEqual(self.workspace.live._generation, original + 1)
        self.workspace.set_preferences({"stream_enabled": False})
        self.assertEqual(self.workspace.live._generation, original + 1)
        self.workspace.set_preferences({"timeframe": "H1"})
        self.assertEqual(self.workspace.live._generation, original + 1)
        self.workspace.set_preferences({"stream_enabled": True})
        self.assertEqual(self.workspace.live._generation, original + 2)
        self.workspace.set_preferences({"timeframe": "D1"})
        self.assertEqual(self.workspace.live._generation, original + 2)

    def test_import_uses_declared_interval_and_volume_and_rejects_mismatched_csv_atomically(self):
        rows = [replace(bar, volume=100, volume_kind="tick") for bar in sample_market_data(201, "M1")["EURUSD"]]
        self.workspace.import_csv({"symbol": "EURUSD", "timeframe": "M1", "csv": csv_text(rows)})
        self.assertEqual(self.workspace.dataset_timeframe, "M1")
        self.assertEqual(self.workspace.preferences["timeframe"], "M1")
        self.assertEqual(self.workspace.data["EURUSD"], rows)
        self.assertEqual(self.workspace.scans["EURUSD"]["indicators"]["relative_volume20"], 1)
        original = deepcopy(self.workspace.store.get("dataset"))
        with self.assertRaises(ValueError):
            self.workspace.import_csv({"symbol": "GBPUSD", "timeframe": "H1", "csv": csv_text(rows)})
        self.assertEqual(self.workspace.store.get("dataset"), original)
        self.assertEqual(self.workspace.dataset_timeframe, "M1")
        restored = Workspace(self.directory.name)
        self.assertEqual(restored.data["EURUSD"], rows)
        self.assertEqual(restored.dataset_timeframe, "M1")

    def test_imported_history_cannot_be_upsampled_or_mixed_with_another_interval(self):
        hourly = sample_market_data(201, "H1")
        self.workspace.import_csv({"symbol": "EURUSD", "timeframe": "H1", "csv": csv_text(hourly["EURUSD"])})
        minute = sample_market_data(201, "M1")
        self.workspace.import_csv({"symbol": "GBPUSD", "timeframe": "M1", "csv": csv_text(minute["GBPUSD"])})
        self.assertEqual(set(self.workspace.data), {"GBPUSD"})
        self.workspace.set_preferences({"timeframe": "H1"})
        self.assertTrue(all(bar.timestamp % 3600 == 0 for rows in self.workspace.data.values() for bar in rows))
        self.workspace.set_preferences({"timeframe": "M1"})
        self.assertEqual(self.workspace.data, {})
        self.assertEqual(self.workspace.scans, {})

    def test_load_sample_preserves_selected_timeframe_in_data_and_label(self):
        self.workspace.set_preferences({"timeframe": "H1"})
        self.workspace.load_sample()
        self.assertEqual(self.workspace.dataset_timeframe, "H1")
        self.assertIn("H1", self.workspace.source_detail)
        self.assertEqual(self.workspace.scans["EURUSD"]["timeframe"], "H1")

    def test_paid_assistant_environment_is_ignored_and_only_data_key_env_is_loaded(self):
        with patch.dict(os.environ, {"ASSISTANT_PROVIDER": "openai", "OPENAI_API_KEY": "offline-test-never-used",
                                     "OPENAI_BASE_URL": "https://invalid.example/", "OPENAI_MODEL": "paid-model"}):
            with patch("socket.create_connection", side_effect=AssertionError("No external request is permitted")):
                self.assertEqual(assistant.configuration()["provider"], "local")
                self.assertTrue(assistant.configuration()["free_only"])
                result = self.workspace.chat("explain the strategies")
                self.assertEqual(result["provider"], "local")
                state = self.workspace.state()
            self.assertNotIn("offline-test-never-used", json.dumps(state))
            self.assertTrue(state["provider"]["free_only"])
            with self.assertRaises(ValueError):
                self.workspace.set_preferences({"assistant_provider": "openai"})
        env_file = Path(self.directory.name) / "test.env"
        env_file.write_text("OPENAI_API_KEY=should-not-load\nASSISTANT_PROVIDER=openai\nTWELVE_DATA_API_KEY=offline-key\n", encoding="utf-8")
        with patch.dict(os.environ, {}, clear=True):
            load_environment(env_file)
            self.assertEqual(os.environ.get("TWELVE_DATA_API_KEY"), "offline-key")
            self.assertNotIn("OPENAI_API_KEY", os.environ)
            self.assertNotIn("ASSISTANT_PROVIDER", os.environ)

    def test_opportunity_history_retains_original_timeframe_after_switch_and_restart(self):
        now = int(time.time())
        signal = now // 60 * 60
        item = {"action": "BUY", "hypothetical": False, "timeframe": "M1", "last_bar_close": signal,
                "expires_at": signal + 120, "strategy": "fixture", "entry": {"low": 1.099, "high": 1.101},
                "stop_loss": 1.09, "take_profit": 1.12, "holding_time": {"max_minutes": 3}}
        added = self.workspace.observations.capture({"opportunities": {"EURUSD": item}},
                                                   {"EURUSD": {"source": "live", "quote": {"price": 1.1, "timestamp": now}}}, now=now)
        self.assertEqual(len(added), 1)
        original = self.workspace.observations.snapshot()["opportunities"][0]
        self.workspace.set_preferences({"timeframe": "D1"})
        self.workspace.load_sample()
        restored = Workspace(self.directory.name)
        observed = restored.observations.snapshot()["opportunities"][0]
        self.assertEqual(observed, original)
        self.assertEqual(observed["timeframe"], "M1")
        self.assertEqual(observed["stop_loss"], 1.09)
        self.assertEqual(restored.dataset_timeframe, "D1")


class PreferenceHTTPTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="atlas-preferences-http-")
        self.addCleanup(self.directory.cleanup)
        self.environment = patch.dict(os.environ, {"TWELVE_DATA_API_KEY": ""})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.workspace = Workspace(self.directory.name)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.workspace))
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def request(self, method, path, payload=None):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            connection.request(method, path, body=json.dumps(payload).encode() if payload is not None else None,
                               headers={"Content-Type": "application/json"} if payload is not None else {})
            response = connection.getresponse()
            body = response.read()
            content_type = response.getheader("Content-Type", "")
            return response.status, json.loads(body) if "application/json" in content_type else body, content_type
        finally:
            connection.close()

    def test_preferences_endpoint_changes_state_and_rejects_bad_update_without_mutation(self):
        status, body, _ = self.request("POST", "/api/preferences", {"timeframe": "H1", "notifications_enabled": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["state"]["timeframe"], "H1")
        self.assertTrue(body["state"]["preferences"]["notifications_enabled"])
        status, body, _ = self.request("POST", "/api/preferences", {"timeframe": "D1", "stream_enabled": "yes"})
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])
        self.assertEqual(self.workspace.dataset_timeframe, "H1")
        self.assertEqual(self.workspace.preferences["timeframe"], "H1")

    def test_opportunity_export_endpoint_returns_csv_and_preserves_active_data(self):
        original = deepcopy(self.workspace.store.get("dataset"))
        status, body, content_type = self.request("GET", "/api/opportunities/export")
        self.assertEqual(status, 200)
        self.assertIn("text/csv", content_type)
        reader = csv.DictReader(io.StringIO(body.decode("utf-8")))
        self.assertIn("timeframe", reader.fieldnames)
        self.assertIn("outcome_note", reader.fieldnames)
        self.assertEqual(list(reader), [])
        self.assertEqual(self.workspace.store.get("dataset"), original)


if __name__ == "__main__":
    unittest.main()
