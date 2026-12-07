"""Causal pivot/session tests using artificial OHLC, not market performance."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from trading_agent.core import Candle
from trading_agent.pivot_points import DAY, LEVEL_KEYS, pivot_features, pivot_levels


MONDAY = int(datetime(2026, 11, 9, tzinfo=timezone.utc).timestamp())


def full_day(opening=MONDAY, seconds=3600, *, high=110., low=90., close=105.):
    return [Candle(opening + index * seconds, 100., high, low, close)
            for index in range(DAY // seconds)]


class PivotLevelTests(unittest.TestCase):
    def test_traditional_floor_and_camarilla_hand_values(self):
        values = pivot_levels(110., 90., 105.)
        point = 305. / 3
        self.assertAlmostEqual(values['pivot_p'], point)
        self.assertAlmostEqual(values['pivot_r1'], 2 * point - 90.)
        self.assertAlmostEqual(values['pivot_s1'], 2 * point - 110.)
        self.assertAlmostEqual(values['pivot_r2'], point + 20.)
        self.assertAlmostEqual(values['pivot_s2'], point - 20.)
        self.assertAlmostEqual(values['pivot_r3'], 110. + 2 * (point - 90.))
        self.assertAlmostEqual(values['pivot_s3'], 90. - 2 * (110. - point))
        for level, divisor in enumerate((12, 6, 4, 2), start=1):
            self.assertAlmostEqual(values[f'camarilla_h{level}'], 105. + 22. / divisor)
            self.assertAlmostEqual(values[f'camarilla_l{level}'], 105. - 22. / divisor)

    def test_flat_day_all_levels_equal_close(self):
        self.assertEqual(set(pivot_levels(100., 100., 100.).values()), {100.})

    def test_extreme_values_are_json_safe_and_representable_camarilla_survives(self):
        values = pivot_levels(1.7e308, 1e-300, 1e307)
        json.dumps(values, allow_nan=False)
        self.assertIsNone(values['pivot_r3'])
        self.assertIsNotNone(values['camarilla_h4'])
        self.assertGreater(values['camarilla_h4'], values['camarilla_h3'])

    def test_invalid_inputs_rejected(self):
        for values in ((100, 110, 105), (110, -1, 100), (110, 90, 120), (True, 1, 1), (float('nan'), 1, 1)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                pivot_levels(*values)


class PivotSessionTests(unittest.TestCase):
    def test_intraday_prior_day_only_with_complete_metadata(self):
        first = full_day()
        second = full_day(MONDAY + DAY, high=130., low=80., close=120.)
        result = pivot_features(first + second, 'H1', now=MONDAY + 2 * DAY)
        self.assertTrue(all(row['pivot_status'] == 'unavailable' for row in result[:24]))
        expected = pivot_levels(110., 90., 105.)
        for row in result[24:]:
            self.assertEqual({key: row[key] for key in LEVEL_KEYS}, expected)
            self.assertEqual(row['pivot_status'], 'available')
            self.assertEqual(row['pivot_context']['period_start'], MONDAY)
            self.assertEqual(row['pivot_context']['period_end'], MONDAY + DAY)
            self.assertEqual(row['pivot_context']['available_at'], MONDAY + DAY)
            self.assertEqual(row['pivot_context']['for_session_start'], MONDAY + DAY)
            self.assertFalse(row['pivot_context']['carried_over_weekend'])

    def test_forming_reference_bar_never_completes_prior_session_early(self):
        rows = full_day()
        result = pivot_features(rows, 'H1', now=MONDAY + DAY - 1)
        self.assertEqual(result[-1]['pivot_status'], 'forming')
        self.assertTrue(all(row['pivot_p'] is None for row in result))

    def test_missing_or_partial_prior_day_is_not_repaired(self):
        rows = full_day()[1:] + full_day(MONDAY + DAY)
        result = pivot_features(rows, 'H1', now=MONDAY + 2 * DAY)
        self.assertEqual(result[-1]['pivot_status'], 'unavailable')
        self.assertIsNone(result[-1]['pivot_context']['reference_high'])
        self.assertIn('partial', result[-1]['pivot_context']['unavailable_reason'].lower())
        missing = full_day()[:5] + full_day()[6:] + full_day(MONDAY + DAY)
        self.assertIsNone(pivot_features(missing, 'H1', now=MONDAY + 2 * DAY)[-1]['pivot_p'])

    def test_short_one_minute_history_explicitly_unavailable(self):
        rows = full_day(seconds=60)[-300:]
        last = pivot_features(rows, 'M1', now=MONDAY + DAY)[-1]
        self.assertEqual(last['pivot_status'], 'unavailable')
        self.assertIsNone(last['camarilla_h4'])

    def test_friday_carry_to_monday_only(self):
        friday = MONDAY - 3 * DAY
        rows = full_day(friday) + full_day(MONDAY)
        result = pivot_features(rows, 'H1', now=MONDAY + DAY)
        self.assertEqual(result[-1]['pivot_status'], 'available')
        self.assertTrue(result[-1]['pivot_context']['carried_over_weekend'])
        self.assertEqual(result[-1]['pivot_context']['period_start'], friday)
        # Tuesday may not use Friday if Monday is missing.
        skipped = full_day(friday) + full_day(MONDAY + DAY)
        self.assertEqual(pivot_features(skipped, 'H1', now=MONDAY + 2 * DAY)[-1]['pivot_status'], 'unavailable')

    def test_complete_sunday_preferred_over_friday(self):
        rows = full_day(MONDAY - 3 * DAY) + full_day(MONDAY - DAY, high=120.) + full_day(MONDAY)
        last = pivot_features(rows, 'H1', now=MONDAY + DAY)[-1]
        self.assertEqual(last['pivot_context']['period_start'], MONDAY - DAY)
        self.assertFalse(last['pivot_context']['carried_over_weekend'])

    def test_daily_uses_previous_observed_candle_and_labels_date_keys(self):
        rows = [Candle(MONDAY - 3 * DAY, 100., 110., 90., 105.),
                Candle(MONDAY, 105., 120., 95., 115.)]
        result = pivot_features(rows, 'D1', now=MONDAY + DAY)
        self.assertEqual(result[0]['pivot_status'], 'unavailable')
        self.assertEqual(result[1]['pivot_p'], pivot_levels(110., 90., 105.)['pivot_p'])
        self.assertEqual(result[1]['pivot_context']['basis'], 'prior_observed_daily_candle')
        self.assertIn('date keys', result[1]['pivot_context']['session_policy'])

    def test_prefix_causality_and_returned_cache_values_detached(self):
        rows = full_day() + full_day(MONDAY + DAY)
        prefix = rows[:31]
        now = prefix[-1].timestamp + 3600
        before = pivot_features(prefix, 'H1', now=now)
        after = pivot_features(rows, 'H1', now=MONDAY + 2 * DAY)
        self.assertEqual(before, after[:31])
        altered = deepcopy(before)
        before[-1]['pivot_context']['reference_high'] = -1
        before[-1]['pivot_p'] = -1
        self.assertEqual(pivot_features(prefix, 'H1', now=now), altered)

    def test_future_rows_aligned_and_excluded_without_changing_completed_rows(self):
        rows = full_day() + full_day(MONDAY + DAY)
        now = MONDAY + DAY + 3 * 3600
        result = pivot_features(rows, 'H1', now=now)
        self.assertEqual(len(result), len(rows))
        self.assertEqual(result[:27], pivot_features(rows[:27], 'H1', now=now))
        self.assertTrue(all(row['pivot_status'] == 'forming' and row['pivot_p'] is None for row in result[27:]))

    def test_supported_timeframes_have_exact_daily_constituents(self):
        for tf, seconds in (('M1', 60), ('M5', 300), ('M15', 900), ('M30', 1800), ('H1', 3600), ('H4', 14400)):
            with self.subTest(timeframe=tf):
                rows = full_day(seconds=seconds) + full_day(MONDAY + DAY, seconds)
                result = pivot_features(rows, tf, now=MONDAY + 2 * DAY)
                self.assertEqual(result[-1]['pivot_p'], pivot_levels(110., 90., 105.)['pivot_p'])

    def test_bad_time_alignment_order_and_clock_rejected(self):
        rows = full_day()
        for tf in ('M2', True, None):
            with self.subTest(tf=tf), self.assertRaises(ValueError):
                pivot_features(rows, tf, now=MONDAY + DAY)
        for now in (0, True, float('nan'), float('inf')):
            with self.subTest(now=now), self.assertRaises(ValueError):
                pivot_features(rows, 'H1', now=now)
        for bad in (rows[::-1], rows + [rows[-1]], [replace(rows[0], timestamp=rows[0].timestamp + 1)]):
            with self.assertRaises(ValueError):
                pivot_features(bad, 'H1', now=MONDAY + DAY)
        self.assertEqual(pivot_features([], 'H1', now=MONDAY + DAY), [])

    def test_numeric_limit_status_keeps_finite_json(self):
        rows = full_day(high=1.7e308, low=1e-300, close=1e307) + full_day(MONDAY + DAY)
        result = pivot_features(rows, 'H1', now=MONDAY + 2 * DAY)
        self.assertEqual(result[-1]['pivot_status'], 'numeric_limits')
        json.dumps(result, allow_nan=False)

    def test_cached_daily_reference_supplies_short_intraday_history(self):
        opening = MONDAY + DAY
        rows = full_day(opening, seconds=60)[:300]
        daily = [Candle(MONDAY, 100., 110., 90., 105.)]
        result = pivot_features(rows, 'M1', now=opening + 300 * 60, daily_candles=daily)
        self.assertEqual(result[0]['pivot_p'], pivot_levels(110., 90., 105.)['pivot_p'])
        self.assertTrue(all(row['pivot_status'] == 'available' for row in result))
        context = result[0]['pivot_context']
        self.assertEqual(context['basis'], 'cached_completed_daily_candle')
        self.assertEqual(context['available_at'], opening)
        self.assertIn('may differ', context['session_policy'])

    def test_complete_intraday_reference_wins_over_differing_daily_feed(self):
        rows = full_day() + full_day(MONDAY + DAY)
        daily = [Candle(MONDAY, 100., 120., 80., 100.)]
        result = pivot_features(rows, 'H1', now=MONDAY + 2 * DAY, daily_candles=daily)
        self.assertEqual(result[-1]['pivot_p'], pivot_levels(110., 90., 105.)['pivot_p'])
        self.assertEqual(result[-1]['pivot_context']['basis'], 'complete_previous_utc_day')

    def test_cached_daily_future_values_never_change_earlier_features(self):
        friday = Candle(MONDAY - 3 * DAY, 100., 110., 90., 105.)
        monday = Candle(MONDAY, 100., 130., 80., 120.)
        rows = full_day()
        before = pivot_features(rows, 'H1', now=MONDAY + DAY, daily_candles=[friday])
        after = pivot_features(rows, 'H1', now=MONDAY + DAY,
                               daily_candles=[friday, monday])
        self.assertEqual(before, after)
        changed = replace(monday, high=999., low=1., close=500.)
        self.assertEqual(before, pivot_features(rows, 'H1', now=MONDAY + DAY,
                                               daily_candles=[friday, changed]))
        self.assertEqual(after[-1]['pivot_context']['basis'], 'cached_completed_daily_candle')
        self.assertTrue(after[-1]['pivot_context']['carried_over_weekend'])

    def test_incomplete_or_wrong_cached_daily_session_does_not_backfill(self):
        rows = full_day()[:5]
        current_daily = [Candle(MONDAY, 100., 120., 90., 110.)]
        now = MONDAY + 5 * 3600
        # The only cached daily bar is still forming and belongs to this day.
        result = pivot_features(rows, 'H1', now=now, daily_candles=current_daily)
        self.assertTrue(all(row['pivot_status'] == 'unavailable' for row in result))
        # A Friday cache must not silently bridge a missing Monday into Tuesday.
        friday = [Candle(MONDAY - 3 * DAY, 100., 110., 90., 105.)]
        tuesday = full_day(MONDAY + DAY)[:1]
        self.assertEqual(pivot_features(tuesday, 'H1', now=MONDAY + DAY + 3600,
                                       daily_candles=friday)[0]['pivot_status'], 'unavailable')

    def test_cached_daily_content_is_in_cache_identity_and_detached(self):
        rows = full_day(MONDAY + DAY)[:2]
        first = [Candle(MONDAY, 100., 110., 90., 105.)]
        second = [Candle(MONDAY, 100., 120., 90., 110.)]
        now = MONDAY + DAY + 2 * 3600
        before = pivot_features(rows, 'H1', now=now, daily_candles=first)
        after = pivot_features(rows, 'H1', now=now, daily_candles=second)
        self.assertNotEqual(before[-1]['pivot_p'], after[-1]['pivot_p'])
        before[-1]['pivot_context']['reference_high'] = -1
        self.assertEqual(pivot_features(rows, 'H1', now=now, daily_candles=first)[-1]
                         ['pivot_context']['reference_high'], 110.)

    def test_invalid_cached_daily_reference_rejected(self):
        rows = full_day()[:1]
        for cached in ('not-a-list', [rows[1] if len(rows) > 1 else replace(rows[0], timestamp=MONDAY + 3600)],
                       [Candle(MONDAY, 100., 110., 90., 105.)] * 2):
            with self.subTest(cached=cached), self.assertRaises(ValueError):
                pivot_features(rows, 'H1', now=MONDAY + DAY, daily_candles=cached)


if __name__ == '__main__':
    unittest.main()
