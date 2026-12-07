"""Bounded, stdlib-only nested chronological model validation.

Model and calibration selection sees development folds only. The final holdout
is evaluated once after selection; it is never used for fitting, calibration,
feature selection or threshold tuning. Reported probabilities describe a higher
future close, not a winning trade. Callers must separately enforce market/source
freshness and provide only causally available live feature vectors.
"""
from __future__ import annotations

from bisect import bisect_right
from copy import deepcopy
import hashlib
import json
import math
import random
import statistics


VERSION = "atlas-nested-validation-v1"
DEFAULT_SEED = 1729
MIN_SAMPLES = 400
MIN_HOLDOUT = 120
MIN_CALIBRATION = 30
MIN_LIVE_WINDOW = 30
PSI_THRESHOLD = .25
CANDIDATES = (
    {"id": "logistic_l2_005", "kind": "logistic", "l2": .05, "epochs": 180},
    {"id": "logistic_l2_02", "kind": "logistic", "l2": .2, "epochs": 120},
    {"id": "boosted_stumps", "kind": "boosted_stumps", "rounds": 16, "shrinkage": .1,
     "leaf_l2": 5., "min_leaf": 12, "quantiles": [.2, .4, .6, .8]},
)
NOTE = ("Hypothetical directional research, not win odds, execution results or profitability. "
        "Selection uses development folds only; a final holdout is not refitted. "
        "Repeated runs can still overfit a holdout through human selection.")


