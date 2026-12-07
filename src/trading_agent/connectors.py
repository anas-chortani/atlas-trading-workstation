"""Manual economic-calendar helpers. No broker or terminal integration."""
from __future__ import annotations
from datetime import datetime, timezone
import math
import re
import time
from typing import Any, Iterable
_CURRENCIES = frozenset({"USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CHF", "CAD"})


def _number(value: Any, label: str, *, minimum: float | None = None) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a finite number.") from exc
    if not math.isfinite(number) or (minimum is not None and number < minimum):
        raise ValueError(f"{label} is outside its valid range.")
    return number


def validate_calendar_event(event: dict) -> dict:
    """Normalize one user-supplied event; this does not assert feed coverage."""
    if not isinstance(event, dict):
        raise ValueError("Each calendar event must be an object.")
    title = str(event.get("title", "")).strip()
    if not title or len(title) > 200:
        raise ValueError("Event title is required and limited to 200 characters.")
    raw = event.get("scheduled_at", event.get("timestamp"))
    if not isinstance(raw, str):
        raise ValueError("scheduled_at must be an ISO timestamp with an explicit UTC offset.")
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("scheduled_at must be a valid ISO timestamp.") from exc
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("scheduled_at must include an explicit UTC offset.")
    values = event.get("currencies", [])
    if isinstance(values, str):
        values = re.split(r"[\s,]+", values)
    if not isinstance(values, list) or not values:
        raise ValueError("List at least one affected currency.")
    currencies = sorted(set(str(x).upper().strip() for x in values))
    if any(currency not in _CURRENCIES for currency in currencies):
        raise ValueError("Calendar currency must be USD, EUR, GBP, JPY, AUD, NZD, CHF or CAD.")
    impact = str(event.get("impact", "HIGH")).upper()
    if impact not in {"HIGH", "MEDIUM", "LOW"}:
        raise ValueError("Event impact must be HIGH, MEDIUM or LOW.")
    before = _number(event.get("minutes_before", 30), "minutes_before", minimum=0)
    after = _number(event.get("minutes_after", 30), "minutes_after", minimum=0)
    if before > 1440 or after > 1440:
        raise ValueError("Blackout windows cannot exceed 24 hours per side.")
    try:
        stamp = int(dt.timestamp())
    except (ValueError, OverflowError, OSError) as exc:
        raise ValueError("scheduled_at is outside the supported timestamp range.") from exc
    return {"title": title, "scheduled_at": dt.astimezone(timezone.utc).isoformat(),
            "timestamp": stamp, "currencies": currencies, "impact": impact,
            "minutes_before": before, "minutes_after": after,
            "source": str(event.get("source", "Manual input"))[:300]}


def event_status(events: Iterable[dict], timestamp: int | float | None = None) -> dict:
    """List manually entered blackouts and future events without inventing coverage."""
    now = time.time() if timestamp is None else _number(timestamp, "timestamp", minimum=0)
    normalized = []
    for event in events:
        normalized.append(validate_calendar_event(event))
    normalized.sort(key=lambda x: x["timestamp"])
    blackouts = [e for e in normalized if e["impact"] == "HIGH" and
                 e["timestamp"] - e["minutes_before"] * 60 <= now <= e["timestamp"] + e["minutes_after"] * 60]
    return {"coverage": "manual" if normalized else "unknown", "blackouts": blackouts,
            "blocked_currencies": sorted({c for e in blackouts for c in e["currencies"]}),
            "upcoming": [e for e in normalized if e["timestamp"] >= now][:30],
            "events": normalized,
            "warning": "Scheduled calendar inputs are manual and incomplete. Published official catalyst feeds are tracked separately and are not a complete future-event calendar."}
