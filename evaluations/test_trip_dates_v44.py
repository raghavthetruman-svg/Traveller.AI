import unittest
from datetime import date
from ui.trip_dates import calculate_trip_duration


class TripDateDurationV44Tests(unittest.TestCase):
    def test_inclusive_duration_is_derived_from_both_dates(self):
        self.assertEqual(calculate_trip_duration(date(2027, 9, 10), date(2027, 9, 19)), 10)

    def test_same_day_trip_is_one_calendar_day(self):
        self.assertEqual(calculate_trip_duration(date(2027, 9, 10), date(2027, 9, 10)), 1)

    def test_reversed_dates_are_invalid(self):
        self.assertIsNone(calculate_trip_duration(date(2027, 9, 19), date(2027, 9, 10)))

    def test_missing_start_or_end_date_does_not_override_manual_duration(self):
        self.assertIsNone(calculate_trip_duration(date(2027, 9, 10), None))
        self.assertIsNone(calculate_trip_duration(None, date(2027, 9, 19)))
        self.assertIsNone(calculate_trip_duration(None, None))


if __name__ == "__main__":
    unittest.main()
