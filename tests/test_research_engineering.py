"""Real loopback job/persistence integration; no provider or active data files."""
from copy import deepcopy
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import test_service as _service


class ResearchEngineeringHTTPTests(unittest.TestCase):
    setUpClass=classmethod(_service.HTTPTests.setUpClass.__func__)
    request=_service.HTTPTests.request

    @classmethod
    def tearDownClass(cls):
        cls.workspace.research_jobs.stop()
        _service.HTTPTests.tearDownClass.__func__(cls)

    def test_async_snapshot_and_reproducibility_archive_and_legacy_contract(self):
        workspace=self.workspace
        began,release=threading.Event(),threading.Event()
        runner=workspace.research_jobs.runner
        original_data=deepcopy(workspace.data)
        def blocked(payload,snapshot):
            began.set();release.wait(5)
            return runner(payload,snapshot)
        workspace.research_jobs.runner=blocked
        try:
            with patch('trading_agent.service.TwelveDataClient',side_effect=AssertionError('unexpected provider request')):
                status,result,_=self.request('POST','/api/research/jobs',{'symbol':'EURUSD'})
                self.assertEqual(status,202)
                identifier=result['job']['id']
                self.assertTrue(began.wait(2))
                status,state,_=self.request('GET','/api/state')
                self.assertEqual(status,200)
                self.assertTrue(any(job['id']==identifier for job in state['research']['jobs']['jobs']))
                # A later chart switch cannot change a queued model dataset.
                workspace.data={}
                release.set()
                workspace.research_jobs._queue.join()
                status,result,_=self.request('GET','/api/research/jobs/'+identifier)
                self.assertEqual(result['job']['status'],'completed')
                run_id=result['job']['run_id']
                status,archive,_=self.request('GET','/api/research/runs/'+run_id)
                self.assertEqual(status,200)
                run=archive['run'];record=run['record']
                self.assertEqual(record['seed'],1729)
                self.assertTrue(record['code_version'].startswith('atlas-0.8.0-sha256:'))
                self.assertIn('validation',record['parameters'])
                fingerprint=record['dataset_fingerprint']
                status,dataset,_=self.request('GET','/api/research/datasets/'+fingerprint)
                self.assertEqual(status,200)
                self.assertEqual(dataset['dataset']['candles'][-1]['close'],original_data['EURUSD'][-1].close)
                workspace.data=original_data
                workspace.research_jobs.runner=runner
                status,result,_=self.request('POST','/api/research/run',{'symbol':'EURUSD'})
                self.assertEqual(status,200)
                self.assertIn('report',result)
                self.assertNotEqual(result['report']['run_id'],run_id)
                self.assertTrue(result['report']['provenance']['cache_hit'])
                self.assertNotIn('oos_predictions',result['state']['research']['reports']['EURUSD']['validation_v2'])
                self.assertIn('oos_predictions',result['report']['validation_v2'])
                with workspace.store.connect() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM research_datasets').fetchone()[0],1)
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM research_runs').fetchone()[0],2)
        finally:
            release.set();workspace.research_jobs._queue.join()
            workspace.research_jobs.runner=runner
            workspace.data=original_data

    def test_invalid_job_requests_and_identifiers_are_bounded(self):
        before=len(self.workspace.store.research_jobs())
        status,result,_=self.request('POST','/api/research/jobs',{'symbol':'EURUSD','key':'not-accepted'})
        self.assertEqual(status,400)
        self.assertEqual(len(self.workspace.store.research_jobs()),before)
        status,result,_=self.request('GET','/api/research/jobs/invalid')
        self.assertEqual(status,404)

    def test_automatic_review_does_not_copy_detailed_research_arrays(self):
        with patch.object(self.workspace.research,'state',side_effect=AssertionError('full report read')):
            self.assertTrue(self.workspace.analysis_runtime.review_once())

    def test_archived_reference_probability_cannot_reenter_current_review(self):
        original=self.workspace.research._reports
        try:
            self.workspace.research._reports={'FIXTURE':{'model_version':'atlas-logistic-direction-v1',
                'timeframe':'M15','provenance':{'last_bar_close':time.time()},
                'prediction':{'probability_up':.9,'direction':'UP'}}}
            self.assertIsNone(self.workspace.research.review_reports()['FIXTURE']['prediction']['probability_up'])
            self.assertIsNone(self.workspace.research.state()['reports']['FIXTURE']['prediction']['probability_up'])
        finally:self.workspace.research._reports=original


if __name__=='__main__':unittest.main()
