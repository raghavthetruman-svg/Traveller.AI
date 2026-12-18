import unittest
from unittest.mock import patch

from agents import travel_research_agent_v1 as research
from agents import visitor_access_enrichment_agent_v1 as enrichment


class WikidataRankingTests(unittest.TestCase):
    def test_museum_outranks_fountain_even_when_fountain_is_closer(self):
        museum = {"data_source": "Wikidata", "name": "Swiss Transport Museum", "source_type_label": "transport museum", "source_distance_km": 2.0}
        fountain = {"data_source": "Wikidata", "name": "Old Fountain", "source_type_label": "fountain", "source_distance_km": 0.1}
        self.assertLess(research._place_selection_priority(museum), research._place_selection_priority(fountain))

    def test_major_heritage_site_outranks_incidental_column(self):
        heritage = {"data_source": "Wikidata", "name": "City Fortifications", "source_type_label": "fortification", "source_distance_km": 4.0}
        column = {"data_source": "Wikidata", "name": "Weather Column", "source_type_label": "column", "source_distance_km": 0.2}
        self.assertLess(research._place_selection_priority(heritage), research._place_selection_priority(column))


    def test_wikidata_parser_uses_direct_type_and_deduplicates_by_qid(self):
        class FakeResponse:
            def raise_for_status(self):
                return None
            def json(self):
                return {"results": {"bindings": [
                    {"itemLabel": {"value": "Example Attraction"}, "location": {"value": "Point(8.3 47.0)"}, "typeLabel": {"value": "fountain"}, "item": {"value": "http://www.wikidata.org/entity/Q123"}, "distance": {"value": "0.2"}},
                    {"itemLabel": {"value": "Example Attraction"}, "location": {"value": "Point(8.3 47.0)"}, "typeLabel": {"value": "museum"}, "item": {"value": "http://www.wikidata.org/entity/Q123"}, "distance": {"value": "0.2"}}
                ]}}
            text = ""
            headers = {}
            status_code = 200

        with patch.object(research.httpx, "get", return_value=FakeResponse()) as mocked_get:
            places = research.discover_nearby_places_wikidata(47.0, 8.3, 25000)
        self.assertEqual(len(places), 1)
        self.assertEqual(places[0]["source_type_label"], "museum")
        query = mocked_get.call_args.kwargs["params"]["query"]
        self.assertIn("?item wdt:P31 ?instanceType", query)
        self.assertIn("?instanceType rdfs:label ?typeLabel", query)

    def test_raw_wikidata_qid_is_not_returned_as_place_name(self):
        class FakeResponse:
            def raise_for_status(self):
                return None
            def json(self):
                return {"results": {"bindings": [
                    {"itemLabel": {"value": "Q7654321"}, "location": {"value": "Point(8.3 47.0)"}, "typeLabel": {"value": "museum"}, "item": {"value": "http://www.wikidata.org/entity/Q7654321"}, "distance": {"value": "0.2"}}
                ]}}
            text = ""
            headers = {}
            status_code = 200
        with patch.object(research.httpx, "get", return_value=FakeResponse()):
            with self.assertRaisesRegex(RuntimeError, "no usable nearby attraction"):
                research.discover_nearby_places_wikidata(47.0, 8.3, 25000)

    def test_same_qid_keeps_best_direct_type_binding(self):
        # The parser's identity map is exercised through the same priority rule.
        generic = {"data_source": "Wikidata", "name": "Example", "wikidata_id": "Q1", "source_type_label": "landmark", "source_distance_km": 1.0}
        specific = {"data_source": "Wikidata", "name": "Example", "wikidata_id": "Q1", "source_type_label": "museum", "source_distance_km": 1.0}
        self.assertLess(research._wikidata_selection_priority(specific), research._wikidata_selection_priority(generic))


class EnrichmentDiagnosticsTests(unittest.TestCase):
    def test_batch_failure_is_reported_in_summary_and_per_place(self):
        payload = {"results": [{"name": "Test attraction", "latitude": 46.0, "longitude": 8.0}]}
        def fail(_query):
            raise RuntimeError("simulated provider outage HTTP 502")
        result = enrichment.enrich_research_result(payload, request_fn=fail)
        summary = result["visitor_access_enrichment"]
        self.assertEqual(summary["status"], "failed")
        self.assertIn("HTTP 502", summary["error_samples"][0])
        self.assertIn("HTTP 502", result["results"][0]["visitor_access_enrichment"]["error"])

    def test_successful_empty_response_is_not_reported_as_provider_failure(self):
        payload = {"results": [{"name": "Test attraction", "latitude": 46.0, "longitude": 8.0}]}
        result = enrichment.enrich_research_result(payload, request_fn=lambda _query: {"elements": []})
        summary = result["visitor_access_enrichment"]
        self.assertEqual(summary["status"], "completed")
        self.assertEqual(summary["places_failed"], 0)
        self.assertEqual(result["results"][0]["visitor_access_enrichment"]["status"], "no_nearby_features_found")


if __name__ == "__main__":
    unittest.main()
