"""Descriptive saved-observation analytics and explicit-assumption risk sizing.

All functions are pure: no provider requests, execution, persistence or training.
Saved outcomes describe hypothetical barrier observations, never verified P&L.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, localcontext, ROUND_FLOOR
import math
import statistics
import time

from trading_agent.core import calculate_features, validate_candles
from trading_agent.timeframes import normalize_timeframe, timeframe_seconds, aggregate_candles


NOTE = "Hypothetical observations, not executed trades or P&L."
SESSION_METHOD = ("Fixed UTC issue-time windows: 00–07 Asia, 07–13 Europe, "
                  "13–21 US, 21–24 late. Labels do not adjust for daylight saving or exchange holidays.")
REGIME_METHOD = ("Completed, consecutive candles only; EMA50/100 and ADX14 >= 25 describe trend. "
                 "High volatility means ATR14/close exceeds the 90th percentile of at least 60 preceding observations.")


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def session_utc(timestamp):
    """Return a reproducible time-of-day bin, not an exchange session claim."""
    if not _finite(timestamp) or timestamp <= 0:
        return "UNKNOWN"
    try:
        hour = datetime.fromtimestamp(timestamp, timezone.utc).hour
    except (OSError, OverflowError, ValueError):
        return "UNKNOWN"
    return ("ASIA_UTC_00_07" if hour < 7 else "EUROPE_UTC_07_13" if hour < 13 else
            "US_UTC_13_21" if hour < 21 else "LATE_UTC_21_24")


def _wilson(success, count):
    if not count:
        return None
    z = 1.959963984540054
    p, z2 = success/count, z*z
    center = (p + z2/(2*count))/(1 + z2/count)
    half = z*math.sqrt(p*(1-p)/count + z2/(4*count*count))/(1 + z2/count)
    return {"lower": max(0., center-half), "upper": min(1., center+half),
            "level": .95, "method": "Wilson binomial; descriptive, assumes independent trials"}


def _level_r(record):
    entry, stop, target = (record.get(name) for name in ("entry", "stop_loss", "take_profit"))
    if not all(_finite(value) and value > 0 for value in (entry, stop, target)):
        return None
    side = record.get("side")
    valid = stop < entry < target if side == "BUY" else target < entry < stop if side == "SELL" else False
    if not valid:
        return None
    if record.get("status") == "FAILURE":
        return -1.
    if record.get("status") == "SUCCESS":
        value = abs(target-entry)/abs(entry-stop)
        return value if math.isfinite(value) else None
    return None


def _summary(records, small_sample_threshold):
    statuses = Counter(record.get("status", "UNKNOWN") for record in records)
    success, failure = statuses["SUCCESS"], statuses["FAILURE"]
    decisive = success+failure
    values = [value for record in records if (value := _level_r(record)) is not None]
    scale = (max(abs(value) for value in values) or 1.) if values else 1.
    normalized = [value/scale for value in values]
    r_summary = {"count": len(values), "missing_level_count": decisive-len(values),
                 "mean": statistics.fmean(normalized)*scale if values else None,
                 "median": statistics.median(normalized)*scale if values else None,
                 "standard_deviation": statistics.stdev(normalized)*scale if len(values) > 1 else None,
                 "minimum": min(values) if values else None, "maximum": max(values) if values else None,
                 "small_sample": len(values) < small_sample_threshold,
                 "basis": "Frozen target/risk for SUCCESS; -1 for FAILURE. Level-only assumption; spread, slippage and fills unknown. Unclear/expired/open excluded."}
    return {"total": len(records), "success": success, "failure": failure,
            "unclear": sum(count for status, count in statuses.items() if status not in {"SUCCESS", "FAILURE", "EXPIRED", "OPEN"}),
            "expired": statuses["EXPIRED"], "open": statuses["OPEN"], "decisive": decisive,
            "conditional_success_fraction": success/decisive if decisive else None,
            "conditional_success_interval": _wilson(success, decisive),
            "small_sample": decisive < small_sample_threshold,
            "small_sample_threshold": small_sample_threshold, "planned_level_r": r_summary}


def opportunity_statistics(records, *, small_sample_threshold=30):
    """Summarize all supplied frozen journal rows, including unresolved cases.

    No present-day regime or replacement entry is backfilled into older records.
    Fractions/intervals condition on decisive observations and are not forecasts.
    """
    if isinstance(small_sample_threshold, bool) or not isinstance(small_sample_threshold, int) or small_sample_threshold < 1:
        raise ValueError("Small-sample threshold must be a positive integer.")
    rows = list(records)
    if any(not isinstance(record, dict) for record in rows):
        raise ValueError("Opportunity analytics require saved observation objects.")
    dimensions = {name: defaultdict(list) for name in ("strategy", "timeframe", "symbol", "session", "direction", "regime")}
    for record in rows:
        regime = record.get("regime_at_issue")
        if isinstance(regime, dict):
            regime = regime.get("label")
        labels = {"strategy": record.get("strategy_id") or record.get("strategy"),
                  "timeframe": record.get("timeframe"), "symbol": record.get("symbol"),
                  "session": session_utc(record.get("issued_at", record.get("created_at"))),
                  "direction": record.get("side"), "regime": regime}
        for name, label in labels.items():
            dimensions[name][str(label) if label not in (None, "") else "UNKNOWN"].append(record)
    return {"overall": _summary(rows, small_sample_threshold),
            "breakdowns": {name: {key: _summary(group, small_sample_threshold) for key, group in sorted(groups.items())}
                           for name, groups in dimensions.items()},
            "session_method": SESSION_METHOD,
            "note": NOTE + " Conditional success excludes unclear, expired and open observations. Correlated/overlapping observations can make binomial intervals optimistic; no future win probability is inferred.",
            "regime_method": "Only a regime frozen at issue time is grouped; legacy observations without one remain UNKNOWN."}


def _continuous_suffix(candles, seconds):
    start = 0
    for index in range(1, len(candles)):
        a, b = candles[index-1].timestamp, candles[index].timestamp
        weekend = (seconds == 86400 and b-a == 3*seconds and
                   datetime.fromtimestamp(a, timezone.utc).weekday() == 4 and
                   datetime.fromtimestamp(b, timezone.utc).weekday() == 0)
        if b-a != seconds and not weekend:
            start = index
    return candles[start:]


def _quantile(values, fraction):
    ordered = sorted(values)
    index = (len(ordered)-1)*fraction
    lower = int(index)
    return ordered[lower] + (ordered[min(lower+1, len(ordered)-1)]-ordered[lower])*(index-lower)


def regime_context(candles, timeframe="M15", *, now=None):
    """Describe the newest closed consecutive history without a forecast."""
    tf = normalize_timeframe(timeframe)
    seconds = timeframe_seconds(tf)
    current = time.time() if now is None else now
    if not _finite(current) or current <= 0:
        raise ValueError("Context time must be a positive Unix timestamp.")
    rows = list(candles)
    if rows:
        validate_candles(rows)
    if any(bar.timestamp % seconds for bar in rows):
        raise ValueError("Candle openings must align with the context timeframe.")
    closed = [bar for bar in rows if bar.timestamp+seconds <= current]
    suffix = _continuous_suffix(closed, seconds)
    close_at = suffix[-1].timestamp+seconds if suffix else None
    stale = close_at is None or current-close_at > 2*seconds
    result = {"timeframe": tf, "label": "WARMING_UP", "direction": "NEUTRAL",
              "status": "missing" if not closed else "warming_up", "stale": stale,
              "last_bar_close": close_at, "completed_bars": len(closed), "consecutive_bars": len(suffix),
              "history_gap_truncated": len(suffix) != len(closed), "required_bars": 100,
              "adx14": None, "atr_percent": None, "volatility_percentile_reference": None,
              "ema50": None, "ema100": None, "method": REGIME_METHOD,
              "note": "Descriptive saved-candle context; freshness does not verify a live source."}
    if len(suffix) < 100:
        return result
    features = calculate_features(suffix)
    latest = features[-1]
    e50, e100, adx, atr = (latest.get(key) for key in ("ema50", "ema100", "adx14", "atr14"))
    if not all(_finite(value) for value in (e50, e100, adx, atr)):
        return result
    close = suffix[-1].close
    direction = "BULLISH" if close >= e50 > e100 else "BEARISH" if close <= e50 < e100 else "NEUTRAL"
    prior = [feature["atr14"]/bar.close for bar, feature in zip(suffix[:-1], features[:-1])
             if _finite(feature.get("atr14")) and feature["atr14"] > 0]
    reference = _quantile(prior[-252:], .9) if len(prior) >= 60 else None
    high = reference is not None and atr/close > reference
    label = "HIGH_VOLATILITY" if high else "TREND" if adx >= 25 and direction != "NEUTRAL" else "RANGE"
    result.update(label=label, direction=direction, status="stale" if stale else "current",
                  adx14=adx, atr_percent=100*atr/close, ema50=e50, ema100=e100,
                  volatility_percentile_reference={"quantile": .9, "atr_fraction": reference, "count": min(252, len(prior)),
                                                   "excludes_current": True} if reference is not None else None)
    return result


def multi_timeframe_confluence(histories, symbol, *, now=None):
    """Use real cached frames or complete lower-frame aggregation; never upsample."""
    if not isinstance(histories, dict) or not isinstance(symbol, str) or not symbol:
        raise ValueError("Confluence requires timeframe histories and a symbol.")
    current = time.time() if now is None else now
    available = {}
    for name, symbols in histories.items():
        if not isinstance(symbols, dict):
            raise ValueError("Each timeframe history must map symbols to candle lists.")
        tf = normalize_timeframe(name)
        if symbol in symbols:
            available[tf] = list(symbols[symbol])
    frames = {}
    for target in ("M15", "H1", "H4", "D1"):
        candidates = []
        for source, bars in available.items():
            if timeframe_seconds(source) > timeframe_seconds(target) or timeframe_seconds(target) % timeframe_seconds(source):
                continue
            aggregated = aggregate_candles(bars, source, target, now=current)
            context = regime_context(aggregated, target, now=current)
            context.update(history_basis="provided" if source == target else "complete_aggregation", aggregated_from=None if source == target else source)
            score = (context["status"] == "current", context["last_bar_close"] or 0,
                     context["consecutive_bars"], source == target)
            candidates.append((score, context))
        frames[target] = max(candidates, key=lambda item: item[0])[1] if candidates else regime_context([], target, now=current)
        frames[target].setdefault("history_basis", "missing")
        frames[target].setdefault("aggregated_from", None)
    usable = {name: frame for name, frame in frames.items() if frame["status"] == "current"}
    bullish = [name for name, frame in usable.items() if frame["direction"] == "BULLISH"]
    bearish = [name for name, frame in usable.items() if frame["direction"] == "BEARISH"]
    neutral = [name for name, frame in usable.items() if frame["direction"] == "NEUTRAL"]
    return {"symbol": symbol, "frames": frames, "usable_frames": len(usable), "bullish": bullish, "bearish": bearish,
            "neutral": neutral, "conflict": bool(bullish and bearish),
            "agreement": "CONFLICT" if bullish and bearish else "BULLISH" if len(bullish) >= 2 else "BEARISH" if len(bearish) >= 2 else "INSUFFICIENT",
            "note": "Descriptive EMA direction agreement on current completed histories. Missing, warming and stale frames are excluded; this is not a win probability."}


def position_size(payload):
    """Calculate a capped size from an explicit account-currency unit value.

    sl_distance and price_unit share price units. value_per_price_unit is the
    account-currency loss for one price_unit move per one chosen size unit.
    Nothing infers a broker contract, FX conversion, margin or executable size.
    """
    allowed = {"account_size", "account_currency", "risk_percent", "sl_distance", "entry", "stop_loss",
               "price_unit", "value_per_price_unit", "size_step", "min_size", "max_size", "size_unit"}
    if not isinstance(payload, dict) or set(payload)-allowed:
        raise ValueError("Use account size, risk %, SL distance and an explicit account-currency unit value.")
    def number(name, default=None, *, zero=False):
        value = payload.get(name, default)
        if not _finite(value) or (value < 0 if zero else value <= 0):
            raise ValueError(f"{name} must be a finite {'nonnegative' if zero else 'positive'} number.")
        if value > 1e15:
            raise ValueError(f"{name} exceeds the supported bound.")
        return Decimal(str(value))
    account = number("account_size")
    risk = number("risk_percent")
    if risk > 100:
        raise ValueError("Risk percent must not exceed 100.")
    has_levels = "entry" in payload or "stop_loss" in payload
    if has_levels and "sl_distance" in payload:
        raise ValueError("Choose SL distance or entry/stop levels, not both.")
    if has_levels:
        distance = abs(number("entry")-number("stop_loss"))
        if not distance:
            raise ValueError("Entry and stop-loss must differ.")
    else:
        distance = number("sl_distance")
    unit, value = number("price_unit"), number("value_per_price_unit")
    step, minimum = number("size_step", .01), number("min_size", 0, zero=True)
    maximum = number("max_size") if payload.get("max_size") is not None else None
    if maximum is not None and maximum < minimum:
        raise ValueError("Maximum size must be at least minimum size.")
    currency, size_unit = payload.get("account_currency", "UNSPECIFIED"), payload.get("size_unit", "size_unit")
    if any(not isinstance(label, str) or not label.strip() or len(label) > 32 for label in (currency, size_unit)):
        raise ValueError("Currency and size-unit labels must be 1–32 characters.")
    with localcontext() as context:
        context.prec = 50
        budget = account*risk/100
        per_size = distance/unit*value
        raw = budget/per_size
        capped = min(raw, maximum) if maximum is not None else raw
        sized = (capped/step).to_integral_value(rounding=ROUND_FLOOR)*step
        below_minimum = sized < minimum
        if below_minimum:
            sized = Decimal(0)
        at_risk = sized*per_size
        outputs = (budget, per_size, raw, sized, at_risk, budget-at_risk)
        if any(not result.is_finite() or abs(result) > Decimal("1e300") for result in outputs):
            raise ValueError("Input scale exceeds the supported calculation range.")
        result = {"risk_budget": float(budget), "loss_per_size_unit_at_stop": float(per_size),
                  "unrounded_size": float(raw), "size": float(sized), "assumed_loss_at_stop": float(at_risk),
                  "unused_risk_budget": float(budget-at_risk), "below_minimum": below_minimum,
                  "capped_by_maximum": maximum is not None and raw > maximum,
                  "account_currency": currency.strip(), "size_unit": size_unit.strip(),
                  "inputs": dict(payload), "rounding": "Down to size_step; never rounded above the risk budget.",
                  "note": "Arithmetic planning only. Unit value is supplied by the user in account currency; contract size/conversion are not inferred. Spread, slippage, gaps, commissions and margin are excluded; actual loss can differ. No order is placed."}
    return result
