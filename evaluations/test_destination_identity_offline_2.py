"""Offline regression tests for Traveller.AI destination identity resolution.

These tests do not call Sarvam, Supabase, Overpass, or any live service.
Run from the project root with:
    python -m unittest evaluations.test_destination_identity_offline -v
"""

from __future__ import annotations

import importlib
import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch


# The resolver only needs psycopg when opening a real connection. Supply a
# minimal import stub on machines where psycopg is not installed; individual
# tests replace get_connection with an in-memory fake.
try:
    import psycopg  # noqa: F401
except ImportError:
    psycopg_stub = types.ModuleType("psycopg")
    psycopg_stub.connect = lambda *_args, **_kwargs: None
    sys.modules["psycopg"] = psycopg_stub

# Destination-agent tests patch extraction and never instantiate Sarvam.
try:
    import sarvamai  # noqa: F401
except ImportError:
    sarvam_stub = types.ModuleType("sarvamai")

    class _UnusedSarvamClient:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("Offline destination tests must not call Sarvam.")

    sarvam_stub.SarvamAI = _UnusedSarvamClient
    sys.modules["sarvamai"] = sarvam_stub

from tools import destination_resolver as resolver
from agents import destination_agent_v2 as destination_agent


SWITZERLAND = {
    "status": "identified",
    "query": "Switzerland",
    "count": 1,
    "matches": [{
        "entity_type": "country",
        "country_code": "CH",
        "country_name": "Switzerland",
    }],
    "message": "Country identified: Switzerland.",
}


class _FakeCursor:
    def __init__(self, columns, rows):
        self.description = [SimpleNamespace(name=name) for name in columns]
        self._rows = rows
        self.query = None
        self.params = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query, params):
        self.query = query
        self.params = params

    def fetchall(self):
        return self._rows


class _FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def cursor(self):
        return self._cursor


class DestinationResolverOfflineTests(unittest.TestCase):

    def test_city_lookup_joins_country_table_and_returns_country_name(self):
        columns = [
            "geoname_id", "name", "ascii_name", "country_code",
            "country_name", "feature_class", "feature_code", "admin1_code",
            "population", "latitude", "longitude", "match_type",
            "alias_language", "is_preferred_name", "is_historic",
        ]
        row = (
            2659811, "Luzern", "Lucerne", "CH", "Switzerland",
            "P", "PPLA", "LU", 82000, 47.05048, 8.30635,
            "canonical_name", None, None, None,
        )
        cursor = _FakeCursor(columns, [row])
        connection = _FakeConnection(cursor)

        with patch.object(resolver, "get_connection", return_value=connection):
            matches = resolver.search_places("Lucerne", country_code="CH")

        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["name"], "Luzern")
        self.assertEqual(matches[0]["country_code"], "CH")
        self.assertEqual(matches[0]["country_name"], "Switzerland")
        self.assertIn("LEFT JOIN geo.countries c", cursor.query)
        self.assertIn("c.country_name AS country_name", cursor.query)
        self.assertIn("UPPER(p.country_code) = UPPER(%s)", cursor.query)
        self.assertIn("Lucerne", cursor.params)
        self.assertIn("CH", cursor.params)

    def test_city_lookup_keeps_place_when_country_name_is_null(self):
        columns = ["geoname_id", "name", "country_code", "country_name"]
        row = (123, "Exampleville", "ZZ", None)
        cursor = _FakeCursor(columns, [row])
        with patch.object(
            resolver, "get_connection", return_value=_FakeConnection(cursor)
        ):
            matches = resolver.search_places("Exampleville")
        self.assertEqual(len(matches), 1)
        self.assertIsNone(matches[0]["country_name"])
        self.assertEqual(matches[0]["country_code"], "ZZ")

    def test_country_first_resolution_is_preserved(self):
        country_match = {
            "entity_type": "country",
            "country_code": "CH",
            "country_name": "Switzerland",
        }
        with patch.object(resolver, "search_countries", return_value=[country_match]), \
             patch.object(resolver, "search_places") as places_lookup:
            result = resolver.search_destinations("Switzerland")
        self.assertEqual(result["status"], "identified")
        self.assertEqual(result["matches"], [country_match])
        places_lookup.assert_not_called()

    def test_invalid_country_code_is_rejected(self):
        result = resolver.search_destinations("Lucerne", country_code="CHE")
        self.assertEqual(result["status"], "invalid_input")
        self.assertEqual(result["matches"], [])


