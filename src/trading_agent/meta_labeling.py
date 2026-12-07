"""Meta-labelling: learn which strategy signals tend to reach TP before SL.

A primary strategy decides direction. This secondary model sees only causal
features at the signal candle and estimates whether that signal will finish
positive (R > 0). It is used as a FILTER, never to create trades.

Validation is strictly chronological:
  * expanding walk-forward folds; every training trade must have EXITED before
    the first test signal (purging), plus an embargo;
  * standardisation is fitted on training trades only;
  * the keep/skip rule is fixed in advance (keep when the predicted probability
    is at least the training win rate), so no threshold is tuned on test data;
  * the result is compared with the baseline of taking every signal on the SAME
    out-of-sample trades, with a seeded bootstrap interval for the difference.

The filter is reported as supported only when out-of-sample expectancy improves
and the bootstrap lower bound is above zero. Historical evidence, not a promise.
Python standard library only.
"""
from __future__ import annotations

import math
import random

VERSION = "atlas-meta-label-v1"
FEATURE_NAMES = (
    "side_trend_ema50_200_atr", "side_close_ema50_atr", "side_ema50_slope5_atr", "side_return16_atr",
    "atr_pct", "atr_ratio_prior64", "rsi_centered_side", "adx_unit", "bandwidth_rank120",
    "body_fraction", "hour_sin", "hour_cos",
)
MIN_TRAIN = 40
MIN_OOS = 60
FOLDS = 5
EPOCHS = 300
LEARNING_RATE = .1
L2 = .1
BOOTSTRAP = 1000
SEED = 20261207


