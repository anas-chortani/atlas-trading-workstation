"""Offline feature tests use synthetic fixtures explicitly, not live data."""
from copy import deepcopy
from dataclasses import replace
import json
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from trading_agent.core import Candle,calculate_features
from trading_agent.research_ml import FEATURE_NAMES,_samples,_vector
from trading_agent.research_features import augment_feature_matrix,_extract_cached,_group_definitions


BASE=1790006400//86400*86400


def candles(count=2700, *, seconds=900):
    rng=random.Random(781)
    rows=[];previous=100.
    for index in range(count):
        close=previous+.04*math.sin(index/18)+rng.gauss(0,.02)
        rows.append(Candle(BASE+index*seconds,previous,max(previous,close)+.025,
                           min(previous,close)-.025,close,1.,None,None))
        previous=close
    return rows


def augment(bars, *, rows=None,now=None,timeframe="M15"):
    features=calculate_features(bars)
    seconds={"M1":60,"M15":900,"H1":3600,"D1":86400}[timeframe]
    if rows is None:_,rows=_samples(bars,features,4,seconds)
    latest=_vector(bars,features,len(bars)-1)
    return augment_feature_matrix(bars,rows,latest,timeframe=timeframe,
                                  now=bars[-1].timestamp+seconds if now is None else now,
                                  base_feature_names=FEATURE_NAMES)


class CausalFeatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bars=candles()
        features=calculate_features(cls.bars)
        _,cls.rows=_samples(cls.bars,features,4,900)
        cls.latest=_vector(cls.bars,features,len(cls.bars)-1)

    def test_base_vectors_labels_indices_and_volume_missingness_are_preserved(self):
        source_rows=deepcopy(self.rows)
        result=augment(self.bars)
        for before,after in zip(self.rows,result["rows"]):
            self.assertEqual(after["x"][:10],before["x"])
            self.assertEqual(after["x"][8:10],[0.,0.])
            self.assertEqual({key:value for key,value in after.items() if key!="x"},
                             {key:value for key,value in before.items() if key!="x"})
        self.assertEqual(self.rows,source_rows)
        self.assertEqual(result["base_features"],list(FEATURE_NAMES))
        self.assertEqual(len(result["latest"]),len(result["feature_names"]))
        self.assertEqual(len(result["live_window"]),60)
        self.assertTrue(all(len(row)==len(result["feature_names"]) for row in result["live_window"]))

    def test_context_is_real_completed_higher_timeframe_data_and_not_fake_volume(self):
        result=augment(self.bars)
        self.assertIn("multi_timeframe_H1",result["groups"])
        self.assertIn("multi_timeframe_H4",result["groups"])
        self.assertNotIn("multi_timeframe_M15",result["groups"])
        self.assertNotIn("multi_timeframe_D1",result["groups"])
        self.assertTrue(any(item["group"]=="multi_timeframe_D1" for item in result["excluded_groups"]))
        self.assertIn("not observed prices",result["provenance"]["availability_representation"])
        self.assertTrue(all(candle.volume is None for candle in self.bars))
        self.assertTrue(all(math.isfinite(value) for row in result["rows"] for value in row["x"]))
        json.dumps(result,allow_nan=False)

    def test_appending_forming_or_future_candles_cannot_change_any_output(self):
        first=augment(self.bars)
        end=self.bars[-1].timestamp+900
        appended=self.bars+[replace(self.bars[-1],timestamp=end,open=500.,close=600.,high=700.,low=499.)]
        second=augment_feature_matrix(appended,self.rows,self.latest,timeframe="M15",now=end,base_feature_names=FEATURE_NAMES)
        self.assertEqual(first["rows"],second["rows"])
        self.assertEqual(first["latest"],second["latest"])
        self.assertEqual(first["live_window"],second["live_window"])
        self.assertEqual(first["provenance"]["fingerprint"],second["provenance"]["fingerprint"])
        self.assertEqual(second["provenance"]["future_or_forming_excluded"],1)

    def test_changing_later_completed_bars_cannot_change_earlier_feature_values(self):
        changed=list(self.bars)
        for index in range(1800,len(changed)):
            previous=changed[index]
            changed[index]=replace(previous,open=300.,high=302.,low=298.,close=301.)
        before,groups,_=_extract_cached(tuple(self.bars),"M15")
        after,other_groups,_=_extract_cached(tuple(changed),"M15")
        self.assertEqual(groups,other_groups)
        self.assertEqual(before[:1800],after[:1800])

    def test_partial_higher_bucket_is_never_used_before_its_close(self):
        bars=candles(400)
        before,groups,_=_extract_cached(tuple(bars),"M15")
        index=groups.index("multi_timeframe_H1")
        changed=list(bars)
        # UTC bucket [300,301,302,303]: at row302 close, row303 is future.
        changed[303]=replace(changed[303],open=200.,high=201.,low=199.,close=200.)
        after,_,_=_extract_cached(tuple(changed),"M15")
        self.assertEqual(before[302][index],after[302][index])
        self.assertNotEqual(before[303][index],after[303][index])

    def test_missing_higher_bucket_is_unavailable_instead_of_stale_forward_fill(self):
        bars=candles(450)
        broken=bars[:303]+bars[304:]
        extras,groups,_=_extract_cached(tuple(broken),"M15")
        h1=groups.index("multi_timeframe_H1")
        source_index=next(index for index,item in enumerate(broken) if item.timestamp==bars[304].timestamp)
        self.assertEqual(extras[source_index][h1],(0.,0.))
        # Complete [304..307] bucket can supply real context at its close.
        source_index=next(index for index,item in enumerate(broken) if item.timestamp==bars[307].timestamp)
        self.assertEqual(extras[source_index][h1][-1],1.)

    def test_support_resistance_excludes_this_bar_and_uses_atr_units(self):
        bars=candles(400)
        extras,groups,_=_extract_cached(tuple(bars),"M15")
        group=groups.index("support_resistance")
        feature=calculate_features(bars)[300]
        prior=bars[280:300]
        self.assertAlmostEqual(extras[300][group][0],(bars[300].close-min(item.low for item in prior))/feature["atr14"])
        self.assertAlmostEqual(extras[300][group][1],(max(item.high for item in prior)-bars[300].close)/feature["atr14"])
        self.assertEqual(extras[300][group][-1],1.)

    def test_session_is_utc_cyclic_context_and_daily_dates_do_not_invent_a_session(self):
        intraday=augment(self.bars)
        self.assertIn("session",intraday["groups"])
        daily=augment(candles(750,seconds=86400),timeframe="D1")
        self.assertNotIn("session",daily["groups"])
        self.assertTrue(any(item["group"]=="session" for item in daily["excluded_groups"]))
        self.assertFalse(any(group.startswith("multi_timeframe") for group in daily["groups"]))

    def test_coverage_eligibility_depends_only_on_development_rows(self):
        bars=self.bars
        # Construct a valid fixed development prefix and alternative final rows.
        # All final rows may reference early missing context without changing
        # which groups are eligible; coverage selection never sees their values.
        rows=deepcopy(self.rows)
        dev_end=len(rows)-max(120,len(rows)//4)
        alternate=deepcopy(rows)
        for index in range(dev_end,len(alternate)):
            alternate[index]=deepcopy(rows[0])
        first=augment(bars,rows=rows)
        second=augment(bars,rows=alternate)
        self.assertEqual(first["groups"],second["groups"])
        self.assertEqual(first["excluded_groups"],second["excluded_groups"])
        self.assertEqual(first["coverage"],second["coverage"])
        self.assertEqual(first["rows"][:dev_end],second["rows"][:dev_end])

    def test_zero_volatility_is_a_missing_regime_feature_not_a_fabricated_measurement(self):
        bars=[Candle(BASE+i*900,100.,100.1,99.9,100.,1.) for i in range(1100)]
        result=augment(bars)
        self.assertNotIn("volatility_regime",result["groups"])
        self.assertEqual(result["coverage"]["volatility_regime"]["development_available"],0)
        self.assertEqual(result["coverage"]["volatility_regime"]["development_fraction"],0.)
        self.assertTrue(any(item["group"]=="volatility_regime" for item in result["excluded_groups"]))

    def test_content_cache_does_not_return_mutable_shared_vectors(self):
        first=augment(self.bars)
        fingerprint=first["provenance"]["fingerprint"]
        first["rows"][0]["x"][-1]=123456.
        first["groups"].clear()
        second=augment(self.bars)
        self.assertNotEqual(second["rows"][0]["x"][-1],123456.)
        self.assertTrue(second["groups"])
        self.assertEqual(second["provenance"]["fingerprint"],fingerprint)
        changed=list(self.bars)
        changed[-1]=replace(changed[-1],spread_pips=changed[-1].spread_pips+.1)
        other=augment(changed)
        self.assertNotEqual(other["provenance"]["fingerprint"],fingerprint)

    def test_group_count_is_bounded_and_lower_timeframes_are_never_upsampled(self):
        self.assertLessEqual(len(_group_definitions("M1")),9)  # v1.0 adds trend_compression
        self.assertEqual([group for group in _group_definitions("H4") if group.startswith("multi_timeframe")],["multi_timeframe_D1"])
        self.assertEqual([group for group in _group_definitions("D1") if group.startswith("multi_timeframe")],[])

    def test_empty_data_is_safe_with_explanations_and_no_selected_extra_groups(self):
        result=augment_feature_matrix([],[],None,now=BASE)
        self.assertEqual(result["rows"],[])
        self.assertEqual(result["groups"],{})
        self.assertEqual(result["live_window"],[])
        self.assertIsNone(result["latest"])
        self.assertTrue(result["excluded_groups"])
        json.dumps(result,allow_nan=False)

    def test_invalid_timing_columns_or_input_types_raise_without_mutating_base_rows(self):
        before=deepcopy(self.rows)
        rows=deepcopy(self.rows)
        rows[0]["feature_at"]-=1
        with self.assertRaises(ValueError):augment(self.bars,rows=rows)
        with self.assertRaises(ValueError):augment_feature_matrix([object()],[],None,now=BASE)
        with self.assertRaises(ValueError):augment_feature_matrix(self.bars,self.rows,self.latest,now=False)
        with self.assertRaises(ValueError):augment_feature_matrix(self.bars,self.rows,self.latest,now=BASE,base_feature_names="bad")
        self.assertEqual(self.rows,before)


if __name__=="__main__":unittest.main()
