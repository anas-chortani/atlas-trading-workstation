"""Causal floor and Camarilla pivots from genuinely completed sessions.

Intraday charts use complete UTC days reconstructed from observed OHLC, never
the high/low of a partial day. An explicitly supplied, genuinely cached completed
D1 candle may supply missing history; no network request is made. Its provenance
is distinct because provider daily OHLC can differ from intraday aggregation.
The immediately preceding UTC day is required;
on Monday only, a complete Friday may be carried across the weekend. Daily
charts use the previous observed completed D1 candle (a provider date key, not
an asserted exchange opening/settlement time). No request or calendar inference
is made. These descriptive levels are not prices, orders or win probabilities.

Formula/session reference:
https://www.tradingview.com/support/solutions/43000521824-pivot-points-standard/
"""
from __future__ import annotations

from functools import lru_cache
import math
import time


DAY = 86400
LEVEL_KEYS = ('pivot_p', 'pivot_r1', 'pivot_r2', 'pivot_r3',
              'pivot_s1', 'pivot_s2', 'pivot_s3', 'camarilla_p',
              'camarilla_h1', 'camarilla_h2', 'camarilla_h3', 'camarilla_h4',
              'camarilla_l1', 'camarilla_l2', 'camarilla_l3', 'camarilla_l4')
CONTEXT_KEYS = ('period_start', 'period_end', 'available_at', 'reference_high',
                'reference_low', 'reference_close', 'basis', 'session_policy',
                'carried_over_weekend', 'for_session_start', 'for_session_end',
                'unavailable_reason')
INTRADAY_POLICY = ('Prior complete UTC day; Monday may carry complete Friday. '
                   'Missing weekdays and partial days are never repaired. '
                   'UTC boundaries are not New York-close or broker-session pivots.')
CACHED_DAILY_POLICY = ('Prior genuinely cached completed D1 candle supplies missing '
                       'intraday session coverage; Monday may carry Friday. Provider '
                       'daily OHLC may differ from intraday aggregation. UTC date '
                       'keys are not a New York-close or broker-session assertion.')
DAILY_POLICY = ('Previous observed completed D1 candle; date keys do not establish '
                'a venue calendar, settlement convention or an executable close.')
REFERENCES = ({'title': 'Floor and Camarilla pivot definitions and session inputs',
               'url': 'https://www.tradingview.com/support/solutions/43000521824-pivot-points-standard/'},)


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _safe(value):
    return value if _finite(value) else None


def pivot_levels(high, low, close):
    """Traditional floor R1–R3/S1–S3; Camarilla H1–H4/L1–L4.

    Floor R3 is H + 2(P-L), rather than the distinct Classic P+2(H-L)
    variant. Camarilla uses close +/- 1.1 * range / (12, 6, 4, 2).
    Negative calculated levels remain mathematical levels, not fabricated
    observed prices. Overflowing levels are unavailable, never infinity.
    """
    if any(not _finite(value) for value in (high, low, close)) or not 0 < low <= close <= high:
        raise ValueError('Pivot reference needs finite positive low <= close <= high.')
    point = _safe(high / 3 + low / 3 + close / 3)
    span = high - low
    if point is None:
        floor = [None] * 7
    else:
        floor = [point, _safe(point + (point - low)), _safe(point + span),
                 _safe(high + 2 * (point - low)), _safe(point - (high - point)),
                 _safe(point - span), _safe(low - 2 * (high - point))]
    # Divide before multiplying so otherwise representable levels do not
    # overflow merely because the temporary 1.1 * range would overflow.
    distances = [(span / divisor) * 1.1 for divisor in (12, 6, 4, 2)]
    values = floor + [point] + [_safe(close + value) for value in distances] + [_safe(close - value) for value in distances]
    return dict(zip(LEVEL_KEYS, values))