class DestinationAgentOfflineTests(unittest.TestCase):

    def setUp(self):
        self.switzerland_lookup = SWITZERLAND

    def test_city_context_alone_verifies_and_propagates_country_name(self):
        extraction = {"destinations": [{
            "name": "Lucerne",
            "entity_type": "city",
            "country_context": "Switzerland",
        }]}

        def fake_search(destination, country_code=None, limit=20):
            if destination == "Switzerland":
                return self.switzerland_lookup
            if destination == "Lucerne" and country_code == "CH":
                return {
                    "status": "identified",
                    "matches": [{
                        "entity_type": "city", "name": "Luzern",
                        "country_code": "CH", "country_name": "Switzerland",
                        "latitude": 47.05048, "longitude": 8.30635,
                    }],
                    "message": "One matching place found for 'Lucerne'.",
                }
            self.fail(f"Unexpected resolver call: {destination}, {country_code}")

        with patch.object(destination_agent, "extract_destination_candidates", return_value=extraction), \
             patch.object(destination_agent, "search_destinations", side_effect=fake_search):
            result = destination_agent.identify_destinations("Visit Lucerne in Switzerland")

        city = result["cities"][0]
        self.assertEqual(city["country_code"], "CH")
        self.assertEqual(city["country_name"], "Switzerland")
        self.assertEqual(city["matches"][0]["country_name"], "Switzerland")
        self.assertEqual(result["summary"]["countries_found"], 1)
        self.assertEqual(result["summary"]["country_destinations_found"], 0)
        self.assertEqual(result["summary"]["verified_cities"], 1)

    def test_one_explicit_country_is_applied_to_cities_without_context(self):
        extraction = {"destinations": [
            {"name": "Switzerland", "entity_type": "country", "country_context": None},
            {"name": "Lucerne", "entity_type": "city", "country_context": None},
        ]}

        def fake_search(destination, country_code=None, limit=20):
            if destination == "Switzerland":
                return self.switzerland_lookup
            if destination == "Lucerne" and country_code == "CH":
                return {
                    "status": "identified",
                    "matches": [{
                        "entity_type": "city", "name": "Luzern",
                        "country_code": "CH", "country_name": "Switzerland",
                    }],
                    "message": "identified",
                }
            self.fail(f"Unexpected resolver call: {destination}, {country_code}")

        with patch.object(destination_agent, "extract_destination_candidates", return_value=extraction), \
             patch.object(destination_agent, "search_destinations", side_effect=fake_search):
            result = destination_agent.identify_destinations("Visit Lucerne and Switzerland")

        self.assertEqual(result["summary"]["countries_found"], 1)
        self.assertEqual(result["summary"]["country_destinations_found"], 1)
        self.assertEqual(result["cities"][0]["country_name"], "Switzerland")
        self.assertEqual(result["cities"][0]["country_filter"], "CH")

    def test_verified_context_fills_missing_country_name_from_city_match(self):
        extraction = {"destinations": [{
            "name": "Lucerne", "entity_type": "city",
            "country_context": "Switzerland",
        }]}

        def fake_search(destination, country_code=None, limit=20):
            if destination == "Switzerland":
                return self.switzerland_lookup
            return {
                "status": "identified",
                "matches": [{
                    "entity_type": "city", "name": "Luzern",
                    "country_code": "CH", "country_name": None,
                }],
                "message": "identified",
            }

        with patch.object(destination_agent, "extract_destination_candidates", return_value=extraction), \
             patch.object(destination_agent, "search_destinations", side_effect=fake_search):
            result = destination_agent.identify_destinations("Visit Lucerne in Switzerland")

        city = result["cities"][0]
        self.assertEqual(city["country_name"], "Switzerland")
        self.assertEqual(city["matches"][0]["country_name"], "Switzerland")
        self.assertTrue(city["country_context_verified"])

    def test_repeated_city_context_is_verified_only_once(self):
        extraction = {"destinations": [
            {"name": "Lucerne", "entity_type": "city", "country_context": "Switzerland"},
            {"name": "Interlaken", "entity_type": "city", "country_context": "Switzerland"},
        ]}
        calls = []

        def fake_search(destination, country_code=None, limit=20):
            calls.append((destination, country_code))
            if destination == "Switzerland":
                return self.switzerland_lookup
            return {
                "status": "identified",
                "matches": [{
                    "entity_type": "city", "name": destination,
                    "country_code": "CH", "country_name": "Switzerland",
                }],
                "message": "identified",
            }

        with patch.object(destination_agent, "extract_destination_candidates", return_value=extraction), \
             patch.object(destination_agent, "search_destinations", side_effect=fake_search):
            result = destination_agent.identify_destinations("Visit two Swiss cities")

        self.assertEqual(calls.count(("Switzerland", None)), 1)
        self.assertEqual(result["summary"]["countries_found"], 1)
        self.assertEqual([city["country_name"] for city in result["cities"]], [
            "Switzerland", "Switzerland"
        ])

    def test_unverified_explicit_context_does_not_trigger_global_city_search(self):
        extraction = {"destinations": [{
            "name": "Springfield", "entity_type": "city",
            "country_context": "Atlantis",
        }]}
        calls = []

        def fake_search(destination, country_code=None, limit=20):
            calls.append((destination, country_code))
            return {
                "status": "not_recognised", "matches": [],
                "message": "No country found for Atlantis.",
            }

        with patch.object(destination_agent, "extract_destination_candidates", return_value=extraction), \
             patch.object(destination_agent, "search_destinations", side_effect=fake_search):
            result = destination_agent.identify_destinations("Visit Springfield in Atlantis")

        self.assertEqual(calls, [("Atlantis", None)])
        city = result["cities"][0]
        self.assertEqual(city["status"], "unresolved_country_context")
        self.assertEqual(city["matches"], [])
        self.assertIsNone(city["country_code"])
        self.assertIsNone(city["country_name"])

    def test_ambiguous_global_city_does_not_receive_guessed_country(self):
        extraction = {"destinations": [{
            "name": "Springfield", "entity_type": "city", "country_context": None,
        }]}
        ambiguous_result = {
            "status": "ambiguous",
            "matches": [
                {"entity_type": "city", "name": "Springfield", "country_code": "US", "country_name": "United States"},
                {"entity_type": "city", "name": "Springfield", "country_code": "AU", "country_name": "Australia"},
            ],
            "message": "Multiple matches",
        }
        with patch.object(destination_agent, "extract_destination_candidates", return_value=extraction), \
             patch.object(destination_agent, "search_destinations", return_value=ambiguous_result):
            result = destination_agent.identify_destinations("Visit Springfield")

        city = result["cities"][0]
        self.assertEqual(city["status"], "ambiguous")
        self.assertIsNone(city["country_code"])
        self.assertIsNone(city["country_name"])
        self.assertEqual(len(city["matches"]), 2)

    def test_country_count_is_distinct_not_repeated_for_each_city(self):
        extraction = {"destinations": [
            {"name": "Switzerland", "entity_type": "country", "country_context": None},
            {"name": "Lucerne", "entity_type": "city", "country_context": "Switzerland"},
            {"name": "Interlaken", "entity_type": "city", "country_context": "Switzerland"},
        ]}

        def fake_search(destination, country_code=None, limit=20):
            if destination == "Switzerland":
                return self.switzerland_lookup
            return {
                "status": "identified",
                "matches": [{
                    "entity_type": "city", "name": destination,
                    "country_code": "CH", "country_name": "Switzerland",
                }],
                "message": "identified",
            }

        with patch.object(destination_agent, "extract_destination_candidates", return_value=extraction), \
             patch.object(destination_agent, "search_destinations", side_effect=fake_search):
            result = destination_agent.identify_destinations("Visit Lucerne and Interlaken in Switzerland")

        self.assertEqual(result["summary"]["countries_found"], 1)
        self.assertEqual(result["summary"]["country_destinations_found"], 1)
        self.assertEqual(result["summary"]["cities_found"], 2)
        self.assertEqual(len(result["verified_country_contexts"]), 1)

    def test_decimal_values_remain_json_serializable(self):
        safe = destination_agent.make_json_safe({"latitude": __import__("decimal").Decimal("47.05")})
        self.assertEqual(safe["latitude"], 47.05)
        self.assertIsInstance(safe["latitude"], float)

    def test_extraction_validation_deduplicates_and_rejects_invalid_types(self):
        candidates = destination_agent.validate_extraction({"destinations": [
            {"name": "Lucerne", "entity_type": "city", "country_context": "Switzerland"},
            {"name": "Lucerne", "entity_type": "city", "country_context": "Switzerland"},
            {"name": "", "entity_type": "city", "country_context": None},
            {"name": "Mystery", "entity_type": "planet", "country_context": None},
        ]})
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["name"], "Lucerne")


if __name__ == "__main__":
    unittest.main(verbosity=2)
