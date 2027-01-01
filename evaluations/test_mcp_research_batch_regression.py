"""Focused regression tests for destination-isolated MCP research batching."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from orchestration.mcp_research_batch import research_destinations_individually
from orchestration.traveller_workflow import _retry_failed_destinations


DEST_A = {
    "name": "Lucerne", "country_name": "Switzerland", "country_code": "CH",
    "latitude": 47.05, "longitude": 8.31,
}
DEST_B = {
    "name": "Interlaken", "country_name": "Switzerland", "country_code": "CH",
    "latitude": 46.68, "longitude": 7.86,
}


def success_payload(destination: dict) -> dict:
    return {
        "research_status": "completed",
        "destination_results": [{
            "destination": {"name": destination["name"], "country_code": destination["country_code"]},
            "research": {"results": []},
        }],
        "results": [],
        "failed_destinations": [],
    }


class MCPResearchBatchRegressionTests(unittest.TestCase):
    def run_batch(self, responses, destinations=None):
        calls = []

        def fake_call(tool_name, arguments):
            calls.append((tool_name, arguments))
            destination = json.loads(arguments["destinations_json"])[0]
            response = responses[destination["name"]]
            if isinstance(response, Exception):
                raise response
            return response

        result = research_destinations_individually(
            destinations=destinations or [DEST_A, DEST_B],
            search_radius_metres=25000,
            max_places_per_destination=16,
            call_tool=fake_call,
        )
        return result, calls

    def test_partial_response_is_propagated_as_failure(self):
        partial = success_payload(DEST_B)
        partial["research_status"] = "partial"
        partial["failed_destinations"] = [{
            "name": "Interlaken", "country_code": "CH", "error": "provider unavailable",
        }]
        result, _ = self.run_batch({"Lucerne": success_payload(DEST_A), "Interlaken": partial})
        self.assertEqual(result["research_status"], "partial")
        self.assertEqual(result["destinations_failed"], 1)
        self.assertEqual(result["failed_destinations"][0]["name"], "Interlaken")

    def test_completed_response_without_destination_results_fails_closed(self):
        empty = {"research_status": "completed", "destination_results": [], "results": []}
        result, _ = self.run_batch({"Lucerne": empty, "Interlaken": success_payload(DEST_B)})
        self.assertEqual(result["research_status"], "partial")
        self.assertEqual(result["destinations_failed"], 1)
        self.assertIn("expected exactly one", result["failed_destinations"][0]["error"])

    def test_wrong_destination_identity_is_rejected(self):
        wrong = success_payload(DEST_A)
        result, _ = self.run_batch({"Lucerne": success_payload(DEST_A), "Interlaken": wrong})
        self.assertEqual(result["research_status"], "partial")
        self.assertEqual(result["destinations_failed"], 1)
        self.assertIn("do not match", result["failed_destinations"][0]["error"])

    def test_all_failed_returns_failed_not_completed(self):
        result, _ = self.run_batch({
            "Lucerne": RuntimeError("timeout"),
            "Interlaken": RuntimeError("provider error"),
        })
        self.assertEqual(result["research_status"], "failed")
        self.assertEqual(result["destinations_failed"], 2)
        self.assertEqual(result["destination_results"], [])

    def test_successful_calls_keep_one_result_per_destination(self):
        result, calls = self.run_batch({
            "Lucerne": success_payload(DEST_A),
            "Interlaken": success_payload(DEST_B),
        })
        self.assertEqual(result["research_status"], "completed")
        self.assertEqual(result["destinations_researched"], 2)
        self.assertEqual(len(result["destination_results"]), 2)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(name == "travel_research_multiple" for name, _ in calls))

    def test_partial_destination_is_retried_and_first_pass_success_is_preserved(self):
        partial = success_payload(DEST_B)
        partial["research_status"] = "partial"
        partial["failed_destinations"] = [{
            "name": "Interlaken", "country_code": "CH", "error": "temporary provider error",
        }]
        initial, _ = self.run_batch({
            "Lucerne": success_payload(DEST_A),
            "Interlaken": partial,
        })
        retry_inputs = []

        def retry_adapter(*, destinations, search_radius_metres, max_places_per_destination):
            retry_inputs.extend(destinations)
            return self.run_batch({"Interlaken": success_payload(DEST_B)}, destinations=destinations)[0]

        with patch("orchestration.traveller_workflow._research_retry_wait", return_value=0):
            final = _retry_failed_destinations(
                initial, [DEST_A, DEST_B], research_function=retry_adapter
            )

        self.assertEqual([item["name"] for item in retry_inputs], ["Interlaken"])
        self.assertEqual(final["research_status"], "completed")
        self.assertEqual(final["destinations_researched"], 2)
        self.assertEqual(
            {item["destination"]["name"] for item in final["destination_results"]},
            {"Lucerne", "Interlaken"},
        )


if __name__ == "__main__":
    unittest.main()
