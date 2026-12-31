import sys
import types
import unittest
from unittest.mock import patch

from tools.research_destination_builder import (
    _merge_candidate_pools, _select_diverse_hubs, build_research_destinations,
)


class HybridHubTests(unittest.TestCase):
    def setUp(self):
        self.population = {
            "name": "Major City", "geoname_id": 1, "population": 900000,
            "latitude": 10.0, "longitude": 70.0, "country_code": "XX",
        }
        self.nearby = {
            "name": "Nearby City", "geoname_id": 2, "population": 500000,
            "latitude": 10.1, "longitude": 70.1, "country_code": "XX",
        }
        self.geographic = {
            "name": "Distant City", "geoname_id": 3, "population": 80000,
            "latitude": 15.0, "longitude": 75.0, "country_code": "XX",
        }

    def test_candidate_pools_are_merged_and_deduplicated(self):
        merged = _merge_candidate_pools([self.population, self.nearby], [self.population, self.geographic])
        self.assertEqual({x["geoname_id"] for x in merged}, {1, 2, 3})

    def test_geographic_candidate_can_be_selected_over_nearby_population_candidate(self):
        selected = _select_diverse_hubs([self.population, self.nearby, self.geographic])
        self.assertEqual([x["name"] for x in selected], ["Major City", "Distant City"])

    def test_region_builder_combines_both_candidate_pools(self):
        resolver = types.ModuleType("tools.destination_resolver")
        resolver.search_region_hubs = lambda *args, **kwargs: [self.population, self.nearby]
        resolver.search_region_geographic_hubs = lambda *args, **kwargs: [self.geographic]
        request = {"verified_regions": [{"status": "identified", "requested_name": "Region",
            "matches": [{"country_code": "XX", "admin1_code": "XX.01", "name": "Region", "country_name": "Example"}]}]}
        with patch.dict(sys.modules, {"tools.destination_resolver": resolver}):
            destinations, skipped = build_research_destinations(request)
        self.assertEqual([d["name"] for d in destinations], ["Major City", "Distant City"])
        self.assertEqual(skipped, [])

    def test_country_builder_combines_both_candidate_pools(self):
        resolver = types.ModuleType("tools.destination_resolver")
        resolver.search_country_hubs = lambda *args, **kwargs: [self.population, self.nearby]
        resolver.search_country_geographic_hubs = lambda *args, **kwargs: [self.geographic]
        request = {"verified_countries": [{"status": "identified", "country_name": "Example",
            "matches": [{"country_code": "XX", "country_name": "Example"}]}]}
        with patch.dict(sys.modules, {"tools.destination_resolver": resolver}):
            destinations, skipped = build_research_destinations(request)
        self.assertEqual([d["name"] for d in destinations], ["Major City", "Distant City"])
        self.assertEqual(skipped, [])


if __name__ == "__main__":
    unittest.main()
