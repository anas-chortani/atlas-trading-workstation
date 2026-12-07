"""Workspace persistence and loopback HTTP contract tests, without network feeds."""
from __future__ import annotations

from copy import deepcopy
import csv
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
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from trading_agent.service import Workspace
from trading_agent.server import make_handler


def as_csv(bars):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["timestamp", "open", "high", "low", "close", "spread_pips"])
    for bar in bars:
        writer.writerow([datetime.fromtimestamp(bar.timestamp, timezone.utc).isoformat(),
                         bar.open, bar.high, bar.low, bar.close, bar.spread_pips])
    return stream.getvalue()


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="forex-workspace-test-")
        self.workspace = Workspace(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def restart(self):
        return Workspace(self.directory.name)

    def test_initial_state_is_labelled_synthetic_without_execution(self):
        state = self.workspace.state()
        self.assertEqual(state["data_source"], "SYNTHETIC DEMO")
        self.assertFalse(state["execution_enabled"])
        self.assertIsNone(state["account"])
        self.assertGreaterEqual(len(state["symbols"]), 3)
        self.assertEqual(len(state["capabilities"]), 11)
        for symbol in state["symbols"]:
            self.assertGreaterEqual(symbol["bars"], 201)
            self.assertIn(symbol["symbol"], state["scans"])
        self.assertEqual(state["news"]["coverage"], "unknown")
        self.assertTrue(any(word in state["source_detail"].lower() for word in ("synthetic", "artificial")))

    def test_replay_metrics_results_and_settings_survive_restart(self):
        result = self.workspace.run_replay({"initial_balance": 12000, "reward_risk": 1.8})
        metrics = result["metrics"]
        self.assertEqual(metrics["initial_balance"], 12000)
        self.assertEqual(metrics["total_trades"], len(result["trades"]))
        self.assertAlmostEqual(metrics["final_equity"] - metrics["initial_balance"], metrics["net_profit"], places=2)
        self.assertEqual(result["data_source"], "SYNTHETIC DEMO")
        self.assertGreater(len(result["equity_curve"]), 201)
        restored = self.restart()
        self.assertEqual(restored.last_replay, result)
        self.assertEqual(restored.settings["initial_balance"], 12000)
        self.assertEqual(restored.settings["reward_risk"], 1.8)
        self.assertTrue(any(e["kind"] == "replay" for e in restored.store.events(10000)))

    def test_invalid_replay_inputs_preserve_last_good_result_and_settings(self):
        result = self.workspace.run_replay({})
        settings = deepcopy(self.workspace.settings)
        for invalid in ({"risk_per_trade": .5}, {"risk_per_trade": True},
                        {"initial_balance": float("nan")}, {"risk_per_trade": "0.01"},
                        {"max_positions": 1.5}, {"unrecognized": 1},
                        {"max_portfolio_risk": .0001}, {"slippage_pips": -1}):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    self.workspace.run_replay(invalid)
                self.assertEqual(self.workspace.settings, settings)
                self.assertEqual(self.workspace.last_replay, result)
        self.assertEqual(self.restart().last_replay, result)

    def test_csv_replaces_synthetic_data_and_invalidates_prior_replay(self):
        bars = list(self.workspace.data["EURUSD"][:230])
        gbp_bars = list(self.workspace.data["GBPUSD"][:230])
        self.workspace.run_replay({})
        self.workspace.import_csv({"symbol": "EURUSD", "csv": as_csv(bars)})
        self.assertEqual(set(self.workspace.data), {"EURUSD"})
        self.assertEqual(self.workspace.data_source, "CSV IMPORT")
        self.assertIsNone(self.workspace.last_replay)
        self.assertIsNone(self.workspace.account)
        self.workspace.import_csv({"symbol": "GBPUSD", "csv": as_csv(gbp_bars)})
        self.assertEqual(set(self.workspace.data), {"EURUSD", "GBPUSD"})
        restored = self.restart()
        self.assertEqual(restored.data["EURUSD"], bars)
        self.assertEqual(restored.data_source, "CSV IMPORT")
        self.assertIsNone(restored.last_replay)
        restored.load_sample()
        self.assertEqual(restored.data_source, "SYNTHETIC DEMO")
        self.assertGreaterEqual(len(restored.data), 3)

    def test_invalid_csv_does_not_replace_existing_dataset(self):
        original = deepcopy(self.workspace.data)
        original_source = self.workspace.data_source
        with self.assertRaises(ValueError):
            self.workspace.import_csv({"symbol": "EURUSD", "csv": "timestamp,open,high,low,close\ninvalid,1,1,1,1"})
        self.assertEqual(self.workspace.data, original)
        self.assertEqual(self.workspace.data_source, original_source)

    def test_alert_trigger_is_deduplicated_across_scans_and_restart(self):
        price = self.workspace.scans["EURUSD"]["price"]
        self.workspace.add_alert({"symbol": "EURUSD", "price": price * .99, "direction": "above"})
        self.workspace.run_scan()
        self.workspace.run_scan()
        triggered = [e for e in self.workspace.store.events(10000) if e["kind"] == "alert_triggered"]
        self.assertEqual(len(triggered), 1)
        restored = self.restart()
        restored.run_scan()
        triggered_after = [e for e in restored.store.events(10000) if e["kind"] == "alert_triggered"]
        self.assertEqual(len(triggered_after), 1)
        self.assertTrue(restored.alerts[0]["triggered"])

    def test_halt_survives_restart_and_blocks_replay_but_allows_scan(self):
        self.workspace.halt(True)
        restored = self.restart()
        self.assertTrue(restored.kill_switch)
        with self.assertRaisesRegex(ValueError, "halt"):
            restored.run_replay({})
        self.assertTrue(restored.run_scan())
        restored.halt(False)
        self.assertFalse(self.restart().kill_switch)
        self.assertIsInstance(restored.run_replay({})["metrics"], dict)

    def test_manual_calendar_uses_exact_windows_and_only_high_impact(self):
        timestamp = self.workspace.data["EURUSD"][250].timestamp
        stamp = datetime.fromtimestamp(timestamp, timezone.utc).isoformat()
        self.workspace.add_event({"title": "Manual CPI fixture", "scheduled_at": stamp,
                                  "currencies": ["USD"], "impact": "HIGH",
                                  "minutes_before": 5, "minutes_after": 7})
        self.workspace.add_event({"title": "Low-impact fixture", "scheduled_at": stamp,
                                  "currencies": ["EUR"], "impact": "LOW",
                                  "minutes_before": 60, "minutes_after": 60})
        # Test the real persistence/normalization-to-replay boundary without
        # making the assertion depend on whether this candle has a crossover.
        with patch("trading_agent.service.replay", return_value={"metrics": {}, "trades": []}) as engine:
            self.workspace.run_replay({})
        windows = engine.call_args.args[1]["blackout_windows"]
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0]["start"], timestamp - 5 * 60)
        self.assertEqual(windows[0]["end"], timestamp + 7 * 60)
        self.assertEqual(windows[0]["currencies"], ["USD"])
        restored = self.restart()
        self.assertEqual(len(restored.events), 2)
        self.assertEqual(restored.calendar_state()["coverage"], "manual")

    def test_local_assistant_uses_tools_without_provider_or_order_execution(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "OPENAI_MODEL": ""}):
            response = self.workspace.chat("scan all forex pairs")
            self.assertEqual(response["provider"], "local")
            self.assertTrue(response["reply"])
            self.assertEqual(response["tool"], "opportunity_analysis")
            self.assertIn("WAIT", response["reply"])
            self.assertNotIn("Data & MT5", response["reply"])
            response = self.workspace.chat("place a buy trade order")
            self.assertEqual(response["tool"], "execution_boundary")
            self.assertFalse(self.workspace.state()["execution_enabled"])

    def test_invalid_calendar_batch_is_atomic_and_preserves_replay(self):
        result=self.workspace.run_replay({})
        valid={"title":"Fixture", "currency":"USD", "scheduled_at":"2026-11-06T13:30:00Z"}
        with self.assertRaises(ValueError):
            self.workspace.add_events([valid,{"title":"Missing timestamp"}])
        self.assertEqual(self.workspace.events,[])
        self.assertEqual(self.workspace.last_replay,result)
        restored=self.restart()
        self.assertEqual(restored.events,[])
        self.assertEqual(restored.last_replay,result)

    def test_calendar_change_invalidates_previous_replay_and_journal_is_queryable(self):
        self.workspace.run_replay({})
        self.workspace.add_event({"title":"Fixture", "currency":"USD", "scheduled_at":"2026-11-06T13:30:00Z"})
        self.assertIsNone(self.workspace.last_replay)
        self.assertIsNone(self.restart().last_replay)
        with patch.dict(os.environ,{"ASSISTANT_PROVIDER":"local"}):
            reply=self.workspace.chat("Show my recent journal")
        self.assertEqual(reply["tool"],"journal_snapshot")
        self.assertIn("Fixture",reply["reply"])


