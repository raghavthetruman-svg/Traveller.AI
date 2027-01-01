import unittest

from agents.travel_request_agent_v1 import normalise_trip_details
from agents.budget_itinerary_agent_v1 import (
    _final_day_shopping_window,
    _is_final_day_shopping_or_cafe,
    validate_itinerary,
)
from agents.travel_research_agent_v1 import (
    _place_feature_profile,
    _place_selection_category,
)


class FinalDayDepartureTests(unittest.TestCase):
    def setUp(self):
        self.trip_details = {
            "duration_days": 2,
            "departure_time": "09:15",  # Inter-city preference; must remain separate.
            "departure_time_flexibility_minutes": 30,
            "return_departure_city": "Zurich",
            "return_departure_time": "18:30",
            "return_departure_point": "Zurich Airport",
            "return_departure_point_type": "airport",
            "return_departure_transfer_minutes": 45,
            "budget": {},
            "travellers": {},
            "preferences": {},
        }

    def test_request_normalisation_keeps_intercity_and_return_times_separate(self):
        result = normalise_trip_details({"trip_details": self.trip_details})
        self.assertEqual(result["departure_time"], "09:15")
        self.assertEqual(result["return_departure_time"], "18:30")
        self.assertEqual(result["return_departure_city"], "Zurich")
        self.assertEqual(result["return_departure_transfer_minutes"], 45)
        self.assertEqual(result["departure_validation_warnings"], [])

    def test_omitted_return_time_defaults_to_1600_and_is_marked_assumed(self):
        details = dict(self.trip_details)
        details.pop("return_departure_time")
        result = normalise_trip_details({"trip_details": details})
        self.assertEqual(result["return_departure_time"], "16:00")
        self.assertEqual(result["return_departure_time_source"], "default_assumption")

    def test_explicit_return_time_is_preserved(self):
        result = normalise_trip_details({"trip_details": self.trip_details})
        self.assertEqual(result["return_departure_time"], "18:30")
        self.assertEqual(result["return_departure_time_source"], "traveller_supplied")

    def test_default_time_allows_final_day_sightseeing_without_transfer_details(self):
        details = dict(self.trip_details)
        details.pop("return_departure_time")
        details["return_departure_point"] = None
        details["return_departure_transfer_minutes"] = None
        normalised = normalise_trip_details({"trip_details": details})
        self.assertEqual(normalised["return_departure_time"], "16:00")
        window = _final_day_shopping_window(normalised, "Zurich")
        self.assertEqual(window["sightseeing_cutoff_time"], "13:00")

    def test_default_time_can_be_used_when_other_departure_details_are_complete(self):
        details = dict(self.trip_details)
        details.pop("return_departure_time")
        normalised = normalise_trip_details({"trip_details": details})
        window = _final_day_shopping_window(normalised, "Zurich")
        self.assertIsNotNone(window)
        self.assertEqual(window["departure_time"], "16:00")
        self.assertEqual(window["departure_time_source"], "default_assumption")

    def test_missing_transfer_duration_does_not_block_final_day_sightseeing(self):
        details = dict(self.trip_details)
        details["return_departure_transfer_minutes"] = None
        window = _final_day_shopping_window(details, "Zurich")
        self.assertEqual(window["sightseeing_cutoff_time"], "15:30")

    def test_departure_city_must_match_final_researched_city(self):
        self.assertIsNone(_final_day_shopping_window(self.trip_details, "Lucerne"))

    def test_sightseeing_cutoff_is_three_hours_before_explicit_departure(self):
        window = _final_day_shopping_window(self.trip_details, "Zurich")
        self.assertEqual(window["sightseeing_cutoff_time"], "15:30")
        self.assertNotIn("transfer_start_time", window)
        self.assertNotIn("transfer_minutes", window)
        self.assertEqual(window["available_minutes"], 240)

    def test_default_1600_departure_creates_1300_cutoff(self):
        details = dict(self.trip_details)
        details.pop("return_departure_time")
        window = _final_day_shopping_window(details, "Zurich")
        self.assertEqual(window["departure_time"], "16:00")
        self.assertEqual(window["sightseeing_cutoff_time"], "13:00")
        self.assertEqual(window["available_minutes"], 240)

    def test_station_departure_also_uses_three_hour_cutoff(self):
        details = dict(self.trip_details, return_departure_time="14:30",
                       return_departure_point="Zurich HB", return_departure_point_type="station")
        window = _final_day_shopping_window(details, "Zurich")
        self.assertEqual(window["sightseeing_cutoff_time"], "11:30")

    def test_early_departure_does_not_leave_a_useful_shopping_window(self):
        details = dict(self.trip_details, return_departure_time="10:00")
        self.assertIsNone(_final_day_shopping_window(details, "Zurich"))

    def test_only_researched_shopping_and_food_venues_qualify(self):
        self.assertTrue(_is_final_day_shopping_or_cafe({"tags": {"shop": "mall"}}))
        self.assertTrue(_is_final_day_shopping_or_cafe({"tags": {"amenity": "cafe"}}))
        self.assertTrue(_is_final_day_shopping_or_cafe({"tags": {"amenity": "restaurant"}}))
        self.assertFalse(_is_final_day_shopping_or_cafe({"tags": {"tourism": "museum"}}))

    def test_research_agent_assigns_distinct_shopping_and_food_categories(self):
        shopping = {"tags": {"shop": "mall"}}
        cafe = {"tags": {"amenity": "cafe"}}
        self.assertEqual(_place_feature_profile(shopping)["label"], "Shopping destination")
        self.assertEqual(_place_selection_category(shopping), "shopping")
        self.assertEqual(_place_feature_profile(cafe)["label"], "Cafe or restaurant")
        self.assertEqual(_place_selection_category(cafe), "food")

    def test_final_day_keeps_only_researched_shopping_and_cafe_within_window(self):
        places = [
            {"name": "Museum", "research_destination": "Zurich", "tags": {"tourism": "museum"}},
            {"name": "Mall", "research_destination": "Zurich", "tags": {"shop": "mall"}},
            {"name": "Cafe", "research_destination": "Zurich", "tags": {"amenity": "cafe"}},
        ]
        itinerary = {
            "days": [
                {"day": 1, "destination": "Zurich", "activities": [{"place_name": "Museum"}]},
                {"day": 2, "destination": "Zurich", "activities": [
                    {"place_name": "Mall", "planned_duration_minutes": 90,
                     "start_time": "09:00", "end_time": "10:30"},
                    {"place_name": "Cafe", "planned_duration_minutes": 45,
                     "start_time": "10:45", "end_time": "11:30"},
                ]},
            ]
        }
        result = validate_itinerary(
            itinerary, 2, places, trip_details=self.trip_details
        )
        self.assertEqual(
            [item["place_name"] for item in result["days"][1]["activities"]],
            ["Mall", "Cafe"],
        )

    def test_final_day_is_cleared_when_departure_details_are_missing(self):
        places = [
            {"name": "Mall", "research_destination": "Zurich", "tags": {"shop": "mall"}},
        ]
        itinerary = {
            "days": [
                {"day": 1, "destination": "Zurich", "activities": []},
                {"day": 2, "destination": "Zurich", "activities": [
                    {"place_name": "Mall", "planned_duration_minutes": 90}
                ]},
            ]
        }
        result = validate_itinerary(itinerary, 2, places, trip_details={})
        self.assertEqual(result["days"][1]["activities"], [])

    def test_final_day_activity_ending_after_cutoff_is_removed(self):
        places = [{"name": "Mall", "research_destination": "Zurich", "tags": {"shop": "mall"}}]
        itinerary = {"days": [
            {"day": 1, "destination": "Zurich", "activities": []},
            {"day": 2, "destination": "Zurich", "activities": [
                {"place_name": "Mall", "planned_duration_minutes": 90,
                 "start_time": "12:30", "end_time": "13:30"}
            ]}
        ]}
        result = validate_itinerary(itinerary, 2, places, trip_details={**self.trip_details, "return_departure_time": None})
        self.assertEqual(result["days"][1]["activities"], [])

    def test_final_day_activity_before_cutoff_is_retained_and_cutoff_is_exposed(self):
        places = [{"name": "Mall", "research_destination": "Zurich", "tags": {"shop": "mall"}}]
        details = dict(self.trip_details)
        details.pop("return_departure_time")
        itinerary = {"days": [
            {"day": 1, "destination": "Zurich", "activities": []},
            {"day": 2, "destination": "Zurich", "activities": [
                {"place_name": "Mall", "planned_duration_minutes": 90,
                 "start_time": "10:00", "end_time": "11:30"}
            ]}
        ]}
        result = validate_itinerary(itinerary, 2, places, trip_details=details)
        self.assertEqual(len(result["days"][1]["activities"]), 1)
        self.assertEqual(result["days"][1]["final_day_departure_plan"]["sightseeing_cutoff_time"], "13:00")

    def test_three_substantial_attractions_can_be_kept_on_a_normal_day(self):
        places = [
            {"name": name, "research_destination": "Zurich", "tags": {"tourism": "museum"}}
            for name in ("Museum A", "Museum B", "Museum C")
        ]
        itinerary = {"days": [
            {"day": 1, "destination": "Zurich", "activities": [
                {"place_name": name, "planned_duration_minutes": 60,
                 "start_time": start, "end_time": end}
                for name, start, end in (("Museum A", "09:00", "10:00"),
                                         ("Museum B", "11:00", "12:00"),
                                         ("Museum C", "13:00", "14:00"))
            ]},
            # A separate final day keeps this test focused on an ordinary
            # sightseeing day rather than the departure-day safety rules.
            {"day": 2, "destination": "Zurich", "activities": []}
        ]}
        result = validate_itinerary(itinerary, 2, places, trip_details={})
        self.assertEqual(len(result["days"][0]["activities"]), 3)


if __name__ == "__main__":
    unittest.main()
