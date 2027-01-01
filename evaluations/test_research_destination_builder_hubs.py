"""Offline regression tests for geographically diverse MVP research hubs."""
import sys
import types
import unittest
from unittest.mock import patch

from tools.research_destination_builder import (
    HUB_CANDIDATE_POOL_SIZE, MIN_HUB_SEPARATION_KM,
    _distance_km, _select_diverse_hubs, build_research_destinations,
    select_default_departure_hub,
)


class HubSelectionTests(unittest.TestCase):
    def setUp(self):
        # Illustrative coordinates used only for deterministic unit tests.
        self.a = {"name": "Hub A", "geoname_id": 1, "population": 200000,
                  "latitude": 15.40, "longitude": 73.80, "country_code": "IN"}
        self.b = {"name": "Hub B", "geoname_id": 2, "population": 180000,
                  "latitude": 15.42, "longitude": 73.81, "country_code": "IN"}
        self.c = {"name": "Hub C", "geoname_id": 3, "population": 90000,
                  "latitude": 15.10, "longitude": 74.00, "country_code": "IN"}

    def test_distance_is_symmetric_and_positive(self):
        self.assertGreater(_distance_km(self.a, self.c), 25)
        self.assertAlmostEqual(_distance_km(self.a, self.c), _distance_km(self.c, self.a))

    def test_second_hub_is_geographically_complementary(self):
        selected = _select_diverse_hubs([self.a, self.b, self.c])
        self.assertEqual([x["name"] for x in selected], ["Hub A", "Hub C"])
        self.assertGreaterEqual(_distance_km(selected[0], selected[1]), MIN_HUB_SEPARATION_KM)

    def test_one_hub_when_no_candidate_meets_separation(self):
        selected = _select_diverse_hubs([self.a, self.b])
        self.assertEqual([x["name"] for x in selected], ["Hub A"])

    def test_invalid_coordinates_are_excluded(self):
        invalid = {"name": "Bad", "geoname_id": 4, "population": 999999,
                   "latitude": None, "longitude": 73}
        self.assertEqual(_select_diverse_hubs([invalid, self.a]), [self.a])

    def test_existing_city_is_separation_anchor(self):
        selected = _select_diverse_hubs([self.b, self.c], [self.a], slots=1)
        self.assertEqual([x["name"] for x in selected], ["Hub C"])

    def test_region_builder_requests_pool_and_selects_diverse_hubs(self):
        resolver = types.ModuleType("tools.destination_resolver")
        calls = {}
        def search_region_hubs(admin1, country, limit, min_population):
            calls.update(limit=limit, admin1=admin1, country=country)
            return [self.a, self.b, self.c]
        resolver.search_region_hubs = search_region_hubs
        request = {"verified_regions": [{"status": "identified", "requested_name": "Test Region",
            "matches": [{"country_code": "IN", "admin1_code": "IN.33", "name": "Test Region",
                         "country_name": "India"}]}]}
        with patch.dict(sys.modules, {"tools.destination_resolver": resolver}):
            destinations, skipped = build_research_destinations(request)
        self.assertEqual(calls["limit"], HUB_CANDIDATE_POOL_SIZE)
        self.assertEqual([x["name"] for x in destinations], ["Hub A", "Hub C"])
        self.assertEqual(len(destinations), 2)
        self.assertEqual(skipped, [])

    def test_explicit_city_is_preserved_and_nearby_hub_skipped(self):
        resolver = types.ModuleType("tools.destination_resolver")
        resolver.search_region_hubs = lambda *args, **kwargs: [self.b, self.c]
        request = {
            "verified_cities": [{"status": "identified", "requested_name": "Hub A",
                "matches": [{**self.a, "country_name": "India"}]}],
            "verified_regions": [{"status": "identified", "requested_name": "Test Region",
                "matches": [{"country_code": "IN", "admin1_code": "IN.33", "name": "Test Region",
                             "country_name": "India"}]}],
        }
        with patch.dict(sys.modules, {"tools.destination_resolver": resolver}):
            destinations, _ = build_research_destinations(request)
        self.assertEqual([x["name"] for x in destinations], ["Hub A", "Hub C"])
        self.assertEqual(destinations[0]["destination_scope"], "city")

    def test_more_than_two_explicit_cities_still_raises(self):
        cities = [{"status": "identified", "requested_name": f"City {i}",
                   "matches": [{"name": f"City {i}", "geoname_id": i + 10,
                                "country_code": "IN", "latitude": 10 + i,
                                "longitude": 70, "country_name": "India"}]}
                  for i in range(3)]
        with self.assertRaisesRegex(RuntimeError, "maximum of two"):
            build_research_destinations({"verified_cities": cities})

    def test_default_departure_hub_is_most_populous_verified_research_hub(self):
        destinations = [
            {"name": "Regional Hub", "population": 90000},
            {"name": "Main Hub", "population": 200000},
        ]
        self.assertEqual(select_default_departure_hub(destinations), "Main Hub")

    def test_default_departure_hub_uses_first_hub_when_population_ties(self):
        destinations = [
            {"name": "First Hub", "population": 100000},
            {"name": "Second Hub", "population": 100000},
        ]
        self.assertEqual(select_default_departure_hub(destinations), "First Hub")

    def test_default_departure_hub_returns_none_without_verified_hubs(self):
        self.assertIsNone(select_default_departure_hub([]))

    def test_country_hub_records_preserve_population_for_departure_selection(self):
        resolver = types.ModuleType("tools.destination_resolver")
        resolver.search_country_hubs = lambda *args, **kwargs: [self.a, self.c]
        request = {"verified_countries": [{"status": "identified", "country_name": "India",
            "matches": [{"country_code": "IN", "country_name": "India"}]}]}
        with patch.dict(sys.modules, {"tools.destination_resolver": resolver}):
            destinations, _ = build_research_destinations(request)
        self.assertEqual(select_default_departure_hub(destinations), "Hub A")
        self.assertEqual(destinations[0]["population"], 200000)

    def test_explicit_departure_city_is_added_as_a_researched_hub(self):
        resolver = types.ModuleType("tools.destination_resolver")
        resolver.search_places = lambda name, country_code=None, limit=10: [
            {"name": "Hub C", "ascii_name": "Hub C", "geoname_id": 3,
             "country_code": "IN", "country_name": "India", "population": 90000,
             "latitude": 15.10, "longitude": 74.00}
        ]
        resolver.search_country_hubs = lambda *args, **kwargs: [self.a]
        request = {
            "verified_countries": [{"status": "identified", "country_name": "India",
                "matches": [{"country_code": "IN", "country_name": "India"}]}],
            "trip_details": {"return_departure_city": "Hub C"},
        }
        with patch.dict(sys.modules, {"tools.destination_resolver": resolver}):
            destinations, skipped = build_research_destinations(request)
        self.assertEqual([item["name"] for item in destinations], ["Hub C", "Hub A"])
        self.assertEqual(destinations[0]["destination_scope"], "departure_hub")
        self.assertEqual(skipped, [])

    def test_explicit_departure_city_is_not_silently_replaced_when_unverified(self):
        resolver = types.ModuleType("tools.destination_resolver")
        resolver.search_places = lambda *args, **kwargs: []
        request = {
            "verified_countries": [{"status": "identified", "country_name": "India",
                "matches": [{"country_code": "IN", "country_name": "India"}]}],
            "trip_details": {"return_departure_city": "Unknown City"},
        }
        with patch.dict(sys.modules, {"tools.destination_resolver": resolver}):
            with self.assertRaisesRegex(RuntimeError, "could not be uniquely verified"):
                build_research_destinations(request)


if __name__ == "__main__":
    unittest.main()
