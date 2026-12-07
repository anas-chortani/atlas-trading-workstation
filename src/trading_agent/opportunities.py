"""Transparent chart setups and indicative trade plans for the beginner view.

This is an original, deterministic teaching implementation. It does not use an
Autochartist algorithm, predict a guaranteed exit time, or estimate win odds.
Signals use completed candles in the selected timeframe; provider freshness and entry checks are
independent of pattern detection.
"""
from __future__ import annotations

import math
import time

from .core import Candle, calculate_features, validate_candles, validate_spec
from . import meta_labeling
from .timeframes import normalize_timeframe, timeframe_seconds

BAR_SECONDS = 900
MAX_QUOTE_AGE = 360
MAX_BAR_AGE = 1800
MIN_HISTORY = 201
CUSTOM_INDICATORS = [
    {"id": "luken_v4", "name": "LUKEN V4", "status": "source_required",
     "note": "Exact formula/source and permission to use this version are required. No substitute is presented as LUKEN V4."},
    {"id": "mcdx_plus", "name": "MCDX PLUS", "status": "source_required",
     "note": "The exact version/source is required. Price or tick volume does not establish institutional holdings."},
    {"id": "l3", "name": "L3", "status": "source_required",
     "note": "This name is ambiguous; provide the indicator link or source code to define it."},
]
STRATEGIES = [
    {"id": "range_breakout", "name": "Support / resistance breakout",
     "description": "A completed candle breaks the previous 20-bar boundary in the direction of the EMA trend."},
    {"id": "trend_pullback", "name": "Trend pullback",
     "description": "Price touches EMA20, rejects it, and closes back in the established EMA200 trend."},
    {"id": "range_rejection", "name": "Range-edge rejection",
     "description": "In a flat trend, price rejects a recent range edge with RSI confirmation.",
     "asset_classes": ["fx", "metal"]},
    {"id": "volatility_squeeze_breakout", "name": "BTC volatility-squeeze breakout",
     "description": "Crypto only. Bollinger bandwidth compresses into its lowest 20% of the last 120 bars, then a "
                    "completed candle breaks the prior 20-bar Donchian boundary with EMA50/200 trend, rising ADX and "
                    "+DI/-DI agreement. Targets 2.5R because trend-following edges depend on larger winners.",
     "asset_classes": ["crypto"]},
    {"id": "liquidity_sweep_reversal", "name": "Liquidity sweep + structure shift",
     "description": "Bitcoin and gold. In an EMA50/200 trend, price dips into value (EMA50), wicks beyond a confirmed swing "
                    "low/high to take resting stops and closes back inside (swing failure), then a completed candle "
                    "breaks the local structure (market-structure shift). A fair value gap touched by the sweep adds "
                    "confluence. Stop goes beyond the sweep wick; target 2R.",
     "asset_classes": ["crypto", "metal"]},
    {"id": "gold_session_breakout", "name": "Gold Asian-range session breakout",
     "description": "Gold only. The 00:00-07:00 UTC Asian range sets the day's first boundaries; gold's volatility "
                    "clusters in the London and New York sessions. The first completed candle of 07:00-17:00 UTC that "
                    "closes beyond the Asian high/low, with the EMA200 trend, a rising EMA50, a strong body and "
                    "non-extreme RSI, is the trigger. One breakout per side per day; target 2R.",
     "asset_classes": ["metal"]},
]
# Gold (XAUUSD) behaviour, from the evidence reviewed for v1.0:
# - Volatility clusters around the London open and the New York session, and is
#   lowest in the Asian session and the daily rollover (CFD daily break).
# - Time-series momentum / trend-following has the longest published record in gold.
# - Intraday mean reversion is weaker; range-edge rejection is therefore only
#   allowed in the quiet Asian session, never into London/New York expansion.
GOLD_ASIA_END_HOUR = 7
GOLD_ACTIVE_HOURS = range(7, 17)
GOLD_ROLLOVER_HOURS = {21, 22}
# Mean reversion at range edges is disabled for crypto: Bitcoin's documented
# behaviour is trend/momentum-dominated and range edges fail violently during
# liquidation cascades. Forex and gold keep all original strategies unchanged.
CRYPTO_DISABLED = {"range_rejection"}
SQUEEZE_LOOKBACK = 120
SQUEEZE_RECENT = 6
SQUEEZE_PERCENTILE = .20
VOL_SHOCK_MULTIPLE = 2.5
SWEEP_PIVOT = 3      # bars on each side that confirm a swing point
SWEEP_SEARCH = 40    # how far back a swept swing may be
SWEEP_WINDOW = 3     # the sweep candle must be one of the last 3 completed bars
COLORS = {"support": "#69c8b2", "resistance": "#91a9e1", "trend": "#d6b779",
          "entry": "#e5c481", "stop": "#ec8790", "target": "#62cfb3"}


def _finite(value):
    return not isinstance(value, bool) and isinstance(value, (float, int)) and math.isfinite(value)


def _rounded(value, tick, up=False):
    count = math.ceil(value / tick - 1e-9) if up else math.floor(value / tick + 1e-9)
    return round(count * tick, 10)