def _finite(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _clip(value, limit=8.):
    return max(-limit, min(limit, value))


def _sigmoid(score):
    return 1/(1+math.exp(-max(-35., min(35., score))))


def _logit(probability):
    p=max(1e-9,min(1-1e-9,probability))
    return math.log(p/(1-p))


def _prior(rows):
    return (sum(row["y"] for row in rows)+1)/(len(rows)+2)


def probability_metrics(labels, probabilities, bins=10):
    """Proper losses plus reliability/ECE; losses do not measure calibration alone."""
    if len(labels)!=len(probabilities):raise ValueError("Labels and probabilities must align.")
    if isinstance(bins,bool) or not isinstance(bins,int) or not 2<=bins<=20:raise ValueError("Use 2-20 reliability bins.")
    if any(not isinstance(y,int) or y not in (0,1) or isinstance(y,bool) for y in labels):raise ValueError("Labels must be binary integers.")
    if any(not _finite(p) or not 0<=p<=1 for p in probabilities):raise ValueError("Probabilities must be finite and bounded.")
    n=len(labels)
    empty={"count":0,"accuracy":None,"balanced_accuracy":None,"brier":None,"log_loss":None,"ece":None,"reliability_curve":[]}
    if not n:return empty
    positives=sum(labels);negatives=n-positives
    tp=sum(y==1 and p>=.5 for y,p in zip(labels,probabilities))
    tn=sum(y==0 and p<.5 for y,p in zip(labels,probabilities))
    reliability=[];ece=0.
    for index in range(bins):
        pairs=[(p,y) for p,y in zip(probabilities,labels) if min(bins-1,int(p*bins))==index]
        mean=sum(p for p,_ in pairs)/len(pairs) if pairs else None
        actual=sum(y for _,y in pairs)/len(pairs) if pairs else None
        gap=abs(mean-actual) if pairs else None
        if pairs:ece+=len(pairs)/n*gap
        reliability.append({"lower":index/bins,"upper":(index+1)/bins,"count":len(pairs),
                            "mean_prediction":mean,"observed_up_fraction":actual,"absolute_gap":gap})
    bounded=[max(1e-12,min(1-1e-12,p)) for p in probabilities]
    return {"count":n,"accuracy":(tp+tn)/n,
            "balanced_accuracy":(tp/positives+tn/negatives)/2 if positives and negatives else None,
            "brier":sum((p-y)**2 for p,y in zip(probabilities,labels))/n,
            "log_loss":-sum(y*math.log(p)+(1-y)*math.log1p(-p) for p,y in zip(bounded,labels))/n,
            "ece":ece,"reliability_curve":reliability}


def _scaler(rows,width):
    n=len(rows)
    means=[sum(row["x"][j]/n for row in rows) for j in range(width)]
    scales=[max(1e-8,math.sqrt(sum(((row["x"][j]-means[j])/math.sqrt(n))**2 for row in rows))) for j in range(width)]
    return means,scales


def _transform(vector,means,scales):
    return [_clip((value-mean)/scale) for value,mean,scale in zip(vector,means,scales)]


def _fit_model(rows,spec,width):
    means,scales=_scaler(rows,width)
    x=[_transform(row["x"],means,scales) for row in rows]
    y=[row["y"] for row in rows];n=len(rows);prior=_prior(rows)
    model={"kind":spec["kind"],"means":means,"scales":scales,"prior":prior,"bias":_logit(prior),"width":width}
    if spec["kind"]=="logistic":
        weights=[0.]*width
        if 0<sum(y)<n:
            for epoch in range(spec["epochs"]):
                gradients=[0.]*width;intercept=0.
                for vector,target in zip(x,y):
                    residual=_sigmoid(model["bias"]+sum(a*b for a,b in zip(weights,vector)))-target
                    intercept+=residual/n
                    for j in range(width):gradients[j]+=residual*vector[j]/n
                step=.15/(1+.01*epoch)
                model["bias"]-=step*intercept
                weights=[w-step*(g+spec["l2"]*w) for w,g in zip(weights,gradients)]
        model["weights"]=weights
    else:
        scores=[model["bias"]]*n;stumps=[]
        cuts=[]
        for j in range(width):
            ordered=sorted(vector[j] for vector in x)
            cuts.append(sorted({ordered[min(n-1,int(q*(n-1)))] for q in spec["quantiles"]}))
        for _ in range(spec["rounds"]):
            probabilities=[_sigmoid(score) for score in scores]
            residual=[target-p for target,p in zip(y,probabilities)]
            hessian=[max(1e-6,p*(1-p)) for p in probabilities]
            total_g=sum(residual);total_h=sum(hessian)
            best=None
            for j in range(width):
                for cut in cuts[j]:
                    left=[i for i,vector in enumerate(x) if vector[j]<=cut]
                    if len(left)<spec["min_leaf"] or n-len(left)<spec["min_leaf"]:continue
                    lg=sum(residual[i] for i in left);lh=sum(hessian[i] for i in left)
                    rg,rh=total_g-lg,total_h-lh
                    gain=lg*lg/(lh+spec["leaf_l2"])+rg*rg/(rh+spec["leaf_l2"])
                    candidate=(gain,-j,-cut,j,cut,_clip(lg/(lh+spec["leaf_l2"]),2.),_clip(rg/(rh+spec["leaf_l2"]),2.))
                    if best is None or candidate[:3]>best[:3]:best=candidate
            if best is None:break
            _,_,_,j,cut,left_value,right_value=best
            stump={"feature":j,"threshold":cut,"left":spec["shrinkage"]*left_value,"right":spec["shrinkage"]*right_value}
            stumps.append(stump)
            scores=[score+(stump["left"] if vector[j]<=cut else stump["right"]) for score,vector in zip(scores,x)]
        model["stumps"]=stumps
    return model


def _raw_predict(model,vector):
    x=_transform(vector,model["means"],model["scales"])
    if model["kind"]=="logistic":score=model["bias"]+sum(a*b for a,b in zip(model["weights"],x))
    else:score=model["bias"]+sum(s["left"] if x[s["feature"]]<=s["threshold"] else s["right"] for s in model["stumps"])
    return _sigmoid(score)


def fit_platt(labels,probabilities):
    """Regularized sigmoid calibration, fitted on a later training-only tail."""
    probability_metrics(labels,probabilities)
    n=len(labels)
    if n<MIN_CALIBRATION or min(sum(labels),n-sum(labels))<5:
        return {"status":"insufficient_data","a":1.,"b":0.,"count":n,"positive_count":sum(labels)}
    logits=[_logit(p) for p in probabilities];a,b=1.,0.
    # Newton steps for two regularized parameters; slope constrained positive
    # so recalibration cannot silently invert a directional classifier.
    for _ in range(60):
        ga=.02*(a-1);gb=.02*b;haa=.02;hab=0.;hbb=.02
        for z,y in zip(logits,labels):
            p=_sigmoid(a*z+b);r=(p-y)/n;h=p*(1-p)/n
            ga+=r*z;gb+=r;haa+=h*z*z;hab+=h*z;hbb+=h
        determinant=haa*hbb-hab*hab
        if determinant<=1e-12:break
        da=(hbb*ga-hab*gb)/determinant;db=(haa*gb-hab*ga)/determinant
        a=max(.05,min(5.,a-_clip(da,1.)));b=max(-5.,min(5.,b-_clip(db,1.)))
        if abs(da)+abs(db)<1e-7:break
    return {"status":"fitted","a":a,"b":b,"count":n,"positive_count":sum(labels),
            "method":"regularized Platt sigmoid; chronological held-out training tail"}


def _calibrate(calibrator,probability):
    return _sigmoid(calibrator["a"]*_logit(probability)+calibrator["b"])


def _pipeline_predict(pipeline,vector,variant):
    raw=_raw_predict(pipeline["model"],vector)
    return _calibrate(pipeline["calibrator"],raw) if variant=="platt" else raw


def purged_split(rows,test_start,test_end,*,embargo_seconds=900,mode="expanding",rolling_train=240):
    if mode not in ("rolling","expanding"):raise ValueError("Choose rolling or expanding evaluation.")
    test=rows[test_start:test_end]
    if not test:raise ValueError("A fold needs later test observations.")
    earlier=rows[:test_start]
    train=[row for row in earlier if row["label_end"]+embargo_seconds<test[0]["feature_at"]]
    if mode=="rolling":train=train[-rolling_train:]
    if len(train)<60:raise ValueError("A fold needs at least 60 purged training observations.")
    calibration_count=max(MIN_CALIBRATION,len(train)//4)
    calibration=train[-calibration_count:]
    core=[row for row in train[:-calibration_count] if row["label_end"]+embargo_seconds<calibration[0]["feature_at"]]
    if len(core)<25:raise ValueError("The nested calibration split leaves too little core training history.")
    return core,calibration,test,train


def _evaluate_pipeline(rows,start,end,spec,mode,width,embargo_seconds,rolling_train):
    core,calibration,test,train=purged_split(rows,start,end,embargo_seconds=embargo_seconds,mode=mode,rolling_train=rolling_train)
    model=_fit_model(core,spec,width)
    calibrator=fit_platt([row["y"] for row in calibration],[_raw_predict(model,row["x"]) for row in calibration])
    pipeline={"model":model,"calibrator":calibrator}
    labels=[row["y"] for row in test];prior=_prior(train)
    raw=[_raw_predict(model,row["x"]) for row in test]
    calibrated=[_calibrate(calibrator,p) for p in raw]
    report={"mode":mode,"candidate":spec["id"],"train_count":len(train),"core_train_count":len(core),
            "core_positive_count":sum(row["y"] for row in core),"core_negative_count":len(core)-sum(row["y"] for row in core),
            "calibration_count":len(calibration),"test_count":len(test),"count":len(test),
            "train_feature_start":train[0]["feature_at"],"train_feature_end":train[-1]["feature_at"],
            "train_label_end":max(row["label_end"] for row in train),"core_feature_end":core[-1]["feature_at"],
            "core_label_end":max(row["label_end"] for row in core),"calibration_feature_start":calibration[0]["feature_at"],
            "calibration_label_end":max(row["label_end"] for row in calibration),"first_test_feature_at":test[0]["feature_at"],
            "start":test[0]["feature_at"],"end":max(row["label_end"] for row in test),
            "embargo_seconds":embargo_seconds,"purged_rows":start-len([r for r in rows[:start] if r["label_end"]+embargo_seconds<test[0]["feature_at"]]),
            "positive_count":sum(labels),"negative_count":len(labels)-sum(labels),"training_prior_up":prior,
            "scaler_fit_scope":"core_training_only","scaler_fit_samples":len(core),
            "calibration":{"status":calibrator["status"],"method":"platt","fit_count":calibrator["count"],
                           "a":calibrator["a"],"b":calibrator["b"],"positive_count":calibrator["positive_count"],
                           "fit_start":calibration[0]["feature_at"],"fit_label_end":max(row["label_end"] for row in calibration)},
            "baseline_metrics":probability_metrics(labels,[prior]*len(test)),
            "variants":{"raw":probability_metrics(labels,raw),"platt":probability_metrics(labels,calibrated)}}
    return report,pipeline,test,train


def _dispersion(values):
    numeric=[value for value in values if _finite(value)]
    return {"count":len(numeric),"mean":statistics.fmean(numeric) if numeric else None,
            "std":statistics.pstdev(numeric) if numeric else None,"min":min(numeric) if numeric else None,
            "max":max(numeric) if numeric else None}


def _summary(folds,variant):
    summary={metric:_dispersion([f["variants"][variant][metric] for f in folds])
             for metric in ("brier","log_loss","ece","accuracy","balanced_accuracy")}
    for metric in ("brier","log_loss"):
        summary[metric+"_improvement"]=_dispersion([f["baseline_metrics"][metric]-f["variants"][variant][metric] for f in folds])
    summary["baseline_brier"]=_dispersion([f["baseline_metrics"]["brier"] for f in folds])
    summary["baseline_log_loss"]=_dispersion([f["baseline_metrics"]["log_loss"] for f in folds])
    summary["fold_wins"]=sum(f["variants"][variant]["brier"]<f["baseline_metrics"]["brier"] and f["variants"][variant]["log_loss"]<f["baseline_metrics"]["log_loss"] for f in folds)
    return summary


def _block_permutation_indices(n,rng,block=4):
    chunks=[list(range(i,min(n,i+block))) for i in range(0,n,block)]
    rng.shuffle(chunks)
    order=[index for chunk in chunks for index in chunk]
    if order==list(range(n)) and n>1:order=order[block:]+order[:block]
    return order


def _importance(artifacts,variant,names,seed,repeats):
    per_feature={name:[] for name in names};per_fold=[]
    for fold_index,(fold,pipeline,test,_) in enumerate(artifacts):
        labels=[row["y"] for row in test]
        base=fold["variants"][variant]["brier"]
        features=[]
        for column,name in enumerate(names):
            changes=[]
            for repeat in range(repeats):
                rng=random.Random(seed+fold_index*10007+column*101+repeat)
                order=_block_permutation_indices(len(test),rng)
                probabilities=[]
                for index,row in enumerate(test):
                    vector=list(row["x"]);vector[column]=test[order[index]]["x"][column]
                    probabilities.append(_pipeline_predict(pipeline,vector,variant))
                changes.append(probability_metrics(labels,probabilities)["brier"]-base)
            mean=statistics.fmean(changes)
            per_feature[name].append(mean)
            features.append({"feature":name,"mean_delta_brier":mean,"repeat_std":statistics.pstdev(changes),"repeats":repeats})
        per_fold.append({"mode":fold["mode"],"test_start":fold["start"],"features":features})
    aggregate=[{"feature":name,"mean_delta_brier":statistics.fmean(values),"fold_std":statistics.pstdev(values),
                "positive_fold_fraction":sum(value>0 for value in values)/len(values),"fold_count":len(values)} for name,values in per_feature.items()]
    aggregate.sort(key=lambda value:(-value["mean_delta_brier"],value["feature"]))
    return {"method":"block permutation on development test folds with fixed fitted pipeline", "block_size":4,"seed":seed,
            "repeats":repeats,"features":aggregate,"per_fold":per_fold,"used_for_feature_selection":False,
            "note":"Model dependence, not causal importance. Correlated inputs can share/mask importance; development fold tests overlap across rolling/expanding protocols."}


def psi_drift(reference,current,*,feature_names=None,threshold=PSI_THRESHOLD,min_current=MIN_LIVE_WINDOW):
    """PSI with training-fixed quantile boundaries and half-count smoothing."""
    if not _finite(threshold) or threshold<=0:raise ValueError("PSI threshold must be finite and positive.")
    if isinstance(min_current,bool) or not isinstance(min_current,int) or min_current<1:raise ValueError("PSI requires a positive minimum current count.")
    if not isinstance(reference,(list,tuple)) or not isinstance(current,(list,tuple)):raise ValueError("PSI needs lists of feature vectors.")
    first=reference[0] if reference else (current[0] if current else [])
    width=len(first) if isinstance(first,(list,tuple)) else 0
    names=list(feature_names or ["x"+str(i) for i in range(width)])
    report={"status":"unknown","passed":False,"threshold":threshold,"reference_count":len(reference),"current_count":len(current),
            "required_current_count":min_current,"features":[],"max_psi":None,
            "reference_scope":"selected final outer training window, before final holdout",
            "note":"PSI is a distribution-shift heuristic, not a statistical test or proof of predictive failure."}
    if len(names)!=width or any(not isinstance(row,(list,tuple)) or len(row)!=width or any(not _finite(v) for v in row) for row in list(reference)+list(current)):
        report["reason"]="Feature vectors or feature names do not match finite training dimensions.";return report
    if len(reference)<60 or len(current)<min_current or not width:
        report["reason"]="Insufficient fixed training reference or recent completed-feature window.";return report
    for column,name in enumerate(names):
        ordered=sorted(row[column] for row in reference)
        cuts=sorted({ordered[min(len(ordered)-1,int(q*(len(ordered)-1)))] for q in (.1,.2,.3,.4,.5,.6,.7,.8,.9)})
        if ordered[0]==ordered[-1]:
            tolerance=max(abs(ordered[0])*1e-6,1e-8)
            cuts=[ordered[0]-tolerance,ordered[0]+tolerance]
        bins=len(cuts)+1
        old=[0]*bins;new=[0]*bins
        for row in reference:old[bisect_right(cuts,row[column])]+=1
        for row in current:new[bisect_right(cuts,row[column])]+=1
        expected=[(count+.5)/(len(reference)+.5*bins) for count in old]
        actual=[(count+.5)/(len(current)+.5*bins) for count in new]
        value=sum((q-p)*math.log(q/p) for p,q in zip(expected,actual))
        report["features"].append({"feature":name,"psi":max(0.,value),"cut_points":cuts,
                                    "reference_proportions":expected,"current_proportions":actual,"drifted":value>=threshold})
    maximum=max(item["psi"] for item in report["features"])
    report.update(status="drifted" if maximum>=threshold else "within_reference",passed=maximum<threshold,max_psi=maximum,
                  reason="At least one feature crossed the predeclared PSI threshold." if maximum>=threshold else "Current feature distributions are inside the declared PSI threshold.")
    return report


def _validate_rows(rows,names):
    if not isinstance(rows,(list,tuple)) or len(rows)>10000:raise ValueError("Validation needs at most 10,000 chronological observations.")
    if not rows and names is None:return [],0
    if rows and (not isinstance(rows[0],dict) or not isinstance(rows[0].get("x"),(list,tuple))):raise ValueError("Every observation needs a feature vector.")
    width=len(rows[0]["x"]) if rows else len(names or [])
    if not 1<=width<=64:raise ValueError("Validation supports 1-64 finite features.")
    feature_names=list(names) if names is not None else ["x"+str(i) for i in range(width)]
    if len(feature_names)!=width or len(set(feature_names))!=width or any(not isinstance(name,str) or not name for name in feature_names):
        raise ValueError("Feature names must uniquely match the vector width.")
    previous=None
    for row in rows:
        if not isinstance(row,dict) or not isinstance(row.get("x"),(list,tuple)) or len(row["x"])!=width or any(not _finite(v) or abs(v)>1e100 for v in row["x"]):
            raise ValueError("Every feature vector must be finite and match the declared width.")
        if not isinstance(row.get("y"),int) or isinstance(row["y"],bool) or row["y"] not in (0,1):raise ValueError("Use integer binary labels.")
        if any(not _finite(row.get(key)) for key in ("feature_at","label_end")) or row["label_end"]<row["feature_at"]:
            raise ValueError("Each observation needs ordered feature and label timestamps.")
        if previous is not None and row["feature_at"]<=previous:raise ValueError("Observations must be strictly chronological.")
        previous=row["feature_at"]
    return feature_names,width


def _point_guard(reference,vector,names):
    """Withhold individual extreme extrapolations even before window PSI moves."""
    violations=[]
    for column,name in enumerate(names):
        ordered=sorted(row[column] for row in reference)
        q1=ordered[int(.25*(len(ordered)-1))];q3=ordered[int(.75*(len(ordered)-1))]
        margin=max(3*(q3-q1),abs(q1)*1e-6,abs(q3)*1e-6,1e-8)
        lower=ordered[0]-margin;upper=ordered[-1]+margin
        if not lower<=vector[column]<=upper:
            violations.append({"feature":name,"value":vector[column],"lower":lower,"upper":upper})
    return {"passed":not violations,"status":"outside_reference" if violations else "within_reference",
            "violations":violations,"method":"training range plus three training interquartile ranges; constant-feature tolerance"}


def evaluate_validation(rows,live_x=None,*,feature_names=None,seed=DEFAULT_SEED,embargo_seconds=900,
                        rolling_train=240,live_window=None,permutation_repeats=3,holdout_min=MIN_HOLDOUT):
    """Evaluate a sealed, bounded model-selection protocol.

    Rows use ``x,y,feature_at,label_end,index``. ``live_window`` must contain only
    recent causal, completed feature vectors supplied by the caller. Historical
    OOS probabilities remain available for economic research even when the
    separate live prediction is withheld. No estimator/scaler is returned.
    """
    names,width=_validate_rows(rows,feature_names)
    if isinstance(seed,bool) or not isinstance(seed,int):raise ValueError("Use an integer reproducibility seed.")
    if not _finite(embargo_seconds) or embargo_seconds<0:raise ValueError("Embargo must be finite and nonnegative.")
    if isinstance(rolling_train,bool) or not isinstance(rolling_train,int) or not 100<=rolling_train<=5000:raise ValueError("Rolling history must contain 100-5,000 observations.")
    if isinstance(permutation_repeats,bool) or not isinstance(permutation_repeats,int) or not 1<=permutation_repeats<=8:raise ValueError("Use 1-8 permutation repeats.")
    if isinstance(holdout_min,bool) or not isinstance(holdout_min,int) or holdout_min<120:raise ValueError("Final holdout must contain at least 120 observations.")
    if live_x is not None and (not isinstance(live_x,(list,tuple)) or len(live_x)!=width or any(not _finite(v) or abs(v)>1e100 for v in live_x)):
        raise ValueError("The current feature vector must match finite training dimensions.")
    result={"version":VERSION,"status":"insufficient_data","seed":seed,"sample_count":len(rows),"feature_names":names,
            "protocol":{"selection_domain":"development_only","holdout_used_for_selection":False,"holdout_refitted":False,
                        "embargo_seconds":embargo_seconds,"rolling_train":rolling_train,"modes":["expanding","rolling"],
                        "candidates":[deepcopy(spec) for spec in CANDIDATES],"calibration_variants":["raw","platt"],
                        "decision_thresholds":{"long":.55,"short":.45},"thresholds_chosen_before_holdout":True,
                        "note":"All candidates reserve the same chronological calibration tail; raw and calibrated variants share the same core-fitted model."},
            "comparison":[],"selected_model":None,"folds":[],"fold_dispersion":{},"holdout":None,
            "permutation_importance":{"features":[],"per_fold":[]},"drift":{"status":"unknown","passed":False},
            "gate":{"passed_historical_gate":False,"live_probability_allowed":False},
            "prediction":{"probability_up":None,"direction":"WITHHELD","withheld_reason":"Insufficient independent observations for nested validation."},
            "oos_predictions":[],"note":NOTE}
    holdout_count=max(holdout_min,len(rows)//4)
    dev_end=len(rows)-holdout_count
    if len(rows)<max(MIN_SAMPLES,holdout_count+180):return result
    # Selection itself is training: no development scoring label may reach the
    # sealed holdout or its embargo, even if labels have variable long horizons.
    holdout_feature_at=rows[dev_end]["feature_at"]
    development=[row for row in rows[:dev_end] if row["label_end"]+embargo_seconds<holdout_feature_at]
    development_count=len(development)
    result["protocol"].update(final_holdout_start_position=dev_end,final_holdout_feature_at=holdout_feature_at,
                              selection_development_count=development_count,
                              selection_boundary_purged_rows=dev_end-development_count,
                              selection_labels_end=max((row["label_end"] for row in development),default=None))
    if development_count<180:
        result["prediction"]["withheld_reason"]="Insufficient development observations after purge/embargo against the sealed holdout."
        return result
    start=development_count//2
    boundaries=[start,start+(development_count-start)//3,start+2*(development_count-start)//3,development_count]
    try:
        for mode in ("expanding","rolling"):
            for first,last in zip(boundaries,boundaries[1:]):
                purged_split(development,first,last,embargo_seconds=embargo_seconds,mode=mode,rolling_train=rolling_train)
        purged_split(rows,dev_end,len(rows),embargo_seconds=embargo_seconds,rolling_train=rolling_train)
    except ValueError as exc:
        result["prediction"]["withheld_reason"]="Insufficient history after chronological purge/embargo: "+str(exc)
        return result
    artifacts={}
    comparisons=[]
    for spec in CANDIDATES:
        folds=[];parts=[]
        for mode in ("expanding","rolling"):
            for first,last in zip(boundaries,boundaries[1:]):
                fold,pipeline,test,train=_evaluate_pipeline(development,first,last,spec,mode,width,embargo_seconds,rolling_train)
                folds.append(fold);parts.append((fold,pipeline,test,train))
        artifacts[spec["id"]]=parts
        for variant in ("raw","platt"):
            available=variant=="raw" or all(fold["calibration"]["status"]=="fitted" for fold in folds)
            summary=_summary(folds,variant)
            by_mode={mode:_summary([fold for fold in folds if fold["mode"]==mode],variant) for mode in ("expanding","rolling")}
            consistent=all(summary_mode["fold_wins"]>=2 for summary_mode in by_mode.values())
            beats=(available and consistent and summary["brier_improvement"]["mean"]>.001 and summary["log_loss_improvement"]["mean"]>.001)
            comparisons.append({"id":spec["id"]+":"+variant,"candidate":spec["id"],"calibration":variant,
                                "available":available,"development_beats_baseline":beats,"summary":summary,"by_mode":by_mode,
                                "folds":[{"mode":fold["mode"],"start":fold["start"],"end":fold["end"],"count":fold["count"],
                                          "metrics":fold["variants"][variant],"baseline_metrics":fold["baseline_metrics"]} for fold in folds]})
    eligible=[comparison for comparison in comparisons if comparison["development_beats_baseline"]]
    ranked=sorted(eligible or [comparison for comparison in comparisons if comparison["available"]],
                  key=lambda value:(value["summary"]["brier"]["mean"],value["summary"]["log_loss"]["mean"],value["id"]))
    chosen=ranked[0]
    # No final-holdout data or labels have been examined by any operation above.
    spec=next(spec for spec in CANDIDATES if spec["id"]==chosen["candidate"])
    variant=chosen["calibration"]
    holdout,pipeline,test,train=_evaluate_pipeline(rows,dev_end,len(rows),spec,"expanding",width,embargo_seconds,rolling_train)
    metrics=holdout["variants"][variant];baseline=holdout["baseline_metrics"]
    historical=(chosen["development_beats_baseline"] and len(test)>=120 and min(holdout["positive_count"],holdout["negative_count"])>=20
                and min(holdout["core_positive_count"],holdout["core_negative_count"])>=30
                and (variant!="platt" or holdout["calibration"]["status"]=="fitted")
                and metrics["brier"]+.002<baseline["brier"] and metrics["log_loss"]+.005<baseline["log_loss"]
                and metrics["balanced_accuracy"] is not None and metrics["balanced_accuracy"]>=.52 and metrics["ece"]<=.10)
    current=[] if live_window is None else list(live_window)
    drift=psi_drift([row["x"] for row in train],current,feature_names=names)
    if live_x is not None:
        drift["current_point"]=_point_guard([row["x"] for row in train],live_x,names)
        if not drift["current_point"]["passed"]:
            drift.update(status="drifted",passed=False,reason="Current feature vector is outside the fixed training extrapolation guard.")
    final_allowed=bool(historical and drift["passed"] and live_x is not None)
    reason=("No candidate consistently beat the training-prior baseline in development folds." if not chosen["development_beats_baseline"] else
            "The sealed model did not pass the final unseen-data evidence/calibration gate." if not historical else
            "Live feature drift is unknown or exceeds the fixed training-reference threshold." if not drift["passed"] else
            "No current completed feature vector was supplied." if live_x is None else "")
    selected_parts=artifacts[spec["id"]]
    selected_folds=[]
    for fold,_,_,_ in selected_parts:
        record=deepcopy(fold);record["metrics"]=record["variants"][variant]
        selected_folds.append(record)
    holdout["metrics"]=metrics
    holdout["selected_calibration"]=variant
    holdout["partition"]="final_holdout"
    # The digest permits reproduction/isolation audits without exposing model
    # coefficients, scaling values or executable estimator objects in JSON.
    fit_fingerprint=hashlib.sha256(json.dumps(pipeline,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    oos=[]
    for row in test:
        probability=_pipeline_predict(pipeline,row["x"],variant)
        oos.append({"index":row.get("index"),"feature_at":row["feature_at"],"label_end":row["label_end"],
                    "label":row["y"],"probability_up":probability,"training_prior_up":holdout["training_prior_up"],
                    "predicted_side":"LONG" if probability>=.55 else "SHORT" if probability<=.45 else "HOLD",
                    "fold":"final_holdout","partition":"final_holdout"})
    result.update(status="evaluated",comparison=comparisons,
                  selected_model={"id":chosen["id"],"candidate":spec["id"],"parameters":deepcopy(spec),
                                  "calibration":variant,"selection_domain":"development_only","selected_before_holdout":True,
                                  "fit_fingerprint":fit_fingerprint,
                                  "development_beats_baseline":chosen["development_beats_baseline"]},
                  folds=selected_folds,fold_dispersion=chosen["summary"],holdout=holdout,drift=drift,
                  permutation_importance=_importance(selected_parts,variant,names,seed,permutation_repeats),
                  gate={"passed_historical_gate":bool(historical),"live_probability_allowed":final_allowed,
                        "minimum_holdout":120,"minimum_class_count":20,"minimum_core_class_count":30,
                        "fitted_calibration_required_when_selected":True,"required_brier_gain":.002,"required_log_loss_gain":.005,
                        "minimum_balanced_accuracy":.52,"maximum_ece":.10,"development_consistency_required":True},
                  prediction={"probability_up":_pipeline_predict(pipeline,live_x,variant) if final_allowed else None,
                              "direction":"WITHHELD","withheld_reason":reason},
                  oos_predictions=oos)
    if final_allowed:result["prediction"]["direction"]="UP" if result["prediction"]["probability_up"]>=.5 else "DOWN"
    return result
