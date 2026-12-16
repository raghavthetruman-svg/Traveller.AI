"""Offline tests for the focused multi-destination completeness pass."""
import unittest
from unittest.mock import patch

from agents import travel_request_agent_v1 as agent


class DestinationCompletenessTests(unittest.TestCase):
    def test_merge_recovers_omitted_city_without_dropping_primary_candidates(self):
        primary = [
            {"name": "Switzerland", "entity_type": "country", "country_context": None},
            {"name": "Lucerne", "entity_type": "city", "country_context": "Switzerland"},
        ]
        second_pass = [
            {"name": "Lucerne", "entity_type": "city", "country_context": "Switzerland"},
            {"name": "Interlaken", "entity_type": "city", "country_context": "Switzerland"},
        ]

        merged = agent.merge_destination_candidates(primary, second_pass)

        self.assertEqual(
            [(x["name"], x["entity_type"]) for x in merged],
            [("Switzerland", "country"), ("Lucerne", "city"), ("Interlaken", "city")],
        )

    def test_merge_deduplicates_case_insensitively_and_adds_missing_context(self):
        merged = agent.merge_destination_candidates(
            [{"name": "lucerne", "entity_type": "city", "country_context": None}],
            [{"name": "Lucerne", "entity_type": "city", "country_context": "Switzerland"}],
        )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["country_context"], "Switzerland")

    def test_merge_ignores_malformed_candidates(self):
        merged = agent.merge_destination_candidates(
            [{"name": "", "entity_type": "city"}, "Interlaken", {"name": "Paris", "entity_type": "unknown"}],
            [{"name": "Interlaken", "entity_type": "city", "country_context": "Switzerland"}],
        )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["name"], "Interlaken")

    def test_completeness_pass_triggers_for_coordinated_destination_request(self):
        self.assertTrue(
            agent.should_run_destination_completeness_pass(
                "Visit Lucerne and Interlaken in Switzerland for a week.",
                {"destinations": [{"name": "Switzerland", "entity_type": "country"}]},
            )
        )

    def test_completeness_pass_does_not_trigger_for_single_simple_destination(self):
        self.assertFalse(
            agent.should_run_destination_completeness_pass(
                "Visit Lucerne for seven days.",
                {"destinations": [{"name": "Lucerne", "entity_type": "city"}]},
            )
        )

    def test_analyse_merges_second_pass_before_geographic_resolution(self):
        extraction = {
            "destinations": [
                {"name": "Switzerland", "entity_type": "country", "country_context": None},
                {"name": "Lucerne", "entity_type": "city", "country_context": "Switzerland"},
            ],
            "trip_details": {},
        }
        recovered = [
            {"name": "Lucerne", "entity_type": "city", "country_context": "Switzerland"},
            {"name": "Interlaken", "entity_type": "city", "country_context": "Switzerland"},
        ]
        verified_country = [{
            "requested_name": "Switzerland", "status": "identified",
            "matches": [{"country_code": "CH"}],
        }]
        verified_cities = [
            {"requested_name": "Lucerne", "status": "identified", "matches": [{"name": "Luzern"}]},
            {"requested_name": "Interlaken", "status": "identified", "matches": [{"name": "Interlaken"}]},
        ]

        with patch.object(agent, "extract_travel_request", return_value=extraction), \
             patch.object(agent, "extract_destination_candidates_only", return_value=recovered), \
             patch.object(agent, "validate_extraction", side_effect=lambda value: value["destinations"]), \
             patch.object(agent, "normalise_trip_details", return_value={"duration_days": 8, "date_validation_warnings": [], "budget": {"amount": None}}), \
             patch.object(agent, "resolve_country_candidates", return_value=verified_country), \
             patch.object(agent, "resolve_city_candidates", return_value=verified_cities) as city_resolver, \
             patch.object(agent, "identify_unsupported_entities", return_value=[]), \
             patch.object(agent, "determine_overall_status", return_value="identified"), \
             patch("tools.destination_resolver.search_admin_regions", return_value={"status": "not_recognised", "matches": []}):
            result = agent.analyse_travel_request(
                "Visit Lucerne and Interlaken in Switzerland.",
                trip_details_override={"duration_days": 8},
            )

        self.assertEqual(len(result["extracted_destinations"]), 3)
        self.assertEqual(
            [x["name"] for x in city_resolver.call_args.args[0]],
            ["Lucerne", "Interlaken"],
        )
        self.assertEqual(len(result["verified_cities"]), 2)


if __name__ == "__main__":
    unittest.main()
