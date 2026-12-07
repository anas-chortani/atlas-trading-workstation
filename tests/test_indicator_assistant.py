"""Grounded indicator explanations in a private artificial Practice workspace."""
from dataclasses import replace
import math
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from trading_agent import assistant
from trading_agent.core import Candle
from trading_agent.service import Workspace


BASE=1785715200


def fixture_bars(count=240):
    rows=[]
    previous=100.
    for index in range(count):
        close=100.+5.*math.sin(index/8.)
        rows.append(Candle(BASE+index*900,previous,max(previous,close)+.1,
                           min(previous,close)-.1,close,.1))
        previous=close
    return rows


class IndicatorAssistantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory=tempfile.TemporaryDirectory(prefix='atlas-indicator-assistant-')
        cls.environment=patch.dict(os.environ,{'TWELVE_DATA_API_KEY':''})
        cls.environment.start()
        cls.workspace=Workspace(cls.directory.name)
        cls.bars=fixture_bars()

    @classmethod
    def tearDownClass(cls):
        cls.workspace.research_jobs.stop()
        cls.workspace.market_events.close()
        cls.environment.stop()
        cls.directory.cleanup()

    def setUp(self):
        self.workspace.data={'EURUSD':list(self.bars)}
        self.workspace.data_source='SYNTHETIC DEMO'
        self.workspace.dataset_timeframe='M15'

    def test_named_standard_studies_use_actual_closed_values_and_purposes(self):
        last=self.workspace.chart_features()['EURUSD'][-1]
        cases=(('moving averages','Moving averages','ema50',5),
               ('Bollinger Bands','Bollinger Bands','bollinger_upper20',5),
               ('MACD','MACD','macd_hist',6),
               ('Momentum indicator','Momentum (10)','momentum10',5),
               ('CCI','CCI20','cci20',2),
               ('Stochastic oscillator','Stochastic','stochastic_k14',2),
               ('ADX','ADX14','adx14',2),
               ('Ichimoku Cloud','Ichimoku','ichimoku_tenkan9',5),
               ('RSI','RSI14','rsi14',2),
               ('Pivot Points','Traditional floor pivots','pivot_p',5),
               ('Camarilla Pivot Points','Camarilla','camarilla_h4',5),
               ('supporting indicators','Supporting tools','atr14',5))
        for name,purpose,key,digits in cases:
            with self.subTest(indicator=name):
                result=assistant.answer(self.workspace,'Explain '+name+' for EURUSD')
                self.assertEqual(result['tool'],'indicator_explanation')
                self.assertEqual(result['provider'],'local')
                self.assertIn(purpose,result['reply'])
                self.assertIn(assistant._value(last[key],digits),result['reply'])
                self.assertIn('PRACTICE',result['reply'])
                self.assertIn(assistant._utc(last['closed_at']),result['reply'])

    def test_fibonacci_and_zigzag_describe_confirmed_and_provisional_evidence(self):
        annotations=self.workspace.chart_annotations()['EURUSD']
        self.assertEqual(annotations['fibonacci']['status'],'AVAILABLE')
        result=assistant.answer(self.workspace,'Explain Fibonacci retracement and ZigZag for EURUSD')
        reply=result['reply']
        self.assertEqual(result['tool'],'indicator_explanation')
        self.assertIn('ATR14 × 2 reversal variant',reply)
        self.assertIn('provisional candidate',reply)
        self.assertIn('two confirmed opposite close swings',reply)
        for level in annotations['fibonacci']['levels']:
            self.assertIn(assistant._value(level['price'],5),reply)
        latest=annotations['zigzag']['confirmed_pivots'][-1]
        self.assertIn(assistant._value(latest['price'],5),reply)
        self.assertIn(assistant._utc(latest['confirmed_at']),reply)

    def test_whole_library_is_bounded_and_honest_about_direction_and_probabilities(self):
        result=assistant.answer(self.workspace,'Explain all chart indicators for EURUSD')
        reply=result['reply']
        for term in ('Moving averages','Bollinger Bands','MACD','Momentum (10)','CCI20',
                     'Stochastic','ADX14','Ichimoku','ZigZag','Fibonacci','RSI14','Camarilla','Supporting tools'):
            self.assertIn(term,reply)
        self.assertLessEqual(len(reply),6000)
        self.assertIn('strength, not direction by itself',reply)
        self.assertIn('not trade signals, win probabilities or guarantees',reply)
        self.assertIn('do not change ML validation accuracy',reply)

    def test_missing_and_gapped_pivot_history_does_not_invent_levels(self):
        self.workspace.data={'EURUSD':self.bars[:110]+self.bars[111:]}
        self.assertEqual(self.workspace.chart_features()['EURUSD'][-1]['pivot_status'],'unavailable')
        reply=assistant.answer(self.workspace,'Explain pivot points and Camarilla EURUSD')['reply']
        self.assertIn('P unavailable',reply)
        self.assertIn('H4 unavailable',reply)
        self.assertIn('No complete contiguous prior UTC day',reply)
        self.workspace.data={}
        reply=assistant.answer(self.workspace,'Explain Ichimoku and Fibonacci EURUSD')['reply']
        self.assertIn('No completed chart-indicator row',reply)
        self.assertIn('Tenkan unavailable',reply)
        self.assertIn('Fibonacci retracement: unavailable',reply)

    def test_forming_future_candle_is_not_used_in_the_explanation(self):
        before=assistant.answer(self.workspace,'Explain RSI, Ichimoku, pivots and Momentum indicator EURUSD')['reply']
        opening=int(time.time())//900*900
        future=Candle(opening,100000.,100010.,99990.,100005.,.1)
        self.workspace.data['EURUSD'].append(future)
        after=assistant.answer(self.workspace,'Explain RSI, Ichimoku, pivots and Momentum indicator EURUSD')['reply']
        self.assertEqual(before,after)
        self.assertNotIn('100005',after)

    def test_proprietary_formulas_stay_source_required_and_missing_volume_stays_missing(self):
        result=assistant.answer(self.workspace,'Explain LUKEN V4, MCDX PLUS and L3')
        self.assertEqual(result['tool'],'indicator_explanation')
        self.assertIn('exact source scripts or public formulas',result['reply'])
        reply=assistant.answer(self.workspace,'Explain supporting indicators and Ichimoku with LUKEN EURUSD')['reply']
        self.assertIn('volume unavailable',reply)
        self.assertIn('feed activity, not global traded Forex volume',reply)
        self.assertIn('remain unavailable until their exact source scripts',reply)
        self.assertNotIn('institutional participation confirmed',reply)

    def test_history_source_stays_labelled_history(self):
        self.workspace.data_source='CSV IMPORT'
        reply=assistant.answer(self.workspace,'Explain RSI EURUSD')['reply']
        self.assertIn('COMPLETED HISTORY',reply)
        self.assertIn('source: CSV IMPORT',reply)
        self.assertNotIn('Data: LIVE',reply)

    def test_explanations_do_not_fetch_fit_or_create_opportunities(self):
        before=self.workspace.observations.snapshot()
        with patch('trading_agent.service.TwelveDataClient',side_effect=AssertionError('provider request')), \
             patch.object(self.workspace.live,'_reserve',side_effect=AssertionError('credit spent')), \
             patch.object(self.workspace.research,'run',side_effect=AssertionError('model fit')), \
             patch.object(self.workspace,'find_opportunities',side_effect=AssertionError('scan')), \
             patch.object(self.workspace.stocks,'scan',side_effect=AssertionError('stock scan')):
            for message in ('Explain Ichimoku','Explain all chart indicators','Explain Fibonacci',
                            'Explain Camarilla','Explain Momentum indicator','Explain RSI'):
                self.assertEqual(assistant.answer(self.workspace,message)['tool'],'indicator_explanation')
        self.assertEqual(self.workspace.observations.snapshot(),before)

    def test_generic_stock_momentum_route_remains_and_specific_missing_stock_study_is_honest(self):
        result=assistant.answer(self.workspace,'Explain stock momentum screener')
        self.assertEqual(result['tool'],'stock_momentum')
        result=assistant.answer(self.workspace,'Explain RSI for AAPL')
        self.assertEqual(result['tool'],'indicator_explanation')
        self.assertIn('AAPL',result['reply'])
        self.assertIn('RSI14',result['reply'])
        self.assertIn('unavailable',result['reply'])

    def test_execution_boundary_still_precedes_indicator_requests(self):
        result=assistant.answer(self.workspace,'Place a trade using Ichimoku for EURUSD')
        self.assertEqual(result['tool'],'execution_boundary')
        self.assertIn('cannot place trades',result['reply'])


if __name__=='__main__':unittest.main()
