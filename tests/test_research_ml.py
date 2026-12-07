"""Offline research tests: no broker, external provider or active DB is used."""
from copy import deepcopy
from dataclasses import replace
import json
import math
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from trading_agent.core import Candle, calculate_features
from trading_agent.research_ml import (ResearchLab, analyze, _vector, _samples, _fit,
                                       _metrics, _evaluate, FEATURE_NAMES)
from trading_agent.storage import Store

BASE = 1790006400//900*900


def candles(count=2300, *, volume=False, flat=False, seconds=900):
    rng = random.Random(817)
    rows, previous = [], 100.
    opening = BASE//seconds*seconds
    for i in range(count):
        move = 0 if flat else .075*math.sin(i/14)+rng.gauss(0, .045)
        close = max(1., previous+move)
        rows.append(Candle(opening+i*seconds, previous, max(previous,close)+.04,
                           min(previous,close)-.04, close, .1,
                           100+(i%23) if volume else None, "trade" if volume else None))
        previous = close
    return rows


class ResearchCoreTests(unittest.TestCase):
    def test_feature_vectors_are_causal_and_never_invent_missing_volume(self):
        bars = candles(350)
        first = calculate_features(bars)
        extended = bars+[(replace(bars[-1],timestamp=bars[-1].timestamp+900,close=101.,high=102.,low=99.,open=100.))]
        second = calculate_features(extended)
        self.assertEqual(_vector(bars,first,340),_vector(extended,second,340))
        vector = _vector(bars,first,340)
        self.assertEqual(len(vector),len(FEATURE_NAMES))
        self.assertEqual(vector[-2:],[0.,0.])
        measured=candles(350,volume=True)
        self.assertEqual(_vector(measured,calculate_features(measured),340)[-1],1.)

    def test_labels_exclude_future_unfinished_and_gap_crossing_targets(self):
        bars=candles(450)
        now=bars[-1].timestamp+900
        report=analyze(bars,'M15','FIXTURE','CSV IMPORT',now)
        future=bars+[replace(bars[-1],timestamp=now,close=110.,high=111.,low=99.)]
        with_future=analyze(future,'M15','FIXTURE','CSV IMPORT',now)
        self.assertEqual(report['provenance']['fingerprint'],with_future['provenance']['fingerprint'])
        self.assertEqual(report['regime'],with_future['regime'])
        self.assertEqual(report['validation'],with_future['validation'])
        self.assertEqual(with_future['provenance']['future_or_forming_excluded'],1)
        broken=bars[:300]+[replace(bar,timestamp=bar.timestamp+900) for bar in bars[300:]]
        labelled,_=_samples(broken,calculate_features(broken),4,900)
        self.assertFalse(any(row['index'] in range(296,300) for row in labelled))

    def test_nonoverlap_sampling_and_training_purge_are_explicit(self):
        bars=candles()
        labelled,independent=_samples(bars,calculate_features(bars),4,900)
        self.assertGreater(len(labelled),len(independent))
        for a,b in zip(independent,independent[1:]):
            self.assertLessEqual(a['label_end'],b['feature_at'])
        report,model=_evaluate(independent,300,420,900)
        self.assertEqual(report['test_count'],120)
        self.assertLess(report['train_label_end']+900,report['first_test_feature_at'])
        self.assertGreater(report['purged_rows'],0)
        self.assertEqual(model['count'],report['train_count'])

    def test_standardization_is_fitted_on_training_rows_only(self):
        rows=[{'x':[float(i)]*len(FEATURE_NAMES),'y':i%2,'feature_at':i*900,'label_end':(i+4)*900} for i in range(40)]
        before,model=_evaluate(rows,20,30,900)
        changed=deepcopy(rows)
        for row in changed[20:]:row['x']=[1e100]*len(FEATURE_NAMES)
        after,other=_evaluate(changed,20,30,900)
        self.assertEqual(model['means'],other['means'])
        self.assertEqual(model['scales'],other['scales'])
        self.assertEqual(model['weights'],other['weights'])
        self.assertLess(model['means'][0],20)

    def test_small_dataset_keeps_useful_scenarios_but_withholds_probability(self):
        bars=candles(500)
        result=analyze(bars,'M15','EURUSD','live',bars[-1].timestamp+900)
        self.assertEqual(result['status'],'insufficient_data')
        self.assertIsNone(result['prediction']['probability_up'])
        self.assertEqual(len(result['scenarios']),2)
        self.assertLess(result['levels']['support'],result['levels']['resistance'])
        self.assertFalse(result['execution_enabled'])
        json.dumps(result,allow_nan=False)

    def test_full_report_is_deterministic_purged_and_json_safe(self):
        bars=candles()
        now=bars[-1].timestamp+900
        result=analyze(bars,'M15','EURUSD','live',now)
        repeated=analyze(bars,'M15','EURUSD','live',now)
        self.assertEqual(result,repeated)
        self.assertEqual(result['status'],'research_only')
        self.assertGreaterEqual(result['validation']['test_count'],120)
        self.assertEqual(len(result['validation']['folds']),3)
        self.assertFalse(result['validation']['holdout_reused_for_training'])
        for split in result['validation']['folds']+[result['validation']['holdout']]:
            self.assertLess(split['train_label_end']+900,split['first_test_feature_at'])
            self.assertTrue(0<=split['metrics']['brier']<=1)
            self.assertGreaterEqual(split['metrics']['log_loss'],0)
        self.assertEqual(len(result['feature_importance']),len(FEATURE_NAMES))
        self.assertFalse(result['provenance']['trained_on_holdout'])
        json.dumps(result,allow_nan=False)

    def test_one_class_baseline_is_not_presented_as_a_reliable_prediction(self):
        bars=candles(flat=True)
        result=analyze(bars,'M15','FLAT','live',bars[-1].timestamp+900)
        self.assertEqual(result['validation_status'],'baseline_not_beaten')
        self.assertEqual(result['prediction']['direction'],'WITHHELD')
        self.assertIsNone(result['prediction']['probability_up'])
        metrics=result['validation']['holdout']['metrics']
        self.assertEqual(metrics,result['validation']['holdout']['baseline_metrics'])
        self.assertIsNone(metrics['balanced_accuracy'])

    def test_synthetic_and_stale_reports_never_claim_a_live_probability(self):
        bars=candles()
        now=bars[-1].timestamp+900
        practice=analyze(bars,'M15','EURUSD','SYNTHETIC DEMO',now)
        self.assertIsNone(practice['prediction']['probability_up'])
        self.assertIn('Synthetic',practice['prediction']['withheld_reason'])
        stale=analyze(bars,'M15','EURUSD','live',now+2701)
        self.assertIsNone(stale['prediction']['probability_up'])
        self.assertIn('stale',stale['prediction']['withheld_reason'])

    def test_metrics_have_known_values_and_no_false_single_class_balance(self):
        metrics=_metrics([0,1],[.25,.75])
        self.assertEqual(metrics['accuracy'],1)
        self.assertEqual(metrics['balanced_accuracy'],1)
        self.assertEqual(metrics['brier'],.0625)
        self.assertAlmostEqual(metrics['log_loss'],-math.log(.75),places=6)
        self.assertIsNone(_metrics([1,1],[.9,.8])['balanced_accuracy'])

    def test_bad_horizon_timeframe_order_and_alignment_are_rejected(self):
        bars=candles(250)
        for kwargs in ({'horizon_bars':True},{'horizon_bars':2},{'timeframe':'M2'},{'now':float('nan')}):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):analyze(bars,**kwargs)
        with self.assertRaises(ValueError):analyze(bars[::-1])
        with self.assertRaises(ValueError):analyze([replace(bars[0],timestamp=bars[0].timestamp+1)])

    def test_extreme_inputs_are_safely_withheld_not_nonfinite_output(self):
        rows=[Candle(BASE+i*900,1e300,1.00001e300,.99999e300,1e300,.1,1e308,'provider') for i in range(250)]
        result=analyze(rows,now=rows[-1].timestamp+900)
        self.assertIsNone(result['prediction']['probability_up'])
        json.dumps(result,allow_nan=False)


class ResearchPersistenceTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory(prefix='atlas-research-')
        self.addCleanup(directory.cleanup)
        self.store=Store(Path(directory.name)/'fixture.sqlite3')
        self.lab=ResearchLab(self.store)

    def test_runs_persist_provenance_and_state_never_retrains(self):
        bars=candles(500)
        now=bars[-1].timestamp+900
        result=self.lab.run({'symbol':'EURUSD'}, {'EURUSD':bars},source='CSV IMPORT',now=now)
        restored=ResearchLab(self.store)
        self.assertEqual(restored.state()['reports']['EURUSD'],result)
        with patch('trading_agent.research_ml.analyze',side_effect=AssertionError('unexpected retrain')):
            self.assertEqual(restored.state()['reports']['EURUSD'],result)
            self.lab.run({'symbol':'EURUSD'}, {'EURUSD':bars},source='CSV IMPORT',now=now+10)
        self.assertEqual(self.lab.state()['reports']['EURUSD']['last_requested_at'],now+10)
        self.assertEqual(self.store.events(1)[0]['kind'],'research')

    def test_cache_cannot_keep_prediction_fresh_after_history_ages(self):
        bars=candles(500)
        now=bars[-1].timestamp+900
        with patch('trading_agent.research_ml.analyze',wraps=analyze) as engine:
            self.lab.run({'symbol':'EURUSD'},{'EURUSD':bars},source='live',now=now)
            self.lab.run({'symbol':'EURUSD'},{'EURUSD':bars},source='live',now=now+1)
            self.lab.run({'symbol':'EURUSD'},{'EURUSD':bars},source='live',now=now+2701)
            self.assertEqual(engine.call_count,2)

    def test_invalid_payload_does_not_replace_existing_reports(self):
        before=self.lab.state()
        for payload in ({'symbol':'EURUSD','unknown':1},{'symbol':'EURUSD','refresh_history':'yes'},{'symbol':'NOPE'}):
            with self.assertRaises(ValueError):self.lab.run(payload,{'EURUSD':candles(250)})
        self.assertEqual(before,self.lab.state())

    def test_reading_cached_probability_withholds_stale_or_different_chart_context(self):
        bars=candles(500)
        now=bars[-1].timestamp+900
        report=analyze(bars,'M15','EURUSD','live',now)
        # Inject a stored numerical research estimate to test read-time guards;
        # this fixture makes no claim that the small dataset earned one.
        report['prediction'].update(direction='UP',probability_up=.6,withheld_reason='')
        self.store.put('research_reports',{'EURUSD':report})
        restored=ResearchLab(self.store)
        current=restored.state(now=now+10,timeframe='M15')['reports']['EURUSD']
        self.assertEqual(current['prediction']['probability_up'],.6)
        old=restored.state(now=now+1801,timeframe='M15')['reports']['EURUSD']
        self.assertIsNone(old['prediction']['probability_up'])
        self.assertIn('stale',old['prediction']['withheld_reason'])
        mismatch=restored.state(now=now+10,timeframe='H1')['reports']['EURUSD']
        self.assertIsNone(mismatch['prediction']['probability_up'])
        self.assertIn('different timeframe',mismatch['prediction']['withheld_reason'])
        self.assertEqual(self.store.get('research_reports')['EURUSD']['prediction']['probability_up'],.6)


if __name__=='__main__':unittest.main()
