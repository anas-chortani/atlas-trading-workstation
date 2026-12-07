from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from trading_agent.connectors import validate_calendar_event, event_status


class CalendarTests(unittest.TestCase):
    def event(self, **updates):
        event = dict(title="CPI release", scheduled_at="2026-11-05T13:30:00+00:00",
                     currencies=["USD"], impact="HIGH", minutes_before=30, minutes_after=15)
        event.update(updates)
        return event

    def test_calendar_requires_explicit_timezone(self):
        with self.assertRaisesRegex(ValueError, "offset"):
            validate_calendar_event(self.event(scheduled_at="2026-11-05T13:30:00"))

    def test_calendar_normalizes_utc(self):
        value = validate_calendar_event(self.event(scheduled_at="2026-11-05T14:30:00+01:00"))
        self.assertEqual(value["scheduled_at"], "2026-11-05T13:30:00+00:00")

    def test_blackout_has_bounded_time_and_manual_coverage(self):
        event = self.event()
        at = validate_calendar_event(event)["timestamp"]
        status = event_status([event], at - 60)
        self.assertEqual(status["blocked_currencies"], ["USD"])
        self.assertEqual(status["coverage"], "manual")
        self.assertEqual(event_status([event], at + 16 * 60)["blocked_currencies"], [])
        self.assertEqual(event_status([], at)["coverage"], "unknown")

    def test_malformed_event_inputs_rejected(self):
        for updates in ({"currencies": ["ZZZ"]}, {"minutes_before": float("nan")},
                        {"minutes_before": 1441}, {"impact": "certain"}, {"title": ""}):
            with self.assertRaises(ValueError):
                validate_calendar_event(self.event(**updates))

if __name__ == "__main__":
    unittest.main()