def _indicator_analysis(latest, close, filters=None, direction=None):
    """Expose standard formulas and enforce only explicitly enabled filters.

    There is no centralized volume measurement for this Forex feed. Missing
    volume is kept unavailable, never inferred from candle size or volatility.
    Relative volume compares this completed bar to its previous 20 bars.
    """
    if filters is not None and not isinstance(filters, dict):
        raise ValueError("Indicator filters must be a settings object.")
    filters = filters or {}
    supported = {"ema50_100", "macd", "volume", *(item["id"] for item in CUSTOM_INDICATORS)}
    if any(name not in supported or not isinstance(value, bool) for name, value in filters.items()):
        raise ValueError("Choose boolean EMA50/100, MACD and volume filters.")
    enabled = {name: filters.get(name, False) for name in ("ema50_100", "macd", "volume")}
    e50, e100 = latest.get("ema50"), latest.get("ema100")
    if not _finite(e50) or not _finite(e100):
        ema_bias = "WARMING_UP"
    else:
        ema_bias = "BUY" if close > e50 > e100 else "SELL" if close < e50 < e100 else "NEUTRAL"
    histogram = latest.get("macd_hist")
    macd_bias = ("WARMING_UP" if not _finite(histogram) else "BUY" if histogram > 0
                 else "SELL" if histogram < 0 else "NEUTRAL")
    relative = latest.get("relative_volume20")
    kind = latest.get("volume_kind")
    measured = latest.get("volume") is not None and kind is not None
    volume_ready = measured and _finite(relative)
    volume_note = ("Provider trade volume, not total global Forex volume." if kind == "trade"
                   else "Tick count measures activity on this feed, not traded global Forex volume." if kind == "tick"
                   else "Quote updates measure activity on this feed, not traded global Forex volume." if kind == "quote_updates"
                   else "Provider-reported volume; its measurement is specific to this feed." if measured
                   else "Volume is unavailable from this Forex feed. Atlas does not invent it.")
    analysis = {"ema_bias": ema_bias, "macd_bias": macd_bias,
                "volume": {"value": latest.get("volume"), "kind": kind,
                           "baseline20": latest.get("volume_ma20"), "relative20": relative,
                           "status": "available" if measured else "unavailable", "note": volume_note},
                "filters": enabled, "checks": [], "custom_indicators": [dict(item) for item in CUSTOM_INDICATORS],
                "formula_note": "EMA50/100 use standard exponential averages. MACD uses EMA12 minus EMA26 with an EMA9 signal."}
    blockers = []
    confirmations = {
        "ema50_100": ("EMA 50 / 100", ema_bias not in ("WARMING_UP",), ema_bias == direction,
                      "Price, EMA50 and EMA100 must agree with the setup direction."),
        "macd": ("MACD (12, 26, 9)", macd_bias != "WARMING_UP", macd_bias == direction,
                 "The MACD histogram must agree with the setup direction."),
        "volume": ("Relative volume (previous 20 bars)", volume_ready,
                   volume_ready and relative >= 1.2,
                   "Measured volume must be at least 1.2 times the previous 20-bar average."),
    }
    for name, (label, available, passes, explanation) in confirmations.items():
        status = ("unavailable" if not available else "disabled" if not enabled[name] or direction is None
                  else "confirmed" if passes else "conflict")
        analysis["checks"].append({"id": name, "label": label, "status": status, "message": explanation})
        if enabled[name] and direction:
            if not available:
                blockers.append(f"{label} confirmation is required but unavailable for this feed/history.")
            elif not passes:
                blockers.append(f"{label} does not confirm this {direction.lower()} setup.")
    for item in CUSTOM_INDICATORS:
        if filters.get(item["id"]):
            blockers.append(f"{item['name']} is not enabled: its exact indicator source is required.")
    return analysis, blockers


