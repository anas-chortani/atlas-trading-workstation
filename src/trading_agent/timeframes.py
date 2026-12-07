"""UTC candle intervals and conservative aggregation without upsampling.

Aggregation accepts only a complete, contiguous set of constituent candles.
It never fills a missing bar, treats a partial bucket as complete, or invents
lower-timeframe price paths from a larger candle.
"""
from __future__ import annotations

import math
import time

from .core import Candle, validate_candles


TIMEFRAMES = {
    "M1": {"seconds": 60, "label": "1 minute", "provider_interval": "1min"},
    "M5": {"seconds": 300, "label": "5 minutes", "provider_interval": "5min"},
    "M15": {"seconds": 900, "label": "15 minutes", "provider_interval": "15min"},
    "M30": {"seconds": 1800, "label": "30 minutes", "provider_interval": "30min"},
    "H1": {"seconds": 3600, "label": "1 hour", "provider_interval": "1h"},
    "H4": {"seconds": 14400, "label": "4 hours", "provider_interval": "4h"},
    "D1": {"seconds": 86400, "label": "1 day (UTC)", "provider_interval": "1day"},
}


def normalize_timeframe(value="M15"):
    if not isinstance(value, str):
        raise ValueError("Choose a supported chart timeframe.")
    candidate = value.strip().upper()
    aliases = {"1M": "M1", "5M": "M5", "15M": "M15", "30M": "M30",
               "1H": "H1", "4H": "H4", "1D": "D1", "D": "D1"}
    aliases.update({details["provider_interval"].upper(): name for name, details in TIMEFRAMES.items()})
    candidate = aliases.get(candidate, candidate)
    if candidate not in TIMEFRAMES:
        raise ValueError("Supported timeframes are M1, M5, M15, M30, H1, H4 and D1.")
    return candidate


def timeframe_seconds(value="M15"):
    return TIMEFRAMES[normalize_timeframe(value)]["seconds"]


def aggregate_candles(candles, source_timeframe="M15", target_timeframe="H1", *, now=None):
    """Combine only fully populated UTC buckets, dropping incomplete buckets.

    Volumes are summed only when every constituent has a volume measurement
    with the same explicit provenance. A missing measurement remains missing.
    ``now`` is injectable for historical replay and deterministic tests.
    """
    source = timeframe_seconds(source_timeframe)
    target = timeframe_seconds(target_timeframe)
    if target < source or target % source:
        raise ValueError("A larger candle cannot be converted into smaller candles.")
    if not candles:
        return []
    validate_candles(candles)
    if any(bar.timestamp % source for bar in candles):
        raise ValueError("Source candle openings must align with the selected UTC interval.")
    if any((b.timestamp - a.timestamp) % source for a, b in zip(candles, candles[1:])):
        raise ValueError("Source candle spacing does not match its timeframe.")
    current = time.time() if now is None else now
    if isinstance(current, bool) or not isinstance(current, (int, float)) or not math.isfinite(current) or current <= 0:
        raise ValueError("Aggregation time must be a positive Unix timestamp.")
    completed = [bar for bar in candles if bar.timestamp + source <= current]
    if target == source:
        return completed
    buckets = {}
    for bar in completed:
        opening = bar.timestamp - bar.timestamp % target
        buckets.setdefault(opening, []).append(bar)
    result = []
    count = target // source
    for opening, rows in buckets.items():
        if opening + target > current or len(rows) != count:
            continue
        if any(bar.timestamp != opening + index * source for index, bar in enumerate(rows)):
            continue
        kind = rows[0].volume_kind
        have_volume = kind is not None and all(bar.volume is not None and bar.volume_kind == kind for bar in rows)
        volume = sum(bar.volume for bar in rows) if have_volume else None
        if volume is not None and not math.isfinite(volume):
            # Overflow is missing data, never an infinite activity measurement.
            volume, have_volume = None, False
        result.append(Candle(opening, rows[0].open, max(bar.high for bar in rows),
                             min(bar.low for bar in rows), rows[-1].close, rows[-1].spread_pips,
                             volume,
                             kind if have_volume else None))
    return result
