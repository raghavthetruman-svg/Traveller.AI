"""Offline regression tests for Traveller.AI Overpass fast-fail behaviour.

These tests mock all HTTP calls; they never contact public providers.
Run from the project root:
    python -m unittest evaluations.test_overpass_fast_fail_offline -v
"""

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
AGENT_PATH = PROJECT_ROOT / "agents" / "travel_research_agent_v1.py"
spec = importlib.util.spec_from_file_location("travel_research_agent_fast_fail", AGENT_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Could not load research agent: {AGENT_PATH}")
agent = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = agent
spec.loader.exec_module(agent)


def configured_endpoint_urls():
    """Return the endpoint order used by the current local configuration."""
    endpoints = []
    if agent.OVERPASS_CH_ENABLED and agent.OVERPASS_CH_API_KEY:
        endpoints.append(agent.OVERPASS_CH_URL)
    endpoints.extend(agent.OVERPASS_URLS)
    return endpoints


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {"elements": []}
        self.headers = {"Content-Type": "application/json"}
        self.text = ""

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


class OverpassFastFailTests(unittest.TestCase):
    def setUp(self):
        agent._OVERPASS_RESPONSE_CACHE.clear()
        agent._OVERPASS_NEXT_ENDPOINT_INDEX = 0
        agent._OVERPASS_PROVIDER_COOLDOWN_UNTIL = 0.0
        agent._OVERPASS_PROVIDER_COOLDOWN_REASON = ""

    def tearDown(self):
        agent._OVERPASS_RESPONSE_CACHE.clear()
        agent._OVERPASS_PROVIDER_COOLDOWN_UNTIL = 0.0
        agent._OVERPASS_PROVIDER_COOLDOWN_REASON = ""

    def test_timeout_is_bounded_to_15_seconds(self):
        self.assertEqual(agent.OVERPASS_TIMEOUT_SECONDS, 15)

    def test_retryable_failure_rotates_and_passes_bounded_timeout(self):
        success = FakeResponse(payload={"elements": [{"id": 7}]})
        with patch.object(agent.httpx, "post", side_effect=[FakeResponse(502), success]) as post, \
             patch.object(agent.time, "sleep"):
            result = agent.request_overpass("[out:json];node(7);out;")
        self.assertEqual(result, {"elements": [{"id": 7}]})
        self.assertEqual(post.call_count, 2)
        self.assertEqual(post.call_args_list[0].kwargs["timeout"], 15)
        self.assertEqual(post.call_args_list[1].kwargs["timeout"], 15)

    def test_all_endpoint_failures_trigger_provider_wide_cooldown(self):
        failures = [FakeResponse(502) for _ in configured_endpoint_urls()]
        with patch.object(agent.httpx, "post", side_effect=failures) as post, \
             patch.object(agent.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "Retry cooldown"):
                agent.request_overpass("[out:json];node(100);out;")
            self.assertEqual(post.call_count, len(configured_endpoint_urls()))
            # Different query: provider-wide cooldown must prevent another
            # complete round of requests to the same unavailable services.
            with self.assertRaisesRegex(RuntimeError, "provider-wide cooldown"):
                agent.request_overpass("[out:json];node(200);out;")
        self.assertEqual(post.call_count, len(configured_endpoint_urls()))

    def test_successful_cache_remains_available_during_provider_cooldown(self):
        query = "[out:json];node(300);out;"
        agent._OVERPASS_RESPONSE_CACHE[agent.hashlib.sha256(query.encode()).hexdigest()] = {
            "status": "success", "data": {"elements": [{"id": 300}]},
            "expires_at": agent.time.monotonic() + 60,
        }
        agent._OVERPASS_PROVIDER_COOLDOWN_UNTIL = agent.time.monotonic() + 30
        self.assertEqual(agent.request_overpass(query), {"elements": [{"id": 300}]})


if __name__ == "__main__":
    unittest.main(verbosity=2)