class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="forex-http-test-")
        cls.workspace = Workspace(cls.directory.name)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.workspace))
        cls.server.daemon_threads = True
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        cls.directory.cleanup()

    def request(self, method, path, payload=None, headers=None, raw=None):
        body = raw if raw is not None else json.dumps(payload or {}).encode() if method == "POST" else None
        request_headers = {"Content-Type": "application/json"} if method == "POST" else {}
        request_headers.update(headers or {})
        connection = HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request(method, path, body=body, headers=request_headers)
            response = connection.getresponse()
            data = response.read()
            decoded = json.loads(data) if "application/json" in response.getheader("Content-Type", "") else data
            return response.status, decoded, dict(response.getheaders())
        finally:
            connection.close()

    def test_health_state_and_static_page_are_served_with_headers(self):
        status, health, headers = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])
        self.assertFalse(health["execution_enabled"])
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        status, state, _ = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(state["data_source"], "SYNTHETIC DEMO")
        status, page, headers = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"<html", page.lower())
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])

    def test_foreign_host_and_origin_are_rejected(self):
        status, _, _ = self.request("GET", "/api/state", headers={"Host": "attacker.invalid"})
        self.assertEqual(status, 403)
        status, body, _ = self.request("POST", "/api/sample", headers={"Origin": "https://attacker.invalid"})
        self.assertEqual(status, 403)
        self.assertFalse(body["ok"])
        status, body, _ = self.request("POST", "/api/scan", headers={"Origin": f"http://127.0.0.1:{self.port}"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

    def test_bad_json_and_content_type_are_rejected(self):
        for raw in (b"{", b"[]", b'{"risk_per_trade": NaN}'):
            with self.subTest(raw=raw):
                status, body, _ = self.request("POST", "/api/replay", raw=raw)
                self.assertEqual(status, 400)
                self.assertFalse(body["ok"])
        status, _, _ = self.request("POST", "/api/scan", headers={"Content-Type": "text/plain"})
        self.assertEqual(status, 415)

    def test_no_broker_execution_or_filesystem_traversal_route(self):
        for path in ("/api/execute", "/api/order", "/api/buy"):
            with self.subTest(path=path):
                status, body, _ = self.request("POST", path)
                self.assertEqual(status, 404)
                self.assertIn("execution", body["error"].lower())
        status, _, _ = self.request("GET", "/../../.env")
        self.assertEqual(status, 404)

    def test_http_commands_return_updated_state_and_bad_risk_is_atomic(self):
        status, response, _ = self.request("POST", "/api/kill-switch", {"enabled": True})
        self.assertEqual(status, 200)
        self.assertTrue(response["state"]["kill_switch"])
        status, _, _ = self.request("POST", "/api/replay", {})
        self.assertEqual(status, 400)
        status, _, _ = self.request("POST", "/api/kill-switch", {"enabled": False})
        self.assertEqual(status, 200)
        before = deepcopy(self.workspace.settings)
        status, response, _ = self.request("POST", "/api/replay", {"risk_per_trade": 5})
        self.assertEqual(status, 400)
        self.assertFalse(response["ok"])
        self.assertEqual(self.workspace.settings, before)


if __name__ == "__main__":
    unittest.main()
