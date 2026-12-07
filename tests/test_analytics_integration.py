"""All-history analytics and additive API contracts in a private workspace."""
from copy import deepcopy
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from trading_agent.service import Workspace
import test_service as _service
import test_outcomes as _outcomes
from types import SimpleNamespace


class JournalAnalyticsTests(unittest.TestCase):
    def test_issue_regime_is_frozen_and_legacy_missing_regime_stays_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace=Workspace(directory)
            fixture=SimpleNamespace(boundary=1785715200)
            analysis,context,now=_outcomes.OpportunityJournalTests.setup(fixture)
            analysis['opportunities']['EURUSD']['regime_context']={'label':'TREND','direction':'BULLISH'}
            workspace.observations.capture(analysis,context,now=now)
            analysis['opportunities']['EURUSD']['regime_context']['label']='RANGE'
            saved=workspace.observations.snapshot()['opportunities'][0]
            self.assertEqual(saved['regime_at_issue']['label'],'TREND')
            self.assertIn('TREND',workspace.observations.analytics()['breakdowns']['regime'])

    def test_all_rows_cache_detached_and_legacy_summary_export_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace=Workspace(directory)
            with workspace.store.connect() as db:
                for index in range(260):
                    record={'id':str(index),'created_at':index+1,'issued_at':1_700_000_000+index,
                            'symbol':'EURUSD','timeframe':'M15','strategy':'fixture','side':'BUY',
                            'entry':100.,'stop_loss':99.,'take_profit':102.,'status':'SUCCESS' if index<200 else 'EXPIRED'}
                    db.execute('INSERT INTO opportunity_observations VALUES(?,?,?,?)',
                               (str(index),index+1,record['status'],json.dumps(record)))
            legacy=workspace.observations.snapshot()
            csv_before=workspace.observations.export_csv()
            first=workspace.observations.analytics()
            self.assertEqual(first['overall']['total'],260)
            self.assertEqual(first['overall']['success'],200)
            self.assertEqual(first['overall']['planned_level_r']['mean'],2.)
            self.assertEqual(len(legacy['opportunities']),250)
            first['overall']['total']=-1
            with patch('trading_agent.analytics.opportunity_statistics',side_effect=AssertionError('uncached')):
                self.assertEqual(workspace.observations.analytics()['overall']['total'],260)
            self.assertEqual(workspace.observations.snapshot(),legacy)
            self.assertEqual(workspace.observations.export_csv(),csv_before)


class AnalyticsHTTPTests(unittest.TestCase):
    setUpClass=classmethod(_service.HTTPTests.setUpClass.__func__)
    tearDownClass=classmethod(_service.HTTPTests.tearDownClass.__func__)
    request=_service.HTTPTests.request
    def test_new_analytics_and_position_routes(self):
        status,result,headers=self.request('GET','/api/analytics/opportunities')
        self.assertEqual(status,200)
        self.assertIn('breakdowns',result['analytics'])
        status,result,headers=self.request('GET','/api/analytics/context?symbol=EURUSD')
        self.assertEqual(status,200)
        self.assertEqual(set(result['context']['frames']),{'M15','H1','H4','D1'})
        status,result,headers=self.request('POST','/api/risk/position-size',
                                   {'account_size':10000,'risk_percent':1,'sl_distance':.002,
                                    'price_unit':.0001,'value_per_price_unit':10,'account_currency':'USD'})
        self.assertEqual(status,200)
        self.assertAlmostEqual(result['position_size']['size'],.5)


if __name__=='__main__':unittest.main()
