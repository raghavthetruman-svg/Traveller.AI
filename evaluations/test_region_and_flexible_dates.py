"""Offline regression tests for regional hubs and flexible-date requests."""
import unittest
from unittest.mock import patch

from tools.research_destination_builder import build_research_destinations


class RegionalHubBuilderTests(unittest.TestCase):
    def test_verified_region_expands_to_database_hubs_not_centroid(self):
        request = {
            "verified_countries": [], "verified_cities": [],
            "verified_regions": [{
                "requested_name": "Goa", "status": "identified",
                "matches": [{"admin1_code": "IN.33", "country_code": "IN",
                             "country_name": "India", "name": "Goa"}]
            }]
        }
        hubs = [
            {"name": "Panaji", "country_name": "India", "country_code": "IN",
             "latitude": 15.4909, "longitude": 73.8278, "geoname_id": 1260607},
            {"name": "Margao", "country_name": "India", "country_code": "IN",
             "latitude": 15.2993, "longitude": 73.9583, "geoname_id": 1263752},
        ]
        with patch("tools.destination_resolver.search_region_hubs", return_value=hubs) as mocked:
            destinations, skipped = build_research_destinations(request)
        self.assertEqual([x["name"] for x in destinations], ["Panaji", "Margao"])
        self.assertEqual(skipped, [])
        self.assertTrue(all(x["region_name"] == "Goa" for x in destinations))
        self.assertEqual(mocked.call_args.args, ("IN.33", "IN"))

    def test_region_with_no_real_hubs_fails_without_fabricating_coordinates(self):
        request = {"verified_countries": [], "verified_cities": [],
                   "verified_regions": [{"requested_name": "Goa", "status": "identified",
                   "matches": [{"admin1_code": "IN.33", "country_code": "IN", "name": "Goa"}]}]}
        with patch("tools.destination_resolver.search_region_hubs", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "No uniquely verified research locations"):
                build_research_destinations(request)


class CountryHubBuilderTests(unittest.TestCase):
    def test_country_only_request_expands_to_verified_populated_hubs(self):
        request = {
            "verified_countries": [{"requested_name": "Switzerland", "status": "identified",
                "matches": [{"country_code": "CH", "country_name": "Switzerland"}]}],
            "verified_cities": [], "verified_regions": [],
        }
        hubs = [{"name": "Zurich", "country_code": "CH", "country_name": "Switzerland",
                 "latitude": 47.37, "longitude": 8.54, "geoname_id": 2657896}]
        with patch("tools.destination_resolver.search_country_hubs", return_value=hubs) as mocked:
            destinations, skipped = build_research_destinations(request)
        self.assertEqual([x["name"] for x in destinations], ["Zurich"])
        self.assertEqual(destinations[0]["destination_scope"], "country_hub")
        self.assertEqual(skipped, [])
        mocked.assert_called_once_with("CH", limit=8, min_population=50000)

    def test_country_context_does_not_expand_when_city_is_explicit(self):
        request = {
            "verified_countries": [{"status": "identified", "matches": [{"country_code": "CH", "country_name": "Switzerland"}]}],
            "verified_cities": [{"requested_name": "Lucerne", "status": "identified",
                "matches": [{"name": "Lucerne", "country_code": "CH", "country_name": "Switzerland",
                             "latitude": 47.05, "longitude": 8.30, "geoname_id": 2659811}]}],
            "verified_regions": [],
        }
        with patch("tools.destination_resolver.search_country_hubs") as mocked:
            destinations, skipped = build_research_destinations(request)
        self.assertEqual([x["name"] for x in destinations], ["Lucerne"])
        mocked.assert_not_called()

    def test_country_with_no_hubs_fails_without_fabricating_coordinates(self):
        request = {"verified_countries": [{"status": "identified", "matches": [{"country_code": "CH", "country_name": "Switzerland"}]}],
                   "verified_cities": [], "verified_regions": []}
        with patch("tools.destination_resolver.search_country_hubs", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "No uniquely verified research locations"):
                build_research_destinations(request)


if __name__ == "__main__":
    unittest.main(verbosity=2)
