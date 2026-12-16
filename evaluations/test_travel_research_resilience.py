"""Offline tests for Traveller.AI Travel Research Agent V2.1.

All network calls are mocked. These tests never contact Overpass, Wikidata,
Valhalla or the Swiss public-transport API.

Run from the project root:
    python -m unittest discover -s evaluations -p "test_travel_research_resilience.py" -v
"""

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
AGENT_PATH = PROJECT_ROOT / "agents" / "travel_research_agent_v1.py"

# When this test is run from the extracted test package, use the adjacent
# replacement agent; in the user's project, use agents/travel_research_agent_v1.py.
if not AGENT_PATH.exists():
    AGENT_PATH = Path(__file__).with_name("travel_research_agent_v2_1.py")

spec = importlib.util.spec_from_file_location("travel_research_agent_v21_under_test", AGENT_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Could not load Travel Research Agent from {AGENT_PATH}")
research_agent = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = research_agent
spec.loader.exec_module(research_agent)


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
            request = httpx.Request("GET", "https://example.test")
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}", request=request, response=response
            )


class TravelResearchV21OfflineTests(unittest.TestCase):
    def setUp(self):
        self._original_hosted_enabled = research_agent.OVERPASS_CH_ENABLED
        research_agent.OVERPASS_CH_ENABLED = False
        research_agent._OVERPASS_RESPONSE_CACHE.clear()
        research_agent._OVERPASS_PROVIDER_COOLDOWN_UNTIL = 0.0
        research_agent._OVERPASS_PROVIDER_COOLDOWN_REASON = ""
        research_agent._OVERPASS_NEXT_ENDPOINT_INDEX = 0

    def tearDown(self):
        research_agent._OVERPASS_RESPONSE_CACHE.clear()
        research_agent._OVERPASS_PROVIDER_COOLDOWN_UNTIL = 0.0
        research_agent._OVERPASS_PROVIDER_COOLDOWN_REASON = ""
        research_agent._OVERPASS_NEXT_ENDPOINT_INDEX = 0
        research_agent.OVERPASS_CH_ENABLED = self._original_hosted_enabled

    def test_rotates_to_next_endpoint_after_retryable_http_error(self):
        success = FakeResponse(payload={"elements": [{"id": 1}]})
        with patch.object(research_agent.time, "sleep"):
            with patch.object(
                research_agent.httpx,
                "post",
                side_effect=[FakeResponse(status_code=502), success],
            ) as mocked_post:
                result = research_agent.request_overpass("[out:json];node(1);out;")
        self.assertEqual(result, {"elements": [{"id": 1}]})
        self.assertEqual(mocked_post.call_count, 2)
        self.assertEqual(mocked_post.call_args_list[0].args[0], research_agent.OVERPASS_URLS[0])
        self.assertEqual(mocked_post.call_args_list[1].args[0], research_agent.OVERPASS_URLS[1])

    def test_rotates_after_html_response(self):
        html = FakeResponse(
            payload=ValueError("not JSON"), text="<html>Service unavailable</html>",
            headers={"Content-Type": "text/html; charset=utf-8"}
        )
        success = FakeResponse(payload={"elements": []})
        with patch.object(research_agent.time, "sleep"):
            with patch.object(research_agent.httpx, "post", side_effect=[html, success]) as mocked:
                result = research_agent.request_overpass("[out:json];node(2);out;")
        self.assertEqual(result, {"elements": []})
        self.assertEqual(mocked.call_count, 2)
        self.assertEqual(mocked.call_args_list[1].args[0], research_agent.OVERPASS_URLS[1])

    def test_successful_response_is_cached_and_returned_as_copy(self):
        response = FakeResponse(payload={"elements": [{"id": 10}]})
        with patch.object(research_agent.httpx, "post", return_value=response) as mocked:
            first = research_agent.request_overpass("[out:json];node(10);out;")
            first["elements"].clear()
            second = research_agent.request_overpass("[out:json];node(10);out;")
        self.assertEqual(second, {"elements": [{"id": 10}]})
        self.assertEqual(mocked.call_count, 1)

    def test_all_endpoint_failures_activate_negative_cache(self):
        failures = [FakeResponse(status_code=502) for _ in research_agent.OVERPASS_URLS]
        with patch.object(research_agent.time, "sleep"):
            with patch.object(research_agent.httpx, "post", side_effect=failures) as mocked:
                with self.assertRaisesRegex(RuntimeError, "Retry cooldown"):
                    research_agent.request_overpass("[out:json];node(30);out;")
                self.assertEqual(mocked.call_count, len(research_agent.OVERPASS_URLS))
                with self.assertRaisesRegex(RuntimeError, "recently failed"):
                    research_agent.request_overpass("[out:json];node(30);out;")
        self.assertEqual(mocked.call_count, len(research_agent.OVERPASS_URLS))

    def test_next_query_rotates_starting_endpoint_after_full_failure(self):
        failures = [FakeResponse(status_code=502) for _ in research_agent.OVERPASS_URLS]
        with patch.object(research_agent.time, "sleep"):
            with patch.object(research_agent.httpx, "post", side_effect=failures) as first_mock:
                with self.assertRaises(RuntimeError):
                    research_agent.request_overpass("[out:json];node(40);out;")
        self.assertEqual(first_mock.call_args_list[0].args[0], research_agent.OVERPASS_URLS[0])

        # This test isolates endpoint rotation across separate attempts. Clear
        # the new provider-wide circuit breaker explicitly before the next attempt.
        research_agent._OVERPASS_PROVIDER_COOLDOWN_UNTIL = 0.0
        research_agent._OVERPASS_PROVIDER_COOLDOWN_REASON = ""

        success = FakeResponse(payload={"elements": [{"id": 41}]})
        with patch.object(research_agent.httpx, "post", return_value=success) as second_mock:
            result = research_agent.request_overpass("[out:json];node(41);out;")
        self.assertEqual(result, {"elements": [{"id": 41}]})
        self.assertEqual(second_mock.call_args_list[0].args[0], research_agent.OVERPASS_URLS[1])

    def test_wikidata_parser_preserves_coordinates_and_unknown_access(self):
        payload = {"results": {"bindings": [{
            "item": {"value": "http://www.wikidata.org/entity/Q123"},
            "itemLabel": {"value": "Example Mountain"},
            "location": {"value": "Point(8.1234 47.5678)"},
            "typeLabel": {"value": "mountain"},
            "distance": {"value": "2.5"}
        }]}}
        with patch.object(research_agent.httpx, "get", return_value=FakeResponse(payload=payload)):
            places = research_agent.discover_nearby_places_wikidata(47.5, 8.1, 25000)
        self.assertEqual(len(places), 1)
        place = places[0]
        self.assertEqual(place["name"], "Example Mountain")
        self.assertAlmostEqual(place["latitude"], 47.5678)
        self.assertAlmostEqual(place["longitude"], 8.1234)
        self.assertEqual(place["data_source"], "Wikidata")
        self.assertEqual(place["wikidata_id"], "Q123")
        self.assertEqual(place["accessibility"]["status"], "mountain_access_unverified")
        self.assertTrue(place["accessibility"]["is_mountain_or_natural_feature"])
        self.assertEqual(place["accessibility"]["visitor_access_mode"], "unknown")
        self.assertEqual(place["tags"], {})

    def test_overpass_outage_uses_wikidata_fallback(self):
        fallback = [{
            "name": "Wikidata Museum", "category": "Museum / gallery",
            "accessibility": research_agent._wikidata_accessibility("museum"),
            "latitude": 47.0, "longitude": 8.0, "tags": {},
            "data_source": "Wikidata", "wikidata_id": "Q999"
        }]
        with patch.object(research_agent, "request_overpass", side_effect=RuntimeError("all mirrors down")):
            with patch.object(research_agent, "discover_nearby_places_wikidata", return_value=fallback) as wikidata:
                places = research_agent.discover_nearby_places(47.0, 8.0, 25000)
        self.assertEqual(places, fallback)
        wikidata.assert_called_once_with(47.0, 8.0, 25000)

    def test_wikidata_fallback_failure_is_reported_not_as_empty_destination(self):
        with patch.object(research_agent, "request_overpass", side_effect=RuntimeError("Overpass down")):
            with patch.object(research_agent, "discover_nearby_places_wikidata", side_effect=RuntimeError("Wikidata down")):
                with self.assertRaisesRegex(RuntimeError, "secondary Wikidata provider also failed"):
                    research_agent.discover_nearby_places(47.0, 8.0, 25000)

    def test_osm_empty_result_triggers_wikidata_fallback(self):
        fallback = [{"name": "Wikidata Park", "data_source": "Wikidata"}]
        with patch.object(research_agent, "request_overpass", return_value={"elements": []}):
            with patch.object(research_agent, "discover_nearby_places_wikidata", return_value=fallback) as wikidata:
                places = research_agent.discover_nearby_places(47.0, 8.0, 25000)
        self.assertEqual(places, fallback)
        wikidata.assert_called_once()

    def test_multi_destination_research_preserves_success_and_reports_failure(self):
        def fake_research(destination_name, latitude, longitude,
                          search_radius_metres, max_places):
            if destination_name.startswith("Failed City"):
                raise RuntimeError("Mock provider outage")
            return {
                "places_discovered": 1, "places_compared": 1,
                "accessibility_summary": {"access_unverified": 1},
                "results": [{"name": "Test Attraction", "latitude": latitude,
                             "longitude": longitude, "data_source": "OpenStreetMap"}]
            }
        destinations = [
            {"name": "Working City", "country_name": "Testland", "country_code": "TL", "latitude": 10.0, "longitude": 20.0},
            {"name": "Failed City", "country_name": "Testland", "country_code": "TL", "latitude": 11.0, "longitude": 21.0}
        ]
        with patch.object(research_agent, "research_nearby_places", side_effect=fake_research):
            result = research_agent.research_multiple_destinations(destinations)
        self.assertEqual(result["research_status"], "partial")
        self.assertEqual(result["destinations_researched"], 1)
        self.assertEqual(result["destinations_failed"], 1)
        self.assertEqual(result["places_discovered_total"], 1)
        self.assertEqual(result["place_discovery_provider"], "OpenStreetMap")


if __name__ == "__main__":
    unittest.main(verbosity=2)