def _finite(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def signal_features(candles, features, index, direction):
    """Causal feature vector at the CLOSED signal candle ``index``; None when unavailable.

    Directional features are multiplied by +1 for BUY and -1 for SELL so one
    model can learn "with the trend" behaviour for both sides.
    """
    if index < 130 or direction not in ("BUY", "SELL"):
        return None
    side = 1.0 if direction == "BUY" else -1.0
    f, bar = features[index], candles[index]
    atr = f.get("atr14")
    need = ("ema50", "ema200", "rsi14", "adx14", "bollinger_bandwidth_pct")
    if not _finite(atr) or atr <= 0 or any(not _finite(f.get(k)) for k in need):
        return None
    prior_ema = features[index - 5].get("ema50")
    prior_atr = [row.get("atr14") for row in features[index - 64:index]]
    widths = [row.get("bollinger_bandwidth_pct") for row in features[index - 120:index]]
    if not _finite(prior_ema) or not all(_finite(v) and v > 0 for v in prior_atr):
        return None
    widths = [w for w in widths if _finite(w)]
    if len(widths) < 96:
        return None
    span = bar.high - bar.low
    hour = (bar.timestamp % 86400) / 3600
    clip = lambda v, lim=10.: max(-lim, min(lim, v))
    return [
        clip(side * (f["ema50"] - f["ema200"]) / atr),
        clip(side * (bar.close - f["ema50"]) / atr),
        clip(side * (f["ema50"] - prior_ema) / atr),
        clip(side * (bar.close - candles[index - 16].close) / atr),
        clip(100 * atr / bar.close),
        clip(atr / (sum(prior_atr) / len(prior_atr))),
        side * (f["rsi14"] - 50) / 50,
        f["adx14"] / 100,
        sum(w < f["bollinger_bandwidth_pct"] for w in widths) / len(widths),
        abs(bar.close - bar.open) / span if span > 0 else 0.0,
        math.sin(2 * math.pi * hour / 24),
        math.cos(2 * math.pi * hour / 24),
    ]


def _sigmoid(z):
    z = max(-35., min(35., z))
    return 1 / (1 + math.exp(-z))


def fit(rows):
    """L2 logistic regression on train-only standardised features."""
    n, width = len(rows), len(rows[0]["x"])
    means = [sum(r["x"][j] for r in rows) / n for j in range(width)]
    scales = [max(1e-9, math.sqrt(sum((r["x"][j] - means[j]) ** 2 for r in rows) / n)) for j in range(width)]
    xs = [[(r["x"][j] - means[j]) / scales[j] for j in range(width)] for r in rows]
    ys = [1 if r["r"] > 0 else 0 for r in rows]
    base = (sum(ys) + 1) / (n + 2)
    w, b = [0.] * width, math.log(base / (1 - base))
    if 0 < sum(ys) < n:
        for epoch in range(EPOCHS):
            gw, gb = [0.] * width, 0.
            for x, y in zip(xs, ys):
                e = _sigmoid(b + sum(a * c for a, c in zip(w, x))) - y
                gb += e / n
                for j in range(width):
                    gw[j] += e * x[j] / n
            step = LEARNING_RATE / (1 + .01 * epoch)
            b -= step * gb
            w = [wj - step * (gj + L2 * wj) for wj, gj in zip(w, gw)]
    return {"means": means, "scales": scales, "weights": w, "bias": b, "base_rate": sum(ys) / n, "count": n}


def predict(model, x):
    z = [(v - m) / s for v, m, s in zip(x, model["means"], model["scales"])]
    return _sigmoid(model["bias"] + sum(a * c for a, c in zip(model["weights"], z)))


def _stats(rs):
    if not rs:
        return {"trades": 0, "win_rate": None, "expectancy_r": None, "profit_factor": None, "total_r": 0.0}
    gains = sum(r for r in rs if r > 0)
    losses = -sum(r for r in rs if r <= 0)
    return {"trades": len(rs), "win_rate": round(sum(r > 0 for r in rs) / len(rs), 4),
            "expectancy_r": round(sum(rs) / len(rs), 4),
            "profit_factor": round(gains / losses, 3) if losses > 0 else None, "total_r": round(sum(rs), 3)}


def _auc(labels, scores):
    pos = [s for s, y in zip(scores, labels) if y]
    neg = [s for s, y in zip(scores, labels) if not y]
    if not pos or not neg:
        return None
    wins = sum((p > q) + .5 * (p == q) for p in pos for q in neg)
    return round(wins / (len(pos) * len(neg)), 4)


def walk_forward(samples, *, folds=FOLDS, min_train=MIN_TRAIN, embargo_seconds=0, seed=SEED):
    """Chronological, purged walk-forward evaluation of the meta-filter.

    ``samples``: dicts with ``time`` (signal close), ``exit_time``, ``x`` and ``r``.
    """
    rows = sorted((s for s in samples if s.get("x") is not None), key=lambda s: s["time"])
    result = {"version": VERSION, "feature_names": list(FEATURE_NAMES), "samples": len(rows),
              "method": "expanding purged walk-forward; keep signal when p >= training win rate",
              "folds": [], "verdict": "insufficient", "note": ""}
    if len(rows) < min_train + MIN_OOS:
        result["note"] = f"Needs at least {min_train + MIN_OOS} resolved signals; {len(rows)} are available."
        return result
    start = max(min_train, len(rows) // (folds + 1))
    bounds = [start + (len(rows) - start) * k // folds for k in range(folds + 1)]
    oos = []
    for lo, hi in zip(bounds, bounds[1:]):
        test = rows[lo:hi]
        if not test:
            continue
        cutoff = test[0]["time"] - embargo_seconds
        train = [r for r in rows[:lo] if r["exit_time"] < cutoff]
        if len(train) < min_train or len({r["r"] > 0 for r in train}) < 2:
            continue
        model = fit(train)
        scored = [(predict(model, r["x"]), r) for r in test]
        keep = [r["r"] for p, r in scored if p >= model["base_rate"]]
        result["folds"].append({"train": len(train), "purged": lo - len(train), "test": len(test),
                                "from": test[0]["time"], "to": test[-1]["time"],
                                "baseline": _stats([r["r"] for r in test]), "filtered": _stats(keep),
                                "auc": _auc([r["r"] > 0 for _, r in scored], [p for p, _ in scored])})
        oos += [(p >= model["base_rate"], p, r["r"]) for p, r in scored]
    if len(oos) < MIN_OOS:
        result["note"] = "Too few out-of-sample signals after purging."
        return result
    base = [r for _, _, r in oos]
    kept = [r for k, _, r in oos if k]
    labels = [r > 0 for r in base]
    probs = [p for _, p, _ in oos]
    brier = sum((p - y) ** 2 for p, y in zip(probs, labels)) / len(oos)
    rate = sum(labels) / len(labels)
    rng = random.Random(seed)
    diffs = []
    for _ in range(BOOTSTRAP):
        draw = [oos[rng.randrange(len(oos))] for _ in oos]
        kept_draw = [r for k, _, r in draw if k]
        if kept_draw:
            diffs.append(sum(kept_draw) / len(kept_draw) - sum(r for _, _, r in draw) / len(draw))
    diffs.sort()
    low, high = (diffs[int(.05 * len(diffs))], diffs[int(.95 * len(diffs)) - 1]) if diffs else (None, None)
    b, f = _stats(base), _stats(kept)
    improvement = (f["expectancy_r"] - b["expectancy_r"]) if kept else None
    result.update(
        out_of_sample={"baseline": b, "filtered": f, "kept_fraction": round(len(kept) / len(oos), 4),
                       "expectancy_improvement_r": round(improvement, 4) if improvement is not None else None,
                       "improvement_90pct_interval": [round(low, 4), round(high, 4)] if diffs else None,
                       "auc": _auc(labels, probs), "brier": round(brier, 5),
                       "baseline_brier": round(rate * (1 - rate), 5)})
    auc = result["out_of_sample"]["auc"]
    skill = auc is not None and auc >= .55 and brier < rate * (1 - rate)
    if skill and improvement is not None and improvement > 0 and low is not None and low > 0 and len(kept) >= 30 \
            and (f["profit_factor"] or 0) > 1:
        result["verdict"] = "supported"
        result["note"] = ("Out-of-sample, the model ranks signals better than chance (AUC >= 0.55), beats the base-rate "
                          "Brier score, and filtered signals beat taking every signal with a 90% bootstrap interval above zero.")
    elif not skill:
        result["verdict"] = "not_supported"
        result["note"] = (f"No predictive skill out-of-sample (AUC {auc}, Brier {brier:.4f} vs base rate "
                          f"{rate * (1 - rate):.4f}). The outcomes of these signals were not predictable from the "
                          "features; take or skip signals on the base rules only.")
    elif improvement is not None and improvement > 0:
        result["verdict"] = "weak"
        result["note"] = "Filtered signals did better out-of-sample, but the improvement is not statistically reliable."
    else:
        result["verdict"] = "not_supported"
        result["note"] = "The filter did not improve out-of-sample results. Take or skip signals on the base rules only."
    model = fit(rows)
    result["final_model"] = {"trained_on": model["count"], "base_rate": round(model["base_rate"], 4),
                             "coefficients": sorted(({"feature": n, "weight": round(w, 4)}
                                                     for n, w in zip(FEATURE_NAMES, model["weights"])),
                                                    key=lambda item: -abs(item["weight"]))}
    result["_model"] = model
    return result


def score_signal(result, x):
    """Probability for a new signal, released only when the filter is supported."""
    model = result.get("_model")
    if result.get("verdict") != "supported" or model is None or x is None:
        return None
    p = predict(model, x)
    return {"probability_positive": round(p, 4), "keep": p >= model["base_rate"],
            "label": "Historical meta-model estimate that this signal finishes positive, not a guarantee."}


def public(result):
    """Drop the in-memory model before serialising."""
    return {k: v for k, v in result.items() if not k.startswith("_")}
