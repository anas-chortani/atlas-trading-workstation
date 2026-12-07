"""Cost-aware final-holdout experiments; never executable trades or broker P&L.

The decision thresholds and execution/cost protocol are fixed inputs. This
module does not choose models, features, thresholds or costs on test outcomes.
It consumes only final-holdout probabilities and enters at the *next* observed
bar open, with no interpolation of gaps or intrabar paths. Circular block
bootstrap intervals describe this hypothetical sample under dependence and
stationarity assumptions; they do not establish future profitability.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import math
import random
import statistics
import time

from trading_agent.core import Candle, calculate_features, validate_candles
from trading_agent.timeframes import normalize_timeframe, timeframe_seconds


PROTOCOL_VERSION="atlas-directional-edge-v1"
DEFAULT_SEED=1729
MINIMUM_TRADES=30
NOTE="Hypothetical research observations, not executed trades, verified P&L or a profitability guarantee."
REFERENCES=[
    {"title":"Dependent time-series block bootstrap","url":"https://arch.readthedocs.io/en/latest/bootstrap/timeseries-bootstraps.html"},
    {"title":"Model-selection bias and separated test evaluation","url":"https://scikit-learn.org/stable/auto_examples/model_selection/plot_nested_cross_validation_iris.html"},
]


def _finite(value):
    return not isinstance(value,bool) and isinstance(value,(int,float)) and math.isfinite(value)


def _safe(value):
    return value if _finite(value) else None


def _mean(values):
    return _safe(sum(value/len(values) for value in values)) if values else None


def _profit_factor(positive,negative):
    if not negative:return None
    if not positive:return 0.
    positive_scale=max(positive)
    negative_scale=max(-value for value in negative)
    # Separate scales prevent a real tiny downside from rounding to zero just
    # because the best observed gain is many orders of magnitude larger.
    gain=sum(value/positive_scale for value in positive)
    loss=sum(-value/negative_scale for value in negative)
    return _safe((gain/loss)*(positive_scale/negative_scale))


def _configuration(spec, supplied):
    if spec is not None and not isinstance(spec,dict):raise ValueError("Instrument specification must be an object.")
    if supplied is not None and not isinstance(supplied,dict):raise ValueError("Cost assumptions must be an object.")
    spec=spec or {}
    pip=spec.get("pip_size")
    if pip is not None and (not _finite(pip) or pip<=0):
        raise ValueError("Instrument pip_size must be finite and positive when supplied.")
    defaults={"price_basis":"aggregate_reference","spread_pips":None,"spread_bps":None,
              "slippage_pips":.2 if pip is not None else None,"slippage_bps":None,
              "commission_bps_roundtrip":0.,"risk_atr_multiple":1.5,
              "long_threshold":.55,"short_threshold":.45,"confidence_level":.95,
              "bootstrap_block_lengths":[3,5],"minimum_trades":MINIMUM_TRADES,
              "cost_stress_multipliers":[1.,1.5,2.]}
    unknown=set(supplied or {})-set(defaults)
    if unknown:raise ValueError("Unknown edge-test assumption: "+", ".join(sorted(unknown)))
    cfg={**defaults,**(supplied or {})}
    if cfg["price_basis"] not in ("aggregate_reference","bid"):
        raise ValueError("Price basis must be aggregate_reference or explicitly supplied bid candles.")
    for field in ("spread_pips","spread_bps","slippage_pips","slippage_bps","commission_bps_roundtrip"):
        value=cfg[field]
        if value is not None and (not _finite(value) or not 0<=value<=10000):
            raise ValueError(field+" must be a finite nonnegative assumed cost.")
    if cfg["spread_pips"] is not None and cfg["spread_bps"] is not None:
        raise ValueError("Choose spread pips or basis points, not both.")
    # A bps choice overrides only the default pips slippage, not two explicit inputs.
    if cfg["slippage_bps"] is not None:
        if (supplied or {}).get("slippage_pips") is not None:raise ValueError("Choose one slippage unit.")
        cfg["slippage_pips"]=None
    if pip is None:
        if cfg["spread_pips"] is not None or cfg["slippage_pips"] is not None:
            raise ValueError("Pip costs require an explicit positive instrument pip_size.")
        if cfg["spread_bps"] is None or cfg["slippage_bps"] is None:
            raise ValueError("Stock/unknown-unit research requires explicit assumed spread_bps and slippage_bps.")
    if not _finite(cfg["risk_atr_multiple"]) or not .1<=cfg["risk_atr_multiple"]<=20:
        raise ValueError("ATR risk multiple must be between 0.1 and 20.")
    if (not _finite(cfg["short_threshold"]) or not _finite(cfg["long_threshold"])
            or not 0<cfg["short_threshold"]<.5<cfg["long_threshold"]<1):
        raise ValueError("Fix a short threshold below 0.5 and long threshold above 0.5 before evaluating.")
    if not _finite(cfg["confidence_level"]) or not .8<=cfg["confidence_level"]<=.99:
        raise ValueError("Confidence level must be between 0.8 and 0.99.")
    if type(cfg["minimum_trades"]) is not int or not MINIMUM_TRADES<=cfg["minimum_trades"]<=1000:
        raise ValueError("Minimum trade evidence must be an integer of at least 30.")
    blocks=cfg["bootstrap_block_lengths"]
    if not isinstance(blocks,(list,tuple)) or not 1<=len(blocks)<=4 or any(type(x) is not int or not 2<=x<=30 for x in blocks):
        raise ValueError("Use one to four predeclared dependent bootstrap block lengths of 2-30 trades.")
    cfg["bootstrap_block_lengths"]=sorted(set(blocks))
    stress=cfg["cost_stress_multipliers"]
    if not isinstance(stress,(list,tuple)) or not 1<=len(stress)<=5 or any(not _finite(x) or not 1<=x<=5 for x in stress):
        raise ValueError("Use predeclared cost stress multipliers from 1 to 5.")
    cfg["cost_stress_multipliers"]=sorted(set([1.,*stress]))
    return cfg,pip


def _adjacent(a,b,seconds):
    if b.timestamp-a.timestamp==seconds:return True
    if seconds==86400 and b.timestamp-a.timestamp==3*86400:
        try:
            return datetime.fromtimestamp(a.timestamp,timezone.utc).weekday()==4 and datetime.fromtimestamp(b.timestamp,timezone.utc).weekday()==0
        except (OverflowError,OSError,ValueError):return False
    return False


def _costs(bar, reference, cfg, pip):
    spread=(reference*(cfg["spread_bps"]/10000) if cfg["spread_bps"] is not None else
            pip*(cfg["spread_pips"] if cfg["spread_pips"] is not None else bar.spread_pips))
    slip=reference*(cfg["slippage_bps"]/10000) if cfg["slippage_bps"] is not None else pip*(cfg["slippage_pips"] or 0.)
    return spread,slip


def _fill(candidate, side, cfg, pip, multiplier=1.):
    sign=1 if side=="BUY" else -1
    entry_bar,exit_bar=candidate["entry_bar"],candidate["exit_bar"]
    reference_entry,reference_exit=entry_bar.open,exit_bar.close
    entry_spread,entry_slip=_costs(entry_bar,reference_entry,cfg,pip)
    exit_spread,exit_slip=_costs(exit_bar,reference_exit,cfg,pip)
    entry_spread*=multiplier;exit_spread*=multiplier
    entry_slip*=multiplier;exit_slip*=multiplier
    if cfg["price_basis"]=="aggregate_reference":
        entry_fill=reference_entry+sign*(entry_spread/2+entry_slip)
        exit_fill=reference_exit-sign*(exit_spread/2+exit_slip)
    else:
        entry_fill=reference_entry+(entry_spread if sign==1 else 0)+sign*entry_slip
        exit_fill=reference_exit+(exit_spread if sign==-1 else 0)-sign*exit_slip
    if not all(_finite(x) and x>0 for x in (entry_fill,exit_fill)):
        return None
    gross_price=sign*(reference_exit-reference_entry)
    commission_price=reference_entry*(cfg["commission_bps_roundtrip"]/10000)*multiplier
    net_price=sign*(exit_fill-entry_fill)-commission_price
    gross_return=gross_price/reference_entry
    net_return=net_price/reference_entry
    if not all(_finite(x) for x in (gross_return,net_return)):return None
    risk=candidate.get("risk_distance")
    return {"side":side,"entry_price":entry_fill,"exit_price":exit_fill,"reference_entry":reference_entry,
            "reference_exit":reference_exit,"gross_return":gross_return,"net_return":net_return,
            "assumed_cost_return":gross_return-net_return,"entry_spread_price":entry_spread,
            "exit_spread_price":exit_spread,"entry_slippage_price":entry_slip,"exit_slippage_price":exit_slip,
            "commission_price":commission_price,"risk_distance":risk,
            "return_r":_safe(net_price/risk) if _finite(risk) and risk>0 else None}


def _metrics(trades):
    returns=[trade["net_return"] for trade in trades]
    count=len(returns)
    positive=[value for value in returns if value>0]
    negative=[value for value in returns if value<0]
    mean=_mean(returns)
    # Scale moments/sums before arithmetic so a bad but finite input cannot
    # leak Infinity/NaN into the JSON API. Ratios do not require unscaled sums.
    scale=max(1.,max((abs(value) for value in returns),default=1.))
    normalized=[value/scale for value in returns]
    normalized_mean=_mean(normalized)
    stdev=statistics.stdev(normalized) if count>1 else None
    downside=math.sqrt(sum(min(value,0.)**2/count for value in normalized)) if count else None
    equity=peak=1./scale
    drawdown=0.
    for value in normalized:
        equity+=value;peak=max(peak,equity)
        drawdown=max(drawdown,(peak-equity)/peak)
    r_values=[trade["return_r"] for trade in trades if _finite(trade.get("return_r"))]
    return {"trade_count":count,"wins":len(positive),"losses":len(negative),"breakeven":count-len(positive)-len(negative),
            "hit_rate":len(positive)/count if count else None,"expectancy":mean,
            "expectancy_bps":_safe(mean*10000) if mean is not None else None,"expectancy_r":_mean(r_values),
            "r_sample_count":len(r_values),"profit_factor":_profit_factor(positive,negative),
            "max_drawdown":_safe(drawdown) if count else None,"max_drawdown_pct":_safe(100*drawdown) if count else None,
            "sharpe_per_trade":_safe(normalized_mean/stdev) if stdev is not None and stdev>0 else None,
            "sortino_per_trade":_safe(normalized_mean/downside) if count>1 and downside is not None and downside>0 else None,
            "gross_expectancy":_mean([trade["gross_return"] for trade in trades]),
            "assumed_cost_expectancy":_mean([trade["assumed_cost_return"] for trade in trades])}


def _quantile(values,q):
    ordered=sorted(values)
    position=q*(len(ordered)-1)
    low=int(position);high=min(len(ordered)-1,low+1)
    weight=position-low
    # A convex weighted sum avoids overflowing the difference between two
    # valid opposite-signed endpoints in an otherwise finite interval.
    return _safe(ordered[low]*(1-weight)+ordered[high]*weight)


def _bootstrap(trades, *, seed, samples, block_length, confidence):
    keys=("hit_rate","expectancy","expectancy_bps","expectancy_r","profit_factor","max_drawdown","max_drawdown_pct","sharpe_per_trade","sortino_per_trade")
    draws={key:[] for key in keys}
    excess=[]
    count=len(trades)
    if count:
        rng=random.Random(seed+block_length*100003)
        for _ in range(samples):
            indices=[]
            while len(indices)<count:
                start=rng.randrange(count)
                indices.extend((start+offset)%count for offset in range(min(block_length,count)))
            chosen=[trades[index] for index in indices[:count]]
            metrics=_metrics(chosen)
            for key in keys:
                if _finite(metrics[key]):draws[key].append(metrics[key])
            if all(_finite(trade.get("baseline_net_return")) for trade in chosen):
                value=_mean([trade["net_return"]-trade["baseline_net_return"] for trade in chosen])
                if _finite(value):excess.append(value)
    def interval(values):
        tail=(1-confidence)/2
        valid=len(values)
        enough=valid>=max(25,int(samples*.8)) and count>=2
        return {"lower":_quantile(values,tail) if enough else None,
                "upper":_quantile(values,1-tail) if enough else None,
                "confidence_level":confidence,"valid_resamples":valid,"requested_resamples":samples,
                "status":"insufficient_or_undefined" if not enough else "degenerate" if min(values)==max(values) else "estimated"}
    intervals={key:interval(values) for key,values in draws.items()}
    intervals["trade_count"]={"lower":count,"upper":count,"status":"fixed_observed_sample_size","note":"Trade count is observed; the bootstrap conditions on this sample size."}
    return {"block_length":min(block_length,count) if count else block_length,"intervals":intervals,
            "paired_excess_expectancy":interval(excess)}


def evaluate_edge(candles, oos_predictions, *, timeframe="M15", spec=None, assumptions=None,
                  seed=DEFAULT_SEED, bootstrap_samples=500, now=None):
    """Evaluate a frozen final-holdout rule, without searching test outcomes.

    Prediction fields: index, feature_at, label_end, probability_up (or p_up),
    training_prior_up and partition='final_holdout'. Optional eligible=False
    excludes a prediction. Current catalyst/live gates are not reconstructed
    from today's news: absent historical eligibility, this is explicitly a
    raw directional-score experiment, not a deployed-policy backtest.
    """
    timeframe=normalize_timeframe(timeframe);seconds=timeframe_seconds(timeframe)
    now=time.time() if now is None else now
    if not _finite(now) or now<=0:raise ValueError("Edge-test time must be a positive finite Unix timestamp.")
    if type(seed) is not int:raise ValueError("A reproducible integer seed is required.")
    if type(bootstrap_samples) is not int or not 50<=bootstrap_samples<=2000:raise ValueError("Use 50-2,000 bounded bootstrap resamples.")
    if not isinstance(candles,(list,tuple)) or len(candles)>30000:raise ValueError("Use at most 30,000 candle rows.")
    if any(not isinstance(bar,Candle) or bar.timestamp%seconds for bar in candles):raise ValueError("Candles must match the declared UTC timeframe.")
    if candles:validate_candles(candles)
    if not isinstance(oos_predictions,(list,tuple)) or len(oos_predictions)>5000:raise ValueError("Use at most 5,000 final-holdout prediction rows.")
    cfg,pip=_configuration(spec,assumptions)
    completed=[bar for bar in candles if bar.timestamp+seconds<=now]
    feature_values=calculate_features(completed) if completed else []
    closes={bar.timestamp+seconds:index for index,bar in enumerate(completed)}
    excluded=Counter();candidates=[];seen=set();duplicated=set()
    for row in oos_predictions:
        if not isinstance(row,dict):excluded["invalid_prediction"]+=1;continue
        if row.get("partition")!="final_holdout":excluded["not_final_holdout"]+=1;continue
        if row.get("eligible",True) is not True or row.get("allow_trade",True) is not True:
            excluded["ineligible_prediction"]+=1;continue
        index=row.get("index");feature_at=row.get("feature_at");label_end=row.get("label_end")
        p=row.get("probability_up",row.get("p_up"))
        if type(index) is not int or not 0<=index<len(completed) or not _finite(p) or not 0<=p<=1:
            excluded["invalid_or_future_prediction"]+=1;continue
        if not _finite(feature_at) or feature_at!=completed[index].timestamp+seconds or feature_at>now:
            excluded["invalid_feature_timestamp"]+=1;continue
        if not _finite(label_end) or label_end>now or label_end not in closes:
            excluded["missing_or_future_exit"]+=1;continue
        exit_index=closes[label_end]
        if not index<exit_index or index+1>=len(completed):excluded["invalid_horizon"]+=1;continue
        if not all(_adjacent(a,b,seconds) for a,b in zip(completed[index:exit_index],completed[index+1:exit_index+1])):
            excluded["unexplained_candle_gap"]+=1;continue
        identity=(index,feature_at)
        if identity in seen:duplicated.add(identity)
        seen.add(identity)
        prior=row.get("training_prior_up")
        prior=prior if _finite(prior) and 0<=prior<=1 else None
        atr=feature_values[index].get("atr14")
        risk=_safe(atr*cfg["risk_atr_multiple"]) if _finite(atr) and atr>0 else None
        fold=row.get("fold")
        fold=fold if fold is None or type(fold) in (str,int) else None
        candidates.append({"identity":identity,"index":index,"feature_at":feature_at,"label_end":label_end,
                           "entry_bar":completed[index+1],"exit_bar":completed[exit_index],"reference_signal_close":completed[index].close,
                           "probability_up":p,"training_prior_up":prior,"risk_distance":risk,
                           "fold":fold,"historical_eligibility_supplied":"eligible" in row or "allow_trade" in row})
    trades=[];selected=[];last_exit=0
    for candidate in sorted(candidates,key=lambda item:(item["feature_at"],item["index"])):
        if candidate["identity"] in duplicated:excluded["duplicate_prediction"]+=1;continue
        p=candidate["probability_up"]
        side="BUY" if p>=cfg["long_threshold"] else "SELL" if p<=cfg["short_threshold"] else None
        if side is None:excluded["below_frozen_signal_threshold"]+=1;continue
        entry_time=candidate["entry_bar"].timestamp
        if entry_time<last_exit:excluded["overlapping_position"]+=1;continue
        fill=_fill(candidate,side,cfg,pip)
        if fill is None:excluded["invalid_execution_geometry"]+=1;continue
        prior=candidate["training_prior_up"]
        baseline=_fill(candidate,"BUY" if prior>=.5 else "SELL",cfg,pip) if prior is not None else None
        trade={"id":len(trades)+1,"signal_index":candidate["index"],"feature_at":candidate["feature_at"],
               "entry_time":entry_time,"exit_time":candidate["label_end"],"fold":candidate["fold"],
               "partition":"final_holdout","probability_up":p,"training_prior_up":prior,
               "reference_signal_close":candidate["reference_signal_close"],
               "entry_gap_return":_safe(candidate["entry_bar"].open/candidate["reference_signal_close"]-1),
               "baseline_side":baseline["side"] if baseline else None,
               "baseline_net_return":baseline["net_return"] if baseline else None,
               "baseline_gross_return":baseline["gross_return"] if baseline else None,
               "baseline_assumed_cost_return":baseline["assumed_cost_return"] if baseline else None,
               "baseline_return_r":baseline["return_r"] if baseline else None,**fill}
        trades.append(trade);selected.append((candidate,side));last_exit=candidate["label_end"]
    metrics=_metrics(trades)
    block_results=[_bootstrap(trades,seed=seed,samples=bootstrap_samples,block_length=block,confidence=cfg["confidence_level"])
                   for block in cfg["bootstrap_block_lengths"]]
    paired=[trade for trade in trades if _finite(trade.get("baseline_net_return"))]
    baseline_trades=[{"net_return":trade["baseline_net_return"],"gross_return":trade["baseline_gross_return"],
                      "assumed_cost_return":trade["baseline_assumed_cost_return"],"return_r":trade["baseline_return_r"]} for trade in paired]
    reasons=[]
    if len(trades)<cfg["minimum_trades"]:reasons.append("Too few hypothetical trades for the predeclared evidence minimum.")
    if len(paired)!=len(trades) or not trades:reasons.append("A valid training-prior baseline is unavailable for some or all matched entries.")
    for result in block_results:
        interval=result["intervals"]["expectancy"]
        excess=result["paired_excess_expectancy"]
        if interval["status"]!="estimated" or interval["lower"] is None or interval["lower"]<=0:
            reasons.append("Net expectancy is not supported above zero across the dependent-bootstrap sensitivity checks.")
        if excess["status"]!="estimated" or excess["lower"] is None or excess["lower"]<=0:
            reasons.append("Net expectancy does not robustly exceed the cost-matched training-prior direction baseline.")
    if metrics["profit_factor"] is None or metrics["profit_factor"]<=1:
        reasons.append("Profit factor is undefined or does not exceed one.")
    reasons=list(dict.fromkeys(reasons))
    stress=[]
    for multiplier in cfg["cost_stress_multipliers"]:
        stressed=[_fill(candidate,side,cfg,pip,multiplier) for candidate,side in selected]
        valid=[trade for trade in stressed if trade is not None]
        stress.append({"cost_multiplier":multiplier,"trade_count":len(valid),"invalid_geometry_count":len(stressed)-len(valid),"metrics":_metrics(valid)})
    assumptions_report={**deepcopy(cfg),"pip_size":pip,
        "spread_source":"Explicit assumed bps" if cfg["spread_bps"] is not None else "Explicit assumed pips" if cfg["spread_pips"] is not None else "Candle spread_pips, treated as a modelling assumption, not a verified executable spread",
        "execution":"Next observed bar open; fixed-horizon completed close. Adverse entry and exit slippage; no intrabar SL/TP path is invented.",
        "aggregate_reference_convention":"Half assumed spread on each side of aggregate reference prices; aggregate prices are not verified mid/bid/ask quotes.",
        "notional":"Unit fixed reference notional per trade, additive return index; no account sizing, leverage, compounding or broker P&L.",
        "r_definition":"Net quote-price change divided by feature-time ATR14 × risk_atr_multiple. This is a volatility risk unit; no actual protective stop was applied.",
        "daily_dates":"D1 timestamps are session-date keys; they are not claimed to be actual exchange opening times.",
        "missing_costs":"Zero default commission is an explicit simplifying assumption; financing, taxes and venue fees are not inferred."}
    return {"status":"research_only","verdict":"no_edge_detected" if reasons else "historical_support_only",
            "verdict_reasons":reasons,"note":NOTE,"protocol_version":PROTOCOL_VERSION,
            "protocol":{"partition":"final_holdout","model_selection_performed":False,"threshold_selection_performed":False,
                        "decision_thresholds":{"long":cfg["long_threshold"],"short":cfg["short_threshold"]},
                        "historical_eligibility_supplied":all(candidate["historical_eligibility_supplied"] for candidate,_ in selected) if selected else False,
                        "live_policy_reconstructed":False,
                        "selection_note":"The caller must freeze models, features and thresholds before the final holdout. This evaluator performs no search or external verification of that process."},
            "assumptions":assumptions_report,"metrics":metrics,"trades":trades,"excluded_predictions":dict(sorted(excluded.items())),
            "confidence_intervals":block_results[0]["intervals"],
            "bootstrap":{"method":"Seeded circular dependent block bootstrap with end-to-start wrapping",
                         "seed":seed,"resamples":bootstrap_samples,"confidence_level":cfg["confidence_level"],"sensitivity":block_results,
                         "note":"Conditional exploratory intervals assume blocks adequately represent dependence/stationarity. Regime shifts, multiple research attempts and selection can invalidate that assumption."},
            "baseline_comparison":{"method":"Training-prior class direction at 0.5 on exactly the model's entry/exit windows, with the same costs",
                                   "paired_count":len(paired),"metrics":_metrics(baseline_trades),
                                   "paired_excess_expectancy":_mean([trade["net_return"]-trade["baseline_net_return"] for trade in paired]),
                                   "confidence_intervals":block_results[0]["paired_excess_expectancy"]},
            "cost_stress":stress,"warnings":["No evidence here establishes future profitability or a trade win probability.",
                "Current catalyst, quote-freshness and drift gates are not reconstructed from future information. Missing historical gates make this a raw-score experiment, not a deployed-policy simulation.",
                "Gross/net returns and R statistics are hypothetical observations, not account P&L. Sharpe and Sortino are per trade and not annualized.",
                "A one-class/all-winning sample can leave profit factor, ratios or intervals undefined; undefined is not infinity or proof of edge."],
            "references":deepcopy(REFERENCES),"execution_enabled":False}
