"""Automatic review and catalyst gates with isolated, offline state."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from trading_agent.service import Workspace
from trading_agent.core import Candle
from trading_agent.research_review import build_live_review
from test_research_review import saved_report, feed, item, market, BASE, NOW, SOURCE


class AnalysisRuntimeTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory(prefix="atlas-three-second-review-")
        self.addCleanup(directory.cleanup)
        self.workspace=Workspace(directory.name)
        self.runtime=self.workspace.analysis_runtime

    def setup_report(self):
        self.workspace.data={"EURUSD":[Candle(BASE,1.1,1.11,1.09,1.1)]}
        self.workspace.data_source=SOURCE
        self.workspace.research._reports={"EURUSD":saved_report()}

    def test_review_updates_current_context_without_training_or_market_requests(self):
        self.setup_report()
        context=feed()
        original=deepcopy(self.workspace.research._reports)
        with patch.object(self.workspace.catalysts,"context",return_value=context),patch.object(self.workspace.catalysts,"state",return_value={"revision":1}),\
             patch.object(self.workspace.live,"context",return_value={"EURUSD":market()}),patch.object(self.workspace.research,"run",side_effect=AssertionError("must not train")),\
             patch.object(self.workspace.live,"_reserve",side_effect=AssertionError("must not spend")):
            self.assertTrue(self.runtime.review_once(now=NOW))
            first=self.runtime.state()
            self.runtime.review_once(now=NOW+3)
        second=self.runtime.state()
        self.assertEqual(second["checked_at"]-first["checked_at"],3)
        self.assertEqual(second["interval_seconds"],3)
        self.assertEqual(first["live_reviews"]["EURUSD"]["prediction"]["probability_up"],.64)
        self.assertEqual(self.workspace.research._reports,original)

    def test_new_material_catalyst_withholds_live_probability_and_preserves_model(self):
        self.setup_report()
        original=deepcopy(self.workspace.research._reports)
        with patch.object(self.workspace.catalysts,"context",return_value=feed([item()],risk=True)),\
             patch.object(self.workspace.catalysts,"state",return_value={"revision":2}),patch.object(self.workspace.live,"context",return_value={"EURUSD":market()}):
            self.runtime.review_once(now=NOW)
        review=self.runtime.state()["live_reviews"]["EURUSD"]
        self.assertIsNone(review["prediction"]["probability_up"])
        self.assertEqual(review["status"],"review_required")
        self.assertEqual(self.workspace.research._reports,original)

    def test_catalyst_gate_applies_before_opportunity_capture(self):
        result={"opportunities":{"EURUSD":{"symbol":"EURUSD","action":"BUY","blockers":[],"hypothetical":False}},
                "ranked":["EURUSD"],"best_symbol":"EURUSD"}
        with patch("trading_agent.service.analyze_opportunities",return_value=deepcopy(result)),\
             patch.object(self.workspace.catalysts,"context",return_value=feed([item()],risk=True)):
            actual=self.workspace.opportunities()
        self.assertEqual(actual["opportunities"]["EURUSD"]["action"],"WAIT")
        self.assertIsNone(actual["best_symbol"])
        self.assertEqual(self.workspace.observations.snapshot()["summary"]["total"],0)

    def test_get_state_and_catalyst_configuration_do_not_launch_network(self):
        with patch.object(self.workspace.catalysts,"_transport",side_effect=AssertionError("read must not fetch")):
            state=self.workspace.state()
            self.workspace.catalysts.configure({"enabled":False})
            self.workspace.catalysts.tick(self.runtime.symbols())
        self.assertIn("catalysts",state)
        self.assertEqual(state["analysis_review"]["status"],"not_started")
        self.assertIn("EURUSD",state["catalysts"]["by_symbol"])

    def test_background_reviews_continue_without_any_browser(self):
        with patch.object(self.workspace.catalysts,"start"),patch.object(self.workspace.catalysts,"stop"):
            self.runtime.start()
            try:
                limit=time.monotonic()+2
                while self.runtime.state()["checked_at"] is None and time.monotonic()<limit:time.sleep(.02)
                first=self.runtime.state()["checked_at"]
                self.assertIsNotNone(first)
                limit=time.monotonic()+4
                while self.runtime.state()["checked_at"]==first and time.monotonic()<limit:time.sleep(.02)
                second=self.runtime.state()["checked_at"]
                self.assertGreater(second,first)
                self.assertLess(second-first,4)
            finally:self.runtime.stop()

    def test_copilot_news_answer_uses_current_sources_and_no_trade_direction(self):
        with patch.object(self.workspace.catalysts,"context",return_value=feed([item()],risk=True)):
            result=self.workspace.chat("What is the newest catalyst for EURUSD?")
        self.assertEqual(result["tool"],"catalyst_review")
        self.assertIn("3 seconds",result["reply"])
        self.assertIn("federalreserve.gov",result["reply"])
        self.assertNotIn("No automatic economic-news feed",result["reply"])

    def test_responsive_server_cannot_revive_an_overdue_automatic_review(self):
        report=saved_report()
        review=build_live_review("EURUSD",report,[Candle(BASE,1.1,1.11,1.09,1.1)],"M15",SOURCE,feed(),NOW,quote_context=market())
        self.runtime._state.update(status="running",checked_at=NOW,catalyst_revision=1,live_reviews={"EURUSD":review})
        with patch.object(self.workspace.research,"state",side_effect=lambda **kwargs:{"reports":{"EURUSD":deepcopy(report)}}),\
             patch.object(self.workspace.catalysts,"state",return_value={"revision":1}),patch("trading_agent.service.time.time",return_value=NOW+11):
            state=self.workspace.research_state()
        self.assertIsNone(state["reports"]["EURUSD"]["prediction"]["probability_up"])
        self.assertEqual(state["live_reviews"]["EURUSD"]["checked_at"],NOW)

    def test_new_feed_revision_suppresses_old_review_until_next_cycle(self):
        report=saved_report()
        review=build_live_review("EURUSD",report,[Candle(BASE,1.1,1.11,1.09,1.1)],"M15",SOURCE,feed(),NOW,quote_context=market())
        self.runtime._state.update(status="running",checked_at=NOW,catalyst_revision=1,live_reviews={"EURUSD":review})
        with patch.object(self.workspace.research,"state",side_effect=lambda **kwargs:{"reports":{"EURUSD":deepcopy(report)}}),\
             patch.object(self.workspace.catalysts,"state",return_value={"revision":2}),patch("trading_agent.service.time.time",return_value=NOW+1):
            state=self.workspace.research_state()
        self.assertIsNone(state["reports"]["EURUSD"]["prediction"]["probability_up"])
        self.assertEqual(report["prediction"]["probability_up"],.64)


if __name__=="__main__":unittest.main()
