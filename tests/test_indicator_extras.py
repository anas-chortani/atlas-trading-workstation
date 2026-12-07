"""Hand-computed causal indicator fixtures; no provider or active database."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from trading_agent.core import Candle
from trading_agent.indicator_extras import advanced_features, latest_swing_annotations

BASE=1790006400//900*900


def bars(values):
    return [Candle(BASE+index*900,value,value+1,value-1,value,.1) for index,value in enumerate(values)]


def features(rows, atr=2.):
    return [{'atr14':atr,'existing_key':index} for index,_ in enumerate(rows)]


class AdvancedIndicatorTests(unittest.TestCase):
    def test_momentum_is_price_difference_not_percentage_rate_of_change(self):
        rows=bars([100.+index for index in range(90)])
        result=advanced_features(rows,features(rows))
        self.assertIsNone(result[9]['momentum10'])
        self.assertEqual(result[10]['momentum10'],10.)
        falling=bars([200.-index for index in range(30)])
        self.assertEqual(advanced_features(falling,features(falling))[-1]['momentum10'],-10.)
        flat=bars([100.]*20)
        self.assertEqual(advanced_features(flat,features(flat))[-1]['momentum10'],0.)

    def test_ichimoku_known_ranges_and_displacement(self):
        rows=bars([100.+index for index in range(100)])
        result=advanced_features(rows,features(rows))
        self.assertIsNone(result[7]['ichimoku_tenkan9'])
        self.assertEqual(result[8]['ichimoku_tenkan9'],104.)
        self.assertIsNone(result[24]['ichimoku_kijun26'])
        self.assertEqual(result[25]['ichimoku_kijun26'],112.5)
        self.assertEqual(result[25]['ichimoku_tenkan9'],121.)
        self.assertEqual(result[25]['ichimoku_span_a'],116.75)
        self.assertIsNone(result[50]['ichimoku_span_b'])
        self.assertEqual(result[51]['ichimoku_span_b'],125.5)
        self.assertIsNone(result[50]['ichimoku_cloud_a'])
        self.assertEqual(result[51]['ichimoku_cloud_a'],result[25]['ichimoku_span_a'])
        self.assertIsNone(result[76]['ichimoku_cloud_b'])
        self.assertEqual(result[77]['ichimoku_cloud_b'],125.5)
        self.assertFalse(any('chikou' in key for key in result[-1]))

    def test_confirmed_zigzag_never_backwrites_pivot_to_earlier_feature(self):
        rows=bars([100.,101.,104.,106.,105.,102.,100.,103.,106.])
        result=advanced_features(rows,features(rows))
        events=[(index,row['zigzag_pivot_type'],row['zigzag_pivot_price'],row['zigzag_pivot_timestamp'])
                for index,row in enumerate(result) if row['zigzag_pivot_type']]
        self.assertEqual(events,[(2,'LOW',100.,rows[0].timestamp),(5,'HIGH',106.,rows[3].timestamp),
                                 (8,'LOW',100.,rows[6].timestamp)])
        self.assertIsNone(result[3]['zigzag_pivot_price'])
        self.assertEqual(result[5]['zigzag_confirmed_bar_timestamp'],rows[5].timestamp)
        self.assertEqual(result[5]['zigzag_pivot_atr'],2.)
        self.assertEqual(result[-1]['zigzag_candidate_type'],'HIGH')
        self.assertEqual(result[-1]['zigzag_reversal_threshold'],4.)

    def test_pivot_threshold_is_frozen_at_extreme_not_retrofit_to_later_volatility(self):
        rows=bars([100.,104.,106.,105.,102.])
        base=features(rows)
        base[-2]['atr14']=base[-1]['atr14']=100.
        result=advanced_features(rows,base)
        self.assertEqual(result[-1]['zigzag_pivot_type'],'HIGH')
        self.assertEqual(result[-1]['zigzag_pivot_price'],106.)
        self.assertEqual(result[-1]['zigzag_pivot_atr'],2.)

    def test_fibonacci_needs_two_confirmed_anchors_and_matches_geometry(self):
        rows=bars([100.,101.,104.,106.,105.,102.,100.,103.,106.])
        result=advanced_features(rows,features(rows))
        early=latest_swing_annotations(rows[:5],result[:5],bar_seconds=900)
        self.assertEqual(early['fibonacci']['status'],'WARMING_UP')
        self.assertEqual(early['fibonacci']['levels'],[])
        up=latest_swing_annotations(rows[:6],result[:6],bar_seconds=900)['fibonacci']
        self.assertEqual(up['direction'],'UP')
        levels={level['ratio']:level['price'] for level in up['levels']}
        self.assertEqual(levels[0.],106.)
        self.assertEqual(levels[.5],103.)
        self.assertEqual(levels[1.],100.)
        self.assertAlmostEqual(levels[.618],106-6*.618)
        self.assertEqual(up['confirmed_at'],rows[5].timestamp+900)
        down=latest_swing_annotations(rows,result,bar_seconds=900)['fibonacci']
        self.assertEqual(down['direction'],'DOWN')
        self.assertEqual(down['anchors'][-1]['price'],100.)
        self.assertEqual(down['levels'][0]['price'],100.)
        self.assertEqual(down['levels'][-1]['price'],106.)

    def test_every_prefix_is_identical_and_inputs_are_not_mutated(self):
        rows=bars([100.+(index%11)*2 for index in range(110)])
        base=features(rows);before=deepcopy(base)
        result=advanced_features(rows,base)
        for count in (1,8,10,26,52,78,100):
            self.assertEqual(advanced_features(rows[:count],base[:count]),result[:count])
        self.assertEqual(base,before)

    def test_annotations_have_true_close_time_only_when_cadence_is_supplied(self):
        rows=bars([100.,104.,106.,102.]); result=advanced_features(rows,features(rows))
        generic=latest_swing_annotations(rows,result)
        self.assertIsNone(generic['zigzag']['confirmed_pivots'][0]['confirmed_at'])
        actual=latest_swing_annotations(rows,result,bar_seconds=900)
        for point in actual['zigzag']['confirmed_pivots']:
            self.assertEqual(point['confirmed_at'],point['confirmed_bar_timestamp']+900)
            self.assertLessEqual(point['timestamp'],point['confirmed_bar_timestamp'])

    def test_gaps_are_observed_and_not_filled_or_falsely_claimed_contiguous(self):
        rows=bars([100.,104.,106.,102.,100.,104.])
        rows=rows[:2]+[replace(row,timestamp=row.timestamp+900) for row in rows[2:]]
        result=advanced_features(rows,features(rows))
        annotations=latest_swing_annotations(rows,result,bar_seconds=900)
        self.assertEqual(len(result),len(rows))
        self.assertEqual(annotations['zigzag']['observed_gap_count'],1)
        first=latest_swing_annotations(rows[:4],result[:4],bar_seconds=900)
        self.assertTrue(first['fibonacci']['crosses_gaps'])
        self.assertTrue(all(point['timestamp'] in {bar.timestamp for bar in rows}
                            for point in annotations['zigzag']['confirmed_pivots']))

    def test_missing_or_zero_atr_keeps_swing_levels_unavailable(self):
        rows=bars([100.+index for index in range(100)])
        for atr in (None,0.):
            result=advanced_features(rows,features(rows,atr))
            self.assertTrue(all(row['zigzag_pivot_price'] is None for row in result))
            self.assertEqual(latest_swing_annotations(rows,result)['fibonacci']['status'],'WARMING_UP')

    def test_extreme_finite_prices_never_create_nonfinite_json(self):
        rows=[Candle(BASE+index*900,1e308,1e308,1e308,1e308,0.) for index in range(100)]
        result=advanced_features(rows,features(rows,1e308))
        self.assertEqual(result[-1]['ichimoku_span_b'],1e308)
        self.assertIsNone(result[-1]['zigzag_reversal_threshold'])
        json.dumps(result,allow_nan=False)
        json.dumps(latest_swing_annotations(rows,result,bar_seconds=900),allow_nan=False)

    def test_annotation_metadata_is_detached_and_invalid_inputs_are_rejected(self):
        rows=bars([100.,104.,106.,102.]);result=advanced_features(rows,features(rows))
        first=latest_swing_annotations(rows,result,bar_seconds=900)
        first['zigzag']['confirmed_pivots'][0]['price']=-1
        self.assertGreater(latest_swing_annotations(rows,result,bar_seconds=900)['zigzag']['confirmed_pivots'][0]['price'],0)
        with self.assertRaises(ValueError):advanced_features(rows,[])
        with self.assertRaises(ValueError):advanced_features(rows[::-1],features(rows))
        with self.assertRaises(ValueError):latest_swing_annotations(rows,result,bar_seconds=True)
        self.assertEqual(advanced_features([],[]),[])


if __name__=='__main__':unittest.main()
