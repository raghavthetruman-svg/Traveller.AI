"""Offline tests for Traveller.AI Travel Research Agent V2.0.

These tests mock HTTP responses and never contact Overpass, Valhalla,
or the Swiss public-transport API.

Run from the project root:
    python tools/test_travel_research_v2_offline.py
"""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
AGENT_PATH = PROJECT_ROOT / "agents" / "travel_research_agent_v1.py"

spec = importlib.util.spec_from_file_location(
    "travel_research_agent_v2_under_test", AGENT_PATH
)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Could not load Travel Research Agent from {AGENT_PATH}")

research_agent = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = research_agent
spec.loader.exec_module(research_agent)


def configured_endpoint_urls():
    """Return the endpoint order used by the current local configuration."""
    endpoints = []
    if research_agent.OVERPASS_CH_ENABLED and research_agent.OVERPASS_CH_API_KEY:
        endpoints.append(research_agent.OVERPASS_CH_URL)
    endpoints.extend(research_agent.OVERPASS_URLS)
    return endpoints


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text="", headers=None):
        self.status_code = status_code
        self._payload = payload
        self.text = text
        self.headers = headers or {"Content-Type": "application/json"}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx
            request = httpx.Request("POST", "https://example.test")
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}", request=request, response=response
            )


class TravelResearchV2OfflineTests(unittest.TestCase):
    def setUp(self):
        research_agent._OVERPASS_RESPONSE_CACHE.clear()
        research_agent._OVERPASS_PROVIDER_COOLDOWN_UNTIL = 0.0
        research_agent._OVERPASS_PROVIDER_COOLDOWN_REASON = ""
        research_agent._OVERPASS_NEXT_ENDPOINT_INDEX = 0

    def tearDown(self):
        research_agent._OVERPASS_RESPONSE_CACHE.clear()
        research_agent._OVERPASS_PROVIDER_COOLDOWN_UNTIL = 0.0
        research_agent._OVERPASS_PROVIDER_COOLDOWN_REASON = ""
        research_agent._OVERPASS_NEXT_ENDPOINT_INDEX = 0

    def test_rotates_to_next_endpoint_after_retryable_http_error(self):
        success = FakeResponse(payload={"elements": [{"id": 1}]})
        with patch.object(
            research_agent.httpx,
            "post",
            side_effect=[FakeResponse(status_code=502), success],
        ) as mocked_post:
            result = research_agent.request_overpass("[out:json];node(1);out;")

        self.assertEqual(result, {"elements": [{"id": 1}]})
        self.assertEqual(mocked_post.call_count, 2)
        expected_endpoints = configured_endpoint_urls()
        self.assertEqual(mocked_post.call_args_list[0].args[0], expected_endpoints[0])
        self.assertEqual(mocked_post.call_args_list[1].args[0], expected_endpoints[1])

    def test_rotates_after_html_response_without_retrying_same_endpoint(self):
        html_response = FakeResponse(
            payload=ValueError("not JSON"),
            text="<html>Service unavailable</html>",
            headers={"Content-Type": "text/html; charset=utf-8"},
        )
        success = FakeResponse(payload={"elements": []})

        with patch.object(
            research_agent.httpx, "post", side_effect=[html_response, success]
        ) as mocked_post:
            result = research_agent.request_overpass("[out:json];node(2);out;")

        self.assertEqual(result, {"elements": []})
        self.assertEqual(mocked_post.call_count, 2)
        expected_endpoints = configured_endpoint_urls()
        self.assertEqual(mocked_post.call_args_list[0].args[0], expected_endpoints[0])
        self.assertEqual(mocked_post.call_args_list[1].args[0], expected_endpoints[1])

    def test_successful_response_is_cached(self):
        response = FakeResponse(payload={"elements": [{"id": 10}]})
        with patch.object(research_agent.httpx, "post", return_value=response) as mocked_post:
            first_result = research_agent.request_overpass("[out:json];node(10);out;")
            second_result = research_agent.request_overpass("[out:json];node(10);out;")

        self.assertEqual(first_result, second_result)
        self.assertEqual(mocked_post.call_count, 1)

    def test_cached_success_is_returned_as_a_copy(self):
        response = FakeResponse(payload={"elements": [{"id": 20}]})
        with patch.object(research_agent.httpx, "post", return_value=response) as mocked_post:
            first_result = research_agent.request_overpass("[out:json];node(20);out;")
            first_result["elements"].clear()
            second_result = research_agent.request_overpass("[out:json];node(20);out;")

        self.assertEqual(second_result, {"elements": [{"id": 20}]})
        self.assertEqual(mocked_post.call_count, 1)

    def test_all_endpoint_failures_activate_cooldown(self):
        failures = [
            FakeResponse(status_code=502)
            for _ in configured_endpoint_urls()
        ]
        with patch.object(
            research_agent.httpx, "post", side_effect=failures
        ) as mocked_post:
            with self.assertRaisesRegex(RuntimeError, "Retry cooldown"):
                research_agent.request_overpass("[out:json];node(30);out;")

            self.assertEqual(mocked_post.call_count, len(configured_endpoint_urls()))

            with self.assertRaisesRegex(RuntimeError, "recently failed"):
                research_agent.request_overpass("[out:json];node(30);out;")

        self.assertEqual(mocked_post.call_count, len(configured_endpoint_urls()))

    def test_multi_destination_research_preserves_success_and_reports_failure(self):
        def fake_research_nearby_places(destination_name, latitude, longitude,
                                        search_radius_metres, max_places):
            if destination_name.startswith("Failed City"):
                raise RuntimeError("Mock provider outage")
            return {
                "places_discovered": 1,
                "places_compared": 1,
                "accessibility_summary": {"access_unverified": 1},
                "results": [{"name": "Test Attraction", "latitude": latitude,
                             "longitude": longitude}],
            }

        destinations = [
            {"name": "Working City", "country_name": "Testland", "country_code": "TL",
             "latitude": 10.0, "longitude": 20.0},
            {"name": "Failed City", "country_name": "Testland", "country_code": "TL",
             "latitude": 11.0, "longitude": 21.0},
        ]

        with patch.object(
            research_agent, "research_nearby_places", side_effect=fake_research_nearby_places
        ):
            result = research_agent.research_multiple_destinations(destinations)

        self.assertEqual(result["research_status"], "partial")
        self.assertEqual(result["destinations_researched"], 1)
        self.assertEqual(result["destinations_failed"], 1)
        self.assertEqual(result["places_discovered_total"], 1)
        self.assertEqual(result["destination_results"][0]["destination"]["name"], "Working City")
        self.assertEqual(result["failed_destinations"][0]["name"], "Failed City")


if __name__ == "__main__":
    unittest.main(verbosity=2)
