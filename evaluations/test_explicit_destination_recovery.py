import unittest
from unittest.mock import patch

from agents import travel_request_agent_v1 as agent


class ExplicitDestinationRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.base = {
            "status": "no_destinations_found",
            "extracted_destinations": [],
            "verified_countries": [],
            "verified_cities": [],
            "verified_regions": [],
            "unsupported_destinations": [],
            "summary": {},
        }

    @patch("tools.destination_resolver.search_admin_regions")
    @patch("tools.destination_resolver.search_destinations")
    def test_goa_recovers_as_unique_admin_region(self, search_places, search_regions):
        search_places.return_value = {"status": "not_recognised", "matches": []}
        search_regions.return_value = {
            "status": "identified",
            "matches": [{
                "entity_type": "region",
                "name": "Goa",
                "country_code": "IN",
                "country_name": "India",
                "admin1_code": "IN.33",
            }],
            "count": 1,
        }

        result = agent.recover_explicit_destination(self.base.copy(), "Goa")

        self.assertEqual(result["status"], "identified")
        self.assertEqual(result["extracted_destinations"][0]["entity_type"], "region")
        self.assertEqual(result["verified_regions"][0]["matches"][0]["admin1_code"], "IN.33")

    @patch("tools.destination_resolver.search_admin_regions")
    @patch("tools.destination_resolver.search_destinations")
    def test_ambiguous_destination_is_not_guessed(self, search_places, search_regions):
        search_places.return_value = {
            "status": "ambiguous",
            "matches": [
                {"entity_type": "place", "name": "Springfield", "country_code": "US"},
                {"entity_type": "place", "name": "Springfield", "country_code": "GB"},
            ],
        }
        search_regions.return_value = {"status": "not_recognised", "matches": []}

        result = agent.recover_explicit_destination(self.base.copy(), "Springfield")

        self.assertEqual(result["status"], "no_destinations_found")
        self.assertEqual(result["explicit_destination_recovery"]["status"], "ambiguous")
        self.assertEqual(result["extracted_destinations"], [])

    @patch("tools.destination_resolver.search_admin_regions")
    @patch("tools.destination_resolver.search_destinations")
    def test_nonempty_llm_extraction_is_never_overwritten(self, search_places, search_regions):
        original = {
            "status": "identified",
            "extracted_destinations": [{"name": "Chennai", "entity_type": "city", "country_context": "India"}],
        }
        result = agent.recover_explicit_destination(original, "Goa")
        self.assertEqual(result["extracted_destinations"][0]["name"], "Chennai")
        search_places.assert_not_called()
        search_regions.assert_not_called()


if __name__ == "__main__":
    unittest.main()
