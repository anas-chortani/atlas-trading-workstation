"""Causal trend, momentum and volatility indicators using completed OHLC.

This module has no import of core.py, so calculate_features can call it without
a circular dependency. Values are descriptive observations, not calibrated trade
odds. Undefined/warming-up calculations remain None rather than invented zeros.

Formula references checked 2026-11-07:
https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide
https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/DMI
https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/cci
https://www.tradingview.com/support/solutions/43000502001-commodity-channel-index-cci/
"""
from __future__ import annotations

from copy import deepcopy
import math


INDICATOR_CATALOG = {
    "trend": [
        {"id": "ema9_20", "name": "EMA 9 / 20", "warmup": 20,
         "purpose": "Smooth shorter-term prices and compare trend direction.",
         "formula": "SMA-seeded exponential averages, alpha = 2 / (period + 1)."},
        {"id": "ema50_100", "name": "EMA 50 / 100", "warmup": 100,
         "formula": "SMA-seeded exponential averages, alpha = 2 / (period + 1)."},
        {"id": "sma20_50_200", "name": "SMA 20 / 50 / 200", "warmup": 200,
         "formula": "Arithmetic mean of the last 20, 50 or 200 completed closes."},
        {"id": "ema200", "name": "EMA 200", "warmup": 200,
         "purpose": "Describe the longer observed price trend.",
         "formula": "SMA-seeded 200-close EMA; alpha = 2 / 201."},
        {"id": "ichimoku", "name": "Ichimoku Cloud (9, 26, 52)", "warmup": 78,
         "purpose": "Combine trend, range midpoints and descriptive support/resistance.",
         "formula": "9/26-bar high-low midpoints; span A is their midpoint, span B is the 52-bar midpoint. Cloud spans are plotted 26 bars ahead.",
         "note": "Full current cloud needs 78 observed completed bars. Forward plot positions are indicators, not future prices. Chikou is a visual backshift only, never a historical model feature."},
        {"id": "adx14", "name": "ADX / +DI / -DI (14)", "warmup": 28,
         "formula": "Wilder-smoothed true range and directional movement. First ADX averages 14 DX observations at index 27."},
        {"id": "zigzag", "name": "ZigZag · confirmed ATR swings", "warmup": 15,
         "purpose": "Highlight significant confirmed close-price swings.", "display": "structure",
         "formula": "Atlas close-based variant: reversal distance is two ATR14 values frozen when a candidate extreme is updated.",
         "note": "Confirmed pivots appear only after reversal confirmation. Latest candidate is provisional. This is an ATR variant, not the usual fixed-percent ZigZag."},
        {"id": "fibonacci", "name": "Fibonacci retracement", "warmup": None,
         "purpose": "Inspect potential pullback levels between confirmed opposite swings.", "display": "levels",
         "formula": "Retracements 0, 23.6, 38.2, 50, 61.8, 78.6 and 100 percent from the latest confirmed swing leg.",
         "note": "Requires two confirmed opposite swings. Fifty percent is a conventional retracement, not a Fibonacci ratio. Manual two-anchor drawing remains available."},
        {"id": "pivot_points", "name": "Pivot Points · traditional floor", "warmup": None,
         "purpose": "Show reference support and resistance from a completed prior session.", "display": "levels",
         "formula": "P=(H+L+C)/3; R1=2P-L; S1=2P-H; R2/S2=P±(H-L); R3=H+2(P-L); S3=L-2(H-P).",
         "note": "Intraday references use a complete prior UTC day or a genuine cached completed D1 candle. Missing sessions stay unavailable; daily charts use the previous observed daily candle."},
        {"id": "camarilla", "name": "Camarilla Pivot Points", "warmup": None,
         "purpose": "Inspect intraday support/resistance around the prior session close.", "display": "levels",
         "formula": "H1–H4/L1–L4 = previous close ± 1.1 × previous range / (12, 6, 4, 2).",
         "note": "Same completed-session rules as floor pivots. These levels do not guarantee a reversal or breakout."},
    ],
    "momentum": [
        {"id": "rsi14", "name": "RSI (14)", "warmup": 15,
         "formula": "Wilder-smoothed average gains/losses; 0–100, with flat prices defined as 50."},
        {"id": "macd", "name": "MACD (12, 26, 9)", "warmup": 34,
         "formula": "EMA12 minus EMA26; EMA9 signal and MACD-minus-signal histogram."},
        {"id": "stochastic_k14", "name": "Stochastic (14, 3)", "warmup": 16,
         "formula": "Fast %K = 100 × (close − 14-bar low) / (14-bar high − low); %D = three %K mean."},
        {"id": "roc10", "name": "Rate of change (10)", "warmup": 11,
         "formula": "100 × (current close / close 10 bars earlier − 1)."},
        {"id": "momentum10", "name": "Momentum (10)", "warmup": 11,
         "purpose": "Measure the speed and strength of observed price change.",
         "formula": "Current completed close minus the close ten observed bars earlier; zero-centered price units, distinct from percentage ROC."},
        {"id": "cci20", "name": "CCI (20)", "warmup": 20,
         "formula": "(typical price − 20-bar mean) / (0.015 × mean absolute deviation); typical = (H + L + C) / 3."},
    ],
    "volatility": [
        {"id": "atr_pct", "name": "ATR (14) / ATR %", "warmup": 14,
         "formula": "Wilder true-range average; ATR % = 100 × ATR / close."},
        {"id": "bollinger", "name": "Bollinger Bands (20, 2)", "warmup": 20,
         "formula": "20-close SMA ± two population standard deviations; bandwidth = 100 × (upper − lower) / middle."},
        {"id": "donchian", "name": "Donchian channel (20)", "warmup": 20,
         "formula": "Highest high and lowest low of the last 20 completed bars; separate prior boundaries exclude the current bar."},
    ],
}


