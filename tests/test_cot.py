from dataclasses import replace
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from trading_agent.cot import COT, DATASETS, DISAGG, MARKETS, SCHEDULE, TFF, parse_row
from trading_agent.replay import replay
from trading_agent.server import load_environment
from trading_agent.service import Workspace
from trading_agent.storage import Store
from test_engine import bars, entry_once


def utc(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp()


def row(market, day, long, short, oi=1000):
    family, code = MARKETS[market]
    columns = TFF if family == "TFF" else DISAGG
    result = {"id": f"{date.fromisoformat(day):%y%m%d}{code}F",
              "cftc_contract_market_code": code, "report_date_as_yyyy_mm_dd": day,
              "futonly_or_combined": "FutOnly", "open_interest_all": str(oi)}
    for index, (long_key, short_key) in enumerate(columns.values()):
        result[long_key], result[short_key] = (str(long), str(short)) if index == 0 else ("100", "125")
    return result


class COTTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        env = patch.dict(os.environ, {"COT_ENABLED": "0", "COT_CONFLICT": "observe",
                                      "COT_UNAVAILABLE": "observe", "COT_STRATEGY_CONFLICTS": "{}",
                                      "COT_WINDOW_REPORTS": "52", "COT_STALE_DAYS": "10"})
        env.start()
        self.addCleanup(env.stop)
        self.cot = COT(Store(self.root / "cot.sqlite3"), enabled=True)

    def add(self, market, day, long, short, published, *, oi=1000):
        stamp = utc(published)
        self.cot.ingest(MARKETS[market][0], [row(market, day, long, short, oi)],
                        observed_at=stamp + 1, publication_at=stamp)

    def test_euro_historical_fixture_and_category_math(self):
        self.add("EUR", "2026-11-17", 116493, 193080, "2026-11-20T20:30", oi=866032)
        self.add("EUR", "2026-11-24", 125272, 181495, "2026-11-30T20:30", oi=926089)
        result = self.cot.context("EUR/USD", "BUY", utc("2026-11-30T20:30"))
        self.assertEqual((result["net"], result["change_net"]), (-56223, 20364))
        self.assertEqual((result["change_long"], result["change_short"], result["open_interest_change"]),
                         (8779, -11585, 60057))
        self.assertAlmostEqual(result["net_pct_oi"], -6.07101477)
        self.assertEqual(result["categories"]["Asset Managers"]["net"], -25)
        self.assertEqual(result["momentum"], "Weakening bearish exposure")
        self.assertEqual(result["classification"], "BEARISH POSITIONING")
        self.assertEqual(result["agreement"], "SUPPORTS")

    def test_gold_fields_and_report_type_validation(self):
        raw = row("XAU", "2026-11-24", 122882, 21471, 373563)
        market, day, parsed = parse_row("Disaggregated", raw)
        self.assertEqual((market, day), ("XAU", "2026-11-24"))
        self.assertIn("72hh-3qpy", parsed["source"])
        self.assertEqual(parsed["categories"]["Managed Money"], [122882, 21471])
        with self.assertRaises(ValueError):
            parse_row("TFF", raw)
        with self.assertRaises(ValueError):
            parse_row("Disaggregated", {**raw, "futonly_or_combined": "Combined"})
        self.add("XAU", "2026-11-24", 122882, 21471, "2026-11-30T20:30", oi=373563)
        self.assertEqual(self.cot.context("XAUUSD", as_of=utc("2026-12-01"))["category"], "Managed Money")

    def test_inverse_pair_and_policies(self):
        self.add("JPY", "2026-06-09", 220, 140, "2026-06-12T19:30")
        self.add("JPY", "2026-06-16", 260, 140, "2026-06-22T19:30")
        now = utc("2026-06-22T20:00")
        opposed = self.cot.context("USDJPY", "BUY", now)
        self.assertEqual(opposed["agreement"], "DISAGREEMENT")
        self.assertEqual(opposed["pair_positioning"], "BEARISH")
        self.assertEqual(opposed["pair_net_change"], -40)
        self.assertEqual(self.cot.context("USD/JPY", "SELL", now)["agreement"], "SUPPORTS")
        self.assertFalse(self.cot.blocks(opposed))
        self.cot.strategy_policies = {"range_breakout": "block"}
        self.assertTrue(self.cot.blocks(opposed, "range_breakout"))
        self.assertFalse(self.cot.blocks(self.cot.context("USDJPY", "WAIT", now), "range_breakout"))
        self.cot.unavailable = "block"
        self.assertFalse(self.cot.blocks(self.cot.context("EURGBP", "BUY", now)))
        self.assertTrue(self.cot.blocks(self.cot.context("EURUSD", "BUY", now)))

    def test_missing_stale_and_tentative_schedule(self):
        self.assertEqual(self.cot.context("EURUSD")["freshness"], "MISSING")
        self.add("EUR", "2026-06-16", 220, 140, "2026-06-22T19:30")
        self.assertEqual(self.cot.context("EURUSD", as_of=utc("2026-07-01"))["freshness"], "STALE")
        self.cot.store.put("cot_release_dates", ["2026-06-22", "2026-06-26"])
        self.assertEqual(self.cot.context("EURUSD", as_of=utc("2026-06-27"))["freshness"], "STALE")
        self.assertEqual(self.cot.context("EURUSD", as_of=utc("2026-06-23"))["freshness"], "VALID")

    def test_publication_time_duplicates_and_corrections(self):
        report = row("EUR", "2026-06-16", 220, 140)
        published = utc("2026-06-22T19:30")
        self.cot.ingest("TFF", [report, report], observed_at=published, publication_at=published)
        self.cot.ingest("TFF", [report], observed_at=published + 60)
        changed = row("EUR", "2026-06-16", 240, 140)
        self.cot.ingest("TFF", [changed], observed_at=published + 120)
        history = self.cot.snapshot(historical=True)
        self.assertEqual(history.context("EURUSD", as_of=published - 1)["freshness"], "MISSING")
        self.assertEqual(history.context("EURUSD", as_of=published)["publication_at"], published)
        self.assertEqual(history.context("EURUSD", as_of=published + 119)["net"], 80)
        corrected = history.context("EURUSD", as_of=published + 120)
        self.assertEqual(corrected["net"], 100)
        self.assertIsNone(corrected["publication_at"])
        with self.cot.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM cot_reports").fetchone()[0], 2)
        with self.assertRaises(ValueError):
            self.cot.ingest("TFF", [report, changed], observed_at=published + 180)

    def test_percentiles_use_window_and_only_visible_reports(self):
        for day, long in [(3, 201), (10, 220), (17, 220), (24, 210), (31, 290)]:
            self.add("EUR", f"2026-03-{day:02}", long, 140,
                     f"2026-04-{min(day, 30):02}T19:30")
        self.cot.window = 4
        result = self.cot.context("EURUSD", as_of=utc("2026-04-25"))
        self.assertEqual(result["percentile"], 37.5)
        self.assertEqual(result["sample_count"], 4)
        self.assertEqual(result["history"][-1]["position_date"], "2026-03-24")

    def test_updater_routes_both_families_and_persists_schedule_and_validators(self):
        day = "2025-12-23"
        expected = '<h2>2025 Release Schedule</h2><table><tr><th>December</th><td>29*</td></tr></table>'

        def transport(url, validators):
            if validators:
                return None, validators
            if url == SCHEDULE:
                return expected.encode(), {"If-None-Match": "schedule"}
            market = "EUR" if DATASETS["TFF"] in url else "XAU"
            return json.dumps([row(market, day, 200, 100)]).encode(), {"If-None-Match": "rows"}

        self.cot.transport = transport
        with patch("trading_agent.cot.datetime", wraps=datetime) as simulated:
            simulated.now.return_value = datetime(2025, 12, 30, tzinfo=timezone.utc)
            with patch("trading_agent.cot.time.time", return_value=utc("2025-12-30")):
                self.assertTrue(self.cot.refresh(since=date(2025, 12, 1)))
                self.assertTrue(self.cot.refresh(since=date(2025, 12, 1)))
        self.assertEqual(self.cot.store.get("cot_release_dates"), ["2025-12-29"])
        with self.cot.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM cot_reports").fetchone()[0], 2)

    def test_replay_waits_for_publication_and_only_vetoes_candidates(self):
        candles = bars()
        entry = candles[201].timestamp
        self.add("EUR", "2026-07-28", 240, 140, "2026-07-31T19:30")
        future = row("EUR", "2026-08-03", 100, 240)
        self.cot.ingest("TFF", [future], observed_at=entry + 900, publication_at=entry + 900)
        self.cot.policy = "block"
        with patch("trading_agent.replay.signal_at", side_effect=entry_once):
            regular = replay({"EURUSD": candles})
            layered = replay({"EURUSD": candles}, entry_start=entry,
                             cot_history=self.cot.snapshot(historical=True), cot_block=self.cot.blocks)
        self.assertEqual(layered["metrics"], regular["metrics"])
        self.assertEqual(len(layered["signals"]), 1)
        self.assertEqual(layered["signals"][0]["cot"]["net"], 100)
        with patch("trading_agent.replay.signal_at", side_effect=entry_once):
            later = [replace(bar, timestamp=bar.timestamp + 900) for bar in candles]
            filtered = replay({"EURUSD": later}, cot_history=self.cot.snapshot(historical=True),
                              cot_block=self.cot.blocks)
        self.assertEqual(filtered["signals"][0]["cot"]["agreement"], "DISAGREEMENT")
        self.assertEqual(filtered["metrics"]["trade_count"], 0)

    def test_workspace_comparison_uses_same_holdout_and_costs(self):
        ws = Workspace(self.root / "comparison")
        ws.cot = self.cot
        self.cot.policy = "block"
        self.add("EUR", "2026-07-21", 240, 140, "2026-07-24T19:30")
        self.add("EUR", "2026-07-28", 190, 140, "2026-07-31T19:30")
        candles = bars()
        ws.data = {"EURUSD": candles}
        ws.data_source = "ARCHIVED HISTORY"
        cutoff = datetime.fromtimestamp(candles[201].timestamp, timezone.utc).isoformat()
        with patch("trading_agent.replay.signal_at", side_effect=entry_once):
            result = ws.run_replay({}, cot_test_start=cutoff)
        comparison = result["cot_comparison"]
        self.assertEqual(comparison["baseline"]["trade_count"], 1)
        self.assertEqual(comparison["with_cot"]["trade_count"], 0)
        self.assertEqual(comparison["candidate_coverage"]["VALID"], 1)
        self.assertIn("total_costs", comparison["baseline"])
        self.assertIn("net_profit", comparison["baseline"])

    def test_workspace_disabled_compatibility_and_observe_integration(self):
        ws = Workspace(self.root / "workspace")
        plain = ws.opportunities()
        self.assertTrue(all("cot" not in item for item in plain["opportunities"].values()))
        with ws.store.connect() as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='cot_reports'").fetchone())
        ws.cot = COT(ws.store, enabled=True)
        layered = ws.opportunities()
        for symbol, item in layered["opportunities"].items():
            self.assertEqual(item["action"], plain["opportunities"][symbol]["action"])
            self.assertEqual(item["cot"]["freshness"], "MISSING")

    def test_server_env_file_enables_cot(self):
        config = self.root / ".env"
        config.write_text('COT_ENABLED=1\nCOT_WINDOW_REPORTS=26\n', encoding="utf-8")
        os.environ.pop("COT_ENABLED", None)
        os.environ.pop("COT_WINDOW_REPORTS", None)
        load_environment(config)
        ws = Workspace(self.root / "enabled")
        self.assertTrue(ws.cot.enabled)
        self.assertEqual(ws.cot.window, 26)
