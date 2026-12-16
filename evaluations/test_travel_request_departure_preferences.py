import unittest

from agents.travel_request_agent_v1 import (
    normalise_trip_details,
    assess_request_completeness,
)


class DeparturePreferenceTests(unittest.TestCase):
    def _normalise(self, details):
        return normalise_trip_details({"trip_details": details})

    def test_preserves_explicit_departure_time_and_flexibility(self):
        details = self._normalise({
            "duration_days": 8,
            "start_date": "2027-09-10",
            "end_date": "2027-09-17",
            "departure_time": "08:00",
            "departure_time_flexibility_minutes": 60,
        })
        self.assertEqual(details["departure_time"], "08:00")
        self.assertEqual(details["departure_time_flexibility_minutes"], 60)
        self.assertEqual(details["departure_validation_warnings"], [])

    def test_keeps_departure_time_without_flexibility(self):
        details = self._normalise({"departure_time": "08:00"})
        self.assertEqual(details["departure_time"], "08:00")
        self.assertIsNone(details["departure_time_flexibility_minutes"])

    def test_rejects_invalid_time_format_and_requests_clarification(self):
        details = self._normalise({
            "departure_time": "8 AM",
            "departure_time_flexibility_minutes": 60,
        })
        self.assertIsNone(details["departure_time"])
        self.assertIsNone(details["departure_time_flexibility_minutes"])
        completeness = assess_request_completeness(details)
        self.assertEqual(completeness["request_completeness"], "needs_clarification")

    def test_rejects_flexibility_outside_supported_range(self):
        details = self._normalise({
            "departure_time": "08:00",
            "departure_time_flexibility_minutes": 181,
        })
        self.assertEqual(details["departure_time"], "08:00")
        self.assertIsNone(details["departure_time_flexibility_minutes"])
        self.assertEqual(
            assess_request_completeness(details)["request_completeness"],
            "needs_clarification",
        )

    def test_missing_departure_preference_remains_none(self):
        details = self._normalise({})
        self.assertIsNone(details["departure_time"])
        self.assertIsNone(details["departure_time_flexibility_minutes"])
        self.assertEqual(details["departure_validation_warnings"], [])


if __name__ == "__main__":
    unittest.main()
