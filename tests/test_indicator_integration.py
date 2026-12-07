"""Completed-only chart indicators and source-isolated cached annotations."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from trading_agent.core import Candle, calculate_features
from trading_agent.service import Workspace

DAY=86400
START=int(datetime(2026,11,10,tzinfo=timezone.utc).timestamp())


def bars(count=110, *, seconds=900, start=START, values=None):
    prices=values if values is not None else [100.+index*.1 for index in range(count)]
    return [Candle(start+index*seconds,value,value+1.,value-1.,value,.1)
            for index,value in enumerate(prices)]


class IndicatorIntegrationTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory(prefix='atlas-indicator-integration-')
        self.addCleanup(directory.cleanup)
        environment=patch.dict(os.environ,{'TWELVE_DATA_API_KEY':''})
        environment.start();self.addCleanup(environment.stop)
        self.workspace=Workspace(directory.name)
        self.rows=bars()
        self.now=self.rows[-1].timestamp+900
        self.workspace.data={'EURUSD':self.rows}
        self.workspace.dataset_timeframe='M15'
        self.workspace.data_source='CSV IMPORT'

    def read(self):
        with patch('trading_agent.service.time.time',return_value=self.now):
            return (self.workspace.chart_features(),self.workspace.chart_annotations(),
                    self.workspace.indicator_summary())

    def test_future_and_forming_prices_cannot_change_indicators_or_summary(self):
        original=self.read()
        forming=Candle(self.now,200.,301.,99.,300.,.1)
        future=Candle(self.now+900,300.,901.,199.,900.,.1)
        self.workspace.data={'EURUSD':self.rows+[forming,future]}
        self.assertEqual(self.read(),original)
        self.workspace.data['EURUSD'][-2]=replace(forming,high=9001.,close=9000.)
        self.assertEqual(self.read(),original)
        self.now+=900
        closed,_,_=self.read()
        self.assertEqual(len(closed['EURUSD']),len(self.rows)+1)
        self.assertEqual(closed['EURUSD'][-1]['close'],9000.)
        self.assertEqual(closed['EURUSD'][-1]['closed_at'],self.now)

    def test_all_chart_rows_and_confirmation_metadata_have_true_close_times(self):
        values=[100.]*15+[110.,130.,100.,90.,125.,135.,100.,80.,120.,140.,90.]
        self.rows=bars(values=values)
        self.workspace.data={'EURUSD':self.rows}
        self.now=self.rows[-1].timestamp+900
        view,annotations,_=self.read()
        self.assertTrue(all(row['closed_at']==row['timestamp']+900 and row['closed_at']<=self.now
                            for row in view['EURUSD']))
        pivots=annotations['EURUSD']['zigzag']['confirmed_pivots']
        self.assertGreaterEqual(len(pivots),2)
        for point in pivots:
            self.assertEqual(point['confirmed_at'],point['confirmed_bar_timestamp']+900)
            self.assertLessEqual(point['confirmed_at'],self.now)
            self.assertLessEqual(point['timestamp'],point['confirmed_bar_timestamp'])
        self.assertEqual(annotations['EURUSD']['timeframe'],'M15')
        self.assertFalse(any('chikou' in key for row in view['EURUSD'] for key in row))
        json.dumps({'rows':view,'annotations':annotations},allow_nan=False)

    def test_extending_history_does_not_rewrite_past_causal_feature_rows(self):
        initial=bars(80)
        self.workspace.data={'EURUSD':initial}
        self.now=initial[-1].timestamp+900
        first=self.read()[0]['EURUSD']
        self.workspace.data={'EURUSD':bars(110)}
        self.now=self.workspace.data['EURUSD'][-1].timestamp+900
        extended=self.read()[0]['EURUSD']
        self.assertEqual(extended[:80],first)

    def test_same_content_with_new_source_refreshes_annotation_provenance(self):
        self.workspace.live.history_cache={}
        self.workspace.data_source='SYNTHETIC DEMO'
        self.assertEqual(self.read()[1]['EURUSD']['source'],'SYNTHETIC DEMO')
        self.workspace.data_source='CSV IMPORT'
        self.assertEqual(self.read()[1]['EURUSD']['source'],'CSV IMPORT')
        self.workspace.data_source='INDEPENDENT FOREX FEED'
        self.assertEqual(self.read()[1]['EURUSD']['source'],'INDEPENDENT FOREX FEED')

    def test_cached_provider_daily_reference_does_not_mix_into_imported_chart(self):
        current=bars(20)
        reference=Candle(START-DAY,100.,115.,95.,105.,.1)
        self.workspace.data={'EURUSD':current}
        self.workspace.live.history_cache={'D1':{'EURUSD':[reference]}}
        self.now=current[-1].timestamp+900
        imported=self.read()[0]['EURUSD'][-1]
        self.assertEqual(imported['pivot_status'],'unavailable')
        self.assertIsNone(imported['pivot_p'])
        self.workspace.data_source='INDEPENDENT FOREX FEED'
        provider=self.read()[0]['EURUSD'][-1]
        self.assertEqual(provider['pivot_status'],'available')
        self.assertAlmostEqual(provider['pivot_p'],105.)
        self.assertEqual(provider['pivot_context']['basis'],'cached_completed_daily_candle')
        self.assertEqual(provider['pivot_context']['available_at'],START)
        self.workspace.data_source='CSV IMPORT'
        self.assertEqual(self.read()[0]['EURUSD'][-1],imported)

    def test_forming_daily_fallback_is_excluded_from_cache_and_prior_levels(self):
        current=bars(20)
        previous=Candle(START-DAY,100.,115.,95.,105.,.1)
        forming=Candle(START,105.,205.,95.,200.,.1)
        self.workspace.data={'EURUSD':current}
        self.workspace.data_source='INDEPENDENT FOREX FEED'
        self.workspace.live.history_cache={'D1':{'EURUSD':[previous,forming]}}
        self.now=current[-1].timestamp+900
        first=self.read()
        self.workspace.live.history_cache['D1']['EURUSD'][-1]=replace(forming,high=1000.,close=900.)
        self.assertEqual(self.read(),first)

    def test_nested_results_cannot_modify_immutable_feature_or_annotation_cache(self):
        values=[100.]*15+[110.,130.,100.,90.,125.,135.,100.,80.,120.,140.,90.]
        self.workspace.data={'EURUSD':bars(values=values)}
        self.now=self.workspace.data['EURUSD'][-1].timestamp+900
        first=self.read();expected=deepcopy(first)
        first[0]['EURUSD'][-1]['pivot_context']['basis']='consumer-owned'
        first[1]['EURUSD']['zigzag']['confirmed_pivots'][0]['price']=-1.
        first[1]['EURUSD']['fibonacci']['levels'][0]['price']=-1.
        first[1]['EURUSD']['ichimoku']['note']='consumer-owned'
        self.assertEqual(self.read(),expected)

    def test_timeframe_identity_refreshes_closed_at_and_cached_context(self):
        first=self.read()[0]['EURUSD']
        self.workspace.dataset_timeframe='M5'
        second=self.read()[0]['EURUSD']
        self.assertEqual(second[-1]['closed_at'],second[-1]['timestamp']+300)
        self.assertNotEqual(first[-1]['closed_at'],second[-1]['closed_at'])
        self.assertEqual(self.read()[1]['EURUSD']['timeframe'],'M5')


if __name__=='__main__':unittest.main()
