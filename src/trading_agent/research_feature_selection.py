"""Development-only feature-group selection; final holdout contents stay sealed.

This conservative fixed-order screen tests each addition against the currently
retained features with one fixed regularized logistic estimator. It intentionally
does not search all interactions or optimize thresholds. Only development fold
losses can accept a group; the downstream nested model evaluation independently
checks the sealed final holdout after this selection is frozen.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
import statistics

from trading_agent.research_validation import (_evaluate_pipeline,_validate_rows,
    DEFAULT_SEED,MIN_HOLDOUT,MIN_SAMPLES)

VERSION="atlas-feature-groups-v1"
FIXED_CLASSIFIER={"id":"feature_screen_logistic_l2_02","kind":"logistic","l2":.2,"epochs":120}
MIN_BRIER_GAIN=.0005
MIN_LOG_LOSS_GAIN=.001


def _dispersion(values):
    return {"count":len(values),"mean":statistics.fmean(values) if values else None,
            "std":statistics.pstdev(values) if values else None,"min":min(values) if values else None,
            "max":max(values) if values else None}


def _indices(references,names):
    if not isinstance(references,(list,tuple)) or not references:raise ValueError("Each feature set must be a nonempty list of names or indices.")
    result=[]
    for reference in references:
        if isinstance(reference,bool):raise ValueError("Feature references must be names or integer indices.")
        if isinstance(reference,str):
            if reference not in names:raise ValueError("Unknown feature name: "+reference)
            index=names.index(reference)
        elif isinstance(reference,int) and 0<=reference<len(names):index=reference
        else:raise ValueError("Feature references must match the full feature matrix.")
        if index in result:raise ValueError("Feature references must not contain duplicates.")
        result.append(index)
    return result


def _folds(rows,columns,boundaries,embargo_seconds,rolling_train):
    projected=[dict(row,x=[row["x"][index] for index in columns]) for row in rows]
    records=[]
    for mode in ("expanding","rolling"):
        for start,end in zip(boundaries,boundaries[1:]):
            fold,_,_,_=_evaluate_pipeline(projected,start,end,FIXED_CLASSIFIER,mode,len(columns),embargo_seconds,rolling_train)
            records.append({"mode":mode,"start":fold["start"],"end":fold["end"],"count":fold["count"],
                            "metrics":fold["variants"]["raw"],"baseline_metrics":fold["baseline_metrics"],
                            "core_train_count":fold["core_train_count"],"scaler_fit_scope":fold["scaler_fit_scope"],
                            "core_label_end":fold["core_label_end"],"calibration_feature_start":fold["calibration_feature_start"],
                            "calibration_label_end":fold["calibration_label_end"],"first_test_feature_at":fold["first_test_feature_at"]})
    return records


def _comparison(before,after):
    pairs=list(zip(before,after))
    by_mode={}
    for mode in ("expanding","rolling"):
        selected=[(old,new) for old,new in pairs if old["mode"]==mode]
        improvements={metric:[old["metrics"][metric]-new["metrics"][metric] for old,new in selected]
                      for metric in ("brier","log_loss")}
        wins=sum(old["metrics"]["brier"]>new["metrics"]["brier"] and old["metrics"]["log_loss"]>new["metrics"]["log_loss"] for old,new in selected)
        by_mode[mode]={"brier_improvement":_dispersion(improvements["brier"]),
                       "log_loss_improvement":_dispersion(improvements["log_loss"]),"proper_loss_fold_wins":wins,"fold_count":len(selected)}
    accepted=all(value["proper_loss_fold_wins"]>=2 and value["brier_improvement"]["mean"]>MIN_BRIER_GAIN
                 and value["log_loss_improvement"]["mean"]>MIN_LOG_LOSS_GAIN for value in by_mode.values())
    per_fold=[{"mode":old["mode"],"start":old["start"],"end":old["end"],"count":old["count"],
               "reference_metrics":old["metrics"],"candidate_metrics":new["metrics"],
               "brier_improvement":old["metrics"]["brier"]-new["metrics"]["brier"],
               "log_loss_improvement":old["metrics"]["log_loss"]-new["metrics"]["log_loss"]} for old,new in pairs]
    return accepted,by_mode,per_fold


def select_feature_groups(rows,base_features,groups,*,feature_names=None,embargo_seconds=900,
                          rolling_train=240,seed=DEFAULT_SEED,holdout_min=MIN_HOLDOUT):
    """Freeze a feature subset using chronological development OOS losses only.

    ``base_features`` and each ``groups[name]`` contain names or integer indices
    into ``rows[*]['x']``. Group names are processed in sorted order fixed before
    evaluation. Final-holdout feature vectors and labels are never inspected,
    validated, fingerprinted, transformed or scored here. Total row count defines
    the boundary; its first feature timestamp only purges selection labels.
    The returned indices project both historical and live vectors for
    ``evaluate_validation``. The caller must not select again after seeing the
    downstream final-holdout metrics.
    """
    if not isinstance(rows,(list,tuple)) or len(rows)>10000:raise ValueError("Supply at most 10,000 chronological observations.")
    if not isinstance(groups,dict) or len(groups)>8 or any(not isinstance(name,str) or not name for name in groups):raise ValueError("Use at most eight named feature groups.")
    if isinstance(seed,bool) or not isinstance(seed,int):raise ValueError("Use an integer reproducibility seed.")
    if isinstance(embargo_seconds,bool) or not isinstance(embargo_seconds,(int,float)) or not math.isfinite(embargo_seconds) or embargo_seconds<0:raise ValueError("Embargo must be finite and nonnegative.")
    if isinstance(rolling_train,bool) or not isinstance(rolling_train,int) or not 100<=rolling_train<=5000:raise ValueError("Rolling history must contain 100-5,000 observations.")
    if isinstance(holdout_min,bool) or not isinstance(holdout_min,int) or holdout_min<120:raise ValueError("Reserve at least 120 final observations.")
    holdout_count=max(holdout_min,len(rows)//4)
    dev_end=max(0,len(rows)-holdout_count)
    development=rows[:dev_end]
    # Derive names from known development rows, never final feature vectors.
    if not development:
        if feature_names is None:raise ValueError("A feature matrix needs declared names when no development rows exist.")
        names,_=_validate_rows([],feature_names)
    else:names,_=_validate_rows(development,feature_names)
    holdout_feature_at=None
    raw_development_count=len(development)
    if development:
        boundary=rows[dev_end]
        if not isinstance(boundary,dict) or isinstance(boundary.get("feature_at"),bool) or not isinstance(boundary.get("feature_at"),(int,float)) or not math.isfinite(boundary["feature_at"]):
            raise ValueError("The first sealed holdout timestamp is needed for selection-label purge.")
        holdout_feature_at=boundary["feature_at"]
        development=[row for row in development if row["label_end"]+embargo_seconds<holdout_feature_at]
    base=_indices(base_features,names)
    group_indices={name:_indices(groups[name],names) for name in sorted(groups)}
    protocol={"selection_domain":"development_only","holdout_used_for_selection":False,"holdout_vectors_or_labels_inspected":False,
              "holdout_start_position":dev_end,"holdout_count":holdout_count,"holdout_feature_at":holdout_feature_at,
              "development_count":len(development),"selection_boundary_purged_rows":raw_development_count-len(development),
              "selection_labels_end":max((row["label_end"] for row in development),default=None),
              "reused_development_for_model_selection":True,
              "group_order":list(group_indices),"method":"fixed-order forward group additions",
              "classifier":deepcopy(FIXED_CLASSIFIER),"calibration":"raw; calibration tail reserved to match the downstream core-fit protocol",
              "modes":["expanding","rolling"],"embargo_seconds":embargo_seconds,"rolling_train":rolling_train,
              "minimum_mean_brier_gain_each_mode":MIN_BRIER_GAIN,"minimum_mean_log_loss_gain_each_mode":MIN_LOG_LOSS_GAIN,
              "minimum_proper_loss_wins_each_mode":2,
              "note":"Development scores are optimistic selection evidence because feature and model selection reuse development data; only the downstream final holdout is unseen evidence. Development tests overlap across rolling/expanding protocols. Interactions and multiple testing remain limitations."}
    result={"version":VERSION,"status":"insufficient_data","protocol":protocol,"seed":seed,
            "selected_indices":list(base),"selected_features":[names[index] for index in base],
            "accepted_groups":[],"dropped_groups":[],"group_comparisons":[],"baseline_folds":[],"selected_folds":[],
            "reproducibility":{"development_fingerprint":None,"parameters":deepcopy(protocol)},
            "note":"Feature selection is hypothetical research. An untouched final-holdout evaluation remains required."}
    if len(rows)<max(MIN_SAMPLES,holdout_count+180) or len(development)<180:
        result["dropped_groups"]=[{"group":name,"reason":"Insufficient development observations; preserve base features only."} for name in group_indices]
        return result
    development_count=len(development)
    start=development_count//2
    boundaries=[start,start+(development_count-start)//3,start+2*(development_count-start)//3,development_count]
    try:reference_folds=_folds(development,base,boundaries,embargo_seconds,rolling_train)
    except ValueError as exc:
        result["dropped_groups"]=[{"group":name,"reason":"Insufficient history after purge/embargo: "+str(exc)} for name in group_indices]
        return result
    result["baseline_folds"]=deepcopy(reference_folds)
    selected=list(base)
    for group,columns in group_indices.items():
        additions=[column for column in columns if column not in selected]
        if not additions:
            result["dropped_groups"].append({"group":group,"reason":"No new feature columns beyond those already retained."})
            result["group_comparisons"].append({"group":group,"accepted":False,"reason":"No new feature columns.","folds":[]})
            continue
        candidate=selected+additions
        candidate_folds=_folds(development,candidate,boundaries,embargo_seconds,rolling_train)
        accepted,by_mode,per_fold=_comparison(reference_folds,candidate_folds)
        reason=("Improved both proper losses by the predeclared margin in both protocols with at least two fold wins each."
                if accepted else "Did not improve both proper losses consistently beyond the predeclared margins in both protocols.")
        result["group_comparisons"].append({"group":group,"accepted":accepted,"reason":reason,
                "reference_features":[names[index] for index in selected],"candidate_features":[names[index] for index in candidate],
                "by_mode":by_mode,"folds":per_fold})
        if accepted:
            selected=candidate;reference_folds=candidate_folds
            result["accepted_groups"].append(group)
        else:result["dropped_groups"].append({"group":group,"reason":reason})
    fingerprint_rows=[{key:row[key] for key in ("x","y","feature_at","label_end")} for row in development]
    fingerprint=hashlib.sha256(json.dumps(fingerprint_rows,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    result.update(status="evaluated",selected_indices=selected,selected_features=[names[index] for index in selected],selected_folds=reference_folds)
    result["reproducibility"]["development_fingerprint"]=fingerprint
    return result