def _weekday(day):
    # 1970-01-01 was Thursday. Arithmetic also works without platform datetime
    # conversion limits and needs no guessed exchange holiday calendar.
    return (day // DAY + 3) % 7


def _row(day, basis, policy, reference=None, carried=False, status=None, reason=''):
    if reference is None:
        values = (None,) * len(LEVEL_KEYS)
        context = (None, None, None, None, None, None, basis, policy, False,
                   day, day + DAY, reason)
        return values, context, status or 'unavailable'
    opening, ending, high, low, close = reference
    levels = pivot_levels(high, low, close)
    limited = any(value is None for value in levels.values())
    context = (opening, ending, ending, high, low, close, basis, policy,
               carried, day, day + DAY,
               'Some calculated levels exceed finite numeric limits.' if limited else '')
    return tuple(levels[key] for key in LEVEL_KEYS), context, 'numeric_limits' if limited else 'available'


@lru_cache(maxsize=4)
def _closed_features(candles, timeframe, seconds, reference_daily=()):
    """Compact immutable cached rows, shared within each intraday UTC session."""
    if seconds == DAY:
        result = []
        for index, candle in enumerate(candles):
            previous = candles[index - 1] if index else None
            reference = (previous.timestamp, previous.timestamp + DAY,
                         previous.high, previous.low, previous.close) if previous else None
            result.append(_row(candle.timestamp, 'prior_observed_daily_candle', DAILY_POLICY,
                               reference, reason='Load a previous completed daily candle.'))
        return tuple(result)

    grouped = {}
    for candle in candles:
        day = candle.timestamp - candle.timestamp % DAY
        grouped.setdefault(day, []).append(candle)
    complete = {}
    required = DAY // seconds
    for day, rows in grouped.items():
        if len(rows) != required or any(bar.timestamp != day + index * seconds for index, bar in enumerate(rows)):
            continue
        complete[day] = (day, day + DAY, max(bar.high for bar in rows),
                         min(bar.low for bar in rows), rows[-1].close)
    daily = {bar.timestamp: (bar.timestamp, bar.timestamp + DAY, bar.high, bar.low, bar.close)
             for bar in reference_daily}
    sessions = {}
    result = []
    for candle in candles:
        day = candle.timestamp - candle.timestamp % DAY
        if day not in sessions:
            reference = complete.get(day - DAY)
            cached = False
            carried = False
            if reference is None:
                reference = daily.get(day - DAY)
                cached = reference is not None
            if reference is None and _weekday(day) == 0:
                reference = complete.get(day - 3 * DAY)
                if reference is None:
                    reference = daily.get(day - 3 * DAY)
                    cached = reference is not None
                carried = reference is not None
            # Every eligible reference ends before this session starts. An
            # already-cached later daily candle cannot leak into older rows.
            if reference is not None and reference[1] > day:
                reference = None
            sessions[day] = _row(day,
                                 'cached_completed_daily_candle' if cached else 'complete_previous_utc_day',
                                 CACHED_DAILY_POLICY if cached else INTRADAY_POLICY,
                                 reference, carried,
                                 reason='No complete contiguous prior UTC day is loaded. A partial day is not a pivot reference.')
        result.append(sessions[day])
    return tuple(result)


def pivot_features(candles, timeframe='M15', *, now=None, daily_candles=None):
    """Return rows aligned to input candles with explicit session provenance.

    Forming/future rows stay unavailable. Every historical row's reference
    was fully closed before that row opened; later input bars cannot change
    earlier levels. Cache identity includes actual immutable candle contents,
    selected timeframe and the completed prefix, not the symbol or wall clock.
    ``daily_candles`` is optional genuine D1 history already cached by the caller
    for the same source/symbol. It fills an absent prior reference, never
    overrides a complete chart-derived session and never triggers a fetch.
    Returned dictionaries are detached from cached immutable values.
    """
    from .core import Candle, validate_candles
    from .timeframes import normalize_timeframe, timeframe_seconds

    tf = normalize_timeframe(timeframe)
    seconds = timeframe_seconds(tf)
    current = time.time() if now is None else now
    if not _finite(current) or current <= 0:
        raise ValueError('Pivot time must be a positive finite Unix timestamp.')
    if not isinstance(candles, (list, tuple)) or len(candles) > 30000:
        raise ValueError('Pivot features require at most 30,000 chronological candles.')
    if any(not isinstance(candle, Candle) or candle.timestamp % seconds for candle in candles):
        raise ValueError('Pivot candle openings must match the selected UTC timeframe.')
    if candles:
        validate_candles(candles)
    reference_daily = ()
    if daily_candles is not None:
        if not isinstance(daily_candles, (list, tuple)) or len(daily_candles) > 30000:
            raise ValueError('Cached daily pivot references require at most 30,000 D1 candles.')
        if any(not isinstance(candle, Candle) or candle.timestamp % DAY for candle in daily_candles):
            raise ValueError('Cached daily pivot references must align with UTC D1 date keys.')
        if daily_candles:
            validate_candles(daily_candles)
        reference_daily = tuple(candle for candle in daily_candles if candle.timestamp + DAY <= current)
    completed = tuple(candle for candle in candles if candle.timestamp + seconds <= current)
    rows = _closed_features(completed, tf, seconds, reference_daily)
    result = []
    for index, candle in enumerate(candles):
        if index < len(rows):
            levels, context, status = rows[index]
        else:
            day = candle.timestamp - candle.timestamp % DAY
            levels, context, status = _row(day,
                'prior_observed_daily_candle' if seconds == DAY else 'complete_previous_utc_day',
                DAILY_POLICY if seconds == DAY else INTRADAY_POLICY,
                status='forming', reason='Forming/future candles are excluded from indicator results.')
        result.append({**dict(zip(LEVEL_KEYS, levels)), 'pivot_status': status,
                       'pivot_context': dict(zip(CONTEXT_KEYS, context))})
    return result
