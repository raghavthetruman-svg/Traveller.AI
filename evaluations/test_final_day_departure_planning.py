import unittest

from agents.budget_itinerary_agent_v1 import _final_day_shopping_window


class FinalDayDeparturePlanningTests(unittest.TestCase):
    def test_defaults_to_1600_and_final_researched_hub_without_point_details(self):
        plan = _final_day_shopping_window({}, "Zurich")
        self.assertIsNotNone(plan)
        self.assertEqual(plan["departure_time"], "16:00")
        self.assertEqual(plan["sightseeing_cutoff_time"], "13:00")
        self.assertEqual(plan["departure_city_source"], "default_most_populous_verified_hub")
        self.assertNotIn("departure_point", plan)
        self.assertNotIn("transfer_minutes", plan)
        self.assertNotIn("transfer_start_time", plan)

    def test_honours_explicit_departure_city_and_time(self):
        plan = _final_day_shopping_window({
            "return_departure_city": "Lucerne",
            "return_departure_time": "18:30",
            "return_departure_point": "Lucerne Station",
            "return_departure_point_type": "station",
            "return_departure_transfer_minutes": 20,
        }, "Lucerne")
        self.assertEqual(plan["departure_time"], "18:30")
        self.assertEqual(plan["sightseeing_cutoff_time"], "15:30")
        self.assertEqual(plan["departure_city_source"], "traveller_supplied")

    def test_does_not_silently_override_explicit_mismatched_city(self):
        self.assertIsNone(_final_day_shopping_window({"return_departure_city": "Geneva"}, "Lucerne"))


if __name__ == "__main__":
    unittest.main()
