
"""Offline regression tests for MVP regional hubs and flexible dates."""

import unittest
from unittest.mock import patch

from tools.research_destination_builder import (
    MAX_MVP_RESEARCH_BASES,
    HUB_CANDIDATE_POOL_SIZE,
    build_research_destinations,
)


class RegionalHubBuilderTests(unittest.TestCase):

    def test_mvp_region_expansion_is_limited_to_two_population_ranked_hubs(self):
        request = {
            "verified_countries": [],
            "verified_cities": [],
            "verified_regions": [{
                "requested_name": "Goa",
                "status": "identified",
                "matches": [{
                    "admin1_code": "IN.33",
                    "country_code": "IN",
                    "country_name": "India",
                    "name": "Goa",
                }],
            }],
        }

        hubs = [
            {
                "name": "Panaji",
                "country_name": "India",
                "country_code": "IN",
                "latitude": 15.4909,
                "longitude": 73.8278,
                "geoname_id": 1260607,
            },
            {
                "name": "Margao",
                "country_name": "India",
                "country_code": "IN",
                "latitude": 15.2993,
                "longitude": 73.9583,
                "geoname_id": 1263752,
            },
            {
                "name": "Mapusa",
                "country_name": "India",
                "country_code": "IN",
                "latitude": 15.5912,
                "longitude": 73.8081,
                "geoname_id": 1261727,
            },
        ]

        with patch(
            "tools.destination_resolver.search_region_hubs",
            return_value=hubs,
        ) as mocked:

            destinations, skipped = build_research_destinations(request)

        self.assertEqual(
            [x["name"] for x in destinations],
            ["Panaji", "Margao"],
        )

        self.assertEqual(
            len(destinations),
            MAX_MVP_RESEARCH_BASES,
        )

        self.assertEqual(skipped, [])

        self.assertTrue(
            all(x["region_name"] == "Goa" for x in destinations)
        )

        # Retrieve a broad candidate pool, but select only two final bases.
        self.assertEqual(
            mocked.call_args.kwargs["limit"],
            HUB_CANDIDATE_POOL_SIZE,
        )

    def test_region_with_no_real_hubs_fails_without_fabricating_coordinates(self):
        request = {
            "verified_countries": [],
            "verified_cities": [],
            "verified_regions": [{
                "requested_name": "Goa",
                "status": "identified",
                "matches": [{
                    "admin1_code": "IN.33",
                    "country_code": "IN",
                    "name": "Goa",
                }],
            }],
        }

        with patch(
            "tools.destination_resolver.search_region_hubs",
            return_value=[],
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "No uniquely verified research locations",
            ):
                build_research_destinations(request)


class CountryHubBuilderTests(unittest.TestCase):

    def test_country_only_request_expands_to_at_most_two_verified_populated_hubs(self):
        request = {
            "verified_countries": [{
                "requested_name": "Switzerland",
                "status": "identified",
                "matches": [{
                    "country_code": "CH",
                    "country_name": "Switzerland",
                }],
            }],
            "verified_cities": [],
            "verified_regions": [],
        }

        hubs = [
            {
                "name": "Zurich",
                "country_code": "CH",
                "country_name": "Switzerland",
                "latitude": 47.37,
                "longitude": 8.54,
                "geoname_id": 2657896,
            },
            {
                "name": "Geneva",
                "country_code": "CH",
                "country_name": "Switzerland",
                "latitude": 46.20,
                "longitude": 6.14,
                "geoname_id": 2660646,
            },
            {
                "name": "Basel",
                "country_code": "CH",
                "country_name": "Switzerland",
                "latitude": 47.56,
                "longitude": 7.59,
                "geoname_id": 2661604,
            },
        ]

        with patch(
            "tools.destination_resolver.search_country_hubs",
            return_value=hubs,
        ) as mocked:

            destinations, skipped = build_research_destinations(request)

        self.assertEqual(
            [x["name"] for x in destinations],
            ["Zurich", "Geneva"],
        )

        self.assertEqual(len(destinations), MAX_MVP_RESEARCH_BASES)

        self.assertEqual(
            destinations[0]["destination_scope"],
            "country_hub",
        )

        self.assertEqual(skipped, [])

        # The search pool can exceed two; final selected bases cannot.
        mocked.assert_called_once_with(
            "CH",
            limit=HUB_CANDIDATE_POOL_SIZE,
            min_population=50000,
        )

    def test_country_context_does_not_expand_when_city_is_explicit(self):
        request = {
            "verified_countries": [{
                "status": "identified",
                "matches": [{
                    "country_code": "CH",
                    "country_name": "Switzerland",
                }],
            }],
            "verified_cities": [{
                "requested_name": "Lucerne",
                "status": "identified",
                "matches": [{
                    "name": "Lucerne",
                    "country_code": "CH",
                    "country_name": "Switzerland",
                    "latitude": 47.05,
                    "longitude": 8.30,
                    "geoname_id": 2659811,
                }],
            }],
            "verified_regions": [],
        }

        with patch(
            "tools.destination_resolver.search_country_hubs"
        ) as mocked:

            destinations, skipped = build_research_destinations(request)

        self.assertEqual(
            [x["name"] for x in destinations],
            ["Lucerne"],
        )

        mocked.assert_not_called()

    def test_more_than_two_explicit_cities_requires_clarification_not_silent_truncation(self):
        cities = []

        for index, name in enumerate(
            ["Lucerne", "Interlaken", "Zurich"],
            start=1,
        ):
            cities.append({
                "requested_name": name,
                "status": "identified",
                "matches": [{
                    "name": name,
                    "country_code": "CH",
                    "country_name": "Switzerland",
                    "latitude": 47.0 + index / 100,
                    "longitude": 8.0 + index / 100,
                    "geoname_id": index,
                }],
            })

        request = {
            "verified_countries": [],
            "verified_cities": cities,
            "verified_regions": [],
        }

        with self.assertRaisesRegex(
            RuntimeError,
            "maximum of two explicitly selected city bases",
        ):
            build_research_destinations(request)

    def test_country_with_no_hubs_fails_without_fabricating_coordinates(self):
        request = {
            "verified_countries": [{
                "status": "identified",
                "matches": [{
                    "country_code": "CH",
                    "country_name": "Switzerland",
                }],
            }],
            "verified_cities": [],
            "verified_regions": [],
        }

        with patch(
            "tools.destination_resolver.search_country_hubs",
            return_value=[],
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "No uniquely verified research locations",
            ):
                build_research_destinations(request)


if __name__ == "__main__":
    unittest.main(verbosity=2)
