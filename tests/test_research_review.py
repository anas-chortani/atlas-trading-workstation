"""Deterministic review fixtures, not trained forecasts or external news."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from trading_agent.core import Candle
from trading_agent.research_review import build_live_review


BASE = 1790006400//900*900
AS_OF = BASE+900
NOW = AS_OF+10
SOURCE = "INDEPENDENT FOREX FEED"


def saved_report(as_of=AS_OF, computed_at=AS_OF+5, timeframe="M15", symbol="EURUSD"):
    return {"symbol":symbol,"timeframe":timeframe,"status":"research_only","validation_status":"research_edge",
            "model_version":"offline-fixture-model","prediction":{"direction":"UP","probability_up":.64,"as_of":as_of,
            "withheld_reason":"","horizon_bars":4},"validation":{"holdout":{"metrics":{"brier":.22}},"test_count":120},
            "provenance":{"fingerprint":"fixed-fixture-fingerprint","last_bar_close":as_of,"computed_at":computed_at,
                          "source":"Twelve Data completed history for local model research","timeframe":timeframe}}


def feed(items=None, status="fresh", risk=False, revision=1):
    return {"status":status,"revision":revision,"checked_at":NOW-2,"reviewed_at":NOW-1,
            "coverage_complete":False,"items":items or [],"recent_items":items or [],
            "event_risk":{"level":"recent_material" if risk else "context_only","requires_review":risk,
                          "window_minutes":15,"items":[item["id"] for item in (items or [])]}}


def item(identifier="release", published=AS_OF+7, seen=AS_OF+8, material=True):
    return {"id":identifier,"title":"Official offline publication fixture","url":"https://www.federalreserve.gov/newsevents/example.htm",
            "source":"Official fixture","publisher":"Official fixture","category":"economic_release","material":material,
            "published_at":published,"first_seen_at":seen,"last_seen_at":NOW,"date_status":"valid","currencies":["USD"]}


def market(now=NOW, **changes):
    result={"source":"live","quote":{"price":1.1,"timestamp":now-1,"received_at":now-1,
                                       "timestamp_kind":"provider_tick"},"max_quote_age_seconds":90,
            "max_stream_receipt_age_seconds":10,"market_open":True,"feed_error":False,"blockers":[],"halted":False}
    result.update(changes)
    return result


class ResearchReviewTests(unittest.TestCase):
    def setUp(self):
        self.report=saved_report()
        self.bars=[Candle(BASE,1.1,1.11,1.09,1.1)]

    def review(self, report=None, bars=None, catalysts=None, now=NOW, timeframe="M15", source=SOURCE, context="default", **kwargs):
        return build_live_review("EURUSD",self.report if report is None else report,self.bars if bars is None else bars,
                                 timeframe,source,feed() if catalysts is None else catalysts,now,
                                 quote_context=market(now) if context=="default" else context,**kwargs)

    def test_three_second_checks_do_not_mutate_retrain_or_redate_model(self):
        context=feed()
        original=deepcopy((self.report,self.bars,context))
        first=self.review(catalysts=context)
        second=self.review(catalysts=context,now=NOW+3)
        self.assertEqual(first["status"],"current")
        self.assertEqual(first["prediction"],second["prediction"])
        self.assertEqual(second["checked_at"]-first["checked_at"],3)
        self.assertEqual(first["provenance"]["report_as_of"],AS_OF)
        self.assertFalse(first["provenance"]["training_performed"])
        self.assertFalse(first["provenance"]["news_in_training_features"])
        self.assertEqual((self.report,self.bars,context),original)
        self.assertIn("does not retrain",first["training_note"])

    def test_new_material_publication_withholds_instead_of_flipping_direction(self):
        original=deepcopy(self.report)
        result=self.review(catalysts=feed([item()],risk=True))
        self.assertEqual(result["status"],"review_required")
        self.assertIsNone(result["prediction"]["probability_up"])
        self.assertEqual(result["prediction"]["direction"],"WITHHELD")
        self.assertEqual(result["new_material_items"],["release"])
        self.assertEqual(result["newly_observed_material_items"],["release"])
        self.assertEqual(self.report,original)
        self.assertEqual(result["provenance"]["historical_direction"],"UP")

    def test_rerun_same_pre_event_candles_cannot_claim_news_was_incorporated(self):
        report=saved_report(computed_at=AS_OF+9)
        result=self.review(report=report,catalysts=feed([item()],risk=False))
        self.assertIsNone(result["prediction"]["probability_up"])
        self.assertEqual(result["new_material_items"],["release"])
        self.assertEqual(result["newly_observed_material_items"],[])
        self.assertIn("same pre-event bars",result["prediction"]["withheld_reason"])

    def test_older_newly_seen_article_is_backfill_not_new_publication(self):
        backfill=item(published=AS_OF-2000,seen=AS_OF+8)
        result=self.review(catalysts=feed([backfill]))
        self.assertEqual(result["status"],"current")
        self.assertEqual(result["prediction"]["probability_up"],.64)
        self.assertEqual(result["backfilled_items"],["release"])
        self.assertEqual(result["new_material_items"],[])
        self.assertEqual(result["catalysts"]["items"][0]["published_at"],AS_OF-2000)

    def test_material_post_asof_gate_persists_after_release_window_expires(self):
        as_of=BASE//14400*14400
        now=as_of+1800
        report=saved_report(as_of=as_of,computed_at=as_of+5,timeframe="H4")
        bars=[Candle(as_of-14400,1.1,1.11,1.09,1.1)]
        context=feed([item(published=as_of+60,seen=as_of+65)],risk=False)
        result=self.review(report=report,bars=bars,catalysts=context,timeframe="H4",now=now)
        self.assertEqual(result["status"],"review_required")
        self.assertIsNone(result["prediction"]["probability_up"])

    def test_new_validated_post_event_bar_still_observes_near_release_window(self):
        publication=item(published=AS_OF-60,seen=AS_OF-59)
        result=self.review(catalysts=feed([publication],risk=True))
        self.assertEqual(result["new_material_items"],[])
        self.assertIsNone(result["prediction"]["probability_up"])
        self.assertTrue(result["catalysts"]["event_risk"]["requires_review"])

    def test_nonmaterial_headlines_do_not_invent_sentiment_or_change_probability(self):
        result=self.review(catalysts=feed([item(material=False)]))
        self.assertEqual(result["status"],"current")
        self.assertEqual(result["prediction"]["probability_up"],.64)
        self.assertEqual(result["prediction"]["direction"],"UP")
        self.assertEqual(result["new_material_items"],[])

    def test_future_missing_and_not_yet_observed_items_are_excluded_causally(self):
        future=item("future",published=NOW+1)
        missing=item("missing");missing.pop("published_at")
        unseen=item("unseen",seen=NOW+1)
        flagged=item("flagged",published=NOW-1);flagged["date_status"]="future"
        context=feed([future,missing,unseen,flagged],risk=True)
        result=self.review(catalysts=context)
        self.assertEqual(result["catalysts"]["items"],[])
        self.assertEqual(result["catalysts"]["recent_items"],[])
        self.assertEqual(len(result["excluded_items"]),4)
        self.assertFalse(result["catalysts"]["event_risk"]["requires_review"])
        self.assertEqual(result["prediction"]["probability_up"],.64)

    def test_unknown_or_unavailable_catalyst_coverage_withholds_current_forecast(self):
        for status in ("partial","pending","stale","disabled","error","unknown"):
            with self.subTest(status=status):
                result=self.review(catalysts=feed(status=status))
                self.assertEqual(result["status"],"stale")
                self.assertIsNone(result["prediction"]["probability_up"])
        self.assertFalse(self.review()["catalysts"]["coverage_complete"])

    def test_source_policy_304_revision_does_not_redate_an_old_item_or_retrain(self):
        publication=item(published=AS_OF-2000,seen=AS_OF-1900,material=False)
        first=self.review(catalysts=feed([publication],revision=10))
        publication["last_seen_at"]=NOW+3
        second=self.review(catalysts=feed([publication],revision=11),now=NOW+3)
        self.assertEqual(first["prediction"],second["prediction"])
        self.assertEqual(first["catalysts"]["items"][0]["published_at"],second["catalysts"]["items"][0]["published_at"])
        self.assertEqual(first["catalyst_revision"],10)
        self.assertEqual(second["catalyst_revision"],11)

    def test_fresh_receipt_cannot_revive_stale_provider_time(self):
        context=market()
        context["quote"].update(timestamp=NOW-91,received_at=NOW)
        result=self.review(context=context)
        self.assertEqual(result["status"],"stale")
        self.assertIsNone(result["prediction"]["probability_up"])

    def test_stream_silence_closed_or_blocked_market_suppresses_forecast(self):
        silent=market();silent["quote"]["received_at"]=NOW-11
        for context in (silent,market(market_open=False),market(feed_error=True),market(blockers=["Fixture blackout"]),market(source="sample")):
            with self.subTest(context=context):
                result=self.review(context=context)
                self.assertEqual(result["status"],"stale")
                self.assertIsNone(result["prediction"]["probability_up"])
        paused=self.review(halted=True)
        self.assertEqual(paused["status"],"paused")
        self.assertIsNone(paused["prediction"]["probability_up"])

    def test_newer_candle_requires_new_inference_and_never_moves_report_asof(self):
        latest=replace(self.bars[-1],timestamp=AS_OF)
        result=self.review(bars=self.bars+[latest],now=AS_OF+910)
        self.assertEqual(result["status"],"review_required")
        self.assertIsNone(result["prediction"]["probability_up"])
        self.assertEqual(result["provenance"]["report_as_of"],AS_OF)
        self.assertEqual(result["market_input"]["last_bar_close"],AS_OF+900)
        self.assertFalse(result["provenance"]["training_performed"])

    def test_forming_future_candles_do_not_change_current_snapshot(self):
        future=replace(self.bars[-1],timestamp=AS_OF,close=1.2,high=1.3)
        result=self.review(bars=self.bars+[future])
        self.assertEqual(result["status"],"current")
        self.assertEqual(result["market_input"]["last_bar_close"],AS_OF)
        self.assertEqual(result["prediction"]["probability_up"],.64)

    def test_timeframe_market_or_source_change_cannot_reuse_numeric_forecast(self):
        report=deepcopy(self.report);report["timeframe"]="H1"
        self.assertIsNone(self.review(report=report)["prediction"]["probability_up"])
        report=deepcopy(self.report);report["symbol"]="GBPUSD"
        self.assertIsNone(self.review(report=report)["prediction"]["probability_up"])
        report=deepcopy(self.report);report["provenance"]["source"]="CSV IMPORT"
        self.assertIsNone(self.review(report=report)["prediction"]["probability_up"])
        for source in ("SYNTHETIC DEMO","CSV IMPORT","unknown"):
            self.assertIsNone(self.review(source=source)["prediction"]["probability_up"])

    def test_missing_model_and_original_validation_failure_never_create_probability(self):
        result=self.review(report={})
        self.assertEqual(result["status"],"not_run")
        self.assertIsNone(result["prediction"]["probability_up"])
        report=deepcopy(self.report)
        report.update(status="insufficient_data",validation_status="insufficient_data")
        report["prediction"].update(probability_up=None,direction="WITHHELD",withheld_reason="Too few observations.")
        result=self.review(report=report)
        self.assertIsNone(result["prediction"]["probability_up"])
        self.assertEqual(result["prediction"]["withheld_reason"],"Too few observations.")

    def test_daily_history_without_live_quote_remains_research(self):
        as_of=BASE//86400*86400
        report=saved_report(as_of=as_of,computed_at=as_of+5,timeframe="D1")
        bars=[Candle(as_of-86400,100.,101.,99.,100.)]
        result=self.review(report=report,bars=bars,timeframe="D1",now=as_of+10,context=None,source="Stock daily history: provider")
        self.assertEqual(result["status"],"review_required")
        self.assertIsNone(result["prediction"]["probability_up"])
        self.assertIn("daily/history",result["prediction"]["withheld_reason"])

    def test_malformed_data_and_nonfinite_probability_remain_json_safe(self):
        report=deepcopy(self.report);report["prediction"]["probability_up"]=float("nan")
        result=self.review(report=report)
        self.assertIsNone(result["prediction"]["probability_up"])
        self.assertIsNone(result["provenance"]["historical_probability_up"])
        json.dumps(result,allow_nan=False)
        invalid=self.review(bars=[{"timestamp":BASE,"close":1.1}])
        self.assertEqual(invalid["status"],"stale")
        for now in (True,float("nan"),0,-1):
            with self.assertRaises(ValueError):self.review(now=now)

    def test_duplicate_item_ids_are_counted_once(self):
        result=self.review(catalysts=feed([item(),deepcopy(item())],risk=True))
        self.assertEqual(len(result["catalysts"]["items"]),1)
        self.assertEqual(result["new_material_items"],["release"])


if __name__=="__main__":unittest.main()
