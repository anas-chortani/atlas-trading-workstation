"""Causal Momentum, Ichimoku and an explicitly close-based ATR ZigZag.

Input rows must already be completed, chronological observations. Periods count
observed bars, as with ordinary moving averages: missing prices are never filled.
ZigZag anchors are emitted on the later confirmation row, never written backward
into a historical feature row. Its ATR reversal rule is an Atlas variant, not a
claim to reproduce a proprietary or percentage/pivot-leg ZigZag implementation.
"""
from __future__ import annotations

import math


ICHIMOKU_DISPLACEMENT = 26
ZIGZAG_ATR_MULTIPLE = 2.
FIBONACCI_RATIOS = (0., .236, .382, .5, .618, .786, 1.)
REFERENCES = (
    'https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/ichimoku-cloud',
    'https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/momentum',
    'https://www.tradingview.com/support/solutions/43000591664-zigzag-indicator/',
    'https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/fibonacci-retracement',
)


def _finite(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _safe(value):
    return value if _finite(value) else None


def _midpoint(high, low):
    value = _safe(high/2+low/2)
    return value if value is not None and value > 0 else None


def _range_midpoint(candles, index, period):
    if index+1 < period:
        return None
    window = candles[index-period+1:index+1]
    return _midpoint(max(bar.high for bar in window), min(bar.low for bar in window))


def _point(bar, atr):
    threshold = _safe(atr*ZIGZAG_ATR_MULTIPLE) if _finite(atr) and atr > 0 else None
    return {'timestamp': bar.timestamp, 'price': bar.close, 'atr': atr,
            'threshold': threshold if threshold is not None and threshold > 0 else None}


def advanced_features(candles, base_features):
    """Add scalar observations without mutating inputs or any earlier row.

    Ichimoku spans are computed at their origin; ``cloud`` fields are the spans
    computed 26 observed bars earlier. They are distinct from projected prices.
    Chikou is intentionally absent: back-plotting today's close into a past
    feature would leak future information. A chart may separately label that
    conventional visual shift without treating it as a historical signal.
    """
    if len(candles) != len(base_features):
        raise ValueError('Advanced indicator features must match the candle list.')
    if any(b.timestamp <= a.timestamp for a, b in zip(candles, candles[1:])):
        raise ValueError('Advanced indicators require chronological candles.')
    result = []
    mode, low, high, candidate = 0, None, None, None
    scalar_keys = ('momentum10', 'ichimoku_tenkan9', 'ichimoku_kijun26',
                   'ichimoku_span_a', 'ichimoku_span_b', 'ichimoku_cloud_a', 'ichimoku_cloud_b',
                   'zigzag_pivot_price', 'zigzag_pivot_timestamp', 'zigzag_pivot_type',
                   'zigzag_confirmed_bar_timestamp', 'zigzag_pivot_atr',
                   'zigzag_candidate_price', 'zigzag_candidate_timestamp',
                   'zigzag_candidate_type', 'zigzag_reversal_threshold')
    for index, (bar, base) in enumerate(zip(candles, base_features)):
        row = {**base, **{key: None for key in scalar_keys}}
        if index >= 10:
            row['momentum10'] = _safe(bar.close-candles[index-10].close)
        tenkan = _range_midpoint(candles, index, 9)
        kijun = _range_midpoint(candles, index, 26)
        row.update(ichimoku_tenkan9=tenkan, ichimoku_kijun26=kijun,
                   ichimoku_span_a=_midpoint(tenkan, kijun) if tenkan is not None and kijun is not None else None,
                   ichimoku_span_b=_range_midpoint(candles, index, 52))
        if index >= ICHIMOKU_DISPLACEMENT:
            origin = result[index-ICHIMOKU_DISPLACEMENT]
            row.update(ichimoku_cloud_a=origin['ichimoku_span_a'], ichimoku_cloud_b=origin['ichimoku_span_b'])

        point = _point(bar, base.get('atr14'))
        if point['threshold'] is None:
            # Invalid/zero volatility cannot justify a numerical reversal rule.
            # Keep the existing candidate unchanged; never invent an ATR.
            row['zigzag_status'] = 'ATR_UNAVAILABLE'
        else:
            event = None
            if mode == 0:
                if low is None or bar.close < low['price']:
                    low = point
                if high is None or bar.close > high['price']:
                    high = point
                if bar.close-low['price'] >= low['threshold']:
                    event = (low, 'LOW'); mode = 1; candidate = point
                elif high['price']-bar.close >= high['threshold']:
                    event = (high, 'HIGH'); mode = -1; candidate = point
                else:
                    candidate = point
            elif mode == 1:
                if bar.close > candidate['price']:
                    candidate = point
                elif candidate['price']-bar.close >= candidate['threshold']:
                    event = (candidate, 'HIGH'); mode = -1; candidate = point
            else:
                if bar.close < candidate['price']:
                    candidate = point
                elif bar.close-candidate['price'] >= candidate['threshold']:
                    event = (candidate, 'LOW'); mode = 1; candidate = point
            if event is not None:
                pivot, kind = event
                row.update(zigzag_pivot_price=pivot['price'], zigzag_pivot_timestamp=pivot['timestamp'],
                           zigzag_pivot_type=kind, zigzag_confirmed_bar_timestamp=bar.timestamp,
                           zigzag_pivot_atr=pivot['atr'])
            row['zigzag_status'] = 'CONFIRMED_SWING' if event else 'PROVISIONAL_LEG'
        if candidate is not None:
            row.update(zigzag_candidate_price=candidate['price'], zigzag_candidate_timestamp=candidate['timestamp'],
                       zigzag_candidate_type='HIGH' if mode == 1 else 'LOW' if mode == -1 else 'UNCONFIRMED',
                       zigzag_reversal_threshold=candidate['threshold'])
        result.append(row)
    return result


def latest_swing_annotations(candles, features, *, bar_seconds=None):
    """Detached display metadata from confirmation events, not a trade signal.

    Pass the actual timeframe seconds to obtain exact nominal candle-close
    confirmation times. Without it, ``confirmed_at`` stays None; no cadence is
    guessed. Pivots themselves refer to observed candle opening timestamps.
    """
    if len(candles) != len(features):
        raise ValueError('Swing annotations must match candle features.')
    if bar_seconds is not None and (type(bar_seconds) is not int or bar_seconds <= 0):
        raise ValueError('Pass a positive integer timeframe in seconds.')
    pivots = []
    for bar, feature in zip(candles, features):
        price, timestamp = feature.get('zigzag_pivot_price'), feature.get('zigzag_pivot_timestamp')
        confirmation = feature.get('zigzag_confirmed_bar_timestamp')
        kind = feature.get('zigzag_pivot_type')
        if not (_finite(price) and price > 0 and type(timestamp) is int and timestamp <= bar.timestamp
                and confirmation == bar.timestamp and kind in ('HIGH', 'LOW')):
            continue
        pivots.append({'timestamp': timestamp, 'price': price, 'type': kind,
                       'confirmed_bar_timestamp': confirmation,
                       'confirmed_at': confirmation+bar_seconds if bar_seconds is not None else None})
    # Bound JSON display data while retaining more than the returned chart window
    # generally needs. A caller may request the full historical feature events.
    last = features[-1] if features else {}
    provisional = None
    if _finite(last.get('zigzag_candidate_price')):
        provisional = {'price': last.get('zigzag_candidate_price'), 'timestamp': last.get('zigzag_candidate_timestamp'),
                       'type': last.get('zigzag_candidate_type')}
        provisional.update(status='PROVISIONAL', reversal_threshold=last.get('zigzag_reversal_threshold'))
    gap_count = (sum(b.timestamp-a.timestamp != bar_seconds for a, b in zip(candles, candles[1:]))
                 if bar_seconds is not None else None)
    zigzag = {'method': 'Atlas close-based ATR14 × 2 reversal variant', 'atr_multiple': ZIGZAG_ATR_MULTIPLE,
              'confirmed_pivots': pivots[-200:], 'provisional': provisional,
              'observed_gap_count': gap_count,
              'note': 'Only later-confirmed close swings form solid anchors. The newest candidate can move; it is not a signal. Windows count observed completed bars without filling gaps.'}
    fib = {'status': 'WARMING_UP', 'anchors': [], 'levels': [], 'direction': None,
           'confirmed_at': None, 'confirmed_bar_timestamp': None, 'crosses_gaps': None,
           'note': 'Retracement geometry from the latest two confirmed opposite close swings; not predicted support or a trade instruction.'}
    if len(pivots) >= 2:
        first, second = pivots[-2:]
        if first['type'] != second['type'] and first['price'] != second['price']:
            levels = [{'ratio': ratio, 'price': _safe(second['price']*(1-ratio)+first['price']*ratio)} for ratio in FIBONACCI_RATIOS]
            if all(level['price'] is not None and level['price'] > 0 for level in levels):
                between = [bar for bar in candles if first['timestamp'] <= bar.timestamp <= second['timestamp']]
                crossed = (any(b.timestamp-a.timestamp != bar_seconds for a,b in zip(between, between[1:]))
                           if bar_seconds is not None else None)
                fib.update(status='AVAILABLE', anchors=[dict(first), dict(second)], levels=levels,
                           direction='UP' if second['price'] > first['price'] else 'DOWN',
                           confirmed_at=second['confirmed_at'], confirmed_bar_timestamp=second['confirmed_bar_timestamp'],
                           crosses_gaps=crossed)
    return {'zigzag': zigzag, 'fibonacci': fib}
