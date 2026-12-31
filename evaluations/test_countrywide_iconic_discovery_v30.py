import unittest
from unittest.mock import patch

from agents import travel_research_agent_v1 as research


def binding(name, qid, lon=2.3, lat=48.8, type_label="historic site", sitelinks=120):
    return {
        "itemLabel": {"value": name},
        "item": {"value": f"http://www.wikidata.org/entity/{qid}"},
        "location": {"value": f"Point({lon} {lat})"},
        "typeLabel": {"value": type_label},
        "sitelinks": {"value": str(sitelinks)},
    }


class CountrywideIconicParserTests(unittest.TestCase):
    def test_parser_marks_candidates_as_countrywide_and_unverified(self):
        payload = {"results": {"bindings": [binding("Example Palace", "Q100")]}}

        places = research._parse_countrywide_iconic_wikidata_bindings(payload, "fr")

        self.assertEqual(len(places), 1)
        place = places[0]
        self.assertEqual(place["discovery_scope"], "countrywide_iconic_candidate")
        self.assertEqual(place["country_code"], "FR")
        self.assertEqual(place["route_status"], "not_calculated")
        self.assertEqual(place["visitor_access_status"], "unverified")
        self.assertEqual(place["opening_status"], "unverified")
        self.assertEqual(place["seasonal_availability"], "unverified")
        self.assertIsNone(place["straight_line_distance_km"])

    def test_parser_deduplicates_by_wikidata_id_and_keeps_stronger_sitelink_signal(self):
        payload = {"results": {"bindings": [
            binding("Example Palace", "Q100", sitelinks=20),
            binding("Example Palace", "Q100", sitelinks=250),
        ]}}

        places = research._parse_countrywide_iconic_wikidata_bindings(payload, "FR")

        self.assertEqual(len(places), 1)
        self.assertEqual(places[0]["significance_evidence"]["sitelinks"], 250)

    def test_parser_rejects_qid_labels_and_invalid_coordinates(self):
        payload = {"results": {"bindings": [
            binding("Q123", "Q123"),
            binding("Invalid Coordinates", "Q124", lon=220, lat=48),
            {"itemLabel": {"value": "No coordinates"}, "item": {"value": "http://www.wikidata.org/entity/Q125"}},
        ]}}

        self.assertEqual(
            research._parse_countrywide_iconic_wikidata_bindings(payload, "FR"),
            []
        )

    def test_parser_sorts_by_sitelinks_descending(self):
        payload = {"results": {"bindings": [
            binding("Small Site", "Q101", sitelinks=30),
            binding("Major Site", "Q102", sitelinks=500),
        ]}}

        places = research._parse_countrywide_iconic_wikidata_bindings(payload, "FR")

        self.assertEqual([p["name"] for p in places], ["Major Site", "Small Site"])


class CountrywideIconicDiscoveryTests(unittest.TestCase):
    class FakeResponse:
        status_code = 200
        text = ""
        headers = {"Content-Type": "application/sparql-results+json"}

        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    def test_query_uses_country_code_and_country_membership_not_geo_radius(self):
        payload = {"results": {"bindings": [binding("Eiffel-like Landmark", "Q200")]}}
        with patch.object(research.httpx, "get", return_value=self.FakeResponse(payload)) as mocked:
            places = research.discover_countrywide_iconic_places_wikidata("fr")
        query = mocked.call_args.kwargs["params"]["query"]
        self.assertIn('?country wdt:P297 "FR"', query)
        self.assertIn("?item wdt:P17 ?country", query)
        self.assertIn("wikibase:sitelinks", query)
        self.assertNotIn("wikibase:around", query)
        self.assertEqual(places[0]["name"], "Eiffel-like Landmark")

    def test_invalid_country_code_is_rejected_without_network_call(self):
        with patch.object(research.httpx, "get") as mocked:
            with self.assertRaisesRegex(ValueError, "two-letter ISO"):
                research.discover_countrywide_iconic_places_wikidata("France")
        mocked.assert_not_called()

    def test_provider_failure_is_reported(self):
        class FailedResponse:
            status_code = 503
            text = "temporarily unavailable"
            headers = {"Content-Type": "text/plain"}
            def raise_for_status(self):
                import httpx
                request = httpx.Request("GET", research.WIKIDATA_SPARQL_URL)
                response = httpx.Response(503, request=request, text=self.text)
                raise httpx.HTTPStatusError("503", request=request, response=response)
            def json(self):
                return {}

        with patch.object(research.httpx, "get", return_value=FailedResponse()):
            with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
                research.discover_countrywide_iconic_places_wikidata("FR")


class MultiDestinationIntegrationTests(unittest.TestCase):
    def test_iconic_candidates_remain_separate_from_nearby_routed_results(self):
        nearby = {
            "results": [{
                "name": "Local Museum", "latitude": 48.8, "longitude": 2.3,
                "wikidata_id": "Q1", "data_source": "Wikidata"
            }],
            "places_discovered": 1,
            "places_compared": 1,
            "accessibility_summary": {},
            "place_discovery_provider": "OpenStreetMap",
        }
        iconic = [
            {
                "name": "Distant National Landmark", "latitude": 43.0, "longitude": 1.0,
                "wikidata_id": "Q2", "data_source": "Wikidata",
                "discovery_scope": "countrywide_iconic_candidate",
                "route_status": "not_calculated",
                "significance_evidence": {"sitelinks": 400},
            },
            {
                "name": "Local Museum", "latitude": 48.8, "longitude": 2.3,
                "wikidata_id": "Q1", "data_source": "Wikidata",
                "discovery_scope": "countrywide_iconic_candidate",
            },
        ]
        with patch.object(research, "research_nearby_places", return_value=nearby), \
             patch.object(research, "discover_countrywide_iconic_places_wikidata", return_value=iconic):
            result = research.research_multiple_destinations([{
                "name": "Paris", "country_name": "France", "country_code": "FR",
                "latitude": 48.8566, "longitude": 2.3522,
            }])

        self.assertEqual([p["name"] for p in result["results"]], ["Local Museum"])
        self.assertEqual([p["name"] for p in result["iconic_candidates"]], ["Distant National Landmark"])
        self.assertEqual(result["iconic_candidates_discovered_total"], 1)
        self.assertEqual(result["destination_results"][0]["iconic_candidates"][0]["research_destination_scope"], "countrywide")
        self.assertEqual(result["iconic_candidates"][0]["route_status"], "not_calculated")

    def test_countrywide_provider_failure_does_not_fail_local_research(self):
        nearby = {
            "results": [{"name": "Local Museum", "latitude": 48.8, "longitude": 2.3}],
            "places_discovered": 1, "places_compared": 1,
            "accessibility_summary": {}, "place_discovery_provider": "OpenStreetMap",
        }
        with patch.object(research, "research_nearby_places", return_value=nearby), \
             patch.object(research, "discover_countrywide_iconic_places_wikidata", side_effect=RuntimeError("Wikidata unavailable")):
            result = research.research_multiple_destinations([{
                "name": "Paris", "country_name": "France", "country_code": "FR",
                "latitude": 48.8566, "longitude": 2.3522,
            }])
        self.assertEqual(result["research_status"], "completed")
        self.assertEqual(result["places_discovered_total"], 1)
        self.assertEqual(result["iconic_candidates"], [])
        self.assertTrue(any("Country-wide iconic discovery" in w for w in result["research_warnings"]))


if __name__ == "__main__":
    unittest.main()
