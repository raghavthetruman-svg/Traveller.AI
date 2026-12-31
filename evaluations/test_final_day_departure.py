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

    def test_default_time_does_not_replace_missing_departure_point_or_transfer(self):
        details = dict(self.trip_details)
        details.pop("return_departure_time")
        details["return_departure_point"] = None
        details["return_departure_transfer_minutes"] = None
        normalised = normalise_trip_details({"trip_details": details})
        self.assertEqual(normalised["return_departure_time"], "16:00")
        self.assertIsNone(_final_day_shopping_window(normalised, "Zurich"))

    def test_default_time_can_be_used_when_other_departure_details_are_complete(self):
        details = dict(self.trip_details)
        details.pop("return_departure_time")
        normalised = normalise_trip_details({"trip_details": details})
        window = _final_day_shopping_window(normalised, "Zurich")
        self.assertIsNotNone(window)
        self.assertEqual(window["departure_time"], "16:00")
        self.assertEqual(window["departure_time_source"], "default_assumption")

    def test_incomplete_departure_details_do_not_enable_final_day_shopping(self):
        details = dict(self.trip_details)
        details["return_departure_transfer_minutes"] = None
        self.assertIsNone(_final_day_shopping_window(details, "Zurich"))

    def test_departure_city_must_match_final_researched_city(self):
        self.assertIsNone(_final_day_shopping_window(self.trip_details, "Lucerne"))

    def test_airport_buffer_is_reserved_and_window_is_capped(self):
        window = _final_day_shopping_window(self.trip_details, "Zurich")
        self.assertEqual(window["checkin_buffer_minutes"], 180)
        self.assertEqual(window["available_minutes"], 240)

    def test_early_departure_does_not_leave_a_useful_shopping_window(self):
        details = dict(self.trip_details, return_departure_time="13:00")
        self.assertIsNone(_final_day_shopping_window(details, "Zurich"))

    def test_station_uses_station_buffer(self):
        details = dict(
            self.trip_details,
            return_departure_time="14:30",
            return_departure_point="Zurich HB",
            return_departure_point_type="station",
        )
        window = _final_day_shopping_window(details, "Zurich")
        self.assertIsNotNone(window)
        self.assertEqual(window["checkin_buffer_minutes"], 60)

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
                    {"place_name": "Mall", "planned_duration_minutes": 90},
                    {"place_name": "Cafe", "planned_duration_minutes": 45},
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


if __name__ == "__main__":
    unittest.main()
