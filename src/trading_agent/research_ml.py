"""Auditable, local-only directional research; never an order or win-odds engine.

The original logistic report is retained as a labelled reference. The research
protocol compares bounded regularized models on purged rolling/expanding
development folds, then evaluates one frozen choice on a sealed final holdout.
Scaling/calibration are chronological and train-only. No external package,
AI service or network request is used by the numerical analysis.

Method references (checked 2026-11-07):
https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.TimeSeriesSplit.html
https://scikit-learn.org/stable/common_pitfalls.html#data-leakage
https://scikit-learn.org/stable/modules/calibration.html
https://scikit-learn.org/stable/modules/generated/sklearn.metrics.brier_score_loss.html

These references motivate validation practices, not evidence that this model
works in financial markets. Brier/log loss measure overall probability quality,
not calibration alone. Repeated manual experiments can still overfit a holdout.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import platform
import sys
import threading
import time

from .core import Candle, calculate_features, validate_candles
from .timeframes import normalize_timeframe, timeframe_seconds

MODEL_VERSION = "atlas-research-direction-v2"
MIN_INDEPENDENT_SAMPLES = 400
MIN_HOLDOUT = 120
MAX_BARS = 5000
EPOCHS = 180
LEARNING_RATE = .15
L2 = .05
FEATURE_NAMES = (
    "return_1_atr", "return_5_atr", "return_20_atr", "price_ema50_atr",
    "ema50_100_atr", "macd_hist_atr", "rsi14_centered", "atr_fraction",
    "relative_volume20", "volume_available",
)
METHOD_NOTE = ("Research-only direction classification, not a trade-success probability. "
               "Development-only model/calibration selection; train-only scaling; purged "
               "rolling and expanding checks, a sealed holdout and drift gating.")
REFERENCES = [
    {"title": "Time-ordered evaluation and gaps", "url": "https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.TimeSeriesSplit.html"},
    {"title": "Preventing preprocessing leakage", "url": "https://scikit-learn.org/stable/common_pitfalls.html#data-leakage"},
    {"title": "Probability-quality and calibration limits", "url": "https://scikit-learn.org/stable/modules/calibration.html"},
]


def _finite(value):
    return not isinstance(value, bool) and isinstance(value, (float, int)) and math.isfinite(value)


def _clip(value, limit=1000.):
    return max(-limit, min(limit, value))


def _ratio(a, b):
    if not _finite(a) or not _finite(b) or b <= 0:
        return None
    value = a / b
    return _clip(value) if math.isfinite(value) else None


def _vector(candles, features, index):
    """Causal features using only this completed bar and earlier observations."""
    f, close = features[index], candles[index].close
    atr = f.get("atr14")
    if index < 200 or not _finite(atr) or atr <= 0:
        return None
    e50, e100, hist, rsi = (f.get(name) for name in ("ema50", "ema100", "macd_hist", "rsi14"))
    if not all(_finite(x) for x in (e50, e100, hist, rsi)):
        return None
    raw = [_ratio(close - candles[index-lag].close, atr) for lag in (1, 5, 20)]
    raw += [_ratio(close-e50, atr), _ratio(e50-e100, atr), _ratio(hist, atr),
            _clip((rsi-50)/50), _ratio(atr, close)]
    if any(value is None for value in raw):
        return None
    relative = f.get("relative_volume20")
    have_volume = _finite(relative) and f.get("volume_kind") is not None
    raw += [min(20., max(0., relative)) if have_volume else 0., float(have_volume)]
    return raw


def _adjacent(a, b, seconds):
    delta = b.timestamp-a.timestamp
    if delta == seconds:
        return True
    # Daily labels count trading bars and permit the documented weekend closure;
    # unexplained missing bars/holidays remain excluded from training labels.
    if seconds == 86400 and delta == 3*86400:
        try:
            return (datetime.fromtimestamp(a.timestamp, timezone.utc).weekday() == 4
                    and datetime.fromtimestamp(b.timestamp, timezone.utc).weekday() == 0)
        except (OverflowError, OSError, ValueError):
            return False
    return False


def _samples(candles, features, horizon, seconds):
    labelled, independent, next_index = [], [], 200
    for index in range(200, len(candles)-horizon):
        vector = _vector(candles, features, index)
        if vector is None or not all(_adjacent(a, b, seconds) for a, b in zip(candles[index:index+horizon], candles[index+1:index+horizon+1])):
            continue
        row = {"index": index, "x": vector,
               "y": int(candles[index+horizon].close > candles[index].close),
               "feature_at": candles[index].timestamp+seconds,
               "label_end": candles[index+horizon].timestamp+seconds}
        labelled.append(row)
        if index >= next_index:
            independent.append(row)
            next_index = index+horizon
    return labelled, independent


def _sigmoid(score):
    score = max(-35., min(35., score))
    return 1/(1+math.exp(-score))


def _transform(vector, means, scales):
    return [_clip((value-mean)/scale, 8.) for value, mean, scale in zip(vector, means, scales)]


def _fit(rows):
    """Training-only means/scales and an intercept with a smoothed class prior."""
    if not rows:
        raise ValueError("A nonempty training window is required.")
    count, width = len(rows), len(FEATURE_NAMES)
    means = [sum(row["x"][j]/count for row in rows) for j in range(width)]
    scales = [max(1e-8, math.sqrt(sum((row["x"][j]-means[j])**2/count for row in rows))) for j in range(width)]
    x = [_transform(row["x"], means, scales) for row in rows]
    y = [row["y"] for row in rows]
    prior = (sum(y)+1)/(count+2)
    weights, bias = [0.]*width, math.log(prior/(1-prior))
    if 0 < sum(y) < count:
        for epoch in range(EPOCHS):
            gradients, intercept = [0.]*width, 0.
            for vector, target in zip(x, y):
                error = _sigmoid(bias+sum(a*b for a, b in zip(weights, vector)))-target
                intercept += error/count
                for j in range(width):
                    gradients[j] += error*vector[j]/count
            step = LEARNING_RATE/(1+.01*epoch)
            bias -= step*intercept
            weights = [weight-step*(gradient+L2*weight) for weight, gradient in zip(weights, gradients)]
    return {"means": means, "scales": scales, "weights": weights, "bias": bias,
            "prior": prior, "count": count, "positive_count": sum(y)}


def _predict(model, vector):
    transformed = _transform(vector, model["means"], model["scales"])
    return _sigmoid(model["bias"]+sum(a*b for a, b in zip(model["weights"], transformed)))


def _metrics(labels, probabilities):
    count = len(labels)
    if not count:
        return {"accuracy": None, "balanced_accuracy": None, "brier": None, "log_loss": None}
    positive = sum(labels)
    negative = count-positive
    true_positive = sum(y == 1 and p >= .5 for y, p in zip(labels, probabilities))
    true_negative = sum(y == 0 and p < .5 for y, p in zip(labels, probabilities))
    bounded = [max(1e-12, min(1-1e-12, p)) for p in probabilities]
    return {"accuracy": round((true_positive+true_negative)/count, 6),
            "balanced_accuracy": round((true_positive/positive+true_negative/negative)/2, 6) if positive and negative else None,
            "brier": round(sum((p-y)**2 for y, p in zip(labels, probabilities))/count, 6),
            "log_loss": round(-sum(y*math.log(p)+(1-y)*math.log1p(-p) for y, p in zip(labels, bounded))/count, 6)}


def _evaluate(rows, start, end, seconds):
    test = rows[start:end]
    if not test:
        raise ValueError("An evaluation window must contain observations.")
    # The label interval must end BEFORE the test features plus a full-bar
    # embargo. A training target must not observe any test feature candle.
    train = [row for row in rows[:start] if row["label_end"]+seconds < test[0]["feature_at"]]
    model = _fit(train)
    labels = [row["y"] for row in test]
    probabilities = [_predict(model, row["x"]) for row in test]
    baseline = [model["prior"]]*len(test)
    bins = []
    for lower in (0., .2, .4, .6, .8):
        selected = [(p, y) for p, y in zip(probabilities, labels) if lower <= p < lower+.2+(1e-12 if lower == .8 else 0)]
        if selected:
            bins.append({"lower": lower, "upper": round(lower+.2, 1), "count": len(selected),
                         "mean_prediction": round(sum(p for p, _ in selected)/len(selected), 6),
                         "observed_up_fraction": round(sum(y for _, y in selected)/len(selected), 6)})
    report = {"train_count": len(train), "test_count": len(test), "count": len(test),
              "start": test[0]["feature_at"], "end": test[-1]["label_end"],
              "train_feature_end": train[-1]["feature_at"], "train_label_end": train[-1]["label_end"],
              "first_test_feature_at": test[0]["feature_at"], "purged_rows": start-len(train),
              "embargo_seconds": seconds, "positive_count": sum(labels), "negative_count": len(labels)-sum(labels),
              "metrics": _metrics(labels, probabilities), "baseline_metrics": _metrics(labels, baseline),
              "training_prior_up": round(model["prior"], 6), "reliability_bins": bins}
    return report, model


def _context(candles, features):
    if not candles:
        return {"label": "WARMING_UP", "atr_percent": None, "trend_strength": None}, {}, []
    bar, f = candles[-1], features[-1]
    atr, e50, e100 = f.get("atr14"), f.get("ema50"), f.get("ema100")
    strength = _ratio(abs(e50-e100), atr) if _finite(e50) and _finite(e100) else None
    label = ("WARMING_UP" if strength is None else "TREND_UP" if strength >= .5 and bar.close > e50 > e100
             else "TREND_DOWN" if strength >= .5 and bar.close < e50 < e100 else "RANGE")
    recent = candles[-20:]
    support, resistance = min(row.low for row in recent), max(row.high for row in recent)
    atr_fraction = _ratio(atr, bar.close)
    regime = {"label": label, "atr_percent": round(100*atr_fraction, 5) if atr_fraction is not None else None,
              "trend_strength": round(strength, 4) if strength is not None else None}
    levels = {"support": support, "resistance": resistance, "last_close": bar.close,
              "basis": "Extremes of the last 20 completed candles; descriptive levels, not orders."}
    scenarios = [{"direction": "BULLISH", "condition": "A completed candle breaks resistance with EMA50/100 and MACD confirmation.",
                  "confirmation_level": resistance, "invalidation": support},
                 {"direction": "BEARISH", "condition": "A completed candle breaks support with EMA50/100 and MACD confirmation.",
                  "confirmation_level": support, "invalidation": resistance}]
    return regime, levels, scenarios


def _fingerprint(candles, timeframe, horizon, source):
    payload = {"model": MODEL_VERSION, "timeframe": timeframe, "horizon": horizon, "source": source,
               "bars": [bar.to_dict() for bar in candles]}
    return hashlib.sha256(json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def code_version():
    """Hash installed Python sources without reading settings or credentials."""
    digest=hashlib.sha256()
    for path in sorted(Path(__file__).parent.glob('*.py')):
        digest.update(path.name.encode());digest.update(b'\0');digest.update(path.read_bytes())
    return 'atlas-0.8.0-sha256:'+digest.hexdigest()


def _analyze_reference(candles, timeframe="M15", symbol="", source="unknown", now=None, horizon_bars=4):
    """Produce research evidence without inventing a live entry or win chance.

    The target is whether the close ``horizon_bars`` observed bars later is
    strictly higher than the feature close. Ties count as not-up. Costs and the
    path through SL/TP are not modelled; that outcome journal is separate.
    """
    timeframe = normalize_timeframe(timeframe)
    seconds = timeframe_seconds(timeframe)
    now = time.time() if now is None else now
    if not _finite(now) or now <= 0:
        raise ValueError("Research time must be a positive Unix timestamp.")
    if not isinstance(horizon_bars, int) or isinstance(horizon_bars, bool) or horizon_bars not in (4, 8, 12):
        raise ValueError("Choose a forward research horizon of 4, 8 or 12 bars.")
    if not isinstance(candles, (list, tuple)) or len(candles) > 30000:
        raise ValueError("Research needs a candle list of at most 30,000 rows.")
    if candles:
        validate_candles(candles)
    if any(bar.timestamp % seconds for bar in candles):
        raise ValueError("Research candle openings must match the selected UTC timeframe.")
    completed = [bar for bar in candles if bar.timestamp+seconds <= now][-MAX_BARS:]
    if completed:
        features = calculate_features(completed)
    else:
        features = []
    regime, levels, scenarios = _context(completed, features)
    fingerprint = _fingerprint(completed, timeframe, horizon_bars, str(source))
    labelled, rows = _samples(completed, features, horizon_bars, seconds) if features else ([], [])
    last_close_at = completed[-1].timestamp+seconds if completed else None
    notes = [METHOD_NOTE,
             "The target is a higher future close, not a TP-before-SL event, profitable trade or recommendation.",
             "Spread, slippage, commissions, taxes and execution are not part of this directional classifier.",
             "Features are causal. Forming/future candles and label windows crossing unexplained gaps are excluded.",
             "Metrics are historical and conditional on this dataset; repeated manual experiments can overfit the holdout.",
             "Reported coefficients describe model associations, not causal explanations."]
    provenance = {"fingerprint": fingerprint, "source": str(source), "first_bar_open": completed[0].timestamp if completed else None,
                  "last_bar_close": last_close_at, "completed_bars": len(completed),
                  "provided_bars": len(candles), "max_bars": MAX_BARS, "future_or_forming_excluded": len(candles)-len([b for b in candles if b.timestamp+seconds <= now]),
                  "computed_at": int(now), "horizon_bars": horizon_bars, "timeframe": timeframe,
                  "target": "close[t+horizon] > close[t]; ties are not-up",
                  "volume_bars": sum(bar.volume is not None and bar.volume_kind is not None for bar in completed),
                  "feature_names": list(FEATURE_NAMES), "source_is_verified": False,
                  "model_parameters": {"epochs": EPOCHS, "learning_rate": LEARNING_RATE, "l2": L2,
                                       "standardized_feature_clip": 8, "hyperparameter_search": False}}
    result = {"symbol": str(symbol), "timeframe": timeframe, "model_version": MODEL_VERSION,
              "status": "insufficient_data", "validation_status": "insufficient_data",
              "method_note": METHOD_NOTE, "regime": regime, "levels": levels, "scenarios": scenarios,
              "prediction": {"direction": "WITHHELD", "probability_up": None,
                             "withheld_reason": f"Need at least {MIN_INDEPENDENT_SAMPLES} non-overlapping labelled observations; {len(rows)} are available.",
                             "horizon_bars": horizon_bars, "as_of": last_close_at},
              "validation": {"independent_samples": len(rows), "labelled_samples": len(labelled),
                             "sample_count": len(rows), "required_samples": MIN_INDEPENDENT_SAMPLES,
                             "train_count": 0, "test_count": 0, "folds": [], "holdout": None,
                             "split_method": "Expanding chronological train / later test, purged label overlap and one-bar embargo.",
                             "sample_method": "Greedy non-overlapping forward horizons, preserving chronological order.",
                             "baseline": "Smoothed up fraction from the matching training window only."},
              "feature_importance": [], "provenance": provenance, "notes": notes,
              "references": deepcopy(REFERENCES), "execution_enabled": False}
    if len(rows) < MIN_INDEPENDENT_SAMPLES:
        return result
    holdout_count = max(MIN_HOLDOUT, len(rows)//4)
    holdout_start = len(rows)-holdout_count
    cut_points = [holdout_start//2, 2*holdout_start//3, 5*holdout_start//6, holdout_start]
    folds = []
    for start, end in zip(cut_points, cut_points[1:]):
        fold, _ = _evaluate(rows, start, end, seconds)
        folds.append(fold)
    holdout, model = _evaluate(rows, holdout_start, len(rows), seconds)
    result.update(status="research_only", validation_status="baseline_not_beaten")
    result["validation"].update(folds=folds, holdout=holdout, train_count=holdout["train_count"],
                                test_count=holdout["test_count"], holdout_reused_for_training=False)
    importance = [{"feature": name, "coefficient": round(weight, 6),
                   "direction": "UP association" if weight > 0 else "DOWN association" if weight < 0 else "unused/constant"}
                  for name, weight in zip(FEATURE_NAMES, model["weights"])]
    result["feature_importance"] = sorted(importance, key=lambda item: -abs(item["coefficient"]))
    result["provenance"].update(model_train_feature_end=holdout["train_feature_end"], model_train_label_end=holdout["train_label_end"],
                                scaler_fit_samples=model["count"], scaler_fit_end=holdout["train_feature_end"],
                                trained_on_holdout=False, nonoverlap_label_horizon=True)
    metrics, baseline = holdout["metrics"], holdout["baseline_metrics"]
    fold_wins = sum(fold["metrics"]["brier"] < fold["baseline_metrics"]["brier"] for fold in folds)
    edge = (holdout["test_count"] >= MIN_HOLDOUT and min(holdout["positive_count"], holdout["negative_count"]) >= 20
            and min(model["positive_count"], model["count"]-model["positive_count"]) >= 30
            and metrics["brier"]+.002 < baseline["brier"] and metrics["log_loss"]+.005 < baseline["log_loss"]
            and metrics["balanced_accuracy"] is not None and metrics["balanced_accuracy"] >= .52 and fold_wins >= 2)
    if edge:
        result["validation_status"] = "research_edge"
    result["validation"]["gate"] = {"passed_historical_gate": edge, "development_brier_wins": fold_wins,
                                   "required_development_wins": 2,
                                   "note": "A conservative evidence gate, not statistical proof or established trading profitability."}
    latest = _vector(completed, features, len(completed)-1)
    source_name = str(source).lower()
    practice = any(term in source_name for term in ("synthetic", "sample", "practice", "demo"))
    unknown_source = source_name.strip() in ("", "unknown")
    stale = last_close_at is None or now-last_close_at > 2*seconds
    why = ("Synthetic/practice data cannot establish a live directional probability." if practice else
           "The data source has not been identified." if unknown_source else
           "The newest completed candle is stale; this report remains historical research." if stale else
           "The fixed model did not beat its training-prior baseline on sufficiently diverse, unseen observations." if not edge else
           "The latest feature vector is unavailable." if latest is None else "")
    if not why:
        probability = _predict(model, latest)
        result["prediction"].update(direction="UP" if probability >= .5 else "DOWN", probability_up=round(probability, 6), withheld_reason="",
                                    label="Research estimate of a higher close over the next observed bars, not a trade win chance.")
    else:
        result["prediction"]["withheld_reason"] = why
    notes.append("The holdout is never refitted. The displayed model is the same model evaluated on that final holdout, so later-regime drift remains possible.")
    notes.append("Forecast labels and scores are not independent market experiments even with non-overlapping horizons; serial dependence and selection bias remain possible.")
    return result


def analyze(candles, timeframe="M15", symbol="", source="unknown", now=None, horizon_bars=4, *, instrument_spec=None):
    """Preserve the reference report and add the authoritative research protocol.

    The original validation/coefficients remain for API compatibility and are
    explicitly labelled a reference. Only the development-selected protocol may
    supply a new numerical estimate, subject to unseen evidence and drift gates.
    """
    from .research_validation import evaluate_validation
    from .model_edge import evaluate_edge
    from .research_features import augment_feature_matrix
    from .research_feature_selection import select_feature_groups
    from .core import SPECS

    current = time.time() if now is None else now
    result = _analyze_reference(candles, timeframe, symbol, source, current, horizon_bars)
    seconds = timeframe_seconds(timeframe)
    completed = [bar for bar in candles if bar.timestamp+seconds <= current][-MAX_BARS:]
    features = calculate_features(completed) if completed else []
    _, rows = _samples(completed, features, horizon_bars, seconds) if features else ([], [])
    latest = _vector(completed, features, len(completed)-1) if features else None
    matrix = augment_feature_matrix(completed, rows, latest, timeframe=timeframe,
                                    now=current, base_feature_names=list(FEATURE_NAMES))
    selection = select_feature_groups(matrix['rows'], matrix['base_features'], matrix['groups'],
                                      feature_names=matrix['feature_names'], embargo_seconds=seconds)
    columns = selection['selected_indices']
    project = lambda vector: [vector[index] for index in columns] if vector is not None else None
    model_rows = [{**row, 'x': project(row['x'])} for row in matrix['rows']]
    validation = evaluate_validation(model_rows, project(matrix['latest']), feature_names=selection['selected_features'],
                                     embargo_seconds=seconds, live_window=[project(vector) for vector in matrix['live_window']])
    result['feature_selection'] = {**selection, 'coverage': matrix['coverage'],
                                   'unavailable_groups': matrix['excluded_groups'],
                                   'feature_provenance': matrix['provenance']}
    result['provenance']['selected_feature_names'] = selection['selected_features']
    result['provenance']['candidate_feature_names'] = matrix['feature_names']
    result['provenance']['authoritative_fit'] = {
        'selected_model': validation.get('selected_model'),
        'core_train_count': (validation.get('holdout') or {}).get('core_train_count'),
        'core_label_end': (validation.get('holdout') or {}).get('core_label_end'),
        'calibration': (validation.get('holdout') or {}).get('calibration'),
        'note': 'Legacy training/scaler keys describe the reference model; these describe validation_v2.'}
    result['validation_v2'] = validation
    # These economic assumptions are frozen independently of test outcomes.
    # Unknown/stock units use explicit bps assumptions, never an invented pip.
    instrument = instrument_spec if instrument_spec is not None else SPECS.get(str(symbol))
    costs = None if instrument else {'spread_bps': 10., 'slippage_bps': 2.}
    result['edge_test'] = evaluate_edge(completed, validation.get('oos_predictions', []),
                                       timeframe=timeframe, spec=instrument, assumptions=costs,
                                       seed=validation.get('seed', 1729), now=current)
    result['edge_test']['direction_validation_passed'] = validation.get('gate', {}).get('passed_historical_gate', False)
    if not result['edge_test']['direction_validation_passed']:
        result['edge_test']['verdict'] = 'no_edge_detected'
        result['edge_test']['verdict_reasons'].append('The direction model did not pass the unseen-data validation gate.')
    result['validation']['role'] = 'Legacy fixed-logistic reference; validation_v2 governs new estimates.'
    result['method_note'] = ('Hypothetical directional research, not trade win odds or P&L. '
                             'Development-only model/calibration selection; purged rolling and expanding '
                             'evaluation; sealed final holdout; train-only scaling and drift gating.')
    if len(rows) >= MIN_INDEPENDENT_SAMPLES:
        passed = validation.get('gate', {}).get('passed_historical_gate', False)
        result['validation_status'] = 'research_edge' if passed else 'baseline_not_beaten'
        result['prediction'].update(direction='WITHHELD', probability_up=None)
        candidate = validation.get('prediction', {})
        source_name = str(source).lower().strip()
        practice = any(term in source_name for term in ('synthetic', 'sample', 'practice', 'demo'))
        stale = not completed or current-completed[-1].timestamp-seconds > 2*seconds
        why = ('Synthetic/practice data cannot establish a live directional probability.' if practice else
               'The data source has not been identified.' if source_name in ('', 'unknown') else
               'The newest completed candle is stale; this report remains historical research.' if stale else
               candidate.get('withheld_reason', 'The research evidence gate did not pass.'))
        probability = candidate.get('probability_up')
        if not why and passed and _finite(probability) and 0 <= probability <= 1:
            result['prediction'].update(direction='UP' if probability >= .5 else 'DOWN',
                                        probability_up=probability, withheld_reason='',
                                        label='Research higher-close estimate; not TP/SL success or profitability.')
        else:
            result['prediction']['withheld_reason'] = why or 'The research evidence gate did not pass.'
        # The nested snapshot estimate obeys the same source/freshness gates as
        # the established API field. Historical OOS predictions stay labelled.
        validation['prediction'] = deepcopy(result['prediction'])
    result['notes'].append('validation and coefficient importance retain the legacy reference. '
                           'validation_v2 is authoritative for model selection, calibration, permutation importance and drift.')
    return result


class ResearchLab:
    """Persist reports, not credentials or executable model pickles.

    Runs use a dedicated lock and snapshot candle lists before training. Reading
    state never retrains. Reports are keyed by symbol; their timeframe and data
    fingerprint must be checked before treating them as a current chart report.
    """
    def __init__(self, store):
        self.store = store
        self._lock = threading.Lock()
        self._reports = store.get("research_reports", {})
        self._cache = {}
        self._last_run = store.get("research_last_run")
        self.code_version = code_version()

    def review_reports(self):
        """Cheap immutable context for the three-second loop, without arrays."""
        fields=('symbol','timeframe','status','validation_status','model_version','prediction','provenance','last_requested_at')
        reports={symbol:{key:deepcopy(report[key]) for key in fields if key in report}
                 for symbol,report in self._reports.items()}
        for report in reports.values():
            if report.get('model_version')=='atlas-logistic-direction-v1':
                report.setdefault('prediction',{}).update(direction='WITHHELD',probability_up=None,
                    withheld_reason='Archived reference predates validation/drift controls; rerun research.')
        return reports

    def state(self, *, now=None, timeframe=None, compact=False):
        current=time.time() if now is None else now
        if not _finite(current) or current <= 0:raise ValueError("Research state time must be a positive Unix timestamp.")
        active=normalize_timeframe(timeframe) if timeframe is not None else None
        if compact:
            reports={}
            for symbol,raw in self._reports.items():
                view=dict(raw)
                for name,omitted in (('validation_v2',{'comparison','folds','oos_predictions','permutation_importance'}),
                                     ('feature_selection',{'baseline_folds','selected_folds','group_comparisons'}),
                                     ('edge_test',{'trades','bootstrap'})):
                    if name in view:
                        view[name]={key:value for key,value in view[name].items() if key not in omitted}
                view['details_available']=bool(raw.get('run_id'))
                reports[symbol]=deepcopy(view)
        else:
            reports=deepcopy(self._reports)
        for report in reports.values():
            prediction=report.get("prediction") or {}
            provenance=report.get("provenance") or {}
            last=provenance.get("last_bar_close")
            interval=report.get("timeframe","M15")
            stale=not _finite(last) or not 0 <= current-last <= 2*timeframe_seconds(interval)
            mismatch=active is not None and active!=interval
            superseded=report.get('model_version') == 'atlas-logistic-direction-v1'
            if prediction.get("probability_up") is not None and (stale or mismatch or superseded):
                prediction.update(direction="WITHHELD",probability_up=None,
                                  withheld_reason="This archived reference predates the new validation/drift protocol. Rerun research." if superseded else
                                  "The saved report belongs to a different timeframe. Rerun research for this chart." if mismatch else
                                  "The saved report's last candle is now stale. Its historical metrics remain available; rerun research on current history.")
                report["prediction_stale"]=True
                if 'validation_v2' in report:
                    report['validation_v2']['prediction'] = deepcopy(prediction)
            if active is not None:report["current_chart_timeframe_matches"]=not mismatch
        return {"status": "ready" if self._reports else "not_run", "model_version": MODEL_VERSION,
                "reports": reports, "last_run_at": self._last_run,
                "method_note": METHOD_NOTE, "execution_enabled": False}

    def run(self, payload, data, *, source="unknown", timeframe="M15", now=None, specs=None):
        if not isinstance(payload, dict) or set(payload)-{"symbol", "horizon_bars", "refresh_history"}:
            raise ValueError("Research accepts a symbol, a 4/8/12-bar horizon and an optional history refresh.")
        symbol = payload.get("symbol")
        if not isinstance(symbol, str) or symbol not in data:
            raise ValueError("Select a loaded market with candle history before running research.")
        if "refresh_history" in payload and not isinstance(payload["refresh_history"], bool):
            raise ValueError("History refresh must be on or off.")
        horizon = payload.get("horizon_bars", 4)
        timeframe = normalize_timeframe(timeframe)
        current = time.time() if now is None else now
        bars = list(data[symbol])
        seconds = timeframe_seconds(timeframe)
        completed = [bar for bar in bars if bar.timestamp+seconds <= current][-MAX_BARS:]
        cache_key = _fingerprint(completed, timeframe, horizon, str(source))
        # Freshness is part of cache validity: an old success cannot persist as a
        # numeric probability after its last bar becomes stale.
        freshness = bool(completed and 0 <= current-completed[-1].timestamp-seconds <= 2*seconds)
        instrument=(specs or {}).get(symbol)
        spec_key=json.dumps(instrument,sort_keys=True,allow_nan=False)
        key = (symbol, cache_key, freshness, self.code_version, spec_key)
        with self._lock:
            report = deepcopy(self._cache.get(key))
            cache_hit = report is not None
            if report is None:
                report = analyze(bars, timeframe, symbol, source, current, horizon, instrument_spec=instrument)
                self._cache[key] = deepcopy(report)
                if len(self._cache) > 16:
                    self._cache.pop(next(iter(self._cache)))
            report["last_requested_at"] = int(current)
            report["provenance"]["provided_bars"] = len(bars)
            report["provenance"]["future_or_forming_excluded"] = sum(bar.timestamp+seconds > current for bar in bars)
            dataset={'dataset_schema':1,'timeframe':timeframe,'source':str(source),
                     'candles':[bar.to_dict() for bar in completed]}
            dataset_fingerprint=hashlib.sha256(json.dumps(dataset,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
            dataset['fingerprint']=dataset_fingerprint
            report['provenance'].update(dataset_fingerprint=dataset_fingerprint,code_version=self.code_version,
                                        seed=1729,cache_hit=cache_hit)
            validation=report.get('validation_v2') or {}
            selection=report.get('feature_selection') or {}
            record={'dataset_fingerprint':dataset_fingerprint,'report_fingerprint':cache_key,
                    'code_version':self.code_version,'model_version':MODEL_VERSION,'seed':1729,
                    'python_version':sys.version,'platform':platform.platform(),'cache_hit':cache_hit,
                    'requested_at':current,'symbol':symbol,'timeframe':timeframe,'source':str(source),
                    'parameters':{'horizon_bars':horizon,'max_bars':MAX_BARS,'target':report['provenance'].get('target'),
                                  'validation':validation.get('protocol'),'selected_model':validation.get('selected_model'),
                                  'selected_features':validation.get('feature_names'),
                                  'feature_selection':selection.get('protocol'),
                                  'feature_provenance':selection.get('feature_provenance'),
                                  'feature_selection_reproducibility':selection.get('reproducibility'),
                                  'edge_assumptions':(report.get('edge_test') or {}).get('assumptions'),
                                  'edge_bootstrap':{key:(report.get('edge_test',{}).get('bootstrap') or {}).get(key)
                                                    for key in ('seed','resamples','confidence_level')},
                                  'instrument_spec':instrument}}
            report.pop('run_id',None)
            report['run_id']=self.store.record_research_run(record,report,dataset)
            candidate = {**self._reports, symbol: report}
            # Bound storage to the last 30 inspected symbols. All run provenance
            # is also represented by a compact event in the ordinary journal.
            if len(candidate) > 30:
                oldest = min(candidate, key=lambda name: candidate[name].get("last_requested_at", 0))
                candidate.pop(oldest)
            self.store.put("research_reports", candidate)
            self.store.put("research_last_run", int(current))
            self.store.event("research", "Completed local chronological direction research; no trade or order produced.", symbol,
                             {"fingerprint": report["provenance"]["fingerprint"], "timeframe": timeframe,
                              "status": report["status"], "validation_status": report["validation_status"]})
            self._reports, self._last_run = candidate, int(current)
            return deepcopy(report)
