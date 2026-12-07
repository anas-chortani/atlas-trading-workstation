"""Causal feature groups from observed completed candles; no market-data calls.

Higher-timeframe candles are immutable, complete UTC buckets. A feature at t
uses only buckets whose CLOSE time is <= t, with no upsampling, interpolation
or future partial bucket. Missing feature values use zero plus an explicit
availability mask; those zeros are a model representation, never market prices
or measured activity. Group coverage eligibility examines development rows only.
"""
from __future__ import annotations

from bisect import bisect_right
from copy import deepcopy
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import math
import statistics
import time

from trading_agent.core import Candle, atr, calculate_features, ema, validate_candles
from trading_agent.timeframes import aggregate_candles, normalize_timeframe, timeframe_seconds


VERSION="atlas-causal-feature-groups-v2"
MIN_CONTEXT_OBSERVATIONS=30
MIN_CONTEXT_FRACTION=.5
MAX_BARS=5000
MAX_FEATURE_MAGNITUDE=1000.
CONTEXT_TIMEFRAMES=("M15","H1","H4","D1")


def _finite(value):
    return not isinstance(value,bool) and isinstance(value,(int,float)) and math.isfinite(value)


def _ratio(numerator,denominator):
    if not _finite(numerator) or not _finite(denominator) or denominator<=0:return None
    result=numerator/denominator
    return max(-MAX_FEATURE_MAGNITUDE,min(MAX_FEATURE_MAGNITUDE,result)) if _finite(result) else None


def _masked(values):
    available=all(_finite(value) for value in values)
    return tuple(values)+(1.,) if available else tuple(0. for _ in values)+(0.,)


def _group_definitions(timeframe):
    groups={
        "atr_returns":("return_4_atr","return_16_atr","atr_returns_available"),
        "volatility_regime":("atr14_prior64_ratio","realized_vol20_prior64_ratio","volatility_regime_available"),
        "support_resistance":("distance_prior_support20_atr","distance_prior_resistance20_atr","support_resistance_available"),
        # Premium v1.0: trend strength and volatility compression, the two states the
        # crypto squeeze and gold session-breakout strategies depend on.
        "trend_compression":("adx14_unit","di_spread_unit","bandwidth_rank_prior120","trend_compression_available"),
    }
    seconds=timeframe_seconds(timeframe)
    if seconds<86400:
        groups["session"]=("utc_hour_sin","utc_hour_cos","weekday_sin","weekday_cos","session_available")
    for context in CONTEXT_TIMEFRAMES:
        if timeframe_seconds(context)>seconds:
            groups["multi_timeframe_"+context]=("mtf_"+context+"_trend_atr","mtf_"+context+"_available")
    return groups


