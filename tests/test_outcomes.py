"""Isolated forward-observation journal checks; no market account is used."""
from copy import deepcopy
import csv
import io
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from trading_agent.core import Candle
from trading_agent.outcomes import OpportunityJournal
from trading_agent.storage import Store


class OpportunityJournalTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="atlas-outcomes-")
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "workspace.sqlite3"
        self.journal = OpportunityJournal(Store(self.path))
        self.boundary = 1785715200

    def setup(self, symbol="EURUSD", side="BUY", offset=0):
        now = self.boundary + offset
        item = {"symbol": symbol, "action": side, "hypothetical": False, "timeframe": "M1",
                "strategy": "range_breakout", "strategy_label": "Breakout",
                "last_bar_close": self.boundary, "expires_at": self.boundary + 120,
                "entry": {"low": 1.099, "high": 1.101, "price": 1.1},
                "stop_loss": 1.09 if side == "BUY" else 1.12,
                "take_profit": 1.12 if side == "BUY" else 1.09,
                "holding_time": {"min_minutes": 1, "max_minutes": 3},
                "quality_score": 84, "blockers": []}
        analysis = {"timeframe": "M1", "opportunities": {symbol: item}}
        context = {symbol: {"source": "live", "timeframe": "M1",
                            "quote": {"price": 1.1, "timestamp": now}}}
        return analysis, context, now

    def capture(self, symbol="EURUSD", side="BUY", offset=0):
        analysis, context, now = self.setup(symbol, side, offset)
        identifiers = self.journal.capture(analysis, context, now=now)
        self.assertEqual(len(identifiers), 1)
        return identifiers[0], now

    def record(self, identifier):
        return next(record for record in self.journal.snapshot()["opportunities"] if record["id"] == identifier)

    def bar(self, offset=0, *, high=1.101, low=1.099):
        return Candle(self.boundary + offset, 1.1, high, low, 1.1)

    def update(self, bars, *, symbol="EURUSD", quote=None, offset=120):
        return self.journal.update({"M1": {symbol: bars}}, {symbol: quote} if quote else {},
                                   now=self.boundary + offset)

    def test_capture_deduplicates_same_signal_and_freezes_original_levels_across_restart(self):
        analysis, context, now = self.setup()
        first = self.journal.capture(analysis, context, now=now)
        self.assertEqual(len(first), 1)
        analysis["opportunities"]["EURUSD"]["stop_loss"] = 1.08
        analysis["opportunities"]["EURUSD"]["take_profit"] = 1.14
        context["EURUSD"]["quote"]["price"] = 1.1005
        self.assertEqual(self.journal.capture(analysis, context, now=now + 1), [])
        saved = self.record(first[0])
        self.assertEqual(saved["entry"], 1.1)
        self.assertEqual(saved["stop_loss"], 1.09)
        self.assertEqual(saved["take_profit"], 1.12)
        self.journal = OpportunityJournal(Store(self.path))
        self.assertEqual(self.record(first[0]), saved)
        self.assertEqual(len(self.journal.snapshot()["events"]), 1)
        self.assertEqual(self.journal.capture(analysis, context, now=now + 2), [])

    def test_capture_rejects_practice_wait_missing_stale_future_or_outside_entry_quotes(self):
        cases = [lambda item, pair: item.update(action="WAIT"),
                 lambda item, pair: item.update(hypothetical=True),
                 lambda item, pair: pair.update(source="sample"),
                 lambda item, pair: pair.update(quote={}),
                 lambda item, pair: pair["quote"].update(timestamp=self.boundary - 361),
                 lambda item, pair: pair["quote"].update(timestamp=self.boundary + 6),
                 lambda item, pair: pair["quote"].update(price=1.13),
                 lambda item, pair: pair["quote"].update(price=float("nan"))]
        for alter in cases:
            with self.subTest(alter=alter):
                analysis, context, now = self.setup()
                alter(analysis["opportunities"]["EURUSD"], context["EURUSD"])
                self.assertEqual(self.journal.capture(analysis, context, now=now), [])
        self.assertEqual(self.journal.snapshot()["summary"]["total"], 0)

    def test_capture_rechecks_active_blockers_expiry_and_stream_freshness(self):
        cases = [lambda item, pair: item.update(blockers=["Feed error"]),
                 lambda item, pair: item.update(expires_at=self.boundary),
                 lambda item, pair: pair.update(feed_error="offline"),
                 lambda item, pair: pair.update(halted=True),
                 lambda item, pair: pair.update(market_open=False),
                 lambda item, pair: pair.update(max_quote_age_seconds=30,
                                                quote={"price": 1.1, "timestamp": self.boundary - 31})]
        for alter in cases:
            with self.subTest(alter=alter):
                analysis, context, now = self.setup()
                alter(analysis["opportunities"]["EURUSD"], context["EURUSD"])
                self.assertEqual(self.journal.capture(analysis, context, now=now), [])

    def test_success_and_failure_use_consecutive_full_postentry_bars_for_both_directions(self):
        cases = [("EURUSD", "BUY", 1.121, 1.099, "SUCCESS"),
                 ("GBPUSD", "BUY", 1.101, 1.089, "FAILURE"),
                 ("USDJPY", "SELL", 1.101, 1.089, "SUCCESS"),
                 ("AUDUSD", "SELL", 1.121, 1.099, "FAILURE")]
        for symbol, side, high, low, expected in cases:
            with self.subTest(symbol=symbol, side=side, outcome=expected):
                identifier, _ = self.capture(symbol=symbol, side=side)
                resolved = self.update([self.bar(), self.bar(60, high=high, low=low)], symbol=symbol)
                self.assertEqual(resolved, [identifier])
                record = self.record(identifier)
                self.assertEqual(record["status"], expected)
                self.assertEqual(record["resolved_at"], self.boundary + 120)
        self.assertEqual(self.journal.snapshot()["summary"]["success_rate"], 50)

    def test_samebar_stop_and_target_is_ambiguous_instead_of_optimistic_success(self):
        identifier, _ = self.capture()
        self.update([self.bar(high=1.121, low=1.089)], offset=60)
        self.assertEqual(self.record(identifier)["status"], "AMBIGUOUS")
        summary = self.journal.snapshot()["summary"]
        self.assertEqual(summary["decisive"], 0)
        self.assertIsNone(summary["success_rate"])

    def test_partial_entry_candle_touch_without_after_issue_evidence_is_ambiguous(self):
        identifier, _ = self.capture(offset=30)
        self.update([self.bar(high=1.121)], offset=60)
        self.assertEqual(self.record(identifier)["status"], "AMBIGUOUS")
        self.assertIn("before or after", self.record(identifier)["outcome_note"])

    def test_partial_entry_without_touch_then_consecutive_target_can_be_verified(self):
        identifier, _ = self.capture(offset=30)
        self.update([self.bar(), self.bar(60, high=1.121)], offset=120)
        self.assertEqual(self.record(identifier)["status"], "SUCCESS")

    def test_history_gap_before_touch_keeps_order_unknown(self):
        identifier, _ = self.capture(offset=30)
        self.update([self.bar(60, high=1.121)], offset=120)
        record = self.record(identifier)
        self.assertEqual(record["status"], "AMBIGUOUS")
        self.assertTrue(record["coverage_gap"])
        self.assertIn("gap", record["outcome_note"])

    def test_quote_touch_is_provisional_until_completed_bar_verification(self):
        identifier, _ = self.capture(offset=30)
        quote = {"price": 1.121, "timestamp": self.boundary + 45}
        self.update([], quote=quote, offset=45)
        provisional = self.record(identifier)
        self.assertEqual(provisional["status"], "OPEN")
        self.assertEqual(provisional["quote_touch"]["kind"], "SUCCESS")
        self.assertEqual(len(self.journal.snapshot()["events"]), 1)
        self.update([self.bar(high=1.121)], quote=quote, offset=59)
        self.assertEqual(self.record(identifier)["status"], "OPEN")
        self.update([self.bar(high=1.121)], quote=quote, offset=60)
        self.assertEqual(self.record(identifier)["status"], "SUCCESS")
        self.assertEqual(len(self.journal.snapshot()["events"]), 2)
        self.update([self.bar(high=1.121)], quote=quote, offset=61)
        self.assertEqual(len(self.journal.snapshot()["events"]), 2)

    def test_provisional_target_cannot_override_samebar_unknown_stop_order(self):
        identifier, _ = self.capture(offset=30)
        quote = {"price": 1.121, "timestamp": self.boundary + 45}
        self.update([], quote=quote, offset=45)
        self.update([self.bar(high=1.121, low=1.089)], quote=quote, offset=60)
        self.assertEqual(self.record(identifier)["status"], "AMBIGUOUS")

    def test_expiry_does_not_count_missing_data_as_failure_or_late_touch_as_success(self):
        identifier, now = self.capture(offset=30)
        record = self.record(identifier)
        self.journal.update({}, {}, now=record["review_at"])
        self.assertEqual(self.record(identifier)["status"], "EXPIRED")
        self.update([self.bar(240, high=1.121)], offset=300)
        self.assertEqual(self.record(identifier)["status"], "EXPIRED")
        self.assertEqual(self.journal.snapshot()["summary"]["decisive"], 0)

    def test_summary_and_csv_preserve_all_results_and_exclude_uncertain_from_rate(self):
        outcomes = [("EURUSD", "SUCCESS", [self.bar(high=1.121)]),
                    ("GBPUSD", "FAILURE", [self.bar(low=1.089)]),
                    ("USDJPY", "AMBIGUOUS", [self.bar(high=1.121, low=1.089)])]
        for symbol, expected, bars in outcomes:
            identifier, _ = self.capture(symbol=symbol)
            self.update(bars, symbol=symbol, offset=60)
            self.assertEqual(self.record(identifier)["status"], expected)
        expired, _ = self.capture(symbol="AUDUSD")
        self.journal.update({}, {}, now=self.record(expired)["review_at"])
        # A later setup remains open while the previous four records stay frozen.
        analysis, context, now = self.setup(symbol="USDCAD", offset=240)
        analysis["opportunities"]["USDCAD"]["last_bar_close"] = self.boundary + 240
        analysis["opportunities"]["USDCAD"]["expires_at"] = self.boundary + 360
        self.assertEqual(len(self.journal.capture(analysis, context, now=now)), 1)
        self.journal = OpportunityJournal(Store(self.path))
        snapshot = self.journal.snapshot(limit=1)
        self.assertEqual(len(snapshot["opportunities"]), 1)
        self.assertEqual(snapshot["summary"], {"total": 5, "success": 1, "failure": 1,
                                              "unresolved": 1, "expired": 1, "ambiguous": 1,
                                              "decisive": 2, "success_rate": 50})
        rows = list(csv.DictReader(io.StringIO(self.journal.export_csv())))
        self.assertEqual(len(rows), 5)
        self.assertEqual({row["status"] for row in rows}, {"OPEN", "SUCCESS", "FAILURE", "AMBIGUOUS", "EXPIRED"})
        self.assertTrue(all("no trade was executed" in row["note"] for row in rows))
        self.assertIn("not a profitability", snapshot["note"])


if __name__ == "__main__":
    unittest.main()
