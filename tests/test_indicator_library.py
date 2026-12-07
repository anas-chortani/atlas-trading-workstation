"""Hand-computed indicator fixtures, warmups, causality and finite arithmetic."""
from copy import deepcopy
from dataclasses import replace
import json
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from trading_agent.core import Candle
from trading_agent.indicators import extend_features, family_summary, catalog

BASE=1790006400//900*900


def bars(count=240,flat=False):
    return [Candle(BASE+i*900,100. if flat else 100.+i,
                   100. if flat else 101.+i,100. if flat else 99.+i,
                   100. if flat else 100.+i,.1) for i in range(count)]


def base(count):
    return [{'atr14':2.,'ema50':150.,'ema100':125.,'rsi14':60.,'macd_hist':.2} for _ in range(count)]


class IndicatorLibraryTests(unittest.TestCase):
    def test_known_sma_roc_cci_and_population_bands(self):
        rows=bars(210)
        features=extend_features(rows,base(len(rows)))
        at=features[19]
        self.assertEqual(at['sma20'],109.5)
        self.assertAlmostEqual(at['cci20'],9.5/(.015*5))
        deviation=math.sqrt(sum((i-9.5)**2 for i in range(20))/20)
        self.assertAlmostEqual(at['bollinger_upper20'],109.5+2*deviation)
        self.assertAlmostEqual(at['bollinger_lower20'],109.5-2*deviation)
        self.assertAlmostEqual(at['bollinger_bandwidth_pct'],100*4*deviation/109.5)
        self.assertAlmostEqual(features[10]['roc10'],10.)
        self.assertEqual(features[199]['sma200'],199.5)

    def test_stochastic_uses_fast_14_and_three_k_signal(self):
        rows=bars(20)
        features=extend_features(rows,base(len(rows)))
        self.assertIsNone(features[12]['stochastic_k14'])
        self.assertAlmostEqual(features[13]['stochastic_k14'],100*14/15)
        self.assertIsNone(features[14]['stochastic_d3'])
        self.assertAlmostEqual(features[15]['stochastic_d3'],100*14/15)

    def test_adx_wilder_seed_at_27_has_correct_direction(self):
        rows=bars(60)
        features=extend_features(rows,base(len(rows)))
        self.assertIsNone(features[13]['plus_di14'])
        self.assertAlmostEqual(features[14]['plus_di14'],50.)
        self.assertEqual(features[14]['minus_di14'],0.)
        self.assertIsNone(features[26]['adx14'])
        self.assertEqual(features[27]['adx14'],100.)
        self.assertEqual(features[-1]['adx14'],100.)
        # Mirror the same path, so negative movement takes the positive role.
        falling=[Candle(row.timestamp,400-row.open,400-row.low,400-row.high,400-row.close,.1) for row in rows]
        other=extend_features(falling,base(len(falling)))
        self.assertEqual(other[-1]['plus_di14'],0.)
        self.assertAlmostEqual(other[-1]['minus_di14'],50.)
        self.assertEqual(other[-1]['adx14'],100.)

    def test_flat_conventions_are_finite_and_neutral(self):
        rows=bars(flat=True)
        result=extend_features(rows,[{'atr14':0.} for _ in rows])
        last=result[-1]
        self.assertEqual(last['adx14'],0.)
        self.assertEqual(last['plus_di14'],0.)
        self.assertEqual(last['stochastic_k14'],50.)
        self.assertEqual(last['stochastic_d3'],50.)
        self.assertEqual(last['cci20'],0.)
        self.assertEqual(last['bollinger_bandwidth_pct'],0.)
        self.assertEqual(last['atr_pct'],0.)
        self.assertEqual(last['roc10'],0.)
        json.dumps(result,allow_nan=False)

    def test_donchian_current_and_prior_extremes_are_distinct(self):
        rows=bars(30)
        rows[-1]=replace(rows[-1],high=150.,close=145.)
        result=extend_features(rows,base(len(rows)))
        self.assertEqual(result[-1]['donchian_high20'],150.)
        self.assertEqual(result[-1]['prior_donchian_high20'],129.)
        self.assertEqual(result[-1]['donchian_low20'],109.)

    def test_warmups_causality_and_no_mutation(self):
        rows=bars()
        original=base(len(rows))
        snapshot=deepcopy(original)
        result=extend_features(rows,original)
        prefix=extend_features(rows[:150],original[:150])
        self.assertEqual(result[:150],prefix)
        self.assertEqual(original,snapshot)
        for key in ('sma20','cci20','bollinger_upper20','donchian_high20'):
            self.assertIsNone(result[18][key])
            self.assertIsNotNone(result[19][key])
        self.assertIsNone(result[48]['sma50'])
        self.assertIsNotNone(result[49]['sma50'])
        self.assertIsNone(result[198]['sma200'])
        self.assertIsNotNone(result[199]['sma200'])
        self.assertIsNone(result[19]['prior_donchian_high20'])
        self.assertIsNotNone(result[20]['prior_donchian_high20'])

    def test_summary_families_distinguish_strength_direction_and_volatility(self):
        rows=bars()
        result=extend_features(rows,base(len(rows)))
        summary=family_summary(result[-1],rows[-1].close)
        self.assertEqual([family['id'] for family in summary['families']],['trend','momentum','volatility'])
        self.assertEqual(summary['trend']['bias'],'BULLISH')
        self.assertEqual(summary['volatility']['bias'],'NEUTRAL')
        self.assertIn('not a confidence',summary['confluence']['label'])
        self.assertNotIn('win_rate',summary)
        json.dumps(summary,allow_nan=False)

    def test_library_extremes_are_json_safe_and_inputs_are_checked(self):
        rows=[Candle(BASE+i*900,1e308,1.1e308,.9e308,1e308,.1) for i in range(30)]
        result=extend_features(rows,[{'atr14':1e307} for _ in rows])
        json.dumps(result,allow_nan=False)
        tiny=[Candle(BASE+i*900,1e-300,1.00001e-300,.99999e-300,1e-300,.1) for i in range(30)]
        json.dumps(extend_features(tiny,[{'atr14':1e-305} for _ in tiny]),allow_nan=False)
        with self.assertRaises(ValueError):extend_features(rows,[])
        self.assertEqual(extend_features([],[]),[])
        with self.assertRaises(ValueError):family_summary([],1.)
        self.assertEqual(len(catalog()),3)


if __name__=='__main__':unittest.main()