@lru_cache(maxsize=3)
def _extract_cached(candles,timeframe):
    """Return immutable per-bar extras, cached by actual candle contents."""
    seconds=timeframe_seconds(timeframe)
    definitions=_group_definitions(timeframe)
    groups=tuple(sorted(definitions))
    if not candles:return (),groups,""
    base_features=calculate_features(list(candles))
    source_end=candles[-1].timestamp+seconds
    contexts={}
    for context in CONTEXT_TIMEFRAMES:
        target=timeframe_seconds(context)
        if target<=seconds:continue
        higher=aggregate_candles(candles,timeframe,context,now=source_end)
        closes=[item.close for item in higher]
        contexts[context]=(higher,tuple(item.timestamp+target for item in higher),ema(closes,20),atr(higher,14),target)
    log_returns=[None]+[math.log(current.close)-math.log(previous.close) for previous,current in zip(candles,candles[1:])]
    all_rows=[]
    for index,candle in enumerate(candles):
        feature_at=candle.timestamp+seconds
        scale=base_features[index].get("atr14")
        values={}
        values["atr_returns"]=_masked([_ratio(candle.close-candles[index-lag].close,scale) if index>=lag else None for lag in (4,16)])
        prior=candles[max(0,index-20):index]
        values["support_resistance"]=_masked([_ratio(candle.close-min(item.low for item in prior),scale) if len(prior)==20 else None,
                                                _ratio(max(item.high for item in prior)-candle.close,scale) if len(prior)==20 else None])
        prior_atrs=[item.get("atr14") for item in base_features[max(0,index-64):index]]
        average_atr=(sum(value/64 for value in prior_atrs) if len(prior_atrs)==64 and all(_finite(value) and value>0 for value in prior_atrs) else None)
        recent=log_returns[max(1,index-19):index+1]
        # Earlier long window ends before the recent twenty-return window;
        # neither its moments nor any other scaler use future observations.
        reference=log_returns[max(1,index-83):max(1,index-19)]
        recent_vol=statistics.pstdev(recent) if len(recent)==20 and all(_finite(value) for value in recent) else None
        reference_vol=statistics.pstdev(reference) if len(reference)==64 and all(_finite(value) for value in reference) else None
        values["volatility_regime"]=_masked([_ratio(scale,average_atr),_ratio(recent_vol,reference_vol)])
        current=base_features[index]
        adx,plus_di,minus_di,width=(current.get(name) for name in ("adx14","plus_di14","minus_di14","bollinger_bandwidth_pct"))
        prior_widths=[row.get("bollinger_bandwidth_pct") for row in base_features[max(0,index-120):index]]
        prior_widths=[value for value in prior_widths if _finite(value)]
        rank=(sum(value<width for value in prior_widths)/len(prior_widths)
              if _finite(width) and len(prior_widths)>=96 else None)
        values["trend_compression"]=_masked([adx/100 if _finite(adx) else None,
                                              (plus_di-minus_di)/100 if _finite(plus_di) and _finite(minus_di) else None,
                                              rank])
        if "session" in definitions:
            try:
                date=datetime.fromtimestamp(feature_at,timezone.utc)
                fraction=(date.hour*3600+date.minute*60+date.second)/86400
                values["session"]=_masked([math.sin(2*math.pi*fraction),math.cos(2*math.pi*fraction),
                                            math.sin(2*math.pi*date.weekday()/7),math.cos(2*math.pi*date.weekday()/7)])
            except (OverflowError,OSError,ValueError):values["session"]=_masked([None]*4)
        for context,(higher,close_times,averages,volatilities,target) in contexts.items():
            position=bisect_right(close_times,feature_at)-1
            trend=None
            if position>=0 and feature_at-close_times[position]<target:
                average=averages[position]
                trend=_ratio(higher[position].close-average,volatilities[position]) if _finite(average) else None
            values["multi_timeframe_"+context]=_masked([trend])
        all_rows.append(tuple(values[group] for group in groups))
    digest=hashlib.sha256()
    digest.update(VERSION.encode("utf-8"));digest.update(timeframe.encode("ascii"))
    for candle in candles:
        digest.update(json.dumps(candle.to_dict(),sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8"))
        digest.update(b"\n")
    return tuple(all_rows),groups,digest.hexdigest()


def augment_feature_matrix(candles,rows,latest_vector,*,timeframe="M15",now=None,
                           base_feature_names=None,holdout_min=120):
    """Append transparent, causally observed groups to existing base vectors.

    ``rows`` preserve the base classifier's original indices, labels and
    non-overlap cadence. Only their development prefix controls group coverage
    eligibility (>=30 real observations and >50% development coverage). Final
    rows are subsequently materialized for a still-required sealed evaluation;
    their values/labels cannot accept or reject a group. Results include a
    matching last-60-completed-vector drift window. Group ablation and all
    train-only scaling/calibration are separate downstream operations.
    """
    # Import locally to keep the original public research helpers compatible.
    from trading_agent.research_ml import FEATURE_NAMES,_vector
    timeframe=normalize_timeframe(timeframe);seconds=timeframe_seconds(timeframe)
    now=time.time() if now is None else now
    if not _finite(now) or now<=0:raise ValueError("Feature time must be a finite positive Unix timestamp.")
    if not isinstance(candles,(list,tuple)) or len(candles)>MAX_BARS:raise ValueError("Use at most 5,000 observed candles for feature augmentation.")
    if any(not isinstance(item,Candle) or item.timestamp%seconds for item in candles):raise ValueError("Candles must match the declared UTC timeframe.")
    if candles:validate_candles(candles)
    if not isinstance(rows,(list,tuple)) or len(rows)>5000:raise ValueError("Use at most 5,000 base feature rows.")
    if type(holdout_min) is not int or holdout_min<120:raise ValueError("Reserve at least 120 sealed final observations.")
    if base_feature_names is not None and not isinstance(base_feature_names,(list,tuple)):raise ValueError("Base feature names must be a list or tuple.")
    names=list(FEATURE_NAMES if base_feature_names is None else base_feature_names)
    if not names or any(not isinstance(name,str) or not name for name in names) or len(set(names))!=len(names):raise ValueError("Base feature names must be unique nonempty strings.")
    if latest_vector is not None and (not isinstance(latest_vector,(list,tuple)) or len(latest_vector)!=len(names) or not all(_finite(value) for value in latest_vector)):
        raise ValueError("Latest vector must match the finite base feature columns.")
    completed=tuple(item for item in candles if item.timestamp+seconds<=now)
    extras,group_order,fingerprint=_extract_cached(completed,timeframe)
    definitions=_group_definitions(timeframe)
    holdout_count=max(holdout_min,len(rows)//4)
    dev_end=max(0,len(rows)-holdout_count)
    def valid_row(row):
        return (isinstance(row,dict) and type(row.get("index")) is int and 0<=row["index"]<len(completed)
                and isinstance(row.get("x"),(list,tuple)) and len(row["x"])==len(names)
                and all(_finite(value) for value in row["x"])
                and row.get("feature_at")==completed[row["index"]].timestamp+seconds)
    # Eligibility is frozen using only the development prefix, before any
    # holdout row is inspected or materialized. It is not a performance test.
    if any(not valid_row(row) for row in rows[:dev_end]):raise ValueError("Development rows must match causal completed base features.")
    eligible=[];coverage={};excluded=[]
    for position,group in enumerate(group_order):
        observed=sum(extras[row["index"]][position][-1]==1. for row in rows[:dev_end])
        fraction=observed/dev_end if dev_end else None
        allowed=observed>=MIN_CONTEXT_OBSERVATIONS and fraction is not None and fraction>MIN_CONTEXT_FRACTION
        coverage[group]={"development_count":dev_end,"development_available":observed,"development_fraction":fraction,
                         "eligible":allowed,"minimum_real_observations":MIN_CONTEXT_OBSERVATIONS,
                         "minimum_fraction_exclusive":MIN_CONTEXT_FRACTION,"eligibility_domain":"development_only"}
        if allowed:eligible.append(group)
        else:excluded.append({"group":group,"reason":"Insufficient observed development coverage (requires >=30 real values and >50% coverage); never repaired with invented market data."})
    if seconds>=86400:
        excluded.append({"group":"session","reason":"Daily date-key candles do not carry reliable intraday session/time-of-day context."})
    if any(not valid_row(row) for row in rows[dev_end:]):raise ValueError("Final rows must match causal completed base features.")
    columns={group:position for position,group in enumerate(group_order)}
    output_names=list(names);groups={}
    for group in eligible:
        groups[group]=list(definitions[group]);output_names.extend(definitions[group])
    if len(set(output_names))!=len(output_names):raise ValueError("Added feature names collide with the declared base features.")
    def augmented(vector,index):
        return list(vector)+[value for group in eligible for value in extras[index][columns[group]]]
    output_rows=[{**deepcopy(row),"x":augmented(row["x"],row["index"])} for row in rows]
    latest=augmented(latest_vector,len(completed)-1) if latest_vector is not None and completed else None
    base_features=calculate_features(list(completed)) if completed else []
    live_window=[]
    for index in range(max(200,len(completed)-60),len(completed)):
        vector=_vector(completed,base_features,index)
        if vector is not None and len(vector)==len(names):live_window.append(augmented(vector,index))
    return {"version":VERSION,"rows":output_rows,"latest":latest,"live_window":live_window,
            "feature_names":output_names,"base_features":list(names),"groups":groups,
            "excluded_groups":excluded,"coverage":coverage,
            "provenance":{"fingerprint":fingerprint,"cache":"Immutable complete candle contents + timeframe + feature code version",
                          "completed_count":len(completed),"future_or_forming_excluded":len(candles)-len(completed),
                          "holdout_start_position":dev_end,"holdout_count":min(holdout_count,len(rows)),
                          "coverage_selection_domain":"Development-only; final rows do not choose coverage eligibility",
                          "context_time_alignment":"Most recent complete UTC higher-timeframe close <= feature_at; missing/stale/partial buckets stay unavailable",
                          "availability_representation":"Missing FEATURE values are 0 plus availability=0. They are not observed prices, interpolated candles or fabricated volume.",
                          "scaling":"No learned scaling or imputation here. Downstream scaler must fit training rows only.",
                          "session":"Cyclic UTC close time and weekday, not an inferred exchange session or daylight-saving-adjusted venue calendar.",
                          "volatility":"ATR14 / prior64 ATR14 mean; last20 log-return volatility / earlier nonoverlapping64-return volatility",
                          "support_resistance":"Distance to prior20 observed high/low (excludes this bar), normalized by current completed ATR14",
                          "higher_trend":"Latest observed higher-timeframe close minus its EMA20, divided by its ATR14; no D1 EMA200 is claimed.",
                          "clip_absolute":MAX_FEATURE_MAGNITUDE},
            "note":"Candidate feature groups, not additional evidence of an edge. Development-only ablation must freeze retained groups before final unseen evaluation."}