def catalog():
    result=deepcopy(INDICATOR_CATALOG)
    purposes={"ema50_100":"Smooth prices and describe trend alignment.",
              "sma20_50_200":"Compare shorter and longer average prices.",
              "adx14":"Measure trend strength; directional indices provide direction.",
              "rsi14":"Describe momentum and relative overbought/oversold context.",
              "macd":"Compare trend and momentum changes using exponential averages.",
              "stochastic_k14":"Locate the close within its recent observed trading range.",
              "roc10":"Describe percentage price change over ten observed bars.",
              "cci20":"Measure typical-price deviation from its recent average.",
              "atr_pct":"Measure range volatility in price units and as a percentage.",
              "bollinger":"Describe volatility and relative price position around an average.",
              "donchian":"Show the recent high-low range and prior breakout boundaries."}
    for group in result.values():
        for item in group:item.setdefault('purpose',purposes.get(item['id'],'Additional technical context.'))
    return result


def supporting_catalog():
    """Existing complementary tools; measured volume retains its provenance."""
    return [
        {'id':'atr_pct','name':'ATR / ATR %','purpose':'Compare observed range volatility; it does not give trade direction.'},
        {'id':'donchian','name':'Donchian channel','purpose':'Compare the recent observed high-low range and prior boundaries.'},
        {'id':'volume','name':'Volume / feed activity','purpose':'Display only source-provided volume or explicitly labelled received quote counts; missing stays missing.'},
        {'id':'vwap','name':'Session VWAP','purpose':'Provide a trade-volume-weighted reference when genuine trade volume exists; quote counts are not traded volume.'},
    ]


