"""Offline regression tests for regional hubs and flexible-date requests."""
import unittest
from unittest.mock import patch

from tools.research_destination_builder import build_research_destinations
from agents.travel_request_agent_v1 import assess_request_completeness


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
            with self.assertRaisesRegex(RuntimeError, "No uniquely verified cities"):
                build_research_destinations(request)


class FlexibleDateTests(unittest.TestCase):
    def test_duration_only_request_does_not_require_dates(self):
        result = assess_request_completeness({
            "start_date": None, "end_date": None, "duration_days": 7,
            "date_validation_warnings": []
        })
        self.assertEqual(result["request_completeness"], "complete")
        self.assertEqual(result["clarifications_required"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
