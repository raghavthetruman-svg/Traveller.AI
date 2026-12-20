"""Offline unit tests for the Traveller.AI MCP tool adapter functions."""

import json
import unittest
from unittest.mock import patch

from mcp_server.server import (
    enrich_visitor_access,
    research_nearby_attractions,
    research_multiple_destinations_tool,
    search_verified_destinations,
)


class MCPServerToolAdapterTests(unittest.TestCase):
    def test_destination_search_validates_empty_name(self):
        with self.assertRaisesRegex(ValueError, "non-empty"):
            search_verified_destinations(" ")

    def test_destination_search_validates_country_code(self):
        with self.assertRaisesRegex(ValueError, "two-letter"):
            search_verified_destinations("Springfield", "USA")

    def test_destination_search_calls_existing_resolver(self):
        expected = {
            "status": "identified",
            "query": "Switzerland",
            "count": 1,
            "matches": [{"entity_type": "country", "country_code": "CH"}],
        }
        with patch(
            "tools.destination_resolver.search_destinations",
            return_value=expected,
        ) as mocked:
            result = search_verified_destinations(" Switzerland ", "", 5)

        self.assertEqual(result["status"], "identified")
        mocked.assert_called_once_with(
            destination="Switzerland",
            country_code=None,
            limit=5,
        )

    def test_research_validates_coordinates(self):
        with self.assertRaisesRegex(ValueError, "latitude"):
            research_nearby_attractions("Lucerne", 95, 8.3)

    def test_research_calls_existing_agent(self):
        expected = {"destination": "Lucerne", "results": []}
        with patch(
            "agents.travel_research_agent_v1.research_nearby_places",
            return_value=expected,
        ) as mocked:
            result = research_nearby_attractions(
                "Lucerne", 47.0502, 8.3093, 15000, 6
            )

        self.assertEqual(result["destination"], "Lucerne")
        mocked.assert_called_once()

    def test_enrichment_rejects_invalid_json(self):
        with self.assertRaisesRegex(ValueError, "valid JSON"):
            enrich_visitor_access("{not-json}")

    def test_enrichment_requires_results_list(self):
        with self.assertRaisesRegex(ValueError, "'results' list"):
            enrich_visitor_access(json.dumps({"destination": "Lucerne"}))

    def test_enrichment_calls_existing_agent(self):
        research = {"destination": "Lucerne", "results": []}
        expected = {"destination": "Lucerne", "results": [], "visitor_access_enrichment": {"status": "not_run"}}
        with patch(
            "agents.visitor_access_enrichment_agent_v1.enrich_research_result",
            return_value=expected,
        ) as mocked:
            result = enrich_visitor_access(json.dumps(research), 750)

        self.assertEqual(result["visitor_access_enrichment"]["status"], "not_run")
        mocked.assert_called_once_with(research_result=research, radius_metres=750)


    def test_multi_research_validates_destination_coordinates(self):
        destinations = [{"name": "Lucerne", "latitude": 95, "longitude": 8.3}]
        with self.assertRaisesRegex(ValueError, "valid latitude"):
            research_multiple_destinations_tool(json.dumps(destinations))

    def test_multi_research_calls_existing_aggregator(self):
        destinations = [{"name": "Lucerne", "latitude": 47.05, "longitude": 8.30}]
        expected = {"research_status": "completed", "destination_results": []}
        with patch(
            "agents.travel_research_agent_v1.research_multiple_destinations",
            return_value=expected,
        ) as mocked:
            result = research_multiple_destinations_tool(json.dumps(destinations), 25000, 8)
        self.assertEqual(result, expected)
        mocked.assert_called_once_with(
            destinations=destinations,
            search_radius_metres=25000,
            max_places_per_destination=8,
        )


if __name__ == "__main__":
    unittest.main()
