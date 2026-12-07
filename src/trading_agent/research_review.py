"""Three-second live risk review around an immutable price-only ML report.

The directional model has no historically timestamped news features. New RSS
headlines therefore cannot change its coefficients, validation metrics, score or
direction. They can withhold a live forecast and require another review. This
module performs no fitting, network request, persistence or trading action.
"""
from copy import deepcopy
from datetime import datetime
import hashlib
import math

from .timeframes import normalize_timeframe, timeframe_seconds


INTERVAL_SECONDS = 3
TRAINING_NOTE = ("Automatic review checks the latest available market and catalyst context every three seconds. "
                 "It does not retrain the model every three seconds. Headlines are a risk overlay, not trained "
                 "or backtested features of this price-only model; no headline-derived direction or probability is invented.")


def _finite(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _time(value):
    if _finite(value):
        return float(value) if value > 0 else None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.timestamp() if parsed.tzinfo is not None and parsed.timestamp() > 0 else None
        except (ValueError, OverflowError, OSError):
            pass
    return None


def _source_family(value):
    value = str(value or "").lower().strip()
    if any(term in value for term in ("synthetic", "practice", "sample", "demo")):
        return "practice"
    if any(term in value for term in ("csv", "imported", "import", "archive", "saved market")):
        return "history"
    if "twelve data" in value or "independent forex feed" in value or value in ("live", "provider") or "stock daily history: provider" in value:
        return "provider"
    return "unknown"


def _is_material(item):
    if isinstance(item.get("material"), bool):
        return item["material"]
    return item.get("material_risk") in (True, "potential") or item.get("category") in ("monetary_policy", "economic_release")


def _catalysts(context, now, as_of, computed_at):
    context = deepcopy(context) if isinstance(context, dict) else {}
    raw = context.get("items") or []
    raw = raw if isinstance(raw, (list, tuple)) else []
    retained, excluded, novel, backfilled, seen = [], [], [], [], set()
    for item in raw[:500]:
        if not isinstance(item, dict):
            continue
        published, observed = _time(item.get("published_at")), _time(item.get("first_seen_at"))
        identifier = str(item.get("id") or hashlib.sha256(str((item.get("source_id"), item.get("url"), published)).encode()).hexdigest()[:24])
        if identifier in seen:
            continue
        seen.add(identifier)
        if (item.get("date_status") in ("future", "missing", "invalid") or published is None or observed is None
                or published > now or observed > now):
            excluded.append({"id": identifier, "reason": "Publication or first-observation time is missing, invalid or in the future."})
            continue
        record = deepcopy(item)
        record.update(id=identifier, published_at=published, first_seen_at=observed)
        retained.append(record)
        if as_of is not None:
            if published > as_of and _is_material(record):
                # Re-running on identical pre-event candles changes computed_at
                # but does not make that candle include the later publication.
                novel.append(identifier)
            elif computed_at is not None and observed > computed_at:
                backfilled.append(identifier)
    retained.sort(key=lambda item: (item["published_at"], item["id"]), reverse=True)
    raw_risk = context.get("event_risk")
    window = 15
    if isinstance(raw_risk, dict):
        proposed = raw_risk.get("window_minutes", 15)
        if _finite(proposed) and 1 <= proposed <= 120:
            window = proposed
        requested = raw_risk.get("requires_review") is True
        identifiers = raw_risk.get("items")
        identifiers = set(str(value) for value in identifiers) if isinstance(identifiers, (list, tuple)) else set()
    else:
        requested = raw_risk in ("recent_publication", "recent_material")
        identifiers = set()
    recent_material = [item["id"] for item in retained if _is_material(item) and 0 <= now-item["published_at"] <= window*60
                       and (not identifiers or item["id"] in identifiers)]
    risk = bool(requested and recent_material)
    # Returned context contains only causally available items. Future or
    # dateless publications are never smuggled through the raw recent_items list.
    context["items"] = retained[:50]
    context["recent_items"] = [item for item in retained if now-item["published_at"] <= 86400][:50]
    context["excluded_count"] = len(excluded)
    context["reviewed_at"] = int(now)
    context["coverage_complete"] = False
    context["event_risk"] = {"level": "recent_material" if risk else "unknown" if context.get("status") != "fresh" else "context_only",
                             "requires_review": risk, "window_minutes": window, "items": recent_material if risk else [],
                             "note": "Potential release risk only; a headline does not establish a market direction or surprise magnitude."}
    return context, novel, backfilled, excluded, risk


def build_live_review(symbol, report, candles, timeframe, source, catalyst_context, now, halted=False, quote_context=None):
    """Build a separate, current review without modifying the saved model report.

    ``quote_context`` is LiveWorkspace.context()[symbol] for FX/gold. For daily
    stocks it may be absent, in which case the review is explicitly historical.
    Newly observed pre-as-of articles are backfill, never a newly timed catalyst.
    """
    if not _finite(now) or now <= 0:
        raise ValueError("Review time must be a positive finite Unix timestamp.")
    timeframe = normalize_timeframe(timeframe)
    seconds = timeframe_seconds(timeframe)
    report = deepcopy(report) if isinstance(report, dict) else {}
    provenance = report.get("provenance") or {}
    provenance = provenance if isinstance(provenance, dict) else {}
    original = report.get("prediction") or {}
    original = original if isinstance(original, dict) else {}
    as_of = _time(original.get("as_of")) or _time(provenance.get("last_bar_close"))
    computed_at = _time(provenance.get("computed_at")) or _time(report.get("last_requested_at"))
    catalysts, novel, backfilled, excluded, release_risk = _catalysts(catalyst_context, now, as_of, computed_at)
    reasons, stale_reasons = [], []
    completed = []
    valid_input = isinstance(candles, (list, tuple)) and len(candles) <= 30000
    if valid_input:
        previous = None
        for bar in candles:
            timestamp, close = getattr(bar, "timestamp", None), getattr(bar, "close", None)
            if not _finite(timestamp) or timestamp <= 0 or timestamp % seconds or not _finite(close) or close <= 0 or previous is not None and timestamp <= previous:
                valid_input = False
                break
            previous = timestamp
            if timestamp+seconds <= now:
                completed.append(bar)
    last_close = completed[-1].timestamp+seconds if completed and valid_input else None
    price = completed[-1].close if completed and valid_input else None
    if last_close is None or now-last_close > 2*seconds:
        stale_reasons.append("The current completed-candle snapshot is missing or stale.")
    if report:
        if report.get("symbol") not in (None, "", symbol):
            reasons.append("The saved model belongs to another market.")
        if report.get("timeframe", provenance.get("timeframe")) != timeframe:
            reasons.append("The saved model belongs to another timeframe; rerun research for this chart.")
        if as_of is None or as_of > now or computed_at is None or computed_at > now:
            stale_reasons.append("The saved model's observation or computation time is unavailable or in the future.")
        elif now-as_of > 2*seconds:
            stale_reasons.append("The saved forecast's completed candle is stale.")
        if last_close is not None and as_of is not None and last_close != as_of:
            reasons.append("A different completed-candle snapshot is now available. The saved forecast has not been recomputed on it.")
        if _source_family(source) != _source_family(provenance.get("source")):
            reasons.append("The market-data source changed after the saved model report.")
    if _source_family(source) != "provider":
        reasons.append("Practice, imported or unidentified history cannot be presented as a fresh live forecast.")
    context_status = catalysts.get("status", "pending")
    if context_status != "fresh":
        stale_reasons.append("Relevant catalyst feeds are unavailable, stale, incomplete or still being checked; current event coverage is unverified.")
    if release_risk:
        reasons.append("A recent potentially material official publication is inside the catalyst review window.")
    if novel:
        reasons.append("A material publication is newer than this forecast candle. Re-running on the same pre-event bars does not incorporate that event into the price-only model.")
    quote_age, receipt_age = None, None
    if isinstance(quote_context, dict):
        quote = quote_context.get("quote") or (quote_context if "price" in quote_context else {})
        if not isinstance(quote, dict):
            quote = {}
        qtime, qprice = _time(quote.get("timestamp")), quote.get("price")
        maximum = quote_context.get("max_quote_age_seconds", 360)
        maximum = maximum if _finite(maximum) and 1 <= maximum <= 3600 else 360
        quote_age = now-qtime if qtime is not None else None
        if qtime is None or quote_age < 0 or quote_age > maximum or not _finite(qprice) or qprice <= 0:
            stale_reasons.append("The live quote is missing, stale, invalid or ahead of the clock.")
        else:
            price = qprice
        if quote.get("timestamp_kind") == "provider_tick":
            receipt = _time(quote.get("received_at"))
            receipt_age = now-receipt if receipt is not None else None
            limit = quote_context.get("max_stream_receipt_age_seconds", 10)
            limit = limit if _finite(limit) and 1 <= limit <= 60 else 10
            if receipt_age is None or not 0 <= receipt_age <= limit:
                stale_reasons.append("No sufficiently recent stream message has arrived.")
        if quote_context.get("feed_error") or quote_context.get("blockers") or quote_context.get("market_open") is False or quote_context.get("source") not in (None, "live"):
            stale_reasons.append("The live market context is blocked, closed or unreliable.")
        halted = halted or quote_context.get("halted") is True
    else:
        reasons.append("No current live quote context is available; daily/history analysis remains research rather than a live forecast.")
    if halted:
        reasons.append("Automatic market analysis is paused.")
    all_reasons = list(dict.fromkeys(stale_reasons+reasons))
    prediction = deepcopy(original) or {"direction": "WITHHELD", "probability_up": None, "withheld_reason": "Run a validated model study first."}
    if "as_of" in prediction:
        prediction["as_of"] = as_of
    numeric = prediction.get("probability_up")
    if numeric is not None and (not _finite(numeric) or not 0 <= numeric <= 1):
        all_reasons.append("The saved numerical prediction is invalid.")
    if not report or all_reasons:
        prediction.update(direction="WITHHELD", probability_up=None,
                          withheld_reason=" ".join(all_reasons) if all_reasons else "Run a validated model study first.")
    status = "not_run" if not report else "paused" if halted else "stale" if stale_reasons else "review_required" if all_reasons else "current"
    return {"symbol": str(symbol), "timeframe": timeframe, "checked_at": int(now), "interval_seconds": INTERVAL_SECONDS,
            "status": status, "model_status": report.get("status", "not_run"),
            "validation_status": report.get("validation_status", "not_run"), "prediction": prediction,
            "catalyst_revision": catalysts.get("revision"), "catalysts": catalysts,
            "market_input": {"source": str(source), "last_bar_close": last_close, "current_price": price,
                             "age_seconds": now-last_close if last_close is not None else None,
                             "quote_age_seconds": quote_age, "receipt_age_seconds": receipt_age,
                             "fresh": not stale_reasons},
            "new_material_items": novel,
            "newly_observed_material_items": [item["id"] for item in catalysts["items"] if item["id"] in novel
                                               and computed_at is not None and item["first_seen_at"] > computed_at],
            "backfilled_items": backfilled, "excluded_items": excluded,
            "reasons": all_reasons, "training_note": TRAINING_NOTE,
            "notes": ["A repeated review with unchanged inputs is not new training, a new publication, or improved validation.",
                      "Catalyst coverage is limited to the configured sources; no recent item does not mean no market-moving event exists.",
                      "Newly observed older articles remain backfill and retain their original publication times."],
            "provenance": {"report_fingerprint": provenance.get("fingerprint"), "report_as_of": as_of,
                           "report_computed_at": computed_at,
                           "historical_probability_up": original.get("probability_up") if _finite(original.get("probability_up")) and 0 <= original["probability_up"] <= 1 else None,
                           "historical_direction": original.get("direction"), "model_version": report.get("model_version"),
                           "news_in_training_features": False, "training_performed": False},
            "execution_enabled": False}