def _volatility_shock(features, index):
    """True when ATR14 exceeds VOL_SHOCK_MULTIPLE x its median of the prior 100 bars.

    Uses only completed bars up to ``index``. Missing history returns False.
    """
    current = features[index].get("atr14")
    prior = [row.get("atr14") for row in features[max(0, index - 100):index]]
    prior = [value for value in prior if _finite(value) and value > 0]
    if not _finite(current) or len(prior) < 50:
        return False
    median = sorted(prior)[len(prior) // 2]
    return current > VOL_SHOCK_MULTIPLE * median


def _squeeze_breakout_at(candles, features, index):
    """Crypto volatility-squeeze breakout, evaluated on the completed bar ``index``.

    1. Compression: one of the previous SQUEEZE_RECENT bars had a Bollinger
       bandwidth at or below the 20th percentile of the prior 120 bars.
    2. Expansion: this bar closes beyond the PRIOR 20-bar Donchian boundary.
    3. Trend: close and EMA50 on the same side of EMA200, EMA50 sloping that way.
    4. Strength: ADX14 >= 18 and rising over 3 bars, +DI/-DI agree.
    5. Candle quality: body >= 50% of range, close in the outer 30%, range <= 3.5 ATR
       (no chasing exhaustion candles), RSI not extreme.
    6. Measured activity, when the feed supplies it, must be >= 1.1x its 20-bar mean.
       Missing volume is never invented and never counted as confirmation.
    """
    if index < max(200, SQUEEZE_LOOKBACK + SQUEEZE_RECENT):
        return None
    f, bar = features[index], candles[index]
    atr = f.get("atr14")
    needed = ("ema50", "ema200", "adx14", "plus_di14", "minus_di14", "rsi14",
              "prior_donchian_high20", "prior_donchian_low20")
    if not _finite(atr) or atr <= 0 or any(not _finite(f.get(key)) for key in needed):
        return None
    history = [row.get("bollinger_bandwidth_pct")
               for row in features[index - SQUEEZE_RECENT - SQUEEZE_LOOKBACK:index - SQUEEZE_RECENT]]
    history = sorted(value for value in history if _finite(value))
    recent = [row.get("bollinger_bandwidth_pct") for row in features[index - SQUEEZE_RECENT:index]]
    recent = [value for value in recent if _finite(value)]
    if len(history) < SQUEEZE_LOOKBACK * .8 or not recent:
        return None
    threshold = history[int((len(history) - 1) * SQUEEZE_PERCENTILE)]
    if min(recent) > threshold:
        return None
    earlier = features[index - 5].get("ema50")
    adx_before = features[index - 3].get("adx14")
    if not _finite(earlier) or not _finite(adx_before):
        return None
    span = bar.high - bar.low
    body = abs(bar.close - bar.open)
    if span <= 0 or span > 3.5 * atr or body < .5 * span:
        return None
    if f["adx14"] < 18 or f["adx14"] <= adx_before:
        return None
    relative = f.get("relative_volume20")
    if _finite(relative) and relative < 1.1:
        return None
    upper, lower = f["prior_donchian_high20"], f["prior_donchian_low20"]
    common = {"strategy": "volatility_squeeze_breakout", "quality": 88, "lower": lower, "upper": upper,
              "reward_multiple": 2.5}
    activity = ("Measured feed activity is above its 20-bar average." if _finite(relative)
                else "Volume is unavailable from this feed; it was not invented or used.")
    if (bar.close > upper + .05 * atr and bar.close > f["ema200"] and f["ema50"] > f["ema200"]
            and f["ema50"] > earlier and f["plus_di14"] > f["minus_di14"]
            and bar.close >= bar.low + .7 * span and 52 <= f["rsi14"] <= 80):
        return {**common, "direction": "BUY", "level": upper,
                "reasons": ["Bollinger bandwidth recently compressed into its lowest 20% of the last 120 bars.",
                            "The completed candle closed above the prior 20-bar Donchian high.",
                            "EMA50 is above a rising-trend EMA200 and ADX is rising with +DI leading.",
                            activity]}
    if (bar.close < lower - .05 * atr and bar.close < f["ema200"] and f["ema50"] < f["ema200"]
            and f["ema50"] < earlier and f["minus_di14"] > f["plus_di14"]
            and bar.close <= bar.high - .7 * span and 20 <= f["rsi14"] <= 48):
        return {**common, "direction": "SELL", "level": lower,
                "reasons": ["Bollinger bandwidth recently compressed into its lowest 20% of the last 120 bars.",
                            "The completed candle closed below the prior 20-bar Donchian low.",
                            "EMA50 is below a falling-trend EMA200 and ADX is rising with -DI leading.",
                            activity]}
    return None


def _fair_value_gap(candles, start, end, bullish):
    """Most recent 3-candle imbalance between ``start`` and ``end`` (exclusive).

    Bullish FVG: high[k-1] < low[k+1]; bearish: low[k-1] > high[k+1]. Returns (low, high) or None.
    """
    for k in range(end - 2, max(start, 1), -1):
        a, c = candles[k - 1], candles[k + 1]
        if bullish and a.high < c.low:
            return a.high, c.low
        if not bullish and a.low > c.high:
            return c.high, a.low
    return None


def _liquidity_sweep_at(candles, features, index):
    """Swing-failure sweep followed by a market-structure shift (completed bars only).

    A swing point is confirmed only by SWEEP_PIVOT later bars, all of which close
    before the sweep candle, so nothing uses future information.
    """
    if index < 200 + SWEEP_SEARCH:
        return None
    f, bar = features[index], candles[index]
    atr = f.get("atr14")
    if not _finite(atr) or atr <= 0 or any(not _finite(f.get(k)) for k in ("ema20", "ema50", "ema200", "rsi14")):
        return None
    old_trend = features[index - 10].get("ema200")
    if not _finite(old_trend):
        return None
    span = bar.high - bar.low
    if span <= 0 or abs(bar.close - bar.open) < .5 * span or span > 3 * atr:
        return None
    for bullish in (True, False):
        if bullish and not (f["ema50"] > f["ema200"] and f["ema200"] > old_trend and f["rsi14"] <= 65):
            continue
        if not bullish and not (f["ema50"] < f["ema200"] and f["ema200"] < old_trend and f["rsi14"] >= 35):
            continue
        for sweep in range(index, index - SWEEP_WINDOW, -1):
            s = candles[sweep]
            level = None
            # Most recent confirmed swing whose confirmation finished before the sweep.
            for p in range(sweep - SWEEP_PIVOT - 1, max(SWEEP_PIVOT, sweep - SWEEP_SEARCH), -1):
                around = candles[p - SWEEP_PIVOT:p] + candles[p + 1:p + SWEEP_PIVOT + 1]
                if bullish and all(candles[p].low < o.low for o in around):
                    level = (p, candles[p].low)
                elif not bullish and all(candles[p].high > o.high for o in around):
                    level = (p, candles[p].high)
                if level:
                    break
            if level is None:
                continue
            p, price = level
            between = candles[p + 1:sweep]
            if bullish:
                intact = all(c.close >= price for c in between)
                swept = s.low < price - .05 * atr and s.close > price and s.low <= features[sweep]["ema50"]
                shift = bar.close > max(c.high for c in candles[sweep - 3:index]) and bar.close > bar.open \
                    and bar.close >= bar.low + .65 * span and bar.close > f["ema20"]
            else:
                intact = all(c.close <= price for c in between)
                swept = s.high > price + .05 * atr and s.close < price and s.high >= features[sweep]["ema50"]
                shift = bar.close < min(c.low for c in candles[sweep - 3:index]) and bar.close < bar.open \
                    and bar.close <= bar.high - .65 * span and bar.close < f["ema20"]
            if not (intact and swept and shift):
                continue
            gap = _fair_value_gap(candles, index - 30, sweep, bullish)
            touched = gap is not None and (s.low <= gap[1] if bullish else s.high >= gap[0])
            side = "low" if bullish else "high"
            reasons = [f"Price swept a confirmed swing {side} by more than 0.05 ATR and closed back inside it (swing failure).",
                       "The latest completed candle broke the local structure in the opposite direction (market-structure shift).",
                       f"EMA50 and a {'rising' if bullish else 'falling'} EMA200 define the trend; the sweep pulled back into EMA50 value."]
            reasons.append("The sweep traded into an earlier fair value gap (imbalance confluence)." if touched
                           else "No fair value gap confluence; the setup relies on the sweep and structure shift.")
            return {"strategy": "liquidity_sweep_reversal", "direction": "BUY" if bullish else "SELL",
                    "quality": 86 if touched else 82, "level": price,
                    "lower": price if bullish else bar.low, "upper": bar.high if bullish else price,
                    "stop_anchor": s.low if bullish else s.high, "reasons": reasons}
    return None


def _gold_session_breakout_at(candles, features, index):
    """First London/New York close beyond today's Asian (00:00-07:00 UTC) range.

    Uses only completed bars of the same UTC day. Intraday timeframes up to H1.
    """
    if index < 201:
        return None
    bar, f = candles[index], features[index]
    step = bar.timestamp - candles[index - 1].timestamp
    if step <= 0 or step > 3600:
        return None
    hour = time.gmtime(bar.timestamp).tm_hour
    if hour not in GOLD_ACTIVE_HOURS:
        return None
    atr = f.get("atr14")
    if not _finite(atr) or atr <= 0 or any(not _finite(f.get(k)) for k in ("ema50", "ema200", "rsi14")):
        return None
    day = bar.timestamp - bar.timestamp % 86400
    asia_end = day + GOLD_ASIA_END_HOUR * 3600
    asia, session = [], []
    k = index - 1
    while k >= 0 and candles[k].timestamp >= day:
        (asia if candles[k].timestamp < asia_end else session).append(candles[k])
        k -= 1
    if len(asia) < .7 * (GOLD_ASIA_END_HOUR * 3600 / step):
        return None
    high, low = max(c.high for c in asia), min(c.low for c in asia)
    width = high - low
    if not 1.0 * atr <= width <= 8 * atr:
        return None
    earlier = features[index - 5].get("ema50")
    span, body = bar.high - bar.low, abs(bar.close - bar.open)
    if not _finite(earlier) or span <= 0 or span > 3 * atr or body < .5 * span:
        return None
    common = {"strategy": "gold_session_breakout", "quality": 87, "lower": low, "upper": high,
              "reward_multiple": 2}
    reasons = [f"Today's Asian range (00:00-07:00 UTC) spans {width / atr:.1f} ATR; this is the first session close beyond it.",
               "Gold volatility clusters in the London/New York hours, when breakouts of the quiet Asian range can extend.",
               None,
               "The breakout candle has a strong body and RSI is not at an exhausted extreme."]
    if (bar.close > high + .1 * atr and candles[index - 1].close <= high and all(c.close <= high for c in session)
            and bar.close > f["ema200"] and f["ema50"] > earlier and bar.close >= bar.low + .7 * span
            and 50 <= f["rsi14"] <= 78):
        reasons[2] = "Price is above EMA200 with a rising EMA50, so the breakout is with the trend."
        return {**common, "direction": "BUY", "level": high, "reasons": reasons}
    if (bar.close < low - .1 * atr and candles[index - 1].close >= low and all(c.close >= low for c in session)
            and bar.close < f["ema200"] and f["ema50"] < earlier and bar.close <= bar.high - .7 * span
            and 22 <= f["rsi14"] <= 50):
        reasons[2] = "Price is below EMA200 with a falling EMA50, so the breakout is with the trend."
        return {**common, "direction": "SELL", "level": low, "reasons": reasons}
    return None


def _combine(found):
    found = [item for item in found if item]
    if not found:
        return None
    if any(item.get("conflict") for item in found) or len({item["direction"] for item in found}) > 1:
        return {"conflict": True, "reasons": ["The strategies disagree on direction. Wait for a clearer setup."]}
    return max(found, key=lambda item: (item["quality"], item["strategy"]))


def _candidate_at(candles, features, index, asset_class="fx"):
    """Return only setups confirmed at this close, never a remembered old signal.

    ``asset_class`` selects the strategy set. Forex behaviour is unchanged.
    Crypto adds the squeeze breakout and liquidity sweep and disables range-edge
    mean reversion. Gold adds the Asian-range session breakout and liquidity
    sweep, allows range rejection only in the Asian session and skips rollover.
    """
    if index < 200:
        return None
    if asset_class == "crypto":
        if _volatility_shock(features, index):
            return None
        return _combine([_squeeze_breakout_at(candles, features, index),
                         _liquidity_sweep_at(candles, features, index),
                         _base_candidate_at(candles, features, index, disabled=CRYPTO_DISABLED)])
    if asset_class == "metal":
        hour = time.gmtime(candles[index].timestamp).tm_hour
        if hour in GOLD_ROLLOVER_HOURS or _volatility_shock(features, index):
            return None
        disabled = frozenset() if hour < GOLD_ASIA_END_HOUR else frozenset({"range_rejection"})
        return _combine([_gold_session_breakout_at(candles, features, index),
                         _liquidity_sweep_at(candles, features, index),
                         _base_candidate_at(candles, features, index, disabled=disabled)])
    return _base_candidate_at(candles, features, index)


def _base_candidate_at(candles, features, index, disabled=frozenset()):
    if index < 200:
        return None
    bar, previous = candles[index], candles[index - 1]
    f, pf = features[index], features[index - 1]
    atr = f["atr14"]
    if not atr or atr <= 0:
        return None
    window = candles[index - 20:index]
    lower, upper = min(c.low for c in window), max(c.high for c in window)
    bullish = f["ema9"] > f["ema20"] and bar.close > f["ema200"]
    bearish = f["ema9"] < f["ema20"] and bar.close < f["ema200"]
    body = abs(bar.close - bar.open)
    choices = []

    if (bullish and bar.close > upper + .1 * atr and previous.close <= upper
            and 45 <= f["rsi14"] <= 78 and bar.close > bar.open and body <= 3 * atr):
        choices.append({"strategy": "range_breakout", "direction": "BUY", "quality": 84,
                        "level": upper, "lower": lower, "upper": upper,
                        "reasons": ["The latest completed candle closed above the previous 20-bar resistance.",
                                    "EMA9 is above EMA20 and price is above EMA200.",
                                    "RSI supports upward momentum without exceeding the strategy's extreme filter."]})
    if (bearish and bar.close < lower - .1 * atr and previous.close >= lower
            and 22 <= f["rsi14"] <= 55 and bar.close < bar.open and body <= 3 * atr):
        choices.append({"strategy": "range_breakout", "direction": "SELL", "quality": 84,
                        "level": lower, "lower": lower, "upper": upper,
                        "reasons": ["The latest completed candle closed below the previous 20-bar support.",
                                    "EMA9 is below EMA20 and price is below EMA200.",
                                    "RSI supports downward momentum without exceeding the strategy's extreme filter."]})

    ema_slope = f["ema20"] - features[index - 4]["ema20"]
    if (bullish and f["ema20"] > f["ema200"] and ema_slope > 0
            and bar.low <= f["ema20"] + .1 * atr and bar.close > f["ema20"] + .15 * atr
            and bar.close > bar.open and bar.close > previous.close + .05 * atr
            and 38 <= f["rsi14"] <= 68):
        choices.append({"strategy": "trend_pullback", "direction": "BUY", "quality": 80,
                        "level": f["ema20"], "lower": lower, "upper": upper,
                        "reasons": ["The completed candle tested EMA20 and closed back above it.",
                                    "The short moving averages and EMA200 agree on an upward trend.",
                                    "The rejection candle and RSI meet the pullback checklist."]})
    if (bearish and f["ema20"] < f["ema200"] and ema_slope < 0
            and bar.high >= f["ema20"] - .1 * atr and bar.close < f["ema20"] - .15 * atr
            and bar.close < bar.open and bar.close < previous.close - .05 * atr
            and 32 <= f["rsi14"] <= 62):
        choices.append({"strategy": "trend_pullback", "direction": "SELL", "quality": 80,
                        "level": f["ema20"], "lower": lower, "upper": upper,
                        "reasons": ["The completed candle tested EMA20 and closed back below it.",
                                    "The short moving averages and EMA200 agree on a downward trend.",
                                    "The rejection candle and RSI meet the pullback checklist."]})

    earlier_long = features[index - 5]["ema200"]
    long_slope = abs(f["ema200"] - earlier_long) if earlier_long is not None else math.inf
    flat = long_slope <= .25 * atr and abs(f["ema9"] - f["ema20"]) <= .5 * atr
    width = upper - lower
    if "range_rejection" not in disabled and flat and 3 * atr <= width <= 12 * atr:
        if (bar.low <= lower + .25 * atr and bar.close >= lower + .3 * atr
                and bar.close > bar.open and f["rsi14"] <= 45):
            choices.append({"strategy": "range_rejection", "direction": "BUY", "quality": 76,
                            "level": lower, "lower": lower, "upper": upper,
                            "reasons": ["The long-term average is comparatively flat, so this is a range setup.",
                                        "The candle rejected the lower boundary of the recent trading range.",
                                        "RSI and the bullish close satisfy the range-rejection checklist."]})
        if (bar.high >= upper - .25 * atr and bar.close <= upper - .3 * atr
                and bar.close < bar.open and f["rsi14"] >= 55):
            choices.append({"strategy": "range_rejection", "direction": "SELL", "quality": 76,
                            "level": upper, "lower": lower, "upper": upper,
                            "reasons": ["The long-term average is comparatively flat, so this is a range setup.",
                                        "The candle rejected the upper boundary of the recent trading range.",
                                        "RSI and the bearish close satisfy the range-rejection checklist."]})
    if not choices:
        return None
    directions = {candidate["direction"] for candidate in choices}
    if len(directions) > 1:
        return {"conflict": True, "reasons": ["The strategies disagree on direction. Wait for a clearer setup."]}
    return max(choices, key=lambda candidate: (candidate["quality"], candidate["strategy"]))


def _plan(candles, features, index, candidate, spec):
    atr = features[index]["atr14"]
    bar = candles[index]
    tick = spec["tick_size"]
    anchor = bar.close
    low = _rounded(anchor - .12 * atr, tick)
    high = _rounded(anchor + .12 * atr, tick, True)
    # This is a modelled allowance, not an observed broker bid/ask spread.
    costs = (bar.spread_pips + .4) * spec["pip_size"]
    multiple = candidate.get("reward_multiple", 2)
    if candidate["direction"] == "BUY":
        stop = _rounded(min(bar.low - .2 * atr, anchor - 1.5 * atr,
                            candidate.get("stop_anchor", math.inf) - .2 * atr), tick)
        risk = high - stop + costs
        target = _rounded(high + multiple * risk + costs, tick, True)
        reward = target - high - costs
        geometry = 0 < stop < low <= high < target
        invalidation = "The plan fails if price reaches the stop-loss below the setup. Do not widen it to keep a trade open."
    else:
        stop = _rounded(max(bar.high + .2 * atr, anchor + 1.5 * atr,
                            candidate.get("stop_anchor", -math.inf) + .2 * atr), tick, True)
        risk = stop - low + costs
        target = _rounded(low - multiple * risk - costs, tick)
        reward = low - target - costs
        geometry = 0 < target < low <= high < stop
        invalidation = "The plan fails if price reaches the stop-loss above the setup. Do not widen it to keep a trade open."
    if not geometry or risk <= 0 or reward / risk < 1.5 or abs(anchor - stop) > 4 * atr:
        return None
    if candidate["strategy"] == "range_rejection":
        # A range setup cannot pretend an obstructing opposite edge is irrelevant.
        if candidate["direction"] == "BUY" and target >= candidate["upper"] - .2 * atr:
            return None
        if candidate["direction"] == "SELL" and target <= candidate["lower"] + .2 * atr:
            return None
    return {"entry": {"low": low, "high": high, "price": _rounded(anchor, tick),
                      "trigger": "Only consider an entry inside this zone while the setup and quote remain fresh."},
            "stop_loss": stop, "take_profit": target, "reward_risk": round(reward / risk, 2),
            "invalidation": invalidation, "cost_allowance": round(costs, 10)}


def _historical_window(candles, features, latest_candidate, latest_plan, spec, bar_seconds=BAR_SECONDS, filters=None):
    asset = spec.get("asset_class", "fx")
    """Measure only independent, resolved past examples with a full 32-bar horizon.

    End-censored and unresolved examples are excluded, not counted as successes.
    The range describes resolved historical examples, not all possible durations.
    """
    durations = []
    unresolved = 0
    index = 200
    last_candidate_index = len(candles) - 34
    while index <= last_candidate_index:
        candidate = _candidate_at(candles, features, index, asset)
        if (not candidate or candidate.get("conflict")
                or candidate["strategy"] != latest_candidate["strategy"]
                or candidate["direction"] != latest_candidate["direction"]):
            index += 1
            continue
        if filters and _indicator_analysis(features[index], candles[index].close, filters, candidate["direction"])[1]:
            index += 1
            continue
        plan = _plan(candles, features, index, candidate, spec)
        if plan is None:
            index += 1
            continue
        next_bar = candles[index + 1]
        if (next_bar.timestamp != candles[index].timestamp + bar_seconds
                or not plan["entry"]["low"] <= next_bar.open <= plan["entry"]["high"]):
            index += 1
            continue
        resolved = None
        for step in range(1, 33):
            bar = candles[index + step]
            # Crossing a session/data gap invalidates this intraday duration example.
            if bar.timestamp - candles[index].timestamp != step * bar_seconds:
                break
            if (bar.low <= plan["stop_loss"] <= bar.high
                    or bar.low <= plan["take_profit"] <= bar.high
                    or (candidate["direction"] == "BUY" and (bar.open < plan["stop_loss"] or bar.open > plan["take_profit"]))
                    or (candidate["direction"] == "SELL" and (bar.open > plan["stop_loss"] or bar.open < plan["take_profit"]))):
                resolved = step
                break
        if resolved is not None:
            durations.append(resolved * bar_seconds / 60)
            index += resolved + 1  # The examples may not overlap one another.
        else:
            unresolved += 1
            index += 33
    if len(durations) >= 10:
        ordered = sorted(durations)
        lo = ordered[int((len(ordered) - 1) * .25)]
        hi = ordered[math.ceil((len(ordered) - 1) * .75)]
        return {"min_minutes": lo, "max_minutes": max(lo, hi), "method": "resolved_historical_examples",
                "sample_size": len(durations), "unresolved_count": unresolved,
                "label": "Middle half of resolved historical examples",
                "disclaimer": "Past resolved examples only; unresolved cases are excluded. This is not a forecast or a promised closing time."}
    atr = features[-1]["atr14"]
    distance = abs(latest_plan["take_profit"] - latest_plan["entry"]["price"])
    # Volatility scales with sqrt(time) only under a rough random-move model.
    # We use it as a wide review window, never as a calibrated probability.
    estimated_bars = (distance / atr) ** 2 if atr else 8
    minutes = bar_seconds / 60
    lo = max(2 * minutes, min(16 * minutes, math.floor(estimated_bars * .5) * minutes))
    hi = max(lo + 2 * minutes, min(32 * minutes, math.ceil(estimated_bars * 1.5) * minutes))
    return {"min_minutes": lo, "max_minutes": hi, "method": "volatility_planning_window",
            "sample_size": len(durations), "unresolved_count": unresolved,
            "label": "Planning window, not a closing-time prediction",
            "disclaimer": "Too few comparable resolved examples for a historical estimate. This is a planning range, not a closing-time prediction. SL/TP can be reached earlier, later or never."}


LAB_HORIZON = 32
LAB_MIN_TRADES = 20
LAB_OOS_FRACTION = .3
_LAB_CACHE: dict = {}
_META_CACHE: dict = {}


def _lab_stats(trades):
    if not trades:
        return {"trades": 0, "win_rate": None, "profit_factor": None, "expectancy_r": None,
                "total_r": 0.0, "max_drawdown_r": 0.0}
    results = [t["r"] for t in trades]
    gains = sum(r for r in results if r > 0)
    losses = -sum(r for r in results if r <= 0)
    equity = peak = drawdown = 0.0
    for r in results:
        equity += r
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return {"trades": len(results), "win_rate": round(sum(r > 0 for r in results) / len(results), 4),
            "profit_factor": round(gains / losses, 3) if losses > 0 else None,
            "expectancy_r": round(sum(results) / len(results), 4), "total_r": round(sum(results), 3),
            "max_drawdown_r": round(drawdown, 3)}


def _lab_verdict(all_stats, oos_stats):
    if all_stats["trades"] < LAB_MIN_TRADES or oos_stats["trades"] < 8:
        return "insufficient", "Too few resolved examples to judge this setup on the loaded history."
    pf = all_stats["profit_factor"] or 0
    if oos_stats["expectancy_r"] > 0 and all_stats["expectancy_r"] > 0 and pf >= 1.1:
        return "supported", "Positive after modelled costs both overall and in the most recent (out-of-sample) 30%."
    if oos_stats["expectancy_r"] <= 0 and all_stats["expectancy_r"] <= 0:
        return "not_supported", "Negative after modelled costs overall and in the most recent 30%. Treat signals with caution."
    return "mixed", "Results change sign between earlier and recent history; the edge is unstable."


def strategy_lab(candles, features, spec, asset_class="fx", bar_seconds=BAR_SECONDS):
    """Cost-aware, non-overlapping replay of every strategy in the selected set.

    Entry is the NEXT bar's open and only if it is inside the plan's entry zone.
    A bar touching both SL and TP counts as a loss (conservative). Trades still
    open after LAB_HORIZON bars exit at that bar's close. Returns R-multiples net
    of the plan's modelled cost allowance; the last 30% is reported separately
    as an out-of-sample check. Historical replay only, never a forecast.
    """
    key = (spec.get("symbol"), asset_class, bar_seconds, len(candles),
           candles[-1].timestamp if candles else 0, candles[-1].close if candles else 0)
    if key in _LAB_CACHE:
        return _LAB_CACHE[key]
    trades, index, end = [], 200, len(candles) - LAB_HORIZON - 2
    while index <= end:
        candidate = _candidate_at(candles, features, index, asset_class)
        plan = (_plan(candles, features, index, candidate, spec)
                if candidate and not candidate.get("conflict") else None)
        nxt = candles[index + 1]
        if (plan is None or nxt.timestamp != candles[index].timestamp + bar_seconds
                or not plan["entry"]["low"] <= nxt.open <= plan["entry"]["high"]):
            index += 1
            continue
        buy = candidate["direction"] == "BUY"
        entry, stop, target = nxt.open, plan["stop_loss"], plan["take_profit"]
        risk = abs(entry - stop)
        if risk <= 0:
            index += 1
            continue
        exit_price, exit_index = None, None
        for step in range(1, LAB_HORIZON + 1):
            bar = candles[index + step]
            if bar.timestamp != candles[index].timestamp + step * bar_seconds:
                break
            hit_stop = bar.low <= stop if buy else bar.high >= stop
            hit_target = bar.high >= target if buy else bar.low <= target
            if hit_stop:
                exit_price = min(stop, bar.open) if buy else max(stop, bar.open)
            elif hit_target:
                exit_price = target
            elif step == LAB_HORIZON:
                exit_price = bar.close
            if exit_price is not None:
                exit_index = index + step
                break
        if exit_price is None:
            index += 1
            continue
        move = (exit_price - entry) if buy else (entry - exit_price)
        trades.append({"strategy": candidate["strategy"], "direction": candidate["direction"],
                       "opened_at": nxt.timestamp, "index": index,
                       "exit_at": candles[exit_index].timestamp + bar_seconds,
                       "r": round((move - plan["cost_allowance"]) / risk, 4)})
        index = exit_index + 1
    split = int(len(trades) * (1 - LAB_OOS_FRACTION))
    rows = []
    allowed = [s for s in STRATEGIES if asset_class in s.get("asset_classes", ["fx", "metal", "crypto"])
               and not (asset_class == "crypto" and s["id"] in CRYPTO_DISABLED)]
    for item in allowed:
        own = [t for t in trades if t["strategy"] == item["id"]]
        own_split = int(len(own) * (1 - LAB_OOS_FRACTION))
        overall, oos = _lab_stats(own), _lab_stats(own[own_split:])
        verdict, note = _lab_verdict(overall, oos)
        rows.append({"id": item["id"], "name": item["name"], "overall": overall,
                     "out_of_sample": oos, "verdict": verdict, "note": note})
    overall, oos = _lab_stats(trades), _lab_stats(trades[split:])
    verdict, note = _lab_verdict(overall, oos)
    result = {"method": "next_open_entry_cost_aware_replay", "horizon_bars": LAB_HORIZON,
              "bars_tested": len(candles), "from": candles[0].timestamp if candles else None,
              "to": candles[-1].timestamp + bar_seconds if candles else None,
              "portfolio": {"overall": overall, "out_of_sample": oos, "verdict": verdict, "note": note},
              "strategies": rows,
              "equity_r": [round(sum(t["r"] for t in trades[:k + 1]), 3) for k in range(len(trades))][-300:],
              "disclaimer": ("Historical replay of provider candles with a modelled cost allowance. Conservative "
                             "same-bar SL/TP handling, no slippage model, no swaps. Past results do not predict "
                             "future returns.")}
    samples = [{"time": candles[t["index"]].timestamp + bar_seconds, "exit_time": t["exit_at"], "r": t["r"],
                "x": meta_labeling.signal_features(candles, features, t["index"], t["direction"])} for t in trades]
    meta = meta_labeling.walk_forward(samples, embargo_seconds=bar_seconds)
    result["meta_filter"] = meta_labeling.public(meta)
    if len(_LAB_CACHE) > 12:
        _LAB_CACHE.clear()
        _META_CACHE.clear()
    _LAB_CACHE[key] = result
    _META_CACHE[key] = meta
    return result


def _line(kind, start, end, price, label):
    return {"kind": kind, "points": [{"timestamp": start, "price": price}, {"timestamp": end, "price": price}],
            "label": label, "color": COLORS[kind]}


def _draw_structure(candles, bar_seconds=BAR_SECONDS):
    window = candles[-21:-1] if len(candles) > 21 else candles
    if not window:
        return {"lines": [], "zones": [], "markers": []}
    start = window[0].timestamp
    end = candles[-1].timestamp + bar_seconds
    support = min(c.low for c in window)
    resistance = max(c.high for c in window)
    lines = [_line("support", start, end, support, "Support: recent buyers' boundary"),
             _line("resistance", start, end, resistance, "Resistance: recent sellers' boundary")]
    # Strict two-left/two-right pivots; the right-side confirmation must already exist.
    lows, highs = [], []
    for index in range(max(2, len(candles) - 100), len(candles) - 2):
        bar = candles[index]
        neighbors = candles[index - 2:index] + candles[index + 1:index + 3]
        point = {"timestamp": bar.timestamp, "price": bar.low,
                 "available_at": candles[index + 2].timestamp + bar_seconds}
        if all(bar.low < other.low for other in neighbors):
            lows.append(point)
        if all(bar.high > other.high for other in neighbors):
            highs.append({**point, "price": bar.high})
    for pivots, upward in ((lows, True), (highs, False)):
        if len(pivots) >= 2:
            a, b = pivots[-2:]
            if (upward and b["price"] > a["price"]) or (not upward and b["price"] < a["price"]):
                lines.append({"kind": "trend", "points": [a, b], "label": "Confirmed rising support" if upward else "Confirmed falling resistance",
                              "color": COLORS["trend"], "available_at": b["available_at"]})
    return {"lines": lines, "zones": [], "markers": []}


def _empty(symbol, source, now, reason, drawings=None, timeframe="M15"):
    return {"symbol": symbol, "action": "WAIT", "candidate_direction": None,
            "strategy": None, "strategy_label": "No confirmed setup", "quality_score": 0,
            "quality_label": "Checklist strength, not a win probability", "grade": "wait",
            "headline": "Wait for a clear setup", "reasons": [reason], "blockers": [],
            "entry": None, "stop_loss": None, "take_profit": None, "reward_risk": None,
            "invalidation": "A new completed candle may change the setup.", "expires_at": None,
            "holding_time": None, "patterns": [], "drawings": drawings or {"lines": [], "zones": [], "markers": []},
            "quote_age_seconds": None, "analysis_time": int(now), "last_bar_close": None,
            "source": source, "hypothetical": source != "live", "timeframe": timeframe,
            "bar_seconds": timeframe_seconds(timeframe), "indicators": {},
            "indicator_analysis": _indicator_analysis({}, 0)[0]}


def _source_blockers(context, now, last_close, bar_seconds=BAR_SECONDS):
    blockers = []
    source = context.get("source", "unknown")
    if source != "live":
        blockers.append("Practice data only. Connect a live provider before considering an entry.")
    if context.get("provider_configured") is False:
        blockers.append("Connect your market-data provider before considering an entry.")
    if context.get("feed_error"):
        blockers.append("The market feed reported a problem. Refresh it before considering an entry.")
    if context.get("halted"):
        blockers.append("Analysis is paused; resume it before considering a new entry.")
    if context.get("market_open") is False:
        blockers.append("The provider reports this market is closed.")
    if last_close > now:
        blockers.append("The newest candle has not closed yet.")
    elif now - last_close > 2 * bar_seconds:
        blockers.append("The closed-candle history is stale. Refresh the market feed.")
    quote = context.get("quote") or {}
    timestamp = quote.get("timestamp")
    price = quote.get("price")
    requested_age = context.get("max_quote_age_seconds", MAX_QUOTE_AGE)
    max_quote_age = requested_age if _finite(requested_age) and 1 <= requested_age <= 3600 else MAX_QUOTE_AGE
    age = None
    if not _finite(timestamp) or not _finite(price) or price <= 0:
        blockers.append("A fresh, timestamped live quote is required for an entry.")
    else:
        age = round(now - timestamp, 2)
        if timestamp > now + 5:
            blockers.append("The quote timestamp is ahead of the local clock.")
        elif age > max_quote_age:
            blockers.append("The live quote is stale. Refresh prices before entering.")
    raw = context.get("blockers", [])
    if isinstance(raw, str):
        raw = [raw]
    if isinstance(raw, list):
        blockers.extend(str(item)[:300] for item in raw if item)
    return list(dict.fromkeys(blockers)), age


def _analyze_one(symbol, candles, supplied_specs, context, now, timeframe="M15"):
    source = context.get("source", "unknown")
    timeframe = normalize_timeframe(context.get("timeframe", timeframe))
    bar_seconds = timeframe_seconds(timeframe)
    spec = validate_spec(symbol, supplied_specs)
    validate_candles(candles)
    if any(c.timestamp % bar_seconds for c in candles):
        raise ValueError(f"Use UTC-aligned {timeframe} candles for these strategies.")
    if any((b.timestamp - a.timestamp) < bar_seconds or (b.timestamp - a.timestamp) % bar_seconds
           for a, b in zip(candles, candles[1:])):
        raise ValueError(f"These strategies require {timeframe} candles, not a different interval.")
    if len(candles) > 1 and not any(b.timestamp - a.timestamp == bar_seconds for a, b in zip(candles, candles[1:])):
        raise ValueError(f"These strategies require {timeframe} candle spacing, not a different timeframe.")
    completed = [bar for bar in candles if bar.timestamp + bar_seconds <= now]
    if len(completed) < MIN_HISTORY:
        result = _empty(symbol, source, now, f"At least 201 completed {timeframe} candles are needed to check the trend and setup.", timeframe=timeframe)
        result["blockers"] = ["The chart is still warming up; no trade plan is available."]
        return result
    candles = completed
    features = calculate_features(candles)
    drawings = _draw_structure(candles, bar_seconds)
    last_close = candles[-1].timestamp + bar_seconds
    asset = spec.get("asset_class", "fx")
    candidate = _candidate_at(candles, features, len(candles) - 1, asset)
    result = _empty(symbol, source, now, "None of the strategy checklists confirms a new entry on the latest completed candle.", drawings, timeframe)
    result["indicators"] = features[-1]
    result["indicator_analysis"], indicator_blockers = _indicator_analysis(
        features[-1], candles[-1].close, context.get("indicator_filters"),
        candidate.get("direction") if candidate and not candidate.get("conflict") else None)
    result["last_bar_close"] = last_close
    result["trend"] = "up" if candles[-1].close > features[-1]["ema200"] else "down" if candles[-1].close < features[-1]["ema200"] else "flat"
    quoted_price = (context.get("quote") or {}).get("price")
    result["current_price"] = quoted_price if _finite(quoted_price) and quoted_price > 0 else candles[-1].close
    blockers, quote_age = _source_blockers(context, now, last_close, bar_seconds)
    blockers.extend(indicator_blockers)
    result["asset_class"] = asset
    if asset == "crypto":
        result["strategy_set"] = [item["id"] for item in STRATEGIES if "crypto" in item.get("asset_classes", ["crypto"])]
        if _volatility_shock(features, len(candles) - 1):
            blockers.append("Volatility shock: ATR is over 2.5x its recent median. Crypto entries pause until it normalises.")
        weekday = time.gmtime(last_close).tm_wday
        if weekday >= 5:
            result["liquidity_note"] = "Weekend crypto liquidity is usually thinner; spreads and gaps can be larger than modelled."
    elif asset == "metal":
        result["strategy_set"] = [item["id"] for item in STRATEGIES if "metal" in item.get("asset_classes", ["metal"])]
        hour = time.gmtime(candles[-1].timestamp).tm_hour
        result["session"] = ("rollover" if hour in GOLD_ROLLOVER_HOURS else "asia" if hour < GOLD_ASIA_END_HOUR
                             else "london_newyork" if hour in GOLD_ACTIVE_HOURS else "late_us")
        if _volatility_shock(features, len(candles) - 1):
            blockers.append("Volatility shock: ATR is over 2.5x its recent median. Gold entries pause until it normalises.")
        if hour in GOLD_ROLLOVER_HOURS:
            blockers.append("Gold daily rollover (21:00-23:00 UTC): spreads widen and liquidity thins. No new entries.")
        elif result["session"] == "asia":
            result["liquidity_note"] = "Asian session: gold is usually quietest now. Only range setups are allowed until 07:00 UTC."
    result["blockers"], result["quote_age_seconds"] = blockers, quote_age
    try:
        result["strategy_lab"] = strategy_lab(candles, features, {**spec, "symbol": symbol}, asset, bar_seconds)
    except (ValueError, KeyError, TypeError, ZeroDivisionError):
        result["strategy_lab"] = None
    if not candidate:
        result["patterns"] = [{"name": "Support and resistance structure", "status": "emerging", "direction": result["trend"],
                               "evidence": ["Boundaries use earlier completed candles; a confirmed entry trigger is still missing."]}]
        return result
    if candidate.get("conflict"):
        result["reasons"] = candidate["reasons"]
        return result
    plan = _plan(candles, features, len(candles) - 1, candidate, spec)
    meta = next(iter(v for k, v in _META_CACHE.items() if k[0] == symbol and k[3] == len(candles)
                     and k[4] == candles[-1].timestamp), None)
    if meta is not None:
        result["meta_score"] = meta_labeling.score_signal(
            meta, meta_labeling.signal_features(candles, features, len(candles) - 1, candidate["direction"]))
    if plan is None:
        result["reasons"] = ["A pattern appeared, but its stop/target geometry or nearby opposing level does not leave enough reward for the modelled risk."]
        return result

    expires = last_close + 2 * bar_seconds
    result.update(plan)
    result.update(candidate_direction=candidate["direction"], strategy=candidate["strategy"],
                  strategy_label=next(s["name"] for s in STRATEGIES if s["id"] == candidate["strategy"]),
                  quality_score=candidate["quality"], grade="strong" if candidate["quality"] >= 80 else "developing",
                  reasons=candidate["reasons"], expires_at=expires)
    result["patterns"] = [{"name": result["strategy_label"], "status": "confirmed", "direction": candidate["direction"],
                           "evidence": candidate["reasons"]}]
    result["holding_time"] = _historical_window(candles, features, candidate, plan, spec,
                                               bar_seconds, context.get("indicator_filters"))
    if now >= expires:
        result["blockers"].append("This entry setup has expired. Wait for a new completed-candle setup.")
    quote = context.get("quote") or {}
    quote_price = quote.get("price")
    if _finite(quote_price) and quote_price > 0:
        if quote_price < plan["entry"]["low"] or quote_price > plan["entry"]["high"]:
            result["blockers"].append("Price has left the entry zone. Do not chase it; wait for a new setup.")
    if result["blockers"]:
        result["action"] = "WAIT"
        result["headline"] = "Wait — the setup is not ready to enter"
    else:
        result["action"] = candidate["direction"]
        result["headline"] = "Buy setup inside the marked entry zone" if candidate["direction"] == "BUY" else "Sell setup inside the marked entry zone"
    result["hypothetical"] = source != "live"
    result["plan_note"] = "Indicative provider-price plan. Confirm the executable price, spread and order rules with your trading venue."
    start = last_close
    end = expires
    for kind, price, label in (("entry", plan["entry"]["price"], "Entry zone"), ("stop", plan["stop_loss"], "SL: stop-loss"),
                               ("target", plan["take_profit"], "TP: take-profit")):
        drawings["lines"].append(_line(kind, start, end, price, label))
    drawings["zones"] += [{"kind": "entry", "from_time": start, "to_time": end, "low": plan["entry"]["low"], "high": plan["entry"]["high"], "label": "Entry zone"},
                           {"kind": "risk", "from_time": start, "to_time": end, "low": min(plan["entry"]["price"], plan["stop_loss"]), "high": max(plan["entry"]["price"], plan["stop_loss"]), "label": "Risk to SL"},
                           {"kind": "target", "from_time": start, "to_time": end, "low": min(plan["entry"]["price"], plan["take_profit"]), "high": max(plan["entry"]["price"], plan["take_profit"]), "label": "Target area"}]
    drawings["markers"].append({"timestamp": candles[-1].timestamp, "price": candles[-1].close, "direction": candidate["direction"], "label": result["strategy_label"]})
    return result


def analyze_opportunities(data, specs=None, context=None, now=None, timeframe="M15"):
    """Analyze independent symbols and rank eligible setups without forcing a trade.

    ``context[symbol]`` carries ``source='live'``, a provider quote, blocker
    strings, market_open and halted flags. Without that explicit live context the
    decision is always WAIT, even if a hypothetical chart setup is identified.
    ``now`` is injectable for causal replay and deterministic tests.
    """
    now = time.time() if now is None else now
    if not _finite(now) or now <= 0:
        raise ValueError("Analysis time must be a positive Unix timestamp.")
    if not isinstance(data, dict):
        raise ValueError("Market data must map instrument names to candle lists.")
    timeframe = normalize_timeframe(timeframe)
    context = context or {}
    opportunities = {}
    for symbol, candles in data.items():
        pair_context = context.get(symbol) or {}
        try:
            opportunities[symbol] = _analyze_one(symbol, candles, specs, pair_context, now, timeframe)
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            result = _empty(symbol, pair_context.get("source", "unknown"), now, "The chart cannot be analysed until its data is valid.", timeframe=timeframe)
            result["blockers"] = [str(exc)[:300]]
            opportunities[symbol] = result
    ranked = sorted(opportunities, key=lambda s: (opportunities[s]["action"] not in ("BUY", "SELL"),
                                                 -opportunities[s]["quality_score"], s))
    actionable = [symbol for symbol in ranked if opportunities[symbol]["action"] in ("BUY", "SELL")]
    return {"opportunities": opportunities, "ranked": ranked, "best_symbol": actionable[0] if actionable else None,
            "strategies": STRATEGIES, "analysis_time": int(now), "timeframe": timeframe,
            "custom_indicators": [dict(item) for item in CUSTOM_INDICATORS],
            "quality_note": "Checklist strength ranks detected setups; it is not a probability of winning.",
            "time_note": "Holding windows are estimates or planning ranges, never a promised closing time."}