def _finite(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _safe(value):
    return value if _finite(value) else None


def _mean(values):
    if not values or not all(_finite(value) for value in values):
        return None
    # Divide before summing to avoid overflow in otherwise valid large prices.
    return _safe(sum(value/len(values) for value in values))


def _percent(numerator, denominator):
    if not _finite(numerator) or not _finite(denominator) or denominator <= 0:
        return None
    fraction = numerator/denominator
    return _safe(fraction*100)


def _adx(candles, period=14):
    count = len(candles)
    plus, minus, adx = [None]*count, [None]*count, [None]*count
    if count <= period:
        return plus, minus, adx
    true_ranges, up_moves, down_moves = [], [], []
    for index in range(1, count):
        bar, previous = candles[index], candles[index-1]
        up = bar.high-previous.high
        down = previous.low-bar.low
        true_ranges.append(max(bar.high-bar.low, abs(bar.high-previous.close), abs(bar.low-previous.close)))
        up_moves.append(up if up > down and up > 0 else 0.)
        down_moves.append(down if down > up and down > 0 else 0.)
    smooth_tr = _mean(true_ranges[:period])
    smooth_up = _mean(up_moves[:period])
    smooth_down = _mean(down_moves[:period])
    dx_values, previous_adx = [], None
    for index in range(period, count):
        if index > period:
            raw_index = index-1
            smooth_tr = _safe(smooth_tr*((period-1)/period)+true_ranges[raw_index]/period) if smooth_tr is not None else None
            smooth_up = _safe(smooth_up*((period-1)/period)+up_moves[raw_index]/period) if smooth_up is not None else None
            smooth_down = _safe(smooth_down*((period-1)/period)+down_moves[raw_index]/period) if smooth_down is not None else None
        if not all(_finite(value) for value in (smooth_tr, smooth_up, smooth_down)):
            continue
        plus[index] = min(100., max(0., _percent(smooth_up, smooth_tr))) if smooth_tr > 0 else 0.
        minus[index] = min(100., max(0., _percent(smooth_down, smooth_tr))) if smooth_tr > 0 else 0.
        total = plus[index]+minus[index]
        dx = 100*abs(plus[index]-minus[index])/total if total else 0.
        dx_values.append(dx)
        if len(dx_values) == period:
            previous_adx = _mean(dx_values)
            adx[index] = previous_adx
        elif len(dx_values) > period and previous_adx is not None:
            previous_adx = previous_adx*((period-1)/period)+dx/period
            adx[index] = min(100., max(0., previous_adx))
    return plus, minus, adx


def extend_features(candles, base_features):
    """Return new feature dictionaries; do not mutate the caller's base list.

    Input candle chronology and OHLC validation belongs to core.calculate_features.
    This function rejects length mismatches and preserves all supplied base keys.
    """
    if len(candles) != len(base_features):
        raise ValueError("Indicator features must match the candle list length.")
    if not candles:
        return []
    result = [dict(feature) for feature in base_features]
    plus, minus, adx = _adx(candles)
    closes = [bar.close for bar in candles]
    typical = [bar.high/3+bar.low/3+bar.close/3 for bar in candles]
    stochastic = [None]*len(candles)
    keys = ("sma20", "sma50", "sma200", "adx14", "plus_di14", "minus_di14",
            "stochastic_k14", "stochastic_d3", "roc10", "cci20", "atr_pct",
            "bollinger_upper20", "bollinger_middle20", "bollinger_lower20", "bollinger_bandwidth_pct",
            "donchian_high20", "donchian_low20", "prior_donchian_high20", "prior_donchian_low20")
    for index, (bar, item) in enumerate(zip(candles, result)):
        item.update({key: None for key in keys})
        item.update(adx14=adx[index], plus_di14=plus[index], minus_di14=minus[index])
        for period in (20, 50, 200):
            if index+1 >= period:
                item[f"sma{period}"] = _mean(closes[index-period+1:index+1])
        item["atr_pct"] = _percent(item.get("atr14"), bar.close)
        if index >= 10:
            ratio = bar.close/closes[index-10]
            item["roc10"] = _safe((ratio-1)*100)
        if index >= 13:
            rows = candles[index-13:index+1]
            high, low = max(row.high for row in rows), min(row.low for row in rows)
            # A completely flat window has no directional position; 50 is its
            # explicitly documented neutral convention rather than a divide error.
            stochastic[index] = min(100., max(0., 100*((bar.close-low)/(high-low)))) if high > low else 50.
            item["stochastic_k14"] = stochastic[index]
        if index >= 15:
            item["stochastic_d3"] = _mean(stochastic[index-2:index+1])
        if index >= 19:
            rows = candles[index-19:index+1]
            item["donchian_high20"] = max(row.high for row in rows)
            item["donchian_low20"] = min(row.low for row in rows)
            center = item["sma20"]
            prices = closes[index-19:index+1]
            if center is not None:
                # hypot rescales internally, avoiding a square overflow for
                # large but finite price levels. Population divisor is explicit.
                deviation = math.hypot(*((value-center)/math.sqrt(20) for value in prices))
                upper, lower = _safe(center+2*deviation), _safe(center-2*deviation)
                item.update(bollinger_middle20=center, bollinger_upper20=upper, bollinger_lower20=lower,
                            bollinger_bandwidth_pct=_percent(4*deviation, center))
            window = typical[index-19:index+1]
            tp_average = _mean(window)
            if tp_average is not None:
                mad = _mean([abs(value-tp_average) for value in window])
                denominator=.015*mad if mad is not None else None
                item["cci20"] = _safe((typical[index]-tp_average)/denominator) if denominator is not None and denominator > 0 else 0. if mad == 0 else None
        if index >= 20:
            previous = candles[index-20:index]
            item["prior_donchian_high20"] = max(row.high for row in previous)
            item["prior_donchian_low20"] = min(row.low for row in previous)
        # Reject invalid derived arithmetic without destroying valid base data.
        for key in keys:
            item[key] = _safe(item[key])
    from .indicator_extras import advanced_features
    return advanced_features(candles,result)


def family_summary(latest, close):
    """Summarize distinct questions, not add correlated indicators into win odds."""
    if not isinstance(latest, dict):
        raise ValueError("An indicator summary needs a feature object.")
    families = []

    def check(identifier, label, value, bias="NEUTRAL", detail=""):
        available = _finite(value) and bias!="UNAVAILABLE"
        return {"id": identifier, "name": label, "value": value if available else None,
                "status": "ready" if available else "warming_up", "bias": bias if available else "UNAVAILABLE", "detail": detail}

    e50, e100 = latest.get("ema50"), latest.get("ema100")
    ema_bias = ("BULLISH" if close > e50 > e100 else "BEARISH" if close < e50 < e100 else "NEUTRAL") if all(_finite(v) for v in (close,e50,e100)) else "UNAVAILABLE"
    s20, s50, s200 = (latest.get(key) for key in ("sma20", "sma50", "sma200"))
    sma_bias = ("BULLISH" if close > s20 > s50 > s200 else "BEARISH" if close < s20 < s50 < s200 else "NEUTRAL") if all(_finite(v) for v in (close,s20,s50,s200)) else "UNAVAILABLE"
    a, p, m = (latest.get(key) for key in ("adx14", "plus_di14", "minus_di14"))
    adx_bias = ("BULLISH" if a >= 25 and p > m else "BEARISH" if a >= 25 and m > p else "NEUTRAL") if all(_finite(v) for v in (a,p,m)) else "UNAVAILABLE"
    trend_checks = [check("ema50_100", "EMA 50 / 100", e50, ema_bias, "EMA alignment describes trend direction."),
                    check("sma20_50_200", "SMA 20 / 50 / 200", s200, sma_bias, "Ordered averages indicate trend alignment."),
                    check("adx14", "ADX (14)", a, adx_bias, "ADX measures strength; +DI / -DI supply direction. Below 25 is not a strong-trend confirmation.")]
    ca,cb=latest.get('ichimoku_cloud_a'),latest.get('ichimoku_cloud_b')
    cloud_bias=("BULLISH" if close>max(ca,cb) else "BEARISH" if close<min(ca,cb) else "NEUTRAL") if all(_finite(v) for v in (close,ca,cb)) else "UNAVAILABLE"
    trend_checks.append(check('ichimoku','Ichimoku current cloud',ca,cloud_bias,
                              'Price relative to the cloud known at this bar; forward spans are descriptive plots, not forecasts.'))
    momentum_checks = []
    for key,label,upper,lower in (("rsi14","RSI (14)",55.,45.),("macd_hist","MACD histogram",0.,0.),("roc10","ROC (10)",0.,0.),("momentum10","Momentum (10)",0.,0.),("cci20","CCI (20)",100.,-100.)):
        value=latest.get(key)
        bias="BULLISH" if _finite(value) and value>upper else "BEARISH" if _finite(value) and value<lower else "NEUTRAL"
        momentum_checks.append(check(key,label,value,bias,"Extremes do not establish that a reversal will happen."))
    k,d=latest.get("stochastic_k14"),latest.get("stochastic_d3")
    stoch_bias="BULLISH" if _finite(k) and _finite(d) and k>d else "BEARISH" if _finite(k) and _finite(d) and k<d else "NEUTRAL"
    momentum_checks.append(check("stochastic_k14","Stochastic (14, 3)",k if _finite(d) else None,stoch_bias,"Fast %K relative to its three-bar %D; 80/20 are context levels, not orders."))
    volatility_checks=[check("atr_pct","ATR %",latest.get("atr_pct"),detail="Range-based volatility, not bullish/bearish direction."),
                       check("bollinger_bandwidth_pct","Bollinger bandwidth %",latest.get("bollinger_bandwidth_pct"),detail="Band width measures dispersion; a narrow band alone does not predict breakout direction."),
                       check("donchian_high20","Donchian high / low",latest.get("donchian_high20"),detail="20-bar completed price extremes; prior boundaries are separate fields for causal breakout checks.")]
    for identifier,name,checks in (("trend","Trend",trend_checks),("momentum","Momentum",momentum_checks),("volatility","Volatility",volatility_checks)):
        bullish=sum(item["bias"]=="BULLISH" for item in checks)
        bearish=sum(item["bias"]=="BEARISH" for item in checks)
        ready=sum(item["status"]=="ready" for item in checks)
        bias="BULLISH" if bullish>bearish else "BEARISH" if bearish>bullish else "NEUTRAL" if ready else "UNAVAILABLE"
        families.append({"id":identifier,"name":name,"bias":bias,"ready":ready,"total":len(checks),"checks":checks})
    directional=trend_checks+momentum_checks
    bull=sum(item["bias"]=="BULLISH" for item in directional)
    bear=sum(item["bias"]=="BEARISH" for item in directional)
    result={"families":families,"confluence":{"bullish":bull,"bearish":bear,
             "neutral":sum(item["bias"]=="NEUTRAL" for item in directional),
             "unavailable":sum(item["bias"]=="UNAVAILABLE" for item in directional),
             "direction":"BULLISH" if bull>bear else "BEARISH" if bear>bull else "MIXED",
             "label":"Descriptive agreement, not a confidence percentage or independent evidence."},
             "note":"Trend asks direction/strength; momentum asks speed; volatility asks dispersion. Indicators share price inputs and can agree while all being wrong."}
    result.update({item["id"]:deepcopy(item) for item in families})
    return result
