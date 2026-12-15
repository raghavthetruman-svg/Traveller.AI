import unittest

from tools.retry_cooldown import get_retry_wait_seconds
from tools.research_destination_builder import build_research_destinations


class RetryCooldownTests(unittest.TestCase):

    def test_reads_full_negative_cache_cooldown(self):
        failures = [{"error": "All endpoints failed. Retry cooldown: 45s."}]
        self.assertEqual(get_retry_wait_seconds(failures), 47)

    def test_reads_remaining_cooldown_from_second_attempt_message(self):
        failures = [{
            "error": (
                "This exact query recently failed. "
                "Skipping duplicate requests for another 39s."
            )
        }]
        self.assertEqual(get_retry_wait_seconds(failures), 41)

    def test_uses_default_when_error_has_no_cooldown_text(self):
        self.assertEqual(
            get_retry_wait_seconds([{"error": "Provider unavailable"}]),
            47,
        )

    def test_uses_longest_cooldown_for_multiple_failures(self):
        failures = [
            {"error": "Retry cooldown: 30s"},
            {"error": "Retry cooldown: 45s"},
        ]
        self.assertEqual(get_retry_wait_seconds(failures), 47)

    def test_caps_wait_at_research_agents_maximum(self):
        self.assertEqual(
            get_retry_wait_seconds([{"error": "Retry cooldown: 90s"}]),
            62,
        )

    def test_default_cooldown_can_match_research_agent_configuration(self):
        self.assertEqual(
            get_retry_wait_seconds(
                [{"error": "Provider unavailable"}],
                default_cooldown_seconds=30,
            ),
            32,
        )

    def test_no_failures_means_no_wait(self):
        self.assertEqual(get_retry_wait_seconds([]), 0)


class ResearchDestinationBuilderTests(unittest.TestCase):

    def test_city_match_country_name_used_when_no_country_candidate(self):
        payload = {
            "verified_countries": [],
            "verified_country_contexts": [],
            "verified_cities": [{
                "requested_name": "Lucerne",
                "status": "identified",
                "matches": [{
                    "name": "Luzern",
                    "country_code": "CH",
                    "country_name": "Switzerland",
                    "latitude": 47.05048,
                    "longitude": 8.30635,
                }],
            }],
        }
        destinations, skipped = build_research_destinations(payload)
        self.assertEqual(skipped, [])
        self.assertEqual(destinations[0]["country_name"], "Switzerland")
        self.assertEqual(destinations[0]["country_code"], "CH")

    def test_verified_country_context_is_used_as_fallback(self):
        payload = {
            "verified_countries": [],
            "verified_country_contexts": [{
                "country_code": "CH",
                "country_name": "Switzerland",
            }],
            "verified_cities": [{
                "requested_name": "Interlaken",
                "status": "identified",
                "matches": [{
                    "name": "Interlaken",
                    "country_code": "CH",
                    "latitude": 46.68387,
                    "longitude": 7.86638,
                }],
            }],
        }
        destinations, _ = build_research_destinations(payload)
        self.assertEqual(destinations[0]["country_name"], "Switzerland")

    def test_explicit_verified_country_record_remains_supported(self):
        payload = {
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
                    "name": "Luzern",
                    "country_code": "CH",
                    "latitude": 47.05048,
                    "longitude": 8.30635,
                }],
            }],
        }
        destinations, _ = build_research_destinations(payload)
        self.assertEqual(destinations[0]["country_name"], "Switzerland")

    def test_missing_coordinates_are_skipped_without_guessing(self):
        payload = {
            "verified_countries": [],
            "verified_cities": [{
                "requested_name": "Unknown",
                "status": "identified",
                "matches": [{
                    "name": "Unknown",
                    "country_code": "CH",
                    "country_name": "Switzerland",
                    "latitude": None,
                    "longitude": None,
                }],
            }],
        }
        with self.assertRaisesRegex(RuntimeError, "No coordinates have been guessed"):
            build_research_destinations(payload)

    def test_city_record_country_name_takes_precedence(self):
        payload = {
            "verified_countries": [],
            "verified_cities": [{
                "requested_name": "Lucerne",
                "country_name": "Switzerland",
                "status": "identified",
                "matches": [{
                    "name": "Luzern",
                    "country_code": "CH",
                    "country_name": None,
                    "latitude": 47.05048,
                    "longitude": 8.30635,
                }],
            }],
        }
        destinations, _ = build_research_destinations(payload)
        self.assertEqual(destinations[0]["country_name"], "Switzerland")


if __name__ == "__main__":
    unittest.main()
